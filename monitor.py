import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlsplit
from pathlib import Path
import json, re, io, datetime, os, subprocess, tempfile, time
from pypdf import PdfReader

SOURCES = {
 "Lega B":"https://www.legab.it/documentazione",
 "FIGC Federazione":"https://www.figc.it/it/federazione/comunicati-ufficiali",
 "FIGC TFN":"https://www.figc.it/it/federazione/giustizia-sportiva/provvedimenti/tribunale-federale-nazionale",
 "FIGC SGS":"https://www.figc.it/it/giovani/norme/comunicati",
 "CR Lombardia":"https://www.crlombardia.it/comunicati?content_category_value_id=27&delegazioni%5B%5D=12",
 "LND Piemonte VDA":"https://piemontevda.lnd.it/comunicati-ufficiali-piemonte-valle-daosta-2026-2027/",
 "LND Convocazioni CFT":"https://piemontevda.lnd.it/convocazioni-centri-federali-territoriali-25-26/",
 "LND Variazioni gare":"https://piemontevda.lnd.it/variazioni-gare/",
 "LND Vercelli":"https://piemontevda.lnd.it/comunicati-ufficiali-d-p-vercelli-2026-2027/",
 "AIA":"https://www.aia-figc.it/designazioni/",
 "Rappresentativa Lega Pro":"https://www.seriec.com/rappresentativa",
 "Serie C":"https://www.seriec.com/news"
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
def discover_lombardia(url):
    r=fetch(url)
    soup=BeautifulSoup(r.text,"html.parser")
    pages={}
    for a in soup.select("a[href]"):
        u=urljoin(r.url,a["href"])
        if urlsplit(u).netloc==urlsplit(r.url).netloc and re.search(r"/documenti/\d+(?:/|$)",urlsplit(u).path):
            pages[u]=" ".join(a.stripped_strings)
    # Known missed bulletin, also used to verify the document-page adapter.
    pages.setdefault("https://www.crlombardia.it/documenti/33894/comunicato-ufficiale-n-56","Comunicato ufficiale n. 56")
    links={}
    failures=[]
    for u,title in list(pages.items())[:40]:
        try:
            found=discover(u)
            found={p:t for p,t in found.items() if not re.search(r"contatti|privacy|cookie|organigramma",p,re.I)}
            if not found: failures.append(u)
            for p,t in found.items():
                links[p]=title+" · "+t if title else t
        except requests.RequestException:
            failures.append(u)
    if not links or len(pages)==1 or failures:
        raise ValueError("CR Lombardia: elenco o allegati incompleti (%d pagine, %d PDF, %d errori)"%(len(pages),len(links),len(failures)))
    return links

NEWS_META={}
def discover_news(url, rappresentativa=False):
    r=fetch(url)
    soup=BeautifulSoup(r.text,"html.parser")
    links={}
    articles={}
    for a in soup.select("a[href]"):
        u=urljoin(r.url,a["href"])
        path=urlsplit(u).path
        if path.lower().endswith(".pdf") and not rappresentativa:
            links[u]=" ".join(a.stripped_strings) or path.rsplit("/",1)[-1]
        elif urlsplit(u).netloc==urlsplit(r.url).netloc and re.search(r"/(?:news-detail|notizie|news)/[^/]+",path) and (not rappresentativa or "/news-detail/" in path):
            articles[u.split("#")[0].split("?")[0]]=" ".join(a.stripped_strings)
    if not articles:
        raise ValueError("Serie C: nessun articolo individuato")
    for u,label in list(articles.items())[:30]:
        try:
            page=fetch(u)
            doc=BeautifulSoup(page.text,"html.parser")
            h=doc.select_one("h1")
            og=doc.select_one('meta[property="og:title"]')
            title=(h.get_text(" ",strip=True) if h else (og.get("content","") if og else label)) or label or urlsplit(u).path.rsplit("/",1)[-1]
            area=doc.select_one("article") or doc.select_one("main") or doc
            paragraphs=[p.get_text(" ",strip=True) for p in area.select("p") if p.get_text(strip=True)]
            body=" ".join(paragraphs)
            relevant=bool(re.search(r"pro[\s.\-]*vercelli",title+" "+body,re.I))
            excerpt=next((p for p in paragraphs if re.search(r"pro[\s.\-]*vercelli",p,re.I)),paragraphs[0] if paragraphs else title)
            NEWS_META[u]={"relevance":"Pro Vercelli" if relevant else "nessun riferimento rilevato","preview":excerpt[:450],"preview_version":2,"kind":"news"}
            links[u]=title
            for a in doc.select("a[href]"):
                p=urljoin(page.url,a["href"])
                if urlsplit(p).path.lower().endswith(".pdf"):
                    links[p]=" ".join(a.stripped_strings) or p.rsplit("/",1)[-1]
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (401,403,429): raise
            print("Serie C article:",str(e),flush=True)
        except requests.RequestException as e:
            print("Serie C article:",str(e),flush=True)
    if not any(u in NEWS_META for u in articles):
        raise ValueError("Serie C: nessun articolo letto")
    return links

def discover_dynamic(url):
    from playwright.sync_api import sync_playwright
    links={}
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page(locale="it-IT", viewport={"width":1440,"height":900})
        def harvest():
            for u,t in page.locator("a[href]").evaluate_all("(els)=>els.map(a=>[a.href,a.innerText])"):
                if urlsplit(u).path.lower().endswith(".pdf"):
                    links[u]=t.strip() or u.split("/")[-1]
        for label in ["Comunicati","Circolari","Giudice Sportivo","Coppa Italia","Primavera","Lega Pro","Diritti Radio TV","Regolamenti"]:
            try:
                response=page.goto(url,wait_until="domcontentloaded",timeout=30000)
                if response and response.status in (403,429):
                    browser.close()
                    raise PermissionError("Serie C: accesso negato dal sito; verifica fonte alternativa autorizzata")
                print("Serie C HTTP",response.status if response else None,"TITLE",page.title(),flush=True)
                print("BODY",page.locator("body").inner_text()[:3500],flush=True)
                print("FRAMES",[fr.url for fr in page.frames],flush=True)
                harvest()
                page.get_by_text(label,exact=True).first.click(timeout=8000)
                page.wait_for_timeout(4000)
                harvest()
                print("Serie C",label,"links:",len(links),flush=True)
                if not links:
                    print("Visible text:",page.locator("body").inner_text()[:2500],flush=True)
                    print("Links:",page.locator("a[href]").evaluate_all("(els)=>els.map(a=>[a.href,a.innerText]).slice(0,100)"),flush=True)
            except PermissionError:
                raise
            except Exception as e:
                print("Serie C",label,str(e)[:400],flush=True)
        browser.close()
    return links
def discover_lnd(url):
    r=fetch(url)
    soup=BeautifulSoup(r.text,"html.parser")
    links=discover(url)
    for a in soup.select("a[href]"):
        u=urljoin(r.url,a["href"])
        title=" ".join(a.stripped_strings)
        if urlsplit(u).netloc!=urlsplit(url).netloc: continue
        if not re.search(r"\bcu[_. -]*\d+.*vercelli|comunicato.*(?:n[.° ]*\d+).*vercelli",title+" "+urlsplit(u).path,re.I): continue
        try:
            found=discover(u)
            if found: links.update(found)
        except requests.RequestException:
            continue
    return links
def discover_regional(url, variations=False):
    r=fetch(url)
    soup=BeautifulSoup(r.text,"html.parser")
    links=discover(url)
    articles=set()
    for a in soup.select("h2 a[href], h3 a[href], h4 a[href]"):
        u=urljoin(r.url,a["href"])
        if urlsplit(u).netloc!=urlsplit(url).netloc: continue
        slug=urlsplit(u).path.strip("/")
        title=" ".join(a.stripped_strings)
        if variations:
            match=re.search(r"variazion|rinvi|recuper",title+" "+slug,re.I) and re.search(r"2026|2027",slug+" "+title)
        else:
            match=re.match(r"cu[_.-]*\d+[_.-]*piemonte",slug,re.I) and re.search(r"2026|2027",slug)
        if match and not slug.endswith(".pdf"): articles.add(u)
    if not articles and not links: raise ValueError("Nessun articolo regionale individuato")
    for u in sorted(articles):
        links.update(discover(u))
    return links
def inspect(url,title):
    try:
        r=fetch(url)
        if len(r.content)>30_000_000: return "non verificato"
        reader=PdfReader(io.BytesIO(r.content))
        body=" ".join(p.extract_text() or "" for p in reader.pages)
        if re.search(r"pro[\s.\-]*vercelli",title+" "+body,re.I): return "Pro Vercelli"
        if any(len((p.extract_text() or "").strip()) < 40 for p in reader.pages):
            with tempfile.TemporaryDirectory() as tmp:
                src=Path(tmp)/"input.pdf"
                src.write_bytes(r.content)
                out=Path(tmp)/"ocr.pdf"
                try:
                    subprocess.run(["ocrmypdf","--skip-text","--output-type","pdf","--optimize","0","-l","ita","--jobs","2",str(src),str(out)],check=True,timeout=90,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    body=" ".join(p.extract_text() or "" for p in PdfReader(out).pages)
                except (subprocess.SubprocessError,OSError):
                    return "OCR da verificare"
        if re.search(r"pro[\s.\-]*vercelli",title+" "+body,re.I): return "Pro Vercelli"
        return "nessun riferimento rilevato" if body.strip() else "PDF senza testo"
    except Exception:
        return "non verificato"
def structured_preview(body):
    sections={}
    current=None
    role=None
    sanction=None
    club=r"\(\s*PRO\s+VERCELLI(?:\s+1892)?\s*\)"
    for raw in body.splitlines():
        line=raw.strip()
        m=re.match(r"Campionato\s+Nazionale\s+(Under\s+\d+|Primavera\s+\d+)(.*)",line,re.I)
        if m:
            current=m.group(1).title()+" "+m.group(2).strip()
            current=current.strip()
            role=sanction=None
            continue
        if not current: continue
        if re.match(r"A CARICO DE",line,re.I):
            role="tecnici" if "TECNIC" in line.upper() else "dirigenti" if "DIRIGENT" in line.upper() else "calciatori" if "CALCIATOR" in line.upper() else None
            sanction=None
        if re.match(r"AMMONIZIONE",line,re.I): sanction="diffida" if "DIFFIDA" in line.upper() else "ammoniti"
        if re.match(r"Squalifica",line,re.I): sanction=None
        fixture=re.match(r"(.+?)\s+[-–]\s+(.+?)\s+(\d{1,2})\s*-\s*(\d{1,2})(?:\s|$)",line)
        if fixture and any(re.fullmatch(r"PRO\s+VERCELLI(?:\s+1892)?",fixture.group(i).strip(),re.I) for i in (1,2)):
            d=sections.setdefault(current,{"results":[],"counts":{},"bans":[]})
            d["results"].append(f"{fixture.group(1).title()} – {fixture.group(2).title()} {fixture.group(3)}-{fixture.group(4)}")
        n=len(re.findall(club,line,re.I))
        if not n or not role: continue
        d=sections.setdefault(current,{"results":[],"counts":{},"bans":[]})
        ban=re.match(r"Squalifica per (\d+) giornat",line,re.I)
        if ban: d["bans"].append(f"1 { {'calciatori':'calciatore','tecnici':'tecnico','dirigenti':'dirigente'}[role]} squalificato ({ban.group(1)} gg)")
        elif sanction:
            k=(role,sanction)
            d["counts"][k]=d["counts"].get(k,0)+n
    parts=[]
    for category,d in sections.items():
        items=d["results"]+[f"{n} {role} {'ammoniti con diffida' if typ=='diffida' else 'ammoniti'}" for (role,typ),n in d["counts"].items()]+d["bans"]
        if items: parts.append(category+": "+", ".join(items))
    return " | ".join(parts)

def preview(url,title):
    # Public dashboard: do not copy player names or individual disciplinary details.
    label=title.lower()
    if re.search(r"giudice|disciplin|sanzion",label):
        kind="Giudice sportivo: provvedimenti e risultati"
    elif re.search(r"variazion|rinvi|recuper",label):
        kind="Variazioni o recuperi delle gare"
    elif re.search(r"programma|calendar",label):
        kind="Programmazione delle gare"
    elif re.search(r"convocazion",label):
        kind="Convocazioni"
    elif re.search(r"cartellin",label):
        kind="Comunicazione relativa ai cartellini"
    else:
        kind="Comunicazione ufficiale"
    try:
        r=fetch(url)
        if len(r.content)>30_000_000: return kind+" · riferimento alla Pro Vercelli"
        body="\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(r.content)).pages)
        structured=structured_preview(body)
        if structured: return structured
        teams=["Cittadella","Venezia","Padova","Vicenza","Brescia","Como","Novara","Alessandria","Renate","Lecco","Monza","Inter","Milan","Torino","Juventus","Sampdoria","Genoa","Entella","Sudtirol","Modena","Mantova","Pergolettese","Pro Patria","AlbinoLeffe","Trento","Feralpisalo","Union Brescia","Arezzo","Livorno","Pontedera","Bra","Casale","Biellese"]
        pv=r"(?:F[.]?C[.]?\s+)?Pro\s*Vercelli(?:\s+1892)?"
        for line in body.splitlines():
            if not re.search(pv,line,re.I): continue
            for team in teams:
                other=r"\b"+re.escape(team)+r"\b"
                m=re.search(pv+r"\s*[-–:]?\s*"+other,line,re.I)
                n=re.search(other+r"\s*[-–:]?\s*"+pv,line,re.I)
                if m or n:
                    fixture="Pro Vercelli – "+team if m else team+" – Pro Vercelli"
                    score=re.search(r"\b([0-9]{1,2})\s*[-:]\s*([0-9]{1,2})\s*$",line)
                    if score and "giudice" in label: fixture+=" "+score.group(1)+"-"+score.group(2)
                    return kind+" · "+fixture
    except Exception:
        pass
    return kind+" · riferimento alla Pro Vercelli"

def discover_aia():
    import hashlib
    root="https://www.aia-figc.it/designazioni/"
    links={}
    queue=[(root+x+"/default.asp","") for x in ("canc","cand","piemonte","lombardia","liguria","emilia","veneto","toscana")]
    queue=[(root+"canc/des.asp?gare=92-0-CZ2-A","Primavera 2"),(root+"cand/des.asp?gare=91-0-CZ2-A","Primavera 2")]+queue
    seen=set()
    while queue and len(seen)<80:
        url,category=queue.pop(0)
        if url in seen: continue
        seen.add(url)
        try:
            r=fetch(url)
            soup=BeautifulSoup(r.text,"html.parser")
            for a in soup.select("a[href]"):
                label=" ".join(a.stripped_strings).upper()
                u=urljoin(r.url,a["href"])
                if urlsplit(u).netloc!=urlsplit(root).netloc or "/designazioni/" not in urlsplit(u).path: continue
                cat=next((c for pattern,c in [(r"PRIMAVERA\s*2","Primavera 2"),(r"U17.*LEGA\s*PRO","Under 17"),(r"U16.*LEGA\s*PRO","Under 16"),(r"U15.*LEGA\s*PRO","Under 15"),(r"^SERIE C(?:\s|$)","Serie C")] if re.search(pattern,label)),None)
                if cat or (category and ("gir.asp" in u or "gare=" in u)):
                    if u not in seen: queue.append((u,cat or category))
            if not category: continue
            for tr in soup.select("tr"):
                cells=tr.find_all("td",recursive=False)
                if len(cells)<2: continue
                line=" | ".join(c.get_text(" ",strip=True) for c in cells)
                values=[c.get_text(" ",strip=True) for c in cells]
                if len(values)<4 or not any(re.search(r"\bPRO\s+VERCELLI\b",v,re.I) for v in values[:2]): continue
                if len(line)>1200: continue
                heading=" ".join(h.get_text(" ",strip=True) for h in soup.select("h1,h2,h3,h4,caption"))
                from zoneinfo import ZoneInfo
                dates=re.findall(r"\b\d{1,2}/\d{1,2}/\d{4}\b",heading)
                if not dates: continue
                try:
                    match_dates=[datetime.datetime.strptime(d,"%d/%m/%Y").date() for d in dates]
                except ValueError: continue
                if max(match_dates)<datetime.datetime.now(ZoneInfo("Europe/Rome")).date(): continue
                home=bool(re.search(r"\bPRO\s+VERCELLI\b",values[0],re.I))
                officials=[]
                for j in range(2,len(cells)):
                    parts=list(cells[j].stripped_strings)
                    name=parts[0] if parts else ""
                    if not name or name in ("-","–"): continue
                    cell=cells[j]
                    evidence=" ".join([name,cell.get("title",""),cell.get("aria-label","")]+[str(x.get("title",""))+" "+str(x.get("alt","")) for x in cell.select("[title],[alt]")])
                    f=bool(re.search(r"\b(?:arbitra|direttrice di gara|assistente donna|sesso\s*[:=]?\s*F|genere\s*[:=]?\s*femminile)\b",evidence,re.I))
                    m=bool(re.search(r"\b(?:sesso\s*[:=]?\s*M|genere\s*[:=]?\s*maschile)\b",evidence,re.I))
                    gender="F" if f and not m else "M" if m and not f else "?"
                    officials.append((name," ".join(parts[1:]),gender))
                if not officials: continue
                female=sum(g=="F" for _,_,g in officials)
                male=sum(g=="M" for _,_,g in officials)
                unknown=sum(g=="?" for _,_,g in officials)
                note=("⚠️ Presenza di arbitri donne: "+str(female)+" · " if female else "")+f"M: {male} | F: {female} | non verificati: {unknown}"
                if home and female: note+=" · predisporre spogliatoio"
                detail="; ".join(f"{n} ({sec}) [{g}]" for n,sec,g in officials)
                line=values[0]+" – "+values[1]+" · "+detail
                identity=category+"|"+min(match_dates).isoformat()+"|"+re.sub(r"[^a-z0-9]+","",line.lower())
                key="https://www.aia-figc.it/designazioni/#pv-"+hashlib.sha256(identity.encode()).hexdigest()[:24]
                NEWS_META[key]={"relevance":"Pro Vercelli","preview":note+" · "+category+" · "+min(match_dates).strftime("%d/%m/%Y")+" · "+line,"preview_version":2,"kind":"designation","match_end":max(match_dates).isoformat(),"original_url":url}
                links[key]="Designazione AIA – "+category
        except requests.RequestException as e:
            print("AIA:",url,str(e),flush=True)
    if not links: raise ValueError("AIA: nessuna designazione Pro Vercelli verificata; controllare struttura e disponibilità")
    return links

def main():
    path=Path("data/archive.json")
    data=json.loads(path.read_text()) if path.exists() else {"documents":{},"sources":{}}
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    for name,url in SOURCES.items():
        try:
            links=discover_aia() if name=="AIA" else discover_lombardia(url) if name=="CR Lombardia" else discover_news(url, name=="Rappresentativa Lega Pro") if name in ("Serie C","Rappresentativa Lega Pro") else discover_lnd(url) if name=="LND Vercelli" else discover_regional(url, name=="LND Variazioni gare") if name in ("LND Piemonte VDA","LND Variazioni gare") else discover(url)
            if not links: raise ValueError("Nessun PDF diretto individuato: adattatore da verificare")
            initial=not data["sources"].get(name,{}).get("initialized") and name!="AIA"
            for u,title in links.items():
                if u not in data["documents"]:
                    data["documents"][u]={"source":name,"title":title,"first_seen":now,"baseline":initial,**(NEWS_META[u] if u in NEWS_META else {"relevance":inspect(u,title)})}
            data["sources"][name]={"initialized":True,"last_check":now,"count":len(links),"status":"ok"}
        except Exception as e:
            data["sources"].setdefault(name,{}).update(last_check=now,status=str(e))
    # Recupero graduale dei documenti storici non leggibili, senza notifiche retroattive.
    pending=[(u,d) for u,d in data["documents"].items() if d["relevance"] in ("PDF senza testo","OCR da verificare","non verificato") and d.get("ocr_attempts",0)<3]
    for u,d in pending[:3]:
        d["relevance"]=inspect(u,d["title"])
        d["ocr_attempts"]=d.get("ocr_attempts",0)+1
    # Gradual backfill, newest documents first; no additional notifications for historical entries.
    candidates=sorted(((u,d) for u,d in data["documents"].items() if d.get("relevance")=="Pro Vercelli" and d.get("preview_version",0)<2),key=lambda x:(not x[1].get("baseline"),x[1]["first_seen"]),reverse=True)
    for u,d in candidates[:4]:
        d["preview"]=preview(u,d["title"])
        d["preview_version"]=2
    topic=os.environ.get("NTFY_TOPIC","").strip()
    if topic and re.fullmatch(r"[A-Za-z0-9_-]{24,64}",topic):
        for u,d in data["documents"].items():
            if d.get("baseline") or d.get("notified") or (d.get("relevance") != "Pro Vercelli" and d.get("source")!="Rappresentativa Lega Pro" and not (d.get("source")=="FIGC Federazione" and re.search(r"\bN[.\s]*O[.\s]*I[.\s]*F\b",d["title"]+" "+u,re.I))): continue
            if d.get("kind")=="designation":
                from zoneinfo import ZoneInfo
                if not d.get("match_end") or d["match_end"]<datetime.datetime.now(ZoneInfo("Europe/Rome")).date().isoformat(): continue
            try:
                priority=d["relevance"]=="Pro Vercelli"
                payload={"topic":topic,"title":("⚠️ PRO VERCELLI - arbitri donne" if d.get("kind")=="designation" and d.get("preview","").startswith("⚠️") else "PRO VERCELLI - designazione AIA" if d.get("kind")=="designation" else "PRO VERCELLI - nuovo comunicato") if priority and d.get("source")!="Rappresentativa Lega Pro" else "LEGA PRO - Rappresentativa" if d.get("source")=="Rappresentativa Lega Pro" else "Nuovo comunicato","priority":4 if priority else 3,"message":d["source"]+" - "+d["title"]+"\n"+d.get("preview",d["relevance"])+"\n"+d.get("original_url",u),"click":d.get("original_url",u)}
                d["notification_attempts"]=d.get("notification_attempts",0)+1
                r=requests.post("https://ntfy.sh",json=payload,timeout=15)
                r.raise_for_status()
                receipt=r.json()
                if not receipt.get("id") or receipt.get("event")!="message":
                    raise ValueError("Missing publication receipt")
                d["notification_id"]=receipt["id"]
                d["notification_time"]=receipt.get("time")
                d["notified"]=True
                d["notification_status"]="accepted"
                try:
                    check=requests.get("https://ntfy.sh/"+topic+"/json",params={"poll":1,"since":"10m"},timeout=15)
                    check.raise_for_status()
                    if any(json.loads(line).get("id")==receipt["id"] for line in check.text.splitlines() if line.strip()):
                        d["notification_status"]="cache_confirmed"
                except (requests.RequestException,ValueError):
                    pass
                print("Notification accepted:",receipt["id"],d["notification_status"],flush=True)
            except (requests.RequestException,ValueError):
                d["notification_status"]="retry_pending"
                print("Notifica non confermata; nuovo tentativo al prossimo controllo",flush=True)
                break
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2))
if __name__=="__main__": main()
