import React from "react";

import { AdminTonProviderCredentials } from "../../components/admin/AdminTonProviderCredentials";
import { AdminTaskManager } from "../../components/admin/AdminTaskManager";
import { AdminDailyReportControl } from "../../components/admin/AdminDailyReportControl";
import { AdminPage } from "../../components/admin/AdminPage";
import { AdminSystemHealthDashboardRuntime } from "../../components/admin/AdminSystemHealthDashboardRuntime";
import { AdminStorageStatusCard } from "../../components/admin/AdminStorageStatusCard";
import { AdminTechnicalDiagnosticsEvidence } from "../../components/admin/AdminTechnicalDiagnosticsEvidence";

export function AdminSystemDiagnosticsPage(props: { routeScope: "/admin/system" }) {
  const [refreshRevision, setRefreshRevision] = React.useState(0);
  return (
    <AdminPage title="Система и диагностика" compactNavigation backHref="/admin" onRefresh={() => setRefreshRevision(value => value + 1)}>
      <div
        className="space-y-4"
        data-admin-system-simple="simple"
        data-admin-system-route={props.routeScope}
        data-eam-family="EAM-ADMIN-024"
      >
        <AdminSystemHealthDashboardRuntime refreshRevision={refreshRevision} />
        <AdminTaskManager />
        <AdminTonProviderCredentials refreshRevision={refreshRevision} />
        <AdminDailyReportControl refreshRevision={refreshRevision} />
        <AdminStorageStatusCard refreshRevision={refreshRevision} />
        <AdminTechnicalDiagnosticsEvidence />
      </div>
    </AdminPage>
  );
}
