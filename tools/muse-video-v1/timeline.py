#!/usr/bin/env python3
"""V2 统一音画时间轴 + 拉片报告 + HTML可视化。A实测/B模型/C解读严格区分。"""
import csv, html, io, json, os

def build_timeline(duration,cuts,alignment,audio_class,beat,notes_shots=None,semantics=None):
    shots=alignment.get("shots",[]) if alignment else []
    lines=alignment.get("lines",[]) if alignment else []
    beats=beat.get("beats",[]) if beat and beat.get("reliable") else []
    def in_segs(t,segs): return any(s["start"]<=t<s["end"] for s in segs)
    rows=[]
    for sh in shots:
        mid=(sh["start"]+sh["end"])/2
        line_texts=[l["text"] for l in lines if any(o["shot"]==sh["shot"] for o in l["shots"])]
        kws=[k["word"] for l in lines for k in l["keywords"] if sh["start"]<= (k["at"] or -1) <sh["end"]]
        nearest=None
        if beats:
            b=min(beats,key=lambda x:abs(sh["start"]-x)); nearest={"beat":b,"deviation":round(sh["start"]-b,3)}
        note=next((n for n in (notes_shots or []) if n.get("shotNo")==sh["shot"]),{})
        sem_shot=next((n for n in ((semantics or {}).get("shots") or []) if n.get("shot")==sh["shot"]),{})
        note={**note,**{k:v for k,v in sem_shot.items() if k!="shot"}}
        rels=[r.get("relation","") for r in ((semantics or {}).get("line_relations") or [])
              if sh["start"]<=r.get("start",-1)<sh["end"]]
        rows.append({"shot":sh["shot"],"start":sh["start"],"end":sh["end"],
          "画面内容":note.get("content","证据不足(未做视觉语义)"),"人物动作":note.get("action","证据不足"),
          "运镜方式":note.get("camera","证据不足"),"台词":" / ".join(line_texts),
          "关键词":kws,"屏幕文字":note.get("screen_text","证据不足"),
          "人声状态":"有" if in_segs(mid,audio_class.get("speech_segments",[])) else "无/未检出",
          "背景音乐状态":"候选有" if in_segs(mid,audio_class.get("music_segments",[])) else "未检出",
          "音效事件":"未单独分类(降级)","最近节拍":nearest,
          "转场方式":note.get("transition","硬切(切点检测)" if sh["shot"]>1 else "开场"),
          "台词与画面关系":"; ".join(rels) if rels else "证据不足","剪辑目的":note.get("purpose","证据不足"),
          "情绪变化":note.get("emotion","证据不足"),"证据来源":"A:切点/时间重叠;B:VAD/音乐候选/节拍;C:画面语义"+("已看图填写" if semantics and semantics.get("filled") else "未填"),
          "判断可信度":"时间高/语义"+("中高(已看图)" if semantics and semantics.get("filled") else "低(未看图)")})
    return {"version":"2.1","duration":duration,"rows":rows,
            "legend":"A程序实测 B模型/特征推断 C创作解读(待主会话看图填写)"}

def timeline_csv(tl):
    buf=io.StringIO(); rows=tl["rows"]
    if not rows: return ""
    fields=list(rows[0].keys())
    w=csv.DictWriter(buf,fieldnames=fields); w.writeheader()
    for r in rows: w.writerow({k:(json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v) for k,v in r.items()})
    return buf.getvalue()

def render_html(tl,audio_class,beat,alignment,title="音画时间轴"):
    dur=max(0.1,tl["duration"]); W=1100
    def x(t): return round(60+t/dur*(W-80),1)
    def esc(s): return html.escape(str(s))
    parts=[f'<svg width="{W}" height="300" viewBox="0 0 {W} 300" role="img">']
    # ruler
    for i in range(0,int(dur)+1,max(1,int(dur/20))):
        parts.append(f'<line x1="{x(i)}" y1="20" x2="{x(i)}" y2="280" stroke="#ddd"/><text x="{x(i)}" y="15" font-size="10">{i}s</text>')
    def lane(y,segs,color,label):
        parts.append(f'<text x="2" y="{y+12}" font-size="11">{esc(label)}</text>')
        for s in segs:
            parts.append(f'<rect x="{x(s["start"])}" y="{y}" width="{max(2,x(s["end"])-x(s["start"]))}" height="16" fill="{color}" opacity="0.75"><title>{s["start"]}-{s["end"]}s</title></rect>')
    lane(30,[{"start":r["start"],"end":r["end"]} for r in tl["rows"]],"#4a7ebb","镜头")
    lane(60,audio_class.get("speech_segments",[]),"#5aa469","人声")
    lane(90,audio_class.get("music_segments",[]),"#c98a2d","音乐候选")
    lane(105,audio_class.get("unknown_segments",[]),"#999999","未知声音")
    _lines=alignment.get("lines",[]) if alignment else []
    lane(120,[{"start":l["start"],"end":l["end"]} for l in _lines],"#8e6cc8","ASR分段")
    lane(138,[seg for l in _lines for seg in ((l.get("times") or {}).get("vad_speech") or {}).get("segments",[])],"#2e7d4f","VAD人声")
    lane(156,[ (l.get("times") or {})["subtitle"] for l in _lines if (l.get("times") or {}).get("subtitle")],"#d2691e","字幕显示")
    for r in tl["rows"][1:]:
        parts.append(f'<line x1="{x(r["start"])}" y1="25" x2="{x(r["start"])}" y2="175" stroke="#c0392b" stroke-width="1.5"><title>切点 {r["start"]}s</title></line>')
    for b in (beat.get("beats",[]) if beat and beat.get("reliable") else []):
        parts.append(f'<circle cx="{x(b)}" cy="190" r="3" fill="#c98a2d"><title>节拍 {b}s</title></circle>')
    parts.append('<text x="2" y="193" font-size="11">节拍</text>')
    # volume curve
    vc=audio_class.get("volume_curve_db",[])
    if vc:
        pts=" ".join(f'{x(p["t"])},{250-(max(-60,min(0,p["db"]))+60)/60*60:.0f}' for p in vc)
        parts.append(f'<polyline points="{pts}" fill="none" stroke="#666" stroke-width="1.5"/>')
        parts.append('<text x="2" y="225" font-size="11">音量dB</text>')
    parts.append("</svg>")
    rows_html="".join(f"<tr><td>{r['shot']}</td><td>{r['start']}-{r['end']}s</td><td>{esc(r['台词'])}</td><td>{esc('、'.join(r['关键词']))}</td><td>{esc(r['人声状态'])}</td><td>{esc(r['背景音乐状态'])}</td><td>{esc(r['台词与画面关系'])}</td></tr>" for r in tl["rows"])
    return f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8"><title>{esc(title)}</title>
<style>body{{font-family:sans-serif;margin:20px;color:#222}}table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:4px 8px;font-size:13px}}.wrap{{overflow-x:auto}}</style></head>
<body><h2>{esc(title)}</h2><p>时长 {dur}s · 红线=切点 · 圆点=节拍 · ASR分段/VAD人声/字幕显示为三种不同时间,不可混用 · A实测/B模型/C解读见 timeline.json</p>
<div class="wrap">{''.join(parts)}</div>
<table><tr><th>镜头</th><th>时间</th><th>台词</th><th>关键词</th><th>人声</th><th>音乐</th><th>音画关系</th></tr>{rows_html}</table>
</body></html>"""

STYLE_FIELDS=["艺术表现形式","摄影与镜头语言","色彩搭配及HEX","光影和材质","构图与主体布局",
 "字体和字幕设计","画面运动与动效","声音设计","剪辑节奏","文案结构","情绪曲线",
 "视觉记忆点","标志性手法","可迁移规律"]

def inventory_text(fi):
    if (fi.get("verification") or {}).get("problems"):
        return "查看声明未通过逐文件核验，查看数暂不采用。详见 frame_inventory.json。"
    sheets="、".join(f"{s['file']} {s['frames']} 帧" for s in fi.get("sources",[])
                    if s["kind"] in ("contact","opening"))
    def count(key):
        value=fi.get(key)
        return value if value is not None else "未记录"
    return (f"声明查看 {count('image_files_viewed')} 个图片文件"
            f"（{', '.join(fi.get('viewed_files',[])) or '未列明'}）。"
            f"联系表生成 {count('contact_sheet_frames_generated')} 帧，声明查看 {count('contact_frames_viewed')} 帧。"
            f"开头拼图生成 {count('opening_sheet_frames_generated')} 帧，声明查看 {count('opening_frames_viewed')} 帧。"
            f"独立补帧生成 {count('extra_frames_generated')} 张，声明查看 {count('extra_frames_viewed')} 张。"
            + (f"分文件统计为 {sheets}。不同拼图可能包含相同画面。" if sheets else ""))

def render_report(meta,tl,alignment,audio_class,beat,suppression,semantics=None,quality=None,frame_inventory=None):
    rows=tl["rows"]; dur=tl["duration"]; sem=semantics or {}
    sem_ok=bool(sem.get("filled") and (sem.get("viewed_image_files") or sem.get("viewed_frames")))
    avg=dur/max(1,len(rows))
    first_line=alignment["lines"][0]["text"] if alignment and alignment["lines"] else "无已确认台词"
    trans=audio_class.get("transcription_status","未记录")
    trans={"off":"未启用","unavailable":"转写不可用","no_audio":"无音轨","extraction_failed":"无法取得音轨"}.get(trans,trans)
    music_enter=next((m["start"] for m in audio_class.get("music_segments",[]) if m["start"]<3),"开头3秒内未确认入乐(候选区间见声音节,不引用片尾区间)")
    first_cut=rows[1]["start"] if len(rows)>1 else "全片无切点"
    bpm=beat.get("bpm") if beat and beat.get("reliable") else "无法可靠判断"
    shot_lines="\n".join(f"| {r['shot']} | {r['start']}-{r['end']}s | {r['画面内容']} | {r['台词'] or '—'} | {r['运镜方式']} | {r['背景音乐状态']} | {r['转场方式']} | {r['剪辑目的']} |" for r in rows)
    flags=suppression.get("flags",[]) if suppression else []
    flag_text="; ".join(f"{f['start']}-{f['end']}s「{f['text']}」{'已移除' if f['removed'] else '待复核'}({','.join(f['reasons'])})" for f in flags) or ("无可疑转写" if suppression and suppression.get("raw_segments") else "无可核对结果")
    cov=audio_class.get("coverage") or {}
    cov_text=(f"人声 {cov.get('speech')} / 音乐候选 {cov.get('music_candidate')} / 静音 {cov.get('silence')} / "
              f"未知未分类 {cov.get('unknown')} / 人声音乐重叠 {cov.get('speech_music_overlap')}"
              "（多标签可重叠，占比和可>1；未知=非静音非人声非音乐候选，可能是背景音乐/环境音/音效，"
              "不能据此断言无音乐）") if cov else "无覆盖统计"
    banner="" if sem_ok else "\n> ⚠️ **部分完成：视觉语义未填**——本报告仅含程序测量(A/B)，画面语义(C)未经实际看图填写，不得作为完整深度拉片报告。补齐 visual_semantics.json 后重跑生成。\n"
    if sem_ok and quality and not quality.get("passed"):
        banner="\n> ⚠️ **部分完成**。请检查报告末尾未通过的项目。\n"
    if not sem_ok and meta["params"]["depth"]!="deep":
        banner="\n> 基础测量报告，未进行深度视觉解读。\n"
    events=sem.get("internal_events") or []
    ev_lines="\n".join(f"| {e.get('start')}-{e.get('end')}s | {e.get('event','')} | {e.get('line','—')} | {e.get('purpose','')} |" for e in events) or "| — | 证据不足（未做视觉语义） | — | — |"
    rels=sem.get("line_relations") or []
    rel_lines="\n".join(
      f"- **{r.get('start')}-{r.get('end')}s「{r.get('text','')}」**（{r.get('relation','证据不足')}）："
      f"画面：{r.get('picture','证据不足')}；配合：{r.get('fit','')}；关键词触发：{r.get('keyword_trigger','无/证据不足')}；"
      f"反差：{r.get('contrast','无')}；情绪传递：{r.get('emotion','')}；创作者意图(C)：{r.get('intent','')}；迁移：{r.get('transfer','')}"
      for r in rels) or "- 证据不足（未做视觉语义）"
    style=sem.get("style") or {}
    style_lines="\n".join(f"- {f.replace('标志性手法','本片标志性手法(单片观察)').replace('可迁移规律','可迁移手法(本片提取,待多片验证)')}：{style.get(f,'证据不足')}" for f in STYLE_FIELDS)
    hook=sem.get("hook_first_3s") or {}
    guidance=sem.get("production_guidance") or {}
    guide_lines="\n".join(f"- {k}：{v}" for k,v in guidance.items()) or "- 证据不足（未做视觉语义）"
    # 四种时间表(V2.1.1)
    def fmt_span(sp):
        return f"{sp['start']}-{sp['end']}s" if sp and sp.get('start') is not None else "证据不足"
    time_rows=[]
    for l in (alignment.get("lines",[]) if alignment else []):
        t=l.get("times") or {}
        vad=(t.get("vad_speech") or {}).get("span")
        vis=";".join(f"{v['start']}-{v['end']}s" for v in t.get("visual_events",[])) or "证据不足"
        notes=";".join(t.get("discrepancy_notes",[])) or "四种时间基本一致"
        time_rows.append(f"| {l['text']} | {fmt_span(t.get('asr_segment'))} | {fmt_span(vad)} | {fmt_span(t.get('subtitle'))} | {vis} | {notes} |")
    time_table="\n".join(time_rows)
    no_speech=not (alignment and alignment.get("lines"))
    # 无已确认台词: 不标注台词相关项(四种时间表/台词-画面语义),仅一句"无已确认台词"
    speech_section="- 无已确认台词\n" if no_speech else f"""### 四种时间对照（同一句台词不同起止时间的来源与解释）
| 台词 | ASR分段时间(B) | VAD实际人声(B) | 字幕显示时间(C看图约数) | 视觉事件时间(C) | 差异解释 |
|---|---|---|---|---|---|
{time_table}
说明：ASR分段是识别引擎切分区间，可含开口前静音/环境音，不等于开口时刻；VAD估计发声区间；字幕出现/消失由剪辑决定，可先行或延迟于人声；视觉事件为看图划分的画面变化段。四者不同是正常现象，引用时必须注明来源。

### 台词-画面语义关系（C，实际看图）
{rel_lines}
"""
    fi=frame_inventory or {}
    fi_text=inventory_text(fi)
    if (fi.get("verification") or {}).get("problems"):
        banner="\n> ⚠️ **部分完成**。画面证据盘点未通过，请核对文件和查看帧数。\n"
    q_text=""
    if quality:
        q_text="\n## 七、报告质量检查\n" + "\n".join(
          f"- {'✅' if i['ok'] else '❌'} {i['item']}（{i['detail']}）" for i in quality["items"]) + \
          f"\n- 结论：{quality['status']}\n"
    return f"""# 音画联合分析报告：{meta.get('title','未命名')}
分析版本 V2.1.1 · 参数 {json.dumps(meta.get('params',{}),ensure_ascii=False)} · 证据等级 A实测/B模型/C解读 · 台词默认校正稿（原始稿 transcript_raw.txt 独立保存）
{banner}
## 一、整体分析（A实测:时长/镜头;B模型:声音标签;C解读:类型/叙事）
- 画面证据盘点：{fi_text}
- 类型：{sem.get('video_type','证据不足')}；时长 {dur}s，镜头 {len(rows)} 个，平均镜头时长 {avg:.2f}s
- 主色调/视觉风格：{style.get('色彩搭配及HEX','证据不足')}
- 转写状态或引擎：{trans}
- 声音标签：{'、'.join(audio_class.get('labels',[]))}；覆盖：{cov_text}
- 音乐节奏：BPM {bpm}（{beat.get('note','') if beat else ''}）
- 叙事结构：{sem.get('narrative_structure','证据不足')}

## 二、逐镜拆解（画面/运镜/目的=C看图解读;台词时间=ASR分段B,实际人声见第三节四种时间表）
| 镜头 | 时间 | 画面 | 台词(校正稿) | 运镜 | 音乐 | 转场 | 剪辑目的 |
|---|---|---|---|---|---|---|---|
{shot_lines}

### 单镜头内部事件（视觉事件时间,C看图划分）
| 时间 | 视觉事件 | 对应台词 | 创作作用 |
|---|---|---|---|
{ev_lines}

## 三、音画联合分析（时间关系=A计算;ASR/VAD/音乐候选=B模型;语义关系=C解读）
{speech_section}- ASR幻觉复核：{flag_text}
- 卡点：{json.dumps(beat.get('cut_sync'),ensure_ascii=False) if beat and beat.get('cut_sync') else '无可靠节拍或无切点，未统计'}
- 停顿/留白：{sem.get('pauses_note','见 VAD 非语音段与未知声音段')}

## 四、开头3秒专项（C解读;时间注明来源）
- 第一帧视觉吸引力：{hook.get('first_frame','证据不足')}
- 第一段台词：{first_line}
- 背景音乐进入：{music_enter}
- 首次切镜：{first_cut}；首次视觉变化：{hook.get('first_visual_change','证据不足')}
- 吸引手法：{hook.get('technique','证据不足')}

## 五、本片风格特征（单条视频提取,C解读为主;不归纳创作者稳定规律）
> 本节仅描述本片特征。创作者的稳定规律须多条视频积累后经 compare_v2.py 对比归纳，单片不得下此结论；下列"可迁移"为本片手法假设，待多片验证。
{style_lines}
- 本片平均镜头长度约 {avg:.2f}s（A实测;单片数值,非创作者习惯）

## 六、原创制作指导（C解读,基于本片）
{guide_lines}
{q_text}"""


def render_style_card(meta,profile,semantics,audio_class,beat,alignment,frame_inventory=None):
    """个人风格卡片(单片): 本片特征卡,非创作者稳定规律;多片归纳走 compare_v2。"""
    sem=semantics or {}; style=sem.get("style") or {}
    sem_ok=bool(sem.get("filled") and (sem.get("viewed_image_files") or sem.get("viewed_frames")))
    lines=[f"# 风格卡片：{meta.get('title','未命名')}",
      f"分析版本 V2.1.1 · 时长 {profile.get('duration')}s · 镜头 {profile.get('shots')} 个 · 平均镜头 {profile.get('avg_shot_seconds')}s（A实测）",
      "> 单条视频特征卡：仅提取本片特征，不归纳创作者稳定规律；稳定规律须多片积累后 compare 归纳。",
      "" if sem_ok else "> ⚠️ 部分完成，视觉语义缺失或查看声明未通过核验。",
      "## 本片特征（C看图解读，缺失标证据不足）"]
    for f in STYLE_FIELDS:
        label=f.replace("标志性手法","本片标志性手法(单片观察)").replace("可迁移规律","可迁移手法(本片提取,待多片验证)")
        lines.append(f"- {label}：{style.get(f,'证据不足')}")
    lines += ["", "## 声音与节奏（B模型判断）",
      f"- 声音标签：{'、'.join(audio_class.get('labels',[]))}；人声占比 {audio_class.get('speech_ratio')} / 音乐候选覆盖 {audio_class.get('music_coverage')} / 未知 {audio_class.get('unknown_ratio')}（音乐无法确认时标未知，不硬判）",
      f"- BPM：{beat.get('bpm') if beat and beat.get('reliable') else '无法可靠判断'}；切点卡点率 {profile.get('cut_sync_rate') if profile.get('cuts') else '不适用(零切镜)'}",
      "", "## 台词时间（注明来源）"]
    if not (alignment and alignment.get("lines")):
        lines.append("- 无已确认台词")
    for l in (alignment.get("lines",[]) if alignment else []):
        t=l.get("times") or {}; vad=(t.get("vad_speech") or {}).get("span")
        def fs(sp): return f"{sp['start']}-{sp['end']}s" if sp and sp.get('start') is not None else "证据不足"
        lines.append(f"- 「{l['text']}」ASR分段 {fs(t.get('asr_segment'))} / VAD人声 {fs(vad)} / 字幕 {fs(t.get('subtitle'))}")
    fi=frame_inventory or {}
    lines += ["", "## 证据盘点",
      "- "+inventory_text(fi),
      "- 证据等级：A实测（时长/切点/覆盖计算）/ B模型判断（ASR/VAD/音乐候选/节拍）/ C创作解读（看图语义与风格）"]
    return "\n".join(lines)+"\n"
