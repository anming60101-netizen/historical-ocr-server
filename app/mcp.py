"""Minimal stateless MCP Streamable HTTP bridge for the OCR REST API.

MCP protocol behavior here is locally tested; actual ChatGPT remote connection
must be tested after deploying a real HTTPS server.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .engine import capabilities

router = APIRouter()
PROTOCOL = '2025-03-26'

TOOLS = [
    {
        'name': 'ocr_engine_status',
        'description': 'Return actual availability of installed OCR engines. PaddleOCR and Kraken require models; CathayOCR requires a Windows node.',
        'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    },
    {
        'name': 'ocr_submit_pdf_base64',
        'description': 'Submit a small PDF supplied as base64 bytes for an asynchronous OCR job; output is machine text marked unverified.',
        'inputSchema': {'type': 'object', 'properties': {
            'base64_pdf': {'type':'string', 'description':'Complete PDF bytes encoded in base64; limit by OCR_MAX_UPLOAD_MB.'},
            'engine': {'type':'string','enum':['tesseract','paddleocr','kraken'],'default':'tesseract'},
            'start': {'type':'integer','minimum':1,'default':1},
            'end': {'type':'integer','minimum':1},
            'dpi': {'type':'integer','minimum':72,'maximum':300,'default':170},
        }, 'required':['base64_pdf']},
    },
    {
        'name': 'ocr_job_status',
        'description': 'Check progress and errors for one OCR job.',
        'inputSchema': {'type':'object','properties':{'job_id':{'type':'string'}},'required':['job_id']},
    },
    {
        'name': 'ocr_get_markdown',
        'description': 'Read a chunk of generated Markdown by offset; supports full output in repeated chunks.',
        'inputSchema': {'type':'object','properties':{'job_id':{'type':'string'},
            'offset':{'type':'integer','minimum':0,'default':0},
            'max_chars':{'type':'integer','minimum':100,'maximum':30000,'default':15000}},'required':['job_id']},
    },
]


def _reply(request_id, result=None, error=None):
    out = {'jsonrpc':'2.0','id':request_id}
    if error is not None:
        out['error']=error
    else:
        out['result']=result
    return out


def _content(value):
    return {'content':[{'type':'text','text':json.dumps(value,ensure_ascii=False)}], 'isError':False}


def _call(name, args):
    from .main import ROOT, MAX_BYTES, MAX_PAGES, POOL, read_state, work, job_folder
    if name == 'ocr_engine_status':
        return capabilities()
    if name == 'ocr_submit_pdf_base64':
        try:
            data=base64.b64decode(args.get('base64_pdf',''),validate=True)
        except Exception:
            raise ValueError('base64_pdf is not valid base64')
        if not data.startswith(b'%PDF-') or len(data)>MAX_BYTES:
            raise ValueError('Not a PDF or exceeds maximum size')
        import fitz
        document=fitz.open(stream=data,filetype='pdf')
        total=len(document);document.close()
        engine=args.get('engine','tesseract')
        if engine not in ('tesseract','paddleocr','kraken'):
            raise ValueError('Unknown OCR engine')
        start=args.get('start',1);end=args.get('end',total);dpi=args.get('dpi',170)
        if not isinstance(start,int) or not isinstance(end,int) or start<1 or end>total or start>end or end-start+1>MAX_PAGES:
            raise ValueError('Page range exceeds available pages or service limit')
        if not isinstance(dpi,int) or not 72<=dpi<=300:
            raise ValueError('DPI must be 72 to 300')
        job_id=str(uuid.uuid4())
        folder=ROOT/job_id
        folder.mkdir(parents=True,mode=0o700,exist_ok=False)
        (folder/'source.pdf').write_bytes(data)
        (folder/'state.json').write_text(json.dumps({'id':job_id,'status':'queued',
            'engine':engine,'source_name':'uploaded.pdf','start':start,'end':end,
            'total_pdf_pages':total,'dpi':dpi,'progress':{'completed':0,'requested':end-start+1}},
            ensure_ascii=False),encoding='utf-8')
        POOL.submit(work,folder,engine,start,end,dpi)
        return {'job_id':job_id,'status':'queued','pages':end-start+1}
    if name == 'ocr_job_status':
        return read_state(job_folder(args['job_id']))
    if name == 'ocr_get_markdown':
        folder=job_folder(args['job_id'])
        if read_state(folder).get('status') != 'completed':
            return {'ready': False, 'status':read_state(folder).get('status')}
        txt=(folder/'result.md').read_text(encoding='utf-8')
        offset=int(args.get('offset',0));count=max(100,min(30000,int(args.get('max_chars',15000))))
        if offset<0:
            raise ValueError('offset must be nonnegative')
        return {'ready':True,'text':txt[offset:offset+count],'offset':offset,
                'next_offset':offset+count if offset+count<len(txt) else None,
                'total_chars':len(txt)}
    raise ValueError('Unknown tool name')


@router.post('/mcp')
async def mcp(request: Request):
    # MCP requires explicit bearer credentials; never log or echo the secret.
    wanted=os.getenv('OCR_API_KEY')
    provided=request.headers.get('X-OCR-API-Key') or request.headers.get('Authorization','').removeprefix('Bearer ')
    if not wanted:
        raise HTTPException(503,'Missing server credential')
    if not provided or not secrets.compare_digest(wanted,provided):
        raise HTTPException(401,'Unauthorized')
    try:
        msg=await request.json()
    except Exception:
        return JSONResponse(_reply(None,error={'code':-32700,'message':'Invalid JSON'}))
    if not isinstance(msg,dict):
        return JSONResponse(_reply(None,error={'code':-32600,'message':'Invalid JSON-RPC request'}))
    method=msg.get('method');request_id=msg.get('id')
    if method=='notifications/initialized':
        return Response(status_code=202)
    if method=='initialize':
        response=_reply(request_id,{'protocolVersion':PROTOCOL,'capabilities':{'tools':{'listChanged':False}},
                                    'serverInfo':{'name':'historical-ocr-service','version':'0.2.0'}})
    elif method=='ping':
        response=_reply(request_id,{})
    elif method=='tools/list':
        response=_reply(request_id,{'tools':TOOLS})
    elif method=='tools/call':
        params=msg.get('params') or {}
        try:
            content=_content(_call(params.get('name'), params.get('arguments') or {}))
        except Exception as e:
            content={'content':[{'type':'text','text':str(e)}],'isError':True}
        response=_reply(request_id,content)
    else:
        response=_reply(request_id,error={'code':-32601,'message':'Method not found'})
    # A stateless server may use a single JSON response per request.
    return JSONResponse(response,headers={'MCP-Protocol-Version':PROTOCOL})
