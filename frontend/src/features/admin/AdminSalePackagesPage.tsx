import { displayCoinSymbol } from "../../lib/coinDisplay";
import React, { useEffect, useMemo, useState } from "react";

import { AdminListShell } from "../../components/admin/AdminListShell";
import { AdminListExpandControl, useAdminListWindow } from "../../components/admin/AdminListWindow";
import { AdminPage } from "../../components/admin/AdminPage";
import {
  AdminPromptModal,
} from "../../components/admin/AdminPromptModal";
import { AdminStatCard } from "../../components/admin/AdminStatCard";
import {
  TelegramInfoBlock,
} from "../../components/ui/telegram/TelegramInfoBlock";
import {
  TelegramSectionRow,
} from "../../components/ui/telegram/TelegramSectionRow";
import {
  TelegramStatusBadge,
} from "../../components/ui/telegram/TelegramStatusBadge";
import { Button } from "../../components/ui/Button";
import {
  adminPath,
  ADMIN_SALE_PACKAGES_PACKAGE_ID_PATH,
  ADMIN_SALE_PACKAGES_PACKAGE_ID_TOGGLE_PATH,
  ADMIN_SALE_PACKAGES_PATH,
} from "../../lib/api/generated/adminSeams";
import { newIdempotencyKey } from "../../lib/idempotency";
import {
  adminSafeLoadError,
  adminUiErrorMessage,
} from "../../lib/adminError";
import {
  useAdminLinkedTransport,
} from "../../queries/useAdminLinkedTransport";
import type { DbId } from "../../types/db-id";

type SalePackage = {
  id: DbId;
  title: string;
  asset: string;
  price_asset_d8: string;
  efhc_amount_d8: string;
  is_active: boolean;
};

type SalePackagesOut = { items: SalePackage[] };

type PackageFilter = "all" | "active" | "inactive";
type PackageMutationMode = "create" | "edit" | null;
type PackageConfirmAction = {
  kind: "toggle";
  item: SalePackage;
} | null;
type SalePackageForm = {
  title: string;
  asset: string;
  price_asset_d8: string;
  efhc_amount_d8: string;
};

const emptyPackageForm: SalePackageForm = {
  title: "",
  asset: "TON",
  price_asset_d8: "",
  efhc_amount_d8: "",
};

function formFromPackage(item: SalePackage | null): SalePackageForm {
  if (!item) return emptyPackageForm;
  return {
    title: item.title,
    asset: item.asset,
    price_asset_d8: item.price_asset_d8,
    efhc_amount_d8: item.efhc_amount_d8,
  };
}

function hasRequiredFormValues(form: SalePackageForm): boolean {
  return Boolean(
    form.title.trim() &&
      form.asset.trim() &&
      form.price_asset_d8.trim() &&
      form.efhc_amount_d8.trim(),
  );
}

export default function AdminSalePackagesPage() {
  const adminApiRequest = useAdminLinkedTransport();
  const [items, setItems] = useState<SalePackage[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<PackageFilter>("all");
  const [selectedId, setSelectedId] = useState<DbId | null>(null);
  const [mutationMode, setMutationMode] =
    useState<PackageMutationMode>(null);
  const [mutationForm, setMutationForm] =
    useState<SalePackageForm>(emptyPackageForm);
  const [confirmAction, setConfirmAction] =
    useState<PackageConfirmAction>(null);
  const [mutationBusy, setMutationBusy] = useState(false);
  const [confirmPhrase, setConfirmPhrase] = useState("");

  async function load(readMode: "page" | "fresh" = "fresh") {
    setLoading(true);
    setError(null);
    try {
      const out = await adminApiRequest<SalePackagesOut>(
        ADMIN_SALE_PACKAGES_PATH,
        "GET", {}, readMode,
      );
      const nextItems = Array.isArray(out?.items) ? out.items : [];
      setItems(nextItems);
    } catch (e: any) {
      setError(adminSafeLoadError(e));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load("page");
  }, []);

  const activeCount = useMemo(
    () => items.filter((item) => item.is_active).length,
    [items],
  );

  const filteredItems = useMemo(() => {
    if (filter === "active") {
      return items.filter((item) => item.is_active);
    }
    if (filter === "inactive") {
      return items.filter((item) => !item.is_active);
    }
    return items;
  }, [filter, items]);

  const packageWindow = useAdminListWindow(filteredItems, filter);

  const selectedItem = useMemo(() => items.find((item) => item.id === selectedId) ?? null, [items, selectedId]);

  function openCreateModal() {
    setSelectedId(null);
    setMutationForm(emptyPackageForm);
    setMutationMode("create");
  }

  function openEditModal(item: SalePackage | null) {
    if (!item) return;
    setSelectedId(item.id);
    setMutationForm(formFromPackage(item));
    setMutationMode("edit");
  }

  async function submitPackageMutation() {
    if (!hasRequiredFormValues(mutationForm)) return;
    // An edit must remain attached to the exact selected package, never a fallback row.
    if (mutationMode === "edit" && !selectedItem) {
      setError("Выбранный пакет недоступен. Обновите список.");
      return;
    }
    setMutationBusy(true);
    setError(null);
    try {
      if (mutationMode === "create") {
        const created = await adminApiRequest<SalePackage>(
          ADMIN_SALE_PACKAGES_PATH,
          "POST",
          {
            body: {
              title: mutationForm.title.trim(),
              asset: mutationForm.asset.trim(),
              price_asset_d8: mutationForm.price_asset_d8.trim(),
              efhc_amount_d8: mutationForm.efhc_amount_d8.trim(),
              is_active: false,
            },
            idempotencyKey: newIdempotencyKey(),
          },
        );
        if (created?.id) setSelectedId(created.id);
      }
      if (mutationMode === "edit" && selectedItem) {
        await adminApiRequest<SalePackage>(
          adminPath(ADMIN_SALE_PACKAGES_PACKAGE_ID_PATH, {
            package_id: selectedItem.id,
          }),
          "PUT",
          {
            body: {
              title: mutationForm.title.trim(),
              asset: mutationForm.asset.trim(),
              price_asset_d8: mutationForm.price_asset_d8.trim(),
              efhc_amount_d8: mutationForm.efhc_amount_d8.trim(),
            },
            idempotencyKey: newIdempotencyKey(),
          },
        );
      }
      setMutationMode(null);
      await load();
    } catch (e: any) {
      setError(adminSafeLoadError(e));
    } finally {
      setMutationBusy(false);
    }
  }

  async function togglePackage(item: SalePackage) {
    setMutationBusy(true);
    setError(null);
    try {
      await adminApiRequest<SalePackage>(
        adminPath(ADMIN_SALE_PACKAGES_PACKAGE_ID_TOGGLE_PATH, {
          package_id: item.id,
        }),
        "POST",
        { idempotencyKey: newIdempotencyKey() },
      );
      setConfirmAction(null);
      setConfirmPhrase("");
      await load();
    } catch (e: any) {
      setError(adminSafeLoadError(e));
    } finally {
      setMutationBusy(false);
    }
  }

  return (
    <AdminPage title="Магазин · Пакеты EFHC" compactNavigation backHref="/admin/shop">
      <div className="contents" data-admin-sale-packages-surface="v352" data-eam-family="EAM-ADMIN-026">
        {error ? (
          <TelegramInfoBlock title="Статус раздела">{error}</TelegramInfoBlock>
        ) : null}

        <div className="grid grid-cols-2 gap-2 md:grid-cols-3">
          <AdminStatCard label="Всего пакетов" value={loading || error ? "—" : String(items.length)} />
          <AdminStatCard label="Активных" value={loading || error ? "—" : String(activeCount)} tone={activeCount > 0 ? "success" : "neutral"} />
          <AdminStatCard label="Выключено" value={loading || error ? "—" : String(items.length - activeCount)} />
        </div>

        <AdminListShell
          title="Пакеты EFHC"
          actions={<Button onClick={openCreateModal} disabled={mutationBusy || loading}>Добавить пакет</Button>}
        >
          <div className="grid grid-cols-3 gap-2" aria-label="Фильтр пакетов">
            {([
              ["all", "Все"],
              ["active", "Активные"],
              ["inactive", "Выключенные"],
            ] as Array<[PackageFilter, string]>).map(([value, label]) => (
              <Button key={value} variant={filter === value ? "primary" : "secondary"} onClick={() => setFilter(value)}>
                {label}
              </Button>
            ))}
          </div>
          <Button variant="secondary" onClick={() => void load()} disabled={mutationBusy || loading}>
            {loading ? "Обновление…" : "Обновить список"}
          </Button>

          {loading ? <TelegramSectionRow title="Загрузка" rightSlot={<TelegramStatusBadge label="Загрузка" tone="neutral" />} /> : null}
          {!loading && !error && filteredItems.length === 0 ? (
            <TelegramSectionRow title="Пакетов нет" subtitle="По выбранному фильтру пакеты не найдены." rightSlot={<TelegramStatusBadge label="Нет данных" tone="neutral" />} />
          ) : null}

          {packageWindow.visibleItems.map((item) => (
            <article key={item.id} className="grid gap-3 rounded-2xl border border-[color:var(--tg-hint)]/20 p-3" data-admin-primitive="card">
              <div className="min-w-0">
                <strong className="block break-words">{item.title}</strong>
                <div className="mt-1 text-xs efhc-text-muted break-words tabular-nums">
                  {displayCoinSymbol(item.asset)} · {item.price_asset_d8} → {item.efhc_amount_d8} EFHCm
                </div>
              </div>
              <TelegramStatusBadge label={item.is_active ? "Активен" : "Выключен"} tone={item.is_active ? "connected" : "warning"} />
              <div className="grid grid-cols-2 gap-2">
                <Button variant="secondary" onClick={() => openEditModal(item)} disabled={mutationBusy || loading}>Редактировать</Button>
                <Button variant={item.is_active ? "ghost" : "secondary"} disabled={mutationBusy || loading} onClick={() => {
                  setConfirmPhrase("");
                  setConfirmAction({ kind: "toggle", item });
                }}>{item.is_active ? "Выключить" : "Включить"}</Button>
              </div>
            </article>
          ))}

          <AdminListExpandControl
            shown={packageWindow.visibleCount}
            total={packageWindow.totalCount}
            onExpand={packageWindow.expand}
            onCollapse={packageWindow.collapse}
          />
        </AdminListShell>
      </div>

      <AdminPromptModal
        dataAdminPromptMarker="sale-packages-editor-v352"
        open={mutationMode !== null}
        title={
          mutationMode === "create"
            ? "Создать пакет"
            : "Редактировать пакет"
        }
        submitLabel={
          mutationMode === "create" ? "Создать" : "Сохранить"
        }
        busy={mutationBusy}
        submitDisabled={!hasRequiredFormValues(mutationForm) || (mutationMode === "edit" && !selectedItem)}
        values={mutationForm}
        fields={[
          { key: "title", label: "Название" },
          { key: "asset", label: "Код актива API" },
          { key: "price_asset_d8", label: "Цена" },
          { key: "efhc_amount_d8", label: "Количество EFHC" },
        ]}
        onChange={(key, value) => {
          setMutationForm((prev) => ({ ...prev, [key]: value }));
        }}
        onClose={() => setMutationMode(null)}
        onSubmit={() => void submitPackageMutation()}
      />

      <AdminPromptModal
        dataAdminPromptMarker="sale-packages-toggle-v352"
        open={Boolean(confirmAction)}
        title={
          confirmAction?.item.is_active
            ? "Подтвердить деактивацию пакета"
            : "Подтвердить активацию пакета"
        }
        submitLabel={
          confirmAction?.item.is_active
            ? "Деактивировать"
            : "Активировать"
        }
        busy={mutationBusy}
        values={{
          phrase: confirmPhrase,
          package: confirmAction
            ? `${confirmAction.item.id}: ${confirmAction.item.title}`
            : "",
        }}
        fields={[
          { key: "package", label: "Пакет" },
          {
            key: "phrase",
            label: "Фраза подтверждения",
            placeholder: "подтверждаю",
          },
        ]}
        submitDisabled={confirmPhrase.trim().toLowerCase() !== "подтверждаю"}
        onChange={(key, value) => {
          if (key === "phrase") setConfirmPhrase(value);
        }}
        onClose={() => setConfirmAction(null)}
        onSubmit={() => {
          if (confirmAction) void togglePackage(confirmAction.item);
        }}
      />
    </AdminPage>
  );
}
