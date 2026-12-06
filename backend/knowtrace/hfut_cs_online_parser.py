"""Safe static parser for HFUT-CS-Online chapter TypeScript modules."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from html.parser import HTMLParser
import re, time
from pathlib import PurePosixPath
from urllib.request import Request, urlopen
from urllib.error import URLError
from .hfut_cs_online_catalog import COURSES, LICENSE, REPOSITORY, REPO_URL, SITE_URL

RAW_BASE=f"https://raw.githubusercontent.com/{REPOSITORY}/main/"
_CACHE={}
class SourceUnavailable(RuntimeError): pass

def _fetch(path):
    cached=_CACHE.get(path)
    if cached and time.monotonic()-cached[0]<600: return cached[1]
    try:
        req=Request(RAW_BASE+path,headers={"User-Agent":"KnowTrace-HFUT-CS-Online-Importer/1.0"})
        with urlopen(req,timeout=15) as res: raw=res.read(2*1024*1024+1)
    except (URLError,TimeoutError,OSError) as exc:
        raise SourceUnavailable(f"无法读取上游课程文件：{path}") from exc
    if len(raw)>2*1024*1024: raise SourceUnavailable(f"上游文件过大：{path}")
    try: text=raw.decode("utf-8")
    except UnicodeDecodeError as exc: raise SourceUnavailable(f"上游文件不是 UTF-8：{path}") from exc
    _CACHE[path]=(time.monotonic(),text)
    return text

def _skip_expr(s,i):
    depth=1
    while i<len(s):
        if s[i] in ("'",'"',chr(96)): _,i=_js_string(s,i); continue
        if s.startswith("//",i):
            e=s.find("\n",i+2); i=len(s) if e<0 else e+1; continue
        if s.startswith("/*",i):
            e=s.find("*/",i+2); i=len(s) if e<0 else e+2; continue
        if s[i]=="{": depth+=1
        elif s[i]=="}":
            depth-=1
            if depth==0: return i+1
        i+=1
    return i

def _js_string(s,start):
    q=s[start]; i=start+1; out=[]
    while i<len(s):
        c=s[i]
        if q==chr(96) and s.startswith(chr(36)+"{",i): i=_skip_expr(s,i+2); continue
        if c==q: return "".join(out),i+1
        if c=="\\" and i+1<len(s):
            n=s[i+1]; mp={"n":"\n","r":"\r","t":"\t","b":"\b","f":"\f","v":"\v"}
            if n in mp: out.append(mp[n]); i+=2; continue
            if n in ("\n","\r"):
                i+=2
                if n=="\r" and i<len(s) and s[i]=="\n": i+=1
                continue
            if n=="u" and i+5<len(s):
                try: out.append(chr(int(s[i+2:i+6],16))); i+=6; continue
                except ValueError: pass
            out.append(n); i+=2; continue
        out.append(c); i+=1
    raise ValueError("上游字符串未闭合")

def _matching(s,start,left,right):
    depth=0; i=start
    while i<len(s):
        if s[i] in ("'",'"',chr(96)): _,i=_js_string(s,i); continue
        if s.startswith("//",i):
            e=s.find("\n",i+2); i=len(s) if e<0 else e+1; continue
        if s.startswith("/*",i):
            e=s.find("*/",i+2); i=len(s) if e<0 else e+2; continue
        if s[i]==left: depth+=1
        elif s[i]==right:
            depth-=1
            if depth==0: return i
        i+=1
    raise ValueError("上游模块括号不匹配")

def _array(s,name):
    m=re.search(r"\b"+re.escape(name)+r"\s*:\s*\[",s)
    if not m: return []
    start=m.end()-1; end=_matching(s,start,"[","]"); body=s[start+1:end]
    out=[]; i=0
    while i<len(body):
        if body[i] in ("'",'"',chr(96)): _,i=_js_string(body,i)
        elif body.startswith("//",i):
            e=body.find("\n",i+2); i=len(body) if e<0 else e+1
        elif body.startswith("/*",i):
            e=body.find("*/",i+2); i=len(body) if e<0 else e+2
        elif body[i]=="{":
            e=_matching(body,i,"{","}"); out.append(body[i:e+1]); i=e+1
        else: i+=1
    return out

def _str(s,key):
    m=re.search(r"\b"+re.escape(key)+r"\s*:\s*",s)
    if not m: return ""
    i=m.end()
    return _js_string(s,i)[0] if s[i:i+1] in ("'",'"',chr(96)) else ""

def _num(s,key):
    m=re.search(r"\b"+re.escape(key)+r"\s*:\s*(\d+)",s)
    return int(m.group(1)) if m else None

def _html_values(s):
    out=[]
    for m in re.finditer(r"\bhtml\s*:\s*",s):
        i=m.end()
        if s[i:i+1] in ("'",'"',chr(96)): out.append(_js_string(s,i)[0])
    return out

class _Text(HTMLParser):
    def __init__(self): super().__init__(convert_charrefs=True); self.parts=[]; self.hidden=0
    def handle_starttag(self,t,a):
        if t in ("script","style"): self.hidden+=1
        elif not self.hidden and t in ("p","br","div","li","tr","td","th","h1","h2","h3","h4","h5","h6","pre","section"): self.parts.append("\n")
    def handle_endtag(self,t):
        if t in ("script","style") and self.hidden: self.hidden-=1
        elif not self.hidden and t in ("p","div","li","tr","h1","h2","h3","h4","h5","h6","pre","section"): self.parts.append("\n")
    def handle_data(self,d):
        if not self.hidden: self.parts.append(d)

def _plain(markup):
    p=_Text()
    try: p.feed(markup); p.close()
    except Exception: pass
    return re.sub(r"[ \t]+"," ",re.sub(r"\n\s*\n+","\n","".join(p.parts))).strip()

def _fragment(markup,anchor):
    m=re.search(r"<h[1-6]\b[^>]*\bid\s*=\s*['\"]"+re.escape(anchor)+r"['\"][^>]*>",markup,re.I)
    if not m: return ""
    n=re.search(r"<h[1-6]\b",markup[m.end():],re.I)
    return markup[m.start():m.end()+n.start() if n else len(markup)]

def parse_module(path,raw,no_override=None):
    toc=_array(raw,"toc"); raw_sections=_array(raw,"sections"); sections=[]
    for obj in raw_sections:
        sid=_str(obj,"id")
        if sid:
            markup="\n".join(_html_values(obj))
            sections.append({"id":sid,"heading":_str(obj,"heading") or sid,
                             "markup":markup,"text":_plain(markup)})
    if not toc or not sections: raise ValueError(f"课程模块缺少目录或正文：{path}")
    by_id={x["id"]:x for x in sections}; points=[]; parent=None
    for obj in toc:
        pid=_str(obj,"id"); title=_str(obj,"text").strip(); level=_num(obj,"level")
        if not pid or not title or level not in (2,3): continue
        section=by_id.get(pid) if level==2 else None
        if level==2: parent=section or parent
        if section is None:
            section=next((x for x in sections if re.search(
                r"\bid\s*=\s*['\"]"+re.escape(pid)+r"['\"]",x["markup"],re.I)),None)
        section=section or parent
        if not section: continue
        fragment=section["markup"] if level==2 else _fragment(section["markup"],pid)
        summary=(_plain(fragment) or section["text"] or section["heading"] or title)[:1800]
        points.append({"id":f"{path}#{pid}","title":title[:160],"level":level,
                       "summary":summary,"section_id":section["id"],"section_title":section["heading"]})
    if not points: raise ValueError(f"未提取到知识点：{path}")
    digest=sha256(raw.encode()).hexdigest(); url=f"{REPO_URL}/blob/main/{path}"
    for p in points:
        p["content_hash"]=sha256((digest+"\n"+p["title"]+"\n"+p["summary"]).encode()).hexdigest()
        p["source_url"]=url
    return {"module_key":PurePosixPath(path).stem,"path":path,"module_hash":digest,
            "source_url":url,"no":no_override or _str(raw,"no") or PurePosixPath(path).stem,
            "title":(_str(raw,"title") or PurePosixPath(path).stem)[:120],
            "sections":sections,"points":points}

def load_source_course(source_id):
    spec=COURSES.get(source_id)
    if not spec: raise KeyError(source_id)
    with ThreadPoolExecutor(max_workers=6) as pool:
        raw=list(pool.map(lambda x:_fetch(x[0]),spec[3]))
    chapters=[parse_module(path,body,no) for (path,no),body in zip(spec[3],raw)]
    revision=sha256("\n".join(x["path"]+":"+x["module_hash"] for x in chapters).encode()).hexdigest()
    return {"id":source_id,"name":spec[0],"semester":spec[1],"route":spec[2],
            "revision":revision,"license":LICENSE,"repository":REPOSITORY,
            "source_url":SITE_URL+spec[2],"chapters":chapters,
            "total_points":sum(len(x["points"]) for x in chapters)}
