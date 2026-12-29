import styles from "../../styles/admin-panel-card.module.css";
import { AdminThemedSelect } from "../../components/admin/AdminThemedSelect";
import React, { FormEvent, useEffect, useRef, useState } from "react";
import { AdminDecimalText } from "../../components/admin/AdminDecimalText";
import { adminGlobalIdValue } from "../../lib/adminGlobalIdDisplay";
import type { GlobalId } from "../../types/identity";
import { AdminPage } from "../../components/admin/AdminPage";
import { AdminPanelsObligationsRuntime } from "../../components/admin/AdminPanelsObligationsRuntime";
import { AdminSectionCard } from "../../components/admin/AdminSectionCard";
import { Button } from "../../components/ui/Button";
import { Modal } from "../../components/ui/Modal";
import { useT } from "../../hooks/useT";
import {
  ADMIN_PANELS_PANEL_ID_ACTIVATE_PATH,
  ADMIN_PANELS_PANEL_ID_DEACTIVATE_PATH,
  ADMIN_PANELS_PANEL_ID_PATH,
  ADMIN_PANELS_PATH,
} from "../../lib/api/generated/adminSeams";
import { adminSafeLoadError, adminUiErrorMessage } from "../../lib/adminError";
import { format8 } from "../../lib/format";
import { newIdempotencyKey } from "../../lib/idempotency";
import { useAdminPageGlobalIdSelection } from "../../hooks/admin/useAdminPageGlobalIdSelection";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { useAdminLogExport } from "../../queries/useAdminLogExport";
import { adminLinkedRequest } from "../../services/adminLinked.service";
import { supportsPanelLifecycleReason } from "../../services/adminPanels.service";
import {
  type AdminLogExportFormat,
  type AdminLogExportRows,
} from "../../services/adminLogExport.service";
import type { DbId } from "../../types/db-id";

type PanelMeta = {
  protectively_voided?: boolean | null;
};

type PanelItem = {
  id: DbId;
  public_id: string;
  global_id: GlobalId;
  is_active: boolean;
  state?: string | null;
  meta?: PanelMeta | null;
  protectively_voided?: boolean | null;
  protective_lifecycle_allowed?: boolean;
  protectively_voided_at?: string | null;
  lifecycle_reason_supported?: boolean;
  created_at?: string | null;
  activated_at?: string | null;
  expires_at?: string | null;
  archived_at?: string | null;
  remaining_seconds?: number | null;
  base_gen_per_sec?: string | null;
  generated_kwh: string;
};

type PanelsOut = { ok?: boolean; items?: PanelItem[]; item?: PanelItem; next_cursor?: string | null };

type SearchKind = "global" | "panel";
type SearchContour = "operational" | "dead";

function pad2(value: number): string {
  return value < 10 ? `0${value}` : String(value);
}

function formatUtcMinute(iso: string | null | undefined): string {
  if (!iso) return "—";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return "—";
  const date = new Date(ms);
  return `${pad2(date.getUTCDate())}.${pad2(date.getUTCMonth() + 1)}.${date.getUTCFullYear()} ${pad2(date.getUTCHours())}:${pad2(date.getUTCMinutes())} UTC`;
}

function panelPublicId(panel: PanelItem): string {
  if (typeof panel.public_id === "string" && /^PNL-(?!00000000$)[0-9]{8}$/.test(panel.public_id)) {
    return panel.public_id;
  }
  return "Не удалось загрузить панели.";
}

function formatRemaining(seconds: number | null | undefined): string {
  const safe = Math.max(0, Math.floor(Number(seconds || 0)));
  const days = Math.floor(safe / 86400);
  const hours = Math.floor((safe % 86400) / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  return `${days}д ${hours}ч ${minutes}м`;
}

function parseSearch(raw: string): { kind: SearchKind; value: string } | null {
  const value = raw.trim();
  if (!value) return null;
  if (/^PNL-(?!00000000$)[0-9]{8}$/.test(value)) {
    return { kind: "panel", value };
  }
  if (/^\d{10}$/.test(value)) return { kind: "global", value };
  if (/^\d+$/.test(value)) return { kind: "panel", value };
  return null;
}

function isProtectivelyVoided(panel: PanelItem): boolean {
  return panel.protectively_voided === true || panel.meta?.protectively_voided === true;
}

function AdminPanelCard(props: {
  panel: PanelItem;
  busy: boolean;
  onDeactivate: (panel: PanelItem) => void;
  onReactivate: (panel: PanelItem) => void;
}) {
  const panel = props.panel;
  const publicLabel = panelPublicId(panel);
  const dead = isProtectivelyVoided(panel);
  const active = panel.is_active && !dead;
  const lifecycleAllowed = panel.protective_lifecycle_allowed === true;
  const activatedIso = panel.activated_at ?? panel.created_at ?? null;
  const deactivatedIso = dead
    ? panel.protectively_voided_at ?? panel.archived_at ?? null
    : panel.archived_at ?? panel.expires_at ?? null;
  return (
    <article
      className={`${styles.tile} efhc-admin-panel-row-v188 efhc-admin-panel-search-card-v170 ${dead ? "efhc-admin-panel-dead-v183" : ""}`}
      data-admin-panel-search-card={String(panel.id)}
      data-panel-card={dead ? "dead" : active ? "active" : "archive"}
      data-panel-protective-deactivation="owner-contract-v1"
    >
      <div className={styles.head} data-panel-card-field="panel-id">
        <div className="min-w-0">
          <strong className={`${styles.identity} tabular-nums`} data-notification={publicLabel !== panel.public_id || undefined}>{publicLabel}</strong>
          <span className={styles.caption}>Global ID {adminGlobalIdValue(panel.global_id)}</span>
        </div>
        {dead ? (
          <span className="efhc-admin-panel-dead-status-v183" data-panel-state="dead">Мёртвая</span>
        ) : (
          <span
            className="efhc-panel-activ-status"
            data-status="activ"
            data-active={active ? "true" : "false"}
            data-i18n-fixed-token="Activ"
            aria-label={`Activ ${active ? "ON" : "OFF"}`}
          >
            Activ
          </span>
        )}
      </div>

      <div className={styles.group} data-panel-card-field="date-range">
        <div className={styles.metric} data-panel-card-field="activated-at">
          <span className={styles.caption}>Активация</span>
          <strong className="tabular-nums">{formatUtcMinute(activatedIso)}</strong>
        </div>
        <div className={styles.metric} data-panel-card-field="deactivated-at">
          <span className={styles.caption}>{dead ? "Защитно деактивирована" : "Деактивация / срок"}</span>
          <strong className="tabular-nums">{formatUtcMinute(deactivatedIso)}</strong>
        </div>
      </div>
      <div className={styles.group} data-panel-card-contract="date-countdown">
        <div className={styles.metric} data-panel-card-field="generated-kwh">
          <span className={styles.caption}>Сгенерировано</span>
          <strong className="tabular-nums"><AdminDecimalText value={format8(panel.generated_kwh)} /> kWh</strong>
        </div>
        <div className={styles.metric} data-panel-card-field="remaining-countdown">
          <span className={styles.caption}>Осталось</span>
          <strong className="efhc-panel-countdown-live tabular-nums">
            {active ? formatRemaining(panel.remaining_seconds) : formatRemaining(0)}
          </strong>
        </div>
      </div>


      {lifecycleAllowed && (active || dead) ? <div className="efhc-admin-panel-search-card-v170_action">
        {active ? (
          <Button variant="secondary" className="efhc-admin-panel-deactivate-v170" disabled={props.busy || publicLabel !== panel.public_id} onClick={() => props.onDeactivate(panel)}>
            {props.busy ? "Деактивация…" : "Защитно деактивировать"}
          </Button>
        ) : (
          <Button variant="secondary" className="efhc-admin-panel-reactivate-v183" disabled={props.busy || publicLabel !== panel.public_id} onClick={() => props.onReactivate(panel)}>
            {props.busy ? "Активация…" : "Повторно активировать"}
          </Button>
        )}
      </div> : null}
    </article>
  );
}

export default function AdminPanelsPage() {
  const adminApiRequest = useAdminLinkedTransport();
  const adminLogExport = useAdminLogExport();
  const { selectedGlobalId, restored, rememberGlobalId, clearGlobalId } = useAdminPageGlobalIdSelection("panels");
  const t = useT();
  const [searchTerm, setSearchTerm] = useState("");
  const [searchContour, setSearchContour] = useState<SearchContour>("operational");
  const [results, setResults] = useState<PanelItem[]>([]);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchCompleted, setSearchCompleted] = useState(false);
  const [refreshRevision, setRefreshRevision] = useState(0);
  const lastSearch = useRef<{ term: string; contour: SearchContour } | null>(null);
  const [searchError, setSearchError] = useState("");
  const [operationNotice, setOperationNotice] = useState("");
  const [exportError, setExportError] = useState("");
  const [exporting, setExporting] = useState<AdminLogExportFormat | null>(null);
  const [exportRows, setExportRows] = useState<AdminLogExportRows>("100000");
  const [operationPending, setOperationPending] = useState(false);
  const [decision, setDecision] = useState<{ panel: PanelItem; activate: boolean; reason: string; retry: boolean } | null>(null);
  const [decisionError, setDecisionError] = useState("");
  const operationLock = useRef(false);
  const pendingOperations = useRef(new Map<string, { reason: string; idempotencyKey: string }>());

  async function loadPanelById(panelId: string, contour: SearchContour): Promise<PanelItem | null> {
    const path = ADMIN_PANELS_PANEL_ID_PATH.replace("{panel_id}", panelId);
    const data = await adminApiRequest<PanelsOut | PanelItem>(path, "GET");
    const envelope = data as PanelsOut;
    const direct = data as PanelItem;
    const item = envelope.item ?? (Array.isArray(envelope.items) ? envelope.items[0] : undefined) ?? (direct && typeof direct === "object" && "id" in direct ? direct : undefined);
    if (!item) return null;
    const dead = isProtectivelyVoided(item);
    if (contour === "dead" ? !dead : dead) return null;
    return item;
  }

  async function searchPanels(event?: FormEvent, contourOverride?: SearchContour, rawTerm?: string, readMode: "page" | "display-refresh" = "display-refresh") {
    event?.preventDefault();
    if (operationLock.current) return;
    setSearchCompleted(false);
    const parsed = parseSearch(rawTerm ?? searchTerm);
    const contour = contourOverride ?? searchContour;
    if (!parsed) {
      setResults([]);
      setSearchError("Введите 10-значный Global ID или PNL-00000001.");
      return;
    }
    lastSearch.current = { term: rawTerm ?? searchTerm, contour };
    setSearchLoading(true);
    setSearchError("");
    setOperationNotice("");
    setResults([]);
    try {
      if (parsed.kind === "global") {
        const loaded: PanelItem[] = [];
        const seenIds = new Set<string>();
        const seenCursors = new Set<string>();
        let cursor: string | null = null;
        do {
          const params = new URLSearchParams({ global_id: parsed.value, limit: "20" });
          if (contour === "dead") params.set("dead_only", "true");
          if (cursor) params.set("cursor", cursor);
          const data = await adminApiRequest<PanelsOut>(`${ADMIN_PANELS_PATH}?${params.toString()}`, "GET", {}, readMode);
          const rows = Array.isArray(data.items) ? data.items : [];
          for (const row of rows) {
            const id = String(row.id);
            if (isProtectivelyVoided(row) === (contour === "dead") && !seenIds.has(id)) {
              loaded.push(row);
              seenIds.add(id);
            }
          }
          cursor = data.next_cursor || null;
          if (cursor && seenCursors.has(cursor)) throw new Error("admin_panels_cursor_loop");
          if (cursor) seenCursors.add(cursor);
        } while (cursor);
        setResults(loaded);
        setSearchCompleted(true);
        if (loaded.length > 0) {
          rememberGlobalId(parsed.value);
        }
      } else {
        const item = await loadPanelById(parsed.value, contour);
        if (!item) { setSearchCompleted(true); return; }
        setResults([item]);
        setSearchCompleted(true);
        rememberGlobalId(String(item.global_id));
      }
    } catch (error: unknown) {
      setResults([]);
      setSearchError(adminSafeLoadError(error, t));
    } finally {
      setSearchLoading(false);
    }
  }


  useEffect(() => {
    if (!restored || !selectedGlobalId) return;
    const remembered = String(selectedGlobalId);
    setSearchTerm(remembered);
    void searchPanels(undefined, "operational", remembered, "page");
  }, [restored]);

  function resetSearch() {
    clearGlobalId();
    setSearchTerm("");
    setSearchCompleted(false);
    setResults([]);
    setSearchError("");
    setOperationNotice("");
  }

  function openPanelDecision(panel: PanelItem, activate: boolean) {
    if (operationLock.current || searchLoading || panel.protective_lifecycle_allowed !== true) return;
    const publicId = panelPublicId(panel);
    if (publicId !== panel.public_id || !/^PNL-\d{8}$/.test(publicId)) return;
    const path = (activate ? ADMIN_PANELS_PANEL_ID_ACTIVATE_PATH : ADMIN_PANELS_PANEL_ID_DEACTIVATE_PATH)
      .replace("{panel_id}", String(panel.id));
    const prior = pendingOperations.current.get(path);
    setDecision({ panel, activate, reason: prior?.reason ?? "", retry: Boolean(prior) });
    setDecisionError("");
  }

  async function changePanelLifecycle() {
    if (!decision || operationLock.current || searchLoading) return;
    const { panel, activate } = decision;
    if (panel.protective_lifecycle_allowed !== true) return;
    const panelId = String(panel.id);
    const actionPath = (activate ? ADMIN_PANELS_PANEL_ID_ACTIVATE_PATH : ADMIN_PANELS_PANEL_ID_DEACTIVATE_PATH)
      .replace("{panel_id}", panelId);
    const reason = decision.reason.trim();
    if (!reason || [...reason].length > 500) {
      setDecisionError("Укажите причину (до 500 символов).");
      return;
    }
    let request = pendingOperations.current.get(actionPath);
    if (request && request.reason !== reason) {
      setDecisionError("Для повторной попытки сохранена первоначальная причина.");
      return;
    }
    if (!request) {
      request = { reason, idempotencyKey: newIdempotencyKey() };
      pendingOperations.current.set(actionPath, request);
    }
    operationLock.current = true;
    setOperationPending(true);
    setDecisionError("");
    setOperationNotice("");
    setSearchError("");
    try {
      const panelPath = ADMIN_PANELS_PANEL_ID_PATH.replace("{panel_id}", panelId);
      if (!(await supportsPanelLifecycleReason(panelId))) {
        setDecisionError("Сервер пока не поддерживает запись причины для этой операции.");
        setDecision((current) => current ? { ...current, retry: true } : current);
        return;
      }
      await adminApiRequest(actionPath, "PATCH", {
        body: { reason: request.reason },
        idempotencyKey: request.idempotencyKey,
      });
      pendingOperations.current.delete(actionPath);
      setDecision(null);
      setDecisionError("");
      setOperationNotice(`${panelPublicId(panel)}: операция выполнена.`);
      const updated = await adminLinkedRequest<PanelItem>({ path: panelPath, method: "GET" });
      setSearchContour(isProtectivelyVoided(updated) ? "dead" : "operational");
      setSearchTerm(updated.public_id);
      setResults([updated]);
      setSearchCompleted(true);
    } catch (error: unknown) {
      if (!pendingOperations.current.has(actionPath)) {
        setResults((items) => items.filter((item) => String(item.id) !== panelId));
        setSearchError("Операция выполнена. Найдите Панель снова, чтобы увидеть текущее состояние.");
      } else {
        setDecisionError(adminUiErrorMessage(error, t));
        setDecision((current) => current ? { ...current, retry: true } : current);
      }
    } finally {
      operationLock.current = false;
      setOperationPending(false);
    }
  }

  const panelExportScopeReady = restored && !searchLoading && (
    (!searchTerm.trim() && !selectedGlobalId) ||
    (Boolean(selectedGlobalId) && searchCompleted && !searchError &&
      lastSearch.current?.term.trim() === searchTerm.trim() &&
      results.length > 0 && results.every(row => String(row.global_id) === String(selectedGlobalId)))
  );

  async function exportPanelLogs(format: AdminLogExportFormat) {
    if (exporting || !panelExportScopeReady) return;
    setExporting(format);
    setExportError("");
    try {
      await adminLogExport.mutateAsync({
        scope: "panels",
        format,
        rows: exportRows,
        globalId: selectedGlobalId || null,
      });
    } catch (e: unknown) {
      setExportError(adminUiErrorMessage(e, t));
    } finally {
      setExporting(null);
    }
  }

  return (
    <AdminPage
      refreshBankSnapshot={false}
      title={t("admin.panels")}
      onRefresh={() => {
        setRefreshRevision(value => value + 1);
        const previous = lastSearch.current;
        if (previous?.contour === searchContour) void searchPanels(undefined, previous.contour, previous.term);
      }} refreshBusy={searchLoading || operationPending}
      compactNavigation
      backHref="/admin"
    >
      <AdminPanelsObligationsRuntime refreshRevision={refreshRevision} />

      <AdminSectionCard
        title="Панели"
      >
        <div className="grid gap-3 min-w-0">
        <div className="grid grid-cols-2 gap-2 min-w-0" role="group" aria-label="Контур поиска Панелей">
          <Button
            variant={searchContour === "operational" ? "primary" : "secondary"}
            disabled={operationPending || searchLoading}
            onClick={() => {
              setSearchContour("operational");
              setSearchCompleted(false);
              setResults([]);
              setSearchError("");
              setOperationNotice("");
            }}
          >
            Панели
          </Button>
          <Button
            variant={searchContour === "dead" ? "primary" : "secondary"}
            disabled={operationPending || searchLoading}
            onClick={() => {
              setSearchContour("dead");
              setSearchCompleted(false);
              setResults([]);
              setSearchError("");
              setOperationNotice("");
            }}
          >
            Мёртвые
          </Button>
        </div>

        <form
          className="grid grid-cols-2 gap-2 min-w-0" data-admin-panels-flat-form
          data-eam-family="EAM-ADMIN-021"
          data-admin-selected-global-id={selectedGlobalId || "none"}
          data-admin-search-geometry="v425-v430"
          data-admin-panels-global-search-scope="v442"
          onSubmit={(event) => void searchPanels(event)}
          style={{ gridTemplateColumns: "repeat(2,minmax(0,1fr))", gap: ".45rem" }}
        >
          <label className="col-span-2 grid gap-1 min-w-0">
            <span className="efhc-admin-control-label">Global ID или Panel ID</span>
            <input className="efhc-input w-full min-w-0"
              value={searchTerm}
              onChange={(event) => setSearchTerm(event.target.value)}
              placeholder="0000000001 или PNL-00000001"
              autoComplete="off"
              disabled={operationPending}
            />
          </label>
          <Button
            className="w-full min-w-0"
            type="button"
            variant="secondary"
            disabled={operationPending || searchLoading || (!searchTerm && !selectedGlobalId)}
            onClick={resetSearch}
          >
            Сбросить
          </Button>
          <Button
            className="w-full min-w-0"
            type="submit"
            disabled={operationPending || searchLoading}
          >
            {searchLoading ? "Поиск…" : "Найти"}
          </Button>
        </form>
        </div>

        {searchCompleted && !searchLoading ? <p role="status" className="text-sm" data-admin-panels-search-result>Найдено: {results.length}</p> : null}

        {operationNotice ? <div role="status" data-admin-feedback="notice" className="efhc-admin-panel-operation-notice-v183">{operationNotice}</div> : null}
        {searchError ? <div role="alert" data-admin-feedback="error" className="text-sm">{searchError}</div> : null}
      </AdminSectionCard>
        {results.length > 0 ? (
          <div className="efhc-admin-panels-results-v188" data-admin-panel-search-results="real-panel-cards">
            {results.map((panel) => (
              <AdminPanelCard
                key={String(panel.id)}
                panel={panel}
                busy={operationPending || searchLoading}
                onDeactivate={(item) => openPanelDecision(item, false)}
                onReactivate={(item) => openPanelDecision(item, true)}
              />
            ))}
          </div>
        ) : null}

      <AdminSectionCard
        title="Логи Панелей"
      >
        <div className="efhc-admin-export-controls-v445 efhc-admin-panels-export-v442" data-admin-panels-log-export="json-csv-txt-xlsx-v445" data-admin-panels-export-transport="server-log-export">
          <AdminThemedSelect className="efhc-admin-export-rows-v445" value={exportRows} onChange={(event) => setExportRows(event.target.value as AdminLogExportRows)} disabled={Boolean(exporting)} aria-label="Строк экспорта">
            <option value="100">100</option>
            <option value="1000">1 000</option>
            <option value="100000">100 000</option>
            <option value="1000000">1 000 000</option>
            <option value="all">Все</option>
          </AdminThemedSelect>
          <div className="efhc-admin-panels-export-strip-v442">
            {(["json", "csv", "txt", "xlsx"] as AdminLogExportFormat[]).map((format) => (
              <Button
                key={format}
                className="w-full min-w-0"
                variant="secondary"
                onClick={() => void exportPanelLogs(format)}
                disabled={Boolean(exporting) || !panelExportScopeReady}
                aria-busy={exporting === format}
              >
                {format.toUpperCase()}
              </Button>
            ))}
          </div>
        </div>
        {exportError ? <div role="alert" data-admin-feedback="error" className="text-sm">{exportError}</div> : null}
      </AdminSectionCard>
      <Modal surface="admin-centered" open={Boolean(decision)} title={decision?.activate ? "Повторная активация" : "Защитная деактивация"} closeDisabled={operationPending}
        onClose={() => { if (!operationLock.current) { setDecision(null); setDecisionError(""); } }}>
        {decision ? <div className="grid gap-3 min-w-0" data-admin-primitive="modal" data-admin-panel-lifecycle-confirmation>
          <div className="grid gap-1 text-sm">
            <p>Панель: <strong>{panelPublicId(decision.panel)}</strong></p>
            <p>Списание: <strong>100 EFHC</strong></p>
            {!decision.activate ? <p>Генерация Панели будет аннулирована. История операций сохранится.</p> : null}
          </div>
          <label className="grid gap-1 min-w-0">
            <span className="efhc-admin-control-label">Причина</span>
            <textarea className="efhc-input w-full min-w-0 min-h-24" value={decision.reason} disabled={operationPending || decision.retry}
              onChange={(event) => setDecision((current) => current ? { ...current, reason: event.target.value } : current)} />
          </label>
          {decisionError ? <p role="alert" data-admin-feedback="error" className="text-sm">{decisionError}</p> : null}
          <div className="grid grid-cols-2 gap-2">
            <Button variant="secondary" disabled={operationPending} onClick={() => { setDecision(null); setDecisionError(""); }}>Отмена</Button>
            <Button variant="secondary" disabled={operationPending || !decision.reason.trim() || [...decision.reason.trim()].length > 500}
              onClick={() => void changePanelLifecycle()}>{operationPending ? "Обработка…" : "Подтвердить"}</Button>
          </div>
        </div> : null}
      </Modal>
    </AdminPage>
  );
}
