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
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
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
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none"><path d="m4 6 4 4 4-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/></svg>
        </button>
      </div>
      <div className="withdraw-filter-disclosure" data-withdraw-filter-disclosure="true" aria-hidden={!open}>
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
        [data-withdraw-filter-root] {margin-bottom:.55rem;--filter-ink:var(--efhc-ct-accent,var(--tg-button));--filter-edge:color-mix(in srgb,var(--filter-ink) 30%,transparent);--filter-plane:color-mix(in srgb,#000000 95%,var(--filter-ink) 5%);}
        .withdraw-filter-heading {display:flex;align-items:center;justify-content:space-between;gap:.5rem;min-width:0;}
        .withdraw-filter-heading h2 {margin:0;min-width:0;overflow-wrap:anywhere;}
        .withdraw-filter-trigger {display:inline-flex;align-items:center;justify-content:center;gap:.3rem;min-height:44px;flex:0 1 auto;max-width:55%;padding:.36rem .65rem;border:1px solid var(--filter-edge);border-radius:.8rem;background:var(--filter-plane);color:#fff6e3;font-size:.8rem;font-weight:600;line-height:1.15;box-shadow:none;text-shadow:none;}
        .withdraw-filter-trigger span {min-width:0;overflow-wrap:anywhere;}
        .withdraw-filter-trigger svg {flex:none;transition:transform 180ms ease;}
        [data-open="true"] .withdraw-filter-trigger svg {transform:rotate(180deg);}
        .withdraw-filter-disclosure {display:grid;grid-template-rows:0fr;visibility:hidden;transition:grid-template-rows 180ms ease,visibility 180ms;}
        [data-open="true"] .withdraw-filter-disclosure {grid-template-rows:1fr;visibility:visible;}
        .withdraw-filter-clip {min-height:0;overflow:hidden;}
        .withdraw-filter-menu {display:grid;grid-template-columns:minmax(0,1fr);margin-top:.5rem;border:1px solid var(--filter-edge);border-radius:.8rem;background:var(--filter-plane);overflow:hidden;box-shadow:none;}
        :global(html[data-user-square-page="true"]) .withdraw-filter-menu {border-radius:0;}
        .withdraw-filter-option {width:100%;min-height:44px;text-align:left;padding:.58rem .75rem;overflow-wrap:anywhere;border:0;border-radius:0;background:transparent;color:#fff6e3;font-size:.85rem;font-weight:400;line-height:1.2;box-shadow:none;text-shadow:none;}
        .withdraw-filter-option + .withdraw-filter-option {border-top:1px solid var(--filter-edge);}
        .withdraw-filter-option[aria-pressed="true"] {color:var(--filter-ink);}
        .withdraw-filter-option:focus-visible,.withdraw-filter-trigger:focus-visible {outline:1px solid var(--filter-ink);outline-offset:-2px;}
        @media(prefers-reduced-motion:reduce) {.withdraw-filter-disclosure,.withdraw-filter-trigger svg {transition:none;}}
        [data-reduce-motion="true"] .withdraw-filter-disclosure,[data-reduce-motion="true"] .withdraw-filter-trigger svg {transition:none;}
      `}</style>
    </div>
  );
}
