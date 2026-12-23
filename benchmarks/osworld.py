"""Check local OSWorld 2.1 inputs without importing tasks or launching a VM."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

RELEASE = "osworld-v2.1"
REPO = "xlang-ai/OSWorld-V2"
PIN = "978686683bdf9f946703c1d316cbbd29c0e3ea97396e48d940ee92c597806ecf"


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def manifest(root, name, expected):
    path = root / name
    if not path.exists():
        route = f"repos/{REPO}/contents/benchmark_releases/{name}?ref={RELEASE}"
        data = subprocess.check_output(["gh","api",route,"-H","Accept: application/vnd.github.raw+json"])
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Unexpected upstream digest for {name}")
        with path.open("xb") as output:
            output.write(data)
    if digest(path) != expected:
        raise ValueError(f"Unverified release manifest {name}")
    return json.loads(path.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("target/osworld"))
    parser.add_argument("--tasks", type=Path, help="Directory containing the authorized task_*.py files")
    parser.add_argument("--vm", type=Path, help="Pinned Ubuntu VM archive")
    parser.add_argument("--assets", type=Path, help="Local gated asset snapshot")
    parser.add_argument("--web", type=Path, help="Local OSWorld-web checkout")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    release = manifest(args.cache, RELEASE + ".json", PIN)
    hashes = release["task_hash_manifest"]
    files = manifest(args.cache, Path(hashes["path"]).name, hashes["sha256"].split(":")[1])["files"]
    if len(files) != hashes["task_count"] or hashes["source_revision"] != release["tasks"]["commit"]:
        raise ValueError("Inconsistent upstream task set")
    matched = 0
    if args.tasks:
        for name, entry in files.items():
            path = args.tasks / name
            if (path.is_file() and not path.is_symlink() and path.stat().st_size == entry["size"]
                    and digest(path) == entry["sha256"]):
                matched += 1
    docker = release["provider_images"]["docker"]["ubuntu"]
    vm_verified = bool(args.vm and args.vm.is_file() and args.vm.stat().st_size == docker["artifact_size"]
                       and "sha256:" + digest(args.vm) == docker["artifact_sha256"])
    web = False
    if args.web and args.web.is_dir():
        try:
            result = subprocess.run(
                ["git", "-C", str(args.web), "rev-parse", "--show-toplevel", "HEAD"],
                capture_output=True, text=True, timeout=10, check=True,
            )
            top, head = result.stdout.splitlines()
            web = Path(top).resolve() == args.web.resolve() and head == release["website_code"]["commit"]
        except (OSError, ValueError, subprocess.SubprocessError):
            web = False
    summary = dict(release=RELEASE, task_count=len(files), task_files_verified=matched,
                   vm_verified=vm_verified, runtime_image=docker["runtime_image"],
                   web_revision_matches=web, assets_present=bool(args.assets and args.assets.is_dir()
                                                                and any(args.assets.iterdir())),
                   required_assets=release["assets"]["commit"], official_run=False)
    print(json.dumps(summary, indent=2))
    return 0 if (matched == len(files) and vm_verified and web and summary["assets_present"]) else 2


if __name__ == "__main__":
    sys.exit(main())
