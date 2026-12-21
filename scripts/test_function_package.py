"""Validate the actual azd source archive with synthetic developer files."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile


REPOSITORY = Path(__file__).resolve().parents[1]
PROJECT = Path("src/cloud-pc-monitor")
LOCAL_FILES = (
    ".env",
    ".env.local",
    ".pytest_cache/local-fixture",
    ".python_packages/lib/site-packages/local_fixture.py",
    ".venv/local-fixture",
    "venv/local-fixture",
    "__pycache__/local_fixture.pyc",
    "local.settings.json",
    "tests/local-fixture.py",
)
REQUIRED_FILES = ("function_app.py", "host.json", "requirements.txt", "cloudpc_monitor/service.py")


def main():
    azd = shutil.which("azd")
    if azd is None:
        raise SystemExit("azd is required for the source packaging test.")

    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "azure.yaml", PROJECT.as_posix()], cwd=REPOSITORY
    ).decode().split("\0")
    with tempfile.TemporaryDirectory(prefix="cloud-pc-source-package-") as directory:
        root = Path(directory)
        fixture = root / "template"
        for name in filter(None, tracked):
            destination = fixture / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPOSITORY / name, destination)

        source = fixture / PROJECT
        for name in LOCAL_FILES:
            destination = source / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text("synthetic local-only fixture\n", encoding="utf-8")

        environment = {
            **os.environ,
            "AZD_CONFIG_DIR": str(root / "azd"),
            "AZURE_CONFIG_DIR": str(root / "az"),
            "AZURE_DEV_COLLECT_TELEMETRY": "no",
            "AZURE_CORE_COLLECT_TELEMETRY": "no",
            "AZD_SKIP_VERSION_CHECK": "true",
        }
        archive_path = root / "monitor.zip"
        subprocess.run([azd, "env", "new", "packaging-test", "--no-prompt"], cwd=fixture, env=environment, check=True)
        subprocess.run(
            [azd, "package", "monitor", "--environment", "packaging-test", "--no-prompt",
             "--output-path", str(archive_path)],
            cwd=fixture, env=environment, check=True,
        )

        with zipfile.ZipFile(archive_path) as archive:
            names = set(archive.namelist())
            unexpected = names.intersection((*LOCAL_FILES, "local.settings.json.example"))
            if unexpected:
                raise SystemExit(f"Local-only files found in the source package: {sorted(unexpected)}")
            for name in REQUIRED_FILES:
                if name not in names or archive.read(name) != (source / name).read_bytes():
                    raise SystemExit(f"Missing or changed runtime file in the source package: {name}")

    print("Azure Functions source package contains the runtime inputs and excludes local-only fixtures.")


if __name__ == "__main__":
    main()
