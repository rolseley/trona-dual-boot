// Run with node --test tests/doctor.test.cjs. Inputs are synthetic.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');

const page = fs.readFileSync(path.join(__dirname, '../trona-doctor.html'), 'utf8').replace(/\r\n/g, '\n');
const parts = [...page.matchAll(/<script id="([^"]+)">([\s\S]*?)<\/script>/g)];
const engine = parts.find(p => p[1] === 'analysis')[2];
const { analyse, samples, LIMIT } = vm.runInNewContext(engine + '\n;({analyse, samples, LIMIT})', {TextEncoder});
function report(text, options) {
  const r = analyse(text, options);
  assert.equal(r.error, undefined, r.error);
  return r.markdown;
}
function rejected(text, options) {
  const r = analyse(text, options);
  assert.ok(r.error);
  assert.equal(r.markdown, undefined);
  return r.error;
}
const session = "systemd-logind: New session 's9' of user Someone with class 'user' and type 'wayland'.";
const start = 'Started Trona native Omarchy desktop.';
const off = 'Trona USB sink: source=3000 mA/5000 mV, input=1500 mA, charge=off (900 mA cap)';
const desk = '[   18.100] host systemd[1]: ' + start;
const journal = (message, time, boot='a') => JSON.stringify({
  MESSAGE:message, __MONOTONIC_TIMESTAMP:String(time), _BOOT_ID:boot.repeat(32)
});

test('one file, pinned scripts, no external resources, storage or active input rendering', () => {
  assert.deepEqual(parts.map(p=>p[1]), ['analysis','ui']);
  assert.ok(page.includes("default-src 'none'") && page.includes("connect-src 'none'"));
  for (const [,name,body] of parts) {
    const hash = crypto.createHash('sha256').update(body).digest('base64');
    assert.ok(page.includes("'sha256-"+hash+"'"), name);
    new vm.Script(body);
  }
  assert.doesNotMatch(page, /\b(?:fetch|XMLHttpRequest|sendBeacon|WebSocket|localStorage|sessionStorage|indexedDB|innerHTML|outerHTML|eval|document\.write|insertAdjacentHTML)\b|\s(?:src|action)=|https?:\/\//i);
});
test('unknown, empty and oversized files cannot generate reports', () => {
  for (const s of ['', '  ', 'ordinary text', 'abc\0'+off, 'x'.repeat(LIMIT+1), 'x'.repeat(65537), '\n'.repeat(100001)]) rejected(s);
  rejected('{"boot": {"text":"'+off+'"}}');
  rejected('{"MESSAGE":"abc"');
  rejected('{"MESSAGE":"'+off+'"}');
});
test('a synthetic example is labelled even after changing options', () => {
  for (const s of Object.values(samples)) assert.match(report(s,{family:'1441'}),/Synthetic example/);
});
test('supplied current, limit and policy are distinct. No positive charging verdict', () => {
  const r=report(off);
  assert.match(r,/charge=off/);
  assert.match(r,/source advertised 3000 mA at 5000 mV/i);
  assert.match(r,/input limit 1500 mA/i);
  assert.doesNotMatch(r,/charging confirmed|safe to (?:install|flash)|battery current 1500/i);
  assert.doesNotMatch(report(off.replace('3000 mA','0 mA')),/charge=off with a source/i);
  assert.match(report(off.replace('off','on')),/charge=on/);
  assert.match(report(off+'\n'+off.replace('off','on')),/both on and off/i);
});
test('battery family and driver failure are independent observations', () => {
  assert.match(report('productid2 = 1441ABCDEF\nmodprobe: ERROR: could not insert \'trona_battery\': No such device'),/NVT.*ATL[\s\S]*module|module[\s\S]*NVT.*ATL/i);
  assert.match(report('/proc/device-tree/idme/productid2/value = 1456FFFFFFFF'),/CosMX/);
  assert.match(report('productid2: 1441\nproductid2: 1456'),/conflict/i);
  assert.match(report('productid2: 1441',{family:'1456'}),/conflict/i);
  assert.doesNotMatch(report('productid2: AB21DEAD'),/AB21|DEAD|NVT|CosMX/);
  assert.match(report('BAT0 missing'),/BAT0/);
  assert.match(report('trona-battery.service: Failed with result'),/battery service/i);
});
test('manual-only observations work without suggesting a successful installation',()=>{
  const r=report('',{device:'trona',family:'1441',power:'falling',desktop:'host',table:'missing',layout:'other'});
  assert.match(r,/KFTRWI/);
  assert.match(r,/falling/i);
  assert.match(r,/USB host/i);
  assert.match(r,/platform table/i);
  assert.match(r,/different layout/i);
  rejected('',{family:'PRIVATE-fake',desktop:'constructor'});
});
test('timed journal and missing evidence never equate a service start with login',()=>{
  const r=report(desk+'\n[  107.101] host NetworkManager: device (usb0): carrier: link connected\n[  108.101] host '+session);
  assert.match(r,/90\.001 s/);
  assert.match(r,/USB host/i);
  assert.match(r,/usb0/);
  assert.doesNotMatch(report(desk),/90\.001|session opened at/i);
  assert.match(report('USB_SERIAL_MASK_REQUESTED True\n   20.144 init.scope '+start+'\n   20.932 systemd-logind.service '+session),/0\.788 s/);
  assert.match(report('Kernel command line: systemd.mask=serial-getty@ttyGS0.service'),/mask/i);
});
test('JSON journal requires one boot and uses monotonic microseconds only',()=>{
  const a=journal(start,15000000),b=journal(session,41000200);
  assert.match(report(a+'\n'+b),/26\.000 s/);
  assert.match(rejected(a+'\n'+journal(session,90000000,'b')),/boot/i);
  rejected(a+'\n'+session);
  rejected(a+'\n{');
  rejected(JSON.stringify({MESSAGE:off, _BOOT_ID:'no',__MONOTONIC_TIMESTAMP:'0'}));
});
test('mixed boot markers, clock reversals and duplicate milestones fail closed',()=>{
  rejected('-- Boot '+'a'.repeat(32)+' --\n'+desk+'\n-- Boot '+'b'.repeat(32)+' --');
  rejected('Linux version 5.2\n'+desk+'\nLinux version 5.2');
  rejected(desk+'\n-- Reboot --\n'+session);
  rejected('[ 99.0] '+start+'\n[ 2.0] '+session);
  assert.doesNotMatch(report(desk+'\n[ 20.000] '+start+'\n[ 70.000] '+session),/51\.900 s|50\.000 s/);
});
test('separate stage clocks, no timing inferred from GO or a logo',()=>{
  const r=report(samples.android);
  assert.match(r,/16\.966 s/);
  assert.match(r,/4\.220 s/);
  assert.match(r,/2\.037 s/);
  assert.doesNotMatch(report('EXECUTE ARMED'),/Android reported boot completion/i);
  assert.match(report('VERIFY FAILED'),/verification/i);
  assert.match(report('[sys.boot_completed]: [1]\n[init.svc.fuelgauged]: [stopped]'),/fuelgauged.*stopped/i);
  assert.match(report('PC is at acquire_bwl_ctrl+0x14'),/bandwidth/i);
  assert.match(report('rt551x: not find rt5518-irq\n[vpu][error] fail to get physical address of vpu binary!'),/VPU[\s\S]*IRQ|IRQ[\s\S]*VPU/);
});
test('a saved selector console can follow Android events without joining clocks',()=>{
  const section=samples.android.split('\n');
  const launcher=section.filter(l=>/TRONA-SELECTOR|kexec_core/.test(l));
  const android=section.filter(l=>/AB40 FULL/.test(l));
  const text=[...android,...launcher].join('\n');
  assert.match(report(text),/4\.220 s/);
  assert.match(report(text),/16\.966 s/);
  rejected(text+'\n'+launcher[0]);
  rejected(text+'\n'+android[0]);
  const withSession=launcher[2]+'\n[ 11.000] kexec_core: Starting new kernel\n[ 12.000] '+session;
  rejected(withSession);
  assert.doesNotMatch(report(withSession.replace('target=lineage','target=omarchy')),/Gap /);
});
test('compares exact mounts and modes, not a random loop, df line or user path',()=>{
  const mounts='/dev/block/loop0 / ext4 ro,seclabel 0 0\n/dev/block/loop1 /vendor ext4 ro 0 0\n/dev/block/loop2 /data ext4 rw 0 0\n/dev/block/loop3 /cache ext4 rw 0 0';
  assert.match(report(mounts),/four expected/i);
  assert.match(report(mounts.replace('1 /vendor ext4 ro','1 /vendor ext4 rw')),/differs/i);
  assert.match(report(mounts.split('\n')[0]),/partial/i);
  assert.match(report(mounts+'\n/dev/block/loop8 /data ext4 rw 0 0'),/conflict/i);
  rejected('/dev/block/loop2 99999 1000 1000 50% /data/user/0');
  assert.match(report("Failed to mount '/data' (Invalid argument)"),/format/i);
});
test('raw strings, identifiers, HTML and filenames are never echoed',()=>{
  const secrets=['UserCanary','A1:B2:C3:D4:E5:F6','192.0.2.16','Serial98765','private.example','<img','/home/', 'q'.repeat(32),'UserSecret'];
  const canary=secrets.join(' ');
  for(const s of [canary+'\n'+off, desk+'\n[ 99.101] '+session.replace('Someone',canary),
    'productid2=1441ABCDEF\n'+canary, journal(canary+' '+off,5000000), 'PC is at acquire_bwl_ctrl '+canary]){
    const r=JSON.stringify(analyse(s,{desktop:'host',layout:canary,device:canary}));
    assert.ok(JSON.parse(r).markdown);
    for(const word of secrets) assert.ok(!r.includes(word),word);
  }
  assert.ok(!rejected(canary).includes('Canary'));
});
test('explicit boundaries, boot identifiers and versioned scan labels cannot splice records',()=>{
  const uid='a'.repeat(32),other='b'.repeat(32);
  rejected(desk+'\n-- Boot '+uid+' --\n[ 32.100] '+session);
  rejected('[ 1.0] kernel: boot_id='+uid+'\n'+desk+'\n[ 29.0] boot_id='+other+'\n[ 32.0] '+session);
  rejected('[ 1.1] AB40 FULL SYSTEM BEGIN\n[ 4.5] AB41 FULL SYSTEM OK\n[ 9.0] AB42 FULL VENDOR OK');
  rejected('[ 1.1] TRONA-SELECTOR token=AAAABBBB stage=MENU\n[ 2.2] TRONA-SELECTOR token=AAAACCCC stage=KEYPAD-READY');
  rejected(desk+'\n[ 19.9] kernel: -- Reboot --\n[ 90.1] '+session);
  assert.match(report('-- Boot '+uid+' --\n'+desk+'\n[ 33.100] '+session),/15\.000 s/);
});
test('rejects JSON arrays, malformed input, unsupported timestamps and inconsistent scope',()=>{
  rejected('[{"MESSAGE":"BAT0 missing"},{"MESSAGE":"charge=off"}]');
  rejected('[\n{"MESSAGE":"BAT0 missing"}\n]');
  rejected('[ "BAT0 missing" ]');
  rejected('{"MESSAGE":"'+off+'","_BOOT_ID":"'+'a'.repeat(32)+'","__MONOTONIC_TIMESTAMP":"5","_BOOT_ID":"'+'b'.repeat(32)+'"}');
  rejected('{"MESSAGE":"'+off+'","_BOOT_ID":"'+'a'.repeat(32)+'","__MONOTONIC_TIMESTAMP":"4","MESSAGE":"charge=on"}');
  assert.doesNotMatch(report('[ 9999999.456] '+start+'\n[ 9999999.555] '+session),/0\.099 s/);
  rejected('\x00'+off,{desktop:'host'});
  assert.match(report(journal(null,1)+'\n'+journal(off,2)),/skipped/i);
});
test('manual fields cannot silently contradict parsed facts or infer an OS',()=>{
  assert.match(report('Missing plat_dbg_info,max',{table:'present'}),/conflict/i);
  assert.doesNotMatch(report('',{power:'shutdown'}),/Android stop/i);
  assert.match(report('USB_SERIAL_MASK_REQUESTED True\nUSB_SERIAL_MASK_REQUESTED False'),/conflict/i);
  assert.match(report('Model: KFTRWI\nproductid2: 1441', {device:'other'}),/conflict/i);
  assert.match(report('trona-battery.service: Failed',{device:'other'}),/unconfirmed device/i);
});
test('synthetic family codes never leak their suffix, classifies model separately',()=>{
  const data=report('ro.product.device=trona\nproductid2: 1456CABBAGE\n[init.svc.fuelgauged]: [running]');
  assert.doesNotMatch(data,/CABBAGE|CosMX/);
  assert.match(report('[ro.product.model]: [KFTRWI]'),/model marker/i);
  assert.match(report('[ro.product.device]: [different]'),/unconfirmed device/i);
});
test('no false positive from an unrelated kernel line and no unsupported kernel identity inference',()=>{
  assert.doesNotMatch(report('Kernel command line: quiet\n'+desk),/serial login mask/i);
  assert.match(report('USB_SERIAL_MASK_REQUESTED False'),/mask/i);
  assert.match(report('charge=off'),/context/i);
  assert.doesNotMatch(report('charge=off'),/source advertised/i);
});
test('pressure, IRQ, bus, fstab and filesystem messages have specific findings',()=>{
  const r=report('I2C transfer timed out\n[rt551x]rt5518_hw_irq_init failed\ncould not read fstab.mt8183: no such file\nEXT4-fs error (device loop2)');
  for (const k of ['I²C','IRQ','fstab','Storage error']) assert.ok(r.includes(k), k);
});
test('labels timing uncertainty for foreign or duplicated markers',()=>{
  const r=report('[ 1.000] TRONA-SELECTOR stage=MENU\n[ 1.100] TRONA-SELECTOR stage=MENU\n[ 2.000] TRONA-SELECTOR stage=KEYPAD-READY');
  assert.match(r,/duplicate/i);
  assert.doesNotMatch(r,/1\.000 s/);
  assert.match(report('boot_id='+'c'.repeat(32)+'\n'+desk+'\n[ 33.100] '+session),/15\.000 s/);
});
test('family conflicts, non-Trona models and unrelated mentions',()=>{
  assert.match(report('productid2=1441 productid2=1456'),/conflict/i);
  assert.match(report('Model: Fire HD 8\nproductid2: 1441'),/unconfirmed device/i);
  rejected('sshd: host KFTRWI disconnected');
  rejected("Failed to mount '/data/user/0'");
  assert.doesNotMatch(report("Failed to mount '/data' (Invalid argument)"),/Recovery mount failure/i);
  assert.doesNotMatch(report("Missing plat_dbg_info,max"),/\/chosen/);
});
test('unknown log input cannot silently produce a positive diagnosis',()=>{
  assert.match(report('plain text',{device:'trona'}),/no supported log markers/i);
  assert.match(report('Missing plat_dbg_info,key',{table:'present'}),/conflict/i);
  rejected('Kernel command line: quiet');
  assert.match(report('productid2: 1441\nBAT0: not found'),/BAT0/);
  rejected('[]');
});
test('rejects repeated fields hidden by JSON escapes, arrays and changed selector identities',()=>{
  const entry=journal(off,1000);
  rejected(entry.slice(0,-1)+',"\\u005fBOOT_ID":"'+'b'.repeat(32)+'"}');
  rejected('[1, "BAT0 missing"]');
  rejected('[ 1.1] TRONA-SELECTOR stage=MENU token=AAAABBBB\n[ 2.2] TRONA-SELECTOR stage=KEYPAD-READY token=AAAACCCC');
});
test('new files, failed loads and delayed reads cannot carry over other observations',async()=>{
  const nodes=new Map();
  function get(id) {
    if(!nodes.has(id)) nodes.set(id,{
      id, value:'', replaceChildren(){}, addEventListener(name,fn){this[name]=fn;}
    });
    return nodes.get(id);
  }
  const document={getElementById:get,querySelectorAll:()=>[get('family')]};
  vm.runInNewContext(engine+'\n'+parts[1][2],{document,window:get('window'),TextEncoder,TextDecoder});
  const file=get('file'), bytes=(s)=>new TextEncoder().encode(s).buffer;
  get('family').value='1441';
  file.files=[{size:100,arrayBuffer:async()=>bytes(off)}];
  await file.change();
  assert.equal(get('log').value,off);
  assert.equal(get('family').value,'');
  let finish;
  file.files=[{size:20,arrayBuffer:()=>new Promise(resolve=>{finish=resolve;})}];
  const pending=file.change();
  get('log').value='manual edit';
  get('log').input();
  finish(bytes('previous evidence'));
  await pending;
  assert.equal(get('log').value,'manual edit');
  get('family').value='1456';
  get('output').value='old report';
  file.files=[{size:1,arrayBuffer:async()=>new Uint8Array([255]).buffer}];
  await file.change();
  assert.equal(get('family').value,'');
  assert.equal(get('log').value,'');
  assert.equal(get('error').hidden,false);
  assert.equal(get('output').value,'');
});
test('shutdown, kexec and opposite operating systems cannot connect desktop events',()=>{
  const end='[ 39.0] '+session;
  for(const boundary of ['reboot: Restarting system','reboot: Power down','System is rebooting','kexec_core: Starting new kernel','TRONA-SELECTOR stage=MENU','Linux version 6.12.0']) {
    rejected(desk+'\n[ 21.0] '+boundary+'\n'+end);
  }
  rejected(desk+'\n[sys.boot_completed]: [1]');
  assert.match(report(desk+'\n[ 21.0] reboot: Power down'),/incomplete desktop timing/i);
  assert.match(report(desk+'\n'+end+'\n[ 45.0] System is rebooting\n[ 45.1] Stopped session.'),/20\.900 s/);
  assert.match(report('[ 9.0] kexec_core: Starting new kernel\n'+desk+'\n'+end),/20\.900 s/);
  rejected('[1e3, "BAT0 missing"]');
  assert.doesNotMatch(report('compatible=amazon,trona-plus\n'+off),/Trona model marker/);
  assert.match(report('compatible=amazon,trona'),/Trona model marker/);
});
test('selection, dispatch and operating system must agree',()=>{
  const header='[ 2.0] TRONA-SELECTOR stage=SELECT target=omarchy\n';
  rejected(header+'[ 2.9] TRONA-SELECTOR stage=GO target=lineage\n[ 3.0] kexec_core: Starting new kernel');
  rejected(header+'[ 1.0] AB40 FULL SYSTEM BEGIN');
  rejected(header.replace('omarchy','lineage')+desk);
  rejected(header+desk+'\n[ 3.0] kexec_core: Starting new kernel');
});
test('inconsistent charging observations and varied input limits stay visible',()=>{
  const on=off.replace('off','on');
  assert.match(report(on,{power:'off'}),/conflict/i);
  assert.match(report(on+'\n'+on.replace('1500','0')),/varied/i);
  assert.match(report(off+'\n'+off.replace('3000','0')),/varied/i);
});
test('kernel start, systemd shutdown targets and out-of-range clocks preserve boundaries',()=>{
  const end='[ 44.200] '+session;
  for(const boundary of ['systemd-shutdown[1]: Rebooting.', 'systemd[1]: Reached target System Reboot.', 'kernel: Booting Linux on physical CPU 0x0']) {
    rejected(desk+'\n[ 20.0] '+boundary+'\n'+end);
  }
  rejected(desk+'\n[ 700000.000] text\n'+end);
  rejected([journal(start,1e6),journal(null,8e7),journal(session,4e7)].join('\n'));
  rejected(off+'\nSystem is rebooting\nLinux version 5.2\n'+off.replace('off','on'));
});
test('duplicate or misplaced dispatch cannot time a handoff',()=>{
  const select='[ 2.0] TRONA-SELECTOR stage=SELECT target=lineage';
  const go='[ 2.4] TRONA-SELECTOR stage=GO target=lineage';
  const end='[ 3.0] kexec_core: Starting new kernel';
  for(const rows of [[select,go,go,end],[go.replace('2.4','1.0'),select,end]]) {
    assert.doesNotMatch(report(rows.join('\n')),/1\.000 s/);
  }
  assert.match(report([select,go,end].join('\n')),/1\.000 s/);
});
test('quoted boot IDs cannot mix two sessions',()=>{
  rejected([desk,'BOOT_ID="'+'a'.repeat(32)+'"', "BOOT_ID='"+'b'.repeat(32)+"'", '[ 44.200] '+session].join('\n'));
});
