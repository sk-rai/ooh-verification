"""Gate 2 pipeline transport validation and exact-byte replay identity."""

from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

PROFILE = "tc-inspection-semantics-v1"
MAX_GENERATION = 9007199254740991
MAX_REQUEST_BYTES = 256 * 1024
IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
VENDOR_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


class WireError(ValueError):
    def __init__(self, status: int, code: str, **details):
        super().__init__(code)
        self.status = status
        self.detail = {"code": code, **details}


def uuid_text(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("Expected canonical lowercase UUID")
    return value


def evaluator_id(value: str) -> str:
    return "u_" + uuid_text(value)


def wire_id(value: str) -> str:
    if not value.startswith("u_"):
        raise ValueError("Expected an evaluator UUID")
    return uuid_text(value[2:])


def negotiated_capabilities(required: list[str], offered: list[str]) -> None:
    if len(set(offered)) != len(offered) or any(not IDENTIFIER.fullmatch(x) for x in offered):
        raise WireError(422, "INVALID_REQUEST")
    missing = [capability for capability in required if capability not in offered]
    if missing:
        raise WireError(409, "UNSUPPORTED_CAPABILITY", missing_capabilities=missing)


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class EvidenceReference(WireModel):
    repeat_item_id: str
    field_id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    slot_id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    evidence_id: str

    _uuid_fields = field_validator("repeat_item_id", "evidence_id")(uuid_text)


class Answers(WireModel):
    document: dict[str, object]
    items: dict[str, dict[str, object]]

    @field_validator("items")
    @classmethod
    def validate_item_ids(cls, items):
        for item in items:
            uuid_text(item)
        return items


class Submission(WireModel):
    profile: Literal["tc-inspection-semantics-v1"]
    rule_version: int = Field(strict=True, ge=1, le=1)
    owner_client_id: str
    assignment_id: str
    generation: int = Field(ge=1, le=MAX_GENERATION)
    document_instance_id: str
    expected_revision: int = Field(ge=0)
    submit_key: str = Field(min_length=1, max_length=128)
    answers: Answers
    evidence: list[EvidenceReference] = Field(max_length=64)

    _uuid_fields = field_validator(
        "owner_client_id", "assignment_id", "document_instance_id"
    )(uuid_text)


class SubmissionDocument(WireModel):
    document_instance_id: str
    rule_version: int = Field(ge=1, le=1)
    answers: Answers
    evidence: list[EvidenceReference] = Field(max_length=64)

    _uuid_fields = field_validator("document_instance_id")(uuid_text)


class MultiDocumentSubmission(WireModel):
    profile: Literal["tc-inspection-semantics-v1"]
    owner_client_id: str
    assignment_id: str
    generation: int = Field(ge=1, le=MAX_GENERATION)
    expected_revision: int = Field(ge=0)
    submit_key: str = Field(min_length=1, max_length=128)
    documents: list[SubmissionDocument] = Field(min_length=2, max_length=2)

    _uuid_fields = field_validator("owner_client_id", "assignment_id")(uuid_text)


@dataclass(frozen=True)
class SubmissionAttempt:
    request: Submission | MultiDocumentSubmission
    digest: str


def unique_object(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("Duplicate JSON key")
        values[key] = value
    return values


def reject_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def check_unicode(value):
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, dict):
        for key, item in value.items():
            check_unicode(key)
            check_unicode(item)
    elif isinstance(value, list):
        for item in value:
            check_unicode(item)


def parse_submission(
    body: bytes, content_encoding: str = "identity", *,
    model: type[Submission] | type[MultiDocumentSubmission] = Submission,
) -> SubmissionAttempt:
    if content_encoding.lower().strip() != "identity":
        raise WireError(422, "INVALID_REQUEST")
    if len(body) > MAX_REQUEST_BYTES:
        raise WireError(422, "INVALID_REQUEST")
    try:
        decoded = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
        check_unicode(decoded)
    except (ValueError, RecursionError) as error:
        raise WireError(400, "INVALID_JSON") from error
    try:
        request = model.model_validate(decoded)
    except ValidationError as error:
        raise WireError(422, "INVALID_REQUEST") from error
    return SubmissionAttempt(request, sha256(body).hexdigest())


def require_same_attempt(attempt: SubmissionAttempt, sealed_digest: str) -> None:
    if attempt.digest != sealed_digest:
        raise WireError(409, "IDEMPOTENCY_PAYLOAD_MISMATCH")
