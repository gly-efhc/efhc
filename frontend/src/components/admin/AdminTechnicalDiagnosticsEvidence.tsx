import React, { useState } from "react";

import { AdminRuntimePosturePanel } from "./AdminRuntimePosturePanel";

export function AdminTechnicalDiagnosticsEvidence() {
  const [open, setOpen] = useState(false);
  return (
    <details className="efhc-admin-system-technical-details rounded-3xl border border-[color:var(--tg-hint)]/20 p-4"
      onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer text-sm font-semibold">
        Технические сведения
      </summary>
      <div className="mt-4">
        <AdminRuntimePosturePanel active={open} />
      </div>
    </details>
  );
}
