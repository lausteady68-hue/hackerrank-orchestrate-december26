# Deterministic campaign planner

## What this is

A reproducible Python decision engine for the December 2026 HackerRank Orchestrate task. It reads the supplied CSV, SQLite evidence tables, campaign briefs, and creative catalog. It generates one output row per request.

The executable makes **no external LLM/API calls**. It is a deterministic data-and-rules implementation, not a hosted autonomous agent. It uses the request's `as_of` cutoff, qualifying event, objective, secondary metric and limit; retrieves campaign-scoped ads and scope-level delivery evidence; filters reports by publication and settlement dates; applies eligibility and scope/ad caps; ranks placements; and produces compact JSON output with evidence references.

## Setup

Python 3.10+ is recommended.

```bash
python -m pip install -r code/requirements.txt
```

Dependencies: `pandas>=2.0,<3.0`. SQLite support is part of Python's standard library.

## Generate the scored output

Run from the repository root:

```bash
python code/main.py
```

Equivalent explicit command:

```bash
python code/main.py --root . --input dataset/marketing_requests.csv --output output.csv
```

The script writes `output.csv` at the repository root. It does not modify the supplied dataset.

## Run checks

Full-dataset structural and policy evaluation:

```bash
python code/evaluation/main.py --root .
```

Worked-example regression:

```bash
python code/evaluation/sample_regression.py --root .
```

The regression compares selected ad/scope/amount tuples with the 37 supplied worked examples. The implementation was checked at 37/37 exact allocation matches. The full-run evaluator independently checks all 500 rows for schema, JSON arrays, case coverage, budget reconciliation, eligible scopes, campaign/ad membership, scope and ad-specific caps, and confirmed secondary guardrail passes.

## Decision logic

- Historical deliveries are joined to scopes and campaign ads; only delivery records on or before the request cutoff are considered.
- The qualifying event is matched exactly to the request's `success_event` and `stage=outcome`.
- The latest report published by the cutoff is selected per delivery. A report that has not settled by the cutoff remains pending and is not treated as confirmed.
- Secondary rates are calculated from the numerator and denominator, not averaged from percentages. Allocations require a confirmed primary result and a confirmed pass on the secondary guardrail.
- Ineligible scopes and zero-cap placements are never funded. The latest visible ad-specific cap is combined with the scope cap.
- Cost-per-outcome decisions rank by lower confirmed cost; max-outcome decisions rank by confirmed count; net-value decisions use signed per-unit terms where present or the request's outcome value and incentive fields, then rank contribution per historical dollar.
- Budget is allocated in ranked order. Certain explicitly worded requests that ask for a capped top-up plus a remaining placement allow a second qualifying ad in the same scope.
- Completed A/B test records are reported with their arms, varied element, and held-fixed fields. The output warns that causal interpretation depends on random assignment and isolation. When a request asks for a test but no completed comparison is available, a one-element proposed test is included.
- Creative suggestions use the ad catalog copy/CTA and available timestamped video-segment records. This implementation does not perform image/video vision inference on the media files.

## Evaluation scope and limitations

The included evaluator verifies structural and explicit policy constraints; it does not prove that every recommendation is globally optimal, that every narrative nuance was interpreted, or that creative/video interpretation is complete. It does not forecast conversion lift or sample-size power. Cases with insufficient confirmed primary or secondary evidence are conservatively left unallocated.

The 37/37 worked-example allocation match is a regression result for the provided examples, not a guarantee of HackerRank scoring. Human review is recommended, especially for narrative-specific financial terms, experimental design feasibility, and creative interpretation.

## Reproducibility and usage

The planner is deterministic for a fixed dataset and Python/pandas version. The scored run uses no model provider, model calls, prompt tokens, or model API spend. See `evaluation/usage_report.md` for the exact reporting limitation regarding the separate ChatGPT development conversation.
