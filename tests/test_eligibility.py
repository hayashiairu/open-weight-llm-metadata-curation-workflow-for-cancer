import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from modules.classification_config import load_classification
from modules.llm.json_to_tsv import convert
from modules.llm.llm_client import LLMClient
from modules.llm.prompt_config import get_prompts
from modules.llm.prompt_template import create_prompt_from_yaml
from modules.llm.vote import aggregate_votes, derive_eligibility_decision


CONDITIONS_PASS = {
    "condition1_primary_material": {"status": "PASS", "evidence": "primary tissue"},
    "condition2_no_nonsurgical_treatment": {"status": "PASS", "evidence": "none documented"},
    "condition3_tumor_and_normal": {"status": "PASS", "evidence": "tumor and normal"},
    "condition4_same_patient_pair": {"status": "PASS", "evidence": "paired"},
}


def assessment(**overrides):
    value = {
        **CONDITIONS_PASS,
        "tumor_sample_id": "SRS_T",
        "normal_sample_id": "SRS_N",
        "patient_id": "P1",
        "pairing_evidence": "SRS_T and SRS_N are paired for P1",
        "decision": "ACCEPTED",
    }
    value.update(overrides)
    return value


def payload(item, flag=1, score=0.95):
    return {
        "Accession": "PRJ1",
        "is_rnaseq": 1,
        "species_flags": {"homo_sapiens": 1},
        "treatment_flags": {"gastric_cancer": flag},
        "treatment_scores": {"gastric_cancer": score},
        "eligibility_assessments": {"gastric_cancer": item},
    }


CLASSIFICATION = {
    "organisms": [{"slug": "homo_sapiens", "name": "Homo sapiens"}],
    "categories": [{
        "slug": "gastric_cancer",
        "label": "gastric cancer",
        "synonyms": ["gastric cancer"],
    }],
}


class EligibilityDecisionTests(unittest.TestCase):
    def test_all_pass_with_pair_is_accepted(self):
        self.assertEqual(derive_eligibility_decision(assessment()), "ACCEPTED")

    def test_fail_is_rejected(self):
        condition = {"status": "FAIL", "evidence": "CAF is not malignant tumor"}
        self.assertEqual(
            derive_eligibility_decision(
                assessment(condition3_tumor_and_normal=condition)
            ),
            "REJECTED",
        )

    def test_unknown_is_review(self):
        condition = {"status": "UNKNOWN", "evidence": "pairing unclear"}
        self.assertEqual(
            derive_eligibility_decision(
                assessment(condition4_same_patient_pair=condition)
            ),
            "REVIEW",
        )

    def test_all_pass_without_auditable_pair_is_review(self):
        self.assertEqual(
            derive_eligibility_decision(assessment(pairing_evidence="")),
            "REVIEW",
        )

    def test_vote_overrides_inconsistent_legacy_flag(self):
        failed = assessment(
            condition3_tumor_and_normal={
                "status": "FAIL",
                "evidence": "only tumor stroma is present",
            },
            decision="ACCEPTED",
        )
        result, summary = aggregate_votes(
            "PRJ1", [payload(failed, flag=1, score=0.95)], CLASSIFICATION, 1
        )
        self.assertEqual(result["eligibility_assessments"]["gastric_cancer"]["decision"], "REJECTED")
        self.assertEqual(result["treatment_flags"]["gastric_cancer"], 0)
        self.assertEqual(result["treatment_scores"]["gastric_cancer"], 0.05)
        self.assertEqual(summary["eligibility"]["gastric_cancer"]["decision"], "REJECTED")

    def test_legacy_payload_remains_supported(self):
        legacy = payload(assessment())
        legacy.pop("eligibility_assessments")
        result, _ = aggregate_votes("PRJ1", [legacy], CLASSIFICATION, 1)
        self.assertNotIn("eligibility_assessments", result)
        self.assertEqual(result["treatment_flags"]["gastric_cancer"], 1)

    def test_structured_schema_requires_eligibility_assessment(self):
        client = LLMClient.__new__(LLMClient)
        client.classification = CLASSIFICATION
        schema = client._build_json_schema()["schema"]
        self.assertIn("eligibility_assessments", schema["required"])
        assessment_schema = schema["properties"]["eligibility_assessments"]
        self.assertIn("gastric_cancer", assessment_schema["required"])

    def test_prompt_contains_dynamic_assessment_outline(self):
        prompt = create_prompt_from_yaml(
            accession="PRJ1",
            project={"project_id": "PRJ1", "study_title": "gastric cancer"},
            samples=[{
                "key": "SRS_T",
                "species": "Homo sapiens",
                "strategy": "RNA-Seq",
                "title": "tumor P1",
            }],
            classification=CLASSIFICATION,
            template=get_prompts("step6")["template"],
        )
        self.assertIn('"eligibility_assessments"', prompt)
        self.assertIn('"condition4_same_patient_pair"', prompt)
        self.assertIn('"tumor_sample_id"', prompt)
        self.assertIn("Every candidate Tumor and Normal sample must itself be an RNA-seq sample", prompt)

    def test_json_to_tsv_exports_assessment_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_dir = Path(tmp) / "json"
            json_dir.mkdir()
            item = payload(assessment())
            (json_dir / "PRJ1.json").write_text(json.dumps(item), encoding="utf-8")
            output = Path(tmp) / "results.tsv"
            convert(str(json_dir), str(output), CLASSIFICATION)
            with output.open(encoding="utf-8", newline="") as fh:
                row = next(csv.DictReader(fh, delimiter="\t"))
            self.assertEqual(
                row["eligibility.gastric_cancer.condition3_status"], "PASS"
            )
            self.assertEqual(
                row["eligibility.gastric_cancer.decision"], "ACCEPTED"
            )

    def test_step7_uses_structured_conditions_over_legacy_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_base = Path(tmp)
            json_dir = out_base / "json"
            json_dir.mkdir()
            repo_root = Path(__file__).resolve().parents[1]
            with (repo_root / "config.yaml").open(encoding="utf-8") as fh:
                configured = load_classification((yaml.safe_load(fh) or {}).get("search") or {})
            slug = configured["categories"][0]["slug"]
            failed = assessment(
                condition3_tumor_and_normal={
                    "status": "FAIL",
                    "evidence": "CAF/NAF only",
                },
                decision="ACCEPTED",
            )
            item = payload(failed, flag=1, score=0.95)
            item["treatment_flags"] = {slug: 1}
            item["treatment_scores"] = {slug: 0.95}
            item["eligibility_assessments"] = {slug: failed}
            (json_dir / "PRJ1.json").write_text(
                json.dumps(item),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["WF_OUT_BASE"] = str(out_base)
            subprocess.run(
                [sys.executable, "steps/step7_extract_category_ids.py"],
                cwd=repo_root,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            rejected = (
                out_base
                / slug
                / f"{slug}_rejected_ids.txt"
            ).read_text(encoding="utf-8")
            self.assertEqual(rejected.strip(), "PRJ1")
            validation = (
                out_base / "logs" / "step7_eligibility_validation.tsv"
            ).read_text(encoding="utf-8")
            self.assertIn("REJECTED", validation)

    def test_step7_rejects_rnaseq_tumor_paired_with_wgs_normal(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_base = Path(tmp)
            json_dir = out_base / "json"
            yaml_dir = out_base / "yaml_integrate"
            json_dir.mkdir()
            yaml_dir.mkdir()
            repo_root = Path(__file__).resolve().parents[1]
            with (repo_root / "config.yaml").open(encoding="utf-8") as fh:
                configured = load_classification((yaml.safe_load(fh) or {}).get("search") or {})
            slug = configured["categories"][0]["slug"]
            item = payload(assessment())
            item["treatment_flags"] = {slug: 1}
            item["treatment_scores"] = {slug: 0.95}
            item["eligibility_assessments"] = {slug: assessment()}
            (json_dir / "PRJ1.json").write_text(json.dumps(item), encoding="utf-8")
            valid_item = payload(assessment())
            valid_item["Accession"] = "PRJ2"
            valid_item["treatment_flags"] = {slug: 1}
            valid_item["treatment_scores"] = {slug: 0.95}
            valid_item["eligibility_assessments"] = {slug: assessment()}
            (json_dir / "PRJ2.json").write_text(
                json.dumps(valid_item), encoding="utf-8"
            )
            (yaml_dir / "PRJ1_integrate.yaml").write_text(
                "samples:\n"
                "  - key: SRS_T\n"
                "    strategy: RNA-Seq\n"
                "  - key: SRS_N\n"
                "    strategy: WGS\n",
                encoding="utf-8",
            )
            (yaml_dir / "PRJ2_integrate.yaml").write_text(
                "samples:\n"
                "  - key: SRS_T\n"
                "    strategy: RNA-Seq\n"
                "  - key: SRS_N\n"
                "    strategy: RNA-Seq\n",
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["WF_OUT_BASE"] = str(out_base)
            subprocess.run(
                [sys.executable, "steps/step7_extract_category_ids.py"],
                cwd=repo_root,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            rejected = (
                out_base / slug / f"{slug}_rejected_ids.txt"
            ).read_text(encoding="utf-8")
            self.assertEqual(rejected.strip(), "PRJ1")
            accepted = (
                out_base / slug / f"{slug}_accepted_ids.txt"
            ).read_text(encoding="utf-8")
            self.assertEqual(accepted.strip(), "PRJ2")
            validation = (
                out_base / "logs" / "step7_eligibility_validation.tsv"
            ).read_text(encoding="utf-8")
            self.assertIn("normal_non_rnaseq:WGS", validation)


if __name__ == "__main__":
    unittest.main()
