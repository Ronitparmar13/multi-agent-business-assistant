"""Isolated worker process executed under ``python -I`` for safe analytics execution.

Defense-in-depth layers applied inside this worker:
1. Launched with ``-I`` (isolated mode), sanitized minimal environment (no API
   keys, database URLs, JWT secrets, or SMTP credentials).
2. Resource limits applied via ``resource.setrlimit`` (CPU seconds, file size,
   and virtual memory address space ``RLIMIT_AS`` on Linux).
3. ``sys.addaudithook`` runtime guard blocking network sockets, subprocess/shell
   execution, dynamic forks, and file writes outside the ephemeral working dir.
4. Deterministic allowlisted pandas operation interpreter (primary boundary).
5. Bounded stdin/stdout JSON protocol with strict Pydantic validation.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

try:
    import resource
except ImportError:
    resource = None
from pathlib import Path

_MAX_STDIN_BYTES = 512 * 1024

_DENIED_AUDIT_EVENTS = frozenset(
    {
        "socket.connect",
        "socket.create_connection",
        "socket.bind",
        "socket.listen",
        "socket.sendto",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "subprocess.Popen",
        "os.system",
        "os.posix_spawn",
        "os.fork",
        "os.forkpty",
        "os.exec",
        "os.remove",
        "os.unlink",
        "os.rmdir",
        "os.rename",
        "os.symlink",
        "os.link",
        "urllib.Request",
        "http.client.connect",
    }
)


def _apply_resource_limits(
    cpu_seconds: int,
    memory_mb: int,
    max_output_bytes: int,
) -> None:
    # Native Windows Python does not provide the resource module.
    # The parent process still enforces the wall-clock timeout.
    if resource is None:
        return

    try:
        cpu = max(1, int(cpu_seconds))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    except (OSError, ValueError):
        pass

    try:
        max_fsize = max(64 * 1024, int(max_output_bytes))
        resource.setrlimit(
            resource.RLIMIT_FSIZE,
            (max_fsize, max_fsize),
        )
    except (OSError, ValueError):
        pass

    if sys.platform == "linux":
        try:
            mem_bytes = max(128, int(memory_mb)) * 1024 * 1024
            resource.setrlimit(
                resource.RLIMIT_AS,
                (mem_bytes, mem_bytes),
            )
        except (OSError, ValueError):
            pass


def _install_audit_guard(
    allowed_dataset_path: Path,
    allowed_tmp_dir: Path,
) -> None:
    """Restrict worker file access to the staged dataset and sandbox directory."""

    dataset_resolved = os.path.normcase(
        os.path.realpath(str(allowed_dataset_path))
    )
    tmp_resolved = os.path.normcase(
        os.path.realpath(str(allowed_tmp_dir))
    )

    def _is_inside(path: str, parent: str) -> bool:
        """Return True only when path is parent or a child of parent."""
        try:
            return os.path.commonpath([path, parent]) == parent
        except (ValueError, OSError):
            return False

    def _is_sensitive_path(path: str) -> bool:
        """Detect sensitive paths using platform-independent path parts."""
        normalized = os.path.normcase(os.path.realpath(path))
        parts = Path(normalized).parts
        lower_parts = tuple(part.casefold() for part in parts)

        name = Path(normalized).name.casefold()

        if name in {".env", ".env.local", ".env.production"}:
            return True

        if ".ssh" in lower_parts:
            return True

        if (
            "proc" in lower_parts
            and "environ" in lower_parts
        ):
            return True

        if (
            "etc" in lower_parts
            and name in {"passwd", "shadow"}
        ):
            return True

        if (
            "storage" in lower_parts
            and "uploads" in lower_parts
        ):
            return True

        return False

    def _guard(event: str, args: tuple) -> None:
        if event in _DENIED_AUDIT_EVENTS:
            raise PermissionError(
                f"Sandbox blocked disallowed event: {event}"
            )

        if event != "open" or len(args) < 2:
            return

        path_arg, mode_arg = args[0], args[1]

        # File descriptors are not filesystem paths.
        if isinstance(path_arg, int):
            return

        if not isinstance(path_arg, (str, bytes, os.PathLike)):
            return

        raw_path = os.fsdecode(path_arg)
        resolved = os.path.normcase(os.path.realpath(raw_path))

        # Permit the staged dataset and files inside the ephemeral directory.
        if resolved == dataset_resolved or _is_inside(
            resolved,
            tmp_resolved,
        ):
            return

        is_write = (
            isinstance(mode_arg, str)
            and any(flag in mode_arg for flag in ("w", "a", "x", "+"))
        )

        if is_write:
            raise PermissionError(
                "Sandbox blocked write outside ephemeral directory."
            )

        if _is_sensitive_path(resolved):
            raise PermissionError(
                "Sandbox blocked access to sensitive file."
            )

    sys.addaudithook(_guard)


def main() -> int:
    if len(sys.argv) < 5:
        sys.stdout.write(json.dumps({"ok": False, "error_code": "sandbox_args", "error_message": "Invalid sandbox invocation."}))
        return 2

    backend_root = sys.argv[1]
    cpu_seconds = int(sys.argv[2])
    memory_mb = int(sys.argv[3])
    max_output_bytes = int(sys.argv[4])

    if backend_root not in sys.path:
        sys.path.insert(0, backend_root)

    _apply_resource_limits(cpu_seconds, memory_mb, max_output_bytes)

    raw_input = sys.stdin.buffer.read(_MAX_STDIN_BYTES + 1)
    if len(raw_input) > _MAX_STDIN_BYTES:
        sys.stdout.write(json.dumps({"ok": False, "error_code": "sandbox_input_limit", "error_message": "Sandbox request payload too large."}))
        return 1

    # Import trusted application modules before installing runtime audit hook
    # so Python/numpy/openpyxl module initialization completes cleanly.
    from app.agents.analytics_agent.executor import execute_validated_plan
    from app.agents.analytics_agent.ingestion import load_dataset_dataframe
    from app.agents.analytics_agent.schemas import SandboxRequest, SandboxResult
    from app.tools.analytics.validation import AnalyticsLimits, DatasetValidationError

    try:
        request = SandboxRequest.model_validate_json(raw_input.decode("utf-8"))
        dataset_path = Path(request.dataset_path)
        tmp_dir = Path(tempfile.gettempdir())
        _install_audit_guard(dataset_path, tmp_dir)

        limits = AnalyticsLimits(
            max_rows=request.max_rows,
            max_columns=request.max_columns,
            max_cells=request.max_cells,
            max_sheets=request.max_sheets,
            max_zip_ratio=request.max_zip_ratio,
            max_zip_uncompressed_bytes=request.max_zip_uncompressed_bytes,
            max_result_rows=request.max_result_rows,
            max_chart_points=request.max_chart_points,
            max_execution_seconds=cpu_seconds,
            max_memory_mb=memory_mb,
            max_output_bytes=max_output_bytes,
        )
        df, _orig, _sheet, _sheets, load_warnings = load_dataset_dataframe(
            dataset_path,
            request.file_type,
            sheet_name=request.sheet_name,
            limits=limits,
        )
        result = execute_validated_plan(
            df,
            request.plan,
            limits=limits,
            table_page=request.table_page,
            table_page_size=request.table_page_size,
        )
        if result.ok and load_warnings:
            result = result.model_copy(
                update={"warnings": list(dict.fromkeys([*load_warnings, *result.warnings]))[:20]}
            )
    except DatasetValidationError as exc:
        result = SandboxResult(
            ok=False,
            error_code=exc.code,
            error_message=str(exc),
        )
    except PermissionError as exc:
        result = SandboxResult(
            ok=False,
            error_code="sandbox_policy_violation",
            error_message=str(exc),
        )
    except Exception:
        result = SandboxResult(
            ok=False,
            error_code="sandbox_execution_failed",
            error_message="Isolated analytics worker failed to execute the plan safely.",
        )

    encoded = result.model_dump_json().encode("utf-8")
    if len(encoded) > max_output_bytes:
        overflow = SandboxResult(
            ok=False,
            error_code="output_too_large",
            error_message="Computed result exceeded maximum allowed output size.",
        )
        encoded = overflow.model_dump_json().encode("utf-8")

    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
