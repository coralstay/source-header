# ---
# title: test_concurrency_toctou
# description: 동시성 및 TOCTOU 경합(CT-1~CT-4: 병렬 fix, 동시 편집 보호, 병렬 new O_EXCL, 자정 고정 시계) 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 병렬 fix --staged, 작업트리 동시 편집(TOCTOU), 병렬 new O_EXCL, 23:59:59->00:00:00 자정 경계에서
#   데이터 덮어쓰기·거짓 B8 오류·경합 파손을 원천 차단하는지 검증한다(POSIX open(2)/rename(2); Martin Kleppmann, DDIA).
# [동작] 준비: IsolatedGitTestCase 및 ThreadPoolExecutor/Barrier → 실행: CT-1~CT-4 → 단언: 원자성·일관성 100% 보장.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] 로컬 POSIX 파일시스템 기반 동시성을 검증하며 네트워크 파일시스템(NFS) 락 의미론은 범위 밖이다.
from __future__ import annotations

import io
import os
import stat
import subprocess
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from source_header_core.adapters import FrozenSystemClock, GitGateway, LocalFileSystem
from source_header_core.codec import decode_document, extract_header
from source_header_core.services import (
    FixRequest,
    FixService,
    HookService,
    MetadataDeriver,
    ServiceDependencies,
)
from source_header_core.workspace import WorkspaceConfig
from tests_support import (
    BASE_FIELDS,
    IsolatedGitTestCase,
    load_facade_module,
    make_py_doc,
    run_cli_text,
)

facade = load_facade_module("source_header_ct_test")


class TestConcurrencyAndToctou(IsolatedGitTestCase):
    """고급 테스트 #7: 병렬 fix --staged, TOCTOU 편집 보호, 병렬 new O_EXCL, 자정 경계 고정 시계."""

    def test_ct1_parallel_fix_staged_never_corrupts_or_lies(self) -> None:
        self.init_git()
        original_document = make_py_doc({**BASE_FIELDS, "updated_date": "2026-01-02"}, "x = 1\n").encode("utf-8")
        self.write_bytes("shared.py", original_document)
        self.git("add", "shared.py")
        self.git("commit", "-q", "-m", "base")
        self.write_bytes("shared.py", original_document.replace(b"x = 1\n", b"x = 2\n"))
        self.git("add", "shared.py")

        barrier = threading.Barrier(4)

        def worker() -> subprocess.CompletedProcess:
            barrier.wait()
            return run_cli_text(["fix", "--staged"], self.temp_dir, env=self.env)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: worker(), range(4)))

        self.assertGreaterEqual(sum(1 for item in results if item.returncode == 0), 1)
        worktree_bytes = (self.temp_dir / "shared.py").read_bytes()
        self.assertEqual(worktree_bytes, self.git("show", ":shared.py").stdout)
        self.assertEqual(
            extract_header(decode_document(worktree_bytes).text, "shared.py").fields["updated_date"],
            facade.today(),
        )

    def test_ct2_fix_staged_toctou_preserves_concurrent_user_edit(self) -> None:
        self.init_git()
        original_document = make_py_doc({**BASE_FIELDS, "updated_date": "2026-01-02"}, "x = 1\n").encode("utf-8")
        self.write_bytes("race.py", original_document)
        self.git("add", "race.py")
        self.git("commit", "-q", "-m", "base")
        staged_document = original_document.replace(b"x = 1\n", b"x = 2\n")
        self.write_bytes("race.py", staged_document)
        self.git("add", "race.py")
        user_unsaved = staged_document + b"# user unsaved edit\n"

        class RacingFileSystem(LocalFileSystem):
            def __init__(self) -> None:
                self.injected = False

            def atomic_write_bytes(self, path: Path, content: bytes, expected_sha256: str | None = None) -> None:
                if not self.injected and path.name == "race.py":
                    self.injected = True
                    path.write_bytes(user_unsaved)
                super().atomic_write_bytes(path, content, expected_sha256=expected_sha256)

        stderr_stream = io.StringIO()
        dependencies = ServiceDependencies(
            vcs=GitGateway(),
            filesystem=RacingFileSystem(),
            clock=FrozenSystemClock(),
            stdout=io.StringIO(),
            stderr=stderr_stream,
        )
        self.assertEqual(FixService(dependencies).run(FixRequest(staged=True), self.temp_dir), 1)
        self.assertEqual((self.temp_dir / "race.py").read_bytes(), user_unsaved)
        self.assertIn("changed concurrently", stderr_stream.getvalue())

    def test_ct2b_post_fsync_second_toctou_and_executable_mode_preservation(self) -> None:
        self.init_git()
        script_path = self.write_bytes("runner.sh", b"#!/usr/bin/env bash\necho ok\n")
        os.chmod(script_path, 0o755)
        self.assertEqual(run_cli_text(["init", "--license", "MIT", "runner.sh"], self.temp_dir, env=self.env).returncode, 0)
        self.assertEqual(stat.S_IMODE(os.stat(script_path).st_mode), 0o755)

        aged = script_path.read_text(encoding="utf-8").replace(facade.today(), "2026-01-02")
        script_path.write_text(aged, encoding="utf-8")
        self.git("add", "runner.sh")
        self.git("commit", "-q", "-m", "exec base")
        staged_script = aged.replace("echo ok", "echo changed").encode("utf-8")
        script_path.write_bytes(staged_script)
        self.git("add", "runner.sh")
        self.assertEqual(run_cli_text(["fix", "--staged"], self.temp_dir, env=self.env).returncode, 0)
        self.assertEqual(stat.S_IMODE(os.stat(script_path).st_mode), 0o755)

        aged_race = make_py_doc({**BASE_FIELDS, "updated_date": "2026-01-02"}, "x = 1\n").encode("utf-8")
        race_file = self.write_bytes("post_fsync.py", aged_race)
        self.git("add", "post_fsync.py")
        self.git("commit", "-q", "-m", "race base")
        staged_race = aged_race.replace(b"x = 1\n", b"x = 2\n")
        race_file.write_bytes(staged_race)
        self.git("add", "post_fsync.py")
        late_user_edit = staged_race + b"# late concurrent edit\n"
        real_chmod = os.chmod

        def inject_late_race(target_path: object, mode: int) -> None:
            real_chmod(target_path, mode)  # type: ignore[arg-type]
            race_file.write_bytes(late_user_edit)

        stderr_stream = io.StringIO()
        dependencies = ServiceDependencies(
            vcs=GitGateway(),
            filesystem=LocalFileSystem(),
            clock=FrozenSystemClock(),
            stdout=io.StringIO(),
            stderr=stderr_stream,
        )
        with mock.patch("os.chmod", side_effect=inject_late_race):
            self.assertEqual(FixService(dependencies).run(FixRequest(staged=True), self.temp_dir), 1)
        self.assertEqual(race_file.read_bytes(), late_user_edit)
        self.assertIn("changed concurrently", stderr_stream.getvalue())
        self.assertEqual(list(self.temp_dir.glob(".source-header.tmp.*")), [])

    def test_ct3_parallel_new_exclusive_create_exactly_one_wins(self) -> None:
        self.init_git()
        workers = 8
        barrier = threading.Barrier(workers)

        def worker() -> subprocess.CompletedProcess:
            barrier.wait()
            return run_cli_text(["new", "contested.py", "--title", "race", "--license", "MIT"], self.temp_dir, env=self.env)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda _: worker(), range(workers)))

        wins = [item for item in results if item.returncode == 0]
        losses = [item for item in results if item.returncode == 1]
        self.assertEqual(len(wins), 1, [(item.returncode, item.stderr) for item in results])
        self.assertEqual(len(losses), workers - 1)
        self.assertEqual(extract_header((self.temp_dir / "contested.py").read_text(encoding="utf-8"), "contested.py").fields["title"], "race")

    def test_ct4_midnight_rollover_clock_consistency_in_hook(self) -> None:
        self.init_git()
        self.write_bytes(".source-header.json", b"{}\n")
        original_document = make_py_doc({**BASE_FIELDS, "updated_date": "2026-12-01"}, "x = 1\n").encode("utf-8")
        self.write_bytes("mid.py", original_document)
        self.git("add", "mid.py", ".source-header.json")
        self.git("commit", "-q", "-m", "base")
        self.write_bytes("mid.py", original_document.replace(b"x = 1\n", b"x = 2\n"))
        self.git("add", "mid.py")

        frozen = FrozenSystemClock(datetime(2026, 12, 11, 23, 59, 59, tzinfo=timezone.utc))
        stdout_stream, stderr_stream = io.StringIO(), io.StringIO()
        dependencies = ServiceDependencies(
            vcs=GitGateway(),
            filesystem=LocalFileSystem(),
            clock=frozen,
            stdout=stdout_stream,
            stderr=stderr_stream,
        )
        self.assertEqual(
            HookService(dependencies).run_pre_commit(self.temp_dir),
            0,
            stdout_stream.getvalue() + stderr_stream.getvalue(),
        )
        self.assertNotIn("B8", stdout_stream.getvalue())
        self.assertEqual(
            extract_header(decode_document(self.git("show", ":mid.py").stdout).text, "mid.py").fields["updated_date"],
            "2026-12-11",
        )
        workspace = WorkspaceConfig.from_ports(self.temp_dir, GitGateway(), LocalFileSystem())
        derived = MetadataDeriver(dependencies).derive(workspace, "brand_new.py", "MIT")
        self.assertEqual((derived["created_date"], derived["updated_date"]), ("2026-12-11", "2026-12-11"))


if __name__ == "__main__":
    unittest.main()
