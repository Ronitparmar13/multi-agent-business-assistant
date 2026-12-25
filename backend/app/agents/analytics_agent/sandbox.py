
"""Isolated sandbox runner for deterministic analytics plan execution.

Modes:
- ``subprocess`` (default): isolated Python worker (``python -I``) with
  sanitized secret-free environment, ephemeral working directory, single staged
  read-only dataset copy, resource limits where supported, bounded stdout/stderr,
  and a ``sys.addaudithook`` policy guard.
- ``docker`` (optional): hardened non-root, ``--network=none``, ``--read-only``,
  ``--cap-drop=ALL`` container runner. Fails closed if Docker is unavailable.

IMPORTANT: The deterministic allowlisted pandas interpreter remains the primary
security boundary in both modes; sandbox isolation provides defense in depth.
"""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from app.agents.analytics_agent.schemas import SandboxRequest, SandboxResult

logger = logging.getLogger(__name__)

_WORKER_PATH = Path(__file__).resolve().with_name("_sandbox_worker.py")
_BACKEND_ROOT = Path(__file__).resolve().parents[3]


def _sanitized_worker_env(tmp_dir: Path) -> dict[str, str]:
    """Build a minimal environment without application secrets."""

    env = {
        "HOME": str(tmp_dir),
        "TMPDIR": str(tmp_dir),
        "TMP": str(tmp_dir),
        "TEMP": str(tmp_dir),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
    }

    if os.name == "nt":
        # Windows native components require SystemRoot.
        system_root = (
            os.environ.get("SystemRoot")
            or os.environ.get("WINDIR")
        )

        if system_root:
            env["SystemRoot"] = system_root
            env["WINDIR"] = system_root

        system_drive = os.environ.get("SystemDrive")
        if system_drive:
            env["SystemDrive"] = system_drive

        # Include only Python runtime and Windows system directories.
        python_dirs = [
            str(Path(sys.executable).resolve().parent),
            str(Path(sys.base_prefix).resolve()),
            str(Path(sys.base_prefix).resolve() / "DLLs"),
        ]

        if system_root:
            python_dirs.extend(
                [
                    str(Path(system_root) / "System32"),
                    system_root,
                ]
            )

        existing_dirs = [
            path for path in dict.fromkeys(python_dirs)
            if Path(path).is_dir()
        ]

        env["PATH"] = os.pathsep.join(existing_dirs)

    else:
        env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
        env["LANG"] = "C.UTF-8"
        env["LC_ALL"] = "C.UTF-8"

    return env


def _read_bounded_stream(
    stream,
    buf: list[bytes],
    max_bytes: int,
    overflow: list[bool],
) -> None:
    total = 0

    try:
        while True:
            chunk = stream.read(16_384)

            if not chunk:
                break

            total += len(chunk)

            if total > max_bytes:
                overflow[0] = True
                break

            buf.append(chunk)

    finally:
        try:
            stream.close()
        except OSError:
            pass


def build_docker_command(
    *,
    image: str,
    staged_dataset_path: Path,
    file_type: str,
    cpu_seconds: int,
    memory_mb: int,
    max_output_bytes: int,
) -> list[str]:
    """Build hardened Docker run command (also directly unit-testable)."""

    container_dataset = f"/input/dataset.{file_type}"

    return [
        "docker",
        "run",
        "--rm",
        "-i",
        "--network=none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "--pids-limit=32",
        f"--memory={max(128, int(memory_mb))}m",
        "--cpus=1.0",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "OPENBLAS_NUM_THREADS=1",
        "-e",
        "OMP_NUM_THREADS=1",
        "-v",
        f"{staged_dataset_path}:{container_dataset}:ro",
        "-v",
        f"{_BACKEND_ROOT / 'app'}:/sandbox/app:ro",
        image,
        "python",
        "-I",
        "/sandbox/app/agents/analytics_agent/_sandbox_worker.py",
        "/sandbox",
        str(max(1, int(cpu_seconds))),
        str(max(128, int(memory_mb))),
        str(max(65_536, int(max_output_bytes))),
    ]


def _run_bounded_process(
    cmd: list[str],
    *,
    payload_bytes: bytes,
    cwd: Path,
    env: dict[str, str],
    timeout_seconds: int,
    max_output_bytes: int,
) -> SandboxResult:

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(cwd),
        env=env,
        # POSIX: create a separate process session for group termination.
        # Windows: use direct process termination in the timeout handler.
        start_new_session=(os.name != "nt"),
    )

    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    out_overflow = [False]
    err_overflow = [False]

    t_out = threading.Thread(
        target=_read_bounded_stream,
        args=(
            proc.stdout,
            out_chunks,
            max_output_bytes,
            out_overflow,
        ),
        daemon=True,
    )

    t_err = threading.Thread(
        target=_read_bounded_stream,
        args=(
            proc.stderr,
            err_chunks,
            64 * 1024,
            err_overflow,
        ),
        daemon=True,
    )

    t_out.start()
    t_err.start()

    try:
        if proc.stdin is not None:
            proc.stdin.write(payload_bytes)
            proc.stdin.close()
    except BrokenPipeError:
        pass

    timed_out = False

    try:
        proc.wait(timeout=max(1, int(timeout_seconds)))

    except subprocess.TimeoutExpired:
        timed_out = True

        if os.name == "nt":
            # Windows: terminate the worker process directly.
            proc.kill()

        else:
            # Linux/macOS: terminate the entire process group.
            try:
                os.killpg(
                    os.getpgid(proc.pid),
                    signal.SIGKILL,
                )
            except OSError:
                proc.kill()

        proc.wait(timeout=5)

    t_out.join(timeout=2)
    t_err.join(timeout=2)

    if timed_out:
        return SandboxResult(
            ok=False,
            error_code="sandbox_timeout",
            error_message=(
                f"Analytics execution exceeded the "
                f"{timeout_seconds}s time limit and was terminated."
            ),
        )

    if out_overflow[0]:
        return SandboxResult(
            ok=False,
            error_code="output_too_large",
            error_message=(
                "Analytics execution output exceeded "
                "the maximum allowed size."
            ),
        )

    stdout_bytes = b"".join(out_chunks)
    stderr_bytes = b"".join(err_chunks)

    if not stdout_bytes:
        logger.error(
            "Analytics sandbox worker failed: returncode=%s, stderr=%s",
            proc.returncode,
            stderr_bytes.decode(
                "utf-8",
                errors="replace",
            )[:4000],
        )

        sigkill = getattr(signal, "SIGKILL", None)

        if proc.returncode == 137 or (
            sigkill is not None
            and proc.returncode == -sigkill
        ):
            return SandboxResult(
                ok=False,
                error_code="sandbox_resource_limit",
                error_message=(
                    "Analytics execution exceeded resource limits "
                    "(CPU or memory) and was stopped."
                ),
            )

        logger.warning(
            "Analytics sandbox exited rc=%s with empty stdout",
            proc.returncode,
        )

        return SandboxResult(
            ok=False,
            error_code="sandbox_crashed",
            error_message=(
                "Isolated analytics worker stopped before returning results."
            ),
        )

    try:
        return SandboxResult.model_validate_json(
            stdout_bytes.decode("utf-8")
        )

    except Exception:
        return SandboxResult(
            ok=False,
            error_code="sandbox_invalid_output",
            error_message=(
                "Isolated analytics worker returned an invalid response payload."
            ),
        )


def run_in_sandbox(
    request: SandboxRequest,
    *,
    mode: str = "subprocess",
    docker_image: str = "python:3.12-slim",
    timeout_seconds: int = 15,
    memory_mb: int = 512,
    max_output_bytes: int = 2 * 1024 * 1024,
) -> SandboxResult:
    """Execute a validated SandboxRequest inside an isolated worker boundary."""

    src_path = Path(request.dataset_path)

    if not src_path.is_file():
        return SandboxResult(
            ok=False,
            error_code="storage_missing",
            error_message="Dataset file is unavailable for analysis.",
        )

    normalized_mode = mode.strip().lower()

    if normalized_mode not in {"subprocess", "docker"}:
        return SandboxResult(
            ok=False,
            error_code="sandbox_config_error",
            error_message=f"Unsupported sandbox mode '{normalized_mode}'.",
        )

    with tempfile.TemporaryDirectory(
        prefix="maba_analytics_sbx_"
    ) as tmp_str:

        tmp_dir = Path(tmp_str).resolve()

        try:
            os.chmod(tmp_dir, 0o700)
        except OSError:
            pass

        staged_name = f"dataset.{request.file_type}"
        staged_path = tmp_dir / staged_name

        shutil.copyfile(src_path, staged_path)

        try:
            os.chmod(staged_path, 0o400)
        except OSError:
            pass

        if normalized_mode == "docker":

            if shutil.which("docker") is None:
                return SandboxResult(
                    ok=False,
                    error_code="sandbox_unavailable",
                    error_message=(
                        "Docker sandbox mode is configured, "
                        "but Docker CLI is not available."
                    ),
                )

            container_request = request.model_copy(
                update={
                    "dataset_path": f"/input/{staged_name}"
                }
            )

            cmd = build_docker_command(
                image=docker_image,
                staged_dataset_path=staged_path,
                file_type=request.file_type,
                cpu_seconds=timeout_seconds,
                memory_mb=memory_mb,
                max_output_bytes=max_output_bytes,
            )

            # Docker runs inside its own container environment.
            env = {
                "PATH": "/usr/local/bin:/usr/bin:/bin"
            }

            payload = (
                container_request.model_dump_json().encode("utf-8")
            )

        else:

            worker_request = request.model_copy(
                update={
                    "dataset_path": str(staged_path)
                }
            )

            cmd = [
                sys.executable,
                "-I",
                str(_WORKER_PATH),
                str(_BACKEND_ROOT),
                str(max(1, int(timeout_seconds))),
                str(max(128, int(memory_mb))),
                str(max(65_536, int(max_output_bytes))),
            ]

            env = _sanitized_worker_env(tmp_dir)

            payload = (
                worker_request.model_dump_json().encode("utf-8")
            )

        return _run_bounded_process(
            cmd,
            payload_bytes=payload,
            cwd=tmp_dir,
            env=env,
            timeout_seconds=timeout_seconds,
            max_output_bytes=max_output_bytes,
        )
