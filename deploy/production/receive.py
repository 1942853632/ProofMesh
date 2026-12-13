#!/usr/bin/env python3
"""Forced SSH command. Install outside the checkout, owned by root (see README)."""
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

BASE = Path("/opt/proofmesh/production")
PUBLIC = "https://proofmesh.goldbach.tech"
SHA = re.compile("[a-f0-9]{40}")


def read(path):
    return json.loads(path.read_text())


def unpack(stream, dest):
    """Accept regular files only. Never extract links, metadata or absolute paths."""
    remaining = 512 * 1024 * 1024
    with tarfile.open(fileobj=stream, mode="r|gz") as archive:
        for item in archive:
            name = Path(item.name)
            if name.is_absolute() or ".." in name.parts:
                raise ValueError("unsafe archive path")
            if item.isdir():
                continue
            remaining -= item.size
            if not item.isfile() or item.size < 0 or remaining < 0:
                raise ValueError("invalid release entry or size")
            if name.parts[0] not in {"web", "client", "worker"} and str(name) not in {
                "bin/pm-host", "release.json", "manifest.json"
            }:
                raise ValueError("unexpected release entry")
            path = dest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                shutil.copyfileobj(archive.extractfile(item), out)
    (dest / "bin/pm-host").chmod(0o755)


def check_release(path, sha):
    info = read(path / "release.json")
    worker = read(path / "worker/worker-bundle.json")
    if info["engine"] != sha or worker["engine_commit"] != sha or worker["engine_version"] != info["version"]:
        raise ValueError("Host and Worker identity mismatch")
    client = read(path / "client/client-bundle.json")
    if client["client_version"] != info["client_version"] or "channel" in client:
        raise ValueError("unexpected client bundle")
    for file in ("web/index.html", "client/install.sh", "client/install.ps1", "client/client.pyz",
                 "client/client.pyz.sha256", "worker/worker.pyz", "bin/pm-host"):
        if not (path / file).stat().st_size:
            raise ValueError(f"empty asset: {file}")


def preflight(path):
    # Root-owned local PG service definition, never receive a DSN over SSH.
    database = "service=proofmesh-production"
    sql = "SELECT version, name, checksum FROM schema_migrations ORDER BY version"
    rows = subprocess.check_output(
        ["psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-d", database, "-c", sql], text=True
    ).splitlines()
    manifest = read(path / "manifest.json")
    expected = ["|".join((str(m["version"]), m["name"], m["checksum"]))
                for m in [manifest["baseline"], *manifest["migrations"]]]
    if rows != expected:
        raise RuntimeError("schema mismatch: require an approved migration before cutover")
    backups = BASE / "backups"
    backups.mkdir(mode=0o700, exist_ok=True)
    snapshot = backups / f"{time.time_ns()}-{path.name}.dump"
    subprocess.run(["pg_dump", "-Fc", "-f", snapshot, database], check=True)
    subprocess.run(["pg_restore", "--list", snapshot], stdout=subprocess.DEVNULL, check=True)


def switch(link, target):
    pending = link.with_suffix(".next")
    if pending.is_symlink():
        pending.unlink()
    pending.symlink_to(target)
    os.replace(pending, link)


def fetch(url):
    with urlopen(url, timeout=5) as response:
        if response.url != url:
            raise ValueError("unexpected redirect")
        return response.read()


def check_mcp(target):
    messages = [
        {"jsonrpc": "2.0", "id": i, "method": method, "params": {}}
        for i, method in enumerate(("initialize", "tools/list"), 1)
    ]
    proxy = subprocess.run(
        ["runuser", "-u", "proofmesh-smoke", "--", "/usr/bin/python3", "-I",
         target / "client/client.pyz", "mcp", "--url", PUBLIC + "/mcp",
         "--token-file", "/etc/proofmesh/production-smoke.token"],
        cwd="/", env={"PATH": "/usr/bin:/usr/sbin"}, text=True, capture_output=True,
        input="".join(json.dumps(message) + "\n" for message in messages), timeout=30, check=True,
    )
    responses = [json.loads(line) for line in proxy.stdout.splitlines()]
    results = {r["id"]: r["result"] for r in responses if "result" in r}
    tools = {tool["name"] for tool in results.get(2, {}).get("tools", [])}
    if 1 not in results or not {"claim_next_node", "verify_draft", "get_verification_job"} <= tools:
        raise RuntimeError("public MCP did not expose the participant contract")


def verify(component, target):
    if component == "host":
        pid = subprocess.check_output(
            ["systemctl", "show", "pm-host.service", "-p", "MainPID", "--value"], text=True
        ).strip()
        if not (target / "bin/pm-host").samefile(f"/proc/{pid}/exe"):
            raise RuntimeError("pm-host.service is not running the selected binary")
        subprocess.run(["systemctl", "is-active", "--quiet", "proofmesh-compat-v3.service"], check=True)
        for origin in ("http://127.0.0.1:8788", PUBLIC):
            runtime = json.loads(fetch(origin + "/api/runtime"))
            if runtime["version"] != read(target / "release.json")["version"]:
                raise RuntimeError("wrong runtime version")
            json.loads(fetch(origin + "/api/cluster/live?public=1"))
        # Device registration capability, without creating accounts or leases.
        json.loads(fetch(PUBLIC + "/api/github/join"))
        check_mcp(target)
    else:
        for route, file in [("/", "web/index.html"), ("/client-bundle.json", "client/client-bundle.json"),
                            ("/install.sh", "client/install.sh"), ("/install.ps1", "client/install.ps1"),
                            ("/client.pyz", "client/client.pyz")]:
            if fetch(PUBLIC + route) != (target / file).read_bytes():
                raise RuntimeError(f"production content mismatch at {route}")


def activate(component, target):
    link = BASE / component
    old = link.resolve(strict=True)
    if old == target:
        verify(component, target)
        return
    switch(BASE / (component + "-previous"), old)
    switch(link, target)
    try:
        if component == "host":
            subprocess.run(["systemctl", "restart", "pm-host.service"], check=True)
        for attempt in range(10):
            try:
                verify(component, target)
                return
            except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError):
                if attempt == 9:
                    raise
                time.sleep(2)
    except BaseException:
        switch(link, old)
        if component == "host":
            subprocess.run(["systemctl", "restart", "pm-host.service"], check=True)
            subprocess.run(["systemctl", "is-active", "--quiet", "pm-host.service"], check=True)
        raise


def receive(command, stream):
    host = BASE / "host"
    current = read(host / "release.json")["engine"]
    if command == "status" and SHA.fullmatch(current):
        print(current)
        return
    action, previous, sha = command.split()
    if not SHA.fullmatch(sha) or not SHA.fullmatch(previous):
        raise ValueError("invalid release identity")
    target = BASE / "releases" / sha
    if action == "assets":
        if current != sha or host.resolve() != target:
            raise RuntimeError("refusing assets for an inactive host")
        verify("host", target)
        activate("assets", target)
        return
    if action != "host" or previous != current:
        raise RuntimeError("unexpected command or production has advanced")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "content"
        stage.mkdir()
        unpack(stream, stage)
        check_release(stage, sha)
        if target.exists():
            # Retry only the same combination, never overwrite a live tree.
            files = {p.relative_to(stage) for p in stage.rglob("*") if p.is_file()}
            existing = {p.relative_to(target) for p in target.rglob("*") if p.is_file()}
            if files != existing or any((stage / p).read_bytes() != (target / p).read_bytes() for p in files):
                raise RuntimeError("different files for existing release")
        else:
            stage.rename(target)
    if current != sha:
        preflight(target)
    activate("host", target)


if __name__ == "__main__":
    os.umask(0o022)
    with (BASE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        receive(os.environ["SSH_ORIGINAL_COMMAND"], sys.stdin.buffer)
