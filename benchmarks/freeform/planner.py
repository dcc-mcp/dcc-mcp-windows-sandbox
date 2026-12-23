"""Local VLM, two images in, keyboard input only out. No evaluator or callable tools."""
import hashlib
import json
import base64
import secrets
import re
import socket
import urllib.request
import urllib.error
import subprocess
import time

WEIGHTS={
    "2b":("Qwen3VL-2B-Instruct","089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae","f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82"),
    "3b":("Qwen2.5-VL-3B-Instruct","d02fe9b69ad8cadbbd228e387667af66612c44bed29ffc8eb1e7caf9ac486c12","980c9b2f78c04e6cff93d277ada09e768394f112d75db3b4e9dea8a69f9fb904"),
    "4b":("Qwen3VL-4B-Instruct","66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a","30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d"),
}
REF="a9465c62bea57471aed26d56be1cb44fb0a6ffab20b77525a42729dc0e4659d0"
INPUT="""Look closely at the first image. It is the ONLY design reference. The second image is your real Blender viewport.
Use Blender's keyboard only. Plan a detailed, recognizable three dimensional blockout of the complete subject. Decide all shapes, counts, relative sizes, positions and orientations yourself. No scripts, code or existing meshes.
Think in world coordinates. The subject's long direction is X (front towards negative X), Y is width, Z is up. Center on the origin in XY. Ground z=0. Aim for length about 8 units, include both sides even if occluded. Make solid shapes touch. Do not duplicate identical placements.
Return one line per Blender object. Give each a short English part name, followed by a native Add search choice and the individual transform keystrokes. Each new object starts at origin, size 2 by 2 by 2, cylinder axis is Z. SX, SY, SZ multiply the size. RX90 rotates local Z to Y. RY90 rotates Z to X. GX, GY, GZ move by the signed amount. Type 0 when not moving. The Enter key confirms each field.
Output format: label: Add shape SXnumber SYnumber SZnumber RXdegrees RYdegrees GXnumber GYnumber GZnumber. No explanation."""
GRAMMAR=r"""
item ::= [a-z] [a-z0-9-]{0,15} ": Add " ("Cube" | "Cylinder" | "UV Sphere" | "Cone" | "Torus" | "Ico Sphere") " SX" scale " SY" scale " SZ" scale " RX" angle " RY" angle " GX" pos " GY" pos " GZ" pos
scale ::= ([1-5] ("." [0-9] [0-9]?)? | "0." ([1-9] [0-9]? | "0" [1-9]))
pos ::= "-"? [0-7] ("." [0-9] [0-9]?)?
angle ::= ("0" | "-"? ("90" | "45" | "30" | "15" | "60" | "180"))
"""
def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def verify_weights(folder,key):
    name,h,p=WEIGHTS[key]
    model=folder/(name+"-Q4_K_M.gguf")
    proj=folder/("mmproj-"+name+"-Q8_0.gguf")
    if sha(model)!=h or sha(proj)!=p:
        raise ValueError("Unexpected weights")
    return model,proj



class LocalVision:
    def __init__(self,folder,model,log):
        self.model=model
        self.weights=verify_weights(folder,model)
        self.secret=secrets.token_hex(24)
        self.log=log
        self.runtime=folder/"vk"/"llama-server.exe"
        version = subprocess.run([self.runtime, "--version"], capture_output=True,
                                 timeout=15, check=True, text=True)
        match = re.search(r"(?m)^version:\s*([\w.+-]+)(?:\s+\(build (\d+), commit ([a-f0-9]+)\))?",
                          version.stdout + "\n" + version.stderr)
        if not match:
            raise RuntimeError("Cannot identify local inference runtime")
        self.version = match.group(0)
        self.runtime_sha256 = sha(self.runtime)
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with socket.socket() as tmp:
            tmp.bind(("127.0.0.1",0))
            self.port=tmp.getsockname()[1]

    def __enter__(self):
        start=time.monotonic()
        self.stderr=self.log.open("wb")
        self.proc=subprocess.Popen([self.runtime,"--offline","--no-webui","--no-ui-mcp-proxy",
            "--host","127.0.0.1","--port",str(self.port),"--api-key",self.secret,
            "-m",self.weights[0],"--mmproj",self.weights[1],"--device","Vulkan0","-ngl","99",
            "-np","1","-c","8192","-t","6","--image-max-tokens","1024"],
            stdout=self.stderr,stderr=self.stderr,stdin=subprocess.DEVNULL)
        try:
            while time.monotonic()-start<130 and self.proc.poll() is None:
                try:
                    if self.request("/health").get("status")=="ok":
                        self.load_seconds=round(time.monotonic()-start,3)
                        return self
                except OSError:
                    time.sleep(.25)
            raise RuntimeError("Local inference startup failed")
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self,*args):
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=15)
        self.stderr.close()

    def request(self,path,data=None):
        raw=json.dumps(data).encode() if data else None
        req=urllib.request.Request(f"http://127.0.0.1:{self.port}"+path,data=raw,headers={
            "Content-Type":"application/json","Authorization":"Bearer "+self.secret})
        with self.opener.open(req,timeout=210) as r:
            return json.load(r)

    def infer(self,ref,window,path,seed,history=""):
        reference = ref.read_bytes()
        if hashlib.sha256(reference).hexdigest()!=REF:
            raise RuntimeError("Unexpected reference")
        prompt=INPUT
        if history:
            prompt+="\nReview your current result. Add 2 to 4 missing features to improve fidelity. Do not repeat these previously requested objects:\n"+history
            count="1,3"
        else:
            prompt+="\nBuild 12 to 16 objects in this first pass. Include all important repeated shapes. Name each individually."
            count="11,15"
        def image(data):
            return dict(type="image_url",image_url=dict(url="data:image/png;base64,"+base64.b64encode(data).decode()))
        contents=[image(reference),image(window),dict(type="text",text=prompt)]
        grammar='root ::= item ("\\n" item){'+count+'}\n'+GRAMMAR
        start=time.monotonic()
        visual_prompt="""First image = your only target. Second = current Blender screen. Plan the next changes visually.
Analyze actual proportions and symmetry in 3D before giving the keys. Fit the entire object in a bounding box 8 units long along X, roughly 4 wide along Y. Front at x=-4, rear at x=4. Z up. Ground z=0. Origin is under the center. Use simple solid objects that touch their supports. For any bilateral features give actual mirrored pairs at negative Y and positive Y with matching X and Z. Check that all repeated objects have different centers. Use fractions. List each object, its world center and three half-extents. No code or scripts. Up to 300 words."""
        messages=[dict(role="user",content=[*contents[:2],dict(type="text",text=visual_prompt+("\nPrior moves:\n"+history if history else ""))])]
        planning = dict(temperature=.45, seed=seed, max_tokens=360, cache_prompt=False)
        generation = dict(temperature=.48, repeat_penalty=1.09, seed=seed, max_tokens=1450, cache_prompt=True)
        plan=self.request("/v1/chat/completions", dict(messages=messages, **planning))["choices"][0]["message"]["content"]
        messages.extend([dict(role="assistant",content=plan),dict(role="user",content=prompt+
            "\nUse your own measurements above. Use separate positive and negative Y locations for opposite sides. Do not stack shapes at one location. Use decimals for fractional sizes. Each new object must have a distinct center or scale. Set each S value to HALF its size before rotating. G sets a position, not a scale.")])
        reply=self.request("/v1/chat/completions",dict(messages=messages, grammar=grammar, **generation))
        elapsed=round(time.monotonic()-start,3)
        item=reply["choices"][0]
        output=item["message"]["content"].strip()
        _, model_hash, projector_hash = WEIGHTS[self.model]
        receipt=dict(model=self.weights[0].name,seed=seed,reference=REF,
            backend="llama.cpp", runtime=self.runtime.name, runtime_version=self.version,
            runtime_sha256=self.runtime_sha256, model_sha256=model_hash,
            projector=self.weights[1].name, projector_sha256=projector_hash,
            planning=planning, generation=generation, device="Vulkan0", context=8192,
            max_image_tokens=1024, threads=6, gpu_layers=99, parallel=1,
            plan_sha256=hashlib.sha256(plan.encode()).hexdigest(),
            response_sha256=hashlib.sha256(output.encode()).hexdigest(),
            screen=hashlib.sha256(window).hexdigest(),seconds=elapsed,load_seconds=self.load_seconds,
            prompt=prompt,visual_prompt=visual_prompt,plan=plan,grammar=grammar,response=output,reason=item["finish_reason"],usage=reply.get("usage"))
        path.write_text(json.dumps(receipt,indent=2))
        if item["finish_reason"]!="stop":
            raise RuntimeError("Incomplete model response")
        return output,elapsed
