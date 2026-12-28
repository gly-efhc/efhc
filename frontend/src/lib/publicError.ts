import { ApiError } from "./api";
import { JOURNAL_EXPORT_ERROR_KEYS, journalExportErrorCode } from "./preparedFileDownload";

export type UiErrorKind =
  | "validation"
  | "auth"
  | "permission"
  | "not_found"
  | "conflict"
  | "rate_limit"
  | "offline"
  | "network"
  | "cancelled"
  | "server"
  | "unknown";

export type UiError = {
  kind: UiErrorKind;
  i18nKey: string;
  fallbackText: string;
  retryable: boolean;
  severity: "silent" | "inline" | "toast" | "page";
  requestId?: string;
  technical?: unknown;
};

const NETWORK_RE = new RegExp(
  [
    "failed to fetch",
    "network ?error",
    "network request failed",
    "load failed",
  ].join("|"),
  "i",
);

const FALLBACKS = {
  auth: "Не удалось подтвердить вход. Перезапустите приложение.",
  permission: "Для этой учётной записи действие недоступно.",
  notFound: "Не найдено.",
  conflict: "Данные изменились. Обновите экран.",
  rateLimit: "Слишком много запросов. Попробуйте позже.",
  server: "Сервис временно недоступен. Попробуйте позже.",
  validation: "Проверьте введённые данные.",
  unknown: "Не удалось загрузить данные.",
};

// Browser errors can come from another realm and fail an instanceof check.
function transportFailure(error: unknown): "network" | "cancelled" | null {
  if (!error) return null;
  const { name, message, cause } = error as { name?: string; message?: string; cause?: unknown };
  const text = message ?? String(error);
  const timeout = name === "TimeoutError" || /timed?[ _-]?out/i.test(text)
    || (cause as { name?: string } | null)?.name === "TimeoutError";
  if (!timeout && (name === "AbortError" || name === "CancelledError")) return "cancelled";
  return timeout || name === "NetworkError" || NETWORK_RE.test(text) ? "network" : null;
}

function apiUi(
  error: ApiError,
  kind: UiErrorKind,
  i18nKey: string,
  fallbackText: string,
  retryable: boolean,
  severity: UiError["severity"],
): UiError {
  return {
    kind,
    i18nKey,
    fallbackText,
    retryable,
    severity,
    requestId: error.requestId,
    technical: error.payload,
  };
}

export function mapErrorToUi(
  error: unknown,
  fallbackKey = "common.load_error",
): UiError {
  const journalCode = journalExportErrorCode(error instanceof Error ? error.message : null);
  if (journalCode) {
    const key = JOURNAL_EXPORT_ERROR_KEYS[journalCode as keyof typeof JOURNAL_EXPORT_ERROR_KEYS];
    return {kind: journalCode === "JOURNAL_EXPORT_BUSY" ? "rate_limit" : "validation",
      i18nKey: key, fallbackText: FALLBACKS.validation, retryable: false, severity: "inline"};
  }
  if (error instanceof ApiError) {
    if (error.status === 401) {
      return apiUi(
        error,
        "auth",
        "common.session_expired",
        FALLBACKS.auth,
        true,
        "page",
      );
    }
    if (error.status === 403) {
      return apiUi(
        error,
        "permission",
        "common.action_not_available_now",
        FALLBACKS.permission,
        true,
        "page",
      );
    }
    if (error.status === 404) {
      return apiUi(
        error,
        "not_found",
        "common.not_found",
        FALLBACKS.notFound,
        false,
        "page",
      );
    }
    if (error.status === 409) {
      return apiUi(
        error,
        "conflict",
        "common.action_not_available_now",
        FALLBACKS.conflict,
        true,
        "inline",
      );
    }
    if (error.status === 429) {
      return apiUi(
        error,
        "rate_limit",
        "common.try_later",
        FALLBACKS.rateLimit,
        true,
        "inline",
      );
    }
    if (error.status >= 500 || error.status === 408) {
      return apiUi(
        error,
        "server",
        "common.service_temporarily_unavailable",
        FALLBACKS.server,
        true,
        "page",
      );
    }
    if (error.status === 400 || error.status === 422) {
      return apiUi(
        error,
        "validation",
        "common.action_not_available_now",
        FALLBACKS.validation,
        false,
        "inline",
      );
    }
  }
  // Browser connectivity hints cannot classify an operation failure. The shell
  // verifies offline state separately; a transport error only describes this request.
  const failure = error instanceof ApiError ? null : transportFailure(error);
  if (failure === "cancelled") {
    return {
      kind: failure,
      i18nKey: "",
      fallbackText: "",
      retryable: false,
      severity: "silent",
      technical: error,
    };
  }
  if (failure) {
    return {
      kind: failure,
      i18nKey: "common.service_temporarily_unavailable",
      fallbackText: FALLBACKS.server,
      retryable: true,
      severity: "page",
      technical: error,
    };
  }
  return {
    kind: "unknown",
    i18nKey: fallbackKey,
    fallbackText: FALLBACKS.unknown,
    retryable: true,
    severity: "inline",
    technical: error,
  };
}

export function publicApiErrorMessage(
  error: unknown,
  t: (key: string) => string,
  fallbackKey = "common.load_error",
): string {
  const ui = mapErrorToUi(error, fallbackKey);
  if (ui.severity === "silent") return "";
  const translated = t(ui.i18nKey);
  if (translated && translated !== ui.i18nKey) return translated;
  if (ui.kind === "offline" || ui.kind === "network") return ui.fallbackText;
  const fallback = t(fallbackKey);
  if (fallback && fallback !== fallbackKey) return fallback;
  // Preserve the action-specific and HTTP messages above. Localize the
  // last-resort text only when neither translation is available.
  const key = ui.kind === "unknown" ? "common.load_error"
    : ui.kind === "rate_limit" ? "common.try_later"
    : `error.fallback_${ui.kind}`;
  const message = t(key);
  return message && message !== key ? message : ui.fallbackText;
}
