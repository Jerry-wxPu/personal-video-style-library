#!/usr/bin/env python3
"""V2 台词-画面对齐 + ASR幻觉抑制。
程序只算时间关系(证据A);语义关系字段默认"证据不足",由主会话看图后填回(证据C)。
关键词提取为词表+正则启发式(证据B)。缺词级时间戳降级句段级。
"""
import json, os, re, subprocess

KEYWORD_LEXICON={
 "转折":["但是","可是","然而","却","直到","突然","结果","原来","没想到","反而","终于"],
 "强调":["真的","非常","特别","最","太","直接","居然","竟然","一定","千万"],
 "情绪":["开心","难过","害怕","生气","喜欢","讨厌","幸福","孤独","焦虑","感动","惊讶","失落"],
 "动作":["走","跑","看","望","听","说","笑","哭","坐","站","拿","放","打开","关上","告诉","出现","消失"],
 "地点":["世界","家里","学校","街上","窗边","雪地","海边","城市","房间"],
 "人物":["我","你","他","她","我们","有人","妈妈","爸爸","朋友","老师"],
}
VISUAL_HINTS=["雪","雨","海","光","门","窗","手","脸","眼睛","花","月亮","太阳","珍珠","镜子"]

def extract_keywords(text):
    found=[]
    for cat,words in KEYWORD_LEXICON.items():
        for w in words:
            for m in re.finditer(re.escape(w),text):
                found.append({"word":w,"category":cat,"char_index":m.start()})
    for w in VISUAL_HINTS:
        for m in re.finditer(re.escape(w),text):
            found.append({"word":w,"category":"视觉元素","char_index":m.start()})
    for m in re.finditer(r"\d+(?:\.\d+)?",text):
        found.append({"word":m.group(),"category":"数字","char_index":m.start()})
    return sorted(found,key=lambda x:x["char_index"])

def shots_from_cuts(cuts,duration):
    pts=[0.0]+sorted(cuts)+[duration]
    return [{"shot":i+1,"start":round(pts[i],3),"end":round(pts[i+1],3)} for i in range(len(pts)-1)]

def align(transcript,cuts,duration,sample_seconds=None,offset=0.0,vad_segments=None,subtitle_segments=None,visual_events=None):
    """transcript: {segments:[{start,end,text}],words:[{start,end,word}]}"""
    shots=shots_from_cuts(cuts,duration)
    words=transcript.get("words") or []
    level="word" if words else "segment"
    rows=[]
    for seg in transcript.get("segments",[]):
        s,e=seg["start"]+offset,seg["end"]+offset
        overlaps=[]
        for sh in shots:
            ov=max(0.0,min(e,sh["end"])-max(s,sh["start"]))
            if ov>0:
                overlaps.append({"shot":sh["shot"],"overlap_seconds":round(ov,3),
                    "overlap_ratio_of_line":round(ov/max(0.001,e-s),3),
                    "keyframes":[t for t in (sample_seconds or []) if sh["start"]<=t<sh["end"]]})
        kws=extract_keywords(seg.get("text",""))
        # keyword time: word-level if available else proportional estimate (marked)
        seg_words=[w for w in words if s-0.2<=w["start"]+offset<=e+0.2]
        for kw in kws:
            kw["at"]=None; kw["at_source"]="证据不足"
            for w in seg_words:
                if kw["word"] in w.get("word",""):
                    kw["at"]=round(w["start"]+offset,3); kw["at_source"]="词级时间戳(A)"; break
            if kw["at"] is None and seg.get("text"):
                kw["at"]=round(s+(e-s)*kw["char_index"]/max(1,len(seg["text"])),3)
                kw["at_source"]="句内比例估计(B,非实测)"
            kw["frame_times"]=[round(kw["at"]+d,3) for d in (-0.3,0,0.3)]
        nearest_cut=None
        if cuts:
            c=min(cuts,key=lambda x:abs(x-e)); nearest_cut={"cut_at":c,"line_end_minus_cut":round(e-c,3)}
        # V2.1.1 四种时间区分: ASR分段 / VAD实际人声 / 字幕显示 / 视觉事件,各自标注来源
        vad_ov=[{"start":v["start"],"end":v["end"]} for v in (vad_segments or [])
                if min(e,v["end"])-max(s,v["start"])>=min(0.3,0.5*(v["end"]-v["start"]))]
        # VAD段可能跨句:保留与本句重叠的完整VAD段,并给出重叠区间
        vad_span=({"start":min(v["start"] for v in vad_ov),"end":max(v["end"] for v in vad_ov)}
                  if vad_ov else None)
        word_span=({"start":round(min(w["start"]+offset for w in seg_words),3),
                    "end":round(max(w["end"]+offset for w in seg_words),3)} if seg_words else None)
        sub=None
        for cand in (subtitle_segments or []):
            if cand.get("text") and (cand["text"] in seg.get("text","") or seg.get("text","") in cand["text"]):
                sub=cand; break
        if sub is None and subtitle_segments:
            idx=len(rows)
            if idx<len(subtitle_segments): sub=subtitle_segments[idx]
        vis=[{"start":v.get("start"),"end":v.get("end"),"event":v.get("event","")}
             for v in (visual_events or [])
             if v.get("start") is not None and min(e,v.get("end",0))-max(s,v["start"])>0]
        disc=[]
        voice_start=(vad_span or word_span or {}).get("start")
        if voice_start is not None and voice_start-s>0.3:
            disc.append(f"ASR分段起点{s:.2f}s早于实际人声{voice_start:.2f}s共{voice_start-s:.2f}s:分段含开口前静音/环境音,分段起点不等于开口时刻")
        if vad_span and abs(vad_span["end"]-e)>0.3:
            disc.append(f"ASR分段终点{e:.2f}s与VAD人声终点{vad_span['end']:.2f}s差{abs(vad_span['end']-e):.2f}s:以VAD为实际发声结束,ASR终点含尾音/停顿切分")
        if sub and voice_start is not None:
            d=voice_start-sub["start"]
            if d>0.2: disc.append(f"字幕{sub['start']:.2f}s出现,早于人声{voice_start:.2f}s共{d:.2f}s:字幕先行(埋梗/预读),非时间错误")
            elif d<-0.2: disc.append(f"字幕{sub['start']:.2f}s出现,晚于人声{voice_start:.2f}s共{-d:.2f}s:字幕延迟")
            if sub.get("end") is not None and abs(sub["end"]-e)>0.3:
                disc.append(f"字幕消失{sub['end']:.2f}s与ASR分段终点{e:.2f}s不同:字幕停留时长由剪辑决定,不等于发声时长")
        if not vad_ov: disc.append("本句无重叠VAD人声段:实际发声时间证据不足,仅有ASR分段时间(B)")
        if not sub: disc.append("字幕显示时间未确认(未看图填写subtitle_segments):证据不足,不以ASR时间冒充字幕时间")
        times={
         "asr_segment":{"start":round(s,3),"end":round(e,3),"source":"ASR分段(B模型判断)","note":"识别引擎切分区间,可能含人声前后静音/环境音"},
         "asr_words":({**word_span,"source":"ASR词级时间戳(B模型判断)"} if word_span else None),
         "vad_speech":({"segments":vad_ov,"span":vad_span,"source":"Silero VAD实际人声(B模型判断)"} if vad_ov else None),
         "subtitle":({"start":sub.get("start"),"end":sub.get("end"),"text":sub.get("text",""),
                      "source":"字幕显示(C看图确认,约数)"} if sub else None),
         "visual_events":vis,
         "visual_events_source":"视觉事件(C看图划分)" if vis else "证据不足(未填internal_events或无重叠)",
         "discrepancy_notes":disc}
        rows.append({"start":round(s,3),"end":round(e,3),"text":seg.get("text",""),
            "time_source":"start/end=ASR分段时间(B);实际人声/字幕/视觉事件见times字段,不得混用","times":times,
            "shots":overlaps,"keywords":kws,"nearest_cut_to_line_end":nearest_cut,
            "semantic_relation":"证据不足","semantic_note":"待主会话实际查看关键帧后填写:同步/画面提前/画面延迟/台词解释画面/画面补充台词/反差/视觉隐喻/无明显对应/证据不足",
            "evidence":"时间关系A(程序计算);关键词B(词表启发式);语义C(待看图)"})
    return {"version":"2.1.1","alignment_level":level,"offset_applied":offset,"shots":shots,"lines":rows,
            "cut_frame_times":[{"cut_at":c,"frame_times":[round(c+d,3) for d in (-0.3,0,0.3)]} for c in cuts],
            "note":"原始视频须保留到补帧完成;未实际查看的画面不得编造语义关系。四种时间(ASR分段/VAD人声/字幕显示/视觉事件)分别见每行times,差异解释见discrepancy_notes。"}

def extract_frames(video,times,out_dir,prefix="frame"):
    os.makedirs(out_dir,exist_ok=True); made=[]
    for t in times:
        if t<0: continue
        p=os.path.join(out_dir,f"{prefix}_{t:.2f}.jpg")
        r=subprocess.run(["ffmpeg","-y","-v","error","-ss",str(t),"-i",video,"-frames:v","1","-q:v","3",p],capture_output=True)
        if r.returncode==0 and os.path.exists(p): made.append({"at":t,"path":p})
    return made

def adaptive_frame_times(shots,events=None,max_frames=40):
    """长镜头/变化丰富镜头自适应补帧时间点。"""
    times=[]
    for sh in shots:
        d=sh["end"]-sh["start"]
        n=1 if d<2 else 2 if d<5 else min(6,int(d//2)+1)
        for i in range(n):
            times.append(round(sh["start"]+d*(i+0.5)/n,3))
    for ev in (events or []):
        times += [round(ev+d,3) for d in (-0.3,0.3)]
    times=sorted(set(t for t in times if t>=0))
    if len(times)>max_frames:
        step=len(times)/max_frames; times=[times[int(i*step)] for i in range(max_frames)]
    return times

SUSPECT_SHORT={"啊","嗯","哦","呃","唉","哈","呀","哇"}
def suppress_hallucinations(transcript,audio_class):
    """ASR×VAD交叉验证。保留原始,输出校正稿与原因;不因短/有音乐单独删除。"""
    speech=audio_class.get("speech_segments",[])
    probs=audio_class.get("speech_prob_0p1s",[])
    def vad_overlap(s,e):
        ov=0.0
        for seg in speech: ov+=max(0.0,min(e,seg["end"])-max(s,seg["start"]))
        return ov/max(0.001,e-s)
    def mean_prob(s,e):
        if not probs: return None
        idx=[i for i in range(int(s*10),max(int(s*10)+1,int(e*10))) if i<len(probs)]
        return round(sum(probs[i] for i in idx)/len(idx),3) if idx else None
    kept,flagged=[],[]
    for seg in transcript.get("segments",[]):
        s,e,text=seg["start"],seg["end"],seg.get("text","").strip()
        ov=vad_overlap(s,e); mp=mean_prob(s,e)
        reasons=[]
        if ov<0.1: reasons.append(f"与VAD语音区间重叠仅{ov:.0%}")
        if mp is not None and mp<0.25: reasons.append(f"平均语音概率低({mp})")
        if text in SUSPECT_SHORT: reasons.append("可疑短词")
        in_music=any(m["start"]<=s and e<=m["end"]+0.5 for m in audio_class.get("music_segments",[]))
        if in_music: reasons.append("落在音乐候选区间内")
        # 删除条件:非语音证据强(重叠<10% 且 概率<0.25) 且 (短词或纯音乐区);否则只标记保留
        strong_non_speech = ov<0.1 and (mp is None or mp<0.25)
        # 单字短词跨度>=2s且语音概率低:典型片尾幻觉
        long_short_hallucination = text in SUSPECT_SHORT and (e-s)>=2.0 and mp is not None and mp<0.25 and ov<0.3
        if long_short_hallucination: reasons.append("单字跨度异常长(>=2s)")
        if (strong_non_speech and (text in SUSPECT_SHORT or in_music)) or long_short_hallucination:
            flagged.append({**seg,"removed":True,"reasons":reasons,"vad_overlap":round(ov,3),"mean_speech_prob":mp})
        elif reasons:
            # V2.2:可疑但证据不足删除 -> 待复核,不进校正稿正文/首句/标签/特征;原始稿保留
            flagged.append({**seg,"removed":False,"status":"pending_review","reasons":reasons+["待复核:不进正文,不因语种陌生删除"],
                            "vad_overlap":round(ov,3),"mean_speech_prob":mp})
        else:
            kept.append(seg)
    return {"raw_segments":transcript.get("segments",[]),"clean_segments":kept,"flags":flagged,
            "note":"原始稿完整保留;校正仅移除强非语音证据+短词/纯音乐区的可疑结果,不因短或有背景音乐单独删除真实人声。"}
