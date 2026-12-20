# Test suite for a stock PiFinder (without the PFSM patch)

Which tests cover a stock PiFinder as PiFinder Client, what each one proves, and how to repeat them for a new PiFinder version.
Background: [single_install_and_standard_pifinder_client](https://github.com/apos/PiFinder_Stellarmate/blob/dev/docs/concepts/single_install_and_standard_pifinder_client.md).

## The four automatic tests (part of `test_tools/run_regression.sh driver`)

| Test | What it proves |
|---|---|
| `stock_pos_server_test.py` | PiFinder's own unmodified `pos_server.py` (exported from a git tag) feeds the PFSM driver. No solve (`+00*00'01`) and no pointing (`00:00:00 / +00*00'00`) give Alert, a real position is passed on. |
| `stock_client_script_test.py` | `bin/install_stock_pifinder_client.sh` installs and removes the driver, its configuration and the service. |
| `stock_selection_test.py` | An object chosen on a stock PiFinder (login, `/api/current-selection`) arrives as the target; a lost session means a new login. Uses a stand-in for the web server. |
| `bridge_stock_client_test.py` | The Mount Bridge with a stock client: reads the position only from a fresh camera solve, ignores RA 0 / Dec 0, never moves the mount. Uses real captures of `/api/status`. |

## Two ways to run against a stock PiFinder

1. **Simulated (no SD card, any machine, automatic).** The four tests above. The stock code comes from the PiFinder checkout (default `~/PiFinder`, or `PFSM_STOCK_PIFINDER`) at the tag in `TAG` of `stock_pos_server_test.py` (now `v2.6.4`). Without the tag the test prints `skip`; it never passes silently.
2. **Real stock PiFinder (SD card with the PiFinder image, boot from it, manual).** Needed once per PiFinder version: connect it as Client to a Control Host, then check
   - the position reaches the mount side (the Bridge reads `/api/status`),
   - an object chosen on the PiFinder arrives as target at the mount (login with user `pifinder`, password `solveit`, or `PIFINDER_WEB_PASSWORD`),
   - without a solve no position is shown.
   This real run has NOT been done yet (no stock PiFinder available, 2026-12-20). The login against a real stock PiFinder is the only untested step.

## New PiFinder version: what to repeat

1. Set `TAG` in `stock_pos_server_test.py` to the new tag; run `run_regression.sh driver`.
2. Capture `/api/status` of the new stock version (solved and no solve) into `test_tools/fixtures/stock_pifinder_<version>_status_*.json` and point `bridge_stock_client_test.py` to them. A changed field is a finding.
3. Check in the new version's web server that `/login`, `/api/current-selection` (`ui_type`, `object.ra/dec/display_name`) and `/api/status` are unchanged; adjust the stand-in of `stock_selection_test.py` if not.
4. Do the real stock run (way 2).
