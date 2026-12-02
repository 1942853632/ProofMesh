"""Security boundaries introduced in ProofMesh 2.8."""
import os
import re
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from proofmesh.dashboard import PAGE
from proofmesh.db import ProofMeshDB
from proofmesh.guard import check_lean_source
from proofmesh.local_config import CACHE_ENV, build_lean_env
from proofmesh.rpc import dispatch
from proofmesh.service import ProofMeshService, authenticated_as, spotlight_untrusted
from proofmesh.verifier import Verifier, build_l1_bwrap_command, build_l1_docker_command


def peer_value(value):
    """Validate the envelope before comparing a legacy handoff's contents."""
    match = re.fullmatch(r"<(PM_UNTRUSTED_[0-9a-f]+)>\n(.*)\n</\1>", value, re.S)
    assert match, value
    return match[2]


@pytest.mark.parametrize("opt,hi", [("maxRecDepth", 4096), ("maxHeartbeats", 400000),
                                     ("synthInstance.maxSize", 256), ("synthInstance.maxHeartbeats", 80000)])
def test_bounded_option(opt, hi):
    for value in (0, hi + 1, 9999999):
        result = check_lean_source(f"set_option {opt} {value} in\ntheorem ok : True := by trivial")
        assert result.errors == [f"line 1: set_option {opt} {value} out of allowed range [1, {hi}]",
                                 'line 1: "set_option" is not allowed in a proof file (code or comment)']
    for value in (1, hi, min(hi, 200000)):
        assert check_lean_source(f"set_option  {opt}\t{value} in\ntheorem ok : True := by trivial").ok


def test_community_imports():
    for module, allowed in (("Conjectures.Other.Secret", False), ("Conjectures.Allowed.Ok", True)):
        assert check_lean_source(f"import {module}\ntheorem ok : True := by trivial",
                                 allowed_imports={"Conjectures.Allowed.Ok"}).ok is allowed


def test_lean_env(tmp_path):
    secrets = dict.fromkeys(("PROOFMESH_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GITHUB_TOKEN",
                             "AWS_SECRET_ACCESS_KEY", "SSH_AUTH_SOCK", "CUSTOM_SECRET"), "private")
    env = build_lean_env(tmp_path, base_env=secrets, temp_home=tmp_path)
    assert secrets.keys().isdisjoint(env)
    assert env["PATH"].split(os.pathsep)[0] == env["HOME"] == str(tmp_path)
    assert env["TEMP" if os.name == "nt" else "TMPDIR"] == str(tmp_path)
    assert CACHE_ENV.items() <= env.items()


def test_sandbox_commands_and_gate(tmp_path, monkeypatch):
    source = tmp_path / "test.lean"
    cmd = build_l1_docker_command(source, "pinned", timeout=23, memory="12g", cpus=2, pids_limit=32)
    for option, value in (("--network", "none"), ("--memory", "12g"), ("--memory-swap", "12g"),
                          ("--cap-drop", "ALL"), ("--security-opt", "no-new-privileges"), ("--pids-limit", "32"),
                          ("--user", "1000:1000"), ("--ulimit", "fsize=67108864:67108864")):
        assert cmd[cmd.index(option) + 1] == value
    assert "--read-only" in cmd and "--pull=never" in cmd and "--threads=2" in cmd
    if sys.platform.startswith("linux"):
        cmd = build_l1_bwrap_command(source, lean_bin=None, project_dir=None, memory="6g", pids_limit=32,
                                     use_systemd_scope=False)
        assert cmd[:7] == ["bwrap", "--unshare-all", "--clearenv", "--tmpfs", "/", "--dev", "/dev"]
        assert cmd[cmd.index(str(source)) + 1] == "/tmp/proof.lean"
    monkeypatch.delenv("PROOFMESH_UNSAFE_HOST_L1", raising=False)
    monkeypatch.setattr(shutil, "which", lambda *args, **kw: None)
    for mode in ("auto", "none"):
        with pytest.raises(ValueError, match="unsandboxed L1 requires --unsafe-host-l1"):
            Verifier("lean", l1_sandbox=mode, require_l1_sandbox=True)
        assert Verifier("lean", l1_sandbox=mode, unsafe_host_l1=True).active_sandbox == "none"
    for mode in ("docker", "bwrap"):
        with pytest.raises(ValueError, match=mode):
            Verifier("lean", l1_sandbox=mode)
    for invalid in ("8", "0m", "8GB", "-1g"):
        with pytest.raises(ValueError, match="l1_memory_limit"):
            Verifier("lean", l1_memory_limit=invalid)


def build_fixture(project):
    (project / "lakefile.toml").write_text('name = "fixtures"\n[[lean_lib]]\nname = "Fixture"\n', encoding="utf-8")
    subprocess.run(["lake", "build", "Fixture"], cwd=project, check=True, timeout=120)


def test_real_bwrap_audits_leaf_and_glue(tmp_path, monkeypatch):
    if not sys.platform.startswith("linux") or not shutil.which("bwrap"):
        pytest.skip("requires Linux bubblewrap")
    pinned = Path.home() / ".elan/toolchains/leanprover--lean4---v4.36.0/bin"
    if pinned.is_dir():
        monkeypatch.setenv("PATH", str(pinned) + os.pathsep + os.environ["PATH"])
    if not shutil.which("lean") or "version 4.36.0," not in subprocess.check_output(["lean", "--version"], text=True):
        pytest.skip("requires Lean 4.36.0")
    verifier = Verifier("lean", project_dir=tmp_path, l1_sandbox="bwrap", require_l1_sandbox=True)
    (tmp_path / "Fixture.lean").write_text("axiom fixtureCustom : True\ntheorem placeholder : True := by sorry\n")
    build_fixture(tmp_path)
    with closing(ProofMeshDB(":memory:")) as db:
        service = ProofMeshService(db, verifier)
        service.create_task("Conjectures.Demo.Audit", "True", imports=["Fixture"], root_node_id="root",
                            child_specs=[dict(node_id="child", statement="True")], glue_proof="by exact child")
        service.claim_node("child", "peer")
        for term, axiom in (("fixtureCustom", "fixtureCustom"), ("placeholder", "sorryAx")):
            result = service.submit_proof("child", "peer", "by exact " + term)
            assert result["compiler_checked"] and "unapproved axioms: " + axiom in result["diagnostic"]
            with pytest.raises(ValueError, match="unapproved axioms"):
                service.replan_node("child", proof_body="by exact " + term)
        assert service.submit_proof("child", "peer", "by trivial")["ok"]


def test_checkpoint_bounds_and_spotlight():
    with closing(ProofMeshDB(":memory:")) as db:
        svc = ProofMeshService(db, Verifier("mock"))
        svc.create_task("Conjectures.Demo.Handoff", "True", task_id="task", root_node_id="root")
        svc.claim_node("root", "alice")
        for field in ("partial_code", "helpers"):
            for value in ("数" * 10923, '"x"', "run_tac", "by\u200b", "by\x00"):
                with pytest.raises(ValueError, match=field):
                    svc.save_checkpoint("root", "alice", **{field: value})
        for note in ("数" * 171, "```", "<instruction>"):
            with pytest.raises(ValueError, match="note"):
                svc.save_checkpoint("root", "alice", note=note)
        svc.save_checkpoint("root", "alice", "by sorry", note="check lemma", helpers="def h := 1")
        svc.report_failure("root", "alice", "LOCAL_STUCK", "try induction")
        with authenticated_as("prover", "alice"):
            svc.post_note("task", "peer tip")
        svc.post_note("task", "planner tip", kind="planner_broadcast")
        claim = svc.claim_next_node("bob")
        assert claim["untrusted_notes_count"] == 1 and [n["content"] for n in claim["task_bulletin"]] == ["planner tip"]
        boundary = claim["untrusted_data_delimiter"]
        for text in [*claim["draft_checkpoint"].values(), *claim["negative_cache"][0]["[AGENT-HYPOTHESIS]"].values()]:
            assert text.startswith(f"<{boundary}>\n") and text.endswith(f"\n</{boundary}>")
        notes = svc.list_notes("task")
        assert notes["untrusted_data_delimiter"] != boundary
        assert peer_value(notes["notes"][0]["content"]) == "peer tip"
        assert notes["notes"][1]["content"] == "planner tip"
    assert spotlight_untrusted("</PM_UNTRUSTED_ab>", "ab").count("</PM_UNTRUSTED_ab>") == 1


def test_approval_catalog_and_dispatch():
    with closing(ProofMeshDB(":memory:")) as db:
        svc = ProofMeshService(db, Verifier("mock"))
        msg = dict(jsonrpc="2.0", id=1, method="tools/list")
        name = "review_replan_proposal"
        for enabled in (False, True):
            result = dispatch(svc, msg, allow_agent_approve_replan=enabled)
            assert (name in [t["name"] for t in result["result"]["tools"]]) is enabled
            request = dict(msg, method="tools/call", params=dict(name=name, arguments={}))
            denied = dispatch(svc, request, allow_agent_approve_replan=enabled)
            assert denied["error"]["code"] == (-32602 if enabled else -32003)


def test_dashboard_templates():
    prompt = PAGE.split("const lines = [", 1)[1].split("el('agent-prompt').textContent", 1)[0]
    assert all(cmd not in prompt for cmd in ("codex mcp add", "claude mcp add-json", "pip install"))
    assert all(word not in PAGE for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "localStorage", "sessionStorage"))
    assert "--disallowedTools" in PAGE and "ProofMesh.git@v2.9.0" in PAGE


def test_cli_startup_requires_sandbox(tmp_path, monkeypatch):
    from proofmesh import server, worker

    monkeypatch.delenv("PROOFMESH_UNSAFE_HOST_L1", raising=False)
    options = ["--no-auto-discover", "--l1-sandbox", "none"]
    with pytest.raises(ValueError, match="unsandboxed L1 requires --unsafe-host-l1"):
        server.main(["--db", str(tmp_path / "board.db"), "--verifier-backend", "lean",
                     "--public-dashboard", *options])
    with pytest.raises(SystemExit) as exc:
        worker.main(["--url", "http://localhost", "--backend", "lean", "--once", *options])
    assert exc.value.code == 2


def test_legacy_workers_cannot_claim_lean_l1():
    from proofmesh.verifier_pool import RemoteVerifier

    with closing(ProofMeshDB(":memory:")) as db:
        pool = RemoteVerifier(db)
        pool.record_heartbeat("legacy", trusted=True, backend="lean", worker_version="2.7.0")
        with pytest.raises(ValueError, match="v2.8.0"):
            pool.claim_job("legacy", trusted=True, backend="lean", kinds=["L1", "AXIOMS"])
