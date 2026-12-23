from __future__ import annotations

import sys
from pathlib import Path
import unittest


APP_ROOT = Path(__file__).resolve().parents[1] / "src" / "cloud-pc-monitor"
sys.path.insert(0, str(APP_ROOT))

from cloudpc_monitor.graph_client import (  # noqa: E402
    GraphApiError,
    GraphClient,
    parse_report_payload,
)
from cloudpc_monitor.config import Settings  # noqa: E402


class FakeCredential:
    def get_token(self, scope: str):
        self.scope = scope
        return type("Token", (), {"token": "fixture-token"})()


class FakeResponse:
    def __init__(self, status_code: int, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = ""
        self.ok = 200 <= status_code < 300

    def json(self):
        if isinstance(self._payload, ValueError):
            raise self._payload
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


class GraphClientTests(unittest.TestCase):
    def test_report_stream_schema_is_converted_to_rows(self) -> None:
        rows = parse_report_payload(
            {
                "Schema": [{"Column": "CloudPcId"}, {"Column": "UsageInsight"}],
                "Values": [["pc-1", "Underutilized"]],
            }
        )
        self.assertEqual(rows, [{"CloudPcId": "pc-1", "UsageInsight": "Underutilized"}])

    def test_recommendation_report_collects_later_pages(self) -> None:
        session = FakeSession([
            FakeResponse(200, {"Schema": [{"Column": "CloudPcId"}], "Values": [["pc-1"], ["pc-2"]]}),
            FakeResponse(200, {"Schema": [{"Column": "CloudPcId"}], "Values": [["pc-3"]]}),
        ])
        client = GraphClient(credential=FakeCredential(), session=session)

        self.assertEqual(client.get_recommendations(page_size=2), [
            {"CloudPcId": "pc-1"}, {"CloudPcId": "pc-2"}, {"CloudPcId": "pc-3"},
        ])
        self.assertEqual([call[2]["json"]["skip"] for call in session.calls], [0, 2])
        self.assertTrue(all(call[1].startswith("https://graph.microsoft.com/v1.0/") for call in session.calls))

    def test_recommendation_report_rejects_repeated_pages(self) -> None:
        page = {"Schema": [{"Column": "CloudPcId"}], "Values": [["pc-1"]]}
        client = GraphClient(credential=FakeCredential(), session=FakeSession([
            FakeResponse(200, page), FakeResponse(200, page),
        ]))
        with self.assertRaisesRegex(Exception, "repeated a page"):
            client.get_recommendations(page_size=1)

    def test_recommendation_report_rejects_a_malformed_later_page(self) -> None:
        client = GraphClient(credential=FakeCredential(), session=FakeSession([
            FakeResponse(200, {"value": [{"CloudPcId": "pc-1"}]}),
            FakeResponse(200, {"value": "not an array"}),
        ]))
        with self.assertRaisesRegex(Exception, "not an array"):
            client.get_recommendations(page_size=1)

    def test_report_uses_declared_total_when_provider_returns_short_pages(self) -> None:
        session = FakeSession([
            FakeResponse(200, {"TotalRowCount": 2, "Schema": [{"Column": "CloudPcId"}], "Values": [["pc-1"]]}),
            FakeResponse(200, {"TotalRowCount": 2, "Schema": [{"Column": "CloudPcId"}], "Values": [["pc-2"]]}),
        ])
        client = GraphClient(credential=FakeCredential(), session=session)
        self.assertEqual(client.get_recommendations(page_size=5), [{"CloudPcId": "pc-1"}, {"CloudPcId": "pc-2"}])
        self.assertEqual([call[2]["json"]["skip"] for call in session.calls], [0, 1])

    def test_report_rejects_incomplete_or_inconsistent_totals(self) -> None:
        for page in (
            {"TotalRowCount": 2, "value": []},
            {"TotalRowCount": 3, "value": [{"CloudPcId": "pc-2"}]},
            {"TotalRowCount": 2, "value": [{"CloudPcId": "pc-2"}, {"CloudPcId": "pc-3"}]},
            {"TotalRowCount": True, "value": []},
        ):
            with self.subTest(page=page):
                client = GraphClient(credential=FakeCredential(), session=FakeSession([
                    FakeResponse(200, {"TotalRowCount": 2, "value": [{"CloudPcId": "pc-1"}]}),
                    FakeResponse(200, page),
                ]))
                with self.assertRaisesRegex(GraphApiError, "row count"):
                    client.get_recommendations(page_size=5)

    def test_report_distinguishes_empty_result_from_invalid_schema_or_rows(self) -> None:
        self.assertEqual(parse_report_payload({"Schema": [], "Values": []}), [])
        for payload in (
            {},
            {"Schema": [{"Column": "Id"}, {"Column": "id"}], "Values": [["one", "two"]]},
            {"Schema": [{"Column": "Id"}], "Values": [["one", "two"]]},
            {"Schema": [{"Column": "Id"}], "Values": [[]]},
            {"Schema": [{"Column": 1}], "Values": []},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                parse_report_payload(payload)

    def test_report_rejects_later_page_without_join_id(self) -> None:
        session = FakeSession([
            FakeResponse(200, {"TotalRowCount": 2, "Schema": [{"Column": "CloudPcId"}], "Values": [["pc-1"]]}),
            FakeResponse(200, {"TotalRowCount": 2, "Schema": [{"Column": "OtherField"}], "Values": [["pc-2"]]}),
        ])
        client = GraphClient(credential=FakeCredential(), session=session)
        with self.assertRaisesRegex(GraphApiError, "valid Cloud PC ID"):
            client.get_recommendations(page_size=5)
        self.assertEqual(len(session.calls), 2)

    def test_report_accepts_id_aliases_and_optional_column_variation(self) -> None:
        client = GraphClient(credential=FakeCredential(), session=FakeSession([
            FakeResponse(200, {"TotalRowCount": 2, "value": [{"CloudPcId": "pc-1", "UsageInsight": "Unused"}]}),
            FakeResponse(200, {"TotalRowCount": 2, "value": [{"cloudPcId": "pc-2"}]}),
        ]))
        self.assertEqual(client.get_recommendations(page_size=5), [
            {"CloudPcId": "pc-1", "UsageInsight": "Unused"}, {"cloudPcId": "pc-2"},
        ])

    def test_cloud_pc_inventory_requires_usable_ids(self) -> None:
        for row in ({}, {"id": None}, {"id": []}, {"id": True}, {"id": " "}, {"id": " pc-1 "}):
            with self.subTest(row=row):
                client = GraphClient(credential=FakeCredential(), session=FakeSession([
                    FakeResponse(200, {"value": [row]}),
                ]))
                with self.assertRaisesRegex(GraphApiError, "valid ID"):
                    client.get_cloud_pcs()

    def test_optional_sources_discard_invalid_rows_and_surface_warnings(self) -> None:
        client = GraphClient(credential=FakeCredential(), session=FakeSession([
            FakeResponse(200, {"value": [{"id": "pc-1"}]}),
            FakeResponse(200, {"value": [{"id": []}]}),
            FakeResponse(200, {"TotalRowCount": 1, "value": [{"cloudPcId": True}]}),
        ]))
        snapshot = client.collect(Settings.from_environment({"CLOUD_PC_RECOMMENDATIONS_ENABLED": "true"}))
        self.assertEqual(snapshot.cloud_pcs, [{"id": "pc-1"}])
        self.assertEqual(snapshot.managed_devices, [])
        self.assertEqual(snapshot.recommendations, [])
        self.assertEqual(len(snapshot.warnings), 2)
        self.assertIn("Managed-device collection failed", snapshot.warnings[0])
        self.assertIn("Recommendation report collection failed", snapshot.warnings[1])

    def test_collection_paginates_and_retries_throttling(self) -> None:
        next_url = "https://graph.microsoft.com/v1.0/items?$skiptoken=opaque%2Bcursor"
        session = FakeSession(
            [
                FakeResponse(429, {"error": "throttled"}, {"Retry-After": "0"}),
                FakeResponse(
                    200,
                    {
                        "value": [{"id": "one"}],
                        "@odata.nextLink": next_url,
                    },
                ),
                FakeResponse(200, {"value": [{"id": "two"}]}),
            ]
        )
        delays = []
        client = GraphClient(
            api_version="v1.0",
            credential=FakeCredential(),
            session=session,
            sleeper=delays.append,
        )

        values = client.get_collection("/items", params={"$top": 1}, headers={"Prefer": "return=minimal"})

        self.assertEqual(values, [{"id": "one"}, {"id": "two"}])
        self.assertEqual(len(session.calls), 3)
        self.assertEqual(delays, [0.0])
        self.assertNotIn("fixture-token", session.calls[0][2]["headers"]["Accept"])
        self.assertEqual(session.calls[2][1], next_url)
        self.assertIsNone(session.calls[2][2]["params"])
        self.assertEqual(session.calls[2][2]["headers"]["Prefer"], "return=minimal")
        self.assertFalse(session.calls[2][2]["allow_redirects"])

    def test_collection_rejects_malformed_later_page(self) -> None:
        for payload in ({}, {"value": None}, {"value": [None]}, [], ValueError("invalid JSON")):
            with self.subTest(payload=payload):
                session = FakeSession([
                    FakeResponse(200, {
                        "value": [{"id": "one"}],
                        "@odata.nextLink": "https://graph.microsoft.com/beta/items?cursor=next",
                    }),
                    FakeResponse(200, payload),
                ])
                client = GraphClient(credential=FakeCredential(), session=session)
                with self.assertRaises(GraphApiError):
                    client.get_collection("/items")
                self.assertEqual(len(session.calls), 2)

    def test_collection_accepts_explicit_empty_value(self) -> None:
        client = GraphClient(credential=FakeCredential(), session=FakeSession([FakeResponse(200, {"value": []})]))
        self.assertEqual(client.get_collection("/items"), [])

    def test_collection_rejects_invalid_links_before_dispatch(self) -> None:
        for link in (
            None,
            "https://graph.invalid/beta/items?cursor=next",
            "https://graph.microsoft.com/beta/other?cursor=next",
            "https://graph.microsoft.com:0/beta/items?cursor=next",
            "/beta/items?cursor=next",
        ):
            with self.subTest(link=link):
                session = FakeSession([FakeResponse(200, {"value": [], "@odata.nextLink": link})])
                client = GraphClient(credential=FakeCredential(), session=session)
                with self.assertRaisesRegex(GraphApiError, "invalid collection continuation"):
                    client.get_collection("/items")
                self.assertEqual(len(session.calls), 1)

    def test_collection_bounds_repeated_or_unending_pages(self) -> None:
        first = "https://graph.microsoft.com/beta/items?cursor=one"
        for next_link, limit, message in (
            (first, 3, "repeated a link"),
            ("https://graph.microsoft.com/beta/items?cursor=two", 2, "exceeded the page limit"),
        ):
            with self.subTest(message=message):
                session = FakeSession([
                    FakeResponse(200, {"value": [], "@odata.nextLink": first}),
                    FakeResponse(200, {"value": [], "@odata.nextLink": next_link}),
                ])
                client = GraphClient(credential=FakeCredential(), session=session)
                client._MAX_PAGES = limit
                with self.assertRaisesRegex(GraphApiError, message):
                    client.get_collection("/items")
                self.assertEqual(len(session.calls), 2)

    def test_collection_stops_on_later_redirect_or_denial_without_logging_cursor(self) -> None:
        for status in (302, 403):
            with self.subTest(status=status):
                denial = FakeResponse(status, {}, {"Location": "https://graph.invalid/"})
                denial.text = "provider-private-body"
                session = FakeSession([
                    FakeResponse(200, {
                        "value": [{"id": "one"}],
                        "@odata.nextLink": "https://graph.microsoft.com/beta/items?cursor=private-cursor",
                    }),
                    denial,
                ])
                client = GraphClient(credential=FakeCredential(), session=session)
                with self.assertRaises(GraphApiError) as error:
                    client.get_collection("/items")
                self.assertEqual(error.exception.status_code, status)
                self.assertNotIn("private-cursor", str(error.exception))
                self.assertNotIn("provider-private-body", str(error.exception))
                self.assertFalse(session.calls[1][2]["allow_redirects"])
                self.assertEqual(len(session.calls), 2)


if __name__ == "__main__":
    unittest.main()
