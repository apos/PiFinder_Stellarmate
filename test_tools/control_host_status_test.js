// #834 step 7, page side: where the page looks for the PiFinder and what mode it shows, from the client's one status answer.
//   node test_tools/control_host_status_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
function fn(name) {
  const a = html.indexOf('function ' + name + '(');
  if (a < 0) { console.error('function not found: ' + name); process.exit(2); }
  let depth = 0, i = html.indexOf('{', a);
  const start = i;
  for (; i < html.length; i++) { if (html[i] === '{') depth++; else if (html[i] === '}') { depth--; if (depth === 0) break; } }
  return html.slice(a, i + 1);
}
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }

function probeUrls(controlHost, status) {
  const src = fn('piFinderProbeUrls') + '\nreturn piFinderProbeUrls();';
  return new Function('wmLx200Remote', 'location', 'isControlHostRole', 'remoteClientStatus', src)('192.168.0.105:7624', { hostname: 'lk' }, () => controlHost, status);
}
const all = ['http://192.168.0.105:8080/image', 'http://192.168.0.105/image', 'http://192.168.0.105:8081/image'];
ok(JSON.stringify(probeUrls(true, null)) === JSON.stringify(all), 'Control Host without an answer: the three ports as before');
ok(JSON.stringify(probeUrls(false, { reachable: true, port: '8081' })) === JSON.stringify(all), 'no Control Host: an answer is ignored, probing as before');
ok(JSON.stringify(probeUrls(true, { reachable: true, port: '8081' })) === '["http://192.168.0.105:8081/image"]', 'Control Host: Fake Mode port from the client');
ok(JSON.stringify(probeUrls(true, { reachable: true, port: '80' })) === '["http://192.168.0.105/image"]', 'Control Host: port 80 from the client');
ok(JSON.stringify(probeUrls(true, { reachable: false, port: null })) === JSON.stringify(all), 'client says nothing answers: probing as before');

ok(/remoteClientMode\(\) === 'fake'/.test(fn('updateModeSummaryLine')) && /PiFinder Client in Fake Mode/.test(fn('updateModeSummaryLine')),
   'the mode summary names the client\'s Fake Mode');
ok(/isControlHostRole\(\) && remoteClientMode\(\) === 'fake'/.test(fn('updateRealHardwareTile')), 'the Real Hardware tile is not "current mode" then');
ok(/if \(!isControlHostRole\(\) \|\| !pifinderHost\(\)\) \{ remoteClientStatus = null/.test(fn('refreshRemoteClientStatus')), 'no Control Host: no request, nothing changes');

if (failed) { console.error(failed + ' failed'); process.exit(1); }
console.log('all control host status page tests passed');
