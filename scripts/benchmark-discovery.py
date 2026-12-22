"""Compare stdio discovery only. Never invoke an agent tool or connect to a desktop."""
import argparse
import json
import math
import os
from pathlib import Path
import queue
import statistics
import subprocess
import sys
import threading
import time


def sample(command, cwd, repeats):
    inbox = queue.Queue()
    start = time.perf_counter_ns()
    proc = subprocess.Popen(
        command, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, env={**os.environ, "DCC_CUA_NO_UPDATE_CHECK": "1",
                                       "DCC_MCP_DISABLE_UPDATE_CHECK": "1"},
    )

    def read():
        for line in proc.stdout:
            inbox.put(line)
        inbox.put(None)

    def send(method, params, req_id=None):
        frame = dict(jsonrpc="2.0", method=method, params=params)
        if req_id is not None:
            frame["id"] = req_id
        proc.stdin.write(json.dumps(frame).encode() + b"\n")
        proc.stdin.flush()
        if req_id is None:
            return
        deadline = time.monotonic() + 20
        while True:
            line = inbox.get(timeout=max(0, deadline - time.monotonic()))
            if not line:
                raise RuntimeError(f"{command[0]} closed before {method}")
            reply = json.loads(line)
            if reply.get("id") == req_id:
                if "result" not in reply:
                    raise RuntimeError(f"{command[0]} rejected {method}")
                return reply["result"], len(line)

    threading.Thread(target=read, daemon=True).start()
    try:
        info, _ = send("initialize", dict(protocolVersion="2024-11-05", capabilities={},
                                         clientInfo=dict(name="discovery-bench", version="1")), 1)
        send("notifications/initialized", {})
        tools, size = send("tools/list", {}, 2)
        cold = (time.perf_counter_ns() - start) / 1e6
        names = [item["name"] for item in tools["tools"]]
        if not names or tools.get("nextCursor"):
            raise RuntimeError("Incomplete tool discovery")
        warm = []
        for i in range(repeats):
            before = time.perf_counter_ns()
            result, _ = send("tools/list", {}, 3+i)
            warm.append((time.perf_counter_ns() - before) / 1e6)
            if [item["name"] for item in result["tools"]] != names:
                raise RuntimeError("Tool set changed during benchmark")
        return dict(cold_ms=cold, warm_ms=warm, count=len(names), bytes=size,
                    version=info["serverInfo"]["version"])
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def stats(samples):
    return {"n": len(samples), "median_ms": round(statistics.median(samples), 3),
            "p95_ms": round(sorted(samples)[math.ceil(len(samples) * .95) - 1], 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bridge", type=Path, help="Reviewed ThinkFlowLab openSkydive bridge directory")
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument("--repeats", type=int, default=20)
    args = parser.parse_args()
    if min(args.rounds, args.repeats) < 1:
        parser.error("Counts must be positive")
    candidates = {
        "dccmcp": (["dccmcp", "cua", "--", "mcp-server"], None),
        "dcc-cua": (["dcc-cua", "mcp-server"], None),
        "openSkydive-bridge": ([sys.executable, "-m", "openskydive_bridge.mcp_server"], args.bridge),
    }
    data = {name: [] for name in candidates}
    for i in range(args.rounds):
        order = list(candidates)
        offset = i % len(order)
        for name in order[offset:] + order[:offset]:
            data[name].append(sample(*candidates[name], args.repeats))
    for name, rows in data.items():
        print(json.dumps(dict(server=name, version=rows[0]["version"],
                              tools=rows[0]["count"], response_bytes=rows[0]["bytes"],
                              cold=stats([r["cold_ms"] for r in rows]),
                              warm=stats([v for r in rows for v in r["warm_ms"]]))))


if __name__ == "__main__":
    main()
