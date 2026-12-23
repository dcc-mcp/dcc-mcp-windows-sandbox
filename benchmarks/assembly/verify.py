"""Reopen the saved UI result in another offline guest, then check the original video."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "rover"))
try:
    from run import guest
finally:
    sys.path.pop(0)
from plan import sha, validate


def verify_video(folder, r):
    video = folder / "build.mp4"
    digest = sha(video)
    rec = json.loads((folder / "stagecut.log").read_text())["capture"]
    if (
        not r.get("recorded")
        or rec["source"]["kind"] != "window"
        or int(rec["source"]["id"]) != r["hwnd"]
    ):
        raise ValueError("Wrong recording scope")
    points = r["markers"]
    width, height = 184, 480
    ox, oy = 64, 230
    if not points or any(
        not (ox <= x < ox + width and oy <= y < oy + height) for x, y in points
    ):
        raise ValueError("Palette is outside the recorded crop")
    size = width * height * 3
    frames = 0
    changes = []
    p = subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            str(video),
            "-vf",
            f"crop={width}:{height}:{ox}:{oy}",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ],
        stdout=subprocess.PIPE,
    )
    try:
        while True:
            raw = p.stdout.read(size)
            if not raw:
                break
            if len(raw) != size:
                raise ValueError("Incomplete frame")
            active = []
            for i, (x, y) in enumerate(points):
                pos = ((y - oy) * width + x - ox) * 3
                red, green, blue = raw[pos : pos + 3]
                if green > red + 61 and green > blue + 28:
                    active.append(i)
            if active != list(range(len(active))):
                raise ValueError("Non-prefix palette state")
            if not changes or changes[-1][0] != len(active):
                changes.append((len(active), frames))
            frames += 1
    finally:
        p.stdout.close()
        rc = p.wait()
    expected = [0] + [i + 1 for i, step in enumerate(r["actions"]) if step["ok"]]
    observed = [n for n, _ in changes]
    return dict(
        video_sha256=digest,
        trial=r["trial"],
        frames=frames,
        transitions=changes,
        matched=rc == 0 and observed == expected and sha(video) == digest,
        missing=sorted(set(expected) - set(observed)),
        fps=rec["fps"],
        duplicated=rec["duplicated_frames"],
    )


def verify(folder, reference, video_only):
    r = json.loads((folder / "report.json").read_text())
    b = json.loads((folder / "binding.json").read_text())
    if any(r[k] != v for k, v in b.items()) or sha(reference) != b["source"]:
        raise ValueError("Binding or reference mismatch")
    rows = [json.loads(s) for s in (folder / "events.jsonl").read_text().splitlines()]
    if not rows[0]["empty"] or rows[0]["trial"] != b["trial"]:
        raise ValueError("Wrong initial state")
    (folder / "visual.json").unlink(missing_ok=True)
    if not video_only:
        (folder / "verified.json").unlink(missing_ok=True)
    try:
        v = verify_video(folder, r)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        v = dict(
            trial=b["trial"], matched=False, video_sha256=None, error=type(exc).__name__
        )
    (folder / "visual.json").write_text(json.dumps(v, indent=2))
    print(folder.name, "video", v["matched"], "missing", v.get("missing"), flush=True)
    if not r["complete"] or video_only:
        if not v["matched"]:
            raise ValueError("Recording does not match this attempt")
        return
    n = b["stage_count"]
    if (
        len(rows) != n + 1
        or len(r["actions"]) != n
        or any(not s["ok"] for s in r["actions"])
    ):
        raise ValueError("Incomplete build")
    total = 0
    for i, step in enumerate(rows[1:]):
        if (
            step["step"] != i
            or step["before"] != total
            or step["name"] != rows[0]["buttons"][i]
            or step["name"] != r["actions"][i]["tool"]
            or (i < n - 1 and step["after"] <= total)
        ):
            raise ValueError("Invalid object progression")
        total = step["after"]
    settings = validate(json.loads((folder / "plan.json").read_text())["settings"])
    if sha(folder / "plan.json") != b["plan_hash"] or settings != r["settings"]:
        raise ValueError("Plan mismatch")
    elapsed = guest(
        b["image"],
        reference.resolve(),
        folder.resolve(),
        HERE.parent / "rover" / "audit.py",
        True,
        settings=settings,
    )
    audit = json.loads((folder / "audit.json").read_text())
    ok = (
        audit["trial"] == b["trial"]
        and audit["driver"] == b["engine"]
        and audit["planner"] == r["model"]
        and audit["assembly_steps"] == n - 1
        and json.loads(audit["decisions"]) == r["settings"]
        and audit["candidate_sha256"] == sha(folder / "candidate.blend")
        and all(audit["checks"].values())
    )
    final = dict(
        **audit,
        reopened=ok,
        reopen_and_render_s=elapsed,
        video_verified=v["matched"],
        video_sha256=v["video_sha256"],
    )
    (folder / "verified.json").write_text(json.dumps(final, indent=2))
    print(
        folder.name,
        "reopen",
        ok,
        "meshes",
        audit["mesh_objects"],
        "seconds",
        elapsed,
        flush=True,
    )
    if not ok:
        raise ValueError("Saved result does not match this trial")
    if not v["matched"]:
        raise ValueError("Recording does not match this attempt")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("reference", type=Path)
    p.add_argument("folders", nargs="+", type=Path)
    p.add_argument("--video-only", action="store_true")
    args = p.parse_args()
    failures = []
    for folder in args.folders:
        try:
            verify(folder, args.reference, args.video_only)
        except Exception as exc:
            failures.append((str(folder), str(exc)))
    if failures:
        raise SystemExit(str(failures))
