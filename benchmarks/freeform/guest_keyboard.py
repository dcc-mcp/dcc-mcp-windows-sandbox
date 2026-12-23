"""Guest-only per-chord checks for Linux drivers exposing global keyboard input."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys

DRIVERS = {"desk", "anil", "freefall", "ffclient", "ffwin"}


def require_focus(pid, xid):
    def read(*args):
        return int(subprocess.check_output(["/usr/bin/xdotool", *args], timeout=2))

    if read("getwindowfocus", "-f") != xid or read("getwindowpid", str(xid)) != pid:
        raise RuntimeError("Guest keyboard target changed")


def deliver(driver, pid, xid, keys):
    if not isinstance(keys, list) or not 1 <= len(keys) <= 64:
        raise ValueError("Invalid key batch")
    for key in keys:
        if not isinstance(key, str) or len(key) > 16:
            raise ValueError("Invalid chord")
        require_focus(pid, xid)
        driver.stdin.write((json.dumps([key]) + "\n").encode())
        driver.stdin.flush()
        if driver.stdout.readline(32).strip() != b"ok":
            raise RuntimeError("Unconfirmed chord")
        require_focus(pid, xid)


def timed_out(*_):
    raise TimeoutError("Guest keyboard deadline exceeded")


def main(name, pid, xid):
    if (
        name not in DRIVERS
        or pid < 1
        or xid < 2
        or not Path("/run/.containerenv").exists()
        or os.listdir("/sys/class/net") != ["lo"]
        or os.environ.get("DISPLAY") != ":91"
        or int(Path("/tmp/blender.pid").read_text()) != pid
    ):
        raise RuntimeError("Expected the exact isolated Blender guest")
    require_focus(pid, xid)
    signal.signal(signal.SIGALRM, timed_out)
    with subprocess.Popen(
        ["/opt/keys/" + name], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as driver:
        try:
            print("bound", flush=True)
            for line in sys.stdin:
                signal.alarm(20)
                deliver(driver, pid, xid, json.loads(line))
                signal.alarm(0)
                print("ok", flush=True)
            driver.stdin.close()
            if driver.wait(timeout=4):
                raise RuntimeError("Keyboard driver failed")
        finally:
            signal.alarm(0)
            if driver.poll() is None:
                driver.kill()


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
