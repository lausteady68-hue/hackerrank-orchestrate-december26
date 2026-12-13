import json
import sys
import tempfile
import unittest
from pathlib import Path
import pandas as pd

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"code"))
from main import run, OUTPUT_COLUMNS

class PipelineTests(unittest.TestCase):
    def test_full_output_contract(self):
        out=pd.read_csv(ROOT/"output.csv",dtype={"case_id":str})
        req=pd.read_csv(ROOT/"dataset"/"marketing_requests.csv",dtype={"case_id":str})
        self.assertEqual(list(out.columns),OUTPUT_COLUMNS)
        self.assertEqual(len(out),500)
        self.assertEqual(set(out.case_id),set(req.case_id))
        for _,row in out.iterrows():
            self.assertAlmostEqual(float(row.unallocated_budget_usd)+sum(
                float(x["allocation_usd"]) for x in json.loads(row.allocations_json)),
                float(req.loc[req.case_id==row.case_id,"budget_usd"].iloc[0]), places=2)
            for col in ["allocations_json","decision_metrics_json","creative_recommendations_json",
                        "comparisons_json","evidence_refs_json"]:
                self.assertIsInstance(json.loads(row[col]),list)

    def test_37_worked_example_allocation_regression(self):
        with tempfile.TemporaryDirectory() as td:
            generated=run(ROOT/"dataset"/"sample_marketing_requests.csv",Path(td)/"sample.csv",ROOT)
        expected=pd.read_csv(ROOT/"dataset"/"sample_output.csv",dtype={"case_id":str})
        def extract(df):
            result={}
            for _,r in df.iterrows():
                result[r.case_id]=sorted((x["ad_variant_id"],x["scope"]["scope_id"],
                    round(float(x["allocation_usd"]),2)) for x in json.loads(r.allocations_json))
            return result
        self.assertEqual(extract(generated),extract(expected))

if __name__=="__main__": unittest.main()
