"""Summarize isolated attempts. Reject mixed plans, duplicate trials and missing audit evidence."""

import argparse
import json
from pathlib import Path
from statistics import median
import math
from plan import sha

NAMES = {
    "dcc": "DCC-CUA · 视觉反馈",
    "dcc-fixed": "DCC-CUA · 移入再点击",
    "dcc-roi": "DCC-CUA · 自适应间隔",
    "desk": "DeskDive",
    "valen": "Valen Open Skydive",
    "think": "ThinkFlowLab openSkydive",
    "opensky": "OpenSky",
    "makeup": "DiveMakeup",
}
VERSIONS = {
    "dcc": "1.32.0",
    "dcc-fixed": "1.32.0",
    "dcc-roi": "1.32.0",
    "desk": "0.4.2",
    "valen": "c026bbb0",
    "think": "0.2.0",
    "opensky": "5c2ade73",
    "makeup": "56f29b57",
}


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def stats(xs):
    if not xs:
        return None
    return {
        "n": len(xs),
        "median": round(median(xs), 2),
        "p95": round(sorted(xs)[math.ceil(0.95 * len(xs)) - 1], 2),
    }


def evidence(folder):
    report = load(folder / "report.json")
    binding = load(folder / "binding.json")
    if (
        any(report.get(k) != v for k, v in binding.items())
        or sha(folder / "plan.json") != report["plan_hash"]
    ):
        raise ValueError(f"{folder.name}: evidence mismatch")
    model = load(folder / "plan.json")
    if report["model"] != model["model"] or report["settings"] != model["settings"]:
        raise ValueError("Planner mismatch")
    rows = report["actions"]
    if [r["index"] for r in rows] != list(range(len(rows))) or len(rows) > report[
        "stage_count"
    ]:
        raise ValueError("Wrong operation order")
    verified = [r for r in rows if r["ok"] is True]
    video = folder / "build.mp4"
    candidate = folder / "candidate.blend"
    try:
        audit = load(folder / "verified.json")
        if not isinstance(audit, dict):
            raise ValueError("Invalid audit")
        reopened = (
            audit.get("reopened") is True
            and audit.get("trial") == binding["trial"]
            and audit.get("candidate_sha256") == sha(candidate)
        )
    except (OSError, ValueError):
        audit = {}
        reopened = False
    try:
        visual = load(folder / "visual.json")
        recording = (
            isinstance(visual, dict)
            and visual.get("matched") is True
            and visual.get("trial") == binding["trial"]
            and audit.get("video_verified") is True
            and video.is_file()
            and video.stat().st_size > 0
            and audit.get("video_sha256") == visual.get("video_sha256") == sha(video)
        )
    except (OSError, ValueError):
        recording = False
    ok = (
        report["complete"] is True
        and report.get("recorded") is True
        and len(verified) == report["stage_count"] > 0
        and not report.get("close_error")
        and not report.get("error")
        and not report.get("record_error")
        and reopened
        and recording
    )
    warm = [
        row["visible_ms"]
        for row in verified
        if row["index"] > 0 and row["tool"] != "Save model"
    ]
    label = NAMES[report["engine"]]
    if (
        report["engine"] == "dcc-roi"
        and report.get("feedback_profile") != "adaptive_window"
    ):
        label = "DCC-CUA · 采样不可用，回退整窗"
    return dict(
        folder=folder.name,
        label=label,
        trial=binding["trial"],
        engine=report["engine"],
        model=report["model"],
        controller_version=VERSIONS[report["engine"]],
        profile=report.get("feedback_profile"),
        valid=ok,
        reopened=reopened,
        recording_verified=recording,
        plan_hash=binding["plan_hash"],
        blender_ms=binding["blender_start_ms"],
        binding_ms=binding["binding_total_ms"],
        first_ms=report.get("first_action_ms") if ok else None,
        first_frame_ms=report.get("first_frame_ms"),
        attempted=len(rows),
        completed=len(verified),
        planned=report["stage_count"],
        remaining=report["stage_count"] - len(rows),
        warm=stats(warm) if ok else None,
        save_ms=rows[-1]["visible_ms"] if ok else None,
        assembly_ms=report.get("assembly_ms") if ok else None,
        reopen_s=audit.get("reopen_and_render_s"),
        verified_meshes=audit.get("mesh_objects") if reopened else None,
        vision_reads=sum(r.get("reads", 0) for r in verified),
        sampled_steps=sum(bool(r.get("sampled")) for r in verified),
        bytes_received=report.get("sensor_bytes"),
        error=report.get("error")
        or report.get("record_error")
        or report.get("close_error"),
        parts={
            k: stats([r[k] for r in verified if r["tool"] != "Save model"])
            for k in ("ack_ms", "press_ms", "geometry_ms", "visible_ms")
        },
    )


def compare(folders):
    identities = set()
    seen = set()
    rows = []
    for f in folders:
        b = load(f / "binding.json")
        identities.add(
            tuple(
                b[k]
                for k in (
                    "source",
                    "image",
                    "plan_hash",
                    "builder_hash",
                    "panel_hash",
                    "stage_count",
                )
            )
        )
        if b["trial"] in seen:
            raise ValueError("Duplicate attempt")
        seen.add(b["trial"])
        rows.append(evidence(f))
    if len(identities) != 1:
        raise ValueError("Trials do not share a workload")
    return rows


def paired_summary(rows):
    """Only combine explicitly identified, completed same-workload pairs."""
    index = {r["folder"]: r for r in rows}
    measurements = []
    for base, adaptive in (
        ("control", "fast"),
        ("full2", "paced2"),
        ("full3", "paced3"),
    ):
        if base not in index or adaptive not in index:
            continue
        a, b = index[base], index[adaptive]
        if not (
            a["valid"]
            and b["valid"]
            and a["engine"] == "dcc"
            and b["engine"] == "dcc-roi"
            and b["profile"] == "adaptive_window"
            and a["bytes_received"]
            and b["bytes_received"]
        ):
            continue
        measurements.append(
            dict(
                full=base,
                adaptive=adaptive,
                elapsed_change_pct=round(
                    (b["assembly_ms"] / a["assembly_ms"] - 1) * 100, 2
                ),
                response_change_pct=round(
                    (b["bytes_received"] / a["bytes_received"] - 1) * 100, 2
                ),
            )
        )
    return measurements


def write_summary(root, folders):
    rows = compare(folders)
    spec = load(folders[0] / "plan.json")
    result = dict(
        planner=spec["model"],
        precision=spec["quantization"],
        planning_seconds=spec["inference_seconds"],
        reference=spec["source"],
        decisions=spec["settings"],
        trials=rows,
        pairs=paired_summary(rows),
    )
    if result["pairs"]:
        index = {r["folder"]: r for r in rows}
        totals = {}
        for kind in ("full", "adaptive"):
            group = [index[pair[kind]] for pair in result["pairs"]]
            totals[kind] = {
                "trials": len(group),
                "reads": sum(r["vision_reads"] for r in group),
                "bytes": sum(r["bytes_received"] for r in group),
                "median_ms": median(r["assembly_ms"] for r in group),
            }
        result["feedback_totals"] = totals
    (root / "comparison.json").write_text(json.dumps(result, indent=2))
    md = [
        "# Kestrel 六轮勘探车建模实测",
        "",
        f"本地 {spec['model']}（{spec['quantization']}）用 {spec['inference_seconds']:.2f} 秒读取一张参考图，选出九项建模参数。所有驱动复用这份方案。按键定位与进度检查使用 DCC-CUA 的窗口画面，Blender 用共享零件工具创建几何。",
        "",
        f"本轮通过 {sum(r['valid'] for r in rows)}/{len(rows)} 组独立重开及视频核验。首组的 [模型决策和权重摘要]({rows[0]['folder']}/plan.json) 与 [逐项计时](comparison.json) 可供复查。各行的启动和建模耗时分别统计。",
        "",
        "| 控制器 | Blender 启动 | 首个零件 | 连续操作中位数 | P95 | 建模含保存 | 完成步数 | 重开验收 | 实录 |",
        "|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for row in rows:
        folder = row["folder"]

        def sec(v):
            return f"{v / 1000:.2f} s" if v is not None else "—"

        w = row["warm"]
        med = f"{w['median']:.0f} ms" if w else "—"
        tail = f"{w['p95']:.0f} ms" if w else "—"
        audit = f"[通过]({folder}/verified.json)" if row["reopened"] else "未通过"
        video = f"[MP4]({folder}/build.mp4)" if row["recording_verified"] else "未通过"
        md.append(
            f"| {row['label']} {row['controller_version']} ({folder}) | {sec(row['blender_ms'])} | {sec(row['first_ms'])} | {med} | {tail} | {sec(row['assembly_ms'])} | {row['completed']}/{row['planned']} | {audit} | {video} |"
        )
    if result["pairs"]:
        before, after = totals["full"], totals["adaptive"]
        md += [
            "",
            "## DCC-CUA 视觉反馈对照",
            "",
            f"{before['trials']} 轮配对试验中，连续读图共 {before['reads']} 次，自适应读图共 {after['reads']} 次。响应数据量从 {before['bytes'] / 1e6:.1f} MB 变为 {after['bytes'] / 1e6:.1f} MB，建模总耗时中位数从 {before['median_ms'] / 1000:.2f} 秒变为 {after['median_ms'] / 1000:.2f} 秒。",
            "",
            "按每对独立运行比较。传输量是控制器收到的本地响应字节，包含截图和协议数据。下表只统计建模阶段。",
            "",
            "| 试次 | 连续读图 | 自适应读图 | 耗时变化 | 反馈数据量变化 |",
            "|---|---:|---:|---:|---:|",
        ]
        for p in result["pairs"]:
            a, b = index[p["full"]], index[p["adaptive"]]
            md.append(
                f"| {p['full']} / {p['adaptive']} | {a['assembly_ms'] / 1000:.2f} s · {a['bytes_received'] / 1e6:.1f} MB | {b['assembly_ms'] / 1000:.2f} s · {b['bytes_received'] / 1e6:.1f} MB | {p['elapsed_change_pct']:+.1f}% | {p['response_change_pct']:+.1f}% |"
            )
    md += [
        "",
        "## 计时范围",
        "",
        "- Blender 启动从启动图形进程到注册零件工具。容器创建、素材复制和窗口绑定的独立总耗时见 JSON 中的 binding_ms。",
        "- 首个零件包含控制器和视觉检查启动、初始截图、点击与首次可见确认。连续操作统计第 2 至 32 步。建模总耗时从控制器启动到最后保存确认，包含首次操作，不含共享推理和独立重开。",
        "- 每行是一次独立容器运行。P95 使用最近秩统计。所有录像都由 StageCut 录制单一窗口，X11 软件渲染可能重复帧，录像不显示鼠标指针。",
        "- 视觉检查只读取目标窗口。此次运行时不支持该窗口的实时流，所以自适应组采用整窗抓取后检查局部状态，按前一次可见耗时调整下一步读图时机。采样失败的试验单列。",
        "- 对比范围是共享参数化建模工具下的控制表现。OpenSky、DiveMakeup、Valen 使用各自的 Linux 输入层，ThinkFlowLab 使用 Python 桥接，DeskDive 使用 MCP。未测试各家语音、独立模型规划或自由建模。",
        "- OpenDive 的 Linux 执行器依赖桌面门户。当前镜像不提供该服务，未计入排名。",
        "",
        "## 成品和证据",
        "",
    ]
    for r in rows:
        if r["valid"]:
            f = r["folder"]
            md.append(
                f"- {r['label']} ({f}) · [Blender 文件]({f}/candidate.blend) · [重开渲染]({f}/candidate.png) · [逐步耗时]({f}/report.json) · [视频核验]({f}/visual.json)"
            )
    (root / "实测报告.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    for r in rows:
        print(
            r["folder"],
            r["valid"],
            r["blender_ms"],
            r["first_ms"],
            r["warm"],
            r["assembly_ms"],
            r["vision_reads"],
            r["sampled_steps"],
            r["bytes_received"],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("folders", nargs="+")
    args = parser.parse_args()
    write_summary(args.root, [args.root / name for name in args.folders])
