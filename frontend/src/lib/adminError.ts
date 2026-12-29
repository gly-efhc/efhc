import { mapErrorToUi, type UiError } from "./publicError";

type Translator = (key: string) => string;

const ACTION_FAILED = [
  "Действие временно недоступно.",
  "Обновите данные и попробуйте снова.",
].join(" ");

const LOAD_FAILED = [
  "Данные временно недоступны.",
  "Обновите раздел.",
].join(" ");

const SAFE_DETAIL = "Данные временно недоступны.";

const FALLBACKS: Record<string, string> = {
  "admin.errors.action_failed": ACTION_FAILED,
  "admin.errors.load_failed": LOAD_FAILED,
  "admin.errors.data_unavailable_detail": SAFE_DETAIL,
  "admin.errors.export_capacity": "Недостаточно временного места для полного файла. Выберите меньший объём и повторите.",
  "admin.errors.export_busy": "Другой файл уже готовится. Дождитесь завершения скачивания.",
};

export function adminUiError(
  error: unknown,
  fallbackKey = "admin.errors.action_failed",
): UiError {
  // These reasons are emitted only by the authenticated Telegram task activation.
  const payload = (error as { payload?: { error?: string; details?: { reason?: string } } } | null)?.payload;
  if (payload?.error === "ad_task_activation") return {kind: "validation", i18nKey: "", fallbackText: "Выберите подключённый рекламный сервис, готовый к проверке награды.", retryable: true, severity: "inline"};
  if (payload?.error === "partner_task_activation") return {kind: "validation", i18nKey: "", fallbackText: "Укажите ссылку HTTPS, идентификатор и публичный ключ Ed25519 партнёра. Подтверждения должны поступать от партнёра.", retryable: true, severity: "inline"};
  if (payload?.error === "website_visit_activation") return {kind: "validation", i18nKey: "", fallbackText: "Укажите корректный HTTP(S) адрес для однократного перехода на сайт.", retryable: true, severity: "inline"};
  const telegramReason = payload?.error === "telegram_task_activation" ? payload.details?.reason : null;
  const telegramFailure = telegramReason ? ({
    telegram_bot_not_admin: "Назначьте бота администратором Telegram-группы или канала, затем включите задание.",
    telegram_verification_unavailable: "Не удалось проверить права бота в Telegram. Проверьте подключение, адрес группы и повторите.",
    telegram_target_missing: "Укажите Telegram-группу или канал.",
    telegram_audience_invalid: "Выберите корректный набор языков аудитории.",
  } as Record<string, string>)[telegramReason] : undefined;
  if (telegramFailure) return {kind: "validation", i18nKey: "", fallbackText: telegramFailure, retryable: true, severity: "inline"};
  const exportFailure = error instanceof Error ? ({
    WITHDRAWAL_CANCEL_REQUESTED: "Пользователь запросил отмену заявки. Новую выплату не запускаем до проверки.",
    JOURNAL_EXPORT_TOO_LARGE: "Размер исходного файла превышает 50 МБ. Уточните фильтр журнала.",
    JOURNAL_EXPORT_TELEGRAM_REQUIRED: "Для получения файла нужен привязанный Telegram.",
    JOURNAL_EXPORT_TELEGRAM_REJECTED: "Telegram отклонил отправку файла. Проверьте чат бота.",
    JOURNAL_EXPORT_TELEGRAM_UNCERTAIN: "Отправка файла не подтверждена. Проверьте чат бота.",
  } as Record<string, string>)[error.message] : undefined;
  if (exportFailure) return {kind: "validation", i18nKey: "", fallbackText: exportFailure, retryable: false, severity: "inline"};
  if (error instanceof Error && error.message === "ADMIN_LOG_EXPORT_CAPACITY") {
    fallbackKey = "admin.errors.export_capacity";
  } else if (error instanceof Error && error.message === "ADMIN_LOG_EXPORT_BUSY") {
    fallbackKey = "admin.errors.export_busy";
  }
  const ui = mapErrorToUi(error, fallbackKey);
  if (ui.kind === "auth" || ui.kind === "permission") {
    return ui;
  }
  return {
    ...ui,
    i18nKey: fallbackKey,
    fallbackText: FALLBACKS[fallbackKey] || ACTION_FAILED,
    severity: ui.severity === "silent" ? "inline" : ui.severity,
  };
}

export function adminUiErrorMessage(
  error: unknown,
  t?: Translator,
  fallbackKey = "admin.errors.action_failed",
): string {
  const ui = adminUiError(error, fallbackKey);
  if (t && ui.i18nKey) {
    const translated = t(ui.i18nKey);
    if (translated && translated !== ui.i18nKey) return translated;
  }
  return ui.fallbackText;
}

export function adminSafeLoadError(
  error: unknown,
  t?: Translator,
): string {
  return adminUiErrorMessage(error, t, "admin.errors.load_failed");
}
