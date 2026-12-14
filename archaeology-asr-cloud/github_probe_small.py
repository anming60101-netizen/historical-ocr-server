#!/usr/bin/env python3
"""Probe stronger Mandarin ASR with and without speech enhancement; no plaintext logs."""
from pathlib import Path
import tarfile, subprocess, numpy as np, wave, os
from imageio_ffmpeg import get_ffmpeg_exe
from faster_whisper import WhisperModel
outdir=Path("/tmp/archaeology_probe")
outdir.mkdir(exist_ok=True)
with tarfile.open("/tmp/asr_bundle.tar.gz","r:*") as tf:
    mm=[x for x in tf if x.isfile() and x.name.endswith("assets/asr_input.ogg")]
    if not mm: raise RuntimeError("Missing audio")
    source=outdir/"input.ogg"
    source.write_bytes(tf.extractfile(mm[0]).read())
print("ASR_STAGE=probe_audio_loaded",source.stat().st_size,flush=True)
print("ASR_STAGE=loading_small_multilingual",flush=True)
model=WhisperModel("small",device="cpu",compute_type="int8",cpu_threads=4,download_root="/tmp/archaeology_probe/model")
print("ASR_STAGE=small_model_ready",flush=True)
rows=["# 考古学录音：Whisper Small 中文识别对照实验",""]
for sec in [60,600,2600,5700]:
    for mode in ["original","enhanced"]:
        wav=outdir/f"{sec}_{mode}.wav"
        cmd=[get_ffmpeg_exe(),"-y","-hide_banner","-loglevel","error","-ss",str(sec),"-t","70","-i",str(source),"-ac","1","-ar","16000"]
        if mode=="enhanced":
            cmd += ["-af","highpass=f=100,lowpass=f=5500,afftdn=nf=-25,dynaudnorm=f=150"]
        cmd += ["-c:a","pcm_s16le",str(wav)]
        subprocess.run(cmd,check=True,timeout=180)
        with wave.open(str(wav),"rb") as wf:
            audio=np.frombuffer(wf.readframes(wf.getnframes()),np.int16).astype(np.float32)/32768.0
        segments,_=model.transcribe(audio,language="zh",beam_size=5,vad_filter=True,condition_on_previous_text=False)
        text=[]
        for s in segments:
            if s.text.strip():text.append(f"[{sec+s.start:.1f}—{sec+s.end:.1f}] {s.text.strip()}")
        rows += [f"## {sec}s {mode}","",*text,""]
        print("ASR_STAGE=probe_finished",sec,mode,"segments",len(text),"characters",sum(len(x) for x in text),flush=True)
        wav.unlink()
source.unlink()
Path("/tmp/transcript.md").write_text("\n".join(rows),encoding="utf8")
print("ASR_STAGE=probe_complete",flush=True)
