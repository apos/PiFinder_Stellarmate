# PFSM Beamer decks

Both decks are built on the
**AVVP e.V. Beamer template** (<https://github.com/apos/beamer_template_AVVP_eV>).

- `PFSM_overview.tex` — the PFSM overview deck for PiFinder and StellarMate developers.
- `PFSM_vereinsabend_2026-12-03.tex` — 5-slide German talk for the AVVP club evening,
  3 December 2026. The U1 video poster on the Mount Bridge slide links to the mp4 on the
  presenter's Mac (`\PFSMvid` in the `.tex`); the poster image itself is in
  `img/video_u1_thumbnail.jpg`, so the deck builds anywhere.

## Build

Needs a full TeX Live / MacTeX (LuaLaTeX). No `biber` step.

```bash
./build.sh                    # builds both PFSM_overview.pdf (dark) and PFSM_overview_light.pdf
```

Dark only: `latexmk -lualatex PFSM_overview.tex` (run twice).
Light only: `lualatex -jobname=PFSM_overview_light "\def\PFSMlightbuild{}\input{PFSM_overview}"` (twice).

Output: `PFSM_overview.pdf`.

Club-evening deck: `lualatex PFSM_vereinsabend_2026-12-03.tex` (twice).
Output: `PFSM_vereinsabend_2026-12-03.pdf` (committed, see `.gitignore`).

## What is vendored here

Copied verbatim from the template repo so the deck builds standalone:

- `tex/avvp_beamer_preamble.tex` — theme, fonts, agenda bar, footer, dark/light macros
- `fonts/` — Exo 2 (body) + Share Tech Mono (titles)
- `pics/` — AVVP logos, CC icon, dark background

Screenshots are **not** copied — `\graphicspath` in the `.tex` points at
`../../images/…` in this repo. `img/` holds the few pre-cropped regions the deck needs
(`cc_map.png`, `sim_mount_c.png`, `sim_pf_c.png`, cropped from `docs/images/`), plus the
U1 video poster `video_u1_thumbnail.jpg` for the club-evening deck.

## Keeping it in sync

If the AVVP template changes upstream, re-copy `tex/ fonts/ pics/` from a fresh
checkout of `beamer_template_AVVP_eV`.
