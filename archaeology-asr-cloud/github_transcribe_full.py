#!/usr/bin/env python3
"""Confidential, batched Chinese Whisper ASR; plaintext never published."""
import io, os, math, tarfile, subprocess, wave, time
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed

WORK=Path("/tmp/archaeology_asr")
WORK.mkdir(parents=True,exist_ok=True)
def stage(*args):
    print("ASR_STAGE="+" ".join(map(str,args)),flush=True)

def chunk_worker(index: int, path: str, offset: float):
    import numpy as np
    from faster_whisper import WhisperModel
    samples=np.fromfile(path,dtype=np.int16).astype(np.float32) / 32768.0
    model=WhisperModel("base",device="cpu",compute_type="int8",cpu_threads=1,download_root=str(WORK/"models"),local_files_only=True)
    segs,info=model.transcribe(samples,language="zh",beam_size=3,vad_filter=False,
                               condition_on_previous_text=False,no_speech_threshold=0.8)
    rows=[]
    for s in segs:
        x=s.text.strip()
        if x: rows.append((offset+s.start,offset+s.end,x))
    return index, rows

def main():
    from imageio_ffmpeg import get_ffmpeg_exe
    from faster_whisper import WhisperModel
    input_path=WORK/"input.ogg"
    with tarfile.open("/tmp/asr_bundle.tar.gz",mode="r:*") as tf:
        names=[x for x in tf.getmembers() if x.isfile() and x.name.endswith("assets/asr_input.ogg")]
        if not names: raise RuntimeError("Private audio not found.")
        source=tf.extractfile(names[0]);assert source
        input_path.write_bytes(source.read())
    stage("private_audio_received",input_path.stat().st_size)
    # Avoid exposing source voice to public repository, logs or artifacts.
    wav=WORK/"mono16k.wav"
    subprocess.run([get_ffmpeg_exe(),"-hide_banner","-loglevel","error","-y","-i",
                    str(input_path),"-ac","1","-ar","16000","-c:a","pcm_s16le",str(wav)],check=True,timeout=500)
    stage("audio_decoded",wav.stat().st_size)
    input_path.unlink(missing_ok=True)
    Path("/tmp/asr_bundle.tar.gz").unlink(missing_ok=True)
    files=[]
    size=600*16000
    with wave.open(str(wav),"rb") as f:
        assert f.getframerate()==16000 and f.getnchannels()==1 and f.getsampwidth()==2
        total=f.getnframes()
        for k in range(math.ceil(total/size)):
            part=WORK/f"part_{k:02d}.pcm"
            part.write_bytes(f.readframes(min(size,total-k*size)))
            files.append((k,str(part),k*600.0))
    wav.unlink(missing_ok=True)
    stage("chunks_created",len(files),"duration_seconds",round(total/16000.0,1))
    # Download the openly licensed model once before spawning workers.
    stage("downloading_base_model")
    model=WhisperModel("base",device="cpu",compute_type="int8",cpu_threads=1,download_root=str(WORK/"models"))
    del model
    stage("model_ready")
    completed={}
    started=time.monotonic()
    with ProcessPoolExecutor(max_workers=4) as pool:
        futures={pool.submit(chunk_worker,*item):item[0] for item in files}
        for future in as_completed(futures):
            idx,rows=future.result()
            completed[idx]=rows
            stage("chunk_finished",idx+1,"of",len(files),"speech_segments",len(rows),
                  "minutes_elapsed",round((time.monotonic()-started)/60,1))
            Path(files[idx][1]).unlink(missing_ok=True)
    lines=["# 2026年12月2日考古学课堂录音—真实中文ASR原始底稿",
           "","> 自动识别结果，按原始录音时间标注；专业术语和错字需与课本核对。",""]
    n=0
    for idx in sorted(completed):
        lines.append(f"## 第{idx+1:02d}段（原录音 {idx*10:02d}分钟起）")
        lines.append("")
        for a,b,s in completed[idx]:
            lines.append(f"[{a:.1f}—{b:.1f}] {s}")
            lines.append("")
            n+=1
    out=Path("/tmp/transcript.md")
    out.write_text("\n".join(lines),encoding="utf8")
    stage("full_complete","segments",n,"chars",len(out.read_text()),"seconds",round(time.monotonic()-started,1))
if __name__=="__main__":
    main()
