import React from "react";
import { Card } from "./ui/Card";
import { useT } from "../hooks/useT";
import { rankProfileName } from "../lib/rankProfileName";
import { RankAvatarVisual } from "./profile/RankAvatarVisual";
import type { RankAvatar } from "../services/ranks.service";

type Item = {
  global_id: string;
  username?: string | null;
  total_generated_kwh: string;
  rank_pos: number;
  avatar?: RankAvatar;
};

type Props = {
  items: Item[];
};

export function RanksTable(props: Props) {
  const t = useT();
  return (
    <Card title={t("ranks.table_title")}>
      <div className="grid gap-1">
        {props.items.map((item) => (
          <div
            key={item.global_id}
            className="efhc-rank-card efhc-rank-row-compact"
            data-ranks-card="compact-row-32"
          >
            <div className="efhc-rank-position">{item.rank_pos}</div>
            <div className="efhc-rank-username efhc-rank-avatar-name" style={{ display: "flex", alignItems: "center", gap: ".3rem", minWidth: 0 }}>
              <RankAvatarVisual avatar={item.avatar} />
              <span>{rankProfileName(item.username, t("ranks.user_hidden_fallback"))}</span>
            </div>
            <div className="efhc-rank-generated">
              {item.total_generated_kwh} kWh
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}
