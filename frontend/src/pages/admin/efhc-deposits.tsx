import React from "react";

import { AdminPage } from "../../components/admin/AdminPage";
import { AdminTonInboxHumanPanel } from "../../components/admin/AdminTonInboxHumanPanel";

export default function AdminEfhcDepositsPage() {
  const [refreshRevision, setRefreshRevision] = React.useState(0);
  return (
    <AdminPage title="Входящие платежи EFHC" compactNavigation backHref="/admin" onRefresh={() => setRefreshRevision(value => value + 1)}>
      <div data-admin-efhc-deposits-surface="v348">
        <AdminTonInboxHumanPanel refreshRevision={refreshRevision} />
      </div>
    </AdminPage>
  );
}
