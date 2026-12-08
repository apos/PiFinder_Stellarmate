// The branch picker of the Install tile preselects the branch of the checkout, also on a device without ~/PiFinder.
// 2026-12-08, stellarmate-lk (a Control host has no ~/PiFinder): after an update to "dev" the tile jumped back to "main".
// Runs applyBranchInfo() of gui_installer/status_page.html under node:
//   node test_tools/branch_preselect_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('function applyBranchInfo(data) {');
const b = html.indexOf('\n}\n', a);
if (a < 0 || b < 0) { console.error('applyBranchInfo() not found'); process.exit(2); }

function run(data, { touched = false, picked = 'main' } = {}) {
  const els = {
    'branch-select': { value: picked, options: [{ value: 'main' }, { value: 'dev' }, { value: '__other__' }] },
    'branch-other-input': { value: '' },
    'branch-current-hint': { textContent: '', style: {} },
  };
  const document = { getElementById: (id) => els[id] };
  const selected = () => (els['branch-select'].value === '__other__' ? els['branch-other-input'].value : els['branch-select'].value);
  new Function('document', 'branchTouched', 'onBranchSelectChange', 'getSelectedBranch', 'data',
    html.slice(a, b + 3) + '\napplyBranchInfo(data);')(document, touched, () => {}, selected, data);
  return { pick: selected(), hint: els['branch-current-hint'].style.display === 'none' ? '' : els['branch-current-hint'].textContent };
}

let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }

ok(run({ current_branch: 'dev', existing_install: false }).pick === 'dev', 'no ~/PiFinder, checkout on dev: dev');
ok(run({ current_branch: 'dev', existing_install: true }).pick === 'dev', 'with ~/PiFinder, checkout on dev: dev');
ok(run({ current_branch: 'main', existing_install: false }).pick === 'main', 'fresh device on main: main');
ok(run({ current_branch: 'fix/x', existing_install: false }).pick === 'fix/x', 'another branch: shown as "other"');
const mine = run({ current_branch: 'dev', existing_install: false }, { touched: true, picked: 'main' });
ok(mine.pick === 'main' && mine.hint === '(disk is currently on dev)', 'a choice of the user stays, with the hint');
ok(run({ current_branch: null }, { picked: 'main' }).pick === 'main', 'branch unknown: the picker is left alone');

if (failed) { console.error(failed + ' failed'); process.exit(1); }
console.log('all branch preselection tests passed');
