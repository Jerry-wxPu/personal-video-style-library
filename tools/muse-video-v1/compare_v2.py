#!/usr/bin/env python3
"""V2 多视频音画规律比较: 读取多个 style_profile_v2.json 输出共性/差异。
用法: python3 compare_v2.py profile1.json profile2.json [...]"""
import json, sys, statistics
profiles=[json.load(open(p)) for p in sys.argv[1:]]
def vals(k): return [p[k] for p in profiles if p.get(k) is not None]
out={"count":len(profiles),"titles":[p.get("title") for p in profiles]}
for k in ("duration","avg_shot_seconds","speech_ratio","music_coverage","bpm","cut_sync_rate"):
    v=vals(k)
    out[k]={"values":v,"mean":round(statistics.mean(v),3) if v else None,
            "note":"样本<3时仅描述不归纳共性" if len(v)<3 else ""}
out["common_audio_labels"]=sorted(set.intersection(*[set(p.get("audio_labels") or []) for p in profiles])) if profiles else []
out["combine_guide"]="分别选取各档案的画面(style-card)/剪辑(avg_shot+cut_sync)/声音(audio_labels+bpm)/叙事(av_analysis)特点组合原创方案;版本参数见各 profile.params"
print(json.dumps(out,ensure_ascii=False,indent=1))
