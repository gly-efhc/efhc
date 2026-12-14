import test from "node:test";
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {sourceRuntime} from "../helpers/source-runtime.mjs";

const require=createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("../../../frontend/package.json",import.meta.url));
const rq=require("@tanstack/react-query");
const OWNER="0000000088";

test("Active panel summary and owner snapshot each issue exactly one post-commit read; inactive lists do not read", async()=>{
 const client=new rq.QueryClient({defaultOptions:{queries:{retry:0,gcTime:Infinity,staleTime:60_000}}});
 const snapshotKey=["syncSnapshot",OWNER],summaryKey=["panels",OWNER,"summary"],listKey=["panels",OWNER,"list","archive","oldest"];
 const old={profile:{global_id:OWNER,main_balance:"517.18000000"}};
 const fresh={profile:{global_id:OWNER,main_balance:"417.18000000"}};
 const calls={snapshot:0,summary:0,archive:0};
 client.setQueryData(snapshotKey,old);
 client.setQueryData(summaryKey,{active_count:1});
 await client.prefetchQuery({queryKey:listKey,queryFn:async()=>{calls.archive++;return {items:[]}}});
 calls.archive=0;
 const observers=[
  new rq.QueryObserver(client,{queryKey:snapshotKey,queryFn:async()=>{calls.snapshot++;return fresh}}),
  new rq.QueryObserver(client,{queryKey:summaryKey,queryFn:async()=>{calls.summary++;return {active_count:2}}}),
 ];
 const stop=observers.map(o=>o.subscribe(()=>{}));
 try {
  const h=sourceRuntime({overrides:{
   "@tanstack/react-query": {...rq,useMutation:cfg=>cfg,useQueryClient:()=>client},
   "../auth/AuthSessionProvider":{useAuthOwnerGlobalId:()=>OWNER},
   "../services/panels.service":{activatePanel:()=>{throw Error("no payment replay")}},
   "../services/snapshot.service":{fetchSyncSnapshot:async()=>{calls.snapshot++;return fresh}},
  }});
  await h.load("queries/usePanels.ts").usePanelActivation().onSuccess();
  assert.deepEqual(calls,{snapshot:1,summary:1,archive:0});
  assert.equal(client.getQueryData(snapshotKey).profile.main_balance,"417.18000000");
  assert.equal(client.getQueryData(summaryKey).active_count,2);
  assert.equal(client.getQueryState(listKey).isInvalidated,true);
 } finally {stop.forEach(fn=>fn());client.clear();}
});
