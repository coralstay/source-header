# ---
# title: test_round4_runtime_and_fs
# description: Round 4 변이 감사 결함(cli_runtime·fs_adapter·clock_adapter·env_adapter) TTY/SIGPIPE/SIGINT/모드보존/2차 TOCTOU/프루닝 변이 사살 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 4 독립 변이 감사에서 cli_runtime.py(77.42%, 7/7 비동치 생존)와 fs_adapter.py(48.08%, 모드 보존 0o755->0o600 ·
#   2차 TOCTOU 해시 검증 · 디렉터리 프루닝 · is_dir 생존)가 실 스위트를 통과했다.
#   결정론적 스트림·파일시스템 심(seam) 단위 테스트로 전 내구성·보안 가드의 변이를 사살한다.
#   참고 도서·표준: Papadakis et al. 2019 (DOI: 10.1016/bs.adcom.2018.03.015), Vladimir Khorikov(유닛 테스팅 단위 테스트 Ch.4/7),
#   Michael Feathers(레거시코드활용전략), CWE-367(TOCTOU), POSIX.1-2024, no-color.org, Python signal Note on SIGPIPE.
# [동작] 준비: 가짜 TTY/BrokenPipe 스트림 및 임시 디렉터리/모킹 훅 →
#   실행: ColorPolicy·SIGPIPE/SIGINT·LocalFileSystem(0o755·L202 2차 TOCTOU·프루닝·is_dir·probe_path·O_EXCL)·Clock/Env 검증 →
#   단언: 모든 비동치 변이 및 수동 가드 삭제(DEL_TOCTOU2) 100% 사살.
# [확인] python3 -B -m unittest, pytest, mut-audit.py, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] macOS/Linux root(uid=0) 환경에서는 chmod 000 접근 거부 하위 단언 1건만 건너뛴다.
"""Round 4 cli_runtime · fs_adapter · clock_adapter · env_adapter 비동치 변이 사살 단위 테스트 스위트."""

from __future__ import annotations

import errno
import io
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from source_header_core.adapters import (
    FrozenSystemClock,
    LocalFileSystem,
    SystemEnvironment,
    format_current_timestamp_like,
    local_today_iso,
)
from source_header_core.adapters.fs_adapter import (
    _check_ancestor_safe,
    _error_detail,
    _format_stat_error,
    _is_system_private_alias,
)
from source_header_core.cli_runtime import (
    ColorPolicy,
    _exit_code_on_broken_pipe,
    _flush_or_silence_stream,
    _flush_standard_streams,
    _silence_stream_descriptor,
    run_with_clean_sigpipe,
)
from source_header_core.model import (
    ConcurrentModificationError,
    ExitCode,
    FileSystemError,
    sha256_bytes,
)
from source_header_core.ports import PathKind
from source_header_core.workspace import detect_repo_license, read_third_party_notices


class _FakeStream:
    def __init__(self, tty: bool, broken_flush: bool = False, descriptor: int | None = None) -> None:
        self._tty = tty
        self._broken_flush = broken_flush
        self._descriptor = descriptor
        self.flushed = False

    def isatty(self) -> bool:
        return self._tty

    def flush(self) -> None:
        self.flushed = True
        if self._broken_flush:
            raise BrokenPipeError("broken")

    def fileno(self) -> int:
        if self._descriptor is None:
            raise io.UnsupportedOperation("no fd")
        return self._descriptor


class TestRound4CliRuntimeMutationKillers(unittest.TestCase):
    """결함 #4: cli_runtime.py TTY·NO_COLOR·SIGPIPE·SIGINT 비동치 변이 전수 사살."""

    def test_color_policy_precedence_and_stream_isatty(self) -> None:
        fake_tty = _FakeStream(tty=True)
        fake_non_tty = _FakeStream(tty=False)
        self.assertTrue(ColorPolicy({}).should_color(fake_tty))
        self.assertFalse(ColorPolicy({}).should_color(fake_non_tty))
        self.assertFalse(ColorPolicy({}).should_color(object()))
        self.assertFalse(ColorPolicy({"NO_COLOR": "1"}).should_color(fake_tty))
        self.assertTrue(ColorPolicy({"NO_COLOR": ""}).should_color(fake_tty))
        self.assertFalse(ColorPolicy({"TERM": "dumb"}).should_color(fake_tty))
        self.assertTrue(ColorPolicy({"TERM": "xterm-256color"}).should_color(fake_tty))
        self.assertTrue(ColorPolicy({"FORCE_COLOR": "1"}).should_color(fake_non_tty))
        self.assertFalse(ColorPolicy({"FORCE_COLOR": ""}).should_color(fake_non_tty))

    def test_stream_flush_silence_and_exit_code_on_broken_pipe(self) -> None:
        self.assertFalse(_flush_or_silence_stream(None))
        healthy = _FakeStream(tty=False, broken_flush=False)
        self.assertFalse(_flush_or_silence_stream(healthy))
        self.assertTrue(healthy.flushed)

        broken = _FakeStream(tty=False, broken_flush=True)
        self.assertTrue(_flush_or_silence_stream(broken))
        _silence_stream_descriptor(None)

        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            pipe_stream = _FakeStream(tty=False, broken_flush=True, descriptor=write_fd)
            self.assertTrue(_flush_or_silence_stream(pipe_stream))
        finally:
            os.close(write_fd)

        with mock.patch("os.open", side_effect=OSError(errno.EMFILE, "too many")):
            _silence_stream_descriptor(_FakeStream(tty=False, descriptor=99))
        with mock.patch("os.open", return_value=77), mock.patch("os.dup2", side_effect=OSError(errno.EBADF, "bad")), mock.patch("os.close") as close_mock:
            _silence_stream_descriptor(_FakeStream(tty=False, descriptor=99))
            close_mock.assert_called_once_with(77)

        self.assertEqual(_exit_code_on_broken_pipe(None), int(ExitCode.BROKEN_PIPE))
        self.assertEqual(_exit_code_on_broken_pipe(0), int(ExitCode.BROKEN_PIPE))
        self.assertEqual(_exit_code_on_broken_pipe(1), 1)
        self.assertEqual(_exit_code_on_broken_pipe(2), 2)
        self.assertEqual(_exit_code_on_broken_pipe("err"), int(ExitCode.ERROR))

    def test_run_with_clean_sigpipe_handles_ok_broken_system_exit_and_sigint(self) -> None:
        with mock.patch.object(sys, "stdout", _FakeStream(False)), mock.patch.object(sys, "stderr", _FakeStream(False)):
            self.assertFalse(_flush_standard_streams())
            self.assertEqual(run_with_clean_sigpipe(lambda: 0), 0)
            self.assertEqual(run_with_clean_sigpipe(lambda: 1), 1)
            self.assertEqual(
                run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(KeyboardInterrupt())),
                int(ExitCode.INTERRUPTED),
            )
            self.assertEqual(int(ExitCode.INTERRUPTED), 130)
            with self.assertRaises(SystemExit) as exit_info:
                run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(SystemExit(2)))
            self.assertEqual(exit_info.exception.code, 2)

        with mock.patch.object(sys, "stdout", _FakeStream(False, broken_flush=True)), mock.patch.object(sys, "stderr", _FakeStream(False)):
            self.assertTrue(_flush_standard_streams())
            self.assertEqual(run_with_clean_sigpipe(lambda: 0), 141)
            self.assertEqual(run_with_clean_sigpipe(lambda: 2), 2)
            self.assertEqual(run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(SystemExit(0))), 141)
            self.assertEqual(run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(SystemExit(2))), 2)
            self.assertEqual(run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(SystemExit(None))), 141)
            self.assertEqual(run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(BrokenPipeError())), 141)


class TestRound4FileSystemAndClockMutationKillers(unittest.TestCase):
    """결함 #5: fs_adapter.py 모드 보존(0o755)·2차 TOCTOU(L202)·프루닝·is_dir·probe_path·O_EXCL 및 clock/env 검증."""

    def setUp(self) -> None:
        self._holder = tempfile.TemporaryDirectory()
        self.addCleanup(self._holder.cleanup)
        self.root = Path(self._holder.name).resolve()
        self.filesystem = LocalFileSystem()

    def test_stat_predicates_probe_path_and_directory_license_notices(self) -> None:
        self.assertEqual(_format_stat_error("p", OSError(errno.ELOOP, "loop"))[0], PathKind.SYMLINK_LOOP)
        self.assertEqual(_format_stat_error("p", OSError(errno.ENOENT, "missing"))[0], PathKind.MISSING)
        self.assertEqual(_format_stat_error("p", OSError(errno.EACCES, "denied")), (PathKind.ERROR, "p: denied"))

        regular = self.root / "script.py"
        regular.write_bytes(b"print(1)\n")
        subdir = self.root / "subdir"
        subdir.mkdir()
        missing = self.root / "missing.py"
        link_to_file = self.root / "link.py"
        link_to_file.symlink_to(regular)
        broken_link = self.root / "broken.py"
        broken_link.symlink_to(missing)
        loop_a = self.root / "loop_a"
        loop_b = self.root / "loop_b"
        loop_a.symlink_to(loop_b)
        loop_b.symlink_to(loop_a)
        fifo_path = self.root / "fifo.py"
        os.mkfifo(fifo_path)

        self.assertTrue(self.filesystem.exists(regular))
        self.assertFalse(self.filesystem.is_symlink(regular))
        self.assertTrue(self.filesystem.is_regular_file(regular))
        self.assertFalse(self.filesystem.is_dir(regular))
        self.assertTrue(self.filesystem.is_dir(subdir))
        self.assertFalse(self.filesystem.is_regular_file(subdir))
        self.assertFalse(self.filesystem.is_dir(missing))
        self.assertFalse(self.filesystem.is_regular_file(missing))
        self.assertTrue(self.filesystem.is_symlink(link_to_file))
        self.assertFalse(self.filesystem.is_regular_file(link_to_file))
        self.assertEqual(self.filesystem.resolve_path(link_to_file), regular)

        nul_path = Path("bad\x00name.py")
        self.assertFalse(self.filesystem.exists(nul_path))
        self.assertFalse(self.filesystem.is_symlink(nul_path))
        self.assertFalse(self.filesystem.is_regular_file(nul_path))
        self.assertFalse(self.filesystem.is_dir(nul_path))
        with mock.patch.object(Path, "exists", side_effect=ValueError("nul")):
            self.assertFalse(self.filesystem.exists(regular))
        with mock.patch.object(Path, "is_symlink", side_effect=ValueError("nul")):
            self.assertFalse(self.filesystem.is_symlink(regular))
        self.assertEqual(self.filesystem.probe_path(nul_path, "bad.py").kind, PathKind.ERROR)
        with self.assertRaises(FileSystemError) as resolve_err:
            self.filesystem.resolve_path(nul_path)
        self.assertNotIn("None", str(resolve_err.exception))

        self.assertEqual(self.filesystem.probe_path(regular, "script.py").kind, PathKind.FILE)
        self.assertEqual(self.filesystem.probe_path(subdir, "subdir").kind, PathKind.DIRECTORY)
        self.assertEqual(self.filesystem.probe_path(missing, "missing.py").kind, PathKind.MISSING)
        self.assertEqual(self.filesystem.probe_path(broken_link, "broken.py").kind, PathKind.MISSING)
        self.assertEqual(self.filesystem.probe_path(loop_a, "loop_a").kind, PathKind.SYMLINK_LOOP)
        self.assertEqual(self.filesystem.probe_path(fifo_path, "fifo.py").kind, PathKind.SPECIAL)

        (self.root / "LICENSE").mkdir()
        (self.root / "THIRD_PARTY_NOTICES.md").mkdir()
        (self.root / "COPYING").write_bytes(b"Permission is hereby granted, free of charge\n")
        self.assertEqual(detect_repo_license(self.root, self.filesystem), "MIT")
        self.assertEqual(read_third_party_notices(self.root, self.filesystem), "")

    def test_atomic_write_preserves_0755_mode_and_enforces_second_toctou_check(self) -> None:
        executable = self.root / "tool.sh"
        original_bytes = b"#!/usr/bin/env bash\necho ok\n"
        executable.write_bytes(original_bytes)
        os.chmod(executable, 0o755)

        updated_bytes = b"#!/usr/bin/env bash\n# updated\necho ok\n"
        self.filesystem.atomic_write_bytes(executable, updated_bytes, expected_sha256=sha256_bytes(original_bytes))
        self.assertEqual(executable.read_bytes(), updated_bytes)
        self.assertEqual(stat.S_IMODE(os.stat(executable).st_mode), 0o755)

        brand_new = self.root / "brand_new.py"
        self.filesystem.atomic_write_bytes(brand_new, b"x = 1\n")
        self.assertEqual(brand_new.read_bytes(), b"x = 1\n")

        symlink_target = self.root / "sym.py"
        symlink_target.symlink_to(brand_new)
        with self.assertRaises(FileSystemError):
            self.filesystem.atomic_write_bytes(symlink_target, b"overwrite\n")

        race_file = self.root / "race_l202.py"
        race_file.write_bytes(b"initial = 1\n")
        initial_hash = sha256_bytes(b"initial = 1\n")
        concurrent_edit = b"concurrent = 2\n"
        real_chmod = os.chmod

        def mutate_after_fsync_before_replace(target_path: object, mode: int) -> None:
            real_chmod(target_path, mode)  # type: ignore[arg-type]
            race_file.write_bytes(concurrent_edit)

        with mock.patch("os.chmod", side_effect=mutate_after_fsync_before_replace), self.assertRaises(ConcurrentModificationError):
            self.filesystem.atomic_write_bytes(race_file, b"stale = 3\n", expected_sha256=initial_hash)
        self.assertEqual(race_file.read_bytes(), concurrent_edit)
        self.assertEqual(list(self.root.glob(".source-header.tmp.*")), [])

        with mock.patch("os.replace", side_effect=OSError(errno.EIO, "io error")), self.assertRaises(FileSystemError) as replace_err:
            self.filesystem.atomic_write_bytes(brand_new, b"x = 2\n")
        self.assertEqual(str(replace_err.exception), f"{brand_new}: io error")
        self.assertEqual(list(self.root.glob(".source-header.tmp.*")), [])

        real_lstat = os.lstat

        def deny_target_lstat(target_arg: object) -> os.stat_result:
            if Path(str(target_arg)) == brand_new:
                raise OSError(errno.EACCES, "stat denied")
            return real_lstat(target_arg)  # type: ignore[arg-type]

        with mock.patch("os.lstat", side_effect=deny_target_lstat), self.assertRaises(FileSystemError) as stat_err:
            self.filesystem.atomic_write_bytes(brand_new, b"x = 2\n")
        self.assertEqual(str(stat_err.exception), f"{brand_new}: stat denied")

        with mock.patch.object(self.filesystem, "is_symlink", return_value=False), self.assertRaises(FileSystemError):
            self.filesystem._capture_existing_mode(symlink_target)

    def test_walk_directory_pruning_read_errors_and_exclusive_create(self) -> None:
        src_dir = self.root / "src"
        src_dir.mkdir()
        (src_dir / "keep.py").write_bytes(b"x = 1\n")
        (src_dir / "file_link.py").symlink_to(src_dir / "keep.py")
        git_dir = self.root / ".git"
        git_dir.mkdir()
        (git_dir / "ignored.py").write_bytes(b"x = 0\n")
        pruned_dir = self.root / "node_modules" / "locked"
        pruned_dir.mkdir(parents=True)
        (pruned_dir / "hidden.py").write_bytes(b"x = 9\n")
        sym_dir = self.root / "symdir"
        sym_dir.symlink_to(src_dir)

        if os.geteuid() != 0:
            os.chmod(pruned_dir, 0o000)
            self.addCleanup(lambda: pruned_dir.exists() and os.chmod(pruned_dir, 0o755))

        seen_callbacks: list[str] = []

        def should_descend(candidate: Path) -> bool:
            seen_callbacks.append(candidate.name)
            return candidate.name != "node_modules"

        walked = self.filesystem.walk_directory(self.root, should_descend)
        self.assertEqual(walked.errors, ())
        self.assertEqual(walked.file_paths, (src_dir / "keep.py",))
        self.assertIn("node_modules", seen_callbacks)
        self.assertNotIn("locked", seen_callbacks)
        self.assertNotIn(".git", seen_callbacks)
        self.assertNotIn("symdir", seen_callbacks)

        self.assertEqual(self.filesystem.file_size(src_dir / "keep.py"), 6)
        self.assertEqual(self.filesystem.read_bytes(src_dir / "keep.py"), b"x = 1\n")
        self.assertEqual(self.filesystem.read_head_bytes(src_dir / "keep.py", 3), b"x =")
        with self.assertRaises(FileSystemError):
            self.filesystem.read_bytes(src_dir)
        with self.assertRaises(FileSystemError) as missing_err:
            self.filesystem.read_head_bytes(self.root / "missing.py", 10)
        self.assertNotIn("[Errno", str(missing_err.exception))

        created = self.root / "nested" / "fresh.py"
        real_open = os.open
        captured_modes: list[int] = []
        captured_flags: list[int] = []

        def spy_open(path_arg: object, flags: int, mode: int = 0o777) -> int:
            captured_flags.append(flags)
            captured_modes.append(mode)
            return real_open(path_arg, flags, mode)  # type: ignore[arg-type]

        with mock.patch("os.open", side_effect=spy_open):
            self.filesystem.exclusive_create_bytes(created, b"fresh = 1\n")
        expected_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        self.assertEqual(captured_modes, [0o666])
        self.assertEqual(captured_flags, [expected_flags])
        self.assertEqual(created.read_bytes(), b"fresh = 1\n")
        with self.assertRaises(FileExistsError):
            self.filesystem.exclusive_create_bytes(created, b"dup\n")

        fail_create = self.root / "nested" / "aborted.py"
        with mock.patch("os.fsync", side_effect=OSError(errno.ENOSPC, "disk full")), self.assertRaises(FileSystemError) as fsync_err:
            self.filesystem.exclusive_create_bytes(fail_create, b"data\n")
        self.assertEqual(str(fsync_err.exception), f"{fail_create}: disk full")
        self.assertFalse(fail_create.exists())

    def test_filesystem_error_formatting_for_walk_read_mkdir_and_open(self) -> None:
        sample = self.root / "sample.py"
        sample.write_bytes(b"ok\n")
        link_sample = self.root / "link_sample.py"
        link_sample.symlink_to(sample)
        with self.assertRaises(FileSystemError):
            self.filesystem.read_bytes(link_sample)
        with self.assertRaises(FileSystemError):
            self.filesystem.file_size(link_sample)
        with self.assertRaises(FileSystemError):
            self.filesystem.file_size(self.root / "missing.py")

        class _FailingHandle:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, *_args):
                raise OSError(errno.EACCES, "read denied")

        with mock.patch("os.fdopen", return_value=_FailingHandle()), self.assertRaises(FileSystemError) as read_err:
            self.filesystem.read_bytes(sample)
        self.assertEqual(str(read_err.exception), f"{sample}: read denied")

        with mock.patch("os.fdopen", return_value=_FailingHandle()), self.assertRaises(FileSystemError) as head_err:
            self.filesystem.read_head_bytes(sample, 4)
        self.assertEqual(str(head_err.exception), f"{sample}: read denied")

        blocked_child = sample / "child.py"
        with self.assertRaises(FileSystemError) as mkdir_err:
            self.filesystem.exclusive_create_bytes(blocked_child, b"x\n")
        self.assertNotIn("[Errno", str(mkdir_err.exception))

        with mock.patch("os.open", side_effect=OSError(errno.EACCES, "open denied")), self.assertRaises(FileSystemError) as open_err:
            self.filesystem.exclusive_create_bytes(self.root / "denied.py", b"x\n")
        self.assertEqual(str(open_err.exception), f"{self.root / 'denied.py'}: open denied")

        def fake_walk(start_dir: Path, onerror=None, followlinks: bool = False):
            _ = (start_dir, followlinks)
            if onerror is not None:
                onerror(OSError(errno.EACCES, "walk denied", "/bad/dir"))
            return iter(())

        with mock.patch("os.walk", side_effect=fake_walk):
            walk_outcome = self.filesystem.walk_directory(self.root, lambda _path: True)
        self.assertEqual(walk_outcome.errors, ("/bad/dir: walk denied",))

    def test_symlink_ancestors_nofollow_and_system_alias_guards(self) -> None:
        real_dir = self.root / "real_dir"
        real_dir.mkdir()
        target_inside = real_dir / "file.py"
        target_inside.write_bytes(b"ok = 1\n")
        ancestor_link = self.root / "ancestor_link"
        ancestor_link.symlink_to(real_dir)

        with self.assertRaises(FileSystemError):
            self.filesystem.atomic_write_bytes(ancestor_link / "file.py", b"bad\n")
        with self.assertRaises(FileSystemError):
            self.filesystem.exclusive_create_bytes(ancestor_link / "new.py", b"bad\n")
        with self.assertRaises(FileSystemError):
            self.filesystem.read_bytes(ancestor_link / "file.py")
        with self.assertRaises(FileSystemError):
            self.filesystem.file_size(ancestor_link / "file.py")
        self.assertEqual(target_inside.read_bytes(), b"ok = 1\n")

        self.assertEqual(_error_detail(ValueError("raw detail")), "raw detail")
        self.assertFalse(_check_ancestor_safe(self.root / "missing_dir", self.root / "missing_dir/a.py"))
        self.assertFalse(_is_system_private_alias(ancestor_link))
        with mock.patch("os.readlink", return_value="private/tmp"):
            self.assertTrue(_is_system_private_alias(Path("/tmp")))
        with mock.patch("os.readlink", return_value="other/tmp"):
            self.assertFalse(_is_system_private_alias(Path("/tmp")))
        with mock.patch("os.readlink", side_effect=OSError(errno.EINVAL, "not link")):
            self.assertFalse(_is_system_private_alias(Path("/tmp")))
        with self.assertRaises(FileSystemError) as nul_read_err:
            self.filesystem.read_bytes(Path("bad\x00ancestor/file.py"))
        self.assertNotIn("None", str(nul_read_err.exception))

        read_fallback_flags: list[int] = []
        real_open = os.open

        class OsWithoutReadExtras:
            def open(self, path_arg: object, flags: int, mode: int = 0o777) -> int:
                read_fallback_flags.append(flags)
                return real_open(path_arg, flags, mode)  # type: ignore[arg-type]

            def __getattr__(self, attribute_name: str) -> object:
                if attribute_name in ("O_NONBLOCK", "O_NOFOLLOW"):
                    raise AttributeError(attribute_name)
                return getattr(os, attribute_name)

        with mock.patch("source_header_core.adapters.fs_adapter.os", OsWithoutReadExtras()):
            self.assertEqual(self.filesystem.read_bytes(target_inside), b"ok = 1\n")
        self.assertEqual(read_fallback_flags, [os.O_RDONLY])

    def test_pre_write_toctou_skips_temp_file_and_open_flags_fallback_invariant(self) -> None:
        stale_target = self.root / "prewrite_toctou.py"
        stale_target.write_bytes(b"current = 1\n")
        with (
            mock.patch("tempfile.NamedTemporaryFile", wraps=tempfile.NamedTemporaryFile) as temp_spy,
            self.assertRaises(ConcurrentModificationError),
        ):
            self.filesystem.atomic_write_bytes(
                stale_target,
                b"replacement = 2\n",
                expected_sha256=sha256_bytes(b"outdated = 0\n"),
            )
        self.assertEqual(temp_spy.call_count, 0)
        self.assertEqual(stale_target.read_bytes(), b"current = 1\n")
        self.assertEqual(list(self.root.glob(".source-header.tmp.*")), [])

        fallback_flags: list[int] = []
        real_open = os.open

        class OsWithoutNoFollow:
            def open(self, path_arg: object, flags: int, mode: int = 0o777) -> int:
                fallback_flags.append(flags)
                return real_open(path_arg, flags, mode)  # type: ignore[arg-type]

            def __getattr__(self, attribute_name: str) -> object:
                if attribute_name == "O_NOFOLLOW":
                    raise AttributeError("O_NOFOLLOW unavailable")
                return getattr(os, attribute_name)

        fallback_file = self.root / "fallback_open.py"
        with mock.patch("source_header_core.adapters.fs_adapter.os", OsWithoutNoFollow()):
            self.filesystem.exclusive_create_bytes(fallback_file, b"ok = 1\n")
        self.assertEqual(fallback_flags, [os.O_WRONLY | os.O_CREAT | os.O_EXCL])
        self.assertEqual(fallback_file.read_bytes(), b"ok = 1\n")

    def test_clock_adapter_and_environment_adapter(self) -> None:
        fixed = FrozenSystemClock(datetime(2026, 12, 11, 9, 5, tzinfo=timezone.utc))
        self.assertEqual(fixed.today_iso(), "2026-12-11")
        self.assertEqual(fixed.timestamp_like("2026-10-01 08:30"), "2026-12-11 09:05")
        self.assertEqual(fixed.timestamp_like("2026-10-01"), "2026-12-11")
        self.assertEqual(fixed.timestamp_like("invalid 08:30"), "2026-12-11")
        self.assertEqual(fixed.timestamp_like(None), "2026-12-11")
        self.assertRegex(local_today_iso(), r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(format_current_timestamp_like("2026-01-01 00:00"), r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

        with mock.patch.dict(os.environ, {"SH_TEST_ENV_KEY": "env-ok"}):
            env_adapter = SystemEnvironment()
            self.assertEqual(env_adapter.get("SH_TEST_ENV_KEY"), "env-ok")
            self.assertEqual(env_adapter.get("SH_TEST_MISSING_KEY", "fallback"), "fallback")


if __name__ == "__main__":
    unittest.main()
