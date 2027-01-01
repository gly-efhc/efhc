"""Synthetic recovery preflight and fresh prior-release backup proof."""
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import time
from types import SimpleNamespace
import unittest
from bridge import release_apply as prior
from bridge import release_apply_recovery as recovery
from bridge import release_update_next as update
from bridge.test_release_update_next import fixture


def recovery_fixture():
    c,_=fixture()
    c.update(update.RECOVERY_TARGET)
    receipt={k:v for k,v in c.items() if k not in {"source_tree","verifier_blob_sha","expires_at"}}
    receipt.update(status="SIGNED_CANDIDATE_VERIFIED",extract="PASS",inner_verify="PASS",inspect="PASS",
        runtime="NOT_RUN",publication="NOT_PUBLISHED",keyring_sha256=prior.KEYRING_SHA,signature_sha256=update.RECOVERY_SIGNATURE)
    return c,receipt


def remote():
    c,receipt=recovery_fixture()
    pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"RECOVERY":True,
        "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
        "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION,
        "FAILED_OPERATION":update.FAILED_OPERATION,"FAILED_SOURCE":update.APPROVED_TARGET["source_sha"],
        "FAILED_ARTIFACT":update.APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":update.APPROVED_TARGET["series"]}
    prefix=recovery.constants()+"".join(k+"="+repr(v)+"\n" for k,v in pins.items())
    ns={}
    exec(compile(prefix+update.COMMON,"<isolated-recovery>","exec"),ns)
    for code in (update.PREPARE,update.START,update.STATUS,update.POST):
        compile(prefix+code,"<isolated-recovery-operation>","exec")
    return ns


class ReleaseUpdateRecoveryTest(unittest.TestCase):
    def test_receipt_exact_distinct_operation_preserves_old(self):
        c,receipt=recovery_fixture()
        self.assertEqual(update.config(json.dumps({"expected":c,"verified":receipt})),(c,receipt))
        self.assertNotEqual(remote()["NEW_OP"],update.FAILED_OPERATION)
        self.assertTrue(update.is_recovery(c))
        for key in ("source_sha","source_tree","claim","signed_sha256","signature_sha256"):
            changed=dict(c);bad=dict(receipt)
            if key=="signature_sha256":bad[key]="a"*64
            else:
                changed[key]="a"*len(c[key])
                if key in bad:bad[key]=changed[key]
            with self.assertRaises(ValueError):update.config(json.dumps({"expected":changed,"verified":bad}))

    def test_readonly_recovery_evidence_rejects_mutation(self):
        ns=remote()
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);release=root/"release";state=root/"state"
            release.mkdir();state.mkdir();(release/"packages").mkdir();(release/"releases").mkdir()
            ns.update(root=root,release=release,state=state,safe=lambda p,*a:None)
            stable={"env_sha256":"a"*64,"env_other_sha256":"b"*64,"ton_master_present":False,
                    "project":"efhc-fixture","db_volume":"volume","db_container":"a"*12}
            request={"operation_id":update.FAILED_OPERATION,"target_id":prior.META["target_id"],
                    "action":"update","release_sha":update.APPROVED_TARGET["source_sha"],
                    "artifact_sha256":update.APPROVED_TARGET["sfx_sha256"]}
            original={"request":request,"status":"RECONCILE_REQUIRED","error_code":"MUTATION_UNCERTAIN","updated":time.time()}
            record={**original,"status":"FAILED","updated":original["updated"]+1}
            journal={"active":None,"operations":{update.FAILED_OPERATION:record}}
            companion={"schema":1,"decision":"CONFIRMED_PRECOMMIT_FAILURE","owner_approval":"Sentinel_"+"a"*32,
                       "prior_version":update.PRIOR_VERSION,"prior_source":update.PRIOR_SOURCE,"original_record":original,
                       "next_request":ns["NEW_REQUEST"],"stable":stable}
            (root/"update-0004-reconciliation.json").write_text(json.dumps(companion))
            (state/"state.json").write_text(json.dumps(journal))
            (release/"update.state").write_text("FAILED_BEFORE_COMMIT\nfrom="+update.PRIOR_VERSION+"\nto=1.0.2\n")
            marker={"operation_id":update.FAILED_OPERATION,"artifact_sha256":request["artifact_sha256"],
                    "source_sha":request["release_sha"],"compatible":True,**stable}
            (root/("update-"+update.APPROVED_TARGET["series"]+"-preflight.json")).write_text(json.dumps(marker))
            facts={"revision":"0001","revisions":1,"monthly":True,"daily":False,"credentials":False,"tables":61}
            def fake(args,**kw):
                if args[1]=="exec":return SimpleNamespace(stdout=json.dumps(facts).encode())
                if args[1]=="ps":return SimpleNamespace(stdout=b"aaaaaaaaaaaa\n")
                if args[1]=="inspect":return SimpleNamespace(stdout=b'{"Running":true,"Health":{"Status":"healthy"}}')
                raise AssertionError("unapproved process")
            ns["subprocess"]=SimpleNamespace(run=fake,DEVNULL=None,PIPE=None)
            self.assertEqual(ns["recovery_evidence"](stable),record["updated"])
            facts["daily"]=True
            with self.assertRaises(ValueError):ns["recovery_evidence"](stable)
            facts["daily"]=False
            (release/"releases"/"1.0.2").mkdir()
            with self.assertRaises(ValueError):ns["recovery_evidence"](stable)
            (release/"releases"/"1.0.2").rmdir()
            journal["active"]=update.FAILED_OPERATION
            (state/"state.json").write_text(json.dumps(journal))
            with self.assertRaises(ValueError):ns["recovery_evidence"](stable)

    def test_backup_post_proof_requires_current_env_and_fresh_generation(self):
        ns=remote()
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);release=root/"release";release.mkdir()
            for folder in ("backups","shared","packages"):(release/folder).mkdir()
            (release/"shared"/"backup.key").write_bytes(b"fixture")
            ns.update(root=root,release=release,safe=lambda *a:None)
            package="EFHC_Bot_v"+update.PRIOR_VERSION.replace(".","_")+".zip"
            payload={"postgres.dump":b"PGDMP"+b"synthetic archive"*2048,"release.env":b"synthetic env",
                     package:b"synthetic retained package"}
            digest=lambda data:hashlib.sha256(data).hexdigest()
            payload[package+".sha256"]=(digest(payload[package])+"  "+package+"\n").encode()
            retained=release/"packages"/package;retained.write_bytes(payload[package])
            retained.with_suffix(retained.suffix+".sha256").write_bytes(payload[package+".sha256"])
            payload["MANIFEST.sha256"]="".join(digest(payload[k])+"  "+k+"\n" for k in
                ("postgres.dump","release.env",package,package+".sha256")).encode()
            stamp=datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            archive=release/"backups"/("efhc-recovery-"+stamp+"-fixture.tar.gz.enc")
            with tarfile.open(archive,"w:gz") as bundle:
                for key,content in payload.items():
                    member=tarfile.TarInfo(key);member.size=len(content);bundle.addfile(member,io.BytesIO(content))
            archive.with_suffix(archive.suffix+".sha256").write_text(digest(archive.read_bytes())+"  "+archive.name+"\n")
            def fake(args,**kw):
                if args[0]=="/usr/bin/gpg":
                    shutil.copyfile(archive,args[args.index("--output")+1])
                    return SimpleNamespace(stdout=b"[GNUPG:] DECRYPTION_INFO 2 9 0\n[GNUPG:] GOODMDC\n[GNUPG:] DECRYPTION_OKAY\n")
                if args[0]=="/usr/bin/gpgconf":return SimpleNamespace(stdout=b"")
                if args[0]=="/usr/bin/docker":
                    self.assertEqual(os.lseek(kw["stdin"].fileno(),0,os.SEEK_CUR),0)
                    self.assertEqual(os.read(kw["stdin"].fileno(),5),b"PGDMP")
                    return SimpleNamespace(stdout=b"",stderr=b"",returncode=0)
                raise AssertionError("unexpected process")
            ns["subprocess"]=SimpleNamespace(run=fake,DEVNULL=None,PIPE=None)
            stable={"env_sha256":digest(payload["release.env"]),"db_container":"a"*12}
            self.assertTrue(ns["verify_fresh_backup"](stable,time.time()-10))
            with self.assertRaises(ValueError):ns["verify_fresh_backup"](stable,time.time()+10)
            with self.assertRaises(ValueError):ns["verify_fresh_backup"](dict(stable,env_sha256="a"*64),time.time()-10)
