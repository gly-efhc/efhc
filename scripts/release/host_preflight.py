#!/usr/bin/env python3
"""Read-only host readiness checks for authenticated SFX apply.

Exact storage lower bounds are derived from the verified ZIP and existing
runtime. Cold image/build growth and actual production capacity still need
deployment-time sizing evidence; do not invent a fixed VPS hardware minimum.
"""
import argparse
import collections
import errno
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile


def command(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=15).strip()


def existing_parent(path):
    path = path.absolute()
    if path.is_symlink():
        raise ValueError("Каталог назначения является символьной ссылкой.")
    while not path.exists():
        path = path.parent
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise ValueError("Нет прав на каталог назначения.")
    return path


def free_ports():
    for family, address in ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::")):
        for kind, port in ((socket.SOCK_STREAM, 80), (socket.SOCK_STREAM, 443), (socket.SOCK_DGRAM, 443)):
            try:
                with socket.socket(family, kind) as sock:
                    if family == socket.AF_INET6:
                        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    sock.bind((address, port))
            except OSError as exc:
                if family == socket.AF_INET6 and exc.errno in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL, errno.EPROTONOSUPPORT):
                    continue
                raise ValueError(f"Порт {port} занят или недоступен.") from None


def network():
    targets = (
        ("registry-1.docker.io", "/v2/", {200, 401}),
        ("pypi.org", "/simple/", {200}),
        ("registry.npmjs.org", "/-/ping", {200}),
        ("download.docker.com", "/linux/ubuntu/dists/noble/Release", {200}),
    )
    for host, path, accepted in targets:
        try:
            request = urllib.request.Request("https://" + host + path, method="HEAD")
            with urllib.request.urlopen(request, timeout=10) as reply:
                status = reply.status
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
        except OSError:
            raise ValueError("Недоступен обязательный источник зависимостей: " + host) from None
        if status not in accepted:
            raise ValueError("Недоступен обязательный источник зависимостей: " + host)


def check(args):
    with zipfile.ZipFile(args.package) as archive:
        members = archive.infolist()
        unpacked = sum(item.file_size for item in members)
    packed = args.package.stat().st_size
    # Bound known source staging/retention, plus an estimate of the existing
    # application images and encrypted recovery staging on update.
    groups = collections.defaultdict(lambda: [0, 0, None])

    def reserve(path, size, inodes):
        path = existing_parent(path)
        key = path.stat().st_dev
        groups[key][0] += size
        groups[key][1] += inodes
        groups[key][2] = path

    reserve(args.home, unpacked + 2 * packed + args.backup_bytes, len(members) * 2 + 32)
    reserve(Path(tempfile.gettempdir()), unpacked, len(members) * 2 + 8)
    if args.profile == "production":
        if os.geteuid() != 0:
            raise ValueError("Для production требуются права root.")
        release = {}
        for line in Path("/etc/os-release").read_text().splitlines():
            if "=" in line:
                name, value = line.split("=", 1)
                release[name] = value.strip("\"'")
        if release.get("ID") != "ubuntu" or release.get("VERSION_ID") != "24.04":
            raise ValueError("Требуется Ubuntu 24.04 LTS.")
        if command("dpkg", "--print-architecture") not in {"amd64", "arm64"}:
            raise ValueError("Архитектура не поддерживается.")
        if not Path("/run/systemd/system").is_dir():
            raise ValueError("Systemd недоступен.")
        if command("timedatectl", "show", "--property=NTPSynchronized", "--value") != "yes":
            raise ValueError("Системное время не синхронизировано.")
        if args.mode == "install":
            free_ports()
        if shutil.which("docker"):
            command("docker", "compose", "version")
            docker_root = Path(command("docker", "--host", "unix:///var/run/docker.sock",
                                       "info", "--format", "{{.DockerRootDir}}"))
        elif args.mode == "update":
            raise ValueError("Docker недоступен для обновления.")
        else:
            docker_root = Path("/var/lib")
        reserve(docker_root, args.image_bytes + unpacked, len(members) + 16)
        network()
    memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    cpu = os.cpu_count()
    if not cpu or memory <= 0:
        raise ValueError("Не удалось определить ресурсы CPU/RAM.")
    disks = []
    for needed, inodes, path in groups.values():
        info = os.statvfs(path)
        available = info.f_bavail * info.f_frsize
        free = info.f_favail
        if available < needed or (info.f_files and free < inodes):
            raise ValueError("Недостаточно диска или свободных inode для известного объёма поставки.")
        disks.append({"available_bytes": available, "required_known_bytes": needed,
                      "free_inodes": free, "required_known_inodes": inodes})
    print("[EFHC] HOST_PREFLIGHT " + json.dumps({
        "cpu": cpu, "ram_bytes": memory, "storage": disks,
        "capacity_limit": "known source + supplied existing runtime estimate; cold build sizing deferred",
        "profile": args.profile, "mode": args.mode,
    }, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description="Проверка ресурсов до изменения установки")
    parser.add_argument("package", type=Path)
    parser.add_argument("home", type=Path)
    parser.add_argument("profile", choices=("local", "production"))
    parser.add_argument("mode", choices=("install", "update"))
    parser.add_argument("--image-bytes", type=int, default=0)
    parser.add_argument("--backup-bytes", type=int, default=0)
    args = parser.parse_args()
    try:
        if min(args.image_bytes, args.backup_bytes) < 0:
            raise ValueError("Некорректная оценка ресурсов.")
        check(args)
    except ValueError as exc:
        raise SystemExit("[EFHC] " + str(exc)) from None
    except (OSError, subprocess.SubprocessError, zipfile.BadZipFile):
        raise SystemExit("[EFHC] Не удалось подтвердить готовность ресурсов хоста.") from None


if __name__ == "__main__":
    main()
