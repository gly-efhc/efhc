"""Synthetic resource reads, no host access, provider requests, or network."""
import json
import unittest
from types import SimpleNamespace
from bridge import release_resource_diagnose as resource
from bridge import release_apply_recovery as recovery
from bridge import release_series_next as series
from bridge import release_series_install as install
from bridge import release_ton_health_diagnose as ton


class ReleaseResourceDiagnoseTest(unittest.TestCase):
    def fixture(self):
        c=dict(series.APPROVED_TARGET)
        pins={"C":c,"RECEIPT":{},"ADDITIVE":False,"RECOVERY":False,
              "PRIOR_VERSION":series.PRIOR["version"],"PRIOR_SOURCE":series.PRIOR["source_sha"],
              "PRIOR_ARTIFACT":series.PRIOR["sfx_sha256"],"PRIOR_OPERATION":"a"*32,
              "WORKER_SHA":install.NEW_WORKER_SHA,"TARGET_NUMBERED":True,
              "PREVIOUS":series.PRIOR,"INSTALLED_CONFIRMED_AT":ton.INSTALLED_CONFIRMED_AT}
        prefix=recovery.constants()+"".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        program=resource.remote_program()
        compile(prefix+program,"<resource-readonly>","exec")
        ns={}
        exec(compile(prefix+program.rsplit("print(json.dumps(observe()",1)[0],
                     "<pure-resource>","exec"),ns)
        return ns

    def test_cpu_and_docker_stats_are_measured_not_invented(self):
        ns=self.fixture()
        self.assertEqual(ns["cpu_delta"]((100,40,10),(200,100,15)),
                         {"busy_pct":35.0,"iowait_pct":5.0})
        with self.assertRaises(ValueError):ns["cpu_delta"]((100,40,10),(100,40,10))
        self.assertEqual(ns["memory_bytes"]("1.5GiB"),1610612736)
        ids={"backend":"a"*64,"db":"b"*64}
        raw=("a"*12+"\t125.50%\t125MiB / 8GiB\t9\n"+
             "b"*12+"\t0.25%\t30MiB / 8GiB\t3\n")
        data=ns["parse_stats"](raw,ids)
        self.assertEqual(data["backend"]["cpu_pct_one_core"],125.5)
        self.assertEqual(data["backend"]["memory_used_bytes_approx"],125*1024**2)
        with self.assertRaises(ValueError):ns["parse_stats"](raw,{"backend":"c"*64})

    def test_database_aggregate_read_only_no_raw_records(self):
        ns=self.fixture();calls=[]
        data={"db_size_bytes":2048,"scheduler_log_rows_24h":10,
              "scheduler_error_rows_24h":1,"scheduler_partial_warning_rows_24h":2}
        def run(args,**kwargs):
            calls.append((args,kwargs))
            return SimpleNamespace(stdout=json.dumps(data).encode())
        ns["subprocess"]=SimpleNamespace(run=run,DEVNULL=None,PIPE=object())
        self.assertEqual(ns["database_snapshot"]({"db_container":"fixture"}),data)
        self.assertEqual(len(calls),1)
        args,_=calls[0]
        self.assertIn("default_transaction_read_only=on",args[5])
        sql=args[-1]
        for required in ("BEGIN TRANSACTION READ ONLY","ROLLBACK",
                         "pg_database_size(current_database())","count(*)"):
            self.assertIn(required,sql)
        for forbidden in ("payload","api_key","wallet","raw","INSERT INTO","UPDATE ","DELETE FROM"):
            self.assertNotIn(forbidden,sql)

    def test_strict_redacted_response(self):
        data={"status":"READ_OK","observed_at":"2027-01-02T03:00:00+00:00",
            "host":{"cpu_count":5,"cpu":{"busy_pct":5.0,"iowait_pct":0.5,"sample_seconds":1.01},
                "load_average":[0.2,0.3,0.4],"uptime_seconds":1000,
                "ram_total_bytes":8000,"ram_available_bytes":5000,"swap_total_bytes":0,"swap_free_bytes":0},
            "disk":{"release":{"total_bytes":1000,"used_bytes":100,"available_bytes":850,"reserved_bytes":50},
                    "postgres":{"total_bytes":1000,"used_bytes":100,"available_bytes":850,"reserved_bytes":50},
                    "same_filesystem":True},
            "containers":{service:{"cpu_pct_one_core":2.5,"memory_used_bytes_approx":100,
                "memory_limit_bytes_approx":1000,"pids":1} for service in resource.SERVICES},
            "database":{"db_size_bytes":2048,"scheduler_log_rows_24h":10,
                "scheduler_error_rows_24h":1,"scheduler_partial_warning_rows_24h":2},
            "ton":None}
        self.assertEqual(resource.validate(data),data)
        for bad in (dict(data,secret="never"),dict(data,host=dict(data["host"],raw="never")),
                    dict(data,database=dict(data["database"],scheduler_error_rows_24h=11))):
            with self.assertRaises(ValueError):resource.validate(bad)
        nullable=dict(data,disk=None,containers=None,database=None)
        self.assertEqual(resource.validate(nullable),nullable)
