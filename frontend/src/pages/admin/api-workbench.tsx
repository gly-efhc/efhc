import React, { useMemo, useRef, useState } from "react";

import { AdminPage } from "../../components/admin/AdminPage";
import { AdminSectionCard } from "../../components/admin/AdminSectionCard";
import { Modal } from "../../components/ui/Modal";
import { Button } from "../../components/ui/Button";
import {
  ADMIN_ROUTE_CATALOG,
  ADMIN_ROUTE_CATALOG_COUNT,
  type AdminRouteCatalogItem,
} from "../../lib/adminRouteCatalog";
import { adminUiErrorMessage } from "../../lib/adminError";
import { newIdempotencyKey } from "../../lib/idempotency";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { supportsPanelLifecycleReason } from "../../services/adminPanels.service";
import { ADMIN_PANELS_PANEL_ID_ACTIVATE_PATH, ADMIN_PANELS_PANEL_ID_DEACTIVATE_PATH } from "../../lib/api/generated/adminSeams";

const WRITE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function defaultBody(method: string): string {
  return WRITE_METHODS.has(method) ? "{}" : "";
}

function resolveCatalogPath(value: string, template: string): string | null {
  const target = value.trim();
  if (target.includes("#")) return null;
  const queryIndex = target.indexOf("?");
  const pathname = (queryIndex < 0 ? target : target.slice(0, queryIndex)).replace(/\/$/, "");
  const expected = template.replace(/\/$/, "").split("/");
  const segments = pathname.split("/");
  if (segments.length !== expected.length || segments.some((value, index) => {
    const segment = expected[index];
    if (!segment.startsWith("{")) return value !== segment;
    return !/^[A-Za-z0-9_.:-]+$/.test(value) || value === "." || value === "..";
  })) return null;
  const suffix = template.endsWith("/") ? "/" : "";
  return `${pathname}${suffix}${queryIndex < 0 ? "" : target.slice(queryIndex)}`;
}

export default function AdminApiWorkbenchPage() {
  const adminApiRequest = useAdminLinkedTransport();
  const [selectedIndex, setSelectedIndex] = useState(0);
  const selected = ADMIN_ROUTE_CATALOG[selectedIndex] || ADMIN_ROUTE_CATALOG[0];
  const [pathValue, setPathValue] = useState(selected?.path || "");
  const [bodyValue, setBodyValue] = useState(defaultBody(selected?.method || "GET"));
  const [allowWrite, setAllowWrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState("Выберите маршрут и выполните запрос.");
  const [requestOpen, setRequestOpen] = useState(false);
  const [requestMessage, setRequestMessage] = useState("");
  const [completed, setCompleted] = useState<Record<string, "success" | "error">>({});
  const [lastRoute, setLastRoute] = useState("—");
  const executionLock = useRef(false);
  const writeAttempts = useRef(new Map<string, string>());

  const groups = useMemo(() => {
    const rows = new Map<string, AdminRouteCatalogItem[]>();
    for (const item of ADMIN_ROUTE_CATALOG) {
      const group = rows.get(item.module) || [];
      group.push(item);
      rows.set(item.module, group);
    }
    return Array.from(rows.entries());
  }, []);
  const coveredCount = Object.values(completed).filter((value) => value === "success").length;


  function selectRoute(row: AdminRouteCatalogItem) {
    const index = ADMIN_ROUTE_CATALOG.indexOf(row);
    setSelectedIndex(index);
    setPathValue(row.path);
    setBodyValue(defaultBody(row.method));
    setAllowWrite(false);
    setRequestMessage("");
    setRequestOpen(true);
  }

  async function execute() {
    if (!selected || executionLock.current) return;
    const isWrite = WRITE_METHODS.has(selected.method);
    if (isWrite && !allowWrite) {
      setRequestMessage("Запись заблокирована. Подтвердите разрешение на изменение данных для этого запроса.");
      return;
    }
    if (/\{[^}]+\}/.test(pathValue)) {
      setRequestMessage("Замените параметры в фигурных скобках реальными значениями перед выполнением.");
      return;
    }
    const path = resolveCatalogPath(pathValue, selected.path);
    if (!path) {
      setRequestMessage("Путь должен соответствовать выбранному маршруту из каталога.");
      return;
    }
    let body: unknown = undefined;
    if (isWrite) {
      try {
        body = bodyValue.trim() ? JSON.parse(bodyValue) : {};
      } catch {
        setRequestMessage("Body должен быть корректным JSON.");
        return;
      }
    }
    const panelChange = selected.path === ADMIN_PANELS_PANEL_ID_ACTIVATE_PATH
      || selected.path === ADMIN_PANELS_PANEL_ID_DEACTIVATE_PATH;
    const reason = (body as { reason?: unknown } | null | undefined)?.reason;
    if (panelChange && (typeof reason !== "string" || !reason.trim() || [...reason.trim()].length > 500)) {
      setRequestMessage("Для изменения состояния Панели укажите причину в JSON (поле reason, до 500 символов).");
      return;
    }
    executionLock.current = true;
    setBusy(true);
    setRequestMessage("");
    const routeKey = `${selected.method} ${selected.path}`;
    setLastRoute(`${selected.method} ${path}`);
    if (isWrite) setAllowWrite(false);
    try {
      if (panelChange && !(await supportsPanelLifecycleReason(path.split("/")[3]))) {
        setRequestMessage("Сервер пока не поддерживает запись причины для этой операции.");
        return;
      }
      const fingerprint = JSON.stringify([selected.method, path, body]);
      const idempotencyKey = isWrite ? writeAttempts.current.get(fingerprint) ?? newIdempotencyKey() : undefined;
      if (idempotencyKey) writeAttempts.current.set(fingerprint, idempotencyKey);
      const out = await adminApiRequest<unknown>(path, selected.method, { body, idempotencyKey });
      writeAttempts.current.delete(fingerprint);
      setResult(out === undefined ? "Запрос выполнен." : JSON.stringify(out, null, 2));
      const ok = !(out && typeof out === "object" && "ok" in out && out.ok === false);
      setCompleted((previous) => ({ ...previous, [routeKey]: ok ? "success" : "error" }));
      if (ok) setRequestOpen(false);
      else setRequestMessage("Сервер вернул ошибку. Подробности в последнем результате.");
    } catch (error) {
      setCompleted((previous) => ({ ...previous, [routeKey]: "error" }));
      const message = adminUiErrorMessage(error);
      setResult(message);
      setRequestMessage(message);
    } finally {
      executionLock.current = false;
      setBusy(false);
    }
  }

  return (
    <AdminPage title="Admin API Workbench" compactNavigation backHref="/admin">
      <div className="grid gap-3 min-w-0" data-admin-api-workbench-surface="v352" data-eam-family="EAM-ADMIN-025">
        <AdminSectionCard title="Admin API Workbench">
          <div className="text-sm flex flex-wrap justify-between gap-2" data-admin-api-coverage>
            <span>Проверено маршрутов</span><b>{coveredCount}/{ADMIN_ROUTE_CATALOG_COUNT}</b>
          </div>
          <div className="grid gap-2 mt-3" data-admin-api-groups>
            {groups.map(([module, rows]) => (
              <details key={module} className="efhc-admin-section-card rounded-2xl border p-3 min-w-0" data-admin-api-group open>
                <summary className="cursor-pointer text-sm font-semibold min-w-0 break-words">
                  {module} · {rows.length}
                </summary>
                <div className="grid gap-2 mt-3 min-w-0">
                  {rows.map((row) => {
                    const key = `${row.method} ${row.path}`;
                    const status = completed[key];
                    return (
                      <div key={key} className="efhc-admin-api-route-row grid gap-2 rounded-xl border p-3 min-w-0"
                        data-admin-api-row={key} data-last-status={status || ""} data-selected={String(ADMIN_ROUTE_CATALOG.indexOf(row) === selectedIndex)}>
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <b className="text-xs">{row.method}</b>
                          {status ? <span className="text-xs" role="status">{status === "success" ? "✓" : "Ошибка"}</span> : null}
                        </div>
                        <code className="block text-xs [overflow-wrap:anywhere]">{row.path}</code>
                        <Button variant="secondary" disabled={busy} className="w-full min-w-0" onClick={() => selectRoute(row)}>Выполнить</Button>
                      </div>
                    );
                  })}
                </div>
              </details>
            ))}
          </div>
        </AdminSectionCard>
        <AdminSectionCard title="Последний результат">
          <p className="text-xs [overflow-wrap:anywhere]">{lastRoute}</p>
          <pre className="efhc-admin-api-result max-h-96 overflow-auto mt-2 p-3 text-xs whitespace-pre-wrap break-words">{result}</pre>
        </AdminSectionCard>
        <Modal open={requestOpen} title="Выполнить запрос" closeDisabled={busy}
          onClose={() => { if (!executionLock.current) { setAllowWrite(false); setRequestOpen(false); } }}>
          <div className="grid gap-3 min-w-0" data-admin-primitive="modal" data-admin-workbench-request>
            <p className="text-sm font-semibold">{selected?.method}</p>
            <label className="grid gap-1 min-w-0">
              <span className="efhc-admin-control-label">Маршрут</span>
              <input className="efhc-input w-full min-w-0" value={pathValue} disabled={busy}
                onChange={(event) => { setPathValue(event.target.value); setAllowWrite(false); }} />
            </label>
            {selected && WRITE_METHODS.has(selected.method) ? (
              <>
                <label className="grid gap-1 min-w-0">
                  <span className="efhc-admin-control-label">Данные запроса (JSON)</span>
                  <textarea className="efhc-input w-full min-h-32 font-mono text-xs" disabled={busy} value={bodyValue}
                    onChange={(event) => { setBodyValue(event.target.value); setAllowWrite(false); }} />
                </label>
                <label className="flex items-start gap-2 text-sm min-w-0">
                  <input type="checkbox" checked={allowWrite} disabled={busy} onChange={(event) => setAllowWrite(event.target.checked)} />
                  <span>Разрешить изменение данных этим запросом</span>
                </label>
              </>
            ) : null}
            {requestMessage ? <p data-admin-feedback="error" role="alert" className="text-sm whitespace-pre-wrap break-words">{requestMessage}</p> : null}
            <Button variant="secondary" className="w-full min-w-0" onClick={() => void execute()}
              disabled={busy || (selected && WRITE_METHODS.has(selected.method) && !allowWrite)}>
              {busy ? "Выполняется…" : "Выполнить"}
            </Button>
          </div>
        </Modal>
      </div>
    </AdminPage>
  );
}
