// The one criterion for "this is the Control host" (#834), page side: isControlHostRole() from the running profile. Offline.
//     node test_tools/control_host_role_test.js
const assert = require('assert');
const fs = require('fs');
const path = require('path');

const page = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const source = (name) => {
  const start = page.indexOf(`function ${name}(`);
  assert(start >= 0, `${name}() not found`);
  return page.slice(start, page.indexOf('\n}\n', start) + 3);
};
const code = `${source('deriveProfileRole')}\n${source('isControlHostRole')}\nreturn isControlHostRole();`;
const isControlHost = new Function('wmSelectedProfile', 'wmHasLx200', 'wmHasBridge', 'wmLx200Remote', code);

// Control host: PiFinder LX200 from another computer, with or without the Mount Bridge yet.
assert.strictEqual(isControlHost('P', true, true, '192.0.2.5:7624'), true);
assert.strictEqual(isControlHost('P', true, false, '192.0.2.5:7624'), true);
// PiFinder host, PiFinder Client, all in one, bridge only, nothing, or nothing known yet: never.
assert.strictEqual(isControlHost('P', true, true, null), false);
assert.strictEqual(isControlHost('P', true, false, null), false);
assert.strictEqual(isControlHost('P', false, true, null), false);
assert.strictEqual(isControlHost('P', false, false, null), false);
assert.strictEqual(isControlHost(null, null, null, null), false);
console.log('OK control_host_role_test');
