"""Exact-window evidence and a closed keyboard vocabulary. No Blender API."""
import base64
import hashlib
import json
import re
import subprocess
import time
import threading
from contextlib import ExitStack

from host import owned,pod,recheck

SHAPES=("cube","cylinder","cone","uv sphere","ico sphere","torus")
ROW=re.compile(r"([a-z][a-z0-9-]{0,15}): Add (Cube|Cylinder|Cone|UV Sphere|Ico Sphere|Torus) (.+)")
NUMBER=re.compile(r"(-?[0-9](?:\.[0-9]{1,2})?|-?[0-9]{2,3})")
FIELDS=("SX","SY","SZ","RX","RY","GX","GY","GZ")


def moves(text):
    items=[]
    for row in text.strip().splitlines():
        match=ROW.fullmatch(row)
        if not match:
            raise ValueError("Rejected non-keyboard content")
        label,shape,tail=match.groups()
        commands=tail.split()
        if len(commands)!=len(FIELDS):
            raise ValueError("Wrong number of transforms")
        transforms=[]
        for axis,command in zip(FIELDS,commands):
            value=command[2:]
            if not command.startswith(axis) or not NUMBER.fullmatch(value):
                raise ValueError("Invalid transform")
            v=float(value)
            if (axis[0]=="S" and not .01<=v<=6 or axis[0]=="G" and abs(v)>8
                    or axis[0]=="R" and abs(v)>180):
                raise ValueError("Out of bounds")
            if v!=(1 if axis[0]=="S" else 0):
                transforms.extend([*axis,*value,"ENTER"])
        if len(transforms)>64:
            raise ValueError("Long key sequence")
        items.append((label,shape.lower(),transforms))
    if not 1<=len(items)<=16:
        raise ValueError("Unexpected number of actions")
    return items


def search(shape):
    if shape not in SHAPES:
        raise ValueError("Unapproved mesh tool")
    return ["SHIFT+A","SPACE",*["SPACE" if c==" " else c.upper() for c in shape],"ENTER"]


def ms(start):
    return round((time.monotonic()-start)*1000,2)


def exchange(proc, line, *, timeout=25, reply=True):
    """Bound both pipe writes and reads. A timed-out transaction is never retried."""
    expired = threading.Event()

    def abort():
        expired.set()
        if proc.poll() is None:
            proc.kill()

    timer = threading.Timer(timeout, abort)
    timer.start()
    try:
        if line is not None:
            proc.stdin.write(line)
            proc.stdin.flush()
        if reply:
            data = proc.stdout.readline(16 * 1024 * 1024)
            if not data.endswith(b"\n"):
                raise RuntimeError("Missing or oversized response")
            return data
    finally:
        timer.cancel()
        timer.join()
        if expired.is_set():
            proc.wait(timeout=5)
            raise TimeoutError("Transport deadline exceeded, input outcome unknown")


def reap(proc, timeout=10):
    try:
        try:
            proc.stdin.close()
        finally:
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
                raise
        if proc.returncode:
            raise RuntimeError("Transport exited unsuccessfully")
    finally:
        proc.stdout.close()


class Live:
    """One exact-window session over task-jsonl or MCP stdio."""
    def __init__(self,folder,engine):
        self.folder=folder
        self.engine=engine
        self.b=owned(folder)
        recheck(self.b)
        self.cid=self.b["container"]
        self.xid=self.b["hwnd"]
        self.resources = ExitStack()
        self.lines=0
        self.seq=0
        self.oid=None
        self.stream=None
        self.task=None
        self.driver=None
        self.mode="mcp-server" if engine=="mcp" else "task-jsonl"
        self.launch_time=time.monotonic()
        try:
            self.log=self.resources.enter_context((folder/"stream.jsonl").open("a",encoding="utf8"))
            self.stderr=self.resources.enter_context((folder/"transport.log").open("wb"))
            self.proc=self.open(["dcc-cua",self.mode])
            self.resources.callback(reap, self.proc)
            self.event("transport",command=["dcc-cua",self.mode],framing="MCP" if self.mode=="mcp-server" else "Terminal")
        except BaseException:
            self.resources.close()
            raise

    def open(self,cmd):
        return subprocess.Popen(["podman","exec","-i",self.cid,*cmd],stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE,stderr=self.stderr)
    def event(self,stage,**data):
        self.log.write(json.dumps({"stage":stage,**data})+"\n")
        self.log.flush()

    def rpc(self,name,**args):
        self.lines+=1
        request=dict(id=self.lines,name=name,arguments=args)
        if self.mode=="mcp-server":
            request=dict(jsonrpc="2.0",id=self.lines,method="tools/call",params=dict(name=name,arguments=args))
        line=json.dumps(request)+"\n"
        reply=json.loads(exchange(self.proc, line.encode()))
        if reply["id"]!=self.lines:
            raise RuntimeError("Wrong transaction")
        result=reply["result"]
        if result.get("isError"):
            raise RuntimeError(result["content"][0]["text"][:380])
        return result

    def call(self,method,**params):
        return self.rpc("dcc_cua_task_call",task_id=self.task,method=method,params=params)

    def start(self):
        keys=self.engine in ("dcc","mcp")
        if self.mode=="mcp-server":
            greeting=dict(jsonrpc="2.0",id=0,method="initialize",params=dict(protocolVersion="2025-06-18",
                    clientInfo=dict(name="DCC-Buddy-Benchmark",version="1"),capabilities={}))
            info=json.loads(exchange(self.proc, (json.dumps(greeting)+"\n").encode()))
            self.event("initialize",protocol=info["result"]["protocolVersion"],server=info["result"]["serverInfo"])
            exchange(self.proc, b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n', reply=False)
        methods=["live_observation_start","live_observation_state","live_observation_stop","snapshot"]
        grant=dict(application_label="Blender 5.1.1",surface="window",target_process_id=self.b["pid"],
                   target_window_handle=self.xid,observation_mode="pixels_only",
                   allowed_methods=methods+(["execute_action"] if keys else []),
                   allowed_actions=[dict(action="key_sequence",authorization_category="raw_input",
                                         input_kind="raw_input",secret_input=False)] if keys else [])
        self.task=self.rpc("start_task",**grant)["structuredContent"]["task_id"]
        initial=self.call("live_observation_start",request=dict(fps=10,max_dimension=1440))["structuredContent"]["result"]
        if not initial["active"] or initial["capture_mode"]!="x11-get-image-exact":
            raise RuntimeError("Missing native stream")
        self.stream=initial["stream_id"]
        self.event("start",stream=self.stream,count=initial["frames_captured"])
        if not keys:
            pid,xid=str(self.b["pid"]),str(self.xid)
            cmd={"think":["/usr/lib/openSkydive/bridge/runtime/bin/python3","-u","/opt/keys/think.py",pid,xid],
                 "valen":["node","/opt/keys/native.cjs","valen",pid,xid],
                 "opensky":["node","/opt/keys/native.cjs","opensky",pid,xid],
                 "desk":["/opt/keys/desk"],"makeup":["/opt/keys/makeup",pid,xid],
                 "anil":["/opt/keys/anil"],"freefall":["/opt/keys/freefall"],"ffwin":["/opt/keys/ffwin"],
                 "ffclient":["/opt/keys/ffclient"],"icode":["/opt/keys/icode",hex(self.xid)],
                 "mini":["/usr/lib/openSkydive/bridge/runtime/bin/python3","-u","/opt/keys/more.py","mini",pid,xid],
                 "local":["/usr/lib/openSkydive/bridge/runtime/bin/python3","-u","/opt/keys/more.py","local",pid,xid]}[self.engine]
            self.driver=self.open(cmd)
            self.resources.callback(reap, self.driver)
            if self.engine == "makeup" and exchange(self.driver, None, timeout=5).strip() != b"bound":
                raise RuntimeError("Missing target-bound DiveMakeup adapter")
        return self.snap()

    def frame(self,reply):
        body=reply["structuredContent"]
        shot=body.get("post_snapshot",body)
        obs=shot.get("observation",shot)
        p=obs["capture_provenance"]
        seq=p["live_frame_sequence"]
        if not (p["live_stream_id"]==self.stream and seq>self.seq and p["scope"]=="window"
                and p["backend"]=="x11-get-image-exact" and p["focus_window"]==self.xid
                and p["process_id"]==self.b["pid"] and not p["whole_desktop_capture"]
                and p["native_window_bounds"]==[0,19,1440,881]
                and (not p.get("post_action_sequence_fence") or seq>p["post_action_sequence_fence"])):
            raise RuntimeError("Invalid scope or stale native frame")
        self.oid=obs.get("observation_id") or shot["observation_id"]
        self.seq=seq
        data=base64.b64decode(next(x["data"] for x in reply["content"] if x["type"]=="image"),validate=True)
        self.event("frame",sequence=seq,generation=p["capture_generation"],age_ms=p["frame_age_ms"],
                   after=p.get("post_action_sequence_fence"),sha256=hashlib.sha256(data).hexdigest())
        return data

    def snap(self):
        return self.frame(self.call("snapshot",activate_before=False))

    def send(self,keys,delay=20,settle=190):
        if not keys or len(keys)>64 or not self.oid:
            raise ValueError("Missing observation or unbounded keys")
        if any(not re.fullmatch(r"[A-Z0-9.-]|ENTER|SPACE|SHIFT\+[ADZ]|CTRL\+[BSZ]|F3|HOME|TAB|ALT\+A",k) for k in keys):
            raise ValueError("Unsupported key")
        oid,self.oid=self.oid,None
        start=time.monotonic()
        if self.driver:
            if exchange(self.driver, (json.dumps(keys)+"\n").encode()).strip()!=b"ok":
                raise RuntimeError("Unconfirmed keyboard delivery")
            time.sleep(settle/1000)
            data=self.snap()
        else:
            result=self.call("execute_action",observation_id=oid,accessibility_state_id="",
                       action=dict(action="key_sequence",keys=keys,delay_ms=delay,input_kind="raw_input",
                                   intent="Native mesh editing in a disposable Blender document",delivery_mode="foreground"),
                       capture_after=True,post_snapshot_delay_ms=settle)
            if not result["structuredContent"].get("success"):
                raise RuntimeError("Native input not confirmed")
            data=self.frame(result)
        self.event("keys",keys=keys,ms=ms(start),frame=self.seq)
        return data

    def close(self):
        try:
            if self.stream and self.proc.poll() is None:
                result=self.call("live_observation_stop")["structuredContent"]["result"]
                self.event("stop",**{k:result.get(k) for k in ("frames_captured","effective_fps",
                    "capture_failures","cleanup_complete","active")})
                if result.get("active") or not result.get("cleanup_complete"):
                    raise RuntimeError("Live capture cleanup incomplete")
        finally:
            try:
                if self.task and self.proc.poll() is None:
                    self.rpc("stop_task",task_id=self.task)
            finally:
                self.resources.close()

    def record(self,stem,duration_ms=240000):
        pod("exec","-d",self.cid,"bash","-c",
            'echo $$ >/tmp/rec.pid; exec stagecut record --window "$1" --duration-ms "$3" --fps 15 -o "/tmp/result/$2.mp4" --json >"/tmp/result/$2.record" 2>"/tmp/result/$2.err"',
            "record",self.xid,stem,duration_ms)
        time.sleep(1.1)
        self.recording_active()

    def recording_active(self):
        if pod("exec",self.cid,"bash","-c",'cat /proc/$(cat /tmp/rec.pid)/comm')!="stagecut":
            raise RuntimeError("StageCut recorder unavailable")

    def finish_record(self,stem):
        time.sleep(1.05)
        try:
            self.recording_active()
            pod("exec",self.cid,"bash","-c",
                'kill -INT "$(cat /tmp/rec.pid)"; for i in {1..140}; do test -s "/tmp/result/$1.record" && exit 0; sleep .1; done; exit 1',
                "stop",stem)
        finally:
            # Collect an expired take for diagnosis without crediting it as complete.
            pod("cp",self.cid+":/tmp/result/.",self.folder.resolve())
        info=json.loads((self.folder/(stem+".record")).read_text())["capture"]
        if not (self.folder/(stem+".mp4")).stat().st_size or info["source"]["kind"]!="window" or int(info["source"]["id"])!=self.xid or info["frames"]<2:
            raise RuntimeError("Invalid StageCut scope")
