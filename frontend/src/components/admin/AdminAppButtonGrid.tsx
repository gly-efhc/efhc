import React from "react";

import { Button } from "../ui/Button";
import { fitAdminLabel } from "./fitAdminLabel";

export type AdminAppCategory =
  | "finance"
  | "analytics"
  | "commerce"
  | "engagement"
  | "system";

export type AdminAppItem = {
  href?: string;
  label: string;
  category: AdminAppCategory;
  disabled?: boolean;
  pendingCount?: number;
};

type Props = {
  items: AdminAppItem[];
};


export function AdminAppButtonGrid(props: Props) {
  return (
    <div className="efhc-admin-app-grid" data-eam-family="EAM-ADMIN-003">
      {props.items.map((item, index) => {
        const count = item.pendingCount ?? 0;
        const showCount = Number.isSafeInteger(count) && count > 0;
        return (
        <Button
          key={item.href || `${item.label}-${index}`}
          {...(item.href ? { href: item.href } : {})}
          disabled={Boolean(item.disabled || !item.href)}
          aria-label={showCount ? `${item.label}: ${count}` : item.label}
          data-admin-queue-count={showCount ? String(count) : undefined}
          data-admin-category={item.category}
          variant="secondary"
          className="efhc-admin-app-button"
        >
          <strong className="efhc-admin-app-button_title" ref={fitAdminLabel}>{item.label}</strong>
          {showCount ? <span className="efhc-admin-app-button_queue-count" aria-hidden="true">{count}</span> : null}
        </Button>
        );
      })}
    </div>
  );
}
