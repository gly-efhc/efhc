import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const catalog = JSON.parse(readFileSync(new URL("../../../frontend/src/design-system/color-theme-registry.json", import.meta.url), "utf8")).themes;
const routeSource = readFileSync(new URL("../../../frontend/src/lib/themePageRegistry.ts", import.meta.url), "utf8");
const routeList = routeSource.match(/export const GLOBAL_THEME_PAGE_PATHS = Object\.freeze\(\[([\s\S]*?)\]\s+as const\)/)?.[1];
assert.ok(routeList, "Missing source USER route registry");
const routes = [...routeList.matchAll(/"([^"]+)"/g)].map((item) => item[1])
  .filter((path) => !["/shop", "/browser-shop", "/404", "/500", "/_error"].includes(path));
const roles = [
  "canvas", "page", "chrome", "chrome-inset", "hero", "card", "inset",
  "active", "accent", "accent-soft", "accent-strong", "border",
  "border-strong", "text", "text-muted", "shadow", "glow", "focus",
];
// The frozen USER shell uses the active violet accent for glow after Theme03's
// historical vector is loaded. Compare with the accepted rendered Theme03,
// not the pre-shell JSON token; preserve the protected Theme03 appearance.
const theme03Roles = JSON.parse(readFileSync(new URL("../../../frontend/src/design-system/theme03-chroma.json", import.meta.url), "utf8")).roles;
const theme03Expected = Object.fromEntries(
  ["accent", "accentStrong", "glow", "focus", "text", "textMuted", "border", "borderStrong"]
    .map(key => [key, key === "glow" ? theme03Roles.accent : theme03Roles[key]]),
);
const neutralRoles = ["text", "text-muted", "shadow"];
const surfaceRoles = {canvas:[0,100],page:[5,98],chrome:[6,100],"chrome-inset":[10,66],hero:[8,98],card:[9,86],inset:[5,96]};
const layoutSelectors = [
  ".efhc-game-header", ".efhc-game-header_profile", ".efhc-game-header_balance",
  ".efhc-game-nav", ".efhc-game-nav_grid", ".efhc-game-hero",
  ".efhc-card", ".efhc-panel-tile", ".efhc-task-card", ".efhc-energy-stage",
  ".efhc-exchange-panel", ".efhc-exchange-shell [data-exchange-submit-action=\"true\"]",
  ".efhc-exchange-shell .efhc-exchange-withdraw-button", ".efhc-hub-choice", ".efhc-faq-shell",
  ".efhc-profile-page", ".efhc-referrals-shell", ".efhc-ranks-shell",
  ".efhc-withdraw-shell",
].join(",");

export async function verifyColorThemePages(page, { base, artifacts }) {
  assert.equal(catalog.length, 10, "All ten color themes are required");
  const tasksSource = readFileSync(new URL("../../../frontend/src/pages/tasks.tsx", import.meta.url), "utf8");
  assert.match(tasksSource,/disabled=\{!enabled \|\| busyCode === item.code\}/);
  assert.match(tasksSource,/data-task-loading=\{adTask && busyCode === item.code \? "true" : undefined\}/);
  assert.deepEqual(routes, ["/", "/app", "/panels", "/panels/portfolio", "/exchange", "/tasks", "/referrals", "/referrals/my", "/ranks", "/hub", "/web-profile", "/faq", "/withdraw"], "all OWNER-retained USER routes must be covered");
  const outcomes = [];
  const failures = [];
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    for (const route of routes) {
      const url = new URL(route.replace(/^\//, "") + (route === "/" ? "" : "/"), base).toString();
      await page.goto(url, { waitUntil: "domcontentloaded", timeout: 25000 });
      await page.locator('.efhc-independent-shell[data-interface-app-mode="user"]').first()
        .waitFor({ state: "attached", timeout: 12000 });
      const result = await page.evaluate(({ palette, roleNames, neutral, backings, selectors, expectedTheme03, pageRoute }) => {
        const root = document.documentElement;
        const shell = document.querySelector('.efhc-independent-shell[data-interface-app-mode="user"]');
        if (!shell) throw new Error("USER shell not mounted");
        const previous = [root, shell].map(node => ({
          node, color: node.getAttribute("data-color-theme-id"),
          legacy: node.getAttribute("data-global-theme-id"),
        }));
        const sample = [...shell.querySelectorAll(selectors)]
          .filter(node => {
            const rect = node.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
          }).slice(0, 80);
        let expectedMaterial = null;
        let expectedRects = null;
        let expectedGeometry = null;
        const matrix = [];
        const mismatches = [];
        // A style-only probe permits verification of history card materials even
        // when the TEST API correctly returns no real balance movements.
        const historyHost = pageRoute === "/withdraw"
          ? shell.querySelector(".efhc-withdraw-shell")
          : null;
        const historyProbe = historyHost ? document.createElement("div") : null;
        if (historyProbe) {
          historyProbe.className = "efhc-withdraw-history-row";
          historyProbe.setAttribute("data-withdraw-history-balance-type-label", "semantic");
          historyProbe.setAttribute("aria-hidden", "true");
          historyHost.appendChild(historyProbe);
        }
        // Style-only ad action probe uses the mounted Tasks host and exact
        // Button classes; no provider, reward or click is invoked.
        const taskHost = pageRoute === "/tasks" ? shell.querySelector(".efhc-tasks-shell[data-tg]") : null;
        const adProbe = taskHost ? document.createElement("article") : null;
        const adButton = adProbe ? document.createElement("button") : null;
        if (adProbe && adButton) {
          adProbe.className = "efhc-task-card is-ad is-ready";
          adProbe.setAttribute("data-task-card","earning");
          adProbe.setAttribute("aria-hidden","true");
          adProbe.style.cssText = "position:absolute;visibility:hidden;pointer-events:none";
          const row = document.createElement("div");
          row.className = "efhc-task-card_bottom";
          row.setAttribute("data-task-action-row","primary");
          adButton.className = "inline-flex items-center justify-center rounded-2xl px-4 py-2 border text-sm font-semibold disabled:opacity-50 disabled:cursor-not-allowed transition active:scale-[0.99] efhc-btn-primary";
          adButton.type = "button";
          adButton.setAttribute("data-task-action","watch-ad");
          adButton.textContent = "Ad action";
          row.appendChild(adButton); adProbe.appendChild(row); taskHost.appendChild(adProbe);
        }
        const expectedRGB = hex => "rgb(" + [1,3,5].map(i => parseInt(hex.slice(i, i + 2),16)).join(", ") + ")";
        // Disable transitions for diagnostic computed-style probes only.
        // Production UI and Theme03 styles are unchanged.
        const motionProbe = document.createElement("style");
        motionProbe.textContent = `
          .efhc-independent-shell.efhc-frontend-shell,
          .efhc-tasks-shell [data-task-action="watch-ad"],
          .efhc-withdraw-shell [data-withdraw-action="connect-wallet"],
          .efhc-withdraw-shell .efhc-withdraw-history-row,
          .efhc-exchange-shell :is([data-exchange-submit-action="true"],.efhc-exchange-withdraw-button) {
            transition-property:none!important;
            transition-duration:0s!important;
          }`;
        document.head.appendChild(motionProbe);
        try {
          for (const entry of palette) {
            for (const node of [root, shell]) {
              node.setAttribute("data-color-theme-id", entry.id);
              node.setAttribute("data-global-theme-id", entry.id.slice(3));
            }
            const style = getComputedStyle(shell);
            const get = name => style.getPropertyValue(name).trim().replace(/\s+/g, "");
            const material = Object.fromEntries(neutral.map(name => [name, get("--efhc-color-" + name)]));
            const values = Object.fromEntries(roleNames.map(name => [name, get("--efhc-color-" + name)]));
            for (const [name, value] of Object.entries(values)) {
              if (!value) throw new Error("Unresolved role " + name + " / " + entry.id);
            }
            if (entry.id === "CT-03") {
              for (const [key, expected] of Object.entries(expectedTheme03)) {
                const role = key.replace(/[A-Z]/g, c => "-" + c.toLowerCase());
                const actual = get("--efhc-color-" + role).toLowerCase();
                const value = expected.toLowerCase().replace(/\s+/g, "");
                if (actual !== value) {
                  throw new Error("Theme03 qualified role differs at " + key + ": " + actual + " expected " + value);
                }
              }
            }
            if (get("--efhc-ct-accent").toLowerCase() !== entry.accent.toLowerCase()) {
              throw new Error("Wrong active accent " + entry.id + ": " + get("--efhc-ct-accent"));
            }
            const accentRGB = expectedRGB(entry.accent);
            const borders = [[shell, ".20", "USER shell"]];
            if (pageRoute === "/withdraw") {
              const connect = shell.querySelector('[data-withdraw-action="connect-wallet"]');
              if (!connect) throw new Error("Missing real guest Withdraw wallet connection action");
              borders.push([connect, ".18", "Withdraw connect-wallet action"]);
            }
            for (const [node, alpha, label] of borders) {
              const reference = document.createElement("span");
              reference.style.cssText="position:absolute;visibility:hidden;border:1px solid rgba(var(--efhc-ct-accent-rgb),"+alpha+")";
              shell.append(reference);
              try {
                const expected=getComputedStyle(reference), actual=getComputedStyle(node);
                if (actual.borderTopWidth !== "1px" || actual.borderTopColor !== expected.borderTopColor) {
                  throw new Error(label+" has non-theme border in "+entry.id+" "+actual.borderTopColor+" expected "+expected.borderTopColor);
                }
              } finally { reference.remove(); }
            }
            if (pageRoute === "/tasks") {
              if (!adProbe || !adButton) throw new Error("Missing actual Tasks shell for ad material probe");
              const reference = document.createElement("span");
              reference.style.cssText="position:absolute;visibility:hidden;border:1px solid rgba(var(--efhc-ct-accent-rgb),.24);color:var(--efhc-color-text,#f8fafc)";
              taskHost.appendChild(reference);
              try {
                for (const state of ["ready","loading"]) {
                  const loading = state === "loading";
                  adButton.disabled = loading;
                  adButton.classList.toggle("opacity-50",loading);
                  adButton.classList.toggle("pointer-events-none",loading);
                  if (loading) adButton.setAttribute("data-task-loading","true");
                  else adButton.removeAttribute("data-task-loading");
                  reference.style.borderColor = "rgba(var(--efhc-ct-accent-rgb),"+(loading?".13":".24")+")";
                  const actual = getComputedStyle(adButton);
                  const expected = getComputedStyle(reference);
                  if (actual.borderTopColor !== expected.borderTopColor || actual.borderTopWidth !== "1px" ||
                      actual.opacity !== "1" || getComputedStyle(adProbe).opacity !== "1" ||
                      (loading && actual.color !== expected.color) || adButton.disabled !== loading) {
                    throw new Error("Ad action "+state+" "+entry.id+" border="+actual.borderTopColor+
                      " expected="+expected.borderTopColor+" opacity="+actual.opacity+
                      " parent opacity="+getComputedStyle(adProbe).opacity+" ink="+actual.color);
                  }
                }
              } finally { reference.remove(); }
            }
            if (pageRoute === "/exchange") {
              // The reference is painted by the exact Theme03 CTA declarations;
              // compare actual resolved material, not just a class name.
              const host = shell.querySelector(".efhc-exchange-shell");
              if (!host) throw new Error("Missing Exchange USER shell");
              const reference = document.createElement("span");
              reference.setAttribute("aria-hidden", "true");
              reference.style.cssText = "position:absolute;visibility:hidden;pointer-events:none;border:1px solid var(--efhc-color-border-strong);background:color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%);color:var(--efhc-color-accent);box-shadow:inset 0 1px 0 color-mix(in srgb,var(--efhc-color-text) 5%,transparent),0 0 12px color-mix(in srgb,var(--efhc-color-glow) 10%,transparent)";
              host.appendChild(reference);
              try {
                const expected = getComputedStyle(reference);
                const properties = ["borderTopColor","backgroundColor","backgroundImage","color","boxShadow"];
                for (const selector of [
                  '[data-exchange-submit-action="true"]',
                  '.efhc-exchange-withdraw-button',
                ]) {
                  const node = shell.querySelector(".efhc-exchange-shell " + selector);
                  if (!node || !node.classList.contains("efhc-theme03-cta")) {
                    throw new Error("Exchange action lost its accepted Theme03 owner: " + selector);
                  }
                  // Protected Theme03 keeps its previously accepted rendering.
                  // The nine other CTs must implement the same material semantics
                  // while preserving the canonical neutral disabled state.
                  if (entry.id !== "CT-03" && !node.matches(":disabled")) {
                    const actual = getComputedStyle(node);
                    for (const property of properties) {
                      if (actual[property] !== expected[property]) {
                        throw new Error("Exchange CTA material mismatch " + entry.id + " " + selector +
                          " " + property + ": " + actual[property] + " expected " + expected[property]);
                      }
                    }
                  }
                }
              } finally {
                reference.remove();
              }
            }
            if (pageRoute === "/referrals") {
              const headings = shell.querySelectorAll('.efhc-referrals-shell [data-referrals-achievements="visible"] .efhc-referral-level-heading, .efhc-referrals-shell [data-referrals-achievements="visible"] .efhc-referral-level-heading > .efhc-referral-card-title');
              if (headings.length !== 2) throw new Error("Missing achievement heading surfaces");
              for (const heading of headings) {
                const appearance = getComputedStyle(heading);
                if (!["transparent", "rgba(0, 0, 0, 0)"].includes(appearance.backgroundColor) || appearance.backgroundImage !== "none") {
                  throw new Error("Achievement label still has a backing in " + entry.id + ": " + appearance.backgroundColor + " / " + appearance.backgroundImage);
                }
              }
            }
            if (pageRoute === "/withdraw") {
              if (!historyProbe) throw new Error("Missing withdraw history style boundary");
              const appearance = getComputedStyle(historyProbe);
              if (appearance.borderTopColor !== accentRGB || appearance.backgroundColor === "rgba(0, 0, 0, 0)") {
                throw new Error("Withdraw history row ignores " + entry.id + ": " + appearance.borderTopColor + " / " + appearance.backgroundColor);
              }
            }
            const probe = document.createElement("span");
            document.body.append(probe);
            const samplePaint = css => {
              probe.style.setProperty("background-color", css, "important");
              if (!probe.style.backgroundColor) throw new Error("Unresolved surface "+css);
              return getComputedStyle(probe).backgroundColor;
            };
            try {
              for (const [name,[strength,alpha]] of Object.entries(backings)) {
                const base = "color-mix(in srgb,#0b0b0b "+(100-strength)+"%,"+entry.accent+" "+strength+"%)";
                const wanted = samplePaint(name==="canvas"?"rgba(7,10,18,.98)":alpha===100?base:"color-mix(in srgb,"+base+" "+alpha+"%,transparent)");
                const actual = samplePaint(values[name]);
                if (actual !== wanted) throw new Error("Incorrect decorative backing " + entry.id + "/" + name + ": "+actual+" / "+wanted);
              }
            } finally { probe.remove(); }
            if (!expectedMaterial) expectedMaterial = material;
            else for (const name of neutral) {
              if (material[name] !== expectedMaterial[name]) {
                throw new Error("Material role mismatch " + entry.id + "/" + name);
              }
            }
            if (get("--efhc-route-surface") !== values.page ||
                get("--efhc-route-surface-raised") !== values.hero) {
              throw new Error("Legacy route material overrides shared reference in " + entry.id);
            }
            const rects = sample.map(el => {
              const r = el.getBoundingClientRect();
              return [Math.round(r.width * 10) / 10, Math.round(r.height * 10) / 10];
            });
            const geometryProperties = [
              "borderTopWidth", "borderRightWidth", "borderBottomWidth", "borderLeftWidth",
              "borderTopLeftRadius", "borderTopRightRadius", "borderBottomRightRadius", "borderBottomLeftRadius",
              "fontSize", "lineHeight", "fontWeight", "paddingTop", "paddingRight",
              "paddingBottom", "paddingLeft", "columnGap", "rowGap", "display",
              "gridTemplateColumns", "boxSizing",
            ];
            const geometry = sample.map(el => {
              const computed = getComputedStyle(el);
              return Object.fromEntries(geometryProperties.map(property => [property, computed[property]]));
            });
            if (!expectedGeometry) expectedGeometry = geometry;
            else geometry.forEach((current, index) => {
              const previous = expectedGeometry[index];
              for (const property of geometryProperties) {
                if (current[property] !== previous[property] && mismatches.length < 40) {
                  mismatches.push({
                    color: entry.id,
                    element: String(sample[index]?.className || sample[index]?.tagName),
                    property,
                    baseline: previous[property],
                    actual: current[property],
                  });
                }
              }
            });
            if (!expectedRects) expectedRects = rects;
            else rects.forEach(([w, h], index) => {
              const [baseW, baseH] = expectedRects[index];
              if (Math.abs(w - baseW) > 1 || Math.abs(h - baseH) > 1) {
                if (mismatches.length < 40) mismatches.push({
                  color: entry.id,
                  element: String(sample[index]?.className || sample[index]?.tagName),
                  baseline: [baseW, baseH],
                  actual: [w, h],
                });
              }
            });
            matrix.push({ theme: entry.id, roles: roleNames.length, measuredElements: sample.length });
          }
        } finally {
          motionProbe.remove();
          historyProbe?.remove();
          adProbe?.remove();
          for (const {node,color,legacy} of previous) {
            if (color === null) node.removeAttribute("data-color-theme-id");
            else node.setAttribute("data-color-theme-id", color);
            if (legacy === null) node.removeAttribute("data-global-theme-id");
            else node.setAttribute("data-global-theme-id", legacy);
          }
        }
        return { matrix, mismatches };
      }, { palette: catalog, roleNames: roles, neutral: neutralRoles, backings: surfaceRoles, selectors: layoutSelectors, expectedTheme03: theme03Expected, pageRoute: route });
      assert.equal(result.matrix.length, 10, "Missing theme on " + route + " at " + width);
      outcomes.push({ route, width, themes: result.matrix.length, measuredElements: result.matrix[0]?.measuredElements || 0 });
      for (const mismatch of result.mismatches) failures.push({ route, width, ...mismatch });
    }
  }
  if (artifacts) {
    const { writeFile } = await import("node:fs/promises");
    await writeFile(artifacts + "/color-theme-pages.json", JSON.stringify({ roles, outcomes, failures }, null, 2));
  }
  assert.equal(failures.length, 0, "Color-only geometry drift: " + JSON.stringify(failures.slice(0, 30)));
  return outcomes;
}
