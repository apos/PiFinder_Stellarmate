// Header versions (gui_installer/status_page.html) and the centred Mount Bridge area.
//   node test_tools/version_labels_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- version labels (begin) ----');
const b = html.indexOf('// ---- version labels (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }
function header(version, unreleased, smos) {
  const els = { 'cc-version': { style: {}, textContent: '', title: '' }, 'cc-smos-version': { textContent: '' } };
  new Function('document', 'v', 'u', 's', html.slice(a, b) + '\napplyVersionLabels(v, u, s);')({ getElementById: (id) => els[id] }, version, unreleased, smos);
  return els;
}
const r = header('3.2.0', false, '2.4.0');
ok(r['cc-version'].textContent === 'v3.2.0' && r['cc-version'].style.display === '', 'the release is on the title');
ok(r['cc-smos-version'].textContent === ' · SMOS 2.4.0', 'the operating system follows the hostname');
ok(!/not released/.test(r['cc-version'].title), 'a release: nothing more in the tooltip');
ok(/not released yet/.test(header('3.2.0', true, '2.4.0')['cc-version'].title), 'between releases the tooltip says so');
const none = header(null, false, null);
ok(none['cc-version'].style.display === 'none' && none['cc-smos-version'].textContent === '', 'unknown versions are not shown');
const h1 = html.slice(html.indexOf('<h1>'), html.indexOf('</h1>'));
ok(h1.includes('id="cc-version"') && html.includes('id="cc-hostname-text"></span><span id="cc-smos-version"'), 'chip in the title, system version beside the hostname');
ok(/#mb-sky-layout \{[^}]*justify-content: center;/.test(html), 'the Mount Bridge columns are centred');
ok(/#mb-groups \{ flex-direction: column;[^}]*margin-inline: auto;/.test(html), 'the stacked badges are centred');
if (failed) { console.error(failed + ' failed'); process.exit(1); }
console.log('all ok');
