#!/usr/bin/env python3
"""Bilibili public-video audio-to-text. No simulated subtitles."""
import argparse, hashlib, json, os, subprocess, sys, time, traceback
from pathlib import Path

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/127.0 Safari/537.36",
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
}

def api_get(url, params):
    import requests
    for attempt in range(4):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=30)
            r.raise_for_status()
            body = r.json()
            if body.get("code") == 0:
                return body["data"]
            raise ValueError(f"Bilibili code {body.get('code')}: {body.get('message')}")
        except Exception:
            if attempt == 3: raise
            time.sleep(4 * (attempt + 1))

def audio_url(aid, cid):
    external=[os.environ["BILIBILI_AUDIO_URL"]] if os.environ.get("BILIBILI_AUDIO_URL") else []
    d=api_get("https://api.bilibili.com/x/player/playurl",
              {"avid":aid, "cid":cid, "qn":16, "fnval":16, "platform":"pc"})
    audios=d.get("dash",{}).get("audio",[])
    if audios:
        a=max(audios,key=lambda a:a.get("bandwidth",0))
        return external + [a.get("baseUrl") or a.get("base_url")] + list(a.get("backupUrl") or a.get("backup_url") or [])
    d=api_get("https://api.bilibili.com/x/player/playurl",
              {"avid":aid, "cid":cid, "qn":16, "fnval":0, "platform":"html5"})
    return external + [x.get("url") for x in d.get("durl",[]) if x.get("url")]

def download_audio(aid, cid, path):
    import requests, re
    errors=[]
    for url in audio_url(aid,cid):
        if not url: continue
        try:
            total=None
            at=0
            chunk_size=1024*1024
            with path.open("wb") as dst:
                for chunk_index in range(500):
                    end=at+chunk_size-1 if total is None else min(total-1,at+chunk_size-1)
                    headers=dict(HEADERS)
                    headers["Range"]=f"bytes={at}-{end}"
                    success=False
                    for retry in range(4):
                        try:
                            response=requests.get(url,headers=headers,timeout=(20,90))
                            if response.status_code==206:
                                hit=re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)",response.headers.get("Content-Range",""))
                                if not hit:
                                    raise RuntimeError("206 response missing valid Content-Range")
                                got_start,got_end,n_total=map(int,hit.groups())
                                if got_start!=at or len(response.content)!=(got_end-got_start+1):
                                    raise RuntimeError("Ranged content offsets or body size mismatch")
                                if total is None: total=n_total
                                elif total!=n_total: raise RuntimeError("Total size changed during fetch")
                                dst.write(response.content)
                                at+=len(response.content)
                                success=True
                                break
                            if response.status_code==200 and at==0:
                                if len(response.content)<4096:raise RuntimeError("Full media body too small")
                                dst.write(response.content)
                                at+=len(response.content)
                                total=at
                                success=True
                                break
                            raise RuntimeError(f"HTTP {response.status_code} for Range {at}-{end}")
                        except Exception:
                            if retry==3:raise
                            time.sleep(2*(retry+1))
                    if total is not None and at>=total:break
                else:
                    raise RuntimeError("Exceeded 500 range chunks")
            if at<4096 or total is None or at!=total: raise RuntimeError(f"Incomplete: {at}/{total}")
            with path.open("rb") as f: digest=hashlib.file_digest(f,"sha256").hexdigest()
            return {"bytes":at,"sha256":digest,"source_host":url.split("/")[2],
                    "method":"verified_byte_ranges"}
        except Exception as e:
            errors.append(f"{url.split('/')[2]}: {str(e)[:160]}")
            path.unlink(missing_ok=True)
    raise RuntimeError("All public audio mirrors failed: "+"; ".join(errors))

def stamp(sec):
    sec=max(0,round(float(sec)*1000))
    ms=sec%1000; s=sec//1000; m,s=divmod(s,60); h,m=divmod(m,60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def run(args):
    from faster_whisper import WhisperModel
    out=Path("output")/f"{args.episode}_{args.bvid}"
    out.mkdir(parents=True,exist_ok=True)
    status={"episode":args.episode,"bvid":args.bvid,
            "source":f"https://www.bilibili.com/video/{args.bvid}/",
            "aid":args.aid,"cid":args.cid,"model":args.model,"limit_seconds":args.seconds,
            "actual_media_retrieved":False,"recognized":False}
    try:
        media=out/"audio.m4s"
        media_info=download_audio(args.aid,args.cid,media)
        status["actual_media_retrieved"]=True;status["media"]=media_info
        cmd=["ffmpeg","-hide_banner","-loglevel","error","-nostdin","-y","-i",str(media)]
        if args.seconds>0:cmd+=["-t",str(args.seconds)]
        cmd+=["-vn","-ac","1","-ar","16000","-acodec","pcm_s16le",str(out/"speech.wav")]
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=150)
        if p.returncode:raise RuntimeError("FFmpeg: "+p.stderr[-700:])
        model=WhisperModel(args.model,device="cpu",compute_type="int8",cpu_threads=2,
                           num_workers=1)
        segs,info=model.transcribe(str(out/"speech.wav"),language="zh",beam_size=5,
               vad_filter=True,initial_prompt="中华人民共和国，土地改革，镇反，剿匪，抗美援朝，社会主义改造，五反运动，三反运动，农业合作化，毛泽东，刘少奇，周恩来。",
               condition_on_previous_text=True)
        records=[{"start":round(float(s.start),3),"end":round(float(s.end),3),
                  "text":s.text.strip(),"avg_logprob":float(s.avg_logprob),
                  "no_speech_prob":float(s.no_speech_prob)} for s in segs]
        if not records: raise RuntimeError("ASR returned zero speech segments")
        raw="\n".join(x["text"] for x in records)+"\n"
        srt="\n".join(f"{i}\n{stamp(x['start'])} --> {stamp(x['end'])}\n{x['text']}\n"
                      for i,x in enumerate(records,1))
        (out/"verbatim_raw.txt").write_text(raw,encoding="utf-8")
        (out/"timestamps.srt").write_text(srt,encoding="utf-8")
        (out/"segments.json").write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding="utf-8")
        status.update({"recognized":True,"segment_count":len(records),
                       "duration_decoded_seconds":info.duration,
                       "recognized_start":records[0]["start"],
                       "recognized_end":records[-1]["end"],
                       "review":"ASR draft: historical names and figures must be checked against audio."})
    except Exception as e:
        status.update({"error_type":type(e).__name__,"error":str(e)[:1500]})
        traceback.print_exc()
    finally:
        (out/"status.json").write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding="utf-8")
        for f in ("audio.m4s","speech.wav"): (out/f).unlink(missing_ok=True)
        print("FINAL_ASR_STATUS: "+json.dumps(status,ensure_ascii=False),flush=True)
    if not status["recognized"]:sys.exit(2)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for p in ("episode","bvid","aid","cid"):parser.add_argument("--"+p,required=True)
    parser.add_argument("--model",default="small")
    parser.add_argument("--seconds",type=int,default=0)
    args=parser.parse_args()
    run(args)
