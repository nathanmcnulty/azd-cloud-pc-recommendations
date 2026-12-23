"""Small Microsoft Graph client with pagination and throttling handling."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import time
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

try:
    import requests
except ImportError:  # pragma: no cover - the deployed app declares requests
    requests = None  # type: ignore[assignment]

from .config import Settings


class GraphApiError(RuntimeError):
    """A Microsoft Graph request failed after retry handling."""

    def __init__(self, method: str, url: str, status_code: int, detail: str):
        self.method = method
        self.url = url.split("?", 1)[0]
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Graph {method} {self.url} returned HTTP {status_code}: {detail}")


@dataclass
class GraphSnapshot:
    """Data collected for one monitor run."""

    cloud_pcs: list[dict[str, Any]] = field(default_factory=list)
    managed_devices: list[dict[str, Any]] = field(default_factory=list)
    recommendations: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class GraphClient:
    """Microsoft Graph REST client using an Entra credential."""

    _RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
    _MAX_PAGES = 1000

    def __init__(
        self,
        *,
        api_version: str = "beta",
        credential: Any | None = None,
        session: Any | None = None,
        max_retries: int = 4,
        timeout_seconds: int = 30,
        sleeper: Callable[[float], None] = time.sleep,
        base_url: str = "https://graph.microsoft.com",
    ) -> None:
        self.api_version = api_version
        self.credential = credential or self._new_default_credential()
        self.session = session or _new_requests_session()
        self.max_retries = max_retries
        self.timeout_seconds = timeout_seconds
        self.sleeper = sleeper
        self.base_url = base_url.rstrip("/")

    @staticmethod
    def _new_default_credential() -> Any:
        from azure.identity import DefaultAzureCredential

        return DefaultAzureCredential()

    def collect(self, settings: Settings) -> GraphSnapshot:
        """Collect Cloud PC, managed-device, and optional report data."""

        snapshot = GraphSnapshot()
        snapshot.cloud_pcs = self.get_cloud_pcs(
            page_size=settings.graph_page_size,
            api_version=settings.graph_api_version,
        )

        try:
            snapshot.managed_devices = self.get_managed_devices(
                page_size=settings.graph_page_size
            )
        except GraphApiError as exc:
            snapshot.warnings.append(
                "Managed-device collection failed; stale and compliance signals "
                f"were not complete ({exc.status_code})."
            )
            logging.warning("Managed-device collection failed: %s", exc)

        if settings.recommendations_enabled:
            try:
                snapshot.recommendations = self.get_recommendations(
                    page_size=settings.graph_page_size
                )
            except GraphApiError as exc:
                snapshot.warnings.append(
                    "Recommendation report collection failed; recommendation "
                    f"signals were not complete ({exc.status_code})."
                )
                logging.warning("Recommendation collection failed: %s", exc)

        return snapshot

    def get_cloud_pcs(
        self, *, page_size: int = 100, api_version: str | None = None
    ) -> list[dict[str, Any]]:
        if (api_version or self.api_version) == "v1.0":
            select = (
                "id,displayName,userPrincipalName,managedDeviceId,"
                "managedDeviceName,lastModifiedDateTime,provisionedDateTime,"
                "servicePlanId,servicePlanName,provisioningPolicyName,"
                "gracePeriodEndDateTime"
            )
        else:
            select = (
                "id,displayName,userPrincipalName,status,statusDetail,"
                "managedDeviceId,managedDeviceName,lastLoginResult,"
                "lastLogoffDateTime,lastModifiedDateTime,provisionedDateTime,"
                "servicePlanId,servicePlanName,provisioningPolicyName,"
                "gracePeriodEndDateTime,connectivityResult"
            )
        return self.get_collection(
            "/deviceManagement/virtualEndpoint/cloudPCs",
            api_version=api_version,
            params={"$select": select, "$top": str(page_size)},
            headers={"Prefer": "include-unknown-enum-members"},
            require_id=True,
        )

    def get_managed_devices(self, *, page_size: int = 100) -> list[dict[str, Any]]:
        return self.get_collection(
            "/deviceManagement/managedDevices",
            api_version="v1.0",
            params={
                "$select": (
                    "id,deviceName,lastSyncDateTime,complianceState,"
                    "managementState,azureADDeviceId,userPrincipalName"
                ),
                "$top": str(page_size),
            },
            require_id=True,
        )

    def get_recommendations(self, *, page_size: int = 100) -> list[dict[str, Any]]:
        if not 1 <= page_size <= 999:
            raise ValueError("Recommendation page size must be between 1 and 999.")
        path = (
            "/deviceManagement/virtualEndpoint/report/"
            "retrieveCloudPcRecommendationReports"
        )
        url = self._url(path, "v1.0")
        rows: list[dict[str, Any]] = []
        seen_pages: set[str] = set()
        total_rows: int | None = None
        for _ in range(self._MAX_PAGES):
            response = self.post_json(
                path,
                api_version="v1.0",
                body={
                    "reportType": "cloudPcUsageCategoryReport",
                    "filter": "",
                    "select": [
                        "CloudPcId",
                        "ManagedDeviceName",
                        "UserPrincipalName",
                        "ServicePlanId",
                        "ServicePlanName",
                        "UsageInsight",
                        "RecommendedPlanId",
                        "RecommendedPlanName",
                    ],
                    "search": "",
                    "skip": len(rows),
                    "top": page_size,
                },
            )
            try:
                page_rows = parse_report_payload(response)
            except ValueError as exc:
                raise GraphApiError("POST", url, 200, str(exc)) from None
            for row in page_rows:
                identifiers = [value for key, value in row.items() if key.casefold() == "cloudpcid"]
                if not identifiers or any(
                    not _valid_join_id(value) or value != identifiers[0] for value in identifiers
                ):
                    raise GraphApiError("POST", url, 200, "report row lacked a valid Cloud PC ID")
            if "TotalRowCount" in response:
                page_total = response["TotalRowCount"]
                if type(page_total) is not int or page_total < 0 or (
                    total_rows is not None and page_total != total_rows
                ):
                    raise GraphApiError("POST", url, 200, "report row count was invalid or changed")
                total_rows = page_total
            if len(page_rows) > page_size:
                raise GraphApiError("POST", url, 200, "report page exceeded requested size")
            if page_rows:
                signature = json.dumps(page_rows, sort_keys=True, default=str)
                if signature in seen_pages:
                    raise GraphApiError("POST", url, 200, "report pagination repeated a page")
                seen_pages.add(signature)
            rows.extend(page_rows)
            if total_rows is not None:
                if len(rows) == total_rows:
                    return rows
                if len(rows) > total_rows or not page_rows:
                    raise GraphApiError("POST", url, 200, "report did not match its declared row count")
            elif len(page_rows) < page_size:
                return rows
        raise GraphApiError("POST", url, 200, "report pagination exceeded the page limit")

    def get_collection(
        self,
        path: str,
        *,
        api_version: str | None = None,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        require_id: bool = False,
    ) -> list[dict[str, Any]]:
        url = self._url(path, api_version)
        collection_url = url
        items: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for page in range(self._MAX_PAGES):
            if url in seen_urls:
                raise GraphApiError("GET", collection_url, 200, "collection pagination repeated a link")
            seen_urls.add(url)
            response = self._request(
                "GET",
                url,
                params=params if page == 0 else None,
                headers=headers,
            )
            try:
                payload = response.json()
            except ValueError:
                raise GraphApiError("GET", collection_url, response.status_code, "response was not JSON") from None
            if not isinstance(payload, dict) or "error" in payload or not isinstance(payload.get("value"), list):
                raise GraphApiError("GET", collection_url, response.status_code, "collection value was not an array")
            if any(not isinstance(item, dict) for item in payload["value"]):
                raise GraphApiError("GET", collection_url, response.status_code, "collection contained malformed rows")
            if require_id and any(not _valid_join_id(item.get("id")) for item in payload["value"]):
                raise GraphApiError("GET", collection_url, response.status_code, "collection row lacked a valid ID")
            items.extend(payload["value"])
            if "@odata.nextLink" not in payload:
                return items
            next_link = payload["@odata.nextLink"]
            if not _matches_collection(next_link, collection_url):
                raise GraphApiError("GET", collection_url, response.status_code, "invalid collection continuation")
            url = next_link
        raise GraphApiError("GET", collection_url, 200, "collection pagination exceeded the page limit")

    def post_json(
        self,
        path: str,
        *,
        api_version: str | None = None,
        body: Mapping[str, Any],
    ) -> Any:
        response = self._request(
            "POST",
            self._url(path, api_version),
            json=body,
            headers={"Content-Type": "application/json"},
        )
        try:
            return response.json()
        except ValueError as exc:
            raise GraphApiError(
                "POST", self._url(path, api_version), response.status_code, "response was not JSON"
            ) from exc

    def _url(self, path: str, api_version: str | None) -> str:
        version = api_version or self.api_version
        normalized_path = path if path.startswith("/") else f"/{path}"
        return f"{self.base_url}/{version}{normalized_path}"

    def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        supplied_headers = dict(kwargs.pop("headers", {}) or {})
        supplied_headers.setdefault("Accept", "application/json")
        for attempt in range(self.max_retries + 1):
            token = self.credential.get_token(
                "https://graph.microsoft.com/.default"
            ).token
            headers = dict(supplied_headers)
            headers["Authorization"] = f"Bearer {token}"
            response = self.session.request(
                method,
                url,
                headers=headers,
                timeout=self.timeout_seconds,
                allow_redirects=False,
                **kwargs,
            )
            if response.status_code not in self._RETRYABLE_STATUS_CODES:
                if not 200 <= response.status_code < 300:
                    raise GraphApiError(method, url, response.status_code, "request failed")
                return response

            if attempt >= self.max_retries:
                raise GraphApiError(method, url, response.status_code, "retry limit reached")

            retry_after = _retry_after_seconds(response.headers.get("Retry-After"))
            delay = retry_after if retry_after is not None else min(60.0, 2**attempt)
            logging.warning(
                "Graph request %s %s returned %s; retrying in %.1fs.",
                method,
                url.split("?", 1)[0],
                response.status_code,
                delay,
            )
            self.sleeper(delay)

        raise AssertionError("unreachable")


def _valid_join_id(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def _matches_collection(link: Any, collection_url: str) -> bool:
    if not isinstance(link, str) or not link or any(ord(char) <= 32 for char in link):
        return False
    try:
        current = urlsplit(collection_url)
        target = urlsplit(link)
        return (
            target.scheme == current.scheme == "https"
            and target.hostname == current.hostname
            and target.hostname is not None
            and (443 if target.port is None else target.port)
            == (443 if current.port is None else current.port)
            and target.username is None
            and target.password is None
            and not target.fragment
            and target.path.rstrip("/").casefold() == current.path.rstrip("/").casefold()
        )
    except ValueError:
        return False


def parse_report_payload(payload: Any) -> list[dict[str, Any]]:
    """Convert the Graph report stream-shaped JSON into ordinary rows."""

    if not isinstance(payload, dict) or "error" in payload:
        raise ValueError("report response was not a valid object")
    if "value" in payload:
        if not isinstance(payload["value"], list):
            raise ValueError("report page was not an array")
        if any(not isinstance(item, dict) for item in payload["value"]):
            raise ValueError("report page contained malformed rows")
        return payload["value"]

    schema = payload.get("Schema", payload.get("schema"))
    values = payload.get("Values", payload.get("values"))
    if not isinstance(schema, list) or not isinstance(values, list):
        raise ValueError("report schema or page was not an array")
    columns = []
    for item in schema:
        column = item.get("Column", item.get("column")) if isinstance(item, dict) else None
        if not isinstance(column, str) or not column.strip():
            raise ValueError("report schema contained an invalid column")
        columns.append(column)
    if len({column.casefold() for column in columns}) != len(columns):
        raise ValueError("report schema contained duplicate columns")
    rows: list[dict[str, Any]] = []
    for value_row in values:
        if not columns or not isinstance(value_row, list) or len(value_row) != len(columns):
            raise ValueError("report page contained malformed rows")
        rows.append(dict(zip(columns, value_row)))
    return rows


def _retry_after_seconds(raw: Any) -> float | None:
    try:
        value = float(str(raw))
    except (TypeError, ValueError):
        return None
    return max(0.0, min(value, 300.0))


def _new_requests_session() -> Any:
    if requests is None:
        raise RuntimeError(
            "The requests package is required for live Graph collection. "
            "Install src/cloud-pc-monitor/requirements.txt."
        )
    return requests.Session()
