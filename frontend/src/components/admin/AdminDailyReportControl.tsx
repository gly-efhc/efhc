import React, { useContext, useEffect, useRef, useState } from "react";
import { z } from "zod";

import { useAuthOwnerGlobalId } from "../../auth/AuthSessionProvider";
import { adminSafeLoadError } from "../../lib/adminError";
import { newIdempotencyKey } from "../../lib/idempotency";
import { cachedAdminView, getAdminDisplayProof } from "../../lib/adminViewState";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { LayoutContext } from "../Layout";
import { Button } from "../ui/Button";
import { TelegramSectionRow } from "../ui/telegram/TelegramSectionRow";

const path = "/admin/daily-report-delivery";
const responseSchema = z.object({
  enabled: z.boolean(),
  start_period: z.string().nullable(),
});
type Control = z.infer<typeof responseSchema>;

export function AdminDailyReportControl({ refreshRevision }: { refreshRevision: number }) {
  const { isAdmin } = useContext(LayoutContext);
  const owner = useAuthOwnerGlobalId();
  const proof = getAdminDisplayProof(owner);
  const request = useAdminLinkedTransport();
  const sequence = useRef(0);
  const busy = useRef<object | null>(null);
  const [state, setState] = useState<{ proof: object; value: Control } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isAdmin || !owner || !proof || busy.current === proof) return;
    const version = ++sequence.current;
    const current = () => sequence.current === version && getAdminDisplayProof(owner) === proof;
    setLoading(true);
    setError(null);
    void request<unknown>(path, "GET")
      .then(raw => { if (current()) setState({ proof, value: responseSchema.parse(raw) }); })
      .catch(reason => { if (current()) { setState(null); setError(adminSafeLoadError(reason)); } })
      .finally(() => { if (current()) setLoading(false); });
    return () => { if (sequence.current === version) sequence.current += 1; };
  }, [isAdmin, owner, proof, request, refreshRevision]);

  const data = proof && state?.proof === proof ? state.value : null;
  const editable = isAdmin === true && !!owner && !!proof
    && cachedAdminView(owner) === "allowed";

  async function change() {
    if (!editable || !proof || !owner || !data || loading || busy.current === proof) return;
    busy.current = proof;
    const version = ++sequence.current;
    const current = () => sequence.current === version && getAdminDisplayProof(owner) === proof;
    setLoading(true);
    setError(null);
    try {
      const raw = await request<unknown>(path, "PUT", {
        body: { enabled: !data.enabled },
        idempotencyKey: newIdempotencyKey(),
      });
      if (current()) setState({ proof, value: responseSchema.parse(raw) });
    } catch (reason) {
      if (current()) {
        // A response can be lost after commit. Never automatically repeat it.
        setState(null);
        setError(adminSafeLoadError(reason));
        try {
          const raw = await request<unknown>(path, "GET");
          if (current()) setState({ proof, value: responseSchema.parse(raw) });
        } catch { /* Retain unknown state, until manual refresh. */ }
      }
    } finally {
      if (busy.current === proof) busy.current = null;
      if (current()) setLoading(false);
    }
  }

  if (!isAdmin) return null;
  const label = data ? (data.enabled ? "Включено" : "Выключено") : "—";
  return (
    <div data-admin-daily-report-control="true">
      <TelegramSectionRow compact title="Ежедневная статистика"
        subtitle="13:00 UTC"
        rightSlot={<Button variant="secondary" role="switch"
          aria-label="Ежедневная статистика" aria-checked={data?.enabled ?? false}
          disabled={!editable || !data || loading}
          onClick={() => void change()}>{loading ? "…" : label}</Button>} />
      {error ? <p role="alert" data-admin-feedback="error" className="mt-2 text-xs efhc-text-muted">{error}</p> : null}
    </div>
  );
}
