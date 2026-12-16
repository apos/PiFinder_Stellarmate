# Concept: PiFinder drivers in the official INDI project

> **Status: concept, target repository not yet decided, no upstream work started.** Tracked as
> [issue #464](https://github.com/apos/PiFinder_Stellarmate/issues/464).

## 1. Goal

The PiFinder INDI drivers should be built and shipped by the INDI project itself, so that a user gets them with INDI,
without cloning this repository and running its build scripts.
[Issue #347](https://github.com/apos/PiFinder_Stellarmate/issues/347) (Flatpak KStars) depends on the outcome.

This document covers how to get the existing drivers upstream. It does not cover further driver development, except for
the changes INDI requires before it accepts a driver.

## 2. Candidates

| Driver | Source | What it is | Proposal |
|---|---|---|---|
| PiFinder LX200 | [`indi_pifinder/`](https://github.com/apos/PiFinder_Stellarmate/tree/dev/indi_pifinder) | Telescope driver, built on INDI's `LX200Telescope` | Submit first |
| PiFinder Mount Bridge | [`indi_pifinder_bridge/`](https://github.com/apos/PiFinder_Stellarmate/tree/dev/indi_pifinder_bridge) | INDI device that is itself a client of the mount driver | Decide after the first one is merged |
| PiFinder Simulator | [`indi_pifinder_simulator/`](https://github.com/apos/PiFinder_Stellarmate/tree/dev/indi_pifinder_simulator) | Test tool for this project | Do not submit |

`indi_onstep_fix/` is a change to an INDI core driver, not a PiFinder driver. It is not part of this concept.

## 3. Target repository

All three drivers need only `libindi`, `libcurl` and `nlohmann_json`. INDI core already requires libcurl and ships
nlohmann_json ([`CMakeLists.txt`](https://github.com/indilib/indi/blob/master/CMakeLists.txt)).

INDI's rule
([CONTRIBUTING.md](https://github.com/indilib/indi/blob/master/CONTRIBUTING.md),
[AGENTS.md §6.2](https://github.com/indilib/indi/blob/master/AGENTS.md)): a driver that needs only the dependencies of
INDI core goes into [`indilib/indi`](https://github.com/indilib/indi), under `drivers/<category>/`.

[`indilib/indi-3rdparty`](https://github.com/indilib/indi-3rdparty) is for camera drivers, drivers that need other
libraries or SDKs, and drivers that must stay independent of the INDI core release schedule
([its AGENTS.md §6.2](https://github.com/indilib/indi-3rdparty/blob/master/AGENTS.md)). Only the last reason could apply
to PiFinder.

| Option | For | Against |
|---|---|---|
| `indilib/indi` (core) | Follows the rule. Ships with every INDI release. The LX200 driver builds on code that lives there. | A driver change reaches users only with the next INDI release. |
| `indilib/indi-3rdparty` | Own package per driver. | Needs the release-schedule argument, accepted by the maintainer. |

**Proposal:** the LX200 driver goes into `indilib/indi`. It is small and changes rarely (4 commits to its sources between
2026-09-16 and 2026-12-16, the Mount Bridge 46).

## 4. What INDI requires, and where the drivers stand

Requirements from [AGENTS.md §5 to §8](https://github.com/indilib/indi/blob/master/AGENTS.md) of `indilib/indi`.

| # | Requirement | State in this repository (branch `dev`) |
|---|---|---|
| 4.1 | No second driver for a device an existing driver supports or could support. The pull request names the drivers considered. | PiFinder speaks an LX200 subset. The existing LX200 drivers (for example LX200 Basic) have not been compared with ours. |
| 4.2 | A person tests on the real device before the pull request is opened, and reports model and firmware. | The drivers run on real hardware in this project. There is no test report against an unmodified INDI build and an unmodified PiFinder. |
| 4.3 | Automated GoogleTest tests with a fake device, under `test/drivers/`. | Tests are Python scripts in `test_tools/`. No GoogleTest. |
| 4.4 | A license header on every source file, compatible with INDI (typically GPLv2 or later). | LX200: LGPL 2.1 or later. Mount Bridge: no header. Simulator: header in one of two files. The repository's `LICENSE` is GPLv3. |
| 4.5 | Build target in `drivers/<category>/CMakeLists.txt`, `<device>` entry in `drivers.xml`, version equal to `setVersion`. | Standalone `CMakeLists.txt` and one `.xml.in` per driver. Versions match `setVersion`. |
| 4.6 | New code uses the `INDI::Property*` classes, not `IUFill*`. | `IUFill*` calls: LX200 19, Mount Bridge 147, Simulator 12. |
| 4.7 | Code style checked with the pinned astyle version (`scripts/check-codestyle.sh`). | Not run. |
| 4.8 | Documentation as a pull request to [`indilib/drivers-docs`](https://github.com/indilib/drivers-docs): page, metadata, thumbnail. | No page exists. |

INDI also suggests agreeing on a new driver with the maintainers before the work is done.

## 5. Dependency on the PiFinder software

An upstream driver meets PiFinder installations that this project has not patched. PiFinder 2.6.4 already provides the
LX200 server and `/api/status`. The other endpoints the drivers call are added by this project's
[patches](https://github.com/apos/PiFinder_Stellarmate/tree/dev/diffs):

| Driver | Works with PiFinder 2.6.4 as it is | Needs a PFSM patch |
|---|---|---|
| LX200 | Position and GoTo over the LX200 server | `/api/current_target` (target selected on the PiFinder), `/api/hardware_status` (camera, IMU, system load) |
| Mount Bridge | `/api/status` (solve result, location) | `/api/bridge_positioning`, `/api/current_target`, `/api/keep_awake`, `/api/nearby_bright_stars`, `/api/orientation_status`, `/api/set_mount_type` |

The drivers have not been tested against an unpatched PiFinder. An upstream version must either get these endpoints
into [PiFinder](https://github.com/brickbots/PiFinder) or hide the features that depend on them. Today the LX200 driver
shows the hardware property as an alert when `/api/hardware_status` is missing.

## 6. Test machines

| Machine | Use |
|---|---|
| StellarMate on a Raspberry Pi with a real PiFinder | Hardware test (4.2) |
| x86 virtual machine | Second architecture |
| INDI's CI on the pull request | Linux, macOS and Windows builds. Our drivers have not been built on macOS or Windows. |

Cross-compiling is not needed.

## 7. Next steps

| # | Step | Depends on |
|---|---|---|
| 7.1 | Decide the target repository (section 3). | — |
| 7.2 | Compare LX200 Basic and the other LX200 drivers with ours on an unpatched PiFinder (4.1, section 5). | — |
| 7.3 | Ask the INDI maintainers whether they want a PiFinder driver, with the result of 7.2. | 7.1, 7.2 |
| 7.4 | Make the LX200 driver ready: tests, `INDI::Property*`, style, optional features, `drivers.xml` (4.3, 4.5 to 4.7). | 7.3 |
| 7.5 | Hardware test, documentation page, pull request (4.2, 4.8). | 7.4 |

The pull request is made from a fork, on a fresh checkout of the target branch, and is opened only after the text has
been approved.

## Changelog

- 2026-12-16: Evaluated INDI's contribution rules; listed requirements, gaps and the dependency on PiFinder patches.
