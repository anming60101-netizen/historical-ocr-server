#!/usr/bin/env python3
"""Public video to text for GitHub Actions; zero paid APIs, no browser cookies.

Runs only on user-authorized public media. No stored audio artifacts.
Output transcript in Github Actions artifact and log chunks for GPT retrieval.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

VIDEO_ID_RE = re.compile(r'^[A-Za-z0-9_-]{11}$')
INSTANCES = [
    'https://yt.chocolatemoo53.com',
    'https://inv.nadeko.net',
    'https://invidious.nerdvpn.de',
    'https://invidious.tiekoetter.com',
    'https://invidious.f5.si',
]
USER_AGENT = 'Mozilla/5.0 (compatible; personal-transcript-research/0.4)'
MAX_SECONDS = 4 * 60 * 60
MAX_BYTES = 128 * 1024 * 1024
CHUNK = 512 * 1024


def extract_id(value: str) -> str:
    value = str(value).strip()
    if VIDEO_ID_RE.fullmatch(value):
        return value
    p = urlsplit(value)
    if p.scheme != 'https' or p.hostname not in ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be', 'www.youtu.be'):
        raise ValueError('Expected an https YouTube video URL or an 11-character ID')
    if p.hostname and 'youtu.be' in p.hostname:
        candidate=p.path.strip('/').split('/')[0]
    elif p.path.rstrip('/') == '/watch':
        candidate=parse_qs(p.query).get('v',[''])[0]
    elif p.path.startswith(('/shorts/','/live/','/embed/')):
        candidate=p.path.strip('/').split('/')[1]
    else:
        raise ValueError('Unrecognized video URL')
    if not VIDEO_ID_RE.fullmatch(candidate):
        raise ValueError('Invalid video ID')
    return candidate


def fetch_metadata(video_id: str) -> tuple[str, dict]:
    failures=[]
    for host in INSTANCES:
        url=f'{host}/api/v1/videos/{video_id}'
        try:
            with urlopen(Request(url,headers={'User-Agent':USER_AGENT,'Accept':'application/json'}),timeout=15) as resp:
                data=json.loads(resp.read(2_000_000))
            if data.get('error') or not data.get('adaptiveFormats'):
                raise ValueError('No audio metadata')
            duration=int(data.get('lengthSeconds') or 0)
            if duration>MAX_SECONDS: raise ValueError('Duration exceeds 4-hour resource guardrail')
            print('MEDIA_METADATA',json.dumps({'instance':host,'title':data.get('title'),'duration':duration,'audio_formats':len(data.get('adaptiveFormats') or []),'captions':len(data.get('captions') or [])},ensure_ascii=False),flush=True)
            return host,data
        except Exception as e:
            failures.append(f'{host}: {str(e)[:80]}')
    raise RuntimeError('No reachable video API: '+'; '.join(failures))


def download_proxy_audio(video_id: str, instance: str, metadata: dict, output: Path) -> dict:
    audio=[a for a in (metadata.get('adaptiveFormats') or []) if str(a.get('type','')).startswith('audio/')]
    itags=[int(x.get('itag') or 0) for x in audio]
    candidates=[x for x in (139,140,251,250,249) if x in itags]
    if not candidates:
        candidates=list(dict.fromkeys(x for x in itags if x))
    if not candidates: raise RuntimeError('No audio track in video metadata')
    errors=[]
    for itag in candidates:
        url=f'{instance}/latest_version?id={video_id}&itag={itag}&local=true'
        try:
            tmp=output.with_suffix('.part')
            size=0
            total=None
            with tmp.open('wb') as w:
                while True:
                    if size>=MAX_BYTES:
                        raise RuntimeError('Media exceeds max temporary audio bytes')
                    end=min(size+CHUNK-1,MAX_BYTES-1)
                    data=None
                    last=None
                    for attempt in range(3):
                        try:
                            req=Request(url,headers={'User-Agent':USER_AGENT,'Range':f'bytes={size}-{end}'})
                            with urlopen(req,timeout=40) as resp:
                                data=resp.read(CHUNK)
                                status=resp.status
                                hdr=resp.headers.get('Content-Range','')
                            if status==200 and size>0:
                                raise RuntimeError('Unexpected full response for nonzero range')
                            if status==206:
                                m=re.search(r'bytes\s+(\d+)-(\d+)/(\d+|\*)',hdr)
                                if m:
                                    if int(m.group(1)) != size:
                                        raise RuntimeError('Incorrect range start')
                                    if m.group(3) != '*': total=int(m.group(3))
                            break
                        except Exception as e:
                            last=e
                            if attempt<2: time.sleep(1.5*(attempt+1))
                    if data is None:
                        raise RuntimeError(f'Range download failed: {last}')
                    if not data:
                        break
                    if size==0 and not (data.startswith(b'ID3') or b'ftyp' in data[:128] or data.startswith(b'OggS') or data.startswith(b'\x1a\x45\xdf\xa3')):
                        raise RuntimeError('Downloaded bytes are not a supported media header')
                    w.write(data)
                    size += len(data)
                    if size%(CHUNK*8)<CHUNK:
                        print('MEDIA_BYTES',size,'of',total,flush=True)
                    if total is not None and size>=total: break
                    if len(data)<CHUNK and total is None: break
            if size<50_000: raise RuntimeError('Media too short or incomplete')
            if total is not None and size!=total: raise RuntimeError('Audio size mismatch')
            os.replace(tmp,output)
            return {'itag':itag,'bytes':size,'expected_bytes':total}
        except Exception as e:
            errors.append(f'{itag}: {str(e)[:200]}')
            output.with_suffix('.part').unlink(missing_ok=True)
    raise RuntimeError('All audio formats failed: '+'; '.join(errors))


def stamp(seconds: float, sep: str = ',') -> str:
    x=max(0,round(seconds*1000));h,rem=divmod(x,3600000);m,rem=divmod(rem,60000);s,ms=divmod(rem,1000)
    return f'{h:02}:{m:02}:{s:02}{sep}{ms:03}'


def transcribe(audio: Path, duration: int, language: str, model_name: str, output: Path, metadata: dict, source: dict):
    from faster_whisper import WhisperModel
    model=WhisperModel(model_name,device='cpu',compute_type='int8')
    segments_iter,info=model.transcribe(str(audio),language=None if language=='auto' else language,beam_size=5,vad_filter=False,condition_on_previous_text=True)
    items=[]
    for s in segments_iter:
        items.append({'start':round(s.start,3),'end':round(s.end,3),'text':str(s.text)})
        if len(items)%50 == 0: print('ASR_SEGMENTS',len(items),flush=True)
    txt='\n'.join(s['text'] for s in items)+'\n'
    output.mkdir(parents=True,exist_ok=True)
    (output/'transcript.txt').write_text(txt,encoding='utf-8')
    (output/'transcript.md').write_text('# 原音自动识别逐字稿（未经人工校勘）\n\n'+txt,encoding='utf-8')
    (output/'segments.json').write_text(json.dumps({'metadata':metadata,'source':source,'language':info.language,'segments':items},ensure_ascii=False,indent=2),encoding='utf-8')
    blocks=[f"{i}\n{stamp(s['start'])} --> {stamp(s['end'])}\n{s['text'].strip()}" for i,s in enumerate(items,1)]
    (output/'transcript.srt').write_text('\n\n'.join(blocks)+'\n',encoding='utf-8')
    report={'model':model_name,'language':info.language,'segments':len(items),'characters':len(txt),'source_duration':duration,'last_segment_end':items[-1]['end'] if items else None,'audio_bytes':source['bytes'],'warning':'Automated transcription may contain missing words and name errors; review against audio.'}
    (output/'audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('ASR_REPORT',json.dumps(report,ensure_ascii=False),flush=True)
    # Chunk text for authenticated GPT GitHub-tool access without binary artifact downloading.
    # Never print media bytes or cookies into logs. Avoid printing transcript in public
    # repos by default; text is available in artifact to repository collaborators.
    if os.getenv('EMIT_TRANSCRIPT_LOG')=='1':
        for i in range(0,len(txt),2000):
            print('TRANSCRIPT_CHUNK',json.dumps({'offset':i,'text':txt[i:i+2000]},ensure_ascii=False),flush=True)
    return report


def main():
    a=argparse.ArgumentParser()
    a.add_argument('job_path')
    args=a.parse_args()
    job=json.loads(Path(args.job_path).read_text(encoding='utf-8'))
    video=extract_id(job['video'])
    model=job.get('model','small')
    if model not in ('tiny','base','small','medium','large-v3','turbo'):raise ValueError('Unsupported Whisper model')
    lang=job.get('language','auto')
    if not re.fullmatch(r'(auto|[a-z]{2,3}(?:-[A-Z]{2})?)',lang):raise ValueError('Invalid language')
    instance,data=fetch_metadata(video)
    with tempfile.TemporaryDirectory() as tmp:
        audio=Path(tmp)/'source.mp4'
        source=download_proxy_audio(video,instance,data,audio)
        transcribe(audio,int(data.get('lengthSeconds') or 0),lang,model,Path('transcription-result'),{'video_id':video,'title':data.get('title'),'source_url':'https://www.youtube.com/watch?v='+video},source)

if __name__=='__main__':main()
