#!/usr/bin/env python3
"""Independent structural and policy checks for generated campaign plans."""
from __future__ import annotations
import argparse, csv, json, math, sqlite3
from pathlib import Path
import pandas as pd

EXPECTED=["case_id","allocations_json","unallocated_budget_usd","decision_metrics_json",
          "creative_recommendations_json","comparisons_json","evidence_refs_json","rationale"]
JSON_COLS=EXPECTED[1:2]+EXPECTED[3:7]

def load_table(path,table):
    with sqlite3.connect(path) as con: return pd.read_sql_query(f"select * from {table}",con)

def parse_array(value,field,errors,case):
    try:
        x=json.loads(value)
        if not isinstance(x,list): errors.append(f"{case}: {field} is not a JSON array"); return []
        if any(not isinstance(v,dict) for v in x): errors.append(f"{case}: {field} contains a non-object entry")
        return x
    except Exception as e:
        errors.append(f"{case}: invalid JSON in {field}: {e}"); return []

def evaluate(root:Path, output:Path, requests_path:Path):
    req=pd.read_csv(requests_path)
    out=pd.read_csv(output,dtype={"case_id":str})
    errors=[]; warnings=[]; verdicts=[]
    if list(out.columns)!=EXPECTED: errors.append(f"Header mismatch: {list(out.columns)}")
    if len(out)!=len(req): errors.append(f"Row count {len(out)} != request count {len(req)}")
    if out.case_id.duplicated().any(): errors.append("Duplicate case_id values in output")
    missing=set(req.case_id.astype(str))-set(out.case_id.astype(str))
    extra=set(out.case_id.astype(str))-set(req.case_id.astype(str))
    if missing: errors.append(f"Missing case IDs: {sorted(missing)[:10]}")
    if extra: errors.append(f"Unexpected case IDs: {sorted(extra)[:10]}")
    scopes=load_table(root/"dataset"/"case_scopes.sqlite","case_scopes")
    limits=load_table(root/"dataset"/"ad_limits.sqlite","ad_limits")
    ads=load_table(root/"dataset"/"ads.sqlite","ads")
    deliveries=load_table(root/"dataset"/"delivery_report.sqlite","delivery_report")
    outcomes=load_table(root/"dataset"/"outcome_reports.sqlite","outcome_reports")
    secondary=load_table(root/"dataset"/"secondary_reports.sqlite","secondary_reports")
    source_tables={"delivery":deliveries.set_index("delivery_id",drop=False),
                   "outcome-report":outcomes.set_index("report_id",drop=False),
                   "secondary-report":secondary.set_index("report_id",drop=False),
                   "ad-limit":limits.set_index("limit_id",drop=False)}
    reqmap={str(x.case_id):x for _,x in req.iterrows()}
    totals={"allocations":0,"zero_allocation_cases":0,"guardrail_passes":0,"budget_checks":0,"scope_checks":0,"ad_cap_checks":0}
    for _,row in out.iterrows():
        case=str(row.case_id); r=reqmap.get(case)
        if r is None: continue
        local=[]
        arrays={c:parse_array(row[c],c,local,case) for c in JSON_COLS}
        alloc=arrays["allocations_json"]; metrics=arrays["decision_metrics_json"]
        evidence=arrays["evidence_refs_json"]
        # Check all JSON cells are arrays of objects.
        for c in JSON_COLS:
            if not isinstance(arrays[c],list): local.append(f"{c} invalid")
        try:
            unallocated=float(row.unallocated_budget_usd)
            total=sum(float(a.get("allocation_usd",0)) for a in alloc)
            if unallocated < -0.001 or abs(total+unallocated-float(r.budget_usd))>0.02:
                local.append(f"budget reconciliation failed: allocated={total:.2f}, unallocated={unallocated:.2f}, budget={float(r.budget_usd):.2f}")
            totals["budget_checks"]+=1
        except Exception: local.append("invalid unallocated_budget_usd")
        case_scopes=scopes[scopes.case_id==case].set_index("scope_id",drop=False)
        metric_map={(str(m.get("scope",{}).get("scope_id")),str(m.get("ad_variant_id"))):m for m in metrics}
        campaign_ads=set(ads[ads.campaign_id==str(r.campaign_id)].ad_id.astype(str))
        # Verify that every cited dated evidence record was visible at the request cutoff.
        for ref in evidence:
            sid=str(ref.get("source_id",""))
            for prefix,table in source_tables.items():
                if sid.startswith(prefix+"_") and sid in table.index:
                    rec=table.loc[sid]
                    date_col="delivery_date" if prefix=="delivery" else "reported_on"
                    if str(rec[date_col])>str(r.as_of):
                        local.append(f"future-dated evidence cited: {sid}")
                    if prefix=="ad-limit" and str(rec["effective_on"])>str(r.as_of):
                        local.append(f"future-effective ad limit cited: {sid}")
                    break
        # A scope-level cap applies to the combined spend across every ad in that scope.
        scope_spend={}
        for a in alloc:
            sid=str(a.get("scope",{}).get("scope_id"))
            scope_spend[sid]=scope_spend.get(sid,0.0)+float(a.get("allocation_usd",0))
        for sid,amount in scope_spend.items():
            if sid in case_scopes.index and amount-float(case_scopes.loc[sid].max_spend_usd)>0.02:
                local.append(f"combined allocations exceed scope cap for {sid}")
        for a in alloc:
            totals["allocations"]+=1
            sid=str(a.get("scope",{}).get("scope_id")); aid=str(a.get("ad_variant_id"))
            amount=float(a.get("allocation_usd",0))
            if amount<=0: local.append(f"non-positive allocation for {aid}/{sid}")
            if sid not in case_scopes.index:
                local.append(f"allocation uses unknown scope {sid}"); continue
            sc=case_scopes.loc[sid]
            if int(sc.eligible)!=1: local.append(f"allocation uses ineligible scope {sid}")
            totals["scope_checks"]+=1
            if aid not in campaign_ads: local.append(f"ad {aid} does not belong to campaign {r.campaign_id}")
            if amount-float(sc.max_spend_usd)>0.02: local.append(f"allocation exceeds scope cap for {sid}")
            lm=limits[(limits.scope_id==sid)&(limits.ad_id==aid)&
                      (limits.effective_on<=str(r.as_of))&(limits.reported_on<=str(r.as_of))]
            if not lm.empty:
                cap=float(lm.sort_values(["effective_on","reported_on"]).iloc[-1].max_spend_usd)
                if amount-cap>0.02: local.append(f"allocation exceeds ad-specific cap for {aid}/{sid}: {amount}>{cap}")
            totals["ad_cap_checks"]+=1
            m=metric_map.get((sid,aid))
            if not m:
                local.append(f"no decision metric evidence for allocated {aid}/{sid}")
            else:
                sec=m.get("secondary",{})
                if sec.get("status")!="confirmed" or sec.get("meets_limit") is not True:
                    local.append(f"allocated {aid}/{sid} without confirmed secondary pass")
                else: totals["guardrail_passes"]+=1
                if m.get("primary",{}).get("status")!="confirmed" or m.get("primary",{}).get("value") is None:
                    local.append(f"allocated {aid}/{sid} without confirmed primary metric")
        if not alloc: totals["zero_allocation_cases"]+=1
        if local:
            verdicts.append((case,"REVIEW",local))
        else:
            verdicts.append((case,"PASS",["Schema, budget, eligibility, caps, and allocation evidence checks passed."]))
    passed=sum(1 for _,v,_ in verdicts if v=="PASS")
    lines=["# Evaluation report","",
           f"- Requests evaluated: **{len(req)}**",
           f"- Structural/policy PASS: **{passed}**",
           f"- REVIEW: **{len(verdicts)-passed}**",
           f"- Allocations: **{totals['allocations']}**",
           f"- Cases with no allocation: **{totals['zero_allocation_cases']}**",
           "- Scope, campaign-ad, spend-cap, budget reconciliation, and evidence-backed secondary guardrail checks were run independently.",
           "- This evaluator checks structural and stated policy constraints; it does not prove creative interpretation quality, causal validity, forecast calibration, or optimality.",
           "",
           "## Case verdicts",""]
    for case,status,notes in verdicts:
        lines.append(f"- **{case} — {status}:** "+"; ".join(notes))
    if errors:
        lines += ["","## File-level errors"]+[f"- {e}" for e in errors]
    report="\n".join(lines)+"\n"
    eval_path=root/"code"/"evaluation"/"evaluation.md"
    eval_path.parent.mkdir(parents=True,exist_ok=True)
    eval_path.write_text(report,encoding="utf-8",newline="\n")
    summary={"requests":len(req),"passed":passed,"review":len(verdicts)-passed,"file_errors":errors,"totals":totals}
    return summary,report

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[2])
    ap.add_argument("--output",type=Path,default=None)
    ap.add_argument("--input",type=Path,default=None)
    a=ap.parse_args(); root=a.root.resolve()
    output=(a.output or root/"output.csv").resolve()
    inp=(a.input or root/"dataset"/"marketing_requests.csv").resolve()
    summary,_=evaluate(root,output,inp)
    print(json.dumps(summary,indent=2))
    if summary["file_errors"] or summary["review"]: raise SystemExit(1)

if __name__=="__main__": main()
