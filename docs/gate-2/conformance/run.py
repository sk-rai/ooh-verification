"""Offline Gate 2 conformance runner. Expected values are comparison inputs only."""
import json
import re
import sys
from pathlib import Path

PROFILE = "tc-inspection-semantics-v1"
CAPABILITIES = {"repeat-same-item", "conditional-photo", "fixed-scale-decimal"}
SCOPE = ("tenant_id", "owner_client_id", "vendor_id", "visit_id", "assignment_id",
         "generation", "document_instance_id")
MISSING = object()
ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
VENDOR_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


class Rejection(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise Rejection(code)


def identifier(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def decode(source):
    def pairs(entries):
        result = {}
        for key, value in entries:
            require(key not in result, "DUPLICATE_KEY")
            result[key] = value
        return result

    def unicode_check(value):
        if isinstance(value, str):
            value.encode("utf-8", errors="strict")
        elif isinstance(value, dict):
            for key, item in value.items():
                unicode_check(key)
                unicode_check(item)
        elif isinstance(value, list):
            for item in value:
                unicode_check(item)

    def reject_constant(_):
        raise Rejection("INVALID_JSON")

    try:
        result = json.loads(source, object_pairs_hook=pairs, parse_constant=reject_constant)
        unicode_check(result)
        return result
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise Rejection("INVALID_JSON") from exc


def header(data):
    require(isinstance(data, dict), "INVALID_JSON")
    require(set(data) <= {"fixture_version", "profile", "fixture_id", "package", "cases"},
            "UNKNOWN_PROPERTY")
    require(type(data.get("fixture_version")) is int, "INVALID_INTEGER")
    require(isinstance(data.get("profile"), str), "UNSUPPORTED_VERSION")
    require(data["fixture_version"] == 1 and data["profile"] == PROFILE, "UNSUPPORTED_VERSION")


def parser_check(case):
    try:
        value = decode(case["input"])
        match case["check"]:
            case "fixture_header":
                header(value)
            case "identifier":
                require(identifier(value), "INVALID_ID")
            case "capabilities":
                require(isinstance(value, list) and all(map(identifier, value)), "INVALID_ID")
                require(len(set(value)) == len(value), "DUPLICATE_CAPABILITY")
            case "json":
                pass
            case _:
                raise ValueError("Unknown parser check")
    except Rejection as exc:
        return str(exc)
    return None


def answer_error(field, value):
    if value is None:
        return "ANSWER_NULL"
    kind = field["type"]
    if kind == "boolean":
        return None if type(value) is bool else "ANSWER_TYPE"
    if kind in ("text", "enum"):
        if not isinstance(value, str):
            return "ANSWER_TYPE"
        if kind == "text":
            return None if value.strip(" \t\r\n\v\f") else "ANSWER_EMPTY"
        return None if value in field["options"] else "ANSWER_ENUM"
    if not isinstance(value, dict) or set(value) != {"value", "scale", "unit"}:
        return "ANSWER_TYPE"
    if not isinstance(value["value"], str) or not isinstance(value["unit"], str) or type(value["scale"]) is not int:
        return "ANSWER_TYPE"
    scale = field["scale"]
    if value["scale"] != scale:
        return "DECIMAL_SCALE"
    if value["unit"] != field["unit"]:
        return "DECIMAL_UNIT"
    pattern = r"-?(?:0|[1-9][0-9]{0,11})" + (rf"\.[0-9]{{{scale}}}" if scale else "")
    spelling = value["value"]
    if not re.fullmatch(pattern, spelling) or re.fullmatch(r"-0(?:\.0+)?", spelling):
        return "DECIMAL_FORMAT"
    return None


def cyclic_subjects(graph):
    def reachable(start):
        pending = list(graph[start])
        seen = set()
        while pending:
            node = pending.pop()
            if node not in seen:
                seen.add(node)
                pending.extend(graph[node] - seen)
        return seen

    reach = {node: reachable(node) for node in graph}
    return [node for node, peers in reach.items()
            if node in peers and node == min(peer for peer in peers if node in reach[peer])]


def configuration(package, case):
    errors = set()

    def error(code, subject=None):
        errors.add((code, subject))

    fields, slots = package.get("fields"), package.get("slots")
    repeat_ids = package.get("repeat_items")
    required = package.get("required_capabilities")
    if not (all(identifier(package.get(key)) for key in SCOPE if key not in ("generation", "vendor_id"))
            and isinstance(package.get("vendor_id"), str)
            and VENDOR_ID.fullmatch(package["vendor_id"])
            and identifier(package.get("form_version_id"))
            and type(package.get("generation")) is int and 0 < package["generation"] < 2**53
            and all(isinstance(x, list) for x in (fields, slots, repeat_ids, required))
            and all(map(identifier, repeat_ids + required))
            and len(set(repeat_ids)) == len(repeat_ids)
            and len(set(required)) == len(required)
            and all(isinstance(x, dict) and identifier(x.get("id")) for x in fields + slots)):
        return [{"code": "INVALID_PACKAGE", "subject_id": None}]
    if len(fields) > 32 or len(slots) > 16 or len(repeat_ids) > 16:
        error("RULE_LIMIT")
    by_id = {field["id"]: field for field in fields}
    if len(by_id) != len(fields) or len({slot["id"] for slot in slots}) != len(slots):
        error("INVALID_PACKAGE")
    if package.get("rule_version") != 1:
        error("UNSUPPORTED_VERSION")
    for capability in set(required) - (CAPABILITIES & set(case["client_capabilities"])):
        error("UNSUPPORTED_CAPABILITY", capability)
    replacement = case.get("published_replacement", {})
    if replacement.get("form_version_id") == package["form_version_id"] and replacement != package:
        error("PUBLISHED_VERSION_CHANGED", package["form_version_id"])
    graph = {field_id: set() for field_id in by_id}

    def visit(node, scope, subject, dependencies, depth, count):
        count[0] += 1
        if count[0] > 64 or depth > 8:
            error("RULE_LIMIT", subject)
            return
        if not isinstance(node, dict) or len(node) != 1:
            error("INVALID_RULE", subject)
            return
        op, arg = next(iter(node.items()))
        if op in ("not", "all", "any"):
            children = [arg] if op == "not" else arg
            if not isinstance(children, list) or not 1 <= len(children) <= 8:
                error("INVALID_RULE", subject)
                return
            for child in children:
                visit(child, scope, subject, dependencies, depth + 1, count)
            return
        if op not in ("eq", "present", "is_null"):
            error("INVALID_RULE", subject)
            return
        if op == "eq" and (not isinstance(arg, list) or len(arg) != 2):
            error("INVALID_RULE", subject)
            return
        ref = arg[0] if op == "eq" else arg
        if not isinstance(ref, dict) or set(ref) != {"field", "scope"} or not identifier(ref["field"]):
            error("INVALID_FIELD_REFERENCE", subject)
            return
        field = by_id.get(ref["field"])
        if not field or ref["scope"] != field.get("scope") or (scope == "document" and ref["scope"] != "document"):
            error("INVALID_FIELD_REFERENCE", subject)
            return
        dependencies.add(ref["field"])
        if op == "eq" and answer_error(field, arg[1]):
            error("INVALID_RULE", subject)

    for field in fields:
        kind = field.get("type")
        if (field.get("scope") not in ("document", "item")
                or kind not in ("boolean", "text", "enum", "decimal")
                or kind == "decimal" and (type(field.get("scale")) is not int
                    or not 0 <= field["scale"] <= 6 or not identifier(field.get("unit")))
                or kind == "enum" and (not isinstance(field.get("options"), list)
                    or not field["options"] or not all(map(identifier, field["options"]))
                    or len(set(field["options"])) != len(field["options"]))):
            error("INVALID_PACKAGE", field["id"])
    if errors:
        return [{"code": code, "subject_id": subject}
                for code, subject in sorted(errors, key=lambda pair: (pair[0], pair[1] or ""))]

    total = 0
    for item in fields + slots:
        subject = item["id"]
        is_slot = "field_id" in item
        parent = by_id.get(item["field_id"]) if is_slot else item
        if parent is None:
            error("INVALID_FIELD_REFERENCE", subject)
            continue
        if {"url", "src", "resource", "external_url"} & item.keys():
            error("EXTERNAL_REFERENCE_FORBIDDEN", subject)
            continue
        allowed = {"id", "visible_if", "required_if"}
        allowed |= {"field_id", "is_required"} if is_slot else {"scope", "type", "required"}
        if not is_slot and item["type"] == "enum":
            allowed.add("options")
        if not is_slot and item["type"] == "decimal":
            allowed |= {"scale", "unit"}
        flag = "is_required" if is_slot else "required"
        if item.keys() - allowed or type(item.get(flag, False)) is not bool:
            error("INVALID_PACKAGE", subject)
            continue
        for name in ("visible_if", "required_if"):
            if name in item:
                total += 1
                visit(item[name], parent["scope"], subject,
                      set() if is_slot else graph[subject], 1, [0])
    if total > 64:
        error("RULE_LIMIT")
    for subject in cyclic_subjects(graph):
        error("RULE_CYCLE", subject)
    return [{"code": code, "subject_id": subject}
            for code, subject in sorted(errors, key=lambda pair: (pair[0], pair[1] or ""))]


def evaluate(base, case):
    package = base | case.get("package_override", {})
    answers, receipts = case["answers"], case["receipts"]
    result = dict(configuration_errors=configuration(package, case), applicability=[],
                  retained_answers=answers, retained_receipts=receipts,
                  submission_projection={"document": {}, "items": []},
                  evidence_bindings=[], errors=[], can_submit=False)
    if result["configuration_errors"]:
        return result

    fields, slots = package["fields"], package["slots"]
    by_id = {field["id"]: field for field in fields}
    memo = {}

    def answer(item, field):
        scoped = answers["document"] if item is None else answers["items"].get(item, {})
        return scoped.get(field, MISSING)

    def predicate(node, item):
        op, arg = next(iter(node.items()))
        if op == "not":
            value = predicate(arg, item)
            return None if value is None else not value
        if op in ("all", "any"):
            values = [predicate(child, item) for child in arg]
            decisive = op == "any"
            return decisive if decisive in values else None if None in values else not decisive
        ref = arg[0] if op == "eq" else arg
        target = None if ref["scope"] == "document" else item
        if field_state(target, by_id[ref["field"]])[0] is not True:
            return None
        value = answer(target, ref["field"])
        if op == "present":
            return value is not MISSING
        if op == "is_null":
            return value is None
        return None if value is MISSING or answer_error(by_id[ref["field"]], value) else value == arg[1]

    def state(definition, item, parent=True):
        visible = parent if parent is not True else (
            predicate(definition["visible_if"], item) if "visible_if" in definition else True)
        if visible is not True:
            return visible, "inactive" if visible is False else "unresolved"
        required = definition.get("required", definition.get("is_required", False))
        if not required and "required_if" in definition:
            required = predicate(definition["required_if"], item)
        return True, "unresolved" if required is None else "required" if required else "optional"

    def field_state(item, field):
        key = item, field["id"]
        if key not in memo:
            memo[key] = state(field, item)
        return memo[key]

    errors = result["errors"]
    ranks = {}
    slot_states = {}

    def diagnostic(code, item=None, field=None, slot=None, receipt=None, unmatched=False):
        error = dict(code=code, document_instance_id=None if unmatched else package["document_instance_id"],
                     repeat_item_id=item, field_id=field, slot_id=slot, receipt_id=receipt)
        if error not in errors:
            errors.append(error)

    for item in [None, *package["repeat_items"]]:
        scope = "document" if item is None else "item"
        projection = {}
        if item is None:
            result["submission_projection"]["document"] = projection
        else:
            result["submission_projection"]["items"].append(dict(repeat_item_id=item, answers=projection))
        for field in fields:
            if field["scope"] != scope:
                continue
            field_id = field["id"]
            _, status = field_state(item, field)
            ranks[item, field_id, None] = len(ranks)
            result["applicability"].append(dict(kind="field", repeat_item_id=item, id=field_id, state=status))
            value = answer(item, field_id)
            if status == "inactive":
                continue
            code = ("UNRESOLVED_CONDITION" if status == "unresolved" else
                    "ANSWER_REQUIRED" if value is MISSING and status == "required" else
                    None if value is MISSING else answer_error(field, value))
            if code:
                diagnostic(code, item, field=field_id)
            elif value is not MISSING:
                projection[field_id] = value
        for slot in slots:
            field = by_id[slot["field_id"]]
            if field["scope"] != scope:
                continue
            _, status = state(slot, item, field_state(item, field)[0])
            slot_id = slot["id"]
            ranks[item, None, slot_id] = len(ranks)
            slot_states[item, slot_id] = (status, field["id"])
            result["applicability"].append(dict(kind="slot", repeat_item_id=item, id=slot_id, state=status))
            if status == "unresolved":
                diagnostic("UNRESOLVED_CONDITION", item, slot=slot_id)

    candidates = []
    for receipt in receipts:
        if receipt not in candidates:
            candidates.append(receipt)
    conflicts = set()
    matches = {}
    offered = {}
    for index, receipt in enumerate(candidates):
        claim = receipt["for_repeat_item_id"], receipt["for_slot_id"]
        slot = slot_states.get(claim)
        if (slot and receipt["receipt_id"] is not None
                and receipt.get("_offered_field_id", slot[1]) == slot[1]
                and all(receipt[key] == package[key] for key in SCOPE)) and (
            receipt["repeat_item_id"], receipt["slot_id"], receipt["field_id"]
        ) == (*claim, slot[1]):
            matches[index] = claim
            if slot[0] in ("required", "optional") and receipt["eligible"]:
                offered.setdefault(claim, []).append(index)
        for other_index, other in enumerate(candidates[:index]):
            if any(receipt[key] is not None and receipt[key] == other[key]
                   for key in ("receipt_id", "evidence_id")):
                conflicts.update((index, other_index))
    for indices in offered.values():
        if len(indices) > 1:
            conflicts.update(indices)

    bindings = {}
    for index, receipt in enumerate(candidates):
        item, slot_id = claim = receipt["for_repeat_item_id"], receipt["for_slot_id"]
        receipt_id = receipt["receipt_id"]
        if claim not in slot_states:
            diagnostic("EVIDENCE_TARGET_MISMATCH", receipt=receipt_id, unmatched=True)
        elif index in conflicts:
            diagnostic("EVIDENCE_CONFLICT", item, slot=slot_id, receipt=receipt_id)
        elif index not in matches:
            diagnostic("EVIDENCE_TARGET_MISMATCH", item, slot=slot_id, receipt=receipt_id)
        elif slot_states[claim][0] in ("required", "optional"):
            if receipt["eligible"]:
                bindings[claim] = {key: value for key, value in receipt.items()
                                   if key not in ("eligible", "for_repeat_item_id", "for_slot_id", "_offered_field_id")}
            else:
                diagnostic("EVIDENCE_INELIGIBLE", item, slot=slot_id, receipt=receipt_id)

    for claim, (status, _) in slot_states.items():
        if claim in bindings:
            result["evidence_bindings"].append(bindings[claim])
        elif status == "required":
            diagnostic("REQUIRED_EVIDENCE_MISSING", claim[0], slot=claim[1])

    errors.sort(key=lambda e: (ranks.get((e["repeat_item_id"], e["field_id"], e["slot_id"]), len(ranks)),
                               e["code"] == "REQUIRED_EVIDENCE_MISSING", e["code"], e["receipt_id"] or ""))
    result["can_submit"] = not errors
    return result


def difference(expected, actual, path=""):
    if type(expected) is not type(actual):
        return path or "/"
    if isinstance(expected, dict):
        for key in sorted(expected.keys() | actual.keys()):
            child = path + "/" + key.replace("~", "~0").replace("/", "~1")
            if key not in expected or key not in actual:
                return child
            gap = difference(expected[key], actual[key], child)
            if gap:
                return gap
    elif isinstance(expected, list):
        for index, (a, b) in enumerate(zip(expected, actual)):
            gap = difference(a, b, f"{path}/{index}")
            if gap:
                return gap
        if len(expected) != len(actual):
            return f"{path}/{min(len(expected), len(actual))}"
    elif expected != actual:
        return path or "/"
    return None


def main(directory):
    workflows = parser_cases = 0
    failures = []
    for path in sorted(directory.glob("*.json")):
        if path.name == "workflow.schema.json":
            continue
        data = decode(path.read_bytes().decode("utf-8"))
        header(data)
        for case in data["cases"]:
            if path.name == "input-rejections.json":
                parser_cases += 1
                gap = difference(case["expected_code"], parser_check(case), "/expected_code")
            else:
                workflows += 1
                expected = case["expected"]
                inputs = {key: value for key, value in case.items() if key != "expected"}
                gap = difference(expected, evaluate(data["package"], inputs))
            if gap:
                failures.append(f"{path.name}: {case['id']} {gap}")
    for failure in failures:
        print(f"FAIL {failure}")
    print(f"Python: {workflows} workflow, {parser_cases} parser, {len(failures)} failures")
    return bool(failures) or (workflows, parser_cases) != (52, 10)


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
