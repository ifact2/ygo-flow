# Card contract extractor

`build_card_contracts.py` statically extracts `ygo-card-contract/1` behaviour
contracts (timings, costs, selection prompts and their filters) from OCGCore Lua
scripts and `cards.cdb`.  Standard library only; it does not execute Lua and
does not need a duel engine.

## Bring your own card data

This directory ships **no** card scripts, card database, card text or generated
contracts.  Point the tool at your own YGOPro data directory:

```bash
python tools/card_contract_extractor/build_card_contracts.py \
  --ygopro-dir /path/to/ygopro --card 12345678 --out local-contracts
```

`12345678` is a placeholder card id.  Output defaults to `./card_contracts/`
(gitignored) and contains data derived from the upstream database and scripts:
keep it local and do not redistribute it.  See
[docs/card-contract-extractor.md](../../docs/card-contract-extractor.md) for the
full CLI, output schema and data-license notes.

Tests: `python -m unittest tests.test_card_contract_extractor -v` (synthetic
Lua and cards.cdb only).
