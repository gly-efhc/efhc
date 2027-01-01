import { LoadingIndicator } from "../components/ui/LoadingIndicator";
import { hasConfirmedReadData } from "../lib/readLoadingPresentation";
import React, { useContext, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import { LayoutContext } from "../components/Layout";
import { Badge } from "../components/ui/Badge";
import { BonusEarningsStrip } from "../components/ui/BonusEarningsStrip";
import { Button } from "../components/ui/Button";
import { EmptyState } from "../components/ui/EmptyState";
import { GameHero, GameNotice, GamePageShell } from "../components/ui/GameShell";
import { Modal } from "../components/ui/Modal";
import { useInterfaceCustomization } from "../hooks/useInterfaceCustomization";
import { useInterfaceVariantSurface } from "../hooks/useInterfaceVariantSurface";
import { useT } from "../hooks/useT";
import { usePortugueseLocale } from "../hooks/usePortugueseLocale";
import type { SyncSnapshot } from "../hooks/useSnapshot";
import { AdManager, adManagerErrorCode } from "../lib/ads/AdManager";
import { readAdDailyLimits, reconcileAdDailyLimits, writeAdDailyLimits, utcAdDay } from "../lib/ads/dailyLimitCache";
import { adDailyProgress } from "../lib/ads/dailyProgress";
import { isSystemAdPlacementCode } from "../lib/ads/systemPlacements";
import { formatD8ToHuman } from "../lib/format";
import { publicTaskTemplate, taskTemplateTarget, taskVisibleForLanguage, taskAudienceLanguage } from "../lib/tasks/templates";
import { newIdempotencyKey } from "../lib/idempotency";
import { publicApiErrorMessage } from "../lib/publicError";
import {
  getTelegramWebApp,
  hapticError,
  hapticMedium,
  hapticSelection,
  hapticSuccess,
  openTelegramLink,
} from "../lib/telegram";
import {
  useClaimTask,
  useMyTasks,
  useRefreshTaskState,
  useTaskEarnings,
  useTasksCatalog,
} from "../queries/useTasks";
import { startPartnerTask, type ClaimTaskResponse, type MyTaskItem, type TaskCatalogItem } from "../services/tasks.service";
import { queryKeys } from "../queries/queryKeys";
import { membershipTargetUrl, createMembershipReturn, createOwnerTaskRun, partnerLaunchTarget, readWebsiteVisitAttempt, websiteVisitOpenUrl } from "../lib/tasks/telegramMembershipReturn";
import { demoApiOrigin } from "../demo/config";
import { isDemoBackendMode } from "../demo/session";

const READY_AD_STATUSES = new Set(["available", "not_started", "ready"]);

function isAdTask(item: TaskCatalogItem): boolean {
  return item.kind === "ads" || item.kind === "watch_ad";
}

function isPartnerTask(item: TaskCatalogItem): boolean {
  return item.kind === "partner_webapp" || item.kind === "partner_bot";
}

function isCompletedStatus(status: string | null | undefined): boolean {
  return ["completed", "claimed", "approved", "auto_paid"].includes(String(status || "").toLowerCase());
}


export default function TasksPage(props: { snap: SyncSnapshot | null }) {
  const t = useT();
  const globalId = useAuthOwnerGlobalId();
  const queryClient = useQueryClient();
  const ctx = useContext(LayoutContext);
  const customization = useInterfaceCustomization();
  const tasksSurface = useInterfaceVariantSurface<HTMLElement>("TG");
  const { lang } = ctx;
  const audienceLanguage = taskAudienceLanguage(lang, usePortugueseLocale());

  const [busyCode, setBusyCode] = useState<string | null>(null);
  const membershipReturn = useRef(createMembershipReturn());
  const membershipInFlight = useRef<string | null>(null);
  const visitOpening = useRef<string | null>(null);
  const adRun = useRef(createOwnerTaskRun());
  const currentOwner = useRef(globalId);
  currentOwner.current = globalId;
  const completeMembershipReturn = useRef<(taskId: string, ticket?: string) => void>(() => {});
  const [confirmedMembership, setConfirmedMembership] = useState<{ owner: string | null; taskIds: Set<string> }>({
    owner: null, taskIds: new Set(),
  });
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    membershipReturn.current.clear();
    const telegram = getTelegramWebApp();
    const depart = () => membershipReturn.current.depart();
    const resume = (telegramActivated = false) => {
      const foreground = document.visibilityState !== "hidden" && (telegramActivated || telegram?.isActive !== false);
      const pending = membershipReturn.current.take(currentOwner.current, foreground);
      if (pending) completeMembershipReturn.current(pending.taskId, pending.ticket);
    };
    const focus = () => resume();
    const activate = () => resume(true);
    const visibility = () => document.visibilityState === "hidden" ? depart() : resume();
    window.addEventListener("blur", depart);
    window.addEventListener("focus", focus);
    document.addEventListener("visibilitychange", visibility);
    try {
      telegram?.onEvent?.("deactivated", depart);
      telegram?.onEvent?.("activated", activate);
    } catch { /* Browser lifecycle listeners remain available. */ }
    return () => {
      membershipReturn.current.clear();
      window.removeEventListener("blur", depart);
      window.removeEventListener("focus", focus);
      document.removeEventListener("visibilitychange", visibility);
      try {
        telegram?.offEvent?.("deactivated", depart);
        telegram?.offEvent?.("activated", activate);
      } catch { /* optional SDK */ }
    };
  }, [globalId]);
  const [adOpen, setAdOpen] = useState(false);
  const [dailyLimits, setDailyLimits] = useState(() => ({
    owner: globalId, day: utcAdDay(), codes: readAdDailyLimits(globalId),
  }));
  const dailyLimitedCodes = dailyLimits.owner === globalId && dailyLimits.day === utcAdDay()
    ? dailyLimits.codes : new Set<string>();
  useEffect(() => {
    const restore = () => setDailyLimits({
      owner: globalId, day: utcAdDay(), codes: readAdDailyLimits(globalId),
    });
    restore();
    window.addEventListener("efhc:local-activity", restore);
    return () => window.removeEventListener("efhc:local-activity", restore);
  }, [globalId]);
  const catalogQuery = useTasksCatalog();
  const myTasksQuery = useMyTasks();
  const earningsQuery = useTaskEarnings();
  function markMembershipCompleted(owner: NonNullable<typeof globalId>, taskId: TaskCatalogItem["id"]) {
    queryClient.setQueryData<MyTaskItem[]>(queryKeys.tasks.mine(owner), current => Array.isArray(current)
      ? current.map(row => row?.task_id === taskId ? { ...row, status: "claimed", can_claim: false } : row) : current);
    setConfirmedMembership(previous => ({
      owner,
      taskIds: new Set([...(previous.owner === owner ? previous.taskIds : []), taskId]),
    }));
  }
  function onMembershipConfirmed(result: ClaimTaskResponse) {
    const owner = currentOwner.current;
    if (!owner || !result.ok || result.global_id !== owner ||
      membershipInFlight.current !== `${owner}:${result.task_id}`) return;
    markMembershipCompleted(owner, result.task_id);
    hapticSuccess(ctx.settings.haptics_enabled);
    setMessage(t("tasks.telegram_completed"));
  }
  const claimMutation = useClaimTask(onMembershipConfirmed);
  const refreshTaskState = useRefreshTaskState();

  const catalog = catalogQuery.data || [];
  const statesByTaskId = useMemo(
    () => new Map((myTasksQuery.data || []).map((item) => [item.task_id, item])),
    [myTasksQuery.data],
  );
  const reconciledDailyRead = useRef<{ owner: string; updatedAt: number } | null>(null);
  useEffect(() => {
    if (!globalId || !catalogQuery.data || !myTasksQuery.isFetchedAfterMount ||
        !myTasksQuery.isSuccess || myTasksQuery.isFetching) return;
    const updatedAt = myTasksQuery.dataUpdatedAt;
    if (!updatedAt || (reconciledDailyRead.current?.owner === globalId &&
        reconciledDailyRead.current.updatedAt === updatedAt)) return;
    const day = utcAdDay();
    const freshProgress = catalogQuery.data.flatMap(item => {
      if (!isAdTask(item)) return [];
      const progress = adDailyProgress(statesByTaskId.get(item.id)?.progress, day);
      return progress ? [{ code: item.code, limit: progress.limit, remaining: progress.remaining }] : [];
    });
    const codes = reconcileAdDailyLimits(globalId, freshProgress);
    if (codes) setDailyLimits({ owner: globalId, day, codes });
    reconciledDailyRead.current = { owner: globalId, updatedAt };
  }, [globalId, catalogQuery.data, statesByTaskId, myTasksQuery.isFetchedAfterMount,
      myTasksQuery.isSuccess, myTasksQuery.isFetching, myTasksQuery.dataUpdatedAt]);
  const loading = catalogQuery.isFetching || (Boolean(globalId) && myTasksQuery.isFetching);
  const showLoading = loading && (!hasConfirmedReadData(catalogQuery) ||
    (Boolean(globalId) && !hasConfirmedReadData(myTasksQuery)));
  const hasError = Boolean(catalogQuery.error || (globalId && myTasksQuery.error));
  const targetOf = (item: TaskCatalogItem): string => taskTemplateTarget(item.meta);

  const normalizedStatus = (state: MyTaskItem | undefined, item: TaskCatalogItem): string => {
    const progress = isAdTask(item) ? adDailyProgress(state?.progress, utcAdDay()) : null;
    if (dailyLimitedCodes.has(item.code) || progress?.remaining === 0) return "daily_limit";
    if (!globalId) return "unavailable";
    if (state?.status) return state.status;
    return isAdTask(item) ? "available" : "not_started";
  };

  // Availability belongs to the task; theme editing only blocks interaction.
  const isAvailable = (item: TaskCatalogItem, state: MyTaskItem | undefined): boolean => {
    if (!globalId) return false;
    const progress = isAdTask(item) ? adDailyProgress(state?.progress, utcAdDay()) : null;
    if (dailyLimitedCodes.has(item.code) || progress?.remaining === 0) return false;
    if (isAdTask(item)) return READY_AD_STATUSES.has(String(state?.status || "not_started"));
    if (item.kind === "join_channel" || item.kind === "visit") {
      if (confirmedMembership.owner === globalId && confirmedMembership.taskIds.has(item.id)) return false;
      return state?.can_claim === true || (!isCompletedStatus(state?.status) && state?.status !== "done" && Boolean(targetOf(item)));
    }
    if (isPartnerTask(item)) return !isCompletedStatus(state?.status) && state?.status !== "done" && Boolean(targetOf(item));
    // Opening any other target does not fake completion.
    return Boolean(state?.can_claim || targetOf(item));
  };

  const canUse = (item: TaskCatalogItem, state: MyTaskItem | undefined): boolean => {
    if (!globalId || customization.mutationBlocked) return false;
    return isAvailable(item, state);
  };


  const buttonLabel = (item: TaskCatalogItem): string => {
    if (busyCode === item.code) return t("common.loading");
    return t("tasks.action_execute");
  };


  const claim = async (item: TaskCatalogItem, websiteTicket?: string): Promise<void> => {
    if (!globalId || customization.mutationBlocked) return;
    const owner = globalId;
    const membership = !isAdTask(item);
    const requestKey = `${owner}:${item.id}`;
    if (membership) {
      if (membershipInFlight.current !== null ||
        (confirmedMembership.owner === owner && confirmedMembership.taskIds.has(item.id))) return;
      membershipInFlight.current = requestKey;
    }
    hapticMedium(ctx.settings.haptics_enabled);
    setBusyCode(item.code);
    setMessage(null);
    try {
      const result = await claimMutation.mutateAsync({ taskId: item.id, idempotencyKey: newIdempotencyKey(), websiteTicket });
      if (currentOwner.current !== owner) return;
      if (membership) {
        if (result.ok) markMembershipCompleted(owner, item.id);
        return; // completed UI was notified before any refresh reads
      }
      hapticSuccess(ctx.settings.haptics_enabled);
      setMessage(t("tasks.claim_ok"));
    } catch (error: unknown) {
      if (currentOwner.current !== owner) return;
      const payload = (error as { payload?: { error?: string; details?: { reason?: string } } } | null)?.payload;
      const reason = membership && payload?.error === "task_error" ? payload.details?.reason : null;
      if (reason === "telegram_already_completed" || reason === "website_already_completed") {
        markMembershipCompleted(owner, item.id);
        setMessage(t("tasks.telegram_completed"));
        return;
      }
      if (reason === "website_visit_confirmation_required") {
        // Retry only an explicitly failed attempt, with a fresh ticket. Never
        // launch or pay again automatically.
        await myTasksQuery.refetch();
        if (currentOwner.current !== owner) return;
      }
      const text = reason === "website_visit_confirmation_required" ? t("tasks.template.website_visit.title")
        : reason === "telegram_membership_required" ? t("tasks.template.telegram_join.title")
        : reason === "telegram_identity_required" ? t("tasks.telegram_identity_required")
        : reason === "telegram_verification_unavailable" ? t("common.service_temporarily_unavailable")
        : publicApiErrorMessage(error, t);
      if (!text) return;
      hapticError(ctx.settings.haptics_enabled);
      setMessage(text);
    } finally {
      if (membership && membershipInFlight.current === requestKey) membershipInFlight.current = null;
      if (currentOwner.current === owner) setBusyCode(null);
    }
  };

  async function refreshPartnerConfirmation(item: TaskCatalogItem): Promise<void> {
    const owner = currentOwner.current;
    if (!owner) return;
    const key = `${owner}:${item.id}`;
    if (membershipInFlight.current !== null) return;
    membershipInFlight.current = key;
    setBusyCode(item.code);
    try {
      const fresh = await myTasksQuery.refetch();
      if (currentOwner.current !== owner) return;
      const confirmed = fresh.data?.find(row => row.task_id === item.id);
      if (confirmed && isCompletedStatus(confirmed.status) && !confirmed.can_claim) {
        markMembershipCompleted(owner, item.id);
        hapticSuccess(ctx.settings.haptics_enabled);
        setMessage(t("tasks.telegram_completed"));
        await Promise.allSettled([
          queryClient.invalidateQueries({queryKey: queryKeys.tasks.earnings(owner)}),
          queryClient.invalidateQueries({queryKey: queryKeys.snapshot.current(owner)}),
          queryClient.invalidateQueries({queryKey: queryKeys.account.current(owner), refetchType: "active"}),
        ]);
      } else {
        setMessage(t(fresh.isError ? "common.service_temporarily_unavailable" : "tasks.status_pending_check"));
      }
    } catch {
      if (currentOwner.current === owner) setMessage(t("common.service_temporarily_unavailable"));
    } finally {
      if (membershipInFlight.current === key) membershipInFlight.current = null;
      if (currentOwner.current === owner) setBusyCode(null);
    }
  }

  completeMembershipReturn.current = (taskId, ticket) => {
    const item = catalog.find(candidate => candidate.id === taskId);
    if (!item || !publicTaskTemplate(item) || !taskVisibleForLanguage(item, audienceLanguage) ||
      !canUse(item, statesByTaskId.get(item.id))) return;
    if (isPartnerTask(item)) { void refreshPartnerConfirmation(item); return; }
    if (item.kind === (ticket ? "visit" : "join_channel")) void claim(item, ticket);
  };

  const executeTask = async (item: TaskCatalogItem, state: MyTaskItem | undefined): Promise<void> => {
    if (!globalId || customization.mutationBlocked) return;
    if (isAdTask(item)) {
      await watchAd(item);
      return;
    }
    if (item.kind === "join_channel") {
      if (membershipInFlight.current !== null || !canUse(item, state)) return;
      const target = membershipTargetUrl(targetOf(item));
      if (state?.can_claim || !target || membershipReturn.current.matches(globalId, item.id)) {
        membershipReturn.current.clear();
        await claim(item);
        return;
      }
      // Preserve the original click gesture. A single foreground return is the
      // only automatic verification; no timer, polling or fabricated success.
      membershipReturn.current.arm(globalId, item.id);
      setMessage(null);
      hapticMedium(ctx.settings.haptics_enabled);
      const telegram = getTelegramWebApp();
      try {
        if (telegram?.openTelegramLink) { telegram.openTelegramLink(target); return; }
      } catch { /* fallback below */ }
      openTelegramLink(target);
      return;
    }
    if (item.kind === "visit") {
      if (membershipInFlight.current !== null || visitOpening.current !== null || !canUse(item, state)) return;
      if (state?.can_claim) { await claim(item); return; }
      const repeat = membershipReturn.current.takeExplicit(globalId, item.id);
      if (repeat?.ticket) { await claim(item, repeat.ticket); return; }
      const owner = globalId;
      const key = `${owner}:${item.id}`;
      let ticket = readWebsiteVisitAttempt(state?.progress);
      if (!ticket) {
        // Ordinary owner read only, once for this explicit retry/expired grant.
        visitOpening.current = key;
        setBusyCode(item.code);
        try {
          const fresh = await myTasksQuery.refetch();
          ticket = readWebsiteVisitAttempt(fresh.data?.find(row => row.task_id === item.id)?.progress);
        } catch { ticket = null; }
        finally {
          if (visitOpening.current === key) visitOpening.current = null;
          if (currentOwner.current === owner) setBusyCode(null);
        }
      }
      if (currentOwner.current !== owner || customization.mutationBlocked) return;
      if (!ticket) { setMessage(t("common.service_temporarily_unavailable")); return; }
      try {
        const origin = isDemoBackendMode() ? demoApiOrigin() : window.location.origin;
        const redirect = websiteVisitOpenUrl(origin, ticket);
        membershipReturn.current.arm(owner, item.id, ticket);
        setMessage(null);
        hapticMedium(ctx.settings.haptics_enabled);
        openTelegramLink(redirect);
      } catch {
        membershipReturn.current.clear();
        setMessage(t("common.service_temporarily_unavailable"));
      }
      return;
    }
    if (isPartnerTask(item)) {
      if (!canUse(item, state) || membershipInFlight.current !== null || visitOpening.current !== null) return;
      const owner = globalId;
      const key = `${owner}:${item.id}`;
      visitOpening.current = key;
      setBusyCode(item.code);
      setMessage(null);
      hapticMedium(ctx.settings.haptics_enabled);
      const telegram = getTelegramWebApp();
      // Browser popup permission belongs to the original user gesture.
      const browserWindow = telegram?.initData ? null : window.open("about:blank", "_blank");
      if (browserWindow) browserWindow.opener = null;
      try {
        const started = await startPartnerTask(item.id);
        if (currentOwner.current !== owner || customization.mutationBlocked) { browserWindow?.close(); return; }
        const url = partnerLaunchTarget(targetOf(item), started.launch_url, String(item.kind));
        membershipReturn.current.arm(owner, item.id);
        if (browserWindow) { browserWindow.location.href = url.toString(); membershipReturn.current.depart(); }
        else if (telegram?.initData && membershipTargetUrl(url.toString()) && telegram.openTelegramLink) {
          telegram.openTelegramLink(url.toString());
        } else if (telegram?.initData && telegram.openLink) {
          telegram.openLink(url.toString());
        } else {
          throw new Error("PARTNER_OPEN_UNAVAILABLE");
        }
      } catch (error) {
        browserWindow?.close();
        membershipReturn.current.clear();
        if (currentOwner.current !== owner) return;
        const payload = (error as {payload?: {details?: {reason?: string}}} | null)?.payload;
        if (payload?.details?.reason === "partner_already_completed") {
          markMembershipCompleted(owner, item.id);
          setMessage(t("tasks.telegram_completed"));
          await refreshTaskState();
        } else {
          setMessage(t(payload?.details?.reason === "partner_identity_required" ? "tasks.telegram_identity_required" : "common.service_temporarily_unavailable"));
        }
      } finally {
        if (visitOpening.current === key) visitOpening.current = null;
        if (currentOwner.current === owner) setBusyCode(null);
      }
      return;
    }
    if (state?.can_claim) {
      await claim(item);
      return;
    }
    const target = targetOf(item);
    if (!target) return;
    hapticMedium(ctx.settings.haptics_enabled);
    // An authorised Telegram launch only opens its target. It is not evidence
    // of a partner app/bot action and does not result in a reward.
    const nativeTarget = membershipTargetUrl(target);
    if (nativeTarget) {
      const telegram = getTelegramWebApp();
      try { if (telegram?.openTelegramLink) { telegram.openTelegramLink(nativeTarget); return; } }
      catch { /* fallback below */ }
    }
    openTelegramLink(nativeTarget || target);
  };

  const watchAd = async (item: TaskCatalogItem): Promise<void> => {
    if (!globalId || customization.mutationBlocked) return;
    const owner = globalId;
    const run = adRun.current.start(owner, item.code);
    if (!run) return;
    setAdOpen(false);
    setMessage(null);
    hapticMedium(ctx.settings.haptics_enabled);
    setBusyCode(item.code);
    try {
      const result = await AdManager.runRewardedAd({ taskCode: item.code, appLanguage: lang });
      if (!adRun.current.isCurrent(run, currentOwner.current)) return;
      if (result.session.rewarded) {
        const next = readAdDailyLimits(globalId);
        next.delete(item.code);
        writeAdDailyLimits(globalId, next);
        setDailyLimits({ owner: globalId, day: utcAdDay(), codes: next });
        await refreshTaskState();
        if (adRun.current.isCurrent(run, currentOwner.current)) hapticSuccess(ctx.settings.haptics_enabled);
      } else {
        // No reward is announced until the server has actually credited it.
        await refreshTaskState();
      }
    } catch (error: unknown) {
      if (!adRun.current.isCurrent(run, currentOwner.current)) return;
      const code = adManagerErrorCode(error);
      if (code === "USER_SKIPPED") {
        setAdOpen(false);
        return;
      }
      if (code === "DAILY_LIMIT_REACHED") {
        const next = readAdDailyLimits(globalId);
        next.add(item.code);
        const progress = adDailyProgress(statesByTaskId.get(item.id)?.progress, utcAdDay());
        writeAdDailyLimits(globalId, next, Date.now(), progress ? { [item.code]: progress.limit } : {});
        setDailyLimits({ owner: globalId, day: utcAdDay(), codes: next });
        await refreshTaskState();
      }
      if (!adRun.current.isCurrent(run, currentOwner.current)) return;
      const key = code === "PROVIDER_SESSION_EXPIRED" || code === "SESSION_EXPIRED"
        ? "common.session_expired"
        : code === "PROVIDER_COOLDOWN" || code === "NO_FILL"
          ? "tasks.ad_no_fill"
          : code === "DAILY_LIMIT_REACHED"
            ? "tasks.ad_daily_limit"
            : "tasks.ad_failed";
      const text = t(key);
      hapticError(ctx.settings.haptics_enabled);
      setMessage(text);
      setAdOpen(true);
    } finally {
      adRun.current.finish(run);
      if (currentOwner.current === owner) setBusyCode(null);
    }
  };

  const closeAdResult = (): void => {
    setAdOpen(false);
    setMessage(null);
  };

  const visibleCatalog = catalog.flatMap((item) => {
    const template = publicTaskTemplate(item);
    if (!template || isSystemAdPlacementCode(item.code) || !taskVisibleForLanguage(item, audienceLanguage)) return [];
    const state = statesByTaskId.get(item.id);
    if (!isAdTask(item) && confirmedMembership.owner === globalId && confirmedMembership.taskIds.has(item.id)) return [];
    if (!isAdTask(item) && !state?.can_claim && (isCompletedStatus(state?.status) || state?.status === "done")) return [];
    return [{ item, template }];
  });

  const refresh = (): void => {
    hapticSelection(ctx.settings.haptics_enabled);
    // Retry only the failed, requested resources; successful reads stay fresh.
    if (catalogQuery.isError && !catalogQuery.isFetching) void catalogQuery.refetch();
    if (globalId && myTasksQuery.isError && !myTasksQuery.isFetching) void myTasksQuery.refetch();
    if (globalId && earningsQuery.isError && !earningsQuery.isFetching) void earningsQuery.refetch();
  };

  return (
    <GamePageShell
      className="efhc-tasks-shell"
      data-tg={tasksSurface.variant}
      data-public-surface="tasks"
      data-tasks-window="shared"
      data-tasks-runtime="templates-v162"
      data-tasks-page-runtime="react-server-data"
      data-tg-selection={tasksSurface.selection}
      data-tasks-public-history="forbidden"
      data-eam-family="EAM-TASKS-001"
    >
      <GameHero ref={tasksSurface.ref} {...tasksSurface.handlers} data-tg={tasksSurface.variant}
        data-hero-row-layout={tasksSurface.variant === "TG-21" ? "flat" : tasksSurface.variant === "TG-22" ? "framed" : undefined}
        kicker={t("tasks.standalone_kicker")} title={t("tasks.title")}>
        <BonusEarningsStrip
          earnedLabel={t("common.earned_all_time")}
          earnedValue={formatD8ToHuman(earningsQuery.data?.total_bonus_earned ?? "0")}
          remainingLabel={t("common.bonus_remaining")}
          remainingValue={formatD8ToHuman(props.snap?.profile?.bonus_balance ?? "0")}
          asset={earningsQuery.data?.bonus_asset ?? "EFHCb"}
          loading={earningsQuery.isLoading}
        />
      </GameHero>

      {!adOpen && message ? <GameNotice title={t("common.status")} detail={message} announce /> : null}
      {hasError && !loading ? (
        <EmptyState intent="error" title={t("tasks.error_title")} actionLabel={t("common.refresh")} onAction={refresh} />
      ) : null}

      <div className="efhc-tasks-grid" data-tasks-list-card-layout="compact">
        {loading ? <LoadingIndicator /> : null}
        {showLoading && !visibleCatalog.length ? null : !visibleCatalog.length && hasError ? null : !visibleCatalog.length ? (
          <EmptyState title={t("tasks.empty_title")} />
        ) : visibleCatalog.map(({ item, template }) => {
          const state = statesByTaskId.get(item.id);
          const status = normalizedStatus(state, item);
          const enabled = canUse(item, state);
          const previewReady = customization.mutationBlocked && isAvailable(item, state) && busyCode !== item.code;
          const adTask = isAdTask(item);
          const progress = adTask ? adDailyProgress(state?.progress, utcAdDay()) : null;
          return (
            <article
              key={item.code}
              className={`efhc-task-card ${enabled || previewReady ? "is-ready" : "is-locked"} ${adTask ? "is-ad" : "is-claim"}`}
              data-task-card="earning"
              data-task-code={item.code}
              data-task-status={status}
              data-ad-daily-counter={progress ? "true" : undefined}
            >
              <div className="efhc-task-card_top">
                <div className="efhc-task-card_text">
                  <h2 className="efhc-task-card_title">{t(template.titleKey)}</h2>
                </div>
                <div className="efhc-task-card_reward" data-task-reward="bonus-efhcb">
                  <span className="efhc-task-card_reward-asset">EFHCb</span>
                  <Badge><span className="efhc-task-reward-value">{formatD8ToHuman(item.bonus_efhc)}</span></Badge>
                </div>
              </div>
              {progress ? (
                <span className="efhc-task-card_daily-remaining" aria-live="polite">
                  {progress.label}
                </span>
              ) : null}
              <div className="efhc-task-card_bottom" data-task-action-row="primary">
                <Button
                  disabled={!enabled || busyCode === item.code}
                  data-task-preview-ready={previewReady ? "true" : undefined}
                  data-task-loading={adTask && busyCode === item.code ? "true" : undefined}
                  aria-label={buttonLabel(item)}
                  data-task-action={adTask ? "watch-ad" : item.kind === "join_channel" ? "open-telegram" : "claim-bonus"}
                  onClick={() => void executeTask(item, state)}
                >
                  {buttonLabel(item)}
                </Button>
              </div>
            </article>
          );
        })}
      </div>

      <Modal
        open={adOpen}
        onClose={closeAdResult}
        title={t("tasks.ad_modal_title")}
        portalColorThemeId={customization.colorThemeId}
        surface="task-ad"
      >
        <div className="efhc-ad-countdown" data-ad-countdown="state" role="status">
          {message}
        </div>
        <div className="mt-4">
          <Button onClick={closeAdResult} className="w-full">{t("common.close")}</Button>
        </div>
      </Modal>
    </GamePageShell>
  );
}
