# Concept: stock PiFinder standalone, driving a GoTo mount

> **Status: concept, not implemented, not tested on a stock PiFinder.** Priority high in the backlog
> ([#37](https://github.com/apos/PiFinder_Stellarmate/issues/37)), but not before Control Host + PiFinder Client works
> ([#834](https://github.com/apos/PiFinder_Stellarmate/issues/834)) and the INDI drivers are stable enough for INDI 3rd party.
> It replaces the manual howto in [docs/draft](../draft/stock_debian_pifinder_mount_howto.md).

## 1. Goal

A PiFinder with its **original installation** drives a GoTo mount by itself: no StellarMate OS, no KStars, no screen.
Everything runs on the PiFinder. The Control Center stays the one place to set it up.

## 2. Hard limit

Nothing of this may change how PFSM on StellarMate OS works (PiFinder host, PiFinder Client, Control Host). Whatever needs
a change in shared code is named beforehand, clarified case by case and tested against the matrix of #834. An unstable or
broken existing function would be a severe regression.

## 3. What gets installed (a third installation mode, "stock PiFinder standalone")

| Part | Source | State of the facts (2026-12-14) |
|---|---|---|
| `indiserver`, mount drivers | distribution packages, no own build | `indi-bin` 1.8.8 in Debian Bullseye depends on no GUI library. EQMod (`indi-eqmod`) is not in Bullseye, it is from Bookworm on |
| INDI Web Manager | open source `indiweb` | 1.2.0 needs only Python packages. Not tried on a PiFinder |
| `PiFinder LX200`, `PiFinder Mount Bridge` | built from this repository, later INDI 3rd party | the drivers of today do not compile against INDI 1.8.8 |
| Control Center | this repository | today it assumes StellarMate OS |

Distribution packages come first. Flatpak INDI is part of the KStars application and is not used on a headless PiFinder.

**Operating system:** PiFinder 2.6.4 (current release) prescribes Raspberry Pi OS **Legacy Bullseye**, 64 bit. The PiFinder
project is preparing a move to NixOS (`migration_gate.json`, not switched on). Which system to support is open (chapter 8).

## 4. No INDI Control Panel

The control panel is part of KStars, a graphical program. It is not needed: the Control Center already speaks INDI itself
(`gui_installer/indi_client.py`). The user does everything on the web page:

1. choose a mount driver from the installed drivers,
2. enter the connection (serial port and baud rate, or host and port), connect,
3. choose the coupling of the Mount Bridge.

Step 2 is new. It has to work for any driver from its INDI properties, without one form per mount.

## 5. No new role

The role says who does what; the installation says what this device can do. They are kept apart.

| Setup | Role (as today) | Installation |
|---|---|---|
| Stock PiFinder with the mount on it | PiFinder host | stock standalone |
| Stock PiFinder next to a Control Host | PiFinder Client | stock standalone |

The Control Center knows the installation and hides or greys out what a stock PiFinder cannot do, with the reason.

## 6. What does not work without PiFinder patches

A stock PiFinder offers no `current_target` (object chosen on the PiFinder, mount goes there), no align information, no
bridge status in its title bar, no multi-point alignment list and no simulations. The details are in
[single_install_and_standard_pifinder_client](single_install_and_standard_pifinder_client.md), chapter 5.3.
The installation does not patch `~/PiFinder`.

## 7. Where the existing system would be touched

| Area | Today | Needed | Risk for existing setups |
|---|---|---|---|
| Paths, user `stellarmate`, services | fixed | taken from the installation | high, used everywhere |
| Web Manager API | StellarMate's variant | second variant for `indiweb` | medium, keep both behind one interface |
| Ekos (D-Bus) | start, stop, status | does not exist | low if switched off by the installation |
| Driver sources | INDI 2.x | version guards for 1.8.8 | medium, same source builds both |
| Control Center page | all cards | cards by installation | medium |

## 8. Open questions

1. Operating system: Bullseye as released, or wait for the PiFinder project's next system?
2. Which mount is the first to be supported and tested?
3. Is a second, small Linux computer an acceptable first step (PiFinder untouched)?
4. Does the PiFinder hardware (Raspberry Pi 4) carry PiFinder, `indiserver` and the Control Center together? Not measured.

## 9. Stages

1. **Stage 1:** stock PiFinder standalone, as above. Test on a real stock PiFinder
   ([#692](https://github.com/apos/PiFinder_Stellarmate/issues/692)).
2. **Stage 2:** any Linux computer with plain KStars/Ekos (no StellarMate OS) as Control Host.

Both stay close to KStars, Ekos, INDI and the INDI Web Manager.
