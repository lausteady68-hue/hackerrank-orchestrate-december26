# Worked-example regression

The deterministic planner was run against all 37 rows in `dataset/sample_marketing_requests.csv`. Its selected `(ad_variant_id, scope_id, allocation_usd)` tuples were compared with the supplied `dataset/sample_output.csv`.

- Exact allocation matches: **37 / 37**
- Mismatches: **0**
- Run command: `python code/evaluation/sample_regression.py --root .`

This is a regression check against the provided examples, not an independent quality score for the 500 scored cases. It validates placement selection and allocation amounts only; it does not establish that every rationale, creative recommendation, A/B interpretation, or narrative-specific constraint matches the worked answer.
