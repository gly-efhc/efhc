import React from "react";

import { AdminPage } from "../../components/admin/AdminPage";
import { AdminVipNftRequestsPanel } from "../../components/admin/AdminVipNftRequestsPanel";

export default function AdminVipNftPage() {
  const [refreshRevision, setRefreshRevision] = React.useState(0);
  return (
    <AdminPage title="Выдача / VIP NFT" compactNavigation backHref="/admin" onRefresh={() => setRefreshRevision(value => value + 1)}>
      <div className="space-y-4" data-admin-vip-nft-page="payout-modal-v211">
        <AdminVipNftRequestsPanel refreshRevision={refreshRevision} />
      </div>
    </AdminPage>
  );
}
