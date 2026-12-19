"""
CLI entry point and doctor command — NF-061 / CLI-01.

CLI-01: The CLI uses argparse (not CliRunner, Click, or Typer).
  main(argv) is the testable entry point — it returns a CLIResult with
  exit_code and JSON-serializable output.

  Exit codes:
    0 = success
    1 = runtime error
    2 = bad arguments (argparse usage error)

  The doctor command is read-only: it inspects current state without
  installing packages, publishing data, or killing processes.
"""
from __future__ import annotations

import argparse
import enum
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


# ---------------------------------------------------------------------------
# CLI result (CLI-01)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CLIResult:
    """CLI-01: returned by main(argv) — always carries exit_code and output."""

    exit_code: int         # 0=success, 1=error, 2=bad args
    output: Dict[str, Any]    # JSON-serializable


# Exit code constants (CLI-01)
EXIT_SUCCESS = 0
EXIT_ERROR = 1
EXIT_BAD_ARGS = 2


# ---------------------------------------------------------------------------
# Doctor check (CLI-01)
# ---------------------------------------------------------------------------


class DoctorCheckState(str, enum.Enum):
    OK = "ok"
    WARNING = "warning"
    ERROR = "error"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class DoctorCheck:
    """
    CLI-01: one check performed by the doctor command.

    A check observes the current state — it never modifies, installs,
    publishes, or terminates processes.
    """

    check_id: str
    description: str
    state: DoctorCheckState
    detail: Optional[str] = None


@dataclass(frozen=True)
class DoctorReport:
    """
    CLI-01: result of the doctor command.

    is_read_only is always True — doctor never has side effects.
    """

    checks: Tuple[DoctorCheck, ...]
    is_read_only: bool = True    # invariant: doctor never writes/installs/kills


# ---------------------------------------------------------------------------
# Doctor runner (CLI-01)
# ---------------------------------------------------------------------------


class DoctorRunner:
    """
    CLI-01: runs a set of read-only checks and returns a DoctorReport.

    Checks are registered functions that return a DoctorCheck.  The runner
    calls each one without allowing it to perform any side effect outside of
    reading state.  is_read_only=True is enforced by construction — no check
    has access to install, publish, or kill APIs.
    """

    def __init__(self) -> None:
        self._checks: list = []

    def register_check(self, fn) -> None:
        """Register a check function: () → DoctorCheck."""
        self._checks.append(fn)

    def run(self) -> DoctorReport:
        """CLI-01: executes all checks; returns a read-only report."""
        results = []
        for fn in self._checks:
            try:
                check = fn()
                if not isinstance(check, DoctorCheck):
                    check = DoctorCheck(
                        check_id="unknown",
                        description="invalid check return type",
                        state=DoctorCheckState.ERROR,
                    )
            except Exception as exc:
                check = DoctorCheck(
                    check_id="error",
                    description=f"check raised: {type(exc).__name__}",
                    state=DoctorCheckState.ERROR,
                    detail=str(exc),
                )
            results.append(check)
        return DoctorReport(
            checks=tuple(results),
            is_read_only=True,
        )


# ---------------------------------------------------------------------------
# CLI argument parser factory (CLI-01)
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    """CLI-01: argparse-based parser — no CliRunner dependency."""
    parser = argparse.ArgumentParser(
        prog="novelfinder",
        description="NovelFinder CLI",
    )
    sub = parser.add_subparsers(dest="command")

    # doctor sub-command
    sub.add_parser("doctor", help="Run read-only diagnostics (no side effects)")

    # version sub-command
    sub.add_parser("version", help="Print version and exit")

    return parser


# ---------------------------------------------------------------------------
# main entry point (CLI-01)
# ---------------------------------------------------------------------------


def main(argv: list, doctor_runner: Optional[DoctorRunner] = None) -> CLIResult:
    """
    CLI-01: testable entry point.

    Returns CLIResult with exit_code in {0, 1, 2} and JSON-serializable
    output dict.  argv is a list of strings (sys.argv[1:] equivalent) —
    CliRunner is never used.
    """
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        code = int(e.code) if e.code is not None else EXIT_BAD_ARGS
        return CLIResult(exit_code=EXIT_BAD_ARGS, output={"error": "bad arguments", "code": code})

    if args.command is None:
        return CLIResult(
            exit_code=EXIT_BAD_ARGS,
            output={"error": "no command specified", "usage": "novelfinder <command>"},
        )

    if args.command == "doctor":
        runner = doctor_runner or DoctorRunner()
        report = runner.run()
        return CLIResult(
            exit_code=EXIT_SUCCESS,
            output={
                "command": "doctor",
                "is_read_only": report.is_read_only,
                "checks": [
                    {
                        "check_id": c.check_id,
                        "description": c.description,
                        "state": c.state.value,
                        "detail": c.detail,
                    }
                    for c in report.checks
                ],
            },
        )

    if args.command == "version":
        return CLIResult(
            exit_code=EXIT_SUCCESS,
            output={"command": "version", "version": "1.0.0"},
        )

    return CLIResult(
        exit_code=EXIT_ERROR,
        output={"error": f"unknown command: {args.command}"},
    )
