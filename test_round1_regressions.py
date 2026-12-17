# ---
# title: test_round1_regressions
# description: Round 1 독립 감사 결함 중 CLI·TTY·SIGPIPE·빈 옵션·외부 디렉터리·비-git --staged 회귀 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 1 감사에서 보고된 CLI·SIGPIPE·빈 옵션·경로 경계 회귀를 전용 모듈로 분리해 arch-fitness FF-06을 준수한다.
#   참고 표준: POSIX.1-2024, clig.dev, no-color.org, Python signal Note on SIGPIPE.
# [동작] 준비: IsolatedGitTestCase 및 PTY/pipe 프로세스 → 실행: CLI·SIGPIPE·경계 회귀 5종 검증 → 단언: 0 회귀.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] PTY 기반 비-TTY stderr 테스트는 POSIX pty 지원 환경을 전제로 한다.
from __future__ import annotations

import io
import os
import pty
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from source_header_core.cli_runtime import run_with_clean_sigpipe
from tests_support import (
    BASE_FIELDS,
    HERE,
    MODULE_PATH,
    IsolatedGitTestCase,
    make_py_doc,
    run_cli_text,
)


class TestRound1AuditRegressions(IsolatedGitTestCase):
    """Round 1 독립 감사 결함 중 CLI·SIGPIPE·경계 회귀 스위트."""

    def test_r1_non_tty_stderr_emits_zero_ansi_when_stdout_is_pty(self) -> None:
        process_environment = {**self.env, "TERM": "xterm-256color"}
        process_environment.pop("NO_COLOR", None)
        process_environment.pop("FORCE_COLOR", None)
        for cli_args in (["--unknown-flag"], ["lint", "--staged", "ok.py"], []):
            with self.subTest(cli_args=cli_args):
                master_fd, slave_fd = pty.openpty()
                child_process = subprocess.Popen(
                    [sys.executable, "-B", str(MODULE_PATH), *cli_args],
                    cwd=self.temp_dir,
                    stdin=slave_fd,
                    stdout=slave_fd,
                    stderr=subprocess.PIPE,
                    env=process_environment,
                    close_fds=True,
                )
                os.close(slave_fd)
                assert child_process.stderr is not None
                stderr_bytes = child_process.stderr.read()
                child_process.stderr.close()
                child_process.wait(timeout=15)
                os.close(master_fd)
                self.assertEqual(child_process.returncode, 2)
                self.assertNotIn(b"\x1b", stderr_bytes)

    def _assert_sigpipe_stdout_nonzero(self) -> None:
        for index in range(600):
            self.write_bytes(f"missing_header_sample_{index:04d}.py", b"x = 1\n")
        child = subprocess.Popen(
            [sys.executable, "-B", str(MODULE_PATH), "lint", "."],
            cwd=self.temp_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.env,
        )
        assert child.stdout is not None and child.stderr is not None
        first_line = child.stdout.readline()
        child.stdout.close()
        err_bytes = child.stderr.read()
        child.stderr.close()
        child.wait(timeout=15)
        self.assertTrue(first_line)
        self.assertEqual(err_bytes, b"")
        self.assertIn(child.returncode, (1, 141, -signal.SIGPIPE))

    def _assert_sigpipe_buffered_system_exit(self) -> None:
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        snippet = (
            "import sys\n"
            f"sys.path.insert(0, {str(HERE)!r})\n"
            "from source_header_core.cli_runtime import run_with_clean_sigpipe\n"
            "def entry():\n"
            "    sys.stdout.write('x' * 2000)\n"
            "    raise SystemExit(2)\n"
            "sys.exit(run_with_clean_sigpipe(entry))\n"
        )
        child = subprocess.Popen(
            [sys.executable, "-B", "-c", snippet],
            stdout=write_fd,
            stderr=subprocess.PIPE,
            env=self.env,
        )
        os.close(write_fd)
        _, system_exit_stderr = child.communicate(timeout=15)
        self.assertEqual(child.returncode, 2)
        self.assertEqual(system_exit_stderr, b"")

    def _assert_sigpipe_closed_stderr_and_merged(self) -> None:
        err_read_fd, err_write_fd = os.pipe()
        os.close(err_read_fd)
        err_child = subprocess.Popen(
            [sys.executable, "-B", str(MODULE_PATH), "--unknown-flag"],
            cwd=self.temp_dir,
            stdout=subprocess.PIPE,
            stderr=err_write_fd,
            env=self.env,
        )
        os.close(err_write_fd)
        out_on_err, _ = err_child.communicate(timeout=15)
        self.assertEqual(out_on_err, b"")
        self.assertIn(err_child.returncode, (2, 141, -signal.SIGPIPE))

        missing_args = [f"long_missing_filename_prefix_{index:04d}.py" for index in range(800)]
        merged_child = subprocess.Popen(
            [sys.executable, "-B", str(MODULE_PATH), "lint", *missing_args],
            cwd=self.temp_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=self.env,
        )
        assert merged_child.stdout is not None
        _ = merged_child.stdout.readline()
        merged_child.stdout.close()
        merged_child.wait(timeout=15)
        self.assertNotIn(merged_child.returncode, (0, 120))

    def _assert_sigpipe_non_fd_streams(self) -> None:
        class BrokenStringIO(io.StringIO):
            def flush(self) -> None:
                raise BrokenPipeError("broken memory stream")

        orig_stdout = sys.stdout
        try:
            sys.stdout = io.StringIO()
            self.assertEqual(run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(BrokenPipeError("broken"))), 141)
            sys.stdout = BrokenStringIO()
            self.assertEqual(run_with_clean_sigpipe(lambda: 0), 141)
        finally:
            sys.stdout = orig_stdout

    def test_r1_sigpipe_preserves_nonzero_and_handles_stderr_and_non_fd_streams(self) -> None:
        self._assert_sigpipe_stdout_nonzero()
        self._assert_sigpipe_buffered_system_exit()
        self._assert_sigpipe_closed_stderr_and_merged()
        self._assert_sigpipe_non_fd_streams()

    def test_r1_empty_string_cli_options_never_fall_through(self) -> None:
        self.init_git()
        self.write_bytes("LICENSE", b"Permission is hereby granted, free of charge")
        self.write_bytes("ok.py", make_py_doc({**BASE_FIELDS, "license": "MIT"}).encode("utf-8"))
        self.write_bytes("bad.py", b"x = 1\n")

        since_empty = run_cli_text(["lint", "--since", ""], self.temp_dir, env=self.env, timeout=15)
        self.assertEqual(since_empty.returncode, 2)
        self.assertIn("unknown ref", since_empty.stderr)

        since_combo = run_cli_text(["lint", "--since", "", "ok.py"], self.temp_dir, env=self.env, timeout=15)
        self.assertEqual(since_combo.returncode, 2)
        self.assertIn("cannot be combined", since_combo.stderr)

        status_empty = run_cli_text(["status", "--task", "", "ok.py"], self.temp_dir, env=self.env, timeout=15)
        self.assertEqual(status_empty.returncode, 0)
        self.assertEqual(len(status_empty.stdout.strip().splitlines()), 1)

        init_empty = run_cli_text(["init", "--license", "", "bad.py"], self.temp_dir, env=self.env, timeout=15)
        self.assertEqual(init_empty.returncode, 2)
        self.assertIn("--license", init_empty.stderr)
        self.assertEqual((self.temp_dir / "bad.py").read_bytes(), b"x = 1\n")

        new_empty = run_cli_text(["new", "created.py", "--title", "demo", "--license", ""], self.temp_dir, env=self.env, timeout=15)
        self.assertEqual(new_empty.returncode, 2)
        self.assertIn("--license", new_empty.stderr)
        self.assertFalse((self.temp_dir / "created.py").exists())

    def test_r1_outside_repo_directory_rejected_across_lint_init_status(self) -> None:
        self.init_git()
        with tempfile.TemporaryDirectory() as other_dir:
            outside_dir = Path(other_dir)
            (outside_dir / "bad.py").write_text("x = 1\n", encoding="utf-8")
            for subcommand in ("lint", "init", "status"):
                with self.subTest(subcommand=subcommand):
                    result = run_cli_text([subcommand, str(outside_dir)], self.temp_dir, env=self.env, timeout=15)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("outside repository root", result.stderr)

    def test_r1_staged_outside_git_repo_exits_2_consistently_with_concise_error(self) -> None:
        lint_result = run_cli_text(["lint", "--staged"], self.temp_dir, env=self.env, timeout=15)
        fix_result = run_cli_text(["fix", "--staged"], self.temp_dir, env=self.env, timeout=15)
        self.assertEqual((lint_result.returncode, fix_result.returncode), (2, 2))
        self.assertEqual(lint_result.stderr.strip(), "source-header: --staged requires a git repository")
        self.assertEqual(fix_result.stderr.strip(), "source-header: --staged requires a git repository")


if __name__ == "__main__":
    unittest.main()
