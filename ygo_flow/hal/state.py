# SPDX-License-Identifier: MIT
"""Opaque state handles (``ygo-hal-state/1``) - reference skeleton.

Four snapshot modes (H2): ``live_heap`` / ``clone`` / ``replay_seed`` /
``none``.  A handle carries opaque payload bytes, the canonical context and
version pins.  Verification is fail-closed: missing or mismatched pins reject
restore (``state_pin_missing`` / ``state_pin_mismatch`` ...), and ``none`` has
no restorable handle at all.  The legacy snapshot fields
(snapshot_b64 / pending_message_b64 / duel_context) are exactly the
``live_heap`` handle fields, which is how the /2 envelope stays additive.
"""
import base64
import binascii
import copy
import hashlib
from datetime import datetime, timezone

from .vocabulary import (
    RECOMMENDED_PINS, REQUIRED_PINS, SCHEMA_STATE, SNAPSHOT_MODES,
    STATE_CONTEXT_KEYS,
)


class StateError(ValueError):
    """Raised when a handle cannot be built without guessing."""

    def __init__(self, code, message, field=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field


def _b64e(data):
    return base64.b64encode(data).decode("ascii")


def _pin_missing(pins, key):
    value = pins.get(key)
    if value is None or value == "":
        return True
    if key == "message_set" and isinstance(value, dict):
        return not (value.get("family") and value.get("version"))
    return False


def _context_ok(context):
    return isinstance(context, dict) and all(k in context for k in STATE_CONTEXT_KEYS)


def _pins_equal(key, expected, actual):
    if key == "seed":
        return str(expected) == str(actual)
    return expected == actual


def make_state_handle(*, backend_id, snapshot_mode, payload, pending=None, context,
                      pins, taken_at=None):
    """Build a state handle; raises StateError when required facts are missing."""
    if not isinstance(backend_id, str) or not backend_id:
        raise StateError("state_backend_missing", "backend_id must be a non-empty string", "backend_id")
    if snapshot_mode not in SNAPSHOT_MODES:
        raise StateError("state_mode_invalid",
                         "snapshot_mode %r is not one of %r" % (snapshot_mode, SNAPSHOT_MODES),
                         "snapshot_mode")
    if snapshot_mode == "none":
        raise StateError("state_mode_none_unsupported",
                         "snapshot_mode none cannot produce a restorable handle", "snapshot_mode")
    if not isinstance(payload, (bytes, bytearray)):
        raise StateError("state_payload_invalid", "payload must be bytes", "payload")
    payload = bytes(payload)
    if pending is not None and not isinstance(pending, (bytes, bytearray)):
        raise StateError("state_pending_invalid", "pending must be bytes or None", "pending")
    pending = bytes(pending) if pending is not None else None
    if not isinstance(pins, dict):
        raise StateError("state_pin_missing", "pins must be an object", "pins")
    for key in REQUIRED_PINS.get(snapshot_mode, ()):
        if _pin_missing(pins, key):
            raise StateError("state_pin_missing",
                             "snapshot_mode %r requires pin %r" % (snapshot_mode, key),
                             "pins." + key)
    if snapshot_mode == "live_heap":
        if pins.get("snapshot_format") != 1:
            raise StateError("state_pin_mismatch",
                             "live_heap requires snapshot_format == 1", "pins.snapshot_format")
        if pending is None:
            raise StateError("state_pending_missing",
                             "live_heap handles must carry pending bytes", "pending_b64")
    if not _context_ok(context):
        raise StateError("state_context_missing",
                         "context must carry %s" % ", ".join(STATE_CONTEXT_KEYS), "context")
    handle = {
        "schema": SCHEMA_STATE,
        "backend_id": backend_id,
        "snapshot_mode": snapshot_mode,
        "payload_b64": _b64e(payload),
        "context": copy.deepcopy(context),
        "pins": copy.deepcopy(pins),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "taken_at": taken_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if pending is not None:
        handle["pending_b64"] = _b64e(pending)
    return handle


def verify_state_handle(handle, *, expected_pins=None, backend_id=None,
                        allow_unverified=False):
    """Verify a handle before restore; never raises for malformed input.

    Returns ``{ok, verified, errors, warnings, snapshot_mode, backend_id}``.
    ``verified`` is False when replay_seed pins are missing and
    ``allow_unverified`` was used: such a restore must never be treated as
    verified evidence.
    """
    errors = []
    warnings = []

    def err(code, message, field=None):
        errors.append({"code": code, "message": message, "field": field})

    def warn(code, message, field=None):
        warnings.append({"code": code, "message": message, "field": field})

    result = {'ok': False, 'verified': False, 'errors': errors, 'warnings': warnings,
              'snapshot_mode': None, 'backend_id': None}
    if not isinstance(handle, dict):
        err("state_schema_unsupported", "state handle must be an object")
        return result
    result["snapshot_mode"] = handle.get("snapshot_mode")
    result["backend_id"] = handle.get("backend_id")
    if handle.get("schema") != SCHEMA_STATE:
        err("state_schema_unsupported", "schema must be %s" % SCHEMA_STATE, "schema")
        return result
    mode = handle.get("snapshot_mode")
    if mode not in SNAPSHOT_MODES:
        err("state_mode_invalid",
            "snapshot_mode %r is not one of %r" % (mode, SNAPSHOT_MODES), "snapshot_mode")
        return result
    if mode == "none":
        err("state_mode_none_unsupported",
            "snapshot_mode none has no restorable state", "snapshot_mode")
        return result
    if backend_id is not None and handle.get('backend_id') != backend_id:
        err("state_backend_mismatch",
            "state handle belongs to backend %r, expected %r"
            % (handle.get("backend_id"), backend_id), "backend_id")
    payload_b64 = handle.get('payload_b64')
    if not isinstance(payload_b64, str) or not payload_b64:
        err("state_payload_missing", "payload_b64 is missing", "payload_b64")
    else:
        try:
            payload = base64.b64decode(payload_b64.encode('ascii'), validate=True)
        except (binascii.Error, ValueError, UnicodeEncodeError):
            payload = None
            err("state_payload_invalid", "payload_b64 is not valid base64", "payload_b64")
        if payload is not None:
            digest = hashlib.sha256(payload).hexdigest()
            if handle.get('sha256') != digest:
                err("state_sha_mismatch",
                    "payload sha256 does not match handle.sha256", "sha256")
            if handle.get('bytes') is not None and handle.get('bytes') != len(payload):
                err("state_sha_mismatch",
                    "payload length does not match handle.bytes", "bytes")
    pending_b64 = handle.get('pending_b64')
    if mode == 'live_heap' and (not isinstance(pending_b64, str) or not pending_b64):
        err("state_pending_missing",
            "live_heap handles must carry pending_b64", "pending_b64")
    if isinstance(pending_b64, str) and pending_b64:
        try:
            base64.b64decode(pending_b64.encode('ascii'), validate=True)
        except (binascii.Error, ValueError, UnicodeEncodeError):
            err("state_pending_invalid", "pending_b64 is not valid base64", "pending_b64")
    pins = handle.get('pins')
    if not isinstance(pins, dict):
        err("state_pin_missing", "pins must be an object", "pins")
        pins = {}
    unverified = False
    required = REQUIRED_PINS.get(mode, ())
    for key in required:
        if not _pin_missing(pins, key):
            continue
        if mode == 'replay_seed' and allow_unverified:
            unverified = True
            warn("state_pin_unverified",
                 "replay_seed handle lacks pin %r; restore is unverified" % key,
                 "pins." + key)
        else:
            err("state_pin_missing",
                "snapshot_mode %r requires pin %r" % (mode, key), "pins." + key)
    if (mode == 'live_heap' and pins.get('snapshot_format') != 1
            and not _pin_missing(pins, 'snapshot_format')):
        err("state_pin_mismatch",
            "live_heap requires snapshot_format == 1", "pins.snapshot_format")
    for key in RECOMMENDED_PINS.get(mode, ()):
        if _pin_missing(pins, key):
            warn("state_pin_recommended_missing",
                 "pin %r is strongly recommended for snapshot_mode %r" % (key, mode),
                 "pins." + key)
    if isinstance(expected_pins, dict):
        for key, expected in expected_pins.items():
            field = "pins." + key
            if key not in pins or _pin_missing(pins, key):
                if key in required:
                    continue  # already reported above
                warn("state_pin_absent",
                     "expected pin %r is not present in the handle" % key, field)
                continue
            actual = pins.get(key)
            if not _pins_equal(key, expected, actual):
                err("state_pin_mismatch",
                    "pin %r mismatch: handle %r, expected %r" % (key, actual, expected),
                    field)
    if not _context_ok(handle.get('context')):
        err("state_context_missing",
            "context must carry %s" % ", ".join(STATE_CONTEXT_KEYS), "context")
    result['ok'] = not errors
    result['verified'] = (not errors) and not unverified
    return result


def state_from_snapshot_fields(*, snapshot_b64, pending_b64, duel_context, pins,
                               backend_id='ocgcore-l2', taken_at=None):
    """Build a live_heap handle from the legacy (/1) snapshot fields."""
    try:
        payload = base64.b64decode(str(snapshot_b64).encode('ascii'), validate=True)
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise StateError("state_payload_invalid",
                         "snapshot_b64 is not valid base64", "snapshot_b64")
    pending = None
    if pending_b64 is not None:
        try:
            pending = base64.b64decode(str(pending_b64).encode('ascii'), validate=True)
        except (binascii.Error, ValueError, UnicodeEncodeError):
            raise StateError("state_pending_invalid",
                             "pending_b64 is not valid base64", "pending_b64")
    context = duel_context if isinstance(duel_context, dict) else {}
    return make_state_handle(backend_id=backend_id, snapshot_mode='live_heap',
                             payload=payload, pending=pending, context=context,
                             pins=pins, taken_at=taken_at)


def legacy_fields_from_state(handle):
    """Map a live_heap handle back to the legacy snapshot fields."""
    if not isinstance(handle, dict) or handle.get('schema') != SCHEMA_STATE:
        raise StateError("state_schema_unsupported", "not a ygo-hal-state/1 handle")
    if handle.get('snapshot_mode') != 'live_heap':
        raise StateError("state_mode_not_legacy",
                         "only live_heap handles map to the legacy snapshot fields",
                         "snapshot_mode")
    return {'snapshot_b64': handle.get('payload_b64'),
            'pending_message_b64': handle.get('pending_b64'),
            'duel_context': copy.deepcopy(handle.get('context') or {})}
