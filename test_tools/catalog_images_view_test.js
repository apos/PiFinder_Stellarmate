// The object images view models from gui_installer/status_page.html (the block between "PiFinder object images (begin)" and
// "(end)") under node: what the notice at the top and the three ways in Device, Data and Service show for each state; plus a
// structure check of the page.
//   node test_tools/catalog_images_view_test.js
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'gui_installer', 'status_page.html'), 'utf8');
const a = html.indexOf('// ---- PiFinder object images (begin) ----');
const b = html.indexOf('// ---- PiFinder object images (end) ----');
if (a < 0 || b < 0) { console.error('markers not found'); process.exit(2); }
const start = html.indexOf('function catalogImagesView', a);
const end = html.indexOf('\nlet catalogImagesLast', start);
const T = new Function(html.slice(start, end) + '\nreturn { catalogImagesView, catalogImagesCards };')();
let failed = 0;
function ok(cond, msg) { if (!cond) { failed++; console.error('FAIL: ' + msg); } else console.log('ok:   ' + msg); }
const GB = 1073741824;
const st = (o) => Object.assign({ available: true, total: 146602, present: 0, bytes: 0, free_bytes: 70 * GB, est_total_bytes: 31 * GB,
  needed_free_bytes: 33 * GB, running: false, phase: 'never', job: 'download', job_label: 'internet', rc: null, eta_sec: null,
  dont_ask: false, sources: [], sticks: [] }, o);
const usb = { path: '/media/PFSM_IMG/PiFinder_catalog_images', kind: 'usb', label: 'USB drive PFSM_IMG (exfat)', count: 146602 };
const stick = { path: '/media/PFSM_IMG', kind: 'usb', label: 'USB drive PFSM_IMG (exfat)', fstype: 'exfat', free_bytes: 100 * GB, ok: true, reason: '', count: 0 };
const fat = { path: '/media/OLD', kind: 'usb', label: 'USB drive OLD (vfat)', fstype: 'vfat', free_bytes: 50 * GB, ok: false, reason: 'FAT32 ...', count: 0 };

console.log('-- notice at the top');
let v = T.catalogImagesView(null, false);
ok(!v.bannerVisible && v.summary === 'unknown', 'no data: no notice');
v = T.catalogImagesView({ available: false }, false);
ok(!v.bannerVisible && /not installed/.test(v.rowText), 'no PiFinder: no notice, says why');

v = T.catalogImagesView(st({}), false);
ok(v.bannerVisible && v.title === 'PiFinder object images are missing' && !v.hint, 'none on disk: notice, no background hint yet');
ok(v.primary.action === 'download' && v.primary.label === 'Download images' && v.primary.kind === 'go' && !v.alt, 'nothing found locally: Download images');
ok(/0 of 146,602 images/.test(v.text) && /about 31\.0 GB;/.test(v.text) && /70\.0 GB\.$/.test(v.text), 'notice names count, size, free space');
v = T.catalogImagesView(st({ free_bytes: 20 * GB }), false);
ok(/not enough, about 33 GB are needed/.test(v.text), 'too little space: said before the start');

v = T.catalogImagesView(st({ sources: [usb] }), false);
ok(v.primary.action === 'import' && v.primary.arg === usb.path && v.primary.label === 'Copy from USB drive PFSM_IMG (exfat) (146,602 images)',
  'images on a USB drive: the notice offers to copy from it first');
ok(v.alt && v.alt.action === 'download' && v.alt.label === 'Download from the internet', '... and the download second');
ok(/needs no internet and is faster/.test(v.text), '... and says why');
v = T.catalogImagesView(st({ present: 146602 - 10, sources: [Object.assign({}, usb, { count: 100 })] }), false);
ok(v.primary.action === 'download', 'a source with fewer images than here is not offered');

v = T.catalogImagesView(st({}), true);
ok(!v.bannerVisible, 'Later: hidden for this page');
v = T.catalogImagesView(st({ dont_ask: true }), false);
ok(!v.bannerVisible, "Don't ask again: hidden");

v = T.catalogImagesView(st({ running: true, phase: 'running', present: 36651, bytes: 1.25 * GB, eta_sec: 5400 }), false);
ok(v.bannerVisible && v.hint && v.primary.action === 'pause' && v.primary.kind === 'pause' && v.barRunning, 'downloading: background hint, amber Pause, green bar');
ok(v.pct === 25 && v.barText === '36,651 of 146,602 images (25 %), 1.3 GB, about 1.5 h left · from internet', 'bar text with count, %, GB, time left, source');
v = T.catalogImagesView(st({ running: true, phase: 'running', job: 'import', job_label: 'USB drive PFSM_IMG (exfat)', present: 1000, eta_sec: 40 }), false);
ok(v.title === 'Copying PiFinder object images from USB drive PFSM_IMG (exfat)' && /about 1 min left · from USB drive PFSM_IMG/.test(v.barText), 'copying here: title and source named');
v = T.catalogImagesView(st({ running: true, phase: 'running', job: 'export', job_label: 'USB drive PFSM_IMG', present: 146602, job_count: 73301, job_goal: 146602 }), false);
ok(v.bannerVisible && v.title === 'Copying PiFinder object images to USB drive PFSM_IMG' && v.pct === 50
  && v.barText === '73,301 of 146,602 images on USB drive PFSM_IMG (50 %)', 'copying to a stick: progress on the stick, notice even with all images here');

v = T.catalogImagesView(st({ phase: 'paused', present: 50000 }), false);
ok(v.primary.label === 'Resume' && v.summary === 'paused at 34.1 %' && !v.barRunning && !/left/.test(v.barText), 'paused download: Resume, amber bar');
v = T.catalogImagesView(st({ phase: 'paused', job: 'import', job_label: 'SMB share "Pictures"', source: '/home/x/Pictures/catalog_images', present: 50000 }), false);
ok(v.primary.action === 'import' && v.primary.arg === '/home/x/Pictures/catalog_images' && v.primary.label === 'Resume copy from SMB share "Pictures"'
  && v.alt.action === 'download', 'paused copy: resumes the copy from the same folder');
v = T.catalogImagesView(st({ phase: 'interrupted', present: 50000 }), false);
ok(v.summary === 'interrupted at 34.1 %' && /download was stopped unexpectedly/.test(v.rowText), 'interrupted: says so');
v = T.catalogImagesView(st({ phase: 'finished', rc: 1, job: 'import', present: 50000 }), false);
ok(/last copy stopped with an error \(code 1\)/.test(v.rowText), 'failed copy: error code named');
v = T.catalogImagesView(st({ phase: 'finished', rc: 0, present: 146500 }), false);
ok(!v.bannerVisible && v.dot === 'dot-green' && /102 images are not offered/.test(v.rowText), 'download finished: complete, says how many the server lacks');
v = T.catalogImagesView(st({ phase: 'finished', rc: 0, job: 'import', present: 100000 }), false);
ok(v.bannerVisible && v.summary === 'incomplete, 68.2 %', 'a finished copy of a partial folder is not "complete"');

console.log('-- the three ways in the row');
let c = T.catalogImagesCards(st({}), { source: '', stick: '' });
ok(c.download.enabled && c.download.label === 'Download' && c.download.kind === 'go', 'idle: Download');
ok(!c.import.enabled && !c.export.enabled && !c.eject, 'idle, nothing chosen: Copy here / Copy to stick / Eject off');
c = T.catalogImagesCards(st({ present: 10, sticks: [stick, fat] }), { source: usb.path, stick: stick.path });
ok(c.import.enabled && c.import.label === 'Copy here' && c.export.enabled && c.eject, 'folder and stick chosen: both copies and Eject on');
c = T.catalogImagesCards(st({ present: 10, sticks: [stick, fat] }), { source: '__other', other: '  ', stick: fat.path });
ok(!c.import.enabled && !c.export.enabled && c.eject, 'Other folder without a path: off; FAT32 stick: no copy, but Eject');
c = T.catalogImagesCards(st({ present: 0, sticks: [stick] }), { stick: stick.path });
ok(!c.export.enabled, 'no images here: nothing to copy to a stick');
c = T.catalogImagesCards(st({ running: true, job: 'import', source: usb.path, sticks: [stick] }), { source: usb.path, stick: stick.path });
ok(c.import.action === 'pause' && c.import.kind === 'pause' && !c.download.enabled && !c.export.enabled, 'copy here runs: its Pause, the others off');
c = T.catalogImagesCards(st({ running: true, job: 'export', target: stick.path + '/PiFinder_catalog_images', present: 10, sticks: [stick] }), { stick: stick.path });
ok(c.export.action === 'pause' && !c.eject, 'copy to the stick runs: Pause, no Eject of that stick');
c = T.catalogImagesCards(st({ phase: 'paused', job: 'import', source: usb.path }), { source: usb.path });
ok(c.import.label === 'Resume', 'paused copy from the chosen folder: Resume');
c = T.catalogImagesCards(st({ phase: 'paused', job: 'export', target: stick.path + '/PiFinder_catalog_images', present: 10, sticks: [stick] }), { stick: stick.path });
ok(c.export.label === 'Resume', 'paused copy to the chosen stick: Resume');

const smb = { path: '/home/x/Pictures', kind: 'smb', label: 'SMB share "Pictures"', fstype: 'ext4', free_bytes: 70 * GB, ok: true, reason: '', count: 0 };
c = T.catalogImagesCards(st({ present: 10, sticks: [stick, smb] }), { stick: smb.path });
ok(c.export.enabled && c.export.label === 'Copy there' && c.export.arg === smb.path && !c.eject, 'SMB share "Pictures" as target: Copy there, no Eject');
c = T.catalogImagesCards(st({ present: 10, sticks: [stick, smb] }), { stick: '__other', stickOther: ' /data/images ' });
ok(c.export.enabled && c.export.arg === '/data/images' && !c.eject, 'Other folder typed: Copy there with the trimmed path (the server checks it)');
c = T.catalogImagesCards(st({ present: 10, sticks: [stick, smb] }), { stick: '__other', stickOther: '' });
ok(!c.export.enabled, 'Other folder, nothing typed: off');
c = T.catalogImagesCards(st({ present: 10, sticks: [stick] }), { stick: stick.path });
ok(c.export.label === 'Copy to stick' && c.export.arg === stick.path, 'USB drive as target: Copy to stick');

console.log('-- page structure');
const banner = html.indexOf('id="cc-catalog-images-banner"');
ok(banner > 0 && banner < html.indexOf('id="cc-restart-confirm-banner"'), 'notice among the notices at the top');
ok(/id="ci-banner-hint">Runs in the background[^<]*<a onclick="catalogImagesShowRow\(\)">Device, Data and Service &rsaquo; Object images<\/a>/.test(html),
  'notice: background hint with a link to the row');
const row = html.indexOf('id="ci-row"');
const tile = html.indexOf('id="mode-tile-body"');
ok(row > tile && row < html.indexOf('legacy-builtin-details', tile), 'row is the first section of the tile');
ok(/<h3 class="tile-heading"[^>]*>Device, Data and Service</.test(html) && !/>Simulation, Test and Power</.test(html), 'tile renamed: Device, Data and Service');
for (const id of ['ci-banner-bar', 'ci-banner-go', 'ci-banner-alt', 'ci-banner-later', 'ci-banner-never', 'ci-row-bar', 'ci-dl-btn', 'ci-imp-btn',
                  'ci-imp-select', 'ci-imp-other', 'ci-exp-btn', 'ci-exp-select', 'ci-exp-other', 'ci-eject-btn'])
  ok(html.includes('id="' + id + '"'), 'element #' + id + ' exists');
ok(/\.ci-btn-go \{[^}]*#4caf50/.test(html) && /\.ci-btn-pause \{[^}]*transparent[^}]*#e0a030/.test(html), 'colours: go green filled, pause amber outline');

console.log(failed ? `\nFAILED: ${failed}` : '\nPASSED');
process.exit(failed ? 1 : 0);
