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
ok(!html.includes('mb-seed-advanced'), 'the seed has no collapsed sub-section any more');
ok(/id="fake-solve-reseed-btn"[^>]*>Inject mount position<\/button>/.test(html), 'the seed\'s mount button is "Inject mount position"');
ok(/id="mb-sync-pifinder-btn"[^>]*>.*Sync PiFinder from mount<\/button>/.test(html), 'the Quick Action keeps "Sync PiFinder from mount"');
for (const id of ['synth-solve-status-row', 'truth-injector-btn', 'truth-injector-text']) {
  ok(!html.includes(id + '"') && !html.includes("'" + id + "'"), 'no element or lookup for #' + id);
}
ok(!html.includes("getElementById('truth-injector-dot')"), 'nothing looks up the removed row dot');
ok(!/its Toggle button/.test(html), 'no tooltip points at the removed Toggle button');
ok(/async function toggleTruthInjector\(\) \{\n  if \(truthInjectorToggleInFlight\) return;/.test(html), 'a second click on the tile during a toggle is ignored');
if (failed) { console.error(failed + ' failed'); process.exit(1); }
console.log('all ok');
