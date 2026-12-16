# Concept: one installation, the role as the only switch, and a stock PiFinder as client

> **Status: proposal, revised 2026-12-08 after review. Implemented so far: steps 2 and 3 of chapter 7.** Decisions in chapter 8.
> Facts are taken from `dev` (`b5e5fd3`) and unmodified PiFinder v2.6.4.

## 1. What a user does

| | Use case | What the user installs | What the user does then |
|---|---|---|---|
| UC1 | One device, PiFinder and mount | PFSM | picks the role **PiFinder host** |
| UC2 | Two devices, PFSM on both | PFSM on both | PiFinder device: role **PiFinder Client**. Mount device: role **Control host**, enters the address of the client |
| UC3 | A stock PiFinder next to a mount device | PFSM on the mount device, **one small script** on the PiFinder | Control host: enters the address of the PiFinder |
| UC4 | Testing without a sky | PFSM | simulation, in every role. Not on a stock PiFinder ([#816](https://github.com/apos/PiFinder_Stellarmate/issues/816)) |

```mermaid
flowchart LR
  subgraph client["PiFinder (client)"]
    app["PiFinder software"] -- "position, port 4030" --> drv["PiFinder LX200 driver + indiserver"]
  end
  subgraph host["Control host"]
    srv["indiserver"] --> bridge["PiFinder Mount Bridge"] --> mount["Mount"]
  end
  drv -- "remote entry @client:7624" --> srv
  app -. "web API: solve state, OLED, keys" .-> bridge
```

## 2. Requirements from the review (2026-12-08)

1. "Es gibt keine Variante SMOS & Pifinder oder & Control host mehr als Install-option. Es wird immer alles installiert und
   dann die rolle gewählt, fertig."
2. "PiFinder ist \"pure python\". Das läuft überall."
3. PiFinder services are off "nur in der Rolle Controlhost, sonst schon, denn auch eine Simulation ist möglich."
4. For a stock PiFinder: "eine Install-Option die genau das macht, ohne die PiFinder Installation zu verändern. Und die
   läuft dann auf jedem Linux als bash script und hat nur die wesentlichsten Abhängigkeiten (build)". PiFinder software and
   operating system stay stock.
5. "Der Control Host muss seinen Simulator natürlich abschalten, wenn ein externer Client das Solving macht! Genauso, wie er
   seine Kamera auch nicht verwendet."

## 3. Installation

| | **PFSM** | **Stock client** |
|---|---|---|
| Runs on | any Linux device that gets a role | a stock PiFinder (any Linux) |
| Installs | everything | build tools, INDI, the `PiFinder LX200` driver, one service |
| Changes `~/PiFinder` | yes (patches) | **no** |
| Role choice, Control Center, simulations | yes | no |

### 3.1 PFSM: one variant

- The Install tile loses the block "What is this device?". It always installs everything.
- **It must run on any Linux.** PiFinder is Python. What ties the installation to Arch today is our own setup script: direct
  `pacman` calls, the `python-libcamera` pin and the aarch64 repository entries. These move behind `os_install_packages`
  (`bin/os_detect.sh`), which already knows `pacman`, `apt` and `nix`.
- The branch picker preselects the branch of the checkout, also on a device without `~/PiFinder` (implemented).
- Verified: the full installation runs on x86 StellarMate without PiFinder hardware (stellarmate-vm). **Not verified:**
  Debian, Ubuntu, Astroberry.
- Consequence for a Control host: `~/PiFinder` (2.3 GB on stellarmate-vm) and `~/PiFinder_data` (4.3 GB) are installed there
  too; on a Raspberry Pi the boot configuration is changed.

### 3.2 Stock client: a script of its own

A separate bash script that shares `bin/os_detect.sh` and assumes neither the user `stellarmate` nor StellarMate.

1. Installs `git cmake g++ pkg-config libindi-dev indi-bin libnova-dev libcurl4-openssl-dev nlohmann-json3-dev` (names as in
   Debian; all present in Debian Bullseye).
2. Builds only `PiFinder LX200`.
3. Writes the driver setting TCP `127.0.0.1:4030` (the driver has no TCP default of its own).
4. Adds one systemd service that runs `indiserver` with this driver on port 7624.
5. Offers removal of exactly these parts.

It exports one device only, so it cannot collide with device names on the Control host.

**Driver compatibility.** The PiFinder documentation prescribes Raspberry Pi OS *Legacy Bullseye* (INDI 1.8.8). The driver of
today does not compile against it:

| INDI headers | Driver today | Copy with version guards (26 changed lines) |
|---|---|---|
| 1.8.8 (Debian Bullseye) | 10 errors | compiles |
| 1.9.9 (Debian Bookworm) | 7 errors | compiles |
| 2.2 (StellarMate) | compiles | compiles |

This is a compile check (`g++ -fsyntax-only` against the Debian header packages, amd64). Linking and running on a PiFinder
are not tested.

**Fallback** for a PiFinder on which nothing may be installed: the driver runs on the Control host and connects by TCP to
port 4030 of the PiFinder. Tested in simulation against the position server of v2.6.4.

## 4. The role is the only switch

| Role | `pifinder.service`, camera | Local PiFinder Simulator | `PiFinder LX200` |
|---|---|---|---|
| PiFinder host | on | available | local |
| PiFinder Client | on | available | local |
| Control host, no client entered | off | available (test without a real PiFinder) | none |
| Control host with external client | off | **off** | the client's |

- "Off" for the services means stopped and disabled. Leaving the role enables and starts them again.
- An update of PFSM respects the stored role.
- Removing the client address brings back what was switched off for it.
- The local simulator leaves the profile when the client's address is entered and comes back when it is removed
  ([#817](https://github.com/apos/PiFinder_Stellarmate/issues/817), implemented). In the role PiFinder Client the Control
  Center starts no Mount Bridge (implemented).
- **Today:** the watchdog only stops `pifinder.service`, and the setup restarts it at every run.

## 5. A stock PiFinder seen from the Control host

### 5.1 Which kind of client is it

A PFSM client is recognisable by fields in `/api/status` that stock PiFinder does not have (`last_align_time`,
`fake_solve_active`; seen on smate-pi5). Functions the client cannot offer are greyed out with the reason.

### 5.2 The made-up position

Without a solve the stock position server answers with a fixed value (`+00*00'01`). Test on 2026-12-08 (`pos_server.py` of
v2.6.4 with a faked solution, driver from `dev`, separate `indiserver`):

| State of the PiFinder | `EQUATORIAL_EOD_COORD` |
|---|---|
| no solve since connect | `Alert`, no position taken |
| solved | position as reported |
| solve lost | `Alert`, last position kept |
| GoTo sent to the driver | arrives on the PiFinder as push-to object |

The driver already rejects the value. One rare branch of the original answers `00:00:00` / `+00*00'00`; the Control host
ignores exactly RA 0h, Dec 0° from a stock client and does not move the mount while `/api/status` reports no solve. Both
cases get a regression test.

### 5.3 What works

**Works** (read in the code, the first two also tested): position; GoTo from the planetarium arrives on the PiFinder; OLED
image (`/image`); solve state and location (`/api/status`); key presses (`/api/key`).

**Does not work:**

| Function | Missing on a stock PiFinder |
|---|---|
| **Object chosen on the PiFinder, mount goes there** | `/api/current_target` (see below) |
| Mount sync after "Align" on the PiFinder | `last_align_*` |
| Bridge status in the PiFinder title bar | `/api/bridge_positioning` |
| Multi-point alignment star list | `/api/nearby_bright_stars` |
| Mount type and screen direction check | `/api/set_mount_type`, `/api/orientation_status` |
| Keeping the PiFinder awake during slews | `/api/keep_awake` |
| Simulations | `/api/fake_solve`, `/api/debug_solve`, `/api/test_image` |
| A second app (SkySafari) at the same time | the original serves one connection |

For the first line stock PiFinder offers `/api/current-selection`: after a login with the web password it returns the object
shown on the screen, with its coordinates. The driver could read this; the clean way is to contribute `current_target` to
the PiFinder project. Neither is tested.

## 6. Open fault: the INDI chain hangs

On stellarmate-lk (Control host) the main `indiserver` stops answering while the client smate-pi5 is chained in. Measured on
2026-12-08 after both devices were updated to `b5e5fd3`: about 99 % CPU on one core, memory growing from 9 MB (17:57) to
162 MB (18:05), messages queued on the connection to the client. **The cause is not proven.**

What is known:

- The chain carries "PiFinder Simulator" and "PiFinder Mount Bridge" twice: once from the Control host, once from the client.
- The client had a Mount Bridge running although its profile does not list one. Its stored role is `client`, but a mount and
  a coupling mode from an earlier role are still stored, and check 1 of the readiness watchdog starts the Bridge without
  looking at the role (`gui_installer/server.py`, `_mount_bridge_readiness_self_heal`). Read in the code; the start itself
  is not in a log. Fixed together with the duplicate simulator; whether the hang goes away with it still has to be shown on
  lk and pi5.
- Not reproducible on stellarmate-vm: three servers on one machine with the same device names, connected devices, 24 s per
  variant, stayed idle.

It blocks the live test of UC2 and UC3.

## 7. Order of work

| # | Content | Priority | Size | Needs | Proof |
|---|---|---|---|---|---|
| 1 | Find the cause of the hang (chapter 6) | P0 | M | updated lk and pi5 | one session without hang |
| 2 | Local simulator off with external client (#817), done | P1 | S | | profile on lk |
| 3 | Branch preselection, done | P1 | XS | | page test |
| 4 | Role switches the services | P1 | S | | reboot in each role |
| 5 | One PFSM installation on any Linux | P1 | M | 3, 4 | install on lk and on a Debian system |
| 6 | Regression test for the stock position server | P2 | S | | `run_regression.sh` |
| 7 | Driver for INDI 1.8.8, stock client script | P1 | M | 1 | [#692](https://github.com/apos/PiFinder_Stellarmate/issues/692) on a real stock PiFinder |
| 8 | Object chosen on a stock PiFinder | P2 | M | 7 | slew on a simulated mount |
| 9 | Simulation on a stock PiFinder (#816) | later | | own concept | |

## 8. Decisions (2026-12-08)

1. **`--mode=indi_only` on the command line: it goes**, once step 5 is proven on Debian. With chapter 3.1 the choice
   disappears from the Install tile. What goes with the mode: installing a Control host without `~/PiFinder` and its data.
2. **Object chosen on a stock PiFinder:** first read `/api/current-selection` (needs the web password), and contribute
   `current_target` to the PiFinder project afterwards.

## 9. Related

Issues [#37](https://github.com/apos/PiFinder_Stellarmate/issues/37),
[#60](https://github.com/apos/PiFinder_Stellarmate/issues/60),
[#400](https://github.com/apos/PiFinder_Stellarmate/issues/400),
[#401](https://github.com/apos/PiFinder_Stellarmate/issues/401),
[#416](https://github.com/apos/PiFinder_Stellarmate/issues/416),
[#692](https://github.com/apos/PiFinder_Stellarmate/issues/692),
[#816](https://github.com/apos/PiFinder_Stellarmate/issues/816),
[#817](https://github.com/apos/PiFinder_Stellarmate/issues/817).
Concepts [setup_indi_only_install_mode](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/setup_indi_only_install_mode.md),
[remote_indi_coupling_split_host](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/remote_indi_coupling_split_host.md),
[pifinder_client_role_and_indi_setup_review](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/pifinder_client_role_and_indi_setup_review.md).
