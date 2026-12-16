// The PiFinder version pill in the PiFinder tile's heading (the block between "pifinder version pill (begin)" and "(end)" in
// gui_installer/status_page.html), plus the places in the page that feed and style it.
//   node test_tools/pifinder_version_pill_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- pifinder version pill (begin) ----');
const b = html.indexOf('// ---- pifinder version pill (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }
const el = { style: { display: 'none' }, textContent: '', title: '' };
const apply = new Function('document', html.slice(a, b) + '\nreturn applyPiFinderVersion;')({ getElementById: (id) => (id === 'pifinder-tile-version' ? el : null) });
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }

apply('2.6.4', '192.168.0.105');
ok(el.style.display === '' && el.textContent === '2.6.4', 'a remote PiFinder: the pill shows its version');
ok(el.title === 'PiFinder software 2.6.4 on 192.168.0.105', 'the tooltip names the remote device');
apply('2.6.4\n', null);
ok(el.textContent === '2.6.4' && el.title === 'PiFinder software 2.6.4 on this device', 'a local PiFinder (no host, trailing newline): "this device"');
apply('2.6.4', '127.0.0.1');
ok(el.title === 'PiFinder software 2.6.4 on this device', 'loopback counts as this device');
for (const unknown of [null, undefined, '', '  ']) {
  apply('2.6.4', null);
  apply(unknown, null);
  ok(el.style.display === 'none' && el.textContent === '' && el.title === '', 'unknown version (' + JSON.stringify(unknown) + '): nothing is shown');
}

ok(/<span id="pifinder-tile-role-pill"[^>]*><\/span><span id="pifinder-tile-version" style="display:none;"><\/span><span id="pifinder-tile-loc"/.test(html),
   'the pill sits in the tile heading, between the role pill and the location');
ok(/#pifinder-tile-role-pill, #pifinder-tile-version \{/.test(html), 'it has the look of the role pill');
ok(/applyPiFinderVersion\(data\.pifinder_version, host\);/.test(html), 'the hardware poll feeds it from the PiFinder it mirrors');
ok((html.match(/applyPiFinderVersion\(null, null\);/g) || []).length === 2, 'PiFinder not reachable (both ways): the pill is cleared');

if (failed) { console.error(failed + ' failed'); process.exit(1); }
console.log('all pifinder version pill tests passed');
