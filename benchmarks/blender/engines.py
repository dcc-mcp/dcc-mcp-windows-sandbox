"""Guest-only clients. A connection and all observation IDs belong to one trial."""

from pathlib import Path
import json
import os
import signal
import subprocess
import time


class Engine:
    def __init__(self, binding, command, name):
        self.binding = binding
        self.seq = 0
        self.name = name
        self.costs = {}
        self.stderr = Path("/tmp/result", name + ".stderr").open("w")
        self.child = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr,
            start_new_session=True,
            text=True,
        )

    def exchange(self, payload):
        self.child.stdin.write(json.dumps(payload) + "\n")
        self.child.stdin.flush()
        line = self.child.stdout.readline()
        if not line:
            raise RuntimeError(f"{self.name} exited before reply")
        self.bytes_received = getattr(self, "bytes_received", 0) + len(line.encode())
        result = json.loads(line)
        if result.get("error"):
            raise RuntimeError(str(result["error"])[:350])
        return result

    def rpc(self, method, params, mcp=False):
        self.seq += 1
        frame = (
            dict(id=self.seq, jsonrpc="2.0", method=method, params=params)
            if mcp
            else dict(id=self.seq, name=method, arguments=params)
        )
        response = self.exchange(frame)
        if response.get("id") != self.seq:
            raise RuntimeError("Unexpected response identity")
        result = response["result"]
        if result.get("isError"):
            raise RuntimeError(str(result["content"][0])[:550])
        return result

    def start(self):
        if self.name == "makeup" and self.child.stdout.readline(32).strip() != "bound":
            raise RuntimeError("Missing target-bound pointer adapter")

    def click(self, x, y):
        if self.name in ("valen", "opensky", "makeup"):
            x += self.binding["bounds"]["x"]
            y += self.binding["bounds"]["y"]
        result = self.exchange({"x": x, "y": y})
        if result.get("ok") is not True:
            raise RuntimeError(str(result)[:250])
        return result.get("info")

    def stop(self):
        pass

    def close(self):
        try:
            if self.child.poll() is None:
                # Both guest entrypoints install a raising SIGALRM handler.
                signal.alarm(5)
                try:
                    self.stop()
                finally:
                    signal.alarm(0)
        finally:
            try:
                try:
                    self.child.stdin.close()
                finally:
                    try:
                        self.child.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        os.killpg(self.child.pid, signal.SIGKILL)
                        self.child.wait(timeout=4)
                        raise
            finally:
                self.child.stdout.close()
                self.stderr.close()


class Dcc(Engine):
    task = None
    observation = None
    feedback_delay = 0

    def start(self):
        b = self.binding
        grant = dict(
            application_label="Blender 5.1.1",
            surface="window",
            target_process_id=b["pid"],
            target_window_handle=b["hwnd"],
            observation_mode="pixels_only",
            allowed_methods=["snapshot", "execute_action"],
            allowed_actions=[
                dict(
                    action=a,
                    authorization_category="raw_input",
                    input_kind="raw_input",
                    secret_input=False,
                )
                for a in ("move", "click")
            ],
        )
        reply = self.rpc("start_task", grant)["structuredContent"]
        self.task = reply["task_id"]

    def call(self, method, **params):
        start = time.monotonic_ns()
        args = dict(task_id=self.task, method=method, params=params)
        reply = self.rpc("dcc_cua_task_call", args)
        self.costs[params.get("action", {}).get("action", method)] = round(
            (time.monotonic_ns() - start) / 1e6, 3
        )
        self.frame = next(
            (
                item["data"]
                for item in reply.get("content", [])
                if item["type"] == "image"
            ),
            None,
        )
        return reply

    def dispatch(self, action, delay):
        payload = self.call(
            "execute_action",
            observation_id=self.observation,
            accessibility_state_id="",
            action=action,
            capture_after=True,
            post_snapshot_delay_ms=delay,
        )["structuredContent"]
        self.observation = None
        post = payload.get("post_snapshot") or {}
        if not payload.get("success") or not post.get("success"):
            raise RuntimeError("Unconfirmed action or missing feedback")
        obs = post.get("observation", post)
        self.observation = obs.get("observation_id") or post.get("observation_id")
        if not self.observation:
            raise RuntimeError("Missing next observation")

    def click(self, x, y):
        if not self.observation:
            shot = self.call("snapshot", activate_before=False)["structuredContent"]
            self.observation = shot["observation_id"]
        action = dict(
            action="click",
            x=x,
            y=y,
            button="left",
            input_kind="raw_input",
            intent="Select the reviewed Blender tool in this trial",
            delivery_mode="foreground",
        )
        if self.name in ("reuse", "dcc-fixed"):
            move = dict(
                action,
                action="move",
                intent="Hover over the next Blender tool before pressing it",
            )
            del move["button"]
            self.dispatch(move, 40)
        self.dispatch(
            action,
            {"baseline": 220, "dcc": 0, "dcc-roi": self.feedback_delay}.get(
                self.name, 40
            ),
        )
        if self.name == "baseline":
            self.observation = None
        return dict(reusable=bool(self.observation))

    def stop(self):
        if self.task:
            self.rpc("stop_task", {"task_id": self.task})


class DeskDive(Engine):
    def start(self):
        self.rpc(
            "initialize",
            dict(
                protocolVersion="2025-06-18",
                capabilities={},
                clientInfo=dict(name="rover", version="1"),
            ),
            True,
        )
        self.child.stdin.write(
            '{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        )
        self.child.stdin.flush()

    def tool(self, name, **arguments):
        start = time.monotonic_ns()
        reply = self.rpc("tools/call", dict(name=name, arguments=arguments), True)
        self.costs[name] = round((time.monotonic_ns() - start) / 1e6, 3)
        return reply.get("structuredContent") or json.loads(reply["content"][0]["text"])

    def click(self, x, y):
        self.tool("desktop_observe", max_size=[1440, 900])
        point = dict(
            x=(x + self.binding["bounds"]["x"]) / 1440,
            y=(y + self.binding["bounds"]["y"]) / 900,
        )
        result = self.tool(
            "desktop_act",
            action=dict(click=dict(target=dict(point=point), button="left", count=1)),
            post_action="client_managed",
            return_observation=True,
        )
        if result.get("status") not in ("executed", "verified"):
            raise RuntimeError(str(result)[:400])
        return result.get("timings")


def connect(name, b):
    ids = [str(b["pid"]), str(b["hwnd"])]
    if name in ("baseline", "reuse", "dcc", "dcc-fixed", "dcc-roi"):
        return Dcc(b, ["dccmcp", "cua", "--", "task-jsonl"], name)
    if name == "desk":
        return DeskDive(
            b, ["/opt/deskdive/deskdive", "mcp", "--headless", "--session", "x11"], name
        )
    if name == "valen":
        return Engine(b, ["node", "/tmp/valen.mjs", *ids], name)
    if name == "opensky":
        return Engine(b, ["node", "/tmp/sky.cjs", *ids], name)
    if name == "makeup":
        return Engine(b, ["/opt/divemakeup", *ids], name)
    if name == "think":
        return Engine(
            b,
            [
                "/usr/lib/openSkydive/bridge/runtime/bin/python3",
                "-u",
                "/tmp/think.py",
                *ids,
            ],
            name,
        )
    raise ValueError("Unknown engine")
