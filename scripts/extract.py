"""Native text, optional local OCR and table geometry. No network requests."""
import csv
import io
import math
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from collections import defaultdict
from itertools import combinations
from layout import box,mid,inside

try:
    import fitz
    if not hasattr(fitz,"open"):
        fitz=None
except ImportError:
    fitz=None

def rect(b):
    return [round(float(x),2) for x in b]

def line(txt,b,size,group,**extra):
    return dict(text=txt,bbox=rect(b),size=round(size,2),group=group,kind="line",**extra)

def native(page,textpage=None):
    rows=[]
    for g,block in enumerate(page.get_text("dict",textpage=textpage,flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]):
        for ln in block.get("lines",[]):
            spans=ln["spans"]
            txt="".join(s["text"] for s in spans)
            if not txt.strip():
                continue
            main=max(spans,key=lambda s:len(s["text"]))
            parts=[dict(text=s["text"],bbox=rect(s["bbox"]),font=s["font"],
                        size=round(s["size"],2),flags=s["flags"],baseline=round(s["origin"][1],2))
                   for s in spans]
            rows.append(line(txt,ln["bbox"],main["size"],g,bold=bool(main["flags"]&16),
                             spans=parts,direction=rect(ln["dir"]),method="native"))
    return rows

def read_words(words,group,method):
    # Split an OCR row when a large interval separates columns.
    parts=[]
    for a in sorted(words,key=lambda r:r["bbox"][0]):
        x,y,u,v=a["bbox"]
        if not parts or x-parts[-1][-1]["bbox"][2]>max(12,1.65*(v-y)):
            parts.append([])
        parts[-1].append(a)
    rows=[]
    for part in parts:
        b=box(part)
        txt=""
        for word in part:
            token=word["text"]
            join=re.search(r"[\u3400-\u9fff]$",txt) and re.match(r"[\u3400-\u9fff]",token)
            txt+=("" if join or not txt else " ")+token
        rows.append(line(txt,b,b[3]-b[1],group,words=part,method=method))
    return rows

def poppler(path,first,last):
    cmd=["pdftotext","-tsv","-enc","UTF-8","-f",str(first)]
    if last:
        cmd+=["-l",str(last)]
    result=subprocess.run(cmd+[str(path),"-"],capture_output=True,timeout=90)
    if result.returncode==0:
        pages=[]
        for a in csv.DictReader(io.StringIO(result.stdout.decode("utf8","replace")),delimiter="\t",quoting=csv.QUOTE_NONE):
            if a["level"]=="1":
                pages.append((first+len(pages),float(a["width"]),float(a["height"]),[]))
            elif a["level"]=="4":
                pages[-1][3].append([])
            elif a["level"]=="5" and a.get("text"):
                x,y,w,h=[float(a[k]) for k in ("left","top","width","height")]
                pages[-1][3][-1].append(dict(text=a["text"],bbox=rect([x,y,x+w,y+h])))
        if pages:
            for n,w,h,groups in pages:
                yield n,w,h,[r for i,words in enumerate(groups) for r in read_words(words,i,"poppler")]
            return
    cmd[1]="-bbox-layout"
    raw=subprocess.run(cmd+[str(path),"-"],check=True,capture_output=True,timeout=90).stdout
    tree=ET.fromstring(raw)
    for e in tree.iter():
        e.tag=e.tag.split("}")[-1]
    for n,p in enumerate(tree.iter("page"),first):
        lines=[]
        for g,b in enumerate(p.iter("block")):
            for ln in b.iter("line"):
                words=[dict(text=w.text,bbox=rect([w.attrib[k] for k in ("xMin","yMin","xMax","yMax")]))
                       for w in ln.iter("word") if w.text and w.text.strip()]
                lines.extend(read_words(words,g,"poppler"))
        yield n,float(p.attrib["width"]),float(p.attrib["height"]),lines

def scan(page,path,n,w,h,lang):
    if not shutil.which("tesseract"):
        if page is not None and os.environ.get("TESSDATA_PREFIX"):
            tp=page.get_textpage_ocr(language=lang,dpi=min(280,int(3900*72/max(w,h))),full=True,
                                     tessdata=os.environ["TESSDATA_PREFIX"])
            return [dict(r,method="ocr") for r in native(page,tp)]
        raise RuntimeError("Tesseract unavailable")
    with tempfile.TemporaryDirectory() as td:
        base=Path(td)/"scan"
        png=str(base)+".png"
        if page is not None:
            scale=min(300/72,3900/max(w,h))
            pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csGRAY,alpha=False)
            pix.save(png)
        else:
            subprocess.run(["pdftoppm","-f",str(n),"-l",str(n),"-singlefile","-scale-to","3300",
                            "-gray","-png",str(path),str(base)],check=True,capture_output=True,timeout=35)
        raw=subprocess.run(["tesseract",png,"stdout","-l",lang,"--psm","3","tsv"],
                           capture_output=True,check=True,timeout=55).stdout.decode("utf8","replace")
    groups=defaultdict(list)
    for a in csv.DictReader(io.StringIO(raw),delimiter="\t",quoting=csv.QUOTE_NONE):
        if a["level"]=="1":
            sx,sy=w/int(a["width"]),h/int(a["height"])
        if a["level"]!="5" or not (a["text"] or "").strip():
            continue
        x,y,u,v=[int(a[k]) for k in ("left","top","width","height")]
        groups[(a["block_num"],a["par_num"],a["line_num"])].append(
            dict(text=a["text"],confidence=float(a["conf"]),bbox=rect([x*sx,y*sy,(x+u)*sx,(y+v)*sy])))
    return [r for k,words in groups.items() for r in read_words(words,"-".join(k[:2]),"ocr")]

def ruled_regions(page,n,lines,tables):
    """Recover booktabs-like regions. Do not infer empty cells from whitespace alone."""
    rules=defaultdict(list)
    for path in page.get_drawings():
        b=path["rect"]
        if b.width>page.rect.width*.17 and b.height<1.6:
            rules[round(b.x0,0),round(b.x1,0)].append(round((b.y0+b.y1)/2,2))
    words=None
    for (x,u),yy in rules.items():
        bands=[]
        for v in sorted(set(yy)):
            if not bands or any(bands[-1][-1]<mid(r)[1]<v and x-12<mid(r)[0]<u+12
                                and re.match(r"^(Table|表)\s*[A-Z]?\d",r["text"],re.I) for r in lines):
                bands.append([])
            bands[-1].append(v)
        for band in bands:
            if len(band)<3 or band[-1]-band[0]<19:
                continue
            region=[x,band[0],u,band[-1]]
            if any(inside(mid(t),region) or inside(mid({"bbox":region}),t["bbox"]) for t in tables):
                continue
            if words is None:
                words=page.get_text("words")
            selected=[dict(text=w[4],bbox=rect(w[:4])) for w in words if
                      inside(((w[0]+w[2])/2,(w[1]+w[3])/2),region)]
            rows=[]
            for w in sorted(selected,key=lambda a:mid(a)[1]):
                if not rows or mid(w)[1]-mid(rows[-1][0])[1]>3.4:
                    rows.append([])
                rows[-1].append(w)
            if len(rows)<3:
                continue
            segments=[]
            for row in rows:
                groups=[]
                for word in sorted(row,key=lambda a:a["bbox"][0]):
                    b=word["bbox"]
                    if not groups or b[0]-groups[-1][-1]["bbox"][2]>max(3,.36*(b[3]-b[1])):
                        groups.append([])
                    groups[-1].append(word)
                segments.append([dict(text=" ".join(w["text"] for w in g),bbox=box(g)) for g in groups])
            if sum(len(row)>=2 for row in segments)<2:
                continue
            # Estimate leaf columns from repeated row lengths. Keep off-grid headings whole.
            from collections import Counter
            from statistics import median
            widths=Counter(len(row) for row in segments if len(row)>1)
            k=max(widths,key=lambda z:(widths[z],z))
            centers=[median(mid(row[j])[0] for row in segments if len(row)==k) for j in range(k)]
            boundaries=[x]+[(a+b)/2 for a,b in zip(centers,centers[1:])]+[u]
            cells=[]
            matrix=[]
            for ri,row in enumerate(segments,1):
                cols=[min(range(k),key=lambda c:abs(centers[c]-mid(s)[0])) for s in row]
                if len(row)==k:
                    cols=list(range(k))
                elif 1<len(row)<k and len(set(cols))<len(row) and math.comb(k,len(row))<=2000:
                    # A sparse row may have an empty cell. Resolve column collisions
                    # without moving any token to a different physical row.
                    cols=min(combinations(range(k),len(row)),
                             key=lambda slots:sum(abs(mid(s)[0]-centers[c]) for s,c in zip(row,slots)))
                values=[""]*k
                for item,c in zip(row,cols):
                    values[c]=(values[c]+" "+item["text"]).strip()
                    covered=[j+1 for j,(left,right) in enumerate(zip(boundaries,boundaries[1:]))
                             if min(right,item["bbox"][2])-max(left,item["bbox"][0])>2]
                    cells.append(dict(item,row=ri,col_candidate=c+1,
                                      overlapping_columns=covered))
                matrix.append(values)
            tables.append(dict(id=f"p{n}-t{len(tables)+1}",bbox=region,cells=cells,
                               row_segments=segments,leaf_column_edges=boundaries,
                               matrix=matrix,method="horizontal_rules_candidate",
                               review="Check leaf columns, header spans, blank cells and wrapped rows against crop"))

def grids(page,n,lines,issues):
    tables=[]
    try:
        detected=page.find_tables().tables
        for t in detected:
            if min(t.row_count,t.col_count)<2 or t.col_count*t.row_count>10000:
                continue
            matrix=t.extract()
            if sum(bool(v and v.strip()) for row in matrix for v in row)<2:
                continue
            cells=[]
            xs=sorted(set(round(b[i],1) for b in t.cells if b for i in (0,2)))
            ys=sorted(set(round(b[i],1) for b in t.cells if b for i in (1,3)))
            for i,row in enumerate(t.rows):
                for j,b in enumerate(row.cells):
                    if not b:
                        continue
                    cells.append(dict(row=i+1,col=j+1,bbox=rect(b),text=matrix[i][j],
                                      rowspan=1+sum(b[1]+1<q<b[3]-1 for q in ys),
                                      colspan=1+sum(b[0]+1<q<b[2]-1 for q in xs)))
            tables.append(dict(id=f"p{n}-t{len(tables)+1}",bbox=rect(t.bbox),matrix=matrix,cells=cells,
                               method="vector_grid",review="Check header, units and merged-cell boundaries on page"))
    except Exception as exc:
        issues.append("table detection: "+str(exc)[:140])
    try:
        ruled_regions(page,n,lines,tables)
    except Exception as exc:
        issues.append("horizontal rules: "+str(exc)[:140])
    diagrams=[]
    for t in tables[:]:
        x,y,u,v=t["bbox"]
        nearby=[r for r in lines if r["bbox"][2]>x and r["bbox"][0]<u
                and v-2<r["bbox"][1]<v+min(320,page.rect.height*.38)
                and re.match(r"^(?:Fig(?:ure)?\.?|Table|图|表)\s*\d+[.:：]",r["text"],re.I)]
        label=min(nearby,key=lambda r:r["bbox"][1]) if nearby else None
        if label and re.match(r"^(?:Fig|图)",label["text"],re.I) and t["method"]=="vector_grid":
            diagrams.append(dict(id=t["id"]+"-diagram",bbox=t["bbox"],caption_line=label["id"],
                                 reason="Grid above a figure caption; inspect as a possible diagram"))
            tables.remove(t)
    for t in tables:
        members=[r for r in lines if r["kind"]=="line" and inside(mid(r),t["bbox"])]
        for r in members:
            r.update(kind="cell_text",table_id=t["id"])
        t["line_ids"]=[r["id"] for r in members]
    return tables,diagrams

def page_data(path,n,w,h,rows,page,opts,folder,allow_ocr):
    issues=[]
    raw="".join(r["text"] for r in rows)
    bad=sum(c=="\ufffd" or "\ue000"<=c<="\uf8ff" for c in raw)
    suspect=len(raw.strip())<32 or bad>max(2,len(raw)*.025)
    if bad:
        issues.append(f"Review {bad} replacement/private glyphs in original")
    original=[]
    tried=False
    if suspect or opts.ocr=="always":
        if opts.ocr!="off" and allow_ocr:
            tried=True
            try:
                new=scan(page,path,n,w,h,opts.lang)
                if new and (opts.ocr=="always" or bad>2 or sum(len(a["text"]) for a in new)>len(raw)):
                    original,rows=rows,new
                    issues.append("OCR transcription: verify symbols, low-confidence words and column breaks")
                else:
                    issues.append("OCR did not supply a better text layer")
            except Exception as exc:
                issues.append("OCR unavailable/failed: "+str(exc)[:155])
        else:
            issues.append("OCR disabled or page budget reached")
    if not rows:
        issues.append("No readable text; inspect page image")
    for i,r in enumerate(rows,1):
        r.update(id=f"p{n}-l{i}",low=r["bbox"][1]>.78*h)
    tables=[]
    images=[]
    if page is not None:
        if not opts.no_tables and not any(r["method"]=="ocr" for r in rows):
            tables,diagrams=grids(page,n,rows,issues)
            images.extend(diagrams)
        for im in page.get_image_info():
            b=im["bbox"]
            if b[2]-b[0]>=12 and b[3]-b[1]>=12:
                images.append(dict(id=f"p{n}-im{len(images)+1}",bbox=rect(b),pixels=[im["width"],im["height"]]))
        if suspect or issues:
            try:
                scale=min(2.3,2100/max(w,h))
                page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False).save(str(folder/f"page-{n}.png"))
            except Exception as exc:
                issues.append("preview unavailable: "+str(exc)[:100])
    else:
        issues.append("Poppler fallback: no font spans, vector tables or embedded image boxes")
    return dict(page=n,width=round(w,2),height=round(h,2),rotation=opts.rotation,
                lines=rows,native_alternate=original,tables=tables,images=images,
                issues=issues,ocr_attempted=tried)
