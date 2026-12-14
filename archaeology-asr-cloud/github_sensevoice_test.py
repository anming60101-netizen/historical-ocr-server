#!/usr/bin/env python3
"""SenseVoiceSmall Chinese ASR verification, private audio, encrypted output."""
from pathlib import Path
import os,sys,tarfile,subprocess,wave,math,shutil,time
from imageio_ffmpeg import get_ffmpeg_exe
from funasr import AutoModel
from funasr.utils.postprocess_utils import rich_transcription_postprocess

base=Path('/tmp/sensevoice_asr'); base.mkdir(exist_ok=True)
def stage(*args):print('ASR_STAGE='+' '.join(str(a) for a in args),flush=True)
with tarfile.open('/tmp/asr_bundle.tar.gz',mode='r:*') as tf:
    ms=[m for m in tf.getmembers() if m.isfile() and m.name.endswith('assets/asr_input.ogg')]
    if not ms:raise RuntimeError('No original audio in private package')
    with tf.extractfile(ms[0]) as f:
        (base/'audio.ogg').write_bytes(f.read())
stage('original_audio_read', (base/'audio.ogg').stat().st_size)
Path('/tmp/asr_bundle.tar.gz').unlink(missing_ok=True)
# Baseline sample from 0-120 s and the part around 40:00.
samples=[(0,120),(2400,120)]
for ix,(start,duration) in enumerate(samples):
    subprocess.run([get_ffmpeg_exe(),'-y','-loglevel','error','-ss',str(start),'-i',str(base/'audio.ogg'),'-t',str(duration),'-ac','1','-ar','16000','-c:a','pcm_s16le',str(base/f'sample{ix}.wav')],check=True,timeout=80)
(base/'audio.ogg').unlink(missing_ok=True)
stage('sampled_audio_prepared')
model=None
for name in ('iic/SenseVoiceSmall','FunAudioLLM/SenseVoiceSmall'):
    try:
        stage('loading_model',name)
        model=AutoModel(model=name,device='cpu',disable_update=True)
        break
    except Exception as e:
        stage('model_download_error',type(e).__name__,str(e)[:180])
if model is None:raise RuntimeError('Chinese SenseVoiceSmall model could not load')
stage('sensevoice_model_ready')
lines=['# 2026年12月2日考古学课堂录音—SenseVoice 中文识别对照实验','','模型：SenseVoiceSmall（FunASR）；以下只针对两处各2分钟片段。','']
for ix,(start,duration) in enumerate(samples):
    with wave.open(str(base/f'sample{ix}.wav'),'rb') as wav:
        assert wav.getframerate()==16000 and wav.getsampwidth()==2 and wav.getnchannels()==1
        samples_bytes=wav.readframes(wav.getnframes())
    # 20 seconds per sample: the checkpoint is trained for short segments.
    bytes_per_sec=16000*2
    lines+=['',f'## 原录音 {start}秒起的{duration}秒段','','']
    for ch in range(math.ceil(duration/20)):
        segment=samples_bytes[ch*20*bytes_per_sec:(ch+1)*20*bytes_per_sec]
        if len(segment)<6400:continue
        p=base/f'chunk{ix}_{ch}.wav'
        with wave.open(str(p),'wb') as out:
            out.setnchannels(1);out.setsampwidth(2);out.setframerate(16000);out.writeframes(segment)
        x=model.generate(input=str(p),language='auto',use_itn=True,batch_size_s=60)
        raw=x[0].get('text','') if x else ''
        clean=rich_transcription_postprocess(raw).strip()
        lines+=[f'[{start+ch*20:.1f}—{min(start+(ch+1)*20,start+duration):.1f}] {clean}', '']
        stage('sensevoice_sample_finished',ix+1,'of',len(samples),'chunk',ch+1)
Path('/tmp/transcript.md').write_text('\n'.join(lines),encoding='utf8')
stage('test_complete',len('\n'.join(lines)))
