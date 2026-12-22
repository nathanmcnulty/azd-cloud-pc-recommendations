"""Offline contracts for the source archive attestation workflow."""

import os
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap
import unittest


WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/release-attestation.yml"
BUNDLE_OUTPUT = "${{ steps.bundle.outputs.path }}"


class ReleaseAttestationTests(unittest.TestCase):
    def test_upload_uses_the_archive_only_after_verification(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        attestation = workflow.index("      - name: Generate SLSA provenance attestation")
        self.assertIn("      - name: Verify source provenance", workflow)
        verification = workflow.index("      - name: Verify source provenance")
        upload = workflow.index("      - name: Upload verified source release bundle")
        self.assertLess(attestation, verification)
        self.assertLess(verification, upload)
        self.assertEqual(workflow.count("uses: actions/upload-artifact@"), 1)
        self.assertIn(f"subject-path: {BUNDLE_OUTPUT}", workflow[attestation:verification])
        self.assertIn(f"ARCHIVE: {BUNDLE_OUTPUT}", workflow[verification:upload])
        self.assertIn("ATTESTATION_BUNDLE: ${{ steps.attest.outputs.bundle-path }}", workflow[verification:upload])
        self.assertIn(f"path: {BUNDLE_OUTPUT}", workflow[upload:])

    def test_verifier_requires_exact_provenance_and_propagates_refusal(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("      - name: Verify source provenance\n", workflow)
        block = workflow.split("      - name: Verify source provenance\n", 1)[1]
        block = block.split("      - name:", 1)[0]
        match = re.search(r"(?m)^        run: \|\n((?:          [^\n]*\n)+)", block)
        self.assertIsNotNone(match)
        script = textwrap.dedent(match[1])

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            verifier = root / "gh"
            verifier.write_text(
                "#!/bin/bash\nprintf '%s\\0' \"$@\" > \"$CALL_LOG\"\nexit \"$VERIFY_STATUS\"\n",
                encoding="utf-8",
            )
            verifier.chmod(0o700)
            archive = root / "source archive.tar.gz"
            bundle = root / "attestation.json"
            archive.write_text("synthetic archive", encoding="utf-8")
            bundle.write_text("synthetic attestation", encoding="utf-8")
            log = root / "call.log"
            repository = "example/cloud-pc"
            commit = "a" * 40
            ref = "refs/tags/v1.2.3"
            env = {
                "PATH": str(root) + os.pathsep + os.defpath,
                "GITHUB_REPOSITORY": repository,
                "GITHUB_REF": ref,
                "VERIFIED_COMMIT": commit,
                "ARCHIVE": str(archive),
                "ATTESTATION_BUNDLE": str(bundle),
                "CALL_LOG": str(log),
                "VERIFY_STATUS": "0",
            }

            def run_verifier():
                return subprocess.run(
                    ["bash", "--noprofile", "--norc", "-c", script],
                    env=env, capture_output=True, text=True, check=False,
                )

            result = run_verifier()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(log.read_bytes().decode().rstrip("\0").split("\0"), [
                "attestation", "verify", str(archive), "--bundle", str(bundle),
                "--hostname", "github.com", "--repo", repository,
                "--signer-workflow", f"{repository}/.github/workflows/release-attestation.yml",
                "--signer-digest", commit, "--source-ref", ref, "--source-digest", commit,
                "--predicate-type", "https://slsa.dev/provenance/v1",
                "--cert-oidc-issuer", "https://token.actions.githubusercontent.com",
                "--deny-self-hosted-runners",
            ])

            env["VERIFY_STATUS"] = "7"
            self.assertEqual(run_verifier().returncode, 7)
            log.unlink()
            bundle.write_text("", encoding="utf-8")
            self.assertNotEqual(run_verifier().returncode, 0)
            self.assertFalse(log.exists())
