import React, { useRef, useState } from "react";
import { Button } from "../ui/Button";
import { Modal } from "../ui/Modal";

type ConfirmContentProps = {
  description: React.ReactNode;
  confirmLabel: string;
  busy?: boolean;
  onCancel: () => void;
  onConfirm: () => Promise<void>;
};

export function AdminConfirmContent(props: ConfirmContentProps) {
  const lock = useRef(false);
  const [submitting, setSubmitting] = useState(false);
  async function submit() {
    if (lock.current || props.busy) return;
    lock.current = true;
    setSubmitting(true);
    try {
      await props.onConfirm();
    } finally {
      lock.current = false;
      setSubmitting(false);
    }
  }
  const busy = submitting || props.busy;
  return (
    <div className="grid gap-3 min-w-0" data-admin-primitive="modal" data-admin-confirm-content>
      <div className="text-sm [overflow-wrap:anywhere]">{props.description}</div>
      <div className="grid grid-cols-2 gap-2">
        <Button variant="secondary" className="min-w-0 w-full" disabled={busy} onClick={() => { if (!lock.current) props.onCancel(); }}>Отмена</Button>
        <Button variant="secondary" className="min-w-0 w-full" disabled={busy} onClick={() => void submit()}>{busy ? "Обработка…" : props.confirmLabel}</Button>
      </div>
    </div>
  );
}

export function AdminConfirmDialog(props: ConfirmContentProps & { open: boolean; title: string }) {
  return (
    <Modal surface="admin-centered" open={props.open} title={props.title} closeDisabled={props.busy} onClose={props.onCancel}>
      <AdminConfirmContent description={props.description} confirmLabel={props.confirmLabel} busy={props.busy} onCancel={props.onCancel} onConfirm={props.onConfirm} />
    </Modal>
  );
}
