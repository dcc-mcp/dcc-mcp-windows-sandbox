"""A closed-loop CV controller in the isolated guest, with independently timed Blender receipts."""

import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from engines import connect
from vision import decode, locate, progress, FeedbackClock

ROOT = Path("/tmp/result")
EVENTS = ROOT / "events.jsonl"
clock = time.monotonic_ns


def ms(t):
    return round((clock() - t) / 1e6, 3)


def check(b):
    if not Path("/run/.containerenv").exists() or os.listdir("/sys/class/net") != [
        "lo"
    ]:
        raise RuntimeError("Expected isolated guest")
    if (
        Path("/tmp/run.id").read_text() != b["trial"]
        or os.getenv("DISPLAY") != ":91"
        or int(Path("/tmp/blender.pid").read_text()) != b["pid"]
        or b["bounds"] != dict(x=0, y=19, width=1440, height=881)
    ):
        raise RuntimeError("Binding changed")
    for file, key in [
        ("plan.json", "plan_hash"),
        ("panel.py", "panel_hash"),
        ("candidate.py", "builder_hash"),
    ]:
        if hashlib.sha256((Path("/tmp") / file).read_bytes()).hexdigest() != b[key]:
            raise RuntimeError("Trial inputs changed")
    if "WAYLAND_DISPLAY" in os.environ:
        raise RuntimeError("X11 required")
    sources = json.loads(
        subprocess.check_output(["stagecut", "record", "--list", "--json"])
    )
    if not any(
        s["kind"] == "window"
        and int(s["id"]) == b["hwnd"]
        and "fixture.blend" in s["name"]
        for s in sources["sources"]
    ):
        raise RuntimeError("Missing exact StageCut target")
    rows = EVENTS.read_text().splitlines()
    if len(rows) != 1 or not json.loads(rows[0])["empty"]:
        raise ValueError("Expected a fresh empty workspace")
    return json.loads(rows[0])


def fresh(sensor):
    meta = sensor.call("snapshot", activate_before=False)["structuredContent"]
    obs = meta.get("observation", meta)
    proof = obs["capture_provenance"]
    if proof.get("focus_window") != sensor.binding["hwnd"] or proof.get(
        "whole_desktop_capture"
    ):
        raise RuntimeError("Focus changed")
    sensor.observation = obs.get("observation_id") or meta["observation_id"]
    return decode(sensor.frame)


def deadline(*_):
    raise TimeoutError("No acknowledgement, execution uncertain")


def finalize(report, rec, driver, sensor, inspect):
    try:
        if rec:
            report["recorded"] = False
            try:
                time.sleep(1.4)
                if rec.poll() is not None:
                    raise RuntimeError("Recording ended before the final effect")
                rec.send_signal(signal.SIGINT)
                report["recorded"] = (
                    rec.wait(timeout=35) == 0
                    and (ROOT / "build.mp4").stat().st_size > 0
                )
                if not report["recorded"]:
                    raise RuntimeError("Recording missing or invalid")
            except Exception as exc:
                report["record_error"] = str(exc)[:220]
                if rec.poll() is None:
                    rec.kill()
                    rec.wait(timeout=5)
    finally:
        for worker in [driver] if sensor is driver else [driver, sensor]:
            if worker:
                try:
                    worker.close()
                except Exception as exc:
                    report["close_error"] = str(exc)[:220]
        if not inspect:
            (ROOT / "report.json").write_text(json.dumps(report, indent=2))


def assemble(b, inspect):
    initial = check(b)
    name = b["engine"]
    count = b["stage_count"]
    spec = json.loads(Path("/tmp/plan.json").read_text())
    report = dict(
        **b,
        model=spec["model"],
        inference_seconds=spec["inference_seconds"],
        settings=spec["settings"],
        actions=[],
        complete=False,
    )
    driver = sensor = rec = None
    if not inspect:
        (ROOT / "report.json").touch(exist_ok=False)
    try:
        if not inspect:
            rec = subprocess.Popen(
                [
                    "stagecut",
                    "record",
                    "--window",
                    str(b["hwnd"]),
                    "--fps",
                    "15",
                    "--duration-ms",
                    "145000",
                    "-o",
                    str(ROOT / "build.mp4"),
                    "--json",
                ],
                stdout=(ROOT / "stagecut.log").open("w"),
                stderr=(ROOT / "stagecut.err").open("w"),
            )
            time.sleep(1.15)
        start = clock()
        signal.signal(signal.SIGALRM, deadline)
        signal.alarm(30)
        native = name in ("dcc", "dcc-fixed", "dcc-roi")
        sensor = connect(name if native else "dcc", b)
        sensor.start()
        driver = sensor if native or inspect else connect(name, b)
        if driver is not sensor:
            driver.start()
        report["client_setup_ms"] = ms(start)
        frame = fresh(sensor)
        points = locate(frame, count)
        if progress(frame, points) != 0:
            raise RuntimeError("Palette isn't empty")
        report["first_frame_ms"] = ms(start)
        report["markers"] = points
        if inspect:
            frame.save(ROOT / "initial.png")
            print(points[:2], points[-1])
            return
        feedback = FeedbackClock()
        for i, (x, y) in enumerate(points):
            signal.alarm(22)
            if rec.poll() is not None:
                raise RuntimeError("Recording unavailable")
            step = dict(index=i, tool=initial["buttons"][i], ok=False)
            report["actions"].append(step)
            driver.costs = {}
            if name == "dcc-roi":
                driver.feedback_delay = feedback.delay_ms
                step["feedback_delay_ms"] = driver.feedback_delay
            tick = clock()
            driver.click(x + 42, y)
            step.update(ack_ms=ms(tick), parts=dict(driver.costs))
            reads = 0
            end = time.monotonic() + 4
            while True:
                if native and reads == 0 and sensor.frame:
                    frame = decode(sensor.frame)
                else:
                    if name == "dcc-roi":
                        time.sleep(feedback.poll_interval(reads))
                    frame = fresh(sensor)
                reads += 1
                completed = progress(frame, points)
                if completed == i + 1:
                    break
                if completed != i or time.monotonic() >= end:
                    raise RuntimeError(f"Step {i} not visible. Not replaying input")
            visual = ms(tick)
            row = json.loads(EVENTS.read_text().splitlines()[-1])
            if (
                row.get("step") != i
                or row.get("name") != step["tool"]
                or not tick <= row["pressed_ns"] <= row["finished_ns"] <= clock()
            ):
                raise RuntimeError("No matching Blender completion")
            feedback.observed(visual)
            step.update(
                ok=True,
                reads=reads,
                visible_ms=visual,
                press_ms=round((row["pressed_ns"] - tick) / 1e6, 3),
                geometry_ms=round((row["finished_ns"] - row["pressed_ns"]) / 1e6, 3),
                object_count=row["after"],
            )
            if i == 0:
                report["first_action_ms"] = ms(start)
        report["feedback_profile"] = (
            "adaptive_window" if name == "dcc-roi" else "full_window"
        )
        report["sensor_bytes"] = sensor.bytes_received
        report["assembly_ms"] = ms(start)
        report["complete"] = (ROOT / "candidate.blend").stat().st_size > 0
        frame.save(ROOT / "final.png")
    except Exception as exc:
        report["error"] = str(exc)[:490]
        raise
    finally:
        signal.alarm(0)
        finalize(report, rec, driver, sensor, inspect)
    if not report["complete"] or not report["recorded"] or report.get("close_error"):
        raise RuntimeError("Incomplete trial")
    print(name, report["assembly_ms"], len(report["actions"]))


if __name__ == "__main__":
    assemble(json.loads(sys.argv[1]), sys.argv[2] == "inspect")
