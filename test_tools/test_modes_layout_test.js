// Where the simulation controls sit in gui_installer/status_page.html (2026-12-01, mockup approved by Axel):
// the manual one-shot seed is a row under "Other test modes" in the INDI Mount Bridge tile, and "Simulation, Test and Power"
// no longer has its own Synthetic Solve toggle (it only repeated the Full Simulation tile).
//   node test_tools/test_modes_layout_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }
const at = (needle) => html.indexOf(needle);

const otherModes = at('<div class="mode-tiles-minor-label">Other test modes</div>');
const fakeTile = at('id="mode-tile-fake"');
const seedHead = at('id="fake-solve-head"');
const seedRow = at('<div id="fake-solve-row"');
const readiness = at('<div id="sim-readiness-line">');
const powerTile = at('<div id="mode-tile">');
ok(otherModes > 0 && fakeTile > otherModes, 'the test mode tiles are under "Other test modes"');
ok(seedHead > fakeTile && seedRow > seedHead && readiness > seedRow, 'the seed row follows the test mode tiles, before the setup readiness line');
ok(seedRow < powerTile, 'the seed is no longer in "Simulation, Test and Power"');
ok(!html.includes('mb-seed-advanced'), 'the old seed sub-section of "Simulation, Test and Power" is gone');
ok(/<div id="fake-solve-details" style="display:none;">\s*<div id="fake-solve-row"/.test(html), 'the seed controls are folded by default');
ok(/id="fake-solve-head"[^>]*onclick="toggleCollapsibleSection\('fake-solve-details', 'fake-solve-chevron'\)"/.test(html) && html.includes('id="fake-solve-chevron" class="mb-mpa-chevron">&#9660; show'), 'the head line folds them, chevron on the right as at Multi-Point Alignment');
ok(/id="fake-solve-head".*id="fake-solve-advanced-status"/.test(html), 'the status stays visible in the folded head');
ok(html.includes("['fake-solve-details', 'fake-solve-chevron', 'block']"), 'an opened seed stays open after a reload');
ok(/id="fake-solve-reseed-btn"[^>]*>Inject mount position<\/button>/.test(html), 'the seed\'s mount button is "Inject mount position"');
ok(/id="mb-sync-pifinder-btn"[^>]*>.*Sync PiFinder from mount<\/button>/.test(html), 'the Quick Action keeps "Sync PiFinder from mount"');
for (const id of ['synth-solve-status-row', 'truth-injector-btn', 'truth-injector-text']) {
  ok(!html.includes(id + '"') && !html.includes("'" + id + "'"), 'no element or lookup for #' + id);
}
ok(!html.includes("getElementById('truth-injector-dot')"), 'nothing looks up the removed row dot');
ok(!/its Toggle button/.test(html), 'no tooltip points at the removed Toggle button');
ok(/async function toggleTruthInjector\(\) \{\n  if \(truthInjectorToggleInFlight\) return;/.test(html), 'a second click on the tile during a toggle is ignored');
ok(html.includes("getElementById('gsc-sim-landing-row').style.display = !m.locked && (m.on || m.pending) && s && s.landings ? '' : 'none';"), 'the landing error of a GoTo is shown only while the GSC simulation runs or starts');
ok(html.includes("select.value = s.last_landing || 'typical';"), 'a new start takes the landing error chosen last');
ok(/#mb-diagram \{ flex: 1 1 330px; min-width: 0; align-self: center;/.test(html) && !/#mb-diagram \{[^}]*max-width/.test(html), 'the Mount Bridge diagram fills the room left of the sky and sits in its middle, both ways');
// Control Host: the Fake/Real Mode switch is the PiFinder Client's, not this computer's (which has no PiFinder, and on x86 no star detector).
ok(/function controlHostSwitchesClient\(\) \{ return isControlHostRole\(\)/.test(html), 'the mode switch acts on the PiFinder Client only on a Control Host');
ok(/\/api\/client_mode\?action=/.test(html) && /controlHostSwitchesClient\(\)\) \{ renderClientMode\(remoteClientStatus\); return; \}/.test(html), 'a Control Host shows and switches the mode of its client');
ok(/data\.fake_mode_unavailable && data\.mode !== 'fake' && !controlHostSwitchesClient\(\)/.test(html), 'Fake Mode "not available" (x86) is said only where the local Fake Mode is the one meant');

if (failed) { console.error(failed + ' failed'); process.exit(1); }
console.log('all ok');
