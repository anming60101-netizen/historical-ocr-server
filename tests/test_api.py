import io
import os
import time
from pathlib import Path
import fitz
import pytest
from fastapi.testclient import TestClient

from app.main import app


def make_pdf():
    d=fitz.open();p=d.new_page(width=200,height=300)
    p.insert_text((20,30), 'OCR CHECK', fontsize=13)
    result=d.tobytes();d.close();return result


def test_health():
    x=TestClient(app).get('/health');assert x.status_code==200 and x.json()['status']=='ok'


def test_private():
    assert TestClient(app).get('/engines').status_code==503


def test_job(tmp_path, monkeypatch):
    monkeypatch.setenv('OCR_API_KEY', 'testkey')
    monkeypatch.setattr('app.main.ROOT', tmp_path)
    with TestClient(app) as client:
        assert client.get('/engines').status_code==401
        assert client.get('/engines',headers={'X-OCR-API-Key':'testkey'}).status_code==200
        x=client.post('/jobs',headers={'X-OCR-API-Key':'testkey'}, files={'file':('a.pdf',make_pdf(),'application/pdf')},
                      data={'engine':'tesseract','start':1,'end':1,'dpi':100})
        assert x.status_code==200,x.text
        job=x.json()['job_id']
        state=None
        for _ in range(90):
            state=client.get('/jobs/'+job,headers={'X-OCR-API-Key':'testkey'}).json()
            if state['status'] in ('completed','failed'): break
            time.sleep(0.2)
        assert state['status']=='completed',state
        y=client.get('/jobs/'+job+'/result.md',headers={'X-OCR-API-Key':'testkey'})
        assert y.status_code==200
        assert 'PDF第001頁' in y.text
        assert 'OCR待校' in y.text
        assert client.get('/jobs/'+job+'/result.zip',headers={'X-OCR-API-Key':'testkey'}).status_code==200
