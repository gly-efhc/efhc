import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const read = file => readFileSync(new URL("../../../frontend/src/" + file, import.meta.url), "utf8");

test("Shop order action opens the existing protected Admin VIP NFT screen", () => {
  const shop = read("pages/admin/shop.tsx");
  assert.match(shop, /<Button variant="secondary" href="\/admin\/vip-nft">Выдача NFT<\/Button>/);
  assert.doesNotMatch(shop, /setActiveTab\("nft"\)/);
  assert.match(read("pages/admin/vip-nft.tsx"), /AdminVipNftRequestsPanel/);
});
