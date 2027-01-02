import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("../../../frontend/src/pages/admin/backup.tsx", import.meta.url), "utf8");

test("backup routes use authenticated commands and independently scoped one-use download tickets", () => {
  assert.match(source, /const PATH = "\/admin\/backups"/);
  assert.match(source, /apiRequest<unknown>\(PATH, "GET"/);
  assert.match(source, /apiRequest<unknown>\(PATH \+ "\/jobs", "POST"/);
  assert.match(source, /body: \{ kind, backup_id: id \}/);
  assert.match(source, /allowAdminCommand\(PATH \+ "\/download-ticket", "POST"/);
  assert.match(source, /transportRawRequest\(PATH \+ "\/download-ticket", "POST"/);
  assert.equal((source.match(/idempotencyKey: newBackupIdempotencyKey\(\)/g) ?? []).length, 2);
  assert.match(source, /response.origin !== expectedOrigin \|\| response.pathname !== TICKET_PATH/);
  assert.match(source, /const DOWNLOAD_PATH = "\/api\/admin\/backups\/export-download"/);
  assert.match(source, /url.searchParams.set\("download_token", token\)/);
  assert.match(source, /grant.filename === target.backup_id/);
  assert.match(source, /grant.size_bytes !== expected.size_bytes \|\| grant.sha256 !== expected.sha256/);
  assert.match(source, /isAdminSessionCurrent\(session.current\)/);
  assert.match(source, /beforeSend: stillCurrent/);
  assert.match(source, /tar\\\.gz\\\.enc/);
  assert.match(source, /webApp\.downloadFile\(\{ url: url\.href, file_name: filename \}, onTelegramDecision\)/);
  assert.match(source, /url\.protocol !== "https:"/);
  assert.match(source, /openTelegramLink\(url.href\)/);
  assert.match(source, /link.referrerPolicy = "no-referrer"/);
  assert.doesNotMatch(source, /new Blob|createObjectURL|runPreparedDownload|telegram_sent|localStorage/);
});

test("backup view limits polling to a live pending visible job and preserves explicit download intent", () => {
  assert.match(source, /MAX_POLLS = 120/);
  assert.match(source, /!isVisible \|\| loading \|\| pollPaused \|\| !job \|\| !pending\(job\)/);
  assert.match(source, /pollCount.current\+\+ >= MAX_POLLS/);
  assert.match(source, /window.clearTimeout\(timer\)/);
  assert.match(source, /controller.abort\(\)/);
  assert.match(source, /visibilityEpoch.current\+\+/);
  assert.match(source, /autoDownload.current === job.id && visible\(\)/);
  assert.match(source, /!isTelegramMiniApp\(\) && visible\(\) && actionVisibility === visibilityEpoch.current/);
  assert.doesNotMatch(source, /setJob\(previous => pending\(previous\) \? null : previous\)/);
  assert.match(source, /completedJob.current === job.id/);
  assert.match(source, /Скачать подготовленную БД/);
  assert.match(source, /load\(false\)/);
});

test("backup view shows actual generations, both archive actions, no restoration or fake data", () => {
  assert.match(source, /MAX_GENERATIONS = 10/);
  assert.match(source, /data.items.length \+ " \/ " \+ MAX_GENERATIONS/);
  assert.match(source, /data && !data.available/);
  assert.match(source, /Создать бэкап/);
  assert.match(source, /Скачать полный/);
  assert.match(source, /Скачать БД/);
  assert.match(source, /createJob\("database", item.id\)/);
  assert.match(source, /download\(\{ backup_id: item.id, job_id: null \}, item\)/);
  assert.match(source, /SHA-256: \{item.sha256\}/);
  assert.doesNotMatch(source, /restore_backup|\/restore|Восстановить|fixture|fakeBackup/);
});

test("generation ID is the exact encrypted basename, and origin configuration survives release projection", () => {
  assert.match(source, /const backupId = z.string\(\).max\(100\).regex\(fullFilename\)/);
  const declared = source.match(/^const fullFilename = (\/.*\/);$/m);
  assert.ok(declared);
  const filename = new RegExp(declared[1].slice(1, -1));
  assert.ok(filename.test("efhc-recovery-20270101T010203Z-A9z.tar.gz.enc"));
  assert.ok(!filename.test("../efhc-recovery-20270101T010203Z-A9z.tar.gz.enc"));
  assert.ok(!filename.test("efhc-recovery-20270101T010203Z-A9z.tar.gz"));
  assert.match(source, /grant.filename === target.backup_id/);
  assert.doesNotMatch(source, /from ["'][^"']*\/demo\/config["']/);
  assert.match(source, /NEXT_PUBLIC_EFHC_BACKEND_API_ORIGIN/);
  assert.match(source, /NEXT_PUBLIC_EFHC_DEMO_API_ORIGIN/);
  assert.match(source, /configured.protocol !== "https:"/);
  assert.match(source, /data\?\.items.reduce\(\(total, item\) => total \+ item.size_bytes, 0\)/);
  assert.match(source, /Общий размер/);
  assert.match(source, /Number.isSafeInteger\(totalBytes\)/);
});

test("backup idempotency and database job IDs use cryptographic UUIDv4 only", () => {
  const declared = source.match(/^const uuidPattern = (\/.*\/);$/m);
  assert.ok(declared);
  const uuid = new RegExp(declared[1].slice(1, -1));
  assert.ok(uuid.test("12345678-1234-4abc-8def-123456789abc"));
  assert.ok(!uuid.test("12345678-1234-1abc-8def-123456789abc"));
  assert.ok(!uuid.test("12345678-1234-4abc-cdef-123456789abc"));
  const names = source.match(/^const databaseFilename = (\/.*\/);$/m);
  assert.ok(names);
  const database = new RegExp(names[1].slice(1, -1));
  assert.ok(database.test("efhc-database-12345678-1234-4abc-8def-123456789abc.tar.gz.enc"));
  assert.ok(!database.test("efhc-database-12345678-1234-1abc-8def-123456789abc.tar.gz.enc"));
  assert.match(source, /secure.randomUUID\(\)/);
  assert.match(source, /secure.getRandomValues\(new Uint8Array\(16\)\)/);
  assert.match(source, /random\[6\] = \(random\[6\] & 0x0f\) \| 0x40/);
  assert.match(source, /random\[8\] = \(random\[8\] & 0x3f\) \| 0x80/);
  assert.doesNotMatch(source, /Math.random|from ["'][^"']*\/idempotency["']/);
  const implementation = source.match(/function newBackupIdempotencyKey\(\): string \{([\s\S]*?)\n\}/);
  assert.ok(implementation);
  const generate = new Function("globalThis", "uuidPattern", implementation[1]);
  const fallback = generate({ crypto: { getRandomValues: buffer => buffer.fill(255) } }, uuid);
  assert.equal(fallback, "ffffffff-ffff-4fff-bfff-ffffffffffff");
  assert.ok(uuid.test(fallback));
  assert.throws(() => generate({}, uuid), /BACKUP_SECURE_RANDOM_UNAVAILABLE/);
});

test("Telegram uses official native download with the verified HTTPS ticket and explicit confirmation; legacy and browser paths remain separate", () => {
  const implementation = source.match(/function requestBackupDownload\([^]*?\): "telegram" \| "external" \| "browser" \{([\s\S]*?)\n\}/);
  assert.ok(implementation, "official native backup download dispatch missing");
  const request = new Function("url","filename","onTelegramDecision","isTelegramMiniApp","getTelegramWebApp","openTelegramLink","document",implementation[1]);
  const filename = "efhc-recovery-20270101T010203Z-A9z.tar.gz.enc";
  const url = new URL("https://example.invalid/api/admin/backups/export-download?download_token=" + "a".repeat(43));
  let native = 0, external = 0, accepted, clicked = 0;
  const callback = value => { accepted = value; };
  const webApp = { isVersionAtLeast: v => v === "8.0", downloadFile: (params, cb) => {
    native++; assert.deepEqual(params,{url:url.href,file_name:filename}); cb(false);
  }};
  const fallback = () => { external++; };
  const document = { createElement: name => { assert.equal(name,"a"); return {click(){clicked++; assert.equal(this.download,filename); assert.equal(this.href,url.href); assert.equal(this.referrerPolicy,"no-referrer");},remove(){}}; }, body:{appendChild(){}} };
  assert.equal(request(url,filename,callback,()=>true,()=>webApp,fallback,document),"telegram");
  assert.equal(native,1); assert.equal(accepted,false); assert.equal(external,0);
  assert.equal(request(url,filename,callback,()=>true,()=>({...webApp,downloadFile(params,cb){native++; cb(true);}}),fallback,document),"telegram");
  assert.equal(native,2); assert.equal(accepted,true); assert.equal(external,0);
  assert.throws(()=>request(new URL("http://example.invalid"),filename,callback,()=>true,()=>webApp,fallback,document));
  assert.equal(native,2);
  assert.throws(()=>request(url,filename,callback,()=>true,()=>({...webApp,downloadFile(){throw Error("native rejected");}}),fallback,document));
  assert.equal(external,0,"native failure must never replay a one-use ticket via fallback");
  assert.equal(request(url,filename,callback,()=>true,()=>({...webApp,isVersionAtLeast:()=>false}),fallback,document),"external");
  assert.equal(external,1); assert.equal(native,2);
  assert.equal(request(url,filename,callback,()=>false,()=>webApp,fallback,document),"browser");
  assert.equal(clicked,1);
});

test("download-only DEMO filename is accepted only from the verified TEST grant", () => {
  assert.match(source, /X-EFHC-Backup-Demo/);
  assert.match(source, /demoBuild !== demoGrant/);
  assert.match(source, /demoDatabaseFilename\.test\(grant\.filename\)/);
  assert.match(source, /efhc-database-DEMO-/);
  assert.match(source, /Только проверка скачивания\. Не для восстановления\./);
});
