// "The telescope points at ..." in the below-horizon cards (2026-12-05): the pole button (NCP/SCP from the latitude), the N/E/S/W
// rows for 45 degrees and the horizon, and the click: set the mount and the Mount Bridge first, PiFinder only when that worked.
// Runs the functions of gui_installer/status_page.html between "Set position (begin)" and "(end)" under node:
//   node test_tools/set_position_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- Set position (begin) ----');
const b = html.indexOf('// ---- Set position (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }

let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }

// What the click handler calls on the page, recorded.
function load(fetchReply) {
  const calls = { fetch: [], feedback: [], pifinder: [] };
  const buttons = [{ dataset: {}, disabled: false }, { dataset: {}, disabled: false }];
  const env = {
    document: { querySelectorAll: () => buttons },
    fetch: async (url, opts) => { calls.fetch.push({ url, method: opts && opts.method }); return { json: async () => fetchReply }; },
    setSyncFeedback: (kind, lead, rest) => calls.feedback.push({ kind, lead, rest }),
    triggerSyncPiFinderFromMount: async (prefix) => calls.pifinder.push(prefix),
  };
  const T = new Function(...Object.keys(env), html.slice(a, b) +
    '\nreturn { setLat: (v) => { _siteLat = v; }, setPositionPoleButton, setPositionRowsHtml, triggerSetPosition };')(...Object.values(env));
  return { T, calls, buttons };
}

const { T } = load({});
ok(T.setPositionPoleButton(true).label.replace(/<svg.*<\/svg>/, '') === 'It points at the pole', 'no location yet: "the pole"');
T.setLat(49.5);
const north = T.setPositionPoleButton(true);
ok(north.label.endsWith('It points at the pole (NCP)') && !north.secondary, 'north of the equator: NCP, primary in the both-below card');
ok(north.action === 'set-position' && north.onclick === "triggerSetPosition('pole', '')", 'the pole button sets the pole');
ok(T.setPositionPoleButton(false).secondary === true, 'next to "Sync mount from PiFinder" it is a secondary button');
ok(/does not move/.test(north.title) && !/goto/i.test(north.title), 'its tooltip says the mount does not move');
T.setLat(-33.9);
ok(T.setPositionPoleButton(true).label.endsWith('It points at the pole (SCP)'), 'south of the equator: SCP');

const rows = T.setPositionRowsHtml();
const clicks = [...rows.matchAll(/onclick="triggerSetPosition\('(\w+)', '(\w)'\)"/g)].map((m) => m[1] + ':' + m[2]);
ok(clicks.join(' ') === 'high:N high:E high:S high:W horizon:N horizon:E horizon:S horizon:W', 'two rows, N E S W each: 45 degrees and the horizon');
ok((rows.match(/data-mb-action="set-position"/g) || []).length === 8, 'all eight share the busy marker of the pole button');
ok(rows.includes('It points 45° high in the') && rows.includes('It points at the horizon in the'), 'the rows say what they set');
ok(/aria-label="at the horizon in the west"/.test(rows), 'each letter button has a full name for screen readers');

(async () => {
  let r = load({ success: true, name: 'the north celestial pole (NCP)', verified: true });
  await r.T.triggerSetPosition('pole', '');
  ok(r.calls.fetch.length === 1 && r.calls.fetch[0].url === '/api/mount_bridge_set_position?spot=pole&dir=' && r.calls.fetch[0].method === 'POST', 'click: one POST to the set-position endpoint');
  ok(r.calls.pifinder.length === 1 && r.calls.pifinder[0] === 'Telescope set to the north celestial pole (NCP)', 'then PiFinder is set, its confirmation names the spot');
  ok(r.buttons.every((x) => !x.disabled && x.dataset.busy === undefined), 'the buttons are free again');

  r = load({ success: true, name: 'the horizon in the east', verified: null });
  await r.T.triggerSetPosition('horizon', 'E');
  ok(r.calls.fetch[0].url.endsWith('spot=horizon&dir=E') && r.calls.pifinder.length === 1, 'horizon east: sent with its direction; not verifiable is no failure');

  r = load({ success: false, error: 'the observer location is not known yet' });
  await r.T.triggerSetPosition('high', 'S');
  ok(r.calls.pifinder.length === 0, 'the server refused: PiFinder is left alone');
  ok(r.calls.feedback.some((f) => f.kind === 'warn' && f.lead === 'Position not set' && /location/.test(f.rest)), 'and the reason is shown');

  r = load({ success: true, name: 'the pole', verified: false, separation_arcmin: 2400 });
  await r.T.triggerSetPosition('pole', '');
  ok(r.calls.pifinder.length === 0 && r.calls.feedback.some((f) => f.kind === 'warn' && /did not take/.test(f.rest)), 'the mount did not take the Sync: a warning, PiFinder is left alone');

  if (failed) { console.error(failed + ' failed'); process.exit(1); }
  console.log('all set position tests passed');
})();
