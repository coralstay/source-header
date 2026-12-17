# ---
# title: test_round4_facade_and_lazy_init
# description: Round 4 변이 감사 보강(source-header.py Strangler Facade 및 PEP 562 지연 재수출 __init__.py 3종) 변이 사살 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] source-header.py(121개 변이)와 PEP 562 지연 재수출 __init__.py 3종(source_header_core · adapters · rules)이
#   test_ast_mutation.py 실 스위트 변이 게이트에서 누락되어 각각 28.1% · 22.22%로 미달했다.
#   레거시 파사드 공개 API 특성화 테스트와 미캐시 getattr/AttributeError/dir() 계약을 단위 테스트로 고정해
#   전 모듈 mut-audit >= 85% 게이트에 편입한다.
#   참고 도서·표준: Papadakis et al. 2019 (DOI: 10.1016/bs.adcom.2018.03.015), Michael Feathers(레거시코드활용전략),
#   Vladimir Khorikov(유닛 테스팅 단위 테스트 Ch.1 & Ch.4), PEP 562 (https://peps.python.org/pep-0562/),
#   ISO/IEC/IEEE 29119-4:2021.
# [동작] 준비: load_facade_module · 인메모리 포트 더블 · PEP 562 패키지 모듈 →
#   실행: (1) source-header.py의 Workspace·git_*·규칙 어댑터·walk/staged/since·프록시·커맨드 핸들러·build_parser/main 검증,
#   (2) __init__.py 3종의 미캐시 getattr() 반환 객체·AttributeError·dir() 전수 검증 →
#   단언: 모든 비동치 변이 사살(>= 85%).
# [확인] python3 -B -m unittest, pytest, mut-audit.py(--sandbox shadow / metapath), arch-fitness.py --strict,
#   ruff check, source-header lint --strict . 로 검증한다.
# [한계] 실제 CLI 서브프로세스 심링크·종료 코드 검증은 test_source_header.py 및 test_cli_contract.py에서 별도 수행한다.
"""Round 4 source-header.py 파사드 및 PEP 562 __init__.py 지연 재수출 변이 사살 스위트."""

from __future__ import annotations

import argparse
import importlib
import io
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import source_header_core
import source_header_core.adapters
import source_header_core.rules
from source_header_core.adapters.clock_adapter import FrozenSystemClock
from source_header_core.model import DocumentSnapshot, Finding, LintOptions, Severity
from source_header_core.ports import (
    GitResult,
    SinceDiffResult,
    StagedDiffResult,
    StagedEntry,
)
from tests_support import (
    BASE_FIELDS,
    InMemoryFileSystem,
    InMemoryVcs,
    load_facade_module,
    make_py_doc,
)

facade = load_facade_module("source_header_r4_facade_test")
VIRTUAL_ROOT = Path("/virtual-facade-repo")


class TestRound4FacadeMutationKillers(unittest.TestCase):
    """결함 #1: source-header.py Strangler Facade 공개 API · Seam · 프록시 변이 사살."""

    def test_workspace_and_git_wrapper_delegations(self) -> None:
        filesystem = InMemoryFileSystem(
            files={
                VIRTUAL_ROOT / "LICENSE": b"Permission is hereby granted, free of charge\n",
                VIRTUAL_ROOT / "sub/app.py": b"x = 1\n",
            }
        )
        custom_filesystem = InMemoryFileSystem(files={VIRTUAL_ROOT / "custom.py": b"x = 1\n"})
        vcs = InMemoryVcs(repo_root=VIRTUAL_ROOT, filesystem=filesystem, user_name="alice")
        with (
            mock.patch.object(facade, "_DEFAULT_FILESYSTEM", filesystem),
            mock.patch.object(facade, "_DEFAULT_GIT", vcs),
            mock.patch.object(Path, "cwd", return_value=VIRTUAL_ROOT),
        ):
            loaded = facade.Workspace.load()
            self.assertIsInstance(loaded, facade.Workspace)
            self.assertEqual(loaded.root, VIRTUAL_ROOT)
            self.assertEqual(loaded.to_repo_relative_posix(VIRTUAL_ROOT / "sub/app.py"), "sub/app.py")
            with mock.patch.object(custom_filesystem, "resolve_path", wraps=custom_filesystem.resolve_path) as resolve_spy:
                self.assertEqual(
                    loaded.to_repo_relative_posix(VIRTUAL_ROOT / "custom.py", filesystem=custom_filesystem),
                    "custom.py",
                )
                resolve_spy.assert_called_once()
            self.assertEqual(facade.repo_license(VIRTUAL_ROOT), "MIT")
            self.assertEqual(facade.repo_root(VIRTUAL_ROOT / "sub"), VIRTUAL_ROOT)

        mock_git = mock.MagicMock()
        mock_git.run_git_bytes.side_effect = [
            GitResult(True, 0, b"git-output\n", b""),
            GitResult(False, 1, b"", b"err"),
        ]
        mock_git.created_date.return_value = "2026-01-01"
        mock_git.last_modified_date.return_value = "2026-02-02"
        mock_git.resolve_user.return_value = "alice"
        mock_git.file_authors.return_value = ["alice", "bob"]
        with mock.patch.object(facade, "_DEFAULT_GIT", mock_git):
            self.assertEqual(facade.git(["status"], VIRTUAL_ROOT), "git-output\n")
            self.assertIsNone(facade.git(["bad"], VIRTUAL_ROOT))
            self.assertEqual(facade.git_created_date(VIRTUAL_ROOT, "a.py"), "2026-01-01")
            self.assertEqual(facade.git_last_date(VIRTUAL_ROOT, "a.py"), "2026-02-02")
            self.assertEqual(facade.git_user(VIRTUAL_ROOT), "alice")
            self.assertEqual(facade.git_authors(VIRTUAL_ROOT, "a.py"), ["alice", "bob"])

        spdx_match = facade.SPDX_LINE_RE.search("<!-- SPDX-License-Identifier: 'MIT OR Apache-2.0' -->")
        self.assertIsNotNone(spdx_match)
        assert spdx_match is not None
        self.assertEqual(spdx_match.groups(), ("MIT OR Apache-2.0", "-->"))

    def test_legacy_rule_resolution_signatures_and_lint_text_branches(self) -> None:
        filesystem = InMemoryFileSystem(files={VIRTUAL_ROOT / "THIRD_PARTY_NOTICES.md": b"https://example.org/lib\n"})
        valid_doc = make_py_doc(BASE_FIELDS)
        extracted_header = facade.extract_header(valid_doc, "a.py")
        assert extracted_header is not None

        with mock.patch.object(facade, "_DEFAULT_FILESYSTEM", filesystem):
            context_with_header = facade.LintContext("a.py", VIRTUAL_ROOT, header=extracted_header, text=valid_doc)
            resolved_override_existing = facade._resolve_header_for_legacy_rule({"title": "alt"}, context_with_header)
            self.assertEqual(
                (resolved_override_existing.start_line, resolved_override_existing.end_line, resolved_override_existing.fields["title"]),
                (extracted_header.start_line, extracted_header.end_line, "alt"),
            )
            context_without_header = facade.LintContext("data.json", VIRTUAL_ROOT, text="")
            resolved_override_new = facade._resolve_header_for_legacy_rule({"title": "x"}, context_without_header)
            self.assertEqual(
                (resolved_override_new.start_line, resolved_override_new.end_line, resolved_override_new.comment_prefix),
                (1, 1, ""),
            )
            resolved_py_override = facade._resolve_header_for_legacy_rule({"title": "x"}, facade.LintContext("a.py", VIRTUAL_ROOT))
            self.assertEqual((resolved_py_override.start_line, resolved_py_override.end_line, resolved_py_override.comment_prefix), (1, 1, "#"))

            self.assertIs(facade._resolve_header_for_legacy_rule(None, context_with_header), extracted_header)
            resolved_from_text = facade._resolve_header_for_legacy_rule(None, facade.LintContext("a.py", VIRTUAL_ROOT, text=valid_doc))
            self.assertEqual(resolved_from_text.fields["title"], "demo")
            resolved_empty = facade._resolve_header_for_legacy_rule(None, facade.LintContext("data.json", VIRTUAL_ROOT, text=""))
            self.assertEqual((resolved_empty.start_line, resolved_empty.end_line, resolved_empty.comment_prefix, dict(resolved_empty.fields)), (1, 1, "", {}))
            resolved_empty_py = facade._resolve_header_for_legacy_rule(None, facade.LintContext("a.py", VIRTUAL_ROOT, text="x = 1\n"))
            self.assertEqual((resolved_empty_py.start_line, resolved_empty_py.end_line, resolved_empty_py.comment_prefix), (1, 1, "#"))

            snapshot_auto, options_auto = facade._build_snapshot_and_options(
                facade.LintContext("a.py", VIRTUAL_ROOT, strict=True, run_date="2026-07-07"),
                extracted_header,
            )
            self.assertIn("https://example.org/lib", snapshot_auto.notices_text or "")
            self.assertEqual((options_auto.strict, options_auto.run_date), (True, "2026-07-07"))
            snapshot_explicit, options_fallback = facade._build_snapshot_and_options(
                facade.LintContext("a.py", VIRTUAL_ROOT, notices_text="explicit-notice", run_date=None),
                extracted_header,
            )
            self.assertEqual(snapshot_explicit.notices_text, "explicit-notice")
            self.assertEqual(options_fallback.run_date, facade.today())

        with self.assertRaises(TypeError):
            facade.rule_required(context_with_header, context_with_header)
        with self.assertRaises(TypeError):
            facade.rule_required({}, None)

    def test_lint_text_custom_rules_h001_h002_and_invoke_active_rule(self) -> None:
        filesystem = InMemoryFileSystem(files={VIRTUAL_ROOT / "THIRD_PARTY_NOTICES.md": b"https://example.org/pkg\n"})
        with mock.patch.object(facade, "_DEFAULT_FILESYSTEM", filesystem):
            missing = facade.lint_text("print(1)\n", "a.py", facade.LintContext("a.py", VIRTUAL_ROOT))
            self.assertEqual([(item.code, item.line) for item in missing], [("H001", 1)])
            unclosed = facade.lint_text("#!/usr/bin/env python3\n# ---\n# title: x\n", "a.py", facade.LintContext("a.py", VIRTUAL_ROOT))
            self.assertEqual([(item.code, item.line) for item in unclosed], [("H002", 2)])

            upstream_doc = make_py_doc({**BASE_FIELDS, "upstream": "https://example.org/pkg"})
            self.assertEqual(facade.lint_text(upstream_doc, "a.py", facade.LintContext("a.py", VIRTUAL_ROOT)), [])
            explicit_empty_notices = facade.lint_text(
                upstream_doc, "a.py", facade.LintContext("a.py", VIRTUAL_ROOT, notices_text="", run_date="2026-10-10")
            )
            self.assertEqual([item.code for item in explicit_empty_notices], ["B6"])

            def one_arg_rule(context_arg, *, keyword_only: bool = True):
                _ = keyword_only
                return [Finding(context_arg.path, 1, Severity.WARNING, "R1", context_arg.run_date or "")]

            def snapshot_options_rule(snapshot_arg, options):
                return [Finding(snapshot_arg.display_path, 2, Severity.WARNING, "R2", str(options.strict))]

            def two_arg_legacy_rule(fields_arg, context_arg):
                return [Finding(context_arg.path, 3, Severity.WARNING, "R3", str(fields_arg.get("title")))]

            saved_rules = list(facade.RULES)
            try:
                facade.RULES[:] = [one_arg_rule, snapshot_options_rule, two_arg_legacy_rule]
                findings = facade.lint_text(
                    make_py_doc(BASE_FIELDS),
                    "a.py",
                    facade.LintContext("a.py", VIRTUAL_ROOT, strict=True, run_date="2026-11-11"),
                )
                self.assertEqual(
                    [(item.code, item.message) for item in findings],
                    [("R1", "2026-11-11"), ("R2", "True"), ("R3", "demo")],
                )
            finally:
                facade.RULES[:] = saved_rules

    def test_walk_staged_and_since_targets_legacy_apis(self) -> None:
        filesystem = InMemoryFileSystem(
            files={
                VIRTUAL_ROOT / "keep.py": b"print('keep')\n",
                VIRTUAL_ROOT / "skip.json": b"{}",
                VIRTUAL_ROOT / "changed.py": b"print('changed')\n",
            },
            dirs={VIRTUAL_ROOT / "dir_entry.py"},
            symlinks={VIRTUAL_ROOT / "link.py": VIRTUAL_ROOT / "keep.py"},
        )
        workspace = facade.Workspace(cwd=VIRTUAL_ROOT, root=VIRTUAL_ROOT, include=("**",), exclude=())

        class StubGit:
            def __init__(self, since_ok: bool = True) -> None:
                self._since_ok = since_ok

            def staged_entries(self, _root: Path) -> StagedDiffResult:
                entries = (
                    StagedEntry("keep.py", "100644", "M"),
                    StagedEntry("skip.json", "100644", "M"),
                    StagedEntry("unreadable.py", "100644", "M"),
                )
                return StagedDiffResult(GitResult(True, 0, b"", b""), entries=entries)

            def read_index_bytes(self, _root: Path, relative_path: str) -> GitResult:
                if relative_path == "keep.py":
                    return GitResult(True, 0, b"staged_body = 1\n", b"")
                return GitResult(False, 128, b"", b"missing")

            def since_entries(self, _root: Path, _ref: str) -> SinceDiffResult:
                if not self._since_ok:
                    return SinceDiffResult(GitResult(False, 128, b"", b"bad ref"))
                entries = (
                    StagedEntry("changed.py", "100644", "M"),
                    StagedEntry("skip.json", "100644", "M"),
                    StagedEntry("link.py", "100644", "M"),
                    StagedEntry("dir_entry.py", "100644", "M"),
                )
                return SinceDiffResult(GitResult(True, 0, b"", b""), entries=entries)

        stderr_capture = io.StringIO()
        missing_errors: list[str] = []
        with (
            mock.patch.object(facade, "_DEFAULT_FILESYSTEM", filesystem),
            mock.patch.object(facade, "_DEFAULT_GIT", StubGit(since_ok=True)),
            mock.patch("sys.stderr", stderr_capture),
        ):
            walked = facade.walk_targets(["keep.py", "missing.py"], workspace, missing=missing_errors)
            self.assertEqual([(item.rel, item.display, item.text) for item in walked], [("keep.py", "keep.py", "print('keep')\n")])
            self.assertEqual(len(missing_errors), 1)
            self.assertIn("missing.py", stderr_capture.getvalue())
            walked_no_list = facade.walk_targets(["keep.py", "missing.py"], workspace, missing=None)
            self.assertEqual([item.rel for item in walked_no_list], ["keep.py"])

            self.assertEqual(facade.staged_paths(workspace), ["keep.py", "skip.json", "unreadable.py"])
            staged = facade.staged_targets(workspace)
            self.assertEqual([(item.rel, item.display, item.text) for item in staged], [("keep.py", "keep.py", "staged_body = 1\n")])

            since_ok = facade.since_targets(workspace, "HEAD~1")
            assert since_ok is not None
            self.assertEqual([(item.rel, item.display, item.text) for item in since_ok], [("changed.py", "changed.py", "print('changed')\n")])

        with mock.patch.object(facade, "_DEFAULT_GIT", StubGit(since_ok=False)):
            self.assertIsNone(facade.since_targets(workspace, "bad-ref"))

    def test_facade_clock_vcs_linter_and_deriver_proxies(self) -> None:
        base_clock = FrozenSystemClock(datetime(2026, 5, 6, 7, 8, tzinfo=timezone.utc))
        facade_clock = facade._FacadeClock(base_clock)
        self.assertEqual(facade_clock.today_iso(), "2026-05-06")
        self.assertEqual(facade_clock.timestamp_like("2026-01-01 00:00"), "2026-05-06 07:08")
        with (
            mock.patch.object(facade, "today", return_value="2099-01-02"),
            mock.patch.object(facade, "stamp_like", return_value="2099-01-02 12:34"),
        ):
            self.assertEqual(facade_clock.today_iso(), "2099-01-02")
            self.assertEqual(facade_clock.timestamp_like("2026-01-01"), "2099-01-02 12:34")

        mock_git = mock.MagicMock()
        mock_git.find_repo_root.return_value = VIRTUAL_ROOT
        mock_git.staged_entries.return_value = StagedDiffResult(GitResult(True, 0, b"", b""))
        mock_git.since_entries.return_value = SinceDiffResult(GitResult(True, 0, b"", b""))
        mock_git.read_index_bytes.return_value = GitResult(True, 0, b"idx", b"")
        mock_git.read_head_bytes.return_value = GitResult(True, 0, b"head", b"")
        mock_git.diff_worktree_vs_index.return_value = GitResult(True, 0, b"diff", b"")
        mock_git.stage_file.return_value = GitResult(True, 0, b"add", b"")
        mock_git.created_date.return_value = "2026-01-01"
        mock_git.last_modified_date.return_value = "2026-02-02"
        mock_git.resolve_user.return_value = "carol"
        mock_git.file_authors.return_value = ["carol"]
        vcs_proxy = facade._FacadeVcs()
        with mock.patch.object(facade, "_DEFAULT_GIT", mock_git):
            self.assertEqual(vcs_proxy.find_repo_root(VIRTUAL_ROOT), VIRTUAL_ROOT)
            self.assertTrue(vcs_proxy.staged_entries(VIRTUAL_ROOT).ok)
            self.assertTrue(vcs_proxy.since_entries(VIRTUAL_ROOT, "HEAD").ok)
            self.assertEqual(vcs_proxy.read_index_bytes(VIRTUAL_ROOT, "a.py").stdout_bytes, b"idx")
            self.assertEqual(vcs_proxy.read_head_bytes(VIRTUAL_ROOT, "a.py").stdout_bytes, b"head")
            self.assertEqual(vcs_proxy.diff_worktree_vs_index(VIRTUAL_ROOT, "a.py").stdout_bytes, b"diff")
            self.assertEqual(vcs_proxy.stage_file(VIRTUAL_ROOT, "a.py").stdout_bytes, b"add")
            self.assertEqual(vcs_proxy.created_date(VIRTUAL_ROOT, "a.py"), "2026-01-01")
            self.assertEqual(vcs_proxy.last_modified_date(VIRTUAL_ROOT, "a.py"), "2026-02-02")
            self.assertEqual(vcs_proxy.resolve_user(VIRTUAL_ROOT), "carol")
            self.assertEqual(vcs_proxy.file_authors(VIRTUAL_ROOT, "a.py"), ["carol"])

        linter = facade._FacadeLinter()
        snapshot = DocumentSnapshot("a.py", VIRTUAL_ROOT, make_py_doc(BASE_FIELDS), notices_text="")
        options = LintOptions(strict=True, default_license="AGPL-3.0-only", staged=False, run_date="2026-12-12")
        self.assertEqual(linter.lint_document(snapshot, options), [])
        saved_rules = list(facade.RULES)
        try:
            facade.RULES[:] = [lambda ctx: [Finding(ctx.path, 1, Severity.WARNING, "FL1", f"{ctx.strict}:{ctx.run_date}")]]
            custom_findings = linter.lint_document(snapshot, options)
            self.assertEqual([(item.code, item.message) for item in custom_findings], [("FL1", "True:2026-12-12")])
        finally:
            facade.RULES[:] = saved_rules

    def test_command_handlers_and_metadata_deriver_delegation(self) -> None:
        filesystem = InMemoryFileSystem(files={VIRTUAL_ROOT / "LICENSE": b"Permission is hereby granted, free of charge\n"})
        vcs = InMemoryVcs(repo_root=VIRTUAL_ROOT, filesystem=filesystem, user_name="dev")
        workspace = facade.Workspace(cwd=VIRTUAL_ROOT, root=VIRTUAL_ROOT, include=("**",), exclude=())
        with (
            mock.patch.object(facade, "_DEFAULT_FILESYSTEM", filesystem),
            mock.patch.object(facade, "_DEFAULT_GIT", vcs),
        ):
            derived = facade.derive_fields(workspace, "demo.py", None)
            self.assertEqual((derived["title"], derived["authors"], derived["license"]), ("demo", ["dev"], "MIT"))
            deriver = facade._FacadeMetadataDeriver(facade._build_facade_dependencies())
            self.assertEqual(deriver.derive(workspace, "demo.py", "ISC")["license"], "ISC")
            with mock.patch.object(facade, "derive_fields", return_value={"title": "patched"}):
                self.assertEqual(deriver.derive(workspace, "demo.py", None), {"title": "patched"})

        namespace = argparse.Namespace(
            paths=[], staged=False, since=None, strict=False, license=None, status=None, task=None,
            path="a.py", title="t", description=None, name="pre-commit",
        )
        with (
            mock.patch.object(facade, "execute_lint_command", return_value=11),
            mock.patch.object(facade, "execute_init_command", return_value=12),
            mock.patch.object(facade, "execute_fix_command", return_value=13),
            mock.patch.object(facade, "execute_status_command", return_value=14),
            mock.patch.object(facade, "execute_new_command", return_value=15),
        ):
            self.assertEqual(facade.handle_lint_command(namespace), 11)
            self.assertEqual(facade.handle_init_command(namespace), 12)
            self.assertEqual(facade.handle_fix_command(namespace), 13)
            self.assertEqual(facade.handle_status_command(namespace), 14)
            self.assertEqual(facade.handle_new_command(namespace), 15)

    def test_hook_custom_handlers_build_parser_and_main(self) -> None:
        namespace = argparse.Namespace(name="pre-commit")
        captured_hook_calls: list[tuple[object, object]] = []

        def fake_execute_hook(_args, _dependencies, fix_callback=None, lint_callback=None) -> int:
            captured_hook_calls.append((fix_callback, lint_callback))
            if fix_callback is None and lint_callback is None:
                return 21
            return fix_callback() + lint_callback()

        with mock.patch.object(facade, "execute_hook_command", side_effect=fake_execute_hook):
            self.assertEqual(facade.handle_hook_command(namespace), 21)
            self.assertEqual(captured_hook_calls[-1], (None, None))

            seen_namespaces: list[argparse.Namespace] = []

            def patched_fix(staged_namespace: argparse.Namespace) -> int:
                seen_namespaces.append(staged_namespace)
                return 3

            with (
                mock.patch.dict(facade.__dict__, {"cmd_fix": patched_fix}),
                mock.patch.object(facade, "execute_lint_command", return_value=4),
            ):
                self.assertEqual(facade.handle_hook_command(namespace), 7)
            self.assertEqual(
                (seen_namespaces[0].staged, seen_namespaces[0].since, seen_namespaces[0].paths, seen_namespaces[0].strict),
                (True, None, [], False),
            )

            with (
                mock.patch.dict(facade.__dict__, {"cmd_lint": lambda _namespace: 5}),
                mock.patch.object(facade, "execute_fix_command", return_value=6),
            ):
                self.assertEqual(facade.handle_hook_command(namespace), 11)

        parser = facade.build_parser()
        parsed_lint = parser.parse_args(["lint", "ok.py"])
        self.assertIs(parsed_lint.func, facade.cmd_lint)
        with mock.patch.dict(facade.__dict__, {"cmd_lint": lambda _args: 9}):
            self.assertEqual(facade.main(["lint", "ok.py"]), 9)


class TestRound4LazyPackageInitMutationKillers(unittest.TestCase):
    """결함 #2: PEP 562 지연 재수출 __init__.py 3종(source_header_core · adapters · rules) 변이 사살."""

    def _assert_fresh_lazy_symbol(self, package_module: object, symbol_name: str) -> None:
        target_module_name, target_attr_name = package_module._LAZY_EXPORTS[symbol_name]  # type: ignore[attr-defined]
        expected_object = getattr(importlib.import_module(target_module_name), target_attr_name)
        previous_present = symbol_name in package_module.__dict__
        previous_value = package_module.__dict__.pop(symbol_name, None)
        try:
            first_value = getattr(package_module, symbol_name)
            self.assertIsNotNone(first_value)
            self.assertIs(first_value, expected_object)
            self.assertIs(package_module.__dict__.get(symbol_name), expected_object)
            self.assertIs(getattr(package_module, symbol_name), expected_object)
        finally:
            if previous_present:
                package_module.__dict__[symbol_name] = previous_value
            else:
                package_module.__dict__.pop(symbol_name, None)

    def test_lazy_getattr_fresh_access_attribute_error_and_dir_across_all_packages(self) -> None:
        packages = (
            (source_header_core, ("Finding", "RuleEngine", "GitGateway", "run_cli")),
            (source_header_core.adapters, ("FrozenSystemClock", "GitGateway", "LocalFileSystem", "SystemEnvironment")),
            (source_header_core.rules, ("RuleEngine", "rule_required", "rule_license", "rule_note_markers")),
        )
        for package_module, sample_symbols in packages:
            with self.subTest(package=package_module.__name__):
                self.assertEqual(set(package_module.__all__), set(package_module._LAZY_EXPORTS))
                dir_listing = dir(package_module)
                self.assertIsInstance(dir_listing, list)
                self.assertTrue(set(package_module.__all__).issubset(set(dir_listing)))
                for symbol_name in sample_symbols:
                    self._assert_fresh_lazy_symbol(package_module, symbol_name)
                with self.assertRaises(AttributeError):
                    _ = package_module.__nonexistent_pep562_export__  # type: ignore[attr-defined]


if __name__ == "__main__":
    unittest.main()
