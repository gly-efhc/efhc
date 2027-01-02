import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("../../../frontend/src/pages/admin/backup.tsx", import.meta.url), "utf8");

test("backup routes use authenticated commands and independently scoped one-use download tickets", () => {
  assert.match(source, /const PATH = "\/admin\/backups"/);
  assert.match(source, /apiRequest<unknown>\(PATH, "GET"/);
  assert.match(source, /apiRequest<unknown>\(PATH \+ "\/jobs", "POST"/);
  assert.match(source, /body: \{ kind, backup_id: id \}/);
  assert.match(source, /allowAdminCommand\(PATH \+ "\/browser-grant", "POST"/);
  assert.match(source, /transportRawRequest\(PATH \+ "\/browser-grant", "POST"/);
  assert.equal((source.match(/idempotencyKey: newBackupIdempotencyKey\(\)/g) ?? []).length, 2);
  assert.match(source, /response.origin !== expectedOrigin \|\| response.pathname !== TICKET_PATH/);
  assert.match(source, /const BROWSER_PATH = "\/api\/backup-delivery\/browser"/);
  assert.match(source, /body: \{ \.\.\.target, browser_origin: expectedApiOrigin\(\) \}/);
  assert.doesNotMatch(source, /download_token|searchParams\.set/);
  assert.match(source, /grant.filename === target.backup_id/);
  assert.match(source, /grant.size_bytes !== expected.size_bytes \|\| grant.sha256 !== expected.sha256/);
  assert.match(source, /isAdminSessionCurrent\(session.current\)/);
  assert.match(source, /beforeSend: stillCurrent/);
  assert.match(source, /tar\\\.gz\\\.enc/);
  assert.doesNotMatch(source, /downloadFile|openTelegramLink|export-download/);
  assert.match(source, /webApp\.openLink\(url.href\)/);
  assert.match(source, /window.open\(url.href, "_blank", "noopener,noreferrer"\)/);
  assert.doesNotMatch(source, /new Blob|createObjectURL|runPreparedDownload|telegram_sent|localStorage/);
});

test("backup view limits polling to a live pending visible job and preserves explicit download intent", () => {
  assert.match(source, /MAX_POLLS = 120/);
  assert.match(source, /!isVisible \|\| loading \|\| pollPaused \|\| !job \|\| !pending\(job\)/);
  assert.match(source, /pollCount.current\+\+ >= MAX_POLLS/);
  assert.match(source, /window.clearTimeout\(timer\)/);
  assert.match(source, /controller.abort\(\)/);
  assert.doesNotMatch(source, /autoDownload|visibilityEpoch/);
  assert.match(source, /onClick=\{\(\) => void download\(\{ backup_id: null, job_id: job.id \}/);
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

test("backup code stays out of the browser URL and external opening requires explicit action", () => {
  const implementation = source.match(/function verifiedBrowserUrl\([^]*?\): URL \{([\s\S]*?)\n\}/);
  assert.ok(implementation);
  const prepare = new Function("responseUrl", "expectedApiOrigin", "TICKET_PATH", "BROWSER_PATH", implementation[1]);
  const origin = "https://example.invalid";
  const ticket = "/api/admin/backups/browser-grant";
  const browser = "/api/backup-delivery/browser";
  const link = prepare(origin + ticket, () => origin, ticket, browser);
  assert.equal(link.href, origin + browser);
  assert.throws(() => prepare(origin + ticket + "?code=bad", () => origin, ticket, browser));
  assert.throws(() => prepare("https://foreign.invalid" + ticket, () => origin, ticket, browser));
  assert.match(source, /CODE_TTL_MS = 600_000/);
  assert.match(source, /setBrowserGrant\(\{ code: grant.ticket, url, expiresAt: requestStarted \+ CODE_TTL_MS \}\)/);
  assert.match(source, /navigator.clipboard.writeText\(browserGrant.code\)/);
  assert.match(source, /onClick=\{openBrowserGrant\}/);
  const launch = source.match(/function openBackupBrowser\([^]*?\): void \{([\s\S]*?)\n\}/);
  assert.ok(launch);
  const open = new Function("url", "isTelegramMiniApp", "getTelegramWebApp", "window", launch[1]);
  let native = 0, browserOpened = 0;
  const webApp = { openLink: url => { assert.equal(url, origin + browser); native++; }};
  const window = { open(url, target, features) { assert.equal(url, origin + browser); assert.equal(target, "_blank"); assert.equal(features, "noopener,noreferrer"); browserOpened++; }};
  open(link, () => true, () => webApp, window);
  assert.equal(native, 1);
  assert.equal(browserOpened, 0);
  assert.throws(() => open(link, () => true, () => ({}), window));
  open(link, () => false, () => webApp, window);
  assert.equal(browserOpened, 1);
});

test("download-only DEMO filename is accepted only from the verified TEST grant", () => {
  assert.match(source, /X-EFHC-Backup-Demo/);
  assert.match(source, /demoBuild !== demoGrant/);
  assert.match(source, /demoDatabaseFilename\.test\(grant\.filename\)/);
  assert.match(source, /efhc-database-DEMO-/);
  assert.match(source, /Только проверка скачивания\. Не для восстановления\./);
});

test("Google Drive is live OWNER scoped and synthetic only under the TEST adapter", () => {
  assert.match(source, /const DRIVE_PATH = PATH \+ "\/google-drive"/);
  assert.match(source, /if \(driveLock.current \|\| !current\(\) \|\| !visible\(\)\) return/);
  assert.match(source, /confirmation_id: confirmation/);
  assert.match(source, /headers.get\("X-EFHC-Backup-Demo"\) === "1"/);
  assert.match(source, /url.host !== "accounts.google.com"/);
  assert.match(source, /onClick=\{openDriveAuthorization\}/);
  assert.match(source, /Реального подключения и переноса данных нет/);
  assert.match(source, /Всего сохранено/);
  assert.match(source, /Удалённые вручную копии повторно не создаются/);
  assert.doesNotMatch(source, /refresh_token|client_secret|localStorage/);
  const adapter = readFileSync(new URL("../../../environments/test/demo_backend/backup_drive_demo.py", import.meta.url), "utf8");
  assert.match(adapter, /BackupDriveWorker/);
  assert.doesNotMatch(adapter, /GoogleDriveProvider|HTTPSConnection/);
});
