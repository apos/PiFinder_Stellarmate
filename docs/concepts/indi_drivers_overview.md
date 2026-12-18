# Concept: The PiFinder INDI drivers and how they work together

> **Status: description of the current state** (release 3.7.2, `dev` at `76bcd1c`). It explains what the PiFinder INDI drivers
> are, what each one does, and how they cooperate. It is the base for
> [issue #464](https://github.com/apos/PiFinder_Stellarmate/issues/464) (taking the drivers upstream, see
> [indi_upstream_packaging.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/indi_upstream_packaging.md)).
> The user-level guide is
> [Readme_PiFinder_LX200.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/Readme_PiFinder_LX200.md); this document
> adds the view of how the parts fit together.

## 1. In short

PiFinder knows where the telescope points, but it is not an astronomy-software device. INDI is the common language that
KStars, Ekos and the StellarMate app use to talk to every device of an observatory: mounts, cameras, focusers. The PiFinder
INDI drivers translate between the two worlds:

- **PiFinder LX200** makes PiFinder look like a telescope to INDI: it reports where PiFinder points and takes a Goto as a
  push-to target.
- **PiFinder Mount Bridge** connects PiFinder to a *real* motorized mount, whatever its brand: it compares both positions and
  lets PiFinder correct, align or even steer the mount.
- **PiFinder Simulator** is a test stand-in for PiFinder's position, so everything can be tried without a sky.
- **`indi_onstep_fix`** is not a driver of ours. It is a patched build of INDI's own OnStep driver that corrects two faults.

All of them run inside the same `indiserver`. They never call each other directly. They share **INDI properties** (named
values every INDI client can read and write), and two of them also talk to the PiFinder software over its web API.

```mermaid
flowchart LR
  subgraph pf[PiFinder software]
    pos[pos_server.py<br/>LX200 server - port 4030]
    api[Web API<br/>port 8080 or 80]
  end
  subgraph srv[indiserver - port 7624]
    lx[PiFinder LX200]
    br[PiFinder Mount Bridge]
    mt[Mount driver<br/>e.g. LX200 OnStep]
    sim[PiFinder Simulator<br/>tests only]
  end
  clients[KStars - Ekos - StellarMate app]
  ss[SkySafari driver]
  real[(Real mount)]
  pos -- "LX200 commands" --- lx
  api -- "status - target - hardware" --- lx
  api -- "status - orientation - keep awake" --- br
  lx -. position and target .-> br
  br -- "Sync - Goto" --> mt
  mt -. position and target .-> br
  mt --- real
  clients --- srv
  ss -. reads position .-> lx
  sim -. reads mount position .-> mt
```

Solid lines are direct connections, dotted lines are INDI property reads (the receiver "snoops" the property of another
device).

## 2. The parts

| | PiFinder LX200 | PiFinder Mount Bridge | PiFinder Simulator | `indi_onstep_fix` |
|---|---|---|---|---|
| Executable | `indi_pifinder_lx200` | `indi_pifinder_mount_bridge` | `indi_pifinder_simulator` | `indi_lx200generic` (replaces INDI's own binary) |
| Group in the driver list | Telescopes | Auxiliary | Telescopes | none (the existing LX200 OnStep entry) |
| Version in its XML | 1.0 | 1.1 | 1.0 | not versioned by us |
| INDI base class | `LX200Telescope` | `INDI::DefaultDevice` plus an embedded `INDI::BaseClient` | `INDI::Telescope` | unchanged INDI driver, patched |
| Source | [`indi_pifinder/`](https://github.com/apos/PiFinder_Stellarmate/tree/dev/indi_pifinder) (925 lines) | [`indi_pifinder_bridge/`](https://github.com/apos/PiFinder_Stellarmate/tree/dev/indi_pifinder_bridge) (8998 lines) | [`indi_pifinder_simulator/`](https://github.com/apos/PiFinder_Stellarmate/tree/dev/indi_pifinder_simulator) (947 lines) | [`indi_onstep_fix/`](https://github.com/apos/PiFinder_Stellarmate/tree/dev/indi_onstep_fix) plus [`diffs/indi_lx200_OnStep.diff`](https://github.com/apos/PiFinder_Stellarmate/blob/dev/diffs/indi_lx200_OnStep.diff) |
| Talks to | PiFinder's LX200 server (TCP 4030) and PiFinder's web API | indiserver (as a client) and PiFinder's web API | nothing outside indiserver | the OnStep controller, as the stock driver does |
| Runs on | the device the PiFinder software runs on, or on the Control host as a remote entry | next to the mount driver (the Control host, or the single device in an all-in-one setup) | any device, tests only | next to the OnStep driver |
| Needed for | every setup | only with a motorized mount | only tests | only with an OnStepX mount that reports its type as 1, 2 or 3 |

### 2.1 PiFinder LX200

- Reads PiFinder's solved position with `:GR#` / `:GD#` once per polling cycle and publishes it as the standard property
  `EQUATORIAL_EOD_COORD`.
- A Goto from KStars or SkySafari sends `:Sr#` / `:Sd#`. PiFinder takes it as a **push-to target** and shows the arrows on its
  screen. Nothing moves, so the driver's state stays idle and PiFinder's own position does not change.
- Capabilities are deliberately small: Goto and Abort, no Sync, no park, no tracking rates. PiFinder has no motor and no
  position model to correct.
- Also published for any INDI client: `HARDWARE_PRESENCE` (camera and IMU present), `PIFINDER_SYSTEM_LOAD` (CPU load and
  temperature of the PiFinder device), `PIFINDER_ORIENTATION` (mount type, screen direction) and `PIFINDER_MODE` (the Control
  Center's role state, written by the Control Center and only shown by the driver). The hardware, load and orientation values
  come from PiFinder's `/api/hardware_status` every 20 seconds; the target chosen on the PiFinder screen comes from
  `/api/current_target`.

### 2.2 PiFinder Mount Bridge

The Bridge is an INDI device that is at the same time an **INDI client of its own indiserver** (the pattern of the stock
`indi_skysafari` driver). It watches two devices, named in the property `ACTIVE_DEVICES`: the PiFinder device and the mount
device. To the mount it sends only the standard properties `EQUATORIAL_EOD_COORD` and `ON_COORD_SET`, never a mount-specific
command, so it works with any INDI mount.

What it decides is set with one dial, `BRIDGE_MODE` (Coupling):

| Mode | What the Bridge does |
|---|---|
| Off | nothing; pure push-to |
| Verify/Alert only | compares both positions, warns on a drift beyond `DRIFT_THRESHOLD`, writes nothing |
| Auto-correct on drift | sends a Sync or a Goto/Track to the mount when the drift is too large |
| Goto-Forward | forwards every new push-to target to the mount as a Goto, then refines with fresh solves |

Around the dial the Bridge carries safety and convenience functions. The main ones:

| Function | Purpose |
|---|---|
| Solve freshness (`SOLVE_FRESHNESS`) | acts only on a recent plate solve |
| Max sync drift (`MAX_SYNC_DRIFT`) | refuses an implausibly large correction |
| Horizon gates | never sends a target below the horizon |
| Multi-Point Alignment (`MULTI_POINT_ALIGN`) | several sync points instead of one |
| External hold, reposition confirm | stops correcting when the mount is moved from outside, asks before adopting a new position |
| OnStep watcher | reads a GoTo made on the OnStep hand controller, over the controller's own command port |
| Shadow Sync | mirrors the position onto a second, non-driving device (the Simulator) |
| Orientation and mount type | tells PiFinder the mount's type (Alt/Az or equatorial) over `/api/set_mount_type` |
| Keep awake | keeps PiFinder awake while Goto-Forward is active |

Property list: [Readme_PiFinder_LX200.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/Readme_PiFinder_LX200.md#property-reference-pifinder-mount-bridge).
The reasoning behind each function lives in the concept documents named in chapter 10.

### 2.3 PiFinder Simulator

A "position pinboard": a telescope device without a connection whose RA/Dec can be set exactly (Sync or Goto take effect at
once, nothing drifts). It stands for PiFinder's *sky truth* while the real mount (or INDI's Telescope Simulator) stands for the
mount. The small tool
[`pifinder_truth_injector.py`](https://github.com/apos/PiFinder_Stellarmate/blob/dev/test_tools/pifinder_truth_injector.py)
reads the Simulator's position and posts it to PiFinder's `/api/fake_solve`, so the PiFinder software reports it as a solved
position.

While the mount slews, the Simulator follows it, as a real PiFinder bolted to the telescope would. It does **not** follow the
Bridge's own small correction syncs, otherwise the two would chase each other and hide every drift. It starts on a currently
visible bright star taken from `/api/nearby_bright_stars`.

### 2.4 `indi_onstep_fix`

Not a driver. `bin/build_indi_onstep_fix.sh` fetches INDI's source in the tag of the installed `libindi`, applies
[`diffs/indi_lx200_OnStep.diff`](https://github.com/apos/PiFinder_Stellarmate/blob/dev/diffs/indi_lx200_OnStep.diff), builds
`indi_lx200generic` (the one binary behind `indi_lx200_OnStep`, which is a symlink) and installs it after a backup. It fixes:

1. An OnStepX that answers `:GXEM#` with `1`, `2` or `3` is read as a German equatorial mount in every case, so an Alt/Az mount
   is misread ([issue #227](https://github.com/apos/PiFinder_Stellarmate/issues/227), open).
2. A missing pair of brackets in the status-byte tests (`a & b == c` is `a & (b == c)` in C++).

A package update of `libindi` overwrites the binary; the script is run again then. With INDI 2.2.5 the diff still applies
unchanged.

## 3. How they work together

### 3.1 What each device reads and writes

| Reader | Reads (from device, property) | Writes (to device, property) |
|---|---|---|
| Mount Bridge | PiFinder LX200: `EQUATORIAL_EOD_COORD`, `TARGET_EOD_COORD`, `GEOGRAPHIC_COORD`, `PIFINDER_ORIENTATION` | mount: `EQUATORIAL_EOD_COORD` and `ON_COORD_SET` (Sync, Track, Slew), abort |
| Mount Bridge | mount: `EQUATORIAL_EOD_COORD`, `TARGET_EOD_COORD`, `TELESCOPE_MOUNT_TYPE`, the OnStep alignment state | shadow device: Sync |
| Mount Bridge | PiFinder web API: `/api/status` (solve freshness), `/api/current_target`, `/api/orientation_status`, `/api/nearby_bright_stars` | PiFinder web API: `/api/set_mount_type`, `/api/keep_awake`, `/api/bridge_positioning` |
| PiFinder Simulator | mount: `EQUATORIAL_EOD_COORD`, `TARGET_EOD_COORD`; Mount Bridge: `CORRECTION_AGE` | nothing outside itself |
| SkySafari driver | PiFinder LX200 (named in its own `ACTIVE_DEVICES`) | nothing |
| Control Center | the status of all devices, through its own INDI client module | `PIFINDER_MODE` on PiFinder LX200; the PiFinder host in the Bridge's `BRIDGE_SETTINGS` |

The one property that carries a push-to from PiFinder to the Bridge is `TARGET_EOD_COORD`. INDI's `Telescope` base class
publishes it after every `Goto()` call, so the PiFinder LX200 driver needs no property of its own for it, and the Bridge
sees targets chosen on the PiFinder screen as well, because the driver polls `/api/current_target`.

### 3.2 The PiFinder web API behind the drivers

Position travels over the LX200 server (port 4030). Everything else the drivers need from PiFinder comes over its web API:

| Endpoint | Used by | Purpose | In stock PiFinder 2.6.4 |
|---|---|---|---|
| `/api/status` | Mount Bridge | solve source, last successful solve, camera position, observer location; after a PiFinder Align also the align time and position | yes; the align fields are a PFSM patch |
| `/api/current_target` | PiFinder LX200, Mount Bridge | target chosen on the PiFinder screen | PFSM patch |
| `/api/hardware_status` | PiFinder LX200 | camera and IMU presence, load | PFSM patch |
| `/api/orientation_status`, `/api/set_mount_type` | Mount Bridge | mount type and screen direction, both ways | PFSM patch |
| `/api/keep_awake` | Mount Bridge | keep PiFinder awake during Goto-Forward | PFSM patch |
| `/api/bridge_positioning` | Mount Bridge | tells PiFinder that the Bridge is positioning the mount | PFSM patch |
| `/api/nearby_bright_stars` | Mount Bridge, Simulator | bright visible stars for alignment points and a safe start position | PFSM patch |
| `/api/fake_solve` | `pifinder_truth_injector.py` | inject a position for tests | PFSM patch |

PiFinder's web server uses port 80 and falls back to 8080 when 80 is taken; the drivers try 8080 first and 80 when nothing
listens on 8080. The patches are listed in
[upstream_patch_inventory.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/upstream_patch_inventory.md) and
under [`diffs/`](https://github.com/apos/PiFinder_Stellarmate/tree/dev/diffs). The LX200 server and `/api/status` are part of
stock PiFinder, so position and Goto should work there; the other functions need the patches. The drivers have not been run
against an unpatched PiFinder.

#### The calls in time order

Two channels lead to PiFinder: the LX200 server on port 4030 (position and push-to target) and the web API (everything in the table above).
The diagram shows who calls what, and how often. Each web call goes to port 8080 first and to port 80 when nothing listens on 8080.

```mermaid
sequenceDiagram
  participant L as PiFinder LX200
  participant B as Mount Bridge
  participant S as PiFinder Simulator
  participant P as PiFinder LX200 server
  participant W as PiFinder web API
  Note over L,W: Always running
  loop every polling cycle of PiFinder LX200
    L->>P: :GR# and :GD# (position)
    L->>W: GET /api/current_target (this PiFinder only, 127.0.0.1)
  end
  loop every 20 seconds
    L->>W: GET /api/hardware_status
  end
  loop every 2 seconds
    B->>W: GET /api/orientation_status
    B->>W: POST /api/set_mount_type (only when the mount type changed)
    B->>W: GET /api/status (is the solve fresh and from the camera)
  end
  Note over L,W: A push-to in Goto-Forward mode
  L->>P: :Sr# and :Sd# (target, each answered with 1)
  loop while Goto-Forward is on, every 2 seconds
    B->>W: POST /api/keep_awake
    B->>W: GET /api/status (fresh camera solve)
  end
  opt on a new phase or attempt, and every 3 seconds while hands off
    B->>W: POST /api/bridge_positioning (phase, attempt, residual, distance to go)
  end
  Note over L,W: Only when asked for
  B->>W: GET /api/status (align time and position after a PiFinder Align)
  B->>W: GET /api/nearby_bright_stars (Multi-Point Alignment)
  S->>W: GET /api/nearby_bright_stars (once at start, safe start position)
```

Notes on the diagram:

1. A failed call does not stop a driver. After a failure the Bridge waits before it calls again: 30 seconds for `/api/bridge_positioning` and 5 seconds for `/api/status` and `/api/orientation_status`, so that a slow PiFinder cannot block the driver's single event loop.
2. `/api/keep_awake` is sent during Goto-Forward and during an alignment run. A sleeping PiFinder takes a picture only about every 30 seconds, which would delay every fresh solve.
3. `/api/current_target` is read from `127.0.0.1` only, so PiFinder LX200 sees the target chosen on the PiFinder screen only when PiFinder runs on the same computer as the driver. `/api/hardware_status` uses the configured device address.
4. `/api/bridge_positioning` is not sent while the Bridge is idle, and a waiting phase is reported to PiFinder as holding.

### 3.3 One push-to with Goto-Forward

```mermaid
sequenceDiagram
  participant K as KStars
  participant L as PiFinder LX200
  participant P as PiFinder software
  participant B as Mount Bridge
  participant M as Mount driver
  K->>L: Goto (RA, Dec)
  L->>P: :Sr# and :Sd# (push-to target)
  L->>L: publishes TARGET_EOD_COORD
  B->>B: sees a new target
  B->>M: Goto (EQUATORIAL_EOD_COORD, ON_COORD_SET)
  M-->>B: slewing, then done
  Note over B: waits 3 polling cycles for a fresh solve
  B->>L: reads the solved position
  alt within the drift threshold
    B->>B: done, keeps holding the target
  else still off
    B->>M: Sync to PiFinder's position, then Goto again
    Note over B,M: at most 3 times
  end
```

The final correction is a Sync followed by a new Goto, not a Sync alone: the mount has already arrived, so the remainder is
usually its own model being slightly wrong at that place in the sky, not a missed slew.

### 3.4 Verify/Alert and Auto-correct

Every 2 seconds the Bridge reads both positions and computes the angular distance. In Verify/Alert a distance above the
threshold is only logged. In Auto-correct the Bridge sends a Sync or a Goto/Track to the mount, as chosen in
`CORRECTION_ACTION`, but only when the solve is fresh and the correction is below `MAX_SYNC_DRIFT`.

## 4. Where the drivers run

Which drivers a device runs follows from its **role**, chosen in the Control Center
([Readme_ControlCenter.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/Readme_ControlCenter.md)):

| Role | Drivers in its profile |
|---|---|
| PiFinder host | PiFinder LX200 (local), plus the Mount Bridge when a mount is coupled here (the classic all-in-one setup) |
| PiFinder Client | PiFinder LX200 (local), no Mount Bridge |
| Control host | PiFinder LX200 as a **remote** entry (`@<ip>:7624`) plus the Mount Bridge, and the mount driver |
| A stock PiFinder (planned, [#692](https://github.com/apos/PiFinder_Stellarmate/issues/692)) | PiFinder LX200 and `indiserver` only, installed by one script without changing the PiFinder installation |

In the split-host setups the Bridge reaches the PiFinder web API at the address in its setting `PIFINDER_HTTP_HOST`, which the
Control Center fills in. Details:
[remote_indi_coupling_split_host.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/remote_indi_coupling_split_host.md),
[single_install_and_standard_pifinder_client.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/single_install_and_standard_pifinder_client.md).

The drivers exist only in the StellarMate Web Manager's catalog "System INDI Drivers". Ekos has its own catalog and connects to
the Web Manager's `indiserver` as a remote host.

## 5. Simulation

```mermaid
flowchart LR
  sim[PiFinder Simulator<br/>sky truth] -. position .-> inj[pifinder_truth_injector.py]
  inj -- "POST /api/fake_solve" --> pf[PiFinder software]
  pf --> lx[PiFinder LX200]
  lx -.-> br[Mount Bridge]
  br --> tel[Telescope Simulator<br/>stands for the mount]
  tel -. follows during a slew .-> sim
  br -- "Shadow Sync" --> sim
```

Two independent devices are active at once: the mount (INDI's Telescope Simulator or a real mount) and the Simulator as
PiFinder's truth. That allows every coupling mode to be tried without hardware. A Simulator Goto sets the position directly,
and a second property lets a test simulate a push-to without the PiFinder software.
[complete_position_simulator.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/complete_position_simulator.md)
describes the two levels of simulation (partial with the real IMU, full without any hardware).

## 6. Build, install and update

- All drivers are built **standalone against the system `libindi`**; no INDI source checkout is needed (the LX200 driver went
  from a 13.5 MB multi-driver binary to 80 KB, a build takes seconds). Dependencies besides `libindi`: `libcurl`,
  `nlohmann_json` and `libnova`.
- `bin/build_indi_driver.sh`, `bin/build_indi_bridge.sh`, `bin/build_indi_simulator.sh` and `bin/build_indi_onstep_fix.sh`
  build one each; `bin/build_and_install_indi_drivers.sh` runs the first three during setup and update.
- Each install puts the executable into the system binary directory and the driver XML into `share/indi`. The Web Manager reads
  its catalog only when it starts, so it is restarted after an install.
- A running driver must be stopped before it is replaced (otherwise "Text file busy").

## 7. Safeguards built into the drivers

| Safeguard | Where | What it prevents |
|---|---|---|
| Singleton guard (`flock`, per parent process) | Mount Bridge | two Bridge processes registering as one device ([concept](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/indi_driver_singleton_guard.md)) |
| Cold-start binding retry | Mount Bridge | a Bridge that never binds to PiFinder or the mount because a device registered late |
| Reads with retry, input flush | PiFinder LX200 | a slow `pos_server.py` stalling the polling cycle, a stale reply read as the answer to a new request |
| Port order 8080, then 80 | Bridge, Simulator | a PiFinder web server on the other port |
| Coordinate plausibility checks | Bridge, Simulator | a NaN or a wild coordinate from a mount driver being adopted |
| Last known mount position | Mount Bridge | overwriting a good mount position with PiFinder's after a Bridge restart |

## 8. Tests

| What | How |
|---|---|
| Mount Bridge logic | `test_tools/run_regression.sh driver`: the Bridge against stand-in drivers on separate INDI servers (late and switched mounts, coupling off during a slew, OnStep hand-controller GoTo and alignment) |
| PiFinder LX200 | `lx200_reconnect_test.py` and `lx200_stale_reply_test.py`; `fake_pifinder_lx200.py` stands in for PiFinder's server in Fake Mode; plus the live run |
| Whole chain | `run_regression.sh live --move` against the running Full Simulation: GoTo following and refining, Multi-Point Alignment |
| Real hardware | Skywatcher EQ5 with OnStepX, verified with `indi_lx200_OnStep` 1.27 and libindi 2.2.2 |

There are no unit tests inside the driver source trees (no GoogleTest). The singleton guard is verified by hand. See
[test_tools/README.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/test_tools/README.md) for how to run the tests.

## 9. Use cases

| Use case | Drivers | Coupling |
|---|---|---|
| Dobsonian or manual Alt/Az, push-to only | PiFinder LX200 | Off |
| Imaging with an EQ mount, PiFinder as a safety check | PiFinder LX200, mount driver, Mount Bridge | Verify/Alert |
| Manual slew, PiFinder straightens the mount afterwards | the same | Auto-correct |
| PiFinder as the single Goto interface | the same | Goto-Forward |
| PiFinder on its own device, mount on another | LX200 remote on the Control host, Bridge there | any |
| Trying all of it without a sky | PiFinder Simulator, Telescope Simulator, Bridge | any |

## 10. Next steps

Priority and effort follow the project scheme (P0 to P2; XS to XL). Step 2 is rated in its concept; the other ratings are
proposals.

| # | Step | Priority | Effort | Depends on |
|---|---|---|---|---|
| 1 | Decide the target repository and submit PiFinder LX200 ([#464](https://github.com/apos/PiFinder_Stellarmate/issues/464), concept [indi_upstream_packaging.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/indi_upstream_packaging.md)) | not rated | not rated | the decision; section 3.2 above (stock PiFinder lacks most endpoints) |
| 2 | Extend the singleton guard to PiFinder LX200 and PiFinder Simulator ([#306](https://github.com/apos/PiFinder_Stellarmate/issues/306)) | P2 | XS | none |
| 3 | Offer the OnStep fixes to INDI itself, so `indi_onstep_fix` can disappear ([#227](https://github.com/apos/PiFinder_Stellarmate/issues/227)) | P2 | S | a test with a real OnStepX; INDI's contribution rules |
| 4 | Decide how GoTos from the OnStep hand controller over USB are told to the Bridge ([#711](https://github.com/apos/PiFinder_Stellarmate/issues/711)) | P2 | S | step 3 if the driver is to change |

Step 1 comes first: a driver that goes upstream is reviewed against INDI's rules, and step 2 is part of that review. Step 3 is
the same kind of contribution, to INDI's OnStep driver instead of ours.

Further reading on single functions of the Bridge:
[mount_bridge_sync_and_pointing_models.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/mount_bridge_sync_and_pointing_models.md),
[mount_bridge_multistar_alignment.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/mount_bridge_multistar_alignment.md),
[mount_bridge_external_hold.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/mount_bridge_external_hold.md),
[mount_bridge_reposition_detection.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/mount_bridge_reposition_detection.md),
[mount_bridge_readiness_and_self_healing.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/mount_bridge_readiness_and_self_healing.md),
[onstep_driver_controller_goto.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/onstep_driver_controller_goto.md),
[Readme_design_decisions.md](https://github.com/apos/PiFinder_Stellarmate/blob/dev/Readme_design_decisions.md).

## Glossary

| Term | Meaning |
|---|---|
| INDI | the open protocol and software library astronomy programs use to control devices |
| `indiserver` | the process that loads drivers and connects them with clients (default port 7624) |
| Driver, device | a driver is a program; the device is what it shows to INDI under a name, such as "PiFinder LX200" |
| Property | a named value or switch of a device, such as `EQUATORIAL_EOD_COORD` (the current RA and Dec) |
| Client | a program that reads and sets properties: KStars, Ekos, the INDI Control Panel, the Mount Bridge |
| Snoop | reading a property of another device without being its client |
| Web Manager | StellarMate's web page that starts `indiserver` with the drivers of a profile |
| Plate solve | PiFinder's computation of where its camera points, from the stars in the picture |
| Sync | telling a mount "you are pointing here now", which corrects its internal position model |
| Push-to | showing the way to a target on the PiFinder screen; the user moves the telescope by hand |

## Changelog

- 2026-12-18: first version.
