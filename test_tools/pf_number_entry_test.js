// The number field next to the Quick keys (2026-11-30): Enter sends the typed digits to PiFinder one by one, the same codes as
// PiFinder's own number keys, and never a SQUARE afterwards (the user confirms on the OLED mirror). Runs the real "Quick keys"
// block of gui_installer/status_page.html under node with a stand-in for the page and for /api/pifinder_key.
//   node test_tools/pf_number_entry_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- Quick keys (begin) ----');
const b = html.indexOf('// ---- Quick keys (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }

function element() {
  const classes = new Set();
  return { value: '', src: '', focused: 0, focus() { this.focused++; },
           classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), has: (c) => classes.has(c),
                        toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) } };
}

// answer(code) -> what the server says for that key: true, false, or 'throw'
function page(screenUrl, answer) {
  const els = {};
  const document = { getElementById: (id) => (els[id] = els[id] || element()) };
  const sent = [];
  const fetch = async (url, opts) => {
    const q = new URL(url, 'http://cc').searchParams;
    sent.push({ key: q.get('key'), port: q.get('port'), host: q.get('host'), method: opts && opts.method });
    const r = answer ? answer(q.get('key')) : true;
    if (r === 'throw') throw new Error('network down');
    return { json: async () => ({ success: r }) };
  };
  const api = new Function('document', 'fetch', 'pifinderScreenUrl', 'setTimeout',
    html.slice(a, b) + '\nreturn { pfNumberDigits, pfNumberClean, pfNumberKey, pfSendKey, pfToggleLong, busy: () => pfKeyBusy };')(
    document, fetch, screenUrl, () => 0);
  return { api, els, sent };
}

function enter(target) {
  let prevented = false;
  return { key: 'Enter', target, preventDefault: () => { prevented = true; }, get prevented() { return prevented; } };
}

(async () => {
  // what the field keeps
  const { api } = page('http://127.0.0.1:80/image');
  ok(api.pfNumberDigits('31') === '31', 'digits stay');
  ok(api.pfNumberDigits(' M 31a ') === '31', 'everything but digits is dropped (M31 typed as "M31" still gives 31)');
  ok(api.pfNumberDigits('1234567') === '123456', 'at most six digits (a HIP number has six)');
  ok(api.pfNumberDigits(null) === '' && api.pfNumberDigits('') === '', 'nothing typed: empty');
  const field = element(); field.value = 'm31';
  api.pfNumberClean(field);
  ok(field.value === '31', 'typing a letter does not stay in the field');

  // 31 + Enter: two keys, in order, no SQUARE, field emptied
  let p = page('http://192.168.64.10:8080/image');
  let input = p.els['pf-number-a'] = element(); input.value = '31';
  let ev = enter(input);
  await p.api.pfNumberKey(ev);
  ok(ev.prevented, 'Enter is taken by the field (no form submit)');
  ok(p.sent.map((s) => s.key).join(',') === '3,1', '31 sends "3" then "1"');
  ok(!p.sent.some((s) => s.key === 'SQUARE' || /^LNG_/.test(s.key)), 'no SQUARE and no Long combo after the digits');
  ok(p.sent.every((s) => s.port === '8080' && s.host === '192.168.64.10' && s.method === 'POST'), 'sent to the PiFinder the mirror shows (host and port)');
  ok(input.value === '' && input.focused === 1, 'after sending the field is empty and keeps the focus for the next number');
  ok(!p.api.busy() && !p.els['pf-keypad-a'].classList.has('pf-keypad-busy'), 'the keypad is free again');
  ok(/^http:\/\/192\.168\.64\.10:8080\/image\?t=\d+$/.test(p.els['pifinder-screen'].src), 'the OLED mirror is refreshed once afterwards');

  // other keys than Enter do nothing
  p = page('http://127.0.0.1:80/image');
  input = element(); input.value = '31';
  await p.api.pfNumberKey({ key: '3', target: input, preventDefault() {} });
  ok(p.sent.length === 0, 'typing a digit sends nothing yet');

  // empty field + Enter: red flash, nothing sent
  p = page('http://127.0.0.1:80/image');
  input = element(); input.value = '';
  await p.api.pfNumberKey(enter(input));
  ok(p.sent.length === 0 && input.classList.has('pf-key-error'), 'empty field: nothing sent, the field flashes red');

  // PiFinder refuses the second digit: stop, red, keep the number
  p = page('http://127.0.0.1:80/image', (k) => k !== '2');
  input = element(); input.value = '123';
  await p.api.pfNumberKey(enter(input));
  ok(p.sent.map((s) => s.key).join(',') === '1,2', 'a refused digit stops the row (3 is not sent)');
  ok(input.classList.has('pf-key-error') && input.value === '123', 'a failure flashes red and keeps the number for another try');
  ok(!p.api.busy(), 'the keypad is free again after a failure');

  // network error
  p = page('http://127.0.0.1:80/image', () => 'throw');
  input = element(); input.value = '7';
  await p.api.pfNumberKey(enter(input));
  ok(input.classList.has('pf-key-error') && input.value === '7' && !p.api.busy(), 'a network error: red, number kept, keypad free');

  // no PiFinder found yet
  p = page(null);
  input = element(); input.value = '31';
  await p.api.pfNumberKey(enter(input));
  ok(p.sent.length === 0 && input.classList.has('pf-key-error') && !p.api.busy(), 'no PiFinder found yet: nothing sent, red');

  // the single keys still work as before, Long combo included
  p = page('http://127.0.0.1:80/image');
  await p.api.pfSendKey('UP', element());
  p.api.pfToggleLong(element());
  await p.api.pfSendKey('SQUARE', element());
  await p.api.pfSendKey('DOWN', element());
  ok(p.sent.map((s) => s.key).join(',') === 'UP,LNG_SQUARE,DOWN', 'single keys unchanged: UP, then LONG + SQUARE as LNG_SQUARE, then DOWN');

  // page structure
  const gridA = html.slice(html.indexOf('<div class="pf-keypad-a-grid">'), html.indexOf('<div id="pf-keypad-b"'));
  ok(/<input id="pf-number-a" class="pf-number" style="grid-column:1; grid-row:3;"/.test(gridA), 'layout A: the field sits in the free cell bottom left');
  const gridB = html.slice(html.indexOf('<div class="pf-keypad-b-grid">'), html.indexOf('<div id="pf-keypad-c"'));
  ok(gridB.indexOf('id="pf-number-b"') > 0 && gridB.indexOf('id="pf-number-b"') < gridB.indexOf('>&#9632; ENTER</button>'), 'layout B: the field is a row of its own above ENTER');
  for (const id of ['pf-number-a', 'pf-number-b']) {
    const tag = html.match(new RegExp('<input id="' + id + '"[^>]*>'))[0];
    ok(/inputmode="numeric"/.test(tag) && /maxlength="6"/.test(tag) && /onkeydown="pfNumberKey\(event\)"/.test(tag) && /aria-label=/.test(tag),
       id + ': number keyboard on phones, six digits, Enter sends, labelled');
  }

  if (failed) { console.error(failed + ' failed'); process.exit(1); }
  console.log('all ok');
})();
