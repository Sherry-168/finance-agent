"""Check tracked release files and optionally historical commits without printing secrets."""
from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
CREDENTIAL = re.compile(rb"(?:sk-[A-Za-z0-9_.-]{20,}|app-[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9_]{20,})")
FORBIDDEN_PARTS = {".venv", "venv", "__pycache__", ".idea", ".vscode", "node_modules", ".pytest_cache"}
TEXT_SUFFIXES = {".py", ".md", ".txt", ".yml", ".yaml", ".json", ".toml", ".ini", ".css", ".html", ".example"}


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="Also scan all reachable historical blobs")
    args = parser.parse_args()
    failures = []
    names = git("ls-files", "-z").decode("utf-8").split("\0")
    for name in filter(None, names):
        path = PurePosixPath(name)
        if (set(path.parts) & FORBIDDEN_PARTS or path.name == ".env"
                or (path.name.startswith(".env.") and path.name != ".env.example")
                or path.suffix.lower() in {".db", ".sqlite", ".sqlite3", ".onnx", ".pt", ".pth"}
                or path.name.endswith((".db-wal", ".db-shm"))):
            failures.append(f"Forbidden release file: {name}")
        file = ROOT / name
        if not file.exists():  # A deletion is pending in the worktree.
            continue
        raw = file.read_bytes()
        if len(raw) > 10 * 1024 * 1024:
            failures.append(f"Large release file (>10 MiB): {name}")
        if CREDENTIAL.search(raw):
            failures.append(f"Possible credential: {name}")
        if path.suffix in TEXT_SUFFIXES:
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError:
                failures.append(f"Non-UTF-8 text: {name}")
    if args.history:
        objects = git("rev-list", "--objects", "--all").splitlines()
        # Only scan blobs. Report object IDs, never matching secret text.
        checked = 0
        for line in objects:
            oid = line.split(b" ", 1)[0].decode()
            if git("cat-file", "-t", oid).strip() != b"blob":
                continue
            if CREDENTIAL.search(git("cat-file", "blob", oid)):
                failures.append(f"Possible historical credential in blob {oid}")
            checked += 1
        print(f"Scanned {checked} historical blobs")
    for failure in failures:
        print(failure)
    print(f"Repository check: {'FAIL' if failures else 'PASS'}")
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
