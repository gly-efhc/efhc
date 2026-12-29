import React, { useEffect, useId, useState } from "react";
import { Modal } from "../ui/Modal";
import { commitAdminSelectChoice, type AdminSelectChange } from "./adminSelectChoice";

type Props = {
  value: string | number;
  children: React.ReactNode;
  className?: string;
  disabled?: boolean;
  blurBackdrop?: boolean;
  "aria-label": string;
  onChange: (event: AdminSelectChange) => void;
};
type OptionProps = { value?: string | number; disabled?: boolean; children?: React.ReactNode };

// The option elements are declarative data only, never mounted as a native select.
export function AdminThemedSelect(props: Props) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  const options = React.Children.toArray(props.children).flatMap(child => {
    if (!React.isValidElement<OptionProps>(child) || child.type !== "option" || child.props.value === undefined) return [];
    return [{
      value: String(child.props.value),
      disabled: Boolean(child.props.disabled),
      label: child.props.children,
    }];
  });
  const current = String(props.value);
  const selected = options.find(option => option.value === current);
  const initial = selected && !selected.disabled ? selected : options.find(option => !option.disabled);
  const disabled = Boolean(props.disabled) || options.length === 0;
  useEffect(() => { if (disabled) setOpen(false); }, [disabled]);
  function choose(value: string) {
    if (disabled || options.find(option => option.value === value)?.disabled) return;
    setOpen(false);
    commitAdminSelectChoice(options, current, value, disabled, props.onChange);
  }
  function navigate(event: React.KeyboardEvent<HTMLDivElement>) {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('button[role="option"]:not(:disabled)'));
    if (buttons.length === 0) return;
    event.preventDefault();
    const index = buttons.findIndex(button => button === document.activeElement);
    const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 :
      event.key === "ArrowDown" ? (index + 1) % buttons.length : (index < 0 ? buttons.length - 1 : (index + buttons.length - 1) % buttons.length);
    buttons[next]?.focus();
  }
  return (
    <>
      <button type="button" data-admin-themed-select="true"
        className={`efhc-admin-themed-select-trigger ${props.className || ""}`}
        aria-label={props["aria-label"]} aria-haspopup="listbox" aria-expanded={open && !disabled}
        aria-controls={open && !disabled ? listId : undefined} disabled={disabled}
        onClick={() => setOpen(true)}>
        <span className="efhc-admin-themed-select-label">{selected?.label ?? current}</span>
        <span aria-hidden="true" className="efhc-admin-themed-select-chevron">⌄</span>
      </button>
      <Modal open={open && !disabled} onClose={() => setOpen(false)} title={props["aria-label"]} surface="admin-select">
        <div data-admin-primitive="modal" data-admin-select-blur={props.blurBackdrop ? "true" : undefined} className="efhc-admin-themed-select-options" id={listId} role="listbox"
          aria-label={props["aria-label"]} onKeyDown={navigate}>
          {options.map(option => (
            <button type="button" key={option.value} role="option" aria-selected={option.value === current}
              disabled={option.disabled} className="efhc-admin-themed-select-option"
              data-modal-initial-focus={option.value === initial?.value ? "true" : undefined}
              onClick={() => choose(option.value)}>
              <span>{option.label}</span>
              <span aria-hidden="true" className="efhc-admin-themed-select-mark">{option.value === current ? "●" : "○"}</span>
            </button>
          ))}
        </div>
      </Modal>
    </>
  );
}
