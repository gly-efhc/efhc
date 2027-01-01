import React from "react";

import { AdminPage } from "../../components/admin/AdminPage";
import { Button } from "../../components/ui/Button";

export default function AdminPanelsReferralsPage() {
  return (
    <AdminPage
      title="Панели и Рефералы"
      compactNavigation
      backHref="/admin"
      refreshBankSnapshot={false}
    >
      <div className="grid gap-3" data-admin-panels-referrals-navigation="true">
        <Button href="/admin/panels" variant="secondary" className="w-full">Панели</Button>
        <Button href="/admin/referrals" variant="secondary" className="w-full">Рефералы</Button>
      </div>
    </AdminPage>
  );
}
