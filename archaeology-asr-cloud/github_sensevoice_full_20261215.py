#!/usr/bin/env python3
"""SenseVoiceSmall transcription of an entire Mandarin archaeology lecture.
Input comes from a short-lived private plugin archive; output encrypted by workflow.
No speech text is sent to job logs.
"""
from pathlib import Path
import os, tarfile, subprocess, wave, time, traceback
import numpy as np
from imageio_ffmpeg import get_ffmpeg_exe
from funasr import AutoModel
from funasr.utils.postprocess_utils import rich_transcription_postprocess

BASE=Path("/tmp/sensevoice_full")
BASE.mkdir(parents=True,exist_ok=True)
def stage(*s):
    print("ASR_STAGE="+" ".join(map(str,s)),flush=True)

with tarfile.open("/tmp/asr_bundle.tar.gz","r:*") as tf:
    items=[x for x in tf.getmembers() if x.isfile() and x.name.endswith("assets/asr_input.ogg")]
    if not items: raise RuntimeError("Private audio not found")
    inp=BASE/"source.ogg"
    inp.write_bytes(tf.extractfile(items[0]).read())
stage("private_audio_loaded",inp.stat().st_size)

wavfile=BASE/"mono16k.wav"
subprocess.run([get_ffmpeg_exe(),"-y","-hide_banner","-loglevel","error",
                "-i",str(inp),"-ac","1","-ar","16000","-c:a","pcm_s16le",str(wavfile)],
               check=True,timeout=550)
inp.unlink(missing_ok=True)
Path("/tmp/asr_bundle.tar.gz").unlink(missing_ok=True)
stage("audio_decoded",wavfile.stat().st_size)

stage("loading_SenseVoiceSmall_model")
model=AutoModel(model="iic/SenseVoiceSmall",device="cpu",disable_update=True)
stage("SenseVoiceSmall_ready")
raw=BASE/"raw.txt"
rows=["# 2026年12月2日考古学课堂录音——SenseVoiceSmall全段识别","",
      "> 原始机器识别底本；每行对应原录音连续20秒块。",""]
START=time.monotonic()
with wave.open(str(wavfile),"rb") as f:
    assert f.getnchannels()==1 and f.getframerate()==16000 and f.getsampwidth()==2
    total=f.getnframes()
    bps=16000*2
    secs_per_chunk=20
    blocks=(total+16000*secs_per_chunk-1)//(16000*secs_per_chunk)
    stage("begin_full_transcription",blocks,"blocks","duration",round(total/16000,2))
    good=0
    for k in range(blocks):
        buff=f.readframes(secs_per_chunk*16000)
        dur=len(buff)/bps
        if dur<0.20:continue
        p=BASE/"clip.wav"
        with wave.open(str(p),"wb") as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(buff)
        data=model.generate(input=str(p),language="zh",use_itn=True,batch_size_s=60)
        text=rich_transcription_postprocess((data[0].get("text","") if data else "")).strip()
        t0=k*secs_per_chunk
        if text:good+=1
        rows.extend([f"[{t0:.1f}—{t0+dur:.1f}] {text}",""])
        if (k+1)%30==0 or k==blocks-1:
            stage("processed",k+1,"of",blocks,"nonempty",good,"elapsed_sec",round(time.monotonic()-START))
        p.unlink(missing_ok=True)
wavfile.unlink(missing_ok=True)
dest=Path("/tmp/transcript.md")
dest.write_text("\n".join(rows),encoding="utf8")
stage("complete",blocks,"characters",len(dest.read_text()),"elapsed_sec",round(time.monotonic()-START))
