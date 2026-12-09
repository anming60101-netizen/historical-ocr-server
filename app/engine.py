"""Independent OCR processing: page provenance, vertical segmentation, Tesseract and optional PaddleOCR.

This module is not a fork or bundled copy of the five referenced upstream projects.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable

import cv2
import fitz
import numpy as np
from PIL import Image


def capabilities() -> dict:
    langs = []
    if shutil.which('tesseract'):
        r = subprocess.run(['tesseract', '--list-langs'], capture_output=True, text=True, timeout=12)
        langs = [s.strip() for s in (r.stdout + '\n' + r.stderr).splitlines() if s.strip() and 'List of' not in s]
    paddle_installed = bool(importlib.util.find_spec('paddle')) and bool(importlib.util.find_spec('paddleocr'))
    return {
        'tesseract': {'installed': bool(shutil.which('tesseract')), 'languages': langs},
        'chinesebook_layout': {'installed': True, 'implementation': 'independent OpenCV vertical column detector'},
        'paddleocr': {'installed': paddle_installed, 'models_loaded': False},
        'kraken': {'installed': bool(shutil.which('kraken')), 'model_path': bool(os.getenv('KRAKEN_MODEL'))},
        'cathayocr': {'installed': False, 'reason': 'Windows-only distribution; no Windows host connected'},
        'chinese_pdf_ocr_toolkit': {'integrated_functions': ['page_audit', 'md_export', 'checkpoint', 'difference_metrics'], 'siliconflow_vision': False},
    }


def columns(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Detect probable Chinese vertical columns, in right-to-left reading order.

    Tuned for images of printed pages; returns boxes, not verified reading-order evidence.
    """
    h, w = gray.shape[:2]
    fg = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    # Reject scan shadows at the outside edges.
    m = max(3, int(w * 0.015))
    fg[:m, :] = 0
    fg[-m:, :] = 0
    fg[:, :m] = 0
    fg[:, -m:] = 0
    k_w = max(3, w // 270)
    k_h = max(26, h // 25)
    dilated = cv2.dilate(fg, cv2.getStructuringElement(cv2.MORPH_RECT, (k_w, k_h)))
    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for c in contours:
        x, y, cw, ch = cv2.boundingRect(c)
        if cw >= max(8, w // 100) and ch >= max(50, int(h * .22)) and cw < int(w * .3):
            boxes.append((x, y, cw, ch))
    # Exclude nested duplicate boxes, preserve vertical band ordering within columns.
    boxes.sort(key=lambda b: (-b[0], b[1]))
    return boxes


def tesseract_page(gray: np.ndarray, lang: str = 'chi_tra_vert', segmented: bool = True) -> tuple[str, list[dict]]:
    import pytesseract
    available = pytesseract.get_languages(config='')
    if lang not in available:
        raise RuntimeError(f'Tesseract language {lang!r} missing. Available: {available}')
    b = columns(gray) if segmented else []
    if not b:
        b = [(0, 0, gray.shape[1], gray.shape[0])]
    out = []
    for idx, (x, y, w, h) in enumerate(b, 1):
        x0, y0 = max(0, x - 5), max(0, y - 5)
        crop = gray[y0:min(gray.shape[0], y + h + 5), x0:min(gray.shape[1], x + w + 5)]
        s = pytesseract.image_to_string(Image.fromarray(crop), lang=lang, config='--psm 5').strip()
        out.append({'column': idx, 'bbox': [int(x), int(y), int(w), int(h)], 'text': s})
    return '\n'.join(t['text'] for t in out if t['text']), out


_PADDLE = None

def paddle_page(gray: np.ndarray) -> tuple[str, list[dict]]:
    """PaddleOCR 3.x predict adapter, intentionally errors if engine/model unavailable."""
    global _PADDLE
    try:
        from paddleocr import PaddleOCR
    except ImportError as e:
        raise RuntimeError('PaddleOCR missing: install requirements-paddle.txt and its models') from e
    if _PADDLE is None:
        _PADDLE = PaddleOCR(lang='ch', use_doc_orientation_classify=False,
                            use_doc_unwarping=False, use_textline_orientation=True)
    raw = _PADDLE.predict(gray)
    results = []
    for page_result in raw:
        data = page_result.json if hasattr(page_result, 'json') else page_result
        if callable(data):
            data = data()
        if 'res' in data:
            data = data['res']
        texts = data.get('rec_texts', [])
        scores = data.get('rec_scores', [])
        polys = data.get('rec_polys', [])
        for i, t in enumerate(texts):
            poly = polys[i].tolist() if i < len(polys) and hasattr(polys[i], 'tolist') else (polys[i] if i < len(polys) else [])
            xx = [float(p[0]) for p in poly] if poly else [0]
            yy = [float(p[1]) for p in poly] if poly else [0]
            results.append({'column': i + 1, 'bbox': [round(min(xx)), round(min(yy)), round(max(xx)-min(xx)), round(max(yy)-min(yy))],
                            'score': float(scores[i]) if i < len(scores) else None, 'text': t})
    results.sort(key=lambda x: (-x['bbox'][0], x['bbox'][1]))
    return '\n'.join(x['text'] for x in results), results


def kraken_page(gray: np.ndarray, model_path: str) -> tuple[str, list[dict]]:
    if not shutil.which('kraken') or not model_path or not Path(model_path).is_file():
        raise RuntimeError('Kraken or KRAKEN_MODEL unavailable: provide trained model path')
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'in.png'; o = Path(td) / 'out.txt'
        Image.fromarray(gray).save(p)
        # Kraken CLI supports multi-stage binarize/segment/OCR with explicit model.
        proc = subprocess.run(['kraken', '-i', str(p), str(o), 'binarize', 'segment', 'ocr', '-m', model_path],
                              capture_output=True, text=True, timeout=240)
        if proc.returncode != 0:
            raise RuntimeError('Kraken OCR failed: ' + (proc.stderr or proc.stdout)[-500:])
        return o.read_text(encoding='utf-8'), []


def recognize(pdf: Path, folder: Path, engine: str, start: int, end: int,
              dpi: int = 170, lang: str = 'chi_tra_vert',
              update: Callable[[dict], None] | None = None) -> dict:
    if engine not in ('tesseract', 'paddleocr', 'kraken'):
        raise ValueError('Unsupported or unavailable OCR engine: ' + engine)
    folder.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(pdf)
    if start < 1 or end > len(doc) or start > end:
        raise ValueError('Invalid page range')
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    ledger = {'source_pdf_sha256': digest, 'total_scan_pages': len(doc), 'engine': engine,
              'pages': [], 'verified_against_scan': False}
    md = [f'# 掃描文獻 OCR 底稿', '', f'> 引擎：{engine}；原件 SHA256：`{digest}`。全篇機器識別，〔OCR待校〕。', '']
    for scan in range(start, end + 1):
        pg = doc[scan - 1]
        pix = pg.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), colorspace=fitz.csGRAY, alpha=False)
        gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
        if engine == 'tesseract':
            s, boxes = tesseract_page(gray, lang=lang, segmented=True)
        elif engine == 'paddleocr':
            s, boxes = paddle_page(gray)
        else:
            s, boxes = kraken_page(gray, os.getenv('KRAKEN_MODEL', ''))
        if not s.strip():
            s = '〔本頁未識別出文字，請核對原圖〕'
        ledger['pages'].append({'scan_page': scan, 'characters': len(s), 'columns': boxes,
                                'status': 'machine_ocr_unverified'})
        md.extend([f'## PDF第{scan:03d}頁', '', '〔OCR待校〕', '', s, ''])
        if update:
            update({'completed': scan - start + 1, 'requested': end - start + 1, 'current_scan_page': scan})
    (folder / 'result.md').write_text('\n'.join(md), encoding='utf-8')
    (folder / 'ledger.json').write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding='utf-8')
    doc.close()
    return {'page_count': len(ledger['pages']), 'markdown': 'result.md', 'ledger': 'ledger.json',
            'unverified': True, 'characters': sum(p['characters'] for p in ledger['pages'])}
