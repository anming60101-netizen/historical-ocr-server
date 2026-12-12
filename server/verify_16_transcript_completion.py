#!/usr/bin/env python3
"""Strict completeness gate for the 16 user-selected historical videos.

Never declares completion solely from green GitHub Actions runs, generated
punctuation, or the existence of a title/summary. The gate checks real ASR
archives, time coverage, lexical preservation and per-video human reviews.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata
import zipfile

EXPECTED = (
    "0td4iv9F7_Q", "-98AycadG7w", "9-Uf-Xvwg6o", "5KIt4Ax3wj4",
    "swzWpSzYjew", "74l6tvI4n3k", "fklKl-0LyLE", "PMNd9l4X-6s",
    "6bk5PKCwSr4", "CRtobLjp17k", "zur_jPUXb5M", "0xIXNrzQTVk",
    "Kw3V2dGUTTE", "da7MqNXFwyI", "kCFLxnUTjfc", "RrX5ZpjMM6w"
)
FILES = {"transcript.txt", "transcript.srt", "transcript.md", "segments.json", "audit.json"}
def lex(s):
    return "".join(c for c in s if not c.isspace() and not unicodedata.category(c).startswith("P"))
def analyze(path):
    with zipfile.ZipFile(path) as z:
        names=set(z.namelist())
        if not FILES.issubset(names):
            raise ValueError("incomplete transcript ZIP: "+",".join(sorted(FILES-names)))
        audit=json.loads(z.read("audit.json"))
        data=json.loads(z.read("segments.json"))
        vid=data.get("metadata",{}).get("video_id")
        if vid not in EXPECTED: raise ValueError("unexpected video_id "+str(vid))
        seg=data.get("segments") or []
        if not seg: raise ValueError("empty segment file")
        last=float(seg[-1].get("end") or 0)
        duration=float(audit.get("source_duration") or 0)
        if duration<1 or abs(last-duration)>15:
            raise ValueError(f"audio ends at {last} but source duration {duration}")
        if int(audit.get("segments") or 0)!=len(seg):
            raise ValueError("segment count mismatch")
        for i,item in enumerate(seg):
            if float(item["end"])<float(item["start"]):
                raise ValueError("negative length segment "+str(i))
            if i and float(item["start"])<float(seg[i-1]["start"]):
                raise ValueError("timestamp order violation "+str(i))
        txt=z.read("transcript.txt").decode("utf-8")
        raw="\n".join(str(s["text"]) for s in seg)+"\n"
        if lex(txt)!=lex(raw):
            raise ValueError("transcript.txt differs from segments.json")
        loops=[]
        for i in range(2,len(seg)):
            t=str(seg[i]["text"]).strip()
            if len(t)>=3 and t==str(seg[i-1]["text"]).strip()==str(seg[i-2]["text"]).strip():
                if i==2 or t!=str(seg[i-3]["text"]).strip():
                    loops.append({"seconds":seg[i-2]["start"],"text":t})
        return vid, {"video_id":vid,"source_file":str(path),"duration":duration,
            "last_segment_end":last,"segments":len(seg),
            "audio_bytes":audit.get("audio_bytes"),
            "lexical_sha256":hashlib.sha256(lex(raw).encode()).hexdigest(),
            "asr_repeat_loops":loops, "audio_asr_complete":True}
def main():
    p=argparse.ArgumentParser()
    p.add_argument("folder",type=Path)
    p.add_argument("--review-folder",type=Path)
    p.add_argument("--json-out",type=Path,default=Path("complete16_gate.json"))
    a=p.parse_args()
    found={};errors=[]
    for z in sorted(a.folder.rglob("*.zip")):
        try:
            vid,item=analyze(z)
            found.setdefault(vid,item)
        except Exception as e:
            errors.append({"file":str(z),"error":str(e)})
    missing=[v for v in EXPECTED if v not in found]
    pending=[]
    for vid in EXPECTED:
        if vid not in found:continue
        approval=(a.review_folder/ (vid+".reviewed.json")) if a.review_folder else None
        try:
            review=json.loads(approval.read_text("utf-8")) if approval else {}
        except (FileNotFoundError,ValueError):
            review={}
        if not (review.get("video_id")==vid and
                review.get("full_audio_reviewed") is True and
                review.get("proper_names_verified") is True and
                review.get("sentence_boundaries_reviewed") is True and
                isinstance(review.get("reviewer_notes"),str) and review["reviewer_notes"].strip()):
            pending.append(vid)
    result={"expected":len(EXPECTED),"found_audio_asr":len(found),
        "missing_audio_asr":missing,"pending_human_review":pending,
        "files":list(found.values()),"invalid_archives":errors,
        "delivery_ready":not missing and not pending}
    a.json_out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:result[k] for k in
          ("expected","found_audio_asr","missing_audio_asr","pending_human_review","delivery_ready")},ensure_ascii=False))
    return 0 if result["delivery_ready"] else 2
if __name__=="__main__":
    sys.exit(main())
