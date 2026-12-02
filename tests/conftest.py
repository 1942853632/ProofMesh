import pytest

from proofmesh.service import record
from proofmesh.verifier import VerifyResult


@pytest.fixture
def checked_failure():
    """Seed the host's compiler observation for tests of downstream queue policy."""
    def seed(service, node_id, duration_ms=1):
        failure = VerifyResult(False, True, ["type mismatch"], "type mismatch", "", duration_ms, None, "lean", True)
        with service.db.transaction() as conn:
            epoch = conn.execute("SELECT lease_epoch FROM nodes WHERE node_id=?", (node_id,)).fetchone()[0]
            record(conn, node_id, epoch, failure)
    return seed
