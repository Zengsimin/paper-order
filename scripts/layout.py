"""Geometry only. PDF points in unrotated crop space, top-left origin."""
import math
import re
from collections import Counter
from statistics import median

def box(rows):
    b = [r["bbox"] for r in rows]
    return [min(t[0] for t in b), min(t[1] for t in b),
            max(t[2] for t in b), max(t[3] for t in b)]

def mid(r):
    x,y,u,v = r["bbox"]
    return ((x+u)/2,(y+v)/2)

def inside(point, b):
    x,y = point
    return b[0] <= x <= b[2] and b[1] <= y <= b[3]

def typical(lines):
    sizes = Counter()
    for r in lines:
        sizes[round(r["size"],1)] += min(len(r["text"]),120)
    return sizes.most_common(1)[0][0] if sizes else 10

def margin_key(r,h):
    x,y,u,v = r["bbox"]
    edge = "header" if v<h*.095 else "footer" if y>h*.905 else ""
    if not edge or len(r["text"])>135:
        return None
    return edge, round(mid(r)[1]/h*100), re.sub(r"\d+","#"," ".join(r["text"].lower().split()))

def mark_margins(pages):
    counts = Counter()
    for p in pages:
        counts.update({margin_key(r,p["height"]) for r in p["lines"]})
    for p in pages:
        for r in p["lines"]:
            key = margin_key(r,p["height"])
            if not key:
                continue
            if re.fullmatch(r"[-–— ]*(?:page |p\. ?)?#(?:\s*(?:of|/)\s*#)?[-–— ]*",key[2]):
                r["kind"]="page_number"
            elif counts[key] >= max(2,math.ceil(len(pages)*.45)):
                r["kind"]=key[0]

def gutters(lines,w):
    # Probe vertical gaps. Require opposing line ends, aligned starts and y overlap.
    useful = [r["bbox"] for r in lines if len(r.get("text",""))>=5 and
              r["bbox"][2]-r["bbox"][0]>.098*w and r.get("kind")=="line"]
    if len(useful)<6:
        return []
    scores=[]
    for i in range(22,79):
        x=w*i/100
        left=[b for b in useful if x-.11*w < b[2] <= x-.004*w]
        right=[b for b in useful if x+.004*w <= b[0]<x+.09*w]
        if min(len(left),len(right))<3:
            continue
        lo=max(min(b[1] for b in left),min(b[1] for b in right))
        hi=min(max(b[3] for b in left),max(b[3] for b in right))
        if hi-lo<20:
            continue
        cross=sum(b[0]<x<b[2] and lo<b[1]<hi for b in useful)
        n=min(len(left),len(right))
        if cross>n*.55:
            continue
        gap=min(b[0] for b in right)-max(b[2] for b in left)
        if gap<w*.012:
            continue
        center=(min(b[0] for b in right)+max(b[2] for b in left))/2
        scores.append((n-1.3*cross-abs(x-center)/w,center))
    chosen=[]
    for score,center in sorted(scores,reverse=True):
        if score>1 and score>=max(scores)[0]*.32 and all(abs(center-x)>w*.19 for x in chosen):
            chosen.append(round(center,2))
            if len(chosen)==2:
                break
    return sorted(chosen)

def ordered(rows,cuts):
    # A full-width element ends the current multi-column band. Preserve all rows.
    def key(r):
        return (r.get("row_y",r["bbox"][1]),r["bbox"][0])
    def spans(r):
        x,_,u,_=r["bbox"]
        return any(x+1<c<u-1 for c in cuts)
    barriers=sorted((r for r in rows if spans(r)),key=key)
    rest=sorted((r for r in rows if not spans(r)),key=lambda r:mid(r)[1])
    i=0
    result=[]
    for band,barrier in enumerate(barriers+[None]):
        cols=[[] for _ in range(len(cuts)+1)]
        while i<len(rest) and (not barrier or mid(rest[i])[1]<mid(barrier)[1]):
            item=rest[i]
            c=sum(mid(item)[0]>x for x in cuts)
            item.update(band=band,column=c+1)
            cols[c].append(item)
            i+=1
        for col in cols:
            result.extend(sorted(col,key=key))
        if barrier:
            barrier.update(band=band,column=0)
            result.append(barrier)
    return result

CAP=re.compile(r"^(?:fig(?:ure)?\.?|table|scheme|图|表|附图|附表)\s*[A-Z]?\s*(?:\d+|[IVX]+)(?=\b|[.:：、\s]|[\u4e00-\u9fff])",re.I)
SEC=re.compile(r"^(\d+(?:\.\d+){0,4})[.、]?\s+[^\d]")
LABEL=re.compile(r"^(abstract|introduction|conclusions?|discussion|results|references|bibliography|acknowledg[e]?ments?|appendix(?: [A-Z])?|摘\s*要|引言|参考文献|结论|致谢|附录)\s*[:：]?$",re.I)
EQ=re.compile(r"(\(\s*\d+[a-z]?\s*\)|（\d+）)\s*$")
def classify(r,size,first):
    if r["kind"]!="line":
        return
    s=r["text"].strip()
    m=SEC.match(s)
    if CAP.match(s):
        r["kind"]="caption"
    elif LABEL.match(s) or (len(s)<100 and (m or re.match(r"^第.{1,5}[章节]",s))
                            and (r["size"]>=size*.98 or r.get("bold"))):
        r.update(kind="heading",level=(m[1].count(".")+1 if m else 1))
    elif first and r["size"]>=1.25*size and r["bbox"][1]<190:
        r.update(kind="title",level=0)
    elif len(s)<85 and r["size"]>1.13*size and not s.endswith((".", "。",",")):
        r.update(kind="heading",level=2)
    elif EQ.search(s) or (re.search(r"[=∑∫∏≈≤≥√]",s) and len(s)<100):
        r["kind"]="equation_candidate"
        if EQ.search(s):
            r["number_candidate"]=EQ.search(s)[1]
    elif r["size"]<size*.88 and r.get("low"):
        r["kind"]="footnote_candidate"
    else:
        r["kind"]="body"

def paragraphs(seq,size):
    out=[]
    for r in seq:
        prev=out[-1] if out else None
        merge=False
        if prev and prev["kind"]=="heading" and prev["members"][-1].get("section_number") and prev["column"]==r["column"] and abs(mid(r)[1]-mid(prev["members"][-1])[1])<size*.4:
            merge=True
        elif prev and r["kind"]=="body" and prev["kind"] in ("body","caption","footnote_candidate"):
            last=prev["members"][-1]
            a,b,c,d=last["bbox"]
            x,y,u,v=r["bbox"]
            merge=(last["column"]==r["column"] and
                   (last["band"]==r["band"] or last["column"]==0) and
                   -.46*size<=y-d<=.72*size and y>b+.45*size and
                   abs(x-a)<1.65*size and abs(last["size"]-r["size"])<.18*size and
                   not (x-a>.75*size and last["text"].endswith((".","。","?","！"))) and
                   not (last.get("group")!=r.get("group") and last["text"].endswith((".","。","?","！"))))
        if merge:
            prev["members"].append(r)
        else:
            out.append({"members":[r],"kind":r["kind"],"column":r["column"],"band":r["band"]})
    for b in out:
        items=b.pop("members")
        b.update(bbox=box(items),lines=[i["id"] for i in items],
                 text=(" " if items[0].get("section_number") else "\n").join(i.get("text","") for i in items))
        for k in ("level","number_candidate","table_id","image_id"):
            if k in items[0]:
                b[k]=items[0][k]
    return out
