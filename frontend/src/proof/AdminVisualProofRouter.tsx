import dynamic from "next/dynamic";
import React from "react";

type AdminPageComponent = React.ComponentType<Record<string, unknown>>;

function proofPage(
  loader: () => Promise<{ default: AdminPageComponent }>,
): AdminPageComponent {
  return dynamic(loader, {
    ssr: false,
    loading: () => (
      <div className="efhc-admin-proof-loading">
        Загрузка раздела администратора…
      </div>
    ),
  }) as AdminPageComponent;
}

const ADMIN_PROOF_COMPONENTS: Record<string, AdminPageComponent> = {
  "/admin": proofPage(() => import("../pages/admin")),
  "/admin/ads": proofPage(() => import("../pages/admin/ads")),
  "/admin/bonuses": proofPage(() => import("../pages/admin/bonuses")),
  "/admin/bank": proofPage(() => import("../pages/admin/bank")),
  "/admin/economy": proofPage(() => import("../pages/admin/economy")),
  "/admin/efhc-deposits": proofPage(
    () => import("../pages/admin/efhc-deposits"),
  ),
  "/admin/hub": proofPage(() => import("../pages/admin/hub")),
  "/admin/panels": proofPage(
    () => import("../pages/admin/panels"),
  ),
  "/admin/panels-referrals": proofPage(
    () => import("../pages/admin/panels-referrals"),
  ),
  "/admin/referrals": proofPage(
    () => import("../pages/admin/referrals"),
  ),
  "/admin/reports": proofPage(
    () => import("../pages/admin/reports"),
  ),
  "/admin/shop": proofPage(() => import("../pages/admin/shop")),
  "/admin/system": proofPage(
    () => import("../pages/admin/system"),
  ),
  "/admin/tasks": proofPage(() => import("../pages/admin/tasks")),
  "/admin/users": proofPage(() => import("../pages/admin/users")),
  "/admin/vip-nft": proofPage(() => import("../pages/admin/vip-nft")),
  "/admin/withdrawals": proofPage(
    () => import("../pages/admin/withdrawals"),
  ),
};

export function AdminVisualProofRouter(props: {
  path: string;
  pageProps: Record<string, unknown>;
}) {
  const Component = ADMIN_PROOF_COMPONENTS[props.path]
    || ADMIN_PROOF_COMPONENTS["/admin"];
  return (
    <div
      data-admin-visual-proof-route={props.path}
      data-admin-visual-proof-harness="managed-urlblocklist"
      data-efhc-admin-readonly-demo={process.env.NEXT_PUBLIC_EFHC_PAGES_PREVIEW === "1" ? "true" : undefined}
    >
      <Component {...props.pageProps} />
    </div>
  );
}
