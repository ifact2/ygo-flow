# SPDX-License-Identifier: MIT
"""Golden conformance suite (``ygo-hal-golden/1``) - offline runner skeleton.

Two tiers:

* **Tier A** (engine byte level; lineage backends): the same seed / decks /
  answer script must produce byte-identical raw message and query streams.
* **Tier B** (contract level; cross backend): the same canonical flow +
  normalized position + answer script must produce the same structured
  verdict / error codes / resolution / per-decision offers and choices after
  prompt normalization.

Public suites are synthetic-only first (H3); real-card cases are BYO and
marked ``provenance: 'byo'``.  Known differences must be listed explicitly in
``known_failure`` (reason + effect) and are reported, never silently ignored.
"""
import json

from .vocabulary import SCHEMA_GOLDEN


class GoldenError(ValueError):
    """Raised for a structurally invalid golden suite."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


_HEX_CHARS = set('0123456789abcdefABCDEF')


def _is_hex(value):
    if not isinstance(value, str) or len(value) % 2:
        return False
    return all(ch in _HEX_CHARS for ch in value)


def validate_suite(suite):
    """Return {"ok": bool, "errors": [...]} for a ygo-hal-golden/1 suite."""
    errors = []

    def add(code, message, case_id=None):
        errors.append({"code": code, "message": message, "case_id": case_id})

    if not isinstance(suite, dict):
        add("golden_not_object", "suite must be an object")
        return {'ok': False, 'errors': errors}
    if suite.get("schema") != SCHEMA_GOLDEN:
        add("golden_schema_invalid", "schema must be %s" % SCHEMA_GOLDEN)
    if not isinstance(suite.get("suite_id"), str) or not suite.get("suite_id"):
        add("golden_suite_id_missing", "suite_id must be a non-empty string")
    version = suite.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        add("golden_version_invalid", "version must be an integer")
    cases = suite.get("cases")
    if not isinstance(cases, list) or not cases:
        add("golden_cases_missing", "cases must be a non-empty list")
        return {'ok': False, 'errors': errors}
    seen = set()
    for index, case in enumerate(cases):
        where = "cases[%d]" % index
        if not isinstance(case, dict):
            add("golden_case_invalid", where + " must be an object")
            continue
        cid = case.get("id")
        if not isinstance(cid, str) or not cid:
            add("golden_case_id_missing", where + " needs a non-empty id")
        elif cid in seen:
            add("golden_case_id_duplicate", "duplicate case id %r" % cid, cid)
        else:
            seen.add(cid)
        tier = case.get("tier")
        if tier not in ('A', 'B'):
            add("golden_tier_invalid", "tier must be A or B", cid)
        if case.get("provenance", "synthetic") not in ("synthetic", "byo"):
            add("golden_provenance_invalid", "provenance must be synthetic or byo", cid)
        if not isinstance(case.get("scenario"), dict):
            add("golden_scenario_missing", "scenario must be an object", cid)
        expect = case.get("expect")
        if not isinstance(expect, dict):
            add("golden_expect_missing", "expect must be an object", cid)
            continue
        if tier == 'A':
            raw = expect.get("raw_messages_hex")
            if not isinstance(raw, list) or not all(_is_hex(v) for v in raw):
                add("golden_tier_a_expect_invalid",
                    "Tier A expects expect.raw_messages_hex as a list of hex strings", cid)
            queries = expect.get("queries_hex", [])
            if not isinstance(queries, list) or not all(_is_hex(v) for v in queries):
                add("golden_tier_a_expect_invalid",
                    "expect.queries_hex must be a list of hex strings", cid)
        elif tier == 'B':
            flow = case.get("flow")
            if not isinstance(flow, dict) or flow.get('schema') != 'ygo-flow/1':
                add("golden_tier_b_flow_invalid",
                    "Tier B requires a canonical ygo-flow/1 flow object", cid)
            if not isinstance(expect.get("decisions"), list):
                add("golden_tier_b_expect_invalid",
                    "Tier B expects expect.decisions as a list", cid)
        known = case.get("known_failure")
        if known is not None:
            if not (isinstance(known, dict) and isinstance(known.get('reason'), str)
                    and known.get('reason')):
                add("golden_known_failure_invalid",
                    "known_failure must be an object with a non-empty reason", cid)
    return {'ok': not errors, 'errors': errors}


def load_suite(source):
    """Load a suite from a path or a dict and validate it."""
    if isinstance(source, dict):
        data = source
    else:
        with open(source, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
    verdict = validate_suite(data)
    if not verdict['ok']:
        detail = "; ".join("%s: %s" % (e.get("case_id") or "-", e["message"])
                          for e in verdict['errors'])
        raise GoldenError("golden_suite_invalid", detail)
    return data


def compare_subset(expected, actual, path='$'):
    """Recursive subset comparison (expected keys/items must match).

    Lists must have the same length; extra keys in ``actual`` objects are
    allowed.  Booleans and numbers are compared by type as well as value.
    """
    diffs = []
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return ["%s: expected object, got %s" % (path, type(actual).__name__)]
        for key, value in expected.items():
            child = "%s.%s" % (path, key)
            if key not in actual:
                diffs.append("%s: missing (expected %r)" % (child, value))
            else:
                diffs.extend(compare_subset(value, actual[key], child))
        return diffs
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return ["%s: expected list, got %s" % (path, type(actual).__name__)]
        if len(expected) != len(actual):
            diffs.append("%s: expected %d items, got %d" % (path, len(expected), len(actual)))
        for index in range(min(len(expected), len(actual))):
            diffs.extend(compare_subset(expected[index], actual[index], "%s[%d]" % (path, index)))
        return diffs
    if isinstance(expected, bool) or isinstance(actual, bool):
        if type(expected) is not type(actual) or expected != actual:
            diffs.append("%s: expected %r, got %r" % (path, expected, actual))
        return diffs
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        if expected != actual:
            diffs.append("%s: expected %r, got %r" % (path, expected, actual))
        return diffs
    if expected != actual or type(expected) is not type(actual):
        diffs.append("%s: expected %r, got %r" % (path, expected, actual))
    return diffs


def compare_tier_a_case(case, result):
    """Byte-exact Tier A comparison (hex strings are compared case-insensitively)."""
    expect = case.get("expect") or {}
    expected_view = {}
    for key in ('verdict', 'raw_messages_hex', 'queries_hex'):
        if key not in expect:
            continue
        if key in ('raw_messages_hex', 'queries_hex'):
            expected_view[key] = [str(v).lower() for v in (expect.get(key) or [])]
        else:
            expected_view[key] = expect[key]
    actual_view = {}
    if isinstance(result, dict):
        for key in ('verdict', 'raw_messages_hex', 'queries_hex'):
            if key not in result:
                continue
            if key in ('raw_messages_hex', 'queries_hex') and isinstance(result.get(key), list):
                actual_view[key] = [str(v).lower() for v in result[key]]
            else:
                actual_view[key] = result[key]
    return compare_subset(expected_view, actual_view, 'tier_a')


def compare_tier_b_case(case, result):
    """Contract-level Tier B comparison on normalized fields."""
    expect = case.get("expect") or {}
    expected_view = {}
    for key in ('verdict', 'errors', 'resolution', 'decisions'):
        if key in expect:
            expected_view[key] = expect[key]
    return compare_subset(expected_view, result if isinstance(result, dict) else {},
                          'tier_b')


def run_golden_suite(suite, run_case, *, tier=None):
    """Run every matching case via ``run_case(case) -> result``.

    Tier A results: ``{verdict?, raw_messages_hex, queries_hex}``.
    Tier B results: ``{verdict?, errors?, resolution?, decisions?}`` in
    canonical (normalized) form, e.g. decisions[] = {prompt, params, offers,
    choice}.  Known failures are reported with status ``known_failure`` and do
    not fail the suite; an unexpectedly matching known failure is flagged
    ``unexpected_pass``.  Runner exceptions are case failures, not crashes.
    """
    verdict = validate_suite(suite)
    if not verdict['ok']:
        raise GoldenError("golden_suite_invalid",
                          "; ".join(e["message"] for e in verdict["errors"]))
    results = []
    for case in suite['cases']:
        if tier is not None and case.get('tier') != tier:
            continue
        known = case.get('known_failure')
        try:
            actual = run_case(case)
            if case.get('tier') == 'A':
                diffs = compare_tier_a_case(case, actual)
            else:
                diffs = compare_tier_b_case(case, actual)
        except Exception as exc:  # backend failure is a case failure
            diffs = ["runner_error: %s: %s" % (type(exc).__name__, exc)]
        matched = not diffs
        record = {'id': case['id'], 'tier': case.get('tier'),
                  'provenance': case.get('provenance', 'synthetic'),
                  'diffs': diffs}
        if known:
            if matched:
                record['status'] = 'unexpected_pass'
                record['diffs'] = []
            else:
                record['status'] = 'known_failure'
                record['known_failure'] = dict(known)
        else:
            record['status'] = 'passed' if matched else 'failed'
        results.append(record)
    passed = sum(1 for r in results if r['status'] == 'passed')
    failed = sum(1 for r in results if r['status'] == 'failed')
    known_count = sum(1 for r in results if r['status'] == 'known_failure')
    xpass = sum(1 for r in results if r['status'] == 'unexpected_pass')
    return {'suite_id': suite.get('suite_id'), 'tier': tier, 'total': len(results),
            'passed': passed, 'failed': failed, 'known_failure': known_count,
            'unexpected_pass': xpass, 'ok': failed == 0, 'results': results}


def golden_report(suite, summary):
    """Turn a suite + summary into the evidence shape for conformance checks.

    Only non-xfail synthetic cases count toward C0 (Tier B) and the Tier A
    bucket; ``byo_real_card_golden`` is True only when at least one byo Tier B
    case ran and all byo cases passed; ``known_failures`` is the explicit list.
    """
    cases = {c['id']: c for c in suite.get('cases', [])}
    results = summary.get('results', [])

    def bucket(tier_name, provenance):
        selected = []
        for record in results:
            case = cases.get(record['id'], {})
            if case.get('tier') != tier_name or case.get('provenance', 'synthetic') != provenance:
                continue
            if case.get('known_failure') or record['status'] not in ('passed', 'failed'):
                continue
            selected.append(record)
        return {'passed': sum(1 for r in selected if r['status'] == 'passed'),
                'total': len(selected)}

    byo = []
    for record in results:
        case = cases.get(record['id'], {})
        if (case.get('tier') == 'B' and case.get('provenance') == 'byo'
                and record['status'] in ('passed', 'failed')):
            byo.append(record)
    known = [r['id'] for r in results if r['status'] in ('known_failure', 'unexpected_pass')]
    return {
        'tier_b_synthetic': bucket('B', 'synthetic'),
        'tier_a_lineage': bucket('A', 'synthetic'),
        'byo_real_card_golden': bool(byo) and all(r['status'] == 'passed' for r in byo),
        'known_failures': known,
    }


def run_and_report(suite, run_case, *, tier=None):
    """Convenience: run a suite and return ``(summary, report)``."""
    summary = run_golden_suite(suite, run_case, tier=tier)
    return summary, golden_report(suite, summary)
