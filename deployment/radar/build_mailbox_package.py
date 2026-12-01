"""Build explicit, credential-free helper downloads with a portable Windows runtime."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
from deployment.radar import start_mailbox_helper as helper

FILES = ("deployment/radar/start_mailbox_helper.py", "salon_verifier/__init__.py",
         "salon_verifier/radar_core.py", "salon_verifier/radar_providers.py", "salon_verifier/search_settings.py",
         "integrations/reacher/backend/backend_config.toml", "integrations/reacher/LICENSE.md")
README = """COMPUTER MAILBOX HELPER

Windows 10/11 x64: Extract this entire ZIP to a folder, then double-click
'Start helper.bat'. Python and the free Reacher backend are included.
No Railway account, shared API key, or project installation is needed.

1. Open the website > Opportunity Radar > Check emails on your computer.
2. Click Connect my computer. Enter that five-minute code in this helper.
3. Enter your sender email and a real SMTP hostname/domain you control.
4. Keep this terminal open. Complete a Radar scan on the website, then click
   Check emails on my computer. View results and export CSV in that same browser.

The helper checks outbound SMTP port 25 before connecting. If that fails, your
network does not currently allow these checks. A successful SMTP greeting does
not guarantee every mail provider will accept mailbox probes. Catch-all,
blocked and incomplete responses remain risky/unknown. No email body is sent.

Ctrl+C stops the helper. Run the launcher again to resume. 'Reconnect helper.bat'
connects this installation to a new browser code; disconnect the old connection
on the old browser first. Each browser has an independent helper credential and
email results. Spreadsheet selection and Radar scans on this platform are shared.
Clearing browser cookies loses access to that browser's connection and results.

Credentials stay in .runtime/mailbox-helper.private.json. Do not share that file
or your connected installation folder. Share the original downloaded ZIP.

Mac/Linux source package: Python 3.10+ and a compatible Reacher 0.11.10 native
binary are required. Set REACHER_BINARY to that binary's absolute path, then run
python3 deployment/radar/start_mailbox_helper.py --pair
The native binary is not included in the source ZIP. Build the pinned MIT source:
https://github.com/reacherhq/check-if-email-exists/tree/5fba96e451e987abd7a03ef89dd30df3cc9a0a18
using SQLX_OFFLINE=true cargo build --locked --release --bin reacher_backend.

Local diagnostics on Windows:
python\\python.exe deployment\\radar\\start_mailbox_helper.py --doctor
python\\python.exe deployment\\radar\\start_mailbox_helper.py --self-test

Reacher's MIT license and Python's license are included. Reacher source version:
5fba96e451e987abd7a03ef89dd30df3cc9a0a18 (0.11.10).
"""


def common_files(root):
    for name in FILES:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(WORKSPACE / name, target)
    (root / "README.txt").write_text(README, encoding="utf-8")
    (root / "Start helper.bat").write_text('@echo off\ncd /d "%~dp0"\n"python\\python.exe" deployment\\radar\\start_mailbox_helper.py\npause\n', encoding="ascii")
    (root / "Reconnect helper.bat").write_text('@echo off\ncd /d "%~dp0"\n"python\\python.exe" deployment\\radar\\start_mailbox_helper.py --pair\npause\n', encoding="ascii")


def python_runtime(root):
    home = Path(sys.base_prefix)
    target = root / "python"
    target.mkdir()
    for name in ("python.exe", "python3.dll", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copy2(home / name, target / name)
    dlls = target / "DLLs"
    dlls.mkdir()
    for source in (home / "DLLs").iterdir():
        if source.suffix.lower() in (".dll", ".pyd") and source.name not in ("tcl86t.dll", "tk86t.dll", "_tkinter.pyd"):
            shutil.copy2(source, dlls / source.name)
    with zipfile.ZipFile(target / "python312.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for source in (home / "Lib").rglob("*.py"):
            relative = source.relative_to(home / "Lib")
            if not any(part in ("site-packages", "__pycache__", "test", "tests", "tkinter", "idlelib", "ensurepip", "venv") for part in relative.parts):
                archive.write(source, relative.as_posix())
    (target / "python312._pth").write_text("python312.zip\nDLLs\n.\n..\n", encoding="ascii")


def archive_folder(root, target):
    temporary = target.with_suffix(".tmp")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(root).as_posix())
    temporary.replace(target)


def build():
    binary = helper.binary_path()
    if os.name != "nt" or sys.version_info[:2] != (3, 12) or not binary:
        raise RuntimeError("Build the Windows helper on Windows with Python 3.12 and the pinned Reacher binary available")
    downloads = WORKSPACE / "salon_verifier/downloads"
    downloads.mkdir(exist_ok=True)
    signature = hashlib.sha256()
    for name in (*FILES, "deployment/radar/build_mailbox_package.py"):
        signature.update((WORKSPACE / name).read_bytes())
    signature.update(str((binary.stat().st_size, binary.stat().st_mtime_ns, sys.version)).encode())
    stamp = downloads / "helper-build.json"
    targets = [downloads / ("mailbox-helper-" + kind + ".zip") for kind in ("source", "windows")]
    if stamp.exists() and all(p.exists() for p in targets) and json.loads(stamp.read_text()).get("signature") == signature.hexdigest():
        return targets
    build_root = WORKSPACE / "build"
    build_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="helper-package-", dir=build_root) as directory:
        root = Path(directory)
        common_files(root)
        archive_folder(root, targets[0])
        (root / "backend").mkdir()
        stripped = root / "backend/reacher_backend.exe"
        strip = shutil.which("strip.exe") or ("C:/mingw64/bin/strip.exe" if Path("C:/mingw64/bin/strip.exe").exists() else None)
        if not strip:
            raise RuntimeError("A strip tool is needed to remove the Reacher build's debug symbols before packaging")
        subprocess.run([strip, "--strip-debug", "-o", str(stripped), str(binary)], check=True, capture_output=True)
        python_runtime(root)
        archive_folder(root, targets[1])
    stamp.write_text(json.dumps({"signature": signature.hexdigest(), "sizes": {p.name: p.stat().st_size for p in targets}}, indent=2), encoding="utf-8")
    print("Prepared helper downloads: " + ", ".join(f"{p.name} ({p.stat().st_size // 1024 // 1024} MB)" for p in targets))
    return targets


if __name__ == "__main__":
    build()
