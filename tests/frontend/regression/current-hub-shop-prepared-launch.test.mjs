import assert from "node:assert/strict";
import { test } from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";
const { createPreparedShopLauncher } = sourceRuntime().load("lib/portal/shopLauncher.ts");

function setup() {
  let now = 100000, scope = "owner:1";
  const calls = [], opened = [];
  const launcher = createPreparedShopLauncher({
    issue: () => new Promise((resolve, reject) => calls.push({ resolve, reject })),
    scope: () => scope, now: () => now, clock: () => now,
  });
  const key = (id, expires = now + 300000) => ({
    redirect_url: "https://shop.example/browser-shop#token=" + id,
    expires_at: new Date(expires).toISOString(),
  });
  return { launcher, calls, opened, key,
    advance: ms => { now += ms; },
    owner: next => { scope = next; },
    open: url => { opened.push(url); },
  };
}

test("HUB entry prepares once; signed Shop URL opens synchronously on the first tap", async () => {
  const f = setup();
  const p = f.launcher.prepare();
  const duplicate = f.launcher.prepare();
  assert.equal(f.calls.length, 1);
  f.advance(1400);
  f.calls[0].resolve(f.key("first"));
  await Promise.all([p, duplicate]);
  assert.equal(f.opened.length, 0);
  const result = f.launcher.launch(f.open, true);
  assert.deepEqual(f.opened, ["https://shop.example/browser-shop#token=first"]);
  assert.equal(await result, true);
  assert.equal(f.calls.length, 1);
});

test("Slow or expired grants cannot reopen automatically or cross native sessions", async () => {
  const f = setup();
  const first = f.launcher.launch(f.open, true);
  assert.equal(f.calls.length, 1);
  f.advance(1200);
  f.calls[0].resolve(f.key("slow"));
  assert.equal(await first, false);
  assert.equal(f.opened.length, 0);
  assert.equal(await f.launcher.launch(f.open, true), true);
  assert.deepEqual(f.opened, ["https://shop.example/browser-shop#token=slow"]);
  const next = f.launcher.prepare();
  f.calls[1].resolve(f.key("expiring", 107500));
  await next;
  f.advance(7000);
  const fresh = f.launcher.prepare();
  assert.equal(f.calls.length, 3);
  f.owner("owner:2");
  const replacement = f.launcher.prepare();
  assert.equal(f.calls.length, 4);
  f.calls[2].resolve(f.key("old-owner"));
  f.calls[3].resolve(f.key("new-owner"));
  await Promise.all([fresh, replacement]);
  assert.equal(await f.launcher.launch(f.open, true), true);
  assert.deepEqual(f.opened, ["https://shop.example/browser-shop#token=slow","https://shop.example/browser-shop#token=new-owner"]);
  f.owner(null);
  assert.equal(await f.launcher.prepare(), false);
  assert.equal(f.calls.length, 4);
});
