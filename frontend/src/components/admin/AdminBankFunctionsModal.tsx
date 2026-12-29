import React, { useEffect, useMemo, useRef, useState } from "react";
import { Button } from "../ui/Button";
import { Modal } from "../ui/Modal";
import { useT } from "../../hooks/useT";
import { adminUiErrorMessage } from "../../lib/adminError";
import { cachedAdminView, captureAdminSession, isAdminSessionCurrent } from "../../lib/adminViewState";
import {
  ADMIN_BANK_BALANCE_PATH,
  ADMIN_BANK_BURN_PATH,
  ADMIN_BANK_MINT_PATH,
  type AdminBankBalanceResponse,
  type AdminBankMutationResponse,
} from "../../lib/api/generated/adminSeams";
import {
  ensureAdminBankMutationRequest,
  parseAdminBankBalanceResponse,
  parseAdminBankMutationResponse,
} from "../../lib/api/generated/adminSeamValidators";
import { formatD8ToHuman, sumScaledDown } from "../../lib/format";
import { newIdempotencyKey } from "../../lib/idempotency";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";

type BankFunctionMode = "mint" | "burn" | null;
const MINT_CONFIRM_PHRASE = "ПОДТВЕРЖДАЮ ПЛАНОВУЮ ЭМИССИЮ";
const BURN_CONFIRM_PHRASE = "ПОДТВЕРЖДАЮ АВАРИЙНУЮ ОПЕРАЦИЮ";
const MINT_DEFAULT_REASON = "Плановая эмиссия EFHC";
const BURN_DEFAULT_REASON = "Аварийная корректировка запаса Банка EFHC";

/** Mounted only for the current authenticated, server-verified Admin session. */
export function AdminBankFunctionsModal({ owner, onClose, onSuccess }: {
  owner: string;
  onClose: () => void;
  onSuccess: () => Promise<void>;
}) {
  const adminApiRequest = useAdminLinkedTransport();
  const t = useT();
  const [session] = useState(captureAdminSession);
  const [bank, setBank] = useState<AdminBankBalanceResponse | null>(null);
  const [mode, setMode] = useState<BankFunctionMode>(null);
  const [amount, setAmount] = useState("100.00000000");
  const [reason, setReason] = useState("");
  const [confirm, setConfirm] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState("");
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const current = () => isAdminSessionCurrent(session) && cachedAdminView(owner) === "allowed";

  async function loadBank() {
    if (!current()) return;
    setLoading(true);
    setBank(null);
    setError(null);
    try {
      const raw = await adminApiRequest<unknown>(ADMIN_BANK_BALANCE_PATH, "GET");
      if (current()) setBank(parseAdminBankBalanceResponse(raw));
    } catch (error: unknown) {
      if (current()) setError(adminUiErrorMessage(error, t));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void loadBank(); }, []);

  const balance = useMemo(() => bank ? formatD8ToHuman(bank.efhc_main) : "—", [bank]);
  const projected = useMemo(() => {
    if (!bank || !mode) return "—";
    try {
      const delta = mode === "burn" ? `-${amount || "0"}` : amount || "0";
      return formatD8ToHuman(sumScaledDown(balance, delta, 8));
    } catch {
      return "—";
    }
  }, [amount, bank, balance, mode]);

  const CONFIRM_PHRASE = mode === "mint" ? MINT_CONFIRM_PHRASE : BURN_CONFIRM_PHRASE;
  const amountNumber = Number(String(amount).replace(",", "."));
  const ready = Boolean(
    bank && current() && mode && projected !== "—"
      && Number.isFinite(amountNumber)
      && amountNumber > 0
      && reason.trim().length >= 3
      && confirm.trim() === CONFIRM_PHRASE
      && idempotencyKey,
  );

  function open(modeValue: Exclude<BankFunctionMode, null>) {
    if (busyRef.current || !bank || !current()) return;
    setMode(modeValue);
    setReason(modeValue === "mint" ? MINT_DEFAULT_REASON : BURN_DEFAULT_REASON);
    setConfirm("");
    setIdempotencyKey(newIdempotencyKey());
    setMessage(null);
    setError(null);
  }

  function back() {
    if (busyRef.current) return;
    setMode(null);
    setConfirm("");
    setIdempotencyKey("");
    setError(null);
  }

  async function execute() {
    if (busyRef.current || !ready || !mode || !current()) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      const path = mode === "mint" ? ADMIN_BANK_MINT_PATH : ADMIN_BANK_BURN_PATH;
      // The live MintBurnRequest requires the same key in JSON and in Idempotency-Key.
      const body = { ...ensureAdminBankMutationRequest({ amount, reason: mode === "mint" ? MINT_DEFAULT_REASON : reason.trim() }), idempotency_key: idempotencyKey };
      const raw = await adminApiRequest<unknown>(path, "POST", { idempotencyKey, body, beforeSend: current });
      const result = parseAdminBankMutationResponse(raw) as AdminBankMutationResponse;
      if (!current()) return;
      if (!result.ok) throw new Error("ADMIN_BANK_MUTATION_NOT_CONFIRMED");
      setMessage(`${mode === "mint" ? "Плановая эмиссия выполнена." : "Аварийная операция выполнена."} Баланс Банка EFHC: ${result.bank_balance_after}`);
      setMode(null);
      setConfirm("");
      setIdempotencyKey("");
      await Promise.all([loadBank(), onSuccess()]);
    } catch (error: unknown) {
      if (current()) setError(adminUiErrorMessage(error, t));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  return (
    <Modal open onClose={() => { if (!busyRef.current) onClose(); }} closeDisabled={busy} title="Функции Банка" surface={mode === "burn" ? undefined : "admin-bank-functions"}>
      <div className="grid gap-3" data-admin-primitive="modal" data-admin-bank-functions="true" data-eam-family="EAM-ADMIN-028">
        <p className="text-xs efhc-text-muted">{mode === "mint" ? "Плановая эмиссия EFHC по решению OWNER." : mode === "burn" ? "Аварийная корректировка запаса Банка EFHC." : "Управление запасом Банка EFHC."} Не изменяет баланс отдельного пользователя.</p>
        <div className="grid gap-1">
          <span className="text-xs efhc-text-muted">Текущий баланс Банка</span>
          <strong>{balance} EFHCm</strong>
        </div>
        {loading ? <p role="status">Загрузка баланса…</p> : null}
        {!loading && !bank ? <Button variant="secondary" onClick={() => void loadBank()} disabled={busy}>Обновить</Button> : null}
        {mode === null ? (
          <div className="grid grid-cols-2 gap-2" data-admin-emergency-actions="true">
            <Button variant="secondary" disabled={!bank || busy} onClick={() => open("mint")}>Mint</Button>
            <Button variant="secondary" disabled={!bank || busy} onClick={() => open("burn")}>Burn</Button>
          </div>
        ) : (
          <div className="grid gap-3" data-admin-prompt-marker="bank-functions">
            <strong>{mode === "mint" ? "Mint — плановая эмиссия" : "Burn — уменьшить запас"}</strong>
            <div className="grid gap-1">
              <span className="text-xs efhc-text-muted">Расчётный баланс после операции</span>
              <strong>{projected} EFHCm</strong>
            </div>
            <label className="grid gap-1">
              <span className="text-xs efhc-text-muted">Сумма EFHC</span>
              <input className="efhc-input" data-admin-bank-mint-amount={mode === "mint" ? "true" : undefined} inputMode="decimal" value={amount} disabled={busy} onChange={event => setAmount(event.target.value)} />
            </label>
            <label className="grid gap-1">
              <span className="text-xs efhc-text-muted">Причина</span>
              {mode === "mint" ? (
                <span data-admin-bank-mint-reason="true">{MINT_DEFAULT_REASON}</span>
              ) : (
                <textarea className="efhc-input min-h-24" value={reason} disabled={busy} onChange={event => setReason(event.target.value)} />
              )}
            </label>
            <label className="grid gap-1">
              <span className="text-xs efhc-text-muted">Введите: {CONFIRM_PHRASE}</span>
              <input className="efhc-input" placeholder={CONFIRM_PHRASE} value={confirm} disabled={busy} onChange={event => setConfirm(event.target.value)} />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <Button variant="secondary" disabled={busy} onClick={back}>Отмена</Button>
              <Button disabled={busy || !ready} onClick={() => void execute()}>{busy ? t("admin.working") : "Подтвердить"}</Button>
            </div>
          </div>
        )}
        {message ? <p role="status" data-admin-feedback="notice">{message}</p> : null}
        {error ? <p role="alert" data-admin-feedback="error">{error}</p> : null}
      </div>
    </Modal>
  );
}
