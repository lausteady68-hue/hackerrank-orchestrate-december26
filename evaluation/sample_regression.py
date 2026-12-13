#!/usr/bin/env python3
"""Compare generated sample allocations with the 37 supplied worked examples."""
import argparse, json, tempfile
from pathlib import Path
import pandas as pd
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from main import run

def placements(frame):
    result={}
    for _,r in frame.iterrows():
        arr=json.loads(r.allocations_json)
        result[str(r.case_id)]=sorted((x["ad_variant_id"],x["scope"]["scope_id"],round(float(x["allocation_usd"]),2)) for x in arr)
    return result

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[2])
    args=ap.parse_args(); root=args.root.resolve()
    with tempfile.TemporaryDirectory() as td:
        generated=run(root/"dataset"/"sample_marketing_requests.csv",Path(td)/"sample_output.csv",root)
    expected=pd.read_csv(root/"dataset"/"sample_output.csv",dtype={"case_id":str})
    a=placements(generated); e=placements(expected)
    matches=[k for k in e if e[k]==a.get(k)]
    mismatches=[k for k in e if e[k]!=a.get(k)]
    print(f"Exact allocation matches: {len(matches)}/{len(e)}")
    if mismatches: print("Mismatches:",", ".join(mismatches))
    if len(matches)!=len(e): raise SystemExit(1)
if __name__=="__main__": main()
