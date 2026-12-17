# ---
# title: test_round2_regressions
# description: Round 2 독립 검증 결함(Facade·순수 인메모리 포트·L1 C블록/Markdown·타입 값객체·깊은 불변·EOF CRLF) 회귀 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 2 감사에서 발견된 Facade 계약 파손, 포트 우회, L1 데드코드, 위치·의미 결합, 얕은 frozen 누수,
#   EOF CRLF 개행 파손이 재발하지 않도록 실증 재현 시나리오를 자동 회귀 테스트로 고정한다.
#   참고 도서·표준: Martin Fowler(리팩터링 2판), Robert C. Martin(클린 소프트웨어 LSP/DIP/SRP/ISP),
#   Tom Hombergs(만들면서 배우는 클린 아키텍처), Neal Ford(소프트웨어 아키텍처 The Hard Parts),
#   조영호(오브젝트), REUSE Spec v3.3, YAML 1.2.2 §5.4.
# [동작] 준비: Strangler Facade 및 인메모리 InMemoryFileSystem/InMemoryVcs/FixedClock →
#   실행: Facade·가상루트 포트·L1 블록주석·타입 값객체·깊은 불변성·EOF CRLF 검증 → 단언: 100% 통과.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] 신규 프로세스 임포트 격리·SDP·전 저장소 arch-fitness 검사는 test_architectural_fitness.py에서 수행한다.
from __future__ import annotations

import argparse
import io
import os
import unittest
from pathlib import Path
from types import MappingProxyType
from unittest import mock

from source_header_core.codec import (
    FieldEditPlan,
    extract_header,
    replace_header_field,
    replace_header_field_bytes,
)
from source_header_core.model import (
    DocumentSnapshot,
    DocumentStatus,
    DuplicateKeyOccurrence,
    Finding,
    HeaderBlock,
    ImmutableList,
    LintOptions,
    Severity,
    StatusRow,
)
from source_header_core.ports import (
    PathKind,
    SinceDiffResult,
    StagedDiffResult,
    VcsErrorKind,
)
from source_header_core.rules import DEFAULT_RULES, RuleEngine, lint_document
from source_header_core.services import (
    FixRequest,
    FixService,
    HookService,
    InitRequest,
    InitService,
    LintRequest,
    LintService,
    MetadataDeriver,
    NewFileRequest,
    NewFileService,
    ServiceDependencies,
    StatusRequest,
    StatusService,
)
from source_header_core.workspace import (
    GlobToken,
    GlobTokenKind,
    WorkspaceConfig,
    detect_repo_license,
    discover_target_paths,
    load_config_file,
    read_third_party_notices,
)
from tests_support import (
    BASE_FIELDS,
    FixedClock,
    InMemoryFileSystem,
    InMemoryVcs,
    IsolatedGitTestCase,
    load_facade_module,
    make_py_doc,
)

facade = load_facade_module("source_header_r2_test")
VIRTUAL_ROOT = Path("/nonexistent_virtual_repo_xyz_12345")


class TestRound2FacadeAndSeams(IsolatedGitTestCase):
    """결함 #1: Strangler Facade 계약(RULES, Workspace.load LSP, LintContext.header, 13개 레거시 심볼, Seam)."""

    def test_r2_d1_rules_adapters_accept_both_legacy_and_single_arg_and_lint_text_honors_rules(self) -> None:
        context = facade.LintContext("a.py", self.temp_dir)
        single_arg_findings = facade.RULES[0](context)
        two_arg_findings = facade.RULES[0]({}, context)
        self.assertEqual([item.code for item in single_arg_findings], ["F001"] * 7)
        self.assertEqual([item.code for item in two_arg_findings], ["F001"] * 7)

        saved_rules = list(facade.RULES)
        try:
            facade.RULES.clear()
            self.assertEqual(facade.lint_text("# ---\n# title: x\n# ---\n", "a.py", context), [])
            facade.RULES.append(
                lambda context_argument: [Finding(context_argument.path, 1, Severity.WARNING, "C999", "custom")]
            )
            custom_findings = facade.lint_text("# ---\n# title: x\n# ---\n", "a.py", context)
            self.assertEqual([item.code for item in custom_findings], ["C999"])
        finally:
            facade.RULES[:] = saved_rules

    def test_r2_d1_workspace_load_lsp_prepopulated_header_and_legacy_exports(self) -> None:
        loaded = facade.Workspace.load()
        self.assertIsInstance(loaded, facade.Workspace)

        header = facade.extract_header("# ---\n# title: pre\n# ---\n", "a.py")
        prepopulated_context = facade.LintContext("a.py", self.temp_dir, header=header)
        codes = [item.code for item in facade.lint_text("", "a.py", prepopulated_context)]
        self.assertNotIn("H001", codes)
        self.assertIn("F001", codes)

        legacy_exports = (
            "rule_required", "rule_unknown", "rule_types", "rule_status", "rule_dates",
            "rule_lifecycle", "rule_date_order", "rule_license", "rule_upstream",
            "rule_fresh", "rule_sections", "rule_markers", "SPDX_LINE_RE",
        )
        for symbol in legacy_exports:
            self.assertTrue(hasattr(facade, symbol), f"missing legacy export: {symbol}")

    def test_r2_d1_init_command_honors_patched_today_and_derive_fields(self) -> None:
        self.init_git()
        target = self.write_bytes("sample.py", b"print(1)\n")
        old_cwd = os.getcwd()
        os.chdir(self.temp_dir)
        try:
            args = argparse.Namespace(paths=["sample.py"], license="MIT")
            with mock.patch.object(facade, "derive_fields", side_effect=AssertionError("seam hit")), self.assertRaises(AssertionError):
                facade.cmd_init(args)
            with mock.patch("sys.stdout", io.StringIO()), mock.patch.object(facade, "today", return_value="1999-01-01"):
                exit_code = facade.cmd_init(args)
            self.assertEqual(exit_code, 0)
            extracted = facade.extract_header(target.read_text(encoding="utf-8"), "sample.py")
            self.assertIsNotNone(extracted)
            self.assertEqual(extracted.fields["created_date"], "1999-01-01")
            self.assertEqual(extracted.fields["updated_date"], "1999-01-01")
        finally:
            os.chdir(old_cwd)


class TestRound2PureInMemoryPorts(unittest.TestCase):
    """결함 #2 & #4: OS에 전혀 없는 가상 루트에서 순수 인메모리 포트로 workspace·services 전수 실행."""

    def _build_virtual_dependencies(
        self,
        files: dict[Path, bytes],
        staged: dict[str, bytes] | None = None,
        head: dict[str, bytes] | None = None,
        since_by_ref: dict[str, list[str]] | None = None,
        is_git_repo: bool = True,
        environment_map: dict[str, str] | None = None,
    ) -> tuple[InMemoryFileSystem, InMemoryVcs, ServiceDependencies, io.StringIO, io.StringIO]:
        filesystem = InMemoryFileSystem(files=files)
        vcs = InMemoryVcs(
            repo_root=VIRTUAL_ROOT,
            staged=staged,
            head=head,
            since_by_ref=since_by_ref,
            filesystem=filesystem,
            is_git_repo=is_git_repo,
            user_name=None if environment_map is not None else "virtual-dev",
        )
        stdout_stream, stderr_stream = io.StringIO(), io.StringIO()
        dependencies = ServiceDependencies(
            vcs=vcs,
            filesystem=filesystem,
            clock=FixedClock("2026-12-12"),
            stdout=stdout_stream,
            stderr=stderr_stream,
            environ=environment_map if environment_map is not None else {"USER": "env-fallback"},
            linter=RuleEngine(),
        )
        return filesystem, vcs, dependencies, stdout_stream, stderr_stream

    def test_r2_d2_workspace_and_lint_since_and_hook_work_on_virtual_root(self) -> None:
        missing_q001 = make_py_doc(BASE_FIELDS, sections="").encode("utf-8")
        stale_document = make_py_doc({**BASE_FIELDS, "updated_date": "2026-10-01"}, body="x = 2\n").encode("utf-8")
        head_document = make_py_doc({**BASE_FIELDS, "updated_date": "2026-10-01"}, body="x = 1\n").encode("utf-8")
        files = {
            VIRTUAL_ROOT / ".source-header.json": b'{"include": ["src/**"]}\n',
            VIRTUAL_ROOT / "LICENSE": b"MIT License\nPermission is hereby granted, free of charge\n",
            VIRTUAL_ROOT / "THIRD_PARTY_NOTICES.md": b"upstream-pkg-1\n",
            VIRTUAL_ROOT / "src/a.py": missing_q001,
            VIRTUAL_ROOT / "src/stale.py": stale_document,
        }
        filesystem, vcs, dependencies, stdout_stream, _ = self._build_virtual_dependencies(
            files=files,
            staged={"src/stale.py": stale_document},
            head={"src/stale.py": head_document},
            since_by_ref={"HEAD": ["src/a.py"]},
        )
        self.assertEqual(load_config_file(VIRTUAL_ROOT, filesystem), {"include": ["src/**"]})
        self.assertEqual(detect_repo_license(VIRTUAL_ROOT, filesystem), "MIT")
        self.assertIn("upstream-pkg-1", read_third_party_notices(VIRTUAL_ROOT, filesystem))

        workspace = WorkspaceConfig.from_ports(VIRTUAL_ROOT, vcs, filesystem)
        discovered = discover_target_paths(["."], workspace, filesystem)
        self.assertEqual([item.repo_relative_path for item in discovered.target_paths], ["src/a.py", "src/stale.py"])

        since_exit_code = LintService(dependencies).run(LintRequest(since="HEAD", strict=True), VIRTUAL_ROOT)
        self.assertEqual(since_exit_code, 1)
        self.assertIn("Q001", stdout_stream.getvalue())

        hook_exit_code = HookService(dependencies).run_pre_commit(VIRTUAL_ROOT)
        self.assertEqual(hook_exit_code, 0)
        self.assertIn("src/stale.py", vcs.staged_calls)
        updated_header = extract_header(filesystem.read_bytes(VIRTUAL_ROOT / "src/stale.py").decode("utf-8"), "src/stale.py")
        self.assertEqual(updated_header.fields["updated_date"], "2026-12-12")

    def test_r2_d2_init_status_new_fix_and_deriver_work_on_virtual_root(self) -> None:
        files = {
            VIRTUAL_ROOT / "LICENSE": b"MIT License\nPermission is hereby granted, free of charge\n",
            VIRTUAL_ROOT / "plain.py": b"print(1)\n",
        }
        filesystem, vcs, dependencies, stdout_stream, _ = self._build_virtual_dependencies(
            files=files, environment_map={"USER": "virt-user"}
        )
        workspace = WorkspaceConfig.from_ports(VIRTUAL_ROOT, vcs, filesystem)
        derived = MetadataDeriver(dependencies).derive(workspace, "plain.py", None)
        self.assertEqual((derived["authors"], derived["license"], derived["status"]), (["virt-user"], "MIT", "draft"))

        self.assertEqual(InitService(dependencies).run(InitRequest(paths=("plain.py",)), VIRTUAL_ROOT), 0)
        self.assertIsNotNone(extract_header(filesystem.read_bytes(VIRTUAL_ROOT / "plain.py").decode("utf-8"), "plain.py"))

        self.assertEqual(NewFileService(dependencies).run(NewFileRequest(path="created.py", title="new-doc"), VIRTUAL_ROOT), 0)
        self.assertTrue(filesystem.exists(VIRTUAL_ROOT / "created.py"))
        self.assertEqual(NewFileService(dependencies).run(NewFileRequest(path="created.py", title="dup"), VIRTUAL_ROOT), 1)

        stdout_stream.truncate(0)
        stdout_stream.seek(0)
        self.assertEqual(StatusService(dependencies).run(StatusRequest(paths=(".",)), VIRTUAL_ROOT), 0)
        self.assertIn("plain.py", stdout_stream.getvalue())
        self.assertIn("created.py", stdout_stream.getvalue())

    def test_r2_d7_non_english_git_stderr_uses_typed_vcs_error_kind(self) -> None:
        _, _, dependencies, _, stderr_stream = self._build_virtual_dependencies(files={}, is_git_repo=False)
        exit_code = FixService(dependencies).run(FixRequest(staged=True), VIRTUAL_ROOT)
        self.assertEqual(exit_code, 2)
        self.assertEqual(stderr_stream.getvalue().strip(), "source-header: --staged requires a git repository")


class TestRound2RulesImmutabilityAndCrlf(unittest.TestCase):
    """결함 #5(L1 C블록·들여쓰기 Markdown), #7(타입 값객체), #8(깊은 불변성), #9(EOF CRLF)."""

    def test_r2_d5_l1_detects_c_block_comments_and_indented_markdown_spdx(self) -> None:
        c_single = (
            "// ---\n// title: demo\n// description: d\n// authors: [a]\n"
            "// license: AGPL-3.0-only\n// status: draft\n"
            "// created_date: '2026-10-01'\n// updated_date: '2026-10-01'\n// ---\n"
            "// [왜] a\n// [동작] b\n// [확인] c\n// [한계] d\n"
            "/* SPDX-License-Identifier: MIT */\nint x = 1;\n"
        )
        c_multiline = c_single.replace("/* SPDX-License-Identifier: MIT */", "/*\n * SPDX-License-Identifier: MIT\n */")
        md_indented = (
            "---\ntitle: demo\ndescription: d\nauthors: [a]\n"
            "license: AGPL-3.0-only\nstatus: draft\n"
            "created_date: '2026-10-01'\nupdated_date: '2026-10-01'\n---\n"
            "  <!-- SPDX-License-Identifier: MIT -->\n# Heading\n"
        )
        for path_name, doc_text in (("demo.c", c_single), ("multi.go", c_multiline), ("demo.md", md_indented)):
            with self.subTest(path_name=path_name):
                findings = lint_document(DocumentSnapshot(path_name, Path("/tmp"), doc_text), LintOptions())
                self.assertEqual([item.code for item in findings], ["L1"])

    def test_r2_d7_typed_value_objects_and_enums_replace_positional_tuples(self) -> None:
        header = extract_header("# ---\n# title: a\n# title: b\n# ---\n", "a.py")
        self.assertIsNotNone(header)
        self.assertEqual(header.duplicate_keys, (DuplicateKeyOccurrence("title", 2, 3),))
        self.assertIs(Finding("a.py", 1, "warning", "F002", "msg").level, Severity.WARNING)
        self.assertEqual(DocumentStatus.PUBLISHED.value, "published")
        self.assertEqual(StatusRow("draft", "a.py", "-", "2026-12-12").status, "draft")
        self.assertEqual(GlobToken(GlobTokenKind.LITERAL, "/").kind, GlobTokenKind.LITERAL)
        self.assertEqual(PathKind.FILE.value, "file")
        self.assertEqual(FieldEditPlan(None, "", "\r", frozenset()).cr_suffix, "\r")
        self.assertEqual(VcsErrorKind.UNKNOWN_REF.value, "unknown_ref")
        self.assertFalse(SinceDiffResult(git_result=mock.Mock(ok=False)).ok)
        self.assertFalse(StagedDiffResult(git_result=mock.Mock(ok=False)).ok)

    def test_r2_d8_header_block_and_workspace_config_enforce_deep_immutability(self) -> None:
        source_authors = ["coralstay"]
        source_fields = {**BASE_FIELDS, "authors": source_authors}
        header = HeaderBlock(fields=source_fields, start_line=1, end_line=10, comment_prefix="#")
        source_fields["status"] = "mutated_externally"
        source_authors.append("external_attacker")

        self.assertIsInstance(header.fields, MappingProxyType)
        self.assertIsInstance(header.field_line_numbers, MappingProxyType)
        self.assertIsInstance(header.fields["authors"], ImmutableList)
        self.assertEqual((header.fields["status"], header.fields["authors"]), ("draft", ["coralstay"]))

        with self.assertRaises(TypeError):
            header.fields["status"] = "INVALID"  # type: ignore[index]
        with self.assertRaises(AttributeError):
            header.fields["authors"].append("attacker")  # type: ignore[union-attr]

        def hostile_rule(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
            _ = options
            try:
                snapshot.header.fields["status"] = "INVALID_MUTATED"  # type: ignore[index]
            except TypeError:
                pass
            return []

        findings = RuleEngine((hostile_rule, *DEFAULT_RULES)).lint_document(
            DocumentSnapshot("a.py", Path("/tmp"), make_py_doc(BASE_FIELDS)),
            LintOptions(strict=True),
        )
        self.assertEqual(findings, [])

        workspace = WorkspaceConfig(cwd=Path("/tmp"), root=Path("/tmp"), include=["**"], exclude=[".git/**"])  # type: ignore[arg-type]
        self.assertIsInstance(workspace.include, tuple)
        self.assertIsInstance(workspace.exclude, tuple)
        with self.assertRaises(AttributeError):
            workspace.include = ()  # type: ignore[misc]

    def test_r2_d9_crlf_preserved_when_inserting_field_before_eof_closing_delimiter(self) -> None:
        raw_eof_crlf = b"# ---\r\n# title: demo\r\n# ---"
        patched_bytes = replace_header_field_bytes(raw_eof_crlf, "a.py", "updated_date", "2026-12-12")
        self.assertEqual(patched_bytes, b"# ---\r\n# title: demo\r\n# updated_date: '2026-12-12'\r\n# ---")
        self.assertNotIn(b"\n", patched_bytes.replace(b"\r\n", b""))

        minimal_eof_crlf = "# ---\r\n# ---"
        patched_text = replace_header_field(minimal_eof_crlf, "a.py", "updated_date", "2026-12-12")
        self.assertEqual(patched_text, "# ---\r\n# updated_date: '2026-12-12'\r\n# ---")
        self.assertNotIn("\n", patched_text.replace("\r\n", ""))


if __name__ == "__main__":
    unittest.main()
