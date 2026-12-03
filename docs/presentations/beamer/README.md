# Beamer version of the PFSM overview deck

`PFSM_overview.tex` — the PFSM overview deck, built on the
**AVVP e.V. Beamer template** (<https://github.com/apos/beamer_template_AVVP_eV>).

## Build

Needs a full TeX Live / MacTeX (LuaLaTeX). No `biber` step.

```bash
./build.sh                    # builds both PFSM_overview.pdf (dark) and PFSM_overview_light.pdf
```

Dark only: `latexmk -lualatex PFSM_overview.tex` (run twice).
Light only: `lualatex -jobname=PFSM_overview_light "\def\PFSMlightbuild{}\input{PFSM_overview}"` (twice).

Output: `PFSM_overview.pdf`.

## What is vendored here

Copied verbatim from the template repo so the deck builds standalone:

- `tex/avvp_beamer_preamble.tex` — theme, fonts, agenda bar, footer, dark/light macros
- `fonts/` — Exo 2 (body) + Share Tech Mono (titles)
- `pics/` — AVVP logos, CC icon, dark background

Screenshots are **not** copied — `\graphicspath` in the `.tex` points at
`../../images/…` in this repo. `img/` holds the few pre-cropped regions the deck needs
(`cc_map.png`, `sim_mount_c.png`, `sim_pf_c.png`, cropped from `docs/images/`).

## Keeping it in sync

If the AVVP template changes upstream, re-copy `tex/ fonts/ pics/` from a fresh
checkout of `beamer_template_AVVP_eV`.
