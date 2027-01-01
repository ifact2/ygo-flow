# Third-party notices and provenance

This repository contains no bundled third-party source code, card database,
card scripts, card text, images or other game assets.  The files under
`examples/flows/` (3.0 text teaching flows) and `examples/decks/` (starter deck
card-ID lists) are original YgoPlayer example/strategy data and are covered by
the repository LICENSE (MIT).  Card names that appear in
flow descriptions or skill text are nominative references; the card data
itself lives in a `cards.cdb` that *you* supply.

## Projects this work refers to or interoperates with (none are bundled)

| Project | License | Relationship |
| --- | --- | --- |
| YgoPlayer (private workspace) | not published / no license | Original project; this repository is a whitelisted extraction licensed separately under MIT (© 2026 YgoPlayer contributors). |
| WindBot / YGOSharp (IceYGO/windbot, ElderLich/SKYNET) | MIT | The legal-action "offer" shapes and prompt names used by the executor mirror the WindBot bridge protocol. No WindBot source is included here. |
| koishipro-core.js (purerosefallen/koishipro-core.js v1.5.5, MIT) | MIT (wrapper) | Not included. The optional engine-backed dry-run lives in the separate `ygo-flow-dryrun` skeleton, which is forked from it. Its bundled ocgcore WASM is distributed there under AGPL-3.0-or-later (conservative treatment of a GPL-2.0-or-later build source); see its THIRD_PARTY_NOTICES. |
| ProjectIgnis CardScripts / Distribution / BabelCDB / LFLists | AGPL-3.0 / other | Not included, not required for the unit tests. Users obtain any card data, scripts or limit lists themselves and are responsible for their licenses. |
| ygopro-msg-encode | MIT | Not included; used only by the separate dry-run skeleton. |

## Game data and trademarks

Yu-Gi-Oh! and related names are trademarks of Konami Digital Entertainment.
This project is unofficial and is not affiliated with, endorsed by, or
sponsored by Konami.  No official artwork, logos, card images, screenshots,
card scripts, `strings.conf` or `lflist.conf` are distributed here.

## Why no cards.cdb is shipped

The `cards.cdb` format and its contents belong to the game ecosystem, not to
this project.  The unit tests build a tiny synthetic database with invented
card names and numbers (see `tests/fixture_db.py`), so no real card data is
needed to run them.  For real flows you must supply your own `cards.cdb` and
deck lists; the example flow names follow a Chinese-language card database, so
rename or adapt them to whatever database you use.
