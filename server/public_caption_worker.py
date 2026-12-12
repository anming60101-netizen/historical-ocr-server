import json,re,sys,time,html
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.parse import urljoin
hosts=["https://yt.chocolatemoo53.com","https://inv.nadeko.net","https://invidious.nerdvpn.de","https://invidious.tiekoetter.com","https://invidious.f5.si"]
vid=json.loads(Path(sys.argv[1]).read_text())["video_id"]
assert re.fullmatch(r"[A-Za-z0-9_-]{11}",vid)
out=Path("caption-result");out.mkdir(exist_ok=True)
errs=[]
def fetch(url):
 with urlopen(Request(url,headers={"User-Agent":"Mozilla/5.0","Accept":"*/*"}),timeout=20) as r:
  return r.read(12000000).decode("utf8","replace")
stamp=re.compile(r"((?:\d\d:)?\d\d:\d\d[.,]\d{3})\s*-->\s*((?:\d\d:)?\d\d:\d\d[.,]\d{3})")
tags=re.compile(r"<[^>]*>")
def seconds(t):
 p=t.replace(",",".").split(":")
 return round(float(p[-1])+60*int(p[-2])+(3600*int(p[-3]) if len(p)>2 else 0),3)
for round_no in range(3):
 for host in hosts:
  try:
   info=json.loads(fetch(host+"/api/v1/videos/"+vid))
   tracks=[x for x in info.get("captions",[]) if str(x.get("languageCode","")).lower().startswith("zh") or "中文" in str(x.get("label",""))]
   print("TRACKS",host,[(x.get("languageCode"),x.get("label")) for x in tracks],flush=True)
   for track in tracks:
    raw=fetch(urljoin(host+"/",track["url"]))
    lines=raw.replace("\r\n","\n").replace("\r","\n").split("\n")
    cues=[];i=0
    while i<len(lines):
     m=stamp.search(lines[i])
     if m:
      begin,end=seconds(m.group(1)),seconds(m.group(2));i+=1;parts=[]
      while i<len(lines) and lines[i].strip():
       s=html.unescape(tags.sub("",lines[i])).strip()
       if s:parts.append(s)
       i+=1
      if parts:cues.append({"start":begin,"end":end,"text":" ".join(parts)})
     i+=1
    if len(cues)<30:continue
    merged=[]
    for item in cues:
     if merged and item["start"]<=merged[-1]["end"]+.25:
      prev=merged[-1]["text"]
      if item["text"]==prev:continue
      if item["text"].startswith(prev):
       merged[-1]["text"]+=item["text"][len(prev):];merged[-1]["end"]=item["end"];continue
     merged.append(item)
    duration=int(info.get("lengthSeconds") or 0)
    audit={"video_id":vid,"duration":duration,"last_segment_end":merged[-1]["end"],"segments":len(merged),"language":track.get("languageCode"),"source":"original caption track","source_host":host,"coverage":round(merged[-1]["end"]/duration,4) if duration else None}
    (out/"original.vtt").write_text(raw,encoding="utf8")
    (out/"segments.json").write_text(json.dumps({"metadata":audit,"segments":merged},ensure_ascii=False,indent=2),encoding="utf8")
    (out/"audit.json").write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding="utf8")
    (out/"transcript.md").write_text("# "+str(info.get("title") or vid)+"\n\n"+"\n".join(x["text"] for x in merged),encoding="utf8")
    (out/"transcript.txt").write_text("\n".join(x["text"] for x in merged),encoding="utf8")
    print("CAPTION_SUCCESS",audit,flush=True)
    sys.exit(0)
  except Exception as e:errs.append(host+" "+type(e).__name__+" "+str(e)[:90])
 if round_no<2:time.sleep((round_no+1)*10)
(out/"audit.json").write_text(json.dumps({"video_id":vid,"status":"unavailable","errors":errs},ensure_ascii=False),encoding="utf8")
print("CAPTION_FAILED",errs[-10:],flush=True)
sys.exit(2)  # Empty caption result is an explicit failure, never a green check.
