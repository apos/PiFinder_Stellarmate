// The object images view model from gui_installer/status_page.html (the block between "PiFinder object images (begin)" and "(end)")
// under node: what the notice at the top and the row in Simulation, Test and Power show for each state; plus a structure check.
//   node test_tools/catalog_images_view_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- PiFinder object images (begin) ----');
const b = html.indexOf('// ---- PiFinder object images (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }
const start = html.indexOf('function catalogImagesView', a);
const end = html.indexOf('\nlet catalogImagesLast', start);
const T = new Function(html.slice(start, end) + '\nreturn { catalogImagesView };')();
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }
const GB = 1073741824;
const st = (o) => Object.assign({ available: true, total: 146602, present: 0, bytes: 0, free_bytes: 70 * GB, est_total_bytes: 31 * GB, needed_free_bytes: 33 * GB, running: false,
  phase: 'never', rc: null, eta_sec: null, dont_ask: false }, o);

let v = T.catalogImagesView(null, false);
ok(!v.bannerVisible && v.summary === 'unknown', 'no data: no notice');
v = T.catalogImagesView({ available: false }, false);
ok(!v.bannerVisible && !v.buttonEnabled && /not installed/.test(v.rowText), 'no PiFinder: no notice, button off, says why');

v = T.catalogImagesView(st({}), false);
ok(v.bannerVisible && v.title === 'PiFinder object images are missing', 'none on disk: notice at the top');
ok(v.button === 'Download' && v.buttonEnabled && v.summary === 'not downloaded' && !v.showBar, 'none on disk: Download, no bar yet');
ok(v.buttonKind === 'go' && !v.barRunning, 'Download: green start button');
ok(/0 of 146,602 images/.test(v.text) && /about 31 GB/.test(v.text) && /70\.0 GB\.$/.test(v.text), 'notice names the count, the size and the free space');
v = T.catalogImagesView(st({ free_bytes: 20 * GB }), false);
ok(/not enough, about 33 GB are needed/.test(v.text), 'too little space: the notice says so before the start');

v = T.catalogImagesView(st({}), true);
ok(!v.bannerVisible, 'Later: notice hidden for this page');
v = T.catalogImagesView(st({ dont_ask: true }), false);
ok(!v.bannerVisible && v.button === 'Download', "Don't ask again: notice hidden, row still offers the download");

v = T.catalogImagesView(st({ running: true, phase: 'running', present: 36651, bytes: 1.25 * GB, eta_sec: 5400 }), false);
ok(v.bannerVisible && v.button === 'Pause' && v.showBar && v.dot === 'dot-yellow', 'running: notice with bar, Pause');
ok(v.buttonKind === 'pause' && v.barRunning, 'running: amber Pause button, green bar');
ok(v.pct === 25 && v.barText === '36,651 of 146,602 images (25 %), 1.3 GB, about 1.5 h left', 'running: bar text with count, %, GB, time left');
v = T.catalogImagesView(st({ running: true, phase: 'running', present: 146000, eta_sec: 40 }), false);
ok(/about 1 min left/.test(v.barText), 'running: under an hour in minutes, at least 1');

v = T.catalogImagesView(st({ phase: 'paused', present: 50000 }), false);
ok(v.button === 'Resume' && v.summary === 'paused at 34.1 %' && v.title === 'PiFinder object images are incomplete', 'paused: Resume, % in the summary');
ok(!/left/.test(v.barText), 'paused: no time left shown');
ok(v.buttonKind === 'go' && !v.barRunning, 'paused: green Resume button, amber bar');

v = T.catalogImagesView(st({ phase: 'interrupted', present: 50000 }), false);
ok(v.bannerVisible && v.button === 'Resume' && v.summary === 'interrupted at 34.1 %' && /stopped unexpectedly/.test(v.rowText), 'interrupted: says so, Resume');
v = T.catalogImagesView(st({ phase: 'finished', rc: 1, present: 50000 }), false);
ok(v.bannerVisible && v.button === 'Resume' && /code 1/.test(v.rowText), 'failed run: still offered, error code named');

v = T.catalogImagesView(st({ phase: 'finished', rc: 0, present: 146500 }), false);
ok(!v.bannerVisible && v.dot === 'dot-green' && v.summary === 'complete' && /102 images are not offered/.test(v.rowText),
  'finished with a few the server does not have: complete, no notice, says how many are missing');
v = T.catalogImagesView(st({ present: 146602 }), false);
ok(!v.bannerVisible && v.rowText === 'All images are on this device.', 'all on disk: complete');
ok(v.buttonKind === 'plain', 'complete: Check again is a plain button');
ok(/\.ci-btn-go \{[^}]*#4caf50/.test(html) && /\.ci-btn-pause \{[^}]*transparent[^}]*#e0a030/.test(html), 'colours: go green filled, pause amber outline');

// structure: the notice sits at the top with the other notices, the row in Simulation, Test and Power
const banner = html.indexOf('id="cc-catalog-images-banner"');
ok(banner > 0 && banner < html.indexOf('id="cc-restart-confirm-banner"'), 'notice among the notices at the top');
const row = html.indexOf('id="ci-row"');
const tile = html.indexOf('id="mode-tile-body"');
ok(row > tile && row < html.indexOf('legacy-builtin-details', tile), 'row is the first section of Simulation, Test and Power');
for (const id of ['ci-banner-bar', 'ci-banner-go', 'ci-banner-later', 'ci-banner-never', 'ci-row-bar', 'ci-row-btn', 'ci-row-summary'])
  ok(html.includes('id="' + id + '"'), 'element #' + id + ' exists');

console.log(failed ? `\nFAILED: ${failed}` : '\nPASSED');
process.exit(failed ? 1 : 0);
