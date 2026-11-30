// "Turn off" in Service and power actions > Control Center (2026-11-30): asks first in the top banner (what happens, how to turn
// it on again, a link to the Readme section), then POST /shutdown; refused while an install or update runs; afterwards the page
// says the Control Center is off. Runs the real block of gui_installer/status_page.html under node with stand-ins.
//   node test_tools/cc_turn_off_test.js
const fs = require('fs');
const path = require('path');
const root = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- turn off control center (begin) ----');
const b = html.indexOf('// ---- turn off control center (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }

// answer: what the user clicks in the banner; reply: what /shutdown does ({status, body} or 'throw')
function page(answer, reply) {
  const els = { 'cc-off-banner': { style: { display: 'none' } } };
  const asked = [];
  const notices = [];
  const posts = [];
  const state = { lost: false };
  const api = new Function('document', 'fetch', 'ccConfirmBanner', 'ccNoticeBanner', 'state',
    'let serverConnectionLost = false;\n' + html.slice(a, b) +
    '\nreturn { turnOffControlCenter, lost: () => serverConnectionLost, CC_OFF_README };')(
    { getElementById: (id) => els[id] },
    async (url, opts) => {
      posts.push(url + ' ' + (opts && opts.method));
      if (reply === 'throw') throw new Error('down');
      return { status: reply.status, json: async () => reply.body };
    },
    async (msg, label, btn, link) => { asked.push({ msg, label, btn, link }); return answer; },
    async (msg) => { notices.push(msg); },
    state);
  return { api, els, asked, notices, posts };
}

(async () => {
  let p = page(false, { status: 200, body: { shutting_down: true } });
  let r = await p.api.turnOffControlCenter('BTN');
  ok(r === false && p.posts.length === 0, 'Cancel: nothing is sent');
  const q = p.asked[0];
  ok(q && q.label === 'Turn off' && q.btn === 'BTN', 'the question is asked in the top banner, button "Turn off", the clicked button pulses');
  ok(/goes offline/.test(q.msg) && /stays off after a reboot/.test(q.msg) && /PiFinder, INDI and the mount keep running/.test(q.msg),
     'the question says what happens: offline, off after a reboot, the rest keeps running');
  ok(/Tools > Control Center > On/.test(q.msg) && /launch_setup_gui\.sh/.test(q.msg), 'the question says how to turn it on again (PiFinder menu, script)');
  ok(q.link && q.link.href === p.api.CC_OFF_README && /turn it on again/.test(q.link.text), 'the question links the Readme section');

  p = page(true, { status: 200, body: { shutting_down: true } });
  r = await p.api.turnOffControlCenter('BTN');
  ok(r === true && p.posts.join() === '/shutdown POST', 'Turn off: POST /shutdown');
  ok(p.els['cc-off-banner'].style.display === 'flex', 'afterwards the page says the Control Center is off');
  ok(p.api.lost(), 'no "connection lost" banner on top of it (the server goes away on purpose)');

  p = page(true, { status: 409, body: { shutting_down: false, error: 'A run is still in progress.' } });
  r = await p.api.turnOffControlCenter('BTN');
  ok(r === false && /while an install or update is running/.test(p.notices[0]) && p.els['cc-off-banner'].style.display === 'none' && !p.api.lost(),
     'during an install or update: refused, says why, the page stays as it is');

  p = page(true, 'throw');
  r = await p.api.turnOffControlCenter('BTN');
  ok(r === false && /Couldn't turn off/.test(p.notices[0]) && !p.api.lost(), 'no answer: says so, the page stays as it is');

  // page structure
  const group = html.slice(html.indexOf('<div class="group-label">Control Center</div>'), html.indexOf('id="power-group-label"'));
  ok(/<button id="cc-off-btn" class="ql-small-btn" onclick="turnOffControlCenter\(this\)"[^>]*>Turn off<\/button>/.test(group), 'the Control Center group has "Turn off" next to Restart');
  const banner = html.slice(html.indexOf('<div id="cc-off-banner"'), html.indexOf('<div id="stale-page-banner"'));
  ok(/Tools &rsaquo; Control Center &rsaquo; On/.test(banner) && /launch_setup_gui\.sh/.test(banner) && /location\.reload\(\)/.test(banner),
     'the "is off" banner says how to turn it on again and offers a reload');
  ok(/function ccConfirmBanner\(message, confirmLabel, triggerEl, link\)/.test(html), 'the confirm banner can carry a link');
  // the link target exists
  const readme = fs.readFileSync(path.join(root, 'Readme_ControlCenter.md'), 'utf8');
  const anchor = p.api.CC_OFF_README.split('#')[1];
  ok(readme.split('\n').some((l) => /^#+ /.test(l) && l.replace(/^#+ /, '').toLowerCase().replace(/[^a-z0-9 -]/g, '').replace(/ /g, '-') === anchor),
     'Readme_ControlCenter.md has the section the link points to (#' + anchor + ')');

  if (failed) { console.error(failed + ' failed'); process.exit(1); }
  console.log('all ok');
})();
