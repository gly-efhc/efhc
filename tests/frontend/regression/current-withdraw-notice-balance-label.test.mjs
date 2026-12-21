import assert from "node:assert/strict";
import {readdirSync,readFileSync} from "node:fs";
import test from "node:test";

test("withdrawal receipt refers to the actual Balance tab in every locale",()=>{
  const dir=new URL("../../../frontend/public/locale/",import.meta.url);
  const names=readdirSync(dir).filter(x=>x.endsWith(".json"));
  for(const name of names){
    const catalog=JSON.parse(readFileSync(new URL(name,dir),"utf8"));
    const receipt=catalog["withdraw.request_accepted"];
    assert.ok(receipt&&catalog["profile.section_history_tab"]&&receipt.includes(catalog["profile.section_history_tab"]),name);
  }
  const br=JSON.parse(readFileSync(new URL("../../../frontend/src/lib/portuguese-brazil.json",import.meta.url),"utf8"));
  assert.ok(br["withdraw.request_accepted"].includes(br["profile.section_history_tab"]||"Saldo"));
});
