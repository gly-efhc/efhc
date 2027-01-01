"""Portable fixture: actual container peer via the existing readonly bind."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading

from backup_broker import Broker, backend_process_matches, checked_dir


def docker(*args):
    return subprocess.check_output(
        ["docker", *args], text=True, timeout=30
    ).strip()


class StatusOnly:
    # No real DB, backup key, archive, or operation in this fixture.
    def active(self):
        return None

    def clean(self):
        pass


PROBE = """
import json, os, socket, sys
path = '/run/efhc-storage/backup.sock'
assert not os.path.exists('/var/run/docker.sock')
client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
client.settimeout(5)
try:
    client.connect(path)
    endpoint = sys.argv[2].encode('ascii') if len(sys.argv) > 2 else b'/backup/status'
    client.sendall(b'GET ' + endpoint + b' HTTP/1.1\\r\\nHost: local\\r\\nConnection: close\\r\\n\\r\\n')
    result = bytearray()
    while block := client.recv(4096):
        result.extend(block)
except OSError:
    result = bytearray()
finally:
    client.close()
if sys.argv[1] == 'allow':
    assert os.getuid() > 0 and os.getgid() > 0
    identity_root = os.stat('/app/backend')
    assert identity_root.st_uid == 0 and not identity_root.st_mode & 0o022
    headers, payload = result.split(b'\\r\\n\\r\\n', 1)
    assert headers.startswith(b'HTTP/1.1 200 ')
    if len(sys.argv) > 2:
        assert json.loads(payload) == {'source_sha': sys.argv[3], 'image_digest': sys.argv[4]}
    else:
        assert json.loads(payload) == {'available': True, 'active_job': None}
else:
    assert os.getuid() == 0
    assert not result
"""


def main():
    project = sys.argv[1]
    assert os.geteuid() == 0
    assert project == "efhc-portable-fixture"
    ids = docker(
        "ps", "--filter", f"label=com.docker.compose.project={project}",
        "--filter", "label=com.docker.compose.service=backend",
        "--no-trunc", "--format", "{{.ID}}",
    ).splitlines()
    assert len(ids) == 1
    container = ids[0]
    # Confirm the same ID also comes from the actual managed Compose path.
    compose_id = sys.argv[2]
    assert re.fullmatch(r"[0-9a-f]{12,64}", compose_id)
    assert container.startswith(compose_id)
    assert re.fullmatch(r"[0-9a-f]{64}", container)
    row, = json.loads(docker("inspect", container))
    assert row["Config"]["User"] == "efhc"
    assert row["State"]["Running"]
    pid = row["State"]["Pid"]
    assert pid > 0
    status = dict(line.split(":", 1) for line in
                  Path(f"/proc/{pid}/status").read_text().splitlines()
                  if ":" in line)
    uid, gid = [int(status[key].split()[1]) for key in ("Uid", "Gid")]
    assert uid > 0 and gid > 0
    assert backend_process_matches(pid, uid, gid, container)
    assert not backend_process_matches(os.getpid(), uid, gid, container)
    root = checked_dir(Path("/run/efhc-storage"), 0, private=False)
    directory = checked_dir(root / project, 0, private=False)
    mount, = row["Mounts"]
    assert mount["Source"] == str(directory)
    assert mount["Destination"] == "/run/efhc-storage" and not mount["RW"]
    path = directory / "backup.sock"
    assert not path.exists() and not path.is_symlink()
    source = re.fullmatch(r"efhc-backend:([0-9a-f]{40})", row["Config"]["Image"])
    assert source is not None
    image = row["Image"]
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", image)
    with Broker(path, StatusOnly(), uid, gid, container, backend_pid=pid,
                project=project) as server:
        server.server_bind()
        try:
            os.chown(path, 0, gid)
            os.chmod(path, 0o660)
            assert stat.S_IMODE(path.stat().st_mode) == 0o660
            server.server_activate()
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                docker("exec", container, "python", "-c", PROBE, "allow")
                docker("exec", "--user", "0", container, "python", "-c", PROBE, "deny")
                docker("exec", container, "python", "-c", PROBE, "allow",
                       "/telemetry/backend-image", source.group(1), image)
                docker("exec", "--user", "0", container, "python", "-c", PROBE, "deny",
                       "/telemetry/backend-image")
            finally:
                server.shutdown()
                worker.join(timeout=10)
        finally:
            path.unlink(missing_ok=True)
    print("PORTABLE_BACKUP_BROKER_PASS readonly=true peer=true wrong_uid_denied=true no_docker_socket=true")


if __name__ == "__main__":
    main()
