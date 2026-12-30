#!/usr/bin/env python3
"""V2.1.1 音画联合分析编排器(四种时间区分/帧数盘点/风格卡片)(deep含联系表+视觉语义合并+质量检查)。串行执行,每模块可 --skip 关闭,失败降级不中断。
用法: python av2.py <视频> --out-dir DIR [--depth quick|standard|deep]
      [--transcript transcript.json] [--cuts 1.2,3.4] [--duration 10] [--title 标题]
      [--skip beat,audio,align] [--extract-frames]
transcript.json 格式同 speech.py 输出的 transcript.json 或 {segments,words}。
"""
import argparse, json, os, math, re, subprocess, sys, time
try:
    import resource
except ImportError:
    resource=None
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
VERSION="2.1.1"

def probe_duration(p):
    r=subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",p],capture_output=True,text=True,encoding="utf-8",errors="replace")
    try: return float(r.stdout.strip())
    except Exception: return 0.0

def write_json(path,obj): open(path,"w").write(json.dumps(obj,ensure_ascii=False,indent=1))
def srt_time(t):
    h,m,s=int(t//3600),int(t%3600//60),t%60; return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".",",")
def to_srt(segs):
    return "\n\n".join(f"{i+1}\n{srt_time(s['start'])} --> {srt_time(s['end'])}\n{s['text']}" for i,s in enumerate(segs))

def _tile(video, out_path, rate, cols, rows, opening=False):
    # Count frames entering tile. Padding and unused cells are not evidence.
    limit = ["-t", "3"] if opening else []
    result = subprocess.run([
        "ffmpeg", "-nostdin", "-y", "-hide_banner", "-nostats", "-v", "info",
        *limit, "-i", video, "-vf",
        f"fps={rate},scale=288:-1,trim=end_frame={cols*rows},showinfo,"
        f"tile={cols}x{rows}:margin=4:padding=4", "-frames:v", "1", out_path,
    ], capture_output=True)
    count = len(re.findall(rb"Parsed_showinfo_[^\]]+\]\s+n:\s*\d+", result.stderr))
    if result.returncode or not count or not os.path.isfile(out_path) or not os.path.getsize(out_path):
        raise ValueError("拼图生成失败或无法核实有效帧数")
    return count

def contact_sheet(video,out_path,fps=2,cols=5):
    """≤30s 每秒2帧全片联系表(ffmpeg tile);长片均匀取样，最多60格。"""
    dur=probe_duration(video)
    rate=fps if dur<=30 else 60/max(dur,1)
    rows=max(1,math.ceil(min(60,dur*rate)/cols))
    return _tile(video,out_path,rate,cols,rows)

def opening_sheet(video,out_path):
    return _tile(video,out_path,2,3,2,opening=True)

SEMANTICS_TEMPLATE={"filled":False,"viewed_frames":[],"viewed_image_files":[],
 "viewed_contact_frames":None,"viewed_opening_frames":None,"viewed_extra_frames":None,
 "subtitle_segments":[{"start":0,"end":0,"text":"字幕显示时间(C看图约数,逐句填;无字幕填空列表)"}],"video_type":"","narrative_structure":"",
 "shots":[{"shot":1,"content":"","action":"","camera":"","screen_text":"","purpose":"","emotion":""}],
 "internal_events":[{"start":0,"end":0,"event":"主体动作/表情/视线/运镜/缩放/构图/光影/字幕/元素增减/情绪转折/反差","line":"","purpose":""}],
 "line_relations":[{"start":0,"end":0,"text":"","relation":"同步/画面提前/画面延迟/台词解释画面/画面补充台词/反差/视觉隐喻/无明显对应/证据不足",
   "picture":"","fit":"","keyword_trigger":"","contrast":"","emotion":"","intent":"","transfer":""}],
 "hook_first_3s":{"first_frame":"","first_visual_change":"","technique":""},
 "pauses_note":"","style_tags":{},"content_tags":[],"style":{},"production_guidance":{},
 "note":"实际看图后在 viewed_image_files 逐个列出 frame_inventory.json 中的文件名，填写查看数并设 filled=true。未填写时报告标记部分完成。"}

def run(video,out_dir,depth="standard",transcript=None,cuts=None,duration=None,title="",skip=(),extract_frames=False,report=None,refresh=False):
    os.makedirs(out_dir,exist_ok=True)
    dur=duration or probe_duration(video)
    rep={}
    if report and os.path.exists(report):
        rep=json.load(open(report))
        cuts=cuts if cuts is not None else rep.get("cuts") or rep.get("cut_seconds") or []
        dur=dur or rep.get("duration",0)
    cuts=cuts or []
    stats={}; t0=time.time()
    def timed(name,fn):
        s=time.time()
        try:
            r=fn(); stats[name]={"seconds":round(time.time()-s,2),"ok":True}; return r
        except Exception as e:
            stats[name]={"seconds":round(time.time()-s,2),"ok":False,"error":str(e)[:200]}; return None
    audio_class=None; beat=None; alignment=None; suppression=None
    semantics=None; sem_path=os.path.join(out_dir,"visual_semantics.json")
    if os.path.exists(sem_path):
        with open(sem_path,encoding="utf-8-sig") as f: semantics=json.load(f)
    if refresh:
        for kind in ("audio_classification","beat_analysis"):
            path=os.path.join(out_dir,kind+".json")
            if os.path.isfile(path):
                with open(path,encoding="utf-8") as stream:
                    if kind=="audio_classification": audio_class=json.load(stream)
                    else: beat=json.load(stream)
        extract_frames=False
    if not refresh and depth!="quick" and "audio" not in skip:
        import audio_classification
        audio_class=timed("audio_classification",lambda: audio_classification.classify(video))
        if audio_class: write_json(os.path.join(out_dir,"audio_classification.json"),audio_class)
    if not refresh and depth=="deep" and "beat" not in skip:
        import beat_analysis
        beat=timed("beat_analysis",lambda: beat_analysis.analyze(video,cuts=cuts or None))
        if beat: write_json(os.path.join(out_dir,"beat_analysis.json"),beat)
    if semantics and not semantics.get("filled"):
        semantics=None
    if transcript and "align" not in skip:
        import av_alignment
        tr=json.load(open(transcript)) if isinstance(transcript,str) else transcript
        if "segments" not in tr and "transcript" in tr: tr=tr["transcript"]
        # 先幻觉抑制,再用校正稿对齐(原始稿独立保存,不进逐镜表/时间轴)
        raw=tr.get("segments",[])
        open(os.path.join(out_dir,"transcript_raw.txt"),"w").write(
            "\n".join(f"[{s['start']}-{s['end']}] {s['text']}" for s in raw))
        if audio_class and audio_class.get("vad_engine")=="silero-vad-onnx":
            suppression=timed("hallucination_suppression",
                lambda: av_alignment.suppress_hallucinations(tr,audio_class))
        clean=suppression["clean_segments"] if suppression else raw
        removed_spans=[(f["start"],f["end"]) for f in (suppression or {}).get("flags",[]) if f.get("removed") or f.get("status")=="pending_review"]
        clean_tr={"segments":clean,"words":[w for w in tr.get("words",[])
                  if not any(a<=w.get("start",-1)<b for a,b in removed_spans)]}
        alignment=timed("av_alignment",lambda: av_alignment.align(clean_tr,cuts,dur,
            vad_segments=(audio_class or {}).get("speech_segments"),
            subtitle_segments=(semantics or {}).get("subtitle_segments"),
            visual_events=(semantics or {}).get("internal_events")))
        if alignment: write_json(os.path.join(out_dir,"av_alignment.json"),alignment)
        open(os.path.join(out_dir,"transcript_clean.txt"),"w").write(
            "\n".join(f"[{s['start']}-{s['end']}] {s['text']}" for s in clean))
        open(os.path.join(out_dir,"transcript_clean.srt"),"w").write(to_srt(clean))
        if suppression: write_json(os.path.join(out_dir,"hallucination_flags.json"),suppression)
        if extract_frames and alignment:
            times=av_alignment.adaptive_frame_times(alignment["shots"])
            for line in alignment["lines"]:
                for kw in line["keywords"]: times+=kw["frame_times"]
            for c in alignment["cut_frame_times"]: times+=c["frame_times"]
            made=timed("extract_frames",lambda: av_alignment.extract_frames(
                video,sorted(set(t for t in times if 0<=t<dur))[:60],os.path.join(out_dir,"av_frames")))
            if made is not None: stats["frames_extracted"]=len(made)
    # timeline + report (need alignment skeleton even without transcript)
    if alignment is None:
        import av_alignment
        alignment=av_alignment.align({"segments":[]},cuts,dur)
    if rep.get("audio",{}).get("status")=="no_audio":
        audio_class={"labels":["无音轨"],"speech_segments":[],"music_segments":[],"no_audio":True}
        write_json(os.path.join(out_dir,"audio_classification.json"),audio_class)
    audio_class=audio_class or {"labels":["未分析或分析失败"],"speech_segments":[],"music_segments":[]}
    if rep.get("speech_engine"):
        audio_class["transcription_status"]=rep["speech_engine"]
    import frame_inventory as fi_mod
    if depth=="deep" and not refresh:
        contact=timed("contact_sheet",lambda: contact_sheet(video,os.path.join(out_dir,"contact_sheet.jpg")))
        opening=timed("opening_sheet",lambda: opening_sheet(video,os.path.join(out_dir,"opening_sheet.jpg")))
        # Keep the generation record independent of editable viewing declarations.
        write_json(os.path.join(out_dir,"frame_sources.json"),{
            "contact_sheet.jpg":contact, "opening_sheet.jpg":opening,
            "av_frames":fi_mod.extra_files(out_dir)})
        if not semantics and not os.path.exists(sem_path):
            write_json(sem_path,SEMANTICS_TEMPLATE)
    # 帧数盘点: 生成数统计全部可查看来源(证据拼图+av2拼图+联系表+补帧),
    # 查看声明逐文件核验(文件存在或档案记录/帧数不超该文件),见 frame_inventory.py
    frame_inventory=fi_mod.build(out_dir,dur,depth,semantics or {})
    if not frame_inventory["verification"]["ok"]:
        semantics=None
    write_json(os.path.join(out_dir,"frame_inventory.json"),frame_inventory)
    import timeline as tl_mod
    tl=tl_mod.build_timeline(dur,cuts,alignment,audio_class,beat,semantics=semantics)
    write_json(os.path.join(out_dir,"timeline.json"),tl)
    open(os.path.join(out_dir,"timeline.csv"),"w").write(tl_mod.timeline_csv(tl))
    open(os.path.join(out_dir,"timeline.html"),"w").write(
        tl_mod.render_html(tl,audio_class,beat,alignment,title=title or "音画时间轴"))
    meta={"title":title or os.path.basename(video),"params":{"depth":depth,"skip":list(skip),"version":VERSION}}
    report_path=os.path.join(out_dir,"av_analysis.md")
    open(report_path,"w").write(
        tl_mod.render_report(meta,tl,alignment,audio_class,beat,suppression,semantics=semantics,frame_inventory=frame_inventory))
    # 风格卡先于质量检查生成(交付物三件套:报告+HTML+风格卡)
    _pre_profile={"duration":dur,"shots":len(tl["rows"]),
      "avg_shot_seconds":round(dur/max(1,len(tl["rows"])),2),
      "cut_sync_rate":(beat.get("cut_sync") or {}).get("sync_rate_le100ms") if beat else None}
    open(os.path.join(out_dir,"style_card.md"),"w").write(
        tl_mod.render_style_card(meta,_pre_profile,semantics,audio_class,beat,alignment,frame_inventory))
    quality=None
    if depth=="deep":
        import report_quality
        quality=report_quality.check(out_dir,depth)
        write_json(os.path.join(out_dir,"report_quality.json"),quality)
        open(report_path,"w").write(tl_mod.render_report(
            meta,tl,alignment,audio_class,beat,suppression,semantics=semantics,quality=quality,frame_inventory=frame_inventory))
        stats["report_status"]=quality["status"]
    profile={"version":VERSION,"title":meta["title"],"duration":dur,"shots":len(tl["rows"]),
      "avg_shot_seconds":round(dur/max(1,len(tl["rows"])),2),"cuts":cuts,
      "audio_labels":audio_class.get("labels"),"speech_ratio":audio_class.get("speech_ratio"),
      "music_coverage":audio_class.get("music_coverage"),"unknown_ratio":audio_class.get("unknown_ratio"),
      "bpm":beat.get("bpm") if beat and beat.get("reliable") else None,
      "cut_sync_rate":(beat.get("cut_sync") or {}).get("sync_rate_le100ms") if beat else None,
      "params":meta["params"],"module_stats":stats}
    profile["frame_inventory"]=frame_inventory
    profile["scope_note"]="单条视频特征;创作者稳定规律须多片 compare 归纳"
    write_json(os.path.join(out_dir,"style_profile_v2.json"),profile)
    open(os.path.join(out_dir,"style_card.md"),"w").write(
        tl_mod.render_style_card(meta,profile,semantics,audio_class,beat,alignment,frame_inventory))
    write_json(os.path.join(out_dir,"style_card.json"),
        {"version":VERSION,"title":meta["title"],"scope":"single_video_features_only",
         "profile":profile,"style":(semantics or {}).get("style",{}),
         "evidence_legend":"A实测/B模型判断/C创作解读"})
    stats["total_seconds"]=round(time.time()-t0,2)
    stats["peak_rss_mb"]=(round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=="darwin" else 1024)) if resource else None)
    return {"out_dir":out_dir,"profile":profile,"stats":stats}

if __name__=="__main__":
    ap=argparse.ArgumentParser(); ap.add_argument("video"); ap.add_argument("--out-dir",required=True)
    ap.add_argument("--depth",choices=["quick","standard","deep"],default="standard")
    ap.add_argument("--transcript"); ap.add_argument("--cuts",default=""); ap.add_argument("--duration",type=float)
    ap.add_argument("--title",default=""); ap.add_argument("--skip",default="")
    ap.add_argument("--extract-frames",action="store_true"); ap.add_argument("--report")
    a=ap.parse_args()
    r=run(a.video,a.out_dir,a.depth,a.transcript,
          [float(x) for x in a.cuts.split(",") if x] or None,a.duration,a.title,
          tuple(x for x in a.skip.split(",") if x),a.extract_frames,a.report)
    print(json.dumps(r,ensure_ascii=False))
