"""Run with the Python runtime inside the verified Linux openSkydive package."""
import asyncio
import json
import os
import re
from pathlib import Path
import sys

if (not Path("/run/.containerenv").exists() or os.environ.get("DISPLAY") != ":91"
        or os.listdir("/sys/class/net") != ["lo"]):
    raise RuntimeError("Offline guest required")

sys.path.insert(0, "/usr/lib/openSkydive/bridge")
from openskydive_bridge.real_desktop import ComputerUseDesktop
from openskydive_bridge.watch_click import click_code


async def main():
    desktop = ComputerUseDesktop()
    try:
        apps = await desktop.call("Find Blender", "print(computer.list_apps())")
        entries = re.findall(r"app=(\d+) '[^']*Blender 5\.1\.1' \(running\)", apps["content"][0]["text"])
        if len(entries) != 1:
            raise RuntimeError("Expected a single Blender instance")
        app = int(entries[0])
        first = await desktop.call("Check the active scene", f"computer.app({app}).read(view='image')")
        matches = re.findall(r'Window (\d+): "[^"]*/tmp/fixture.blend[^"]*"',first["content"][0]["text"])
        if len(matches) != 1:
            raise RuntimeError(str(first["content"][0])[:440])
        window = int(matches[0])
        for line in sys.stdin:
            row = json.loads(line)
            read = await desktop.call("Read the Blender window",
                                      f"computer.app({app}).read(view='image',window={window})")
            note = " ".join(part.get("text","") for part in read.get("content",[]))
            if (read.get("isError") or "fixture.blend" not in note or "Coordinate mapping: stale" in note
                    or not any(i["type"] == "image" for i in read.get("content", []))):
                raise RuntimeError(str(read.get("content"))[:520])
            code = click_code(app, row["x"], row["y"], window)
            result = await desktop.call("Choose the specified Blender tool", code)
            if result.get("isError"):
                raise RuntimeError(str(result.get("content"))[:550])
            text = [item["text"][:460] for item in result.get("content", []) if item["type"] == "text"]
            print(json.dumps({"ok": True, "info": text[:1]}), flush=True)
    finally:
        await desktop.close()


asyncio.run(main())
