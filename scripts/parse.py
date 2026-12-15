#!/usr/bin/env python3
"""Produce auditable page records, a reading copy, and review targets."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from collections import Counter
from extract import fitz, native, poppler, page_data
from layout import mark_margins, gutters, ordered, typical, classify, paragraphs, mid

def save(path,data):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False)+"\n",encoding="utf8")
    tmp.replace(path)

def structure(p,opts,body):
    lines=p["lines"]
    edges=[r for r in lines if r["kind"] in ("header","footer","page_number")]
    p["margins"]=[r["id"] for r in edges]
    cuts=opts.cuts if opts.cuts is not None else gutters(lines,p["width"])
    p["gutters"]=cuts
    seq=[r for r in lines if r["kind"]=="line"]
    baselines={}
    page_size=typical(seq) if any(r.get("method")=="ocr" for r in seq) else body
    for item in seq:
        classify(item,page_size,p["page"]==1)
        q=round(mid(item)[1]/max(1,.42*body))
        item["row_y"]=baselines.setdefault(q,mid(item)[1])
        if item.get("bold") and re.fullmatch(r"\d+(?:\.\d+)*",item["text"].strip()) and item["size"]>=body*.98:
            item.update(kind="heading",section_number=True,level=1+item["text"].count("."))
    for t in p["tables"]:
        txt="\n".join("\t".join(c or "" for c in row) for row in t["matrix"])
        seq.append(dict(id=t["id"],table_id=t["id"],kind="table",text=txt,bbox=t["bbox"],size=body))
    p["blocks"]=paragraphs(ordered(seq,cuts),page_size)
    p["formula_evidence"]=[]
    for i,b in enumerate(p["blocks"],1):
        b["id"]=f"p{p['page']}-b{i}"
        if b["kind"]=="caption":
            targets=p["tables"] if re.match(r"^(table|表)",b["text"],re.I) else p["images"]
            distances=[]
            for t in targets:
                a,c,d,e=b["bbox"]
                x,y,u,v=t["bbox"]
                if min(d,u)<=max(a,x) or (v-y)>.9*p["height"]:
                    continue
                distances.append((max(c-v,y-e,0),t["id"]))
            if distances and min(distances)[0]<65:
                b["nearby_candidate"]=min(distances)[1]
    for block in p["blocks"]:
        if block["kind"]!="equation_candidate":
            continue
        neighbors=[r for r in seq if r.get("column")==block["column"] and
                   r.get("band")==block["band"] and
                   abs(mid(r)[1]-mid(block)[1])<=.4*page_size and r.get("spans")]
        spans=[dict(span,line_id=r["id"]) for r in sorted(neighbors,key=lambda row:row["bbox"][0])
               for span in r["spans"]]
        if not spans:
            continue
        number=next((r["text"].strip() for r in neighbors
                     if re.fullmatch(r"[（(]\s*\d+[a-z]?\s*[）)]",r["text"].strip())),None)
        if number and not any(re.search(r"[=∑∫∏≈≤≥√]",r["text"]) for r in neighbors):
            number=None
        p["formula_evidence"].append(dict(block_id=block["id"],number_candidate=number,
                                        spans=spans,status="needs_visual_review"))
    used=[q for b in p["blocks"] for q in b["lines"] if "table_id" not in b]
    used+=p["margins"]+[q for t in p["tables"] for q in t["line_ids"]]
    counts=Counter(used)
    p["unassigned_or_repeated"]=[r["id"] for r in lines if counts[r["id"]]!=1]
    if p["unassigned_or_repeated"]:
        p["issues"].append("Line assignment mismatch")
    return p

def render(doc,p,out,limit):
    if doc is None or limit<1:
        return 0
    page=doc[p["page"]-1]
    page.set_rotation(0)
    count=0
    targets=[r for r in p["blocks"] if r["kind"] in ("table","equation_candidate","caption")]
    for b in sorted(targets,key=lambda r:r["kind"]!="table"):
        if count>=limit:
            break
        clip=fitz.Rect(b["bbox"])+(-5,-6,5,6)
        if b["kind"]=="equation_candidate":
            x=mid(b)[0]
            cs=[0]+p["gutters"]+[p["width"]]
            clip.x0=min(clip.x0,max(k for k in cs if k<=max(0,x)))
            clip.x1=max(clip.x1,min(k for k in cs if k>=min(x,p["width"])))
            clip.y0-=10
            clip.y1+=10
        clip=clip & page.rect
        if clip.is_empty:
            continue
        name=b["id"]+".png"
        zoom=min(3,2200/max(clip.width,clip.height))
        page.get_pixmap(matrix=fitz.Matrix(zoom,zoom),clip=clip,alpha=False).save(str(out/name))
        b["crop"]=name
        count+=1
    return count

def run(opts):
    path,out=opts.pdf,opts.out
    if opts.first<1 or (opts.last and opts.last<opts.first):
        raise ValueError("Bad page range")
    if opts.cuts is not None:
        opts.cuts=sorted(float(x) for x in opts.cuts.split(",") if x)
    out.mkdir(parents=True,exist_ok=True)
    doc=None
    start=time.monotonic()
    pages=[]
    failures=[]
    def read(n,w,h,lines,page=None):
        if opts.cuts and (opts.cuts[0]<=0 or opts.cuts[-1]>=w):
            raise ValueError("Column cut outside page")
        can_ocr=sum(p["ocr_attempted"] for p in pages)<opts.ocr_limit and time.monotonic()-start<opts.seconds
        p=page_data(path,n,w,h,lines,page,opts,out,can_ocr)
        pages.append(p)
        save(out/"checkpoint.json",dict(page=n,processed=len(pages),issues=p["issues"]))
        save(out/f"p{n}.json",p)
    if fitz and opts.engine!="poppler":
        doc=fitz.open(str(path))
        if doc.needs_pass:
            raise ValueError("Encrypted PDF requires an authorized unlocked copy")
        for n in range(opts.first,min(opts.last or len(doc),len(doc))+1):
            if time.monotonic()-start>=opts.seconds:
                failures.append(dict(from_page=n,reason="time budget reached"))
                break
            try:
                page=doc[n-1]
                opts.rotation=page.rotation
                page.set_rotation(0)
                read(n,page.rect.width,page.rect.height,native(page),page)
            except Exception as exc:
                failures.append(dict(page=n,reason=str(exc)[:180]))
    else:
        opts.rotation=None
        for n,w,h,lines in poppler(path,opts.first,opts.last):
            if time.monotonic()-start>=opts.seconds:
                failures.append(dict(from_page=n,reason="time budget reached"))
                break
            read(n,w,h,lines)
    if not pages:
        raise ValueError("No pages decoded: "+str(failures[:3]))
    mark_margins(pages)
    size=typical(r for p in pages for r in p["lines"] if r["kind"]=="line")
    md=[]
    index=[]
    headings=[]
    limit=opts.crops
    for p in pages:
        n=p["page"]
        structure(p,opts,size)
        try:
            limit-=render(doc,p,out,limit)
        except Exception as exc:
            p["issues"].append("crop failed: "+str(exc)[:120])
        md.append(f"<!-- PDF page {n} -->\n")
        if not p["blocks"]:
            md.append(f"[Page {n}: no recovered body text. Check source.]\n")
        for b in p["blocks"]:
            if "level" in b:
                headings.append(dict(page=n,id=b["id"],level=b["level"],text=b["text"]))
            b["section_candidate"]=headings[-1]["id"] if headings else None
            head="#"*min(6,b["level"]+1)+" " if "level" in b else ""
            txt=b["text"]
            if "table_id" in b:
                txt="~~~tsv\n"+txt+"\n~~~"
            md.append("<!-- "+b["id"]+" -->\n"+head+txt+"\n")
        save(out/f"p{n}.json",p)
        index.append(dict(page=n,file=f"p{n}.json",lines=len(p["lines"]),blocks=len(p["blocks"]),
                          tables=len(p["tables"]),images=len(p["images"]),gutters=p["gutters"],
                          review=p["issues"],assignment_errors=len(p["unassigned_or_repeated"])))
    (out/"reading.md").write_text("\n".join(md),encoding="utf8")
    with path.open("rb") as f:
        digest=hashlib.sha256()
        for chunk in iter(lambda:f.read(1048576),b""):
            digest.update(chunk)
    summary=dict(source=path.name,sha256=digest.hexdigest(),engine="pymupdf" if doc is not None else "poppler",
                 page_count=len(doc) if doc is not None else None,body_size=size,pages=index,
                 outline_candidates=headings,failures=failures,
                 status="partial" if failures or any(not p["blocks"] for p in pages) else "extracted_needs_review")
    save(out/"index.json",summary)
    models = os.environ.get("PAPER_ORDER_DOCLING_MODELS")
    if models and opts.docling_pages:
        first,last = opts.docling_pages
        cmd = [os.environ.get("PAPER_ORDER_DOCLING_PYTHON",sys.executable),
               str(Path(__file__).with_name("docling_pass.py")),str(path),str(out),
               "--models",models,"--first",str(first),"--last",str(last)]
        env=dict(os.environ,HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1")
        try:
            completed=subprocess.run(cmd,env=env,check=False,timeout=125)
            report=f"docling-{first}-{last}.json"
            summary["docling"]=(dict(status="available",file=report)
                                 if completed.returncode==0 and (out/report).is_file()
                                 else dict(status="failed",exit_code=completed.returncode))
        except (OSError,subprocess.TimeoutExpired) as exc:
            summary["docling"]=dict(status="failed",reason=type(exc).__name__)
        save(out/"index.json",summary)
    elif opts.docling_pages:
        summary["docling"]=dict(status="unavailable",reason="PAPER_ORDER_DOCLING_MODELS is unset")
        save(out/"index.json",summary)
    print(json.dumps(dict(status=summary["status"],pages=len(pages),failures=failures,
                          lines=sum(p["lines"] for p in index),review_pages=[p["page"] for p in index if p["review"]])))
    return 1 if failures else 0

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--engine",choices=["auto","poppler"],default="auto")
    parser.add_argument("--first",type=int,default=1)
    parser.add_argument("--last",type=int)
    parser.add_argument("--cuts",help="manual comma-separated x coordinates, empty for single column")
    parser.add_argument("--ocr",choices=["auto","always","off"],default="auto")
    parser.add_argument("--lang",default="eng")
    parser.add_argument("--ocr-limit",type=int,default=6)
    parser.add_argument("--seconds",type=float,default=420)
    parser.add_argument("--crops",type=int,default=30)
    parser.add_argument("--no-tables",action="store_true")
    parser.add_argument("--docling-pages",nargs=2,type=int,metavar=("FIRST","LAST"),
                        help="Run offline Docling on a targeted page range after native extraction")
    args=parser.parse_args()
    if args.docling_pages:
        first,last=args.docling_pages
        if not (args.first<=first<=last and (args.last is None or last<=args.last) and last-first<6):
            parser.error("Docling requires 1–6 pages within the native extraction range")
    try:
        sys.exit(run(args))
    except Exception as exc:
        print("Extraction failed: "+str(exc)[:450],file=sys.stderr)
        sys.exit(2)
