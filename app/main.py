"""Real, self-hosted OCR HTTP API for a separately connected ChatGPT MCP server.

The HTTP API is not itself an MCP endpoint. A ChatGPT plugin connection must
be configured after successful deployment, and its authentication verified.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated

import fitz
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse

from .engine import capabilities, recognize

ROOT = Path(os.getenv('OCR_DATA_DIR', '/tmp/historical-ocr-jobs'))
MAX_BYTES = int(os.getenv('OCR_MAX_UPLOAD_MB', '25')) * 1024 * 1024
MAX_PAGES = int(os.getenv('OCR_MAX_PAGES', '250'))
POOL = ThreadPoolExecutor(max_workers=int(os.getenv('OCR_WORKERS', '1')))
LOCK = threading.Lock()
APP_STARTED = time.time()
app = FastAPI(title='Historical OCR API', version='0.2.0',
              description='Historical source OCR with explicit scan provenance and unverified Markdown.')


def auth(x_ocr_api_key: str | None = Header(default=None)) -> None:
    target = os.environ.get('OCR_API_KEY')
    if not target:
        raise HTTPException(503, 'Service API key not configured')
    if x_ocr_api_key is None or not secrets.compare_digest(x_ocr_api_key, target):
        raise HTTPException(401, 'Invalid API key')


def job_folder(job_id: str) -> Path:
    if len(job_id) != 36 or any(x not in '0123456789abcdef-' for x in job_id):
        raise HTTPException(404, 'Job not found')
    p = ROOT / job_id
    if not p.exists():
        raise HTTPException(404, 'Job not found')
    return p


def read_state(folder: Path) -> dict:
    return json.loads((folder / 'state.json').read_text(encoding='utf-8'))


def put_state(folder: Path, **changes) -> None:
    with LOCK:
        current = read_state(folder)
        current.update(changes)
        path = folder / 'state.json'
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(tmp, path)


def work(folder: Path, engine: str, start: int, end: int, dpi: int) -> None:
    put_state(folder, status='running')
    try:
        outcome = recognize(folder / 'source.pdf', folder, engine, start, end, dpi=dpi,
                            update=lambda p: put_state(folder, progress=p))
        put_state(folder, status='completed', outcome=outcome, finished_at=time.time())
    except Exception as exc:
        put_state(folder, status='failed', error=str(exc), finished_at=time.time())


@app.get('/health')
def health():
    return {'status': 'ok', 'version': '0.2.0', 'uptime_seconds': round(time.time()-APP_STARTED)}


@app.get('/engines', dependencies=[Depends(auth)])
def engines():
    return capabilities()


@app.post('/jobs', dependencies=[Depends(auth)])
async def new_job(file: UploadFile = File(...), engine: str = Form('tesseract'),
                  start: int = Form(1), end: int | None = Form(None), dpi: int = Form(170)):
    if engine not in ('tesseract', 'paddleocr', 'kraken'):
        raise HTTPException(422, 'Engine unavailable; check /engines')
    if not 72 <= dpi <= 300:
        raise HTTPException(422, 'dpi must be 72..300')
    if not ROOT.exists():
        ROOT.mkdir(parents=True, exist_ok=True)
    import uuid
    job_id = str(uuid.uuid4())
    folder = ROOT / job_id
    folder.mkdir(mode=0o700)
    path = folder / 'source.pdf'
    size = 0
    try:
        with path.open('wb') as out:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise HTTPException(413, f'PDF exceeds configured {MAX_BYTES//1024//1024} MB limit')
                out.write(chunk)
        try:
            doc = fitz.open(path)
            total = len(doc)
            doc.close()
        except Exception:
            raise HTTPException(422, 'Not a readable PDF')
        requested_end = end if end is not None else total
        if start < 1 or requested_end < start or requested_end > total or requested_end-start+1 > MAX_PAGES:
            raise HTTPException(422, 'Invalid page range or page limit exceeded')
        state = {'id': job_id, 'status': 'queued', 'engine': engine, 'source_name': Path(file.filename or 'scan.pdf').name,
                 'start': start, 'end': requested_end, 'total_pdf_pages': total, 'dpi': dpi,
                 'progress': {'completed': 0, 'requested': requested_end-start+1}, 'created_at': time.time()}
        (folder / 'state.json').write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')
        POOL.submit(work, folder, engine, start, requested_end, dpi)
        return {'job_id': job_id, 'status': 'queued', 'status_url': f'/jobs/{job_id}'}
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


@app.get('/jobs/{job_id}', dependencies=[Depends(auth)])
def get_job(job_id: str):
    return read_state(job_folder(job_id))


@app.get('/jobs/{job_id}/result.md', dependencies=[Depends(auth)])
def download_md(job_id: str):
    p = job_folder(job_id)
    if read_state(p)['status'] != 'completed':
        raise HTTPException(409, 'Job not complete')
    return FileResponse(p / 'result.md', media_type='text/markdown; charset=utf-8', filename='歷史文獻_OCR待校.md')


@app.get('/jobs/{job_id}/result.zip', dependencies=[Depends(auth)])
def download_bundle(job_id: str):
    p = job_folder(job_id)
    if read_state(p)['status'] != 'completed':
        raise HTTPException(409, 'Job not complete')
    zpath = p / 'result.zip'
    if not zpath.exists():
        with zipfile.ZipFile(zpath, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for f in ['result.md', 'ledger.json', 'state.json']:
                z.write(p / f, arcname=f)
    return FileResponse(zpath, media_type='application/zip', filename='歷史文獻_OCR結果.zip')

# MCP endpoint runs in the same service and shares jobs, engine availability,
# authentication, and result files with the REST interface.
from .mcp import router as mcp_router
app.include_router(mcp_router)
