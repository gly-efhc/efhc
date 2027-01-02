import { LoadingIndicator } from "../components/ui/LoadingIndicator";
import { showReadLoading } from "../lib/readLoadingPresentation";
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { EmptyState } from "../components/ui/EmptyState";
import {
  GameHero,
  GamePageShell,
  GameStat,
  GameStatsGrid,
} from "../components/ui/GameShell";
import { useT } from "../hooks/useT";
import { useInterfaceVariantSurface } from "../hooks/useInterfaceVariantSurface";
import { rankStyleId } from "../lib/interfaceVariantRegistry";
import type { SyncSnapshot } from "../hooks/useSnapshot";
import { format8 } from "../lib/format";
import { rankProfileName } from "../lib/rankProfileName";
import { publicApiErrorMessage } from "../lib/publicError";
import { hapticSelection, hapticSoft } from "../lib/telegram";
import {
  useMyRankWithTop,
  useRankContext,
  useRankTopPages,
  useRefreshRanks,
} from "../queries/useRanks";
import { getRankTopPage, type RankItem } from "../services/ranks.service";
import { RankAvatarVisual } from "../components/profile/RankAvatarVisual";

function medalForRank(pos: number): string {
  if (pos === 1) return "1";
  if (pos === 2) return "2";
  if (pos === 3) return "3";
  return String(pos);
}

function displayName(item: RankItem, hiddenLabel: string): string {
  return rankProfileName(item.username, hiddenLabel);
}

function rankIdentity(item: RankItem): string {
  return item.global_id;
}

function rankMetric(item: RankItem): string {
  return `${format8(item.total_generated_kwh)} kWh`;
}

function RankRow(props: {
  item: RankItem;
  hiddenLabel: string;
  mine: boolean;
  rowRef?: React.Ref<HTMLElement>;
}) {
  return (
    <article
      ref={props.rowRef}
      className={
        `efhc-rank-card ${props.mine ? "efhc-rank-card--mine" : ""}`
      }
      data-ranks-card="compact-row-32"
      data-ranks-username-only="true"
      data-ranks-me={props.mine ? "true" : "false"}
      data-ranks-identity="global_id"
    >
      <div
        className="efhc-rank-position"
        aria-label={`#${props.item.rank_pos}`}
      >
        {medalForRank(props.item.rank_pos)}
      </div>
      <div className="efhc-rank-username efhc-rank-avatar-name" style={{ display: "flex", alignItems: "center", gap: ".3rem", minWidth: 0 }}>
        <RankAvatarVisual avatar={props.item.avatar} />
        <span>{displayName(props.item, props.hiddenLabel)}</span>
      </div>
      <div className="efhc-rank-generated">
        {rankMetric(props.item)}
      </div>
    </article>
  );
}

type RanksPageProps = {
  global_id?: string | null;
  snap: SyncSnapshot | null;
};

export default function RanksPage(props: RanksPageProps) {
  const globalId = useAuthOwnerGlobalId();
  return <RanksOwnerPage key={globalId ?? "anonymous"} {...props} ownerGlobalId={globalId} />;
}

function RanksOwnerPage(props: RanksPageProps & { ownerGlobalId: string | null }) {
  const ranksSurface = useInterfaceVariantSurface<HTMLDivElement>(
    "KG",
    { dotsPlacement: "above" },
  );
  const t = useT();
  const { mutateAsync: fetchRankContext } = useRankContext();
  const globalId = props.ownerGlobalId;
  const focusedRankRef = useRef<HTMLElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const pagingLock = useRef(false);
  const findingLock = useRef(false);
  const refreshLock = useRef(false);
  const [refreshing, setRefreshing] = useState(false);
  const prependAnchor = useRef<{ row: Element; top: number } | null>(null);
  const [focusMode, setFocusMode] = useState(false);
  const [focusedContext, setFocusedContext] = useState<RankItem[]>([]);
  const [previousCursor, setPreviousCursor] = useState<string | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [paging, setPaging] = useState(false);
  const [contextSnapshot, setContextSnapshot] = useState("");
  const [findingMe, setFindingMe] = useState(false);
  const [findError, setFindError] = useState<unknown>(null);
  const [focusRequest, setFocusRequest] = useState(0);
  useLayoutEffect(() => {
    if (focusRequest > 0 && focusMode) {
      focusedRankRef.current?.scrollIntoView({ behavior: "instant", block: "center" });
    }
  }, [focusRequest, focusMode]);
  // Keep the previously visible row stationary when earlier ranks are prepended.
  useLayoutEffect(() => {
    const anchor = prependAnchor.current;
    prependAnchor.current = null;
    if (!anchor?.row.isConnected) return;
    const delta = anchor.row.getBoundingClientRect().top - anchor.top;
    if (Math.abs(delta) < 1) return;
    let parent = anchor.row.parentElement;
    while (parent && parent !== document.body && parent !== document.documentElement) {
      if (/auto|scroll|overlay/.test(getComputedStyle(parent).overflowY) &&
          parent.scrollHeight > parent.clientHeight) {
        parent.scrollBy({ top: delta, behavior: "instant" });
        return;
      }
      parent = parent.parentElement;
    }
    window.scrollBy({ top: delta, behavior: "instant" });
  }, [focusedContext]);
  const rankQ = useMyRankWithTop(globalId);
  const [manualPaging, setManualPaging] = useState(false);
  const moreQ = useRankTopPages(
    globalId,
    focusMode ? null : rankQ.data?.next_cursor,
    manualPaging,
  );
  const refreshRanks = useRefreshRanks(globalId);

  const fallbackMe: RankItem = {
    global_id: globalId ?? "",
    username: null,
    total_generated_kwh:
      props.snap?.profile?.total_generated_kwh || "0.00000000",
    rank_pos: 0,
    is_vip: Boolean(props.snap?.profile?.is_vip),
  };
  const contextMe = focusMode ? focusedContext.find((item) => item.global_id === globalId) : undefined;
  const me = contextMe ?? rankQ.data?.me ?? fallbackMe;
  const hiddenLabel = globalId
    ? t("ranks.user_hidden_fallback")
    : t("ranks.browser_user_fallback");

  const rankRows = useMemo(() => {
    const initial = rankQ.data?.top ?? [];
    const additional = (moreQ.data?.pages ?? [])
      .filter((page) => page.snapshot_at === rankQ.data?.snapshot_at)
      .flatMap((page) => page.items);
    const meIdentity = rankIdentity(me);
    return [...initial, ...additional]
      .filter((item) => rankIdentity(item) !== meIdentity)
      .filter(
        (item, index, rows) =>
          rows.findIndex(
            (row) => rankIdentity(row) === rankIdentity(item),
          ) === index,
      )
      .sort((a, b) => a.rank_pos - b.rank_pos);
  }, [me, moreQ.data?.pages, rankQ.data?.top, rankQ.data?.snapshot_at]);

  const leaderboard = focusMode ? focusedContext : rankRows;

  const findMe = useCallback(async () => {
    if (!globalId || findingLock.current) return;
    findingLock.current = true;
    hapticSelection(true);
    setFindError(null);
    setFindingMe(true);
    try {
      const context = await fetchRankContext();
      if (!context.items.some((item) => item.global_id === globalId && item.rank_pos > 0)) {
        throw new Error("Rank context is missing the authenticated owner");
      }
      prependAnchor.current = null;
      setFocusedContext(context.items);
      setContextSnapshot(context.snapshot_at);
      setPreviousCursor(context.previous_cursor ?? null);
      setNextCursor(context.next_cursor);
      setFocusMode(true);
      setFocusRequest((value) => value + 1);
    } catch (error) {
      setFindError(error);
      setFocusedContext([]);
      setFocusMode(false);
    } finally {
      findingLock.current = false;
      setFindingMe(false);
      hapticSoft(true);
    }
  }, [fetchRankContext, globalId]);

  const loadContextPage = useCallback(async (previous: boolean) => {
    const cursor = previous ? previousCursor : nextCursor;
    if (!cursor || pagingLock.current || findingLock.current) return;
    pagingLock.current = true;
    setPaging(true);
    setFindError(null);
    try {
      const page = await getRankTopPage({ cursor });
      if (page.snapshot_at !== contextSnapshot) {
        await findMe();
        return;
      }
      if (previous && page.items.length) {
        const rows = Array.from(listRef.current?.children ?? []);
        const row = rows.find((element) => element.getBoundingClientRect().bottom > 0);
        if (row) prependAnchor.current = { row, top: row.getBoundingClientRect().top };
      }
      setFocusedContext((rows) => {
        const merged = previous ? [...page.items, ...rows] : [...rows, ...page.items];
        return [...new Map(merged.map((item) => [item.global_id, item])).values()];
      });
      const continuation = page.next_cursor === cursor ? null : page.next_cursor;
      if (previous) setPreviousCursor(continuation);
      else setNextCursor(continuation);
    } catch (error) {
      setFindError(error);
    } finally {
      pagingLock.current = false;
      setPaging(false);
    }
  }, [contextSnapshot, findMe, nextCursor, previousCursor]);


  const refreshFocusedContext = useCallback(async () => {
    const context = await fetchRankContext();
    if (!context.items.some((item) => item.global_id === globalId && item.rank_pos > 0)) {
      throw new Error("Rank context is missing the authenticated owner");
    }
    prependAnchor.current = null;
    setFocusedContext(context.items);
    setContextSnapshot(context.snapshot_at);
    setPreviousCursor(context.previous_cursor ?? null);
    setNextCursor(context.next_cursor);
  }, [fetchRankContext, globalId]);

  const refresh = useCallback(async (feedback = true) => {
    if (!globalId || refreshLock.current || findingLock.current || pagingLock.current) return;
    refreshLock.current = true;
    setRefreshing(true);
    setFindError(null);
    setManualPaging(false);
    if (feedback) hapticSelection(true);
    try {
      await refreshRanks(focusMode ? refreshFocusedContext : undefined);
    } catch (error) {
      setFindError(error);
    } finally {
      refreshLock.current = false;
      setRefreshing(false);
      if (feedback) hapticSoft(true);
    }
  }, [globalId, focusMode, refreshRanks, refreshFocusedContext]);

  // Old opaque cursors return the current epoch with no mixed rows.
  // Reopen the shared snapshot once, not another pagination loop.
  const stalePage = Boolean(rankQ.data && moreQ.data?.pages.some(
    (page) => page.snapshot_at && page.snapshot_at !== rankQ.data?.snapshot_at,
  ));
  useEffect(() => {
    if (!focusMode && manualPaging && stalePage && !moreQ.isFetching) {
      void refresh(false);
    }
  }, [focusMode, manualPaging, stalePage, moreQ.isFetching, refresh]);

  const myMetric = `${format8(me.total_generated_kwh)} kWh`;
  const myMetricLabel = t("ranks.my_energy");

  return (
    <GamePageShell
      className="efhc-ranks-shell"
      ref={ranksSurface.ref}
      data-kg={rankStyleId(ranksSurface.selection)}
      {...ranksSurface.handlers}
      data-public-visual-beauty="tasks-referrals-ranks"
      data-public-surface="ranks"
      data-ranks-proof-pass="v049"
      data-ranks-runtime="react-query-current-energy"
      data-ranks-score="total_generated_kwh"
      data-ranks-tie-policy="dense-rank-global-id"
      data-ranks-referral-leaderboard="removed"
    >
      <GameHero
        data-ranks-hero-summary="responsive-ranks-summary"
        title={t("ranks.title")}
        right={
          <Button
            aria-label={t("common.refresh")}
            variant="secondary"
            data-ranks-refresh-action="shared-secondary"
            disabled={rankQ.isFetching || refreshing || findingMe || paging || !globalId}
            onClick={() => void refresh()}
          >
            {t("common.refresh")}
          </Button>
        }
      >
        <GameStatsGrid>
          <GameStat
            label={t("ranks.me")}
            value={me.rank_pos > 0 ? `#${me.rank_pos}` : "—"}
          />
          <GameStat
            label={myMetricLabel}
            value={<span data-ranks-hero-energy-d8="true">{myMetric}</span>}
          />
        </GameStatsGrid>
      </GameHero>

      <div>
        <Card
          title={t("ranks.me")}
          className="efhc-ranks-me-card"
          data-ranks-my-card="true"
          data-ranks-show-me-boundary="v049"
        >
          {(
            <RankRow
              item={me}
              hiddenLabel={hiddenLabel}
              mine
            />
          )}
        </Card>
      </div>

      {rankQ.isError ? (
        <EmptyState
          intent="error"
          title={t("common.error")}
          detail={publicApiErrorMessage(rankQ.error, t)}
        />
      ) : null}

      <Card
        className="efhc-ranks-leaderboard-layout"
        data-ranks-leaderboard="paged-full"
      >
        <div className="flex items-center justify-between efhc-ranks-header-layout">
          <div className="text-lg font-semibold efhc-ranks-card-heading">{t("ranks.top")}</div>
          <Button
            aria-label={t("ranks.find_me")}
            variant="secondary"
            data-ranks-show-me-action="load-and-focus-neighbors"
            data-ranks-active={focusMode ? "true" : "false"}
            disabled={refreshing || findingMe || paging || !globalId}
            onClick={() => void findMe()}
          >
            {findingMe ? t("common.loading") : t("ranks.find_me")}
          </Button>
        </div>

        {findError ? (
          <EmptyState intent="error" title={t("common.error")} detail={publicApiErrorMessage(findError, t)} />
        ) : null}

        {showReadLoading(rankQ) ? (
          <LoadingIndicator />
        ) : null}

        {focusMode && previousCursor ? (
          <Button variant="secondary" className="efhc-ranks-pagination" data-ranks-load-more="true" disabled={refreshing || paging || findingMe} onClick={() => void loadContextPage(true)} aria-label={t("common.load_more")}>↑ {t("common.load_more")}</Button>
        ) : null}
        <div ref={listRef} className="efhc-ranks-list-layout" data-ranks-card-layout="compact-row-32">
          {leaderboard.map((item) => (
            <RankRow
              key={`${rankIdentity(item)}-${item.rank_pos}`}
              item={item}
              hiddenLabel={hiddenLabel}
              mine={item.global_id === globalId}
              rowRef={focusMode && item.global_id === globalId ? focusedRankRef : undefined}
            />
          ))}
        </div>

        {!rankQ.isLoading && !rankQ.isError && leaderboard.length === 0 ? (
          <EmptyState
            title={t("ranks.leaderboard_empty")}
            detail={t("ranks.empty_detail")}
          />
        ) : null}

        {paging ? <LoadingIndicator /> : null}
        {focusMode && nextCursor ? (
          <Button variant="secondary" className="efhc-ranks-pagination" data-ranks-load-more="true" disabled={refreshing || paging || findingMe} onClick={() => void loadContextPage(false)}>↓ {t("common.load_more")}</Button>
        ) : null}
        {!focusMode && (moreQ.data ? moreQ.hasNextPage : Boolean(rankQ.data?.next_cursor)) ? (
          <Button
            variant="secondary"
            className="efhc-ranks-pagination"
            data-ranks-load-more="true"
            disabled={refreshing || moreQ.isFetching}
            onClick={() => {
              hapticSelection(true);
              if (!manualPaging) setManualPaging(true);
              else if (!moreQ.data) void moreQ.refetch();
              else void moreQ.fetchNextPage();
            }}
          >
            {moreQ.isFetching
              ? t("common.loading")
              : `↓ ${t("common.load_more")}`}
          </Button>
        ) : null}
      </Card>
    </GamePageShell>
  );
}
