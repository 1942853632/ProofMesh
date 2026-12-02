"""Release discovery, trusted installation, and draining across client transports."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request, urlopen

import pytest

from proofmesh import __version__, cli, server, updater, worker
from proofmesh.db import ProofMeshDB
from proofmesh.rpc import tools_fingerprint
from proofmesh.verifier import VerifyResult
from proofmesh.verifier_pool import RemoteVerifier
from test_mcp_and_merger import http, rpc
from test_v02_ops import svc, team_server
from test_v20a_multi_planner_dispatch import roster


def test_version_and_source(tmp_path):
    assert updater.parse_semver("v2.7.0") == (2, 7, 0)
    assert updater.normalize_version("v2.7.0") == "2.7.0"
    assert updater.is_newer_version("2.7.0", "v2.10.0")
    for target in ("unknown", " 2.7.0", "2.7.0\n", "2.07.0", "2.7", "2.7.0+x", "2.7.0;echo", None, 2):
        assert updater.parse_semver(target) is None
        assert not updater.is_newer_version("2.7.0", target)
        with pytest.raises(ValueError):
            updater.build_upgrade_spec(target)
    assert not updater.is_newer_version("2.7.0", "v2.7.0")
    assert not updater.is_newer_version("unknown", "2.7.0")
    assert updater.build_upgrade_spec("v2.7.0") == "git+https://github.com/zhu-chen/ProofMesh.git@v2.7.0"
    for source in ("git+https://example.org/team/pm/", "https://example.org/team/pm"):
        assert updater.build_upgrade_spec("2.7.0", source) == "git+https://example.org/team/pm@v2.7.0"
    assert updater.build_upgrade_spec(None, tmp_path) == str(tmp_path.resolve())
    with pytest.raises(ValueError):
        updater.build_upgrade_spec("bad", tmp_path)


@pytest.mark.parametrize("source", [
    "http://example.org/pm", "file:///tmp/project", "ssh://git@example.org/pm", "--index-url",
    "https://user:pass@example.org/pm", "git+https://example.org/repo@main",
    "https:///repo", "https://example.org:bad/repo", "https://example.org/a b",
    "https://example.org/repo;ls", "https://example.org/$(echo)", "https://example.org/back`tick",
    "https://example.org/repo#subdirectory=other", "https://example.org/repo%40main",
])
def test_reject_unsafe_source(source):
    with pytest.raises(ValueError):
        updater.build_upgrade_spec("1.0.0", source)
    with pytest.raises(ValueError):
        worker.VerifierWorker("http://localhost", update_source=source)


@pytest.mark.parametrize(("pip_status", "check_status", "version", "ok"), [
    (0, 0, "2.7.0", True), (1, 0, "", False), (0, 1, "", False), (0, 0, "2.6.0", False),
])
def test_upgrade_subprocesses(pip_status, check_status, version, ok):
    calls = []

    def runner(cmd, **options):
        calls.append(cmd)
        assert options["capture_output"] and options["text"] and not options["check"]
        assert not options.get("shell")
        if len(calls) == 1:
            return subprocess.CompletedProcess(cmd, pip_status, "", "pip unavailable")
        assert Path(options["cwd"]).is_dir() and not list(Path(options["cwd"]).iterdir())
        assert "PYTHONPATH" not in options["env"]
        return subprocess.CompletedProcess(cmd, check_status, version + "\n", "import failed")

    result = updater.perform_upgrade("v2.7.0", python_executable="py", runner=runner)
    assert result["ok"] is ok and result["previous_version"] == __version__ and result["target_version"] == "2.7.0"
    assert calls[0] == ["py", "-m", "pip", "install", "--quiet", "--upgrade", updater.build_upgrade_spec("2.7.0")]
    if pip_status:
        assert len(calls) == 1 and result["error"] == "pip unavailable"
    else:
        assert calls[1:] == [["py", "-c", "import proofmesh; print(proofmesh.__version__)"]]
        if check_status:
            assert result["error"] == "import failed"
        else:
            assert result["installed_version"] == version
            assert bool(result["error"]) != ok


def test_role_fingerprints_and_heartbeat(svc):
    keys, tokens = roster(lead="planner", peer="prover", gpu="verifier")
    svc.verifier = RemoteVerifier(svc.db, "mock")
    with team_server(svc, tokens) as base:
        for member, role in (("lead", "planner"), ("peer", "prover")):
            health = json.loads(http(base, "/api/health", token=keys[member])[1])
            listed = json.loads(http(base, "/mcp", rpc("tools/list"), keys[member])[1])["result"]["tools"]
            canonical = json.dumps(sorted(listed, key=lambda tool: tool["name"]),
                                   separators=(",", ":"), sort_keys=True, ensure_ascii=False)
            digest = hashlib.sha256(canonical.encode()).hexdigest()[:16]
            assert health["version"] == __version__ and health["tools_fingerprint"] == digest == tools_fingerprint(role)
            for message, status in [(rpc("initialize"), 200), (rpc("notifications/initialized", id=None), 202)]:
                headers = {"Authorization": "Bearer " + keys[member], "Content-Type": "application/json"}
                req = Request(base + "/mcp", json.dumps(message).encode(), headers=headers)
                with urlopen(req) as response:
                    assert response.status == status
                    assert response.headers["X-ProofMesh-Version"] == __version__
                    assert response.headers["X-ProofMesh-Tools-Hash"] == digest
                    if status == 200:
                        assert json.load(response)["result"]["capabilities"]["tools"]["listChanged"] is True
        assert tools_fingerprint() != tools_fingerprint("prover")
        msg = dict(worker_id="worker-1", worker_version="2.6.0", backend="mock")
        ack = json.loads(http(base, "/api/verifiers/heartbeat", msg, keys["gpu"])[1])
        assert ack["host_version"] == __version__ and ack["update_available"] and ack["target_tag"] == "v" + __version__
        snap = json.loads(http(base, "/api/cluster/live", token=keys["peer"])[1])
        assert snap["runtime"]["version"] == __version__
        entry = snap["leaderboards"]["verifiers"][0]
        assert entry["worker_version"] == "2.6.0" and entry["update_available"]
        alert, = [a for a in snap["alerts"] if a["code"] == "WORKER_OUTDATED"]
        assert alert["severity"] == "info" and "worker-1" in alert["message"]
    with pytest.raises(ValueError, match="worker_version"):
        svc.verifier.record_heartbeat("w", trusted=True, backend="mock", worker_version="界" * 14)


def test_migrate_v26_worker(tmp_path):
    path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("""CREATE TABLE verifier_workers (worker_id TEXT PRIMARY KEY, member_id TEXT, backend TEXT NOT NULL,
            max_concurrency INTEGER DEFAULT 1, active_jobs INTEGER DEFAULT 0, capabilities TEXT DEFAULT '{}',
            last_heartbeat_at REAL, jobs_completed INTEGER DEFAULT 0, jobs_failed INTEGER DEFAULT 0,
            total_compile_ms INTEGER DEFAULT 0)""")
        conn.execute("INSERT INTO verifier_workers(worker_id,backend,last_heartbeat_at) VALUES('original','mock',0)")
        conn.commit()
    for _ in range(2):
        with closing(ProofMeshDB(path)) as db:
            entry, = RemoteVerifier(db).pool_status()["workers"]
            assert entry["worker_id"] == "original" and entry["worker_version"] == "unknown"
            assert not entry["update_available"]


@pytest.mark.parametrize("success", [True, False])
def test_worker_drains_claim_then_compile(success, tmp_path):
    claiming, release_claim, compiling, finish, completed, upgraded, restarted, resumed = [
        threading.Event() for _ in range(8)]
    attempts = []
    claims = []
    target = "9.0.0"

    def upgrade(version, *, source):
        attempts.append((version, source, w._active, completed.is_set()))
        upgraded.set()
        return {"ok": success, "error": "pip unavailable"}

    def restart():
        assert all(not thread.is_alive() for thread in w._threads if thread is not threading.current_thread())
        restarted.set()

    w = worker.VerifierWorker("http://localhost", auto_update=True, update_source=tmp_path, backend="mock",
                              poll_wait=0, heartbeat_interval=0.03, upgrader=upgrade, reexec=restart)

    def post(path, payload, timeout=None):
        if path == "heartbeat":
            assert payload["worker_version"] == __version__
            assert claiming.wait(3)
            return dict(host_version=target, update_available=True, source="https://untrusted.invalid/x")
        if path == "jobs/claim":
            claims.append(path)
            if len(claims) == 1:
                claiming.set()
                assert release_claim.wait(3)
                return {"job": dict(job_id="j", lease_ttl=60, lease_epoch=1)}
            resumed.set()
            return {"job": None}
        assert path == "jobs/j/complete"
        completed.set()
        return {}

    def execute(job):
        compiling.set()
        assert finish.wait(3)
        return VerifyResult.failure("mock", "diagnostic")

    w._post, w._execute = post, execute
    try:
        w.start()
        assert claiming.wait(3)
        deadline = time.monotonic() + 3
        while not w._pending_update and time.monotonic() < deadline:
            time.sleep(.005)
        assert w._pending_update == target and not w.run_once() and len(claims) == 1
        assert not upgraded.is_set()
        release_claim.set()
        assert compiling.wait(3) and not w.run_once() and not upgraded.is_set()
        finish.set()
        assert upgraded.wait(3)
        if success:
            assert restarted.wait(3) and w.stop_event.is_set() and len(claims) == 1
        else:
            assert resumed.wait(3) and not w.stop_event.is_set() and not restarted.is_set()
            assert w._update_cooldown_until > time.monotonic()
            w._heartbeat()
            assert w._pending_update is None
        assert attempts == [(target, tmp_path, 0, True)]
    finally:
        release_claim.set()
        finish.set()
        w.stop()


def test_cli_discovery_and_local_source(svc, monkeypatch, tmp_path, capsys):
    keys, tokens = roster(peer="prover")
    monkeypatch.setenv("PROOFMESH_PUBLIC_DASHBOARD", "1")
    monkeypatch.delenv("PROOFMESH_TOKEN", raising=False)
    monkeypatch.setattr(cli, "__version__", "2.6.0")
    with team_server(svc, tokens) as base:
        for auth in ([], ["--token", keys["peer"]]):
            assert cli.main(["upgrade", "--url", base, "--check", "--json", *auth]) == 0
            result = json.loads(capsys.readouterr().out)
            assert result["target_version"] == __version__ and result["update_available"]
    calls = []
    def install(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "2.7.0.dev1", "")
    monkeypatch.setattr(updater.subprocess, "run", install)
    assert cli.main(["upgrade", "--source", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["installed_version"] == "2.7.0.dev1"
    assert len(calls) == 2 and calls[0][-1] == str(tmp_path.resolve())
    assert cli.main(["upgrade"]) == 1
    assert "requires" in capsys.readouterr().err


def test_stdio_hot_tool_list(svc, monkeypatch):
    hashes = iter(["a", "b", "b", "c", "c", "d"])
    monkeypatch.setattr(server, "tools_fingerprint", lambda role, approval: next(hashes))
    messages = [rpc("initialize"), rpc("ping"), rpc("ping"), rpc("tools/list"), rpc("ping"),
                rpc("notifications/initialized", id=None)]
    with team_server(svc) as base:
        proxy = subprocess.run([sys.executable, "-m", "proofmesh.mcp_stdio", "--url", base + "/mcp"],
                               input="".join(json.dumps(msg) + "\n" for msg in messages), text=True,
                               capture_output=True, timeout=10, check=True)
    lines = [json.loads(line) for line in proxy.stdout.splitlines()]
    note = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
    assert [i for i, line in enumerate(lines) if line == note] == [2, 6]
    assert ["result" in line for line in lines if line != note] == [True] * 5


def test_public_cache(svc, monkeypatch):
    keys, tokens = roster(peer="prover")
    monkeypatch.setenv("PROOFMESH_PUBLIC_DASHBOARD", "1")
    monkeypatch.setenv("PROOFMESH_PUBLIC_LIVE_CACHE_SECONDS", "0.25")
    calls = []
    def snapshot(*, host_started_at, public):
        calls.append(public)
        return {"text": keys["peer"] if public else "private", "serial": len(calls)}
    monkeypatch.setattr(svc, "get_cluster_live", snapshot)
    with team_server(svc, tokens) as base:
        def read(token=None):
            return http(base, "/api/cluster/live", token=token)[1]
        first = read()
        assert b"[redacted]" in first
        assert b"private" in read(keys["peer"])
        assert first == read() and calls == [True, False]
        time.sleep(.26)
        assert first != read() and calls == [True, False, True]


@pytest.mark.parametrize("platform", ["nt", "posix"])
def test_restart_preserves_worker_arguments(monkeypatch, platform, tmp_path):
    argv = ["--url", "http://localhost", "--auto-update", "--update-source", str(tmp_path), "--only-own"]
    w = worker.VerifierWorker("http://localhost", argv=argv, backend="mock")
    calls = []
    env = dict(os.environ, PYTHONPATH="old-checkout")
    def execv(executable, command):
        calls.append((command, env))
        assert executable == sys.executable
    def popen(command, *, env):
        calls.append((command, env))
    monkeypatch.setattr(worker, "os", SimpleNamespace(name=platform, environ=env, execv=execv))
    monkeypatch.setattr(worker.subprocess, "Popen", popen)
    w._restart()
    (command, child_env), = calls
    assert command == [sys.executable, "-m", "proofmesh.cli", "verifier-worker", *argv]
    assert "PYTHONPATH" not in child_env and child_env["PYTHONSAFEPATH"] == "1"
