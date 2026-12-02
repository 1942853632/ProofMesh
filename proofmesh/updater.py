"""Install a client-selected ProofMesh source for an advertised release."""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__

DEFAULT_UPGRADE_REPO = "https://github.com/zhu-chen/ProofMesh.git"
INSTALL_TIMEOUT = 600
VERSION_CHECK_TIMEOUT = 30
SEMVER = re.compile(r"v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", re.ASCII)


def parse_semver(value):
    match = SEMVER.fullmatch(value) if isinstance(value, str) else None
    if match:
        try:
            return tuple(map(int, match.groups()))
        except ValueError:  # Python limits conversions of extremely long integers.
            pass
    return None


def normalize_version(value):
    parts = parse_semver(value)
    if parts is None:
        raise ValueError("expected a release version such as 2.7.0")
    return ".".join(map(str, parts))


def is_newer_version(current, target):
    current, target = parse_semver(current), parse_semver(target)
    return current is not None and target is not None and target > current


def build_upgrade_spec(target_version, source=None):
    repo = DEFAULT_UPGRADE_REPO if source is None else os.fspath(source)
    if not repo or repo.startswith(("-", "//", "\\\\")) or any(ord(c) < 32 for c in repo):
        raise ValueError("invalid upgrade source")
    if "://" not in repo:
        directory = Path(repo)
        if directory.is_dir():
            if target_version is not None:
                normalize_version(target_version)
            return str(directory.resolve())
        raise ValueError("upgrade source directory does not exist")
    ver = normalize_version(target_version)
    repo = repo.removeprefix("git+").rstrip("/")
    parts = urlsplit(repo)
    # Limit git URLs to literal host and path components. In particular pip must
    # never interpret a ref, subdirectory fragment or percent-encoded delimiter.
    if (not repo.startswith("https://") or not parts.hostname
            or not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", parts.netloc)
            or not re.fullmatch(r"[A-Za-z0-9_./~+-]*", parts.path)
            or "?" in repo or "#" in repo or parts.port == 0):
        raise ValueError("expected a trusted HTTPS git repository without credentials or a ref")
    return f"git+{repo}@v{ver}"


def _read_temp_output(stream):
    stream.seek(0)
    return stream.read().decode("utf-8", errors="replace")


def _run_bounded(run, cmd, *, timeout, cwd=None, env=None):
    """Run a command with file-backed output capture so timeouts never wait on descendant pipes."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        options = dict(stdout=out, stderr=err, timeout=timeout, check=False)
        if cwd is not None:
            options["cwd"] = cwd
        if env is not None:
            options["env"] = env
        completed = run(cmd, **options)
        stdout = completed.stdout if completed.stdout is not None else _read_temp_output(out)
        stderr = completed.stderr if completed.stderr is not None else _read_temp_output(err)
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        return subprocess.CompletedProcess(cmd, completed.returncode, stdout, stderr)


def perform_upgrade(target_version, *, source=None, python_executable=None, runner=None):
    run = runner or subprocess.run
    py = python_executable or sys.executable
    result = dict(ok=False, previous_version=__version__, target_version=None,
                  installed_version=None, spec=None, error=None)
    try:
        target = None if target_version is None else normalize_version(target_version)
        result["target_version"] = target
        spec = result["spec"] = build_upgrade_spec(target, source)
        installed = _run_bounded(run, [py, "-m", "pip", "install", "--quiet", "--upgrade", spec],
                                 timeout=INSTALL_TIMEOUT)
        if installed.returncode:
            result["error"] = installed.stderr.strip() or f"pip exited with {installed.returncode}"
            return result
        # Import the installed distribution even when invoked from a source checkout.
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as cwd:
            checked = _run_bounded(run, [py, "-c", "import proofmesh; print(proofmesh.__version__)"],
                                   cwd=cwd, env=env, timeout=VERSION_CHECK_TIMEOUT)
        if checked.returncode:
            result["error"] = checked.stderr.strip() or "installed version check failed"
            return result
        version = result["installed_version"] = checked.stdout.strip()
        if not version or (target is not None and version != target):
            result["error"] = f"installed version {version!r}, expected {target or 'a version'}"
            return result
        result["ok"] = True
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result["error"] = str(exc)
    return result
