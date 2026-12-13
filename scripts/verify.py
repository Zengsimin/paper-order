"""Check physical source identity, coverage and traceability. No model or network."""
from pathlib import Path
import argparse, json, hashlib, sys
from collections import Counter

def load(path):
    return json.loads(path.read_text(encoding="utf8"))

def verify(root,source,case=None,result=None):
    index=load(root/"index.json")
    errors=[]
    flags=[]
    digest=hashlib.sha256()
    with source.open("rb") as f:
        for block in iter(lambda:f.read(1048576),b""):
            digest.update(block)
    if digest.hexdigest()!=index["sha256"]:
        errors.append("wrong source digest")
    reading=(root/"reading.md").read_text(encoding="utf8")
    pages=[p["page"] for p in index["pages"]]
    if pages!=sorted(set(pages)):
        errors.append("duplicate or unordered pages")
    if index["page_count"] and pages!=list(range(1,index["page_count"]+1)):
        flags.append("subset or missing pages: check requested scope")
    if index["failures"]:
        errors.append(index["failures"])
    count=0
    for info in index["pages"]:
        p=load(root/info["file"])
        n=p["page"]
        if n!=info["page"]:
            errors.append(["page identity",n])
        ids=[r["id"] for r in p["lines"]]
        count+=len(ids)
        tableids={t["id"] for t in p["tables"]}
        used=list(p["margins"])
        for t in p["tables"]:
            used.extend(t["line_ids"])
            flags.append([t["id"],t["review"]])
        for b in p["blocks"]:
            if b.get("table_id") not in tableids:
                used.extend(b["lines"])
            if reading.count("<!-- "+b["id"]+" -->")!=1:
                errors.append(["missing or repeated reading anchor",b["id"]])
            if b.get("crop") and not (root/b["crop"]).is_file():
                errors.append(["missing crop",b["id"]])
        if Counter(ids)!=Counter(used) or len(ids)!=len(set(ids)):
            errors.append(["unassigned or duplicate line",n])
        if Counter(b["table_id"] for b in p["blocks"] if "table_id" in b)!=Counter(tableids):
            errors.append(["table mapping",n])
        for item in p["lines"]+p["blocks"]:
            x,y,u,v=item["bbox"]
            if not (x<=u and y<=v and u>=0 and v>=0 and x<p["width"] and y<p["height"]):
                errors.append(["invalid coordinates",item["id"]])
        if p["issues"] or not p["blocks"]:
            flags.append([n,p["issues"] or "blank"])
    if case or result:
        if not case or not result:
            raise ValueError("supply both --case and --result")
        spec,res=load(case),load(result)
        if "case_id" not in res or spec.get("case_id")!=res["case_id"]:
            errors.append("case_id mismatch")
        contract=spec.get("output_contract")
        required=contract.get("required",contract.get("required_fields")) if isinstance(contract,dict) else contract
        if isinstance(required,list) and all(isinstance(x,str) for x in required):
            for k in required:
                if k not in res:
                    errors.append(["missing required field",k])
        else:
            flags.append("nonstandard contract: compare actual keys manually")
    print(json.dumps(dict(pages=len(pages),lines=count,errors=errors,review=flags,
                          limit="Structural checks only. Compare layout, content, case field types and scope manually."),ensure_ascii=False))
    return 1 if errors else 0

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    p.add_argument("pdf",type=Path)
    p.add_argument("--case",type=Path)
    p.add_argument("--result",type=Path)
    a=p.parse_args()
    try:
        sys.exit(verify(a.directory,a.pdf,a.case,a.result))
    except (ValueError,KeyError,TypeError,OSError) as e:
        print("Invalid audit inputs: "+str(e),file=sys.stderr)
        sys.exit(2)
