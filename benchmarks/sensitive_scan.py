"""Fail closed when benchmark artifacts contain common local secrets or paths."""
import argparse
import re
from pathlib import Path

PATTERNS = [
    re.compile(r"(?i)(bearer\s+[A-Za-z0-9._-]{12,}|api[_-]?key\s*[:=]|secret\s*[:=])"),
    re.compile(r"(?i)([A-Z]:\\Users\\|/home/[A-Za-z0-9_.-]+|/Users/[A-Za-z0-9_.-]+)"),
    re.compile(r"(?i)[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}"),
    # SHA-256 digests are evidence identifiers, not secrets. They remain in
    # manifests so a result can be reproduced without exposing a host path.
]
EXEMPT = {"SHA256SUMS.txt", "comparison.json"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    failures = []
    for path in args.root.rglob("*"):
        if not path.is_file() or path.name in EXEMPT:
            continue
        if path.suffix.lower() in {".mp4", ".blend", ".png", ".jpg", ".zip", ".py", ".ps1", ".mjs", ".rs", ".go"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(pattern.search(text) for pattern in PATTERNS):
            failures.append(str(path.relative_to(args.root)))
    if failures:
        raise SystemExit("Sensitive-looking content in " + ", ".join(sorted(failures)))
    print("Sensitive scan passed")


if __name__ == "__main__":
    main()
