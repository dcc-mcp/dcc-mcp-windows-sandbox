"""Fixed UI trace on the reviewed Blender 5.1.1 X11 layout. Run only inside the guest."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from engines import connect

ROOT = Path("/tmp/result")
EVENTS = ROOT / "events.jsonl"
TRACE = [("builtin.move", 182), ("builtin.rotate", 220), ("builtin.scale", 256),
         ("builtin.select_box", 108)] * 3


def timeout(*_):
    raise TimeoutError("No acknowledgement within action budget")


def last():
    if EVENTS.exists():
        rows = EVENTS.read_text().splitlines()
        if rows:
            return json.loads(rows[-1])
    return {}


def verify_guest(b):
    if not Path("/run/.containerenv").exists() or os.listdir("/sys/class/net") != ["lo"]:
        raise RuntimeError("Expected a disconnected Podman guest")
    if os.environ.get("DISPLAY") != ":91" or int(Path("/tmp/blender.pid").read_text()) != b["pid"]:
        raise RuntimeError("Display or process mismatch")
    if b["bounds"] not in (dict(x=1,y=20,width=1438,height=879),dict(x=0,y=19,width=1440,height=881)):
        raise RuntimeError("Unreviewed Blender layout")
    sources = json.loads(subprocess.check_output(["stagecut","record","--list","--json"]))
    if not any(s["kind"]=="window" and int(s["id"]) == b["hwnd"] and "fixture.blend" in s["name"]
               for s in sources["sources"]):
        raise RuntimeError("StageCut cannot capture the exact Blender window")


def run(b, name, seconds):
    verify_guest(b)
    Path("/tmp/bound").touch()
    for _ in range(150):
        if last():
            break
        time.sleep(.02)
    initial = last()
    if initial.get("tool") not in ("builtin.select_box","builtin.move") or initial["mode"] != "OBJECT":
        raise RuntimeError(f"Wrong initial state: {last()}")
    label = sys.argv[4] if len(sys.argv)>4 else name
    if not label.isalnum():
        raise ValueError("Invalid run name")
    path = ROOT / f"{label}.json"
    if path.exists():
        raise RuntimeError("Use a new trial identity")
    report = dict(engine=name, initial_tool=initial["tool"], scene=b["scene"], trial=b["trial"], planned=len(TRACE), steps=[])
    with (ROOT/f"{label}.record").open("w") as log:
        recorder = subprocess.Popen(["stagecut","record","--window",str(b["hwnd"]),"--fps","15",
                                     "--duration-ms",str(seconds*1000),"-o",str(ROOT/f"{label}.mp4"),"--json"],
                                     stdout=log)
    client = None
    covered = False
    try:
        time.sleep(1.1)
        if recorder.poll() is not None:
            raise RuntimeError("Recorder unavailable")
        signal.signal(signal.SIGALRM, timeout)
        signal.alarm(20)
        origin = time.monotonic_ns()
        client = connect(name, b)
        client.start()
        report["connect_ms"] = round((time.monotonic_ns()-origin)/1e6, 3)
        if last() != initial:
            raise RuntimeError("Initial tool changed during startup")
        trace = TRACE if initial["tool"] == "builtin.select_box" else TRACE[1:]+TRACE[:1]
        for index,(tool,y) in enumerate(trace):
            if recorder.poll() is not None:
                raise RuntimeError("Recording ended before next action")
            covered = False
            signal.alarm(15)
            step = dict(index=index, tool=tool, ok=False)
            report["steps"].append(step)
            client.costs = {}
            start = time.monotonic_ns()
            info = client.click(31, y)
            ack = time.monotonic_ns()
            step.update(ack_ms=round((ack-start)/1e6,3), parts=client.costs, info=info)
            deadline = time.monotonic()+1.5
            while time.monotonic() < deadline:
                e = last()
                if e.get("ns",0) > start:
                    break
                time.sleep(.003)
            if e.get("ns",0) <= start or e.get("tool") != tool:
                raise RuntimeError(f"Unexpected Blender event: {e}")
            end = time.monotonic_ns()
            covered = recorder.poll() is None
            if not covered:
                raise RuntimeError("Recording ended before final confirmation")
            step.update(ok=True, effect_ms=round((e["ns"]-start)/1e6,3),
                        loop_ms=round((end-start)/1e6,3))
            if index == 0:
                report["first_ms"] = round((end-origin)/1e6,3)
            # Keep the visible result reviewable. Pacing is outside the timed loop.
            time.sleep(.26)
    except Exception as exc:
        report["error"] = str(exc)[:600]
    finally:
        signal.alarm(0)
        # An exit during teardown cannot invalidate a confirmed final frame.
        covered = covered or recorder.poll() is None
        if client:
            try:
                client.close()
            except Exception as exc:
                report["cleanup_error"] = str(exc)[:300]
        report["recorded"] = False
        try:
            report["recorded"] = recorder.wait(timeout=seconds+10) == 0 and covered
            if not report["recorded"]:
                raise RuntimeError("Incomplete recording")
        except Exception as exc:
            report["record_error"] = str(exc)[:250]
            if recorder.poll() is None:
                recorder.kill()
                recorder.wait(timeout=5)
        finally:
            path.write_text(json.dumps(report, indent=2))
    if report.get("error") or report.get("cleanup_error") or not report["recorded"]:
        raise SystemExit(report.get("error") or "Check the recording and cleanup receipt")


if __name__ == "__main__":
    run(json.loads(sys.argv[1]), sys.argv[2], int(sys.argv[3]))
