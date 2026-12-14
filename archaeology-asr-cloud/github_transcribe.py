#!/usr/bin/env python3
"""Private one-shot GitHub Actions ASR; never prints or publishes transcript."""
from pathlib import Path
import io, tarfile, subprocess, sys, json, os, time
import requests
from faster_whisper import WhisperModel
from imageio_ffmpeg import get_ffmpeg_exe

bundle=Path("/tmp/asr_bundle.tar.gz")
with tarfile.open(bundle,"r:*") as tf:
    members=[x for x in tf.getmembers() if x.isfile() and x.name.endswith(("assets/asr_input.ogg","assets/asr_input.m4a"))]
    if not members: raise RuntimeError("Private audio asset not found in archive.")
    m=members[0]
    data=tf.extractfile(m).read()
    assert len(data)>1024
    inp=Path("/tmp/input.ogg" if m.name.endswith(".ogg") else "/tmp/input.m4a")
    inp.write_bytes(data)
print("ASR_STAGE=private_audio_received", "bytes", len(data),flush=True)

# Convert without exposing payload. Input could be an entire 2-hour recording.
wav=Path("/tmp/asr_audio.wav")
subprocess.run([get_ffmpeg_exe(),"-hide_banner","-loglevel","error","-y","-i",str(inp),"-ac","1","-ar","16000",str(wav)],check=True,timeout=300)
# ffmpeg above already checked decode success (exit status 0).
print("ASR_STAGE=decoded", "wav_bytes",wav.stat().st_size,flush=True)
inp.unlink(missing_ok=True)
bundle.unlink(missing_ok=True)
model=None
for endpoint in ("https://huggingface.co","https://hf-mirror.com"):
    try:
        os.environ["HF_ENDPOINT"]=endpoint
        print("ASR_STAGE=model_loading",endpoint,flush=True)
        model=WhisperModel("base",device="cpu",compute_type="int8",cpu_threads=4,download_root="/tmp/whisper",local_files_only=False)
        break
    except Exception as e:
        print("ASR_MODEL_RETRY="+type(e).__name__,flush=True)
if model is None: raise RuntimeError("No multilingual ASR model could be downloaded.")
print("ASR_STAGE=recognizing",flush=True)
# Pass the PCM array directly to avoid PyAV's changing decoder keyword arguments.
import wave, numpy as np
with wave.open(str(wav),"rb") as wf:
    assert wf.getnchannels()==1 and wf.getframerate()==16000 and wf.getsampwidth()==2
    audio=np.frombuffer(wf.readframes(wf.getnframes()),dtype=np.int16).astype(np.float32) / 32768.0
segments,info=model.transcribe(audio,language="zh",beam_size=5,vad_filter=False,condition_on_previous_text=False)
rows=[]
for x in segments:
    text=x.text.strip()
    if text:
        rows.append(f"[{x.start:.1f}—{x.end:.1f}] {text}")
transcript="# 考古学课堂录音：实际机器转写原始底稿\n\n"+ "\n\n".join(rows)+"\n"
Path("/tmp/transcript.md").write_text(transcript,encoding="utf-8")
print("ASR_STAGE=complete", "segments",len(rows),"characters",len(transcript),flush=True)
