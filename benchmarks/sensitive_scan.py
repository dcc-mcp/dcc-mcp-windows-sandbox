"""Check text evidence before packaging. Never print matched content or filenames."""
import argparse
import json
import os
import re
from pathlib import Path

PATTERNS = [
    re.compile(r"(?i)\bbearer\s+\S+|\b(?:api[_-]?key|secret|access[_-]?token|refresh[_-]?token|token|password|authorization|cookie|set-cookie|client[_-]?secret)\b[\"']?\s*[:=]"),
    re.compile(r"(?i)(?:[A-Z]:[\\/]+Users[\\/]+|/(?:home|Users)/[A-Za-z0-9_.-]+)"),
    re.compile(r"(?i)[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}"),
    re.compile(r"(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
MEDIA = {".mp4", ".blend", ".png", ".jpg", ".jpeg", ".webp"}


def sensitive(text):
    return any(p.search(text) for p in PATTERNS)


def indirect(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def scan(root):
    def fail(_):
        raise ValueError("Unreadable evidence directory")

    if indirect(root) or not root.is_dir():
        raise ValueError("Expected a real evidence directory")
    checked = 0
    for base, dirs, files in os.walk(root, onerror=fail):
        for name in dirs + files:
            if sensitive(name) or indirect(Path(base, name)):
                raise ValueError("Unsafe artifact name or link")
        for name in files:
            path = Path(base, name)
            if not path.is_file() or path.suffix.lower() == ".zip":
                raise ValueError("Scan unpacked, regular files only")
            if path.suffix.lower() in MEDIA:
                continue
            text = path.read_text(encoding="utf-8-sig")
            if sensitive(text):
                raise ValueError("Sensitive-looking text in evidence")
            if path.suffix.lower() in {".json", ".jsonl"}:
                rows = text.splitlines() if path.suffix.lower() == ".jsonl" else [text]
                for row in rows:
                    if sensitive(json.dumps(json.loads(row), ensure_ascii=False)):
                        raise ValueError("Sensitive-looking JSON in evidence")
            checked += 1
    if not checked:
        raise ValueError("No text evidence found")
    return checked


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    try:
        count = scan(parser.parse_args().root)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Text scan refused evidence ({type(exc).__name__})") from None
    print(f"Checked {count} text files. Review media separately.")


if __name__ == "__main__":
    main()
