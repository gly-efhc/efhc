import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
const read=p=>readFileSync(new URL(p,import.meta.url),"utf8");
const page=read("../../../frontend/src/pages/withdraw.tsx");
const filter=read("../../../frontend/src/components/WithdrawRequestFilter.tsx");
test("Withdraw filter retains OWNER-approved visible statuses and read-only query contract",()=>{
 assert.match(page,/const \[statusFilter, setStatusFilter\] = useState\("all"\)/);
 assert.match(page,/useWithdrawalsPage\(\{ statusFilter: "all" \}\)/);
 assert.match(page,/statusFilter === "all" \|\| item.status === statusFilter/);
 assert.match(page,/onChange=\{setStatusFilter\}/);
 for(const value of ["all","PENDING","PAID","REJECTED"]) assert.ok(page.includes('["'+value+'"'));
 assert.doesNotMatch(page,/\["CANCELED", t\("withdraw\.status_canceled"\)\]/);
 assert.match(page,/item\.status !== "CANCELED"/);
 assert.match(filter,/const \[open, setOpen\] = useState\(false\)/);
 assert.match(filter,/onChange\(value\);\s*setOpen\(false\)/);
 assert.match(filter,/aria-expanded=\{open\}/);assert.match(filter,/aria-pressed=\{selected === value\}/);
 assert.match(filter,/aria-hidden=\{!open\}/);assert.match(filter,/tabIndex=\{open \? 0 : -1\}/);
});

test("OWNER: no requests message is plain text with no nested card",()=>{
 assert.match(page,/<p className="text-sm font-normal" role="status" data-withdraw-empty-text="true">\{t\("withdraw.no_requests_yet"\)\}<\/p>/);
 assert.doesNotMatch(page,/<EmptyState[\s\S]*?withdraw.no_requests_yet/);
});
