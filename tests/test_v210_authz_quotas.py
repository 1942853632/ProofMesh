"""Track B regressions at the HTTP, RPC, service and durable queue boundaries."""

import json
import secrets
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict

import pytest

from proofmesh.db import ProofMeshDB
from proofmesh.server import ProofMeshHTTPServer
from proofmesh.service import ProofMeshService, authenticated_as
from proofmesh.verifier import Verifier, VerifyResult
from proofmesh.verifier_pool import RemoteVerifier, verification_requester
from test_mcp_and_merger import rpc
from test_v02_ops import team_server
from test_v03_planner_and_flex import call, success
from test_v20a_multi_planner_dispatch import roster, task
from test_v20b_decoupled_verifier_pool import SIG, SOURCE
from test_v21_local_verifier_and_config import wait_queued
from test_v23_invites_and_hot_tokens import redeem, request


@pytest.fixture
def service(tmp_path):
    with closing(ProofMeshDB(tmp_path / "board.db")) as db:
        yield ProofMeshService(db, Verifier("mock"))


@pytest.mark.parametrize("role", ["planner", "admin", "prover"])
def test_named_lease_identity_at_both_entry_points(service, role):
    service.create_task(**task("tree"))
    service.claim_node("treeRoot", "peer:one")
    keys, tokens = roster(member=role)
    lease = dict(node_id="treeRoot", agent_id="peer:one")
    with team_server(service, tokens) as base, authenticated_as(role, "member"):
        for tool, args in [
            ("claim_node", lease), ("claim_next_node", {"agent_id": "member2"}),
            ("renew_lease", lease), ("save_checkpoint", dict(lease, release=True)),
            ("verify_draft", dict(lease, proof_body="by trivial")),
            ("submit_proof", dict(lease, proof_body="by trivial")),
            ("submit_refinement", dict(lease, child_specs=[], glue_proof="by trivial")),
            ("report_failure", dict(lease, failure_class="LOCAL_STUCK", tried_approach="idea")),
            ("propose_replan", dict(target_node_id="treeRoot", agent_id="peer", glue_proof="by trivial", rationale="idea")),
        ]:
            assert call(base, keys["member"], tool, **args)["error"]["code"] == -32003
            with pytest.raises(PermissionError, match="agent_id"):
                getattr(service, tool)(**args)
        if role != "prover":
            service.force_release_node("treeRoot")
            assert service.claim_node("treeRoot", "member:two")["node_id"] == "treeRoot"


def test_registry_and_invite_bootstrap(service):
    service.create_task(**task("legacy", owner_planner="Owner", co_planners=["Helper"]))
    invite = service.create_invite(role="planner")
    with team_server(service) as base:
        for path, body in [("/api/tasks", None), ("/api/tasks", task("closed")), ("/mcp", rpc("tools/list")),
                           ("/api/admin/invites", {}), ("/api/cluster/live", None), ("/live", None)]:
            assert request(base, path, body)[0] == 401
        for reserved in ("OWNER", "helper"):
            assert redeem(base, invite["code"], reserved)[0] == 409
        status, dynamic = redeem(base, invite["code"], "registered")
        assert status == 201
        assert request(base, "/api/tasks", token=dynamic["token"])[0] == 200
    keys, tokens = roster(lead="admin", owner="planner")
    with team_server(service, tokens) as base:
        for acl in [dict(owner_planner="missing"), dict(co_planners=["missing"])]:
            assert request(base, "/api/tasks", task("invalid", **acl), keys["lead"])[0] == 400
            assert request(base, "/api/tasks/legacy/policy", acl, keys["lead"])[0] == 400
        acl = dict(owner_planner="owner", co_planners=["registered"])
        assert request(base, "/api/tasks", task("valid", **acl), keys["lead"])[0] == 201
        service.revoke_member_token(dynamic["token_id"])
        assert request(base, "/api/tasks/valid/policy", {"co_planners": ["registered"]}, keys["lead"])[0] == 400


def add_proposal(service, pid="p"):
    child = dict(node_id="Child", statement="True", title="child title", notes="child notes", blocker_note="blocker")
    with service.db.transaction() as conn:
        conn.execute("""INSERT INTO replan_proposals(proposal_id,task_id,target_node_id,target_version,proposer_member,
            child_specs,glue_proof,glue_helpers,rationale,created_at)
            VALUES(?,'tree','treeRoot',1,'peer',?,'by trivial','-- helpers','reason',0)""", (pid, json.dumps([child])))


def test_agent_projections_and_human_review(service):
    service.create_task(**task("tree", owner_planner="owner"))
    with authenticated_as("prover", "peer"):
        service.claim_node("treeRoot", "peer")
        service.report_failure("treeRoot", "peer", "LOCAL_STUCK", "idea")
        service.post_note("tree", "peer note")
    service.post_note("tree", "planner note")
    add_proposal(service)
    keys, tokens = roster(owner="planner", peer="prover", ops="admin")
    host = secrets.token_urlsafe(24)
    with team_server(service, tokens, token=host) as base:
        overview = success(base, keys["owner"], "get_task_overview", task_id="tree")
        listed = success(base, keys["peer"], "list_replan_proposals", task_id="tree")
        delim = overview["untrusted_data_delimiter"]
        assert delim != listed["untrusted_data_delimiter"]
        peer, planner = overview["recent_notes"]
        assert peer["content"] == f"<{delim}>\npeer note\n</{delim}>"
        assert planner["content"] == "planner note"
        cache = overview["nodes"][0]["negative_cache"][0]
        assert cache["[AGENT-HYPOTHESIS]"]["tried_approach"] == f"<{delim}>\nidea\n</{delim}>"
        for response, field in [(overview, "pending_proposals"), (listed, "proposals")]:
            delimiter = response["untrusted_data_delimiter"]
            proposal = response[field][0]
            for name in ("rationale", "glue_proof", "glue_helpers"):
                assert proposal[name].startswith(f"<{delimiter}>\n")
            for name in ("statement", "title", "notes", "blocker_note"):
                assert proposal["child_specs"][0][name].endswith(f"\n</{delimiter}>")
        human = request(base, "/api/tasks/tree", token=keys["owner"])[1]
        assert human["pending_proposals"][0]["child_specs"][0]["statement"] == "True"
        assert human["recent_notes"][0]["content"] == "peer note"
        for route in ("proposals", "replan-proposals"):
            path = f"/api/tasks/tree/{route}/p/review"
            assert request(base, path, {"decision": "approve"}, keys["owner"])[0] == 403
        assert request(base, path, {"decision": "reject"}, keys["ops"])[0] == 200
        add_proposal(service, "q")
        assert request(base, "/api/tasks/tree/proposals/q/review", {"decision": "reject"}, host)[0] == 200


def test_public_worker_view_and_historical_durations(service, checked_failure):
    service.create_task(**task("tree", tags=["private"]))
    service.post_note("tree", "private note")
    for _ in range(2):
        checked_failure(service, "treeRoot", duration_ms=2**63 - 1)
    keys, tokens = roster(v="verifier", d="draft_verifier", p="planner")
    with team_server(service, tokens) as base:
        for role in ("v", "d", "p"):
            status, live = request(base, "/api/cluster/live", token=keys[role])
            assert status == 200 and live["runtime"]["total_compile_seconds"] > 2**63 / 1000
            assert bool(live["tasks_summary"][0]["tags"]) == (role == "p")
            assert bool(live["recent_activity"]["recent_notes"]) == (role == "p")
            run = live["recent_activity"]["recent_verifications"][0]
            assert ("lean_error_digest" in run) == (role == "p")


def test_member_lease_limit_and_failure_independence(service, monkeypatch):
    monkeypatch.setenv("PROOFMESH_MAX_ACTIVE_LEASES_PER_MEMBER", "1")
    service = ProofMeshService(service.db, Verifier("mock"))
    service.create_task(**task("tree", 2))
    with authenticated_as("planner", "peer"):
        service.claim_node("tree0", "peer")
        with pytest.raises(ValueError, match="active lease limit"):
            service.claim_next_node("peer:two")
        for i in range(2):
            result = service.report_failure("tree0", "peer", "LOCAL_STUCK", f"idea {i}")
            assert not result["escalated"]
            service.claim_node("tree0", "peer")
        service.save_checkpoint("tree0", "peer", release=True)
        service.claim_node("tree1", "peer:two")
    with authenticated_as("prover", "peer2"):
        service.claim_node("tree0", "peer2")
        result = service.report_failure("tree0", "peer2", "LOCAL_STUCK", "third idea")
        assert (result["escalated"], result["difficulty"], result["min_tier"]) == (True, "hard", "A")


def test_worker_reserve_during_synchronous_mcp(service):
    service.create_task(**task("work"))
    service.claim_node("workRoot", "peer")
    pool = service.verifier = RemoteVerifier(service.db, "mock", l1_timeout=5)
    keys, tokens = roster(peer="prover", worker="verifier")
    with ProofMeshHTTPServer(("127.0.0.1", 0), service, tokens=tokens, max_connections=1) as host:
        thread = threading.Thread(target=host.serve_forever)
        thread.start()
        base = f"http://127.0.0.1:{host.server_port}"
        try:
            with ThreadPoolExecutor(1) as client:
                future = client.submit(success, base, keys["peer"], "submit_proof",
                                       node_id="workRoot", agent_id="peer", proof_body="by trivial")
                wait_queued(pool)
                assert request(base, "/api/health", token=keys["peer"])[0] == 503
                worker = dict(worker_id="w", backend="mock")
                def post(action, data):
                    status, value = request(base, "/api/verifiers/" + action, data, keys["worker"])
                    assert status == 200
                    return value
                post("heartbeat", worker)
                job = post("jobs/claim", worker)["job"]
                path = "jobs/" + job["job_id"]
                lease = dict(worker_id="w", lease_epoch=job["lease_epoch"])
                post(path + "/heartbeat", lease)
                result = asdict(Verifier("mock").verify(job["source"], job["expected_signature"]))
                post(path + "/complete", dict(lease, result=result))
                assert future.result()["ok"]
        finally:
            host.shutdown()
            thread.join()


def test_member_job_limit_across_draft_and_strict(service, monkeypatch, tmp_path):
    monkeypatch.setenv("PROOFMESH_MAX_INFLIGHT_JOBS_PER_MEMBER", "1")
    pool = RemoteVerifier(service.db, "mock", l1_timeout=5)
    def check(member, draft):
        with verification_requester(member):
            return pool.verify(SOURCE, SIG, allow_sorry=draft)
    with ThreadPoolExecutor(2) as clients:
        first = clients.submit(check, "peer", False)
        job = pool.claim_job("worker", backend="mock", trusted=True, wait_seconds=2)["job"]
        try:
            assert job["preferred_member_id"] is None
            with closing(ProofMeshDB(tmp_path / "board.db")) as second_db, verification_requester("peer"):
                with pytest.raises(ValueError, match="in-flight"):
                    RemoteVerifier(second_db, "mock", l1_timeout=1).verify(SOURCE, SIG, allow_sorry=True)
            other = clients.submit(check, "another", True)
            wait_queued(pool)
            result = asdict(VerifyResult.failure("mock", "test"))
            pool.complete_job(job["job_id"], "worker", job["lease_epoch"], result, trusted=True)
            assert first.result().errors == ["test"]
            again = clients.submit(check, "peer", False)
            next_job = pool.claim_job("otherworker", member_id="another", trusted=True, backend="mock")["job"]
            pool.complete_job(next_job["job_id"], "otherworker", next_job["lease_epoch"], result, member_id="another", trusted=True)
            assert other.result().errors == ["test"]
            assert pool.claim_job("worker2", trusted=True, backend="mock", wait_seconds=2)["job"]
        finally:
            pool.close()
        assert "closed" in again.result().errors[0]
    with service.db.transaction(write=False) as conn:
        assert [tuple(r) for r in conn.execute("SELECT status,source FROM verification_jobs ORDER BY rowid")] == [
            ("DONE", ""), ("DONE", ""), ("EXPIRED", "")]


@pytest.mark.parametrize("age,reported,expected", [(2, 2**70, 62000), (None, 2**63 - 1, 65000), (1, -9, 0)])
def test_duration_bounds_and_terminal_pruning(service, monkeypatch, age, reported, expected):
    pool = RemoteVerifier(service.db, "mock", l1_timeout=2, l2_timeout=5)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    with service.db.transaction() as conn:
        conn.executemany("""INSERT INTO verification_jobs(job_id,kind,backend,source,created_at,max_attempts)
            VALUES(?,'L1','mock','example',0,?)""", [("a", 1), ("b", 2)])
    job = pool.claim_job("w", backend="mock", trusted=True)["job"]
    with service.db.transaction() as conn:
        conn.execute("UPDATE verification_jobs SET started_at=? WHERE job_id='a'", (None if age is None else now - age,))
    result = asdict(VerifyResult.failure("mock", "test"))
    pool.complete_job("a", "w", job["lease_epoch"], dict(result, duration_ms=reported), trusted=True)
    for attempt in (1, 2):
        retry = pool.claim_job("w", backend="mock", trusted=True)["job"]
        assert retry["source"] == "example" and retry["attempts"] == attempt
        service.db.reclaim_expired_leases(now=retry["lease_expires_at"])
    with service.db.transaction(write=False) as conn:
        done, expired = conn.execute("SELECT * FROM verification_jobs ORDER BY job_id")
        assert (done["status"], expired["status"], done["source"], expired["source"]) == ("DONE", "EXPIRED", "", "")
        assert json.loads(done["result_json"]) == dict(result, duration_ms=expected)
        assert conn.execute("SELECT total_compile_ms FROM verifier_workers").fetchone()[0] == expected


def test_prune_historical_terminal_source_on_open(tmp_path):
    path = tmp_path / "history.db"
    with closing(ProofMeshDB(path)):
        pass
    with closing(sqlite3.connect(path)) as conn:
        for status in ("QUEUED", "CLAIMED", "DONE", "FAILED", "EXPIRED"):
            conn.execute("""INSERT INTO verification_jobs(job_id,status,kind,backend,source,created_at)
                VALUES(?,?,'L1','mock','example',0)""", (status, status))
        conn.commit()
    with closing(ProofMeshDB(path)) as db:
        for job in db.conn.execute("SELECT * FROM verification_jobs"):
            assert job["source"] == ("example" if job["status"] in ("QUEUED", "CLAIMED") else "")
            assert job["kind"] == "L1" and job["trust_tier"] == "AUTHORITATIVE"
