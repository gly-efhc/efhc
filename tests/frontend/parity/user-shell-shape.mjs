import assert from "node:assert/strict";
import {readFileSync} from "node:fs";

const palette = JSON.parse(readFileSync(new URL(
  "../../../frontend/src/design-system/color-theme-registry.json", import.meta.url
))).themes;

async function readShell() {
  await document.fonts.ready;
  const nodes = [".efhc-header-divider", ".efhc-game-header", ".efhc-game-header_balance",
    ".efhc-header-action", "#efhc-main-content", ".efhc-game-nav", ".efhc-game-nav_grid",
    ".efhc-game-nav_item[data-active=true]", ".efhc-interface-customization-button"]
    .map(selector => {
      const node = document.querySelector(selector);
      if (!node || !node.offsetWidth) throw new Error("Missing shell part " + selector);
      return node;
    });
  await Promise.allSettled(nodes.flatMap(node => node.getAnimations())
    .filter(animation => animation instanceof CSSTransition).map(animation => animation.finished));
  const shape = (node, pseudo = null) => {
    const s = getComputedStyle(node, pseudo);
    const structure = value => value.replace(/(?:rgba?|color|oklab|oklch)\([^)]*\)/g, "ink");
    return [s.width, s.height, s.padding, s.margin, s.gap, s.fontFamily, s.fontSize, s.fontWeight,
      s.lineHeight, s.letterSpacing, s.borderWidth, s.borderRadius, s.backdropFilter, structure(s.boxShadow),
      structure(s.backgroundImage), structure(s.textShadow)];
  };
  const nav = nodes[7];
  return {
    accent: getComputedStyle(nodes[1]).getPropertyValue("--efhc-ct-accent").trim().toUpperCase(),
    hs: nodes[1].dataset.hs, bn: nodes[6].dataset.bn,
    parts: [...nodes.map(node => shape(node)), shape(nav, "::before"), shape(nav, "::after")],
  };
}

export async function verifyUserShellShape({browser, base, settingsKey}) {
  assert.equal(palette.length, 10);
  for (const width of [320, 390]) {
    const context = await browser.newContext({viewport: {width, height: 844}, serviceWorkers: "block"});
    try {
      await context.route("**/*", r => new URL(r.request().url()).origin === new URL(base).origin
        ? r.continue() : r.abort());
      const selections = {HS:"HS-02", BN:"BN-04", PH:"PH-05", PT:"PT-05", FQ:"FQ-04"};
      await context.addInitScript(({settingsKey, selections}) => {
        const prefs = JSON.stringify({interface_settings_version:4, rank_catalog_revision:2,
          lang:"ru", color_theme_id:"CT-03", music_enabled:false,
          interface_variants:{...selections, TG:"TG-04", RG:"RG-13"}});
        for (const key of [settingsKey, "EFHC_DEVICE_VIEW_PREFERENCES"]) {
          if (!localStorage.getItem(key)) localStorage.setItem(key, prefs);
        }
      }, {settingsKey, selections});
      const page = await context.newPage();
      const ready = async ct => {
        await page.waitForFunction(value => document.documentElement.dataset.colorThemeId === value, ct);
        await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:"hidden"});
        await page.locator('[data-tg="TG-01"]').first().waitFor({state:"visible"});
      };
      await page.goto(base + "tasks/", {waitUntil:"domcontentloaded"});
      await ready("CT-03");
      await page.mouse.move(12,12);
      const edit = page.locator(".efhc-interface-customization-button");
      await edit.click();
      const color = page.locator('[data-color-theme-control="true"]');
      let reference;
      for (const theme of [...palette.slice(2), ...palette.slice(0,2)]) {
        if (reference) await color.click();
        await ready(theme.id);
        const {hs,bn,accent,parts} = await page.evaluate(readShell);
        assert.deepEqual([hs,bn,accent], ["HS-06","BN-10",theme.accent.toUpperCase()]);
        reference ??= parts;
        assert.deepEqual(parts, reference, width + "px shell " + theme.id);
      }
      await edit.click();
      await page.waitForFunction(() =>
        JSON.parse(localStorage.getItem("EFHC_DEVICE_VIEW_PREFERENCES"))?.color_theme_id === "CT-02");
      await page.reload({waitUntil:"domcontentloaded"});
      await ready("CT-02");
      const saved = await page.evaluate(() =>
        JSON.parse(localStorage.getItem("EFHC_DEVICE_VIEW_PREFERENCES")).interface_variants);
      for (const [group,id] of Object.entries({...selections,TG:"TG-01",RG:"RG-01"})) {
        assert.equal(saved[group],id,width + "px persisted " + group);
      }
      const {hs,bn} = await page.evaluate(readShell);
      assert.deepEqual([hs,bn],["HS-06","BN-10"]);
      await page.goto(base + "withdraw/", {waitUntil:"domcontentloaded"});
      await page.locator('[data-withdraw-action="connect-wallet"]').waitFor({state:"visible"});
      await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:"hidden"});
      await edit.click();
      const fills = [new Set(),new Set()];
      for (const theme of [...palette.slice(1),palette[0]]) {
        await page.waitForFunction(ct => document.documentElement.dataset.colorThemeId === ct, theme.id);
        const actions = await page.evaluate(async () => {
          const buttons = ["connect-wallet","create"].map(action =>
            document.querySelector('[data-withdraw-action="' + action + '"]'));
          for (const button of buttons) button.getBoundingClientRect();
          await Promise.allSettled(buttons.flatMap(button => button.getAnimations())
            .filter(animation => animation instanceof CSSTransition).map(animation => animation.finished));
          return buttons.map(button => {
            const style = getComputedStyle(button);
            return [button.disabled, style.borderTopColor, style.backgroundColor];
          });
        });
        const rgb = [1,3,5].map(i => parseInt(theme.accent.slice(i,i+2),16)).join(", ");
        for (const [i,[disabled,border,fill]] of actions.entries()) {
          assert.equal(disabled,i === 1,theme.id + " guest action state");
          assert.equal(border,`rgba(${rgb}, ${i === 1 ? 0.1 : 0.18})`,theme.id + " action edge");
          fills[i].add(fill);
        }
        await color.click();
      }
      for (const colors of fills) assert.equal(colors.size,10,width + "px Withdraw action fills");
    } finally {
      await context.close();
    }
  }
}
