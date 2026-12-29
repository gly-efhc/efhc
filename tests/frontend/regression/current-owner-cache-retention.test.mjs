import test from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import assert from "node:assert/strict";
import { sourceRuntime } from "../helpers/source-runtime.mjs";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const owner = "0000000088";
const key = /const KEY = "([^"]+)"/.exec(readFileSync(
  fileURLToPath(new URL("../../../frontend/src/lib/userDataCache.ts", import.meta.url)), "utf8",
))?.[1];
assert.ok(key, "Personal cache storage key must be present in owner source");
const dataKey = ["panels", owner, "list", "active"];
const oldData = { pages: [{
  items: [{id: "1", public_id: "PNL-00000001", base_gen_per_sec: "0.00000692", generated_kwh: "1.00000000", is_active: true}],
  next_cursor: null, server_now_utc: "2026-12-29T00:00:00Z",
}], pageParams: [null] };

function configured(runtime) {
  const api = runtime.load("lib/queryClient.ts");
  const client = api.createEfhcQueryClient();
  api.activateUserDataOwner(client, owner, false);
  return {api,client};
}

test("Personal snapshots remain owner-scoped and never expire by calendar age", () => {
  const storage = new Map(), session = new Map();
  const runtime = sourceRuntime({storage, session});
  const {client} = configured(runtime);
  client.setQueryData(dataKey, oldData);
  const durable = JSON.parse(storage.get(key + ":" + owner));
  assert.equal(durable.owner, owner);
  assert.equal("lastHumanVisitAt" in durable, false,
    "Revoked calendar retention marker must not be written");
  client.clear();
  const ancient = Date.now() - 1000 * 60 * 60 * 24 * 365;
  for (const [target, entryKey] of [[storage,key + ":" + owner], [session,key]]) {
    const record = JSON.parse(target.get(entryKey));
    record.lastHumanVisitAt = ancient;
    target.set(entryKey, JSON.stringify(record));
  }
  const reopened = sourceRuntime({storage, session});
  const {client: restored} = configured(reopened);
  assert.deepEqual(JSON.parse(JSON.stringify(restored.getQueryData(dataKey))),oldData,
    "Legacy seven-day marker must not delete the user's confirmed offline data");
  assert.equal("lastHumanVisitAt" in JSON.parse(storage.get(key + ":" + owner)),false);
  restored.clear();
});

test("Legacy owner cache with no visit marker restores without deletion", () => {
  const storage = new Map(), session = new Map();
  const runtime = sourceRuntime({storage,session});
  const {client} = configured(runtime);
  client.setQueryData(dataKey,oldData);
  client.clear();
  const reopened = sourceRuntime({storage,session});
  const {client: restored} = configured(reopened);
  assert.deepEqual(JSON.parse(JSON.stringify(restored.getQueryData(dataKey))),oldData);
  restored.clear();
});

test("A different Global ID cannot restore the previous owner's cached data", () => {
  const storage = new Map(), session = new Map();
  const runtime = sourceRuntime({storage,session});
  const {api,client} = configured(runtime);
  client.setQueryData(dataKey,oldData);
  api.activateUserDataOwner(client,"0000000077",false);
  assert.equal(client.getQueryData(dataKey),undefined);
  client.clear();
});

test("Obsolete withdrawal query shapes cannot break an owner cache warm start", () => {
  const storage = new Map(), session = new Map();
  const runtime = sourceRuntime({storage, session});
  const {client} = configured(runtime);
  const historyKey = ["withdrawals", owner, "balance-history"];
  const listKey = ["withdrawals", owner, "list", "all"];
  const validListKey = ["withdrawals", owner, "list", "PENDING"];
  const validList = {pages: [{items: [], next_cursor: null}], pageParams: [null]};

  client.setQueryData(dataKey, oldData);
  client.setQueryData(validListKey, validList);
  client.setQueryData(historyKey, []);
  client.setQueryData(listKey, {items: []});
  assert.equal(client.getQueryData(listKey).items.length, 0);
  const stored = JSON.parse(storage.get(key + ":" + owner));
  assert.equal(stored.entries.some(entry => JSON.stringify(entry.key) === JSON.stringify(listKey)), false,
    "invalid new query results must not be persisted");

  stored.entries.unshift(
    {key: listKey, data: {items: []}, updatedAt: Date.now()},
    {key: historyKey, data: [null], updatedAt: Date.now()},
    {key: historyKey, data: {items: []}, updatedAt: Date.now()},
  );
  session.set(key, JSON.stringify(stored));
  storage.set(key + ":" + owner, JSON.stringify(stored));
  client.clear();

  const reopened = sourceRuntime({storage, session});
  const {client: restored} = configured(reopened);
  assert.equal(restored.getQueryData(listKey), undefined);
  assert.deepEqual(JSON.parse(JSON.stringify(restored.getQueryData(historyKey))), []);
  assert.deepEqual(JSON.parse(JSON.stringify(restored.getQueryData(validListKey))), validList);
  assert.deepEqual(JSON.parse(JSON.stringify(restored.getQueryData(dataKey))), oldData);
  restored.clear();
});


test("Withdrawal page retains its actual form with populated and malformed read caches", () => {
  const LayoutContext = React.createContext({});
  const validHistory = [{
    id: "19", amount_efhc: "10.00000000", direction: "debit",
    balance_type: "main", reason: "withdraw_hold", created_at: "2026-11-13T00:00:00Z",
  }];
  const validItems = [{
    id: "9007199254740993", global_id: owner, amount: "10.00000000",
    status: "PENDING", created_at: "2026-11-13T00:00:00Z",
    updated_at: "2026-11-13T00:00:00Z",
  }];
  let withdrawals = {pages: [{items: validItems, next_cursor: null}], pageParams: [null]};
  let history = validHistory;
  const emptyMutation = {isPending: false, error: null, mutateAsync: async () => undefined};
  const query = (data) => ({
    data, isLoading: false, isFetching: false, error: null,
    hasNextPage: false, isFetchNextPageError: false,
    isFetchingNextPage: false, refetch: async () => undefined,
  });
  const t = (value) => value;
  const runtime = sourceRuntime({overrides: {
    "../components/Layout": {LayoutContext},
    "../auth/AuthSessionProvider": {
      useAuthOwnerGlobalId: () => owner,
      useAuthSessionController: () => ({status: "authenticated", context: {global_id: owner}}),
    },
    "../hooks/useT": {useT: () => t},
    "../../hooks/useT": {useT: () => t},
    "../hooks/useInterfaceVariantSurface": {
      useInterfaceVariantSurface: () => ({ref: null, handlers: {}, variant: "WD-01"}),
    },
    "../hooks/useOwnerDraft": {useOwnerDraft: (_name, initial) => [initial, () => undefined]},
    "../queries/useWithdrawals": {
      useWithdrawalsPage: () => query(withdrawals),
      useWalletBalanceHistory: () => query(history),
      useCreateWithdrawRequest: () => emptyMutation,
      useCancelWithdrawRequest: () => emptyMutation,
    },
    "../queries/useProfile": {
      useProfileHistoryExport: () => emptyMutation,
      useProfileWallets: () => ({
        data: {wallets: [{
          id: "11", wallet_address: "EQ123456789012345678901234",
          is_primary: true, is_active: true,
        }]},
      }),
    },
    "../lib/ads/AdManager": {
      AdManager: {runRewardedAd: async () => ({session: {rewarded: false}})},
      adManagerErrorCode: () => "NO_FILL",
    },
  }});
  const Page = runtime.load("pages/withdraw.tsx").default;
  const snap = {profile: {main_balance: "801.00000000"}};
  const layout = {
    t, lang: "ru", settings: {haptics_enabled: false},
    confirm: async () => false, openWalletConnect: () => undefined,
    toast: () => undefined,
  };
  const render = () => renderToStaticMarkup(React.createElement(
    LayoutContext.Provider, {value: layout}, React.createElement(Page, {snap}),
  ));
  const complete = render();
  assert.match(complete, /data-public-surface="withdraw"/);
  // The actual scoped filter class proves the fixture processed styled-jsx
  // rather than passing a raw boolean JSX attribute to the DOM renderer.
  assert.match(complete, /<div(?=[^>]*data-withdraw-filter-root="true")(?=[^>]*class="[^"]*\bjsx-[\w-]+)[^>]*>/);
  assert.match(complete, /801\.00000000 EFHCm/);
  assert.match(complete, /9007199254740993/);
  assert.match(complete, /10\.00000000/);
  withdrawals = {pages: {items: validItems}};
  history = {items: validHistory};
  const recovered = render();
  assert.match(recovered, /data-public-surface="withdraw"/);
  assert.match(recovered, /801\.00000000 EFHCm/);
  assert.doesNotMatch(recovered, /9007199254740993/);
});

test("Website visit grants remain memory-only while task display snapshots survive", () => {
  const storage = new Map(), session = new Map();
  const {client} = configured(sourceRuntime({storage, session}));
  const taskKey = ["tasksMy", owner];
  const ticket = "not-a-durable-credential";
  const data = [{
    id: null, task_id: "9", status: "available", bonus_efhc: "0.01000000", can_claim: false,
    progress: {ad_count: 3, website_visit: {ticket, expires_at: "2099-01-01T00:00:00Z"}},
  }];
  client.setQueryData(taskKey, data);
  assert.equal(client.getQueryData(taskKey)[0].progress.website_visit.ticket, ticket);
  for (const [target, name] of [[storage, key + ":" + owner], [session,key]]) {
    assert.doesNotMatch(target.get(name), /not-a-durable-credential|website_visit/);
    const stored = JSON.parse(target.get(name));
    assert.equal(stored.entries.find(entry => entry.key[0] === "tasksMy").data[0].progress.ad_count, 3);
    // Defensive warm-start sanitation if a stale client supplies a legacy grant.
    stored.entries.find(entry => entry.key[0] === "tasksMy").data = data;
    target.set(name, JSON.stringify(stored));
  }
  client.clear();
  const {client: restored} = configured(sourceRuntime({storage, session}));
  assert.equal(restored.getQueryData(taskKey)[0].progress.ad_count, 3);
  assert.equal(restored.getQueryData(taskKey)[0].progress.website_visit, undefined);
  restored.clear();
});
