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
    def test_upload_uses_the_verified_archive_and_optional_attested_notice(self):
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
        notice_attestation = workflow.index("      - name: Attest solution update notice")
        self.assertLess(notice_attestation, upload)
        notice_output = "${{ steps.update_notice.outputs.path }}"
        self.assertIn(f"subject-path: {notice_output}", workflow[notice_attestation:upload])
        self.assertIn(f"path: |\n            {BUNDLE_OUTPUT}\n            {notice_output}", workflow[upload:])

    def test_verifier_requires_exact_provenance_and_propagates_refusal(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("      - name: Verify source provenance\n", workflow)
        block = workflow.split("      - name: Verify source provenance\n", 1)[1]
        block = block.split("      - name:", 1)[0]
        match = re.search(r"(?m)^        run: \|\n((?:          [^\n]*\n)+)", block)
        self.assertIsNotNone(match)
        # Shadow the CLI in Bash itself so the verifier fixture works without
        # Unix executable permissions or a temporary PATH on Windows.
        stub = r'''gh() {
    printf '%s\0' "$@" > "$CALL_LOG"
    return "$VERIFY_STATUS"
}
'''
        script = stub + textwrap.dedent(match[1])
        bash = "bash"
        if os.name == "nt":
            # Git for Windows ships Bash beside its own cmd and mingw64 trees.
            # The Windows system Bash launcher may resolve to WSL instead.
            git_exec_path = subprocess.check_output(["git", "--exec-path"], text=True).strip()
            bash = str(Path(git_exec_path).parents[2] / "bin" / "bash.exe")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            archive = root / "source archive.tar.gz"
            bundle = root / "attestation.json"
            archive.write_text("synthetic archive", encoding="utf-8")
            bundle.write_text("synthetic attestation", encoding="utf-8")
            log = root / "call.log"
            repository = "example/cloud-pc"
            commit = "a" * 40
            ref = "refs/tags/v1.2.3"
            env = {
                key: os.environ[key]
                for key in ("PATH", "SystemRoot", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
                if key in os.environ
            }
            env.update({
                "GITHUB_REPOSITORY": repository,
                "GITHUB_REF": ref,
                "VERIFIED_COMMIT": commit,
                "ARCHIVE": archive.as_posix(),
                "ATTESTATION_BUNDLE": bundle.as_posix(),
                "CALL_LOG": log.as_posix(),
                "VERIFY_STATUS": "0",
            })

            def run_verifier():
                return subprocess.run(
                    [bash, "--noprofile", "--norc", "-c", script],
                    env=env, capture_output=True, text=True, check=False,
                )

            result = run_verifier()
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            self.assertEqual(log.read_bytes().decode().rstrip("\0").split("\0"), [
                "attestation", "verify", archive.as_posix(), "--bundle", bundle.as_posix(),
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
