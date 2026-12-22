import React, { useEffect, useId, useRef, useState } from "react";

type FilterProps = {
  title: string;
  label: string;
  selected: string;
  options: readonly (readonly [string, string])[];
  onChange: (value: string) => void;
  reduceMotion: boolean;
};

/** One disclosure, five existing read-only history filters. Nothing in the
 * balance, withdrawal submission or request pagination changes here. */
export function WithdrawRequestFilter({ title, label, selected, options, onChange, reduceMotion }: FilterProps) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const disclosure = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);
  useEffect(() => {
    const panel = disclosure.current;
    const button = trigger.current;
    if (!panel || !button || !open || typeof panel.showPopover !== "function") return;
    const place = () => {
      const rect = button.getBoundingClientRect();
      const viewport = window.visualViewport;
      const top = viewport?.offsetTop ?? 0;
      panel.style.setProperty("--filter-popover-bottom", `${Math.max(0, window.innerHeight - rect.top + 6)}px`);
      panel.style.setProperty("--filter-popover-right", `${Math.max(6, window.innerWidth - rect.right)}px`);
      panel.style.setProperty("--filter-popover-width", `${Math.max(44, rect.right - 12)}px`);
      panel.style.setProperty("--filter-popover-height", `${Math.max(44, rect.top - top - 16)}px`);
    };
    panel.dataset.floating = "true";
    place();
    if (!panel.matches(":popover-open")) panel.showPopover();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    window.visualViewport?.addEventListener("resize", place);
    window.visualViewport?.addEventListener("scroll", place);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
      window.visualViewport?.removeEventListener("resize", place);
      window.visualViewport?.removeEventListener("scroll", place);
      if (panel.matches(":popover-open")) panel.hidePopover();
      delete panel.dataset.floating;
    };
  }, [open]);
  const select = (value: string) => {
    onChange(value);
    setOpen(false);
    trigger.current?.focus({preventScroll:true});
  };
  return (
    <div ref={root} data-withdraw-filter-root="true" data-open={open ? "true" : "false"} data-reduce-motion={reduceMotion ? "true" : undefined}
      onKeyDown={event => {
        if (event.key === "Escape" && open) {
          event.preventDefault();setOpen(false);trigger.current?.focus({preventScroll:true});
        }
      }}>
      <div className="withdraw-filter-heading">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button type="button" ref={trigger} className="withdraw-filter-trigger" data-withdraw-filter-trigger="true"
          aria-expanded={open} aria-controls={id}
          aria-label={label + ": " + (options.find(([value])=>value===selected)?.[1] || label)} onClick={() => setOpen(value => !value)}>
          <span>{label}</span>
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none"><path d="m4 10 4-4 4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/></svg>
        </button>
      </div>
      <div ref={disclosure} popover="manual" className="withdraw-filter-disclosure" data-withdraw-filter-disclosure="true" aria-hidden={!open}>
        <div className="withdraw-filter-clip">
          <div id={id} className="withdraw-filter-menu" data-withdraw-filter-menu="true" role="group" aria-label={label}>
            {options.map(([value, text]) => (
              <button key={value} type="button" className="withdraw-filter-option" data-withdraw-filter-option={value}
                aria-pressed={selected === value} tabIndex={open ? 0 : -1} disabled={!open} onClick={() => select(value)}>
                {text}
              </button>
            ))}
          </div>
        </div>
      </div>
      <style jsx>{`
        [data-withdraw-filter-root] {position:relative;margin-bottom:.55rem;--filter-ink:var(--efhc-ct-accent,var(--tg-button));--filter-edge:color-mix(in srgb,var(--filter-ink) 30%,transparent);--filter-plane:color-mix(in srgb,#000000 95%,var(--filter-ink) 5%);}
        .withdraw-filter-heading {display:flex;align-items:center;justify-content:space-between;gap:.5rem;min-width:0;}
        .withdraw-filter-heading h2 {margin:0;min-width:0;overflow-wrap:anywhere;}
        .withdraw-filter-trigger {display:inline-flex;align-items:center;justify-content:center;gap:.3rem;min-height:44px;flex:0 1 auto;max-width:55%;padding:.36rem .65rem;border:1px solid var(--filter-edge);border-radius:.8rem;background:var(--filter-plane);color:#fff6e3;font-size:.8rem;font-weight:600;line-height:1.15;box-shadow:none;text-shadow:none;}
        .withdraw-filter-trigger span {min-width:0;overflow-wrap:anywhere;}
        .withdraw-filter-trigger svg {flex:none;transition:transform 180ms ease;}
        [data-open="true"] .withdraw-filter-trigger svg {transform:rotate(180deg);}
        .withdraw-filter-disclosure {display:none;position:absolute;bottom:calc(100% + 6px);right:0;top:auto;left:auto;z-index:30;width:max-content;max-width:100%;margin:0;padding:0;border:0;background:transparent;overflow:visible;}
        [data-open="true"] .withdraw-filter-disclosure {display:block;}
        .withdraw-filter-disclosure[data-floating="true"] {position:fixed;bottom:var(--filter-popover-bottom);right:var(--filter-popover-right);max-width:var(--filter-popover-width);max-height:var(--filter-popover-height);}
        .withdraw-filter-disclosure::backdrop {background:transparent;}
        .withdraw-filter-clip {min-height:0;max-height:inherit;overflow:auto;border-radius:.8rem;}
        .withdraw-filter-menu {display:grid;grid-template-columns:minmax(0,1fr);width:max-content;max-width:100%;border:1px solid var(--filter-edge);border-radius:.8rem;background:var(--filter-plane);overflow:hidden;box-shadow:none;}
        :global(html[data-user-square-page="true"]) .withdraw-filter-clip {border-radius:0;}
        :global(html[data-user-square-page="true"]) .withdraw-filter-menu {border-radius:0;}
        .withdraw-filter-option {width:100%;min-height:44px;text-align:left;padding:.58rem .75rem;white-space:normal;overflow-wrap:anywhere;border:0;border-radius:0;background:transparent;color:#fff6e3;font-size:.85rem;font-weight:400;line-height:1.2;box-shadow:none;text-shadow:none;}
        .withdraw-filter-option + .withdraw-filter-option {border-top:1px solid var(--filter-edge);}
        .withdraw-filter-option[aria-pressed="true"] {color:var(--filter-ink);}
        .withdraw-filter-option:focus-visible,.withdraw-filter-trigger:focus-visible {outline:1px solid var(--filter-ink);outline-offset:-2px;}
        @media(prefers-reduced-motion:reduce) {.withdraw-filter-disclosure,.withdraw-filter-trigger svg {transition:none;}}
        [data-reduce-motion="true"] .withdraw-filter-disclosure,[data-reduce-motion="true"] .withdraw-filter-trigger svg {transition:none;}
      `}</style>
    </div>
  );
}
