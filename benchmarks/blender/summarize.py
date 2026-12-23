"""Summarize application-confirmed transitions, not acknowledgement throughput."""
import argparse
import json
import math
from pathlib import Path
from statistics import median


def stats(values):
    if not values:
        return None
    return {"n":len(values), "p50":round(median(values), 2),
            "p95":round(sorted(values)[math.ceil(.95*len(values))-1], 2)}


def validate_trace(result, observed):
    initial = result.get("initial_tool", "builtin.select_box")
    expected = ["builtin.move", "builtin.rotate", "builtin.scale", "builtin.select_box"] * 3
    if initial == "builtin.move":
        expected = expected[1:] + expected[:1]
    elif initial != "builtin.select_box":
        raise ValueError("Unknown initial tool")
    steps = result["steps"]
    if [s["tool"] for s in steps] != expected[:len(steps)] or result["planned"] != len(expected):
        raise ValueError("Not a canonical trace")
    successes = [s for s in steps if s["ok"] is True]
    n = len(successes)
    if steps[:n] != successes or len(steps) > n + 1:
        raise ValueError("Non-prefix success")
    # A late event may corroborate the last attempt. Never promote it to a success.
    if observed not in ([initial] + expected[:n], [initial] + expected[:len(steps)]):
        raise ValueError("Mismatched Blender tool log")
    return successes, expected


def summarize(folder, name):
    result = json.loads((folder / (name + ".json")).read_text())
    binding = json.loads((folder / "binding.json").read_text())
    if any(result[k] != binding[k] for k in ("scene","trial")):
        raise ValueError("Wrong session evidence")
    if not result["recorded"] or not (folder / (name + ".mp4")).stat().st_size:
        raise ValueError("No continuous footage")
    events = [json.loads(row) for row in (folder/"events.jsonl").read_text().splitlines()]
    steps = result["steps"]
    successes, expected = validate_trace(result, [e["tool"] for e in events])
    warm = successes[1:]
    return {"engine":result["engine"], "attempted":len(steps), "verified":len(successes),
            "unattempted":len(expected)-len(steps), "complete":len(successes)==len(expected) and not (result.get("error") or result.get("cleanup_error")),
            "first_ms":result.get("first_ms"),
            "warm_ms":stats([s["loop_ms"] for s in warm]),
            "ack_ms":stats([s["ack_ms"] for s in warm]),
            "effect_ms":stats([s["effect_ms"] for s in warm]),
            "error":result.get("error") or result.get("cleanup_error")}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports",type=Path,nargs="+")
    args=parser.parse_args()
    common=None
    rows=[]
    for path in args.reports:
        b=json.loads((path.parent/"binding.json").read_text())
        key=[b[k] for k in ("image","scene","bounds")]
        if common and key!=common:
            raise ValueError("Mixed desktop, scene or window geometry")
        common=key
        rows.append(summarize(path.parent,path.stem))
    print(json.dumps(rows,indent=2))
