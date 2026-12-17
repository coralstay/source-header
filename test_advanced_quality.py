# ---
# title: test_advanced_quality
# description: 적대적 엣지케이스 E-01~E-16(CRLF·비UTF-8·index.lock·Fail-Open·BOM·글롭·심링크·설정·서러게이트) 회귀 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 단위·회귀 테스트만으로는 CRLF/비UTF-8 손상(E-01~E-02), index.lock/Fail-Open(E-03~E-04),
#   UTF-8 BOM(E-06), 글롭 프루닝 오탐/ReDoS(E-07~E-08), 심링크(E-10/E-15), --since 모호성(E-11),
#   호스틸 설정(E-12), 서러게이트(E-13), 저장소 외부 경로(E-16)를 포착할 수 없었다.
#   참고 표준: RFC 3629/8259, POSIX.1-2024, YAML 1.2.2 §5.4.
# [동작] 준비: IsolatedGitTestCase 격리 환경 → 실행: E-01~E-16 적대적 시나리오 검증 →
#   단언: 바이트 무손실, Fail-Closed 종료 코드, 선형 시간 매칭, 0 트레이스백.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] E-18~E-28 규칙·SPDX·표시폭·PEP263 회귀는 test_adversarial_rules.py에서 검증한다.
from __future__ import annotations

import io
import os
import tempfile
import time
import unittest
from pathlib import Path

from source_header_core.adapters import FrozenSystemClock, GitGateway, LocalFileSystem
from source_header_core.codec import (
    extract_header,
    insert_header_bytes,
    replace_header_field,
    replace_header_field_bytes,
)
from source_header_core.model import EncodingCorruptionError, sanitize_terminal_text
from source_header_core.ports import GitResult, StagedDiffResult, StagedEntry
from source_header_core.services import FixRequest, FixService, ServiceDependencies
from source_header_core.workspace import compile_glob_pattern
from tests_support import (
    BASE_FIELDS,
    IsolatedGitTestCase,
    load_facade_module,
    make_py_doc,
    run_cli_text,
)

facade = load_facade_module("source_header_adv")


class TestAdversarialEdgeCasesE01ToE16(IsolatedGitTestCase):
    """적대적 엣지케이스 E-01~E-16(코덱·Git·글롭·설정·심링크·경계) 전수 검증."""

    def test_e01_crlf_preserved_across_init_and_fix_staged(self) -> None:
        self.init_git()
        self.write_bytes("LICENSE", b"MIT License\r\nPermission is hereby granted, free of charge\r\n")
        self.write_bytes("crlf.py", b"#!/usr/bin/env python3\r\nprint(1)\r\n")
        init_result = run_cli_text(["init", "crlf.py"], self.temp_dir, env=self.env)
        self.assertEqual(init_result.returncode, 0, init_result.stderr)
        after_init = (self.temp_dir / "crlf.py").read_bytes()
        self.assertIn(b"\r\n", after_init)
        self.assertNotIn(b"\n", after_init.replace(b"\r\n", b""))

        aged = replace_header_field_bytes(after_init, "crlf.py", "created_date", "2026-01-01")
        aged = replace_header_field_bytes(aged, "crlf.py", "updated_date", "2026-01-02")
        self.write_bytes("crlf.py", aged)
        self.git("add", "crlf.py")
        self.git("commit", "-q", "-m", "base")

        self.write_bytes("crlf.py", aged.replace(b"print(1)\r\n", b"print(2)\r\n"))
        self.git("add", "crlf.py")
        fix_result = run_cli_text(["fix", "--staged"], self.temp_dir, env=self.env)
        self.assertEqual(fix_result.returncode, 0, fix_result.stderr)
        after_fix_worktree = (self.temp_dir / "crlf.py").read_bytes()
        self.assertEqual(after_fix_worktree, self.git("show", ":crlf.py").stdout)
        self.assertIn(b"\r\n", after_fix_worktree)
        self.assertNotIn(b"\n", after_fix_worktree.replace(b"\r\n", b""))

    def test_e02_non_utf8_body_preserved_and_non_utf8_header_fail_closed(self) -> None:
        self.init_git()
        self.write_bytes("latin_body.py", b"print(1)\n# raw bytes: \xff\xfe\x80\n")
        init_result = run_cli_text(["init", "--license", "MIT", "latin_body.py"], self.temp_dir, env=self.env)
        self.assertEqual(init_result.returncode, 0, init_result.stderr)
        inited = (self.temp_dir / "latin_body.py").read_bytes()
        self.assertIn(b"\xff\xfe\x80", inited)
        self.assertNotIn("\ufffd".encode("utf-8"), inited)

        aged = replace_header_field_bytes(inited, "latin_body.py", "created_date", "2026-01-01")
        aged = replace_header_field_bytes(aged, "latin_body.py", "updated_date", "2026-01-02")
        self.write_bytes("latin_body.py", aged)
        self.git("add", "latin_body.py")
        self.git("commit", "-q", "-m", "base")
        self.write_bytes("latin_body.py", aged + b"x = 2\n")
        self.git("add", "latin_body.py")
        fix_result = run_cli_text(["fix", "--staged"], self.temp_dir, env=self.env)
        self.assertEqual(fix_result.returncode, 0, fix_result.stderr)
        fixed = (self.temp_dir / "latin_body.py").read_bytes()
        self.assertIn(b"\xff\xfe\x80", fixed)
        self.assertNotIn("\ufffd".encode("utf-8"), fixed)

        bad_header = (
            b"# ---\n# title: bad \xff\xfe\n# description: d\n# authors: [a]\n"
            b"# license: MIT\n# status: draft\n# created_date: '2026-01-01'\n"
            b"# updated_date: '2026-01-02'\n# ---\nx = 1\n"
        )
        with self.assertRaises(EncodingCorruptionError):
            replace_header_field_bytes(bad_header, "bad.py", "updated_date", "2026-12-12")
        with self.assertRaises(EncodingCorruptionError):
            insert_header_bytes(b"print(1)\x00\n", "bin.py", BASE_FIELDS)

    def test_e03_index_lock_causes_fix_error_and_worktree_rollback(self) -> None:
        self.init_git()
        orig = make_py_doc({**BASE_FIELDS, "updated_date": "2026-01-02"}, "x = 1\n").encode("utf-8")
        self.write_bytes("a.py", orig)
        self.git("add", "a.py")
        self.git("commit", "-q", "-m", "base")
        modified = orig.replace(b"x = 1\n", b"x = 2\n")
        self.write_bytes("a.py", modified)
        self.git("add", "a.py")
        lock_file = self.temp_dir / ".git/index.lock"
        lock_file.write_bytes(b"locked")
        self.addCleanup(lock_file.unlink, missing_ok=True)
        result = run_cli_text(["fix", "--staged"], self.temp_dir, env=self.env)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("updated_date", result.stdout)
        self.assertIn("git add failed", result.stderr)
        self.assertEqual((self.temp_dir / "a.py").read_bytes(), modified)

    def test_e04_git_diff_failure_is_fail_closed(self) -> None:
        self.init_git()
        doc = make_py_doc({**BASE_FIELDS, "updated_date": "2026-01-02"}, "x = 2\n").encode("utf-8")
        self.write_bytes("a.py", doc)

        class FailingDiffVcs(GitGateway):
            def staged_entries(self, repo_root: Path) -> StagedDiffResult:
                _ = repo_root
                return StagedDiffResult(
                    git_result=GitResult(True, 0, b"", b""),
                    entries=(StagedEntry("a.py", "100644", "M"),),
                )

            def read_index_bytes(self, repo_root: Path, repo_relative_path: str) -> GitResult:
                _ = (repo_root, repo_relative_path)
                return GitResult(True, 0, doc, b"")

            def diff_worktree_vs_index(self, repo_root: Path, repo_relative_path: str) -> GitResult:
                _ = (repo_root, repo_relative_path)
                return GitResult(False, 128, b"", b"fatal: index corrupted")

        stdout_stream, stderr_stream = io.StringIO(), io.StringIO()
        dependencies = ServiceDependencies(
            vcs=FailingDiffVcs(),
            filesystem=LocalFileSystem(),
            clock=FrozenSystemClock(),
            stdout=stdout_stream,
            stderr=stderr_stream,
        )
        self.assertEqual(FixService(dependencies).run(FixRequest(staged=True), self.temp_dir), 1)
        self.assertIn("fail-closed", stderr_stream.getvalue())
        self.assertEqual((self.temp_dir / "a.py").read_bytes(), doc)

    def test_e06_utf8_bom_transparent_across_lint_init_and_set_field(self) -> None:
        self.init_git()
        bom_doc = "\ufeff" + make_py_doc(BASE_FIELDS)
        header = extract_header(bom_doc, "bom.py")
        self.assertIsNotNone(header)
        self.assertEqual(header.fields["title"], "demo")
        self.write_bytes("bom.py", bom_doc.encode("utf-8"))
        lint_result = run_cli_text(["lint", "--strict", "bom.py"], self.temp_dir, env=self.env)
        self.assertEqual((lint_result.returncode, lint_result.stdout), (0, ""))

        self.write_bytes("plain_bom.py", b"\xef\xbb\xbfprint(1)\n")
        first_init = run_cli_text(["init", "--license", "MIT", "plain_bom.py"], self.temp_dir, env=self.env)
        after1 = (self.temp_dir / "plain_bom.py").read_bytes()
        second_init = run_cli_text(["init", "--license", "MIT", "plain_bom.py"], self.temp_dir, env=self.env)
        after2 = (self.temp_dir / "plain_bom.py").read_bytes()
        self.assertEqual((first_init.returncode, second_init.returncode), (0, 0))
        self.assertTrue(after1.startswith(b"\xef\xbb\xbf# ---\n"))
        self.assertEqual(after1, after2)
        self.assertEqual(after1.count(b"\xef\xbb\xbf"), 1)

        patched = replace_header_field(bom_doc, "bom.py", "title", "updated")
        self.assertTrue(patched.startswith("\ufeff# ---\n"))
        self.assertEqual(extract_header(patched, "bom.py").fields["title"], "updated")

    def test_e07_glob_pruning_has_zero_false_positives(self) -> None:
        for hostile_exclude in ("src/x**", "**/*x**", "**/x*"):
            with self.subTest(exclude=hostile_exclude):
                matcher = compile_glob_pattern(hostile_exclude)
                self.assertFalse(matcher.matches_directory_subtree("src"))
                self.assertFalse(matcher.matches_directory_subtree("any_dir"))
        self.assertTrue(compile_glob_pattern("**/node_modules/**").matches_directory_subtree("a/node_modules"))
        self.assertTrue(compile_glob_pattern("src/gen/**").matches_directory_subtree("src/gen"))

        self.write_bytes(".source-header.json", b'{"include": ["**"], "exclude": ["src/x**", "**/*x**"]}\n')
        self.write_bytes("src/keep.py", b"print('no header')\n")
        result = run_cli_text(["lint", "."], self.temp_dir, env=self.env)
        self.assertEqual(result.returncode, 1)
        self.assertIn("src/keep.py", result.stdout)

    def test_e08_glob_redos_linear_time(self) -> None:
        matcher = compile_glob_pattern("**/" * 25 + "target.py")
        started = time.perf_counter()
        matched = matcher.match("seg/" * 35 + "other.py")
        self.assertFalse(matched)
        self.assertLess(time.perf_counter() - started, 0.05)

    def test_e10_git_symlink_120000_excluded_and_worktree_symlink_protected(self) -> None:
        self.init_git()
        good_doc = make_py_doc({**BASE_FIELDS, "updated_date": facade.today()}).encode("utf-8")
        self.write_bytes("real.py", good_doc)
        (self.temp_dir / "link.py").symlink_to("real.py")
        self.git("add", "real.py", "link.py")
        result = run_cli_text(["lint", "--staged"], self.temp_dir, env=self.env)
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        with self.assertRaises(OSError):
            LocalFileSystem().atomic_write_bytes(self.temp_dir / "link.py", b"hacked")
        self.assertEqual((self.temp_dir / "real.py").read_bytes(), good_doc)

    def test_e11_since_ref_disambiguated_from_same_named_file(self) -> None:
        self.init_git()
        self.write_bytes("v1", b"plain file named v1\n")
        self.write_bytes("ok.py", make_py_doc(BASE_FIELDS).encode("utf-8"))
        self.git("add", ".")
        self.git("commit", "-q", "-m", "base")
        self.git("tag", "v1")
        self.write_bytes("broken.py", b"print('missing header')\n")
        self.git("add", "broken.py")
        self.git("commit", "-q", "-m", "add broken")
        result = run_cli_text(["lint", "--since", "v1"], self.temp_dir, env=self.env)
        self.assertEqual(result.returncode, 1)
        self.assertIn("broken.py", result.stdout)

    def test_e12_hostile_config_bom_invalid_utf8_dir_broken_symlink_unknown_key(self) -> None:
        self.init_git()
        self.write_bytes("ok.py", make_py_doc(BASE_FIELDS).encode("utf-8"))

        self.write_bytes(".source-header.json", b'\xef\xbb\xbf{"include": ["**"], "exclude": []}\n')
        self.assertEqual(run_cli_text(["lint", "--strict", "ok.py"], self.temp_dir, env=self.env).returncode, 0)

        self.write_bytes(".source-header.json", b"\xff\xfe{}")
        utf8_result = run_cli_text(["lint", "."], self.temp_dir, env=self.env)
        self.assertEqual(utf8_result.returncode, 2)
        self.assertNotIn("Traceback", utf8_result.stderr)

        self.write_bytes(".source-header.json", b'{"excludes": ["gen/**"]}\n')
        typo_result = run_cli_text(["lint", "."], self.temp_dir, env=self.env)
        self.assertEqual(typo_result.returncode, 2)
        self.assertIn("unknown key", typo_result.stderr)

        (self.temp_dir / ".source-header.json").unlink()
        (self.temp_dir / ".source-header.json").mkdir()
        self.assertEqual(run_cli_text(["lint", "."], self.temp_dir, env=self.env).returncode, 2)
        self.assertEqual(run_cli_text(["hook", "pre-commit"], self.temp_dir, env=self.env).returncode, 2)
        (self.temp_dir / ".source-header.json").rmdir()

        (self.temp_dir / ".source-header.json").symlink_to(self.temp_dir / "nonexistent_cfg.json")
        self.assertEqual(run_cli_text(["lint", "."], self.temp_dir, env=self.env).returncode, 2)
        self.assertEqual(run_cli_text(["hook", "pre-commit"], self.temp_dir, env=self.env).returncode, 2)

    def test_e13_unicode_surrogates_rejected_without_traceback(self) -> None:
        self.write_bytes(".source-header.json", b'{"include": ["\\ud800"]}\n')
        config_result = run_cli_text(["lint", "."], self.temp_dir, env=self.env)
        self.assertEqual(config_result.returncode, 2)
        self.assertNotIn("Traceback", config_result.stderr)
        self.assertIn("surrogate", config_result.stderr)

        old_cwd = os.getcwd()
        os.chdir(self.temp_dir)
        (self.temp_dir / ".source-header.json").unlink()
        try:
            with self.assertRaises(SystemExit) as exit_context:
                facade.main(["new", "s.py", "--title", "bad\ud800title"])
            self.assertEqual(exit_context.exception.code, 2)
        finally:
            os.chdir(old_cwd)
        self.assertNotIn("\ud800", sanitize_terminal_text("ok\ud800end"))

    def test_e15_and_e16_circular_symlinks_and_outside_repo_path(self) -> None:
        self.init_git()
        (self.temp_dir / "loop.py").symlink_to("loop.py")
        loop_result = run_cli_text(["lint", "loop.py"], self.temp_dir, env=self.env)
        self.assertEqual(loop_result.returncode, 2)
        self.assertIn("symlink loop", loop_result.stderr)

        (self.temp_dir / "sub").mkdir()
        (self.temp_dir / "sub/back").symlink_to("..")
        self.assertEqual(run_cli_text(["lint", "."], self.temp_dir, env=self.env).returncode, 0)

        with tempfile.TemporaryDirectory() as other_dir:
            outside = Path(other_dir) / "bad.py"
            outside.write_text("print(1)\n", encoding="utf-8")
            outside_result = run_cli_text(["lint", str(outside)], self.temp_dir, env=self.env)
            self.assertEqual(outside_result.returncode, 2)
            self.assertIn("outside repository root", outside_result.stderr)


if __name__ == "__main__":
    unittest.main()
