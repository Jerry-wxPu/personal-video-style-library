#!/usr/bin/env python3
"""V2.2 个人视频风格库: SQLite 索引 + 关键帧归档 + 分类标签 + 检索 + 相似 + 评分 + 跨片归纳 + 离线HTML。
客观特征与用户主观评分分开;评分只来自用户明确反馈,未评=NULL,绝不自动评分。
用法见 GUIDE.md。"""
import argparse, hashlib, html, json, math, os, re, shutil, sqlite3, statistics, sys, time
HERE=os.path.dirname(os.path.abspath(__file__)); LIB=os.path.join(HERE,"library")
DB=os.path.join(HERE,"style_library.db"); VERSION="2.2"
SYN={"单镜头":["一镜到底","零切镜","无切镜"],"白底留白":["纯白虚空","米白虚空","大留白","白底"],"极简":["极简主义","minimal"],
"视觉隐喻":["隐喻"],"旋转揭示":["旋转"],"持续堆积":["堆积","生长"],"画面反转":["反转","揭示"],"近单色":["单色","近乎单色"]}
# 规则分类: (标签, 维度, 关键词) 依据 notes/semantics/report 文本,标 B/C 来源
RULES=[("极简概念短片","形式",["极简"] ),("三维动画","形式",["三维","概念动画"]),("白底留白","构图",["白底","纯白虚空","米白虚空","白背景"]),
("单镜头","剪辑节奏",["单镜头","一镜到底","无切镜","零切镜"]),("旋转揭示","运镜",["旋转揭示","绕轴旋转","旋转到侧面"]),("视觉隐喻","叙事结构",["隐喻","概念短片","概念动画"]),
("产出物替换","创作手法",["偷换","替换"]),("持续堆积","镜头内运动",["堆积","越堆越多"]),
("近单色","色彩",["单色","近单色"]),("大留白","构图",["留白"]),("无台词","声音",["无台词","无真实台词"]),
("哲思","情绪",["哲思"]),("荒诞幽默","情绪",["荒诞","幽默"]),("折叠转场","创作手法",["折叠转场","折叠变形"]),
("距离归零","叙事结构",["距离归零","两点重合"]),("信息卡片标注","创作手法",["信息卡"]),
("液态变形","镜头内运动",["液态"]),("线条缠绕","创作手法",["线条缠绕","曲线缠绕"]),("弧形小字","创作手法",["弧形"]),
("画面反转","叙事结构",["反转","揭示"]),("缓推","运镜",["缓慢推近","缓推"]),("固定机位","运镜",["固定机位","机位固定","基本固定"]),
("写实材质","光影材质",["写实材质"]),("冷静","情绪",["冷静"]),
("卡点剪辑","剪辑节奏",["卡点剪辑","对着起音剪"]),("黑底","构图",["黑底"]),
("意象蒙太奇","叙事结构",["蒙太奇"]),("实拍","形式",["实拍","第一视角","POV"]),
("慢动作","镜头内运动",["慢动作","慢放"]),("密集闪切","剪辑节奏",["闪切","密集闪切"])]
def db(path=DB):
    c=sqlite3.connect(path); c.row_factory=sqlite3.Row
    c.executescript("""CREATE TABLE IF NOT EXISTS videos(id TEXT PRIMARY KEY,title TEXT,platform TEXT,duration REAL,
     width INT,height INT,shots INT,created TEXT,has_speech INT,has_keyframes INT,palette TEXT,features TEXT,unified TEXT,version TEXT);
     CREATE TABLE IF NOT EXISTS tags(video_id TEXT,tag TEXT,dim TEXT,source TEXT,evidence TEXT,at REAL,manual INT DEFAULT 0,
     PRIMARY KEY(video_id,tag,dim));
     CREATE TABLE IF NOT EXISTS ratings(video_id TEXT PRIMARY KEY,overall REAL,visual REAL,editing REAL,creative REAL,
     audio REAL,liked INT,favorite INT,note TEXT,updated TEXT);
     CREATE TABLE IF NOT EXISTS rating_history(id INTEGER PRIMARY KEY AUTOINCREMENT,video_id TEXT,action TEXT,payload TEXT,ts TEXT);
     CREATE TABLE IF NOT EXISTS keyframes(video_id TEXT,path TEXT,at REAL,event TEXT,reason TEXT,source TEXT,hash TEXT,
     PRIMARY KEY(video_id,path));""")
    return c

def load(p):
    try: return json.load(open(p))
    except Exception: return None

def read_tags(d,verified=True):
    sem=load(os.path.join(d,"av2","visual_semantics.json")) or {}
    if not sem.get("filled") or not verified:
        sem={}
    notes=load(os.path.join(d,"notes.json")) or {}
    material=[notes.get("deconstruct",{}),sem.get("video_type"),sem.get("narrative_structure"),
              sem.get("internal_events"),sem.get("style"),sem.get("shots")]
    return sem, json.dumps(material,ensure_ascii=False)

def unified(d,vid):
    """统一版本化数据:实测/模型候选/视觉解读/用户确认分开。"""
    rep=load(os.path.join(d,"report.json")) or {}; av=os.path.join(d,"av2")
    ac=load(os.path.join(av,"audio_classification.json")); beat=load(os.path.join(av,"beat_analysis.json"))
    flags=(load(os.path.join(av,"hallucination_flags.json")) or {}).get("flags",[])
    sem=load(os.path.join(av,"visual_semantics.json")) or {}
    if not sem.get("filled"): sem={}
    # 1 语音:确认/待复核/已排除;待复核不进正文/标签/特征
    speech={"confirmed":[],"pending_review":[],"excluded":[]}
    raw=(load(os.path.join(av,"transcript.json")) or {}).get("segments",[])
    flagged={(f["start"],f["text"]):f for f in flags}
    for s in raw:
        f=flagged.get((s.get("start"),s.get("text")))
        if f and f.get("removed"): speech["excluded"].append({**s,"reasons":f["reasons"]})
        elif f: speech["pending_review"].append({**s,"reasons":f["reasons"],"vad_overlap":f.get("vad_overlap"),
              "note":"无可听证据确认,待复核;不作首句/正文/标签/语种/相似度特征,不因语种陌生删除"})
        else: speech["confirmed"].append(s)
    # 2 音乐区间统一口径:以 audio_classification.music_segments 为唯一来源重算覆盖
    music=None
    if ac and not ac.get("no_audio"):
        segs=ac.get("music_segments",[]); dur=rep.get("duration") or ac.get("duration") or 0
        cov=sum(s["end"]-s["start"] for s in segs)/dur if dur else 0
        music={"candidate_segments":segs,"candidate_coverage":ac.get("music_coverage",round(cov,4)),
         "reported_coverage":ac.get("music_coverage"),"speech_music_overlap":(ac.get("coverage") or {}).get("speech_music_overlap"),
         "unknown_ratio":ac.get("unknown_ratio"),"note":"候选区间为声学特征判断(B),非实测;HTML与报告同源绘制,短段不省略;覆盖按声音分析的有效时间窗统计,重叠另计",
         "enter_within_3s":any(s["start"]<3 for s in segs)}
    # 节拍候选与可靠分开:置信<0.35 或倍速歧义未确认 -> 候选,不参与匹配
    beat_u=None
    if beat:
        conf=beat.get("autocorr_confidence"); reliable=bool(beat.get("reliable")) and (conf is None or conf>=0.35)
        beat_u={"bpm_candidate":beat.get("bpm") or beat.get("bpm_candidate"),"reliable":reliable,
         "confidence":conf,"octave_ambiguity":beat.get("octave_ambiguity"),
         "cut_sync_rate":(beat.get("cut_sync") or {}).get("sync_rate_le100ms") if rep.get("cuts") else "不适用(零切镜)"}
    # Older archives may predate per-file verification. Keep them readable.
    fi=load(os.path.join(av,"frame_inventory.json")) or {}
    verified=(fi.get("verification") or {}).get("ok")
    if verified is not None and rep.get("depth")=="deep":
        import frame_inventory
        verified=frame_inventory.verify(av,fi,sem,rep.get("duration") or 0)["ok"]
    if verified is False: sem={}
    def fix_viewed(gen,viewed):
        return viewed if verified is not False and isinstance(gen,(int,float)) and type(viewed) is int and 0<=viewed<=gen else "未知"
    frames={"verified":verified,"image_files_viewed":fi.get("image_files_viewed","未记录") if verified is not False else "未知",
     "contact_generated":fi.get("contact_sheet_frames_generated","未记录"),
     "contact_viewed":fix_viewed(fi.get("contact_sheet_frames_generated"),fi.get("contact_frames_viewed")),
     "opening_generated":fi.get("opening_sheet_frames_generated","未记录"),
     "opening_viewed":fix_viewed(fi.get("opening_sheet_frames_generated"),fi.get("opening_frames_viewed")),
     "extra_generated":fi.get("extra_frames_generated","未记录"),
     "extra_viewed":fix_viewed(fi.get("extra_frames_generated"),fi.get("extra_frames_viewed")),
     "note":"逐文件盘点见 av2/frame_inventory.json。核验失败时查看数记为未知。"}
    vis=rep.get("visual") or {}
    return {"version":VERSION,"id":vid,"title":rep.get("name",vid),
     "measured":{"duration":rep.get("duration"),"dimensions":rep.get("dimensions"),"cuts":rep.get("cuts"),
       "shots":len(rep.get("shots") or []) or (1 if rep.get("duration") else None),"palette":vis.get("palette") or vis.get("colors"),
       "platform":rep.get("platform"),"created":rep.get("created")},
     "model_candidates":{"speech":speech,"music":music,"beat":beat_u,
       "audio_labels":(ac or {}).get("labels")},
     "visual_interpretation":{"events":sem.get("internal_events",[]),"video_type":sem.get("video_type"),
       "narrative":sem.get("narrative_structure")},
     "user_confirmed":{}, "frames":frames}

def archive_keyframes(d,vid,c):
    """优先保留已有清单。仅在档案明确允许时，从已解码的证据中抽选。"""
    from pathlib import Path
    from PIL import Image
    root=Path(d)
    target=root/"keyframes"
    manifest=target/"manifest.json"
    if target.is_symlink():
        raise ValueError("关键帧目录不可为符号链接")
    prior=load(manifest)
    if manifest.exists() and not isinstance(prior,dict):
        raise ValueError("请先检查已有关键帧清单 "+vid)
    out=[]
    for item in (prior or {}).get("frames",[]):
        name=Path(item["path"])
        if name.parent==Path("keyframes") and (root/name).is_file() and not (root/name).is_symlink():
            out.append(item)
    report=load(root/"report.json") or {}
    if report.get("keep_frames") and not out:
        target.mkdir(exist_ok=True)
        candidates=sorted((t,name) for name,t in report.get("sample_seconds",{}).items()
            if re.fullmatch(r"frame_[0-9]+\.jpg",name) and (root/"evidence"/name).is_file())
        count=min(len(candidates),12)
        for i in range(count):
            t,name=candidates[round(i*(len(candidates)-1)/max(1,count-1))]
            src=root/"evidence"/name
            dst=target/name
            if dst.exists() or dst.is_symlink() or src.is_symlink():
                raise ValueError("请检查关键帧，拒绝覆盖 "+vid+"/"+name)
            shutil.copyfile(src,dst)
            out.append({"path":"keyframes/"+name,"at":t,"event":"代表帧","reason":"按采样顺序均匀选取",
                        "source":"evidence/"+name,"hash":hashlib.sha256(dst.read_bytes()).hexdigest()[:16]})
        if out:
            cover=target/"cover.jpg"
            if cover.exists() or cover.is_symlink():
                raise ValueError("请检查已有封面 "+vid)
            sample=out[len(out)//2]
            with Image.open(root/sample["path"]) as image:
                image.thumbnail((480,480))
                image.convert("RGB").save(cover,quality=84)
            out.append({"path":"keyframes/cover.jpg","at":sample["at"],"event":"缩略图","reason":"列表封面",
                        "source":sample["path"],"hash":hashlib.sha256(cover.read_bytes()).hexdigest()[:16]})
            manifest.write_text(json.dumps({"video_id":vid,"version":VERSION,"frames":out,
                "missing":False},ensure_ascii=False,indent=2),encoding="utf-8")
    c.execute("DELETE FROM keyframes WHERE video_id=?",(vid,))
    for f in out:
        c.execute("INSERT OR IGNORE INTO keyframes VALUES(?,?,?,?,?,?,?)",
                  (vid,f["path"],f.get("at"),f.get("event"),f.get("reason"),f.get("source"),f.get("hash")))
    return out

def migrate(dbpath=DB,lib=LIB,only=None):
    os.makedirs(lib,exist_ok=True)
    c=db(dbpath); n=0; missing=[]
    for vid in sorted(os.listdir(lib)):
        if not re.fullmatch(r"V[0-9a-f]{12}",vid) or (only and only!=vid): continue
        d=os.path.join(lib,vid)
        if os.path.islink(d): continue
        if not os.path.isdir(d) or not os.path.exists(os.path.join(d,"report.json")): continue
        u=unified(d,vid); sem,text=read_tags(d,u["frames"]["verified"] is not False)
        # 待复核台词不得进入标签依据:剔除其文本
        for s in u["model_candidates"]["speech"]["pending_review"]: text=text.replace(s.get("text",""),"")
        kf=archive_keyframes(d,vid,c)
        if not kf: missing.append(vid)
        m=u["measured"]; dims=m.get("dimensions") or {}; dims={"width":dims[0],"height":dims[1]} if isinstance(dims,list) and len(dims)==2 else dims
        feats={"duration":m["duration"],"shots":m["shots"],"cuts":len(m["cuts"] or []),
         "has_confirmed_speech":bool(u["model_candidates"]["speech"]["confirmed"]),
         "music_coverage":(u["model_candidates"]["music"] or {}).get("candidate_coverage"),
         "unknown_ratio":(u["model_candidates"]["music"] or {}).get("unknown_ratio"),
         "bpm_reliable":(u["model_candidates"]["beat"] or {}).get("bpm_candidate") if (u["model_candidates"]["beat"] or {}).get("reliable") else None,
         "events":len(u["visual_interpretation"]["events"])}
        c.execute("INSERT OR REPLACE INTO videos VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
          (vid,u["title"],m["platform"],m["duration"],dims.get("width"),dims.get("height"),m["shots"],m["created"],
           int(feats["has_confirmed_speech"]),int(bool(kf)),json.dumps(m["palette"],ensure_ascii=False),
           json.dumps(feats,ensure_ascii=False),json.dumps(u,ensure_ascii=False),VERSION))
        json.dump(u,open(os.path.join(d,"unified_v22.json"),"w"),ensure_ascii=False,indent=1)
        # 重跑迁移时先清掉旧规则标签(保留人工标签),避免误标残留
        c.execute("DELETE FROM tags WHERE video_id=? AND (source LIKE 'rule%' OR source='semantic:C') AND COALESCE(manual,0)=0",(vid,))
        # 实测护栏:镜头数/主色调与标签矛盾时以实测为准
        def lum(hexv):
            try:
                r,g,b=(int(hexv[i:i+2],16)/255 for i in (1,3,5)); return 0.2126*r+0.7152*g+0.0722*b
            except Exception: return None
        pal=m["palette"] if isinstance(m["palette"],list) else []
        dark_dominant=bool(pal and isinstance(pal[0],dict) and (pal[0].get("share_pct") or 0)>=30
                           and lum(pal[0].get("hex","")) is not None and lum(pal[0].get("hex",""))<0.25)
        for tag,dim,kws in RULES:
            dense_cut=(m["shots"] or 0)>4 and bool(m["duration"]) and m["duration"]/m["shots"]<2
            if tag in ("单镜头","极简概念短片","大留白") and dense_cut: continue  # 密集切镜与整片极简/单镜头矛盾;切点误检的长镜头动画不误伤
            if tag=="白底留白" and dark_dominant: continue
            if tag=="黑底" and not dark_dominant: continue
            if tag=="单镜头" and m["shots"]!=1: continue
            hit=[k for k in kws if k in text]
            if hit: c.execute("INSERT OR IGNORE INTO tags VALUES(?,?,?,?,?,?,0)",
                              (vid,tag,dim,"rule:B/C",f"依据文本含「{hit[0]}」",None))
        groups={**(sem.get("style_tags") or {}),"内容":sem.get("content_tags",[])}
        for dim,tags in groups.items():
            if not isinstance(tags,list): raise ValueError("每个维度的标签应为列表")
            for tag in tags:
                if isinstance(tag,str) and tag.strip():
                    c.execute("INSERT OR IGNORE INTO tags VALUES(?,?,?,?,?,?,0)",
                              (vid,tag.strip(),dim,"semantic:C","visual_semantics.json",None))
        n+=1
    c.commit(); c.close(); return {"migrated":n,"missing_keyframes":missing,"db":dbpath}

def expand(term):
    out={term}
    for k,v in SYN.items():
        if term==k or term in v: out.add(k); out.update(v)
    return out

def search(c,all_terms=(),any_terms=(),exclude=(),max_dur=None,min_rating=None,shots=None,speech=None,has_kf=None):
    rows=c.execute("SELECT * FROM videos").fetchall(); res=[]
    for r in rows:
        tags={t["tag"] for t in c.execute("SELECT tag FROM tags WHERE video_id=?",(r["id"],))}
        def match(term): return bool(tags & expand(term)) or term in (r["title"] or "")
        if any(not match(t) for t in all_terms): continue
        if any_terms and not any(match(t) for t in any_terms): continue
        if any(match(t) for t in exclude): continue
        if max_dur is not None and not (r["duration"] and r["duration"]<=max_dur): continue
        if shots is not None and r["shots"]!=shots: continue
        if speech is not None and bool(r["has_speech"])!=speech: continue
        if has_kf is not None and bool(r["has_keyframes"])!=has_kf: continue
        rating=c.execute("SELECT overall FROM ratings WHERE video_id=?",(r["id"],)).fetchone()
        if min_rating is not None and not (rating and rating[0] is not None and rating[0]>=min_rating): continue
        res.append({"id":r["id"],"title":r["title"],"duration":r["duration"],"shots":r["shots"],
          "tags":sorted(tags),"rating":rating[0] if rating else None,
          "hit":sorted(tags & set().union(*[expand(t) for t in list(all_terms)+list(any_terms)]) if (all_terms or any_terms) else set()),
          "thumb":f"library/{r['id']}/keyframes/cover.jpg" if r["has_keyframes"] else None})
    return res

def similar(c,vid,mode="综合",weights=None,exclude_content=True):
    W=weights or {"画面":.35,"剪辑":.25,"创意":.25,"声音":.15}
    dimmap={"画面":["形式","色彩","构图","光影材质"],"剪辑":["剪辑节奏","运镜","镜头内运动"],
            "创意":["叙事结构","创作手法","情绪"],"声音":["声音"]}
    def tags_of(v):
        d={}
        for t in c.execute("SELECT tag,dim FROM tags WHERE video_id=?",(v,)):
            if exclude_content and t["dim"]=="内容": continue
            d.setdefault(t["dim"],set()).add(t["tag"])
        return d
    base=tags_of(vid); base_r=c.execute("SELECT * FROM videos WHERE id=?",(vid,)).fetchone()
    out=[]
    for r in c.execute("SELECT * FROM videos WHERE id!=?",(vid,)):
        other=tags_of(r["id"]); scores={}; covered=0; wsum=0
        for group,dims in dimmap.items():
            a=set().union(*[base.get(d,set()) for d in dims]) if dims else set()
            b=set().union(*[other.get(d,set()) for d in dims]) if dims else set()
            if not a or not b: continue
            scores[group]=round(len(a&b)/len(a|b),3); w=W.get(group,0); covered+=w; wsum+=w*scores[group]
        if mode=="综合" and covered<0.4: continue
        total=round(wsum/covered,3) if mode=="综合" else scores.get(mode)
        if total is None: continue
        shared=sorted(set().union(*base.values()) & set().union(*other.values())) if base and other else []
        out.append({"id":r["id"],"title":r["title"],"score":total,"by_dim":scores,
          "evidence_coverage":round(covered,2),"shared":shared,
          "diff_tags":sorted(set().union(*other.values())-set().union(*base.values())) if other else []})
    return sorted(out,key=lambda x:-x["score"])[:5]

def rate(c,vid,**kw):
    if not c.execute("SELECT 1 FROM videos WHERE id=?",(vid,)).fetchone():
        raise ValueError("档案不存在")
    if not kw: raise ValueError("请给出明确评价")
    for k,v in kw.items():
        if k in ("overall","visual","editing","creative","audio"):
            if not 1<=float(v)<=5: raise ValueError("评分范围为 1 至 5")
        elif k in ("liked","favorite"):
            if v not in (0,1): raise ValueError("喜欢与收藏使用 0 或 1")
        elif k!="note": raise ValueError("未知评价字段")

    cur=c.execute("SELECT * FROM ratings WHERE video_id=?",(vid,)).fetchone()
    vals=dict(cur) if cur else {"video_id":vid,"overall":None,"visual":None,"editing":None,"creative":None,
      "audio":None,"liked":None,"favorite":None,"note":None}
    vals.update({k:v for k,v in kw.items() if v is not None}); vals["updated"]=time.strftime("%Y-%m-%dT%H:%M:%S")
    c.execute("INSERT OR REPLACE INTO ratings VALUES(?,?,?,?,?,?,?,?,?,?)",
      (vid,vals["overall"],vals["visual"],vals["editing"],vals["creative"],vals["audio"],
       vals["liked"],vals["favorite"],vals["note"],vals["updated"]))
    c.execute("INSERT INTO rating_history(video_id,action,payload,ts) VALUES(?,?,?,?)",
      (vid,"rate",json.dumps(kw,ensure_ascii=False),vals["updated"])); c.commit(); return vals

def summarize(c,ids=None):
    rows=c.execute("SELECT * FROM videos").fetchall()
    if ids: rows=[r for r in rows if r["id"] in ids]
    n=len(rows); tagcount={}
    for r in rows:
        for t in c.execute("SELECT DISTINCT tag FROM tags WHERE video_id=? AND dim!='内容'",(r["id"],)):
            tagcount.setdefault(t["tag"],[]).append(r["id"])
    common=[{"tag":t,"count":len(v),"ratio":round(len(v)/n,2),"videos":v} for t,v in
            sorted(tagcount.items(),key=lambda x:-len(x[1])) if n and len(v)/n>=0.5]
    ratings={r["id"]:r["overall"] for r in c.execute("SELECT video_id AS id,overall FROM ratings WHERE overall IS NOT NULL")
             if r["id"] in {v["id"] for v in rows}}
    durations=[r["duration"] for r in rows if r["duration"]]
    enough=len(ratings)>=5 and len(set(ratings.values()))>1
    differences=[]
    if enough:
        for tag,videos in tagcount.items():
            has=[score for vid,score in ratings.items() if vid in videos]
            other=[score for vid,score in ratings.items() if vid not in videos]
            if min(len(has),len(other))>=2:
                differences.append({"tag":tag,"with_n":len(has),"without_n":len(other),
                    "mean_with":round(statistics.mean(has),2),"mean_without":round(statistics.mean(other),2)})
    return {"samples":n,"common":common,"durations_median":statistics.median(durations) if durations else None,
      "creator_rules":"没有核实创作者身份，不归纳创作者规律","rated":len(ratings),
      "preference_comparisons":differences,
      "note":"少于三条只作描述。至少五条有差异的总评分，且两组各有两条时，才比较均分。标签频次不能代表喜欢，相关性不能证明因果。"}

def build_html(c,out=os.path.join(HERE,"style_library.html")):
    cards=[]
    for r in c.execute("SELECT * FROM videos ORDER BY created"):
        if not re.fullmatch(r"V[0-9a-f]{12}",r["id"]): continue
        tags=[t["tag"] for t in c.execute("SELECT tag FROM tags WHERE video_id=?",(r["id"],))]
        rating=c.execute("SELECT overall,favorite FROM ratings WHERE video_id=?",(r["id"],)).fetchone()
        u=json.loads(r["unified"]); ev=u["visual_interpretation"]["events"]
        thumb=f"library/{r['id']}/keyframes/cover.jpg" if r["has_keyframes"] else ""
        cards.append(f"""<div class=card data-tags="{html.escape(' '.join(tags))}">
        {f'<img src="{html.escape(thumb)}">' if thumb else '<div class=noframe>缺关键帧</div>'}
        <h3>{html.escape(r['title'] or r['id'])}</h3><p>{r['id']} · {r['duration']}s · 镜头{r['shots']} ·
        评分:{rating[0] if rating and rating[0] is not None else '未评'}{' ★收藏' if rating and rating[1] else ''}</p>
        <p>{' '.join('<span class=tag>'+html.escape(t)+'</span>' for t in tags)}</p>
        <details><summary>视觉事件/详情</summary><pre>{html.escape(json.dumps(ev,ensure_ascii=False,indent=1))}</pre>
        <p><a href="library/{r['id']}/av2/av_analysis.md">拉片报告</a> · <a href="library/{r['id']}/av2/timeline.html">时间轴</a> · <a href="library/{r['id']}/av2/style_card.md">风格卡</a> · <a href="library/{r['id']}/unified_v22.json">统一数据</a></p></details></div>""")
    page=f"""<!doctype html><meta charset=utf-8><title>个人视频风格库 V2.2</title>
    <style>body{{font-family:sans-serif;background:#111;color:#eee}} .card{{display:inline-block;vertical-align:top;width:320px;margin:10px;background:#222;padding:10px;border-radius:8px}} img{{width:100%}} .tag{{background:#345;padding:2px 6px;border-radius:8px;margin:2px;display:inline-block;font-size:12px}} input{{width:60%;padding:8px}}</style>
    <h1>个人视频风格库 V2.2</h1><input id=q placeholder="搜索标签/标题" oninput="document.querySelectorAll('.card').forEach(c=>c.style.display=c.textContent.includes(this.value)?'':'none')">
    <div>{''.join(cards)}</div><p>离线本地文件,外部文本已转义;评分仅来自用户反馈,未评为空。</p>"""
    open(out,"w").write(page); return out

def corrected_report(vid=None):
    """单独生成归档摘要，保留原始分析。"""
    if not re.fullmatch(r"V[0-9a-f]{12}",vid or "") or os.path.islink(os.path.join(LIB,vid)):
        raise ValueError("请提供有效档案编号")
    d=os.path.join(LIB,vid)
    if not os.path.isfile(os.path.join(d,"report.json")): raise ValueError("档案不存在")
    u=load(os.path.join(d,"unified_v22.json")) or unified(d,vid)
    mc=u["model_candidates"]
    lines=[f"# {u['title']} 归档摘要","",
      f"- 时长 {u['measured']['duration']}s，镜头 {u['measured']['shots']}，切镜 {u['measured']['cuts']}",
      f"- 确认台词 {mc['speech']['confirmed'] or '暂无'}",
      f"- 音乐候选 {mc['music'] or '未分析'}",
      f"- 节拍候选 {mc['beat'] or '未分析'}",
      f"- 帧数盘点 {json.dumps(u['frames'],ensure_ascii=False)}","## 视觉事件"]
    for e in u["visual_interpretation"]["events"]:
        lines.append(f"- {e.get('start')}-{e.get('end')}s {e.get('event','')} | {e.get('purpose','')}")
    p=os.path.join(d,"av_analysis_v22.md"); open(p,"w").write("\n".join(lines)); return p

if __name__=="__main__":
    ap=argparse.ArgumentParser(); ap.add_argument("cmd",choices=["migrate","search","similar","rate","unrate","tags","summarize","html","fix-report"])
    ap.add_argument("args",nargs="*"); ap.add_argument("--db",default=DB); a=ap.parse_args(); c=db(a.db)
    if a.cmd=="migrate": print(json.dumps(migrate(a.db),ensure_ascii=False))
    elif a.cmd=="tags":
        for t in c.execute("SELECT tag,dim,COUNT(*) n FROM tags GROUP BY tag,dim ORDER BY n DESC"): print(json.dumps(dict(t),ensure_ascii=False))
    elif a.cmd=="search":
        kw={}
        for x in a.args:
            if x.startswith("max_dur="): kw["max_dur"]=float(x[8:])
            elif x.startswith("shots="): kw["shots"]=int(x[6:])
            elif x.startswith("exclude="): kw["exclude"]=x[8:].split(",")
            elif x.startswith("min_rating="): kw["min_rating"]=float(x[11:])
            elif x.startswith("has_kf="): kw["has_kf"]=bool(int(x[7:]))
            elif x.startswith("any="): kw["any_terms"]=x[4:].split(",")
        terms=[x for x in a.args if "=" not in x]
        print(json.dumps(search(c,all_terms=terms,**kw),ensure_ascii=False,indent=1))
    elif a.cmd=="similar": print(json.dumps(similar(c,a.args[0],a.args[1] if len(a.args)>1 else "综合"),ensure_ascii=False,indent=1))
    elif a.cmd=="rate":
        kw={}
        for x in a.args[1:]:
            k,v=x.split("=",1); kw[k]=float(v) if k in("overall","visual","editing","creative","audio") else (int(v) if k in("liked","favorite") else v)
        print(json.dumps(rate(c,a.args[0],**kw),ensure_ascii=False))
    elif a.cmd=="unrate":
        c.execute("DELETE FROM ratings WHERE video_id=?",(a.args[0],))
        c.execute("INSERT INTO rating_history(video_id,action,payload,ts) VALUES(?,?,?,?)",(a.args[0],"unrate","{}",time.strftime("%Y-%m-%dT%H:%M:%S")))
        c.commit(); print("已撤销评分")
    elif a.cmd=="summarize": print(json.dumps(summarize(c,a.args or None),ensure_ascii=False,indent=1))
    elif a.cmd=="html": print(build_html(c))
    elif a.cmd=="fix-report": print(corrected_report(a.args[0] if a.args else None))
