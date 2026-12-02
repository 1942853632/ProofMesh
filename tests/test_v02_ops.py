import json
import os
import shutil
import subprocess
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.error import HTTPError

import pytest

from test_v28_p0_security_2_4 import build_fixture

from proofmesh import import_gap
from proofmesh.db import ProofMeshDB
from proofmesh.demo_task import MODULE
from proofmesh.server import ProofMeshHTTPServer
from proofmesh.service import ProofMeshService
from proofmesh.verifier import Verifier, run_toolkit_guards
from test_mcp_and_merger import http, rpc


@pytest.fixture
def svc(tmp_path):
    with closing(ProofMeshDB(tmp_path / "db")) as db:
        yield ProofMeshService(db, Verifier("mock"))


def children(*names):
    return [{"node_id": name, "statement": "True"} for name in names]


def test_replace_dead_subtree(svc, checked_failure):
    svc.create_task(MODULE, "True", task_id="toy", root_node_id="root",
                    child_specs=children("left", "right"), glue_proof="by exact left")
    svc.claim_node("left", "one")
    svc.submit_refinement("left", "one", children("stuck", "leased"), "by exact stuck")
    svc.claim_node("leased", "worker")
    for family in ("a", "b"):
        svc.claim_node("stuck", family, family)
        checked_failure(svc, "stuck")
        outcome = svc.report_failure("stuck", family, "STATEMENT_FALSE", "counterexample")
    assert outcome["status"] == "NEEDS_REPLAN"
    with pytest.raises(ValueError, match="bound by parent glue"):
        svc.replan_node("stuck", new_statement="False")
    with pytest.raises(ValueError, match="frozen root"):
        svc.replan_node("root", new_statement="False")
    recovered = svc.replan_node("stuck")
    revived = next(n for n in recovered["nodes"] if n["node_id"] == "stuck")
    assert (revived["version"], revived["status"], revived["negative_cache"]) == (2, "OPEN", [])
    with pytest.raises(ValueError):
        svc.replan_node("left", child_specs=children("newA", "newB"), glue_proof="by fail")
    assert svc.submit_proof("leased", "worker", "by fail")["ok"] is False
    overview = svc.replan_node("root", child_specs=children("newA", "newB"), glue_proof="by exact newA")
    for n in overview["nodes"]:
        if n["node_id"] in ("left", "right", "stuck", "leased"):
            assert (n["status"], n["claimed_by"], n["lease_expires_at"]) == ("PRUNED", None, None)
    with pytest.raises(ValueError):
        svc.replan_node("left")
    for name in ("newA", "newB"):
        svc.claim_node(name, "worker")
        assert svc.submit_proof(name, "worker", "by trivial")["ok"]
    merged = svc.get_merged_proof("toy")
    assert merged["status"] == "MERGED" and "stuck" not in merged["merged_source"]
    svc.replan_node("root")
    assert svc.get_merged_proof("toy")["merged_source"] is None


@contextmanager
def team_server(svc, tokens=None, *, token=None):
    with ProofMeshHTTPServer(("127.0.0.1", 0), svc, token=token, tokens=tokens) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def test_team_auth(svc):
    planner, prover = os.urandom(12).hex(), os.urandom(12).hex()
    tokens = {planner: dict(role="planner", member_id="lead"), prover: dict(role="prover", member_id="alice")}
    data = dict(module_name=MODULE, frozen_statement="True", task_id="toy", root_node_id="root")
    path = "/api/tasks/toy/nodes/root/replan"
    with team_server(svc, tokens) as base:
        for key, endpoint, code in ((None, "/api/tasks", 401), ("invalid", path, 401),
                                    (prover, "/api/tasks", 403), (prover, path, 403)):
            with pytest.raises(HTTPError) as err:
                http(base, endpoint, data, key)
            assert err.value.code == code
        assert http(base, "/api/tasks", data, planner)[0] == 201
        with pytest.raises(HTTPError) as err:
            http(base, path.replace("toy", "other"), {}, planner)
        assert err.value.code == 404
        for agent in ("alice", "alice:cursor"):
            assert http(base, path, {}, planner)[0] == 200
            def call(name, **args):
                request = rpc("tools/call", dict(name=name, arguments=dict(node_id="root", **args)))
                return json.loads(http(base, "/mcp", request, prover)[1])
            assert "error" in call("claim_node", agent_id="alice2")
            assert not call("claim_node", agent_id=agent)["result"]["isError"]
            assert "error" in call("submit_proof", agent_id="bob", proof_body="by trivial")


def test_import_projection(tmp_path, monkeypatch):
    secret = os.urandom(20).hex()
    gap = dict(id="L-demo-toy", module=MODULE, statement="True", imports=[], handle=secret, path=secret)
    lease = tmp_path / "goldbach-lease.json"
    lease.write_text(json.dumps(dict(gap=gap, token=secret, path=secret)))
    safe = import_gap.load_goldbach_lease(lease)
    assert safe == dict(task_id="L-demo-toy", module_name=MODULE, frozen_statement="True", imports=[])
    db_path = tmp_path / "import.db"
    skeleton = tmp_path / "skeleton.json"
    skeleton.write_text(json.dumps(dict(child_specs=children("a", "b"), glue_proof="by exact a")))
    import_gap.main([str(lease), "--db", str(db_path), "--skeleton", str(skeleton), "--verifier-backend", "mock"])
    assert secret.encode() not in db_path.read_bytes()
    with closing(ProofMeshDB(db_path)) as db:
        assert db.conn.execute("SELECT status FROM nodes WHERE parent_node_id IS NULL").fetchone()[0] == "DECOMPOSED"

    class Receiver:
        def open(self, request, timeout):
            assert json.loads(request.data) == safe
            assert secret not in str(request.headers)
            return closing(open(os.devnull))
    monkeypatch.setattr(import_gap, "build_opener", lambda *args: Receiver())
    import_gap.main([str(lease), "--url", "https://example.invalid/api/tasks"])


def test_real_axiom_audit(tmp_path, monkeypatch):
    pinned = Path.home() / ".elan/toolchains/leanprover--lean4---v4.36.0/bin"
    if pinned.is_dir():
        monkeypatch.setenv("PATH", str(pinned) + os.pathsep + os.environ["PATH"])
    if not shutil.which("lean") or "version 4.36.0," not in subprocess.check_output(["lean", "--version"], text=True):
        pytest.skip("requires Lean 4.36.0")
    (tmp_path / "Fixture.lean").write_text("axiom untrusted : False\n")
    build_fixture(tmp_path)
    verifier = Verifier("lean", project_dir=tmp_path)
    assert verifier.check_axioms("theorem good : True := True.intro", "good").ok
    assert verifier.check_axioms("theorem ext : True = True := propext Iff.rfl", "ext").ok
    result = verifier.check_axioms("import Fixture\ntheorem bad : False := untrusted", "bad",
                                   allowed_imports={"Fixture"})
    assert result.compiler_checked and not result.ok and "unapproved axioms: untrusted" in result.diagnostic
    assert not verifier.check_axioms("axiom bad : False\ntheorem useBad : False := bad", "useBad").guard_ok


def test_toolkit_invocation(tmp_path, monkeypatch):
    script = tmp_path / "scripts/check_guards.py"
    script.parent.mkdir()
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n")
    for key in ("PROOFMESH_TOOLKIT_DIR", "PROOFMESH_GOLDBACH_REPO"):
        monkeypatch.delenv(key, raising=False)
    source = tmp_path / "Joined.lean"
    params = dict(module=MODULE, rel_path="lean/Joined.lean", community_imports=("X", "Y"))
    assert run_toolkit_guards(source, **params) is None
    monkeypatch.setenv("PROOFMESH_TOOLKIT_DIR", str(tmp_path))
    monkeypatch.setenv("PROOFMESH_GOLDBACH_REPO", str(tmp_path))
    result = run_toolkit_guards(source, **params)
    assert json.loads(result.stdout) == [str(source), "--repo", str(tmp_path), "--module", MODULE,
                                         "--rel-path", "lean/Joined.lean", "--community-imports", "X,Y"]
