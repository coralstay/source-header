# ---
# title: test_round1_codec_and_staged
# description: Round 1 독립 감사 결함 중 Fail-Closed staged index 읽기 및 단독 CR 개행 처리 회귀 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 1 감사에서 보고된 Fail-Closed staged 읽기 결함과 단독 CR 개행 결함을 코덱·서비스 전용 회귀 모듈로 분리해 arch-fitness FF-06을 준수한다.
#   참고 표준: YAML 1.2.2 §5.4 (Line Break Characters), ISO/IEC 25010 Functional Correctness & Maintainability.
# [동작] 준비: IsolatedGitTestCase 및 CorruptIndexVcs·단독 CR 샘플 → 실행: LintService/코덱/CLI 검증 → 단언: Fail-Closed exit 1 및 CR 무손실 보존.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] 실제 git index 파일 바이너리 손상 대신 VCS 포트 스텁(CorruptIndexVcs)으로 실패 경로를 재현한다.
from __future__ import annotations

import io
import unittest
from pathlib import Path

from source_header_core.adapters import FrozenSystemClock, GitGateway, LocalFileSystem
from source_header_core.codec import (
    decode_document,
    extract_body_without_header,
    extract_header,
    find_unclosed_header_line,
    insert_header_bytes,
    replace_header_field_bytes,
)
from source_header_core.model import DocumentSnapshot, LineEnding, LintOptions
from source_header_core.ports import GitResult, StagedDiffResult, StagedEntry
from source_header_core.rules import lint_document
from source_header_core.services import LintRequest, LintService, ServiceDependencies
from tests_support import BASE_FIELDS, IsolatedGitTestCase, make_py_doc, run_cli_text


class TestRound1CodecAndStagedRegressions(IsolatedGitTestCase):
    """Round 1 독립 감사 결함 중 Fail-Closed staged 및 단독 CR 회귀."""

    def test_r1_lint_staged_fails_closed_when_read_index_bytes_fails(self) -> None:
        self.init_git()

        class CorruptIndexVcs(GitGateway):
            def staged_entries(self, repo_root: Path) -> StagedDiffResult:
                _ = repo_root
                return StagedDiffResult(
                    git_result=GitResult(True, 0, b"", b""),
                    entries=(StagedEntry("bad.py", "100644", "A"),),
                )

            def read_index_bytes(self, repo_root: Path, repo_relative_path: str) -> GitResult:
                _ = (repo_root, repo_relative_path)
                return GitResult(False, 128, b"", b"fatal: corrupt index object")

        stdout_stream, stderr_stream = io.StringIO(), io.StringIO()
        dependencies = ServiceDependencies(
            vcs=CorruptIndexVcs(),
            filesystem=LocalFileSystem(),
            clock=FrozenSystemClock(),
            stdout=stdout_stream,
            stderr=stderr_stream,
        )
        self.assertEqual(LintService(dependencies).run(LintRequest(staged=True), self.temp_dir), 1)
        self.assertIn("cannot read staged content", stderr_stream.getvalue())
        self.assertIn("corrupt index object", stderr_stream.getvalue())

    def test_r1_cr_only_line_endings_supported_consistently_across_codec_and_cli(self) -> None:
        self.init_git()
        today_iso = FrozenSystemClock().today_iso()
        cr_doc = make_py_doc(
            {**BASE_FIELDS, "license": "MIT", "created_date": "2026-01-01", "updated_date": "2026-01-02"},
            "x = 1\n",
        ).replace("\n", "\r")
        cr_bytes = cr_doc.encode("utf-8")
        decoded = decode_document(cr_bytes)
        self.assertIs(decoded.line_ending, LineEnding.CR)
        self.assertEqual(extract_header(decoded.text, "cr.py").fields["title"], "demo")
        self.assertEqual(find_unclosed_header_line("# ---\r# title: x\rx = 1\r", "cr.py"), 1)
        self.assertEqual(
            lint_document(
                DocumentSnapshot("cr.py", self.temp_dir, decoded.text),
                LintOptions(strict=True, default_license="MIT"),
            ),
            [],
        )
        body = extract_body_without_header(decoded.text, "cr.py")
        self.assertIn("\r", body)
        self.assertNotIn("\n", body)

        inserted_cr = insert_header_bytes(b"\xef\xbb\xbf#!/usr/bin/env python3\rx = 1\r", "cr_plain.py", BASE_FIELDS)
        self.assertTrue(inserted_cr.startswith(b"\xef\xbb\xbf#!/usr/bin/env python3\r# ---\r"))
        self.assertNotIn(b"\n", inserted_cr)
        patched_cr = replace_header_field_bytes(cr_bytes, "cr.py", "updated_date", "2026-10-12")
        self.assertNotIn(b"\n", patched_cr)
        self.assertEqual(extract_header(patched_cr.decode("utf-8"), "cr.py").fields["updated_date"], "2026-10-12")

        self.write_bytes("cr.py", cr_bytes)
        self.git("add", "cr.py")
        self.git("commit", "-q", "-m", "cr base")
        self.assertEqual(run_cli_text(["lint", "--strict", "cr.py"], self.temp_dir, env=self.env, timeout=15).returncode, 0)
        self.write_bytes("cr.py", cr_bytes.replace(b"x = 1\r", b"x = 2\r"))
        self.git("add", "cr.py")
        self.assertEqual(run_cli_text(["fix", "--staged"], self.temp_dir, env=self.env, timeout=15).returncode, 0)
        fixed_bytes = (self.temp_dir / "cr.py").read_bytes()
        self.assertNotIn(b"\n", fixed_bytes)
        self.assertEqual(extract_header(fixed_bytes.decode("utf-8"), "cr.py").fields["updated_date"], today_iso)

        self.write_bytes("plain_cr.py", b"x = 1\r")
        self.assertEqual(run_cli_text(["init", "--license", "MIT", "plain_cr.py"], self.temp_dir, env=self.env, timeout=15).returncode, 0)
        self.assertNotIn(b"\n", (self.temp_dir / "plain_cr.py").read_bytes())
        status_result = run_cli_text(["status", "cr.py"], self.temp_dir, env=self.env, timeout=15)
        self.assertEqual(status_result.returncode, 0)
        self.assertIn("cr.py", status_result.stdout)


if __name__ == "__main__":
    unittest.main()
