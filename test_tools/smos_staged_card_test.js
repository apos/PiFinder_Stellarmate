// The SMOS card before the reboot (smosStagedCard in gui_installer/status_page.html) under node. Only the post-update
// runs before the reboot; the restore follows after it (2026-12-07, Pi 5: a restore before the reboot only reached the
// old system).
//   node test_tools/smos_staged_card_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('function smosRestoreCard');
const b = html.indexOf('\nfunction smosRestoreAsk', a);
if (a < 0 || b < 0) { console.error('card not found'); process.exit(2); }
const T = new Function('let smosRestoreError = ""; let extraPackagesLast = null;\n' + html.slice(a, b) +
  '\nreturn { smosRestoreCard, setXp: (x) => { extraPackagesLast = x; } };')();
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }
const staged = (o) => Object.assign({ next: '@system-2.5.0', running_subvol: '@system-2.4.0', next_version: '2.5.0', running_version: '2.4.0',
  root: 'UUID=3c37', boot_ok: true, boot_problem: '', steps: { post_update: null }, ready: false }, o);
const info = (s, o) => Object.assign({ pending: false, current: '2.4.0', recorded: '2.4.0', running: null, staged: s }, o);

let c = T.smosRestoreCard(info(staged({})), false, false);
ok(/SMOS 2\.5\.0 is installed, not booted yet \(running: 2\.4\.0\)/.test(c.title) && c.tone === undefined, 'staged: yellow, versions in the title');
ok(c.buttons.length === 1 && c.buttons[0].label === 'Run post-update…' && c.buttons[0].onclick === 'smosRestoreAsk()', 'staged: one button, it only asks');
ok(/1\. Post-update/.test(c.text) && /2\. Reboot through StellarMate Tools/.test(c.text) && /3\. After the reboot: restore/.test(c.text), 'staged: post-update, reboot, then restore');
ok(!/restore_after_smos_update\.sh<\/code>\): packages, services/.test(c.text) && /no PiFinder, Control Center or INDI drivers yet/.test(c.text), 'staged: says the restore comes after the reboot');
c = T.smosRestoreCard(info(staged({})), true, false);
ok(c.buttons.length === 2 && c.buttons[0].label === 'Yes, run post-update' && c.buttons[0].onclick === 'startSmosBeforeReboot()' && c.buttons[1].secondary, 'confirm: Yes, run post-update / Cancel');
ok(/Run <code>smos-post-update\.sh<\/code> now\?/.test(c.text) && !/then <code>restore/.test(c.text), 'confirm: only the post-update');

c = T.smosRestoreCard(info(staged({ boot_ok: false, boot_problem: 'root=LABEL=SM_ROOT, but no disk with LABEL SM_ROOT is attached' })), false, false);
ok(c.tone === 'bad' && /Don't reboot/.test(c.title) && /no disk with LABEL SM_ROOT/.test(c.text) && /smos-pre-reboot-fix/.test(c.text), 'boot would fail: red, says why, names the shutdown hook');

const run = { pid: 4711, script: 'smos_before_reboot.sh', scripts: ['smos-post-update.sh', 'smos_before_reboot.sh'], log: null,
              text: 'Post-update before the reboot is running (started 23:06, from the Control Center)' };
c = T.smosRestoreCard(info(staged({}), { running: run }), true, false);
ok(c.buttons.length === 0 && /PID 4711/.test(c.text) && /second run is refused/.test(c.text), 'running: no button even in confirm, PID');
ok(/dot-yellow"><\/span>1\. Post-update: running/.test(c.text) && !/Before you reboot, run/.test(c.text), 'running: step running, no "run it" sentence');
c = T.smosRestoreCard(info(staged({ steps: { post_update: { rc: 1, at: 1765000000 } } })), false, false);
ok(/dot-red"><\/span>1\. Post-update: failed/.test(c.text) && /code 1/.test(c.text) && c.buttons.length === 1, 'failed post-update: red step, button again');

c = T.smosRestoreCard(info(staged({ ready: true, steps: { post_update: { rc: 0, at: 1765000000 } } })), false, false);
ok(c.tone === 'info' && c.title === 'Ready to reboot into SMOS 2.5.0' && c.buttons.length === 0 && /StellarMate Tools/.test(c.text) && /offers the restore/.test(c.text),
   'post-update done: blue, Ready to reboot, restore after it');
ok(/dot-yellow"><\/span>2\. Reboot through StellarMate Tools: next/.test(c.text) && !/dot-green"><\/span>2\./.test(c.text),
   'post-update done: the reboot step is next (yellow), not done (green)');
c = T.smosRestoreCard(info(null, { pending: true, current: '2.5.0', recorded: '2.4.0' }), false, false);
ok(c.title === 'SMOS was updated (2.4.0 → 2.5.0)' && /restore_after_smos_update\.sh/.test(c.text), 'after the reboot: the restore card');
ok(!/run <code>smos-post-update\.sh<\/code> before the reboot first/.test(c.text) && /the restore is the step now/.test(c.text),
   'after the reboot: no "run the post-update first", the restore is the step');

console.log(`\n${failed ? 'FAILED' : 'PASSED'}: ${failed} failure(s)`);
process.exit(failed ? 1 : 0);
