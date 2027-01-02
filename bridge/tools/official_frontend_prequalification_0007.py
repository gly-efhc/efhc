"""Append to qualified official builder source before its final try:main block.

Runs only exact RELEASE frontend qualification, not packaging or transfer.
All npm children receive a minimal nonsecret environment.
"""
import platform
import time

QUALIFY_DEADLINE=time.monotonic()+270
QUALIFY_RECEIPT=".efhc-release-qualification.json"
# Official independently published signed SHASUMS, Node.js release 2026-12-09.
# See https://nodejs.org/en/blog/release/ and the exact release version below.
NODE_RELEASE=(24,24,0)
NODE_NPM_RELEASE=(11,21,3)
NODE_ARCHIVES={
    "x86_64":("x64","e18f625c59096773a08eabc889e41a9b44a265478ca3ad36441b66f8216dde17"),
    "aarch64":("arm64","1d72b6c0f94bed300f455af7a57c373b1b899cf6768c51176b336a200db5de31"),
}
NODE_ARCHIVE_LIMIT=64*1024*1024
NODE_EXPANDED_LIMIT=256*1024*1024

def node_version_parts(value, prefix=""):
    matched=re.fullmatch(re.escape(prefix)+r"([0-9]+)\.([0-9]+)\.([0-9]+)",value)
    return tuple(map(int,matched.groups())) if matched else None

def verify_node_archive(archive,digest):
    info=archive.lstat()
    if (not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=NODE_ARCHIVE_LIMIT
            or sha(archive)!=digest):
        raise ValueError()

def install_pinned_node(home):
    global PHASE
    PHASE="RELEASE_FRONTEND_NODE_DOWNLOAD"
    if platform.system()!="Linux" or platform.machine() not in NODE_ARCHIVES:
        raise ValueError()
    arch,digest=NODE_ARCHIVES[platform.machine()]
    version="v"+".".join(map(str,NODE_RELEASE))
    stem="node-"+version+"-linux-"+arch
    url="https://nodejs.org/dist/"+version+"/"+stem+".tar.xz"
    archive=home/"node-distribution.tar.xz"
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*_args,**_kw):return None
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    remaining=int(QUALIFY_DEADLINE-time.monotonic())
    if remaining<1:raise ValueError()
    print("EFHC_RELEASE_NODE_DISTRIBUTION",arch,flush=True)
    with opener.open(url,timeout=min(30,remaining)) as response,archive.open("xb") as stream:
        if response.status!=200:raise ValueError()
        size=0
        while True:
            if time.monotonic()>=QUALIFY_DEADLINE:raise ValueError()
            block=response.read(65536)
            if not block:break
            size+=len(block)
            if size>NODE_ARCHIVE_LIMIT:raise ValueError()
            stream.write(block)
    PHASE="RELEASE_FRONTEND_NODE_SHA256"
    verify_node_archive(archive,digest)
    PHASE="RELEASE_FRONTEND_NODE_EXTRACT"
    with tarfile.open(archive,"r:xz") as source:
        members=[];total=0
        for member in source:
            if (len(members)>=32768 or member.name!=stem and not member.name.startswith(stem+"/")
                    or not (member.isfile() or member.isdir() or member.issym() or member.islnk())):
                raise ValueError()
            total+=member.size
            if total>NODE_EXPANDED_LIMIT or time.monotonic()>=QUALIFY_DEADLINE:raise ValueError()
            members.append(member)
        source.extractall(home,members=members,filter="data")
    root=home/stem
    node=root/"bin/node"
    npm=root/"lib/node_modules/npm/bin/npm-cli.js"
    if (not stat.S_ISREG(node.lstat().st_mode) or not os.access(node,os.X_OK)
            or not stat.S_ISREG(npm.lstat().st_mode)):
        raise ValueError()
    print("EFHC_RELEASE_NODE_SHA256_PASS",digest,flush=True)
    return node,npm,digest


def qualification_step(label,args,root,environment,*,capture_output=False):
    global PHASE
    PHASE="RELEASE_FRONTEND_"+label
    remaining=int(QUALIFY_DEADLINE-time.monotonic())
    if remaining<1:raise ValueError()
    print("EFHC_RELEASE_QUALIFY_STEP",label,flush=True)
    result=subprocess.run(args,cwd=root,env=environment,stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture_output else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,timeout=remaining,check=False)
    if result.returncode!=0:
        print("EFHC_RELEASE_QUALIFY_STEP_FAILED",label,result.returncode,flush=True)
        raise ValueError()
    return result.stdout.decode("ascii").strip() if capture_output else None

def producer_schema(root):
    # The clean source's actual producer declares its emitted schema.
    # Compare the executed script with the pinned Git object before building.
    relative="frontend/pwa/build-release-pwa.mjs"
    producer=root/relative
    if not stat.S_ISREG(producer.lstat().st_mode):raise ValueError()
    raw=producer.read_bytes()
    if raw!=capture(["git","show","HEAD:"+relative]):raise ValueError()
    definitions=re.findall(rb'\bconst manifest\s*=\s*\{\s*schema\s*:\s*"([A-Z][A-Z0-9_]{1,63})"',raw)
    if len(definitions)!=1:raise ValueError()
    return definitions[0].decode("ascii")

def package_from_pristine(root,output,source,tree,version,series,patch,commit,source_lock):
    global PHASE
    PHASE="RELEASE_FRONTEND_BAKED_SERIES"
    predecessor=release_predecessor(version,series)
    if ((root/"VERSION").read_bytes()!=(version+"\n").encode()
            or (root/"backend/EFHC_PACKAGE_SERIES").read_bytes()!=(series+"\n").encode()
            or json.loads((root/"scripts/release/series_predecessor.json").read_bytes())!=predecessor):
        raise ValueError()
    frontend=root/"frontend"
    if not frontend.is_dir() or frontend.is_symlink():raise ValueError()
    receipt=output.parent/QUALIFY_RECEIPT
    if receipt.exists() or receipt.is_symlink():raise ValueError()
    PHASE="RELEASE_FRONTEND_PRODUCER"
    expected_schema=producer_schema(root)
    with tempfile.TemporaryDirectory(prefix="efhc-frontend-qualify-home-") as home:
        node,npm,node_digest=install_pinned_node(Path(home))
        node=str(node);npm=str(npm)
        npm_command=[node,npm]
        environment={"PATH":str(Path(node).parent)+os.pathsep+os.environ["PATH"],
            "HOME":home,"LC_ALL":"C","CI":"1",
            "NPM_CONFIG_USERCONFIG":str(Path(home)/"user-npmrc"),
            "NPM_CONFIG_GLOBALCONFIG":str(Path(home)/"global-npmrc"),
            "NPM_CONFIG_CACHE":str(Path(home)/"npm"),
            "NEXT_TELEMETRY_DISABLED":"1","NEXT_PUBLIC_API_PROXY_TARGET":"http://backend:8000"}
        actual_node=qualification_step("NODE24",[node,"--version"],frontend,environment,capture_output=True)
        node_version=node_version_parts(actual_node,"v")
        if node_version!=NODE_RELEASE:
            print("EFHC_RELEASE_QUALIFY_PINNED_NODE_REQUIRED",actual_node if node_version else "UNKNOWN",flush=True)
            raise ValueError()
        actual_npm=qualification_step("NPM",npm_command+["--version"],frontend,environment,capture_output=True)
        if node_version_parts(actual_npm)!=NODE_NPM_RELEASE:raise ValueError()
        qualification_step("INSTALL",npm_command+["ci","--ignore-scripts","--no-audit","--no-fund"],frontend,environment)
        (frontend/".efhc-build-id").write_bytes((source+"\n").encode("ascii"))
        qualification_step("BUILD",npm_command+["run","build"],frontend,environment)
        qualification_step("PWA",[node,"pwa/build-release-pwa.mjs"],frontend,environment)
        qualification_step("WALLET",npm_command+["run","test:tonconnect-update-acceptance"],frontend,environment)
        PHASE="RELEASE_FRONTEND_OUTPUT"
        manifest_path=frontend/"public/pwa-build.json"
        if (not stat.S_ISREG(manifest_path.lstat().st_mode)
                or not 0<manifest_path.stat().st_size<=8*1024*1024):
            raise ValueError()
        manifest=json.loads(manifest_path.read_bytes())
        if (manifest.get("schema")!=expected_schema
                or manifest.get("source_commit")!=source
                or manifest.get("next_build_id")!=source
                or manifest.get("generated_from")!="actual_next_server_static_build"
                or manifest.get("static_export") is not False
                or not valid(manifest.get("build_id"),24)
                or not isinstance(manifest.get("public_routes"),list)
                or not manifest["public_routes"]):raise ValueError()
        result={"status":"RELEASE_FRONTEND_QUALIFIED","source_sha":source,"source_tree":tree,
            "version":version,"series":series,"node":actual_node,"npm":actual_npm,"node_archive_sha256":node_digest,
            "build":"PASS","pwa":"PASS","wallet":"PASS","pwa_build":manifest["build_id"],
            "route_count":len(manifest["public_routes"])}
        with receipt.open("xb") as stream:stream.write(serial(result))
        print("EFHC_RELEASE_FRONTEND_QUALIFIED",json.dumps(result,separators=(",",":")),flush=True)
