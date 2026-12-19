// The no-solve card's texts per cause (the block between "no-solve card (begin)" and "(end)" in gui_installer/status_page.html),
// plus the places in the page that use the cause.
//   node test_tools/no_solve_card_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- no-solve card (begin) ----');
const b = html.indexOf('// ---- no-solve card (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }
const T = new Function(html.slice(a, b) + '\nreturn { noSolveCard, SOLVE_PROBLEM_BADGE, driftWaitsForSolve };')();
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }

ok(T.noSolveCard('no_stars', false).title === 'No stars in the picture' && /lens cap/.test(T.noSolveCard('no_stars', false).text), 'no stars: says to check cap, focus, sky');
ok(T.noSolveCard('no_camera', false).title === 'No picture from the camera' && /test pictures/.test(T.noSolveCard('no_camera', false).text), 'camera replaced: says so');
ok(T.noSolveCard('no_picture', false).title === 'No picture from the camera', 'no picture: same title');
ok(T.noSolveCard('solver_stuck', false).restart && T.noSolveCard('solver_stuck', false).title === 'Solver is not responding', 'solver stuck: offers a restart');
ok(['no_stars', 'no_camera', 'no_picture'].every((p) => !T.noSolveCard(p, false).restart), 'the others do not');
ok(['no_stars', 'no_picture', null].every((p) => /start a simulation/.test(T.noSolveCard(p, false).text) && !/start a simulation/.test(T.noSolveCard(p, true).text)),
   'a running simulation is not offered again');
ok(T.noSolveCard(null, false).title === 'No solve active', 'a PiFinder without causes: the card as before');
ok(['no_camera', 'no_picture', 'solver_stuck', 'no_stars'].every((p) => T.SOLVE_PROBLEM_BADGE[p]), 'the Solve badge has words for every cause');

const solve = (o) => T.driftWaitsForSolve(Object.assign({ fake: false, source: 'CAM', age: 0.4, problem: null }, o));
ok(!solve({}), 'solving: the drift shows its value');
ok(solve({ problem: 'no_camera' }), 'camera replaced, test picture still solved: drift waits at once, like the Solve badge');
ok(solve({ age: 8 }) && solve({ source: 'CAM_FAILED', age: 60 }), 'gap or no match: drift waits');
ok(!solve({ fake: true, age: 60 }) && !solve({ source: 'IMU', age: 60 }) && !solve({ source: null, age: null }), 'injected, motion sensor, nothing known yet: left to the driver');
ok(/driftState === 'Idle' \|\| noSolve/.test(html) && /if \(_lastDriftArgs\) updateDriftBadge/.test(html), 'the drift badge uses it and changes together with the Solve badge');

ok(/if \('solve_source' in data\) applySolveStatus\(data\);[^\n]*\n\s*updateNoSolveBanner\(data\);/.test(html), 'the Solve badge is driven by the 2 s poll, like the card');
ok(/_noSolveProblem = data\.solve_health_supported/.test(html), 'the card follows the cause where PiFinder reports one');
ok(/waiting \? 'waiting for solve' : 'Reconnecting…'/.test(html), 'drift badge: "waiting for solve" when the solve is the reason');
ok(/const gscButton = simRunning \? \[\]/.test(html), '"Start GSC simulation" (a toggle) is not offered while it runs');

ok(/function clientInFakeMode\(\) \{ return isControlHostRole\(\) && remoteClientMode\(\) === 'fake'; \}/.test(html), 'the Fake Mode hint exists only for a Control Host');
ok(/if \(clientInFakeMode\(\)\) \{ document.getElementById\('mb-drift-label'\).textContent = 'client in Fake Mode'/.test(html), 'drift badge: says the client is in Fake Mode');

if (failed) { console.error(failed + ' failed'); process.exit(1); }
console.log('all no-solve card tests passed');
