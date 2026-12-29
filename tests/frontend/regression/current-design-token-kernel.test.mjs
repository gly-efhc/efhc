import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
const css=readFileSync(new URL("../../../frontend/src/styles/globals.css",import.meta.url),"utf8");
const expected = {
  "bg": "#0a0a0f",
  "surface": "rgba(24, 24, 28, 0.72)",
  "surface-strong": "rgba(18, 18, 22, 0.92)",
  "card": "rgba(22, 22, 28, 0.70)",
  "gold": "#f4d27a",
  "gold-strong": "#e8c15f",
  "energy": "#ff8a1f",
  "dashboard-bg": "#07080d",
  "dashboard-surface": "rgba(15, 18, 28, 0.88)",
  "dashboard-panel": "rgba(22, 26, 39, 0.86)",
  "dashboard-border": "rgba(255, 255, 255, 0.10)",
  "dashboard-success": "#43d17a",
  "dashboard-warning": "#ffbd4a",
  "dashboard-danger": "#ff6370",
  "dashboard-info": "#72a7ff"
};

test("design kernel preserves the protected first layer and fifteen consumed base roles",()=>{
  assert.match(css,/^\s*(?:\/\*[\s\S]*?\*\/\s*)?@layer efhc-user-square-corners, reset, theme, tokens, base, components, contexts, utilities;\s*@import "tailwindcss";/);
  assert.doesNotMatch(css,/--color-efhc-[\w-]+\s*:/,"Measured unused Tailwind utility bridge must stay retired");
  assert.doesNotMatch(css,/--efhc-base-dashboard-accent\s*:/,"Unconsumed duplicate base accent must stay retired");
  assert.match(css,/--efhc-dash-accent:\s*var\(--gold\);/,"Existing semantic Dashboard accent remains on the gold role");
  const base=css.match(/@layer tokens\s*\{\s*:root\s*\{([\s\S]*?)\n\s*\}\s*\}/)?.[1];
  assert.ok(base,"Single fixed base token layer");
  for(const [name,value] of Object.entries(expected)){
    assert.ok(base.includes(`--efhc-base-${name}: ${value};`),name+" exact prior consumed role value");
  }
});

test("base button pilot retains the three prior paint sources and geometry",()=>{
  const variants={primary:["var(--tg-button)","var(--tg-button-text)","var(--tg-hint)"],secondary:["var(--tg-secondary-bg)","var(--tg-text)","var(--tg-hint)"],ghost:["transparent","var(--tg-text)","transparent"]};
  for(const [name,[fill,ink,rim]] of Object.entries(variants)){
    const block=css.match(new RegExp(`\\.efhc-btn-${name}\\s*\\{([^}]+)\\}`))?.[1];
    assert.ok(block,name);
    for(const line of [`--_efhc-button-fill: ${fill};`,`--_efhc-button-ink: ${ink};`,`--_efhc-button-rim: ${rim};`,"background: var(--_efhc-button-fill);","color: var(--_efhc-button-ink);","border: 1px solid var(--_efhc-button-rim);"])assert.ok(block.includes(line),name+": "+line);
    assert.doesNotMatch(block,/border-radius:|padding:|font-size:|height:|width:/);
  }
});

// Guard the two nontrivial deduplication boundaries without changing layout.
test("Profile active rim and mixed-panel media ranges keep their original scope",()=>{
  const read=name=>readFileSync(new URL("../../../frontend/src/"+name,import.meta.url),"utf8");
  const ordinary=read("styles/ordinary-actions.css");
  assert.match(ordinary,/#profilePage,\s*\[data-modal-surface="profile-settings"\]\s*\{\s*--efhc-ordinary-active-edge: \.68;\s*\}/);
  const rim="rgba(var(--efhc-ct-accent-rgb, 148, 163, 184), var(--efhc-ordinary-active-edge))";
  for(const [file,count] of [["components/profile/wallet-cards.module.css",1],["features/profile/profile-navigation.module.css",2]]){
    assert.equal(read(file).split(rim).length-1,count,file);
  }
  const panels=read("styles/panels-generation-breakdown.module.css");
  assert.match(panels,/@media \(max-width: 360px\), \(min-width: 361px\) and \(max-width: 420px\) \{/,"fractional 360–361 gap stays unchanged");
  assert.doesNotMatch(panels,/@media \(max-width: 420px\) \{/,"must not widen the original condition");
});
