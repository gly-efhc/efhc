"""Bounded official unsigned SFX producer for explicitly pinned series."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from urllib.parse import urlsplit

LIMIT=128*1024*1024
PREFIX="EFHC_BUILD_"
PREDECESSOR={"version":"1.0.2","series":"0005",
    "source_commit":"25ea6bc3c41f45a7c0150e5a5bea912e6f3228a7",
    "zip_sha256":"341a332eca5cf685326c0777600cbaaa4a5e5da4f9ad95a4bdc803b4bcf2fbc2",
    "manifest_sha256":"aaa59ad16e1fa26ebdae855b36331d37f763c90dff0ff07169ac2b056266c7b0",
    "signer_fingerprint":"E736775540D72A4F455D1E57C19722803B9A1687"}
PREDECESSORS={("1.0.2","0006"):PREDECESSOR,("1.0.2","0007"):{"version":"1.0.2","series":"0006","source_commit":"9f22b22bbb2627f68b0b39e7b2bda2c2db53be2a","zip_sha256":"2ffe76b511655701a4541c728f743616a4fd34842290115a2c2ef34b61885244","manifest_sha256":"8c25f988aec4d48067cce5d3efaf51d604c7bd1da82aa779ce98407f19c0745a","signer_fingerprint":"E736775540D72A4F455D1E57C19722803B9A1687"}}
def release_predecessor(version,series):
    return PREDECESSORS[(version,series)]
def verify_prior_signed_source(source_lock,version,series):
    if series=="0007":
        predecessor=release_predecessor(version,series)
        prior=source_lock["provenance"]["prior_signed_source"]
        prior_expected={
            "version":predecessor["version"],"series":predecessor["series"],
            "release_sha":predecessor["source_commit"],
            "release_tree":"66979638962e9186e15cd6cf569d6fa6a627337e",
            "signed_inner_zip_sha256":predecessor["zip_sha256"],
            "signed_outer_manifest_sha256":predecessor["manifest_sha256"],
            "signed_run_sha256":"83ba5453fef15a7ba218ec9b8b80767c1a4ff6a1b3145a83257e3eb9965dcd3c",
            "signer_fingerprint":predecessor["signer_fingerprint"],
        }
        if any(prior.get(key)!=value for key,value in prior_expected.items()):raise ValueError()
def env(key):return os.environ[PREFIX+key]
def command(args,**kw):
    return subprocess.run(args,check=True,timeout=kw.pop("timeout",60),
        stdin=kw.pop("stdin",subprocess.DEVNULL),stdout=kw.pop("stdout",subprocess.DEVNULL),
        stderr=subprocess.DEVNULL,**kw)
def capture(args,**kw):
    return command(args,stdout=subprocess.PIPE,**kw).stdout
def git(*args):return capture(["git",*args]).strip().decode("utf8")
def sha(path):
    with Path(path).open("rb") as source:return hashlib.file_digest(source,"sha256").hexdigest()
def rawsha(raw):return hashlib.sha256(raw).hexdigest()
def git_hash(kind,raw):
    return hashlib.sha1((kind+" "+str(len(raw))).encode("ascii")+b"\0"+raw).hexdigest()
def serial(value):return json.dumps(value,sort_keys=True,separators=(",",":")).encode()+b"\n"
def valid(value,n):return isinstance(value,str) and re.fullmatch("[0-9a-f]{"+str(n)+"}",value) is not None
def inventory(folder):
    rows={}
    for p in folder.iterdir():
        info=p.lstat()
        if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=LIMIT:raise ValueError()
        rows[p.name]=sha(p)
    return rows
def makeself(work):
    found=shutil.which("makeself")
    if found and capture([found,"--version"]).strip()==b"Makeself version 2.5.0":
        return [found]
    # APT's existing signed package index is authoritative; never curl/execute.
    # Exact version and SHA are checked before extracting, no root install.
    version="2.5.0-1"
    try:
        metadata=capture(["apt-cache","show","makeself="+version]).decode("ascii")
    except (OSError,subprocess.CalledProcessError):
        metadata=""
    hashes=re.findall(r"^SHA256: ([0-9a-f]{64})$",metadata,re.M)
    if hashes:
        if len(set(hashes))!=1:raise ValueError()
        command(["apt-get","download","makeself="+version],cwd=work,timeout=90)
        packages=list(work.glob("makeself_*.deb"))
        if len(packages)!=1 or sha(packages[0])!=hashes[0]:raise ValueError()
        package=packages[0]
    else:
        # Same 2.5.0-1 all package, independently pinned by Debian's official
        # trixie package download metadata; no package-manager mutation.
        url="https://deb.debian.org/debian/pool/main/m/makeself/makeself_2.5.0-1_all.deb"
        expected_size=24052
        expected_sha="ae075fc456c1da2f287481821475131eca369e51a8dea674281d292c2c2d9d91"
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,*_args,**_kw):return None
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        with opener.open(url,timeout=30) as response:
            raw=response.read(expected_size+1)
            if response.status!=200 or len(raw)!=expected_size or rawsha(raw)!=expected_sha:raise ValueError()
        package=work/"makeself_2.5.0-1_all.deb";package.write_bytes(raw)
    package_dir=work/"makeself";package_dir.mkdir(mode=0o700)
    command(["dpkg-deb","-x",str(package),str(package_dir)])
    executable=package_dir/"usr/bin/makeself"
    header=package_dir/"usr/share/makeself/makeself-header.sh"
    if any(not stat.S_ISREG(path.lstat().st_mode) for path in (executable,header)):raise ValueError()
    if capture(["bash",str(executable),"--version"]).strip()!=b"Makeself version 2.5.0":raise ValueError()
    return ["bash",str(executable),"--header",str(header)]
def recipient(work):
    public=env("RECIPIENT_PUBLIC"); expected=env("RECIPIENT_FINGERPRINT")
    if not re.fullmatch(r"ssh-rsa [A-Za-z0-9+/=]{500,1000}",public) or not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}",expected):raise ValueError()
    pub=work/"recipient.pub";pub.write_text(public+"\n",encoding="ascii")
    observed=capture(["ssh-keygen","-lf",str(pub),"-E","sha256"]).decode("ascii").split()
    if len(observed)<3 or observed[0]!="4096" or observed[1]!=expected:raise ValueError()
    spki=capture(["ssh-keygen","-e","-m","PKCS8","-f",str(pub)])
    pem=work/"recipient.pem";pem.write_bytes(spki)
    issuer=work/"issuer.key";cert=work/"recipient.crt"
    command(["openssl","genpkey","-algorithm","ED25519","-out",str(issuer)])
    command(["openssl","x509","-new","-force_pubkey",str(pem),"-key",str(issuer),"-subj",
             "/CN=EFHC build encryption recipient","-days","1","-out",str(cert)])
    if capture(["openssl","x509","-in",str(cert),"-pubkey","-noout"])!=spki:raise ValueError()
    return cert
def canonical_origin(origin):
    if not isinstance(origin,str) or any(ord(c)<32 for c in origin):
        return False
    if re.fullmatch(r"git@github\.com:EFHC-Project/EFHC(?:\.git)?/?",origin,re.I):
        return True
    try:
        p=urlsplit(origin)
        if p.hostname!="github.com" or p.query or p.fragment:
            return False
        if not re.fullmatch(r"/EFHC-Project/EFHC(?:\.git)?/?",p.path,re.I):
            return False
        if p.scheme=="https":
            # Render may inject auth userinfo; host/path remain the identity.
            return p.port in (None,443)
        if p.scheme=="ssh":
            return p.username=="git" and p.password is None and p.port in (None,22)
    except ValueError:
        return False
    return False
EXPECTED_REPO="https://github.com/EFHC-Project/EFHC"
def origin_kind(origin):
    if not isinstance(origin,str) or not origin or len(origin)>4096 or any(ord(c)<32 for c in origin):
        return "invalid"
    if canonical_origin(origin):
        return "canonical"
    # Explicit direct source conflicts are not mirror metadata.
    scp=re.fullmatch(r"(?:[^/@:]+@)?([^/:]+):.+",origin)
    try:
        p=urlsplit(origin)
        host=(p.hostname or (scp.group(1) if scp else "")).lower()
        if p.scheme in {"https","http","ssh","git"}:
            if not p.hostname:return "invalid"
            _=p.port
    except ValueError:
        return "invalid"
    direct_hosts={"github.com","gitlab.com","bitbucket.org","codeberg.org"}
    if host.rstrip(".") in direct_hosts or "github.com" in host:
        return "conflict"
    if (p.scheme in {"https","http","ssh","git","file"} or scp
            or (not p.scheme and not host)):
        return "mirror"
    return "invalid"
def origin_proof(configured,origins):
    kinds=[origin_kind(value) for value in origins]
    flags={
        "configured_repo_exact":configured==EXPECTED_REPO,
        "origin_metadata_present":bool(kinds),
        "canonical_origin_present":"canonical" in kinds,
        "mirror_metadata_present":"mirror" in kinds,
        "direct_repo_conflict":"conflict" in kinds,
        "invalid_origin_metadata":"invalid" in kinds or len(kinds)>8,
    }
    # Render's independently checked service repo/clone and exact signed
    # source pins identify the authorized source. A local mirror or omitted
    # origin is not authority to select a different commit/repository.
    accepted=(flags["configured_repo_exact"] and not flags["direct_repo_conflict"]
              and not flags["invalid_origin_metadata"])
    return accepted,flags
def origin_metadata():
    values=[]
    for args in (("config","--get-all","remote.origin.url"),
                 ("remote","get-url","origin")):
        try:
            result=capture(["git",*args]).decode("utf8")
        except subprocess.CalledProcessError as exc:
            if exc.returncode not in {1,2}:raise
            continue
        values.extend(result.splitlines())
    return values
def pinned_parent(commit,source,tree,base):
    if git_hash("commit",commit)!=source:
        raise ValueError()
    header=commit.partition(b"\n\n")[0].splitlines()
    if not header or header[0]!=("tree "+tree).encode() or [x for x in header if x.startswith(b"parent ")]!=[("parent "+base).encode()]:
        raise ValueError()
    try:
        if git("rev-parse","HEAD^")!=base:raise ValueError()
    except subprocess.CalledProcessError:
        # A shallow clone omits parent objects, not the raw commit's parent
        # identity. The exact raw commit SHA above is authoritative.
        if git("rev-parse","--is-shallow-repository")!="true":raise ValueError()
        shallow=Path(git("rev-parse","--git-path","shallow"))
        if source not in shallow.read_text("ascii").splitlines():raise ValueError()
PHASE="START"
def main():
    global PHASE
    PHASE="GIT_ROOT"
    os.umask(0o077)
    root=Path(git("rev-parse","--show-toplevel"))
    os.chdir(root)
    PHASE="HEAD_TREE"
    source=env("EXPECTED_SHA");tree=env("EXPECTED_TREE")
    if not valid(source,40) or not valid(tree,40) or git("rev-parse","HEAD")!=source or git("rev-parse","HEAD^{tree}")!=tree:raise ValueError()
    PHASE="ORIGINAL_CHECKOUT_STATE"
    original_dirty=bool(git("status","--porcelain","--untracked-files=all"))
    print("EFHC_BUILD_ORIGINAL_CHECKOUT_DIRTY",str(original_dirty).lower(),flush=True)
    PHASE="ORIGIN"
    accepted,flags=origin_proof(os.environ.get(PREFIX+"EXPECTED_REPO",""),origin_metadata())
    print("EFHC_BUILD_ORIGIN_PROOF",json.dumps(flags,separators=(",",":")),flush=True)
    if not accepted:raise ValueError()
    PHASE="RELEASE_SERIES"
    version=env("RELEASE_VERSION");series=env("SERIES")
    release_predecessor(version,series)
    PHASE="PATCH_SPEC"
    patch_raw=env("PATCH_SPEC").encode();patch=json.loads(patch_raw)
    if rawsha(patch_raw)!=env("PATCH_SHA256") or set(patch)!={"base","changes","target_release_version"} or patch["changes"]!=[] or patch["target_release_version"]!=version or not valid(patch["base"],40):raise ValueError()
    PHASE="RAW_COMMIT_PARENT"
    commit=capture(["git","cat-file","commit","HEAD"])
    pinned_parent(commit,source,tree,patch["base"])
    PHASE="SOURCE_LOCK_HASH"
    lock=capture(["git","show","HEAD:RELEASE_SOURCE.json"])
    if rawsha(lock)!=env("SOURCE_LOCK_SHA256"):raise ValueError()
    PHASE="SOURCE_LOCK_PROJECTION"
    source_lock=json.loads(lock)
    if (source_lock.get("public_repo")!="gly-efhc/efhc"
            or source_lock.get("backend_projection_repo")!="EFHC-Project/EFHC_cod"
            or source_lock.get("backend_parity")!="EXACT_EXCEPT_DECLARED_RELEASE_PROJECTION"
            or source_lock.get("backend_runtime_app_mismatch_count")!=0
            or source_lock.get("backend_render_live_sha")!=source_lock.get("backend_projection_sha")
            or source_lock.get("backend_verified_blob_count")!=source_lock.get("backend_source_blob_count")
            or not isinstance(source_lock.get("release_projection"),dict)
            or source_lock["provenance"]["release_semver_transition"]["base_commit"]!=patch["base"]
            or source_lock["provenance"]["release_semver_transition"]["patch_sha256"]!=env("PATCH_SHA256")
            or source_lock["provenance"]["release_semver_transition"]["release_version"]!=version
            or not valid(source_lock.get("public_sha"),40) or not valid(source_lock.get("backend_projection_sha"),40)
            or source_lock["provenance"]["release_semver_transition"]["official_series"]!=series):raise ValueError()
    verify_prior_signed_source(source_lock,version,series)
    # Never use or clean the Render-populated original working directory.
    original=root
    output=original/".efhc-official-encrypted"
    PHASE="OUTPUT_LAYOUT"
    if output.exists() or output.is_symlink():raise ValueError()
    PHASE="PRISTINE_WORKTREE_CREATE"
    with tempfile.TemporaryDirectory(prefix="efhc-pristine-source-") as location:
        checkout=Path(location)/"src"
        registered=False
        try:
            command(["git","-C",str(original),"worktree","add","--detach",str(checkout),source],timeout=90)
            registered=True
            os.chdir(checkout)
            PHASE="PRISTINE_HEAD_TREE"
            if (Path(git("rev-parse","--show-toplevel"))!=checkout
                    or git("rev-parse","HEAD")!=source or git("rev-parse","HEAD^{tree}")!=tree):
                raise ValueError()
            PHASE="PRISTINE_CLEAN_CHECKOUT"
            if git("status","--porcelain","--untracked-files=all"):raise ValueError()
            # Exact critical executed scripts and markers, independent of Git
            # checkout filters. All remaining payload comes from git archive.
            PHASE="PRISTINE_EXECUTED_BYTES"
            paths=("VERSION","backend/EFHC_PACKAGE_SERIES","scripts/release/series_predecessor.json",
                   "RELEASE_SOURCE.json",".env.example","scripts/release/release_package.py",
                   "scripts/release/sfx_manifest.py","scripts/release/sfx_verify.py")
            for relative in paths:
                actual=checkout/relative
                if not stat.S_ISREG(actual.lstat().st_mode) or actual.read_bytes()!=capture(["git","show","HEAD:"+relative]):
                    raise ValueError()
            sys.dont_write_bytecode=True
            package_from_pristine(checkout,output,source,tree,version,series,patch,commit,source_lock)
        finally:
            os.chdir(original)
            if registered:
                # The path was exclusively created by this invocation; never
                # reset, clean, delete or prune the original checkout.
                command(["git","-C",str(original),"worktree","remove","--force",str(checkout)],timeout=30)

def package_from_pristine(root,output,source,tree,version,series,patch,commit,source_lock):
    global PHASE
    predecessor=release_predecessor(version,series)
    PHASE="BAKED_SERIES_PREDECESSOR"
    if (root/"VERSION").read_bytes()!=(version+"\n").encode() or (root/"backend/EFHC_PACKAGE_SERIES").read_bytes()!=(series+"\n").encode() or json.loads((root/"scripts/release/series_predecessor.json").read_bytes())!=predecessor:raise ValueError()
    PHASE="PACKAGE_IMPORTS"
    sys.path.insert(0,str(root/"scripts/release"))
    from release_package import build,verify,package_name
    from sfx_manifest import expected
    print("EFHC_BUILD_SOURCE_READY",source,tree,flush=True)
    with tempfile.TemporaryDirectory(prefix="efhc-official-build-") as name:
        work=Path(name);stage=work/"stage";bundle=work/"bundle"
        stage.mkdir(mode=0o700);bundle.mkdir(mode=0o700)
        PHASE="MAKESELF"
        print("EFHC_BUILD_PHASE MAKESELF",flush=True)
        maker=makeself(work)
        PHASE="PACKAGE"
        print("EFHC_BUILD_PHASE PACKAGE",flush=True)
        build(stage)
        zip_name=package_name(version,series);package=stage/zip_name
        checksum=stage/(zip_name+".sha256")
        if set(p.name for p in stage.iterdir())!={zip_name,zip_name+".sha256"}:raise ValueError()
        metadata,files=verify(package,checksum)
        if metadata!={"source_commit":source,"version":version,"series":series,"legacy_predecessor":predecessor} or files[".env.example"]!=(root/".env.example").read_bytes():raise ValueError()
        manifest=expected(package,checksum,source_lock["public_sha"],source_lock["backend_projection_sha"])
        if manifest["series"]!=series or manifest["zip_name"]!=zip_name or manifest["legacy_predecessor"]!=predecessor:raise ValueError()
        manifest_file=stage/"SFX_MANIFEST.json";manifest_file.write_bytes(serial(manifest))
        for filename in ("sfx_setup.sh","release_package.py","sfx_manifest.py"):
            path=stage/filename;path.write_bytes(files["scripts/release/"+filename]);path.chmod(0o700 if filename.endswith(".sh") else 0o600)
        (stage/"README.txt").write_text("EFHC RELEASE numbered unsigned candidate. Verify final signature and fingerprint before explicit installation.\n",encoding="utf8")
        before=inventory(stage)
        if set(before)!={zip_name,zip_name+".sha256","SFX_MANIFEST.json","README.txt","sfx_setup.sh","release_package.py","sfx_manifest.py"}:raise ValueError()
        run=bundle/("SFX_EFHC_"+series+".run")
        command(maker+["--nocomp","--sha256","--nochown","--nox11","--noprogress",str(stage),str(run),"EFHC SFX "+version+"."+series[1:],"./sfx_setup.sh"],timeout=120)
        PHASE="CHECK_EXTRACT"
        print("EFHC_BUILD_PHASE CHECK_EXTRACT",flush=True)
        command(["bash",str(run),"--check"],timeout=90)
        extracted=work/"extracted"
        command(["bash",str(run),"--noexec","--target",str(extracted)],timeout=90)
        if inventory(extracted)!=before:raise ValueError()
        run_sha=sha(run);zip_sha=sha(package)
        if not 0<run.stat().st_size<=LIMIT:raise ValueError()
        (bundle/(run.name+".sha256")).write_text(run_sha+"  "+run.name+"\n",encoding="ascii")
        shutil.copyfile(checksum,bundle/checksum.name);shutil.copyfile(manifest_file,bundle/manifest_file.name)
        verifier=files["scripts/release/sfx_verify.py"];(bundle/"sfx_verify.py").write_bytes(verifier)
        evidence={"status":"UNSIGNED_OFFICIAL_CANDIDATE","version":version,"series":series,
            "source_sha":source,"source_tree":tree,"base_sha":patch["base"],"public_sha":source_lock["public_sha"],
            "backend_sha":source_lock["backend_projection_sha"],"sfx_sha256":run_sha,"sfx_bytes":run.stat().st_size,
            "inner_zip":zip_name,"inner_zip_sha256":zip_sha,"inner_zip_bytes":package.stat().st_size,
            "layout":"PASS","makeself":"2.5.0","inner_verify":"PASS","check_extract":"PASS",
            "signature":"NOT_CREATED","inspect":"AFTER_SIGNATURE","runtime":"NOT_RUN","publication":"NOT_PUBLISHED","inventory":before}
        (bundle/"PACKAGING_EVIDENCE.json").write_bytes(serial(evidence))
        (bundle/"SOURCE_PROVENANCE.json").write_bytes(serial({"patch":patch,"source_commit_raw":commit.decode("utf8"),"source_tree":tree,"build_evidence":evidence}))
        names={run.name,run.name+".sha256",checksum.name,"SFX_MANIFEST.json","PACKAGING_EVIDENCE.json","SOURCE_PROVENANCE.json","sfx_verify.py"}
        if set(p.name for p in bundle.iterdir())!=names:raise ValueError()
        PHASE="PRISTINE_POST_CHECK"
        if git("rev-parse","HEAD")!=source or git("rev-parse","HEAD^{tree}")!=tree or git("status","--porcelain","--untracked-files=all"):raise ValueError()
        archive=work/"unsigned.tar.gz"
        with archive.open("wb") as raw,gzip.GzipFile(fileobj=raw,mtime=0) as zipped,tarfile.open(fileobj=zipped,mode="w|") as tar:
            for item in sorted(bundle.iterdir()):
                info=tarfile.TarInfo(item.name);info.size=item.stat().st_size;info.mode=0o600
                with item.open("rb") as inp:tar.addfile(info,inp)
        PHASE="CMS"
        print("EFHC_BUILD_PHASE CMS",flush=True)
        cert=recipient(work)
        cipher=work/"artifact.cms"
        command(["openssl","cms","-encrypt","-binary","-aes-256-gcm","-outform","DER","-recip",str(cert),
                 "-keyopt","rsa_padding_mode:oaep","-keyopt","rsa_oaep_md:sha256","-keyopt","rsa_mgf1_md:sha256",
                 "-in",str(archive),"-out",str(cipher)],timeout=90)
        if not 0<cipher.stat().st_size<=LIMIT:raise ValueError()
        output.mkdir(mode=0o700)
        shutil.copyfile(cipher,output/"artifact.cms")
        sealed={"sha256":sha(cipher),"size":cipher.stat().st_size}
        (output/"ciphertext.json").write_bytes(serial(sealed))
        print("EFHC_BUILD_UNSIGNED_READY",json.dumps({**{k:v for k,v in evidence.items() if k!="inventory"},"manifest_sha256":sha(manifest_file),"verifier_blob_sha":git_hash("blob",verifier)},separators=(",",":")),flush=True)
        print("EFHC_BUILD_CIPHERTEXT_READY",json.dumps(sealed,separators=(",",":")),flush=True)
try:main()
except Exception:raise SystemExit("BUILD_CONTROLLER_REJECTED "+PHASE) from None
