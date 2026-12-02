"""Line-delimited MCP endpoint, in-process or proxied over HTTP."""

import argparse
import json
import math
import os
import sys
import time
from urllib.error import URLError
from urllib.request import Request, build_opener

from .db import ProofMeshDB
from .import_gap import NoRedirect
from .rpc import dispatch, error
from .service import ProofMeshService
from .verifier import Verifier

BUDGETED_TOOLS = ("claim_next_node", "claim_node", "renew_lease", "verify_draft", "submit_proof", "submit_refinement",
                  "create_task", "replan_node")
BUDGET_MESSAGE = "Local participant budget exceeded; call save_checkpoint(release=True) or report_failure and stop"


def remote(url, token, message):
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(url, data=json.dumps(message).encode(), headers=headers)
    with build_opener(NoRedirect()).open(req, timeout=1100) as response:
        meta = {"version": response.headers.get("X-ProofMesh-Version"),
                "tools_hash": response.headers.get("X-ProofMesh-Tools-Hash")}
        return (None if response.status == 202 else json.load(response)), meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--db")
    mode.add_argument("--url")
    parser.add_argument("--token", default=os.getenv("PROOFMESH_TOKEN"))
    parser.add_argument("--verifier-backend", choices=("lean", "mock"))
    parser.add_argument("--max-minutes", type=float, default=os.getenv("PROOFMESH_MAX_MINUTES"))
    parser.add_argument("--max-calls", type=int, default=os.getenv("PROOFMESH_MAX_CALLS"))
    parser.add_argument("--allow-agent-approve-replan", action="store_true",
                        default=os.getenv("PROOFMESH_ALLOW_AGENT_APPROVE_REPLAN") == "1")
    args = parser.parse_args()
    if args.max_minutes is not None and (not math.isfinite(args.max_minutes) or args.max_minutes < 0):
        parser.error("--max-minutes must be finite and non-negative")
    if args.max_calls is not None and args.max_calls < 0:
        parser.error("--max-calls must be non-negative")
    started = time.monotonic()
    calls = 0
    last_tools_hash = None
    db = ProofMeshDB(args.db) if args.db else None
    try:
        service = ProofMeshService(db, Verifier(args.verifier_backend)) if db else None
        for line in sys.stdin.buffer:
            notify = False
            try:
                message = json.loads(line)
            except (ValueError, RecursionError):
                response = error(None, -32700, "Parse error")
            else:
                try:
                    blocked = False
                    if isinstance(message, dict) and message.get("method") == "tools/call":
                        params = message.get("params")
                        capped = ((args.max_calls is not None and calls >= args.max_calls)
                                  or (args.max_minutes is not None and time.monotonic() - started >= args.max_minutes * 60))
                        calls += 1
                        blocked = capped and isinstance(params, dict) and params.get("name") in BUDGETED_TOOLS
                    if blocked:
                        response = error(message["id"], -32010, BUDGET_MESSAGE) if "id" in message else None
                    elif service:
                        response = dispatch(service, message, allow_agent_approve_replan=args.allow_agent_approve_replan)
                    else:
                        response, meta = remote(args.url, args.token, message)
                        tools_hash = meta["tools_hash"]
                        if tools_hash:
                            listed = isinstance(message, dict) and message.get("method") == "tools/list"
                            notify = last_tools_hash is not None and tools_hash != last_tools_hash and not listed
                            last_tools_hash = tools_hash
                except (OSError, ValueError, URLError) as exc:
                    print(f"Proxy error: {exc}", file=sys.stderr)
                    response = (None if isinstance(message, dict) and "id" not in message
                                else error(message.get("id") if isinstance(message, dict) else None,
                                           -32603, "Proxy request failed"))
            if response is not None:
                sys.stdout.buffer.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
            if notify:
                sys.stdout.buffer.write(b'{"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\n')
            if response is not None or notify:
                sys.stdout.buffer.flush()
    finally:
        if db:
            db.close()


if __name__ == "__main__":
    main()
