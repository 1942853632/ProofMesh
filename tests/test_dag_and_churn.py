import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from test_v28_p0_security_2_4 import peer_value

from proofmesh.db import ProofMeshDB
from proofmesh.demo_task import MODULE
from proofmesh.service import ProofMeshService
from proofmesh.verifier import Verifier


@pytest.fixture
def service(tmp_path):
    db = ProofMeshDB(tmp_path / "blackboard.sqlite3", lease_ttl=20)
    service = ProofMeshService(db, Verifier("mock"))
    service.create_task(MODULE, "True", task_id="toy", root_node_id="root")
    yield service
    db.close()


def test_checkpoint_reclaim_and_stale_writer(service, caplog):
    caplog.set_level("INFO", logger="proofmesh.db")
    claim = service.claim_node("root", "first")
    assert claim["signature"] + " :=" in claim["template"]
    assert service.db.reclaim_expired_leases(claim["lease_expires_at"] - 1) == 0
    service.save_checkpoint("root", "first", "by sorry", "try trivial", release=True)
    assert peer_value(service.claim_node("root", "second")["draft_checkpoint"]["note"]) == "try trivial"
    assert service.verify_draft("root", "second", "by sorry")["ok"]
    assert not service.submit_proof("root", "second", "by sorry")["ok"]
    assert service.db.reclaim_expired_leases(time.time() + 30) == 1
    assert "reclaimed expired lease root" in caplog.text
    service.claim_node("root", "third")
    with pytest.raises(ValueError, match="active lease"):
        service.submit_proof("root", "second", "by trivial")
    assert service.submit_proof("root", "third", "by trivial")["ok"]
    assert service.get_merged_proof("toy")["status"] == "MERGED"


def test_only_one_concurrent_claim(service):
    def try_claim(i):
        try:
            service.claim_node("root", str(i))
            return True
        except ValueError:
            return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(try_claim, range(8))) == 1


def test_verifier_completion_cannot_overwrite_reissued_lease(service, monkeypatch):
    service.claim_node("root", "same")
    original = service.verifier.verify
    started, finish = threading.Event(), threading.Event()

    def slow(*args, **kwargs):
        started.set()
        assert finish.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(service.verifier, "verify", slow)
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(service.submit_proof, "root", "same", "by trivial")
        assert started.wait(5)
        service.db.reclaim_expired_leases(time.time() + 50)
        service.claim_node("root", "same")
        finish.set()
        with pytest.raises(ValueError, match="active lease"):
            pending.result(5)
    assert service.get_task_overview("toy")["nodes"][0]["status"] == "LEASED"


def test_recursive_refinement_atomicity_and_handoff(service):
    children = lambda a, b: [{"node_id": name, "statement": "True"} for name in (a, b)]
    service.claim_node("root", "planner")
    assert not service.submit_refinement("root", "planner", children("aa", "bb"), "by sorry")["ok"]
    with pytest.raises(sqlite3.IntegrityError):
        service.submit_refinement("root", "planner", children("unused", "root"), "by trivial")
    assert len(service.get_task_overview("toy")["nodes"]) == 1
    assert service.submit_refinement("root", "planner", children("aa", "bb"), "by exact aa")["ok"]
    service.claim_node("aa", "visitor")
    assert service.submit_refinement("aa", "visitor", children("cc", "dd"), "by exact cc")["ok"]
    assert {n["node_id"] for n in service.list_open_nodes("toy")} == {"bb", "cc", "dd"}
    for name in ("bb", "cc", "dd"):
        service.claim_node(name, "finisher")
        service.submit_proof(name, "finisher", "by trivial")
    source = service.get_merged_proof("toy")["merged_source"]
    assert source.index("namespace ProofMesh.Node_cc") < source.index("namespace ProofMesh.Node_aa")
    assert source.index("namespace ProofMesh.Node_aa") < source.index("theorem " + MODULE)


def seed_legacy_failures(service, count):
    with service.db.transaction() as conn:
        conn.executemany("""INSERT INTO negative_cache(node_id,version,failure_class,strategy_fingerprint,
            tried_approach,lean_error_digest,verifiable_fact,recommended_action,model_family,compiler_fact,compiler_digest)
            VALUES('root',1,'LOCAL_STUCK',?,?,?,'agent thinks False','','unknown','','')""",
            ((str(i), "a" * 240, "E" * 300) for i in range(count)))


def test_top_k_dedup_size_and_provenance(service):
    # A migrated v2.5 cache can already exceed the new three-failure circuit breaker.
    seed_legacy_failures(service, 6)
    service.claim_node("root", "a")
    result = service.report_failure("root", "a", "LOCAL_STUCK", "attempt" * 100, "5",
                                    lean_error_digest="E" * 1200, verifiable_fact="agent thinks False")
    assert result["replan_triggered"]
    cache = service.get_task_overview("toy")["nodes"][0]["negative_cache"]
    assert [r["strategy_fingerprint"] for r in cache] == ["5", "4", "3", "2"]
    for r in cache:
        assert not any(r["[COMPILER-VERIFIED]"].values())
        report = r["[AGENT-HYPOTHESIS]"]
        assert len(report["lean_error_digest"]) == 300 and len(report["tried_approach"]) == 240
        assert report["verifiable_fact"] == "agent thinks False"


def test_trusted_evidence_is_from_own_attempt(service, monkeypatch):
    service.claim_node("root", "a")
    original = service.verifier.verify

    def compiler_failure(*args, **kwargs):
        return replace(original(*args, **kwargs), backend="lean", compiler_checked=True, ok=False,
                       verifiable_fact="Lean rejected the generated source", lean_error_digest="actual diagnostic")

    monkeypatch.setattr(service.verifier, "verify", compiler_failure)
    service.verify_draft("root", "a", "by fail")
    service.report_failure("root", "a", "LOCAL_STUCK", "first", lean_error_digest="my guess")
    entry = service.claim_node("root", "b")["negative_cache"][0]
    assert peer_value(entry["[COMPILER-VERIFIED]"]["lean_error_digest"]) == "actual diagnostic"
    assert peer_value(entry["[AGENT-HYPOTHESIS]"]["lean_error_digest"]) == "my guess"
    service.report_failure("root", "b", "LOCAL_STUCK", "second")
    facts = service.claim_node("root", "a", model_id="gpt-6")["negative_cache"][0]["[COMPILER-VERIFIED]"]
    assert all(peer_value(value) == "" for value in facts.values())


def test_circuit_breaker_counts_families_not_reports(service):
    for family in ("unknown", "alpha", "Alpha", "beta"):
        service.claim_node("root", "a", model_family=family)
        result = service.report_failure("root", "a", "STATEMENT_FALSE", "counterexample", strategy_fingerprint="same")
        assert result["status"] == ("NEEDS_REPLAN" if family == "beta" else "OPEN")
    assert service.list_open_nodes("toy") == []


def test_reopen_database_preserves_checkpoint_and_backend(service):
    path = service.db.conn.execute("PRAGMA database_list").fetchone()["file"]
    assert service.db.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    service.claim_node("root", "one")
    service.save_checkpoint("root", "one", "by sorry", release=True)
    db = ProofMeshDB(path)
    try:
        with pytest.raises(ValueError, match="backend"):
            ProofMeshService(db, Verifier("lean")).claim_node("root", "two")
        assert peer_value(ProofMeshService(db, Verifier("mock")).claim_node("root", "two")["draft_checkpoint"]["partial_code"]) == "by sorry"
    finally:
        db.close()


def test_votes_stay_on_their_node_version(service):
    service.claim_node("root", "first", "alpha")
    service.report_failure("root", "first", "STATEMENT_FALSE", "first version")
    with service.db.transaction() as conn:
        conn.execute("UPDATE nodes SET version=version+1 WHERE node_id='root'")
    assert service.claim_node("root", "second", "beta")["negative_cache"] == []
    assert service.report_failure("root", "second", "STATEMENT_FALSE", "new version")["status"] == "OPEN"


def test_failure_storage_cap_preserves_breaker_vote(service):
    service.claim_node("root", "first", "alpha")
    service.report_failure("root", "first", "STATEMENT_FALSE", "first vote")
    seed_legacy_failures(service, 33)
    service.claim_node("root", "second", "beta")
    result = service.report_failure("root", "second", "STATEMENT_FALSE", "second vote")
    assert result["status"] == "NEEDS_REPLAN" and "STATEMENT_FALSE" in result["replan_reason"]
    assert service.db.conn.execute("SELECT COUNT(*) FROM negative_cache").fetchone()[0] == 32


def test_slow_compiler_renews_one_second_lease(service, monkeypatch):
    service.db.lease_ttl = 1
    service.claim_node("root", "agent")
    original = service.verifier.verify

    def slow(*args, **kwargs):
        time.sleep(1.2)
        assert service.db.reclaim_expired_leases() == 0
        return original(*args, **kwargs)

    monkeypatch.setattr(service.verifier, "verify", slow)
    assert service.submit_proof("root", "agent", "by trivial")["ok"]
