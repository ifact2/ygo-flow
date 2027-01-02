# SPDX-License-Identifier: MIT
"""Capabilities descriptor, negotiation and conformance levels.

Schema ``ygo-hal-capabilities/1``.  Conformance levels C0/C1/C2 follow the H2
naming; H3 makes Tier A golden mandatory for lineage backends only at C2 and
requires Tier B only at C0.
"""
from .dialects import is_registered
from .vocabulary import (
    CANONICAL_OPS, CANONICAL_PROMPTS, HAL_VERSIONS, PROFILES,
    SCHEMA_CAPABILITIES, SNAPSHOT_MODES, UNSUPPORTED_PROMPT_POLICY,
)


def make_capabilities(*, backend_id, backend_version, message_set, prompts, ops,
                      snapshot_modes, effect_dialects, hal_versions=('ygo-hal/1',),
                      profiles=('batch-dryrun',), features=None, limits=None,
                      unsupported_prompt_policy=UNSUPPORTED_PROMPT_POLICY):
    """Build a descriptor; use validate_capabilities before trusting it."""
    return {
        "schema": SCHEMA_CAPABILITIES,
        "backend_id": backend_id,
        "backend_version": backend_version,
        "hal_versions": list(hal_versions),
        "profiles": list(profiles),
        "message_set": dict(message_set or {}),
        "prompts": list(prompts),
        "ops": list(ops),
        "snapshot_modes": list(snapshot_modes),
        "effect_dialects": list(effect_dialects),
        "features": dict(features or {}),
        "limits": dict(limits or {}),
        "unsupported_prompt_policy": unsupported_prompt_policy,
    }


def _add(errors, code, message, field=None):
    errors.append({"code": code, "message": message, "field": field})


def validate_capabilities(descriptor):
    """Return {"ok": bool, "errors": [...]} for a capabilities descriptor."""
    errors = []
    if not isinstance(descriptor, dict):
        _add(errors, "capabilities_not_object", "capabilities descriptor must be an object")
        return {'ok': False, 'errors': errors}
    if descriptor.get("schema") != SCHEMA_CAPABILITIES:
        _add(errors, "capabilities_schema_invalid",
             "schema must be %s" % SCHEMA_CAPABILITIES, "schema")
    for key in ("backend_id", "backend_version"):
        if not isinstance(descriptor.get(key), str) or not descriptor.get(key):
            _add(errors, "capabilities_field_missing",
                 "%s must be a non-empty string" % key, key)
    hal = descriptor.get("hal_versions")
    if not isinstance(hal, list) or not hal:
        _add(errors, "capabilities_field_invalid", "hal_versions must be a non-empty list", "hal_versions")
    else:
        for v in hal:
            if v not in HAL_VERSIONS:
                _add(errors, "capabilities_hal_version_unsupported",
                     "hal version %r is not supported" % (v,), "hal_versions")
    profiles = descriptor.get("profiles")
    if not isinstance(profiles, list) or not profiles:
        _add(errors, "capabilities_field_invalid", "profiles must be a non-empty list", "profiles")
    else:
        for p in profiles:
            if p not in PROFILES:
                _add(errors, "capabilities_profile_unknown",
                     "profile %r is not defined" % (p,), "profiles")
    ms = descriptor.get("message_set")
    if not (isinstance(ms, dict) and isinstance(ms.get('family'), str) and ms.get('family')
            and isinstance(ms.get('version'), str) and ms.get('version')):
        _add(errors, "capabilities_message_set_invalid",
             "message_set must carry non-empty family and version", "message_set")
    _check_list(errors, descriptor, 'prompts', CANONICAL_PROMPTS,
                "capabilities_prompt_unknown")
    _check_list(errors, descriptor, 'ops', CANONICAL_OPS,
                "capabilities_op_unknown")
    _check_list(errors, descriptor, 'snapshot_modes', SNAPSHOT_MODES,
                "capabilities_snapshot_mode_unknown")
    dialects = descriptor.get("effect_dialects")
    if not isinstance(dialects, list) or not dialects:
        _add(errors, "capabilities_field_invalid",
             "effect_dialects must be a non-empty list", "effect_dialects")
    else:
        for d in dialects:
            if not is_registered(d):
                _add(errors, "capabilities_effect_dialect_unregistered",
                     "effect dialect %r is not allocated by the contract maintainer" % (d,),
                     "effect_dialects")
    features = descriptor.get("features")
    if not isinstance(features, dict) or any(not isinstance(v, bool) for v in features.values()):
        _add(errors, "capabilities_features_invalid",
             "features must be an object of booleans", "features")
    limits = descriptor.get("limits")
    if not isinstance(limits, dict) or any(
            (not isinstance(v, int) or isinstance(v, bool) or v < 0)
            for v in limits.values()):
        _add(errors, "capabilities_limits_invalid",
             "limits must be an object of non-negative integers", "limits")
    if descriptor.get("unsupported_prompt_policy") != UNSUPPORTED_PROMPT_POLICY:
        _add(errors, "capabilities_unsupported_policy_invalid",
             "unsupported_prompt_policy must be %r in v1" % UNSUPPORTED_PROMPT_POLICY,
             "unsupported_prompt_policy")
    return {'ok': not errors, 'errors': errors}


def _check_list(errors, descriptor, key, allowed, unknown_code):
    value = descriptor.get(key)
    if not isinstance(value, list) or not value:
        _add(errors, "capabilities_field_invalid",
             "%s must be a non-empty list" % key, key)
        return
    seen = set()
    for item in value:
        if item in seen:
            _add(errors, "capabilities_duplicate_value",
                 "%s contains duplicate %r" % (key, item), key)
        seen.add(item)
        if item not in allowed:
            _add(errors, unknown_code, "%s entry %r is not in the frozen vocabulary" % (key, item), key)


def negotiate(host_request, capabilities):
    """Negotiate a host request against a validated descriptor.

    Hard incompatibilities (HAL version, profile, effect dialect, required
    feature) fail closed (``ok: False``).  A missing snapshot mode is an
    explicit degradation (``simulation_level`` = degraded/static) and is never
    reported as core.
    """
    host_request = host_request if isinstance(host_request, dict) else {}
    out = {'ok': False, 'errors': [], 'warnings': [], 'hal_version': None,
           'profile': None, 'snapshot_mode': None, 'snapshot_modes': [],
           'effect_dialect': None, 'simulation_level': None, 'degraded': False,
           'backend_id': None, 'backend_version': None}
    validation = validate_capabilities(capabilities)
    if not validation['ok']:
        out['errors'] = [{'code': 'capabilities_invalid',
                          "message": "capabilities descriptor failed validation",
                          'field': None}] + validation['errors']
        return out
    errors = out['errors']
    requested_versions = host_request.get("hal_versions", list(HAL_VERSIONS))
    common = None
    if isinstance(requested_versions, list):
        for v in requested_versions:
            if v in capabilities['hal_versions']:
                common = v
                break
    if common is None:
        _add(errors, 'hal_version_unsupported',
             "no common hal version between host and backend")
    profile = host_request.get("profile", "batch-dryrun")
    if profile not in PROFILES:
        _add(errors, "profile_unknown", "profile %r is not defined" % (profile,), "profile")
    elif profile not in capabilities['profiles']:
        _add(errors, "profile_unsupported",
             "backend does not implement profile %r" % (profile,), "profile")
    dialect = host_request.get("effect_dialect", "ocgcore-fluoro")
    if not is_registered(dialect):
        _add(errors, "effect_dialect_unknown",
             "effect dialect %r is not allocated" % (dialect,), "effect_dialect")
    elif dialect not in capabilities['effect_dialects']:
        _add(errors, "effect_dialect_unsupported",
             "backend has no data for effect dialect %r" % (dialect,), "effect_dialect")
    required = host_request.get("required_features", []) or []
    missing = [f for f in required if capabilities['features'].get(f) is not True]
    if missing:
        _add(errors, "feature_unsupported",
             "backend lacks required features: %s" % ", ".join(str(f) for f in missing),
             "required_features")
    requested_modes = host_request.get('snapshot_modes', ['live_heap'])
    if isinstance(requested_modes, str):
        requested_modes = [requested_modes]
    if not isinstance(requested_modes, list) or not requested_modes:
        requested_modes = []
        _add(errors, "snapshot_modes_requested_invalid",
             "snapshot_modes must be a non-empty list", "snapshot_modes")
    if errors:
        return out
    out['ok'] = True
    out['hal_version'] = common
    out['profile'] = profile
    out['effect_dialect'] = dialect
    out['backend_id'] = capabilities['backend_id']
    out['backend_version'] = capabilities['backend_version']
    out['snapshot_modes'] = list(requested_modes)
    match = next((m for m in requested_modes if m in capabilities['snapshot_modes']), None)
    if match is None:
        usable = [m for m in capabilities['snapshot_modes'] if m != 'none']
        out['degraded'] = True
        out['simulation_level'] = 'degraded' if usable else 'static'
        _add(out['warnings'], 'snapshot_mode_unavailable',
             "no common snapshot mode; requested %r, declared %r"
             % (requested_modes, capabilities['snapshot_modes']))
    elif match == 'none':
        out['snapshot_mode'] = 'none'
        out['degraded'] = True
        out['simulation_level'] = 'static'
        _add(out['warnings'], 'snapshot_mode_none',
             "backend declares no mid-duel restore (snapshot_mode 'none')")
    else:
        out['snapshot_mode'] = match
        out['degraded'] = False
        out['simulation_level'] = 'core'
    return out


def assess_conformance(capabilities, report):
    """Return the highest conformance level (C0/C1/C2) supported by the evidence.

    ``report`` keys: ``tier_b_synthetic`` / ``tier_a_lineage``
    (``{passed, total}``), ``byo_real_card_golden`` (bool),
    ``known_failures`` (explicit list, possibly empty).
    """
    report = report if isinstance(report, dict) else {}
    validation = validate_capabilities(capabilities)
    if not validation['ok']:
        return {'level': None,
                'reasons': ['capabilities_invalid'] + [e['code'] for e in validation['errors']],
                'requirements': {}}
    reasons = []

    def bucket_ok(bucket):
        return (isinstance(bucket, dict) and isinstance(bucket.get('total'), int)
                and bucket['total'] > 0 and bucket.get('passed') == bucket['total'])

    c0 = True
    if 'batch-dryrun' not in capabilities['profiles']:
        c0 = False
        reasons.append('c0_requires_batch_dryrun_profile')
    if not bucket_ok(report.get('tier_b_synthetic')):
        c0 = False
        reasons.append('c0_requires_passing_tier_b_synthetic_golden')
    level = 'C0' if c0 else None
    c1 = c0
    if 'interactive' not in capabilities['profiles']:
        c1 = False
        reasons.append('c1_requires_interactive_profile')
    usable_modes = [m for m in capabilities['snapshot_modes'] if m != 'none']
    if len(usable_modes) < 2:
        c1 = False
        reasons.append('c1_requires_multiple_snapshot_modes')
    if c1:
        level = 'C1'
    c2 = c1
    lineage = (capabilities['message_set']['family'].startswith('ocgcore')
               or any(str(d).startswith('ocgcore-') for d in capabilities['effect_dialects']))
    if lineage and not bucket_ok(report.get('tier_a_lineage')):
        c2 = False
        reasons.append('c2_requires_passing_tier_a_golden_for_lineage_backend')
    if report.get('byo_real_card_golden') is not True:
        c2 = False
        reasons.append('c2_requires_byo_real_card_golden')
    if not isinstance(report.get('known_failures'), list):
        c2 = False
        reasons.append('c2_requires_explicit_known_failures_list')
    if c2:
        level = 'C2'
    return {'level': level, 'reasons': reasons,
            'requirements': {'c0': c0, 'c1': c1, 'c2': c2,
                             'tier_a_required_for_lineage_backend': lineage}}
