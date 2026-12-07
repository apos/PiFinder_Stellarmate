// The extra package list in gui_installer/status_page.html (block "Extra packages (begin)"/"(end)" and the line on the SMOS
// restore card) under node: what the row, the hint in Install or Update and the restore card show per state (2026-12-06).
//   node test_tools/extra_packages_view_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
function slice(from, to) {
  const a = html.indexOf(from);
  const b = html.indexOf(to, a);
  if (a < 0 || b < 0) { console.error('not found: ' + from); process.exit(2); }
  return html.slice(a, b);
}
const view = slice('function extraPackagesView', '\nfunction applyExtraPackages');
const line = slice('function extraPackagesRestoreLine', '\nfunction smosRestoreAsk');
const card = slice('function smosRestoreCard', '\n// One line about the extra package list');
const T = new Function('let smosRestoreError = ""; let extraPackagesLast = null;\n' + view + line + card +
  '\nreturn { extraPackagesView, extraPackagesRestoreLine, smosRestoreCard, set: (x) => { extraPackagesLast = x; } };')();
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }
const REQ = ['dosfstools', 'rclone', 'tree', 'github-cli'];
const st = (o) => Object.assign({ link: '/h/.config/pifinder_stellarmate/package.list.local', target: null, is_symlink: false,
  state: 'none', packages: [], invalid: [], unknown: [], nested_includes: false, required: REQ, old_list: null }, o);

let v = T.extraPackagesView(st({}));
ok(v.summary === 'none chosen' && v.dot === 'dot-white' && v.choose === 'Choose file…' && !v.remove, 'none: white, Choose file…, no Remove');
ok(v.hint && v.hint.tone === 'warn' && v.hint.title === 'No extra package list chosen', 'none: warning in Install or Update');
ok(v.old === '', 'none without old list: no take-over');
v = T.extraPackagesView(st({ old_list: { path: '/h/bin/package.list', packages: ['dosfstools', 'vim', 'wireguard-tools'] } }));
ok(/Take it over/.test(v.old) && /vim, wireguard-tools/.test(v.old) && /extraPackagesLink\(&quot;\/h\/bin\/package\.list&quot;\)/.test(v.old),
   'none with old ~/bin/package.list: offers to take it over');

v = T.extraPackagesView(st({ state: 'ok', is_symlink: true, target: '/h/bm/package.list.local', packages: ['vim', 'tmux', 'uv'], unknown: ['uv'] }));
ok(v.summary === '3 packages' && v.dot === 'dot-green' && v.hint === null && v.remove && v.choose === 'Choose another file…', 'ok: green, no hint, Remove link');
ok(v.chips.length === 3 && v.chips[2].unknown && !v.chips[0].unknown && /1 not found/.test(v.text), 'ok: unknown package marked');
ok(v.target === '/h/bm/package.list.local', 'ok: shows the target');

v = T.extraPackagesView(st({ state: 'empty', is_symlink: true, target: '/h/e.list' }));
ok(v.dot === 'dot-yellow' && v.hint && v.hint.title === 'Extra package list is empty', 'empty: yellow, warning');
v = T.extraPackagesView(st({ state: 'empty', is_symlink: true, target: '/h/my_packages.list', old_list: { path: '/h/bin/package.list', packages: ['vim'] } }));
ok(/Take it over/.test(v.old) && /my_packages\.list/.test(v.text), 'empty default list: names the file, offers the old list');
v = T.extraPackagesView(st({ state: 'missing', is_symlink: true, target: '/h/<gone>.list' }));
ok(v.hint && v.hint.title === 'Extra package list not found' && /missing/.test(v.text) && !/<gone>/.test(v.text), 'missing: warning, path escaped');

ok(T.extraPackagesRestoreLine(null) === '', 'restore line: nothing while the state is unknown');
ok(/come back too: vim, tmux/.test(T.extraPackagesRestoreLine(st({ state: 'ok', packages: ['vim', 'tmux'] }))), 'restore line ok: lists the packages');
ok(/do not come back/.test(T.extraPackagesRestoreLine(st({}))) && /Choose a list/.test(T.extraPackagesRestoreLine(st({}))), 'restore line none: warns, link to the row');
ok(/was not found/.test(T.extraPackagesRestoreLine(st({ state: 'missing', target: '/x' }))), 'restore line missing: warns');
T.set(st({ state: 'empty' }));
const c = T.smosRestoreCard({ pending: true, current: '2.5.0', recorded: '2.4.0', running: null }, false, false);
ok(/extra package list is empty/.test(c.text) && c.buttons.length === 1, 'restore card step 1 carries the line, still one button');

console.log(`\n${failed ? 'FAILED' : 'PASSED'}: ${failed} failure(s)`);
process.exit(failed ? 1 : 0);
