import { retainExistingPlacement } from "../../lib/tasks/adPlacement";
import { AdminThemedSelect } from "./AdminThemedSelect";
import React, { useEffect, useMemo, useState } from "react";

import { useT } from "../../hooks/useT";
import { languageFlag } from "../../lib/languagePresentation";
import { adminUiErrorMessage } from "../../lib/adminError";
import { ADMIN_ADS_PROVIDERS_PATH } from "../../lib/api/generated/adminSeams";
import { fromScaledBigint, toScaledBigintDown } from "../../lib/format";
import {
  TASK_TEMPLATES,
  TASK_AUDIENCE_LANGUAGES,
  telegramTaskAudience,
  adminTaskTemplateForRecord,
  taskTemplateForRecord,
  taskTemplateTarget,
  type TaskTemplateDefinition,
  type TaskTemplateId,
} from "../../lib/tasks/templates";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import type { DbId } from "../../types/db-id";
import { Button } from "../ui/Button";
import { Modal } from "../ui/Modal";

export type AdminTaskEditorItem = {
  id: DbId;
  code: string;
  title: string;
  description: string | null;
  is_active: boolean;
  bonus_efhc: string;
  kind: string;
  price_usd_hint: string | null;
  limit_per_user: number;
  total_limit: number | null;
  performed_count: number;
  proof_type: string | null;
  proof_hint: string | null;
  meta: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
};

export type AdminTaskEditorPayload = {
  code: string;
  title: string;
  description: string | null;
  is_active: boolean;
  bonus_efhc: string;
  kind: string;
  price_usd_hint: string | null;
  limit_per_user: number;
  total_limit: number | null;
  proof_type: null;
  proof_hint: null;
  meta: Record<string, unknown> | null;
};

type ProviderRow = {
  code: string;
  title?: string;
  display_name?: string;
  enabled: boolean;
  is_configured: boolean;
  rewarded_enabled?: boolean;
  contract_status?: string;
};

type Props = {
  mode: "create" | "edit";
  task: AdminTaskEditorItem | null;
  busy: boolean;
  onCreate: (payload: AdminTaskEditorPayload) => Promise<void>;
  onUpdate: (taskId: DbId, payload: Partial<AdminTaskEditorPayload>) => Promise<void>;
  onDone?: () => void;
};

type FormState = {
  templateId: TaskTemplateId;
  bonusEfhc: string;
  totalLimit: string;
  targetUrl: string;
  partnerId: string;
  partnerPublicKey: string;
  audienceLanguages: string[] | null;
  adPrimaryProvider: string;
  adDailyLimit: string;
  legacyTitle: string;
  legacyDescription: string;
};

const DEFAULT_TEMPLATE_ID: TaskTemplateId = "telegram_join";

const EMPTY_FORM: FormState = {
  templateId: DEFAULT_TEMPLATE_ID,
  bonusEfhc: "0.01000000",
  totalLimit: "",
  targetUrl: "",
  partnerId: "",
  partnerPublicKey: "",
  audienceLanguages: [],
  adPrimaryProvider: "",
  adDailyLimit: "10",
  legacyTitle: "",
  legacyDescription: "",
};

function fieldClass(): string {
  return "efhc-input";
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function adsMeta(meta: Record<string, unknown> | null): Record<string, unknown> {
  return record((meta || {}).ads);
}

function normalizeD8(value: string): string {
  const raw = value.trim().replace(",", ".");
  if (!/^\d+(?:\.\d{1,8})?$/.test(raw)) {
    throw new Error("Бонус должен быть положительным числом с точностью не более 8 знаков.");
  }
  const scaled = toScaledBigintDown(raw, 8);
  if (scaled <= 0n) throw new Error("Бонус EFHCb должен быть больше нуля.");
  return fromScaledBigint(scaled, 8);
}

function integerOrNull(value: string, label: string): number | null {
  const raw = value.trim();
  if (!raw) return null;
  if (!/^\d+$/.test(raw)) throw new Error(`${label} должен быть целым неотрицательным числом.`);
  const parsed = Number(raw);
  if (!Number.isSafeInteger(parsed)) throw new Error(`${label} слишком большой.`);
  return parsed;
}

function generatedCode(template: TaskTemplateDefinition): string {
  return `${template.kind}_${Date.now().toString(36)}`.slice(0, 64);
}

function telegramChatFromTarget(value: string): string | null {
  const raw = value.trim();
  if (/^@[A-Za-z0-9_]{4,}$/.test(raw)) return raw;
  if (/^-?\d{5,}$/.test(raw)) return raw;
  const match = raw.match(/^https?:\/\/(?:www\.)?t\.me\/([A-Za-z0-9_]{4,})(?:\/.*)?$/i);
  return match ? `@${match[1]}` : null;
}

function normalizeHttpTarget(value: string, label: string): string {
  const raw = value.trim();
  try {
    const parsed = new URL(raw);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") throw new Error();
    return parsed.toString();
  } catch {
    throw new Error(`${label}: укажите корректную http/https ссылку.`);
  }
}

// Retire only the calendar availability fields when an existing ad task is saved.
function withoutAdCalendar(meta: Record<string, unknown> | null): Record<string, unknown> | null {
  if (!meta) return null;
  const clean = { ...meta };
  delete clean.starts_at;
  delete clean.ends_at;
  if (clean.ads && typeof clean.ads === "object" && !Array.isArray(clean.ads)) {
    const ads = { ...record(clean.ads) };
    delete ads.starts_at;
    delete ads.ends_at;
    clean.ads = ads;
  }
  return clean;
}

function hasAdCalendar(meta: Record<string, unknown> | null): boolean {
  const root = meta || {};
  const ads = record(root.ads);
  return ["starts_at", "ends_at"].some(key => key in root || key in ads);
}

function formFromTask(task: AdminTaskEditorItem): FormState {
  const template = adminTaskTemplateForRecord(task);
  const ads = adsMeta(task.meta);
  return {
    templateId: template?.id || DEFAULT_TEMPLATE_ID,
    bonusEfhc: task.bonus_efhc,
    totalLimit: task.total_limit == null ? "" : String(task.total_limit),
    targetUrl: taskTemplateTarget(task.meta),
    partnerId: String(record(task.meta?.partner_proof).partner_id || ""),
    partnerPublicKey: String(record(task.meta?.partner_proof).ed25519_public_key || ""),
    audienceLanguages: telegramTaskAudience(task.meta),
    adPrimaryProvider: String(ads.primary_provider || ""),
    adDailyLimit: String(ads.daily_limit ?? 10),
    legacyTitle: task.title || "",
    legacyDescription: task.description || "",
  };
}

function providerLabel(provider: ProviderRow): string {
  return String(provider.title || provider.display_name || provider.code);
}

// The Admin API owns the seven-network catalog. The timer is diagnostic only.
// Connection status is separate from activation; an absent integration is not usable.
function taskProviderOptions(providers: ProviderRow[]) {
  return providers.filter(provider => provider.code !== "builtin_timer").map(provider => {
    const pending = ["PENDING_RUNTIME_INTEGRATION", "CABINET_CONTRACT_REQUIRED"].includes(provider.contract_status || "");
    const connected = Boolean(provider.is_configured) && !pending;
    return {
      code: provider.code,
      label: `${providerLabel(provider)} — ${connected ? "подключён" : "не подключён"}`,
      disabled: !connected,
    };
  });
}

function AdminTaskAudiencePicker(props: { value: string[] | null; onChange: (value: string[]) => void }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<string[] | null>(null);
  const summary = props.value === null ? "Выберите языки" : props.value.length === 0 ? "Все языки"
    : props.value.length === 1 ? (TASK_AUDIENCE_LANGUAGES.find(([code]) => code === props.value?.[0])?.[1] || "")
    : `Выбрано: ${props.value.length} из ${TASK_AUDIENCE_LANGUAGES.length}`;
  function choose(code: string) {
    setDraft(current => {
      const selected = current || [];
      const next = selected.includes(code) ? selected.filter(item => item !== code) : [...selected, code];
      // Empty means all only when 'Все языки' is chosen explicitly.
      return next.length === 0 ? selected : TASK_AUDIENCE_LANGUAGES.map(([lang]) => lang).filter(lang => next.includes(lang));
    });
  }
  return (
    <>
      <button type="button" className={`efhc-admin-themed-select-trigger ${fieldClass()}`}
        aria-label="Языки аудитории" aria-haspopup="dialog" aria-expanded={open}
        onClick={() => { setDraft(props.value === null ? null : [...props.value]); setOpen(true); }}>
        <span className="efhc-admin-themed-select-label">{summary}</span>
        <span aria-hidden="true" className="efhc-admin-themed-select-chevron">⌄</span>
      </button>
      <Modal open={open} onClose={() => setOpen(false)} title="Языки аудитории" surface="admin-select">
        <div className="efhc-admin-themed-select-options" data-admin-primitive="modal" data-admin-select-blur="true" data-admin-task-audience>
          <button type="button" className="efhc-admin-themed-select-option" aria-pressed={draft?.length === 0}
            onClick={() => setDraft([])}>
            <span aria-hidden="true" data-admin-task-audience-flag>🌐</span>
            <span>Все языки</span>
            <span aria-hidden="true" className="efhc-admin-themed-select-mark">{draft?.length === 0 ? "✓" : ""}</span>
          </button>
          <div role="group" aria-label="Выберите один или несколько языков"
            data-admin-task-audience-list>
            {TASK_AUDIENCE_LANGUAGES.map(([code, label]) => {
              const selected = draft?.includes(code) === true;
              return <button type="button" key={code} className="efhc-admin-themed-select-option"
                data-admin-task-audience-language={code}
                aria-pressed={selected} aria-disabled={selected && draft?.length === 1}
                onClick={() => choose(code)}>
                <span aria-hidden="true" data-admin-task-audience-flag>{code === "pt-BR" ? "🇧🇷" : languageFlag(code)}</span>
                <span>{label}</span>
                <span aria-hidden="true" className="efhc-admin-themed-select-mark">{selected ? "✓" : ""}</span>
              </button>;
            })}
          </div>
          <Button disabled={draft === null} onClick={() => {
            if (draft !== null) { props.onChange(draft); setOpen(false); }
          }}>Готово</Button>
        </div>
      </Modal>
    </>
  );
}

export function AdminTasksEditorPanel(props: Props) {
  const t = useT();
  const adminApiRequest = useAdminLinkedTransport();
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [localError, setLocalError] = useState<string | null>(null);
  const [providers, setProviders] = useState<ProviderRow[]>([]);
  const taskProviders = taskProviderOptions(providers);

  useEffect(() => {
    let alive = true;
    void adminApiRequest<ProviderRow[]>(ADMIN_ADS_PROVIDERS_PATH, "GET")
      .then((rows) => { if (alive) setProviders(Array.isArray(rows) ? rows : []); })
      .catch(() => { if (alive) setProviders([]); });
    return () => { alive = false; };
  }, [adminApiRequest]);

  useEffect(() => {
    if (props.mode === "edit" && props.task) setForm(formFromTask(props.task));
    else setForm({ ...EMPTY_FORM });
    setLocalError(null);
  }, [props.mode, props.task]);

  const selectedTemplate = useMemo(
    () => TASK_TEMPLATES.find((item) => item.id === form.templateId) || TASK_TEMPLATES[0],
    [form.templateId],
  );
  const taskTemplate = props.task ? adminTaskTemplateForRecord(props.task) : null;
  const exactLegacyTemplate = Boolean(props.mode === "edit" && props.task && taskTemplate && !taskTemplateForRecord(props.task.kind, props.task.meta));
  const legacyTask = Boolean(props.mode === "edit" && props.task && !taskTemplate);
  const isAdTask = selectedTemplate.advertising;
  const isPartner = selectedTemplate.id === "partner_webapp" || selectedTemplate.id === "partner_bot";

  function update<K extends keyof FormState>(key: K, value: FormState[K]): void {
    setForm((current) => ({ ...current, [key]: value }));
  }

  function changeTemplate(templateId: TaskTemplateId): void {
    setForm((current) => ({ ...EMPTY_FORM, templateId, bonusEfhc: current.bonusEfhc }));
    setLocalError(null);
  }

  function buildTemplateMeta(template: TaskTemplateDefinition): Record<string, unknown> {
    const meta: Record<string, unknown> = {
      template: {
        id: template.id,
        version: 1,
        title_key: template.titleKey,
        description_key: template.descriptionKey,
      },
    };

    if (template.advertising) {
      const dailyLimit = integerOrNull(form.adDailyLimit, "Дневной лимит рекламы");
      if (!dailyLimit || dailyLimit < 1 || dailyLimit > 100) throw new Error("Дневной лимит рекламы: от 1 до 100.");
      if (!form.adPrimaryProvider.trim()) throw new Error("Выберите рекламный сервис.");
      meta.ads = {
        primary_provider: form.adPrimaryProvider.trim(),
        daily_limit: dailyLimit,
        fallback_enabled: false,
        required_format: "rewarded",
        ...retainExistingPlacement(props.mode === "edit" && props.task ? adsMeta(props.task.meta) : null),
      };
      return meta;
    }

    const target = form.targetUrl.trim();
    if (!target) throw new Error(`Укажите: ${selectedTemplate.targetLabel || "цель задания"}.`);

    if (template.id === "telegram_join") {
      const chat = telegramChatFromTarget(target);
      if (!chat) {
        throw new Error("Для Telegram укажите t.me ссылку, @username или числовой chat ID, доступный боту.");
      }
      meta.channels = [chat];
      if (form.audienceLanguages === null) throw new Error("Выберите языки аудитории.");
      meta.audience_languages = [...form.audienceLanguages];
      meta.automatic = { target_url: target, platform: "telegram" };
      return meta;
    }

    const normalizedTarget = normalizeHttpTarget(target, selectedTemplate.targetLabel || "Ссылка");
    meta.automatic = {
      target_url: normalizedTarget,
      platform: template.id === "partner_bot" ? "telegram" : "web",
      action: template.id === "website_visit"
        ? "visit"
        : template.id === "partner_webapp"
          ? "open_webapp"
          : "start_bot",
    };
    if (template.id === "partner_webapp" || template.id === "partner_bot") {
      const partnerId = form.partnerId.trim();
      const publicKey = form.partnerPublicKey.trim().toLowerCase();
      if (!/^[A-Za-z0-9_-]{1,64}$/.test(partnerId) || !/^[0-9a-f]{64}$/.test(publicKey)) {
        throw new Error("Укажите идентификатор партнёра и его публичный ключ Ed25519 (64 шестнадцатеричных символа).");
      }
      meta.partner_proof = {partner_id: partnerId, ed25519_public_key: publicKey};
    }
    return meta;
  }

  function payloadFromForm(): AdminTaskEditorPayload {
    if (legacyTask && props.task) {
      return {
        code: props.task.code,
        title: form.legacyTitle.trim() || props.task.title,
        description: form.legacyDescription.trim() || null,
        is_active: props.task.is_active,
        bonus_efhc: normalizeD8(form.bonusEfhc),
        kind: props.task.kind,
        price_usd_hint: props.task.price_usd_hint,
        limit_per_user: props.task.limit_per_user,
        total_limit: props.task.total_limit,
        proof_type: null,
        proof_hint: null,
        meta: ["watch_ad", "ads"].includes(props.task.kind)
          ? withoutAdCalendar(props.task.meta)
          : props.task.meta,
      };
    }

    const template = selectedTemplate;
    const totalLimit = template.advertising ? null : integerOrNull(form.totalLimit, "Общий лимит");
    const bonus = normalizeD8(form.bonusEfhc);
    const code = props.mode === "edit" && props.task ? props.task.code : generatedCode(template);
    const meta = buildTemplateMeta(template);

    return {
      code,
      title: template.adminLabel,
      description: null,
      is_active: props.mode === "edit" && props.task ? props.task.is_active : false,
      bonus_efhc: bonus,
      kind: template.kind,
      price_usd_hint: props.task?.price_usd_hint ?? null,
      limit_per_user: template.defaultLimitPerUser,
      total_limit: template.advertising ? null : totalLimit,
      proof_type: null,
      proof_hint: null,
      meta,
    };
  }

  function legacyTemplatePatch(task: AdminTaskEditorItem): Partial<AdminTaskEditorPayload> {
    const original = formFromTask(task);
    const patch: Partial<AdminTaskEditorPayload> = {};
    if (form.bonusEfhc !== original.bonusEfhc) patch.bonus_efhc = normalizeD8(form.bonusEfhc);
    if (!selectedTemplate.advertising && form.totalLimit !== original.totalLimit) {
      patch.total_limit = integerOrNull(form.totalLimit, "Общий лимит");
    }
    const changedConfig = selectedTemplate.advertising
      ? (["adPrimaryProvider", "adDailyLimit"] as const).some(key => form[key] !== original[key])
      : form.targetUrl !== original.targetUrl || form.partnerId !== original.partnerId || form.partnerPublicKey !== original.partnerPublicKey ||
        JSON.stringify(form.audienceLanguages) !== JSON.stringify(original.audienceLanguages) ||
        (selectedTemplate.id === "telegram_join" && Boolean(form.targetUrl.trim()) && !Array.isArray(task.meta?.audience_languages));
    if (changedConfig) {
      const configured = buildTemplateMeta(selectedTemplate);
      const existing = task.meta || {};
      const meta: Record<string, unknown> = { ...existing };
      if (selectedTemplate.advertising) {
        const ads = { ...record(existing.ads), ...record(configured.ads) };
        meta.ads = ads;
      } else {
        meta.automatic = { ...record(existing.automatic), ...record(configured.automatic) };
        if (configured.partner_proof) { meta.partner_proof = configured.partner_proof; meta.template = configured.template; }
        if (Array.isArray(configured.channels)) {
          const additional = Array.isArray(existing.channels) ? existing.channels.slice(1) : [];
          meta.channels = [...configured.channels, ...additional];
          meta.audience_languages = configured.audience_languages;
          delete meta.audience_language;
        }
      }
      // No unrelated metadata migration, title/description rewrite, proof change or activation.
      patch.meta = selectedTemplate.advertising ? withoutAdCalendar(meta) : meta;
    } else if (selectedTemplate.advertising && hasAdCalendar(task.meta)) {
      // Retire obsolete keys without rewriting an unchanged provider configuration.
      patch.meta = withoutAdCalendar(task.meta);
    }
    return patch;
  }

  async function submit(): Promise<void> {
    setLocalError(null);
    try {
      if (exactLegacyTemplate && props.task) {
        const patch = legacyTemplatePatch(props.task);
        if (Object.keys(patch).length) await props.onUpdate(props.task.id, patch);
        props.onDone?.();
        return;
      }
      const payload = payloadFromForm();
      if (props.mode === "create") await props.onCreate(payload);
      else if (props.task) await props.onUpdate(props.task.id, payload);
      props.onDone?.();
    } catch (error) {
      setLocalError(adminUiErrorMessage(error, t));
    }
  }

  return (
    <div className="grid gap-3 min-w-0" data-admin-task-editor="minimal-task-editor" data-eam-family="EAM-ADMIN-018">
      {legacyTask ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 min-w-0" data-admin-task-template-fields>
          <label className="grid min-w-0 gap-1 sm:col-span-2">
            <span>Тип задания</span>
            <input className={fieldClass()} value="Наследственное задание" disabled />
          </label>
          <label className="grid min-w-0 gap-1">
            <span>Награда · EFHCb</span>
            <input className={fieldClass()} inputMode="decimal" value={form.bonusEfhc} onChange={(event) => update("bonusEfhc", event.target.value)} />
          </label>
          <label className="grid min-w-0 gap-1">
            <span>Название</span>
            <input className={fieldClass()} value={form.legacyTitle} onChange={(event) => update("legacyTitle", event.target.value)} />
          </label>
          <label className="grid min-w-0 gap-1 sm:col-span-2">
            <span>Описание</span>
            <textarea className={`${fieldClass()} min-h-[96px]`} value={form.legacyDescription} onChange={(event) => update("legacyDescription", event.target.value)} />
          </label>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 min-w-0" data-admin-task-template-fields>
          <label className="grid min-w-0 gap-1 sm:col-span-2">
            <span>Тип задания</span>
            <AdminThemedSelect aria-label="Тип задания" blurBackdrop
              className={fieldClass()}
              value={form.templateId}
              onChange={(event) => changeTemplate(event.target.value as TaskTemplateId)}
              disabled={props.mode === "edit"}
            >
              {TASK_TEMPLATES.map((template) => <option key={template.id} value={template.id}>{template.adminLabel}</option>)}
            </AdminThemedSelect>
          </label>

          <label className="grid min-w-0 gap-1">
            <span>Награда · EFHCb</span>
            <input className={fieldClass()} inputMode="decimal" value={form.bonusEfhc} onChange={(event) => update("bonusEfhc", event.target.value)} />
          </label>

          {isAdTask ? (
            <>
              <label className="grid min-w-0 gap-1">
                <span>Рекламный сервис</span>
                <AdminThemedSelect aria-label="Рекламный сервис" blurBackdrop className={fieldClass()} value={form.adPrimaryProvider} onChange={(event) => update("adPrimaryProvider", event.target.value)}>
                  <option value="">Выберите сервис</option>
                  {form.adPrimaryProvider && !taskProviders.some(provider => provider.code === form.adPrimaryProvider) ? <option value={form.adPrimaryProvider} disabled>{form.adPrimaryProvider} — недоступен</option> : null}
                  {taskProviders.map((provider) => (
                    <option key={provider.code} value={provider.code} disabled={provider.disabled}>
                      {provider.label}
                    </option>
                  ))}
                </AdminThemedSelect>
              </label>
              <label className="grid min-w-0 gap-1">
                <span>Просмотров в сутки</span>
                <input className={fieldClass()} inputMode="numeric" value={form.adDailyLimit} onChange={(event) => update("adDailyLimit", event.target.value)} />
              </label>
            </>
          ) : (
            <>
              <label className="grid min-w-0 gap-1 sm:col-span-2">
                <span>{selectedTemplate.targetLabel}</span>
                <input className={fieldClass()} value={form.targetUrl} onChange={(event) => update("targetUrl", event.target.value)} placeholder={selectedTemplate.targetPlaceholder || ""} />
              </label>
              {isPartner ? (
                <>
                  <label className="grid min-w-0 gap-1">
                    <span>Идентификатор партнёра</span>
                    <input className={fieldClass()} value={form.partnerId} onChange={(event) => update("partnerId", event.target.value)} />
                  </label>
                  <label className="grid min-w-0 gap-1 sm:col-span-2">
                    <span>Публичный ключ Ed25519</span>
                    <input className={fieldClass()} value={form.partnerPublicKey} onChange={(event) => update("partnerPublicKey", event.target.value)} autoComplete="off" spellCheck={false} />
                  </label>
                </>
              ) : null}
              {selectedTemplate.id === "telegram_join" ? (
                <div className="grid min-w-0 gap-1">
                  <span>Языки аудитории</span>
                  <AdminTaskAudiencePicker value={form.audienceLanguages} onChange={(value) => update("audienceLanguages", value)} />
                </div>
              ) : null}
              <label className="grid min-w-0 gap-1">
                <span>Общий лимит</span>
                <input className={fieldClass()} inputMode="numeric" value={form.totalLimit} onChange={(event) => update("totalLimit", event.target.value)} placeholder="Без лимита" />
              </label>
            </>
          )}
        </div>
      )}

      {localError ? <div className="efhc-admin-task-modal-error" role="alert">{localError}</div> : null}

      <div className="flex justify-end gap-2 pt-2 border-t border-[color:var(--tg-hint)]/20">
        <Button onClick={() => void submit()} disabled={props.busy}>
          {props.busy ? "Сохранение…" : props.mode === "create" ? "Создать" : "Сохранить"}
        </Button>
      </div>
    </div>
  );
}
