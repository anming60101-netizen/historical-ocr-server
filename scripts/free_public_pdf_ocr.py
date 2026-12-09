#!/usr/bin/env python3
"""Free GitHub Actions OCR of an explicitly public PDF URL. No private uploads."""
from __future__ import annotations
import argparse
import ipaddress
import json
import os
import socket
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse
import requests
import fitz
from app.engine import recognize

MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_PAGES_PER_RUN = 20
ALLOWED_DOMAINS = {"upload.wikimedia.org", "archive.org", "www.archive.org"}

def permitted_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443):
        return False
    if host not in ALLOWED_DOMAINS and not host.endswith(".us.archive.org"):
        return False
    if not parsed.path.lower().endswith(".pdf"):
        return False
    return True

def download_public_pdf(url: str, destination: Path) -> None:
    session = requests.Session()
    session.trust_env = False
    current = url
    for _ in range(6):
        if not permitted_url(current):
            raise ValueError("PDF URL is not in the approved public archive host list")
        response = session.get(current, stream=True, timeout=(12, 55), allow_redirects=False, headers={"User-Agent": "HistoricalOCR-PublicArchives/0.3"})
        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("Location", "")
            response.close()
            from urllib.parse import urljoin
            current = urljoin(current, location)
            continue
        response.raise_for_status()
        size = 0
        with destination.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1048576):
                if not chunk:
                    continue
                size += len(chunk)
                if size > MAX_PDF_BYTES:
                    raise ValueError("Public PDF exceeds the 25 MB per-job cap")
                handle.write(chunk)
        response.close()
        with fitz.open(destination) as pdf:
            if pdf.page_count < 1:
                raise ValueError("Empty PDF")
        return
    raise ValueError("Too many redirects")

def make_synthetic_vertical_fixture(destination: Path) -> None:
    """Create a public, fully synthetic one-page traditional Chinese vertical scan."""
    from io import BytesIO
    from PIL import Image, ImageDraw, ImageFont
    candidates = list(Path("/usr/share/fonts").rglob("NotoSansCJK-Regular.ttc"))
    if not candidates:
        raise RuntimeError("Synthetic Chinese sample needs fonts-noto-cjk installed")
    font = ImageFont.truetype(str(candidates[0]), 52)
    canvas = Image.new("L", (760, 960), 255)
    painter = ImageDraw.Draw(canvas)
    for x, line in ((600, "新性道德討論集"), (450, "民國時期史料"), (300, "繁體直排辨識測試")):
        for i, character in enumerate(line):
            painter.text((x, 90 + i * 68), character, font=font, fill=0)
    png = BytesIO()
    canvas.save(png, format="PNG")
    doc = fitz.open()
    page = doc.new_page(width=760, height=960)
    page.insert_image(page.rect, stream=png.getvalue())
    doc.save(destination)
    doc.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", help="Public request JSON file in repository")
    parser.add_argument("--url", help="Explicit public HTTPS PDF URL")\n    parser.add_argument("--demo-fixture", action="store_true", help="Generate synthetic public-domain Chinese scan")
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--end", type=int)
    parser.add_argument("--output", default="public-ocr-result")
    args = parser.parse_args()
    if args.request:
        p = Path(args.request)
        if not p.is_file() or not str(p).startswith("requests/") or p.suffix != ".json":
            parser.error("Request must be requests/<name>.json")
        req = json.loads(p.read_text(encoding="utf-8"))
        url = req.get("public_pdf_url")\n        demo_fixture = bool(req.get("demo_fixture", False))
        start = int(req.get("start", 1))
        end = int(req.get("end", start))
    else:
        url, start, end = args.url, args.start, args.end\n        demo_fixture = bool(args.demo_fixture)
    if not url:
        parser.error("Missing public PDF URL")
    if start < 1:
        parser.error("Page number must be positive")
    if end is None:
        end = min(start + MAX_PAGES_PER_RUN - 1, start)
    if end < start or end - start + 1 > MAX_PAGES_PER_RUN:
        parser.error("Maximum 20 pages per job")
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "public-source.pdf"
        if demo_fixture:\n            make_synthetic_vertical_fixture(source)\n        else:\n            download_public_pdf(url, source)
        with fitz.open(source) as pdf:
            if end > pdf.page_count:
                parser.error(f"Document contains {pdf.page_count} pages, requested through {end}")
        result = recognize(source, out, "tesseract", start, end, dpi=170)
    # Never upload source PDF; only the machine-generated, explicitly unverified text.
    metadata = {"source_is_public": True, "source_url": ("synthetic-demo-fixture" if demo_fixture else url),
                "range": [start, end], "verified_against_scan": False,
                "result": result}
    (out / "public_request_provenance.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(out), "range": [start,end], "result":result}, ensure_ascii=False))

if __name__ == "__main__":
    main()
