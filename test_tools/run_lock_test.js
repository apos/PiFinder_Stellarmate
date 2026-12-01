// While an install, update or reinstall runs, every control of the Control Center is locked; the header strip can unlock them
// for that run (2026-11-30, direct feedback: "Reconnect Mount Bridge" could be clicked while the update rebuilt the drivers).
// Runs the real "run lock" block of gui_installer/status_page.html under node against a small stand-in DOM.
//   node test_tools/run_lock_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- run lock (begin) ----');
const b = html.indexOf('// ---- run lock (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }

// A stand-in element: tag, id, classes, attributes, parent; closest()/matches() for the simple selectors the lock uses
// ("tag", "#id", "[attr]", '[attr^="x"]', "tag.class", ".class" and comma lists of them).
function el(tag, opts = {}, parent = null) {
  const e = { tag, id: opts.id || '', classes: opts.cls || [], attrs: opts.attrs || {}, parent };
  e.matches = (sel) => sel.split(',').map((x) => x.trim()).some((one) => matchOne(e, one));
  e.closest = (sel) => { for (let n = e; n; n = n.parent) if (n.matches(sel)) return n; return null; };
  return e;
}
function matchOne(e, s) {
  let m;
  if ((m = s.match(/^\[([a-z-]+)\^="([^"]*)"\]$/))) return (e.attrs[m[1]] || '').startsWith(m[2]);
  if ((m = s.match(/^\[([a-z-]+)\]$/))) return m[1] in e.attrs;
  if ((m = s.match(/^#([\w-]+)$/))) return e.id === m[1];
  if ((m = s.match(/^([a-z]+)?(?:\.([\w-]+))?$/))) return (!m[1] || e.tag === m[1]) && (!m[2] || e.classes.includes(m[2]));
  throw new Error('selector not supported by the stand-in: ' + s);
}

function cl() { const s = new Set(); return { toggle: (c, on) => (on ? s.add(c) : s.delete(c)), has: (c) => s.has(c) }; }
function load() {
  const els = { 'cc-update-running-banner': { classList: cl() }, 'cc-run-lock-note': { textContent: '' }, 'cc-run-lock-btn': { textContent: '' } };
  const body = { classList: cl() };
  const api = new Function('document', 'let polling = false;\n' + html.slice(a, b) +
    '\nreturn { blocks: ccRunLockBlocks, guard: ccRunLockGuard, apply: ccApplyRunLock, toggle: ccToggleRunLock, run: (v) => { polling = v; ccRunUnlocked = false; ccApplyRunLock(); } };')(
    { getElementById: (id) => els[id], body });
  return { api, els, body };
}

// the page, in small
const body = el('body');
const header = el('div', { id: 'cc-header-sticky' }, body);
const unlockBtn = el('button', { id: 'cc-run-lock-btn', attrs: { onclick: 'ccToggleRunLock()' } }, header);
const nightBtn = el('button', { id: 'night-mode-toggle', attrs: { onclick: 'toggleNightMode()' } }, header);
const bridgeTile = el('div', { id: 'mount-bridge-tile' }, body);
const reconnect = el('button', { attrs: { onclick: 'reconnectBridge()' } }, bridgeTile);
const tileHeading = el('div', { cls: ['tile-heading-row'], attrs: { onclick: "toggleTileBody('mount-bridge-body', 'c')" } }, bridgeTile);
const modeTile = el('div', { attrs: { onclick: 'toggleGscSim()' } }, body);
const modeTileText = el('span', {}, modeTile);
const numberField = el('input', { id: 'pf-number-a', attrs: { onkeydown: 'pfNumberKey(event)' } }, body);
const landing = el('select', { id: 'gsc-sim-landing' }, body);
const section = el('div', { cls: ['collapsible-toggle'], attrs: { onclick: "toggleCollapsibleSection('ql-links', 'c')" } }, body);
const sectionTitle = el('span', {}, section);
const openAll = el('button', { attrs: { onclick: 'event.stopPropagation(); openAllQuickLinks();' } }, section);
const help = el('a', { cls: ['help-link'], attrs: { onclick: 'event.stopPropagation()' } }, section);
const installTile = el('div', { id: 'install-tile' }, body);
const uninstall = el('button', { id: 'install-uninstall-btn', attrs: { onclick: "installAction('uninstall')" } }, installTile);
const terminal = el('div', { id: 'install-terminal' }, installTile);
const copyBtn = el('button', { cls: ['copy-log-btn'], attrs: { onclick: "copyTerminal('log', this)" } }, terminal);
const plainText = el('p', {}, bridgeTile);

const { api, els, body: bodyEl } = load();
ok(![reconnect, modeTile, numberField, uninstall].some(api.blocks), 'no run: nothing is locked');
ok(!bodyEl.classList.has('cc-run-locked'), 'no run: the page is not dimmed');

api.run(true);
for (const [e, what] of [[reconnect, '"Reconnect Mount Bridge"'], [modeTile, 'a mode tile (a div with onclick)'], [modeTileText, 'the text inside a mode tile'],
  [numberField, 'the number field'], [landing, 'a select (landing error)'], [openAll, 'a button inside a section heading ("Open all links")'],
  [uninstall, 'Uninstall / Reset inside Install or Update']]) {
  ok(api.blocks(e), 'run: locked - ' + what);
}
for (const [e, what] of [[unlockBtn, '"Unlock controls"'], [nightBtn, 'Night mode'], [copyBtn, 'the terminal\'s copy button'],
  [section, 'folding a section'], [sectionTitle, 'the title of a section heading'], [tileHeading, 'folding a tile'], [help, 'a help link'], [plainText, 'plain text']]) {
  ok(!api.blocks(e), 'run: free - ' + what);
}
ok(bodyEl.classList.has('cc-run-locked'), 'run: the page is dimmed (body.cc-run-locked)');
ok(els['cc-run-lock-note'].textContent === 'Controls are locked until it has finished.' && els['cc-run-lock-btn'].textContent === 'Unlock controls',
   'the strip says the controls are locked and offers "Unlock controls"');

// the click and keyboard guard
function ev(type, target, key) {
  const e = { type, target, key, prevented: false, stopped: false };
  e.preventDefault = () => { e.prevented = true; };
  e.stopPropagation = () => { e.stopped = true; };
  return e;
}
let e = ev('click', reconnect); api.guard(e);
ok(e.prevented && e.stopped, 'a click on a locked control is stopped before its own handler');
e = ev('keydown', numberField, '3'); api.guard(e);
ok(e.prevented && e.stopped, 'typing into a locked field is stopped');
e = ev('keydown', reconnect, 'Tab'); api.guard(e);
ok(!e.prevented, 'Tab still moves through the page');
e = ev('click', unlockBtn); api.guard(e);
ok(!e.prevented, 'the unlock button itself is not stopped');

api.toggle();
ok(!api.blocks(reconnect) && !api.blocks(numberField) && !bodyEl.classList.has('cc-run-locked'), 'after "Unlock controls": everything works');
ok(els['cc-update-running-banner'].classList.has('cc-run-unlocked') && /unlocked - a click can disturb the run/.test(els['cc-run-lock-note'].textContent)
   && els['cc-run-lock-btn'].textContent === 'Lock again', 'unlocked: the strip turns amber, warns and offers "Lock again"');
api.toggle();
ok(api.blocks(reconnect) && els['cc-run-lock-btn'].textContent === 'Unlock controls', '"Lock again" locks again');
api.toggle();
api.run(false);
ok(!api.blocks(reconnect) && !bodyEl.classList.has('cc-run-locked') && els['cc-run-lock-note'].textContent === '', 'the run ends: nothing locked, no note');
api.run(true);
ok(api.blocks(reconnect), 'the next run is locked again, even after an unlock in the run before');

// the page itself
const sp = html.slice(html.indexOf('function setPolling(running, action) {'));
const spBody = sp.slice(0, sp.indexOf('\n}\n'));
ok(/if \(wasRunning !== running\) ccRunUnlocked = false;/.test(spBody) && /ccApplyRunLock\(\);/.test(spBody), 'setPolling() locks again on every start and end of a run');
ok(/document\.addEventListener\('click', ccRunLockGuard, true\)/.test(html) && /document\.addEventListener\('keydown', ccRunLockGuard, true\)/.test(html),
   'the guard listens in the capture phase for clicks and keys');
const bannerAt = html.indexOf('<div id="cc-update-running-banner"');
const banner = html.slice(bannerAt, html.indexOf('</div>', bannerAt));
ok(/id="cc-run-lock-note"/.test(banner) && /<button type="button" id="cc-run-lock-btn" onclick="ccToggleRunLock\(\)"/.test(banner), 'the running strip has the note and the unlock button');
const css = html.match(/body\.cc-run-locked :is\(([^)]*)\):not\(:is\(([^)]*)\) \*\):not\(([^{]*)\) \{/);
ok(css && css[1] === 'button, input, select, [onclick]' && css[2] === '#cc-header-sticky, #install-terminal'
   && css[3] === '[onclick^="toggleCollapsibleSection"], [onclick^="toggleTileBody"], a.help-link', 'the CSS dims exactly what the guard locks');

if (failed) { console.error(failed + ' failed'); process.exit(1); }
console.log('all ok');
