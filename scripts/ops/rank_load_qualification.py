"""Isolated synthetic rank benchmark. Never connects to application databases."""
import json
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "backend/app/crud/temporal_energy_projection.py").read_text()
CONTAINER = "efhc-rank-bench"
OUT = ROOT / "rank-load-results.json"
RESULTS = []
AS_OF = "TIMESTAMPTZ '2026-12-16 12:00:00+00'"

def command(args, input=None):
    return subprocess.run(args, input=input, text=True, check=True,
                          capture_output=True).stdout.strip()

def sql(s):
    return command(["docker","exec","-i",CONTAINER,"psql","-X","-q","-A","-t",
                    "-v","ON_ERROR_STOP=1","-U","postgres","-d","postgres"],s)

def cpu():
    raw = command(["docker","exec",CONTAINER,"cat","/sys/fs/cgroup/cpu.stat"])
    return int(dict(x.split() for x in raw.splitlines())["usage_usec"])

def fragment(name, prefix=""):
    pattern = r"^" + re.escape(name) + r" = " + prefix + r'"""(.*?)"""'
    return re.search(pattern,SOURCE,re.M|re.S).group(1)

def fill(s):
    return s.replace(":as_of",AS_OF).replace(":base_units","692").replace(":vip_units","741")

def ctes(optimized=False):
    t = fragment("_TEMPORAL_SETTLEMENT_CTES").replace(
        "FROM efhc_core.users WHERE global_id=ANY(CAST(:global_ids AS bigint[]))",
        "FROM efhc_core.users WHERE COALESCE(is_active,true) AND COALESCE(meta->>'temporal_energy_enabled','false')='true'")
    p = fragment("_PROJECTION_CTES")
    if optimized:
        t = t.replace("SELECT p.*,u.temporal_enabled,",
            "SELECT p.id,p.global_id,p.is_active,p.is_archived,p.activated_at,p.expires_at,p.archived_at,p.last_generated_at,p.generated_kwh,u.temporal_enabled,")
        p = p.replace("projection_durations AS (",
            "vip_owners AS MATERIALIZED (SELECT DISTINCT global_id FROM efhc_core.vip_periods), projection_durations AS MATERIALIZED (")
        p = p.replace("           COALESCE((\n               SELECT v.prefix_us",
                      "           CASE WHEN vo.global_id IS NULL THEN 0 ELSE COALESCE((\n               SELECT v.prefix_us",1)
        p = p.replace("),0) AS vip_us\n    FROM projection_input p",
                      "),0) END AS vip_us\n    FROM projection_input p LEFT JOIN vip_owners vo USING(global_id)")
    return fill(fragment("_RANK_SCORE_CTES","f").replace("{_RANK_TEMPORAL_CTES}",t).replace("{_PROJECTION_CTES}",p))

def read(optimized=False):
    return "WITH "+ctes(optimized)+" SELECT r.global_id,r.rank_position,r.score FROM ranked r,guard g WHERE g.valid"

def write(optimized=False, full=False):
    s = SOURCE.split('_RANK_WRITE_SQL = text(f"""',1)[1].split('"""',1)[0]
    s = fill(s.replace("{_RANK_SCORE_CTES}",ctes(optimized)))
    if full:
        s = s.replace("AND u.rank_position IS DISTINCT FROM r.rank_position","")
    return s

def measure(n, label, statement, expected_rows=None):
    before=cpu()
    start=time.monotonic()
    raw=sql("EXPLAIN (ANALYZE,BUFFERS,WAL,FORMAT JSON,TIMING OFF) "+statement)
    wall=time.monotonic()-start
    used=cpu()-before
    plan=json.loads(raw)[0]
    node=plan["Plan"]
    row={"users":n,"case":label,"sql_ms":plan["Execution Time"],
         "wall_seconds":round(wall,6),"cpu_seconds":round(used/1e6,6),
         "two_cpu_util_pct":round(used/1e6/(2*wall)*100,2),
         "shared_hit":node.get("Shared Hit Blocks",0),
         "shared_read":node.get("Shared Read Blocks",0),
         "shared_dirtied":node.get("Shared Dirtied Blocks",0),
         "temp_written":node.get("Temp Written Blocks",0),
         "wal_bytes":node.get("WAL Bytes",0),"wal_records":node.get("WAL Records",0)}
    def rows_written(p):
        return sum([p.get("Actual Rows",0) if p.get("Node Type")=="ModifyTable" else 0]+[rows_written(x) for x in p.get("Plans",[])])
    row["changed_rows"]=rows_written(node)
    if expected_rows is not None and row["changed_rows"] != expected_rows:
        raise AssertionError(row)
    RESULTS.append(row)
    OUT.write_text(json.dumps(RESULTS,indent=2)+"\n")
    print("RANK_BENCH "+json.dumps(row),flush=True)

def seed(n):
    sql(f"""
    DROP SCHEMA IF EXISTS efhc_core CASCADE;
    CREATE SCHEMA efhc_core;
    CREATE TABLE efhc_core.users (
      global_id bigint PRIMARY KEY, total_generated_kwh numeric(30,8) NOT NULL,
      exchanged_kwh_total numeric(30,8) NOT NULL DEFAULT 0,
      is_active boolean NOT NULL DEFAULT true, meta jsonb NOT NULL,
      rank_position bigint,rank_calculated_at timestamptz);
    CREATE INDEX ON efhc_core.users(rank_position);
    CREATE INDEX ON efhc_core.users(rank_calculated_at);
    CREATE TABLE efhc_core.panels (
      id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,global_id bigint NOT NULL,
      is_active boolean NOT NULL,is_archived boolean NOT NULL,
      activated_at timestamptz NOT NULL,expires_at timestamptz NOT NULL,
      archived_at timestamptz,last_generated_at timestamptz NOT NULL,
      generated_kwh numeric(30,8) NOT NULL,meta jsonb);
    CREATE INDEX ON efhc_core.panels(global_id);
    CREATE TABLE efhc_core.vip_periods (
      global_id bigint NOT NULL,vip_from timestamptz NOT NULL,
      vip_until timestamptz NOT NULL,prefix_us bigint NOT NULL,
      PRIMARY KEY(global_id,vip_from));
    INSERT INTO efhc_core.panels(global_id,is_active,is_archived,activated_at,
      expires_at,archived_at,last_generated_at,generated_kwh,meta)
      SELECT g, a, NOT a,
        {AS_OF} - CASE WHEN a THEN interval '10 days' ELSE interval '190 days' END,
        {AS_OF} + CASE WHEN a THEN interval '170 days' ELSE interval '-10 days' END,
        CASE WHEN a THEN NULL ELSE {AS_OF}-interval '10 days' END,
        {AS_OF} - CASE WHEN a THEN interval '1 day' ELSE interval '10 days' END,
        trunc((g%1000000)::numeric/1000 + p*0.12345678,8),
        jsonb_build_object('synthetic',true,'padding',repeat('x',160))
      FROM generate_series(1,{n}) g
      CROSS JOIN LATERAL generate_series(1,CASE WHEN g%10<3 THEN 3 ELSE 2 END) p
      CROSS JOIN LATERAL (SELECT p=1 OR (p=2 AND g%2=0) AS a) active;
    INSERT INTO efhc_core.users(global_id,total_generated_kwh,meta)
      SELECT global_id,sum(generated_kwh),jsonb_build_object('temporal_energy_enabled',true)
      FROM efhc_core.panels GROUP BY global_id;
    INSERT INTO efhc_core.vip_periods
      SELECT g,{AS_OF}-interval '24 hours'+i*interval '6 hours',
        {AS_OF}-interval '24 hours'+i*interval '6 hours'+interval '2 hours',
        i*7200000000::bigint
      FROM generate_series(1,{n}) g CROSS JOIN generate_series(0,2) i
      WHERE g%10=0;
    ANALYZE efhc_core.users; ANALYZE efhc_core.panels; ANALYZE efhc_core.vip_periods;
    """)
    count=sql("SELECT count(*) FROM efhc_core.users")
    if int(count)!=n: raise AssertionError(count)
    print("RANK_DATASET",n,sql("SELECT count(*) FROM efhc_core.panels"),sql("SELECT count(*) FROM efhc_core.vip_periods"),flush=True)

def run(n):
    seed(n)
    for label,opt in [("current_read",False),("optimized_read",True)]:
        for _ in range(3): measure(n,label,read(opt))
    diff=sql("WITH a AS MATERIALIZED ("+read()+"), b AS MATERIALIZED ("+read(True)+
             ") SELECT count(*) FROM ((SELECT * FROM a EXCEPT ALL SELECT * FROM b) UNION ALL (SELECT * FROM b EXCEPT ALL SELECT * FROM a)) d")
    if int(diff)!=0: raise AssertionError("optimized results differ "+diff)
    print("RANK_EQUIVALENCE",n,diff,flush=True)
    measure(n,"current_initial_write",write(),n)
    measure(n,"current_unchanged",write(),0)
    measure(n,"optimized_unchanged",write(True),0)
    for divisor in [100,10]:
        sql(f"UPDATE efhc_core.users SET rank_position=rank_position+{n}+1 WHERE global_id%{divisor}=0;")
        measure(n,f"optimized_changed_{100//divisor}pct",write(True),n//divisor)
    measure(n,"optimized_full_rewrite",write(True,True),n)

if __name__=="__main__":
    print("RANK_DB",sql("SHOW server_version"),flush=True)
    print("RANK_CPU_LIMIT",command(["docker","exec",CONTAINER,"cat","/sys/fs/cgroup/cpu.max"]),flush=True)
    print("RANK_MEMORY_LIMIT",command(["docker","exec",CONTAINER,"cat","/sys/fs/cgroup/memory.max"]),flush=True)
    for n in [16000,100000,1000000]:
        run(n)
    print("RANK_LOAD_PASS",flush=True)
