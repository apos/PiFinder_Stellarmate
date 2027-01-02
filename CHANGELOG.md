# Changelog

All notable changes to this project are documented in this file. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed

- The installed PiFinder is now 3.1.3-rc1, PiFinder's new release line (built upstream for NixOS), installed on StellarMate as before. Its own software update stays switched off; PiFinder is updated through the Control Center.

### Fixed

- A Control Host with its PiFinder Client switched off no longer restarts the INDI profile every 30 s without end: after three starts that did not last, the Control Center stops, says that the client does not answer, and starts the profile again once it does ([#905](https://github.com/apos/PiFinder_Stellarmate/issues/905)).
- A Control Host no longer starts the driver of a connected PiFinder Client again and again, which made the PiFinder device come and go and filled `indiserver` with connections ([#909](https://github.com/apos/PiFinder_Stellarmate/issues/909)).

## [3.9.0] - 2026-12-31

### Added

- Control Center, tile PiFinder: a text field for PiFinder's Name Search. It appears only while PiFinder shows Name Search; Enter types the name with PiFinder's own number keys, in T9 and multi-tap. PiFinder itself is not changed (#883).

### Changed

- PiFinder's web page INDI Drivers: the card "PFSM Control Center" shows whether the Control Center is running and switches it On and Off, like the menu Tools > Control Center. "Off" asks for a login and is refused during an install or update. The outdated text, button and link are gone (#895).

### Fixed

- GSC sky simulation: a very short GoTo is no longer taken for a Sync. The simulated sky stayed where it was when the whole slew happened between two looks at the mount; the Mount Bridge then corrected three times and gave up (#890).

## [3.8.2] - 2026-12-31

### Fixed

- After the indiserver ended itself (for example because the PiFinder Client used as a remote driver was restarted), the Control Center brings Ekos back: when Ekos was connected before and then sits in "Error", or in "Idle" after the server's own exit or with a stale INDI status, it stops and starts Ekos once the server answers again (after 30 s, at most three attempts). An Ekos the user stopped stays stopped, and nothing happens in Maintenance Mode.
- A PiFinder Client that comes back after the Web Manager has given up on its driver (three restarts) is added to the running indiserver again.
- The check for a hanging indiserver no longer makes all drivers send all their properties every 15 seconds. It now sends a ping that the server answers itself. With a connected program that had stopped reading, the old check could fill the server's memory until it hung.

## [3.8.1] - 2026-12-29

### Fixed

- The red card "Bridge stopped answering" no longer appears when the Mount Bridge has ended the move itself: after a Multi-Point Alignment (completed or stopped) the Bridge reports that nothing is running, and the page took that for silence. The card still appears when the Bridge does not answer or was restarted during the move.
- A Mount Bridge that is not running is started again on a Control Host with a Flatpak INDI profile. The Control Center sent the start to the Flatpak indiserver, which cannot see the driver (`execlp : No such file or directory`), because the `PiFinder LX200` driver it looked for runs on the PiFinder Client. It now picks the running indiserver that has the driver's program.
- Restarting the Mount Bridge while no indiserver is running fails at once, instead of waiting and then stopping the Bridge that the next indiserver has just started.

## [3.8.0] - 2026-12-21

### Added

- Documentation `docs/concepts/stock_pifinder_test_suite.md`: the four stock-PiFinder tests, the simulated and the real run, and what to repeat for a new PiFinder version.
- A stock PiFinder (no PFSM patch): an object chosen on the PiFinder now reaches the mount as the push-to target. The `PiFinder LX200` driver, when `/api/current_target` answers 404, logs in to PiFinder's web server (user pifinder, password solveit or the environment variable `PIFINDER_WEB_PASSWORD`) and reads the object from `/api/current-selection` while the screen shows an object. A PFSM-patched PiFinder is read exactly as before. Tests: `stock_selection_test.py` (stand-in with the login and the redirect of v2.6.4) and `bridge_stock_client_test.py` (the Control Host side: real captures of a stock `/api/status`: no solve, fresh solve, old solve, RA 0/Dec 0).
- Script for a stock PiFinder as PiFinder Client (`bin/install_stock_pifinder_client.sh`, concept step 7, issue #692): builds only the `PiFinder LX200` driver, writes its setting (TCP to the position server 127.0.0.1:4030) and one service that runs indiserver with it on port 7624; `remove` takes it away again. PiFinder's own files are not touched. Tests: `stock_client_script_test.py` (real run in a temporary HOME, driver reads PiFinder's unmodified position server) and `bin/tests/test_stock_client_script.bats`.
- Regression test for a stock PiFinder's position server (`test_tools/stock_pos_server_test.py`, concept `single_install_and_standard_pifinder_client` step 6): PiFinder's own unmodified `pos_server.py` of v2.6.4 answers with a made-up solution, the `PiFinder LX200` driver reads it. No solve gives Alert (the made-up value `+00*00'01` is refused), a solve gives the position, the rare 00:00:00 answer is reported as it is.

### Fixed

- `bridge_stock_client_test.py` no longer depends on the time of day: the horizon state of the fresh solve is Ok (above) or Alert (below the horizon of the computer), it failed on lk when the captured position was above the horizon.
- A stock PiFinder's answer `00:00:00 / +00*00'00` (a solution without RA/Dec) is no longer published as position RA 0 / Dec 0 by the `PiFinder LX200` driver: it is refused like the made-up `+00*00'01` (state Alert). Test: `stock_pos_server_test.py` (fails with the old driver).
- Control Host: a stock PiFinder as PiFinder Client (no Control Center) is recognised and named. The client status falls back to the PiFinder's own `/api/status` (kind `stock`); the mode switch and the GSC simulation say that they are not available on it, the hardware rows no longer read "remote PiFinder LX200 not reachable". Tested against an unpatched PiFinder v2.6.4 in fake hardware mode.
- Control Host: the Fake/Real Mode switch on the page now switches the mode of the PiFinder Client (new action `mode` on the client, route `/api/client_mode`) and shows the client's mode, instead of acting on the Control Host itself, where Fake Mode cannot start on x86 ("Exec format error": PiFinder ships its star detector only for the Raspberry Pi). A PiFinder Host or Client alone works as before; where Fake Mode cannot start for lack of a star detector, the switch says so.
- Control Host: while the PiFinder Client runs in Fake Mode, the mode line and the Real Hardware tile say so ("PiFinder Client in Fake Mode") also when a GSC simulation is switched on on the Control Host. Before, the GSC simulation hid it and the Real Hardware tile read "inactive while a simulation mode is on".
- Control Host: while the PiFinder Client runs in Fake Mode, the GSC tile and the drift badge say so ("The PiFinder Client is in Fake Mode: it shows fixed test pictures, not the sky, so its positions are test values. For the real sky, switch the PiFinder Client to Real Mode. To test without a sky, use a simulation mode.") instead of "PiFinder is not answering" and "waiting for solve", which looked like a fault. Display only; a Host or a Client alone shows what it showed before.
- Control Host (#834 step 7, driver part): the Mount Bridge follows a PiFinder Client in Fake Mode. Its requests to PiFinder try port 8081 as the last step, after 8080 refused the connection and port 80 gave no answer, and only when the PiFinder is on another computer. A PiFinder Host and a PiFinder Client alone (127.0.0.1) never reach that step and behave as before.

## [3.7.2] - 2026-12-17

### Added

- Control Host: one status answer from the PiFinder Client's Control Center ([#834](https://github.com/apos/PiFinder_Stellarmate/issues/834),
  step 7). New client action `status` (mode, the port its PiFinder really answers on - 8080, 80 or Fake Mode 8081 -, location,
  solve state, position) and the Control Host route `/api/client_status`. The Control Host page uses it for the mode shown
  ("PiFinder Client in Fake Mode" instead of "Real Hardware - current mode") and for where it looks for the PiFinder picture;
  the time and location check asks the client instead of probing ports 8080 and 80. Without an answer (a PiFinder Host, a
  PiFinder Client on its own, a client with an older version) everything is probed exactly as before.
- Control Host: "Sync mount from PiFinder" can now be done from a PiFinder position below the horizon, after a confirmation
  ("PiFinder points 17 degrees below the horizon. The mount does not move. Its model gets this position. Sync anyway?")
  ([#834](https://github.com/apos/PiFinder_Stellarmate/issues/834), step 6). The Mount Bridge has a new one-time switch
  `ARM_SYNC_BELOW_HORIZON`: off by default, never saved, valid for 60 seconds and for one Sync to explicit coordinates. Every other
  command to the mount keeps the horizon check, and so does a PiFinder Host or PiFinder Client on its own: the Control Center
  refuses the request there and the page keeps the disabled button. "Sync PiFinder from mount" without a plate solve already
  worked from a Control Host (the injected position releases itself again); this was checked against a real PiFinder Client.

## [3.7.1] - 2026-12-17

### Added

- Control Host: a button "Set location of the PiFinder Client from KStars" in the time and location notice, shown only when the
  KStars on the PiFinder Client has another location than the KStars on the Control Host
  ([#834](https://github.com/apos/PiFinder_Stellarmate/issues/834), step 5). It asks the Control Center of the PiFinder Client (new
  action `kstars_location` of the write path) to set its KStars through D-Bus (`setGPSLocation`) and reads it back. PiFinder takes its
  location from that KStars. Nothing changes on a PiFinder Host, a PiFinder Client alone or a push-to host: there is no client row, so the
  button is never offered.
- Control Host: the Control Center can now ask the Control Center of its PiFinder Client to do something, not only read from it
  ([#834](https://github.com/apos/PiFinder_Stellarmate/issues/834), step 4). It uses its own URL space, `/api/control_host/`, with
  the same login as for reading, only on a computer set to the role PiFinder Client, and only for actions that are listed. The first
  action is a check ("ping": version and role); the page route `/api/client_ping` tells apart "does not answer", "other password",
  "older version, update it" and "not a PiFinder Client". All other requests keep the old rule (only the page that holds control may
  change anything); a PiFinder Host and a PiFinder Client on their own never use the new path.
- Regression run: the real camera is checked on devices that have one (`run_regression.sh camera`, also part of `live` and
  `all`) ([#855](https://github.com/apos/PiFinder_Stellarmate/issues/855)).
- Regression run: the live tests do not start while another device is connected to the indiserver.

### Fixed

- Setup: the messages "Public keyring not found ... key ... is unknown ... keyring is not writable" of a fresh system ([#851](https://github.com/apos/PiFinder_Stellarmate/issues/851)) come from `pacman -Sy` in the step "Installing system packages": pacman cannot verify StellarMate's signed package database without its keyring. The setup now says so in its summary, with what follows from it, instead of leaving the messages unexplained in the log. It does not change the keyring (StellarMate's key is not part of a standard keyring package, so `pacman-key --init` would not bring it back). Why the keyring was missing on that run is not known.
- Multi-Point Alignment: the Mount Bridge stops a slew on which the mount reports a position below the horizon (it checked the target only, not the way there). Seen with the Telescope Simulator after a Sync that was more than 90 degrees wrong: the way to the next star led far below the horizon. With a correct or slightly wrong alignment the way stays above the horizon, a meridian flip included (measured). A mount that reports a position above the horizon while it physically points below it cannot be caught this way.
- Sky simulation: whether there are stars is decided by where the scope really points, not by the position the mount reports. A mount that wrongly reports a position below the horizon (start of a session, not yet synced) can now be simulated: PiFinder solves the sky and *Sync mount from PiFinder* can be tried.

## [3.7.0] - 2026-12-16

### Added

- GitHub runs the offline tests on every pull request.
- PFSM has its own Discord for questions and discussion: linked in the Control Center's Quick Links and help page, in both
  READMEs, CONTRIBUTING.md and the bug report form. GitHub is for bug reports and feature requests only.
- Control host: "Real Hardware + GSC Simulation" now works there, like Full Simulation. The simulated sky is rendered on the Control host, which has the mount, and sent to the PiFinder client the Mount Bridge points to (new `/api/test_image` on PiFinder: only the Test Mode picture, only a 512x512 greyscale PNG). Update both devices: the client needs the new PiFinder patch, the Control host needs python-numpy and python-pillow (installed by the setup). An all-in-one device works as before.
- Control Center: the PiFinder tile names the version of the PiFinder software, a pill after the (i), e.g. "2.6.4" (2026-12-08, Axel: the header showed PiFinder_Stellarmate and SMOS, but not the PiFinder). It is read from the PiFinder the tile mirrors, so on a Control host it is the version of the remote PiFinder client; its tooltip names that device. Nothing is shown while that PiFinder is not reachable or too old to report its version.

### Fixed

- Update: the requested branch now follows `origin/<branch>`. A local `dev` that tracked `origin/main` kept the old code
  without a warning ([#820](https://github.com/apos/PiFinder_Stellarmate/issues/820)).
- Control host: the sky picture shows the PiFinder position from the PiFinder Client when the local INDI server gives none, and says so ([#834](https://github.com/apos/PiFinder_Stellarmate/issues/834)).
- Control Center: an indiserver that no longer answers is named as such, with a button to restart Ekos, instead of "The Bridge is not running". On a Control host the indiserver on the PiFinder Client is checked too ([#834](https://github.com/apos/PiFinder_Stellarmate/issues/834)).
- Control host: a PiFinder that is switched back to "PiFinder host" is disconnected and the Mount Bridge stopped, until it is a PiFinder Client again. Before, the INDI server of the Control host stopped answering, mount included. The PiFinder asks before that switch and names the computer using it ([#834](https://github.com/apos/PiFinder_Stellarmate/issues/834)).
- Ekos is connected again after an update that brought new code: the setup now asks before it stops PiFinder
  ([#838](https://github.com/apos/PiFinder_Stellarmate/issues/838)).
- A PiFinder host whose profile has no mount no longer gets the Mount Bridge started and written into that profile
  ([#839](https://github.com/apos/PiFinder_Stellarmate/issues/839)).
- PiFinder client: the Control Center no longer sends the PiFinder address to a Mount Bridge there, where none runs ([#824](https://github.com/apos/PiFinder_Stellarmate/issues/824)).
- Control Center: the page no longer restarts Ekos while Ekos is still connecting ([#823](https://github.com/apos/PiFinder_Stellarmate/issues/823)). It shows "Ekos is connecting…" and counts no repair attempt; a profile that stays unconnected for 60 s is restarted as before.
- README (English and German): the status table, the roadmap and the use case table no longer say that there is no video guide. The HowTo videos for U1 to U3 are recorded and not released yet.
- Control Center: the W of the sky picture was cut off at the right edge. The bold letter reaches past the viewBox of the drawing; it is now allowed to, so nothing else in the picture moves or shrinks.
- Control Center: the KStars profile check read the first existing database (Flatpak or native) without saying which one. It now reports the file, and warns on the setup page when two databases exist or only the native one is found (#830).
- PiFinder client without a Mount Bridge: "PiFinder LX200" reconnects by itself after `pifinder.service` restarts ([#826](https://github.com/apos/PiFinder_Stellarmate/issues/826)). The Control Center's watchdog from #118 only ran where a Mount Bridge runs, so on a PiFinder client the driver stayed on the dead connection after a restart (161 write errors in 40 s sent to all INDI clients, no recovery after 145 s). Without a Mount Bridge the watchdog now reads the driver's own connection state. A reconnect attempt now waits up to 15 s for the driver to say "online" instead of reading once after 1 s; the single read took a good reconnect for a failed one, so the watchdog disconnected the working connection again every 76 s.
- The time warning for a KStars clock that is not on real time, and the help page, named the wrong KStars menu entry. "Set Time to Now" sets the time once and does not start a paused clock; the entry is "Time, Run clock in realtime".
- Control host with a PiFinder client: the client's address stays when Ekos starts the profile ([#819](https://github.com/apos/PiFinder_Stellarmate/issues/819)). Ekos writes the Web Manager profile again from its own profile, whose field "Remote:" was empty, so the address entered in the Control Center was gone and there was no link to the client. The Control Center now writes the address into Ekos' profile as well (over KStars' D-Bus interface, only profiles that use the Web Manager, nothing else in the profile changes) and removes it there when the address is removed. While KStars is not running the change waits. An existing setup is brought in line by itself; an address Ekos has already dropped has to be entered once more.
- Control host with a PiFinder client: the host's own "PiFinder Simulator" leaves the profile when the client's address is entered, and comes back when the address is removed ([#817](https://github.com/apos/PiFinder_Stellarmate/issues/817)). The client brings its own under the same name, and the host's INDI chain carried the device twice. An existing setup is corrected by using the address once more ("Change address", "Use this address").
- PiFinder Client role: the Control Center no longer starts a Mount Bridge there. A mount remembered from an earlier role made its readiness check start one, which reached the Control host as a second "PiFinder Mount Bridge" (found 2026-12-08 on smate-pi5).
- Install tile: the branch on disk is preselected also on a device without `~/PiFinder`, e.g. a Control host. It preselected `main` there, so the next click on Install would have switched the branch.
- Control host: the remote PiFinder entry is written as `@host:port` instead of `PiFinder LX200@host:port` (Control-host test 2026-12-08, smate-lk with smate-pi5 as the client). The Web Manager's driver watcher (2.4.2 on stellarmate-vm, 2.4.3 on smate-lk) knows a remote entry only in that form; it took `PiFinder LX200@host:port` for a local driver, found no process, restarted it three times and gave up, and every restart opened another connection to the client until the host's indiserver hung (100 % CPU). Measured on the VM over 90 s: with the label 24 times "has no PID", 3 restarts and 4 connections; without it 0 restarts and 1 connection. Both forms are read; an old entry is replaced by the new form the next time it is saved (the "remote:" button of the Mount Bridge tile, once on each Control host). The Control host now gets all devices of the client's indiserver, which for the default "PFSM Client" profile are PiFinder LX200 and PiFinder Simulator.
- Control host without PiFinder service (INDI-only setup): the Control Center told the Mount Bridge where the PiFinder is only when `pifinder.service` existed on the device, so the Bridge asked 127.0.0.1 instead of the client. It is told now on every device.
- PiFinder Client role: activating it took a remembered profile as it was, also one without PiFinder LX200, so a Control host could not couple. PiFinder LX200 is added to it (the restart that follows applies it). A remembered profile with a remote PiFinder LX200 is a Control host's profile and is no longer taken for a client's.
- The compatibility check no longer reports the PiFinder checkout, its Python environment and the camera libraries as failures on a device without any PiFinder application (INDI-only setup, a Control host); they show "n/a".

## [3.6.5] - 2026-12-08

### Changed

- Control Center: the card "No solve active" came far too early and said nothing about the reason (2026-12-07, Axel). It now appears after 45 s and names the cause: "No stars in the picture", "No picture from the camera" (also when PiFinder could not open a camera and shows test pictures) or "Solver is not responding" (with "Restart PiFinder"). Stars in the picture without a match show no card, as before. The Solve badge follows the same judgement every 2 s (it was up to 20 s behind) and is yellow, not red, while PiFinder is still at work. The drift badge turns to "waiting for solve" at the same moment the Solve badge stops being green, also while the Mount Bridge still reports a value (before: "Reconnecting…", and only once the Mount Bridge itself had stopped). The GSC simulation tile names the cause too, and the card no longer offers "Start GSC simulation" (a toggle) while the simulation runs. For this PiFinder reports in `/api/status` the age of the last picture and solve attempt, the stars found and a replaced camera (`solve_health`; `diffs/`, new `solver_health_py.diff`) - an update is needed; a PiFinder without the report behaves as before.

### Fixed

- Control Center: the green banner "The run you were watching ... finished successfully" was still missing after an update (2026-12-07, Axel). The page reloads about half a second after a run ends, but the old Control Center process lives 2 s longer: it handed out the result for a moment and deleted it, and the restarted one had nothing to show. A process that is about to restart now leaves the result alone.
- Control Center: the tile "Real Hardware + GSC Simulation" stayed green, "running, solving the simulated sky", although nothing had been solved for a long time (the rest of #386). After 45 s without a solve it turns yellow, "no solve for N s", with "Solving: stalled". 45 s, because a sleeping PiFinder takes a picture every 30 s only.

## [3.6.4] - 2026-12-07

### Fixed

- Control Center: after a successful install / update the green banner "The run you were watching ... finished successfully" with the last log lines was gone (2026-12-07, Axel, on stellarmate-vm). 3.6.3 restarted the Control Center after a run only when its code had changed - and that restart is what shows the banner. Every successful run restarts it again, as before 3.6.3, also after a restart in the middle of the run.

## [3.6.3] - 2026-12-07

### Changed

- Control Center: when a setup / update run changes the Control Center's own code (self-update or branch switch, something under `gui_installer/` differs), the setup restarts the Control Center **right after the self-update**, not only after the run (2026-12-07, Axel: only then does the run use the new version). The run goes on; the page shows "The Control Center was updated - the run continues", reloads, and shows the run again by itself - log so far, step reached, warnings - until its end. For that the run writes its output into `.gui_setup.log` instead of a pipe to the Control Center (a restart broke the pipe), a small wrapper writes the exit code into `.gui_setup.rc`, and `.gui_setup.run.json` names the run so that the new process picks it up (`_reattach_run`). New `bin/cc_restart.sh` (only for a run started by a Control Center that can do this, once per run). After a run the Control Center restarts only when its code is no longer the code it loaded (another commit, or a changed file of `gui_installer/`). The first update from 3.6.2 still restarts after the run, as before. Test: `test_tools/cc_reattach_test.py` (offline regression).

## [3.6.2] - 2026-12-07

### Fixed

- Setup / update on **SMOS 2.5.0** warned "SMOS 2.5.0 is NEWER than tested version (2.4.0)" (2026-12-07, Pi 5), although 3.6.1 supports 2.5.0; run by hand in a terminal it even asked "Continue anyway?". The setup now has a list of tested SMOS versions (`smos_versions_supported="2.5.0 2.4.0"`, newest first): both count as tested, only a version newer than 2.5.0 or older than 2.4.0 warns. README / README_de, *Current Pinned Versions* and *Requirements*: SMOS 2.5.0 and 2.4.0 instead of only 2.4.0.

## [3.6.1] - 2026-12-07

### Fixed

- **PiFinder's camera on SMOS 2.5.0** (2026-12-07, Pi 5). SMOS 2.5.0 ships libcamera 0.8.0 without a Python binding; the binding PFSM pinned for SMOS 2.4.0 (python-libcamera 0.7.0) asks for `libcamera.so.0.7`, so PiFinder logged `Real camera init failed (libcamera.so.0.7: ...) - falling back to debug camera` and ran on its debug camera, while `rpicam-still` worked. The restore said "No critical warnings". New package `packages/python-libcamera-0.8.0-1-aarch64.pkg.tar.xz`, built from exactly the installed libcamera source (raspberrypi/libcamera `670581c2`) with pybind11 2.13, so it uses no `smart_holder` (which picamera2 from pip cannot handle); recipe in `packages/python-libcamera-0.8/PKGBUILD`. Setup and restore pick the package that matches the installed libcamera (`pfsm_python_libcamera_pkg`: 0.7 → 0.7.0, 0.8 → 0.8.0) and then check that `import libcamera` works - a **critical warning** if not. The old check compared only the major version (0 for both) and never fired. `compat_check.py`: a python-libcamera that does not fit libcamera, or none at all, is now FAIL; 0.7 and 0.8 count as tested.

### Changed

- README / README_de, *Status of 3.6.0*: the first night under the real sky is recorded (2026-12-05, M33 on the Raspberry Pi 5 with PFSM 3.4.0, SMOS 2.4.0, OnStep mount, Ekos, StellarMate app and SkySafari; the PiFinder camera solved the real sky all night). The release note no longer says "not tested under the real sky"; the rows *Real mount* and *Camera and sky* say what that night covered and what is still open (Mount Bridge functions on their own, libcamera 0.8.0 under SMOS 2.5.0).

## [3.6.0] - 2026-12-07

### Added

- Control Center: a SMOS update is recognized **before the reboot** (Axel 2026-12-07). On a Pi the updater points `/boot/cmdline.txt` (`rootflags=subvol=@system-<version>`) at the new system while the old one keeps running; the Control Center reads that file on its existing poll (every 30 s, every 5 s while something is pending) and shows a card: yellow "SMOS 2.5.0 is installed, not booted yet" with post-update, reboot and - after the reboot - restore; red "Don't reboot" when the boot would name a disk that is not there (`root=LABEL=SM_ROOT` on a `_NVE`/`_NVM` disk, issue #561); blue "Ready to reboot" once the post-update is done. **Run post-update...** asks twice and runs the new `bin/smos_before_reboot.sh`. The post-update records its result per staged system in `~/.local/state/pifinder_stellarmate/smos_steps/`. x86 boots the update cleanly and keeps the card after the reboot.
- Control Center, Device, Data and Service: **Extra packages** (Axel 2026-12-06, mockup variant 1 with the hint of variant 2). Pick any file on the device as your own package list (vim, tmux, wireguard-tools ...); the Control Center links it as `~/.config/pifinder_stellarmate/package.list.local`, and `bin/package.list` includes that link in its first entry (`@include`). After every SMOS update `smos-post-update.sh` (Pi) and `restore_after_smos_update.sh` (x86) install both lists. The row shows the packages and marks the ones not in this device's package lists; "Remove link" never deletes your file. While no list is chosen, the list is empty or the link points to nothing (for example basic-memory not synced yet), Install or Update shows a warning and the SMOS restore card says which programs come back. The setup creates `~/.config/pifinder_stellarmate/my_packages.list` (comment header only, no packages) and links it, so the list is there and empty on first delivery; an existing file or link is never touched.

### Changed

- `bin/package.list` lists only what PFSM needs to run (dosfstools, rclone, tree, github-cli); vim, tmux, uv and wireguard-tools moved to the user's own list. A device-local `~/bin/package.list` no longer replaces the repo list (on the Pi 4 an April list had hidden tree, tmux and uv after the SMOS 2.5.0 update); the Control Center offers to take it over as the extra list, and the update scripts log that it is no longer read.

### Fixed

- SMOS cards after the Pi 5 live test 2.4.0 -> 2.5.0 (2026-12-07): on "Ready to reboot" the step "2. Reboot through StellarMate Tools" had a green dot and read as done; it is now yellow with ": next". After the reboot the restore card and the notice on port 8777 no longer say "On a Pi run smos-post-update.sh before the reboot first" - the device is up again, so the restore is the step. A `bash -c '...'` command string that only names `restore_after_smos_update.sh` (an ssh check) counted as a running restore and blocked the button; only a script file counts now, the script a `bash -c` starts is seen as its own process. Tests: `smos_update_guard_test.py`, `smos_staged_card_test.js`.
- SMOS card before the reboot (Axel 2026-12-07, Pi 5 live test 2.4.0 -> 2.5.0): it ran the restore before the reboot, but the restore writes into the running system, i.e. the old one the reboot replaces - PiFinder, the Control Center, the pre-reboot hook, the INDI drivers and vim/tmux/uv were all missing in the new `@system-2.5.0`. Before the reboot the card now offers only the post-update (boot configuration of the new system, WireGuard), shows "Ready to reboot" once it is done, and says that the restore follows after the reboot. `bin/smos_before_reboot.sh` runs only the post-update. The extra packages moved from the post-update into the restore on a Pi too, so they land in the new system (also on SD boot, where the post-update skipped them).
- `smos-pre-reboot-fix.service`: `TimeoutStopSec` 90 -> 300 s, and the hook logs how long it took. Measured on the Pi 5 with a real staged SMOS 2.5.0: 0.13 s for cmdline.txt, its template, fstab (/boot, /, /home) and WireGuard.
- After a StellarMate OS update the Control Center did not start when the post-update restore was run from the shell (as the README says): the restore reinstalled it, but it failed with "Address already in use" because the post-update notice on port 8777 (`bin/smos_update_guard.py`) let go only when its own button was pressed (Pi 4, SMOS 2.4.0 -> 2.5.0, 2026-12-06). The notice now leaves by itself within a second once the Control Center unit is back or no restore is pending any more, without starting a restore; the setup waits up to 15 s for the port before it starts the Control Center. Test: `test_tools/smos_update_guard_test.py` (the old guard still held the port 3 s after the unit was back)
- The restore after a StellarMate OS update could be started a second time next to a running one (Axel 2026-12-06: it must not be possible to start it by accident). The Control Center and the post-update notice only saw runs they had started themselves; one started from the shell or with `systemd-run` was invisible to them. Now both look for a running `restore_after_smos_update.sh` or `pifinder_stellarmate_setup.sh` on the device (`gui_installer/run_detect.py`, reads `/proc`): while one runs, the card shows "Restore is running (started HH:MM, outside the Control Center)" with PID and log and no button, and every start (restore, update, install) is refused with the same reason. With nothing running the start takes two steps: *Start restore…*, then *Yes, run restore* or *Cancel*. The card names both scripts: `restore_after_smos_update.sh` (Pi and x86) and, on a Pi, `smos-post-update.sh` before the reboot. While an update is pending the page checks every 5 s instead of 30 s. Tests: `test_tools/smos_update_guard_test.py` (now 32 checks, also against a fake `/proc` and the Control Center's `_start_run`), `test_tools/smos_restore_card_test.js` (13)

## [3.5.0] - 2026-12-06

### Changed

- Control Center: the tile "Simulation, Test and Power" is now called **Device, Data and Service** - the simulation moved to the INDI Mount Bridge tile long ago, and the tile now holds the object images besides hardware checks, external hardware, services and power. Anchors (`#mode-power`) stay. Three pointers that still sent the user there for the Synthetic Solve and the Manual one-shot seed (READMEs, the "injected position is active" message of Sync) now name the INDI Mount Bridge tile, Hardware mode > Other test modes.
- `bin/package.list` now also lists `uv` (provides `uvx`, needed to start the basic-memory MCP server for Claude Code on the device). Missing on stellarmate-lk after the SMOS 2.5.0 restore (2026-12-06); `bin/restore_after_smos_update.sh` (x86) and `bin/smos-post-update.sh` (Pi) install the list, so `uv` now survives an SMOS update. Package present in Arch `extra` (x86_64) and Arch Linux ARM `extra` (aarch64), both 0.13.13.

### Added

- Control Center: download of PiFinder's object images (the sky-survey pictures in PiFinder's object details, SQUARE key; without them PiFinder shows "No Image" - a PFSM install builds PiFinder itself and so had none). A yellow notice at the top of the page offers the download while pictures are missing (Download images / Later / Don't ask again), with a progress bar (images, percent, GB, time left; green while it downloads, amber while paused) and a green Download/Resume or an amber-outlined Pause button; the same download sits in Simulation, Test and Power > Object images. It runs PiFinder's own download functions (`PiFinder.get_images`) as a background user unit (`pfsm-catalog-images`), so it survives closing the page; Pause stops it, Resume fetches only what is missing, pictures cut off by a stop are removed. Before a start: free space against the estimated rest plus 2 GB, and the image server must answer. PiFinder's object database names 146,602 objects, but 129,547 are WDS double stars the image server has no pictures for (200 of 200 sampled: 403); PiFinder's own script asks for each of them for hours, so the download leaves them out and counts against the other 17,055 objects (about 16,050 with pictures, 4.2 GB on stellarmate-vm, in line with PiFinder's "13,000+ images, about 5 GB"). New: `gui_installer/catalog_images.py`, `/api/catalog_images_status|start|stop|dont_ask|import|export|eject`. Tests: `test_tools/catalog_images_test.py` (with a real rsync), `test_tools/catalog_images_view_test.js`
- Object images without the internet (Axel 2026-12-06): **Copy from a folder on this device** - USB drives (SMOS mounts them under `/media` or `/run/media`) and the SMOS SMB share "Pictures" (`~/Pictures`, writable from a Mac or PC) are searched for `PiFinder_catalog_images`, `catalog_images` or the digit folders 0-9; the notice at the top offers such a folder first (no internet needed). **Copy to a USB stick or folder** writes `PiFinder_catalog_images` on a stick, into the SMB share "Pictures" (reachable from outside) or into any existing folder, to hand the images on; FAT32 is refused (about 29,400 files per folder with long names need about 88,000 directory entries, FAT32 has 65,536), exFAT/NTFS/ext4 work; **Eject stick** unmounts and powers it off. One copy at a time (`rsync -r --ignore-existing`, only what is missing; temporary files of a stopped rsync are removed). The notice says that it runs in the background and links to the row. Live on stellarmate-vm with an ext4 and a FAT32 image mounted by udisks: export of 16,042 objects in about 65 s, import with Pause/Resume 16,042 of 16,042, 0 cut-off files, FAT32 refused, Eject unmounted without a desktop session. Download without WDS: the last 1,013 objects in 103 s (5 fetched, 1,008 not offered); copy into the SMB share "Pictures": 16,047 objects, 4.2 GB in 114 s.

### Fixed

- Object images on SMOS 2.5.0 (smate-lk, 2026-12-06): download without WDS with Pause/Resume 16,047 objects in about 10 min, copy into the SMB share "Pictures" with Pause/Resume, copy back from it, offline regression 54/0. A built-in SD card (`/dev/mmcblk*`, here a second SMOS card under `/run/media`) was listed as "USB drive" and could be ejected; it is no longer offered as a source, target or for Eject (a card in a USB reader is `/dev/sdX` and stays a USB drive). The message for a missing folder no longer names the path twice.

## [3.4.2] - 2026-12-06

### Fixed

- Update on a Pi 4 and a Pi 5 (3.4.1, 2026-12-05): "❌ Ekos did not connect again after the INDI profile restart". After rebuilding the drivers the setup restarts the StellarMate Web Manager service, and the restarted Web Manager starts an autostart profile by itself (3 s later on the Pi 5, 38 s on the Pi 4). The setup's own start request sent meanwhile was never answered: it waited its full 120 s ("The Web Manager did not confirm the start of profile ...", also on stellarmate-vm), and Ekos then did not connect again on both Pis. The setup now waits up to 90 s for an autostart profile to come back by itself and sends a start request only when the profile is not running (`restore_webmanager_profile` in `bin/functions.sh`, also used by `bin/build_indi_onstep_fix.sh`). Test: `test_tools/webmanager_profile_restore_test.py` (5 of 5; checks 1, 2 and 4 red with the code of 3.4.1; check 5 from the live test on the Pi 5, where the Web Manager did not answer for 8 s after its restart)

## [3.4.1] - 2026-12-05

### Fixed

- Mount Bridge on a device without a saved Bridge config (found 2026-12-05 on stellarmate-lk, x86, after the update to SMOS 2.5.0): the Control Center showed "Coupling is Off" and never set the default *Verify/Alert only*, because the Bridge was not running at all.
  - The driver crashed on *Connect* when no mount was set yet: an empty INDI text field holds no string at all, and copying it aborted the process (`std::logic_error: basic_string: construction from null is not valid`). The Control Center connects before it sets the mount, so the Bridge died on every start. Now the Bridge says "No mount device configured - set Active devices -> Mount first." and stays disconnected; it connects once a mount is set. Every other place that copies an INDI text field into a string is guarded the same way, and an empty or invalid indiserver port is reported instead of crashing. Test: `test_tools/bridge_connect_without_mount_test.py` (checks 1, 2 and 4 red with the Bridge of v3.4.0).
  - When the Bridge was not running, the Control Center's self-heal started it through `/tmp/indiFIFO`. On SMOS with KStars from Flatpak that is the Flatpak indiserver, which cannot see `/usr/bin/indi_pifinder_mount_bridge` ("execlp : No such file or directory" every 2.5 min), so the Bridge never came back. It now uses the indiserver that runs PiFinder LX200 (the same package as the Bridge, `/tmp/indiFIFO_system` there); a running Bridge still decides first, `/tmp/indiFIFO` stays the fallback. Test: `test_tools/bridge_restart_fifo_test.py` (4 of 4).
  - The self-heal only set the remembered mount on a connected Bridge, and a Bridge without a mount refuses to connect, so it stayed disconnected. If the Bridge has no mount, the Control Center now sets the remembered one before it connects. Test: `test_tools/bridge_link_before_connect_test.py` (3 of 3, red with the `server.py` before).
  - The Control Center's Mount Bridge readiness watchdog died for good when indiserver reset its connection during a profile restart (`ConnectionResetError` while sending, not turned into an INDI client error), so nothing healed the Bridge until the Control Center was restarted. Every send to indiserver now reports a lost connection as an INDI client error, and the watchdog restarts its loop after any unexpected error. Test: `test_tools/readiness_watchdog_survives_reset_test.py` (3 of 3, all red before).
- Update hung for almost two hours (2026-12-05, stellarmate-lk): after rebuilding the drivers it restarts the INDI profile with `curl -X POST .../api/server/start/<profile>`, and that call had no time limit; the Web Manager, just restarted, never answered although the profile was running. Every call to the Web Manager in the setup and driver build scripts now has a time limit (start 120 s), and an unconfirmed profile start is reported in the update log instead of blocking it. The PiFinder version check on GitHub also gives up after 20 s. Test: `test_tools/webmanager_curl_timeout_test.py` (3 of 3, all red before).

## [3.4.0] - 2026-12-05

### Added

- Control Center, below-horizon cards: **The telescope points at &hellip;** - you say where the telescope points, as at the start of a session with a GoTo Dobson: *It points at the pole (NCP)* (SCP south of the equator), or N / E / S / W in the rows *It points 45° high in the* and *It points at the horizon in the* (0.1°). Mount, Mount Bridge and PiFinder are set to that spot by software; the mount gets a Sync and does not move (never a GoTo: its own position is unknown at that moment). Asked for by Axel after a start on a Pi 5 with mount and PiFinder both 10° below the horizon. New Mount Bridge one-shot `MANUAL_TRIGGER.TRIGGER_SET_POSITION` ("Telescope points here", coordinates from `SYNC_TO_COORDS`): Sync and Push-To in one step, like *Adopt this position* with the user's spot, and the hold once the mount reports the spot (see Fixed); new endpoint `/api/mount_bridge_set_position?spot=pole|high|horizon&dir=N|E|S|W`. Tests: `test_tools/bridge_set_position_test.py` (5 of 5; all 5 red with the Bridge before), `test_tools/set_position_test.py`, `test_tools/set_position_test.js`

### Fixed

- Mount Bridge, *The telescope points at …* (found in the live test on stellarmate-vm, 2026-12-05, right after the feature was merged):
  - The spot is held only once the mount reports it. Before, the Bridge held it right away; a Telescope Simulator whose own alignment model turned the Sync into a place 28° away was then chased with a GoTo to the spot every 2 s. If the mount does not take the spot, the Bridge now says so (ERROR "the mount did not take the spot") and holds nothing, so nothing moves.
  - Positions near the celestial pole: the Bridge's J2000 ↔ JNow conversion (libnova) did not fold its result back into the sky's range, and a hold at Dec 89.85 (J2000) became RA −0.93 h / Dec 90.0048. The Bridge refused it as "not a possible position", so *Goto Push-To*, *Send Push-To to PiFinder* and the hold failed near the pole. Every conversion now folds past a pole (Dec 180 − Dec, RA + 12 h) and keeps RA in 0–24 h.
  - Test: `test_tools/bridge_set_position_test.py` checks 6 (8 points 0.3' from the pole: the Bridge from before refused 3 of 8) and 7 (a parked mount ignores the Sync: before, no error and the spot was held).
  - Known, not changed: the Telescope Simulator has no plain Sync. With the SVD model the sky simulation chooses, a Sync lands up to 50° off, and a point at the pole spoils the model. Without its model it ignores every Sync. So in the simulation the spot is often not taken (the Bridge says so). A real OnStep takes a Sync as a plain position. Measured with `sim_sync_variants.py`, raw data in bm 00251.

- Sky simulation: with a real mount in the profile (found on a Pi 4 with OnStep) and the Mount Bridge not running, the start followed the "Telescope Simulator", which the profile did not have. It reported "The simulator's alignment model could not be reset: Telescope Simulator: property 'ALIGNMENT_SUBSYSTEM_MATH_PLUGINS' not currently defined", and the restore after the follower ended waited for that device for ever, so PiFinder never got a picture to solve. The simulation now follows the mount the Mount Bridge uses: its active mount, else the mount remembered for it, else the one connected mount of the profile (the same search the Bridge's self-heal uses), the Telescope Simulator only when it answers. With no mount, or several connected mounts and none linked, the start is refused with the reason. A restore whose mount no longer answers starts the follower on the mount that is there. Tests: `test_tools/gsc_sim_test.py` (`ChooseMount`, `DeadFollowerMovesToTheMountThatIsThere`), `test_tools/gsc_sim_mount_server_test.py`

- Setup script: started from another folder than the repo (e.g. `bash ~/PiFinder_Stellarmate/pifinder_stellarmate_setup.sh --action=update` from `~`), it did not find its helpers (`$(pwd)/bin/functions.sh`) and went on with empty paths: on a Pi 4 it switched Atomic Updates off, updated packages with pacman and only stopped at "Error creating Python venv" (found 2026-12-03, nothing was overwritten). It now changes into its own folder before loading the helpers, and stops before it changes anything when a helper is missing or did not load. Test: `bin/tests/test_setup_loads_helpers.bats` (3 of 3 red with the old script)

- Mount Bridge: after a move by hand (direction buttons, a push by hand) the Push-To became the new position, so *Send Push-To to PiFinder*, *Goto Push-To* and *Revert to Push-To* led to where the scope already was (found by Axel on a Pi 4 with OnStep, 2026-12-03). The Bridge still holds the new position and syncs the mount to it, but the Push-To now stays the target chosen before (a Goto, a push-to on PiFinder, *Adopt this position*); the three buttons and the blue cross use it. New read-only INDI property `PUSH_TO_TARGET` (J2000); `ORIGINAL_TARGET` is now labelled "Held position". *Revert to Push-To* also works again when no reposition question is pending (before, the Bridge refused it with "No reposition confirmation is currently pending", e.g. after a hand move). Test: `test_tools/bridge_push_to_hand_move_test.py` (checks 3 to 6 red with the Bridge before)

## [3.3.3] - 2026-12-01
**Not stable yet** - read [Status of 3.3.3](https://github.com/apos/PiFinder_Stellarmate/blob/v3.3.3/README.md#status-of-333-not-stable-yet) first.

### Changed

- Control Center: the manual one-shot seed (Set PiFinder position, RA/Dec, Stop injected solve) is now a row under *Other test modes* in the INDI Mount Bridge tile, below the test mode tiles; before it was a collapsed sub-section of *Simulation, Test and Power*. Its mount button is now called **Inject mount position**, so it is not mistaken for the Quick Action *Sync PiFinder from mount* (PiFinder's own Align). The *Synthetic Solve* row with its own Toggle is gone from *Simulation, Test and Power*: it did the same as the tile *Full Simulation (INDI/Mount Bridge)*, which is now the only control ([#754](https://github.com/apos/PiFinder_Stellarmate/pull/754)). Test: `test_tools/test_modes_layout_test.js`
- Control Center: the manual one-shot seed is folded by default (opened with "show" on its head line, like Multi-Point Alignment; the status stays in the head and an opened seed stays open after a reload); its landing-error row appears only while the GSC simulation runs. The Mount Bridge diagram sits in the middle of the room left of the sky column, horizontally and vertically ([#755](https://github.com/apos/PiFinder_Stellarmate/pull/755))

### Fixed

- Mount Bridge: on the Telescope Simulator (simulator profile; its INDI driver keeps an alignment model of its own), the Bridge's landing correction after a GoTo no longer adds a point to that model ([#744](https://github.com/apos/PiFinder_Stellarmate/issues/744), [#747](https://github.com/apos/PiFinder_Stellarmate/issues/747)). Before, the arrival refinement synced the mount at every target, each time with a different landing error; the points contradicted each other and later GoTos landed up to 34' beside the target. Now the refinement sends a GoTo shifted by the offset PiFinder measured (no Sync), and the Sync before a forwarded GoTo is left out while mount and PiFinder already agree within the threshold. Every other mount is corrected exactly as before - OnStep, and also the INDI drivers that keep an alignment model of their own on real mechanics (SkyWatcher Alt-Az, AstroTrac, Digital Setting Circle), where this was not measured. Measured beforehand with `test_tools/pointing_correction_measure.py` (shifted GoTo 0.0 to 0.2' beside the target, Sync 1.6 to 3.4', at most 7.4'); test: `test_tools/bridge_landing_correction_test.py` (the model keeps its point count; with 3.3.2 it grows by one point per target)
- Control Center, sky simulation: right after a start the tile could report the simulation as not running although it ran. The process list of the kernel shows a just started program a fraction of a millisecond late (measured on x86: up to 0.9 ms); the start now waits up to 1 s until the follower is seen ([#753](https://github.com/apos/PiFinder_Stellarmate/pull/753)). Test: `test_tools/gsc_sim_test.py` (`test_start_waits_until_the_new_follower_is_seen`)
- Sky simulation: stopping or restarting it could end PiFinder's camera process for good (no solves afterwards, the page showed "PiFinder cannot solve this field"). Restoring the original test picture copied it over the file PiFinder's debug camera reads at every capture with a plain copy, which truncates the file first; a read in that moment got a half picture and raised `OSError`. The picture is now put back atomically (temporary file, then rename), like every frame the follower writes. Test: `test_tools/pifinder_sky_follow_test.py` (`CopyAtomicallyTest`, fails with the plain copy)
- Sky simulation: starting it returned while PiFinder still solved the unchanged test picture (a fixed place of the sky, RA 18.96 h / Dec +33.6 deg), not where the mount points. The Mount Bridge in the GoTo coupling Syncs the mount to PiFinder's position as soon as it is on, so that place became the first point of the simulated mount's alignment model, and later Syncs (e.g. the one after a stop) moved the mount's report by far more than they should (regression run `live_goto_refine` scenario `stop`: 53' to 823' instead of 9', in 3 of 3 evening runs). The start now waits (up to 30 s) until PiFinder solves where the mount is and says so in its warnings when it does not. Test: `test_tools/gsc_sim_test.py` (`WaitUntilPiFinderFollows`, `StartWaitsForPiFinder`)
- Mount Bridge: after the arrival refinement on the Telescope Simulator the Target (TARGET_STATUS, the Control Center, PiFinder's distance to it) showed the point of the Bridge's own shifted GoTo instead of the Target that was sent, up to the landing error beside it. The shifted GoTo is now the Bridge's own correction and not a Target. Test: `test_tools/bridge_landing_correction_test.py` check 5 (fails with 3.3.3, 0.6' to 0.7' beside the target)

### Known

- In the simulator profile a target now usually takes two short correction slews instead of one: the simulated sky gives every slew, also a short one, a new landing error
- The holding correction (after a Push-To) and Auto-correct still correct with a Sync; not measured yet ([#747](https://github.com/apos/PiFinder_Stellarmate/issues/747))
- Simulator profile: in one of the regression experiments of 2026-12-02 the Telescope Simulator's alignment math returned NaN at a GoTo ("alignment corrected ... -> RA -nanh Dec nan"); its axes stayed NaN and the mount did not move any more until the simulator driver was restarted. Seen once in about 40 runs, not reproduced in nine replays; the sky simulation and the Bridge only send Syncs and GoTos, the calculation is the simulator's own

## [3.3.2] - 2026-11-30
**Not stable yet** - read [Status of 3.3.2](https://github.com/apos/PiFinder_Stellarmate/blob/v3.3.2/README.md#status-of-332-not-stable-yet) first.

### Added

- Control Center: while an install, update or reinstall runs, every control of the page is locked (dimmed, clicks and keys stopped), so a click cannot disturb the run - before, e.g. "Reconnect Mount Bridge" could be clicked while the update rebuilt the INDI drivers. Free stay the header strip, folding sections and tiles, help links and the install terminal. "Unlock controls" in the running strip unlocks for this run and tab (the strip turns amber and warns, "Lock again" locks again); every new run is locked again. Test: `test_tools/run_lock_test.js`

### Fixed

- Control Center: every request checked the password with PAM (one `unix_chkpwd` process per request, 14-19 new processes per second and 17-32 % CPU with a single open page, two to three cores with the pages of a screen recording), which could starve PiFinder's solver. A successful check is now remembered for 60 s, in memory only, as an HMAC under a random per-process key; a wrong password always goes to PAM and the lockout works as before. A password changed on the system is noticed within 60 s

### Known

- Regression run on x86: one live check (`live_goto_refine`) failed in the full run because the Telescope Simulator's alignment model drifts after many syncs ([#702](https://github.com/apos/PiFinder_Stellarmate/issues/702), [#744](https://github.com/apos/PiFinder_Stellarmate/issues/744)); with a freshly started simulator the same checks passed 9 of 9

## [3.3.1] - 2026-11-30
**Not stable yet** - read [Status of 3.3.1](https://github.com/apos/PiFinder_Stellarmate/blob/v3.3.1/README.md#status-of-331-not-stable-yet) before installing.

### Added

- Control Center off and on: "Turn off" next to Restart (Service and power actions › Control Center) stops the Control Center and keeps it off after a reboot (the existing `POST /shutdown`, which disables `pifinder-control-center.service`). It asks first in the top banner, says that PiFinder, INDI and the mount keep running and how to turn it on again, and links the new Readme section [Turning the Control Center off and on](Readme_ControlCenter.md#turning-the-control-center-off-and-on); while an install or update runs it is refused. Afterwards the page says the Control Center is off instead of "connection lost". PiFinder's menu gets **Tools › Control Center › On / Off** (new module `pfsm_control_center.py` via `diffs/pfsm_control_center_py.diff`, entry in `diffs/menu_structure_py.diff`, regenerated against PiFinder 2.6.4); the check mark shows whether it runs, "Off" is refused during an install or update too. Tests: `test_tools/cc_turn_off_test.js`, `test_tools/pfsm_control_center_test.py`
- Control Center, PiFinder tile: a number field next to the Quick keys stands in for PiFinder's number keys (layout A in the free cell bottom left, layout B as a row above ENTER). Enter sends the typed digits one by one to PiFinder's `/key_callback`, the same codes as its own Remote page's numpad, so `31` in the Messier list jumps to M31. No square key is sent afterwards; the user confirms on the OLED mirror. A refused digit stops the row, the field flashes red and keeps the number. `/api/pifinder_key` now passes the digits 0-9 (and still nothing else new). Tests: `test_tools/pf_number_entry_test.js`, `test_tools/pifinder_key_codes_test.py`

### Changed

- Control Center, Install or Update: after Install, Update or Reinstall has started, the page scrolls to the run by itself, the same as the "Show Install or Update" button of the running banner (opens the tile and its terminal if they are folded away). Before, it stayed where the confirmation banner had been. Test: `test_tools/install_terminal_test.js`

## [3.3.0] - 2026-11-30
**Not stable yet** - read [Status of 3.3.0](https://github.com/apos/PiFinder_Stellarmate/blob/v3.3.0/README.md#status-of-330-not-stable-yet) before installing.

### Fixed

- PiFinder LX200 driver: RA and DEC were reported swapped, for as long as the connection lived, after PiFinder had answered one request late. The driver asks again after 2 s; the late answer stayed in the socket (`tcflush()` does nothing on a TCP socket) and was read as the answer to the next request, so every later request got the answer to the one before. The driver now throws away what is waiting before each request and checks that a reply is of the kind that was asked for (RA `HH:MM:SS`, DEC `+DD*MM'SS`). Test: `test_tools/lx200_stale_reply_test.py` (fails with the old binary, passes with the new one)
- Mount Bridge: "PiFinder's target is suspiciously close to RA0/Dec0" came every 2 s while PiFinder LX200 had no push-to target (its TARGET_EOD_COORD sits at 0/0) and filled the INDI log; it is now said once, and again only after the target was elsewhere in between. Test: `test_tools/bridge_origin_target_warning_test.py`
- Mount Bridge: with no fresh PiFinder solve the tick handed an unset mount position to the reposition check; depending on what the memory held, Goto-Forward did not run at all or did. The positions now start as "unknown" and the RA0/Dec0 guard of the reposition check only judges positions that were read
- Test `gsc_sim_test.py`: the new `SetLanding` tests wait until the started child is the follower (right after start `/proc/<pid>/cmdline` can still show the parent; failed once in a regression run)
- Test `solve_trust_model_alignment_test.py`: waits for the Mount Bridge's configuration write before checking that the solve-certainty limit is saved (failed on the slower UTM)

### Changed

- Extra programs after a SMOS update: `tmux` joins `bin/package.list` (Pi: `smos-post-update.sh`). On x86 (UTM, Control host) `restore_after_smos_update.sh` now installs the whole `bin/package.list` instead of only github-cli and rclone, and in a virtual machine also `spice-vdagent` (clipboard between the Mac and the UTM window). Test: `bin/tests/test_extra_packages.bats`
- Control Center, GSC simulation: "Landing error of a GoTo" (none / typical / large) is a runtime setting. The selection is always visible below the mode tiles, also while the simulation runs, and shows the running value. A change applies to the next GoTo that finishes: the sky follower reads it from `~/.pfsm/gsc_sim_landing.json` without a restart, so Test Mode, the solving source, the followed mount and the coupling stay as they are and the picture does not jump. A follower started before this change is restarted once with the new value. The watchdog restarts the simulation with the changed value. New endpoint `/api/gsc_sim_set_landing`. Tests: `test_tools/gsc_sim_test.py` (class `SetLanding`), `test_tools/pifinder_sky_follow_test.py` (class `GotoErrorFileTest`)
- Control Center: the reboot and shutdown questions, the power group label and the lost-connection notice name the device by its hostname instead of "the Pi" (the UTM asked "Reboot this Pi"). Test: `test_tools/power_device_name_test.js`
- Control Center: "Optional external hardware" is a section of its own in the Simulation, Test and Power tile, no longer hidden inside "Hardware test and details" (visible when the hardware test is collapsed)
- Regression runner: fetches the `bats-core` submodule itself when it is missing (a device installed through the Control Center has no submodules); a failed fetch counts as a failure instead of a silent skip

## [3.2.1] - 2026-11-28
**Not stable yet** - read [Status of 3.2.1](https://github.com/apos/PiFinder_Stellarmate/blob/v3.2.1/README.md#status-of-321-not-stable-yet) before installing.

### Fixed

- Install / update: after the drivers were rebuilt, Ekos stayed disconnected from INDI (KStars' INDI panel reached no device).
  When Ekos was connected before, it is now stopped, started and awaited again - also by `bin/build_indi_onstep_fix.sh`. New
  `gui_installer/ekos_session.py`, `test_tools/ekos_session_test.py`.

## [3.2.0] - 2026-11-28
**Not stable yet** - read [Status of 3.2.0](https://github.com/apos/PiFinder_Stellarmate/blob/v3.2.0/README.md#status-of-320-not-stable-yet) before installing.

### Added

- Control Center header: the PiFinder_Stellarmate version on the title and the StellarMate OS version behind the hostname.

### Changed

- Control Center, Mount Bridge area: badges, sky picture and card are centred.
- Mount Bridge: an uncertain plate solve is not used - it moves and syncs nothing, and the log says why. Limit: a false-positive
  probability of 1e-8 (INDI property `SOLVE_CERTAINTY`, 0 takes every solve). On the simulated sky a wrong solve at 7e-06 was
  taken before (#697). Chosen from simulated data; not yet checked under a real sky.
- Multi-Point Alignment: on a mount that fits a model through its points (Telescope Simulator) a point counts when the mount's
  set of alignment points grew, not only when it reports the synced position (#702).
- New `test_tools/solve_trust_model_alignment_test.py`.

### Removed

- `src_pifinder/python/requirements.txt`, an unused old copy: the setup installs from PiFinder's own file. It raised all of the
  repository's dependency security alerts.

### Fixed

- Control Center: the PiFinder and StellarMate Discord links are the ones named in CONTRIBUTING.md.

## [3.1.0] - 2026-11-28
**Not stable yet** - read [Status of 3.1.0](https://github.com/apos/PiFinder_Stellarmate/blob/v3.1.0/README.md#status-of-310-not-stable-yet) before installing.

### Added

- Control Center: the "Update is running" strip at the top has a button **Show Install or Update** that scrolls there and opens
  the terminal.
- Mount Bridge, **park is park**: a mount that parks or goes home (any client or the hand controller) is not synced, its
  position is not taken over, and nothing is moved until the next GoTo; no automatic Sync while it is parked or at home.
- Mount Bridge, OnStep over USB/serial: a GoTo started on the hand controller is followed. The INDI driver does not pass on its
  target, so the place where the slew ends is verified and refined.
- Mount Bridge and Control Center: setting **"Mount has its own alignment"**, saved per mount. The Bridge then never syncs that
  mount by itself; GoTos you ask for are refined as before, a difference is offered as a Sync (`MOUNT_OWN_ALIGNMENT`,
  `MOUNT_SYNC_OFFER`). New `test_tools/park_home_controller_goto_test.py`.
- CONTRIBUTING.md: where to ask (StellarMate and PiFinder Discord), how to report an issue and which conventions an issue must
  follow, with a bug report form. The Control Center documentation names today's mode tiles.
- Control Center, "Install or Update": the terminal stands right of the checklist and takes no room until there is output or a
  message.
- Control Center, time and location check: KStars (reference), mount, PiFinder and Pi side by side (time, UTC offset, location); an
  OnStep on the network is asked for its own clock and site; on a Control host the PiFinder client's computer (clock, time zone,
  location of its KStars) is checked as well. The name of a differing source is marked at the start of its line. **Set mount from KStars** with a result for every step, **Recheck**,
  and a notice that stays until **Dismiss**.

### Fixed

- After a reboot PiFinder could take port 80 before StellarMate's web server had started: that web page (nginx) stayed away and
  the simulated sky solved nothing, because PiFinder is expected on port 8080. `pifinder.service` now starts after
  `nginx.service`.
- OnStep mount type fix (#227, `bin/build_indi_onstep_fix.sh`, optional): follows the installed INDI version instead of the pinned
  2.2.2 and reads the source list from that version; `--build-only`. Checked with 2.2.5: still needed for fork and alt-az
  controllers. New `test_tools/onstep_mount_type_check.py`.
- Time and location check: after writing to the mount it says whether the mount still reports a position and how far it moved.
  The simulated sky no longer stops when a mount reports "nan" (seen from the Telescope Simulator's alignment calculation).
- Control Center: the "mount's clock is hours behind" notice was a false alarm (INDI keeps the time last set on the mount, it does
  not run on). The automatic "correction" built on it is removed: it switched KStars' real-time clock off and on again every few
  seconds.
- Mount Bridge, OnStep over USB/serial: an alignment running on the controller is detected through the INDI driver, so the Bridge
  no longer syncs during it (OnStep counted that Sync as a centred star). It also no longer syncs when the coupling is switched on
  during an alignment, and Multi-Point Alignment is refused meanwhile. New `test_tools/onstep_usb_alignment_test.py`.
- Control Center: a coupling switched off anywhere (for example in KStars' INDI panel) stays off; before, the self-healing switched it
  on again after some seconds.
- Mount Bridge: switching the coupling to Off stops a slew the Bridge started itself (GoTo from PiFinder, refining, Goto Push-To);
  before, the mount drove on (#231). A GoTo from another source and a Multi-Point Alignment are not touched. New
  `test_tools/bridge_off_stops_slew_test.py`.

### Changed

- Live tests: a star field the simulated camera cannot solve or solves wrongly (#697) is left for the next one in every GoTo of the
  tests that choose their own target; each such case and an incomplete simulator alignment (#702) appears as a `note` in
  `summary.txt`. New `test_tools/field_problem_test.py`.
- README: both limits of the simulated environment are named under "Status of 3.0.0".

## [3.0.0] - 2026-11-28

> A large step in how PiFinder and the mount work together: GoTo from anywhere ends on the object, one name for the target
> (Push-To), the Bridge pauses during guiding and alignments, OnStep hand controller and alignment support, a simulated sky, and the
> fix for the Mount Bridge's long-standing drop-outs (#385). **Not stable yet**, not tested under the real sky - see "Status of
> 3.0.0" in the README. Version 3 because of the size of the change; nothing an existing installation relies on was removed apart
> from the three-branch model (`alpha`).
>
> **Checked** on a Raspberry Pi 5: `test_tools/run_regression.sh all --move` (page, Python and shell tests; the Mount Bridge
> against stand-ins; GoTo and alignment runs on the Telescope Simulator with the simulated sky); a real OnStep 10.14a indoors
> (controller GoTos, a three-star OnStep alignment, refining, with a stand-in PiFinder sky).
>
> **Not checked:** the real sky and camera, Raspberry Pi 4 and x86 installation, a standard PiFinder as client, the Control
> Host / Client combination.

### Added

- Regression run `test_tools/run_regression.sh` (offline, driver and live-simulation groups, raw logs kept) and `test_tools/README.md`.
- README: the ports on a StellarMate device, and what is not stable yet.
- x86: PiFinder's solver uses its own star finder instead of stopping on the bundled ARM `cedar-detect-server` (#234; untested on x86).
- Multi-Point Alignment with an OnStep connected over the network runs a real OnStep alignment (home question, stars counted by the controller, replacement stars, Continue after Stop, **Save to OnStep**). Before, it only sent Syncs, from which OnStep builds no model.
- Mount Bridge, OnStep over the network (#658): GoTos started on the hand controller, the OnStep app or SkySafari are followed (the controller's target is read on a second network port, read only), and an alignment running on the controller pauses the Bridge.
- A short FAQ (`docs/FAQ.md`, German `FAQ_de.md`), starting with: PFSM keeps running while the phone's screen is locked.
- Control Center: a yellow card for the Mount Bridge's question after a sudden disagreement without mount movement (what happened, what to do, two buttons; PiFinder shows CHECK MOUNT), and a red card and red status when the Bridge does not read its mount or PiFinder (`BRIDGE_BINDING`).
- Mount Bridge pauses during Ekos alignments (plate solve, polar alignment, mount model); after a solve with a Sync, PiFinder is aligned to the mount's position.
- README: which GoTo does what (PiFinder, KStars, the StellarMate app's SLEW and GO); concept for aligning PiFinder after an Ekos solve.
- Control Center: the mount's node in the Mount Bridge diagram shows its state as a symbol (tracking, blinking while slewing, stopped, parked, unknown).
- Control Center, mode "Real Hardware + GSC Simulation" (#664, #344): a fourth mode tile that replaces the camera frame with a star field from the GSC catalogue, solved by the real Cedar/tetra3 solver; follows the mount over INDI (`test_tools/pifinder_sky_follow.py`: alignment point, simulated misalignment, absorbs Syncs, GoTo landing error that grows with the slew length, hand-controller motion counts as real movement). It is "on" only when it really works, remembers what was last chosen (a watchdog restarts a dead follower and switches PiFinder's Test Mode on again after an update, a crash or a reboot, bounded against restart loops) and waits until INDI and the mount driver answer before restarting. Full Simulation and Fake Mode move into "Other test modes".
- Mount Bridge: `TARGET_STATUS` (the requested GoTo target and PiFinder's offset from it, #657) and `POSITIONING_STATUS` / `POSITIONING_PHASE` (attempt, residual, elapsed time, hands off, #665) as INDI properties; the Bridge also reports to PiFinder, whose screen shows "HANDS OFF" in the title bar while the Bridge works, then "ON TARGET" / "Hand OK n'" (patch `pfsm_bridge_status.py`, `ui_base_py.diff`).
- Control Center, sky area: one card under the sky picture for every state (headline with "Hands off / Hands free", a four-step band, one line, one reason, Why? / Run so far / Details), the targets as markers in the picture, time left and date right in the picture's top corners, the (i) in its bottom left corner, a fixed column width, and no second text block under the card.
- Control Center: "Sync PiFinder from mount" without a plate solve injects the mount's position instead of refusing; "Copy to clipboard" below every terminal window; Multi-Point Alignment as a tile in Quick Actions; Settings and "Setup checklist & diagnostics" as tiles of their own; a Branch selector above "What is this device?".
- `test_tools/`: `bridge_props.py`, `onstep_watch.py`, `bridge_messages.py`, `bridge_stall_catcher.py` (catches a silent Bridge and what the other devices do at the same moment, #385); docs `docs/concepts/mount_bridge_target_transparency.md` and `pifinder_realmode_sky_simulation.md`.

### Changed

- One name for what PiFinder points to and the Bridge keeps: **Push-To** (blue cross; buttons **Goto Push-To**, **Send Push-To to PiFinder**, **Revert to Push-To**; before: "... Target"). The ring is the **Last GoTo** and appears only when it is somewhere else.
- Multi-Point Alignment: its stars are neither Push-To nor last GoTo, and afterwards (also after Stop) the Bridge moves nothing until the next GoTo; the screen says "Waiting for the next GoTo" while the mount is away from the Push-To.
- Mount Bridge: that question no longer times out after 45 s and drives back; nothing moves until it is answered, a new GoTo is given, or mount and PiFinder agree again. After an alignment that moved the mount without any command the Bridge keeps off, too.
- Alignment pause: ends when nothing alignment-related is observably going on (no fixed 2 minutes); the page shows what keeps it.
- Control Center: after a movement by hand the card says "Holding Push-To" instead of "On target".
- Mount Bridge, GoTo coupling: after a movement by hand the mount is synced to PiFinder at once instead of asking the 45 s question; after a stop (abort) the Bridge does not move the mount until the next GoTo.
- Below the horizon PiFinder's position is treated as what it is, never a plate solve: the cards say so, "Sync PiFinder from mount" is confirmed without asking the camera, and mount and PiFinder both below show one calm "end of session or start-up" card.
- Sky simulation: no stars are rendered while the mount points below the horizon.
- "Sync PiFinder from mount" reaches its goal instead of refusing when the mount is outside the camera's field of view: the sky simulation is rendered at the mount again; on real hardware the position is set and the confirmation says whether the camera agrees.
- PiFinder is asked on port 80 only when nothing at all listens on 8080 (a PiFinder on its own operating system).
- Control Center, both Sync buttons: the line stays on "waiting for the confirmation" (seconds, distance) until PiFinder and mount really agree, then says after how many seconds, or that it was not confirmed after 60 s. Messages are shown in full.
- Control Center: in a profile without a Mount Bridge (PiFinder alone, e.g. on a Dobsonian) the card under the sky picture is hidden.
- The drivers ask PiFinder on port 8080 first, then 80 (on StellarMate port 80 is nginx in front of EkosLive).
- Plain wording: "Mount and PiFinder differ by 103°" (was "Still 6157′ off after 0 attempts"), "you can steer by hand", "No manual sync yet" with a grey dot.
- Wording of the positioning status, which was not understood: PiFinder's title bar says "MOUNT MOVING" (was "HANDS OFF") and "MOUNT OFF 103°" (was "Hand OK 6157'"; distance between mount and PiFinder, bright on black); the Control Center card shows "Don't touch the mount" only while the mount is moved (no "Hands free" badge).
- Control Center restarts an unresponsive Mount Bridge only after 60 s of silence instead of 15 s (#385), and says so when the Bridge stops answering during a move.
- Drift and altitude badges have one fixed width, so the diagram does not move when the number or the label changes.

### Removed

- The `alpha` branch of the branch model: development happens on `dev` (and short-lived branches from it), releases on `main`.

### Fixed

- Multi-Point Alignment: the Bridge's holding check could slew back to the Push-To in the middle of a run when a star was close to it.
- "Send Push-To to PiFinder" no longer counts as a push-to that moves the mount; a manual Sync no longer ends the waiting for the next GoTo.
- Control Center: the result of the last manual Sync stands in the heading of "Sync positions (once)" instead of in a box of its own.
- Card under the sky picture: with a high drift it names the Bridge's own reason for not correcting (before: always "Waiting for a fresh solve"), and "On target" shows PiFinder's distance from the target (before: the distance between mount and PiFinder).
- Multi-Point Alignment: a point counts only when the mount reports the synced position; an ignored Sync is logged and not counted.
- Multi-Point Alignment keeps PiFinder awake in every coupling mode; more room between Start and Stop alignment.
- The warning "PiFinder has drifted ... from the Push-To" is not logged while the mount is meant to be elsewhere (slewing, aligning, waiting).
- Control Center, Multi-Point Alignment: room between the rows; the first direction button starts under the search radius field.
- During a Multi-Point Alignment the card says "Aligning" with the point and "Don't touch the mount", PiFinder "ALIGNING" (before: the earlier GoTo's "On target").
- "PiFinder LX200" is reconnected when PiFinder was restarted together with the Control Center (before, it stayed on a dead link and PiFinder got no targets).
- Mount Bridge: "Adopt this position" syncs the mount to it; before, the same question came back at once.
- Control Center: restarting the Mount Bridge uses the FIFO of the INDI server it runs on (profiles that mix driver sources run two).
- Mount Bridge: a mount that started after the Bridge connected, or was selected later, is read again without restarting the driver (#662).
- Mount Bridge: "Goto Push-To" is verified and refined; before, the Bridge took its own slew for somebody else's and kept the landing position.
- Sky picture: a slewing mount is labelled "slewing", not "stopped".
- Sky simulation: after a reboot the simulated sky could start tens of degrees off, because the start-up position changes of the mount were taken for Syncs.
- Mount Bridge: an unreachable target no longer leads to endless re-slewing; after 3 attempts nothing moves until the next GoTo.
- PiFinder received declinations between 0 and -1 degree with the wrong sign (patch to PiFinder's pos_server.py).
- Mount Bridge: a GoTo sent to the mount (KStars, Ekos, StellarMate app SLEW/GO, any INDI client) is brought onto the requested object like a GoTo sent to PiFinder, instead of keeping the position the scope happened to land on (#170).
- Control Center: the card under the sky picture shows whole sentences (two lines, fixed height) instead of cutting them off.
- Sky simulation: switching it off and on can no longer leave two programs painting the picture.
- Sky simulation: after reconnecting (profile restart, update) the start-up jumps of the mount are no longer taken for Syncs (the simulated sky ended up 180 degrees off).
- Sky simulation: no longer crashes when a mount reports a right ascension outside 0..24 h (the picture stayed frozen).
- Mount Bridge: after a binding retry the Bridge no longer saw PiFinder's target and forwarded no GoTo (libindi's watchProperty() drops every other property of the device for good); it now reconnects instead.
- Mount Bridge: checks after every slew that the mount arrived where it was sent (wrong alignment model, limit, abort) and does not Sync if not; positions below the horizon are no longer adopted as the target.
- Sky simulation: starts the Telescope Simulator with a sound alignment model (after one far Sync its GoTos landed 180 degrees off). New live check: test_tools/mount_model_check.py.
- Mount Bridge: "On target" only if PiFinder is on the GoTo target as well; mount and PiFinder agreeing somewhere else is now reported as "Off target" (card and PiFinder title bar).
- Control Center: a profile restart from Ekos or the SMOS app no longer puts every driver into indiserver twice (the Control Center started the profile in the gap between stop and start; it now waits 30 s).
- Sky picture: names near the edge are no longer cut off ("Mount (stopped").
- Mount Bridge went silent for about 51 s at a time and the Control Center reacted late (#385): three requests to PiFinder printed the response (an HTML error page from port 80) into the driver's INDI stream. The response is now discarded.
- Sky simulation: the sky follower connects again when INDI closes its connection (profile restart); before, PiFinder's picture stayed frozen.
- Installer: patches that create a file no longer append the content again on every update (the oldest copy won, so changes never arrived).
- Mount Bridge: Auto-correct (Sync) only syncs to a frame exposed after the mount stopped (#659); the reposition detection no longer preempts the arrival verification (SETTLING, #663); nothing impossible reaches the mount, a (re)link never starts a Goto, a late mount driver is bound again; PiFinder LX200 does not republish a target within 1 arcminute of the published one (it started a second slew 30 s after a GoTo).
- Sky follower: writes the sky again when something replaces PiFinder's test picture (an update put the original back and the simulation never solved).
- Control Center: a mount that tracks and stands still no longer raises "Mount not responding". The check took "same RA/Dec for 60 s" as silence, but a tracking mount reports the same position for minutes (OnStep to one second). Unchanged coordinates now only count as silence when the driver marks them Alert too (it does when it cannot read the mount); a driver without a state keeps the old rule. New `test_tools/mount_silence_test.py`.
- GSC simulation: the follower moves to the Bridge's active mount when the profile switches the mount (for example from a real mount to the Telescope Simulator). Before, it kept following a device that no longer existed, the picture never moved, and the tile still said "on". The watchdog restarts it on the new mount (bounded like a dead follower).
- Control Center: one slow answer of the Bridge no longer turns the page to "Not coupled"; three missed polls in a row (about 6 s) do. The Bridge answers a `getProperties` in 0.1 ms and sends every 2 s; what is sometimes late is indiserver in between (measured 2026-11-26).
- Control Center: the "Sky for" line in the card's details keeps a separator between time and date.
- Mount Bridge readiness watchdog, new check 3.5: a Bridge that is connected and answers everything but was never bound to its mount and PiFinder (it published nothing for 15 minutes after a profile switch to the Telescope Simulator) is found by its `MOUNT_HORIZON_STATUS` staying `Idle` for 45 s, and its connection is cycled (at most 3 times per 10 minutes, not while guiding is held). New `test_tools/bridge_binding_test.py`. The cause of the missed binding itself is not yet found (see the issue).

## [2.6.1] - 2026-11-26

> Update safety release: PiFinder's own update path is closed, PiFinder's v2.6.0 data migration is run by PFSM, two early-warning tools (patch drift against upstream tags, compatibility with the system)
> are added, and the clock warning no longer cries wolf on a Pi without NTP. No breaking changes. **Released from `dev` only**; `main` stays at v2.3.0.
>
> **Checked:** `bin/tests/run_all.sh` (all bats tests, including the new ones for the stubs, the data migration and the driver build stamp), `python3 test_tools/compat_check_test.py` (14),
> `python3 test_tools/patch_drift_check_test.py` (4), `node test_tools/clock_warning_test.js`; `software_py.diff` dry-run against PiFinder 2.3.0, 2.5.1, 2.6.0, 2.6.1, 2.6.3 and 2.6.4;
> PiFinder's own v2.6.0 script on synthetic configs and on a copy of the real one; `bin/compat_check.py` on the Pi 5 (all five checks ok); `patch_drift_check.py` against 2.6.4 (pinned: no failure) and 3.1.3-beta.
>
> **Not yet seen live:** the three setup changes in a real update (the menu patch `software_py.diff`, the data migration, and the compatibility check at the end of the setup; the build stamp is written at the next driver build),
> the grey "Pi clock not NTP-synced" line in the real page, and the Control Center card for the compatibility check (not built, only `GET /api/compat_check`).
> Open: the version whitelists in the patch script still name 2.3.0 to 2.6.3, where `main_py` and `align_py` (shaped for 2.6.4) no longer apply.

### Added

- `bin/compat_check.py`: a read-only compatibility check that asks whether what PFSM built still fits the system (a SMOS or package update can move these without PFSM noticing): the venv's Python against the system's, the PFSM INDI drivers (`ldd`, and the libindi version they were built against, now recorded in `~/.pfsm/driver_build.json` when the drivers are built), libcamera, KStars' D-Bus clock action, and the installed PiFinder against the pin. Each result says what is wrong and what to do. It runs at the end of the setup and of the SMOS restore script and is served as `GET /api/compat_check`; a Control Center card is not built yet. Tests: `test_tools/compat_check_test.py`, `bin/tests/test_driver_build_stamp.bats`.
- `test_tools/patch_drift_check.py`: dry-runs every PFSM patch against the pristine files of PiFinder tags (default: the pinned tag, the newest release, the newest beta) with the diff-to-file mapping read from the patch script, so a new PiFinder version that moves our anchor lines is found before a pin change, not during the setup. Reports clean / offset / fuzz / new file / legacy / upstreamed / FAIL / MISSING; exit status 1 when the pinned tag fails. Tests: `test_tools/patch_drift_check_test.py`.
- PiFinder data migration: PFSM now runs PiFinder's v2.6.0 migration itself (clears a stale `flop_image=true` on the shipped "Generic Dobsonian" in `~/PiFinder_data/config.json`, which would mirror the object image). Upstream runs it from its own post-update script, which PFSM does not use, so configs that jump from PiFinder 2.5.x to 2.6.x kept the bad value. It is idempotent, backs up `config.json` first (the copy is kept only if the file changed), is skipped while PiFinder runs, and never stops an update (`run_pifinder_data_migrations()` in `bin/functions.sh`, called by the patch script). The documentation now keeps PiFinder's **data** (what a new version adapts) apart from the code path and the system settings.

### Fixed

- PiFinder's own update path is closed. The menu's "update" and the two scripts copied into `~/PiFinder` (`pifinder_update.sh`, `pifinder_post_update.sh`) would have done a `git pull` of the newest PiFinder release (bypassing the pinned and tested version and the patches) and run upstream's migrations; on SMOS they failed anyway because they point at `/home/pifinder`. The scripts now refuse and name the Control Center, and the menu says *Update via Control Center* (new `diffs/software_py.diff`, applies to every supported PiFinder version). The old post-update copy had stopped at the PiFinder 2.1 migrations; none of the migrations was ever run by PFSM (no `~/PiFinder_data/migrations` folder).

### Changed

- Documentation: a checklist for every change of the PiFinder pin (docs/concepts/lifecycle_install_update_upgrade.md section 4.2: compare upstream's setup/update scripts and migrations, test patches against every supported version) and the state of the upstream migrations against PFSM. Upstream's `RemoveIPC=no` (PiFinder 2.6.1) is not applied and not needed on SMOS as long as the user has lingering enabled (it has).
- Control Center clock warnings: the yellow strip "The Pi's clock is not synchronised" is gone. In the field (no internet, time from the phone or GPS) a Pi without NTP is normal, so the strip would have been a false alarm that gave wrong advice. A Pi that is not NTP-synchronised is now only noted in grey on the time line under the Sky (`Pi clock not NTP-synced`); the yellow strip stays for the mount's clock differing from the Pi's.

## [2.6.0] - 2026-11-25

> OLED mirror release: the PiFinder tile's OLED mirror follows the picture PiFinder delivers, so the Rev 4 display (1.91" OLED, 176 x 176) is shown at 244 px.
> No breaking changes. **Released from `dev` only**; `main` stays at v2.3.0.
>
> **Checked:** `node test_tools/oled_mirror_size_test.js` (5 checks); the sizing logic rendered in headless Firefox (128 -> 192 px hard pixels, 176 -> 244 px smoothed);
> PiFinder 2.6.4 started with `--display headless_320` on the Pi 5 serves clean 320 x 240 pictures (menus and settings), which the tile now shows at 244 x 183.
>
> **Not yet seen live:** the tile with a real Rev 4 (no Rev 4 hardware was available; the 176 picture in the mockup was an illustration), and the tile layout with the 244 px picture in the real page.
> `bin/display_off.py` still drives the display as a 128 x 128 SSD1351 and is unverified for Rev 4 (#646).

### Added

- Control Center, PiFinder tile: the OLED mirror follows the picture PiFinder delivers. Rev 4 has a 1.91" OLED with 176 x 176 pixels (about 62 % more viewing area; PiFinder 2.6.4 detects it by itself and already serves the picture in that resolution): it is now shown at 244 px (the 27 % longer sides of the bigger display), smoothed, instead of being squeezed into the old 192 px box. The 128 x 128 picture of Rev 3 stays as before (192 px, hard pixels). A picture that is not square (for example a 320 x 240 LCD) keeps its aspect ratio instead of being squashed. Not yet seen with real Rev 4 hardware (the 176 picture in the mockup is an illustration).

## [2.5.0] - 2026-11-25

> Clock warnings release: the Sky shows the moment it is computed for, and yellow strips warn when the mount's clock or the Pi's clock is wrong.
> No breaking changes. **Released from `dev` only**; `main` stays at v2.3.0.
>
> **Checked:** `node test_tools/clock_warning_test.js` (21 checks), `python3 test_tools/clock_status_test.py`, `node test_tools/sky_panel_test.js`; on the Pi 5 the
> time line under the Sky matches the clock of a KStars on another computer, no strip shows while the clocks agree, both strips and the yellow time line were
> seen in the real page (values injected from the browser console), and a mount clock set 20 minutes wrong was corrected by the Control Center within about 10 s.
>
> **Not yet seen live:** a strip appearing by itself (the automatic correction is normally faster than the 60 s debounce, so it only stays when that correction fails),
> and the *Set mount time now* button pressed in the page (it runs the same KStars pulse the automatic correction uses).

### Added

- Control Center: **clock warnings**. Found live: a KStars on the desktop showed the mount below the horizon while the Sky said 72° (that KStars was set to 11:30 instead of 21:55); nothing on the page could have told the user. The Sky now shows the moment it is computed for (`Sky for 21:58 CET · 25 Nov`, the Pi's clock, in the Pi's timezone) so it can be compared with the KStars clock; a KStars on another computer keeps its own clock that INDI does not expose, so no warning is possible for that one. New yellow strips at the top of the page (same look as the other notices) appear after a minute when the mount's clock differs from the Pi's by more than 10 minutes (button *Set mount time now*, the existing KStars pulse) or when the Pi's clock is not NTP-synchronised; the line under the Sky turns yellow with them. New `GET /api/clock_status` and `POST /api/mount_time_refresh`; help section *Clock warnings* and, under the Sky's (i), *KStars on another computer shows the mount somewhere else* (symptom, cause, why no warning is possible, how to check and fix it).

## [2.4.0] - 2026-11-25

> PiFinder 2.6.4 release: the pin moves from PiFinder v2.6.3 to **v2.6.4** (upstream release of 2026-11-22). Two patches were
> regenerated, a new safeguard keeps PiFinder's `python/tetra3` link alive, and the setup script now restarts itself after a
> branch switch. No breaking changes. **Released from `dev` only**; `main` stays at v2.3.0 (pin 2.6.3) for now.
>
> **Checked:** all 29 patch calls against a fresh 2.6.4 without rejects; our own tests (18) and the new bats test; a real update on
> the Pi 5 (SMOS 2.4.0, OnStep): PiFinder at v2.6.4, `pifinder` service active, PiFinder web API answers (`/api/align` refuses
> correctly without a solve), PiFinder LX200 and Mount Bridge connected.
>
> **Not yet seen live:** camera and a real sky solve, "Sync PiFinder from mount" with a star in the field, Full Simulation with a
> fake solve, Pi 4, UTM, and the restart-after-branch-switch fix on a real run (only simulated). The keyboard process dying with
> `lgpio.error` on the Pi 5 is the known UPS-shield GPIO clash and predates 2.6.4.

### Changed

- **PiFinder pin moves from v2.6.3 to v2.6.4** (upstream release of 2026-11-22; `version.txt`, `pifinder_stellarmate_setup.sh`, the version whitelist of `patch_PiFinder_installation_files.sh`). Two patches had to be regenerated for it: `main_py.diff` (the sleep state machine now sits on top of 2.6.4's new `update(keep_awake)`) and `align_py.diff` (the Align stamp now follows 2.6.4's `config_object.save_target_pixel()`). The other patches apply unchanged (line offsets only). The two Align test files' fake configs gained `save_target_pixel`.
- `pifinder_update.sh` stops with a clear message when `git pull` fails (as upstream's own does since 2.6.4).

### Fixed

- PiFinder 2.6.4 stopped tracking `python/tetra3` (upstream ADR 0035): in 2.6.3 it was a tracked symlink that a checkout of the newer tag removes, and a fresh clone never has it, so `import tetra3` would fail. New `ensure_tetra3_symlink()` (bin/functions.sh) recreates the link on every install/update (patch script and `pifinder_post_update.sh`); unit-tested in `bin/tests/test_tetra3_symlink.bats`.
- The setup script now restarts itself once after it switched the branch (`--branch=...`): before, the run kept the pinned versions of the OLD branch's script while the patches already came from the NEW one (found live: switching to the branch with the 2.6.4 pin updated PiFinder to 2.6.3 and then applied the 2.6.4 patches, two hunks failed; a second run fixed it).

## [2.3.0] - 2026-11-25

> Control Center layout release: the **Mount Bridge** block groups its badges (PiFinder | Drift, Bridge, Alt | Mount) and
> shows the **Sky** picture beside them with the two status lines under it; the PiFinder tile's OLED mirror is larger;
> the Sky's names no longer cover its symbols and its sync arrow now points the right way; "What is this device?" in
> Install or Update uses two real buttons. No breaking changes, nothing changed in the drivers.
>
> **Checked:** the page rendered headless in Firefox at phone, tile and wide widths, `node test_tools/sky_panel_test.js`;
> the Sky's name placement and its position below the status line were seen on the Pi 5.
>
> **Not yet seen live:** the grouped Mount Bridge block with the Sky beside it (built last), the Sky arrow direction fix,
> the new device-choice buttons, and all of it on a phone and on a Dobsonian profile without a Mount Bridge.

### Changed

- Control Center, Mount Bridge block (#634): the badges are grouped as PiFinder | Drift, Bridge, Alt | Mount (Drift left, the Bridge badge always in the centre, Alt right). With room they sit in one row; otherwise the groups stack centred and the blue arrows turn vertical between them (PiFinder, Bridge and Mount on one axis). The Sky picture sits to the right of the badges (below them on a narrow screen), and the two status lines ("Drift exceeds threshold", "verify alert") now sit under the Sky. The badges themselves are unchanged. For a PiFinder-only profile (Dobsonian, no Mount Bridge) the Sky stays alone.
- Control Center, Install or Update (#630): "What is this device?" now has an intro sentence and two real buttons (StellarMate + PiFinder, StellarMate + Control host only); the explanation of the selected setup is shown below them, with the same wording and colours as before. Only the look changed, the selection itself works as before.
- Control Center, PiFinder tile (#620): the OLED mirror is 25 % larger (192 px instead of 154 px) and the LONG key sits in the free bottom-right cell of the key grid instead of beside it. In a read-only tab the Sky is no longer dimmed (nothing polls there). Keypad styles B and C only follow the new key order.

### Fixed

- Control Center, Sky tile (#632): the arrow now starts at the position that is below the horizon and points to the other one, matching the recommended action (PiFinder below the horizon: *Sync PiFinder from mount*, PiFinder moves onto the mount). It pointed the other way before. A position only a few tenths below the horizon now reads e.g. "PiFinder −0.4°" instead of "−0°".
- Control Center, Sky tile (#622): names no longer cover marker symbols or each other when mount and PiFinder (or Goto and Held) are almost on one spot. Each name is placed on the nearest free spot (three rings around its marker, sides, above, below, corners), treating every symbol, the N/E/S/W letters and the notes as obstacles; the mount dot is drawn on top of PiFinder's diamond so both stay visible.

## [2.2.0] - 2026-11-25

> Mount Bridge and Control Center release: **Sync PiFinder from mount** is now PiFinder's own Align (real sky) or an
> injection (Full Simulation); both Sync buttons check that the mount really took the position and warn when it did
> not (parked, not answering); the new **Sky** tile shows mount, PiFinder, Goto and Held target on a small all-sky
> picture; the driver writes the Sync result to the INDI log. No breaking changes.
>
> **Verified on the Pi 5 (Full Simulation):** "Sync PiFinder from mount" (injection), "Sync mount from PiFinder" with the
> read-back check, the Sky tile, the Goto target and the mount state in the picture, and the new driver properties.
>
> **Not yet verified on real hardware / real sky:** PiFinder's Align from "Sync PiFinder from mount" with a star in the
> field; the message for "Sync mount from PiFinder" while PiFinder is below the horizon (tested as code only); the
> yellow mount cards with Reconnect and Unpark against the real OnStep; the Sky tile on a Dobsonian profile without a
> Mount Bridge and on narrow screens; the driver's "Mount took the Sync" line seen in KStars/Ekos' INDI log.

### Added

- Control Center, Sky tile (#613): without a Mount Bridge (for example a Dobsonian with push-to only) the tile now works too: the Control Center computes altitude/azimuth itself from PiFinder LX200's own position, its Goto target and the observer location KStars or the StellarMate app set (maths checked against libnova, `python3 -I test_tools/sky_math_test.py`). A position that does not exist yet says so inside the picture ("PiFinder: no position", "Mount: no position") instead of silently being left out; the (i) now sits level with the top of the picture.
- Mount Bridge driver: the result of a manual Sync now also goes to the INDI log, so KStars and Ekos users see it, not only the Control Center page. After "Sync Now" / "Sync to coords" the driver checks the mount's reported position for 6 s and logs INFO "Mount took the Sync ..." or WARN "Mount did not take the Sync ..." (naming a parked mount, or a mount that does not answer). Levels follow the driver's existing convention: INFO success, WARN not confirmed, ERROR failed or refused (#609).
- Control Center: **Sky** tile next to PiFinder's screen and keys (docs/concepts/sky_position_panel.md, #598/#607): a small display-only all-sky picture (north up, east left) with the mount, PiFinder, the last Goto target and the held target. The mount's name and colour give its state (green tracking, yellow stopped, red parked); the line between mount and PiFinder is green/yellow/red for agree/far apart/below the horizon; an arrow appears only when exactly one of them is below the horizon and points to the one to correct. Position below the horizon sits hollow at the rim with its altitude ("PiFinder −14°"). Needs the observer location (KStars / StellarMate app); without it the tile says "Location unknown". Help (i) at help.html#sky-panel. `/api/mount_bridge_drift` returns the data in a `sky` key. Tests: `node test_tools/sky_panel_test.js`.
- Mount Bridge driver, step 1 of the Sky Position Panel (docs/concepts/sky_position_panel.md, #598/#600): `MOUNT_HORIZON_STATUS` and `PIFINDER_HORIZON_STATUS` gain `AZIMUTH_DEG` (from north, east 90); new `GOTO_TARGET_HORIZON_STATUS`, `HELD_TARGET_HORIZON_STATUS` and `OBSERVER_LOCATION`; `indi_client.mount_bridge_status()` returns a `sky` key. The observer location now comes from INDI `GEOGRAPHIC_COORD` (set by KStars or the StellarMate app) first and PiFinder's GPS second, and is looked up once per 3 s instead of once per horizon check. No visible GUI change yet.
- Control Center, Mount Bridge (#583): "Sync mount from PiFinder" no longer reports success just because INDI accepted the command. It reads the mount's position back for up to 6 s; if the mount did not move to PiFinder's position (a driver that is connected but silent, e.g. after the network dropped) the feedback line turns yellow: "Mount did not take the sync". A parked mount (which ignores Sync) is detected before anything is sent: the page says "Mount is parked" and a yellow card offers **Unpark mount**. A yellow card "Mount not responding" appears when the mount's reported position has not changed at all for 60 s while its driver says connected (a live mount's RA keeps moving even when parked; simulators are exempt; the card clears by itself when the position moves again) and offers **Reconnect mount**, which disconnects and connects the mount driver again, only when clicked and not while Ekos is guiding; for a USB mount it also says to unplug and replug the cable if that does not help. Nothing is unparked or reconnected automatically.
- Control Center, Mount Bridge: **Sync PiFinder from mount** is now PiFinder's own Align (new `POST /api/align` in PiFinder, patched in via `diffs/api_extensions_py.diff`, `main_py.diff`, `server_py.diff`). It tells PiFinder where the mount points without pausing real plate-solving, so there is nothing to switch off afterwards. It needs a current plate solve and the mount inside PiFinder's field of view; when it can't align it says why (no solve, mount is X° off the field centre, timeout) instead of timing out silently. In Full Simulation (no camera) it still injects the mount's position. The align is not stamped as a "user align" (`align_on_radec(record_align=False)`), so the Mount Bridge does not Sync the mount to its own position, which would add a pointless point to a pointing model such as OnStep's. Tests: `diffs/test_api_align_py.diff`.
- Control Center, Mount Bridge Quick Actions: a fixed feedback line under the two Sync buttons shows the last Sync result with its time. It is always there and only its text changes, so nothing moves when a result arrives.
- `bin/smos_update_state.py`: read-only before/after comparison for a SMOS update (`snapshot`, `compare`). Records version, kernel, boot configuration (`root=`, `LABEL=` lines, boot entries), subvolumes, key package versions and unit states, and flags changes that an update must not cause (a root label the disk does not carry, as in #561). Asks the SMOS update API only questions, never `GET /api/software/upgrade`, which starts an upgrade
- Concept `docs/concepts/lifecycle_install_update_upgrade.md`: the PFSM lifecycle in one place (install, update, patch system, version pins, Python requirements, SMOS post-update, checks after an installation), what is verified and what is missing, where documentation lives, and the guarded SMOS update from a Control Center button (software upgrade vs. delta update)

### Changed

- Control Center, Mount Bridge Settings: "show"/"hide" of the profile role and hardware mode sections is always at the right (it jumped to the left when expanded), and the opened area is one box with its header bar, without a divider line, so the cards sit higher. The double line above "Setup checklist & diagnostics" is a single line now.
- Control Center: the "Held target" group in the Mount Bridge Quick Actions has an (i) that opens a new help section "What is the held target?". The host name next to the Mount Bridge heading no longer sits directly against its (i).
- Control Center, Mount Bridge Quick Actions: two groups, **Sync positions (once)** (**Sync mount from PiFinder** and **Sync PiFinder from mount**, direction on each button) and **Held target**. "Re-seed from mount" is now called "Sync PiFinder from mount", "Set position" is "Set PiFinder position". The manual one-shot seed (Set PiFinder position, RA/Dec, and the former "Turn off", now "Stop injected solve") moved to *Simulation, Test and Power*, because an injected position pauses real camera solving and is a testing tool. README and help (EN/DE) updated; the screenshot `cc_mount_bridge_manual_seed.png` still shows the earlier layout.
- Documentation (README, Control Center and LX200 readmes, EN and DE): creating the PiFinder drivers' entry in the Web Manager profile is no longer described as a manual, mandatory step. The Control Center adds the drivers to the selected profile itself (Role cards, One-Click Setup); what stays manual is having a profile of your own (StellarMate App or Web Manager) and linking the mount

### Fixed

- Control Center, Sky tile: all text in the picture is bold, and N/E/S/W are as large as the status lines next to it (#615).
- Control Center, Sky tile: no "SKY" caption any more, and its (i) sits at the top right of the picture, the same way as at the PiFinder screen (#611).
- Mount Bridge driver, Sky Position Panel data: the Goto target is now the last target sent to the mount (KStars slews it directly) or to PiFinder, whichever is newer. It only looked at PiFinder's target before, so a Goto from KStars to the mount never showed (#603).
- Control Center, Mount Bridge: "Sync mount from PiFinder" no longer sends the sync when PiFinder's own position is below the horizon (the driver refuses it anyway) and no longer then claims the mount "may be parked or not responding". The feedback line says PiFinder is N° below the horizon, the mount was not changed, and points to "Sync PiFinder from mount" (#596).
- Control Center, Mount Bridge: **Sync PiFinder from mount** now injects the mount's position in Full Simulation (Synthetic Solve running) instead of calling PiFinder's Align. It picked the Align path because it only looked at the fake-PiFinder service mode, so PiFinder refused it (injected position active / mount far from PiFinder) and the simulated PiFinder kept its old position (#594).
- Control Center, Mount Bridge Quick Actions: the feedback line under the Sync buttons said "No sync since page load" while Synthetic Solve was running, which reads like a fault in Full Simulation. It now says "Synthetic Solve is feeding PiFinder · no manual sync needed" while Synthetic Solve runs and keeps "No sync since page load" otherwise. A Sync result already shown is never replaced.
- `bin/restore_after_smos_update.sh`: on an x86 virtual machine the restore now re-applies `bin/utm_fix_display_setup_drm_race.sh`, because a SMOS update replaces `/etc` and with it the drop-in that stops the black UTM window after boot. Non-fatal, does nothing on bare metal or without a virtio-gpu

## [2.1.1] - 2026-10-25

> Small follow-up to 2.1.0: a fix for the black UTM window after boot, two Control Center hardware-row tweaks and a
> corrected port in the overview deck. The Pi 4 camera has since been tested on real hardware and works. Still not
> verified: a real SMOS update with the pre-reboot hook (#561) on the Pi 4 and anything on the Pi 5.

### Added

- `bin/utm_fix_display_setup_drm_race.sh`: stops the black UTM window after boot on SMOS 2.4.0. `display-setup.service` ran before the VM's virtio-gpu appeared, found no display and wrote a Dummy-driver Xorg config. The script adds a drop-in that waits (max 40 s) for a DRM connector first; UTM guests only. Re-run it after a SMOS update

### Changed

- Control Center: the Camera/IMU/GPS hardware rows pulse (yellow) while their state is unknown or the remote PiFinder LX200 is not reachable, instead of a static white dot
- Control Center: removed the yellow "Test Hardware only checks this device's own hardware" hint on Control hosts

### Fixed

- Presentation `PFSM_overview.pptx` named the old Control Center port 8765 on two slides; now 8777 (matches `build.py` and the Beamer deck)

## [2.1.0] - 2026-10-25

> Port and update-safety release, built after the real SMOS 2.3.0 → 2.4.0 update (UTM and Pi 4): the Control Center
> moved from port 8765 to **8777** (Ekos's native MCP server / "Stella" uses 8765, #481); a SMOS update notice with a
> one-click post-update restore plus a guard for a wiped Control Center; the boot configuration of NVMe/USB-boot devices
> is fixed automatically before the reboot (#561); driver installs and restores no longer fail intermittently.
> Not verified on a Pi 5 (unreachable since the update) and camera hardware on the Pi 4 is still to be tested.
> Existing bookmarks to `:8765` need updating.

### Added

- Automatic fix before the reboot after a SMOS update (#561): `bin/smos-post-update.sh --pre-reboot`, run by `smos-pre-reboot-fix.service` when the system shuts down, corrects the boot configuration of the newly staged `@system-*` subvolume (LABEL -> UUID in `cmdline.txt`, `fstab` and the cmdline template) and restores the WireGuard unit offline - only on devices whose root disk carries the dual-boot labels, never fails the shutdown, mounts nothing permanently. The setup installs the hook there, and replaces `~/bin/smos-post-update.sh` (which had gone stale) by a symlink to the repo script
- `test_tools/test_smos_post_update.sh`: loop-device test of the pre-reboot hook and the SD-rescue run (29 checks: staged vs running system, idempotence, nothing staged, non-dual-boot label, never-fail, exact label match, no leftover mounts)
- Control Center warning on devices that boot from NVMe/USB (root label `SM_ROOT*` but not `SM_ROOT`): a SMOS update can rewrite `cmdline.txt`/`fstab` to `LABEL=SM_ROOT`, which such a disk does not carry, so the device never boots again unless `bin/smos-post-update.sh` ran before the reboot (seen on a Pi 4, SMOS 2.3.0 -> 2.4.0, #561). The card names the script and `--updatesd`, and the SD/USB rescue path
- SMOS update notice with a one-click post-update restore (yellow card "SMOS was updated (X -> Y)" + "Run post-update restore" button). The setup/restore records the SMOS version it completed against (`.smos_version_restored`, in the repo checkout under /home, which a SMOS root reset leaves alone); when `/etc/stellarmate/version` differs, the Control Center shows the card and the button runs `bin/restore_after_smos_update.sh` through the normal run/terminal machinery (`GET /api/smos_update_status`, `POST /api/smos_post_update_restore`). Because the update also removes the Control Center service itself, a small user-level guard unit (`pifinder-smos-update-guard.service`, `bin/smos_update_guard.py`, installed under `~/.config/systemd/user` by the setup) serves the same notice on the Control Center port when the version changed and the Control Center is gone, runs the restore on request (password-protected) and hands the port back

### Changed

- The Control Center now listens on port **8777** instead of 8765 (#481): KStars/Ekos's new native MCP server, and its AI assistant ("Stella"), default to 8765 too, so the two collided on any device running both. All references were migrated (server, launcher, setup script, PiFinder's PFSM page link, docs). Another Control Center that has not been updated yet is still reached on the legacy port as a fallback. Existing bookmarks to `:8765` need updating

### Fixed

- `_cc_proxy_get()` (Control host -> peer Control Center) re-validates the host (and that the path starts with `/`) itself instead of relying only on its caller, after CodeQL flagged the request line as full SSRF following the port change in #551
- `bin/restore_after_smos_update.sh` (Pi path) now finishes with the setup's non-interactive update, like the x86 path. It used to record the SMOS version after its own steps although the Control Center service and the INDI drivers - which only the setup installs - were still missing, so the post-update notice disappeared too early. The setup records the version itself, and only after a clean run
- `bin/smos-post-update.sh` on a Pi 4 with its system on a USB SSD/NVMe (`/dev/sda2`) was treated as an SD boot - it only recognised `/dev/nvme*` - so `--updatesd`, the extra packages and the live WireGuard restore never ran there. The running root is now compared with the detected external disk (#561)
- `smos-post-update.sh`'s UUID fixup used plain substring replacement, so `LABEL=SM_ROOT` also matched `LABEL=SM_ROOT_NVM` (it would have produced `UUID=<uuid>_NVM`); it now replaces exact tokens, also fixes SMOS's own template `etc/stellarmate/boot/cmdline.txt`, keeps a `*.bak-pu-<date>` copy of every file it changes, and runs automatically when the disk carries the dual-boot labels (`_NVM`/`_NVE`) instead of only with `--enable-dual-boot-sd-nvme` - the missing opt-in was the reason a normal post-update run would not have saved the Pi 4 on 2026-10-10
- `smos-post-update.sh` created its temporary mount points under `/mnt`, i.e. on the SD rescue card when booted from it; they are now under `/run` (tmpfs)
- The post-SMOS-update guard page: an empty password field now says to enter the stellarmate system password (it used to send the request and answer "Wrong password."), a hint names the password, and browser autofill is switched off so a saved password for another device is not filled in
- `bin/restore_after_smos_update.sh` (Pi path) now also installs the post-SMOS-update guard user unit; previously only the setup did, so a Pi that was only ever restored with this script had no guard for its next SMOS update
- Install/Update tile: the step list (the 10 phases with check marks) could stay hidden for a whole run when the page's one-time init fetch of `/state` happened while the Control Center was still restarting - the labels were never loaded again. `/log` now also carries `phases` and every poll refreshes the labels
- INDI driver install (`build_indi_driver.sh`, `build_indi_bridge.sh`, `build_indi_simulator.sh`, `build_indi_onstep_fix.sh`) failed intermittently with `cp: cannot create regular file ...: Text file busy` when something respawned the just-stopped driver before the copy (seen on the UTM during a post-update restore, a different driver each time, so the driver build reported CRITICAL WARNINGS and the SMOS version was rightly not recorded). The binary is now copied next to the target and renamed over it, which does not need the old file to be idle
- The SMOS post-update notice's "Run post-update restore" button stayed clickable while the restore (or any install/update run) was already running; it is now disabled and relabelled "Restore running…" for the duration
- The recorded SMOS version (post-update notice) is now also updated by the `--mode=indi_only` setup path - which exits before the final "Setup complete" block and therefore never recorded it, leaving a Control host on SMOS x86 with a notice that never went away - and only after a run without CRITICAL WARNINGS, so a failed driver build keeps the notice. The post-update guard unit is installed in `indi_only` mode too (it was only installed by the full path)
- `bin/restore_after_smos_update.sh` on x86 now also restores `rclone` (basic-memory/Nextcloud sync) next to `gh`; only the Pi path used to install it, so after a SMOS update on the UTM the sync silently stopped ("rclone not found")

## [2.0.1] - 2026-10-10

> Patch release on top of 2.0.0, found while recovering the UTM after the SMOS 2.4.0 update. Known issue unchanged: the Control Center's port 8765 collides with Ekos's native MCP server / AI assistant "Stella" - [#481](https://github.com/apos/PiFinder_Stellarmate/issues/481).

### Changed

- `bin/restore_after_smos_update.sh` now works on non-Pi (x86) SMOS machines (Control host, UTM dev VM) instead of hard-failing: the Pi-specific steps (ARM repos, config.txt overlays, swapfile, picamera2 patch) are skipped and it hands over to the setup's own non-interactive update path (`--action=update`, `--mode=full` or `indi_only` depending on whether a PiFinder venv exists), after best-effort restoring the GitHub CLI. A SMOS update wipes the Control Center service, INDI drivers, hardware groups and the GSC catalog there too

### Fixed

- Setup/Update now restores the GSC guide-star catalog (`/usr/local/bin/gsc` + `/usr/share/GSC`, copied from the KStars Flatpak) whenever it is missing. A SMOS update resets the root filesystem and wiped the earlier manual copy, which silently left Ekos guiding/plate-solve align/autofocus without a star field and made the Control Center's "runs entirely from System INDI drivers" card fire again
- Mount Bridge driver restart/stop helpers (`indi_client._mount_bridge_pids()`/`restart_mount_bridge_driver()`, `stop_indi_driver_and_wait`, the driver-build script's pre-kill) matched with a bare `pgrep/pkill -f <name>`, which also hits any process that merely contains the driver name in its command line - notably the C++ compiler building the driver itself (`.../indi_pifinder_mount_bridge.dir/...cpp.o`). A running Control Center "recovering" a missing Mount Bridge therefore SIGKILLed the build mid-compile (seen as `make: *** Killed`), so the driver could never be rebuilt while the Control Center was up. The match is now anchored to the process's argv[0]

### Documentation

- Reconstructed the three lost concept docs (#60, #61, #62) and expanded the Nix section of the upstream-packaging concept doc

## [2.0.0] - 2026-10-06

> Released deliberately early, before everything could be tested under a real sky: field-tested in PiFinder
> host mode; Control host mode is tested in basic form but not yet fully reliable; no HowTo/video guide yet.
> Known issue: the Control Center's port 8765 collides with Ekos's native MCP server (and thus Ekos's AI
> assistant "Stella") - [#481](https://github.com/apos/PiFinder_Stellarmate/issues/481).

### Added

- Mount Bridge: a mount's `TIME_UTC` is only snooped from KStars once, at connect time, so it silently drifts from the real (NTP-synced) clock in any long session. The Control Center's readiness watchdog now pulses KStars' own `clock_realtime` D-Bus action (off/on) once the property is more than 10 minutes stale, which forces a fresh push - no phone/EkosLive re-trigger needed (#483)
- Control Center: a per-CC "Profile health" self-check (new `/api/profile_health`, row in the Setup checklist) of the device's own active Web Manager profile - connected devices, unexpected foreign drivers; the colored "INDI WM"/"EKOS" icon badges on checklist steps 4/5 were replaced by plain "(INDI WM Profile)"/"(EKOS Profile)" label text (#478, #488)
- Control Center: surfaces System-vs-Flatpak driver-source gaps generically - a profile containing any PiFinder driver launches every driver from System sources regardless of the Driver Source dropdown, silently dropping Flatpak-only extras (e.g. the GSC star catalog); an extensible known-gaps registry shows a showstopper card only when something is actually missing (#536)
- "PiFinder Client" role: always uses a dedicated minimal Web Manager profile (instead of whatever profile was selected in step 1), and Host and Client now each remember and restore their own last-running profile across role switches and restarts (#449, #450, #451)
- Control Center: native Web Manager profile autostart after a reboot (#441, #444)
- Control host: a configured remote PiFinder that stays unreachable for 15s+ now shows a red dot with explicit "not reachable" text, plus an inline "Change address" button (#467, #468)
- Camera/IMU presence, system load and Mount Type/Screen Direction badges now reach a Control Host over the already network-transparent INDI layer instead of a password-assuming Control-Center-to-Control-Center HTTP proxy (#471)
- Control Center: the run status/"finished" banner now reflects the setup script's own "CRITICAL WARNINGS" block (e.g. a driver build killed by the OOM killer) instead of reporting plain green "Success" from a 0 exit code (#473)
- Mount Bridge: new `EXTERNAL_HOLD` driver switch (#372) - while Ekos reports guiding active, a Control Center watchdog engages it, suppressing every acting behavior (Auto-correct's Sync/Goto, Goto-Forward, Reposition-Detection's reaction, Sync-on-PiFinder-Align) regardless of the selected Coupling mode, while drift keeps being computed/logged; releases automatically once guiding has been idle 15s. Status page shows a neutral "⏸ Paused" indicator while held. Not persisted - a live-driven state, not a saved setting
- PiFinder `/api/nearby_bright_stars`: Multi-Point Alignment candidates are now selected by greedy max-min angular separation within a brightness-bounded pool instead of pure brightness ranking - avoids handing back a set of stars that all cluster in the same patch of sky, which fits OnStep's real multi-point alignment model poorly (#191 follow-up) (#531)
- Mount Bridge: Multi-Point Alignment's progress display now shows the star names being solved/synced, not just point counts - "1/2 points" -> "1/2 points (Vega)", "completed - 2/2 point(s) verified and synced." -> "completed - 2/2 point(s) verified and synced (Vega, Capella)" (new `ALIGN_PROGRESS_NAMES` INDI property) (#526)
- Ekos optical trains (Mount/Camera/Guider/Focuser/Filter Wheel/Rotator/Dust Cap/Light Box) now stay in sync with the active mount device instead of silently keeping stale references - a manual "Sync optical trains to this mount" action (new `/api/optical_train_sync` route + button, for a mount driver switched by hand) and an automatic one tied to the Full Simulation on/off toggle (snapshots and restores per-field, defensive against a manual change made while Full Simulation was active); every one of the 8 device-role fields is checked generically by its current value, not by assumed meaning, since e.g. "Guide via" can validly hold either a real guide camera or the mount's own name (pulse-guiding) (#519)
- Full Simulation: the PiFinder IMU Injector (prevents Mount Bridge's drift-plausibility check from flagging Full Simulation's own discrete fake-solve jumps as an implausible external reposition) now starts/stops automatically alongside the Truth Injector, instead of needing to be run manually as an undocumented second script
- Control Host: new warning card when the mirrored PiFinder's own device also has its own local Mount Bridge actively coupled (GoTo/Auto-correct) to its own mount - PiFinder isn't purely read-only (a confirmed external reposition gets written back into it), so two independently active Bridges can cross-talk through it, each mistaking the other's mount motion for a real external reposition of its own target
- Mount Bridge: Sync the mount on a confirmed PiFinder Align, any Coupling mode (#313)
- Mount Bridge: singleton guard (flock-based) against duplicate driver instances under the same indiserver (#303)
- Extending the singleton guard to `LX200_PIFINDER`/`PiFinderSimulator` tracked as a follow-up (#306)
- Mount Bridge GUI: "Quick Actions" split into its own group, gated on active Coupling mode (#305)
- Mount Bridge: default Coupling is now Verify/Alert only, not Off, on a fresh install, with a self-heal for a stale saved config with no switch active at all
- Mount Bridge GUI: self-heals a disconnected Ekos session automatically instead of just reporting it, reusing Autoconnect's own profile-start logic
- Mount Bridge: pushes confirmed external mount repositions (hand paddle, SkySafari, KStars) back to PiFinder's own push-to display (#300)
- Mount Bridge: new manual "Goto Held Target" button - re-sends the held `ORIGINAL_TARGET` independent of PiFinder's current (possibly disturbed) live position
- Mount Bridge: new manual "Align to Held Target" button - re-sends the held target to PiFinder itself so a later restart doesn't re-adopt a stale target
- Setup checklist: Profile and Mount steps visually emphasized with a box/border and star icon (#267)
- Sticky, hostname-aware page header showing the device's hostname and type; compacts on narrow widths (#268)
- PiFinder Simulator: mount-following via a new `FOLLOW_MOUNT_DEVICE` property, dead-reckoning along with a coupled mount's slews (#239)
- New always-visible "PiFinder" orientation status badge, fed directly from PiFinder's own `/api/orientation_status`
- Drift badge (Mount Bridge diagram) restyled to match every other ampel badge's height/padding/labeling
- OLED-mirror wait overlay now reflects `pifinder.service`'s actual systemd state instead of only inferring from `/image` probe failures (#192)
- Solve badge / Mount Bridge freshness: added tooltips clarifying the two badges can legitimately disagree (#193)
- Injected Solve (Dead Reckoning): a real, visible simulation mode, renamed and reworked from the earlier internal "Fake-Solve" (#106, #128)
- "Mount is source" coupling mode: reverses the usual direction, injecting the mount's own position into PiFinder as an Injected Solve (#130)
- Gate Auto-correct on a fresh, camera-sourced PiFinder solve instead of continuously-interpolated LX200 positions (#79)
- The three simulation/testing concepts (Fake Mode, Solve Simulation, Injected Solve) consolidated into one always-visible "Simulation and testing" section; every collapsible section now persists open/closed state
- Autoconnect's step 5 (start the Ekos profile) can now be triggered from the Control Center via KStars/Ekos's own D-Bus interface
- The Fake-Solve simulation feature and the #107 fix are now installed/updated via the patch script instead of existing only as unpatched live edits
- Control Center: automatic recovery from the "PiFinder LX200" stale-connection bug via a background reconnect watchdog (#118; in-driver alternative closed as wontfix, #139)
- Control Center: project logo added to the page footer alongside the existing HeyApos/AVVP logos
- Control Center GUI restructure: larger Install/Update hero photo, page-wide footer, Quick Links dissolved into a new "PiFinder" glance tile plus a "Links" section, tile reordering - pure layout, no behavior change
- Control Center: a system load indicator (Normal/High, percentage, CPU temperature) next to the PiFinder-reachability row
- `pifinder.service` now runs with `Nice=5`/`CPUWeight=50` as a coarse mitigation for CPU contention under load (precise fix tracked upstream in #148)
- `indi_pifinder`: LX200 driver now uses TCP keepalive and retries a slow (not dead) `:GR#`/`:GD#` read up to 3 times at a shorter timeout
- PiFinder now pinned to a fixed release tag for every install/update path instead of tracking upstream `release`'s moving HEAD; version check made purely informational
- PiFinder tile: a "Quick keys" compact keypad (D-pad/grid/per-device layouts) driving PiFinder's OLED menu without switching to the Remote page (follow-up reaction-time work tracked in #155)
- Mount Bridge, PiFinder Mode, and Install/Update tiles are now collapsible as a whole, state persisted in `localStorage`
- Quick Links gained INDI Web Manager, StellarMate Dashboard, and StellarMate Web VNC entries
- A Night mode toggle renders all page text/icons in glowing red for dark-adapted eyes, persisted in `localStorage`
- Install hero photo moved to the page bottom with HeyApos/AVVP logos; README footer gained the same two logos
- Every action button's accent color changed from blue to dark red for consistency (semantic status colors left alone)
- Threshold number input restyled to match the dark theme
- Mount Bridge tile renamed "INDI Mount Bridge"; a GUI consistency pass (status dots instead of emoji, role-card-styled Coupling presets, tightened checklist/status layout, corrected help.html sections)
- Mount Bridge's connection diagram and mode-caption/reject-warning rows moved into the "PiFinder" tile as fixed-height dot+label rows with an opt-in Details toggle
- Mount Bridge's drift readout now shows degrees+arcmin past 60' instead of raw arcminutes
- Quick Links: added an OnStep Web UI row (mount's own IP), converted every IP-list row to compact buttons, added an "Open all links" button and split GitHub/Discord links out
- Quick keys D-pad: a failed press now flashes red instead of the same look as a successful one; LONG button on layout A resized/repositioned per feedback

### Changed

- Mount Bridge tile: "One-Click Setup" restyled from a plain small button into an LED tile matching Real Hardware/Full Simulation/Fake Mode above it - status dot, title, short explanation (#529)
- Combined-role ("StellarMate + PiFinder") hardware warning text relativized, reflecting this session's CPU/memory root-cause fixes instead of the original, now-overstated "needs a powerful Pi... 8 GB RAM minimum" wording (#525)
- Mount Bridge tile: manual one-shot seed moved into Quick Actions, one row, no on/off toggle - `Re-seed from mount`/`Set position` each activate Injected Solve themselves (#319)
- Mode cards + readiness line moved from the "Simulation, Test and Power" tile into the Mount Bridge tile, between Role and Setup checklist (#267)
- Mount Bridge tile: Multi-Point Alignment moved below Setup checklist & diagnostics, pure reordering (#266)
- Timeout values for background INDI polls consolidated into named tiers instead of scattered bare literals
- README/README_de hero photo replaced with a new real-world photo (same file paths, no reference changes needed)

### Fixed

- Control Center: page-load crash on the Control host and PiFinder Client pages (`Cannot access 'wmSelectedProfile' before initialization`) - an early top-level `refreshMountBridgeStatus()` call read a `let` still in its temporal dead zone; now deferred (#477)
- Mount Bridge: the readiness self-heal's Check 3 treated "wrong device linked" and "right device linked but disconnected" alike and only re-linked - a no-op for the latter, leaving PiFinder LX200 disconnected forever behind an endless "re-linked" log. It now sends a real connect (#479)
- Control Center: "Re-seed from mount" switched Injected Solve off again ~2s after seeding it in Full Simulation (a deliberate real-hardware safety release that never accounted for Full Simulation having no real camera); now skipped there (#480)
- Mount Bridge: `PIFINDER_HORIZON_STATUS.ALTITUDE_DEG` froze (often at 0) and `DRIFT_STATUS` silently kept its last value whenever no fresh PiFinder solve was available, although the sky keeps moving. The altitude now falls back to the last known PiFinder position with `IPS_BUSY` marking it stale, and `DRIFT_STATUS` explicitly publishes `IPS_IDLE`; Sync/Goto/drift-correction and reposition detection deliberately still require a fresh solve (#482)
- "PiFinder Client": its role didn't survive a reboot/reinstall (Check 2.5 "re-added" the Bridge to a profile that is meant to have none), "+ Couple a mount" was offered although a Client has no local mount, and a stale "below the horizon"/"Re-seed from mount" showstopper lingered from earlier in the page load (#443, #444, #446, #448)
- Update/Reinstall/setup runs rebuild the INDI drivers, which left the Web Manager profile stopped, so the Coupling default never applied after an Update; the profile is now restored after driver rebuilds (#445)
- Control Center: a leftover `fake_solve_active` flag (and a stale truth-injector desire) survived a Control Center restart and kept feeding a wrong position with no "below horizon" warning; cleared on startup (#447)
- Control Center: a stale "Could not apply: Failed to fetch" error was kept although the change had actually been applied server-side; now reconciled against the real driver state (#469)
- `bin/self_update.sh` hard-aborted with a misleading "diverged from '@{u}'" error when the branch's upstream ref had been deleted (routine after a PR merge); now skips cleanly (#472)
- Mount Bridge: the issue #385 slow-query watchdog logged on every 5s tick for as long as indiserver stayed slow; now only on the state change (#474)
- Control host: the top Camera/IMU badges stayed grey because the passive hardware poll bypassed the shared dot helper (#476)
- Mount Bridge: `EXTERNAL_HOLD` (#372, same session regression) could get stuck permanently engaged - Ekos's Guide module reports GuideState 0 (idle, not guiding) whenever it's simply loaded, which wasn't in the live-confirmed safe-states list, so the watchdog's own fail-safe design correctly-but-wrongly held Mount Bridge's acting behavior the entire time it wasn't actively guiding. Live-caught on real hardware after several days stuck held; 0 added to the safe list (#537)
- Mount Bridge: a Control Center restart left a genuine `EXTERNAL_HOLD` stuck on forever - the CC and the driver are separate processes, so a fresh watchdog's own "not held" belief after restart never saw the transition needed to release a hold the driver was still actually holding from before. The watchdog now adopts the driver's actual live state on its first tick instead of assuming released (#539)
- Full Simulation: "Re-seed from mount"/"Set position" toggled the Truth Injector off, injected a one-shot fake solve (which itself sets `fake_solve_active`), then re-toggled it back on if still off - but that second, undirected toggle's own "OFF ist OFF" auto-detect read the just-injected `fake_solve_active=true` as "already on, this click means stop", turning it off again instead of restarting it. Full Simulation was left silently, permanently without its position feed after every single one-shot seed click. `/api/truth_injector_toggle` now accepts an explicit `direction=on|off` bypassing the ambiguous auto-detect (#523)
- Optical train device sync (#519, same session regression): the automatic Full-Simulation-entry snapshot swapped ANY field not already "Telescope Simulator", clobbering `camera`/`focuser`/`guider` fields legitimately pointing at their own unrelated simulator devices; now scoped to the real mount's exact device name (read from Mount Bridge's `ACTIVE_DEVICES.ACTIVE_MOUNT`) (#523)
- Control Center: the "Sync optical trains to this mount" result/error status line stayed visible indefinitely instead of auto-clearing like other transient status indicators (#520)
- Mount Bridge: Multi-Point Alignment's candidate stars (PiFinder's `/api/nearby_bright_stars`, J2000) were sent to the mount unprecessed - every other PiFinder-sourced coordinate in this driver already gets precessed to JNow at the source, this one call site was missed, producing a systematic (not random) pointing offset on every alignment point of tens of arcminutes at the current epoch (#521)
- Control Center: "Sync mount from PiFinder" silently did nothing whenever Mount Bridge had an open, unconfirmed `REPOSITION_CONFIRM` prompt - now auto-resolves it (Adopt) before syncing, since an explicit user-initiated Sync click already is the confirmation (#518)
- Mount Bridge: `handleRepositionDetection()`'s `weCommandedIt` check only looked at the forward/correct state machines' SLEWING flag, missing the case where its own Sync-then-Goto sequence (#227) or a same-tick-completing simulated Goto moved the mount before/without ever registering as SLEWING - misread as an external reposition, re-triggering `REPOSITION_CONFIRM` up to several times per second under real tracking load; now also exempts any mount move within a few seconds of Mount Bridge's own last-sent command (#517)
- Mount Bridge: `fetchFreshPiFinderPosition()`'s 5s failure cooldown (meant to protect against a genuinely unresponsive PiFinder HTTP server, issue #238) armed on ANY "not fresh" verdict, including a perfectly healthy response that simply wasn't a fresh CAM solve yet (an isolated `CAM_FAILED` frame, routine on real camera hardware) - blacking out `DRIFT_STATUS`/auto-correct for a full 5s after a completely ordinary moment; now only arms on a genuine HTTP-level failure of both the primary and fallback URL (#516)
- Control Center: the "No solve active" banner used a fixed `last_solve_attempt_age_sec > 5s` timeout, unreliable against real (as opposed to synthetic-image) solve timing variance; replaced with change detection (a fresh attempt makes the age drop, no timing assumption) and a self-calibrating stall threshold derived from the unit's own recently observed solve cadence instead of a hardcoded number (#515)
- `test_tools/pifinder_imu_injector.py`/`pifinder_truth_injector.py`: read INDI properties by spawning a fresh `indi_getprop` process (and TCP handshake) on every poll - the IMU injector had no interval cap at all, producing continuous, unbounded indiserver connection churn and measurable CPU load, a contributing factor in issue #385. Replaced with a persistent INDI connection reused across reads; the IMU injector's poll interval now defaults to 0.15s (~6.7 Hz) instead of running as fast as `indi_getprop`'s own round-trip happened to allow (#514)
- Pi camera: any live exposure/gain change while the camera was running (auto-exposure adjustments, "Align (Day)") could crash libcamera's IPA proxy outright (`FATAL ... A list of V4L2 controls requires a ControlInfoMap`), killing camera capture until the process was restarted - found on a Pi4 after a camera swap, reproducible independent of exposure/gain values or system state. `set_camera_config()`/`set_native_ae()` now stop the camera, apply controls, then restart instead of changing them on-the-fly, guarded by a lock against a related concurrency bug with in-flight captures (#512)
- `/api/mount_bridge_status` reported `running: false` (a confirmed fact, blanking the whole Mount Bridge diagram/badges) whenever the underlying INDI query merely failed (timeout/connection refused during issue #385's periodic stall) - the driver itself is typically still healthy the whole time. Now reports `running: None` on a query failure instead, reusing the frontend's existing "unconfirmed" pulse state instead of a false all-clear-to-red flip (#506)
- Mount Bridge GUI: the drift badge showed the frozen number plus the literal word "(stale)" during issue #385's stall, reading as an error with no sense that it resolves on its own; now shows a calm pulsing "Reconnecting…" state instead, last known value dimmed but still visible
- Mount Bridge GUI: switching the Web Manager profile to one that never had a mount driver left the "Mount" setup step/readiness-line entry showing green from a leftover mount name remembered from a PREVIOUS profile, directly contradicting the "No mount driver in this profile yet" text next to it; the underlying self-heal also retried connecting to that same nonexistent device forever, spamming the log. Both now check the mount name against the actually-running profile's real driver list
- Mount Bridge GUI: the Ekos auto-heal step's 3-attempt budget was only ever reset on success, never on a profile switch - a budget already exhausted against an old (e.g. mount-less) profile carried over to a freshly-selected, perfectly viable one, showing "start it yourself" with no real attempt ever made against the new profile, even after Mount Bridge's own unrelated self-heal had already reconnected every driver
- Control Center: the PiFinder Client readiness checklist ("Drivers"/"Mount") required a Mount Bridge and an active mount unconditionally, which a PiFinder Client structurally never has - a correctly-configured Client could never show fully ready. Also highlights the "Reset to minimal Client set" button when the profile actually carries a stray Mount Bridge or other unrelated driver, instead of looking the same whether or not there is anything to fix
- Mount Bridge: the PiFinder-solve freshness check (`ageSeconds`) compared a whole-seconds integer "now" against a sub-second-precision solve timestamp - a solve landing less than a second before the check could make the age spuriously negative and get rejected as "not fresh", intermittently ("mal geht's, mal nicht") blocking GoTo-Forward/reposition-detection even on a solve under a second old
- Mount Bridge: `syncOrientationStatus()` was missing the #238 cooldown guard already applied elsewhere, running an unconditional blocking HTTP round trip on every tick with no backoff
- Mount Bridge GUI: switching the role card to "Control host" never cleared a stale "PiFinder host"/"PiFinder Client" choice from before, so that role's card stayed stuck highlighted (alongside the now-correct "Control host" card), and its "profile carries more than it needs" showstopper/Reset button both wrongly reappeared, even though the profile's driver shape had already moved to the unambiguous Control-host form
- Mount Bridge readiness watchdog: "PiFinder Simulator"'s FOLLOW_MOUNT_DEVICE was only ever kept in sync with the linked mount while Full Simulation's truth-injector actively targeted the Simulator - a value set during an earlier Simulation session (e.g. "Telescope Simulator") survived unnoticed into later Real Hardware use with a real mount linked, showing a stale, misleading marker on the sky map. Nothing else in the system cross-checks this (the Setup checklist's Mount step only validates the Bridge's own `ACTIVE_MOUNT`). Now kept in sync in every mode, skipped only if Shadow Sync is enabled and targets the same device (avoids two independent mechanisms fighting over the same device's position)
- Mount Bridge GUI: a role switch needing two driver changes (e.g. add PiFinder LX200 + remove Mount Bridge) sent them as two separate requests, each restarting indiserver on its own - the second restart collaterally killed/relaunched drivers the request itself never touched, causing a visible Coupling-mode "Off" flash (TF-7) and a window where the role could be misdetected as "Control host, no PiFinder configured" (TF-8). Both changes now go in one batched request (`/api/webmanager/pifinder_drivers?changes=driver|action|remote,...`), one stop/restart cycle total
- Mount Bridge GUI (TF-8, continued): the "Control host: no PiFinder configured yet" prompt stayed force-shown forever once a role switch had triggered it, even after picking Host/Client instead - now cleared whenever a non-Control-host role is chosen
- Self-heal never flagged or repaired a missing Mount Bridge on a Host-role profile that genuinely needs one (a mount linked/desired but no Bridge driver in the profile at all) - both the readiness self-heal and the profile-health check now cover this case
- Full Simulation: "Re-seed from mount"/"Set position" left the Truth Injector permanently off after every use - the temporary toggle-off meant to avoid a race was never undone, silently killing Full Simulation's position feed on every one-shot seed action
- `/api/profile_health` never checked whether "PiFinder Simulator" was actually connected, only PiFinder LX200/Mount Bridge
- Maintenance Mode turned a profile's INDI/KStars processes off but left its Web Manager Auto Start/Auto Connect flags on, letting the Web Manager's own boot-time/post-launch logic silently re-arm the very profile Maintenance Mode had just stopped
- `indi_pifinder_simulator`: `CONNECTION_NONE` (no physical serial/TCP link - this is a pure in-memory value holder) was set from `initProperties()`, too late to prevent `INDI::Telescope`'s own base-class `initProperties()` from already registering a Serial/Network "Port Auswahl" UI for it; moved to the constructor
- Mount Bridge on a Control Host: every HTTP call to PiFinder's own REST API was hardcoded to `127.0.0.1`, so drift/orientation stayed permanently `Idle`/stale whenever PiFinder ran on a different device; the real remote host is now pushed to the driver on every readiness-watchdog tick (#453, PR #452)
- PiFinder `POST /api/fake_solve` returned an arbitrary RA near the celestial pole (JNow→J2000 `atan2` degeneracy); now keeps the caller's RA for `|dec| >= 89.9` (#343; upstream brickbots/PiFinder#645)
- Mount Bridge: Multi-Point Alignment's own GoTos misclassified as external repositions, triggering a spurious extra GoTo per alignment point (#309)
- Mount Bridge GUI: collapsed hardware-mode summary showed a white dot for active "Real Hardware" instead of green
- `bin/build_indi_bridge.sh` was never executable (mode 644 since its first commit)
- `build_indi_*.sh` scripts could fail with "Text file busy" if the Web Manager respawned a just-killed driver mid-build; each now stops and waits immediately before its own `cp`
- Mount Bridge GUI: "Link telescope mount" error text vanished after 1.5s regardless of whether the underlying problem was resolved
- Mount Bridge: `handleRepositionDetection()` could adopt a still-in-flight mount position as final; now requires 3 consecutive stationary ticks
- A PiFinder echo could slip past the reposition-notification guard and trigger a redundant Goto; widened the echo-match threshold to 1.0'
- `test_tools/pifinder_truth_injector.py`: fixed a hardcoded port-8080 default and an `::1`/nginx collision by auto-detecting PiFinder's actual port
- `pifinder_truth_injector.py`'s port auto-detect could still lock onto nginx's catch-all 200 response; now also requires `fake_solve_active` in the body
- Mount Bridge: Goto-Forward's drift readout silently froze on a stale solve instead of admitting it couldn't verify; now shows "Position unverified"
- Mount Bridge: `MaxSyncDriftN` sanity cap only checked mount-vs-PiFinder disagreement, never PiFinder-vs-held-target disagreement, letting a stale target slew the mount with no warning (#282, HIGH PRIORITY/SAFETY)
- Mount Bridge: "Goto Held Target" could crawl at an inherited, arbitrarily slow rate; now sets an appropriate slew rate first
- `pifinder_pre_start.sh`: `pifinder.service` crash-looped forever after reboot from the same `/etc/group`/`/etc/passwd` newline gap fixed elsewhere (#270, #276)
- `camera_pi.py`: "Align (Day)" rendered fully white/clipped from an unexpected 16-bit capture container; added a scale-mismatch guard
- Pi5: OLED went completely dark from an `RPi.GPIO`/`rpi-lgpio` pip-install ordering conflict; now explicitly uninstalls the real package first and detects `rpi-lgpio` via `hasattr`
- `restore_after_smos_update.sh`/`pifinder_stellarmate_setup.sh`: `pacman -S libcamera libcamera-ipa` always failed on SMOS (no such split package there); dropped `libcamera-ipa`
- `restore_after_smos_update.sh` had the same `/etc/group`/`/etc/passwd` newline gap fixed in PR #270; ported the same guard
- `restore_after_smos_update.sh`: `gh` found entirely missing after a SMOS update; added a best-effort, non-fatal reinstall
- `pos_server.py` served only one LX200 client at a time; fixed with one thread per connection, thread-local state, and a per-IP connection cap
- Status dots turned egg-shaped ("Ostereier") on window resize from a missing `flex-shrink: 0`
- `/etc/group`/`/etc/passwd` missing trailing newline silently broke `spi`/`gpio` group creation; now newline-terminated and hard-aborts if group setup still fails
- Stale version banners across README/Readme_*.md/_de fixed to reflect the actual 2.6.3/2.3.0 pin; removed an untracked, untagged "v2.0.0" label
- Setup never rebuilt the "PiFinder Simulator" INDI driver, letting it silently go stale relative to the other two; now built/installed together with a bounded self-heal retry
- PiFinder Simulator: unvalidated snooped mount coordinates could produce a NaN position at Dec 90; added an `isUsableCoordinate()` gate
- Mount Bridge: same unvalidated snooped-coordinate gap as the Simulator, but feeding real mount-commanding logic; added `isUsableCoordinateForWarn()`
- x86: `python-libcamera` pin silently failed and misreported success in the summary; now skipped on x86_64, exit code checked on aarch64
- Missing `nlohmann-json` package broke all three INDI driver builds on a fresh install; added to the package list
- Mount Bridge: PiFinder solve position wasn't precessed to JNow, so J2000→JNow precession read as permanent drift that never converged (#232)
- PiFinder Simulator now follows a forwarded GoTo instead of freezing during Goto-Forward, by also snooping the mount's `TARGET_EOD_COORD` (#177, #232 follow-up)
- Added a coordinate-pipeline reference doc mapping epoch/unit/frame at every hop between PiFinder (J2000) and the mount (JNow)
- `picamera2`/`drm_preview.py` patch drift against a newer 0.3.37 release broke the whole camera import; diff regenerated and `picamera2` pinned explicitly
- Goto-Forward silently ignored the first Goto after any BridgeMode switch or driver restart (#194)
- `DriftThresholdNP`/`MaxSyncDriftNP`/`SolveFreshnessMaxAgeNP` never called `saveConfig()`, so none survived a driver restart (#195)
- OLED-mirror tile looked dead for 3-60+s after a real reboot before PiFinder's web server was reachable; added an explicit waiting overlay (#187)
- Startup hardware test's Cam/GPS check could leave a stale "unreachable" result after a slow reboot; now retries indefinitely (#188, dup of #167)
- Static OLED-mirror placeholder showed the original blue splash instead of the documented red-converted version; now generated and cached from PiFinder's own venv
- `bin/functions.sh`: `kstarsrc` path pointed at a location that never exists on StellarMate OS (KStars ships as a Flatpak); fixed the path
- `diffs/state_py.diff` and `diffs/camera_interface_py.diff` had drifted out of sync with actual upstream v2.6.0 content; regenerated and verified
- venv-bootstrap re-exec's resume guard only armed on first-ever venv creation, not a pre-existing venv, causing a full duplicate re-run of the script
- Installation Summary's "PiFinder:" line showed the live upstream version instead of what was actually installed
- `_camera_hardware_present()`'s `rpicam-hello` probe timeout (10s) too short under load; raised to 25s
- Mount Bridge's "Mount is source" preset button was missing from the coupling-gate enable list, staying permanently disabled (#130/#131)
- `_imu_hardware_present()`'s I2C scan could race PiFinder's own IMU polling and misreport "not detected"; now retries up to 3 times
- x86: "Installing system packages" failed with `target not found` on a freshly provisioned device under StellarMate's Atomic Updates lock (#257)
- Control Center: Start Install/Reinstall/Update buttons vanished permanently after a rejected (409) start; now re-renders the choice screen

### Documentation

- New concept doc: one-click Debug Mode + Bug Report workflow - INDI DEBUG logging toggle for Mount Bridge + the active mount device, offset-based log slicing/verification against indiserver's own log, GitHub issue hand-off (#533)
- README, install guide, and screenshots rebuilt end-to-end (EN+DE): TOC, mandatory Web Manager step, version matrix/roadmap consolidated, basic-memory references dropped, stale status headers fixed (#336, #337, #338, #339, #349, #350, #351, #352, #353, #354, #355)
- New Control Center "Status Badges & Colours" reference, with per-badge headings and images (#341, #342)
- New PFSM overview presentation deck (LaTeX Beamer, EN+DE, light/dark builds): badge legend, hyperlinked links slide, Web Manager/role-card/control-host slides, wiring diagram (#356, #357, #358, #359, #360, #361, #362, #363, #364, #365, #366, #376, #377)
- New concept docs: Realmode Sky Simulation, guiding detection via Ekos Optical Train, a native Ekos module for PiFinder, Mount Bridge `EXTERNAL_HOLD` (#345, #369, #371, #373)
- LX200/Ekos/Web Manager walkthroughs (INDI Control Panel, KStars sky-map right-click ops) and an inventory of upstream `pos_server.py`'s multi-client rework (#346, #348, #367, #368)
- `Readme_UTM_dev_X86.md`/`_de.md`: new section on optional WireGuard access to the device fleet, for reaching a fleet device (e.g. a Pi5) when the bridged NIC isn't on the same network - anonymized, includes the "handshake succeeds but no traffic routes" AllowedIPs gotcha (2026-09-15)

### Control-host hardware badge mirroring

- Control host now mirrors the remote PiFinder's own OLED instead of the local host's (#417)
- Fixed the OLED discovery loop never picking up a later-known remote host (#418)
- Control host: fixed remote Quick keys, clarified role-pill wording (#419)
- Badge sizing/color matched across the page; added Ekos/INDI Web Manager badges; wrote the badges-mirroring concept doc (#420)
- Moved Ekos/INDI WM badges onto the Bridge node; added icons to profile tags (#421)
- Added icons to checklist group headings; Configured badge now green when true (#422)
- Solve and GPS badges made Control-host-aware (badges-mirroring, phase 2a) (#424)
- Fixed a misleading green orientation badge on Control host; added Pi5 diagnostics (#425)
- Built the Control-Center-to-Control-Center proxy for badge mirroring (badges-mirroring, phase 2b) (#426)
- Migrated Camera/IMU/System-Load/Mount-Type/Screen-Direction badge mirroring off that
  Control-Center-to-Control-Center proxy onto INDI: new `/api/hardware_status` on PiFinder's own
  REST API, four new INDI properties on "PiFinder LX200" (`HARDWARE_PRESENCE`,
  `PIFINDER_SYSTEM_LOAD`, `PIFINDER_ORIENTATION`, `PIFINDER_MODE`) - already network-transparent, no
  password/fleet-same-password assumption needed for these anymore (badges-mirroring, phase 2c,
  2026-09-15). `pifinder_mode`'s own control path stays on the proxy (it's Control Center
  orchestration state, not a device fact) but is now also mirrored read-only into `PIFINDER_MODE`
  for free visibility in EKOS/the StellarMate App.
- Control host: `_cc_proxy_get()` (now only used by `pifinder_mode`) retries with the well-known
  fleet default password before giving up, instead of silently reporting "unavailable" the moment
  two devices don't happen to share a password (2026-09-15)

### "PiFinder Client" role

- Concept: "PiFinder Client" role naming, reviewed alongside the INDI Setup section (#428)
- Concept: decided "PiFinder Client" as a manual third role card (#430)
- Implemented "PiFinder Client" as an explicit third role card, alongside PiFinder host and Control host (#434)
- Retired the self-contradicting PiFinder-Client mismatch warning per direct feedback; the stale choice is now auto-cleared server-side instead (#440)

### Mount Bridge self-heal & robustness

- Fixed `TimerHit()` blocking on a slow PiFinder; added a Control-Center single-host lock (#379)
- Exposed PiFinder's own horizon status; gated the Sync button on it (#381)
- "Re-seed from mount" now checks `mount_connected`, not just a configured mount name (#383)
- Mount Bridge now trusts the mount's own position across a Bridge-only restart (#384)
- Logged indiserver latency in the readiness watchdog (issue #385) (#394)
- Sim-mismatch warning now stays resolved across driver restarts (#399)
- Added a self-heal for Mount Bridge profile-bookkeeping desync (new check 2.5) (#415)
- Self-heal now confirms a device actually connected, not just that CONNECT was sent (#427)
- Logged when the stray-`pifinder.service` self-heal can't check right now (#433)
- Fixed `self_update.sh` re-exec failing on a bare relative invocation (#437)
- Persisted the last-known LX200 remote so the stray-service self-heal survives a reboot (#438)
- Coupling-mode-always-active self-heal now runs on every connect, not just the first (#439)
- Fixed the readiness watchdog skipping `pifinder.service` sync entirely when indiserver was down (#440)
- Added a self-heal that auto-starts a previously-running Web Manager profile after a reboot (#441)

### Control Center GUI polish

- Mount Bridge now verifies PiFinder LX200's connection mode before an Ekos connect; Control-host address box made mandatory (#378)
- Host-lock client id scoped per browser tab; `checkPageVersion` kept always on (#380)
- Solve status dot now checks staleness, not just last-known `solve_source` (#387)
- No-solve showstopper banner now also checks staleness (#388)
- No-solve banner no longer fires on a cloud with a healthy camera (#389)
- "Re-seed from mount" no longer permanently blocks real solving (#390)
- PiFinder-below-horizon warning no longer requires a sim mismatch (#391)
- Solve-freshness age now computed server-side instead of client `Date.now()` (#392)
- "Sync mount from PiFinder" now also moves the PiFinder Simulator (#393)
- Sim-mismatch card now checks live drift instead of a frozen startup snapshot (#395)
- Exposed a Reposition-Confirm revert; fixed stale Drift badge coloring (#396)
- Reboot/Shutdown buttons now show the actual hostname (#397)
- Added Maintenance mode, keeping Mount Bridge/PiFinder LX200 disconnected during driver work (#398)
- Redesigned the Install/Update section with a device-type choice; synced `pifinder.service` with the LX200 target (#402)
- Added a Control Center self-restart button (#403)
- Merged the PiFinder-host/All-in-one role cards; added tile location+role display (#404)
- Replaced native `confirm()`/`alert()` dialogs with the inline banner pattern (#405)
- Fixed Update/Reinstall/INDI-only card text so all three self-update this repo too (#406)
- Guaranteed a Control Center restart after any setup run; added click feedback for banners (#407)
- Made the Terminal panel collapsible, defaulting to 15 lines with a show-all toggle (#408)
- Moved Reset to the end of the Advanced/troubleshooting list (#409)
- Device-type selector now matches the established green selected-state color (#410)
- Removed the generic "Waiting for PiFinder..." message (#411)
- Bundled both welcome placeholder images instead of depending on the device (#413)
- Fixed the red welcome image being nearly invisible (#414)
- Fixed Full Simulation targeting the wrong device; grouped Local/Remote status (#429)
- Mount Bridge tile now shows its own hostname; fixed broken doc links (#432)
- Added a Real Hardware tile toggle; gave the Mount Bridge heading more visual weight (#435)
- Added header banners for "update running"/"update just finished", moved from the bottom of the Install/Update tile into the sticky header (#436)

### Misc fixes

- Fixed GUI-triggered updates racing their own end-of-script restart to death (#423)

## [1.4.0] - 2026-08-02

### Added

- Reset and Uninstall are now first-class actions (setup script menu options 4/5, plus Control Center buttons), streaming live into the shared Terminal
- Control Center's "Solve" status now reflects a genuine plate-solve success/failure signal, separate from Solve Simulation
- New "Decouple" button next to the Coupling status text
- Stale-page detection: `GET /page_version` content hash plus a "Reload now" banner for already-open tabs
- A one-time banner now shows the outcome of the last Install/Update/Reinstall run after the Control Center's own post-success restart
- New `GET /state` diagnostic fields exposing every mutex-guard flag
- New Test Case GitHub issue template

### Changed

- Reset/Uninstall regrouped to match actual scope (Reset under "PiFinder", Uninstall under "PiFinder Stellarmate")
- Uninstall confirmation dialog now explicitly names the repo path and warns it's permanent
- `uninstall_pifinder_stellarmate.sh`'s stop/disable/remove loops now emit progress per unit with a pause between them
- README/Readme_ControlCenter docs now document the Reset/Uninstall feature

### Fixed

- Adding/removing a Mount Bridge device silently wiped a remote PiFinder LX200 driver's config
- `--reset` was silently running the full uninstall block first
- venv two-pass re-exec used a bare `$0`, breaking a non-`./` invocation
- Missing `try`/`finally` around four background "is running" flags left them stuck on an uncaught exception
- Uninstall's live-output connection dropped before the first poll, or before enough log lines had landed
- Uninstall triggered from the Control Center could kill its own systemd unit before removing the repo (two bugs in the `--selfmove` handoff)
- Setup script could leave the Control Center "enabled but stopped"; the fix then over-corrected and could kill a Control-Center-driven run via SIGPIPE
- Solve badge fix initially read its fields from the wrong JSON path, so it never actually left "unknown"

## [1.3.1] - 2026-07-29

### Added

- Control Center now restarts itself automatically after a successful Install/Update run, with a lock overlay during the restart
- Mount Bridge/PiFinder Mode tile now distinguish "still starting" (45s grace, pulsing yellow) from a genuine "not detected"
- Static OLED-mirror placeholder is now a pre-converted red version of PiFinder's splash image

### Changed

- Consolidated every "still checking" indicator across the Control Center onto one forced-yellow pulsing-dot pattern
- Mount Bridge status polling now gated on the device's actual role; PiFinder-host devices show "not used in this role" instead of a misleading diagram

## [1.3.0] - 2026-07-29

### Added

- `--mode=indi_only` for the setup script and an "INDI-only" checkbox in the Control Center: installs just the INDI build deps and PiFinder's two INDI drivers
- `bin/os_detect.sh`: package-manager abstraction (pacman/apt/nix) with StellarMate Atomic Updates handling, used by INDI-only mode
- Mount Bridge: role cards (All-in-one / PiFinder host / Control host) as an explicit choice at the top of Setup checklist & diagnostics
- Remote PiFinder support via INDI remote drivers (`label@host:port`), enabling split-host coupling across two physical devices
- `bin/build_and_install_indi_drivers.sh`: INDI driver build/install sequence extracted and shared between full and INDI-only modes
- Mount Bridge: a compact, always-visible hardware status strip (Camera/Solve/IMU/GPS); detailed rows collapsed by default

### Changed

- Role model moved from device-level to profile-level, replacing two earlier rejected designs
- Phase checklist in the Install tile is now mode-aware (INDI-only shows only its own three phases)
- Mount Bridge status tile: a poll miss now keeps showing the last confirmed state marked "(unconfirmed)" instead of blanking to a synthetic "off"
- Mount Bridge's drift readout now updates via its own 2000ms poll instead of the slower, gated connection-status poll

### Fixed

- Changing the Threshold field while Verify/Alert or Auto-correct was active had no effect on the driver; now pushes live

## [1.2.0] - 2026-07-26

### Added

- Control Center: a branch picker ("Install from") for Reinstall/Update
- A "Run Again" button, replacing the earlier combined Cancel/Close-Setup flow
- Mount Bridge: a persistent, tile-wide status line for the duration of any in-flight action
- Mount Bridge: a "Manual: Sync mount from PiFinder" one-shot button, independent of the active Coupling preset
- Mount Bridge: a "Setup" button that runs the profile/drivers/connect sequence without applying a Coupling preset

### Changed

- Install/Update flow simplified: removed the confusing Cancel button, then Close Setup too
- Ekos wording matched to KStars' own two-step terminology, later simplified to name the active profile directly
- Coupling: split the combined Auto-correct dropdown into four explicit preset buttons grouped Visual vs GoTo
- Mount Bridge tile reorganized into priority tiers (always-visible essentials vs collapsed setup/diagnostics); layout-shift fixed for transient banners
- Setup checklist regrouped by where you'd actually go to do each step (INDI Web Manager vs Ekos/KStars)
- Goto-Forward's post-arrival check now iteratively refines (sync + re-goto, up to 3 times) instead of a single Sync

### Fixed

- Branch picker preferred a stale prior selection over what's actually checked out
- Auto-correct (Goto & Track) repeatedly aborted the mount mid-slew by re-issuing a fresh Goto every poll tick
- Control Center's "Install from: main" branch picker was silently ignored on an existing checkout on another branch
- Setup script's `git clone`/`reset --hard`+`pull` had no exit-code check, silently leaving a broken install on failure

## [1.1.0] - 2026-07-26

### Added

- Mount Bridge web integration: a guided Coupling Dial workflow in a new Mount Bridge tile (numbered checklist, Autoconnect, Ekos D-Bus gate, auto mount-driver detection, connection diagram, help.html), built on a new minimal INDI client module (see `docs/concepts/mount_bridge_web_integration.md`, #38)
- "Test Hardware" button: deep functional checks for Camera/IMU/GPS, classified as hardware/driver/Python failures; also runs automatically once on every Control Center start
- Full documentation for the Control Center and Keyboard Bridge (`Readme_ControlCenter.md`, `Readme_KeyboardBridge.md`, EN+DE)
- Setup Wizard control + auto idle-shutdown: start/stop the Setup GUI webserver from the browser; auto-shuts-down after 60s idle
- "First Steps" page (`/first-steps`): checklist of network addresses and StellarMate Web Manager setup links for right after a fresh install
- Automatic Mount Type sync: Mount Bridge pushes the connected mount's own `TELESCOPE_MOUNT_TYPE` to PiFinder's Mount Type setting
- Comprehensive IP address display: Web UI and OLED now show every non-loopback IPv4 address, not just one
- Setup GUI (`gui_installer/`): a stdlib-only local web page running the setup script with a live status view, 10-step progress bar, OLED mirror, and a Close Setup button
- Control Center: Fake/Real Mode switch tile with a hardware checklist (camera/IMU/GPS), a Test Mode toggle, and always-available Reboot/Shutdown buttons
- Hardware-free dev/test tooling (`test_tools/`): `fake_mode.sh`, `keypad_gpio_matrix_test.py`, `fb_screen_mirror.py`, `fb_keyboard_bridge.py` for SPI display + USB numpad testing
- Self-update: both entry points now `git pull` this repo before doing anything else, skipping safely on a dirty tree
- Waveshare LCD overlay made reboot-toggleable from the Control Center, with matching autostart/exclusion systemd units
- Numpad bridge made its own independent, permanently-on toggle backed by a new systemd service
- Numpad remapped to put navigation entirely off NumLock
- Camera process now falls back to the debug/synthetic camera instead of crashing when no hardware is detected

### Removed

- "Software Upd" removed from the OLED Tools menu (incompatible with a StellarMate-managed install)

### Fixed

- Control Center login could reject a correct password (`pam_acct_mgmt()` bug); also added per-IP rate limiting
- `pifinder.service` could crash right after cold boot on a PWM sysfs permission race; added a retry plus `Restart=on-failure`
- `launch_setup_gui.sh`'s self-update only fast-forwarded the git checkout, not the systemd units derived from it
- Installation Summary always reported "picamera2: unknown"; now reads the version via `importlib.metadata`
- Reinstall/update left stale state behind: a running Fake Mode instance survived `rm -rf`, and `pf_remote.py`'s own fixes weren't tracked through the diff system
- Setup script unconditionally told the user to reboot even when nothing required it; now tracks whether `config.txt` actually changed
- `keyboard_pi.py` crashed on every keypress once python-libinput 0.1.0 changed `get_key()` to return a plain `Enum`
- Solve Simulation status display drifted out of sync with the real internal toggle state in two layered ways
- Control Center's hardware-status tile always said "camera" in its degraded-mode label regardless of which part failed
- Setup GUI/Control Center's post-run success screen could show a stale Web Manager restart status
- `uninstall_pifinder_stellarmate.sh` had drifted badly out of date (missing units, INDI drivers, udev rules); rewritten to cover everything and print what's deliberately left in place

### Changed

- PiFinder's own `/smos` page nav entry renamed "PFSM", restructured to put Control Center status front and center
- Control Center now asks for confirmation before a destructive Reinstall/Update/Reboot/Shutdown action
- Setup script now builds and installs the PiFinder LX200 and Mount Bridge INDI drivers automatically
- Control Center status rows unified to a dot-then-label-then-status layout; Solve Simulation toggle moved into the hardware-status tile
- `smos.html`/README got an updated Control Center screenshot and previously-missing INDI Drivers screenshots
- README accuracy fixes: clarified the basic-memory/Nextcloud section as a personal maintainer workflow; noted the Pi 5 keyboard/UPS-shield GPIO conflict; updated the Uninstallation section
- `Readme_PiFinder_LX200.md`/`_de.md`: made the Web-Manager-only driver-catalog requirement much harder to miss

## [1.0.0] - 2026-07-16

**First tagged release.** Built and verified for **PiFinder 2.6.0** on **StellarMate OS 2.2.1**
(Arch Linux).

### Added

- PiFinder LX200 INDI driver (`indi_pifinder_lx200`): standalone driver reporting PiFinder's plate-solved position as push-to targets; works with KStars/Ekos and SkySafari
- PiFinder Mount Bridge (`indi_pifinder_mount_bridge`): optional auxiliary driver coupling PiFinder to any INDI mount via four coupling modes (Off/Verify-Alert/Auto-correct/Goto-Forward) plus a manual Sync/Goto Now trigger
- `Readme_PiFinder_LX200.md` (+ German): full setup/reference docs for the INDI/Mount-Bridge integration
- This changelog
- End-to-end verification against a real Skywatcher EQ5 + OnStepX controller

### Changed

- Ported the PiFinder LX200 driver from a fat-binary `LX200Generic` build to a standalone build against the system `LX200Telescope` base class
- Trimmed the driver's capabilities to GoTo + Abort only, matching what PiFinder actually has
- INDI driver build is a separate manual step, not part of the automated setup script

### Fixed

- Symlink name mismatch that prevented the old driver from loading under its expected name
- 6-10 second lag on every position update from `tty_read()` blocking for the full timeout; replaced with `tty_nread_section()`
- A property-name collision between a custom `TARGET_EOD_COORD` and `INDI::Telescope`'s own published property
- `ISGetProperties()` called `loadConfig()` on every client connection, silently reverting the user's chosen Coupling mode

---

## Pre-1.0.0 (condensed history)

The project didn't maintain a changelog before v1.0.0. This section summarizes the major
milestones from the git history for context; see `git log` for full detail.

### PiFinder 2.6.0 / StellarMate OS 2.2.1

- Upgraded target PiFinder version to 2.6.0 (web template extension change `.tpl` → `.html`,
  `numpy-quaternion` unpinned for numpy 2.0 compatibility, patch version-gate updates).
- SMOS version pinning and compatibility checks (`smos_version_stable`) added to the setup script.
- `smos-post-update.sh` / `restore_after_smos_update.sh`: restore pacman repos, system packages,
  hardware groups, udev rules, `/boot/config.txt` overlays, swapfile, and systemd services after a
  StellarMate OS BTRFS-snapshot update (which wipes the root partition).

### Raspberry Pi 4 stability

- Fixed WirePlumber blocking the IMX296 camera (masked PipeWire/WirePlumber for camera stability).
- Fixed a WDS catalog out-of-memory kill via `os.nice()`, batch size, and yield-time tuning.
- Smart power-management sleep state machine (WARMUP → SLEEP → RETRY → SOLVED).
- Fixed GPS time being off by the local UTC offset (`datetime.now()` → `datetime.now(timezone.utc)`).
- Fixed a `numpy` 2.0 incompatibility in the bundled Tetra3 solver (`np.math.factorial` →
  `math.factorial`).

### Raspberry Pi 5 (partial support)

- `rpi-lgpio` support and a `uart3`/SPI0 overlay conflict fix (GPIO9 conflict on RP1).
- GPS and Web UI confirmed working.
- OLED display: not yet working — under investigation (SPI driver difference between Pi 5's
  `spi_dw_mmio` and Pi 4's `spi_bcm2835`).
- Camera requires a 15-pin FFC CSI adapter cable (Pi 5 uses a different connector than Pi 4).

### StellarMate-specific integration

- PiFinder configured to use StellarMate/KStars as its GPS and time source instead of a dedicated
  GPS module.
- Network configuration UI (WiFi mode, AP/Client switching) removed from PiFinder's own OLED menu
  and web interface — StellarMate owns all network management.
- Web interface IP display and authentication patched for StellarMate's dynamic user setup.
