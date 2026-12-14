#!/usr/bin/env python3
"""Independent Mandarin Paraformer ASR; 20-second continuous blocks, encrypted output."""
from pathlib import Path
import tarfile, subprocess, wave, time
from imageio_ffmpeg import get_ffmpeg_exe
from funasr import AutoModel

WORK=Path("/tmp/paraformer_review");WORK.mkdir(exist_ok=True)
def stage(*x): print("ASR_STAGE="+" ".join(map(str,x)),flush=True)

with tarfile.open("/tmp/asr_bundle.tar.gz",mode="r:*") as tf:
    entries=[x for x in tf.getmembers() if x.isfile() and x.name.endswith("assets/asr_input.ogg")]
    if not entries: raise RuntimeError("Private recording absent")
    audio=WORK/"src.ogg"
    audio.write_bytes(tf.extractfile(entries[0]).read())
stage("input_loaded",audio.stat().st_size)
wav=WORK/"src.wav"
subprocess.run([get_ffmpeg_exe(),"-y","-hide_banner","-loglevel","error",
                "-i",str(audio),"-ac","1","-ar","16000","-c:a","pcm_s16le",str(wav)],check=True,timeout=600)
audio.unlink(missing_ok=True)
Path("/tmp/asr_bundle.tar.gz").unlink(missing_ok=True)
stage("decoded",wav.stat().st_size)
stage("loading_paraformer")
model=AutoModel(model="iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-pytorch",
                device="cpu",disable_update=True)
stage("model_ready")
rows=["# 2026年12月2日考古学课堂录音——Paraformer 中文全段独立识别","",
      "> 连续20秒块，原始模型转写结果。",""]
start=time.monotonic()
with wave.open(str(wav),"rb") as wf:
    assert wf.getframerate()==16000 and wf.getnchannels()==1 and wf.getsampwidth()==2
    blocks=(wf.getnframes()+319999)//320000
    count=0
    for k in range(blocks):
        buff=wf.readframes(320000)
        dur=len(buff)/(16000*2)
        if dur<0.2:continue
        clip=WORK/"clip.wav"
        with wave.open(str(clip),"wb") as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000)
            w.writeframes(buff)
        out=model.generate(input=str(clip),batch_size_s=60)
        result=(out[0].get("text","") if out else "").strip()
        rows += [f"[{k*20.0:.1f}—{k*20.0+dur:.1f}] {result}",""]
        if result:count+=1
        if k%30==29 or k==blocks-1:
            stage("processed",k+1,"of",blocks,"nonempty",count,"elapsed",round(time.monotonic()-start))
        clip.unlink(missing_ok=True)
Path("/tmp/transcript.md").write_text("\n".join(rows),encoding="utf8")
wav.unlink(missing_ok=True)
stage("complete",blocks,"chars",len("\n".join(rows)))
