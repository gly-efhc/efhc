import React from "react";

import styles from "./compact-country-carousel.module.css";

type Country = { code: string; label: string };

type Props = {
  label: string;
  unspecified: string;
  searchLabel: string;
  noResults: string;
  countries: Country[];
  value: string;
  pageHeight: number | null;
  onOpen: (height: number) => void;
  onSelect: (code: string) => void;
};

function flag(code: string): string {
  return code ? String.fromCodePoint(...Array.from(code, (letter) => 0x1f1e6 + letter.charCodeAt(0) - 65)) : "🌐";
}

const searchText = (text: string) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim();

export function CompactCountryCarousel({
  label, unspecified, searchLabel, noResults, countries, value, pageHeight, onOpen, onSelect,
}: Props) {
  const open = pageHeight !== null;
  const previouslyOpen = React.useRef(false);
  const panel = React.useRef<HTMLDivElement>(null);
  const [query, setQuery] = React.useState("");
  const panelId = React.useId();
  const trigger = React.useRef<HTMLButtonElement>(null);
  const track = React.useRef<HTMLDivElement>(null);
  const buttons = React.useRef<Array<HTMLButtonElement | null>>([]);
  const options = React.useMemo(() => [{ code: "", label: unspecified }, ...countries], [countries, unspecified]);
  const queryTerm = searchText(query);
  const visible = React.useMemo(() => {
    if (!queryTerm) return options;
    const exactCode = options.find(({ code }) => code.toLowerCase() === queryTerm);
    const matchingNames = options.filter(({ code, label: name }) => code && searchText(name).includes(queryTerm) && code !== exactCode?.code);
    return exactCode ? [exactCode, ...matchingNames] : matchingNames;
  }, [options, queryTerm]);
  const current = options.find(({ code }) => code === value) || options[0];
  const selected = Math.max(0, visible.findIndex(({ code }) => code === value));
  const [focused, setFocused] = React.useState(selected);

  const center = React.useCallback((index: number) => {
    const viewport = track.current;
    const item = buttons.current[index];
    if (!viewport || !item) return;
    const itemBox = item.getBoundingClientRect();
    const trackBox = viewport.getBoundingClientRect();
    viewport.scrollTop += (itemBox.top + itemBox.bottom - trackBox.top - trackBox.bottom) / 2;
  }, []);

  React.useEffect(() => {
    if (!open) return;
    setFocused(queryTerm ? 0 : selected);
    if (queryTerm && track.current) track.current.scrollTop = 0;
    else center(selected);
  }, [center, open, queryTerm, selected]);

  React.useEffect(() => {
    if (open) {
      panel.current?.closest(".efhc-modal-sheet")?.querySelector<HTMLButtonElement>(".efhc-modal-close")
        ?.focus({ preventScroll: true });
    } else if (previouslyOpen.current) {
      setQuery("");
      trigger.current?.focus({ preventScroll: true });
    }
    previouslyOpen.current = open;
  }, [open]);

  if (!open) return (
    <div className={styles.picker}>
      <div className="efhc-compact-language-picker_label">{label}</div>
      <button
        ref={trigger}
        type="button"
        className={`efhc-compact-language-picker_button ${styles.trigger}`}
        data-country-trigger
        aria-label={`${label}: ${current.label}`}
        aria-expanded={false}
        aria-haspopup="listbox"
        onClick={(event) => {
          const body = event.currentTarget.closest<HTMLElement>(".efhc-modal-body");
          if (body) onOpen(body.getBoundingClientRect().height);
        }}
      >
        <span aria-hidden="true" className={styles.flag}>{flag(current.code)}</span>
        <strong className={styles.triggerName}>{current.label}</strong>
        <span aria-hidden="true">▾</span>
      </button>
    </div>
  );

  return (
    <div id={panelId} ref={panel} className={styles.panel} style={{ height: pageHeight ?? undefined }} data-country-page>
      <input
        className={styles.search}
        type="search"
        aria-label={searchLabel}
        placeholder={searchLabel}
        autoComplete="off"
        data-country-search
        value={query}
        onChange={(event) => setQuery(event.currentTarget.value)}
        onKeyDown={(event) => {
          if (event.key !== "ArrowDown" || !visible.length) return;
          event.preventDefault();
          buttons.current[0]?.focus({ preventScroll: true });
          setFocused(0);
          center(0);
        }}
      />
      {visible.length ? (
        <div ref={track} className={styles.track} role="listbox" aria-label={label} data-country-options>
          {visible.map(({ code, label: optionLabel }, index) => {
            const active = code === value;
            return (
              <button
                key={code}
                ref={(node) => { buttons.current[index] = node; }}
                className={`efhc-compact-language-picker_button ${styles.item}`}
                type="button"
                role="option"
                aria-label={optionLabel}
                aria-selected={active}
                data-country-code={code}
                tabIndex={index === focused ? 0 : -1}
                onClick={() => onSelect(code)}
                onKeyDown={(event) => {
                  const target = event.key === "Home" ? 0
                    : event.key === "End" ? visible.length - 1
                    : event.key === "ArrowLeft" ? Math.max(0, index - 1)
                    : event.key === "ArrowRight" ? Math.min(visible.length - 1, index + 1)
                    : event.key === "ArrowUp" ? Math.max(0, index - 2)
                    : event.key === "ArrowDown" ? Math.min(visible.length - 1, index + 2)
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
      ) : <div className={styles.empty} role="status">{noResults}</div>}
    </div>
  );
}
