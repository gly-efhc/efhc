import {useTutorialPortfolioPreview} from "../../features/tutorial/presentation-bridge";
import { fitPortfolioText } from "../../components/ui/fitPortfolioText";
import { LoadingIndicator } from "../../components/ui/LoadingIndicator";
import { showReadLoading, showUnconfirmedReadLoading } from "../../lib/readLoadingPresentation";
import React, {
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Card } from "../../components/ui/Card";
import { Button } from "../../components/ui/Button";
import { EmptyState } from "../../components/ui/EmptyState";
import { GamePageShell } from "../../components/ui/GameShell";
import { VariantIndicatorDots } from "../../components/interface-settings/InterfaceIndicators";
import { useInterfaceCustomization } from "../../hooks/useInterfaceCustomization";
import { LayoutContext } from "../../components/Layout";
import { publicApiErrorMessage } from "../../lib/publicError";
import { shouldRequestNextPanelPage, type PanelPaginationTrigger } from "../../reconstruction/panelPaginationGate";
import { usePanelsList } from "../../queries/usePanels";
import { useT } from "../../hooks/useT";
import { useSnapshot, type SyncSnapshot } from "../../hooks/useSnapshot";
import { useVisualClock } from "../../hooks/useVisualClock";
import { continuationElapsedUs, exactD8, panelDeltaD8 } from "../../lib/energyProjection";
import { fromScaledBigint, format8 } from "../../lib/format";
import { confirmedPanelRateD8, projectPanelGeneratedD8 } from "../../lib/panelDisplayProjection";
import { hapticSelection } from "../../lib/telegram";
import { useInterfaceVariantSurface } from
  "../../hooks/useInterfaceVariantSurface";

function pad2(v: number): string {
  return v < 10 ? `0${v}` : String(v);
}

function formatUtcMinute(iso: string | null | undefined): string {
  if (!iso) return "—";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return "—";
  const d = new Date(ms);
  const dd = pad2(d.getUTCDate());
  const mm = pad2(d.getUTCMonth() + 1);
  const yy = String(d.getUTCFullYear());
  const hh = pad2(d.getUTCHours());
  const mi = pad2(d.getUTCMinutes());
  const ss = pad2(d.getUTCSeconds());
  // v866 standalone formats Russian UTC dates with the comma and seconds.
  return `${dd}.${mm}.${yy}, ${hh}:${mi}:${ss} UTC`;
}

const SECONDS_PER_DAY = 86400;
const SECONDS_PER_HOUR = 3600;
const SECONDS_PER_MINUTE = 60;

function formatRemaining(
  remainingSeconds: number | null,
  t: (key: string) => string,
): string {
  if (remainingSeconds === null) return "—";
  const s = Math.floor(remainingSeconds);
  if (s <= 0) return t("panels.countdown_expired");
  const days = Math.floor(s / SECONDS_PER_DAY);
  const afterDays = s % SECONDS_PER_DAY;
  const hours = Math.floor(afterDays / SECONDS_PER_HOUR);
  const afterHours = afterDays % SECONDS_PER_HOUR;
  const mins = Math.floor(afterHours / SECONDS_PER_MINUTE);
  const secs = afterHours % SECONDS_PER_MINUTE;
  return [
    `${days}${t("common.day_short")}`,
    `${hours}${t("common.hour_short")}`,
    `${mins}${t("common.min_short")}`,
    `${secs}${t("common.sec_short")}`,
  ].join(" ");
}

function PortfolioText(props: { className?: string; text: string; sample?: string }): React.JSX.Element {
  return (
    <div ref={fitPortfolioText} className={props.className} data-portfolio-fit="true">
      <span data-portfolio-fit-text="true">{props.text}</span>
      {props.sample !== undefined ? <span aria-hidden="true" data-portfolio-fit-sample="true">{props.sample}</span> : null}
    </div>
  );
}

export default function PanelsPortfolioPage(props: {
  snap: SyncSnapshot | null;
}) {
  const t = useT();
  const { settings } = useContext(LayoutContext);
  const { effective } = useInterfaceCustomization();
  const tabsSurface = useInterfaceVariantSurface<HTMLDivElement>("PT", { registerDots: false });
  const cardsSurface = useInterfaceVariantSurface<HTMLDivElement>("PC");
  const [selectedTab, setTab] = useState<"active" | "archive">("active");
  const tutorialTab=useTutorialPortfolioPreview();
  const tab=tutorialTab??selectedTab;
  const [sortDirection, setSortDirection] = useState<"oldest" | "newest">(
    "oldest",
  );
  const tick = useVisualClock(tab === "active");
  const listQuery = usePanelsList(tab, sortDirection);

  const items = useMemo(
    () => listQuery.data?.pages.flatMap((page) => page.items) ?? [],
    [listQuery.data],
  );
  const orderedItems = useMemo(() => {
    const valueOf = (item: (typeof items)[number]) => {
      const iso = item.activated_at ?? item.created_at ?? "";
      const parsed = Date.parse(iso);
      return Number.isNaN(parsed) ? 0 : parsed;
    };
    return [...items].sort((left, right) => {
      const delta = valueOf(left) - valueOf(right);
      if (delta !== 0) {
        return sortDirection === "oldest" ? delta : -delta;
      }
      const leftId = Number(left.id) || 0;
      const rightId = Number(right.id) || 0;
      return sortDirection === "oldest"
        ? leftId - rightId
        : rightId - leftId;
    });
  }, [items, sortDirection]);

  const loading = listQuery.isFetching;
  const showLoading = showReadLoading(listQuery);
  const err = listQuery.error
    ? publicApiErrorMessage(listQuery.error, t, "panels.load_error")
    : null;
  const canLoadMore = Boolean(listQuery.hasNextPage);
  const pages = listQuery.data?.pages;
  const lastPage = Array.isArray(pages) && pages.length
    ? pages[pages.length - 1]
    : undefined;
  const listServerNowIso = lastPage?.server_now_utc ?? null;
  const serverNowIso = listServerNowIso ?? props.snap?.meta?.server_now_iso ?? null;
  const countdownSource = "panel-list-server-now-plus-client-stopwatch";
  // A VIP owner may have a different effective rate for every active panel.
  // The exact server snapshot, never the unadjusted base rate, owns that truth.
  const continuation = props.snap?.generation_continuation;
  const confirmedSchedule = continuation?.active_panels.some(p => p.vip_from_us !== undefined) ?? false;
  const confirmedPerPanelRateD8 = useMemo(() => confirmedSchedule ? null : confirmedPanelRateD8(
    props.snap?.meta.gen_per_sec_effective ?? null,
    props.snap?.panels.active_count ?? null,
  ), [confirmedSchedule, props.snap?.meta.gen_per_sec_effective, props.snap?.panels.active_count]);
  const anchorServerMs = serverNowIso ? Date.parse(serverNowIso) : NaN;
  const elapsedClientMs = tick ? Math.max(0, tick - listQuery.dataUpdatedAt) : 0;
  const nowUtcMs = Number.isFinite(anchorServerMs) ? anchorServerMs + elapsedClientMs : null;
  const { updatedAt: snapshotUpdatedAt } = useSnapshot();
  const panelMap = useMemo(() => new Map(continuation?.active_panels.map(p => [p.panel_id, p]) ?? []), [continuation]);
  const snapshotBoundaryMs = continuation ? Number(BigInt(continuation.as_of_us) / 1000n) : 0;
  const exactElapsed = continuation ? continuationElapsedUs(continuation.as_of_us, snapshotUpdatedAt, tick) : 0n;
  const rate = props.snap?.profile ? exactD8(props.snap.profile.is_vip ? props.snap.profile.gen_per_sec_vip : props.snap.profile.gen_per_sec_base) : 0n;
  const baseRate = props.snap?.profile ? exactD8(props.snap.profile.gen_per_sec_base) : 0n;
  const vipRate = props.snap?.profile ? exactD8(props.snap.profile.gen_per_sec_vip) : 0n;
  const panelListViewportRef = useRef<HTMLDivElement | null>(null);
  const pendingScrollAnchorRef = useRef<{
    tab: "active" | "archive";
    itemCount: number;
    scrollTop: number;
    visibleId: string | null;
    topOffset: number;
  } | null>(null);
  // Guard against repeated scroll events advancing more than one 20-row
  // page. A new page needs a NEW bottom approach after a meaningful scroll;
  // merely re-rendering or restoring the visible panel cannot trigger it.
  const lastPageTriggerRef = useRef<PanelPaginationTrigger | null>(null);
  const inFlightPageTriggerRef = useRef<PanelPaginationTrigger | null>(null);
  const resetPageTrigger = () => {
    lastPageTriggerRef.current = null;
    inFlightPageTriggerRef.current = null;
    pendingScrollAnchorRef.current = null;
  };

  const loadNextPanelsAtScrollEnd = () => {
    const node = panelListViewportRef.current;
    if (!node || !shouldRequestNextPanelPage({
      tab,
      direction: sortDirection,
      itemCount: items.length,
      scrollTop: node.scrollTop,
      clientHeight: node.clientHeight,
      scrollHeight: node.scrollHeight,
      lastTrigger: lastPageTriggerRef.current,
      inFlight: inFlightPageTriggerRef.current !== null,
      loading,
      canLoadMore,
    })) return;
    const request: PanelPaginationTrigger = {
      tab, direction: sortDirection,
      itemCount: items.length, scrollTop: node.scrollTop,
    };
    // The refs must be locked BEFORE fetchNextPage: an immediately repeated
    // scroll event can otherwise fetch the third batch in the same gesture.
    lastPageTriggerRef.current = request;
    inFlightPageTriggerRef.current = request;
    // Preserve the visible card, never add *all new content height* to
    // scrollTop: with normal append that old approach skipped whole cards.
    const viewportTop = node.getBoundingClientRect().top;
    const visible = Array.from(
      node.querySelectorAll<HTMLElement>("[data-panel-identity]"),
    ).find((element) => element.getBoundingClientRect().bottom > viewportTop);
    pendingScrollAnchorRef.current = {
      tab,
      itemCount: items.length,
      scrollTop: node.scrollTop,
      visibleId: visible?.dataset.panelIdentity ?? null,
      topOffset: visible
        ? visible.getBoundingClientRect().top - viewportTop
        : 0,
    };
    void listQuery.fetchNextPage().then(
      () => {
        if (inFlightPageTriggerRef.current === request) {
          inFlightPageTriggerRef.current = null;
        }
      },
      () => {
        if (inFlightPageTriggerRef.current === request) {
          inFlightPageTriggerRef.current = null;
          // A failed request may be retried by another bottom scroll.
          lastPageTriggerRef.current = null;
        }
      },
    );
  };

  useLayoutEffect(() => {
    const anchor = pendingScrollAnchorRef.current;
    const node = panelListViewportRef.current;
    if (!anchor || !node) return;
    if (anchor.tab !== tab) {
      pendingScrollAnchorRef.current = null;
      return;
    }
    if (items.length <= anchor.itemCount) return;
    const visible = Array.from(
      node.querySelectorAll<HTMLElement>("[data-panel-identity]"),
    ).find((element) => element.dataset.panelIdentity === anchor.visibleId);
    if (visible) {
      node.scrollTop +=
        visible.getBoundingClientRect().top -
        node.getBoundingClientRect().top -
        anchor.topOffset;
    } else {
      node.scrollTop = anchor.scrollTop;
    }
    pendingScrollAnchorRef.current = null;
  }, [items.length, tab]);

  useEffect(() => {
    const anchor = pendingScrollAnchorRef.current;
    if (
      anchor &&
      !listQuery.isFetchingNextPage &&
      items.length <= anchor.itemCount
    ) {
      pendingScrollAnchorRef.current = null;
    }
  }, [items.length, listQuery.isFetchingNextPage]);

  return (
    <GamePageShell
      id="panelsPortfolioPage"
      className="efhc-panels-shell efhc-panels-portfolio-shell"
      data-panels-layout="portfolio-page"
      data-panels-list-mode="segmented"
      data-panels-portfolio-route="/panels/portfolio"
      data-panels-scroll-boundary="shared-user-layout"
    >
      <h1 className="efhc-subpage-centered-title">{t("panels.my_panels")}</h1>
      <Card
        className="efhc-panels-list-card"
        data-panels-section="list"
        data-panels-tab={tab}
        data-pt={tabsSurface.variant}
        data-panel-countdown-source={countdownSource}
      >
        {tabsSurface.active && (
          <div
            className="efhc-interface-variant-dots efhc-panels-tab-variant-dots"
            aria-hidden="true"
            data-indicator-group="PT"
            data-indicator-placement="page"
          >
            <VariantIndicatorDots group="PT" effective={effective} />
          </div>
        )}
        <div
          ref={tabsSurface.ref}
          {...tabsSurface.handlers}
          className="efhc-segmented efhc-panels-tabs mb-3"
          data-pt={tabsSurface.variant}
          data-panels-tabs="active-archive"
          data-panels-tabs-sticky="true"
        >
          <Button
            variant={tab === "active" ? "primary" : "secondary"}
            data-panels-tab-button="active"
            data-active={tab === "active" ? "true" : "false"}
            aria-label={t("panels.tab_active_aria")}
            onClick={() => {
              hapticSelection(settings.haptics_enabled);
              resetPageTrigger();
              const node = panelListViewportRef.current;
              if (node) node.scrollTop = 0;
              setTab("active");
            }}
          >
            {t("panels.tab_active")}
          </Button>
          <Button
            variant={tab === "archive" ? "primary" : "secondary"}
            data-panels-tab-button="archive"
            data-active={tab === "archive" ? "true" : "false"}
            aria-label={t("panels.tab_archive_aria")}
            onClick={() => {
              hapticSelection(settings.haptics_enabled);
              resetPageTrigger();
              const node = panelListViewportRef.current;
              if (node) node.scrollTop = 0;
              setTab("archive");
            }}
          >
            {t("panels.tab_archive")}
          </Button>
        </div>

        <div className="efhc-panels-hint-row mb-3">
          <div className="text-xs efhc-text-muted2">
            {tab === "active"
              ? t("panels.tab_hint_active")
              : t("panels.tab_hint_archive")}
          </div>
          <button
            type="button"
            className="efhc-panels-sort-direction"
            data-panels-sort-direction={sortDirection}
            aria-label={t(
              sortDirection === "oldest"
                ? "panels.sort_oldest_first"
                : "panels.sort_newest_first",
            )}
            title={t(
              sortDirection === "oldest"
                ? "panels.sort_oldest_first"
                : "panels.sort_newest_first",
            )}
            onClick={() => {
              hapticSelection(settings.haptics_enabled);
              resetPageTrigger();
              setSortDirection((current) =>
                current === "oldest" ? "newest" : "oldest",
              );
              const node = panelListViewportRef.current;
              if (node) node.scrollTop = 0;
            }}
          >
            <span aria-hidden="true">
              {sortDirection === "oldest" ? "↑" : "↓"}
            </span>
          </button>
        </div>

        <div
          ref={(node) => {
            cardsSurface.ref.current = node;
            panelListViewportRef.current = node;
          }}
          {...cardsSurface.handlers}
          className="efhc-compact-list-limit grid gap-2 efhc-panels-card-surface"
          data-pc={cardsSurface.variant}
          data-panels-list={tab}
          data-panels-scroll-mode="canonical-window"
          data-panels-batch-size="20"
          data-panels-order={
            sortDirection === "oldest" ? "oldest-first" : "newest-first"
          }
          onScroll={loadNextPanelsAtScrollEnd}
        >
          {orderedItems.map((p) => {
            const activatedIso = p.activated_at ?? p.created_at ?? null;
            const expiresIso = p.expires_at ?? p.archived_at ?? null;
            const expiresMs = expiresIso ? Date.parse(expiresIso) : null;
            const rem =
              tab === "active" &&
              p.is_active &&
              nowUtcMs !== null &&
              expiresMs !== null &&
              !Number.isNaN(expiresMs)
                ? (expiresMs - nowUtcMs) / 1_000
                : p.remaining_seconds ?? null;

            const candidate = tab === "active" && p.is_active && continuation ? panelMap.get(String(p.id)) : undefined;
            const exactPanel = candidate && (snapshotBoundaryMs >= anchorServerMs ||
              (candidate.vip_from_us !== undefined && expiresMs !== null &&
                Number(BigInt(candidate.expires_at_us) / 1000n) === expiresMs)) ? candidate : undefined;
            // If the list is newer, retain its confirmed value. The known
            // schedule supplies only display increments since that boundary;
            // no uniform average and no replacement of a newer server amount.
            const snapshotBoundary = continuation ? BigInt(continuation.as_of_us) : 0n;
            const newerList = exactPanel && continuation && Number.isFinite(anchorServerMs) && anchorServerMs > snapshotBoundaryMs;
            const listElapsed = newerList ? BigInt(Math.floor(anchorServerMs)) * 1000n - snapshotBoundary : 0n;
            const listForecast = newerList ? listElapsed + BigInt(Math.floor(elapsedClientMs)) * 1000n : exactElapsed;
            const generated = exactPanel && continuation
              ? fromScaledBigint(newerList
                ? exactD8(format8(p.generated_kwh)) + panelDeltaD8(exactPanel, snapshotBoundary, listForecast, rate, baseRate, vipRate)
                    - panelDeltaD8(exactPanel, snapshotBoundary, listElapsed, rate, baseRate, vipRate)
                : exactD8(exactPanel.generated_kwh) + panelDeltaD8(exactPanel, snapshotBoundary, exactElapsed, rate, baseRate, vipRate), 8)
              : projectPanelGeneratedD8(
                { ...p, base_gen_per_sec: confirmedPerPanelRateD8 ?? (!confirmedSchedule && props.snap?.profile && !props.snap.profile.is_vip ? p.base_gen_per_sec : "0.00000000") },
                serverNowIso, elapsedClientMs,
              );
            const remaining = tab === "active" && p.is_active ? rem : 0;
            const countdown = formatRemaining(remaining, t);
            // Digits are tabular. The probe only changes with digit count, locale or expiry,
            // not at each visual tick. Keep two digits reserved for hours, minutes and seconds.
            const days = remaining !== null && remaining > 0 ? Math.floor(remaining / SECONDS_PER_DAY) : 0;
            const countdownSample = remaining !== null && remaining >= 1
              ? [
                `${"8".repeat(String(days).length)}${t("common.day_short")}`,
                `88${t("common.hour_short")}`, `88${t("common.min_short")}`, `88${t("common.sec_short")}`,
              ].join(" ")
              : countdown;
            return (
              <div
                key={p.id}
                className="efhc-panel-tile"
                data-panel-identity={p.public_id ?? undefined}
                data-panel-card={tab}
                data-panel-countdown-contract="1282"
              >
                <div
                  className="efhc-panel-tile_head"
                  data-panel-card-field="panel-id"
                >
                  <div className="min-w-0">
                    <PortfolioText className="truncate font-semibold tabular-nums"
                      text={/^PNL-(?!00000000$)[0-9]{8}$/.test(p.public_id) ? p.public_id : t("panels.load_error")} />
                    <PortfolioText className="text-xs efhc-text-muted2" text={t("panels.panel_id")} />
                  </div>
                  <span
                    className="efhc-panel-activ-status"
                    data-status="activ"
                    data-active={p.is_active ? "true" : "false"}
                    data-i18n-fixed-token="Activ"
                    aria-label={`Activ ${p.is_active ? "ON" : "OFF"}`}
                  >
                    Activ
                  </span>
                </div>

                <div
                  className="efhc-panel-tile_dates"
                  data-panel-card-field="date-range"
                >
                  <div data-panel-card-field="activated-at">
                    <PortfolioText className="text-xs efhc-text-muted2" text={t("panels.activated_at")} />
                    <PortfolioText className="font-semibold tabular-nums" text={formatUtcMinute(activatedIso)} />
                  </div>
                  <div data-panel-card-field="deactivated-at">
                    <PortfolioText className="text-xs efhc-text-muted2" text={t("panels.deactivated_at")} />
                    <PortfolioText className="font-semibold tabular-nums" text={formatUtcMinute(expiresIso)} />
                  </div>
                </div>

                <div
                  className="efhc-panel-tile_stats"
                  data-panel-card-contract="date-countdown"
                >
                  <div data-panel-card-field="generated-kwh">
                    <PortfolioText className="text-xs efhc-text-muted2" text={t("panels.generated_kwh")} />
                    <PortfolioText className="font-semibold tabular-nums" text={generated} sample={generated.replace(/[0-9]/g, "8")} />
                  </div>
                  <div
                    data-panel-card-field="remaining-countdown"
                    data-panel-countdown-live="client-stopwatch"
                    data-panel-countdown-tick={tick}
                    aria-live="polite"
                  >
                    <PortfolioText className="text-xs efhc-text-muted2" text={t("panels.remaining")} />
                    <PortfolioText className="efhc-panel-countdown-live font-semibold tabular-nums"
                      text={countdown} sample={countdownSample} />
                  </div>
                </div>
              </div>
            );
          })}

          {showLoading && items.length === 0 ? (
            <LoadingIndicator label={t("common.loading")} />
          ) : null}

          {items.length === 0 && !showUnconfirmedReadLoading(listQuery) ? (
            <EmptyState
              intent={err ? "error" : "neutral"}
              title={err ? t("common.error") : t("common.empty")}
              detail={
                err
                  ? t("panels.load_error")
                  : tab === "active"
                    ? t("panels.active_empty_detail")
                    : t("panels.archive_empty_detail")
              }
              actionLabel={err ? t("common.refresh") : undefined}
              onAction={err ? () => {
                hapticSelection(settings.haptics_enabled);
                void listQuery.refetch();
              } : undefined}
            />
          ) : null}

          {showLoading && items.length > 0 ? (
            <LoadingIndicator label={t("common.loading")} />
          ) : null}
        </div>
      </Card>
    </GamePageShell>
  );
}
