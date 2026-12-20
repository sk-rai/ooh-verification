import json
from pathlib import Path
import unittest
from uuid import NAMESPACE_URL, uuid5

from pipeline_evidence import PACKAGE_UUIDS, evaluate_submission
from pipeline_transport import Submission


def uid(name):
    return str(uuid5(NAMESPACE_URL, name))


class PipelineEvidenceTest(unittest.TestCase):
    def setUp(self):
        fixture = Path(__file__).resolve().parents[1] / "fixtures/v1/pipeline-measurements.json"
        source = json.loads(fixture.read_text(encoding="utf-8"))["package"]
        self.a, self.b = source["repeat_items"] = [uid("a"), uid("b")]
        self.package = source | {name: uid(source[name]) for name in PACKAGE_UUIDS}
        self.evidence_id, self.receipt_id = uid("evidence"), uid("receipt")
        self.receipt = {
            key: self.package[key] for key in (*PACKAGE_UUIDS[:-1], "generation", "vendor_id")
        } | {
            "repeat_item_id": self.b, "field_id": "result", "slot_id": "photo",
            "evidence_id": self.evidence_id, "receipt_id": self.receipt_id, "eligible": True,
        }

    def evaluate(self, offered, recorded=None, result="FAIL"):
        request = Submission.model_validate({
            **{k: self.package[k] for k in ("owner_client_id", "assignment_id",
                                          "generation", "document_instance_id")},
            "profile": "tc-inspection-semantics-v1", "rule_version": 1,
            "expected_revision": 0, "submit_key": "pipeline",
            "answers": {"document": {}, "items": {
                self.a: {"result": "PASS", "measurement": {"value": "2.50", "scale": 2, "unit": "mm"}},
                self.b: {"result": result, "measurement": {"value": "3.75", "scale": 2, "unit": "mm"},
                         "severity": "minor", "explanation": "Synthetic N/A"},
            }},
            "evidence": offered,
        })
        return evaluate_submission(self.package, request, recorded or {})

    def offer(self, item, field="result"):
        return {"repeat_item_id": item, "field_id": field,
                "slot_id": "photo", "evidence_id": self.evidence_id}

    def errors(self, result):
        return [(e["code"], e["repeat_item_id"], e["receipt_id"]) for e in result["errors"]]

    def test_missing_receipt_and_wrong_field(self):
        lookup = {self.evidence_id: self.receipt}
        for result, receipt_id in (
            (self.evaluate([self.offer(self.b)]), None),
            (self.evaluate([self.offer(self.b, "measurement")], lookup), self.receipt_id),
        ):
            self.assertFalse(result["can_submit"])
            self.assertEqual(self.errors(result), [
                ("EVIDENCE_TARGET_MISMATCH", self.b, receipt_id),
                ("REQUIRED_EVIDENCE_MISSING", self.b, None),
            ])
            self.assertEqual(result["evidence_bindings"], [])

    def test_conflicting_identity_on_active_and_hidden_claims(self):
        lookup = {self.evidence_id: self.receipt}
        for offered in ([self.offer(self.a), self.offer(self.b)], [self.offer(self.b), self.offer(self.a)]):
            result = self.evaluate(offered, lookup)
            self.assertEqual(self.errors(result), [
                ("EVIDENCE_CONFLICT", self.a, self.receipt_id),
                ("EVIDENCE_CONFLICT", self.b, self.receipt_id),
                ("REQUIRED_EVIDENCE_MISSING", self.b, None),
            ])

    def test_exact_binding_and_hidden_projection(self):
        lookup = {self.evidence_id: self.receipt}
        active = self.evaluate([self.offer(self.b)], lookup)
        self.assertTrue(active["can_submit"])
        self.assertEqual(active["evidence_bindings"], [{k: v for k, v in self.receipt.items() if k != "eligible"}])
        inactive = self.evaluate([self.offer(self.b)], lookup, result="NA")
        self.assertTrue(inactive["can_submit"])
        self.assertEqual(inactive["evidence_bindings"], [])
        self.assertEqual(inactive["submission_projection"]["items"][1]["answers"],
                         {"result": "NA", "explanation": "Synthetic N/A"})

    def test_digit_leading_vendor_exact_binding(self):
        self.package["vendor_id"] = self.receipt["vendor_id"] = "9BIZMV"
        active = self.evaluate([self.offer(self.b)], {self.evidence_id: self.receipt})
        self.assertTrue(active["can_submit"])
        self.assertEqual(active["evidence_bindings"][0]["vendor_id"], "9BIZMV")
        mismatched = self.receipt | {"vendor_id": "ABIZMV"}
        self.assertFalse(self.evaluate([self.offer(self.b)], {self.evidence_id: mismatched})["can_submit"])
