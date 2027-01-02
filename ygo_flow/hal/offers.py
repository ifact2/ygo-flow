# SPDX-License-Identifier: MIT
"""Structured offer normalization (``ygo-hal-offer/1``) - reference skeleton.

Normative rule: every matchable semantic lives in structured fields; ``label``
is display-only and is never parsed here.  Anything the adapter did not
supply through structured fields stays absent or unknown instead of being
guessed from a label.
"""
import copy

from .vocabulary import (
    CANONICAL_KINDS, CANONICAL_POSITIONS, CANONICAL_ZONES, SCHEMA_OFFER,
)


class OfferValidationError(ValueError):
    """Raised when a raw offer cannot be normalized without guessing."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _as_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip('+-').isdigit():
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def offer_name(offer):
    """Name authority: top-level name, then card.name.  Never the label."""
    if not isinstance(offer, dict):
        return "unknown"
    name = offer.get("name")
    if isinstance(name, str) and name:
        return name
    card = offer.get("card")
    if isinstance(card, dict) and isinstance(card.get("name"), str) and card.get("name"):
        return card["name"]
    return "unknown"


def offer_card_id(offer):
    """Passcode from structured fields only (card_id, then card.id)."""
    if not isinstance(offer, dict):
        return None
    cid = _as_int(offer.get("card_id"))
    if cid is not None:
        return cid
    card = offer.get("card")
    if isinstance(card, dict):
        return _as_int(card.get("id"))
    return None


def offer_atk(offer):
    """ATK from the structured card object; 0 when unknown.  Never label."""
    card = offer.get("card") if isinstance(offer, dict) else None
    if isinstance(card, dict):
        atk = _as_int(card.get("atk"))
        if atk is not None:
            return atk
    return 0


def offer_types(offer):
    card = offer.get("card") if isinstance(offer, dict) else None
    if isinstance(card, dict) and isinstance(card.get("types"), list):
        return [str(t) for t in card["types"]]
    return []


def effect_of(offer):
    """The structured effect object of an effect-bearing offer, or None."""
    if isinstance(offer, dict) and isinstance(offer.get("effect"), dict):
        return offer["effect"]
    return None


def effect_engine_id(offer):
    eff = effect_of(offer)
    return eff.get("engine_id") if eff else None


def effect_dialect(offer):
    eff = effect_of(offer)
    return eff.get("dialect") if eff else None


def effect_forced(offer):
    eff = effect_of(offer)
    value = eff.get("forced") if eff else None
    return value if isinstance(value, bool) else None


def effect_ordinal(offer):
    eff = effect_of(offer)
    return _as_int(eff.get("ordinal")) if eff else None


def offer_direct_attack(offer):
    return bool(isinstance(offer, dict) and offer.get("direct_attack") is True)


def desc_contains_matches(offer, needle):
    """Expert selector: explicit match surface = engine_id string or effect text."""
    if needle is None:
        return False
    needle = str(needle)
    eff = effect_of(offer)
    if not eff:
        return False
    engine_id = eff.get("engine_id")
    if engine_id is not None and needle in str(engine_id):
        return True
    text = eff.get("text")
    return isinstance(text, str) and needle in text


def direct_only_matches(offer):
    """Structured replacement for parsing a direct-attack label marker."""
    return offer_direct_attack(offer)



def normalize_offer(raw_offer, *, facts=None, zone_of=None,
                    default_dialect="ocgcore-fluoro", strict=True):
    """Return a new ygo-hal-offer/1 object; the input is never mutated.

    facts carries engine-decoded structured values the legacy offer shape
    does not have (zone/sequence/controller/position/ordinal/forced/...)::

        {'zone': 'monster', 'sequence': 0, 'controller': 'you',
         'position': 'face_up_attack', 'forced': True, 'ordinal': 2}

    zone_of is an optional callable mapping a numeric card.location (dialect
    data) to a canonical zone name.  When structured values are missing the
    function fails closed (raises with strict=True) instead of parsing label.
    """
    if not isinstance(raw_offer, dict):
        raise OfferValidationError("offer_not_object", "offer must be a JSON object")
    if facts is None and isinstance(raw_offer.get("facts"), dict):
        facts = raw_offer["facts"]
    facts = dict(facts or {})
    oid = raw_offer.get("id")
    if not isinstance(oid, str) or not oid:
        raise OfferValidationError("offer_id_missing", "offer.id must be a non-empty opaque string")
    kind = raw_offer.get("kind")
    if kind not in CANONICAL_KINDS:
        raise OfferValidationError(
            "offer_kind_invalid",
            "offer.kind %r is not in the frozen canonical kind vocabulary" % (kind,))
    raw_card = raw_offer.get("card")
    card = copy.deepcopy(raw_card) if isinstance(raw_card, dict) else None
    card_id = _as_int(raw_offer.get("card_id"))
    if card_id is None and card is not None:
        card_id = _as_int(card.get("id"))
    name = raw_offer.get("name")
    if not (isinstance(name, str) and name):
        name = card.get("name") if card else None
    if not (isinstance(name, str) and name):
        name = "unknown"

    out = {
        "schema": SCHEMA_OFFER,
        "id": oid,
        "kind": kind,
        "card_id": card_id,
        "name": name,
    }

    engine_id = facts.get("engine_id")
    if "engine_id" not in facts:
        engine_id = raw_offer.get("desc")
    ordinal = facts.get("ordinal")
    forced = facts.get("forced", raw_offer.get("forced"))
    text = facts.get("text")
    has_effect = (engine_id is not None or ordinal is not None
                  or isinstance(forced, bool) or isinstance(text, str))
    if has_effect or kind == "chain":
        valid_engine = isinstance(engine_id, (int, str)) and not isinstance(engine_id, bool)
        valid_engine = valid_engine and bool(str(engine_id).strip())
        if not valid_engine:
            if strict:
                raise OfferValidationError(
                    "offer_effect_engine_id_missing",
                    "effect-bearing offer requires structured effect.engine_id")
        else:
            dialect = facts.get("dialect") or default_dialect
            effect = {"engine_id": engine_id, "dialect": dialect}
            if ordinal is not None:
                ordinal = _as_int(ordinal)
                if ordinal is not None and ordinal >= 1:
                    effect["ordinal"] = ordinal
                elif strict:
                    raise OfferValidationError(
                        "offer_effect_ordinal_invalid",
                        "effect.ordinal must be a positive integer")
            if isinstance(forced, bool):
                effect["forced"] = forced
            elif kind == "chain" and strict:
                raise OfferValidationError(
                    "chain_offer_forced_missing",
                    "chain offers must carry the structured effect.forced flag")
            if isinstance(text, str):
                effect["text"] = text
            out["effect"] = effect
            if isinstance(engine_id, int):
                out["desc"] = engine_id

    zone = facts.get("zone")
    if zone is None and card is not None and callable(zone_of):
        loc = card.get("location")
        if isinstance(loc, int) and not isinstance(loc, bool):
            zone = zone_of(loc)
    if zone is not None:
        if isinstance(zone, str) and zone in CANONICAL_ZONES:
            out["zone"] = zone
        elif strict:
            raise OfferValidationError(
                "offer_zone_invalid",
                "zone %r is not a canonical zone name" % (zone,))

    sequence = facts.get("sequence")
    if sequence is None and card is not None:
        sequence = card.get("seq")
    sequence = _as_int(sequence)
    if sequence is not None:
        out["sequence"] = sequence

    controller = facts.get("controller")
    if controller is None and card is not None:
        controller = card.get("controller")
    if controller is not None:
        if controller in ("you", "opponent"):
            out["controller"] = controller
        elif strict:
            raise OfferValidationError(
                "offer_controller_invalid",
                "controller %r must be you or opponent" % (controller,))

    position = facts.get("position")
    if position is None and card is not None:
        card_pos = card.get("position")
        position = card_pos if card_pos else None
    if position is not None:
        if position in CANONICAL_POSITIONS:
            out["position"] = position
        elif strict:
            raise OfferValidationError(
                "offer_position_invalid",
                "position %r is not a canonical position name" % (position,))

    if kind == "attack":
        direct = facts.get("direct_attack") is True or raw_offer.get("direct_attack") is True
        out["direct_attack"] = bool(direct)
    if card is not None:
        out["card"] = card
    if isinstance(raw_offer.get("label"), str):
        out["label"] = raw_offer["label"]
    return out



def normalize_offers(raw_offers, **kwargs):
    """Normalize a list of raw offers in order."""
    if raw_offers is None:
        return []
    return [normalize_offer(item, **kwargs) for item in raw_offers]


def validate_offer(offer):
    """Return a list of structured validation errors (empty when valid)."""
    errors = []

    def add(code, message, field=None):
        errors.append({"code": code, "message": message, "field": field})

    if not isinstance(offer, dict):
        add("offer_not_object", "offer must be an object")
        return errors
    if offer.get("schema") != SCHEMA_OFFER:
        add("offer_schema_invalid", "schema must be %s" % SCHEMA_OFFER, "schema")
    if not isinstance(offer.get("id"), str) or not offer.get("id"):
        add("offer_id_missing", "id must be a non-empty string", "id")
    kind = offer.get("kind")
    if kind not in CANONICAL_KINDS:
        add("offer_kind_invalid", "kind %r is not canonical" % (kind,), "kind")
    name = offer.get("name")
    if not isinstance(name, str) or not name:
        add("offer_name_missing", "name must be a non-empty string", "name")
    cid = offer.get("card_id")
    if cid is not None and (not isinstance(cid, int) or isinstance(cid, bool)):
        add("offer_card_id_invalid", "card_id must be an integer or null", "card_id")
    eff = offer.get("effect")
    if eff is not None:
        if not isinstance(eff, dict):
            add("offer_effect_invalid", "effect must be an object", "effect")
        else:
            eid = eff.get("engine_id")
            ok_int = isinstance(eid, int) and not isinstance(eid, bool)
            ok_str = isinstance(eid, str) and bool(eid)
            if not (ok_int or ok_str):
                add("offer_effect_engine_id_missing",
                    "effect.engine_id must be an int or a non-empty string", "effect.engine_id")
            if not isinstance(eff.get("dialect"), str) or not eff.get("dialect"):
                add("offer_effect_dialect_missing",
                    "effect.dialect must be a dialect id", "effect.dialect")
            ordv = eff.get("ordinal")
            if ordv is not None and (not isinstance(ordv, int) or isinstance(ordv, bool) or ordv < 1):
                add("offer_effect_ordinal_invalid",
                    "effect.ordinal must be a positive integer", "effect.ordinal")
            if "forced" in eff and not isinstance(eff.get("forced"), bool):
                add("offer_effect_forced_invalid",
                    "effect.forced must be a boolean", "effect.forced")
    if kind == "chain":
        if not isinstance(eff, dict):
            add("chain_offer_effect_missing", "chain offers must carry effect{}", "effect")
        elif not isinstance(eff.get("forced"), bool):
            add("chain_offer_forced_missing",
                "chain offers must carry effect.forced (boolean)", "effect.forced")
    zone = offer.get("zone")
    if zone is not None and zone not in CANONICAL_ZONES:
        add("offer_zone_invalid", "zone %r is not canonical" % (zone,), "zone")
    pos = offer.get("position")
    if pos is not None and pos not in CANONICAL_POSITIONS:
        add("offer_position_invalid", "position %r is not canonical" % (pos,), "position")
    ctrl = offer.get("controller")
    if ctrl is not None and ctrl not in ("you", "opponent"):
        add("offer_controller_invalid", "controller must be you or opponent", "controller")
    if "label" in offer and not isinstance(offer.get("label"), str):
        add("offer_label_invalid", "label must be a string when present", "label")
    if kind == "attack" and "direct_attack" in offer and not isinstance(offer.get("direct_attack"), bool):
        add("offer_direct_attack_invalid", "direct_attack must be a boolean", "direct_attack")
    card = offer.get("card")
    if card is not None:
        if not isinstance(card, dict):
            add("offer_card_invalid", "card must be the legacy card object", "card")
        else:
            card_id = card.get("id")
            if cid is not None and card_id is not None and _as_int(card_id) != cid:
                add("offer_card_id_mismatch", "card.id must equal the top-level card_id", "card.id")
            cname = card.get("name")
            if (isinstance(cname, str) and cname and isinstance(name, str) and name
                    and cname != name and name != "unknown"):
                add("offer_card_name_mismatch", "card.name must equal the top-level name", "card.name")
    return errors
