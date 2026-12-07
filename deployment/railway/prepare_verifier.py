"""Stage only deployable source, excluding local spreadsheets and credentials."""
from pathlib import Path
import shutil
import sys

WORKSPACE = Path(__file__).resolve().parents[2]
STAGE = Path(__file__).resolve().parent / "stage" / "verifier"
SOURCE_FILES = ("app.py", "source_reader.py", "address_reader.py", "quality_scoring.py", "index.html", "__init__.py",
                "radar_core.py", "radar_providers.py", "radar_browser.py", "radar_service.py", "radar.js", "radar.css",
                "requirements-radar.txt", "scan_control.py", "audit_rules.py", "web_pages.py", "independent_search.py", "mailbox_bridge.py", "mailbox_personal.py",
                "search_settings.py", "settings.html", "settings.js", "ui.css", "ui.js", "workspaces.py")


def main():
    sys.path.insert(0, str(WORKSPACE))
    from deployment.radar.build_mailbox_package import build
    downloads = build()
    (STAGE / "source").mkdir(parents=True, exist_ok=True)
    for name in SOURCE_FILES:
        shutil.copy2(WORKSPACE / "salon_verifier" / name, STAGE / "source" / name)
    (STAGE / "source/downloads").mkdir(exist_ok=True)
    for path in downloads:
        shutil.copy2(path, STAGE / "source/downloads" / path.name)
    shutil.copy2(Path(__file__).with_name("Dockerfile.verifier"), STAGE / "Dockerfile")
    shutil.copy2(Path(__file__).with_name("verifier_server.py"), STAGE / "verifier_server.py")
    (STAGE / ".dockerignore").write_text("**/__pycache__/\n**/*.pyc\n*.sqlite3*\n*.csv\n*.xlsx\n.env*\n", encoding="utf-8")
    expected = {"Dockerfile", "verifier_server.py", ".dockerignore"} | {"source/" + name for name in SOURCE_FILES}
    expected.update("source/downloads/" + path.name for path in downloads)
    actual = {path.relative_to(STAGE).as_posix() for path in STAGE.rglob("*")
              if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"}
    if actual != expected:
        raise SystemExit(f"Unexpected files in deployment stage: {actual - expected}")
    print(f"Prepared {len(actual)} source files at {STAGE}")


if __name__ == "__main__":
    main()
