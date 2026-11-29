// The Control Center names the device by its hostname when it asks about or reports on the whole machine (reboot, shutdown,
// lost connection) - it is not always a Pi (2026-11-30: the UTM asked "Reboot this Pi").
//   node test_tools/power_device_name_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- device name (begin) ----');
const b = html.indexOf('// ---- device name (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }
function page(hostname) {
  const els = { 'power-reboot-btn': { textContent: 'Reboot Pi' }, 'power-poweroff-btn': { textContent: 'Shutdown Pi' },
                'power-group-label': { textContent: 'This Pi' } };
  const name = new Function('document', 'h', html.slice(a, b) + '\ncachedHostname = h; updatePowerButtonLabels(); return deviceName();')(
    { getElementById: (id) => els[id] }, hostname);
  return { name, els };
}
const utm = page('stellarmate-utm');
ok(utm.name === 'stellarmate-utm', 'the device is named by its hostname');
ok(utm.els['power-reboot-btn'].textContent === 'Reboot stellarmate-utm' && utm.els['power-poweroff-btn'].textContent === 'Shutdown stellarmate-utm',
   'the buttons carry the hostname');
ok(utm.els['power-group-label'].textContent === 'stellarmate-utm', 'the group label carries the hostname');
const unknown = page(null);
ok(unknown.name === 'this device' && unknown.els['power-group-label'].textContent === 'This Pi', 'before the hostname is known: "this device"');
ok(!/this Pi now|the Pi now\?|the Pi is rebooting|once the Pi is back/.test(html), 'no question or report about the whole machine says "Pi"');
ok(/\$\{verb\} \$\{deviceName\(\)\} now\?/.test(html) && /`Reboot \$\{deviceName\(\)\} now\?`/.test(html), 'reboot and shutdown ask with the device name');
if (failed) { console.error(failed + ' failed'); process.exit(1); }
console.log('all ok');
