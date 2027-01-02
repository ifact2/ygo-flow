# SPDX-License-Identifier: MIT
"""Frozen vocabularies and schema identifiers of the public ygo-hal/1 contract.

All names in this module are normative for the v1 contract
(``docs/contract/ygo-hal-1.md``).  The module is pure data and is not imported
by any runtime module of ``ygo_flow``.
"""

HAL_VERSION = "ygo-hal/1"
HAL_VERSIONS = ("ygo-hal/1",)

SCHEMA_OFFER = "ygo-hal-offer/1"
SCHEMA_PROMPT = "ygo-hal-prompt/1"
SCHEMA_CAPABILITIES = "ygo-hal-capabilities/1"
SCHEMA_STATE = "ygo-hal-state/1"
SCHEMA_GOLDEN = "ygo-hal-golden/1"
SCHEMA_EFFECT_NUMBERS_V1 = "ygo-card-effect-numbers/1"
SCHEMA_EFFECT_NUMBERS_V2 = "ygo-card-effect-numbers/2"

#: The 21 frozen canonical decision-point names (v1).  ``select_disfield`` is
#: the legacy place-selection surface: it denotes the same decision as
#: ``select_place`` (see PROMPT_ALIASES) and is kept in the vocabulary so wire
#: data that still uses it stays valid.
CANONICAL_PROMPTS = (
    "select_idle",
    "select_battle",
    "select_card",
    "select_chain",
    "select_effect_yn",
    "select_option",
    "select_position",
    "select_place",
    "select_disfield",
    "select_sum",
    "select_tribute",
    "select_unselect_card",
    "select_counter",
    "announce_card",
    "announce_number",
    "announce_attrib",
    "announce_race",
    "announce_level",
    "sort_card",
    "select_yesno",
    "rock_paper_scissors",
)

#: Alias surface -> canonical decision-point name.  Normalizers MUST resolve
#: aliases before emitting a PromptView; the alias name is never a distinct
#: decision semantic.
PROMPT_ALIASES = {"select_disfield": "select_place"}

#: Frozen canonical offer kinds (v1).  Adding a kind requires a contract
#: version bump.
CANONICAL_KINDS = (
    "summon", "spsummon", "repos", "mset", "sset", "activate", "attack",
    "battle", "mp2", "end", "card", "chain", "yes", "no", "option",
    "position", "place", "unselect", "finish", "cancel", "number",
    "attribute", "race",
)

#: Canonical zone names.  Backend location bit values (e.g. the ``card.location``
#: integer of an ocgcore-family backend) are dialect data and never canonical.
CANONICAL_ZONES = (
    "deck", "hand", "monster", "spell", "grave", "banished", "extra",
    "field", "field_zone", "pendulum",
)

#: Canonical face/position names (v1).
CANONICAL_POSITIONS = (
    "face_up_attack", "face_down_attack", "face_up_defense",
    "face_down_defense",
)

#: Frozen canonical flow op vocabulary accepted by the capability descriptor.
CANONICAL_OPS = (
    "summon", "spsummon", "activate", "chain", "chain_pass", "select_card",
    "effect_yes", "effect_no", "option", "position", "place", "attack",
    "battle", "mp2", "end_battle", "end", "set_monster", "set_spell",
    "reposition", "announce", "assert", "phase", "scope", "opponent",
)

#: State recovery capability levels (H2).  ``none`` means no mid-duel restore.
SNAPSHOT_MODES = ("live_heap", "clone", "replay_seed", "none")

#: Conformance levels (H2/H3).
CONFORMANCE_LEVELS = ("C0", "C1", "C2")

#: Adapter profiles.  v1 requires ``batch-dryrun`` only (H8); ``interactive``
#: is reserved for a later version that has a live consumer.
PROFILES = ("batch-dryrun", "interactive")

#: ``unsupported_prompt_policy`` has exactly one legal v1 value.
UNSUPPORTED_PROMPT_POLICY = "interrupt"

#: Reference feature flag names (v1).  Other boolean flags are allowed; these
#: are the ones the reference backend reports.
FEATURE_NAMES = (
    "chain_owners", "forced_chain", "optimistic_unknown",
    "default_overrides", "track_defaults", "assert", "phase_anchor",
    "scope_opponent_drive", "announce", "expanded_prompts",
)

#: Context keys every state handle must expose (canonical context fields).
STATE_CONTEXT_KEYS = ("view_player", "phase", "turn_player", "turn")

#: Pins required per snapshot mode (v1).  See the spec section on state handles.
REQUIRED_PINS = {
    "live_heap": ("engine_build", "snapshot_format", "message_set"),
    "clone": ("engine_build", "message_set"),
    "replay_seed": ("message_set", "scripts", "cdb", "seed"),
}

#: Pins that are strongly recommended (warned about when absent) for a mode.
RECOMMENDED_PINS = {
    "live_heap": ("scripts", "cdb"),
    "clone": ("scripts", "cdb"),
    "replay_seed": (),
}
