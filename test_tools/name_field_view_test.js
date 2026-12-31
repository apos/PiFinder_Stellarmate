// The name field for PiFinder's Name Search (gui_installer/status_page.html, #883) under node.
//   node test_tools/name_field_view_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('function pfTarget');
const b = html.indexOf('ccRegisterPoll(pfRefreshNameSearch', a);
if (a < 0 || b < 0) { console.error('name field code not found'); process.exit(2); }
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }

const classes = new Set();
const status = { textContent: '' };
const input = { value: '  Ring Nebula ', classList: { contains: (c) => c === 'pf-name' }, parentNode: { querySelector: () => status }, focus() {} };
const screen = { src: '' };
let calls = [], answer = { active: true }, busy = false, flashed = 0;
const doc = {
  hidden: false, activeElement: null,
  getElementById: (id) => id === 'pifinder-glance-tile' ? { classList: { toggle: (c, on) => on ? classes.add(c) : classes.delete(c) } } : screen,
  querySelectorAll: () => [status],
};
const env = new Function('document', 'fetch', 'pfSetKeypadBusy', 'pfFlashKey', 'state',
  'let pifinderScreenUrl = state.url; Object.defineProperty(globalThis, "pfKeyBusy", { get: () => state.busy(), configurable: true });\n' +
  html.slice(a, b) + '\nreturn { pfRefreshNameSearch, pfNameKey, pfShowNameRow };')(
  doc,
  async (url, opt) => { calls.push([url, opt && opt.method]); if (answer instanceof Error) throw answer; return { json: async () => answer }; },
  (v) => { busy = v; }, () => { flashed++; },
  { url: 'http://192.168.0.105:8080/screen', busy: () => busy });

(async () => {
  await env.pfRefreshNameSearch();
  ok(classes.has('pf-name-open'), 'field appears while PiFinder shows Name Search');
  ok(calls[0][0] === '/api/pifinder_name_search?port=8080&host=192.168.0.105', 'asks the PiFinder the screen comes from');
  answer = { active: false };
  await env.pfRefreshNameSearch();
  ok(!classes.has('pf-name-open'), 'field goes when Name Search is closed');
  answer = { active: true }; await env.pfRefreshNameSearch();
  doc.activeElement = input; answer = { active: false }; await env.pfRefreshNameSearch();
  ok(classes.has('pf-name-open'), 'a field the user is typing in stays');
  doc.activeElement = null;

  calls = []; answer = { success: true };
  await env.pfNameKey({ key: 'Enter', preventDefault() {}, target: input });
  ok(calls[0][0] === '/api/pifinder_name?port=8080&host=192.168.0.105&text=Ring%20Nebula' && calls[0][1] === 'POST', 'Enter posts the trimmed name');
  ok(input.value === '' && /Typed\./.test(status.textContent) && !busy, 'success: field emptied, message, keys free again');

  input.value = 'vega'; answer = { success: false, error: 'PiFinder no longer shows Name Search.' };
  await env.pfNameKey({ key: 'Enter', preventDefault() {}, target: input });
  ok(input.value === 'vega' && status.textContent === 'PiFinder no longer shows Name Search.' && flashed === 1, 'failure: name kept, reason shown, field flashes');

  calls = []; await env.pfNameKey({ key: 'a', target: input });
  ok(calls.length === 0, 'other keys send nothing');
  answer = new Error('down'); await env.pfNameKey({ key: 'Enter', preventDefault() {}, target: input });
  ok(/did not answer/.test(status.textContent) && !busy, 'no answer: said, keys free again');
  console.log(failed ? `FAILED: ${failed}` : 'PASSED: 0 failure(s)');
  process.exit(failed ? 1 : 0);
})();
