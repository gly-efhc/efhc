"""Exact numbered RELEASE resource snapshot and stored TON health (read-only)."""
import json
import math
from datetime import datetime
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_next as series
from . import release_series_install as install
from . import release_ton_health_diagnose as ton

REMOTE=r'''
import time
from decimal import Decimal
from datetime import datetime,timezone
SERVICES=("db","backend","scheduler","frontend","proxy")
def bounded(path,limit=16384):
    with open(path,"r",encoding="ascii") as stream:
        data=stream.read(limit+1)
    if len(data)>limit:raise ValueError("proc bound")
    return data
def cpu_sample():
    fields=bounded("/proc/stat",131072).splitlines()[0].split()
    if fields[0]!="cpu" or len(fields)<9:raise ValueError("cpu fields")
    values=[int(v) for v in fields[1:9]]
    if any(v<0 for v in values):raise ValueError("cpu counters")
    return sum(values),values[3],values[4]
def cpu_delta(first,second):
    total,idle,wait=(b-a for a,b in zip(first,second))
    if total<=0 or idle<0 or wait<0 or idle+wait>total:
        raise ValueError("cpu delta")
    return {"busy_pct":round(100*(total-idle-wait)/total,2),
            "iowait_pct":round(100*wait/total,2)}
def host_snapshot():
    first=cpu_sample();started=time.monotonic()
    time.sleep(1.0)
    cpu=cpu_delta(first,cpu_sample())
    cpu["sample_seconds"]=round(time.monotonic()-started,3)
    mem={}
    for line in bounded("/proc/meminfo").splitlines():
        key,sep,value=line.partition(":")
        if key not in {"MemTotal","MemAvailable","SwapTotal","SwapFree"}:continue
        parts=value.split()
        if not sep or len(parts)!=2 or parts[1]!="kB":raise ValueError("meminfo")
        mem[key]=int(parts[0])*1024
    if set(mem)!={"MemTotal","MemAvailable","SwapTotal","SwapFree"}:
        raise ValueError("meminfo missing")
    load=[float(v) for v in bounded("/proc/loadavg",256).split()[:3]]
    uptime=float(bounded("/proc/uptime",256).split()[0])
    return {"cpu_count":os.cpu_count(),"cpu":cpu,"load_average":load,
            "uptime_seconds":int(uptime),"ram_total_bytes":mem["MemTotal"],
            "ram_available_bytes":mem["MemAvailable"],"swap_total_bytes":mem["SwapTotal"],
            "swap_free_bytes":mem["SwapFree"]}
def filesystem(path):
    info=os.statvfs(path);size=info.f_frsize
    return {"total_bytes":info.f_blocks*size,
        "used_bytes":(info.f_blocks-info.f_bfree)*size,
        "available_bytes":info.f_bavail*size,
        "reserved_bytes":(info.f_bfree-info.f_bavail)*size}
def docker_text(args,timeout=25):
    result=subprocess.run(["/usr/bin/docker",*args],stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,
        timeout=timeout,env=COMMAND_ENV,close_fds=True).stdout
    if len(result)>16384:raise ValueError("docker bound")
    return result.decode("ascii","strict")
def disk_snapshot(stable):
    main=filesystem(release)
    volume=docker_text(["volume","inspect","--format","{{.Mountpoint}}",stable["db_volume"]]).strip()
    path=Path(volume)
    if not path.is_absolute() or not path.is_dir():raise ValueError("postgres volume")
    return {"release":main,"postgres":filesystem(path),
            "same_filesystem":os.stat(release).st_dev==os.stat(path).st_dev}
def memory_bytes(text):
    match=re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(B|kB|KB|MB|GB|TB|KiB|MiB|GiB|TiB)",text)
    if not match:raise ValueError("docker memory")
    units={"B":1,"kB":1000,"KB":1000,"MB":1000**2,"GB":1000**3,"TB":1000**4,
           "KiB":1024,"MiB":1024**2,"GiB":1024**3,"TiB":1024**4}
    return int(Decimal(match[1])*units[match[2]])
def parse_stats(raw,ids):
    result={}
    for line in raw.splitlines():
        fields=line.split("\t")
        if len(fields)!=4:raise ValueError("docker stats shape")
        identifier,percent,memory,pids=fields
        matches=[name for name,full in ids.items() if full.startswith(identifier)]
        if len(matches)!=1 or matches[0] in result or not re.fullmatch(r"[a-f0-9]{12,64}",identifier):
            raise ValueError("docker stats identity")
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?%",percent):raise ValueError("cpu stat")
        used,limit=memory.split(" / ")
        if not pids.isdecimal() or len(pids)>10:raise ValueError("pid stat")
        result[matches[0]]={"cpu_pct_one_core":float(percent[:-1]),
            "memory_used_bytes_approx":memory_bytes(used),
            "memory_limit_bytes_approx":memory_bytes(limit),"pids":int(pids)}
    if set(result)!=set(ids):raise ValueError("docker stats incomplete")
    return result
def container_snapshot(stable):
    ids={}
    for service in SERVICES:
        rows=docker_text(["ps","--no-trunc","--quiet","--filter",
            "label=com.docker.compose.project="+stable["project"],"--filter",
            "label=com.docker.compose.service="+service]).splitlines()
        if len(rows)!=1 or not re.fullmatch(r"[a-f0-9]{64}",rows[0]):
            raise ValueError("container identity")
        ids[service]=rows[0]
    if not ids["db"].startswith(stable["db_container"]):raise ValueError("database identity")
    raw=docker_text(["stats","--no-stream","--format",
        "{{.ID}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.PIDs}}",*ids.values()],35)
    return parse_stats(raw,ids)
def database_snapshot(stable):
    sql="""BEGIN TRANSACTION READ ONLY;
    SELECT json_build_object('db_size_bytes',pg_database_size(current_database()),
      'scheduler_log_rows_24h',count(*),
      'scheduler_error_rows_24h',count(*) FILTER (WHERE status IN ('error','failed')),
      'scheduler_partial_warning_rows_24h',count(*) FILTER (WHERE status IN ('partial','warning')))
    FROM efhc_core.scheduler_task_log
    WHERE executed_at>=CURRENT_TIMESTAMP-INTERVAL '24 hours';
    ROLLBACK;"""
    raw=subprocess.run(["/usr/bin/docker","exec",stable["db_container"],"sh","-ceu",
        'export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=8000"; exec psql -X -q -v ON_ERROR_STOP=1 -Atc "$1"',
        "efhc-read",sql],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,check=True,timeout=20,env=COMMAND_ENV,close_fds=True).stdout
    if len(raw)>1024:raise ValueError("database response")
    return json.loads(raw)
def optional(call):
    try:return call()
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):return None
def observe():
    try:
        _,engine=validate_install();stable=prove_live(engine)
        host=host_snapshot()
        disk=optional(lambda:disk_snapshot(stable))
        containers=optional(lambda:container_snapshot(stable))
        database=optional(lambda:database_snapshot(stable))
        providers=optional(lambda:read_status(stable))
        observed=datetime.now(timezone.utc).isoformat()
        if prove_live(engine)!=stable:raise ValueError("numbered runtime changed")
        health=None if providers is None else {"status":"READ_OK","providers":providers,
            "installed_confirmed_at":INSTALLED_CONFIRMED_AT,"observed_at":observed,
            "request_counts_measured":False}
        return {"status":"READ_OK","observed_at":observed,"host":host,"disk":disk,
            "containers":containers,"database":database,"ton":health}
    except Exception:return {"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}
'''
SERVICES={"db","backend","scheduler","frontend","proxy"}


def exact(value,keys):
    if type(value) is not dict or set(value)!=set(keys):raise ValueError("shape")
def integer(value):
    if type(value) is not int or not 0<=value<2**63:raise ValueError("integer")
def number(value,maximum):
    if type(value) not in {int,float} or not math.isfinite(value) or not 0<=value<=maximum:
        raise ValueError("number")


def validate(data):
    if data=={"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}:return data
    exact(data,{"status","observed_at","host","disk","containers","database","ton"})
    if data["status"]!="READ_OK":raise ValueError("status")
    ton.validate_timestamp(data["observed_at"])
    host=data["host"]
    exact(host,{"cpu_count","cpu","load_average","uptime_seconds","ram_total_bytes",
                "ram_available_bytes","swap_total_bytes","swap_free_bytes"})
    for key in ("cpu_count","uptime_seconds","ram_total_bytes","ram_available_bytes",
                "swap_total_bytes","swap_free_bytes"):integer(host[key])
    if (not 0<host["cpu_count"]<=1024 or not 0<host["ram_total_bytes"]
        or host["ram_available_bytes"]>host["ram_total_bytes"]
        or host["swap_free_bytes"]>host["swap_total_bytes"]):raise ValueError("host memory")
    cpu=host["cpu"];exact(cpu,{"busy_pct","iowait_pct","sample_seconds"})
    number(cpu["busy_pct"],100);number(cpu["iowait_pct"],100);number(cpu["sample_seconds"],60)
    if cpu["sample_seconds"]<0.5 or cpu["busy_pct"]+cpu["iowait_pct"]>100.01:raise ValueError("cpu sample")
    if type(host["load_average"]) is not list or len(host["load_average"])!=3:raise ValueError("load")
    for item in host["load_average"]:number(item,1000000)
    if data["disk"] is not None:
        disk=data["disk"];exact(disk,{"release","postgres","same_filesystem"})
        if type(disk["same_filesystem"]) is not bool:raise ValueError("disk identity")
        for key in ("release","postgres"):
            row=disk[key];exact(row,{"total_bytes","used_bytes","available_bytes","reserved_bytes"})
            for value in row.values():integer(value)
            if row["total_bytes"]!=row["used_bytes"]+row["available_bytes"]+row["reserved_bytes"]:
                raise ValueError("disk accounting")
    if data["containers"] is not None:
        exact(data["containers"],SERVICES)
        for row in data["containers"].values():
            exact(row,{"cpu_pct_one_core","memory_used_bytes_approx","memory_limit_bytes_approx","pids"})
            number(row["cpu_pct_one_core"],102400)
            for key in ("memory_used_bytes_approx","memory_limit_bytes_approx","pids"):integer(row[key])
    if data["database"] is not None:
        db=data["database"];exact(db,{"db_size_bytes","scheduler_log_rows_24h",
            "scheduler_error_rows_24h","scheduler_partial_warning_rows_24h"})
        for value in db.values():integer(value)
        if db["scheduler_error_rows_24h"]+db["scheduler_partial_warning_rows_24h"]>db["scheduler_log_rows_24h"]:
            raise ValueError("scheduler counts")
    if data["ton"] is not None:data["ton"]=ton.validate_numbered(data["ton"])
    return data


def remote_program():
    return ton.remote_program().rsplit("print(json.dumps(diagnose()",1)[0]+REMOTE+"\nprint(json.dumps(observe(),separators=(\",\",\":\")))\n"


def start(control,raw):
    label="BRIDGE_RELEASE_RESOURCE_DIAGNOSE"
    try:
        c,receipt=series.configured_candidate(raw)
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":False,"RECOVERY":False,
            "PRIOR_VERSION":series.PRIOR["version"],"PRIOR_SOURCE":series.PRIOR["source_sha"],
            "PRIOR_ARTIFACT":series.PRIOR["sfx_sha256"],
            "PRIOR_OPERATION":series.operation_id(series.PRIOR["source_sha"],series.PRIOR["sfx_sha256"]),
            "WORKER_SHA":install.NEW_WORKER_SHA,"TARGET_NUMBERED":True,
            "PREVIOUS":series.PRIOR,"INSTALLED_CONFIRMED_AT":ton.INSTALLED_CONFIRMED_AT}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        result=prior.transport_for(control).call(recovery.fixed_command(prefix+remote_program()),b"",150)
        recovery.publish(label,validate(json.loads(result)))
    except Exception:
        recovery.publish(label,{"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"})
