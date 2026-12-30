#!/usr/bin/env python3
"""帧数盘点统一口径:生成数统计实际可查看的全部图片来源
(video.py 证据拼图 contact_sheet_evidence.jpg/opening.jpg + av2 联系表/开头拼图 + av_frames 补帧)。
查看数必须有据可查:viewed_files 声明的每个文件须实际存在,或有档案记录
(父目录 report.json 的 visual.opening_frames/sample_seconds,证据清理后仍可核);
每类查看帧数不得超过所声明文件本身的实际帧数。禁止没看过图却声称看过:
文件不存在且无档案记录、或查看帧数超过该文件帧数,校验失败。"""
import json
import re
from pathlib import Path


def _read(path):
    try:
        value=json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):
        return {}


def make_evidence_sheet(folder, report):
    """Generate a real evidence sheet from the verified video.py samples."""
    from PIL import Image
    directory=Path(folder)/"evidence"
    names=sorted(report["sample_seconds"],key=report["sample_seconds"].get)
    columns=min(5,len(names))
    if not columns:
        return
    sheet=Image.new("RGB",(columns*240,((len(names)+columns-1)//columns)*240),"#202020")
    for i,name in enumerate(names):
        with Image.open(directory/name) as frame:
            frame.thumbnail((236,236))
            sheet.paste(frame,(240*(i%columns)+(240-frame.width)//2,
                               240*(i//columns)+(240-frame.height)//2))
    sheet.save(directory/"contact_sheet_evidence.jpg",quality=90)
    report["visual"]["contact_sheet_evidence_frames"]=len(names)


def _present(path):
    return (not path.parent.is_symlink() and not path.is_symlink()
            and path.is_file() and path.stat().st_size>0)


def extra_files(out_dir):
    return sorted(p.name for p in (Path(out_dir)/"av_frames").glob("*.jpg") if _present(p))


def discover_sources(out_dir, dur=0):
    """从生成记录和实际文件重新盘点。兼容 Muse 档案及可迁移版目录布局。"""
    av=Path(out_dir).resolve()
    root=av.parent
    rep=_read(av/"report.json") or _read(root/"report.json")
    saved=_read(av/"frame_sources.json")
    samples=rep.get("sample_seconds") or {}
    visual=rep.get("visual") or {}
    src=[]

    def add(file,kind,frames,record=None):
        exists=any(_present(folder/file) for folder in (av,root,root/"evidence",root/"keyframes"))
        if exists or record:
            src.append({"file":file,"kind":kind,"frames":frames,"exists":exists,
                        "record":"文件存在" if exists else record})

    # Old AV2 jobs have no independent generation manifest. Bound estimates by tile size.
    for file,kind,limit in (("contact_sheet.jpg","contact",60),("opening_sheet.jpg","opening",6)):
        estimate=min(limit,int(dur*2+0.5)) if dur else (6 if kind=="opening" else None)
        count=saved.get(file,estimate)
        record="frame_sources.json" if saved.get(file) else None
        add(file,kind,count,record)

    count=visual.get("contact_sheet_evidence_frames")
    if count is None and not rep.get("depth"):
        # Original Muse archives use the sample list as the sheet record.
        count=len(samples) or None
    add("contact_sheet_evidence.jpg","contact",count or len(samples) or None,
        "report.json sample_seconds" if count else None)
    opening=visual.get("opening_frames")
    add("opening.jpg","opening",opening or (min(30,int(dur*10+0.5)) if dur else None),
        "report.json visual.opening_frames" if opening else None)
    for name in sorted(samples):
        if re.fullmatch(r"frame_[0-9]+[.]jpg",name):
            add(name,"sample",1,"report.json sample_seconds")
    archived={f for f in saved.get("av_frames",[]) if isinstance(f,str) and "/" not in f
              and "\\" not in f and ":" not in f and f.endswith(".jpg")}
    for f in sorted(set(extra_files(av))|archived):
        add("av_frames/"+f,"extra",1,"frame_sources.json" if f in archived else None)
    return src


def _names(files):
    # Only use names as keys in the inventory. Never open paths from annotations.
    names=[]
    for entry in files if isinstance(files,list) else []:
        name=re.sub(r"[(（][^()（）]*[)）]$", "",str(entry).strip()).strip().replace("\\","/")
        name=name.removeprefix("./")
        alias=name.removeprefix("../evidence/")
        if alias in ("opening.jpg","contact_sheet_evidence.jpg") or re.fullmatch(r"frame_[0-9]+[.]jpg",alias):
            name=alias
        names.append(name)
    return names


def build(out_dir, dur=0, depth="deep", sem=None):
    sem=sem or {}
    sources=discover_sources(out_dir,dur) if depth=="deep" else []
    def total(kind): return sum(s["frames"] or 0 for s in sources if s["kind"]==kind)
    viewed_files=sem.get("viewed_image_files") or sem.get("viewed_frames") or []
    viewed_files=_names(viewed_files)
    fi={
      "image_files_viewed":len(viewed_files),"viewed_files":viewed_files,
      "sources":sources,
      "contact_sheet_frames_generated":total("contact"),
      "contact_frames_viewed":sem.get("viewed_contact_frames","未记录"),
      "opening_sheet_frames_generated":total("opening"),
      "opening_frames_viewed":sem.get("viewed_opening_frames","未记录"),
      "extra_frames_generated":total("extra"),
      "extra_frames_viewed":sem.get("viewed_extra_frames","未记录"),
      "note":"生成数统计全部可查看来源(证据拼图+av2拼图+联系表+补帧);查看声明逐文件核验:"
             "文件须存在或有档案记录,查看帧数不得超过该文件实际帧数。图片文件数≠帧数。"}
    if depth=="deep":
        fi["verification"]=verify(out_dir,fi,sem,dur)
    else:
        fi["verification"]={"ok":True,"problems":[],"sources":[]}
    return fi

_KIND_VIEWED={"contact":"contact_frames_viewed","opening":"opening_frames_viewed",
              "extra":"extra_frames_viewed"}
_GENERATED={"contact":"contact_sheet_frames_generated", "opening":"opening_sheet_frames_generated",
            "extra":"extra_frames_generated"}


def verify(out_dir, fi, sem=None, dur=0):
    """重算来源并核验查看声明，不信任盘点文件自报的生成数。"""
    sources=discover_sources(out_dir,dur)
    by_file={s["file"]:s for s in sources}
    problems=[]
    claims=sem if sem is not None else {}
    raw=claims.get("viewed_image_files") or claims.get("viewed_frames") or []
    viewed=_names(raw if sem is not None else fi.get("viewed_files"))
    if claims.get("filled") and not viewed:
        problems.append("语义声称已填但未声明查看任何图片文件")
    if fi.get("image_files_viewed")!=len(viewed) or _names(fi.get("viewed_files"))!=viewed:
        problems.append("盘点文件列表或数量与声明不一致")
    if len(set(viewed))!=len(viewed):
        problems.append("重复声明同一图片")
    for f in viewed:
        if f not in by_file:
            problems.append(f"声明查看的文件不存在且无档案记录:{f}")
    for kind,key in _KIND_VIEWED.items():
        gen=_GENERATED[kind]
        total=sum(s["frames"] or 0 for s in sources if s["kind"]==kind)
        if gen in fi and fi[gen]!=total:
            problems.append(f"{gen} 与来源重算值 {total} 不一致")
        v=claims.get("viewed_"+kind+"_frames",fi.get(key))
        if key in fi and v!=fi[key] and not (v is None and fi[key]=="未记录"):
            problems.append(f"{key} 与语义声明不一致")
        if v is None or v=="未记录":
            continue
        if type(v) is not int or v<0:
            problems.append(f"{key} 必须为非负整数")
            continue
        if not v:
            continue
        declared=[s for s in sources if s["kind"]==kind and s["file"] in viewed]
        if not declared:
            problems.append(f"{key}={v} 但未声明查看该类文件")
            continue
        if any(s["frames"] is None for s in declared):
            problems.append(f"{key} 无可核实的帧数")
            continue
        # Independent extra files each contribute one. Overlapping sheets are not additive.
        cap=len(declared) if kind=="extra" else max(s["frames"] for s in declared)
        if v>cap:
            problems.append(f"{key}={v} 超过所声明文件实际帧数{cap}")
    return {"ok":not problems,"problems":problems,"sources":sources}
