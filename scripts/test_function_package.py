"""Validate the actual azd source archive with synthetic developer files."""

import os
from pathlib import Path
import shutil
import stat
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
    "cloudpc_monitor/.env.local",
    "cloudpc_monitor/__pycache__/local_fixture.pyc",
    "cloudpc_monitor/tests/local-fixture.py",
)
REQUIRED_FILES = ("function_app.py", "host.json", "requirements.txt", "cloudpc_monitor/service.py")


def main():
    azd = shutil.which("azd")
    if azd is None:
        raise SystemExit("azd is required for the source packaging test.")

    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "azure.yaml", "scripts/assert-source-package-modes.sh", PROJECT.as_posix()],
        cwd=REPOSITORY,
    ).decode().split("\0")
    with tempfile.TemporaryDirectory(prefix="cloud-pc-source-package-") as directory:
        root = Path(directory)
        fixture = root / "template"
        for name in filter(None, tracked):
            destination = fixture / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPOSITORY / name, destination)
            if os.name == "posix":
                destination.chmod(0o644)

        source = fixture / PROJECT
        for name in LOCAL_FILES:
            destination = source / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text("synthetic local-only fixture\n", encoding="utf-8")
            if os.name == "posix":
                destination.chmod(0o600)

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
        package = [azd, "package", "monitor", "--environment", "packaging-test", "--no-prompt",
                   "--output-path", str(archive_path)]
        if os.name == "posix":
            host = source / "host.json"
            for mode in (0o604, 0o640, 0o044):
                host.chmod(mode)
                result = subprocess.run(package, cwd=fixture, env=environment, capture_output=True, text=True)
                if (result.returncode == 0 or archive_path.exists()
                        or "Function source package input must be readable" not in result.stdout + result.stderr):
                    raise SystemExit(f"Expected the prepackage hook to reject host.json mode {mode:04o}:\n"
                                     f"{result.stdout}{result.stderr}")
                if stat.S_IMODE(host.stat().st_mode) != mode:
                    raise SystemExit("The prepackage hook changed the source file mode.")
                print(f"Prepackage hook rejected host.json mode {mode:04o} before creating an archive.")
            host.chmod(0o644)
        subprocess.run(package, cwd=fixture, env=environment, check=True)

        with zipfile.ZipFile(archive_path) as archive:
            names = set(archive.namelist())
            unexpected = names.intersection((*LOCAL_FILES, "local.settings.json.example"))
            if unexpected:
                raise SystemExit(f"Local-only files found in the source package: {sorted(unexpected)}")
            for name in REQUIRED_FILES:
                if name not in names or archive.read(name) != (source / name).read_bytes():
                    raise SystemExit(f"Missing or changed runtime file in the source package: {name}")
            if os.name == "posix":
                for entry in archive.infolist():
                    if not entry.is_dir() and (entry.external_attr >> 16) & 0o444 != 0o444:
                        raise SystemExit(f"Packaged file is not readable by all classes: {entry.filename}")

    print("Azure Functions source package contains the runtime inputs and excludes local-only fixtures.")


if __name__ == "__main__":
    main()
