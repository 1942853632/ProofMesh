"""Shared setup for table-driven tests."""
from contextlib import closing, contextmanager

import pytest

from proofmesh.db import ProofMeshDB
from proofmesh.service import ProofMeshService
from proofmesh.verifier import Verifier


@contextmanager
def case_context(**inputs):
    """Keep the failing row visible, including when pytest.raises sees no exception."""
    try:
        yield
    except (Exception, pytest.fail.Exception) as error:
        error.add_note(f"Test case: {inputs!r}")
        raise


@contextmanager
def mock_service(path, **db_options):
    with closing(ProofMeshDB(path, **db_options)) as db:
        yield ProofMeshService(db, Verifier("mock"))
