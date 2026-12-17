# ---
# title: test_fault_injection
# description: 장애 주입 및 시그널 카오스(FI-1~FI-6: EACCES·ENOSPC·git 미설치·SIGINT·대용량 OOM·FIFO) 테스트 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 권한 거부·ENOSPC·git 미설치·SIGINT 중단·거대 파일 OOM·FIFO 특수 파일 환경에서도 데이터 파손과
#   무한 대기·raw traceback이 발생하지 않음을 실측 검증한다(Martin Kleppmann, DDIA; Code Complete 2 Ch.8).
# [동작] 준비: IsolatedGitTestCase 및 chmod/fsync/SIGINT/mkfifo 장애 주입 → 실행: FI-1~FI-6 →
#   단언: 0 파손 · 0 임시파일 잔류 · 메모리 상한 준수.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] macOS 비루트 환경의 chmod 000 테스트는 root(uid=0) 실행 시 건너뛴다.
from __future__ import annotations

import errno
import io
import os
import signal
import subprocess
import sys
import tracemalloc
import unittest
from pathlib import Path

from source_header_core.adapters import FrozenSystemClock, GitGateway, LocalFileSystem
from source_header_core.codec import decode_document, extract_header, render_header
from source_header_core.model import ExitCode
from source_header_core.services import LintRequest, LintService, ServiceDependencies
from tests_support import (
    BASE_FIELDS,
    FOUR_SECTIONS,
    MODULE_PATH,
    IsolatedGitTestCase,
    make_py_doc,
    run_cli_text,
)


class TestFaultInjectionAndSignalChaos(IsolatedGitTestCase):
    """고급 테스트 #6: 권한 거부, ENOSPC, Git 결함, SIGINT 카오스, 거대 파일 OOM, FIFO 특수 파일."""

    def _assert_chmod_zero_fails_with_exit_2(self, target_path: Path, cli_args: list[str], restore_mode: int) -> None:
        os.chmod(target_path, 0o000)
        self.addCleanup(lambda path_ref=target_path, mode=restore_mode: path_ref.exists() and os.chmod(path_ref, mode))
        result = run_cli_text(cli_args, self.temp_dir, env=self.env)
        os.chmod(target_path, restore_mode)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)

    @unittest.skipIf(os.geteuid() == 0, "root 계정은 chmod 000을 우회함")
    def test_fi1_permission_denied_eacces_no_traceback_and_no_silent_skip(self) -> None:
        secret_dir = self.temp_dir / "unreadable_dir"
        secret_dir.mkdir()
        (secret_dir / "bad.py").write_text("print(1)\n", encoding="utf-8")
        self._assert_chmod_zero_fails_with_exit_2(secret_dir, ["lint", "."], 0o755)
        (secret_dir / "bad.py").unlink()
        secret_dir.rmdir()

        locked_file = self.write_bytes("locked.py", make_py_doc(BASE_FIELDS).encode("utf-8"))
        self._assert_chmod_zero_fails_with_exit_2(locked_file, ["lint", "locked.py"], 0o644)

        license_file = self.write_bytes("LICENSE", b"MIT License\n")
        self._assert_chmod_zero_fails_with_exit_2(license_file, ["lint", "locked.py"], 0o644)

        notices_file = self.write_bytes("THIRD_PARTY_NOTICES.md", b"# Notices\n")
        self._assert_chmod_zero_fails_with_exit_2(notices_file, ["lint", "locked.py"], 0o644)

    def test_fi2_enospc_mid_write_preserves_original_and_cleans_temp_files(self) -> None:
        target = self.write_bytes("important.py", b"original_bytes = 42\n")
        filesystem = LocalFileSystem()
        orig_fsync = os.fsync

        def fail_enospc(file_desc: int) -> None:
            _ = file_desc
            raise OSError(errno.ENOSPC, "No space left on device")

        os.fsync = fail_enospc
        try:
            with self.assertRaises(OSError):
                filesystem.atomic_write_bytes(target, b"new_bytes = 99\n")
        finally:
            os.fsync = orig_fsync

        self.assertEqual(target.read_bytes(), b"original_bytes = 42\n")
        self.assertEqual(list(self.temp_dir.glob(".source-header.tmp.*")), [])

    def test_fi3_git_missing_fallback_works_for_lint_and_init(self) -> None:
        self.write_bytes("standalone.py", b"print(1)\n")
        no_git_env = {**self.env, "PATH": "/nonexistent-empty-path"}
        self.assertEqual(run_cli_text(["init", "--license", "MIT", "standalone.py"], self.temp_dir, env=no_git_env).returncode, 0)
        self.assertEqual(run_cli_text(["lint", "standalone.py"], self.temp_dir, env=no_git_env).returncode, 0)

    def test_fi4_signal_chaos_sigint_preserves_atomic_all_or_nothing_files(self) -> None:
        self.init_git()
        originals: dict[str, bytes] = {}
        for index in range(35):
            name = f"mod_{index:02d}.py"
            payload = f"value_{index} = {index}\n".encode()
            self.write_bytes(name, payload)
            originals[name] = payload

        child_process = subprocess.Popen(
            [sys.executable, "-B", str(MODULE_PATH), "init", "--license", "MIT", "."],
            cwd=self.temp_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**self.env, "PYTHONUNBUFFERED": "1"},
        )
        assert child_process.stdout is not None and child_process.stderr is not None
        first_line = child_process.stdout.readline()
        self.assertIn(b"header added", first_line)
        child_process.send_signal(signal.SIGINT)
        _, stderr_bytes = child_process.communicate(timeout=10)
        self.assertIn(child_process.returncode, (int(ExitCode.INTERRUPTED), -signal.SIGINT))
        self.assertEqual(stderr_bytes, b"")
        modified_count = 0
        for name, orig in originals.items():
            actual = (self.temp_dir / name).read_bytes()
            if actual != orig:
                modified_count += 1
                self.assertIsNotNone(extract_header(decode_document(actual).text, name), f"corrupted: {name}")
                self.assertTrue(actual.endswith(orig))
        self.assertGreater(modified_count, 0)
        self.assertEqual(list(self.temp_dir.glob(".source-header.tmp.*")), [])

    def test_fi5_large_file_streaming_memory_bound(self) -> None:
        big_sql = self.temp_dir / "dump.sql"
        header_sql = (render_header(BASE_FIELDS, "--") + FOUR_SECTIONS.replace("# ", "-- ") + "SELECT 1;\n").encode("utf-8")
        with big_sql.open("wb") as handle:
            handle.write(header_sql)
            handle.seek(12 * 1024 * 1024)
            handle.write(b"\n")

        tracemalloc.start()
        try:
            deps = ServiceDependencies(
                vcs=GitGateway(),
                filesystem=LocalFileSystem(),
                clock=FrozenSystemClock(),
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            )
            exit_code = LintService(deps).run(LintRequest(paths=("dump.sql",), strict=True), self.temp_dir)
            _, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        self.assertEqual(exit_code, 0)
        self.assertLess(peak_bytes, 2 * 1024 * 1024)
        self.assertIn("exceeds", deps.stderr.getvalue())

    def test_fi6_fifo_special_file_does_not_hang(self) -> None:
        os.mkfifo(self.temp_dir / "pipe.py")
        walk_result = run_cli_text(["lint", "."], self.temp_dir, env=self.env, timeout=15)
        explicit_result = run_cli_text(["lint", "pipe.py"], self.temp_dir, env=self.env, timeout=15)
        self.assertEqual(walk_result.returncode, 0)
        self.assertEqual(explicit_result.returncode, 2)
        self.assertIn("special file", explicit_result.stderr)


if __name__ == "__main__":
    unittest.main()
