import React, { useContext, useEffect, useRef, useState } from "react";
import { z } from "zod";

import { LayoutContext } from "../../components/Layout";
import { AdminPage } from "../../components/admin/AdminPage";
import { Button } from "../../components/ui/Button";
import { transportRawRequest } from "../../data/transport";
import { apiRequest } from "../../lib/api";
import { allowAdminCommand, captureAdminSession, isAdminSessionCurrent, subscribeAdminView } from "../../lib/adminViewState";
import { getTelegramWebApp, isTelegramMiniApp } from "../../lib/telegram";

const PATH = "/admin/backups";
const TICKET_PATH = "/api/admin/backups/browser-grant";
const BROWSER_PATH = "/api/backup-delivery/browser";
const DRIVE_PATH = PATH + "/google-drive";
const CODE_TTL_MS = 600_000;
const MAX_GENERATIONS = 10;
const POLL_DELAY = 5000;
const MAX_POLLS = 120;
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const fullFilename = /^efhc-recovery-\d{8}T\d{6}Z-[a-zA-Z0-9]+\.tar\.gz\.enc$/;
const demoDatabaseFilename = /^efhc-database-DEMO-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\.tar\.gz\.enc$/;
const databaseFilename = /^efhc-database-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\.tar\.gz\.enc$/;

const backupId = z.string().max(100).regex(fullFilename);
const bytes = z.number().int().positive().max(Number.MAX_SAFE_INTEGER);
const checksum = z.string().regex(/^[0-9a-f]{64}$/);
const generationSchema = z.object({
  id: backupId,
  created_at: z.string().refine(value => Number.isFinite(Date.parse(value))),
  size_bytes: bytes,
  sha256: checksum,
});
const jobSchema = z.object({
  id: z.string().regex(uuidPattern),
  state: z.enum(["queued", "running", "ready", "failed"]),
  kind: z.enum(["full", "database"]),
  backup_id: backupId.nullable(),
  size_bytes: bytes.nullable(),
  sha256: checksum.nullable(),
  error_code: z.string().nullable(),
  filename: z.string().nullable(),
});
const listSchema = z.object({
  available: z.boolean(),
  items: z.array(generationSchema).max(MAX_GENERATIONS),
  active_job: jobSchema.nullable(),
});
const ticketSchema = z.object({
  ticket: z.string().regex(/^[A-Za-z0-9_-]{43}$/),
  filename: z.string(),
  size_bytes: bytes,
  sha256: checksum,
});
const driveSchema = z.object({
  state: z.enum(["not_configured", "unavailable", "disconnected", "authorizing", "awaiting_confirmation", "connected", "quota_full", "reauthorize", "revocation_required"]),
  account: z.string().max(320).nullable(),
  saved_copies: z.number().int().nonnegative(),
  pending_copies: z.number().int().nonnegative(),
  queued_local_copies: z.number().int().nonnegative(),
  state_capacity_bytes: z.number().int().nonnegative(),
  state_used_bytes: z.number().int().nonnegative(),
  confirmation_id: z.string().regex(/^[A-Za-z0-9_-]{43}$/).nullable(),
  last_sha256: checksum.nullable(),
  last_upload_at: z.string().refine(value => Number.isFinite(Date.parse(value))).nullable(),
  quota_limit_bytes: z.string().regex(/^[0-9]{1,30}$/).nullable(),
  quota_used_bytes: z.string().regex(/^[0-9]{1,30}$/).nullable(),
  quota_checked_at: z.string().refine(value => Number.isFinite(Date.parse(value))).nullable(),
  error_code: z.string().nullable(),
  worker_error_code: z.string().nullable(),
  upload_in_progress: z.boolean(),
});
const driveAuthorizationSchema = z.object({ authorization_url: z.string().max(4096).nullable() });
type DriveStatus = z.infer<typeof driveSchema>;
type Generation = z.infer<typeof generationSchema>;
type Job = z.infer<typeof jobSchema>;
type BackupList = z.infer<typeof listSchema>;
type AdminSession = ReturnType<typeof captureAdminSession>;
type DownloadTarget = { backup_id: string; job_id: null } | { backup_id: null; job_id: string };

function newBackupIdempotencyKey(): string {
  const secure = globalThis.crypto;
  if (!secure) throw new Error("BACKUP_SECURE_RANDOM_UNAVAILABLE");
  if (typeof secure.randomUUID === "function") {
    const key = secure.randomUUID();
    if (uuidPattern.test(key)) return key;
    throw new Error("BACKUP_SECURE_RANDOM_UNAVAILABLE");
  }
  if (typeof secure.getRandomValues !== "function") {
    throw new Error("BACKUP_SECURE_RANDOM_UNAVAILABLE");
  }
  const random = secure.getRandomValues(new Uint8Array(16));
  random[6] = (random[6] & 0x0f) | 0x40;
  random[8] = (random[8] & 0x3f) | 0x80;
  const hex = Array.from(random, value => value.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16),
    hex.slice(16, 20), hex.slice(20)].join("-");
}

function pending(job: Job | null): boolean {
  return job?.state === "queued" || job?.state === "running";
}

function visible(): boolean {
  return document.visibilityState !== "hidden";
}

function sizeLabel(value: number): string {
  if (value < 1024) return value + " Б";
  if (value < 1024 ** 2) return (value / 1024).toFixed(1) + " КБ";
  if (value < 1024 ** 3) return (value / 1024 ** 2).toFixed(1) + " МБ";
  return (value / 1024 ** 3).toFixed(2) + " ГБ";
}

function expectedApiOrigin(): string {
  if (process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE !== "demo_backend") {
    return window.location.origin;
  }
  const configured = new URL(process.env.NEXT_PUBLIC_EFHC_BACKEND_API_ORIGIN ||
    process.env.NEXT_PUBLIC_EFHC_DEMO_API_ORIGIN || "");
  if (configured.protocol !== "https:" || !configured.hostname ||
      configured.username || configured.password || configured.search || configured.hash ||
      configured.pathname !== "/") {
    throw new Error("BACKUP_INVALID_API_ORIGIN");
  }
  return configured.origin;
}

function verifiedBrowserUrl(responseUrl: string): URL {
  const expectedOrigin = expectedApiOrigin();
  const response = new URL(responseUrl);
  if (response.origin !== expectedOrigin || response.pathname !== TICKET_PATH ||
      response.username || response.password || response.hash || response.search ||
      (response.protocol !== "https:" && !(response.protocol === "http:" &&
        ["localhost", "127.0.0.1"].includes(response.hostname)))) {
    throw new Error("BACKUP_INVALID_RESPONSE_ORIGIN");
  }
  return new URL(BROWSER_PATH, expectedOrigin);
}

function openBackupBrowser(url: URL): void {
  if (isTelegramMiniApp()) {
    const webApp = getTelegramWebApp();
    if (typeof webApp?.openLink !== "function") throw new Error("BACKUP_BROWSER_UNAVAILABLE");
    webApp.openLink(url.href);
    return;
  }
  window.open(url.href, "_blank", "noopener,noreferrer");
}

export default function AdminBackupPage() {
  const { isAdmin } = useContext(LayoutContext);
  const [data, setData] = useState<BackupList | null>(null);
  const driveDemoBuild = process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE === "demo_backend";
  const [driveStatus, setDriveStatus] = useState<DriveStatus | null>(null);
  const [driveUrl, setDriveUrl] = useState<URL | null>(null);
  const driveUrlRef = useRef<URL | null>(null);
  const [driveBusy, setDriveBusy] = useState(false);
  const [driveError, setDriveError] = useState(false);
  const driveLock = useRef(false);
  const [job, setJob] = useState<Job | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [browserGrant, setBrowserGrant] = useState<{ code: string; url: URL; expiresAt: number } | null>(null);
  const [pollPaused, setPollPaused] = useState(false);
  const [isVisible, setIsVisible] = useState(true);
  const lifecycle = useRef<AbortController | null>(null);
  const session = useRef<AdminSession>(null);
  const loadLock = useRef(false);
  const actionLock = useRef(false);
  const pollCount = useRef(0);
  const completedJob = useRef<string | null>(null);

  function current(): boolean {
    return Boolean(lifecycle.current && !lifecycle.current.signal.aborted &&
      session.current && session.current.expiresAt > Date.now() &&
      isAdminSessionCurrent(session.current));
  }

  async function updateDrive(action?: "start" | "confirm" | "disconnect"): Promise<void> {
    if (driveLock.current || !current() || !visible()) return;
    const controller = lifecycle.current;
    const stillCurrent = () => lifecycle.current === controller && current() && visible();
    const confirmation = driveStatus?.confirmation_id;
    if (action === "confirm" && !confirmation) return;
    driveLock.current = true;
    setDriveBusy(true);
    setDriveError(false);
    let verified = false;
    const opts = {
      signal: controller?.signal, beforeSend: stillCurrent,
      onResponseHeaders: (headers: Headers) => {
        verified = (headers.get("X-EFHC-Backup-Demo") === "1") === driveDemoBuild;
      },
    };
    try {
      if (action === "start") {
        const start = driveAuthorizationSchema.parse(await apiRequest<unknown>(DRIVE_PATH + "/start", "POST", opts));
        if (!verified) throw new Error("DRIVE_SCOPE_INVALID");
        if (!stillCurrent()) return;
        if (driveDemoBuild !== (start.authorization_url === null)) throw new Error("DRIVE_SCOPE_INVALID");
        if (start.authorization_url) {
          const url = new URL(start.authorization_url);
          if (url.protocol !== "https:" || url.host !== "accounts.google.com" || url.username ||
              url.password || url.hash || url.pathname !== "/o/oauth2/v2/auth") throw new Error("DRIVE_AUTHORIZATION_INVALID");
          setDriveUrl(url);
          driveUrlRef.current = url;
        }
      } else if (action) {
        const result = driveSchema.parse(await apiRequest<unknown>(DRIVE_PATH + "/" + action, "POST", {
          ...opts, ...(action === "confirm" ? { body: { confirmation_id: confirmation } } : {}),
        }));
        if (!verified) throw new Error("DRIVE_SCOPE_INVALID");
        if (stillCurrent()) {
          setDriveStatus(result);
          setDriveUrl(null);
          driveUrlRef.current = null;
        }
        return;
      }
      verified = false;
      const result = driveSchema.parse(await apiRequest<unknown>(DRIVE_PATH, "GET", opts));
      if (!verified) throw new Error("DRIVE_SCOPE_INVALID");
      if (stillCurrent()) {
        setDriveStatus(result);
        if (result.state !== "authorizing") {
          setDriveUrl(null);
          driveUrlRef.current = null;
        }
      }
    } catch {
      if (stillCurrent()) {
        setDriveStatus(null);
        setDriveError(true);
      }
    } finally {
      if (lifecycle.current === controller && current()) {
        driveLock.current = false;
        setDriveBusy(false);
      }
    }
  }

  function openDriveAuthorization(): void {
    if (!driveUrl || !current() || !visible()) return;
    try { openBackupBrowser(driveUrl); }
    catch { setDriveError(true); }
  }

  async function load(resetPolling = true): Promise<void> {
    if (loadLock.current || !current()) return;
    loadLock.current = true;
    const controller = lifecycle.current;
    const stillCurrent = () => lifecycle.current === controller && current();
    setLoading(true);
    setError(null);
    if (resetPolling) void updateDrive();
    try {
      const result = listSchema.parse(await apiRequest<unknown>(PATH, "GET", {
        signal: controller?.signal, beforeSend: stillCurrent,
      }));
      if (!stillCurrent()) return;
      setData(result);
      if (resetPolling) {
        pollCount.current = 0;
        setPollPaused(false);
      }
      if (result.active_job) {
        const active = result.active_job;
        setJob(previous => previous?.id === active.id && previous.state === active.state
          ? previous : active);
      }
      // A known job can have completed between the list and status requests.
      // Keep its ID so the existing scoped poll can obtain the final state.
    } catch {
      if (stillCurrent()) {
        setData(null);
        setError("Не удалось получить данные бэкапов. Обновите раздел.");
      }
    } finally {
      if (stillCurrent()) {
        loadLock.current = false;
        setLoading(false);
      }
    }
  }

  useEffect(() => {
    if (!isAdmin) {
      setDriveStatus(null);
      setDriveUrl(null);
      driveUrlRef.current = null;
      setDriveBusy(false);
      setDriveError(false);
      setData(null);
      setJob(null);
      setBrowserGrant(null);
      setBusy(false);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    lifecycle.current = controller;
    session.current = captureAdminSession();
    loadLock.current = false;
    actionLock.current = false;
    driveLock.current = false;
    setDriveStatus(null);
      setDriveUrl(null);
      driveUrlRef.current = null;
    setDriveBusy(false);
    setDriveError(false);
    setBrowserGrant(null);
    completedJob.current = null;
    pollCount.current = 0;
    const invalidate = () => {
      if (current()) return;
      controller.abort();
      setDriveStatus(null);
      setDriveUrl(null);
      driveUrlRef.current = null;
      setDriveBusy(false);
      setDriveError(false);
      setBrowserGrant(null);
      setData(null);
      setJob(null);
      setLoading(false);
      setBusy(false);
    };
    function visibilityChanged() {
      setIsVisible(visible());
      if (visible() && driveUrlRef.current) void updateDrive();
    }
    visibilityChanged();
    document.addEventListener("visibilitychange", visibilityChanged);
    const unsubscribe = subscribeAdminView(invalidate);
    void load();
    return () => {
      controller.abort();
      lifecycle.current = null;
      unsubscribe();
      document.removeEventListener("visibilitychange", visibilityChanged);
    };
  }, [isAdmin]);

  useEffect(() => {
    if (!browserGrant) return;
    const timer = window.setTimeout(() => setBrowserGrant(null),
      Math.max(0, browserGrant.expiresAt - Date.now()));
    return () => window.clearTimeout(timer);
  }, [browserGrant]);

  async function copyBrowserCode(): Promise<void> {
    if (!browserGrant || !current() || Date.now() >= browserGrant.expiresAt) return;
    try {
      await navigator.clipboard.writeText(browserGrant.code);
      if (current()) setNotice("Код скопирован. Откройте браузер и вставьте его.");
    } catch {
      if (current()) setNotice("Выделите и скопируйте код вручную.");
    }
  }

  function openBrowserGrant(): void {
    if (!browserGrant || !current() || Date.now() >= browserGrant.expiresAt) return;
    try { openBackupBrowser(browserGrant.url); }
    catch { setError("Откройте браузер по указанному адресу."); }
  }

  async function download(target: DownloadTarget, expected: { size_bytes: number; sha256: string }): Promise<void> {
    if (actionLock.current || !current() || !visible()) return;
    actionLock.current = true;
    const controller = lifecycle.current;
    const stillCurrent = () => lifecycle.current === controller && current() && visible();
    setBusy(true);
    setError(null);
    setNotice(null);
    setBrowserGrant(null);
    try {
      // Raw transport exposes the actual response origin. Preserve the same
      // live Admin revalidation guard as normal authenticated commands.
      const allowed = await allowAdminCommand(PATH + "/browser-grant", "POST",
        () => apiRequest("/admin/access", "GET"));
      if (!allowed || !stillCurrent()) return;
      const requestStarted = Date.now();
      const response = await transportRawRequest(PATH + "/browser-grant", "POST", {
        headers: { "Content-Type": "application/json" },
        body: { ...target, browser_origin: expectedApiOrigin() },
        idempotencyKey: newBackupIdempotencyKey(),
        beforeSend: stillCurrent,
        signal: controller?.signal,
      });
      if (!stillCurrent()) return;
      if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) {
        throw new Error("BACKUP_DOWNLOAD_UNAVAILABLE");
      }
      const grant = ticketSchema.parse(await response.json());
      const demoBuild = process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE === "demo_backend";
      const demoGrant = response.headers.get("X-EFHC-Backup-Demo") === "1";
      if (demoBuild !== demoGrant) throw new Error("BACKUP_DOWNLOAD_SCOPE_UNPROVEN");
      const validName = target.backup_id
        ? fullFilename.test(grant.filename) && grant.filename === target.backup_id
        : demoGrant
          ? demoDatabaseFilename.test(grant.filename) && grant.filename === "efhc-database-DEMO-" + target.job_id + ".tar.gz.enc"
          : databaseFilename.test(grant.filename) && grant.filename === "efhc-database-" + target.job_id + ".tar.gz.enc";
      if (!validName || grant.size_bytes !== expected.size_bytes || grant.sha256 !== expected.sha256) {
        throw new Error("BACKUP_DOWNLOAD_SCOPE_UNPROVEN");
      }
      const url = verifiedBrowserUrl(response.url);
      if (!stillCurrent()) return;
      setBrowserGrant({ code: grant.ticket, url, expiresAt: requestStarted + CODE_TTL_MS });
      setNotice("Код готов. Скопируйте его и откройте браузер.");
    } catch {
      if (stillCurrent()) {
        setNotice(null);
        setError("Не удалось начать скачивание. Повторите действие.");
      }
    } finally {
      if (lifecycle.current === controller && current()) {
        actionLock.current = false;
        setBusy(false);
      }
    }
  }

  async function createJob(kind: "full" | "database", id: string | null): Promise<void> {
    if (actionLock.current || loading || !data?.available || pending(job) || !current() || !visible()) return;
    actionLock.current = true;
    const controller = lifecycle.current;
    const stillCurrent = () => lifecycle.current === controller && current();
    setBusy(true);
    setNotice(null);
    setError(null);
    setBrowserGrant(null);
    try {
      const result = jobSchema.parse(await apiRequest<unknown>(PATH + "/jobs", "POST", {
        body: { kind, backup_id: id },
        idempotencyKey: newBackupIdempotencyKey(),
        beforeSend: () => stillCurrent() && visible(),
        signal: controller?.signal,
      }));
      if (!stillCurrent()) return;
      if (result.kind !== kind || (kind === "database" && result.backup_id !== id)) {
        throw new Error("BACKUP_JOB_SCOPE_UNPROVEN");
      }
      pollCount.current = 0;
      setPollPaused(false);
      setJob(result);
    } catch {
      if (stillCurrent()) {
        setData(null);
        setError("Не удалось подтвердить создание бэкапа. Обновите раздел.");
      }
    } finally {
      if (stillCurrent()) {
        actionLock.current = false;
        setBusy(false);
      }
    }
  }

  useEffect(() => {
    if (!isAdmin || !isVisible || loading || pollPaused || !job || !pending(job)) return;
    const controller = new AbortController();
    const parent = lifecycle.current;
    const stillCurrent = () => lifecycle.current === parent && current() && visible() && !controller.signal.aborted;
    const timer = window.setTimeout(async () => {
      if (!stillCurrent()) return;
      if (pollCount.current++ >= MAX_POLLS) {
        setPollPaused(true);
        return;
      }
      try {
        const next = jobSchema.parse(await apiRequest<unknown>(PATH + "/jobs/" + job.id, "GET", {
          signal: controller.signal, beforeSend: stillCurrent,
        }));
        if (!stillCurrent()) return;
        if (next.id !== job.id || next.kind !== job.kind || (job.kind === "database" && next.backup_id !== job.backup_id)) {
          throw new Error("BACKUP_JOB_SCOPE_UNPROVEN");
        }
        setJob(next);
      } catch {
        if (stillCurrent()) {
          setPollPaused(true);
          setError("Статус операции не подтверждён. Обновите раздел.");
        }
      }
    }, POLL_DELAY);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [isAdmin, isVisible, job, loading, pollPaused]);

  useEffect(() => {
    if (!job || !current() || pending(job) || completedJob.current === job.id) return;
    completedJob.current = job.id;
    if (job.state === "failed") {
      setError("Бэкап не создан. Проверьте состояние сервера.");
      return;
    }
    if (job.kind === "full") {
      void load(false);
      return;
    }
  }, [job]);

  const totalBytes = data?.items.reduce((total, item) => total + item.size_bytes, 0);
  const unavailable = !data?.available;
  const blocked = unavailable || loading || busy || pending(job);
  const readyDatabase = job?.kind === "database" && job.state === "ready" &&
    job.size_bytes !== null && job.sha256 !== null;
  function downloadGeneration(item: Generation) {
    void download({ backup_id: item.id, job_id: null }, item);
  }

  return (
    <AdminPage title="Бэкап" compactNavigation backHref="/admin"
      refreshBankSnapshot={false} onRefresh={() => load()} refreshBusy={loading || busy}>
      <section className="efhc-admin-section-card grid gap-3 min-w-0" data-admin-primitive="section">
        <div className="flex justify-between items-center gap-2">
          <h2>Резервные копии</h2>
          <span>{data?.available ? data.items.length + " / " + MAX_GENERATIONS : "— / " + MAX_GENERATIONS}</span>
        </div>
        <div className="flex justify-between items-center gap-2">
          <span>Общий размер</span>
          <span>{data?.available && totalBytes !== undefined && Number.isSafeInteger(totalBytes)
            ? sizeLabel(totalBytes) : "—"}</span>
        </div>
        {process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE === "demo_backend"
          ? <p data-admin-feedback="notice" role="status">DEMO · Только проверка скачивания. Не для восстановления.</p>
          : <p className="efhc-text-muted">Автоматические и ручные полные бэкапы. Хранятся последние 10 поколений.</p>}
        <Button variant="secondary" className="w-full" disabled={blocked} onClick={() => void createJob("full", null)}>
          Создать бэкап
        </Button>
        {loading ? <p role="status">Обновление…</p> : null}
        {data && !data.available ? <div data-admin-feedback="notice" role="status">Резервное копирование недоступно в этой среде.</div> : null}
        {job && pending(job) ? <div data-admin-feedback="notice" role="status">
          {job.kind === "full" ? "Полный бэкап" : "Подготовка базы данных"}: {job.state === "queued" ? "в очереди" : "в работе"}.
          {pollPaused ? " Обновите раздел для проверки статуса." : ""}
        </div> : null}
        {readyDatabase && job && job.size_bytes && job.sha256 ? <div className="grid gap-2">
          <p>База данных подготовлена · {sizeLabel(job.size_bytes)}</p>
          <p className="text-xs break-all efhc-text-muted">SHA-256: {job.sha256}</p>
          <Button variant="secondary" className="w-full" disabled={blocked}
            onClick={() => void download({ backup_id: null, job_id: job.id }, {
              size_bytes: job.size_bytes!, sha256: job.sha256!,
            })}>Скачать подготовленную БД</Button>
        </div> : null}
        {browserGrant ? <div className="grid gap-2 min-w-0">
          <label htmlFor="backup-browser-code">Одноразовый код загрузки · 10 минут</label>
          <input id="backup-browser-code" value={browserGrant.code} readOnly type="text"
            autoComplete="off" spellCheck={false}
            className="w-full min-w-0 rounded-xl border border-[color:var(--tg-section-separator-color)] bg-[color:var(--tg-secondary-bg-color)] px-3 py-2 text-sm text-[color:var(--tg-text-color)]"
            onFocus={event => event.currentTarget.select()} />
          <Button variant="secondary" className="w-full" onClick={() => void copyBrowserCode()}>Копировать код</Button>
          <Button variant="secondary" className="w-full" onClick={openBrowserGrant}>Открыть в браузере</Button>
          <p className="text-xs break-all efhc-text-muted">{browserGrant.url.href}</p>
          <p className="efhc-text-muted">Вставьте код на открытой странице и скачайте зашифрованный файл. При прерывании создайте новый код.</p>
        </div> : null}
        {notice ? <div data-admin-feedback="notice" role="status">{notice}</div> : null}
        {error ? <div data-admin-feedback="error" role="alert">{error}</div> : null}
      </section>
      {isAdmin ? <section className="efhc-admin-section-card grid gap-3 min-w-0" data-admin-primitive="section" data-backup-drive="true">
        <h2>Google Drive</h2>
        {driveDemoBuild ? <p data-admin-feedback="notice" role="status">DEMO · Имитация Google Drive. Реального подключения и переноса данных нет.</p> : null}
        {driveBusy ? <p role="status">Обновление…</p> : null}
        {driveError ? <p data-admin-feedback="error" role="alert">Не удалось подтвердить состояние Google Drive. Обновите раздел.</p> : null}
        {driveStatus?.state === "not_configured" ? <p className="efhc-text-muted">Сервис Google Drive ещё не настроен на сервере.</p> : null}
        {driveStatus?.state === "unavailable" ? <p data-admin-feedback="error" role="alert">Сервис Google Drive недоступен.</p> : null}
        {driveStatus?.state === "disconnected" || driveStatus?.state === "reauthorize" ? <Button variant="secondary" className="w-full" disabled={driveBusy}
          onClick={() => void updateDrive("start")}>Авторизовать Google Drive{driveDemoBuild ? " · DEMO" : ""}</Button> : null}
        {driveStatus?.state === "authorizing" ? <>
          {driveUrl ? <Button variant="secondary" className="w-full" disabled={driveBusy} onClick={openDriveAuthorization}>Открыть Google в браузере</Button> : null}
          <p className="efhc-text-muted">После входа в Google вернитесь в EFHC и обновите раздел.</p>
          <Button variant="secondary" className="w-full" disabled={driveBusy} onClick={() => void updateDrive("disconnect")}>Отменить</Button>
        </> : null}
        {driveStatus?.state === "awaiting_confirmation" ? <>
          <p className="break-all">Подтвердите аккаунт: {driveStatus.account}</p>
          <p className="efhc-text-muted">В этот аккаунт будет отправлена последняя проверенная зашифрованная копия и все следующие полные бэкапы.</p>
          <Button variant="secondary" className="w-full" disabled={driveBusy || !driveStatus.confirmation_id}
            onClick={() => void updateDrive("confirm")}>Подтвердить аккаунт</Button>
          <Button variant="secondary" className="w-full" disabled={driveBusy}
            onClick={() => void updateDrive("disconnect")}>Отменить</Button>
        </> : null}
        {driveStatus?.state === "connected" || driveStatus?.state === "quota_full" || driveStatus?.state === "revocation_required" ? <>
          <p className="break-all">{driveStatus.account ?? "—"}</p>
          <p role="status">{driveStatus.state === "quota_full" ? "Место закончилось. Копии сохранены." :
            driveStatus.state === "revocation_required" ? "Требуется завершить отключение." :
            driveStatus.upload_in_progress ? "Сохранение копии…" : "Подключено"}</p>
          <Button variant="secondary" className="w-full" disabled={driveBusy}
            onClick={() => void updateDrive("disconnect")}>Отключить Google Drive</Button>
        </> : null}
        {driveStatus && !["not_configured", "unavailable"].includes(driveStatus.state) ? <div className="grid gap-2 min-w-0">
          <div className="flex justify-between gap-2"><span>Всего сохранено</span><span>{driveStatus.saved_copies}</span></div>
          <p className="efhc-text-muted">Исторический счётчик. Удалённые вручную копии повторно не создаются.</p>
          <div className="flex justify-between gap-2"><span>Ожидают сохранения</span><span>{driveStatus.queued_local_copies || driveStatus.pending_copies}</span></div>
          {driveStatus.last_upload_at ? <p>Последняя проверенная копия: {new Date(driveStatus.last_upload_at).toLocaleString("ru-RU")}</p> : null}
          {driveStatus.last_sha256 ? <p className="text-xs break-all efhc-text-muted">SHA-256: {driveStatus.last_sha256}</p> : null}
          {driveStatus.quota_used_bytes ? <p>Хранилище Google: {driveStatus.quota_used_bytes} Б / {driveStatus.quota_limit_bytes ? driveStatus.quota_limit_bytes + " Б" : "—"}</p> : null}
          {driveStatus.quota_checked_at ? <p className="efhc-text-muted">Проверка хранилища: {new Date(driveStatus.quota_checked_at).toLocaleString("ru-RU")}</p> : null}
          {[driveStatus.error_code, driveStatus.worker_error_code].includes("DRIVE_STATE_CAPACITY") ?
            <p data-admin-feedback="error" role="alert">Хранилище истории копий заполнено. Требуется обслуживание сервера. Локальные бэкапы продолжаются.</p> :
            driveStatus.worker_error_code === "DRIVE_PREVIOUS_SPOOL_FAILURE" ?
              <p data-admin-feedback="error" role="alert">Одна из копий не была поставлена в очередь Google Drive. Локальные бэкапы продолжаются; требуется проверка сервера.</p> :
              driveStatus.error_code || driveStatus.worker_error_code ? <p data-admin-feedback="error" role="alert">Сохранение не подтверждено. Локальные бэкапы продолжаются; проверьте подключение и свободное место.</p> : null}
          <p className="efhc-text-muted">Все копии в Google Drive сохраняются до ручного удаления. Последние 10 локальных копий отдельно.</p>
        </div> : null}
      </section> : null}
      {data?.available ? <section className="grid gap-3 min-w-0" data-admin-primitive="section">
        <h2>История</h2>
        {data.items.length === 0 ? <p className="efhc-text-muted">Сохранённых бэкапов пока нет.</p> : null}
        {data.items.map(item => (
          <article key={item.id} className="efhc-admin-section-card grid gap-3 min-w-0" data-admin-primitive="section">
            <div className="flex flex-wrap justify-between gap-2">
              <span>{new Date(item.created_at).toLocaleString("ru-RU")}</span>
              <span>{sizeLabel(item.size_bytes)}</span>
            </div>
            <p className="text-xs break-all efhc-text-muted">SHA-256: {item.sha256}</p>
            <div className="grid grid-cols-2 gap-2">
              <Button variant="secondary" className="w-full min-w-0" disabled={blocked}
                onClick={() => downloadGeneration(item)}>Скачать полный</Button>
              <Button variant="secondary" className="w-full min-w-0" disabled={blocked}
                onClick={() => void createJob("database", item.id)}>Скачать БД</Button>
            </div>
          </article>
        ))}
      </section> : null}
    </AdminPage>
  );
}
