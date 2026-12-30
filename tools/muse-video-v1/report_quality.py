#!/usr/bin/env python3
"""V2.1.1 最终报告质量检查(含数值一致性/时间逻辑/四种时间/帧数盘点/单片措辞)。deep 模式输出前校验;缺视觉语义=部分完成,不得冒充完整报告。
检查: 视觉语义已填/校正稿使用(被移除文本不得出现在逐镜表与时间轴台词)/
镜头内部事件/具体时间依据/制作建议针对性/模板占位符/模块数据矛盾/声音覆盖说明。
"""
import json, os, re

PLACEHOLDERS = ["待看图", "待解读", "待结合画面", "未核实(待看图)", "待主会话",
                "见 report.json/style-card（本报告未重复测量）", "TODO", "占位"]

def check(out_dir, depth="deep"):
    def load(name):
        p = os.path.join(out_dir, name)
        try: return json.load(open(p))
        except Exception: return None
    report_p = os.path.join(out_dir, "av_analysis.md")
    report = open(report_p).read() if os.path.exists(report_p) else ""
    sem = load("visual_semantics.json")
    align = load("av_alignment.json") or {}
    audio = load("audio_classification.json") or {}
    supp = load("hallucination_flags.json") or {}
    tl = load("timeline.json") or {}
    items = []
    def add(name, ok, detail=""):
        items.append({"item": name, "ok": bool(ok), "detail": detail})
    sem_filled = bool(sem and sem.get("filled") and sem.get("viewed_frames"))
    # 没有校正台词时免查台词对应关系。
    _clean_p = os.path.join(out_dir, "transcript_clean.txt")
    _clean = [l for l in open(_clean_p).read().splitlines() if l.strip()] if os.path.exists(_clean_p) else []
    no_speech = not align.get("lines") and not _clean
    add("实际查看关键帧", sem_filled,
        f"viewed_frames={len(sem.get('viewed_frames',[])) if sem else 0}")
    add("视觉语义分析完成", sem_filled and (bool(sem.get("line_relations")) or no_speech),
        "不适用(无已确认台词)" if no_speech else
        "line_relations 条数=%d" % (len(sem.get("line_relations", [])) if sem else 0))
    removed = [f["text"] for f in supp.get("flags", []) if f.get("removed") or f.get("status")=="pending_review"]
    # 被移除文本不得出现在逐镜表台词列/时间轴台词(报告第三部分的复核说明可提及)
    shot_section = report.split("## 二、逐镜拆解")[-1].split("## 三、")[0] if "## 二" in report else ""
    tl_lines = " ".join(r.get("台词", "") for r in tl.get("rows", []))
    # 精确检查: 逐镜表台词列与 timeline 台词中出现被移除的独立句段
    leak_detail = []
    for t in removed:
        if re.search(r"\|\s*[^|]*" + re.escape(t) + r"\s*(\||/)", shot_section) or \
           any(seg.strip() == t for seg in tl_lines.split("/")):
            leak_detail.append(t)
    add("使用校正稿(被移除文本未泄漏)", not leak_detail, f"泄漏={leak_detail} 被移除={removed}")
    events = (sem or {}).get("internal_events", [])
    rows=tl.get("rows",[])
    filled_shots={s.get("shot") for s in (sem or {}).get("shots",[]) if str(s.get("content") or "").strip()}
    add("逐镜画面与风格", bool(rows) and all(r["shot"] in filled_shots for r in rows) and bool((sem or {}).get("style")))
    add("镜头内部事件分析", bool(events) and all(e.get("end",0)>e.get("start",0) and e.get("event") for e in events), f"事件段={len(events)}")
    timed = len(re.findall(r"\d+(?:\.\d+)?\s*[-–~]\s*\d+(?:\.\d+)?s|\d+(?:\.\d+)?s", report))
    add("具体时间依据", timed >= 5, f"时间标注数={timed}")
    add("针对性制作建议", bool((sem or {}).get("production_guidance")),
        "visual_semantics.production_guidance")
    body = report.split("## 七、报告质量检查")[0]  # 质量检查节自身含检查项名称,不算占位符
    found_ph = [p for p in PLACEHOLDERS if p in body]
    add("无模板占位符", not found_ph, f"残留={found_ph}")
    # 模块矛盾: 对齐行数 vs 校正稿行数; 声音覆盖合计
    clean_p = os.path.join(out_dir, "transcript_clean.txt")
    clean_lines = [l for l in open(clean_p).read().splitlines() if l.strip()] if os.path.exists(clean_p) else []
    align_lines = align.get("lines", [])
    contra = []
    if clean_lines and len(clean_lines) != len(align_lines):
        contra.append(f"校正稿{len(clean_lines)}句 vs 对齐{len(align_lines)}句")
    cov = audio.get("coverage") or {}
    if audio and not audio.get("no_audio") and "unknown_ratio" not in audio:
        contra.append("audio_classification 缺 unknown_ratio(V2.0旧格式)")
    add("模块数据无矛盾", not contra, "; ".join(contra))
    add("声音覆盖说明(含未知)", bool(cov or audio.get("no_audio")), "无音轨" if audio.get("no_audio") else f"coverage={cov}")
    # ---- V2.1.1 数值一致性与时间逻辑 ----
    tl_dur = tl.get("duration") or audio.get("duration") or 0
    num_problems = []
    cov2 = audio.get("coverage") or {}
    if cov2:
        for k in ("speech","music_candidate","silence","unknown"):
            v = cov2.get(k)
            if v is not None and not (0 <= v <= 1): num_problems.append(f"coverage.{k}={v} 超出[0,1]")
        # unknown 定义: 非静音非人声非音乐候选 => speech+music+silence+unknown-overlaps 应≈1+overlap
        tot = sum(cov2.get(k,0) for k in ("speech","music_candidate","silence","unknown"))
        expect = 1 + cov2.get("speech_music_overlap",0)
        if abs(tot-expect) > 0.03:
            num_problems.append(f"声音占比和={tot:.3f},应≈1+重叠{expect:.3f}(多标签重叠已计)")
        if abs((audio.get("unknown_ratio") or 0) - cov2.get("unknown",0)) > 0.001:
            num_problems.append("unknown_ratio 与 coverage.unknown 不一致")
        if abs((audio.get("speech_ratio") or 0) - cov2.get("speech",0)) > 0.001:
            num_problems.append("speech_ratio 与 coverage.speech 不一致")
    rows = tl.get("rows", [])
    if rows and tl_dur:
        span = sum(r["end"]-r["start"] for r in rows)
        if abs(span-tl_dur) > 0.2: num_problems.append(f"镜头总时长{span:.2f}s vs 视频时长{tl_dur}s")
    add("数值一致性(占比/时长/模块间)", not num_problems, "; ".join(num_problems) or "占比和与重叠核算一致")
    time_problems = []
    def check_segs(name, segs):
        prev_end = None
        for sg in segs or []:
            if sg.get("start") is None or sg.get("end") is None: continue
            if sg["end"] < sg["start"]: time_problems.append(f"{name} {sg['start']}-{sg['end']} 终点早于起点")
            if tl_dur and (sg["start"] < -0.01 or sg["end"] > tl_dur+0.6):
                time_problems.append(f"{name} {sg['start']}-{sg['end']} 超出视频时长{tl_dur}")
            if prev_end is not None and sg["start"] < prev_end-0.01:
                time_problems.append(f"{name} 区间非单调/重叠 {sg['start']}<{prev_end}")
            prev_end = max(prev_end or 0, sg["end"])
    check_segs("镜头", rows)
    check_segs("VAD人声", audio.get("speech_segments"))
    check_segs("未知声音", audio.get("unknown_segments"))
    lines = align.get("lines", [])
    prev_start = None
    for l in lines:
        if l["end"] < l["start"]: time_problems.append(f"台词「{l['text']}」ASR终点早于起点")
        if prev_start is not None and l["start"] < prev_start:
            time_problems.append("台词ASR起点非单调递增")
        prev_start = l["start"]
        t = l.get("times") or {}
        vad = (t.get("vad_speech") or {}).get("span")
        if vad and vad["end"] < vad["start"]: time_problems.append(f"台词「{l['text']}」VAD区间倒置")
        sub = t.get("subtitle")
        if sub and sub.get("end") is not None and sub["end"] < sub["start"]:
            time_problems.append(f"台词「{l['text']}」字幕区间倒置")
        # 台词与VAD关系: 校正稿台词应与VAD有重叠或已解释
        if audio.get("speech_segments") and not vad and not t.get("discrepancy_notes"):
            time_problems.append(f"台词「{l['text']}」无VAD重叠且无解释")
    check_segs("视觉事件", (sem or {}).get("internal_events"))
    add("时间逻辑(单调/范围/台词-VAD关系)", not time_problems, "; ".join(time_problems) or "无倒置/越界/非单调")
    four_ok = no_speech or (bool(lines) and all((l.get("times") or {}).get("asr_segment") for l in lines) \
        and "四种时间对照" in report and "ASR分段" in report and "VAD" in report)
    add("四种时间标注与差异解释", four_ok,
        "不适用(无已确认台词)" if no_speech else
        (f"台词{len(lines)}句均含times字段" if four_ok else "缺times字段或报告无四种时间表"))
    fi = load("frame_inventory.json") or {}
    fi_ok = all(k in fi for k in ("image_files_viewed","contact_sheet_frames_generated",
                "extra_frames_generated","extra_frames_viewed")) and "画面证据盘点" in report
    for g,v in [("contact_sheet_frames_generated","contact_frames_viewed"),
                ("opening_sheet_frames_generated","opening_frames_viewed"),
                ("extra_frames_generated","extra_frames_viewed")]:
        if isinstance(fi.get(g),(int,float)) and isinstance(fi.get(v),(int,float)) and fi[v]>fi[g]:
            fi_ok=False  # V2.2:查看数>有效帧数 验收失败/部分完成
    add("帧数盘点(文件/联系表/补帧分开)", fi_ok, f"frame_inventory={ {k:fi.get(k) for k in ('image_files_viewed','contact_sheet_frames_generated','contact_frames_viewed','extra_frames_generated','extra_frames_viewed')} }")
    single_ok = ("不归纳创作者稳定规律" in report) and not re.search(
        r"创作者(的)?(稳定|一贯|总是|习惯).{0,6}(规律|手法|风格)", report.split("不归纳创作者稳定规律")[0])
    add("单片措辞(不归纳创作者规律)", single_ok, "报告含单片声明" if single_ok else "缺单片声明或有越界归纳措辞")
    abc_ok = all(x in report for x in ("A实测","B模型","C解读"))
    add("A/B/C证据分级标注", abc_ok, "各节标题标注" if abc_ok else "缺证据分级标注")
    card_ok = os.path.exists(os.path.join(out_dir,"style_card.md"))
    add("风格卡片已生成", card_ok, "style_card.md" if card_ok else "缺 style_card.md")
    required = items if depth == "deep" else [i for i in items if i["item"] in
                ("使用校正稿(被移除文本未泄漏)", "模块数据无矛盾")]
    passed = all(i["ok"] for i in required)
    return {"version": "2.1.1", "depth": depth, "passed": passed, "no_speech": no_speech,
            "status": "完整" if passed else "部分完成",
            "items": items,
            "note": "deep 未通过项存在时报告必须显著标记部分完成;补齐视觉语义后重跑 av2 生成最终报告。"}

if __name__ == "__main__":
    import sys
    r = check(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "deep")
    print(json.dumps(r, ensure_ascii=False, indent=1))
