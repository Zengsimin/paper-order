"""Offline reproducible layout test. Generates only fictional inputs in a new folder."""
from pathlib import Path
import json, subprocess, sys, os, tempfile
import fitz

def make(root):
    pdf=fitz.open()
    expected=[]
    for n,cols in enumerate((2,3,1),1):
        page=pdf.new_page(width=600,height=800)
        page.insert_text((50,30),f"Demo Journal | issue {n}",fontsize=9)
        page.insert_text((295,775),str(n),fontsize=9)
        want=[]
        for band,top in enumerate((105,400)):
            for i in range(9):
                for col in reversed(range(cols)):
                    left=42+col*(516/cols)
                    tag=f"p{n}z{band}c{col}r{i}"
                    # Courier at 10 pt occupies 6 pt per glyph. Reserve a 20 pt gutter.
                    txt=(tag+" "+"sample data for order testing and short wrapped text in print.")[:int((516/cols-20)/6)]
                    page.insert_text((left,top+17*i),txt,fontsize=10,fontname="cour")
            want += [f"p{n}z{band}c{col}r{i}" for col in range(cols) for i in range(9)]
            if not band:
                page.insert_text((52,320),"Across all columns: measurements after the first observation period",fontsize=14)
                want.append("Across all columns")
        expected.append(want)
    p=pdf.new_page(width=600,height=800)
    for y in (125,159,193,227):
        p.draw_line((50,y),(530,y))
    for x in (50,210,370,530):
        p.draw_line((x,159 if x==370 else 125),(x,227))
    for x,y,txt in [(60,147,"Group"),(230,147,"Values"),(60,181,"Run"),(220,181,"A"),(380,181,"B"),
                    (60,215,"R1"),(220,215,"3.25"),(380,215,"-2.5")]:
        p.insert_text((x,y),txt)
    p.insert_text((52,260),"Table 1. Demonstration measurements.")
    p.insert_text((70,390),"E = mc")
    p.insert_text((105,386),"2",fontsize=7)
    p.insert_text((420,390),"(1)")
    p.insert_text((70,440),"多栏解析测试",fontname="china-s")
    src=fitz.open()
    s=src.new_page(width=600,height=800)
    for i in range(6):
        s.insert_text((60,100+42*i),f"Optical reading sample number {i}",fontsize=20)
    scan=pdf.new_page(width=600,height=800)
    scan.insert_image(scan.rect,stream=s.get_pixmap(matrix=fitz.Matrix(2,2)).tobytes())
    pdf.save(str(root/"sample.pdf"))
    pdf.close()
    return expected

def main():
    root=Path(tempfile.mkdtemp(prefix="paper-order-"))
    expected=make(root)
    out=root/"parsed"
    cmd=[sys.executable,"-B",str(Path(__file__).with_name("parse.py")),str(root/"sample.pdf"),str(out)]
    subprocess.run(cmd,check=True)
    doc=fitz.open(str(root/"sample.pdf"))
    def data(n):
        return json.loads((out/f"p{n}.json").read_text(encoding="utf8"))
    def pairs(s,keys):
        assert all(s.count(k)==1 for k in keys)
        reading=sorted(keys,key=s.index)
        transitions=set(zip(reading,reading[1:]))
        return sum((a,b) in transitions for a,b in zip(keys,keys[1:]))
    scores=[]
    for i,keys in enumerate(expected):
        p=data(i+1)
        s="\n".join(b["text"] for b in p["blocks"])
        baseline=doc[i].get_text("text",sort=True)
        scores.append(dict(page=i+1,baseline=pairs(baseline,keys),parsed=pairs(s,keys),pairs=len(keys)-1))
        assert scores[-1]["parsed"]==len(keys)-1, scores
        assert len(p["margins"])==2 and "Demo Journal" not in s and not p["unassigned_or_repeated"]
    p=data(4)
    assert any(c["text"]=="Values" and c["colspan"]==2 for t in p["tables"] for c in t["cells"])
    assert any(c["text"]=="-2.5" and c["row"]==3 and c["col"]==3 for t in p["tables"] for c in t["cells"])
    assert any("多栏解析测试" in b["text"] for b in p["blocks"])
    assert any(b.get("number_candidate")=="(1)" and (out/b["crop"]).is_file() for b in p["blocks"])
    p=data(5)
    assert (out/"page-5.png").is_file() and p["issues"]
    ocr=sum("Optical reading sample" in r["text"] for r in p["lines"])
    if "--require-ocr" in sys.argv:
        assert ocr==6, p["issues"]
    print(json.dumps(dict(directory=str(root),adjacent_order=scores,scan_matching_prefixes=ocr),ensure_ascii=False))
if __name__=="__main__":
    main()
