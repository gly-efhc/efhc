import React from "react";

import styles from "./compact-country-carousel.module.css";

type Country = { code: string; label: string };

type Props = {
  label: string;
  unspecified: string;
  countries: Country[];
  value: string;
  onSelect: (code: string) => void;
};

function flag(code: string): string {
  return code ? String.fromCodePoint(...Array.from(code, (letter) => 0x1f1e6 + letter.charCodeAt(0) - 65)) : "🌐";
}

export function CompactCountryCarousel({ label, unspecified, countries, value, onSelect }: Props) {
  const options = React.useMemo(() => [{ code: "", label: unspecified }, ...countries], [countries, unspecified]);
  const [open, setOpen] = React.useState(false);
  const panelId = React.useId();
  const trigger = React.useRef<HTMLButtonElement>(null);
  const track = React.useRef<HTMLDivElement>(null);
  const buttons = React.useRef<Array<HTMLButtonElement | null>>([]);
  const selected = Math.max(0, options.findIndex(({ code }) => code === value));
  const [focused, setFocused] = React.useState(selected);

  const center = React.useCallback((index: number) => {
    const viewport = track.current;
    const item = buttons.current[index];
    if (!viewport || !item) return;
    const itemBox = item.getBoundingClientRect();
    const trackBox = viewport.getBoundingClientRect();
    viewport.scrollLeft += (itemBox.left + itemBox.right - trackBox.left - trackBox.right) / 2;
  }, []);

  React.useEffect(() => {
    if (!open) return;
    setFocused(selected);
    center(selected);
  }, [center, open, options, selected]);

  const current = options[selected];

  return (
    <div className={styles.picker}>
      <div className="efhc-compact-language-picker_label">{label}</div>
      <button
        ref={trigger}
        type="button"
        className={`efhc-compact-language-picker_button ${styles.trigger}`}
        aria-label={`${label}: ${current.label}`}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-haspopup="listbox"
        onClick={() => setOpen(!open)}
        onKeyDown={(event) => {
          if (event.key !== "ArrowDown" || !open) return;
          event.preventDefault();
          buttons.current[focused]?.focus({ preventScroll: true });
        }}
      >
        <span aria-hidden="true" className={styles.flag}>{flag(current.code)}</span>
        <strong className={styles.triggerName}>{current.label}</strong>
        <span aria-hidden="true">{open ? "▴" : "▾"}</span>
      </button>
      {open ? (
      <div id={panelId} ref={track} className={styles.track} role="listbox" aria-label={label} aria-orientation="horizontal">
        {options.map(({ code, label: optionLabel }, index) => {
          const active = index === selected;
          return (
            <button
              key={code}
              ref={(node) => { buttons.current[index] = node; }}
              className={`efhc-compact-language-picker_button ${styles.item}`}
              type="button"
              role="option"
              aria-label={optionLabel}
              aria-selected={active}
              tabIndex={index === focused ? 0 : -1}
              onClick={() => {
                setFocused(index);
                onSelect(code);
                setOpen(false);
                trigger.current?.focus({ preventScroll: true });
              }}
              onKeyDown={(event) => {
                const target = event.key === "Home" ? 0
                  : event.key === "End" ? options.length - 1
                  : event.key === "ArrowLeft" ? Math.max(0, index - 2)
                  : event.key === "ArrowRight" ? Math.min(options.length - 1, index + 2)
                  : event.key === "ArrowUp" ? Math.max(0, index - (index % 2))
                  : event.key === "ArrowDown" ? Math.min(options.length - 1, index + (index % 2 === 0 ? 1 : 0))
                  : null;
                if (target === null) return;
                event.preventDefault();
                setFocused(target);
                buttons.current[target]?.focus({ preventScroll: true });
                center(target);
              }}
            >
              <span aria-hidden="true" className={styles.flag}>{flag(code)}</span>
              <strong className={styles.name}>{optionLabel}</strong>
              <span aria-hidden="true" className={styles.check}>{active ? "✓" : ""}</span>
            </button>
          );
        })}
      </div>
      ) : null}
    </div>
  );
}
