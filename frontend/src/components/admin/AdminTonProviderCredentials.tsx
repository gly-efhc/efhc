import React, { useContext, useEffect, useRef, useState } from "react";
import { z } from "zod";

import { useAuthOwnerGlobalId } from "../../auth/AuthSessionProvider";
import { cachedAdminView, getAdminDisplayProof } from "../../lib/adminViewState";
import { adminLinkedRequest } from "../../services/adminLinked.service";
import { newIdempotencyKey } from "../../lib/idempotency";
import { LayoutContext } from "../Layout";
import { Button } from "../ui/Button";

const endpoint = "/admin/ton-credentials";
const item = z.object({
  source: z.enum(["env", "override", "none", "unavailable"]),
  configured: z.boolean().nullable(),
  connected: z.boolean().nullable(),
  updated_at: z.string().nullable(),
});
const snapshot = z.object({ editable: z.boolean(), tonapi: item, toncenter: item });
type Snapshot = z.infer<typeof snapshot>;
type Provider = "tonapi" | "toncenter";

function ProviderRow({ label, value, editable, disabled, onSave }: {
  label: string; value: z.infer<typeof item> | undefined;
  editable: boolean; disabled: boolean;
  onSave: (key: string) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const status = value?.connected === true ? "Связь подтверждена"
    : value?.connected === false ? "Связь не подтверждена"
    : value?.configured === true ? "Ключ задан"
    : value?.configured === false ? "Ключ не задан"
    : "Нет данных";
  return (
    <div className="grid gap-2 min-w-0 efhc-admin-system-health-row">
      <div className="flex items-center justify-between gap-3">
        <strong>{label}</strong>
        <small className="efhc-text-muted">{status}</small>
      </div>
      <form className="flex items-center gap-2 min-w-0" onSubmit={event => {
        event.preventDefault();
        if (!editable || disabled || !input.current) return;
        const key = input.current.value;
        input.current.value = "";
        if (key) onSave(key);
      }}>
        <input ref={input} type="password" aria-label={`API-ключ ${label}`}
          placeholder="Новый API-ключ" autoComplete="off" spellCheck={false}
          autoCapitalize="off" maxLength={512} required
          disabled={!editable || disabled}
          className="min-w-0 flex-1 rounded-xl border px-3 py-2" />
        <Button type="submit" variant="secondary" disabled={!editable || disabled}>Сохранить</Button>
      </form>
    </div>
  );
}

export function AdminTonProviderCredentials({ refreshRevision }: { refreshRevision: number }) {
  const { isAdmin } = useContext(LayoutContext);
  const owner = useAuthOwnerGlobalId();
  const proof = getAdminDisplayProof(owner);
  const [expanded, setExpanded] = useState(false);
  const [data, setData] = useState<Snapshot | null>(null);
  const [busy, setBusy] = useState(false);
  const [reloadRevision, setReloadRevision] = useState(0);
  const [message, setMessage] = useState("");
  const sequence = useRef(0);
  const inFlight = useRef(false);
  const allowed = isAdmin === true && owner === "0000000088" && !!proof
    && cachedAdminView(owner) === "allowed";
  const current = (n: number) =>
    sequence.current === n && getAdminDisplayProof(owner) === proof
    && cachedAdminView(owner) === "allowed";

  useEffect(() => {
    if (!allowed || !expanded || inFlight.current) return;
    const n = ++sequence.current;
    setData(null); setMessage("");
    void adminLinkedRequest<unknown>({ path: endpoint, method: "GET" })
      .then(raw => { if (current(n)) setData(snapshot.parse(raw)); })
      .catch(() => { if (current(n)) setMessage("Данные временно недоступны."); });
    return () => { if (sequence.current === n) sequence.current += 1; };
  }, [allowed, expanded, proof, refreshRevision, reloadRevision]);

  async function check() {
    if (!allowed || !expanded || inFlight.current) return;
    inFlight.current = true;
    const n = ++sequence.current;
    setBusy(true); setMessage("");
    try {
      const raw = await adminLinkedRequest<unknown>({ path: endpoint + "?check=true", method: "GET" });
      if (current(n)) setData(snapshot.parse(raw));
    } catch { if (current(n)) setMessage("Проверка связи временно недоступна."); }
    finally {
      inFlight.current = false; setBusy(false);
      if (sequence.current !== n) setReloadRevision(value => value + 1);
    }
  }

  async function save(provider: Provider, key: string) {
    if (!allowed || !expanded || !data?.editable || inFlight.current) return;
    inFlight.current = true;
    const n = ++sequence.current;
    setBusy(true); setMessage("");
    try {
      // Do not use a Query mutation, which retains its variables.
      // The only copy of the entered key is the original HTTPS command.
      const raw = await adminLinkedRequest<unknown>({
        path: endpoint + "/" + provider, method: "PUT",
        options: { body: { api_key: key }, idempotencyKey: newIdempotencyKey() },
      });
      if (current(n)) {
        const next = item.parse(raw);
        setData(previous => previous ? { ...previous, [provider]: next } : null);
        setMessage("Ключ сохранён. Связь подтверждена.");
      }
    } catch {
      // A lost response is not proof of a failed save. Do not replay.
      if (current(n)) {
        setMessage("Сохранение не подтверждено. Проверьте статус перед повтором.");
        try {
          const raw = await adminLinkedRequest<unknown>({ path: endpoint, method: "GET" });
          if (current(n)) setData(snapshot.parse(raw));
        } catch { if (current(n)) setData(null); }
      }
    } finally {
      inFlight.current = false; setBusy(false);
      if (sequence.current !== n) setReloadRevision(value => value + 1);
    }
  }

  if (!allowed) return null;
  return (
    <details className="efhc-admin-system-technical-details efhc-admin-section-card border border-[color:var(--tg-hint)]/20 bg-[var(--tg-secondary-bg)] p-4 shadow-sm"
      data-admin-primitive="section" data-eam-family="EAM-ADMIN-004" data-admin-ton-credentials
      onToggle={event => {
        const open = event.currentTarget.open;
        if (!open) { sequence.current += 1; setData(null); setMessage(""); }
        setExpanded(open);
      }}>
      <summary className="cursor-pointer text-sm font-semibold">API-ключи TON</summary>
      {expanded ? <div className="mt-4 grid gap-4">
        <ProviderRow label="TonAPI" value={data?.tonapi} editable={data?.editable === true}
          disabled={busy} onSave={key => void save("tonapi", key)} />
        <ProviderRow label="TON Center" value={data?.toncenter} editable={data?.editable === true}
          disabled={busy} onSave={key => void save("toncenter", key)} />
        <Button variant="secondary" disabled={busy || !data} onClick={() => void check()}>
          {busy ? "Проверка…" : "Проверить связь"}
        </Button>
        {data && !data.editable ? <small className="efhc-text-muted">Хранилище ключей не готово.</small> : null}
        {message ? <p role="status" className="text-xs efhc-text-muted">{message}</p> : null}
      </div> : null}
    </details>
  );
}
