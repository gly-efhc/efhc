import { AdminThemedSelect } from "./AdminThemedSelect";
import { displayCoinSymbol } from "../../lib/coinDisplay";
import { adminGlobalIdValue, adminGlobalIdCaption } from "../../lib/adminGlobalIdDisplay";
import React, { useEffect, useMemo, useRef, useState } from "react";

import { adminUiErrorMessage } from "../../lib/adminError";
import { ApiError } from "../../lib/api";
import { newIdempotencyKey } from "../../lib/idempotency";
import {
  adminPath,
  ADMIN_SHOP_NFT_REQUESTS_ORDER_ID_DECISION_PATH,
  ADMIN_SHOP_NFT_REQUESTS_PATH,
  ADMIN_USERS_GLOBAL_ID_PATH,
} from "../../lib/api/generated/adminSeams";
import { downloadNativeAdminLog } from "../../services/adminLogExport.service";
import { useAdminPageGlobalIdSelection } from "../../hooks/admin/useAdminPageGlobalIdSelection";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { Button } from "../ui/Button";
import { Modal } from "../ui/Modal";
import { TelegramEmptyState } from "../ui/telegram/TelegramEmptyState";
import { TelegramInfoBlock } from "../ui/telegram/TelegramInfoBlock";
import { fitAdminLabel } from "./fitAdminLabel";
import { AdminListShell } from "./AdminListShell";
import { AdminKpiCard } from "./AdminDashboardUiKit";
import withdrawalStyles from "../../styles/admin-withdrawals.module.css";
import { AdminListExpandControl, useAdminListWindow } from "./AdminListWindow";
import { AdminCompactOperationList } from "./AdminCompactOperationList";
import type { DbId } from "../../types/db-id";
import { publicRecipientAddress } from "../../lib/ton/publicRecipientAddress";
import styles from "./AdminVipNftRequestsPanel.module.css";

export type VipNftRequest = {
  id: DbId;
  global_id: string;
  username?: string | null;
  status: string;
  item_code?: string | null;
  item_title?: string | null;
  payment_method?: string | null;
  expected_amount?: string | null;
  tx_hash?: string | null;
  /** Immutable per-order destination when an exact backend supports it. */
  delivery_wallet_address?: string | null;
  /** Forward-compatible payer snapshot; current v174.70 contract does not guarantee it. */
  payer_wallet_address?: string | null;
  created_at?: string | null;
  paid_at?: string | null;
  fulfilled_at?: string | null;
  nft_number?: string | null;
  nft_delivery?: {
    decision?: string;
    reason?: string;
    delivery_tx_hash?: string | null;
    decided_at?: string;
  } | null;
};

type NftRequestPage = {
  items: VipNftRequest[];
  next_cursor?: string | null;
  counts?: {
    total: number;
    waiting: number;
    issued: number;
    rejected: number;
  };
};

type BuyerWalletProfile = {
  global_id: string;
  ton_wallet?: string | null;
};

type StatusFilter = "waiting" | "issued" | "rejected" | "all";
type ExportFormat = "json" | "csv" | "txt" | "xlsx";

const VIP_ISSUANCE_STATUSES = new Set(["PAID_PENDING_MANUAL", "APPROVED", "FULFILLED", "REJECTED"]);
const VIP_DECISION_REASONS = {
  issued: "VIP NFT передан пользователю",
  rejected: "Заявка отклонена",
} as const;
type DecisionKind = keyof typeof VIP_DECISION_REASONS;

const VIP_NUMBER_REASON_RE = /(?:^|\s)\[VIP_NUMBER:(\d{4})\](?:\s|$)/i;
function issuedVipNumber(item: VipNftRequest | null | undefined): string {
  const direct = String(item?.nft_number || "").trim();
  if (/^(?!0000)\d{4}$/.test(direct)) return direct;
  const reason = String(item?.nft_delivery?.reason || "");
  const match = reason.match(VIP_NUMBER_REASON_RE);
  return match && match[1] !== "0000" ? match[1] : "";
}
function normalizedStatus(item: VipNftRequest): string {
  return String(item.status || "").trim().toUpperCase();
}

function isPaidIssuanceRequest(item: VipNftRequest): boolean {
  return VIP_ISSUANCE_STATUSES.has(normalizedStatus(item));
}

function matchesStatusFilter(item: VipNftRequest, filter: StatusFilter): boolean {
  const status = normalizedStatus(item);
  if (filter === "waiting") return status === "PAID_PENDING_MANUAL";
  if (filter === "issued") return status === "APPROVED" || status === "FULFILLED";
  if (filter === "rejected") return status === "REJECTED";
  return true;
}

function stateLabel(status: string): string {
  if (status === "PAID_PENDING_MANUAL") return "Ожидает выдачи";
  if (status === "APPROVED" || status === "FULFILLED") return "NFT выдан";
  if (status === "REJECTED") return "Заявка отклонена";
  return "Состояние заказа обновлено";
}

function paymentMethodLabel(value?: string | null): string {
  const method = String(value || "").trim().toUpperCase();
  return displayCoinSymbol(method);
}

function businessPriceD2(value?: string | null): string {
  const text = String(value || "").trim();
  if (!text) return "—";
  const match = text.match(/^(\d+)(?:\.(\d+))?$/);
  if (!match) return text;
  const fraction = match[2] || "";
  if (fraction.length > 2 && /[1-9]/.test(fraction.slice(2))) return text;
  return `${match[1]}.${fraction.slice(0, 2).padEnd(2, "0")}`;
}

function shortHash(value?: string | null): string {
  if (!value) return "Не указан";
  if (value.length < 18) return value;
  return `${value.slice(0, 8)}…${value.slice(-7)}`;
}

function humanDate(value?: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString();
}

function vipQueueTime(item: VipNftRequest): number {
  const parsed = Date.parse(String(item.paid_at || item.created_at || ""));
  return Number.isFinite(parsed) ? parsed : Number.MAX_SAFE_INTEGER;
}

function sortVipQueueOldestFirst(items: VipNftRequest[]): VipNftRequest[] {
  return [...items].sort((left, right) => {
    const timeDiff = vipQueueTime(left) - vipQueueTime(right);
    if (timeDiff !== 0) return timeDiff;
    return String(left.id).localeCompare(String(right.id), "en", { numeric: true });
  });
}

function requestAgeLabel(item: VipNftRequest): string {
  const since = vipQueueTime(item);
  if (!Number.isFinite(since) || since === Number.MAX_SAFE_INTEGER) return "возраст неизвестен";
  const diff = Math.max(0, Date.now() - since);
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 60) return `ждёт ${Math.max(1, minutes)} мин`;
  const hours = Math.floor(minutes / 60);
  const restMinutes = minutes % 60;
  if (hours < 24) return `ждёт ${hours} ч${restMinutes ? ` ${restMinutes} мин` : ""}`;
  const days = Math.floor(hours / 24);
  const restHours = hours % 24;
  return `ждёт ${days} д${restHours ? ` ${restHours} ч` : ""}`;
}

function normalizedSearch(value: string): string {
  return value.trim().toLowerCase();
}

function matchesSearch(item: VipNftRequest, query: string, linkedWallet = ""): boolean {
  if (!query) return true;
  return String(item.id).toLowerCase().includes(query)
    || String(item.global_id || "").toLowerCase().includes(query)
    || String(item.delivery_wallet_address || "").toLowerCase().includes(query)
    || String(item.payer_wallet_address || "").toLowerCase().includes(query)
    || String(linkedWallet || "").toLowerCase().includes(query);
}

export function AdminVipNftRequestsPanel({ refreshRevision = 0 }: { refreshRevision?: number }) {
  const request = useAdminLinkedTransport();
  // A profile read is keyed to the opened order, not transport callback identity.
  const requestRef = useRef(request);
  requestRef.current = request;
  const { selectedGlobalId, restored, rememberGlobalId, clearGlobalId } = useAdminPageGlobalIdSelection("vip-nft");
  const [filter, setFilter] = useState<StatusFilter>("waiting");
  const [items, setItems] = useState<VipNftRequest[]>([]);
  const [counts, setCounts] = useState({ total: 0, waiting: 0, issued: 0, rejected: 0 });
  const [selectedId, setSelectedId] = useState<DbId | null>(null);
  const [decisionOpen, setDecisionOpen] = useState(false);
  const [reasonKind, setReasonKind] = useState<DecisionKind | "">("");
  const [deliveryHash, setDeliveryHash] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [buyerWallet, setBuyerWallet] = useState<{ globalId: string; address: string } | null>(null);
  const [buyerWalletLoading, setBuyerWalletLoading] = useState(false);
  const [searchInput, setSearchInput] = useState("");
  const [searchRestored, setSearchRestored] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [exporting, setExporting] = useState<ExportFormat | "">("");
  const deciding = useRef(false);
  const loadSequence = useRef(0);
  const requestWindow = useAdminListWindow(items, `${filter}|${searchQuery}`);

  const selected = useMemo(
    () => items.find((item) => item.id === selectedId) || null,
    [items, selectedId],
  );
  const orderDeliveryWallet = String(selected?.delivery_wallet_address || "").trim();
  const payerWallet = String(selected?.payer_wallet_address || "").trim();
  // Snapshot precedence is strict: malformed stored addresses must not be
  // silently replaced with the current account wallet. The profile fallback
  // is permitted only for a legacy order that has no wallet snapshot.
  const selectedGlobalIdValue = String(selected?.global_id || "");
  const verifiedLinkedWallet = buyerWallet && buyerWallet.globalId === selectedGlobalIdValue ? buyerWallet.address : "";
  const effectiveDeliveryWallet = orderDeliveryWallet || payerWallet || verifiedLinkedWallet;
  const publicDeliveryWallet = publicRecipientAddress(effectiveDeliveryWallet);
  const deliveryWalletSource = orderDeliveryWallet
    ? "order"
    : payerWallet
      ? "payer"
      : "verified-fallback";

  useEffect(() => {
    let active = true;
    const globalId = selected?.global_id;
    setBuyerWallet(null);
    if (!decisionOpen || !globalId || orderDeliveryWallet || payerWallet) {
      setBuyerWalletLoading(false);
      return () => { active = false; };
    }
    setBuyerWalletLoading(true);
    void requestRef.current<BuyerWalletProfile>(
      adminPath(ADMIN_USERS_GLOBAL_ID_PATH, { global_id: globalId }),
      "GET",
      {},
      "live",
    ).then((profile) => {
      if (!active || String(profile.global_id || "") !== String(globalId)) return;
      setBuyerWallet({ globalId: String(globalId), address: String(profile.ton_wallet || "").trim() });
    }).catch(() => {
      if (!active) return;
      setBuyerWallet(null);
    }).finally(() => {
      if (active) setBuyerWalletLoading(false);
    });
    return () => { active = false; };
  }, [decisionOpen, selected?.global_id, selected?.id, orderDeliveryWallet, payerWallet]);

  async function fetchAll(status: string, globalId = ""): Promise<{ items: VipNftRequest[]; counts: typeof counts }> {
    const collected: VipNftRequest[] = [];
    const knownIds = new Set<string>();
    const seenCursors = new Set<string>();
    let cursor = "";
    let nextCounts = counts;

    while (true) {
      const params = new URLSearchParams();
      params.set("limit", "200");
      if (status) params.set("status", status);
      if (globalId) params.set("global_id", globalId);
      if (cursor) params.set("cursor", cursor);
      const page = await request<NftRequestPage>(
        `${ADMIN_SHOP_NFT_REQUESTS_PATH}?${params.toString()}`,
        "GET",
      );
      for (const item of page.items || []) {
        if (globalId && String(item.global_id || "").trim() !== globalId) {
          throw new Error("admin_vip_nft_export_scope_violation");
        }
        const key = String(item.id);
        if (knownIds.has(key)) continue;
        knownIds.add(key);
        collected.push(item);
      }
      if (page.counts) nextCounts = page.counts;
      const next = String(page.next_cursor || "").trim();
      if (!next || seenCursors.has(next)) break;
      seenCursors.add(next);
      cursor = next;
    }

    const issuanceItems = sortVipQueueOldestFirst(collected.filter(isPaidIssuanceRequest));
    const derivedCounts = {
      total: issuanceItems.length,
      waiting: issuanceItems.filter((item) => normalizedStatus(item) === "PAID_PENDING_MANUAL").length,
      issued: issuanceItems.filter((item) => ["APPROVED", "FULFILLED"].includes(normalizedStatus(item))).length,
      rejected: issuanceItems.filter((item) => normalizedStatus(item) === "REJECTED").length,
    };
    return { items: issuanceItems, counts: derivedCounts };
  }

  async function load() {
    const sequence = ++loadSequence.current;
    setBusy(true);
    setNotice("");
    try {
      const query = normalizedSearch(searchQuery);
      const exactGlobalId = /^\d{10}$/.test(searchQuery.trim()) ? searchQuery.trim() : "";
      const result = await fetchAll("", exactGlobalId);
      const linkedWallets = query && !exactGlobalId ? await resolveAuditWallets(result.items, true) : new Map<string, string>();
      const visible = exactGlobalId
        ? result.items.filter((item) => matchesStatusFilter(item, filter))
        : query
          ? result.items.filter((item) => matchesSearch(
              item,
              query,
              linkedWallets.get(String(item.global_id || "")) || "",
            ))
          : result.items.filter((item) => matchesStatusFilter(item, filter));
      if (sequence !== loadSequence.current) return false;
      if (exactGlobalId) rememberGlobalId(exactGlobalId);
      setItems(visible);
      setCounts(result.counts);
      requestWindow.collapse();

      setSelectedId(null);
      setDecisionOpen(false);
      return true;
    } catch (caught: unknown) {
      if (sequence === loadSequence.current) setNotice(adminUiErrorMessage(caught));
      return false;
    } finally {
      if (sequence === loadSequence.current) setBusy(false);
    }
  }

  useEffect(() => {
    if (!restored) return;
    const remembered = String(selectedGlobalId || "");
    setSearchInput(remembered);
    setSearchQuery(remembered);
    setSearchRestored(true);
  }, [restored]);

  useEffect(() => {
    if (searchRestored) void load();
  }, [filter, searchQuery, searchRestored, refreshRevision]);

  function openDecision(item: VipNftRequest) {
    setSelectedId(item.id);
    setDecisionOpen(true);
    setReasonKind(normalizedStatus(item) === "PAID_PENDING_MANUAL" ? "issued" : "");
    setBuyerWallet(null);
    setDeliveryHash(item.nft_delivery?.delivery_tx_hash || "");
    setNotice("");
  }

  function closeDecision() {
    setDecisionOpen(false);
    setSelectedId(null);
    setBuyerWallet(null);
    setReasonKind("");
    setDeliveryHash("");
  }

  async function decide(decision: DecisionKind) {
    if (!selected || busy || deciding.current || normalizedStatus(selected) !== "PAID_PENDING_MANUAL") return;
    // The server is the authority for the exact order recipient. A temporary
    // display-wallet fetch must not silently suppress a submitted transaction ID.
    if (decision === "issued" && !deliveryHash.trim()) {
      setNotice("Введите ID транзакции.");
      return;
    }
    if (reasonKind !== decision) {
      setNotice("Выберите комментарий для этого решения.");
      return;
    }
    const cleanedReason = VIP_DECISION_REASONS[decision];
    deciding.current = true;
    setBusy(true);
    setNotice("");
    try {
      const result = await request<{ ok?: boolean; status?: string; message?: string }>(
        adminPath(ADMIN_SHOP_NFT_REQUESTS_ORDER_ID_DECISION_PATH, {
          order_id: selected.id,
        }),
        "POST",
        {
          body: {
            decision,
            reason: cleanedReason,
            delivery_tx_hash: decision === "issued" ? deliveryHash.trim() || null : null,
          },
          idempotencyKey: newIdempotencyKey(),
        },
      );
      const expectedStatus = decision === "issued" ? "APPROVED" : "REJECTED";
      if (result.ok !== true || result.status !== expectedStatus) {
        throw new Error("NFT_REQUEST_DECISION_UNCONFIRMED");
      }
      const decidedId = selected.id;
      setItems((previous) => previous.flatMap((item) => {
        if (item.id !== decidedId) return [item];
        const updated = { ...item, status: expectedStatus };
        return matchesStatusFilter(updated, filter) ? [updated] : [];
      }));
      closeDecision();
      if (await load()) setNotice(result.message || "Решение сохранено.");
    } catch (caught: unknown) {
      const code = caught instanceof ApiError ? (caught.payload as {detail?: string} | undefined)?.detail || caught.code : undefined;
      const errors: Record<string, string> = {
        NFT_REQUEST_WRONG_RECIPIENT: "Неправильный получатель",
        NFT_REQUEST_TRANSACTION_ID_INVALID: "Неправильный ID транзакции",
        NFT_REQUEST_TRANSACTION_NOT_FOUND: "Передача NFT по этому ID не найдена",
        NFT_REQUEST_TRANSACTION_UNAVAILABLE: "Не удалось получить данные транзакции. Повторите попытку.",
        NFT_REQUEST_RECIPIENT_UNAVAILABLE: "Кошелёк получателя не определён",
      };
      setNotice(code && errors[code] ? errors[code] : adminUiErrorMessage(caught));
    } finally {
      deciding.current = false;
      setBusy(false);
    }
  }

  async function resolveAuditWallets(rows: VipNftRequest[], includeAllLinked = false): Promise<Map<string, string>> {
    const map = new Map<string, string>();
    const globalIds = [...new Set(rows
      .filter((item) => includeAllLinked
        || (!String(item.delivery_wallet_address || "").trim() && !String(item.payer_wallet_address || "").trim()))
      .map((item) => String(item.global_id || "").trim())
      .filter(Boolean))];

    for (let offset = 0; offset < globalIds.length; offset += 8) {
      const batch = globalIds.slice(offset, offset + 8);
      await Promise.all(batch.map(async (globalId) => {
        try {
          const profile = await request<BuyerWalletProfile>(
            adminPath(ADMIN_USERS_GLOBAL_ID_PATH, { global_id: globalId }),
            "GET",
          );
          map.set(globalId, String(profile.ton_wallet || "").trim());
        } catch {
          map.set(globalId, "");
        }
      }));
    }
    return map;
  }

  const confirmedAuditId = String(selectedGlobalId || "");
  const auditExportScopeReady = searchRestored && !busy && searchInput.trim() === searchQuery.trim() &&
    ((!searchQuery.trim() && !confirmedAuditId) ||
      (/^\d{10}$/.test(confirmedAuditId) && confirmedAuditId === searchQuery.trim()));

  async function exportAudit(format: ExportFormat) {
    if (exporting || !auditExportScopeReady) return;
    setExporting(format);
    setNotice("");
    try {
      const scopedGlobalId = /^\d{10}$/.test(String(selectedGlobalId || "")) ? String(selectedGlobalId) : "";
      const outcome = await downloadNativeAdminLog({
        scope: "vip_issuance", format, rows: "all", global_id: scopedGlobalId || undefined,
        vip_status: scopedGlobalId ? filter : "all",
      });
      if (outcome === "requested") setNotice("Файл подготовлен. Запрос на скачивание передан.");
    } catch (caught: unknown) {
      setNotice(adminUiErrorMessage(caught));
    } finally {
      setExporting("");
    }
  }

  const searchActive = Boolean(normalizedSearch(searchQuery));

  return (
    <div
      className="space-y-[14px]"
      data-admin-vip-nft-requests="shop-orders-v211"
      data-admin-vip-delivery-wallet="order-then-payer-then-linked-fallback"
      data-admin-vip-queue-first="true"
      data-admin-vip-queue-fifo="oldest-first"
      data-admin-vip-decision-ui="payout-style-modal"
      data-admin-vip-page-size="20"
      data-admin-vip-search="global-id-order-id-ton-wallet"
      data-admin-selected-global-id={selectedGlobalId || "none"}
      data-admin-vip-audit-export="json-csv-txt-xlsx"
      data-admin-vip-auto-open-next="false"
      data-admin-vip-unpaid-orders="nonexistent"
      data-admin-vip-search-mode="partial-substring"
    >
      <div
        className="efhc-admin-withdraw-summary-grid efhc-admin-withdraw-mobile_kpis"
        data-admin-vip-nft-map="v211-top-summary"
        data-admin-vip-summary-position="top-v211"
        data-admin-vip-owner-correction="v354"
      >
        {([
          ["vip-nft-summary-total", "Всего заявок", counts.total],
          ["vip-nft-summary-waiting", "Ожидают выдачи", counts.waiting],
          ["vip-nft-summary-issued", "Выдано", counts.issued],
          ["vip-nft-summary-rejected", "Отклонено", counts.rejected],
        ] as const).map(([id, label, value]) => (
          <AdminKpiCard key={id} instanceId={id} eamFamily="EAM-ADMIN-017" visualPrimitive="ADMIN_SUMMARY_KPI" label={label} value={value} tone="neutral" />
        ))}
      </div>

      <section className="space-y-3" aria-label="Поиск и экспорт заявок VIP NFT">
        <div className="grid grid-cols-2 items-end" data-admin-vip-search-panel="compact" data-admin-search-geometry="global-id-compact-search" style={{ gridTemplateColumns: "repeat(2,minmax(0,1fr))", gap: ".45rem" }}>
          <label className={`${styles.searchLabel} col-span-2`} htmlFor="vipIssuanceSearch">Поиск заявки</label>
          <input
            id="vipIssuanceSearch"
            className="efhc-input col-span-2 w-full"
            value={searchInput}
            placeholder="Global ID, ShopOrder ID или TON-кошелёк"
            onChange={(event) => setSearchInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") setSearchQuery(searchInput.trim());
            }}
            aria-label="Поиск заявки VIP NFT по Global ID, ShopOrder ID или TON-кошельку"
            style={{ minHeight: "2.25rem", padding: ".52rem .62rem", borderRadius: ".68rem" }}
          />
          <Button
            className="w-full min-w-0"
            variant="secondary"
            disabled={busy || (!searchInput && !searchQuery && !selectedGlobalId)}
            onClick={() => {
              clearGlobalId();
              setSearchInput("");
              setSearchQuery("");
            }}
            style={{ minHeight: "2.25rem", padding: ".52rem .68rem", borderRadius: ".68rem" }}
          >
            Сбросить
          </Button>
          <Button
            className="w-full min-w-0"
            variant="secondary"
            disabled={busy || !searchInput.trim()}
            onClick={() => setSearchQuery(searchInput.trim())}
            style={{ minHeight: "2.25rem", padding: ".52rem .68rem", borderRadius: ".68rem" }}
          >
            Найти
          </Button>
        </div>

        <div
          className="efhc-admin-vip-export efhc-admin-vip-export-v442"
          data-admin-vip-audit-download="filtered-audit-download"
          data-admin-vip-export-transport="GET /admin/shop/nft-requests paginated"
        >
          {(["json", "csv", "txt", "xlsx"] as ExportFormat[]).map((format) => (
            <Button
              key={format}
              className="w-full min-w-0"
              variant="secondary"
              disabled={Boolean(exporting) || !auditExportScopeReady}
              onClick={() => void exportAudit(format)}
              aria-busy={exporting === format}
            >
              {format.toUpperCase()}
            </Button>
          ))}
        </div>

      </section>

      <AdminListShell title="Заявки на выдачу VIP NFT">
        <div className={`grid min-w-0 gap-1 ${withdrawalStyles.statusControls}`} data-admin-status-filter-layout="segmented-four" role="group" aria-label="Статус заявки VIP NFT">
          {([
            ["all", "Все"],
            ["waiting", "В ожидании"],
            ["issued", "Выдано"],
            ["rejected", "Отклонено"],
          ] as Array<[StatusFilter, string]>).map(([key, label]) => (
            <Button
              key={key}
              className="min-w-0"
              variant={!searchActive && filter === key ? "primary" : "secondary"}
              aria-pressed={!searchActive && filter === key}
              disabled={busy}
              onClick={() => {
                closeDecision();
                setSearchInput("");
                setSearchQuery("");
                setFilter(key);
              }}
            >
              <span className={`efhc-admin-control-label ${withdrawalStyles.statusLabel}`} ref={fitAdminLabel}>{label}</span>
            </Button>
          ))}
        </div>

        {items.length ? (
          <div className={styles.queue} data-admin-vip-request-list="fifo-oldest-first">
            <AdminCompactOperationList
              className="efhc-admin-withdrawal-payout-list"
              rows={requestWindow.visibleItems.map((item) => ({
                id: item.id,
                operation: `#${item.id} · ${stateLabel(item.status)}`,
                amount: `${businessPriceD2(item.expected_amount)}${item.payment_method ? ` ${paymentMethodLabel(item.payment_method)}` : ""}`,
                subject: `${adminGlobalIdCaption(item.global_id)}${issuedVipNumber(item) ? ` · VIP #${issuedVipNumber(item)}` : ""}`,
                time: `${humanDate(item.paid_at || item.created_at)} · ${requestAgeLabel(item)}`,
                onClick: () => openDecision(item),
                ariaLabel: `Открыть заявку VIP NFT ${item.id}`,
              }))}
            />
            <AdminListExpandControl
              shown={requestWindow.visibleCount}
              total={requestWindow.totalCount}
              hasServerMore={false}
              loadingMore={busy}
              onExpand={requestWindow.expand}
              onCollapse={requestWindow.collapse}
              className="mt-3"
            />
          </div>
        ) : (
          <TelegramEmptyState
            title={searchActive ? "Заявка не найдена" : "Заявок в этом разделе нет"}
            detail={searchActive
              ? "Проверьте Global ID, ShopOrder ID или TON-адрес кошелька и повторите поиск."
              : "Новые оплаченные VIP NFT появятся здесь автоматически."}
          />
        )}
      </AdminListShell>

      <Modal
        open={decisionOpen && selected !== null}
        onClose={closeDecision}
        closeDisabled={busy}
        title={selected ? `Заявка VIP NFT #${selected.id}` : "Заявка VIP NFT"}
      >
        {selected ? (
          <div className={styles.decision} data-admin-vip-decision-modal="v211">
            <section className={styles.wallet} data-admin-vip-wallet-destination="v211" data-wallet-source={deliveryWalletSource}>
              <span className={styles.label}>Кошелёк выдачи VIP NFT</span>
              <code className={styles.address} data-admin-vip-wallet-address="full">
                {buyerWalletLoading && !orderDeliveryWallet && !payerWallet
                  ? "Загружаем подтверждённый кошелёк…"
                  : publicDeliveryWallet || "Криптокошелёк назначения не определён"}
              </code>
              <Button
                className="w-full min-w-0"
                variant="secondary"
                disabled={!publicDeliveryWallet || buyerWalletLoading}
                onClick={async () => {
                  if (!publicDeliveryWallet) return;
                  try {
                    if (!navigator.clipboard?.writeText) throw new Error("clipboard_unavailable");
                    await navigator.clipboard.writeText(publicDeliveryWallet);
                    setNotice("Кошелёк выдачи VIP NFT скопирован.");
                  } catch {
                    setNotice("Не удалось скопировать адрес кошелька.");
                  }
                }}
              >
                Копировать адрес
              </Button>
            </section>

            <dl className={styles.details}>
              <div><dt>Global ID</dt><dd>{adminGlobalIdValue(selected.global_id)}</dd></div>
              <div><dt>Пользователь</dt><dd>{selected.username ? `@${selected.username}` : "Username не указан"}</dd></div>
              {issuedVipNumber(selected) ? <div><dt>Номер VIP NFT</dt><dd>#{issuedVipNumber(selected)}</dd></div> : null}
              <div><dt>Цена покупки</dt><dd>{`${businessPriceD2(selected.expected_amount)} ${paymentMethodLabel(selected.payment_method)}`.trim()}</dd></div>
              <div><dt>Платёж</dt><dd>{String(selected.payment_method || "").toUpperCase() === "EFHC"
                ? "Оплачено внутренним балансом EFHC"
                : selected.tx_hash ? `Оплачено · ${shortHash(selected.tx_hash)}` : "Оплачено"}</dd></div>
              <div><dt>Дата оплаты</dt><dd>{humanDate(selected.paid_at)}</dd></div>
              <div><dt>Состояние</dt><dd>{stateLabel(selected.status)}</dd></div>
            </dl>

            {selected.nft_delivery?.reason || selected.nft_delivery?.delivery_tx_hash || selected.nft_delivery?.decided_at ? (
              <dl className={styles.details} data-admin-vip-terminal-audit="read-only-terminal-audit">
                <div><dt>Решение администратора</dt><dd>{selected.nft_delivery?.reason || "—"}</dd></div>
                <div><dt>Решено</dt><dd>{humanDate(selected.nft_delivery?.decided_at)}</dd></div>
                <div><dt>Выполнено</dt><dd>{humanDate(selected.fulfilled_at)}</dd></div>
                <div><dt>ID транзакции</dt><dd>{selected.nft_delivery?.delivery_tx_hash || "Не указан"}</dd></div>
              </dl>
            ) : null}

            {normalizedStatus(selected) === "PAID_PENDING_MANUAL" ? (
              <div className={styles.controls}>
                <label className="grid gap-1">
                  <span className={styles.label}>Комментарий администратора</span>
                  <AdminThemedSelect aria-label="Комментарий администратора"
                    className="efhc-input w-full min-w-0"
                    value={reasonKind}
                    onChange={(event) => {
                      const value = event.target.value;
                      setReasonKind(value === "issued" || value === "rejected" ? value : "");
                      if (value === "rejected") setDeliveryHash("");
                    }}
                    disabled={busy}
                  >
                    <option value="">Выберите комментарий</option>
                    <option value="issued">{VIP_DECISION_REASONS.issued}</option>
                    <option value="rejected">{VIP_DECISION_REASONS.rejected}</option>
                  </AdminThemedSelect>
                </label>
                <label className="grid gap-1">
                  <span className={styles.label}>ID транзакции</span>
                  <input
                    className="efhc-input w-full min-w-0"
                    value={deliveryHash}
                    onChange={(event) => setDeliveryHash(event.target.value)}
                    disabled={busy || reasonKind === "rejected"}
                    placeholder="ID транзакции"
                    maxLength={128}
                  />
                </label>
                <p className={styles.decisionHint} data-empty={reasonKind !== "rejected" ? "true" : undefined}>Оплата не возвращается автоматически.</p>
                <div className={styles.actions}>
                  <Button className="min-w-0"
                    disabled={busy || reasonKind === "rejected"}
                    onClick={() => void decide("issued")}>
                    Подтвердить выдачу
                  </Button>
                  <Button className="min-w-0" variant="secondary"
                    disabled={busy || reasonKind !== "rejected"}
                    onClick={() => void decide("rejected")}>
                    Отклонить
                  </Button>
                </div>
              </div>
            ) : null}
            <p className={styles.feedback} data-admin-feedback="notice" data-empty={!notice ? "true" : undefined} role="status">{notice}</p>
          </div>
        ) : null}
      </Modal>

      {notice && !decisionOpen ? (
        <TelegramInfoBlock title="Результат действия">
          <p className="text-sm">{notice}</p>
        </TelegramInfoBlock>
      ) : null}
    </div>
  );
}
