#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Validate examples/flows/*.flow with the public text DSL parser/compiler.

Card names in the examples are illustrative (OCG card names); this repository
ships no card data.  Pass your own cards.cdb (or point YGOPRO_DIR at a YGOPro
directory) to resolve them; without card data only syntax/static checks run.

Opponent-response examples (03-*) are compiled with opponent_response=True.
Exit status is 0 only when every flow parses and compiles with ok=true.

Usage:
    python scripts/validate_examples.py [/path/to/cards.cdb]
"""
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from ygo_flow import flow, flow_compile, flow_text  # noqa: E402


def _resolve_cdb(value):
    if not value:
        return None
    cand = value if os.path.isfile(value) else os.path.join(value, "cards.cdb")
    return cand if os.path.isfile(cand) else None


def main(argv):
    raw = argv[1] if len(argv) > 1 else os.environ.get("YGOPRO_DIR")
    cdb_path = _resolve_cdb(raw)
    if raw and not cdb_path:
        print(json.dumps({"error": "cards.cdb not found", "input": raw}, ensure_ascii=False))
        return 2
    db = flow.CardDB(cdb_path) if cdb_path else None
    files = sorted(glob.glob(os.path.join(ROOT, "examples", "flows", "*.flow")))
    rows = []
    ok = True
    for path in files:
        name = os.path.basename(path)
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
        opponent_response = name.startswith("03-")
        try:
            flow_text.parse_flow_text(text, card_db=db)
            res = flow_compile.compile_flow_text(
                text, deck="ExampleDeck", card_db=db,
                opponent_response=opponent_response)
            row = {"file": name, "ok": bool(res.get("ok")),
                   "errors": res.get("errors") or [],
                   "opponent_response": opponent_response,
                   "card_db": bool(db)}
            macro = res.get("macro_expansion")
            if isinstance(macro, dict):
                row["macro_expansion"] = {k: macro.get(k) for k in
                                         ("strategy", "verified", "needs_engine")}
            if not row["ok"]:
                ok = False
        except Exception as exc:  # parser/compiler diagnostics are data
            ok = False
            row = {"file": name, "ok": False,
                   "errors": [{"code": type(exc).__name__,
                               "message": str(exc)[:300]}]}
        rows.append(row)
    print(json.dumps({"schema": "ygo-flow-validation/1", "cdb": cdb_path,
                      "valid_all": ok, "count": len(rows), "rows": rows},
                     ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
