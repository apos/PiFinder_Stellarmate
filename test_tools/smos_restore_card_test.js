// The SMOS restore card of gui_installer/status_page.html (block "SMOS restore card (begin)"/"(end)") under node: two steps
// before a restore starts, no button while a restore or setup runs anywhere on the device (2026-12-06, Axel: it must not be
// started a second time by accident).
//   node test_tools/smos_restore_card_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- SMOS restore card (begin) ----');
const b = html.indexOf('// ---- SMOS restore card (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }
const start = html.indexOf('function smosRestoreCard', a);
const end = html.indexOf('\nfunction smosRestoreAsk', start);
const T = new Function('let smosRestoreError = "";\n' + html.slice(start, end) + '\nreturn { smosRestoreCard, setError: (e) => { smosRestoreError = e; } };')();
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }
const info = (o) => Object.assign({ pending: true, current: '2.5.0', recorded: '2.4.0', running: null }, o);

let c = T.smosRestoreCard(info({}), false, false);
ok(c.title === 'SMOS was updated (2.4.0 → 2.5.0)' && c.buttons.length === 1 && c.buttons[0].label === 'Start restore…'
   && c.buttons[0].onclick === 'smosRestoreAsk()', 'step 1: one button, it only asks');
ok(/restore_after_smos_update\.sh/.test(c.text) && /smos-post-update\.sh/.test(c.text) && /before the reboot/.test(c.text),
   'names both scripts: the restore, and smos-post-update.sh before the reboot on a Pi');
ok(!c.buttons.some((x) => x.onclick === 'startSmosPostUpdate()'), 'step 1 cannot start the restore');

c = T.smosRestoreCard(info({}), true, false);
ok(c.buttons.length === 2 && c.buttons[0].label === 'Yes, run restore' && c.buttons[0].onclick === 'startSmosPostUpdate()'
   && c.buttons[1].label === 'Cancel' && c.buttons[1].secondary, 'step 2: Yes, run restore and Cancel');
ok(/now\?/.test(c.text), 'step 2 asks');

const run = { pid: 4711, script: 'restore_after_smos_update.sh', log: '/home/x/restore2.log', managed: false,
              text: 'Restore is running (started 23:12, outside the Control Center)' };
for (const confirm of [false, true]) {
  c = T.smosRestoreCard(info({ running: run }), confirm, false);
  ok(c.buttons.length === 0 && c.tone === 'info' && c.title === run.text && /PID 4711/.test(c.text) && /restore2\.log/.test(c.text),
     `a run from outside (confirm ${confirm}): no button, says what runs, PID and log`);
}
c = T.smosRestoreCard(info({}), false, true);
ok(c.buttons.length === 0 && /from the Control Center/.test(c.title), "the Control Center's own run: no button");
c = T.smosRestoreCard(info({ running: Object.assign({}, run, { log: '<b>x' }) }), false, false);
ok(!/<b>x/.test(c.text), 'log path is escaped');
T.setError('Restore is running (started 23:12, outside the Control Center) - PID 4711. Wait until it has finished.');
c = T.smosRestoreCard(info({}), false, false);
ok(/PID 4711\. Wait until it has finished\./.test(c.text), 'a refused start shows the server\'s reason');

ok(/\.showstopper-card\.showstopper-info \{/.test(html) && /item\.tone === 'info' \? ' showstopper-info'/.test(html), 'blue info style for the running card');
ok(/smosUpdateInfo && \(smosUpdateInfo\.pending \|\| smosUpdateInfo\.staged\) \? 5000 : 30000/.test(html), 'status every 5 s while an update is pending or staged');

console.log(failed ? `\nFAILED: ${failed}` : '\nPASSED');
process.exit(failed ? 1 : 0);
