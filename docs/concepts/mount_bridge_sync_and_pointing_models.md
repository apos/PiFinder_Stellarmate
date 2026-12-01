# Concept: Sync, corrections and pointing models - who holds the model, and what a correction may change

Status: **draft for evaluation** (2026-12-01, corrected the same day after measurements, §2 item 5). Nothing here is decided except
the interim rule in §6. Desk research not done yet - the open questions in §5 are the work list. Issue: #747 (enhancement). Origin:
bug #744.

## 1. Overview

The Mount Bridge uses one INDI operation - `ON_COORD_SET=SYNC` - for two different jobs:

| Job | What it means | Should it change a pointing model? |
|---|---|---|
| **Alignment point** | "Here is a verified star position, learn it" - deliberate, spread over the sky (Multi-Point Alignment, a PiFinder Align, an Ekos plate solve) | yes |
| **Landing correction** | "The GoTo landed a few arcminutes beside the target, put it on the target" - local, after every GoTo | no |

Today both are a Sync. Whether a Sync adds a model point, replaces one, or only shifts the reported position depends on who holds the
model and how it was started. Where a Sync adds a point, a landing correction at each new target adds one more point there. Over a
session the model collects points all over the sky, each with the landing error of its own GoTo, and these errors differ. The model
cannot fit them all; after the next Sync, GoTos land beside the target. That is #744 (measured, §2 item 5). Repeated corrections at
the *same* target do not pile up in the Telescope Simulator: it replaces them itself (§2 item 2).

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
5. **Measured 2026-12-01 afternoon (PR #748, bm 00247 §9):** 8 points spread over the sky with different errors (standing for earlier
   landing corrections at other targets), then 3 landing corrections through the Bridge with the same offset at one target. The first
   GoTo lands 0.0' beside the target; after the corrections 0.0' at 22 deg altitude, 10.1, 11.6, 12.9' at 70 deg. The point count grew
   by 1 per target, not per correction (the simulator replaced the repeats itself). Deleting all points within 5 deg before each Sync
   (PR #748) gave **exactly the same values**. The miss comes from the far points together with the new point at the target, and a
   "replace nearby" rule does not touch the far points. #748 only helped in a constructed case: Syncs within 2 deg of one target,
   0.3 to 1.6 deg apart with contradicting errors (old: GoTo up to 28.4' beside, with #748: 0.0'). The landing corrections seen so
   far are below a quarter degree (U1 recording: about 13'), so no real session is known in which this case occurs.
6. **Other model plugins (bm 00247 §5, one run each):** `Nearest Math Plugin` landed 0.0' beside the target in every case, also with
   accumulated points, but on 2026-11-27 a GoTo after a far Sync landed 180 deg off (comment at `SIMULATOR_MODEL_SWITCHES`,
   `gui_installer/gsc_sim.py`; not re-checked). `INBUILT_MATH_PLUGIN`: the first GoTo partly far off (144' and 1228'). Model off: GoTo
   exact, but a Sync has no effect (13 to 16' beside), so unusable.
7. **Measured 2026-12-01 evening, §8 step 0 (`test_tools/pointing_correction_measure.py --all`, bm 00247 §9):** isolated Telescope
   Simulator (SVD), truth = where the telescope really points (`EQUATORIAL_PE`, the axes through the simulator's mechanical error
   model), PiFinder = a perfect solve of it. 10 targets spread over the sky, visited twice; up to 3 corrections while more than 1' off.
   Telescope beside the target after the corrections, mean / max (round 1; round 2):

   | Error kind | No correction | Sync (today) | Shifted GoTo, no Sync (§6) |
   |---|---|---|---|
   | slew-dependent, as the simulator profile (`gsc_sim` "typical") | 11.2 / 14.2' | 3.4 / 7.4'; 1.6 / 6.9' | **0.0 / 0.0'; 0.0 / 0.1'** |
   | position-dependent, like a real mount (MOUNT_MODEL: MA 10', ME -8', IH 6', ID -4', CH 3', NP 2') | 17.0 / 20.2' | 1.6 / 4.8'; 1.7 / 4.6' | **0.1 / 0.2'** both rounds |
   | both | 17.1 / 23.2' | 2.0 / 5.0'; 2.1 / 7.1' | **0.0 / 0.1'** both rounds |

   - With Sync the model collected 23 points (slew-dependent errors) and the first GoTo of round 1 went up to 33.6' beside the
     target; after 3 corrections 11 of 20 visits were still more than 1' off (mechanical errors: 7 of 20, both: 12 of 20).
     This is #744.
   - Sync does teach a position-dependent error: the first GoTo of round 2 landed 1.5' (mean) instead of 17' beside the target. The
     shifted GoTo learns nothing: every first GoTo lands as far off as before, and needs one correction.
   - Shifted GoTo leaves the mount's **reported** position beside the real one by the mechanical error (mean 14.8', max 20.2'; with the
     slew-dependent error only 0.4'). This is §5 question 6, now with numbers.
   - The simulator profile sets no MOUNT_MODEL error, so there only the slew-dependent row applies.
   - Limits: one run per combination, SVD only, a perfect PiFinder, simulated errors; no real mount.
8. **Not known:** how other mount drivers and firmwares treat a Sync; whether KStars/Ekos keeps a pointing model of its own and how it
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

1. A landing correction never adds an alignment point: it corrects without a Sync (interim, §6). "Replace the point the model already
   has near this place" was measured and does not help against #744 (§2 item 5).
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
   Measured (§2 item 7): about 0.4' with slew-dependent errors (simulator profile), 15 to 20' with mechanical errors like a real mount.
   The Bridge's own drift check (threshold 5') compares mount and PiFinder, so for such mounts this must be solved before the rule
   is extended to them.
7. ~~"Replace instead of add": which radius counts as "the same place"?~~ Answered by measurement (§2 item 5): replacing within 5 deg
   leaves #744 unchanged.
8. Where a model can be edited (INDI Alignment Subsystem): ~~should the Bridge delete the neighbours of a new point~~ (measured, no
   effect on #744), or only ever use corrections without Sync and leave the model to deliberate alignments? Still open: how to clean
   a model that already holds contradicting points (CLEAR before a new deliberate alignment?).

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

**Scope (proposal, 2026-12-01 review):** the rule applies only where a Sync demonstrably adds a model point: drivers that publish the
INDI Alignment Subsystem point set (`ALIGNMENT_POINTSET_SIZE` and `ALIGNMENT_POINTSET_ACTION`), today the Telescope Simulator. Every
other mount keeps today's Sync unchanged. Reason: on OnStep a Sync outside an alignment run adds no point (§2 item 3), so there is
nothing to fix, and changing the correction path there would put a working, field-tested behaviour at risk. Further drivers are added
only after §5 questions 1 and 2 show that their Sync adds points.

**Built (§8 step 1, 2026-12-01):** the driver capability is read from `ALIGNMENT_POINTSET_SIZE` (the Bridge already watched it for the
Multi-Point Alignment) **and** the driver must be the Telescope Simulator (`DRIVER_EXEC` `indi_simulator_telescope`). The second
condition came with the release check the same evening: in INDI 2.2.5 three more installed drivers publish the point set -
`indi_skywatcherAltAzMount` (real SkyWatcher Alt-Az mounts), `indi_astrotrac_telescope` (real AstroTrac) and `indi_dsc_telescope`
(setting circles, no motors). On real mechanics the shifted GoTo leaves the reported position off by the mechanical error (§5
question 6), so they keep the Sync until that is measured. Two places change, both only for the simulator:

1. The arrival refinement after a GoTo (`handleGotoForward`, SETTLING) sends a GoTo to the target shifted by (target - PiFinder),
   measured from where the mount reports itself, instead of Sync + the same GoTo.
2. The Sync before a forwarded GoTo (`syncMountToPiFinderPosition`, the #227 fix) is left out while mount and PiFinder agree within
   the threshold: it told the mount nothing and was itself one new point per target (seen in the first run of the new test: model
   1 -> 4 with only change 1). A mount further off than the threshold - the #227 case - is still synced.

Unchanged on purpose, because not measured: the holding correction (it fires on a mount/PiFinder difference that a shifted GoTo does
not remove, so it could repeat without end), Auto-correct (its target is PiFinder's own position and it ends on mount/PiFinder
agreement), the reposition paths and every deliberate alignment.

## 6a. Rules for every change that follows from this concept

Learned from #748 (built, tested and closed the same day because it did not touch the cause):

1. **Measure before building.** Every proposed change is first checked against the #744 case in an isolated simulator (own
   indiserver, own HOME, far points with different errors, landing corrections at one target, 22 and 70 deg altitude), with a
   stand-in for the Bridge's action where possible. Only a change that measurably reduces the miss is built.
2. **Limit by capability, not by guess.** A changed behaviour is switched on only for drivers that show the property it relies on
   (see the scope in §6); all others run the existing code path.
3. **Prove the rest is unchanged.** Before merge: `run_regression.sh driver` (the OnStep stand-ins guard the real-mount paths), the
   new test run with the old binary as counter-check (it must fail there), and `run_regression.sh live --move`.
4. **No device runs it before the merge** except the x86 test VM, and that one is put back to the released driver afterwards.

## 7. Relationship to other concepts

- `mount_bridge_multistar_alignment.md` §4.5 and §5 (ADR): Sync vs. an "Align" primitive, the KStars-model question, the OnStep
  correction of 2026-11-27/28.
- `pifinder_mount_model_cloud_tracking.md` §4 and §5: the proposed LX200 "Align" command, who holds the model.
- `mount_bridge_reposition_detection.md`: the Sync after an external move.
- `mount_bridge_sync_on_pifinder_align.md`: the Sync on a confirmed PiFinder Align.

## 8. Effort / order

0. ~~Turn the #744 measurement into a repeatable test and measure the interim rule §6 before any Bridge change.~~ Done 2026-12-01:
   `test_tools/pointing_correction_measure.py`, result §2 item 7. The shifted GoTo keeps the telescope on target in every case;
   within the scope of §6 (today the simulator, where only the slew-dependent error exists) it has no measured drawback.
1. ~~Interim rule §6 within its scope (small to medium, Bridge only), only if step 0 shows that it helps.~~ Built 2026-12-01 (§6
   "Built"), test `test_tools/bridge_landing_correction_test.py` in `run_regression.sh driver`.
2. Research §5 questions 1 to 4 (desk research, no hardware).
3. Decide §4 with the owner, then the per-driver table and the Bridge changes.
4. Tests: §5 question 11.
