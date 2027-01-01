import styles from "../../styles/admin-panel-card.module.css";
import { AdminThemedSelect } from "../../components/admin/AdminThemedSelect";
import React, { FormEvent, useEffect, useRef, useState } from "react";
import { fitPortfolioText } from "../../components/ui/fitPortfolioText";
import { useVisualClock } from "../../hooks/useVisualClock";
import type { GlobalId } from "../../types/identity";
import { AdminPage } from "../../components/admin/AdminPage";
import { AdminPanelsObligationsRuntime } from "../../components/admin/AdminPanelsObligationsRuntime";
import { AdminSectionCard } from "../../components/admin/AdminSectionCard";
import { Button } from "../../components/ui/Button";
import { useT } from "../../hooks/useT";
import {
  ADMIN_PANELS_PANEL_ID_PATH,
  ADMIN_PANELS_PATH,
} from "../../lib/api/generated/adminSeams";
import { adminSafeLoadError, adminUiErrorMessage } from "../../lib/adminError";
import { format8 } from "../../lib/format";
import { useAdminPageGlobalIdSelection } from "../../hooks/admin/useAdminPageGlobalIdSelection";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { useAdminLogExport } from "../../queries/useAdminLogExport";
import {
  type AdminLogExportFormat,
  type AdminLogExportRows,
} from "../../services/adminLogExport.service";
import type { DbId } from "../../types/db-id";

type PanelItem = {
  id: DbId;
  public_id: string;
  global_id: GlobalId;
  is_active: boolean;
  created_at?: string | null;
  activated_at?: string | null;
  expires_at?: string | null;
  archived_at?: string | null;
  remaining_seconds?: number | null;
  base_gen_per_sec?: string | null;
  generated_kwh: string;
};

type PanelDisplayItem = PanelItem & { receivedAtMs: number };
type PanelsOut = { ok?: boolean; items?: PanelItem[]; item?: PanelItem; next_cursor?: string | null };

type SearchKind = "global" | "panel";

function pad2(value: number): string {
  return value < 10 ? `0${value}` : String(value);
}

function formatUtcDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return "—";
  const date = new Date(ms);
  return `${pad2(date.getUTCDate())}.${pad2(date.getUTCMonth() + 1)}.${date.getUTCFullYear()}, ${pad2(date.getUTCHours())}:${pad2(date.getUTCMinutes())}:${pad2(date.getUTCSeconds())} UTC`;
}

function panelPublicId(panel: PanelItem): string {
  if (typeof panel.public_id === "string" && /^PNL-(?!00000000$)[0-9]{8}$/.test(panel.public_id)) {
    return panel.public_id;
  }
  return "Не удалось загрузить панели.";
}

function formatRemaining(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  const safe = Math.max(0, Math.floor(seconds));
  if (safe <= 0) return "Срок панели завершён";
  const days = Math.floor(safe / 86400);
  const hours = Math.floor((safe % 86400) / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const secs = safe % 60;
  return `${days}д ${hours}ч ${minutes}м ${secs}с`;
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

function AdminPanelText(props: { className: string; text: string; sample?: string; invalid?: boolean }) {
  return (
    <div ref={fitPortfolioText} className={`${styles.fit} ${props.className}`} data-portfolio-fit="true" data-notification={props.invalid || undefined}>
      <span data-portfolio-fit-text="true">{props.text}</span>
      {props.sample !== undefined ? <span aria-hidden="true" data-portfolio-fit-sample="true">{props.sample}</span> : null}
    </div>
  );
}

const AdminPanelCard = React.memo(function AdminPanelCard({ panel, nowMs }: { panel: PanelDisplayItem; nowMs: number }) {
  const publicLabel = panelPublicId(panel);
  const active = panel.is_active;
  const activatedIso = panel.activated_at ?? panel.created_at ?? null;
  const expiryIso = active ? panel.expires_at ?? null : panel.archived_at ?? panel.expires_at ?? null;
  const remaining = active && panel.remaining_seconds != null
    ? panel.remaining_seconds - Math.max(0, Math.floor((nowMs - panel.receivedAtMs) / 1000))
    : null;
  const generated = format8(panel.generated_kwh);
  const countdown = active ? formatRemaining(remaining) : "Срок панели завершён";
  const countdownSample = remaining !== null && remaining >= 1
    ? `${"8".repeat(String(Math.floor(remaining / 86400)).length)}д 88ч 88м 88с`
    : countdown;
  return (
    <article className={`${styles.tile} efhc-admin-panel-row efhc-admin-panel-row-v188`}
      data-admin-panel-search-card={String(panel.id)}
      data-panel-card={active ? "active" : "archive"}
      data-admin-panel-template="PC-05"
    >
      <div className={styles.head} data-panel-card-field="panel-id">
        <div className={styles.headCopy}>
          <AdminPanelText className={`${styles.value} ${styles.identity} tabular-nums`} text={publicLabel} invalid={publicLabel !== panel.public_id} />
          <AdminPanelText className={styles.caption} text="Панель" />
        </div>
        <span className={`${styles.status} efhc-panel-activ-status`}
          data-status="activ"
          data-active={active ? "true" : "false"}
          data-i18n-fixed-token="Activ"
          aria-label={`Activ ${active ? "ON" : "OFF"}`}
        >Activ</span>
      </div>
      <div className={styles.group} data-panel-card-field="date-range">
        <div className={styles.metric} data-panel-card-field="activated-at">
          <AdminPanelText className={styles.caption} text="Активирована" />
          <AdminPanelText className={styles.value} text={formatUtcDateTime(activatedIso)} />
        </div>
        <div className={styles.metric} data-panel-card-field="deactivated-at">
          <AdminPanelText className={styles.caption} text="Деактивация" />
          <AdminPanelText className={styles.value} text={formatUtcDateTime(expiryIso)} />
        </div>
      </div>
      <div className={styles.group} data-panel-card-contract="date-countdown">
        <div className={styles.metric} data-panel-card-field="generated-kwh">
          <AdminPanelText className={styles.caption} text="Сгенерировано kWh" />
          <AdminPanelText className={styles.value} text={generated} sample={generated.replace(/[0-9]/g, "8")} />
        </div>
        <div className={styles.metric} data-panel-card-field="remaining-countdown"
          data-panel-countdown-live={active ? "client-stopwatch" : undefined}>
          <AdminPanelText className={styles.caption} text="Осталось" />
          <AdminPanelText className={styles.value} text={countdown} sample={countdownSample} />
        </div>
      </div>
    </article>
  );
});

function AdminPanelResults({ results }: { results: PanelDisplayItem[] }) {
  const tick = useVisualClock(results.some(panel => panel.is_active && panel.remaining_seconds != null));
  // One shared visible clock, one update per second for active cards. Archived
  // records are fixed history and never receive the countdown tick.
  const nowMs = Math.floor(tick / 1000) * 1000;
  return (
    <div className={`${styles.results} efhc-admin-panels-results`} data-admin-panel-search-results="real-panel-cards">
      {results.map(panel => (
        <AdminPanelCard key={String(panel.id)} panel={panel} nowMs={panel.is_active ? nowMs : 0} />
      ))}
    </div>
  );
}

export default function AdminPanelsPage() {
  const adminApiRequest = useAdminLinkedTransport();
  const adminLogExport = useAdminLogExport();
  const { selectedGlobalId, restored, rememberGlobalId, clearGlobalId } = useAdminPageGlobalIdSelection("panels");
  const t = useT();
  const [searchTerm, setSearchTerm] = useState("");
  const [results, setResults] = useState<PanelDisplayItem[]>([]);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchCompleted, setSearchCompleted] = useState(false);
  const [refreshRevision, setRefreshRevision] = useState(0);
  const lastSearch = useRef<{ term: string } | null>(null);
  const [searchError, setSearchError] = useState("");
  const [exportError, setExportError] = useState("");
  const [exporting, setExporting] = useState<AdminLogExportFormat | null>(null);
  const [exportRows, setExportRows] = useState<AdminLogExportRows>("100000");
  async function loadPanelById(panelId: string): Promise<PanelItem | null> {
    const path = ADMIN_PANELS_PANEL_ID_PATH.replace("{panel_id}", panelId);
    const data = await adminApiRequest<PanelsOut | PanelItem>(path, "GET");
    const envelope = data as PanelsOut;
    const direct = data as PanelItem;
    const item = envelope.item ?? (Array.isArray(envelope.items) ? envelope.items[0] : undefined) ?? (direct && typeof direct === "object" && "id" in direct ? direct : undefined);
    return item ?? null;
  }

  async function searchPanels(event?: FormEvent, rawTerm?: string, readMode: "page" | "display-refresh" = "display-refresh") {
    event?.preventDefault();
    setSearchCompleted(false);
    const parsed = parseSearch(rawTerm ?? searchTerm);
    if (!parsed) {
      setResults([]);
      setSearchError("Введите 10-значный Global ID или PNL-00000001.");
      return;
    }
    lastSearch.current = { term: rawTerm ?? searchTerm };
    setSearchLoading(true);
    setSearchError("");
    setResults([]);
    try {
      if (parsed.kind === "global") {
        const loaded: PanelDisplayItem[] = [];
        const seenIds = new Set<string>();
        const seenCursors = new Set<string>();
        let cursor: string | null = null;
        do {
          const params = new URLSearchParams({ global_id: parsed.value, limit: "20" });
          if (cursor) params.set("cursor", cursor);
          const data = await adminApiRequest<PanelsOut>(`${ADMIN_PANELS_PATH}?${params.toString()}`, "GET", {}, readMode);
          const rows = Array.isArray(data.items) ? data.items : [];
          const receivedAtMs = Date.now();
          for (const row of rows) {
            const id = String(row.id);
            if (!seenIds.has(id)) {
              loaded.push({ ...row, receivedAtMs });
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
        const item = await loadPanelById(parsed.value);
        if (!item) { setSearchCompleted(true); return; }
        setResults([{ ...item, receivedAtMs: Date.now() }]);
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
    void searchPanels(undefined, remembered, "page");
  }, [restored]);

  function resetSearch() {
    clearGlobalId();
    setSearchTerm("");
    setSearchCompleted(false);
    setResults([]);
    setSearchError("");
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
        if (previous) void searchPanels(undefined, previous.term);
      }} refreshBusy={searchLoading}
      compactNavigation
      backHref="/admin/panels-referrals"
    >
      <AdminPanelsObligationsRuntime refreshRevision={refreshRevision} />

      <AdminSectionCard
        title="Панели"
      >
        <div className="grid gap-3 min-w-0">
        <form
          className="grid grid-cols-2 gap-2 min-w-0" data-admin-panels-flat-form
          data-eam-family="EAM-ADMIN-021"
          data-admin-selected-global-id={selectedGlobalId || "none"}
          data-admin-search-geometry="global-id-compact-search"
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
              disabled={searchLoading}
            />
          </label>
          <Button
            className="w-full min-w-0"
            type="button"
            variant="secondary"
            disabled={searchLoading || (!searchTerm && !selectedGlobalId)}
            onClick={resetSearch}
          >
            Сбросить
          </Button>
          <Button
            className="w-full min-w-0"
            type="submit"
            disabled={searchLoading}
          >
            {searchLoading ? "Поиск…" : "Найти"}
          </Button>
        </form>
        </div>

        {searchCompleted && !searchLoading ? (
          <div role="status" className={styles.searchCount} data-admin-panels-search-result>
            <span>Найдено:</span>{" "}<strong>{results.length}</strong>
          </div>
        ) : null}


        {searchError ? <div role="alert" data-admin-feedback="error" className="text-sm">{searchError}</div> : null}
      </AdminSectionCard>
        {results.length > 0 ? <AdminPanelResults results={results} /> : null}

      <AdminSectionCard
        title="Логи Панелей"
      >
        <div className="efhc-admin-export-controls efhc-admin-export-controls-v445 efhc-admin-panels-export efhc-admin-panels-export-v442" data-admin-panels-log-export="json-csv-txt-xlsx" data-admin-panels-export-transport="server-log-export">
          <AdminThemedSelect className="efhc-admin-export-rows efhc-admin-export-rows-v445" value={exportRows} onChange={(event) => setExportRows(event.target.value as AdminLogExportRows)} disabled={Boolean(exporting)} aria-label="Строк экспорта">
            <option value="100">100</option>
            <option value="1000">1 000</option>
            <option value="100000">100 000</option>
            <option value="1000000">1 000 000</option>
            <option value="all">Все</option>
          </AdminThemedSelect>
          <div className="efhc-admin-panels-export-strip efhc-admin-panels-export-strip-v442">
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
    </AdminPage>
  );
}
