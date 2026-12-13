"""Production invariants, with a disposable filesystem and no deployment access."""
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/production"))
import plan
if sys.platform != "win32":
    import receive
sys.path.pop(0)

ROOT = Path(__file__).resolve().parents[1]
linux = pytest.mark.skipif(sys.platform == "win32", reason="Linux forced SSH command")


def test_production_contract():
    pins = plan.plan(ROOT)
    assert pins["image"].endswith((ROOT / "deploy/verifier/release-tag").read_text().strip())
    workflow = yaml.load((ROOT / ".github/workflows/production.yml").read_text(), Loader=yaml.BaseLoader)
    assert workflow["on"]["push"]["branches"] == ["main"]
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    assert jobs["publish"]["environment"] == "production"
    assert "github.event_name == 'push'" in jobs["publish"]["if"]
    assert "release-gate" in jobs["publish"]["needs"]
    assert set(jobs["release-gate"]["needs"]) == {"core", "rust", "integration", "web"}
    assert set(jobs["integration"]["needs"]) == {"plan", "host", "client"}


def test_version_drift_blocks_release(tmp_path):
    for name, data in {
        "pyproject.toml": '[project]\nversion = "3.1.0"',
        "rust/Cargo.toml": '[workspace.package]\nversion = "3.1.0"',
        "proofmesh/__init__.py": '__version__ = "3.1.0"',
        "rust/crates/pm-domain/src/lib.rs": 'pub const HOST_VERSION: &str = "3.1.0";',
    }.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
    assert plan.release_version(tmp_path) == "3.1.0"
    path.write_text('pub const HOST_VERSION: &str = "3.0.0";')
    with pytest.raises(ValueError, match="does not advertise"):
        plan.release_version(tmp_path)


@linux
@pytest.mark.parametrize("component", ["assets", "host"])
def test_failed_switch_restores_only_affected_link(tmp_path, monkeypatch, component):
    monkeypatch.setattr(receive, "BASE", tmp_path)
    old = tmp_path / "previous"
    old.mkdir()
    for name in ("host", "assets"):
        (tmp_path / name).symlink_to(old)
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, check: calls.append(args))
    monkeypatch.setattr(receive.time, "sleep", lambda _: None)

    def broken(*args):
        raise RuntimeError("unhealthy")

    monkeypatch.setattr(receive, "verify", broken)
    with pytest.raises(RuntimeError, match="unhealthy"):
        receive.activate(component, tmp_path / "new")
    assert (tmp_path / "host").resolve() == (tmp_path / "assets").resolve() == old
    restarts = [cmd for cmd in calls if cmd[1] == "restart"]
    assert len(restarts) == (2 if component == "host" else 0)


@linux
def test_schema_mismatch_stops_before_backup_or_switch(monkeypatch, tmp_path):
    manifest = ROOT / "proofmesh/schema/sql/manifest.json"
    (tmp_path / "manifest.json").write_bytes(manifest.read_bytes())
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: "0|base-ddl|\n")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected side effect"))
    with pytest.raises(RuntimeError, match="schema mismatch"):
        receive.preflight(tmp_path)


@linux
def test_reject_stale_host_and_assets(tmp_path, monkeypatch):
    monkeypatch.setattr(receive, "BASE", tmp_path)
    (tmp_path / "host").mkdir()
    (tmp_path / "host/release.json").write_text(json.dumps({"engine": "a"*40}))
    for action in ("host", "assets"):
        with pytest.raises(RuntimeError):
            receive.receive(f"{action} {'b'*40} {'c'*40}", io.BytesIO())


@linux
@pytest.mark.parametrize("name", ["../outside", "/outside", "web/link"])
def test_reject_archive_escape(tmp_path, name):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        item = tarfile.TarInfo(name)
        if name == "web/link":
            item.type = tarfile.SYMTYPE
            item.linkname = "/"
        archive.addfile(item)
    stream.seek(0)
    with pytest.raises(ValueError):
        receive.unpack(stream, tmp_path)

@linux
def test_mcp_gate_demands_draft_tools_without_claiming(monkeypatch, tmp_path):
    def run(command, **kwargs):
        assert command[:3] == ["runuser", "-u", "proofmesh-smoke"]
        methods = [json.loads(line)["method"] for line in kwargs["input"].splitlines()]
        assert methods == ["initialize", "tools/list"]
        return subprocess.CompletedProcess(command, 0, '{"id":1,"result":{}}\n{"id":2,"result":{"tools":[]}}')

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError, match="public MCP"):
        receive.check_mcp(tmp_path)
