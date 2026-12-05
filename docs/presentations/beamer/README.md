# PFSM Beamer decks

Both decks are built on the
**AVVP e.V. Beamer template** (<https://github.com/apos/beamer_template_AVVP_eV>).

- `PFSM_overview.tex` — the PFSM overview deck for PiFinder and StellarMate developers.
  It has 15 main slides for a 25–30 minute talk, about 2 minutes per slide. The other slides
  sit in a *Backlog* section at the end, kept for questions and for a longer talk.
- `PFSM_vereinsabend_2026-12-03.tex` — 5-slide German talk for the AVVP club evening,
  3 December 2026. The U1 video poster on the Mount Bridge slide links to the mp4 on the
  presenter's Mac (`\PFSMvid` in the `.tex`); the poster image itself is in
  `img/video_u1_thumbnail.jpg`, so the deck builds anywhere.
  macOS Preview cannot open that link: it is sandboxed and refuses linked files. Present
  this deck in Adobe Acrobat, or open the video in QuickTime beforehand.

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

`\graphicspath` in the `.tex` looks in `img/` first, then in `../../images/…` of this repo.
`img/` holds the deck's own images:

- Real 3.3.3 screenshots, taken on stellarmate-vm on 2026-12-04; what each one shows is in
  `img/SCREENSHOTS_2026-12-04.md`:
  - `cc_status_full.png`: the whole Control Center status page.
  - `cc_mount_bridge_goto_forward.png`: the INDI Mount Bridge tile.
  - `cc_coupling_goto.png`, `cc_coupling_off.png`: the coupling row, cropped from the tile
    shots in GoTo and in Off.
  - `cc_mount_bridge_status_sky_goto_forward.png`: the Mount Bridge status card with the sky map.
  - `pifinder_lx200_view.png`: the PiFinder LX200 driver in the KStars INDI Control Panel.
- Spares, not used on a slide yet: `cc_mount_bridge_off.png`,
  `cc_mount_bridge_status_sky_off.png`, `pifinder_lx200_connection.png`,
  `pifinder_lx200_options.png`.
- Older crops from `docs/images/`: `sim_pf_c.png`, `kstars_menu.png`, `mb_diagram.png`,
  `cc_install.png` and `webmanager_full.png`. The older crops `cc_map.png`, `sim_mount_c.png`
  and `lx200_cp.png` (September) are no longer on a slide.
- `alignment_pushto_three_things.png`: the board "Alignment and Push-To: three different things",
  a frame from HowTo video P4 (2:34), cropped to the three cards.
- `video_u1_thumbnail.jpg`, the U1 video poster for the club-evening deck.

## Keeping it in sync

If the AVVP template changes upstream, re-copy `tex/ fonts/ pics/` from a fresh
checkout of `beamer_template_AVVP_eV`.
