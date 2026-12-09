import base64
import io
import os
import time
import fitz
from fastapi.testclient import TestClient
from app.main import app


def rpc(name, args=None, id=3):
    return {'jsonrpc':'2.0','id':id,'method':name,'params':args or {}}


def make_pdf():
    d=fitz.open();p=d.new_page(width=200,height=300);p.insert_text((20,35),'OCR TEST',fontsize=13)
    data=d.tobytes();d.close();return data


def test_mcp_tools_and_upload(tmp_path,monkeypatch):
    monkeypatch.setenv('OCR_API_KEY','testkey')
    monkeypatch.setattr('app.main.ROOT',tmp_path)
    h={'Authorization':'Bearer testkey','Accept':'application/json, text/event-stream'}
    with TestClient(app) as client:
        assert client.post('/mcp',json=rpc('initialize',id=1)).status_code==401
        info=client.post('/mcp',headers=h,json=rpc('initialize',id=1)).json()['result']
        assert 'tools' in info['capabilities']
        names=client.post('/mcp',headers=h,json=rpc('tools/list')).json()['result']['tools']
        assert 'ocr_submit_pdf_base64' in [x['name'] for x in names]
        query=rpc('tools/call',{'name':'ocr_submit_pdf_base64','arguments':{'base64_pdf':base64.b64encode(make_pdf()).decode(),'dpi':100}})
        x=client.post('/mcp',headers=h,json=query).json()['result']
        import json
        job=json.loads(x['content'][0]['text'])['job_id']
        state={}
        for _ in range(100):
            state=json.loads(client.post('/mcp',headers=h,json=rpc('tools/call',{'name':'ocr_job_status','arguments':{'job_id':job}})).json()['result']['content'][0]['text'])
            if state['status'] in ('completed','failed'):
                break
            time.sleep(.15)
        assert state['status']=='completed',state
        res=client.post('/mcp',headers=h,json=rpc('tools/call',{'name':'ocr_get_markdown','arguments':{'job_id':job}})).json()['result']
        contents=json.loads(res['content'][0]['text'])
        assert contents['ready'] and 'OCR待校' in contents['text']
