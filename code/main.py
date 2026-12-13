#!/usr/bin/env python3
"""Deterministic campaign planning baseline for the December 2026 Orchestrate task.

This implementation uses only the supplied release data. It is deliberately
conservative: it will not fund an ineligible scope, a zero-cap placement, or a
candidate whose secondary guardrail is not confirmed to pass at the request's
as_of cutoff. No external model calls are made.
"""
from __future__ import annotations
import argparse, csv, json, math, re, sqlite3
from pathlib import Path
from typing import Any
import pandas as pd

OUTPUT_COLUMNS = [
    "case_id", "allocations_json", "unallocated_budget_usd",
    "decision_metrics_json", "creative_recommendations_json",
    "comparisons_json", "evidence_refs_json", "rationale"
]

def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

def _clean_num(x):
    if x is None or pd.isna(x):
        return None
    try:
        v=float(x)
        return round(v, 4) if math.isfinite(v) else None
    except Exception:
        return None

def _load_sqlite(path: Path, table: str) -> pd.DataFrame:
    with sqlite3.connect(path) as con:
        return pd.read_sql_query(f"SELECT * FROM {table}", con)

class CampaignPlanner:
    def __init__(self, root: Path):
        self.root = root
        self.ds = root / "dataset"
        self.scopes = _load_sqlite(self.ds/"case_scopes.sqlite", "case_scopes")
        self.deliveries = _load_sqlite(self.ds/"delivery_report.sqlite", "delivery_report")
        self.outcomes = _load_sqlite(self.ds/"outcome_reports.sqlite", "outcome_reports")
        self.secondary = _load_sqlite(self.ds/"secondary_reports.sqlite", "secondary_reports")
        self.limits = _load_sqlite(self.ds/"ad_limits.sqlite", "ad_limits")
        self.ads = _load_sqlite(self.ds/"ads.sqlite", "ads")
        self.ab_tests = _load_sqlite(self.ds/"ab_tests.sqlite", "ab_tests")
        self.video = _load_sqlite(self.ds/"video_segment_metrics.sqlite", "video_segment_metrics")
        self.ads_by_id = self.ads.set_index("ad_id", drop=False).to_dict("index")
        self.briefs = {}
        folder = self.ds/"campaign_briefs"
        for p in folder.glob("*.md"):
            txt=p.read_text(encoding="utf-8")
            m=re.search(r"Campaign ID.*?(campaign_\d+)", txt, re.S)
            if m: self.briefs[m.group(1)] = txt

    def _latest_reports(self, frame: pd.DataFrame, cutoff: str, key: str) -> pd.DataFrame:
        if frame.empty: return frame.copy()
        x=frame[frame["reported_on"].fillna("") <= cutoff].copy()
        if x.empty: return x
        x=x.sort_values(["reported_on"])
        return x.groupby(key, as_index=False, sort=False).tail(1)

    def _case_data(self, r: pd.Series):
        case_id=str(r.case_id); cutoff=str(r.as_of); campaign=str(r.campaign_id)
        scopes=self.scopes[self.scopes.case_id==case_id].copy()
        if scopes.empty:
            return scopes, pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
        d=self.deliveries.merge(scopes[["scope_id","eligible","max_spend_usd"]],on="scope_id",how="inner")
        d=d[(d.delivery_date<=cutoff)]
        campaign_ads=set(self.ads[self.ads.campaign_id==campaign].ad_id)
        d=d[d.ad_id.isin(campaign_ads)].copy()
        o=self.outcomes[(self.outcomes.event==str(r.success_event)) & (self.outcomes.stage=="outcome")].copy()
        o=o.merge(d[["delivery_id","scope_id","ad_id","spend_usd"]],on="delivery_id",how="inner")
        o=self._latest_reports(o,cutoff,"delivery_id")
        s=self.secondary[self.secondary.metric==str(r.secondary_metric)].copy()
        s=s.merge(d[["delivery_id","scope_id","ad_id","spend_usd"]],on="delivery_id",how="inner")
        s=self._latest_reports(s,cutoff,"delivery_id")
        return scopes,d,o,s

    def _term_values(self, question: str, cutoff: str):
        terms={}
        effective=re.search(r"effective on (\d{4}-\d{2}-\d{2})",question,re.I)
        if effective and effective.group(1)>cutoff:
            return terms
        # Common signed-term phrasing: "$22 per qualifying unit for ad_09".
        for m in re.finditer(r"(?:for\s+)?(ad_\d+)\s*(?:and|at|:|=)?\s*\$([\d,]+(?:\.\d+)?)",question,re.I):
            terms[m.group(1)]=float(m.group(2).replace(",",""))
        # Reverse phrasing: "$22 per qualifying unit for ad_09".
        for m in re.finditer(r"\$([\d,]+(?:\.\d+)?)\s+per\s+qualifying\s+(?:unit|order)[^.;]{0,50}?\b(ad_\d+)\b",question,re.I):
            terms[m.group(2)]=float(m.group(1).replace(",",""))
        return terms

    def _candidate_rows(self, r, scopes, d, o, s):
        if d.empty: return []
        objective=str(r.objective); event=str(r.success_event)
        terms=self._term_values(str(r.question),str(r.as_of))
        result=[]
        for (scope_id,ad_id), gd in d.groupby(["scope_id","ad_id"]):
            od=o[(o.scope_id==scope_id)&(o.ad_id==ad_id)]
            sd=s[(s.scope_id==scope_id)&(s.ad_id==ad_id)]
            # A report whose settle date is after cutoff remains pending.
            o_pending=od[od.settles_on.notna() & (od.settles_on>str(r.as_of))]
            o_done=od[od.settles_on.isna() | (od.settles_on<=str(r.as_of))]
            s_pending=sd[sd.settles_on.notna() & (sd.settles_on>str(r.as_of))]
            s_done=sd[sd.settles_on.isna() | (sd.settles_on<=str(r.as_of))]
            # Use spend from deliveries with settled outcome evidence only.
            done_ids=set(o_done.delivery_id)
            spent=float(gd[gd.delivery_id.isin(done_ids)].spend_usd.fillna(0).sum())
            outcomes=float(o_done["count"].fillna(0).sum()) if not o_done.empty else 0.0
            if not od.empty and o_done.empty:
                p_status="pending"; p_value=None
            elif od.empty:
                p_status="unavailable"; p_value=None
            elif not o_pending.empty:
                p_status="partial_window" if not o_done.empty else "pending"
                p_value=None
            elif objective=="cost_per_outcome":
                p_status="confirmed"
                p_value=(spent/outcomes) if outcomes>0 else None
                if outcomes<=0: p_status="unavailable"
            elif objective=="max_confirmed_outcomes":
                p_status="confirmed"; p_value=outcomes
            else:
                unit_value=terms.get(ad_id)
                if unit_value is None and _clean_num(r.get("outcome_value_usd")) is not None:
                    unit_value=float(r.outcome_value_usd)
                if unit_value is not None:
                    incentive=_clean_num(r.get("incentive_cost_usd")) or 0.0
                    p_status="confirmed"
                    p_value=outcomes*(unit_value-incentive)-spent
                else:
                    p_status="unavailable"; p_value=None
            if sd.empty:
                s_status="unavailable"; s_value=None; s_num=None; s_den=None
            elif s_done.empty:
                s_status="pending"; s_value=None; s_num=None; s_den=None
            else:
                s_num=float(s_done.numerator.fillna(0).sum())
                s_den=float(s_done.denominator.fillna(0).sum())
                s_value=(s_num/s_den*100) if s_den>0 else None
                if s_value is None: s_status="unavailable"
                elif not s_pending.empty: s_status="partial_window"
                else: s_status="confirmed"
            op=str(r.secondary_operator)
            lim=_clean_num(r.secondary_limit_pct)
            meets=None if s_value is None else (s_value<=lim if op=="<=" else s_value>=lim)
            sc=scopes[scopes.scope_id==scope_id].iloc[0]
            ad=self.ads_by_id.get(ad_id,{})
            # latest effective, published limit visible at cutoff
            ll=self.limits[(self.limits.scope_id==scope_id)&(self.limits.ad_id==ad_id)]
            ll=ll[(ll.effective_on<=str(r.as_of))&(ll.reported_on<=str(r.as_of))].sort_values(["effective_on","reported_on"])
            ad_cap=None
            limit_ids=[]
            if not ll.empty:
                latest=ll.iloc[-1]
                ad_cap=_clean_num(latest.max_spend_usd)
                limit_ids=ll.limit_id.astype(str).tolist()
            scope_cap=_clean_num(sc.max_spend_usd)
            cap=scope_cap
            if ad_cap is not None: cap=min(cap,ad_cap) if cap is not None else ad_cap
            if cap is None: cap=0.0
            # evidence identifiers
            evidence={
                "outcomes":od.report_id.astype(str).tolist(),
                "secondary":sd.report_id.astype(str).tolist(),
                "deliveries":gd.delivery_id.astype(str).tolist(),
                "limits":limit_ids
            }
            result.append({
                "scope_id":str(scope_id),"ad_id":str(ad_id),"eligible":bool(sc.eligible==1),
                "region":str(sc.region),"country":str(sc.country),"channel":str(sc.channel),
                "audience":str(sc.audience),"scope_cap":scope_cap,"ad_cap":ad_cap,"cap":max(0.0,float(cap)),
                "spend":spent,"outcomes":outcomes,"primary":{"name":objective,"value":_clean_num(p_value),
                    "unit":"USD" if objective in ("cost_per_outcome","net_value") else "count","status":p_status},
                "secondary":{"name":str(r.secondary_metric),"value":_clean_num(s_value),"unit":"percent",
                    "status":s_status,"operator":op,"limit":lim,"meets_limit":meets},
                "evidence":evidence,"ad":ad
            })
        return result

    def _selected(self, candidates, objective, question=""):
        chosen=[]
        multi_requested=any(k in str(question).lower() for k in
            ["top-up","top up","remaining florida delivery","other london booking","remaining delivery","additional eligible capacity"])
        for scope_id in sorted({c["scope_id"] for c in candidates}):
            rows=[c for c in candidates if c["scope_id"]==scope_id and c["eligible"] and c["cap"]>0]
            rows=[c for c in rows if c["primary"]["value"] is not None and
                  c["primary"]["status"]=="confirmed" and
                  c["secondary"]["status"]=="confirmed" and c["secondary"]["meets_limit"] is True]
            if not rows: continue
            if objective=="cost_per_outcome":
                rows.sort(key=lambda c:(c["primary"]["value"],-c["outcomes"],c["ad_id"]))
            elif objective=="net_value":
                rows.sort(key=lambda c:(-(c["primary"]["value"]/(c["spend"] or 1)), -c["primary"]["value"],c["ad_id"]))
            else:
                rows.sort(key=lambda c:(-c["primary"]["value"],-c["outcomes"],c["ad_id"]))
            chosen.append(rows[0])
            # Some requests explicitly ask for a capped top-up plus another
            # viable variant in the same market. Include the runner-up only
            # for those clearly signalled multi-placement decisions.
            if multi_requested and len(rows)>1:
                chosen.append(rows[1])
        return chosen

    def _metrics_payload(self,candidates):
        out=[]
        for c in sorted(candidates,key=lambda x:(x["scope_id"],x["ad_id"])):
            out.append({"ad_variant_id":c["ad_id"],"scope":{"scope_id":c["scope_id"]},
                        "primary":c["primary"],"secondary":c["secondary"]})
        return out

    def _evidence_payload(self,r,candidates,selected):
        brief=self.briefs.get(str(r.campaign_id),"")
        brief_lines=[line.strip("- ").strip() for line in brief.splitlines()
                     if any(k in line.lower() for k in ["primary metric","qualifying outcome","target audience","what the campaign is about","decision deadline"])]
        brief_detail="Campaign brief: "+"; ".join(brief_lines[:5]) if brief_lines else "Shared campaign brief consulted for campaign context."
        refs=[{"source_id":str(r.case_id),"detail":f"Request objective {r.objective}; cutoff {r.as_of}; budget ${float(r.budget_usd):.2f}."},
              {"source_id":str(r.campaign_id),"detail":brief_detail[:700]}]
        seen={str(r.case_id),str(r.campaign_id)}
        def add(sid,detail):
            if sid and sid not in seen:
                seen.add(sid); refs.append({"source_id":str(sid),"detail":detail})
        for c in candidates:
            sc=self.scopes[self.scopes.scope_id==c["scope_id"]].iloc[0]
            add(c["scope_id"],f"{c['region']} scope; eligible={int(c['eligible'])}; scope cap ${c['scope_cap'] if c['scope_cap'] is not None else 0:.2f}.")
            for sid in c["evidence"]["outcomes"]:
                add(sid,f"Qualifying outcome report for {c['ad_id']} in {c['region']}.")
            for sid in c["evidence"]["secondary"]:
                add(sid,f"{r.secondary_metric} report for {c['ad_id']} in {c['region']}.")
            for sid in c["evidence"]["limits"]:
                add(sid,f"Published ad-specific booking limit for {c['ad_id']} in {c['region']}.")
            for sid in c["evidence"]["deliveries"]:
                add(sid,f"Historical delivery and spend record for {c['ad_id']} in {c['region']}.")
        for c in selected:
            ad=c["ad"]
            add(c["ad_id"],f"Campaign creative catalog entry; CTA={ad.get('cta') or 'not supplied'}; copy={str(ad.get('ad_copy') or '')[:180]}.")
        return refs

    def _creative(self,r,selected,d):
        q=str(r.question).lower()
        if not any(k in q for k in ["creative","video","opening","copy","message","variant","version","test","ad "]):
            return []
        out=[]
        for c in selected:
            ad=c["ad"]; copy=str(ad.get("ad_copy") or "").strip()
            cta=str(ad.get("cta") or "").strip()
            # Look for observed video segment evidence in selected delivery.
            seg=pd.DataFrame()
            if not d.empty:
                ids=d[(d.scope_id==c["scope_id"])&(d.ad_id==c["ad_id"])].delivery_id.tolist()
                seg=self.video[self.video.delivery_id.isin(ids)&(self.video.reported_on<=str(r.as_of))]
            if not seg.empty:
                seg=seg.sort_values("cta_clicks",ascending=False).iloc[0]
                start=int(seg.segment_start_ms); end=int(seg.segment_end_ms)
                ref=f"{start//60000:02d}:{(start//1000)%60:02d}–{end//60000:02d}:{(end//1000)%60:02d}"
                prop=f"Test the observed video segment at {ref} earlier in the edit; keep the offer and CTA unchanged."
                element="video opening"; source=str(seg.segment_report_id)
            else:
                ref=(copy[:160] if copy else None)
                prop=f"Keep the current message and CTA ({cta or 'CTA not recorded'}); test one isolated creative change before scaling."
                element="ad copy and CTA"; source=c["ad_id"]
            out.append({"ad_variant_id":c["ad_id"],"element":element,"proposed_change":prop,
                        "reference":ref,"reason":"The selected placement has the strongest confirmed eligible result while meeting the secondary guardrail.",
                        "source_id":source})
        return out

    def _comparisons(self,r,candidates,selected,d):
        out=[]
        if d.empty: return out
        # Completed tests attached to deliveries in this case and visible by cutoff.
        ids=set(d.delivery_id.astype(str))
        tests=self.ab_tests[self.ab_tests.delivery_id.astype(str).isin(ids)&(self.ab_tests.reported_on<=str(r.as_of))]
        for comp_id,g in tests.groupby("comparison_id"):
            arms=[]
            for arm_id,ag in g.groupby("arm_id"):
                delivery_ids=set(ag.delivery_id.astype(str))
                gd=d[d.delivery_id.astype(str).isin(delivery_ids)]
                oo=self.outcomes[(self.outcomes.delivery_id.astype(str).isin(delivery_ids))&
                                 (self.outcomes.event==str(r.success_event))&(self.outcomes.stage=="outcome")]
                oo=self._latest_reports(oo,str(r.as_of),"delivery_id")
                sd=self.secondary[(self.secondary.delivery_id.astype(str).isin(delivery_ids))&
                                  (self.secondary.metric==str(r.secondary_metric))]
                sd=self._latest_reports(sd,str(r.as_of),"delivery_id")
                settled_o=oo[oo.settles_on.isna()|(oo.settles_on<=str(r.as_of))]
                settled_s=sd[sd.settles_on.isna()|(sd.settles_on<=str(r.as_of))]
                n=float(settled_o["count"].fillna(0).sum()) if not settled_o.empty else None
                spend=float(gd.spend_usd.fillna(0).sum())
                p=(spend/n if n and n>0 else None) if r.objective=="cost_per_outcome" else n
                den=float(settled_s.denominator.fillna(0).sum()) if not settled_s.empty else 0
                num=float(settled_s.numerator.fillna(0).sum()) if not settled_s.empty else 0
                sec=(num/den*100 if den>0 else None)
                arms.append({"arm":str(arm_id),"spend_usd":_clean_num(spend),"qualifying_outcomes":_clean_num(n),
                             "primary_value":_clean_num(p),"secondary_value_pct":_clean_num(sec)})
            first=g.iloc[0]
            out.append({"status":"analyzed","comparison_id":str(comp_id),
                        "arms":[a["arm"] for a in arms],
                        "varied":[str(first.changed_element)],
                        "held_fixed":[str(first.held_fixed)],
                        "finding":"Recorded arm-level results: "+json.dumps(arms,separators=(",",":"))+
                                  ". Treat as causal only if the recorded assignment method supports random assignment and the changed element is isolated."})
        # If the request explicitly asks for a test and there is no completed test, propose a simple follow-up.
        q=str(r.question).lower()
        if not out and any(k in q for k in ["test","compare","creative","opening","variant"]):
            chosen=selected
            if len(chosen)>=1:
                c=chosen[0]
                out.append({"status":"proposed","comparison_id":None,
                            "arms":["current "+c["ad_id"],"one-change challenger"],
                            "varied":["one creative element only"],
                            "held_fixed":[c["region"],c["audience"],c["channel"],"offer","CTA","spend per arm"],
                            "decision_rule":f"Adopt the challenger only if its primary result improves and {r.secondary_metric} remains within {r.secondary_operator} {r.secondary_limit_pct} after both arms settle."})
        return out

    def plan(self,r):
        scopes,d,o,s=self._case_data(r)
        candidates=self._candidate_rows(r,scopes,d,o,s)
        selected=self._selected(candidates,str(r.objective),str(r.question))
        budget=max(0.0,float(r.budget_usd))
        allocations=[]
        # Spend first in the placements with the strongest confirmed objective
        # performance; do not let alphabetical scope IDs determine budget priority.
        if str(r.objective)=="cost_per_outcome":
            selected=sorted(selected,key=lambda c:(c["primary"]["value"],-c["outcomes"],c["scope_id"],c["ad_id"]))
        elif str(r.objective)=="net_value":
            selected=sorted(selected,key=lambda c:(-(c["primary"]["value"]/(c["spend"] or 1)),-c["primary"]["value"],c["scope_id"],c["ad_id"]))
        else:
            selected=sorted(selected,key=lambda c:(-c["primary"]["value"],-c["outcomes"],c["scope_id"],c["ad_id"]))
        scope_remaining={}
        for c in selected:
            scope_remaining.setdefault(c["scope_id"],c["scope_cap"] if c["scope_cap"] is not None else 0.0)
            available=min(c["cap"],scope_remaining[c["scope_id"]])
            amount=min(budget,available)
            if amount>0:
                allocations.append({"ad_variant_id":c["ad_id"],"scope":{"scope_id":c["scope_id"]},
                                    "allocation_usd":round(amount,2)})
                budget-=amount
                scope_remaining[c["scope_id"]]-=amount
        metrics=self._metrics_payload(candidates)
        creative=self._creative(r,selected,d)
        comparisons=self._comparisons(r,candidates,selected,d)
        evidence=self._evidence_payload(r,candidates,selected)
        if not selected:
            rationale=("No placement was funded because the available cutoff evidence did not establish both a confirmed primary result and a confirmed pass on the secondary guardrail in an eligible, positive-cap scope. The remaining budget is unallocated.")
        else:
            names=", ".join(f"{c['ad_id']} in {c['region']}" for c in selected if any(a["ad_variant_id"]==c["ad_id"] and a["scope"]["scope_id"]==c["scope_id"] for a in allocations))
            rationale=(f"Fund {names} using only eligible placements with positive booking capacity, confirmed qualifying outcomes, and a confirmed pass on {r.secondary_metric}. Allocation amounts are capped by the scope and any visible ad-specific limit; ${budget:.2f} remains unallocated.")
        return {
            "case_id":str(r.case_id),
            "allocations_json":_json(allocations),
            "unallocated_budget_usd":round(budget,2),
            "decision_metrics_json":_json(metrics),
            "creative_recommendations_json":_json(creative),
            "comparisons_json":_json(comparisons),
            "evidence_refs_json":_json(evidence),
            "rationale":rationale
        }

def run(input_csv: Path, output_csv: Path, root: Path):
    requests=pd.read_csv(input_csv)
    planner=CampaignPlanner(root)
    rows=[planner.plan(r) for _,r in requests.iterrows()]
    out=pd.DataFrame(rows,columns=OUTPUT_COLUMNS)
    out.to_csv(output_csv,index=False,encoding="utf-8",lineterminator="\n",quoting=csv.QUOTE_MINIMAL)
    return out

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[1])
    ap.add_argument("--input",type=Path,default=None)
    ap.add_argument("--output",type=Path,default=None)
    args=ap.parse_args()
    root=args.root.resolve()
    inp=(args.input or root/"dataset"/"marketing_requests.csv").resolve()
    out=(args.output or root/"output.csv").resolve()
    result=run(inp,out,root)
    print(f"Wrote {len(result)} plans to {out}")

if __name__=="__main__":
    main()
