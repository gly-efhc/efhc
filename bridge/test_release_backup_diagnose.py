"""Synthetic diagnostic contract; never touches VPS or database."""
import json
import re
import unittest
from types import SimpleNamespace
from bridge import release_backup_diagnose as diagnose


class BackupDiagnoseTests(unittest.TestCase):
    def test_remote_source_compiles_no_mutating_broker_methods(self):
        program=diagnose.remote_program()
        compile(program,"<backup-readonly>","exec")
        self.assertIn('c.stream("GET","/backup/backups")',program)
        self.assertIn('head=c.head("/backup/backups/"+identifier+"/full")',program)
        self.assertNotIn('c.post(',program)
        self.assertNotIn('c.get("/backup/jobs',program)

    def test_redacted_route_counts_never_emit_query_or_ids(self):
        prefix=diagnose.REMOTE.split("import stat\nfrom collections",1)[1]
        ns={"re":re}
        exec(compile("import stat\nfrom collections"+prefix,"<backup-readonly>","exec"),ns)
        raw=(
            "00:00 | INFO | EFHC Bot | uvicorn.access | rid= - | "
            "HEAD /api/admin/backups/export-download 405\n"
            "00:01 | INFO | EFHC Bot | uvicorn.access | rid= - | "
            "POST /api/admin/backups/download-ticket 200\n"
            "00:02 | INFO | EFHC Bot | uvicorn.access | rid= - | "
            "GET /api/admin/backups/jobs/fixture-identifier 200\n"
            "00:03 | INFO | EFHC Bot | uvicorn.access | rid= - | "
            "HEAD <unknown> 405\n"
            "00:04 | INFO | EFHC Bot | uvicorn.access | rid= - | "
            "GET /api/admin/backups/export-download?download_token=SECRET 200\n"
        ).encode()
        ns["subprocess"]=SimpleNamespace(run=lambda *a,**k:SimpleNamespace(stdout=raw),
            DEVNULL=None,PIPE=None,STDOUT=None)
        ns["COMMAND_ENV"]={}
        data=ns["logs_summary"]("fixture")
        self.assertEqual(data["unattributed_head_405"],1)
        self.assertEqual(len(data["request_counts"]),3)
        self.assertNotIn("SECRET",json.dumps(data))
        self.assertNotIn("fixture-identifier",json.dumps(data))

    def test_allowlisted_reply_rejects_sensitive_additions(self):
        data={"status":"READ_OK","broker_active":True,"host_socket_trusted":True,
            "disk_generation_count":2,"disk_private_metadata_count":2,
            "container_socket":True,"list_status":200,"generation_count":2,
            "latest_size_bytes":12,"full_head_status":200,"full_headers_match":True,
            "public_head_status":405,"request_counts":[],"unattributed_head_405":1}
        self.assertEqual(diagnose.validate(data),data)
        with self.assertRaises(ValueError):
            diagnose.validate({**data,"ticket":"SECRET"})
        with self.assertRaises(ValueError):
            diagnose.validate({**data,"request_counts":[
                {"route":"download?token=SECRET","method":"HEAD","status":405,"count":1}]})
