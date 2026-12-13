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
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import hashlib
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
CHUNK = 64 * 1024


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
    """Public API metadata with bounded, staggered retries.

    Multiple simultaneous GitHub runs overloaded a previously working
    public instance. Retry only transient 403/500/timeouts without credentials.
    """
    failures=[]
    for round_index in range(3):
        for host in INSTANCES:
            url=f'{host}/api/v1/videos/{video_id}'
            try:
                with urlopen(Request(url,headers={'User-Agent':USER_AGENT,'Accept':'application/json'}),timeout=15) as resp:
                    data=json.loads(resp.read(2_000_000))
                if data.get('error') or not data.get('adaptiveFormats'):
                    raise ValueError('No audio metadata')
                duration=int(data.get('lengthSeconds') or 0)
                if duration>MAX_SECONDS: raise ValueError('Duration exceeds 4-hour resource guardrail')
                print('MEDIA_METADATA',json.dumps({'instance':host,'title':data.get('title'),'duration':duration,'audio_formats':len(data.get('adaptiveFormats') or []),'captions':len(data.get('captions') or []),'round':round_index+1},ensure_ascii=False),flush=True)
                return host,data
            except Exception as e:
                failures.append(f'round{round_index+1}:{host}: {type(e).__name__}: {str(e)[:80]}')
        if round_index<2:
            delay=(round_index+1)*12
            print('METADATA_RETRY_DELAY',delay,flush=True)
            time.sleep(delay)
    raise RuntimeError('No reachable video API after 3 attempts: '+'; '.join(failures[-15:]))

def download_proxy_audio(video_id: str, instance: str, metadata: dict, output: Path) -> dict:
    """Fetch real audio with bounded, verified ranges and retries.

    64 KiB is deliberate: the observed public proxy returns HTTP 206 for
    small ranges but intermittently times out on 512 KiB ranges.
    """
    audio=[a for a in (metadata.get('adaptiveFormats') or []) if str(a.get('type','')).startswith('audio/')]
    itags=[int(x.get('itag') or 0) for x in audio]
    candidates=[x for x in (251,140,139,250,249) if x in itags]
    if not candidates: candidates=list(dict.fromkeys(x for x in itags if x))
    if not candidates: raise RuntimeError('No audio track in video metadata')

    # Prefer a single ordinary GET. The source's 64KiB/512KiB Range requests
    # intermittently timed out, while the complete HTTP 200 audio stream
    # returned 1 MiB in about 1.1 seconds in a real GitHub runner test.
    for itag in candidates:
        url=f'{instance}/latest_version?id={video_id}&itag={itag}&local=true'
        tmp=output.with_suffix('.part')
        for attempt in range(2):
            try:
                req=Request(url,headers={'User-Agent':USER_AGENT})
                size=0
                with urlopen(req,timeout=28) as resp:
                    if resp.status != 200:
                        raise RuntimeError(f'Whole-stream server response {resp.status}, expected 200')
                    advertised=resp.headers.get('Content-Length','')
                    if not advertised.isdigit():
                        raise RuntimeError('Whole stream lacks verifiable Content-Length')
                    expected=int(advertised)
                    if expected<1_000 or expected>MAX_BYTES:
                        raise RuntimeError('Media length out of accepted range')
                    with tmp.open('wb') as w:
                        while True:
                            piece=resp.read(min(1024*1024,MAX_BYTES-size))
                            if not piece:break
                            w.write(piece)
                            size+=len(piece)
                            if size>expected or size>MAX_BYTES:
                                raise RuntimeError('Stream longer than declared length')
                            if size%(1024*1024)<len(piece):
                                print('MEDIA_STREAM_PROGRESS',size,expected,flush=True)
                if size!=expected:
                    raise RuntimeError(f'Incomplete media: got {size} bytes, expected {expected}')
                with tmp.open('rb') as f: header=f.read(128)
                if not (header.startswith(b'ID3') or b'ftyp' in header or header.startswith(b'OggS') or header.startswith(b'\x1a\x45\xdf\xa3')):
                    raise RuntimeError('Whole stream has invalid media header')
                os.replace(tmp,output)
                print('MEDIA_STREAM_COMPLETED',size,'ITAG',itag,flush=True)
                return {'itag':itag,'bytes':size,'expected_bytes':expected,'download_mode':'continuous-http-200'}
            except Exception as e:
                tmp.unlink(missing_ok=True)
                print('MEDIA_STREAM_RETRY',itag,attempt+1,type(e).__name__,str(e)[:200],flush=True)
                if attempt==0: time.sleep(1)


    def request_range(url, start: int, end: int, required_total=None, max_attempts=8, timeout_seconds=18):
        failures=[]
        for attempt in range(max_attempts):
            try:
                req=Request(url,headers={'User-Agent':USER_AGENT,'Range':f'bytes={start}-{end}'})
                with urlopen(req,timeout=timeout_seconds) as resp:
                    status=resp.status
                    hdr=resp.headers.get('Content-Range','')
                    data=resp.read(end-start+1)
                if status != 206:
                    raise RuntimeError(f'Required 206, got {status}')
                match=re.fullmatch(r'bytes\s+(\d+)-(\d+)/(\d+)',hdr.strip())
                if not match:
                    raise RuntimeError(f'Invalid Content-Range: {hdr!r}')
                lo,hi,total=map(int,match.groups())
                if lo!=start or hi!=start+len(data)-1 or len(data)!=end-start+1:
                    raise RuntimeError('Incomplete or incorrect byte range')
                if total <= 0 or total>MAX_BYTES:
                    raise RuntimeError('Media exceeds 128 MiB safety bound')
                if required_total is not None and total!=required_total:
                    raise RuntimeError('Media changed total size during download')
                return total,data
            except Exception as e:
                failures.append(f'{type(e).__name__}:{str(e)[:90]}')
                if attempt<max_attempts-1: time.sleep(min(4,0.8*(attempt+1)))
        raise RuntimeError(f'Range {start}-{end} failed after {max_attempts} retries: '+'; '.join(failures[-3:]))

    errors=[]
    for itag in candidates:
        url=f'{instance}/latest_version?id={video_id}&itag={itag}&local=true'
        tmp=output.with_suffix('.part')
        try:
            # Probe a nonzero range first: the first video bytes sometimes suffer
            # cold-cache timeouts while subsequent ranges are immediately available.
            total=None
            if CHUNK < MAX_BYTES:
                try:
                    total,_=request_range(url,CHUNK,CHUNK,max_attempts=1,timeout_seconds=12)
                except Exception as e:
                    print('MEDIA_NONZERO_PROBE_FAILED',itag,str(e)[:160],flush=True)
            if total is None:
                total,_=request_range(url,0,0)
            total_chunks=(total+CHUNK-1)//CHUNK
            completed=0
            lock=threading.Lock()
            print('MEDIA_SIZE',total,'CHUNKS',total_chunks,'ITAG',itag,flush=True)
            with tmp.open('w+b') as handle:
                handle.truncate(total)
                def fetch_and_store(i):
                    start=i*CHUNK
                    end=min(start+CHUNK,total)-1
                    _,data=request_range(url,start,end,total)
                    with lock:
                        handle.seek(start)
                        handle.write(data)
                    return len(data)
                # Three workers avoid flooding publicly hosted proxy services.
                with ThreadPoolExecutor(max_workers=3) as pool:
                    futs=[pool.submit(fetch_and_store,i) for i in range(total_chunks)]
                    try:
                        for fut in as_completed(futs):
                            fut.result()
                            completed+=1
                            if completed%8==0 or completed==total_chunks:
                                print('MEDIA_PROGRESS',completed,total_chunks,flush=True)
                    except Exception:
                        for fut in futs: fut.cancel()
                        raise
                handle.flush()
                handle.seek(0)
                header=handle.read(128)
                if not (header.startswith(b'ID3') or b'ftyp' in header or header.startswith(b'OggS') or header.startswith(b'\x1a\x45\xdf\xa3')):
                    raise RuntimeError('Downloaded bytes do not start with a recognized media header')
            if tmp.stat().st_size != total:
                raise RuntimeError('Downloaded media failed final byte-count audit')
            os.replace(tmp,output)
            return {'itag':itag,'bytes':total,'expected_bytes':total,'chunks':total_chunks}
        except Exception as e:
            print('MEDIA_ITAG_FAILED',itag,type(e).__name__,str(e)[:300],flush=True)
            errors.append(f'{itag}: {str(e)[:250]}')
            tmp.unlink(missing_ok=True)
    raise RuntimeError('All audio formats failed: '+'; '.join(errors))


def stamp(seconds: float, sep: str = ',') -> str:
    x=max(0,round(seconds*1000));h,rem=divmod(x,3600000);m,rem=divmod(rem,60000);s,ms=divmod(rem,1000)
    return f'{h:02}:{m:02}:{s:02}{sep}{ms:03}'


def transcribe(audio: Path, duration: int, language: str, model_name: str, output: Path, metadata: dict, source: dict, term_hints: list[str] | None = None):
    from faster_whisper import WhisperModel
    model=WhisperModel(model_name,device='cpu',compute_type='int8')
    hints=[str(x).strip() for x in (term_hints or []) if isinstance(x,str) and 1<=len(x.strip())<=24 and '\n' not in x][:25]
    prompt=('视频主题专有名词：'+'、'.join(hints)+'。') if hints else None
    if prompt:print('ASR_CONTEXT_TERMS',json.dumps(hints,ensure_ascii=False),flush=True)
    segments_iter,info=model.transcribe(str(audio),language=None if language=='auto' else language,beam_size=5,vad_filter=False,condition_on_previous_text=True,initial_prompt=prompt)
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



PIPED_PUBLIC_APIS = (
    "https://pipedapi.kavin.rocks",
    "https://pipedapi.leptons.xyz",
    "https://piped-api.privacy.com.de",
    "https://pipedapi.adminforge.de",
    "https://api.piped.yt",
    "https://pipedapi.nosebs.ru",
    "https://pipedapi-libre.kavin.rocks",
    "https://pipedapi.drgns.space",
    "https://pipedapi.owo.si",
    "https://api.piped.private.coffee",
    "https://piped-api.codespace.cz",
)

def download_piped_public_audio(video_id: str, output: Path) -> dict:
    """Try documented public Piped API streams, validate actual audio.

    Never reads cookies, tokens or local browser state, and rejects unknown
    URL schemes or non-public IP literals. Each media file is bounded.
    """
    import av
    import ipaddress
    from urllib.parse import urlparse
    errors=[]
    for api in PIPED_PUBLIC_APIS:
        try:
            url=api+"/streams/"+video_id
            with urlopen(Request(url,headers={'User-Agent':USER_AGENT,
                   'Accept':'application/json'}),timeout=12) as resp:
                item=json.loads(resp.read(2_000_000))
            expected_duration=float(item.get("duration") or 0)
            if expected_duration > MAX_SECONDS:
                raise RuntimeError("duration too long")
            tracks=item.get('audioStreams') or []
            if not isinstance(tracks,list): raise ValueError("audioStreams absent")
            print('PIPED_META',api,'tracks',len(tracks),'duration',expected_duration,flush=True)
            tracks.sort(key=lambda q: (not ('audio' in str(q.get('mimeType','')).lower()),-int(q.get('bitrate') or 0)))
            for info in tracks[:4]:
                tmp=output.with_suffix('.pipedpart')
                try:
                    streamurl=str(info.get('url') or '')
                    parsed=urlparse(streamurl)
                    if parsed.scheme!='https' or not parsed.hostname or (parsed.port not in (None,443)):
                        raise ValueError('not HTTPS public CDN')
                    if parsed.hostname in ('localhost','127.0.0.1'):
                        raise ValueError('local target refused')
                    try:
                        literal=ipaddress.ip_address(parsed.hostname)
                        if not literal.is_global: raise ValueError('non-public literal IP')
                    except ValueError as exc:
                        if str(exc)=='non-public literal IP':raise
                    total=None
                    count=0
                    with urlopen(Request(streamurl,headers={'User-Agent':USER_AGENT}),timeout=30) as resp:
                        if resp.status!=200: raise RuntimeError('non-200 stream')
                        final=urlparse(resp.url)
                        if final.scheme!='https': raise RuntimeError('redirect left HTTPS')
                        declared=resp.headers.get('Content-Length','')
                        total=int(declared) if declared.isdigit() else None
                        if total is not None and not 1000<=total<=MAX_BYTES:
                            raise RuntimeError('declared media exceeds bound')
                        with tmp.open('wb') as dest:
                            while True:
                                chunk=resp.read(min(1024*1024,MAX_BYTES-count+1))
                                if not chunk:break
                                dest.write(chunk)
                                count+=len(chunk)
                                if count>MAX_BYTES or (total is not None and count>total):
                                    raise RuntimeError('download exceeds bound')
                    if count<1000 or (total is not None and count!=total):
                        raise RuntimeError('incomplete public media response')
                    with av.open(str(tmp)) as container:
                        streams=[x for x in container.streams if x.type=='audio']
                        if not streams:raise RuntimeError('no decoded audio track')
                        seconds=float(container.duration or 0)/av.time_base
                        if not 10<=seconds<=MAX_SECONDS:raise RuntimeError('invalid duration')
                        if expected_duration and abs(seconds-expected_duration)>45:
                            raise RuntimeError('container duration differs from source metadata')
                    os.replace(tmp,output)
                    record={'source':'piped-public-audio','host':api,
                            'cdn_hostname':parsed.hostname,'bytes':count,
                            'expected_bytes':total,'container_seconds':round(seconds,2),
                            'download_mode':'piped-https-stream',
                            'length_verified':total is not None}
                    print('PIPED_AUDIO_SUCCESS',json.dumps(record),flush=True)
                    return record
                except Exception as exc:
                    tmp.unlink(missing_ok=True)
                    errors.append(f"{api} stream: {type(exc).__name__} {str(exc)[:100]}")
        except Exception as exc:
            errors.append(f"{api} metadata: {type(exc).__name__} {str(exc)[:100]}")
    raise RuntimeError('Public Piped API fallback failed: '+'; '.join(errors[-15:]))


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
    with tempfile.TemporaryDirectory() as tmp:
        audio=Path(tmp)/'source.mp4'
        try:
            if job.get('force_direct_fallback',False):
                raise RuntimeError('Explicitly testing bounded direct audio streams without metadata dependency')
            instance,data=fetch_metadata(video)
        except RuntimeError as exc:
            print('METADATA_UNAVAILABLE_DIRECT_AUDIO_FALLBACK',str(exc)[:400],flush=True)
            instance=None
            data={'title':video,'lengthSeconds':0,'adaptiveFormats':[]}
        source=None
        if instance:
            try:
                source=download_proxy_audio(video,instance,data,audio)
            except Exception as proxy_error:
                print('PUBLIC_PROXY_AUDIO_FAILED_TRY_ALTERNATES',
                      type(proxy_error).__name__,str(proxy_error)[:600],flush=True)
        if source is None:
            failures=[]
            for host in INSTANCES:
                if source: break
                for itag in (139,140,251):
                    temp=audio.with_suffix('.part')
                    try:
                        url=f'{host}/latest_version?id={video}&itag={itag}&local=true'
                        with urlopen(Request(url,headers={'User-Agent':USER_AGENT}),timeout=13) as response:
                            if response.status != 200:
                                raise RuntimeError('expected full HTTP 200 stream')
                            header=response.headers
                            # HTTP chunked media is valid without Content-Length.
                            # Bound the read and verify audio container duration.
                            declared=header.get('Content-Length','')
                            total=int(declared) if declared.isdigit() else None
                            if total is not None and not 1000<=total<=MAX_BYTES:
                                raise RuntimeError('invalid media length')
                            count=0
                            with temp.open('wb') as dest:
                                while True:
                                    chunk=response.read(min(1024*1024,MAX_BYTES-count))
                                    if not chunk: break
                                    dest.write(chunk)
                                    count+=len(chunk)
                                    if count>MAX_BYTES or (total is not None and count>total): raise RuntimeError('extra media bytes')
                        if count<1000: raise RuntimeError('media stream too small')
                        if total is not None and count!=total: raise RuntimeError('incomplete media stream')
                        with temp.open('rb') as fh: magic=fh.read(64)
                        if not (magic.startswith(b'ID3') or b'ftyp' in magic or magic.startswith(b'OggS') or magic.startswith(b'\\x1a\\x45\\xdf\\xa3')):
                            raise RuntimeError('not a verified audio container')
                        import av
                        with av.open(str(temp)) as probe:
                            audio_tracks=[stream for stream in probe.streams if stream.type=='audio']
                            if not audio_tracks: raise RuntimeError('no decodable audio stream')
                            container_seconds=float(probe.duration or 0)/av.time_base
                            if not 10<=container_seconds<=MAX_SECONDS:
                                raise RuntimeError('audio container missing plausible duration')
                        os.replace(temp,audio)
                        source={'itag':itag,'bytes':count,'expected_bytes':total,
                                'download_mode':'fallback-http200-length-optional','host':host,
                                'container_seconds':round(container_seconds,2),
                                'length_verified':total is not None}
                        print('DIRECT_AUDIO_FALLBACK_SUCCESS',json.dumps(source),flush=True)
                        break
                    except Exception as err:
                        temp.unlink(missing_ok=True)
                        failures.append(f'{host}/{itag}: {type(err).__name__}:{str(err)[:100]}')
            if source is None:
                # Last resort: ask the public YouTube extractor directly.
                # Do not use cookies, sign-in tokens, or any paid proxy.
                import subprocess
                direct_errors=[]
                for client in ('android','web_embedded'):
                    target=str(audio.parent / f'ytdlp-{client}.%(ext)s')
                    cmd=['yt-dlp','--no-playlist','--no-part','--retries','1',
                         '--socket-timeout','20','--js-runtimes','node',
                         '--remote-components','ejs:github',
                         '--extractor-args',f'youtube:player_client={client}',
                         '--sleep-requests','1','-f','bestaudio/best',
                         '-o',target,'https://www.youtube.com/watch?v='+video]
                    try:
                        proc=subprocess.run(cmd,capture_output=True,text=True,timeout=240)
                        print('DIRECT_YTDLP_STATUS',client,proc.returncode,
                              'STDOUT',proc.stdout[-1800:],
                              'STDERR',proc.stderr[-1800:],flush=True)
                        choices=[q for q in audio.parent.glob(f'ytdlp-{client}.*')
                                 if q.is_file() and q.stat().st_size>=1000
                                 and not q.name.endswith('.part')]
                        if proc.returncode == 0 and choices:
                            downloaded=max(choices,key=lambda q:q.stat().st_size)
                            with downloaded.open('rb') as fh: magic=fh.read(128)
                            valid=(magic.startswith(b'ID3') or b'ftyp' in magic
                                   or magic.startswith(b'OggS')
                                   or magic.startswith(bytes.fromhex('1a45dfa3')))
                            if not valid: raise RuntimeError('yt-dlp file is not a valid audio container')
                            os.replace(downloaded,audio)
                            source={'itag':0,'bytes':audio.stat().st_size,
                                    'expected_bytes':audio.stat().st_size,
                                    'download_mode':'youtube-direct-yt-dlp-'+client}
                            print('DIRECT_YTDLP_SUCCESS',client,source['bytes'],flush=True)
                            break
                        raise RuntimeError('yt-dlp direct media retrieval failed')
                    except Exception as direct_attempt_error:
                        direct_errors.append(client+': '+str(direct_attempt_error)[:200])
                if source is None:
                    direct_error=RuntimeError('; '.join(direct_errors))
                    print('YTDLP_FALLBACK_FAILED',str(direct_error)[:500],flush=True)
                    try:
                        source=download_piped_public_audio(video,audio)
                    except Exception as piped_error:
                        raise RuntimeError('No accessible public audio source: '+
                            '; '.join(failures[-10:])+
                            '; yt-dlp: '+str(direct_error)+
                            '; Piped: '+str(piped_error)) from piped_error
        duration=int(data.get('lengthSeconds') or 0)
        if not duration:
            import av
            with av.open(str(audio)) as container:
                if not container.duration: raise RuntimeError('source has no measurable duration')
                duration=int(round(float(container.duration/av.time_base)))
            if not 0<duration<=MAX_SECONDS: raise RuntimeError('media duration exceeds limit')
        hints=job.get('term_hints',[])
        if not isinstance(hints,list) or len(hints)>25:raise ValueError('term_hints must be a list of at most 25 terms')
        transcribe(audio,duration,lang,model,Path('transcription-result'),{'video_id':video,'title':data.get('title'),'source_url':'https://www.youtube.com/watch?v='+video},source,hints)

if __name__=='__main__':main()
