#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Validate examples/flows/*.json against a cards.cdb and deck .ydk files.

You supply the card data; this repository ships none.  Usage:

    python scripts/validate_examples.py /path/to/cards.cdb [decks_dir]

decks_dir defaults to examples/decks.  Exit status is 0 only when every flow
validates.
"""
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from ygo_flow import flow  # noqa: E402


def deck_ids(path):
    ids = set()
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if s.isdigit():
                ids.add(int(s))
    return ids


def main(argv):
    cdb_path = argv[1] if len(argv) > 1 else "/path/to/cards.cdb"
    decks_dir = argv[2] if len(argv) > 2 else os.path.join(ROOT, "examples", "decks")
    db = flow.CardDB(cdb_path)
    files = sorted(glob.glob(os.path.join(ROOT, "examples", "flows", "*.json")))
    rows = []
    ok = True
    for p in files:
        with open(p, "r", encoding="utf-8") as f:
            doc = json.load(f)
        deck = doc.get("deck")
        ydk = os.path.join(decks_dir, "AI_" + str(deck) + ".ydk")
        if not os.path.exists(ydk):
            ydk = os.path.join(decks_dir, str(deck) + ".ydk")
        ids = deck_ids(ydk) if os.path.exists(ydk) else set()
        try:
            flow.validate_flow(doc, deck=deck, card_db=db, deck_ids=ids)
            rows.append({"file": os.path.basename(p), "flow_id": doc.get("id"),
                         "deck": deck, "deck_cards": len(ids), "valid": True})
        except flow.FlowError as exc:
            ok = False
            rows.append({"file": os.path.basename(p), "flow_id": doc.get("id"),
                         "deck": deck, "deck_cards": len(ids), "valid": False,
                         "errors": exc.errors})
    print(json.dumps({"schema": "ygo-flow-validation/1", "cdb": cdb_path,
                      "decks_dir": decks_dir, "valid_all": ok,
                      "count": len(rows), "rows": rows}, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
