"""Append to qualified official builder source before its final try:main block.

Runs only exact RELEASE frontend qualification, not packaging or transfer.
All npm children receive a minimal nonsecret environment.
"""
import time

QUALIFY_DEADLINE=time.monotonic()+270
QUALIFY_RECEIPT=".efhc-release-qualification.json"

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
    PHASE="RELEASE_FRONTEND_NODE24"
    node=shutil.which("node");npm=shutil.which("npm")
    if not node or not npm:
        print("EFHC_RELEASE_QUALIFY_TOOLCHAIN_UNAVAILABLE",flush=True)
        raise ValueError()
    with tempfile.TemporaryDirectory(prefix="efhc-frontend-qualify-home-") as home:
        environment={"PATH":os.environ["PATH"],"HOME":home,"LC_ALL":"C","CI":"1",
            "NPM_CONFIG_USERCONFIG":str(Path(home)/"user-npmrc"),
            "NPM_CONFIG_GLOBALCONFIG":str(Path(home)/"global-npmrc"),
            "NPM_CONFIG_CACHE":str(Path(home)/"npm"),
            "NEXT_TELEMETRY_DISABLED":"1","NEXT_PUBLIC_API_PROXY_TARGET":"http://backend:8000"}
        actual_node=qualification_step("NODE24",[node,"--version"],frontend,environment,capture_output=True)
        node_version=re.fullmatch(r"v([0-9]+)\.([0-9]+)\.([0-9]+)",actual_node)
        if node_version is None or int(node_version.group(1))!=24:
            print("EFHC_RELEASE_QUALIFY_NODE24_REQUIRED",actual_node if node_version else "UNKNOWN",flush=True)
            raise ValueError()
        actual_npm=qualification_step("NPM",[npm,"--version"],frontend,environment,capture_output=True)
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",actual_npm):raise ValueError()
        qualification_step("INSTALL",[npm,"ci","--ignore-scripts","--no-audit","--no-fund"],frontend,environment)
        (frontend/".efhc-build-id").write_bytes((source+"\n").encode("ascii"))
        qualification_step("BUILD",[npm,"run","build"],frontend,environment)
        qualification_step("PWA",[node,"pwa/build-release-pwa.mjs"],frontend,environment)
        qualification_step("WALLET",[npm,"run","test:tonconnect-update-acceptance"],frontend,environment)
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
            "version":version,"series":series,"node":actual_node,"npm":actual_npm,
            "build":"PASS","pwa":"PASS","wallet":"PASS","pwa_build":manifest["build_id"],
            "route_count":len(manifest["public_routes"])}
        with receipt.open("xb") as stream:stream.write(serial(result))
        print("EFHC_RELEASE_FRONTEND_QUALIFIED",json.dumps(result,separators=(",",":")),flush=True)
