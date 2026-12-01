# Concept: Sync, corrections and pointing models - who holds the model, and what a correction may change

Status: **draft for evaluation** (2026-12-01). Nothing here is decided except the interim rule in §6. No research done yet - the open
questions in §5 are the work list. Issue: #747 (enhancement). Origin: bug #744.

## 1. Overview

The Mount Bridge uses one INDI operation - `ON_COORD_SET=SYNC` - for two different jobs:

| Job | What it means | Should it change a pointing model? |
|---|---|---|
| **Alignment point** | "Here is a verified star position, learn it" - deliberate, spread over the sky (Multi-Point Alignment, a PiFinder Align, an Ekos plate solve) | yes |
| **Landing correction** | "The GoTo landed a few arcminutes beside the target, put it on the target" - local, after every GoTo | no - at most replace what the model already knows *at this place* |

Today both are a Sync. Whether a Sync adds a model point, replaces one, or only shifts the reported position depends on who holds the
model and how it was started. Where a Sync adds a point, every landing correction makes the model grow, and a model with many close,
noisy points points worse away from them. That is #744.

## 2. What is known (state 2026-12-01)

1. **Bridge:** sends a Sync at 12 places, most of them automatic: arrival refinement and holding correction in `handleGotoForward`,
   `handleAutoCorrectGoto`, `handleRepositionDetection` (after a hand move), `handlePiFinderAlignSync`, `TimerHit`,
   `handleMultiPointAlignment`; on request "Sync mount from PiFinder" and others. `MOUNT_OWN_ALIGNMENT` (since 3.1.0) lets a listed
   mount never be synced automatically - on/off per mount, no middle way.
2. **Telescope Simulator (INDI 2.2.5, `telescope_simulator.cpp`, `libs/alignment/`):** every Sync is stored as an alignment point.
   An older point is replaced only within 0.1 % (RA within 0.024 h and Dec within 0.18 deg, or direction vector within 0.001, about
   3.4'); everything further away is appended. The math plugins: 1 point = offset, 2 = two-star, 3 = exact transform, more = convex
   hull of triangles, a GoTo uses the triangle around its target. The subsystem can edit the set from a client
   (`ALIGNMENT_POINTSET_ACTION`: APPEND, INSERT, EDIT, DELETE, CLEAR, READ; `ALIGNMENT_POINTSET_CURRENT_ENTRY`; `..._COMMIT`).
3. **OnStep (firmware source, 2026-11-27/28, see `mount_bridge_multistar_alignment.md` §4.5):** `:CM#` adds a model star only while an
   alignment started with `:An#` runs; otherwise it only moves the reported position and leaves the model alone.
4. **Measured in the simulator (bm 00247 §5, §8):** with accumulated sync points (SVD) GoTos land 2 to 10' beside the target; with a
   freshly cleared model 0.0'. Twelve accumulated points made 2 of 3 test runs fail; cleared before each run: 9 of 9 passed.
5. **Not known:** how other mount drivers and firmwares treat a Sync; whether KStars/Ekos keeps a pointing model of its own and how it
   combines with the mount's (already open in `mount_bridge_multistar_alignment.md` §4.5, "hopefully they don't get in each other's way").

## 3. Where an alignment can come from

The case distinction the owner asked for (2026-12-01). Each source may feed a different model holder:

| Source of the alignment | Typical path | Model holder (to be clarified per mount) |
|---|---|---|
| **Hand controller** at the mount | star alignment on the mount itself, KStars only sees the result | mount firmware |
| **KStars / Ekos** | Ekos Align (plate solve, "Sync" or "Slew to target"), StellarMate app "GO" | mount firmware via INDI Sync, or a KStars/Ekos model (open) |
| **PiFinder** | PiFinder Align, Push-To, Bridge corrections | mount firmware via INDI Sync (today) |
| **Bridge GoTo correction** | arrival refinement after a GoTo | must not grow any model (§1) |
| **INDI driver** with Alignment Subsystem | driver-side model from Syncs (Telescope Simulator, other drivers: open) | INDI driver |

## 4. Target behaviour (proposal, to be evaluated)

1. A landing correction never adds an alignment point. It either corrects without a Sync (interim, §6) or replaces the point the
   model already has near this place (radius to be decided), depending on the model holder.
2. A deliberate alignment (Multi-Point Alignment, PiFinder Align, Ekos solve) goes to exactly one model holder, chosen per mount.
3. The Bridge knows, per mount driver, which holder applies and what a Sync does there - a small table in the Bridge or the Control
   Center, filled from §5.
4. The Control Center shows which model is in use and how many points it has, where the driver reports it.

## 5. Questions to clarify (no research done yet)

**Model holders**

1. Which INDI mount drivers exist in the INDI package that StellarMate OS ships, and which of them keep a pointing model (own firmware
   model, INDI Alignment Subsystem, none)?
2. For each: what does a plain INDI Sync do - add a point, replace a nearby one, or only shift the position?
3. Does KStars/Ekos keep its own pointing model? If yes: does it apply on top of the mount's model, and does a Bridge Sync reach it?
4. For the mounts common on the market (OnStep, SkyWatcher/EQMod and SynScan, iOptron, Celestron, Meade/LX200, 10Micron, ZWO AM): does
   the mount have its own model, can it be read and edited over INDI, and how does it work with KStars?

**Corrections**

5. Which of the 12 Bridge Syncs are landing corrections and which are deliberate alignments? Proposal to check: refinement and holding
   correction = correction; PiFinder Align, Multi-Point Alignment, "Sync mount from PiFinder" = alignment; reposition after a hand move =
   open.
6. Correction without Sync (§6): the mount's reported position stays off by the residual - KStars then shows the mount beside the real
   position, and mount and PiFinder stay apart by that residual. Acceptable, or must the reported position be corrected too?
7. "Replace instead of add": which radius counts as "the same place" - fixed (degrees), or relative to the point density?
8. Where a model can be edited (INDI Alignment Subsystem): should the Bridge delete the neighbours of a new point, or only ever use
   corrections without Sync and leave the model to deliberate alignments?

**Alignment source**

9. When the user aligns at the hand controller, the Bridge must not overwrite that model with its own Syncs - is `MOUNT_OWN_ALIGNMENT`
   enough, or does the Bridge need to detect it?
10. When Ekos Align and PiFinder both align (StellarMate app "GO" and a PiFinder Align), which one wins, and can they work against each
    other?

**Tests**

11. The regression run must not depend on accumulated simulator points: clear the model before every live scenario, or count points
    and report them?

## 6. Interim rule until this concept is decided (owner, 2026-12-01)

"Bis dahin: A umsetzen" - a landing correction after a GoTo sends no Sync. The Bridge sends a second GoTo to the target shifted by the
measured offset between mount and PiFinder. Deliberate alignments (§5 question 5) keep their Sync.

## 7. Relationship to other concepts

- `mount_bridge_multistar_alignment.md` §4.5 and §5 (ADR): Sync vs. an "Align" primitive, the KStars-model question, the OnStep
  correction of 2026-11-27/28.
- `pifinder_mount_model_cloud_tracking.md` §4 and §5: the proposed LX200 "Align" command, who holds the model.
- `mount_bridge_reposition_detection.md`: the Sync after an external move.
- `mount_bridge_sync_on_pifinder_align.md`: the Sync on a confirmed PiFinder Align.

## 8. Effort / order

1. Interim rule §6 (small to medium, Bridge only).
2. Research §5 questions 1 to 4 (desk research, no hardware).
3. Decide §4 with the owner, then the per-driver table and the Bridge changes.
4. Tests: §5 question 11.
