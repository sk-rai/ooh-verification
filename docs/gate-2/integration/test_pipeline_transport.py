import json
import unittest

from pipeline_transport import (
    MAX_GENERATION, WireError, evaluator_id, negotiated_capabilities,
    parse_submission, require_same_attempt, wire_id,
)

OWNER = "10000000-0000-4000-8000-000000000001"
ITEM = "a0000000-0000-4000-8000-000000000002"


class PipelineTransportTest(unittest.TestCase):
    def payload(self):
        return dict(profile="tc-inspection-semantics-v1", rule_version=1,
                    owner_client_id=OWNER, assignment_id=OWNER, generation=1,
                    document_instance_id=OWNER, expected_revision=0,
                    submit_key="attempt-1", answers={"document": {}, "items": {ITEM: {}}},
                    evidence=[])

    def test_exact_bytes_and_whitespace(self):
        body = json.dumps(self.payload()).encode()
        first = parse_submission(body)
        require_same_attempt(parse_submission(body), first.digest)
        with self.assertRaisesRegex(WireError, "IDEMPOTENCY_PAYLOAD_MISMATCH") as failure:
            require_same_attempt(parse_submission(body + b"\n"), first.digest)
        self.assertEqual(failure.exception.status, 409)

    def test_generation_ceiling(self):
        self.assertEqual(parse_submission(json.dumps(
            self.payload() | {"generation": MAX_GENERATION}).encode()).request.generation,
            MAX_GENERATION)
        for invalid in (MAX_GENERATION + 1, 1.0, True, 0):
            with self.assertRaisesRegex(WireError, "INVALID_REQUEST"):
                parse_submission(json.dumps(self.payload() | {"generation": invalid}).encode())

    def test_uuid_mapping(self):
        for value in (OWNER, ITEM):
            self.assertEqual(wire_id(evaluator_id(value)), value)
        with self.assertRaises(ValueError):
            evaluator_id(ITEM.upper())

    def test_invalid_json(self):
        for body in (b'{"x":1,"x":2}', b'{"x":NaN}', b'["\\ud800"]', bytes([255])):
            with self.assertRaisesRegex(WireError, "INVALID_JSON") as failure:
                parse_submission(body)
            self.assertEqual(failure.exception.status, 400)

    def test_capability_negotiation(self):
        negotiated_capabilities(["repeat-same-item"], ["unknown", "repeat-same-item"])
        with self.assertRaisesRegex(WireError, "INVALID_REQUEST"):
            negotiated_capabilities([], ["unknown", "unknown"])
        with self.assertRaisesRegex(WireError, "UNSUPPORTED_CAPABILITY") as failure:
            negotiated_capabilities(["fixed-scale-decimal", "conditional-photo"], ["unknown"])
        self.assertEqual(failure.exception.detail["missing_capabilities"],
                         ["fixed-scale-decimal", "conditional-photo"])


if __name__ == "__main__":
    unittest.main()
