# Temporary, privacy-conscious ASR verification worker (source code only).
import io, os, sys, json, time, tarfile, threading, tempfile, subprocess, pathlib
import requests
from flask import Flask, jsonify

app = Flask(__name__)
STATE = {"state":"booting","chunks":0,"segments":0,"chars":0,"error":None,"source":None}
lock = threading.Lock()

def log(stage,**extra):
    with lock:
        STATE.update({"state":stage,**extra})
    print("ASR_STATUS="+json.dumps({"state":stage,**extra},ensure_ascii=False),flush=True)

def get_audio_from_private_archive():
    url=os.environ.get("ASR_PACKAGE_URL")
    if not url:
        raise RuntimeError("ASR_PACKAGE_URL missing")
    log("fetching_private_audio")
    response=requests.get(url,timeout=100)
    response.raise_for_status()
    log("archive_fetched", archive_bytes=len(response.content))
    with tarfile.open(fileobj=io.BytesIO(response.content),mode="r:*") as tf:
        names=[m for m in tf.getmembers() if m.isfile() and m.name.endswith(("assets/asr_input.ogg","assets/asr_input.m4a"))]
        if not names:
            raise RuntimeError("No assets/asr_input.ogg in private plugin archive")
        f=tf.extractfile(names[0]);assert f
        data=f.read()
        suffix=".ogg" if names[0].name.endswith(".ogg") else ".m4a"
        dest=pathlib.Path("/tmp/asr_input"+suffix)
        dest.write_bytes(data)
    log("private_audio_ready",audio_bytes=len(data),source=names[0].name)
    return dest

def process():
    try:
        import imageio_ffmpeg
        from faster_whisper import WhisperModel
        audio=get_audio_from_private_archive()
        duration_limit=int(os.environ.get("ASR_TEST_SECONDS","90"))
        wav="/tmp/asr_test.wav"
        cmd=[imageio_ffmpeg.get_ffmpeg_exe(),"-y","-hide_banner","-loglevel","error","-i",str(audio),"-t",str(duration_limit),"-ac","1","-ar","16000","-f","wav",wav]
        subprocess.run(cmd,check=True,timeout=120)
        log("loading_tiny_multilingual_model")
        model=None
        candidates=["tiny","tiny"]
        for i,c in enumerate(candidates):
            try:
                if i:
                    os.environ["HF_ENDPOINT"]="https://hf-mirror.com"
                model=WhisperModel(c,device="cpu",compute_type="int8",cpu_threads=2,download_root="/tmp/asr_models",local_files_only=False)
                break
            except Exception as e:
                log("model_download_retry",error=repr(e)[:380])
                if i==len(candidates)-1:raise
        log("recognizing",audio_seconds=duration_limit)
        segments,info=model.transcribe(wav,language="zh",beam_size=3,vad_filter=True,word_timestamps=False)
        result=[]
        for seg in segments:
            text=seg.text.strip()
            if not text:continue
            result.append({"start":round(seg.start,2),"end":round(seg.end,2),"text":text})
            print("ASR_TEXT="+json.dumps(result[-1],ensure_ascii=False),flush=True)
        log("complete",segments=len(result),chars=sum(len(s["text"]) for s in result))
    except Exception as e:
        import traceback
        traceback.print_exc()
        log("error",error=repr(e)[:1200])

@app.get("/")
def health():
    return jsonify({"status":"ok","worker":STATE["state"]})
@app.get("/status")
def status():
    return jsonify(STATE)
if __name__=="__main__":
    threading.Thread(target=process,daemon=True).start()
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT",10000)),use_reloader=False)
