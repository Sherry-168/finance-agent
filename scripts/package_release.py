"""Create a source ZIP from a clean Git commit, excluding local secrets and data."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    status = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=ROOT)
    if status.strip():
        raise SystemExit("Commit or separate pending source changes before packaging.")
    subprocess.run([sys.executable, str(ROOT / "scripts/check_repository.py")], cwd=ROOT, check=True)
    commit = subprocess.check_output(["git", "rev-parse", "--short=12", "HEAD"], cwd=ROOT, text=True).strip()
    args.output.mkdir(parents=True, exist_ok=True)
    archive = args.output.resolve() / f"finance-agent-{commit}.zip"
    subprocess.run(["git", "archive", "--format=zip", "--prefix=finance-agent/",
                    f"--output={archive}", "HEAD"], cwd=ROOT, check=True)
    with ZipFile(archive) as bundle:
        assert not any(name.endswith((".db", ".env")) or "/.venv/" in name for name in bundle.namelist())
    print(archive)


if __name__ == "__main__":
    main()
