# SPDX-License-Identifier: MIT
"""ygo-hal/1 reference skeleton: backend adapter contract normalization.

Standalone, standard-library only, and deliberately NOT wired into the flow
compiler or runtime: nothing in ``ygo_flow`` imports this package, and this
package imports nothing from the rest of ``ygo_flow``.  It implements the
normalized data model of the public contract ``docs/contract/ygo-hal-1.md``
(structured offers, prompt views + dialect tables, effect-identifier
dialects, capabilities/conformance, state handles, golden runner) so backends
and hosts can exercise the contract offline with synthetic fixtures.

Typical offline use::

    from ygo_flow import hal
    table = hal.reference_ocgcore_fluoro_table()
    normalizer = hal.PromptNormalizer(table)
    views = normalizer.feed({'message': 'YGOProMsgSelectChain', 'offers': [...]})
"""
from . import capabilities, dialects, golden, offers, prompts, state, vocabulary
from .capabilities import (
    assess_conformance, make_capabilities, negotiate, validate_capabilities,
)
from .dialects import (
    EFFECT_DIALECTS, canonical_sha256, decorate_flow, registered_dialects,
    resolve_effect,
)
from .golden import (
    GoldenError, compare_tier_a_case, compare_tier_b_case, golden_report,
    load_suite, run_and_report, run_golden_suite, validate_suite,
)
from .offers import (
    OfferValidationError, direct_only_matches, desc_contains_matches,
    effect_dialect, effect_engine_id, effect_forced, effect_ordinal,
    normalize_offer, normalize_offers, offer_atk, offer_card_id, offer_name,
    validate_offer,
)
from .prompts import (
    PromptDialectTable, PromptNormalizer, SequenceRule, canonical_prompt,
    expand_mask, reference_ocgcore_fluoro_table,
)
from .state import (
    StateError, legacy_fields_from_state, make_state_handle,
    state_from_snapshot_fields, verify_state_handle,
)
from .vocabulary import (
    CANONICAL_KINDS, CANONICAL_OPS, CANONICAL_POSITIONS, CANONICAL_PROMPTS,
    CANONICAL_ZONES, HAL_VERSION, HAL_VERSIONS, PROMPT_ALIASES, SCHEMA_CAPABILITIES,
    SCHEMA_EFFECT_NUMBERS_V1, SCHEMA_EFFECT_NUMBERS_V2, SCHEMA_GOLDEN,
    SCHEMA_OFFER, SCHEMA_PROMPT, SCHEMA_STATE, SNAPSHOT_MODES,
)

__all__ = [
    "capabilities", "dialects", "golden", "offers", "prompts", "state", "vocabulary",
    "assess_conformance", "make_capabilities", "negotiate", "validate_capabilities",
    "EFFECT_DIALECTS", "canonical_sha256", "decorate_flow", "registered_dialects",
    "resolve_effect", "GoldenError", "compare_tier_a_case", "compare_tier_b_case",
    "golden_report", "load_suite", "run_and_report", "run_golden_suite",
    "validate_suite", "OfferValidationError", "direct_only_matches",
    "desc_contains_matches", "normalize_offer", "normalize_offers", "offer_atk",
    "offer_card_id", "offer_name", "validate_offer", "effect_dialect",
    "effect_engine_id", "effect_forced", "effect_ordinal", "PromptDialectTable",
    "PromptNormalizer", "SequenceRule", "canonical_prompt", "expand_mask",
    "reference_ocgcore_fluoro_table", "StateError", "legacy_fields_from_state",
    "make_state_handle", "state_from_snapshot_fields", "verify_state_handle",
    "CANONICAL_KINDS", "CANONICAL_OPS", "CANONICAL_POSITIONS", "CANONICAL_PROMPTS",
    "CANONICAL_ZONES", "HAL_VERSION", "HAL_VERSIONS", "PROMPT_ALIASES",
    "SCHEMA_CAPABILITIES", "SCHEMA_EFFECT_NUMBERS_V1", "SCHEMA_EFFECT_NUMBERS_V2",
    "SCHEMA_GOLDEN", "SCHEMA_OFFER", "SCHEMA_PROMPT", "SCHEMA_STATE", "SNAPSHOT_MODES",
]
