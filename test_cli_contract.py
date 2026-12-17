# ---
# title: test_cli_contract
# description: 횡단 CLI 계약(--version, --help 설명, NO_COLOR/TERM=dumb PTY, SIGPIPE, POSIX --) 검증 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] --version, --help 설명, NO_COLOR/TERM=dumb ANSI 차단, SIGPIPE 무트레이스백, POSIX -- 옵션 종단은
#   모든 CLI 도구가 지켜야 하는 횡단 계약이다(clig.dev, no-color.org, POSIX.1-2024, Python signal Note on SIGPIPE).
# [동작] 준비: IsolatedGitTestCase 및 PTY/pipe 프로세스 → 실행: 횡단 CLI 4종 검증 → 단언: 0 ANSI · 0 트레이스백.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] PTY 테스트는 POSIX pty 모듈 지원 환경(macOS/Linux)을 전제로 한다.
from __future__ import annotations

import os
import pty
import signal
import subprocess
import sys
import unittest
from pathlib import Path

from source_header_core.cli_runtime import ColorPolicy
from source_header_core.model import __version__
from tests_support import (
    BASE_FIELDS,
    MODULE_PATH,
    IsolatedGitTestCase,
    make_py_doc,
    run_cli_text,
)


def _read_pty_output(command: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, bytes]:
    master_fd, slave_fd = pty.openpty()
    child_process = subprocess.Popen(
        command,
        cwd=cwd,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        env=env,
        close_fds=True,
    )
    os.close(slave_fd)
    chunks: list[bytes] = []
    while True:
        try:
            chunk = os.read(master_fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        chunks.append(chunk)
    child_process.wait(timeout=5)
    os.close(master_fd)
    return child_process.returncode, b"".join(chunks)


class TestCrossRepoCliContract(IsolatedGitTestCase):
    """횡단 CLI 계약(--version, --help 설명, NO_COLOR/TERM=dumb, SIGPIPE, POSIX --) 검증."""

    def test_version_and_help_description(self) -> None:
        version_result = run_cli_text(["--version"], self.temp_dir, env=self.env)
        self.assertEqual(version_result.returncode, 0)
        self.assertEqual(version_result.stdout.strip(), f"source-header {__version__}")
        self.assertEqual(version_result.stderr, "")

        help_result = run_cli_text(["--help"], self.temp_dir, env=self.env)
        self.assertEqual(help_result.returncode, 0)
        self.assertIn("YAML 헤더를 검사", help_result.stdout)

    def test_no_color_and_dumb_term_pty_emit_zero_ansi(self) -> None:
        self.assertFalse(ColorPolicy({"NO_COLOR": "1"}).should_color(sys.stdout))
        self.assertFalse(ColorPolicy({"TERM": "dumb"}).should_color(sys.stdout))
        self.assertTrue(ColorPolicy({"NO_COLOR": "", "FORCE_COLOR": "1"}).should_color(sys.stdout))

        for env_extra in (
            {"NO_COLOR": "1", "PYTHON_COLORS": "1", "TERM": "xterm-256color"},
            {"TERM": "dumb", "PYTHON_COLORS": "1"},
        ):
            with self.subTest(env_extra=env_extra):
                returncode, output_bytes = _read_pty_output(
                    [sys.executable, "-B", str(MODULE_PATH), "--help"],
                    self.temp_dir,
                    {**self.env, **env_extra},
                )
                self.assertEqual(returncode, 0)
                self.assertNotIn(b"\x1b", output_bytes)

    def test_sigpipe_exits_cleanly_without_traceback(self) -> None:
        child_process = subprocess.Popen(
            [sys.executable, "-B", str(MODULE_PATH), "--help"],
            cwd=self.temp_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.env,
        )
        assert child_process.stdout is not None and child_process.stderr is not None
        child_process.stdout.close()
        stderr_bytes = child_process.stderr.read()
        child_process.stderr.close()
        child_process.wait(timeout=5)
        self.assertEqual(stderr_bytes, b"")
        self.assertIn(child_process.returncode, (0, -signal.SIGPIPE, 141))

    def test_posix_double_dash_end_of_options(self) -> None:
        self.assertEqual(run_cli_text(["--", "--help"], self.temp_dir, env=self.env).returncode, 2)
        self.write_bytes("-dashfile.py", make_py_doc(BASE_FIELDS).encode("utf-8"))
        dash_result = run_cli_text(["lint", "--strict", "--", "-dashfile.py"], self.temp_dir, env=self.env)
        self.assertEqual((dash_result.returncode, dash_result.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
