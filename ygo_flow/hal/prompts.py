# SPDX-License-Identifier: MIT
"""Prompt normalization: canonical PromptView + per-backend dialect tables.

A dialect table maps decoded engine prompts (message name -> params + raw
offers) onto the 21 frozen canonical decision points (H5) and owns 1:N
sequence normalization.  Unmapped messages fail closed to
``unsupported_prompt`` (never guessed).  Tables are versioned data keyed by
message-set family/version; the table shipped here is the reference instance.
"""
import copy
from dataclasses import dataclass, field
from typing import Callable, Mapping, Optional, Tuple

from .offers import OfferValidationError, normalize_offer
from .vocabulary import CANONICAL_PROMPTS, PROMPT_ALIASES, SCHEMA_PROMPT

#: ocgcore attribute bit names (bits 0..6) used to expand announce_attrib masks.
ATTRIBUTE_BIT_NAMES = ("earth", "water", "fire", "wind", "light", "dark", "divine")


def canonical_prompt(name):
    """Return the canonical decision-point name for ``name``, or None."""
    if not isinstance(name, str) or not name:
        return None
    target = PROMPT_ALIASES.get(name, name)
    if target in CANONICAL_PROMPTS and target not in PROMPT_ALIASES:
        return target
    return None


def expand_mask(mask, bit_names=()):
    """Decode a bit mask into a structured value list (never left to consumers)."""
    if not isinstance(mask, int) or isinstance(mask, bool) or mask < 0:
        return []
    out = []
    for bit in range(32):
        if mask & (1 << bit):
            if bit < len(bit_names) and bit_names[bit]:
                out.append(bit_names[bit])
            else:
                out.append(bit)
    return out


@dataclass(frozen=True)
class SequenceRule:
    """One canonical decision produced by N consecutive engine prompts.

    ``messages`` is the ordered engine message-name tuple.  ``when`` decides
    semantic equivalence (returning False routes the whole sequence to
    ``unsupported_prompt``: never silently merge different decisions).
    ``combine`` receives the raw prompt dicts and returns the raw view
    (``{"params": ..., "offers": [...]}``) for the canonical decision; when
    omitted the last prompt's view is used.
    """

    rule_id: str
    messages: Tuple[str, ...]
    canonical: str
    when: Optional[Callable[[Tuple[dict, ...]], bool]] = None
    combine: Optional[Callable[[Tuple[dict, ...]], dict]] = None


@dataclass(frozen=True)
class PromptDialectTable:
    """Versioned per-backend prompt mapping (data, not behaviour)."""

    family: str
    version: str
    mapping: Mapping[str, str] = field(default_factory=dict)
    sequences: Tuple[SequenceRule, ...] = ()
    location_zones: Mapping[int, str] = field(default_factory=dict)
    mask_lists: Tuple[Tuple[str, str, str, Tuple[str, ...]], ...] = ()



class PromptNormalizer:
    """Feed decoded engine prompts, get canonical PromptViews (0..N per feed).

    Raw prompt shape (what an adapter's decoder hands over)::

        {'message': '<engine message name>',
         'params': {...},
         'offers': [<legacy offer dicts, optionally with a 'facts' sub-dict>],
         'offer_facts': {...default facts for all offers...}}

    Every returned item is either a canonical PromptView (``ok: True``) or a
    fail-closed error record (``ok: False`` with ``code`` =
    ``unsupported_prompt`` / ``prompt_sequence_incomplete``).
    """

    def __init__(self, table, *, default_dialect='ocgcore-fluoro'):
        if not isinstance(table, PromptDialectTable):
            raise TypeError("table must be a PromptDialectTable")
        self.table = table
        self.default_dialect = default_dialect
        self._pending = []

    def reset(self):
        self._pending = []

    def _message_set(self):
        return {"family": self.table.family, "version": self.table.version}

    def _zone_of(self, location):
        try:
            return self.table.location_zones.get(int(location))
        except (TypeError, ValueError):
            return None

    def _normalize_raw_offers(self, raw_offers, default_facts=None):
        out = []
        for item in raw_offers or []:
            if not isinstance(item, dict):
                raise OfferValidationError("offer_not_object", "offer must be an object")
            facts = item.get("facts")
            if not isinstance(facts, dict):
                facts = default_facts
            out.append(normalize_offer(item, facts=facts, zone_of=self._zone_of,
                                       default_dialect=self.default_dialect))
        return out

    def _expand_params(self, prompt, params):
        for (p, mask_field, list_field, bit_names) in self.table.mask_lists:
            if p != prompt:
                continue
            mask = params.get(mask_field)
            if isinstance(mask, int) and not isinstance(mask, bool) and list_field not in params:
                params[list_field] = expand_mask(mask, bit_names)
        return params

    def _view(self, prompt, raw, source_messages):
        raw_params = raw.get('params')
        params = copy.deepcopy(raw_params) if isinstance(raw_params, dict) else {}
        offers = self._normalize_raw_offers(raw.get('offers'), raw.get('offer_facts'))
        params = self._expand_params(prompt, params)
        return {
            "schema": SCHEMA_PROMPT,
            "ok": True,
            "prompt": prompt,
            "params": params,
            "offers": offers,
            "source_messages": list(source_messages),
            "message_set": self._message_set(),
        }

    def _error(self, code, prompt, message, source_messages):
        return {
            "schema": SCHEMA_PROMPT,
            "ok": False,
            "code": code,
            "prompt": prompt,
            "message": message,
            "source_messages": list(source_messages),
            "message_set": self._message_set(),
        }

    def _incomplete(self, stalled):
        names = [p.get('message') for p in stalled]
        return self._error(
            "prompt_sequence_incomplete",
            "unknown:" + str(names[0]),
            "engine sequence %r ended before completing a canonical decision" % (names,),
            names)

    def feed(self, raw_prompt):
        """Feed one decoded engine prompt; return the canonical views emitted now."""
        if not isinstance(raw_prompt, dict):
            return [self._error("unsupported_prompt", "unknown:?",
                                "engine prompt must be an object", [])]
        message = raw_prompt.get('message')
        pending = self._pending + [raw_prompt]
        pending_names = tuple(p.get('message') for p in pending)
        # 1) continue a 1:N sequence rule, when one starts with this prefix
        for rule in self.table.sequences:
            if not rule.messages or pending_names != tuple(rule.messages[:len(pending_names)]):
                continue
            if len(pending_names) < len(rule.messages):
                self._pending = pending
                return []
            self._pending = []
            try:
                semantic = True if rule.when is None else bool(rule.when(tuple(pending)))
            except Exception:
                semantic = False
            if not semantic:
                names = [p.get('message') for p in pending]
                return [self._error(
                    "unsupported_prompt",
                    "unknown:" + str(names[-1]),
                    "engine sequence %r is not semantically equivalent to canonical %r" % (names, rule.canonical),
                    names)]
            raw = rule.combine(tuple(pending)) if rule.combine is not None else pending[-1]
            if not isinstance(raw, dict):
                raw = {}
            names = [p.get('message') for p in pending]
            return [self._view(rule.canonical, raw, names)]
        emitted = []
        # 2) a started sequence did not continue: close it without guessing
        if self._pending:
            stalled = self._pending
            self._pending = []
            first = stalled[0]
            target = self.table.mapping.get(first.get('message'))
            standalone = canonical_prompt(target) if target else None
            if standalone:
                emitted.append(self._view(standalone, first, [first.get('message')]))
            else:
                emitted.append(self._incomplete(stalled))
        # 3) the current prompt stands alone when its message maps
        target = self.table.mapping.get(message) if isinstance(message, str) else None
        canonical = canonical_prompt(target) if target else None
        if canonical is None:
            name = message if isinstance(message, str) and message else '?'
            emitted.append(self._error(
                "unsupported_prompt",
                "unknown:" + name,
                "engine prompt %r is not mapped by dialect table %s@%s"
                % (message, self.table.family, self.table.version),
                [message]))
            return emitted
        emitted.append(self._view(canonical, raw_prompt, [message]))
        return emitted

    def flush(self):
        """End of stream: a still-open sequence is an explicit error."""
        if not self._pending:
            return []
        stalled = self._pending
        self._pending = []
        return [self._incomplete(stalled)]


def reference_ocgcore_fluoro_table():
    """Reference message-set dialect table for the ocgcore/fluoro lineage.

    The 20 engine message names map onto the 20 canonical decision names they
    directly denote (``YGOProMsgSelectDisField`` is the legacy place-prompt
    surface and maps to ``select_place``; ``select_disfield`` itself is the
    wire alias of that same decision).  Location bit values are dialect data.
    """
    mapping = {
        "YGOProMsgSelectIdleCmd": "select_idle",
        "YGOProMsgSelectBattleCmd": "select_battle",
        "YGOProMsgSelectCard": "select_card",
        "YGOProMsgSelectChain": "select_chain",
        "YGOProMsgSelectEffectYn": "select_effect_yn",
        "YGOProMsgSelectOption": "select_option",
        "YGOProMsgSelectPosition": "select_position",
        "YGOProMsgSelectPlace": "select_place",
        "YGOProMsgSelectDisField": "select_place",
        "YGOProMsgSelectSum": "select_sum",
        "YGOProMsgSelectTribute": "select_tribute",
        "YGOProMsgSelectUnselectCard": "select_unselect_card",
        "YGOProMsgSelectCounter": "select_counter",
        "YGOProMsgAnnounceCard": "announce_card",
        "YGOProMsgAnnounceNumber": "announce_number",
        "YGOProMsgAnnounceAttrib": "announce_attrib",
        "YGOProMsgAnnounceRace": "announce_race",
        "YGOProMsgAnnounceLevel": "announce_level",
        "YGOProMsgSortCard": "sort_card",
        "YGOProMsgSelectYesNo": "select_yesno",
        "YGOProMsgRockPaperScissors": "rock_paper_scissors",
    }
    location_zones = {
        1: "deck", 2: "hand", 4: "monster", 8: "spell", 12: "field",
        16: "grave", 32: "banished", 64: "extra", 256: "field_zone",
        512: "pendulum",
    }
    mask_lists = (
        ("announce_attrib", "available", "attributes", ATTRIBUTE_BIT_NAMES),
        ("announce_race", "available", "races", ()),
    )
    return PromptDialectTable(
        family="ocgcore-fluoro",
        version="reference",
        mapping=mapping,
        sequences=(),
        location_zones=location_zones,
        mask_lists=mask_lists,
    )
