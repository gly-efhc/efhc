--- a/frontend/src/components/admin/AdminWithdrawalsMobileDecisionPanel.tsx
+++ b/frontend/src/components/admin/AdminWithdrawalsMobileDecisionPanel.tsx
@@ -1,5 +1,6 @@
-import React, { useMemo } from "react";
+import React, { useMemo, useState } from "react";
 import { adminGlobalIdCaption } from "../../lib/adminGlobalIdDisplay";
 import { Button } from "../ui/Button";
+import { Modal } from "../ui/Modal";
 import { fitAdminLabel } from "./fitAdminLabel";
 import { AdminCompactOperationList } from "./AdminCompactOperationList";
@@ -85,4 +86,5 @@
 
 export function AdminWithdrawalsMobileDecisionPanel(props: Props) {
+  const [filtersOpen, setFiltersOpen] = useState(false);
   const pending = countByStatus(props.items, "PENDING");
   const paid = countByStatus(props.items, "PAID");
@@ -98,16 +100,31 @@
 
   if (props.compact) return (
-    <div className="efhc-admin-withdrawal-compact-controls" data-admin-withdrawal-controls="compact">
-      <div className="efhc-admin-withdraw-status-filter" role="group" aria-label="Статус заявки">
-        {([["","Все"],["PENDING","В ожидании"],["PAID","Выплачено"],["REJECTED","Отклонено"],["CANCELED","Отменено"],["ERROR","Ошибка"]] as const).map(([value,label]) => (
-          <Button key={value} variant={props.status === value ? "primary" : "secondary"} aria-pressed={props.status === value} onClick={() => props.onStatusChange(value)}><span ref={fitAdminLabel}>{label}</span></Button>
-        ))}
-        <Button variant={props.vipOnly ? "primary" : "secondary"} aria-pressed={props.vipOnly} onClick={() => props.onVipOnlyChange(!props.vipOnly)}><span ref={fitAdminLabel}>Только VIP</span></Button>
-      </div>
-      <div className="grid grid-cols-2 gap-2">
-        <Button variant="secondary" onClick={props.onRefresh} disabled={props.loading}><span ref={fitAdminLabel}>Обновить</span></Button>
-        <Button variant="secondary" onClick={props.onRepair} disabled={props.repairBusy || props.loading}><span ref={fitAdminLabel}>{props.repairBusy ? "Проверка…" : "Проверить и восстановить"}</span></Button>
+    <div className="grid gap-2 min-w-0" data-admin-withdrawal-controls="compact">
+      <div className="flex items-stretch gap-1 min-w-0">
+        <div className="grid grid-cols-4 gap-1 flex-1 min-w-0" role="group" aria-label="Статус заявки">
+          {([["","Все"],["PENDING","В ожидании"],["PAID","Выплачено"],["REJECTED","Отклонено"]] as const).map(([value,label]) => (
+            <Button key={value} className="min-w-0" style={{ paddingInline: ".25rem" }} variant={props.status === value ? "primary" : "secondary"} aria-pressed={props.status === value} onClick={() => props.onStatusChange(value)}>
+              <span ref={fitAdminLabel}>{label}</span>
+            </Button>
+          ))}
+        </div>
+        <Button className="shrink-0" style={{ paddingInline: ".4rem" }} variant={props.vipOnly || props.status === "CANCELED" || props.status === "ERROR" ? "primary" : "secondary"} aria-label="Фильтры" aria-haspopup="dialog" aria-expanded={filtersOpen} onClick={() => setFiltersOpen(true)}>
+          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 20 20" fill="none"><path d="M3 4h14l-5.5 6v5.5l-3 1.5V10L3 4Z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round"/></svg>
+        </Button>
       </div>
       {props.repairNote ? <p role="status" data-admin-feedback="notice">{props.repairNote}</p> : null}
+      <Modal open={filtersOpen} title="Фильтры" onClose={() => setFiltersOpen(false)}>
+        <div className="grid gap-2">
+          {([["CANCELED","Отменено"],["ERROR","Ошибка"]] as const).map(([value,label]) => (
+            <Button key={value} variant={props.status === value ? "primary" : "secondary"} aria-pressed={props.status === value} onClick={() => props.onStatusChange(props.status === value ? "" : value)}>
+              {label}
+            </Button>
+          ))}
+          <label className="flex items-center gap-2">
+            <input type="checkbox" checked={props.vipOnly} onChange={(event) => props.onVipOnlyChange(event.target.checked)} />
+            Только VIP
+          </label>
+        </div>
+      </Modal>
     </div>
   );
