# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Synthetic card database and observation helpers for the unit tests.

Nothing here is real Yu-Gi-Oh! card data: the ids, names, stats and type bits
below are invented only for these tests.  A synthetic database keeps CI free
of any third-party card data (cards.cdb, Lua scripts, strings, limit lists).
"""
import os
import sqlite3

# Synthetic card ids (invented; chosen far away from real card numbers).
SCOUT = 900001       # normal-summonable effect monster
COURIER = 900002     # second normal-summonable effect monster
CHIMERA = 900003     # fusion monster (needs spsummon, not a normal summon)
SPELL = 900004       # quick-play spell
COLOSSUS = 900005    # level-7 monster (needs two tributes)

# (id, name, type bits, atk, def, level)
FIXTURE_CARDS = [
    (SCOUT, "Fixture Scout", 0x21, 0, 0, 1),
    (COURIER, "Fixture Courier", 0x21, 0, 0, 1),
    (CHIMERA, "Fixture Chimera", 0x41, 2500, 2000, 2),
    (SPELL, "Fixture Quick Spell", 0x10002, 0, 0, 0),
    (COLOSSUS, "Fixture Colossus", 0x1, 2500, 2000, 7),
]

# The ids put in the synthetic deck used by validation tests.
DECK_IDS = frozenset((SCOUT, COURIER, CHIMERA))


def build_cards_cdb(path):
    """Write a minimal cards.cdb-compatible sqlite file to *path*."""
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE texts (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("CREATE TABLE datas (id INTEGER PRIMARY KEY, type INTEGER, "
                     "atk INTEGER, def INTEGER, level INTEGER)")
        for cid, name, raw_type, atk, defense, level in FIXTURE_CARDS:
            conn.execute("INSERT INTO texts VALUES (?, ?)", (cid, name))
            conn.execute("INSERT INTO datas VALUES (?, ?, ?, ?, ?)",
                         (cid, raw_type, atk, defense, level))
        conn.commit()
    finally:
        conn.close()
    return path


def make_obs(hand_names=("Fixture Scout",), extra_names=("Fixture Chimera",)):
    """A small observation in the shape consumed by flow_check."""
    hand = []
    for i, name in enumerate(hand_names):
        hand.append({"known": True, "seq": i, "position": "face_up_attack",
                     "controller": "you", "id": SCOUT + i, "name": name,
                     "types": ["monster", "effect"], "atk": 0, "def": 0, "level": 1})
    extra = []
    for i, name in enumerate(extra_names):
        extra.append({"known": True, "seq": i, "position": "face_down_attack",
                      "controller": "you", "id": CHIMERA + i, "name": name,
                      "types": ["monster"], "atk": 2500, "def": 2000, "level": 2})
    return {
        "turn": 1, "phase": "Main1", "turn_player": "you",
        "you": {"lp": 8000, "hand": hand, "deck_count": 33, "extra_deck": extra,
                "monster_zones": [], "spell_zones": [],
                "graveyard": [], "banished": []},
        "opponent": {"lp": 8000, "hand_count": 5, "deck_count": 35, "extra_count": 15,
                     "monster_zones": [], "spell_zones": [],
                     "graveyard": [], "banished": []},
        "chain": [],
    }


def write_deck(path, ids):
    """Write a tiny .ydk-style deck file (card ids only)."""
    with open(path, "w", encoding="utf-8") as f:
        f.write("#main\n")
        for cid in ids:
            f.write("%d\n" % cid)
    return path
