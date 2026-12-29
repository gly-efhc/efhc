import { AdminThemedSelect } from "../../components/admin/AdminThemedSelect";
import { publicRecipientAddress } from "../../lib/ton/publicRecipientAddress";
import { displayCoinSymbol } from "../../lib/coinDisplay";
import { adminGlobalIdCaption } from "../../lib/adminGlobalIdDisplay";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/router";

import { AdminPage } from "../../components/admin/AdminPage";
import { AdminCompactOperationList } from "../../components/admin/AdminCompactOperationList";
import { AdminListExpandControl, useAdminListWindow } from "../../components/admin/AdminListWindow";
import { AdminSectionCard } from "../../components/admin/AdminSectionCard";
import { AdminKpiCard } from "../../components/admin/AdminDashboardUiKit";
import { AdminDecimalText } from "../../components/admin/AdminDecimalText";
import { Button } from "../../components/ui/Button";
import { Modal } from "../../components/ui/Modal";
import { AdminShopPriceTable, type PriceField } from "../../features/admin/AdminShopPriceTable";
import { useT } from "../../hooks/useT";
import { newIdempotencyKey } from "../../lib/idempotency";
import { TelegramEmptyState } from "../../components/ui/telegram/TelegramEmptyState";
import {
  adminApiRequest as requestAdminLive,
  adminPath,
  ADMIN_SHOP_ORDERS_PATH,
  ADMIN_SHOP_ORDERS_STATUS_COUNTERS_PATH,
  ADMIN_SHOP_ITEMS_PATH,
  ADMIN_SHOP_ORDER_ORDER_ID_PATH,
  ADMIN_SHOP_ITEMS_SET_PRICE_PATH,
  ADMIN_SHOP_ITEMS_STATUS_PATH,
  ADMIN_SHOP_VIP_NUMBERS_OWNED_PATH,
  ADMIN_SHOP_VIP_NUMBERS_OCCUPIED_PATH,
  ADMIN_USERS_RESOLVE_PROVIDER_PATH,
} from "../../lib/api/generated/adminSeams";
import { adminUiErrorMessage } from "../../lib/adminError";
import { useAdminPageGlobalIdSelection } from "../../hooks/admin/useAdminPageGlobalIdSelection";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { dbIdFromApi, type DbId } from "../../types/db-id";
import { downloadNativeAdminLog } from "../../services/adminLogExport.service";
import type { AdminLogExportFormat, AdminLogExportRows } from "../../services/adminLogExport.service";

type AdminOrdersResponse = {
  items?: Array<Record<string, unknown>>;
  next_cursor?: string | null;
};

type CatalogItem = {
  id?: DbId;
  sku: string;
  code?: string;
  title: string;
  description: string | null;
  translations?: Record<string, { title?: string; description?: string }>;
  item_type: string;
  active?: boolean;
  is_active?: boolean;
  status?: string;
  quantity_efhc?: string;
  image_url?: string;
  price_efhc?: string;
  price_ton?: string;
  price_usdt?: string;
  reference_price_ton?: string;
  reference_price_usdt?: string;
  reference_price_efhc?: string;
  discount_percent_ton?: number | null;
  discount_percent_usdt?: number | null;
  discount_percent_efhc?: number | null;
  pay_currencies?: string[];
  category?: string;
  badge?: string;
  action_mode?: string;
  external_url?: string;
  delivery_mode?: string;
  sort_order?: number;
  created_at?: string | null;
  updated_at?: string | null;
  history_count?: number;
  history_tail?: Array<Record<string, unknown>>;
  methods: Record<string, { price?: string }> | null;
};

type VipMapRow = {
  number: string;
  state: "available" | "unavailable" | "occupied" | "not-listed";
  owner: string;
  deliveryWallet: string;
};

async function readOwnedVipMap(globalId: string, signal?: AbortSignal): Promise<VipMapRow[]> {
  const params = new URLSearchParams({ global_id: globalId });
  const result = await requestAdminLive<{global_id: string; numbers: unknown}>(
    `${ADMIN_SHOP_VIP_NUMBERS_OWNED_PATH}?${params}`, "GET", { signal },
  );
  if (
    result?.global_id !== globalId
    || !Array.isArray(result.numbers)
    || result.numbers.some(number => typeof number !== "string" || !/^(?!0000)[0-9]{4}$/.test(number))
    || new Set(result.numbers).size !== result.numbers.length
  ) {
    throw new Error("VIP_NUMBER_OWNERSHIP_UNAVAILABLE");
  }
  return result.numbers.map(number => ({ number, state: "occupied", owner: globalId, deliveryWallet: "" }));
}

type AdminOrderCounters = {
    total: number;
    pending: number;
    paid_auto: number;
    pending_manual: number;
    approved: number;
    rejected: number;
    cancelled: number;
  analytics?: {
    confirmed_count: number;
    packages_count: number;
    vip_count: number;
    awaiting_nft_count: number;
    gram_revenue: string;
    gram_legacy_count?: number;
    usdt_revenue: string;
    internal_efhc: string;
    refund_evidence_available?: boolean;
  };
};

type AdminOrder = {
  order_id: DbId;
  global_id?: string | null;
  status: string;
  type: string;
  item_code?: string | null;
  item_title?: string | null;
  payment_method?: string | null;
  quantity_efhc?: string | null;
  expected_amount?: string | null;
  paid_amount?: string | null;
  paid_asset?: string | null;
  paid_precision?: number | null;
  tx_hash?: string | null;
  memo?: string | null;
  payment_error_log?: string | null;
  fulfillment_state?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  paid_at?: string | null;
  fulfilled_at?: string | null;
};

const FIXED_EFHC_PACKAGE_QUANTITIES = ["10", "50", "100", "150", "200", "250", "300", "350", "500", "750", "1000", "1500", "2000", "2500", "3000"] as const;
const CUSTOM_EFHC_PACKAGE_CODE = "EFHC_PACKAGE_CUSTOM";
const CUSTOM_EFHC_PACKAGE_TITLE = "Обмен EFHCm";
const VIP_SELECTED_PRICE_SUFFIX = "_SELECTED_PRICE";
const VIP_NUMBER_MARKER = "_NUMBER_";

const VIP_FIXED_IMAGE_URL = "/assets/efhc/efhc_vip_nft_0000.jpg";
function fixedPackageImage(quantity: string): string {
  return ["10", "100", "250", "500", "750", "1000"].includes(quantity)
    ? `/assets/efhc/shop/efhc-package-${quantity}.svg`
    : "/assets/efhc/efhc_coin_256.png";
}


function catalogCode(item: CatalogItem): string {
  return String(item.code || item.sku || "").trim();
}


function ownerShopCatalogPositions(catalog: CatalogItem[]): CatalogItem[] {
  const packages = FIXED_EFHC_PACKAGE_QUANTITIES.map((slot) => {
    const stableCode = `EFHC_PACKAGE_${slot}`;
    const existing = catalog.find((item) => String(item.item_type || "").trim().toUpperCase() === "EFHC_PACKAGE" && catalogCode(item).toUpperCase() === stableCode);
    if (existing) return { ...existing, title: `${slot} EFHCm` };
    return {
      sku: stableCode, code: stableCode, title: `${slot} EFHCm`, description: null, item_type: "EFHC_PACKAGE",
      is_active: false, status: "hidden", quantity_efhc: `${slot}.00000000`, image_url: fixedPackageImage(slot),
      price_efhc: "", price_ton: "", price_usdt: "", pay_currencies: ["TON", "USDT"],
      category: "efhc", badge: "", action_mode: "checkout", external_url: "", delivery_mode: "bank_credit",
      sort_order: Number(slot), methods: null,
    } satisfies CatalogItem;
  });
  const customExisting = catalog.find((item) => String(item.item_type || "").trim().toUpperCase() === "EFHC_PACKAGE" && catalogCode(item).toUpperCase() === CUSTOM_EFHC_PACKAGE_CODE);
  const custom = customExisting ? { ...customExisting, title: CUSTOM_EFHC_PACKAGE_TITLE } : ({
    sku: CUSTOM_EFHC_PACKAGE_CODE, code: CUSTOM_EFHC_PACKAGE_CODE, title: CUSTOM_EFHC_PACKAGE_TITLE,
    description: "Ручной выбор количества EFHCm по курсу за 1 EFHCm.", item_type: "EFHC_PACKAGE",
    is_active: false, status: "hidden", quantity_efhc: undefined, image_url: "/assets/efhc/efhc_coin_256.png",
    price_efhc: "", price_ton: "", price_usdt: "", pay_currencies: ["TON", "USDT"], category: "efhc", badge: "",
    action_mode: "checkout", external_url: "", delivery_mode: "bank_credit", sort_order: 4000, methods: null,
  } satisfies CatalogItem);
  const vip = ["EFHC_VIP_NFT_ANY", "EFHC_VIP_NFT"].map(code => catalog.find(item => catalogCode(item).toUpperCase() === code && item.item_type.trim().toUpperCase() === "NFT_VIP")).find(Boolean) || ({
    sku: "EFHC_VIP_NFT_ANY", code: "EFHC_VIP_NFT_ANY", title: "EFHC VIP NFT", description: null, item_type: "NFT_VIP",
    is_active: false, status: "hidden", quantity_efhc: undefined, image_url: VIP_FIXED_IMAGE_URL,
    price_efhc: "", price_ton: "", price_usdt: "",
    pay_currencies: ["TON", "USDT", "EFHC"], category: "vip", badge: "", action_mode: "checkout", external_url: "",
    delivery_mode: "manual", sort_order: 5000, methods: null,
  } satisfies CatalogItem);
  return [...packages, custom, vip];
}

function vipNumberFromCatalog(item: CatalogItem, baseCode: string): string {
  const code = catalogCode(item);
  if (!["EFHC_VIP_NFT_ANY", "EFHC_VIP_NFT"].includes(baseCode)) return "";
  const prefix = ["EFHC_VIP_NFT_ANY", "EFHC_VIP_NFT"].map(parent => parent + VIP_NUMBER_MARKER).find(value => code.startsWith(value));
  const number = prefix ? code.slice(prefix.length) : "";
  return /^\d{4}$/.test(number) && number !== "0000" ? number : "";
}

function isOwnedVipNumberItem(item: CatalogItem): boolean {
  const status = statusOf(item).toLowerCase();
  return ["sold", "owned", "issued", "occupied"].includes(status);
}

function statusOf(item: CatalogItem): string {
  return item.status || ((item.active ?? item.is_active) ? "live" : "hidden");
}

// One generation per immutable read scope; stale responses have no authority.
function createOrderReadEpoch() {
  let generation = 0;
  const claimed = new Set<string>();
  return {
    begin() { generation += 1; claimed.clear(); return generation; },
    current() { return generation; },
    isCurrent(token: number) { return token === generation; },
    claim(token: number, cursor: string) {
      if (token !== generation || claimed.has(cursor)) return false;
      claimed.add(cursor);
      return true;
    },
    retry(token: number, cursor: string) {
      if (token === generation) claimed.delete(cursor);
    },
  };
}

function provenOrder(row: Record<string, unknown>): AdminOrder {
  const orderId = dbIdFromApi(row.order_id ?? row.id);
  const globalId = String(row.global_id ?? "");
  if (!/^\d{10}$/.test(globalId) || !row.paid_at ||
      typeof row.paid_amount !== "string" ||
      !["TON", "USDT", "EFHC"].includes(String(row.paid_asset))) {
    throw new Error("ADMIN_ORDER_PROOF_INVALID");
  }
  return {
    ...(row as unknown as AdminOrder), order_id: orderId,
    global_id: globalId, type: String(row.type ?? row.item_type ?? ""),
  };
}

function orderStatusLabel(status: string): string {
  switch (status.toUpperCase()) {
    case "PAID_AUTO": return "Оплачен";
    case "PAID_PENDING_MANUAL": return "Ожидает выдачи";
    case "APPROVED":
    case "FULFILLED": return "Выполнен";
    case "REJECTED": return "Выдача отклонена";
    case "CANCELED":
    case "CANCELLED": return "Отменён";
    default: return "Статус не определён";
  }
}

function orderDate(value: string | null | undefined): string {
  const date = new Date(value || "");
  if (!Number.isFinite(date.getTime())) return "—";
  return date.toLocaleString("ru-RU", {
    day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit", timeZone: "UTC",
  }) + " UTC";
}

function orderAmount(row: AdminOrder): string {
  return `${row.paid_amount} ${displayCoinSymbol(row.paid_asset)}`;
}

function isExactGlobalId(value: string): boolean {
  return /^\d{10}$/.test(value.trim());
}

export default function AdminShopPage() {
  const router = useRouter();
  const adminApiRequest = useAdminLinkedTransport();
  const { selectedGlobalId, restored, rememberGlobalId, clearGlobalId } = useAdminPageGlobalIdSelection("shop");
  const t = useT();
  const [orders, setOrders] = useState<AdminOrder[]>([]);
  const orderReadEpoch = useRef(createOrderReadEpoch());
  const ownerReadEpoch = useRef(createOrderReadEpoch());
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [ordersLoaded, setOrdersLoaded] = useState(false);
  const [ordersError, setOrdersError] = useState(false);
  const [ordersCursor, setOrdersCursor] = useState<string | null>(null);
  const [ordersLoadingMore, setOrdersLoadingMore] = useState(false);
  const [ordersExportRows, setOrdersExportRows] = useState<AdminLogExportRows>("100");
  const [ordersExporting, setOrdersExporting] = useState<AdminLogExportFormat | null>(null);
  const [orderCounters, setOrderCounters] = useState<AdminOrderCounters | null>(null);
  const [catalog, setCatalog] = useState<CatalogItem[]>([]);
  const [catalogReady, setCatalogReady] = useState(false);
  const [selectedOrder, setSelectedOrder] = useState<AdminOrder | null>(null);
  const [searchedOrder, setSearchedOrder] = useState<AdminOrder | null>(null);
  const [selectedUserOrders, setSelectedUserOrders] = useState<AdminOrder[]>([]);
  const [selectedUserOrdersCursor, setSelectedUserOrdersCursor] = useState<string | null>(null);
  const [selectedUserOrdersLoading, setSelectedUserOrdersLoading] = useState(false);
  const restoredOrderSearch = useRef(false);
  const [searchedGlobalId, setSearchedGlobalId] = useState("");
  const [userSearchState, setUserSearchState] = useState<"idle" | "invalid" | "loading" | "found" | "empty" | "error">("idle");
  const [userOrdersExporting, setUserOrdersExporting] = useState<AdminLogExportFormat | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [orderSearchInput, setOrderSearchInput] = useState("");
  const [appliedOrderSearch, setAppliedOrderSearch] = useState("");

  const [activeTab, setActiveTab] = useState<"catalog" | "orders" | null>(null);
  const [vipMapFilter, setVipMapFilter] = useState<"all" | "available" | "unavailable" | "occupied" | "not-listed">("all");
  const [vipMapSearch, setVipMapSearch] = useState("");
  const [vipMapPage, setVipMapPage] = useState(0);
  const [ownedVipMap, setOwnedVipMap] = useState<{globalId: string; rows: VipMapRow[]; failed?: boolean} | null>(null);
  const [occupiedVipNumbers, setOccupiedVipNumbers] = useState<Set<string> | null>(null);
  const [occupiedLookupFailed, setOccupiedLookupFailed] = useState(false);
  const [vipMapExporting, setVipMapExporting] = useState(false);
  const vipExportRequest = useRef<AbortController | null>(null);
  const vipMapWriteInFlight = useRef(false);
  async function loadOrders(nextCursor?: string | null, mode: "page" | "display-refresh" = "display-refresh") {
    const append = Boolean(nextCursor);
    const gate = orderReadEpoch.current;
    const epoch = append ? gate.current() : gate.begin();
    if (append && !gate.claim(epoch, nextCursor!)) return;
    if (append) setOrdersLoadingMore(true);
    else { setOrdersLoading(true); setOrdersLoadingMore(false); }
    setOrdersError(false);
    setMessage(null);
    try {
      const params = new URLSearchParams({ limit: "20", paid_only: "true" });
      if (nextCursor) params.set("cursor", nextCursor);
      const res = await adminApiRequest<AdminOrdersResponse>(
        `${ADMIN_SHOP_ORDERS_PATH}?${params.toString()}`,
        "GET", {}, append ? "live" : mode,
      );
      if (!gate.isCurrent(epoch)) return;
      if (nextCursor && res.next_cursor === nextCursor) throw new Error("ADMIN_ORDER_CURSOR_LOOP");
      const rows = (Array.isArray(res.items) ? res.items : []).map(provenOrder);
      setOrders(current => append ? appendOrders(current, rows) : rows);
      setOrdersCursor(res.next_cursor || null);
      setOrdersLoaded(true);
      if (append) ordersWindow.revealServerPage();
      else ordersWindow.collapse();
    } catch (error: unknown) {
      if (!gate.isCurrent(epoch)) return;
      if (nextCursor) gate.retry(epoch, nextCursor);
      setOrdersError(true);
      setMessage(adminUiErrorMessage(error, t));
    } finally {
      if (gate.isCurrent(epoch)) {
        if (append) setOrdersLoadingMore(false);
        else setOrdersLoading(false);
      }
    }
  }

  function appendOrders(previous: AdminOrder[], incoming: AdminOrder[]) {
    const known = new Set(previous.map(row => String(row.order_id)));
    return [...previous, ...incoming.filter(row => !known.has(String(row.order_id)))];
  }

  async function exportPaidOrders(format: AdminLogExportFormat) {
    if (ordersExporting || orderSearchInput.trim() || selectedGlobalId || searchedGlobalId) return;
    setOrdersExporting(format);
    setMessage(null);
    try {
      const outcome = await downloadNativeAdminLog({
        scope: "orders", format, rows: ordersExportRows,
      });
      if (outcome === "requested") setMessage("Файл журнала подготовлен. Запрос на скачивание передан.");
    } catch (e: any) {
      setMessage(adminUiErrorMessage(e, t));
    } finally {
      setOrdersExporting(null);
    }
  }


  async function loadOrderCounters(mode: "page" | "display-refresh" = "display-refresh") {
    try {
      const res = await adminApiRequest<AdminOrderCounters>(`${ADMIN_SHOP_ORDERS_STATUS_COUNTERS_PATH}?analytics_only=true`, "GET", {}, mode);
      setOrderCounters(res);
    } catch (e: any) {
      setMessage(adminUiErrorMessage(e, t));
    }
  }

  async function loadCatalog(mode: "display-refresh" | "live" = "display-refresh") {
    setCatalogReady(false);
    try {
      const res = await adminApiRequest<CatalogItem[]>(ADMIN_SHOP_ITEMS_PATH, "GET", {}, mode);
      if (!Array.isArray(res)) throw new Error("SHOP_CATALOG_UNAVAILABLE");
      const normalized = (res || []).map((item) => ({
        ...item,
        active: item.is_active ?? item.active,
        methods: item.methods || {
          EFHC: item.price_efhc ? { price: item.price_efhc } : undefined,
          TON: item.price_ton ? { price: item.price_ton } : undefined,
          USDT: item.price_usdt ? { price: item.price_usdt } : undefined,
        } as any,
      }));
      setCatalog(normalized);
      setCatalogReady(true);
      return true;
    } catch (e: any) {
      setMessage(adminUiErrorMessage(e, t));
      return false;
    }
  }

  async function loadOrder(rawOrderId?: string) {
    const raw = String(rawOrderId ?? orderSearchInput).trim().replace(/^#/, "");
    const gate = ownerReadEpoch.current;
    const epoch = gate.begin();
    setSelectedUserOrdersLoading(false);
    setLoading(true);
    setMessage(null);
    setSelectedOrder(null);
    setSearchedOrder(null);
    setSelectedUserOrders([]);
    setSelectedUserOrdersCursor(null);
    setSearchedGlobalId("");
    setAppliedOrderSearch("");
    clearGlobalId();
    try {
      const orderId = dbIdFromApi(raw);
      const res = await adminApiRequest<AdminOrder>(
        adminPath(ADMIN_SHOP_ORDER_ORDER_ID_PATH, { order_id: orderId }), "GET",
      );
      if (!gate.isCurrent(epoch)) return;
      setSearchedOrder(provenOrder(res as unknown as Record<string, unknown>));
      setUserSearchState("found");
      setActiveTab("orders");
    } catch (error: unknown) {
      if (!gate.isCurrent(epoch)) return;
      setUserSearchState("error");
      setMessage(adminUiErrorMessage(error, t));
    } finally {
      if (gate.isCurrent(epoch)) setLoading(false);
    }
  }

  async function loadUserOrders(
    globalId: string,
    appliedQuery = globalId,
    cursor?: string | null,
    mode: "page" | "display-refresh" = "display-refresh",
    resolvedEpoch?: number,
  ) {
    const gate = ownerReadEpoch.current;
    const append = Boolean(cursor);
    const epoch = resolvedEpoch ?? (append ? gate.current() : gate.begin());
    if (!gate.isCurrent(epoch)) return;
    if (append && !gate.claim(epoch, cursor!)) return;
    if (!isExactGlobalId(globalId)) {
      setUserSearchState("invalid");
      return;
    }
    if (append) setSelectedUserOrdersLoading(true);
    else {
      setSelectedUserOrdersLoading(false);
      setLoading(true);
      setUserSearchState("loading");
      setSelectedOrder(null);
      setSearchedOrder(null);
      setSelectedUserOrders([]);
      setSelectedUserOrdersCursor(null);
    }
    setMessage(null);
    try {
      const params = new URLSearchParams({
        limit: "20", paid_only: "true", global_id: globalId,
      });
      if (cursor) params.set("cursor", cursor);
      const res = await adminApiRequest<AdminOrdersResponse>(
        `${ADMIN_SHOP_ORDERS_PATH}?${params.toString()}`,
        "GET", {}, append ? "live" : mode,
      );
      if (!gate.isCurrent(epoch)) return;
      if (cursor && res.next_cursor === cursor) throw new Error("ADMIN_ORDER_CURSOR_LOOP");
      const rows = (Array.isArray(res.items) ? res.items : []).map(provenOrder);
      if (rows.some(row => row.global_id !== globalId)) {
        throw new Error("ADMIN_ORDER_OWNER_RESOLUTION_INVALID");
      }
      setSelectedUserOrders(current => append ? appendOrders(current, rows) : rows);
      setSelectedUserOrdersCursor(res.next_cursor || null);
      setSearchedGlobalId(globalId);
      setAppliedOrderSearch(appliedQuery);
      rememberGlobalId(globalId);
      setUserSearchState(append || rows.length ? "found" : "empty");
      setActiveTab("orders");
      if (append) selectedUserOrdersWindow.revealServerPage();
      else selectedUserOrdersWindow.collapse();
    } catch (error: unknown) {
      if (!gate.isCurrent(epoch)) return;
      if (cursor) gate.retry(epoch, cursor);
      if (!append) setUserSearchState("error");
      setMessage(adminUiErrorMessage(error, t));
    } finally {
      if (gate.isCurrent(epoch)) {
        if (append) setSelectedUserOrdersLoading(false);
        else setLoading(false);
      }
    }
  }

  async function runUniversalOrderSearch() {
    const raw = orderSearchInput.trim();
    if (!raw || loading) return;
    if (/^\d{10}$/.test(raw)) {
      await loadUserOrders(raw, raw);
      return;
    }
    if (/^#?\d+$/.test(raw)) {
      await loadOrder(raw);
      return;
    }
    const gate = ownerReadEpoch.current;
    const epoch = gate.begin();
    setSelectedUserOrdersLoading(false);
    setLoading(true);
    setUserSearchState("loading");
    setMessage(null);
    setSelectedOrder(null);
    setSelectedUserOrders([]);
    setSelectedUserOrdersCursor(null);
    setSearchedGlobalId("");
    setAppliedOrderSearch("");
    clearGlobalId();
    try {
      const query = new URLSearchParams({ q: raw });
      const resolved = await adminApiRequest<{ global_id: string }>(
        `${ADMIN_USERS_RESOLVE_PROVIDER_PATH}?${query.toString()}`, "GET",
      );
      if (!gate.isCurrent(epoch)) return;
      const globalId = String(resolved.global_id || "").trim();
      if (!isExactGlobalId(globalId)) throw new Error("ADMIN_ORDER_OWNER_RESOLUTION_INVALID");
      await loadUserOrders(globalId, raw, null, "display-refresh", epoch);
    } catch (error: unknown) {
      if (!gate.isCurrent(epoch)) return;
      setUserSearchState("error");
      setMessage(adminUiErrorMessage(error, t));
    } finally {
      if (gate.isCurrent(epoch)) setLoading(false);
    }
  }

  useEffect(() => {
    if (!restored || activeTab !== "orders" || restoredOrderSearch.current) return;
    restoredOrderSearch.current = true;
    if (!selectedGlobalId) return;
    const remembered = String(selectedGlobalId);
    setOrderSearchInput(remembered);
    void loadUserOrders(remembered, remembered, null, "page");
  }, [restored, activeTab]);

  function resetOrderOwnerSelection() {
    ownerReadEpoch.current.begin();
    setSelectedUserOrdersLoading(false);
    setLoading(false);
    clearGlobalId();
    setOrderSearchInput("");
    setAppliedOrderSearch("");
    setSelectedOrder(null);
    setSelectedUserOrders([]);
    setSelectedUserOrdersCursor(null);
    setSearchedGlobalId("");
    setUserSearchState("idle");
    setMessage(null);
  }

  async function exportSelectedUserOrders(format: AdminLogExportFormat) {
    const globalId = String(selectedGlobalId || "").trim();
    if (!isExactGlobalId(globalId) || searchedGlobalId.trim() !== globalId || orderSearchInput.trim() !== appliedOrderSearch || userOrdersExporting || loading) return;
    setUserOrdersExporting(format);
    setMessage(null);
    try {
      const outcome = await downloadNativeAdminLog({
        scope: "user_orders", format, rows: "all", global_id: globalId,
      });
      if (outcome === "requested") setMessage("Файл журнала подготовлен. Запрос на скачивание передан.");
    } catch (e: unknown) {
      setMessage(adminUiErrorMessage(e, t));
    } finally {
      setUserOrdersExporting(null);
    }
  }

  async function saveCatalogPrice(code: string, field: PriceField, value: string): Promise<boolean> {
    if (!catalogReady || saving) return false;
    setSaving(true);
    setMessage(null);
    try {
      const result = await adminApiRequest<{updated?: number}>(ADMIN_SHOP_ITEMS_SET_PRICE_PATH, "POST", {
        idempotencyKey: newIdempotencyKey(), body: { code, [field]: value },
      });
      if (result?.updated !== 1) throw new Error("SHOP_ITEM_PRICE_UNAVAILABLE");
      await loadCatalog("live");
      return true;
    } catch (e: unknown) {
      setMessage(adminUiErrorMessage(e, t));
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function saveCatalogDiscount(code: string, currency: "GRAM" | "USDT" | "EFHC", percent: number): Promise<boolean> {
    if (!catalogReady || saving) return false;
    setSaving(true);
    setMessage(null);
    try {
      const result = await adminApiRequest<{updated?: number}>(ADMIN_SHOP_ITEMS_SET_PRICE_PATH, "POST", {
        idempotencyKey: newIdempotencyKey(), body: { code, discount_currency: currency, discount_percent: percent },
      });
      if (result?.updated !== 1) throw new Error("SHOP_ITEM_PRICE_UNAVAILABLE");
      await loadCatalog("live");
      return true;
    } catch (e: unknown) {
      setMessage(adminUiErrorMessage(e, t));
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function saveCatalogActivity(code: string | null, active: boolean): Promise<boolean> {
    if (!catalogReady || saving) return false;
    setSaving(true);
    setMessage(null);
    try {
      const result = await adminApiRequest<{ok?: boolean}>(ADMIN_SHOP_ITEMS_STATUS_PATH, "POST", {
        idempotencyKey: newIdempotencyKey(), body: { code: code ?? "ALL_CANONICAL", status: active ? "live" : "hidden" },
      });
      if (!result?.ok) throw new Error("SHOP_ITEM_STATUS_UNAVAILABLE");
      await loadCatalog("live");
      return true;
    } catch (e: unknown) {
      setMessage(adminUiErrorMessage(e, t));
      return false;
    } finally {
      setSaving(false);
    }
  }

  const ownerCatalog = useMemo(() => ownerShopCatalogPositions(catalog), [catalog]);
  const requestedShopView = Array.isArray(router.query.view) ? router.query.view[0] : router.query.view;
  const shopView = requestedShopView === "vip-input" || requestedShopView === "vip-map" ? "vip-map" : "products";
  const vipProduct = ownerCatalog.find((item) => String(item.item_type || "").trim().toUpperCase() === "NFT_VIP") || null;

  const ordersWindow = useAdminListWindow(orders, "shop-orders");
  const selectedUserOrdersWindow = useAdminListWindow(
    selectedUserOrders,
    `shop-user-orders:${selectedUserOrders[0]?.global_id || "none"}`,
  );

  const scopedVipMap = selectedGlobalId && ownedVipMap?.globalId === selectedGlobalId ? ownedVipMap : null;
  function matchesVipMapFilter(entry: VipMapRow) {
    return (!vipMapSearch || entry.number.includes(vipMapSearch))
      && (vipMapFilter === "all" || entry.state === vipMapFilter);
  }
  const allVipNumbers = useMemo(() => {
    const baseCode = vipProduct ? catalogCode(vipProduct) : "";
    if (!baseCode || !occupiedVipNumbers) return [] as VipMapRow[];
    const byNumber = new Map<string, CatalogItem>();
    const collisions = new Set<string>();
    for (const item of catalog) {
      if (String(item.item_type || "").trim().toUpperCase() !== "NFT_VIP_NUMBER") continue;
      const number = vipNumberFromCatalog(item, baseCode);
      if (number) {
        if (byNumber.has(number)) collisions.add(number);
        else byNumber.set(number, item);
      }
    }
    return Array.from({ length: 9999 }, (_, index) => {
      const number = String(index + 1).padStart(4, "0");
      const item = byNumber.get(number);
      const state = occupiedVipNumbers.has(number)
        ? "occupied" as const
        : collisions.has(number)
        ? "unavailable" as const
        : !item || statusOf(item) === "not-listed"
        ? "not-listed" as const
        : isOwnedVipNumberItem(item)
          ? "occupied" as const
          : statusOf(item) === "live"
            ? "available" as const
            : "unavailable" as const;
      return { number, state, owner: "", deliveryWallet: "" };
    });
  }, [catalog, vipProduct, occupiedVipNumbers]);
  const editableVipMapRows = useMemo(() => {
    const rows = new Map<string, CatalogItem | null>();
    if (!vipProduct) return rows;
    const baseCode = catalogCode(vipProduct);
    for (const item of catalog) {
      if (String(item.item_type || "").trim().toUpperCase() !== "NFT_VIP_NUMBER") continue;
      const number = vipNumberFromCatalog(item, baseCode);
      if (number) rows.set(number, rows.has(number) ? null : item);
    }
    return rows;
  }, [catalog, vipProduct]);
  function editableVipMapItem(entry: VipMapRow): CatalogItem | undefined {
    if (selectedGlobalId || !catalogReady || !vipProduct || !occupiedVipNumbers || occupiedVipNumbers.has(entry.number)
      || (entry.state !== "available" && entry.state !== "unavailable")) return undefined;
    const item = editableVipMapRows.get(entry.number);
    if (!item || item.id == null || isOwnedVipNumberItem(item)) return undefined;
    if (statusOf(item) !== (entry.state === "available" ? "live" : "hidden")) return undefined;
    return item;
  }
  async function toggleVipMapNumber(entry: VipMapRow) {
    if (saving || loading || vipMapWriteInFlight.current) return;
    const item = editableVipMapItem(entry);
    if (!item) return;
    vipMapWriteInFlight.current = true;
    try {
      if (!(await saveCatalogActivity(catalogCode(item), entry.state === "unavailable"))) {
        // An occupancy or reservation may have changed since the previous read.
        await loadCatalog("live");
        setOccupiedVipNumbers(null);
        setOccupiedLookupFailed(false);
        try {
          const result = await requestAdminLive<unknown>(ADMIN_SHOP_VIP_NUMBERS_OCCUPIED_PATH, "GET");
          if (!Array.isArray(result) || result.some(number => typeof number !== "string" || !/^(?!0000)[0-9]{4}$/.test(number))) throw new Error("VIP_NUMBER_OCCUPANCY_UNAVAILABLE");
          setOccupiedVipNumbers(new Set(result));
        } catch {
          setOccupiedLookupFailed(true);
        }
      }
    } finally {
      vipMapWriteInFlight.current = false;
    }
  }
  const vipNumberMap = (selectedGlobalId ? scopedVipMap?.rows ?? [] : allVipNumbers).filter(matchesVipMapFilter);
  const vipNumberMapPage = vipNumberMap.slice(vipMapPage * 100, vipMapPage * 100 + 100);
  const vipNumberStateCounts = useMemo(() => {
    const result = { available: 0, unavailable: 0, occupied: 0, "not-listed": 0 };
    for (const { state } of allVipNumbers) {
      result[state] += 1;
    }
    return result;
  }, [allVipNumbers]);

  useEffect(() => {
    if (!router.isReady) return;
    const requestedModule = Array.isArray(router.query.module)
      ? router.query.module[0]
      : router.query.module;
    setActiveTab(requestedModule === "orders" ? "orders" : "catalog");
  }, [router.isReady, router.query.module]);

  useEffect(() => {
    if (!router.isReady || !activeTab) return;
    if (activeTab === "orders") {
      void loadOrders(null, "page");
      void loadOrderCounters("page");
    } else {
      void loadCatalog();
    }
  }, [router.isReady, activeTab]);

  useEffect(() => {
    setVipMapPage(0);
  }, [vipProduct?.sku, selectedGlobalId, vipMapFilter, vipMapSearch]);

  useEffect(() => {
    setVipMapFilter("all");
  }, [selectedGlobalId]);

  useEffect(() => {
    if (shopView === "products") return;
    const controller = new AbortController();
    setOccupiedVipNumbers(null);
    setOccupiedLookupFailed(false);
    void requestAdminLive<unknown>(ADMIN_SHOP_VIP_NUMBERS_OCCUPIED_PATH, "GET", {
      signal: controller.signal,
    }).then(result => {
      if (controller.signal.aborted) return;
      if (!Array.isArray(result) || result.some(number => typeof number !== "string" || !/^(?!0000)[0-9]{4}$/.test(number))) {
        setOccupiedLookupFailed(true);
        return;
      }
      setOccupiedVipNumbers(new Set(result));
    }, () => {
      if (!controller.signal.aborted) setOccupiedLookupFailed(true);
    });
    return () => controller.abort();
  }, [shopView]);

  useEffect(() => {
    setOwnedVipMap(null);
    if (!selectedGlobalId || shopView !== "vip-map") return;
    const controller = new AbortController();
    void readOwnedVipMap(selectedGlobalId, controller.signal).then(
      rows => {
        if (!controller.signal.aborted) setOwnedVipMap({ globalId: selectedGlobalId, rows });
      },
      () => {
        if (!controller.signal.aborted) setOwnedVipMap({ globalId: selectedGlobalId, rows: [], failed: true });
      },
    );
    return () => {
      controller.abort();
      vipExportRequest.current?.abort();
    };
  }, [selectedGlobalId, shopView]);

  function openShopView(view: "products" | "vip-map") {
    const query = view === "products" ? {} : { view };
    void router.push({ pathname: "/admin/shop", query }, undefined, { shallow: true });
  }

  async function exportVipNumberMap(format: "json" | "csv" | "xlsx") {
    if (vipMapExporting) return;
    const controller = new AbortController();
    vipExportRequest.current = controller;
    setVipMapExporting(true);
    setMessage(null);
    try {
      const outcome = await downloadNativeAdminLog({
        scope: "vip_map", format, rows: "all", global_id: selectedGlobalId || undefined,
        map_state: vipMapFilter, map_search: vipMapSearch.trim(),
      }, { signal: controller.signal });
      if (outcome === "requested") setMessage("Файл карты подготовлен. Запрос на скачивание передан.");
    } catch (error: unknown) {
      if (!controller.signal.aborted) setMessage(adminUiErrorMessage(error, t));
    } finally {
      vipExportRequest.current = null;
      setVipMapExporting(false);
    }
  }

  const pageTitle = activeTab === "orders"
    ? "Аналитика заказов"
    : shopView === "vip-map"
      ? "Карта доступности VIP NFT"
      : "Магазин · Товары и цены";

  return (
    <AdminPage title={pageTitle} compactNavigation backHref="/admin" refreshBusy={loading || saving || ordersLoading || ordersLoadingMore || selectedUserOrdersLoading}
      onRefresh={async () => {
        if (activeTab === "catalog") { await loadCatalog(); return; }
        await Promise.all([loadOrders(), loadOrderCounters()]);
        if (searchedGlobalId && appliedOrderSearch) {
          await loadUserOrders(searchedGlobalId, appliedOrderSearch);
        } else if (searchedOrder) await loadOrder(String(searchedOrder.order_id));
      }}>
      <div data-admin-shop-cycle="FRONTEND_ADMIN_CYCLE_0082" />

      {activeTab === "catalog" ? (
        <div className="space-y-4" data-admin-shop-composition="15-fixed-plus-custom-plus-one-vip-owner-catalog">
          <div className="space-y-2" data-admin-shop-navigation="true">
            <div className="grid grid-cols-2 gap-2" role="navigation" aria-label="Подстраницы Магазина">
              <Button variant={shopView === "products" ? undefined : "secondary"} onClick={() => openShopView("products")}>Товары</Button>
              <Button variant={shopView === "vip-map" ? undefined : "secondary"} onClick={() => openShopView("vip-map")} aria-label="Карта номеров">Карта</Button>
            </div>
            {message ? <div data-notification data-admin-feedback="notice" className="text-sm" role="status">{message}</div> : null}
          </div>

          {shopView === "products" ? (
            <AdminSectionCard title="Товары и цены">
              <AdminShopPriceTable
                rows={[...ownerCatalog, ...catalog.filter(item => ["EFHC_VIP_NFT_ANY", "EFHC_VIP_NFT"].some(parent => catalogCode(item) === parent + VIP_SELECTED_PRICE_SUFFIX))]}
                busy={!catalogReady || saving || loading}
                onPrice={saveCatalogPrice}
                onDiscount={saveCatalogDiscount}
                onActivity={saveCatalogActivity}
              />
            </AdminSectionCard>
          ) : null}

          {shopView === "vip-map" ? (
            <AdminSectionCard
              title="Карта EFHC VIP NFT · 0001–9999"
            >
              <div className="efhc-admin-vip-number-map" data-admin-vip-number-map="0001-9999" data-admin-shop-vip-map-page="v231">
                {selectedGlobalId ? (
                  <p role="status" data-notification={scopedVipMap?.failed || undefined} data-admin-feedback="notice">
                    Global ID {selectedGlobalId} · {
                      !scopedVipMap ? "Проверяем владение VIP NFT"
                        : scopedVipMap.failed ? "Не удалось проверить владение VIP NFT."
                          : `Подтверждено номеров: ${scopedVipMap.rows.length}`
                    }
                  </p>
                ) : !occupiedVipNumbers ? (
                  <p role="status" data-notification={occupiedLookupFailed || undefined} data-admin-feedback="notice">{occupiedLookupFailed ? "Не удалось загрузить карту занятых номеров." : "Загружаем занятые номера."}</p>
                ) : (
                  <div className="efhc-admin-vip-number-map_summary">
                    <span>Доступно <b>{vipNumberStateCounts.available}</b></span>
                    <span>Недоступно <b>{vipNumberStateCounts.unavailable}</b></span>
                    <span>Занято <b>{vipNumberStateCounts.occupied}</b></span>
                    <span>Не выставлено <b>{vipNumberStateCounts["not-listed"]}</b></span>
                  </div>
                )}
                <div className="efhc-admin-vip-number-map_controls">
                  <input className="efhc-input" value={vipMapSearch} inputMode="numeric" maxLength={4} onChange={(event) => setVipMapSearch(event.target.value.replace(/\D/g, ""))} placeholder="Поиск 0001–9999" />
                  {!selectedGlobalId ? (
                    <AdminThemedSelect aria-label="Номера VIP NFT" className="efhc-input" value={vipMapFilter} onChange={(event) => setVipMapFilter(event.target.value as typeof vipMapFilter)}>
                      <option value="all">Все 9999</option>
                      <option value="available">Доступные</option>
                      <option value="unavailable">Недоступные</option>
                      <option value="occupied">Занятые</option>
                      <option value="not-listed">Не выставленные</option>
                    </AdminThemedSelect>
                  ) : null}
                  <div className="efhc-admin-vip-number-map_exports">
                    {(["json", "csv", "xlsx"] as const).map(format => (
                      <Button key={format} variant="secondary" disabled={!restored || vipMapExporting || !(selectedGlobalId ? scopedVipMap : occupiedVipNumbers)} onClick={() => void exportVipNumberMap(format)}>
                        {format.toUpperCase()}
                      </Button>
                    ))}
                  </div>
                </div>
                <div className="efhc-admin-vip-number-map_grid" role="list" aria-label="Карта номеров EFHC VIP NFT">{vipNumberMapPage.map((entry) => (<div key={entry.number} role="listitem" data-vip-number-state={entry.state} title={entry.owner ? `${adminGlobalIdCaption(entry.owner)}${publicRecipientAddress(entry.deliveryWallet) ? ` · ${publicRecipientAddress(entry.deliveryWallet)}` : ""}` : entry.state}><button type="button" className="w-full min-w-0 flex flex-col items-center justify-center" disabled={saving || loading || !editableVipMapItem(entry)} aria-label={`${entry.number} — ${entry.state === "available" ? "доступен" : entry.state === "unavailable" ? "недоступен" : entry.state === "occupied" ? "занят" : "не выставлен"}`} onClick={() => void toggleVipMapNumber(entry)}><strong>{entry.number}</strong><small>{entry.state === "available" ? "✓" : entry.state === "occupied" ? `занят${entry.owner ? ` · ${adminGlobalIdCaption(entry.owner)}` : ""}` : entry.state === "unavailable" ? "✕" : "—"}</small></button></div>))}</div>
                <div className="efhc-admin-vip-number-map_pager"><Button variant="secondary" disabled={vipMapPage <= 0} onClick={() => setVipMapPage((page) => Math.max(0, page - 1))}>Предыдущие 100</Button><span>{vipNumberMap.length ? `${vipMapPage * 100 + 1}–${Math.min(vipNumberMap.length, vipMapPage * 100 + 100)} из ${vipNumberMap.length}` : "Нет номеров"}</span><Button variant="secondary" disabled={(vipMapPage + 1) * 100 >= vipNumberMap.length} onClick={() => setVipMapPage((page) => page + 1)}>Следующие 100</Button></div>
              </div>
            </AdminSectionCard>
          ) : null}
        </div>
      ) : null}

      {/* OWNER: 17 canonical products, price-only table; VIP inventory and paid orders remain separate. */}

      {activeTab === "orders" ? (
        <div className="grid gap-4">
          <section data-admin-order-analytics="confirmed-only" className="grid gap-3">
            <div className="efhc-admin-withdraw-summary-grid efhc-admin-withdraw-mobile_kpis grid grid-cols-2 gap-2">
              {([
                ["orders-confirmed","Всего оплачено","confirmed_count"],
                ["orders-packages","Пакеты EFHC","packages_count"],
                ["orders-vip","VIP NFT","vip_count"],
                ["orders-awaiting-vip","Ожидают выдачи","awaiting_nft_count"],
              ] as const).map(([id,label,key]) => <AdminKpiCard key={id} instanceId={id}
                eamFamily="EAM-ADMIN-022" visualPrimitive="ADMIN_SUMMARY_KPI" label={label}
                value={orderCounters?.analytics?.[key] ?? "—"} tone="neutral" />)}
            </div>
            <AdminSectionCard title="Подтверждённые оплаты">
              <div className="grid gap-2" data-admin-order-revenue-currencies="separate">
                {([
                  ["gram_revenue","GRAM"],
                  ["usdt_revenue","USDT"],
                  ["internal_efhc","EFHC (внутренние оплаты)"],
                ] as const).map(([key,label]) => <div key={key}
                  className="flex justify-between items-center gap-2 min-w-0">
                  <span>{label}</span>
                  <strong className="min-w-0"><AdminDecimalText value={orderCounters?.analytics?.[key] ?? "—"} /></strong>
                </div>)}
                {Boolean(orderCounters?.analytics?.gram_legacy_count) ? <small className="efhc-text-muted2">Часть исторических GRAM подтверждена с точностью D8.</small> : null}
                <small className="efhc-text-muted2">Подтверждённые возвраты: нет подтверждённых данных</small>
              </div>
            </AdminSectionCard>
          </section>
          <AdminSectionCard
            title="Поиск заказа"
          >
            <div
              className="space-y-3"
              data-admin-orders-search="v389"
              data-admin-orders-search-width="v443"
              data-admin-selected-global-id={selectedGlobalId || "none"}
              data-eam-family="EAM-ADMIN-022"
              data-admin-visual-primitive="ADMIN_CONTROL"
              data-admin-instance="orders-search-production-v389"
              data-admin-orders-state="orders"
            >
              <div
                className="grid grid-cols-2 items-end"
                data-admin-orders-search-mode="universal"
                data-admin-search-geometry="v425-v430"
                data-admin-global-id-search-canon="v435"
                style={{ gridTemplateColumns: "repeat(2,minmax(0,1fr))", gap: ".45rem" }}
              >
                <input
                  className="efhc-input col-span-2 w-full"
                  value={orderSearchInput}
                  onChange={(event) => {
                    setOrderSearchInput(event.target.value);
                    if (userSearchState === "invalid" || userSearchState === "error") setUserSearchState("idle");
                  }}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" && !loading && orderSearchInput.trim()) void runUniversalOrderSearch();
                  }}
                  placeholder="Global ID, ShopOrder ID или TON-кошелёк"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  autoComplete="off"
                  data-admin-orders-search-input="universal"
                  style={{ minHeight: "2.25rem", padding: ".52rem .62rem", borderRadius: ".68rem" }}
                />
                <Button
                  className="w-full min-w-0"
                  variant="secondary"
                  disabled={loading || (!orderSearchInput && !selectedGlobalId && !searchedOrder && !selectedUserOrders.length)}
                  onClick={resetOrderOwnerSelection}
                  data-admin-orders-search-action="reset"
                  data-admin-visual-primitive="ADMIN_BUTTON_SECONDARY"
                  style={{ minHeight: "2.25rem", padding: ".52rem .68rem", borderRadius: ".68rem" }}
                >
                  Сбросить
                </Button>
                <Button
                  className="w-full min-w-0"
                  variant="secondary"
                  disabled={loading || !orderSearchInput.trim()}
                  onClick={() => void runUniversalOrderSearch()}
                  data-admin-orders-search-action="universal"
                  data-admin-visual-primitive="ADMIN_BUTTON_SECONDARY"
                  style={{ minHeight: "2.25rem", padding: ".52rem .68rem", borderRadius: ".68rem" }}
                >
                  {loading ? "Поиск…" : "Найти"}
                </Button>
              </div>

              {userSearchState === "invalid" && orderSearchInput ? (
                <div className="text-xs efhc-text-muted2" data-admin-orders-search-state="invalid">Некорректный запрос.</div>
              ) : null}
              {userSearchState === "empty" ? (
                <TelegramEmptyState
                  title={`Оплаченных заказов Global ID ${searchedGlobalId} нет`}
                  detail="Нет подтверждённых оплат."
                />
              ) : null}
              {userSearchState === "error" ? (
                <div className="text-sm efhc-text-muted2" data-admin-orders-search-state="error">Не удалось выполнить поиск.</div>
              ) : null}

              {searchedOrder ? <AdminCompactOperationList rows={[{
                id: searchedOrder.order_id,
                operation: `№${searchedOrder.order_id} · ${searchedOrder.item_title || searchedOrder.item_code || searchedOrder.type}`,
                amount: orderAmount(searchedOrder),
                subject: `${adminGlobalIdCaption(searchedOrder.global_id)} · ${orderStatusLabel(searchedOrder.status)}`,
                time: orderDate(searchedOrder.paid_at),
                onClick: () => setSelectedOrder(searchedOrder),
              }]} /> : null}
              {selectedUserOrdersWindow.visibleItems.length ? (
                <AdminCompactOperationList
                  rows={selectedUserOrdersWindow.visibleItems.map((row) => ({
                    id: row.order_id,
                    operation: `№${row.order_id} · ${row.item_title || row.item_code || row.type || "—"}`,
                    amount: orderAmount(row),
                    subject: `${adminGlobalIdCaption(row.global_id)} · ${orderStatusLabel(row.status)}`,
                    time: orderDate(row.paid_at),
                    onClick: () => setSelectedOrder(row),
                    ariaLabel: `Открыть детали заказа ${row.order_id}`,
                  }))}
                />
              ) : null}
              {selectedUserOrders.length ? (
                <>
                  <AdminListExpandControl
                    shown={selectedUserOrdersWindow.visibleCount}
                    total={selectedUserOrdersWindow.totalCount}
                    hasServerMore={Boolean(selectedUserOrdersCursor)}
                    loadingMore={selectedUserOrdersLoading}
                    onExpand={() => {
                      if (selectedUserOrdersWindow.hasMore) selectedUserOrdersWindow.expand();
                      else if (selectedUserOrdersCursor) void loadUserOrders(searchedGlobalId, appliedOrderSearch, selectedUserOrdersCursor);
                    }}
                    onCollapse={selectedUserOrdersWindow.collapse}
                  />
                </>
              ) : null}
                  <div className="flex flex-wrap gap-2" data-admin-orders-selected-global-export={searchedGlobalId}>
                    <Button
                      variant="secondary"
                      disabled={Boolean(userOrdersExporting) || !selectedUserOrders.length || !isExactGlobalId(searchedGlobalId) || searchedGlobalId !== String(selectedGlobalId || "") || orderSearchInput.trim() !== appliedOrderSearch || loading}
                      onClick={() => void exportSelectedUserOrders("json")}
                      data-admin-orders-export-filter="global-id-json"
                    >
                      {userOrdersExporting === "json" ? "Скачивание…" : "Скачать JSON по Global ID"}
                    </Button>
                    <Button
                      variant="secondary"
                      disabled={Boolean(userOrdersExporting) || !selectedUserOrders.length || !isExactGlobalId(searchedGlobalId) || searchedGlobalId !== String(selectedGlobalId || "") || orderSearchInput.trim() !== appliedOrderSearch || loading}
                      onClick={() => void exportSelectedUserOrders("csv")}
                      data-admin-orders-export-filter="global-id-csv"
                    >
                      {userOrdersExporting === "csv" ? "Скачивание…" : "Скачать CSV по Global ID"}
                    </Button>
                    <Button
                      variant="secondary"
                      disabled={Boolean(userOrdersExporting) || !selectedUserOrders.length || !isExactGlobalId(searchedGlobalId) || searchedGlobalId !== String(selectedGlobalId || "") || orderSearchInput.trim() !== appliedOrderSearch || loading}
                      onClick={() => void exportSelectedUserOrders("xlsx")}
                      data-admin-orders-export-filter="global-id-xlsx"
                    >
                      {userOrdersExporting === "xlsx" ? "Скачивание…" : "Скачать XLSX по Global ID"}
                    </Button>
                  </div>
              {!searchedOrder && userSearchState === "idle" ? (
                <TelegramEmptyState
                  title="Поиск заказа"
                  detail="Введите Global ID, номер заказа или TON-кошелёк."
                />
              ) : null}
            </div>
          </AdminSectionCard>

          <AdminSectionCard
            title="Логи заказов"
          >
            <div className="efhc-admin-export-controls-v445 efhc-admin-orders-log-export-v443" data-admin-shop-orders-log-export="json-csv-xlsx-paid-only-v445">
              <AdminThemedSelect className="efhc-admin-export-rows-v445" value={ordersExportRows} onChange={(event) => setOrdersExportRows(event.target.value as AdminLogExportRows)} disabled={Boolean(ordersExporting || orderSearchInput.trim() || selectedGlobalId || searchedGlobalId)} aria-label="Строк экспорта"><option value="100">100</option><option value="1000">1 000</option><option value="100000">100 000</option><option value="1000000">1 000 000</option><option value="all">Все</option></AdminThemedSelect>
              <div className="efhc-admin-log-export-strip efhc-admin-orders-export-strip-v443">
                <Button variant="secondary" disabled={Boolean(ordersExporting)} onClick={() => void exportPaidOrders("json")} aria-busy={ordersExporting === "json"}>JSON</Button>
                <Button variant="secondary" disabled={Boolean(ordersExporting)} onClick={() => void exportPaidOrders("csv")} aria-busy={ordersExporting === "csv"}>CSV</Button>
                <Button variant="secondary" disabled={Boolean(ordersExporting)} onClick={() => void exportPaidOrders("xlsx")} aria-busy={ordersExporting === "xlsx"}>XLSX</Button>
              </div>
            </div>
          </AdminSectionCard>

          <AdminSectionCard
            title="Заказы"
          >
            {orders.length ? (
              <div className="space-y-2">
                <AdminCompactOperationList
                  rows={ordersWindow.visibleItems.map(row => ({
                    id: row.order_id,
                    operation: `№${row.order_id} · ${row.item_title || row.item_code || row.type || "—"}`,
                    amount: orderAmount(row),
                    subject: `${adminGlobalIdCaption(row.global_id)} · ${orderStatusLabel(row.status)}`,
                    time: orderDate(row.paid_at),
                    onClick: () => setSelectedOrder(row),
                    ariaLabel: `Открыть детали заказа ${row.order_id}`,
                  }))}
                />
                <AdminListExpandControl
                  shown={ordersWindow.visibleCount}
                  total={ordersWindow.totalCount}
                  hasServerMore={Boolean(ordersCursor)}
                  loadingMore={ordersLoadingMore}
                  onExpand={() => {
                    if (ordersWindow.hasMore) ordersWindow.expand();
                    else if (ordersCursor) void loadOrders(ordersCursor);
                  }}
                  onCollapse={ordersWindow.collapse}
                />
              </div>
            ) : (
              <TelegramEmptyState
                title={ordersError ? "Не удалось загрузить заказы" : !ordersLoaded || ordersLoading ? "Загрузка заказов…" : "Нет оплаченных заказов"}
                actionLabel={ordersError ? "Повторить" : undefined}
                onAction={ordersError ? () => void loadOrders() : undefined}
              />
            )}
          </AdminSectionCard>
        </div>
      ) : null}

      <Modal surface="admin-centered" open={Boolean(selectedOrder)}
        title={selectedOrder ? `Заказ №${selectedOrder.order_id}` : "Заказ"}
        onClose={() => setSelectedOrder(null)}>
        {selectedOrder ? (
          <div className="grid gap-2 min-w-0 text-sm">
            <b>{selectedOrder.item_title || selectedOrder.item_code || selectedOrder.type}</b>
            <span>{adminGlobalIdCaption(selectedOrder.global_id)}</span>
            <b>{orderAmount(selectedOrder)}</b>
            {selectedOrder.paid_asset === "TON" && selectedOrder.paid_precision === 8 ? <small>Историческая точность D8</small> : null}
            <span>{orderStatusLabel(selectedOrder.status)}</span>
            <span>Оплачен: {orderDate(selectedOrder.paid_at)}</span>
            <span>Создан: {orderDate(selectedOrder.created_at)}</span>
            <span>Выполнен: {orderDate(selectedOrder.fulfilled_at)}</span>
            <span className="break-all">TX: {selectedOrder.tx_hash || "—"}</span>
            <span className="break-all">Memo: {selectedOrder.memo || "—"}</span>
          </div>
        ) : null}
      </Modal>
    </AdminPage>
  );
}
