import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlsplit
from pathlib import Path
import json, re, io, datetime
from pypdf import PdfReader

SOURCES = {
 "Serie C":"https://www.seriec.com/documentazione",
 "Lega B":"https://www.legab.it/documentazione",
 "FIGC SGS":"https://www.figc.it/it/giovani/norme/comunicati",
 "CR Lombardia":"https://www.crlombardia.it/comunicati?content_category_value_id=27&delegazioni%5B%5D=12",
 "LND Vercelli":"https://piemontevda.lnd.it/comunicati-ufficiali-d-p-vercelli-2026-2027/"
}
session=requests.Session()
session.headers["User-Agent"]="ProVercelliMonitor/1.0 (public document monitoring)"
def fetch(url):
    r=session.get(url,timeout=30)
    r.raise_for_status()
    return r
def discover(url):
    r=fetch(url)
    soup=BeautifulSoup(r.text,"html.parser")
    links={}
    for a in soup.select("a[href]"):
        u=urljoin(r.url,a["href"])
        if urlsplit(u).scheme not in ("http","https"): continue
        title=" ".join(a.stripped_strings)
        if urlsplit(u).path.lower().endswith(".pdf"):
            links[u]=title or urlsplit(u).path.rsplit("/",1)[-1]
    return links
def inspect(url,title):
    try:
        r=fetch(url)
        if len(r.content)>30_000_000: return "non verificato"
        reader=PdfReader(io.BytesIO(r.content))
        body=" ".join(p.extract_text() or "" for p in reader.pages)
        if re.search(r"pro[\s.\-]*vercelli",title+" "+body,re.I): return "Pro Vercelli"
        return "nessun riferimento rilevato" if body.strip() else "PDF senza testo"
    except Exception:
        return "non verificato"
def main():
    path=Path("data/archive.json")
    data=json.loads(path.read_text()) if path.exists() else {"documents":{},"sources":{}}
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    for name,url in SOURCES.items():
        try:
            links=discover(url)
            if not links: raise ValueError("Nessun PDF diretto individuato: adattatore da verificare")
            initial=not data["sources"].get(name,{}).get("initialized")
            for u,title in links.items():
                if u not in data["documents"]:
                    data["documents"][u]={"source":name,"title":title,"first_seen":now,"relevance":inspect(u,title),"baseline":initial}
            data["sources"][name]={"initialized":True,"last_check":now,"count":len(links),"status":"ok"}
        except Exception as e:
            data["sources"].setdefault(name,{}).update(last_check=now,status=str(e))
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2))
if __name__=="__main__": main()
