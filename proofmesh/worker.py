"""Run local Lean checks for a ProofMesh Host over outbound HTTP(S)."""

import argparse
import json
import logging
import math
import os
import socket
import threading
from dataclasses import asdict
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener

from .local_config import add_local_options, load_verifier_config, resolve_local_paths
from .import_gap import NoRedirect
from .verifier import Verifier, VerifyResult
from .verifier_pool import worker_identity


LOG = logging.getLogger(__name__)
TRANSPORT_ERRORS = (OSError, HTTPException, ValueError)


class VerifierWorker:
    def __init__(self, url, *, token=None, worker_id=None, backend=None, project_dir=None, l2_image=None,
                 max_concurrency=1, l1_timeout=None, l2_timeout=None, poll_wait=15, heartbeat_interval=15,
                 lean_bin=None, only_own=False, goldbach_repo=None, toolkit_dir=None):
        if type(only_own) is not bool:
            raise ValueError("only_own must be boolean")
        self.only_own = only_own
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
            raise ValueError("expected an HTTP(S) Host URL")
        if not 0 <= poll_wait <= 30 or not math.isfinite(heartbeat_interval) or heartbeat_interval <= 0:
            raise ValueError("invalid poll wait or heartbeat interval")
        self.verifier = Verifier(backend=backend, project_dir=project_dir, l2_image=l2_image, lean_bin=lean_bin,
                                 toolkit_dir=toolkit_dir, goldbach_repo=goldbach_repo,
                                 max_concurrency=max_concurrency, l1_timeout=l1_timeout, l2_timeout=l2_timeout)
        self.url = url.rstrip("/")
        self.token = token
        self.worker_id = worker_id or socket.gethostname()
        worker_identity(self.worker_id, self.verifier.backend)
        self.max_concurrency = max_concurrency
        self.poll_wait = poll_wait
        self.heartbeat_interval = heartbeat_interval
        self.kinds = ["L1", "AXIOMS"] + (["L2"] if self.verifier.l2_image else [])
        self.stop_event = threading.Event()
        self._threads = []
        self._active = 0
        self._lock = threading.Lock()
        self._opener = build_opener(NoRedirect)

    def _post(self, path, payload, timeout=10):
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = Request(self.url + "/api/verifiers/" + path, data=json.dumps(payload).encode(), headers=headers)
        try:
            with self._opener.open(req, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            exc.close()
            raise

    def _heartbeat(self):
        with self._lock:
            active = self._active
        self._post("heartbeat", dict(worker_id=self.worker_id, backend=self.verifier.backend,
                                     max_concurrency=self.max_concurrency, active_jobs=active,
                                     capabilities={"kinds": self.kinds, "only_own": self.only_own}))

    def _keep_lease(self, done, path, ownership, ttl):
        while not done.wait(max(1, ttl / 3)):
            try:
                self._post(path + "/heartbeat", ownership)
            except TRANSPORT_ERRORS as exc:
                if isinstance(exc, HTTPError) and exc.code in (404, 409):
                    return
                LOG.warning("Job heartbeat failed (%s)", type(exc).__name__)

    def _execute(self, job):
        imports = job["allowed_imports"]
        if job["kind"] == "AXIOMS":
            return self.verifier.check_axioms(job["source"], job["audit_target"], allowed_imports=imports)
        kwargs = dict(target_module=job["target_module"], allowed_imports=imports)
        if job["kind"] == "L2":
            return self.verifier.preflight(job["source"], job["expected_signature"], **kwargs)
        return self.verifier.verify(job["source"], job["expected_signature"], allow_sorry=job["allow_sorry"], **kwargs)

    def run_once(self, wait_seconds=0):
        job = self._post("jobs/claim", dict(worker_id=self.worker_id, backend=self.verifier.backend,
                         kinds=self.kinds, wait_seconds=wait_seconds, only_own=self.only_own), timeout=wait_seconds + 10)["job"]
        if job is None:
            return False
        path = "jobs/" + quote(job["job_id"], safe="")
        ownership = dict(worker_id=self.worker_id, lease_epoch=job["lease_epoch"])
        done = threading.Event()
        keeper = threading.Thread(target=self._keep_lease, args=(done, path, ownership, job["lease_ttl"]),
                                  name="proofmesh-job-lease")
        with self._lock:
            self._active += 1
        keeper.start()
        try:
            try:
                result = self._execute(job)
            except (OSError, ValueError) as exc:
                backend = "docker" if job["kind"] == "L2" else self.verifier.backend
                result = VerifyResult.failure(backend, str(exc))
            for delay in (1, 2, 4):
                try:
                    self._post(path + "/complete", dict(**ownership, result=asdict(result)))
                    return True
                except TRANSPORT_ERRORS as exc:
                    if isinstance(exc, HTTPError) and 400 <= exc.code < 500:
                        raise
                    if delay == 4 or self.stop_event.wait(delay):
                        raise
        finally:
            done.set()
            keeper.join()
            with self._lock:
                self._active -= 1

    def _loop(self, *, heartbeat=False):
        delay = 1
        while not self.stop_event.is_set():
            try:
                if heartbeat:
                    self._heartbeat()
                    self.stop_event.wait(self.heartbeat_interval)
                elif not self.run_once(self.poll_wait) and not self.poll_wait:
                    self.stop_event.wait(0.1)
                delay = 1
            except TRANSPORT_ERRORS as exc:
                LOG.warning("%s failed (%s), retrying in %ss", "Heartbeat" if heartbeat else "Claim or completion",
                            type(exc).__name__, delay)
                self.stop_event.wait(delay)
                delay = min(delay * 2, 15)

    def start(self):
        if self._threads:
            return self
        self.stop_event.clear()
        self._threads = [threading.Thread(target=self._loop, kwargs={"heartbeat": True}, name="proofmesh-heartbeat")]
        self._threads.extend(threading.Thread(target=self._loop, name=f"proofmesh-slot-{i}")
                             for i in range(self.max_concurrency))
        for thread in self._threads:
            thread.start()
        return self

    def stop(self):
        self.stop_event.set()
        for thread in self._threads:
            thread.join()
        self._threads.clear()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="proofmesh verifier-worker", description=__doc__)
    add_local_options(parser)
    parser.add_argument("--url")
    parser.add_argument("--worker-id")
    parser.add_argument("--token")
    parser.add_argument("--backend", choices=("lean", "mock"))
    parser.add_argument("--only-own", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--max-concurrency", type=int)
    parser.add_argument("--l1-timeout", type=int)
    parser.add_argument("--l2-timeout", type=int)
    parser.add_argument("--poll-wait", type=float)
    parser.add_argument("--heartbeat-interval", type=float)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    try:
        config = load_verifier_config(args.config, auto_discover=not args.no_auto_discover)
        paths = resolve_local_paths(args, config)
        keys = ("backend", "worker_id", "max_concurrency", "l1_timeout", "l2_timeout", "poll_wait",
                "heartbeat_interval", "only_own", "l2_image")
        options = {key: config[key] for key in keys if key in config}
        options.update({key: getattr(args, key) for key in keys if getattr(args, key) is not None})
        url = args.url or config.get("url") or os.getenv("PROOFMESH_URL")
        if not url:
            raise ValueError("set --url, verifier config url, or PROOFMESH_URL")
        token = args.token if args.token is not None else config.get("token")
        if token is None:
            token = os.getenv(config.get("token_env", "PROOFMESH_TOKEN"))
        worker = VerifierWorker(url, token=token, project_dir=paths["lean_project"],
                                lean_bin=paths["lean_bin"], toolkit_dir=paths["toolkit_dir"],
                                goldbach_repo=paths["goldbach_repo"], **options)
    except ValueError as exc:
        parser.error(str(exc))
    if args.once:
        worker._heartbeat()
        worker.run_once()
    else:
        try:
            with worker:
                worker.stop_event.wait()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
