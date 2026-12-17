# ---
# title: test_round4_git_and_services
# description: Round 4 변이 감사 결함(git_adapter·services) R100/C100·.git 내부·--since 심링크·초대형 init·롤백 재동기화·new 예외 변이 사살 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 4 독립 변이 감사에서 git_adapter.py(58.82%)와 services.py(59.65%)의 rename/copy(R100/C100),
#   .git 내부 work-tree 판별, --since 심링크 건너뜀, InitService 크기 초과 exit 1, FixService._rollback_worktree
#   후속 인덱스 재동기화(L490-497), NewFileService 4절 면제(.md/.yaml) 가드가 실 스위트를 통과했다.
#   인메모리 포트와 모킹 게이트웨이 단위 테스트로 전 가드의 비동치 변이를 사살한다.
#   참고 도서·표준: Papadakis et al. 2019 (DOI: 10.1016/bs.adcom.2018.03.015), Michael Feathers(레거시코드활용전략),
#   ISO/IEC/IEEE 29119-4:2021, git-diff(1) --raw -z 규약.
# [동작] 준비: 모킹 GitGateway · 실제 임시 .git 디렉터리 · 인메모리 FakeFS/FakeVCS →
#   실행: git_adapter 및 services(Lint/Init/Fix/Status/New/Hook/MetadataDeriver) 전 분기 검증 →
#   단언: 모든 비동치 변이 및 수동 가드 삭제(DEL_POST_ROLLBACK_RESYNC) 100% 사살.
# [확인] python3 -B -m unittest, pytest, mut-audit.py, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] 실제 병렬 git 프로세스 경합은 test_concurrency_toctou.py에서 별도로 검증한다.
"""Round 4 git_adapter 및 services 유스케이스 계층 비동치 변이 사살 단위 테스트 스위트."""

from __future__ import annotations

import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from source_header_core.adapters.git_adapter import GitGateway, parse_raw_diff_entries
from source_header_core.codec import extract_header, replace_header_field_bytes
from source_header_core.model import (
    MAX_FILE_BYTES,
    ConcurrentModificationError,
    ConfigError,
    Finding,
    Severity,
)
from source_header_core.ports import (
    GitResult,
    StagedDiffResult,
    StagedEntry,
    VcsErrorKind,
)
from source_header_core.rules.engine import RuleEngine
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
from source_header_core.workspace import WorkspaceConfig
from tests_support import (
    BASE_FIELDS,
    FixedClock,
    InMemoryFileSystem,
    InMemoryVcs,
    make_py_doc,
)

REPO_ROOT = Path("/virtual-git-repo")


class TestRound4GitAdapterMutationKillers(unittest.TestCase):
    """결함 #9: git_adapter.py R100/C100 파싱, .git 내부 work-tree 차단 및 모든 게이트웨이 메서드 검증."""

    def test_parse_raw_diff_entries_renames_copies_modes_and_malformed_records(self) -> None:
        self.assertEqual(parse_raw_diff_entries(b""), [])
        self.assertEqual(
            parse_raw_diff_entries(b"\x00:100644 100644 aaa bbb M\x00first.py\x00"),
            [StagedEntry("first.py", "100644", "M")],
        )
        self.assertEqual(
            parse_raw_diff_entries(b"junk\x00:100644 100644 aaa bbb M\x00second.py\x00"),
            [StagedEntry("second.py", "100644", "M")],
        )
        self.assertEqual(parse_raw_diff_entries(b":100644 100644 aaa bbb\x00only_four.py\x00"), [])
        self.assertEqual(
            parse_raw_diff_entries(b":100644 100644 aaa bbb\x00:100644 100644 aaa bbb M\x00after_short.py\x00"),
            [StagedEntry("after_short.py", "100644", "M")],
        )
        raw_payload = (
            b":000000 100644 0000000 bbb A\x00added.py\x00"
            b":100644 120000 aaa bbb T\x00now_link.py\x00"
            b":120000 100644 aaa bbb T\x00now_regular.py\x00"
            b":100644 100644 aaa bbb M\x00one.py\x00"
            b":100644 100644 aaa bbb M\x00two.py\x00"
            b":100644 100644 aaa bbb R100\x00old_name.py\x00new_name.py\x00"
            b":100755 100755 aaa bbb C100\x00src_tool.sh\x00copied_tool.sh\x00"
            b":000000 120000 aaa bbb A\x00sym.py\x00"
            b":000000 160000 aaa bbb A\x00submod\x00"
            b":100644 100644 aaa bbb R100\x00truncated_only_old.py"
        )
        self.assertEqual(
            parse_raw_diff_entries(raw_payload),
            [
                StagedEntry("added.py", "100644", "A"),
                StagedEntry("now_regular.py", "100644", "T"),
                StagedEntry("one.py", "100644", "M"),
                StagedEntry("two.py", "100644", "M"),
                StagedEntry("new_name.py", "100644", "R100"),
                StagedEntry("copied_tool.sh", "100755", "C100"),
            ],
        )

    def test_run_git_bytes_and_staged_entries_dot_git_and_happy_path(self) -> None:
        gateway = GitGateway()
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess(["git"], 0, b"ok", b"")):
            ok_result = gateway.run_git_bytes(["status"], REPO_ROOT)
            self.assertEqual((ok_result.ok, ok_result.error_kind), (True, VcsErrorKind.NONE))
        for code in (1, -1):
            with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess(["git"], code, b"", b"fail")):
                failed = gateway.run_git_bytes(["status"], REPO_ROOT)
                self.assertEqual((failed.ok, failed.error_kind), (False, VcsErrorKind.COMMAND_FAILED))

        with tempfile.TemporaryDirectory() as temp_dir:
            repo_dir = Path(temp_dir).resolve()
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo_dir, check=True)
            dot_git_result = gateway.staged_entries(repo_dir / ".git")
            self.assertFalse(dot_git_result.ok)
            self.assertEqual(dot_git_result.git_result.returncode, 128)
            self.assertIs(dot_git_result.git_result.error_kind, VcsErrorKind.NOT_A_GIT_REPO)

        with mock.patch.object(
            gateway,
            "run_git_bytes",
            return_value=GitResult(True, 0, b"false\n", b"", VcsErrorKind.NONE),
        ):
            mocked_dot_git = gateway.staged_entries(REPO_ROOT / ".git")
            self.assertFalse(mocked_dot_git.ok)
            self.assertEqual(mocked_dot_git.git_result.returncode, 128)
            self.assertEqual(mocked_dot_git.git_result.stderr_bytes, b"not a git repository")
            self.assertIs(mocked_dot_git.git_result.error_kind, VcsErrorKind.NOT_A_GIT_REPO)

        with mock.patch("subprocess.run", side_effect=FileNotFoundError("no git")) as missing_run_mock:
            missing_git = gateway.staged_entries(REPO_ROOT)
            self.assertEqual((missing_git.ok, missing_git.git_result.returncode), (False, 127))
            self.assertIs(missing_git.git_result.error_kind, VcsErrorKind.GIT_NOT_FOUND)
            self.assertEqual(missing_run_mock.call_count, 1)

        with mock.patch.object(
            gateway,
            "run_git_bytes",
            side_effect=[
                GitResult(True, 0, b"true\n", b""),
                GitResult(True, 0, b":100644 100644 a b M\x00ok.py\x00", b""),
                GitResult(True, 0, b"idx", b""),
                GitResult(True, 0, b"head", b""),
                GitResult(True, 0, b"", b""),
                GitResult(True, 0, b"", b""),
            ],
        ) as happy_git_mock:
            staged_ok = gateway.staged_entries(REPO_ROOT)
            self.assertTrue(staged_ok.ok)
            self.assertEqual(staged_ok.entries, (StagedEntry("ok.py", "100644", "M"),))
            self.assertEqual(gateway.read_index_bytes(REPO_ROOT, "ok.py").stdout_bytes, b"idx")
            self.assertEqual(gateway.read_head_bytes(REPO_ROOT, "ok.py").stdout_bytes, b"head")
            self.assertTrue(gateway.diff_worktree_vs_index(REPO_ROOT, "ok.py").ok)
            self.assertTrue(gateway.stage_file(REPO_ROOT, "ok.py").ok)
            called_argvs = [call.args[0] for call in happy_git_mock.call_args_list]
            self.assertIn(["diff", "--cached", "--raw", "--diff-filter=ACMRT", "-z"], called_argvs)
            self.assertIn(["show", ":0:ok.py"], called_argvs)
            self.assertIn(["diff", "--name-only", "--", "ok.py"], called_argvs)
            self.assertIn(["add", "--", "ok.py"], called_argvs)

    def test_git_gateway_since_dates_mailmap_authors_and_error_paths(self) -> None:
        gateway = GitGateway()
        with mock.patch.object(
            gateway,
            "run_git_bytes",
            side_effect=[
                GitResult(True, 0, b"/top/repo\n", b""),
                GitResult(True, 0, b"   \n", b""),
                GitResult(False, 128, b"", b"err", VcsErrorKind.COMMAND_FAILED),
            ],
        ):
            self.assertEqual(gateway.find_repo_root(Path("/cwd")), Path("/top/repo"))
            self.assertEqual(gateway.find_repo_root(Path("/cwd")), Path("/cwd"))
            self.assertEqual(gateway.find_repo_root(Path("/cwd")), Path("/cwd"))

        with mock.patch.object(
            gateway,
            "run_git_bytes",
            side_effect=[
                GitResult(True, 0, b"true\n", b""),
                GitResult(False, 128, b"", b"diff fail", VcsErrorKind.COMMAND_FAILED),
                GitResult(True, 0, b"commit\n", b""),
                GitResult(True, 0, b":100644 100644 a b M\x00z.py\x00:100644 100644 a b M\x00a.py\x00", b""),
                GitResult(True, 0, b"commit\n", b""),
                GitResult(False, 128, b"", b"bad diff", VcsErrorKind.COMMAND_FAILED),
                GitResult(False, 128, b"", b"bad ref", VcsErrorKind.COMMAND_FAILED),
            ],
        ) as since_git_mock:
            self.assertFalse(gateway.staged_entries(REPO_ROOT).ok)
            since_ok = gateway.since_entries(REPO_ROOT, "HEAD~1")
            self.assertEqual([item.repo_relative_path for item in since_ok.entries], ["a.py", "z.py"])
            self.assertIn(["diff", "--raw", "--diff-filter=ACMRT", "-z", "HEAD~1", "--"], [call.args[0] for call in since_git_mock.call_args_list])
            self.assertFalse(gateway.since_entries(REPO_ROOT, "HEAD~1").ok)
            self.assertIs(gateway.since_entries(REPO_ROOT, "nope").git_result.error_kind, VcsErrorKind.UNKNOWN_REF)

        with mock.patch.object(
            gateway,
            "run_git_bytes",
            side_effect=[
                GitResult(True, 0, b"2026-10-05\n2026-10-01\n", b""),
                GitResult(False, 1, b"", b""),
                GitResult(True, 0, b"2026-10-09\n", b""),
                GitResult(False, 1, b"", b""),
                GitResult(True, 0, b"Raw User\n", b""),
                GitResult(True, 0, b"raw@example.com\n", b""),
                GitResult(True, 0, b"Mapped <Tag <raw@example.com>\n", b""),
                GitResult(True, 0, b"Raw Only\n", b""),
                GitResult(False, 1, b"", b""),
                GitResult(True, 0, b"Second\nFirst\nFirst\n  \n", b""),
                GitResult(False, 1, b"", b""),
            ],
        ) as log_git_mock:
            self.assertEqual(gateway.created_date(REPO_ROOT, "a.py"), "2026-10-01")
            self.assertIsNone(gateway.created_date(REPO_ROOT, "a.py"))
            self.assertEqual(gateway.last_modified_date(REPO_ROOT, "a.py"), "2026-10-09")
            self.assertIsNone(gateway.last_modified_date(REPO_ROOT, "a.py"))
            self.assertEqual(gateway.resolve_user(REPO_ROOT), "Mapped <Tag")
            self.assertEqual(gateway.resolve_user(REPO_ROOT), "Raw Only")
            self.assertEqual(gateway.file_authors(REPO_ROOT, "a.py"), ["First", "Second"])
            self.assertEqual(gateway.file_authors(REPO_ROOT, "a.py"), [])
            logged_argvs = [call.args[0] for call in log_git_mock.call_args_list]
            self.assertIn(["log", "--diff-filter=A", "--follow", "--format=%as", "--", "a.py"], logged_argvs)
            self.assertIn(["log", "-1", "--follow", "--format=%as", "--", "a.py"], logged_argvs)
            self.assertIn(["log", "--follow", "--use-mailmap", "--format=%aN", "--", "a.py"], logged_argvs)

    def test_dash_prefixed_filenames_protected_by_double_dash_in_real_git(self) -> None:
        gateway = GitGateway()
        with tempfile.TemporaryDirectory() as temp_dir:
            repo_dir = Path(temp_dir).resolve()
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo_dir, check=True)
            subprocess.run(["git", "config", "user.name", "Dash Tester"], cwd=repo_dir, check=True)
            subprocess.run(["git", "config", "user.email", "dash@example.com"], cwd=repo_dir, check=True)
            subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=repo_dir, check=True)
            dash_filename = "--help.py"
            dash_path = repo_dir / dash_filename
            dash_path.write_bytes(b"value = 1\n")

            stage_result = gateway.stage_file(repo_dir, dash_filename)
            self.assertTrue(stage_result.ok, stage_result.stderr_text)
            clean_diff = gateway.diff_worktree_vs_index(repo_dir, dash_filename)
            self.assertTrue(clean_diff.ok, clean_diff.stderr_text)
            self.assertEqual(clean_diff.stdout_bytes.strip(), b"")

            dash_path.write_bytes(b"value = 2\n")
            dirty_diff = gateway.diff_worktree_vs_index(repo_dir, dash_filename)
            self.assertTrue(dirty_diff.ok, dirty_diff.stderr_text)
            self.assertEqual(dirty_diff.stdout_text.strip(), dash_filename)

            self.assertTrue(gateway.stage_file(repo_dir, dash_filename).ok)
            subprocess.run(["git", "commit", "-q", "-m", "add dash file"], cwd=repo_dir, check=True)

            created = gateway.created_date(repo_dir, dash_filename)
            last_modified = gateway.last_modified_date(repo_dir, dash_filename)
            self.assertIsNotNone(created)
            self.assertRegex(created or "", r"^\d{4}-\d{2}-\d{2}$")
            self.assertEqual(last_modified, created)
            self.assertEqual(gateway.file_authors(repo_dir, dash_filename), ["Dash Tester"])


class TestRound4ServicesMutationKillers(unittest.TestCase):
    """결함 #9 & #10: services.py --since 심링크·초대형 init·롤백 재동기화·new 면제·lint/fix/status/hook 검증."""

    def _make_dependencies(
        self,
        filesystem: InMemoryFileSystem,
        vcs: InMemoryVcs,
        environ: dict[str, str] | None = None,
        linter: RuleEngine | None = None,
        repo_license_resolver=None,
    ) -> tuple[ServiceDependencies, io.StringIO, io.StringIO]:
        stdout_stream, stderr_stream = io.StringIO(), io.StringIO()
        dependencies = ServiceDependencies(
            vcs=vcs,
            filesystem=filesystem,
            clock=FixedClock("2026-12-12"),
            stdout=stdout_stream,
            stderr=stderr_stream,
            environ=environ if environ is not None else {},
            linter=linter,
            repo_license_resolver=repo_license_resolver,
        )
        return dependencies, stdout_stream, stderr_stream

    def test_lint_since_symlink_staged_errors_paths_oversized_and_severity(self) -> None:
        real_unheadered = REPO_ROOT / "real.py"
        link_path = REPO_ROOT / "link.py"
        head_doc = make_py_doc({**BASE_FIELDS, "updated_date": "2026-10-01"}, body="value = 1\n").encode("utf-8")
        header_only_doc = make_py_doc({**BASE_FIELDS, "title": "newtitle", "updated_date": "2026-10-01"}, body="value = 1\n").encode("utf-8")
        warn_only_doc = make_py_doc({**BASE_FIELDS, "description": ""}).encode("utf-8")

        class SizedFs(InMemoryFileSystem):
            def file_size(self, path: Path) -> int:
                if path.name == "exact_limit.py":
                    return MAX_FILE_BYTES
                if path.name == "over_limit.py":
                    return MAX_FILE_BYTES + 1
                return super().file_size(path)

        filesystem = SizedFs(
            files={
                REPO_ROOT / "LICENSE": b"Permission is hereby granted, free of charge\n",
                real_unheadered: b"print(1)\n",
                REPO_ROOT / "edit.py": header_only_doc,
                REPO_ROOT / "exact_limit.py": make_py_doc({**BASE_FIELDS, "license": "MIT"}).encode("utf-8"),
                REPO_ROOT / "over_limit.py": make_py_doc({**BASE_FIELDS, "license": "MIT"}, body="x = 1  # ---- 1\n").encode("utf-8"),
                REPO_ROOT / "warn_only.py": warn_only_doc,
                REPO_ROOT / "data.json": b"{}",
            },
            symlinks={link_path: real_unheadered},
        )
        vcs = InMemoryVcs(
            repo_root=REPO_ROOT,
            staged={"edit.py": header_only_doc, "data.json": b"{}"},
            head={"edit.py": head_doc},
            since_by_ref={"HEAD~1": ["link.py", "missing.py", "data.json"]},
            filesystem=filesystem,
        )
        deps_default, stdout_stream, stderr_stream = self._make_dependencies(filesystem, vcs, linter=None)
        linter_service = LintService(deps_default)
        self.assertEqual(linter_service.run(LintRequest(since="HEAD~1", strict=True), REPO_ROOT), 0)
        self.assertEqual(stdout_stream.getvalue(), "")
        self.assertEqual(linter_service.run(LintRequest(staged=True, strict=True), REPO_ROOT), 0)
        self.assertEqual(linter_service.run(LintRequest(paths=("exact_limit.py",), strict=True), REPO_ROOT), 0)
        self.assertEqual(stderr_stream.getvalue(), "")
        self.assertEqual(linter_service.run(LintRequest(paths=("over_limit.py",), strict=True), REPO_ROOT), 0)
        self.assertIn("body scan skipped", stderr_stream.getvalue())
        self.assertEqual(linter_service.run(LintRequest(paths=("warn_only.py",), strict=False), REPO_ROOT), 0)
        self.assertIn("(L2)", stdout_stream.getvalue())
        self.assertEqual(linter_service.run(LintRequest(paths=("real.py",), strict=False), REPO_ROOT), 1)
        self.assertEqual(linter_service.run(LintRequest(paths=(), strict=False), REPO_ROOT), 1)
        self.assertEqual(linter_service.run(LintRequest(paths=("missing.py",)), REPO_ROOT), 2)
        self.assertEqual(linter_service.run(LintRequest(since="   "), REPO_ROOT), 2)
        self.assertEqual(linter_service.run(LintRequest(since="missing_ref"), REPO_ROOT), 2)

    def test_lint_service_custom_license_resolver_and_linter_precedence(self) -> None:
        filesystem = InMemoryFileSystem(
            files={
                REPO_ROOT / "agpl.py": make_py_doc(BASE_FIELDS).encode("utf-8"),
                REPO_ROOT / "mit.py": make_py_doc({**BASE_FIELDS, "license": "MIT"}).encode("utf-8"),
            }
        )
        vcs = InMemoryVcs(repo_root=REPO_ROOT, filesystem=filesystem)
        resolver_deps, resolver_out, _ = self._make_dependencies(
            filesystem, vcs, repo_license_resolver=lambda _path: "MIT"
        )
        self.assertEqual(LintService(resolver_deps).run(LintRequest(paths=("agpl.py",)), REPO_ROOT), 0)
        self.assertIn("(L2)", resolver_out.getvalue())

        custom_engine = RuleEngine(rules=(lambda snap, _opt: [Finding(snap.display_path, 1, Severity.WARNING, "C1", "w")],))
        injected_linter_deps, injected_out, _ = self._make_dependencies(
            filesystem, vcs, linter=custom_engine, repo_license_resolver=lambda _path: "MIT"
        )
        self.assertEqual(LintService(injected_linter_deps).run(LintRequest(paths=("mit.py",)), REPO_ROOT), 0)
        self.assertIn("(C1)", injected_out.getvalue())
        override_deps, override_out, _ = self._make_dependencies(filesystem, vcs)
        self.assertEqual(LintService(override_deps, engine=custom_engine).run(LintRequest(paths=("mit.py",)), REPO_ROOT), 0)
        self.assertIn("(C1)", override_out.getvalue())

    def test_lint_staged_vcs_and_index_read_failures(self) -> None:
        filesystem = InMemoryFileSystem(dirs={REPO_ROOT})

        class FailingStagedVcs(InMemoryVcs):
            def __init__(self, git_result: GitResult) -> None:
                super().__init__(repo_root=REPO_ROOT, filesystem=filesystem)
                self._git_result = git_result

            def staged_entries(self, repo_root: Path) -> StagedDiffResult:
                _ = repo_root
                return StagedDiffResult(git_result=self._git_result)

        for git_error, expected_text, forbidden_text in (
            (GitResult(False, 128, b"", b"first err\nsecond err\n", VcsErrorKind.COMMAND_FAILED), "first err", "second err"),
            (GitResult(False, 129, b"", b"", VcsErrorKind.COMMAND_FAILED), "exit 129", "first err"),
            (GitResult(False, 128, b"", b"not repo", VcsErrorKind.NOT_A_GIT_REPO), "--staged requires a git repository", "exit 128"),
        ):
            deps, _, stderr_stream = self._make_dependencies(filesystem, FailingStagedVcs(git_error))
            self.assertEqual(LintService(deps).run(LintRequest(staged=True), REPO_ROOT), 2)
            self.assertIn(expected_text, stderr_stream.getvalue())
            self.assertNotIn(forbidden_text, stderr_stream.getvalue())

        class FailingReadIndexVcs(InMemoryVcs):
            def __init__(self, read_err: bytes) -> None:
                super().__init__(repo_root=REPO_ROOT, staged={"a.py": b"x"}, filesystem=filesystem)
                self._read_err = read_err

            def read_index_bytes(self, repo_root: Path, repo_relative_path: str) -> GitResult:
                _ = (repo_root, repo_relative_path)
                return GitResult(False, 128, b"", self._read_err, VcsErrorKind.COMMAND_FAILED)

        deps_multi, _, err_multi = self._make_dependencies(filesystem, FailingReadIndexVcs(b"line1\nline2\n"))
        self.assertEqual(LintService(deps_multi).run(LintRequest(staged=True), REPO_ROOT), 1)
        self.assertIn(": line1", err_multi.getvalue())
        self.assertNotIn("line2", err_multi.getvalue())
        deps_empty, _, err_empty = self._make_dependencies(filesystem, FailingReadIndexVcs(b""))
        self.assertEqual(LintService(deps_empty).run(LintRequest(staged=True), REPO_ROOT), 1)
        self.assertIn("cannot read staged content", err_empty.getvalue())

        non_git_vcs = InMemoryVcs(repo_root=REPO_ROOT, filesystem=filesystem, is_git_repo=False)
        non_git_deps, _, non_git_err = self._make_dependencies(filesystem, non_git_vcs)
        self.assertEqual(LintService(non_git_deps).run(LintRequest(since="HEAD"), REPO_ROOT), 2)
        self.assertIn("--since requires a git repository", non_git_err.getvalue())

    def test_init_service_size_boundary_license_override_and_metadata_deriver(self) -> None:
        class SizedInitFs(InMemoryFileSystem):
            def file_size(self, path: Path) -> int:
                if path.name == "huge.py":
                    return MAX_FILE_BYTES + 1
                if path.name == "exact.py":
                    return MAX_FILE_BYTES
                return super().file_size(path)

        filesystem = SizedInitFs(
            files={
                REPO_ROOT / "huge.py": b"print(1)\n",
                REPO_ROOT / "exact.py": b"print(1)\n",
                REPO_ROOT / "unclosed.py": b"# ---\n# title: bad\n",
                REPO_ROOT / "binary.py": b"a\x00b\n",
                REPO_ROOT / "already.py": make_py_doc(BASE_FIELDS).encode("utf-8"),
            }
        )
        vcs = InMemoryVcs(repo_root=REPO_ROOT, filesystem=filesystem, user_name=None)
        dependencies, _, stderr_stream = self._make_dependencies(filesystem, vcs, environ={})

        init_service = InitService(dependencies)
        self.assertEqual(init_service.run(InitRequest(paths=("exact.py",), license_override="  "), REPO_ROOT), 2)
        self.assertEqual(init_service.run(InitRequest(paths=("exact.py",), license_override="MIT"), REPO_ROOT), 0)
        self.assertIsNotNone(extract_header(filesystem.read_bytes(REPO_ROOT / "exact.py").decode("utf-8"), "exact.py"))
        self.assertEqual(init_service.run(InitRequest(paths=("huge.py",)), REPO_ROOT), 1)
        self.assertIn("exceeds size limit", stderr_stream.getvalue())
        self.assertEqual(init_service.run(InitRequest(paths=("unclosed.py",)), REPO_ROOT), 1)
        self.assertIn("header block is not closed", stderr_stream.getvalue())
        self.assertEqual(init_service.run(InitRequest(paths=("binary.py",)), REPO_ROOT), 1)
        self.assertEqual(init_service.run(InitRequest(paths=("already.py",)), REPO_ROOT), 0)
        self.assertEqual(init_service.run(InitRequest(paths=("missing.py",)), REPO_ROOT), 2)

        workspace = WorkspaceConfig.from_ports(REPO_ROOT, vcs, filesystem)
        derived = MetadataDeriver(dependencies).derive(workspace, "fresh.py", None)
        self.assertEqual((derived["authors"], derived["license"]), (["unknown"], "NOASSERTION"))

    def test_fix_service_post_rollback_resync_and_clean_worktree_guards(self) -> None:
        head_doc = make_py_doc({**BASE_FIELDS, "updated_date": "2026-10-01"}, body="value = 1\n").encode("utf-8")
        staged_doc = make_py_doc({**BASE_FIELDS, "updated_date": "2026-10-01"}, body="value = 2\n").encode("utf-8")
        patched_doc = replace_header_field_bytes(staged_doc, "race.py", "updated_date", "2026-12-12")
        filesystem = InMemoryFileSystem(files={REPO_ROOT / "race.py": staged_doc})

        class PostRollbackRaceVcs(InMemoryVcs):
            def __init__(self, post_bytes: bytes) -> None:
                super().__init__(repo_root=REPO_ROOT, staged={"race.py": staged_doc}, head={"race.py": head_doc}, filesystem=filesystem)
                self.read_calls = 0
                self._post_bytes = post_bytes

            def read_index_bytes(self, repo_root: Path, repo_relative_path: str) -> GitResult:
                _ = (repo_root, repo_relative_path)
                self.read_calls += 1
                return GitResult(True, 0, self._post_bytes if self.read_calls >= 3 else staged_doc, b"")

            def stage_file(self, repo_root: Path, repo_relative_path: str) -> GitResult:
                _ = (repo_root, repo_relative_path)
                return GitResult(False, 128, b"", b"index.lock")

        race_vcs = PostRollbackRaceVcs(patched_doc)
        deps, _, stderr_stream = self._make_dependencies(filesystem, race_vcs)
        self.assertEqual(FixService(deps).run(FixRequest(staged=False), REPO_ROOT), 2)
        self.assertEqual(FixService(deps).run(FixRequest(staged=True), REPO_ROOT), 1)
        self.assertEqual((race_vcs.read_calls, filesystem.read_bytes(REPO_ROOT / "race.py")), (3, patched_doc))
        self.assertIn("git add failed", stderr_stream.getvalue())

        filesystem.add_file(REPO_ROOT / "race.py", staged_doc)
        no_resync_vcs = PostRollbackRaceVcs(staged_doc)
        no_resync_deps, _, _ = self._make_dependencies(filesystem, no_resync_vcs)
        self.assertEqual(FixService(no_resync_deps).run(FixRequest(staged=True), REPO_ROOT), 1)
        self.assertEqual(filesystem.read_bytes(REPO_ROOT / "race.py"), staged_doc)

    def test_fix_service_worktree_branches_unchanged_new_and_errors(self) -> None:
        head_doc = make_py_doc({**BASE_FIELDS, "updated_date": "2026-10-01"}, body="value = 1\n").encode("utf-8")
        stale_doc = make_py_doc({**BASE_FIELDS, "updated_date": "2026-10-01"}, body="value = 2\n").encode("utf-8")
        fresh_doc = make_py_doc({**BASE_FIELDS, "updated_date": "2026-12-12 09:30"}, body="value = 2\n").encode("utf-8")
        filesystem = InMemoryFileSystem(
            files={
                REPO_ROOT / "fresh.py": fresh_doc,
                REPO_ROOT / "unchanged.py": head_doc,
                REPO_ROOT / "plain.py": b"x = 1\n",
                REPO_ROOT / "new_stale.py": stale_doc,
                REPO_ROOT / "dirty.py": stale_doc + b"# dirty\n",
                REPO_ROOT / "nul.py": stale_doc + b"\x00",
            },
            symlinks={REPO_ROOT / "sym.py": REPO_ROOT / "fresh.py"},
        )
        vcs = InMemoryVcs(
            repo_root=REPO_ROOT,
            staged={"fresh.py": fresh_doc, "unchanged.py": head_doc, "plain.py": b"x = 1\n", "new_stale.py": stale_doc},
            head={"fresh.py": head_doc, "unchanged.py": head_doc},
            filesystem=filesystem,
        )
        deps, _, _ = self._make_dependencies(filesystem, vcs)
        self.assertEqual(FixService(deps).run(FixRequest(staged=True), REPO_ROOT), 0)
        self.assertEqual(vcs.staged_calls, ["new_stale.py"])

        non_git_deps, _, _ = self._make_dependencies(filesystem, InMemoryVcs(REPO_ROOT, filesystem=filesystem, is_git_repo=False))
        self.assertEqual(FixService(non_git_deps).run(FixRequest(staged=True), REPO_ROOT), 2)

        dirty_vcs = InMemoryVcs(repo_root=REPO_ROOT, staged={"dirty.py": stale_doc}, filesystem=filesystem)
        dirty_deps, dirty_out, _ = self._make_dependencies(filesystem, dirty_vcs)
        self.assertEqual(FixService(dirty_deps).run(FixRequest(staged=True), REPO_ROOT), 1)
        self.assertIn("dirty.py:1: error:", dirty_out.getvalue())

        dirty_vcs.diff_worktree_vs_index = lambda _root, _rel: GitResult(True, 0, b"", b"")  # type: ignore[method-assign]
        dirty_out.truncate(0)
        dirty_out.seek(0)
        self.assertEqual(FixService(dirty_deps).run(FixRequest(staged=True), REPO_ROOT), 1)
        self.assertIn("dirty.py:1: error:", dirty_out.getvalue())

        dirty_vcs.diff_worktree_vs_index = lambda _root, _rel: GitResult(False, 128, b"", b"diff err")  # type: ignore[method-assign]
        self.assertEqual(FixService(dirty_deps).run(FixRequest(staged=True), REPO_ROOT), 1)

        for staged_map in ({"sym.py": stale_doc}, {"nul.py": stale_doc + b"\x00"}, {"missing_idx.py": stale_doc}):
            case_vcs = InMemoryVcs(repo_root=REPO_ROOT, staged=staged_map, filesystem=filesystem)
            if "missing_idx.py" in staged_map:
                case_vcs.read_index_bytes = lambda _root, _rel: GitResult(False, 128, b"", b"err")  # type: ignore[method-assign]
            case_deps, _, _ = self._make_dependencies(filesystem, case_vcs)
            self.assertEqual(FixService(case_deps).run(FixRequest(staged=True), REPO_ROOT), 1)

        class ConcurrentRollbackFs(InMemoryFileSystem):
            def atomic_write_bytes(self, path: Path, content: bytes, expected_sha256: str | None = None) -> None:
                if content == stale_doc:
                    raise ConcurrentModificationError("user edited")
                super().atomic_write_bytes(path, content, expected_sha256=expected_sha256)

        rb_fs = ConcurrentRollbackFs(files={REPO_ROOT / "rb.py": stale_doc})
        rb_vcs = InMemoryVcs(repo_root=REPO_ROOT, staged={"rb.py": stale_doc}, head={"rb.py": head_doc}, filesystem=rb_fs)
        rb_vcs.stage_file = lambda _root, _rel: GitResult(False, 128, b"", b"lock")  # type: ignore[method-assign]
        rb_deps, _, _ = self._make_dependencies(rb_fs, rb_vcs)
        self.assertEqual(FixService(rb_deps).run(FixRequest(staged=True), REPO_ROOT), 1)

    def test_fix_service_rejects_symlink_ancestor_worktree(self) -> None:
        stale_doc = make_py_doc({**BASE_FIELDS, "updated_date": "2026-10-01"}, body="value = 2\n").encode("utf-8")
        escaped_filesystem = InMemoryFileSystem(
            files={Path("/outside/e.py"): stale_doc},
            symlinks={REPO_ROOT / "esc": Path("/outside")},
        )
        escaped_vcs = InMemoryVcs(repo_root=REPO_ROOT, staged={"esc/e.py": stale_doc}, filesystem=escaped_filesystem)
        escaped_vcs.diff_worktree_vs_index = lambda _root, _rel: GitResult(True, 0, b"", b"")  # type: ignore[method-assign]
        escaped_dependencies, _, escaped_stderr = self._make_dependencies(escaped_filesystem, escaped_vcs)
        self.assertEqual(FixService(escaped_dependencies).run(FixRequest(staged=True), REPO_ROOT), 1)
        self.assertIn("symbolic link ancestor", escaped_stderr.getvalue())

    def test_new_file_service_branches(self) -> None:
        filesystem = InMemoryFileSystem(
            files={REPO_ROOT / "LICENSE": b"Permission is hereby granted, free of charge\n"}
        )
        vcs = InMemoryVcs(repo_root=REPO_ROOT, filesystem=filesystem)
        dependencies, _, stderr_stream = self._make_dependencies(filesystem, vcs)
        new_service = NewFileService(dependencies)

        for exempt_name in ("doc.md", "cfg.yaml", "cfg.toml"):
            with self.subTest(exempt_name=exempt_name):
                self.assertEqual(new_service.run(NewFileRequest(path=exempt_name, title="demo", task="TASK-1"), REPO_ROOT), 0)
                content = filesystem.read_bytes(REPO_ROOT / exempt_name).decode("utf-8")
                self.assertIsNotNone(extract_header(content, exempt_name))
                for section_tag in ("[왜]", "[동작]", "[확인]", "[한계]"):
                    self.assertNotIn(section_tag, content)

        self.assertEqual(new_service.run(NewFileRequest(path="run.sh", title="runner", description="my desc", license_override="MIT"), REPO_ROOT), 0)
        sh_content = filesystem.read_bytes(REPO_ROOT / "run.sh").decode("utf-8")
        self.assertTrue(sh_content.startswith("#!/usr/bin/env bash\n"))
        self.assertIn("description: my desc", sh_content)
        self.assertNotIn("task:", sh_content)
        self.assertEqual(new_service.run(NewFileRequest(path="/outside/ext.py", title="ext"), REPO_ROOT), 2)
        self.assertEqual(new_service.run(NewFileRequest(path="../outside.py", title="ext"), REPO_ROOT), 2)
        self.assertEqual(new_service.run(NewFileRequest(path=".git/hooks/injected.sh", title="ext"), REPO_ROOT), 2)
        filesystem.symlinks[REPO_ROOT / "esc_dir"] = Path("/outside")
        self.assertEqual(new_service.run(NewFileRequest(path="esc_dir/pwn.py", title="ext"), REPO_ROOT), 2)
        with mock.patch.object(filesystem, "exclusive_create_bytes", wraps=filesystem.exclusive_create_bytes) as create_spy:
            self.assertEqual(new_service.run(NewFileRequest(path="run.sh", title="dup"), REPO_ROOT), 1)
            self.assertEqual(create_spy.call_count, 0)
        self.assertEqual(new_service.run(NewFileRequest(path="bad.py", title="x", license_override="  "), REPO_ROOT), 2)
        self.assertEqual(new_service.run(NewFileRequest(path="bad.json", title="x"), REPO_ROOT), 2)
        self.assertIn("no comment syntax", stderr_stream.getvalue())

        with mock.patch.object(filesystem, "exclusive_create_bytes", side_effect=FileExistsError("race")):
            self.assertEqual(new_service.run(NewFileRequest(path="raced.py", title="x"), REPO_ROOT), 1)

    def test_status_updated_date_and_hook_config_validation_branches(self) -> None:
        filesystem = InMemoryFileSystem(
            files={
                REPO_ROOT / "no_header.py": b"print(1)\n",
                REPO_ROOT / "minimal.py": b"# ---\n# title: m\n# ---\n",
                REPO_ROOT / "tagged.py": make_py_doc({**BASE_FIELDS, "status": "review", "task": "TASK-7"}).encode("utf-8"),
                REPO_ROOT / "ansi.py": make_py_doc({**BASE_FIELDS, "task": "TASK-\x1b[31mR"}).encode("utf-8"),
            }
        )
        vcs = InMemoryVcs(repo_root=REPO_ROOT, filesystem=filesystem)
        dependencies, stdout_stream, _ = self._make_dependencies(filesystem, vcs)

        status_service = StatusService(dependencies)
        self.assertEqual(status_service.run(StatusRequest(paths=("missing.py",)), REPO_ROOT), 2)
        stdout_stream.truncate(0)
        stdout_stream.seek(0)
        self.assertEqual(status_service.run(StatusRequest(paths=()), REPO_ROOT), 0)
        self.assertNotIn("\x1b", stdout_stream.getvalue())
        self.assertIn("\\x1b", stdout_stream.getvalue())
        all_status_lines = stdout_stream.getvalue().strip().splitlines()
        minimal_row = next(line for line in all_status_lines if "minimal.py" in line)
        tagged_row = next(line for line in all_status_lines if "tagged.py" in line)
        self.assertTrue(minimal_row.rstrip().endswith("-"))
        self.assertTrue(tagged_row.rstrip().endswith("2026-10-10"))
        stdout_stream.truncate(0)
        stdout_stream.seek(0)
        self.assertEqual(status_service.run(StatusRequest(paths=(".",), status_filter="review", task_filter="task-7"), REPO_ROOT), 0)
        filtered_lines = stdout_stream.getvalue().strip().splitlines()
        self.assertEqual(len(filtered_lines), 2)
        self.assertIn("tagged.py", filtered_lines[1])
        self.assertTrue(filtered_lines[1].rstrip().endswith("2026-10-10"))

        hook_service = HookService(dependencies)
        self.assertEqual(hook_service.run_pre_commit(REPO_ROOT), 0)
        broken_hook_fs = InMemoryFileSystem(symlinks={REPO_ROOT / ".source-header.json": REPO_ROOT / "missing"})
        broken_hook_deps, _, _ = self._make_dependencies(broken_hook_fs, InMemoryVcs(REPO_ROOT, filesystem=broken_hook_fs))
        with self.assertRaises(ConfigError):
            HookService(broken_hook_deps).run_pre_commit(REPO_ROOT)

        malformed_hook_fs = InMemoryFileSystem(files={REPO_ROOT / ".source-header.json": b"{invalid json"})
        malformed_deps, _, _ = self._make_dependencies(malformed_hook_fs, InMemoryVcs(REPO_ROOT, filesystem=malformed_hook_fs))
        callback_invocations: list[int] = []
        with self.assertRaises(ConfigError):
            HookService(malformed_deps).run_pre_commit(
                REPO_ROOT,
                fix_callback=lambda: (callback_invocations.append(1) or 0),
            )
        self.assertEqual(callback_invocations, [])

        filesystem.add_file(REPO_ROOT / ".source-header.json", b"{}\n")
        lint_called: list[int] = []
        self.assertEqual(hook_service.run_pre_commit(REPO_ROOT, fix_callback=lambda: 1, lint_callback=lambda: (lint_called.append(1) or 0)), 1)
        self.assertEqual(lint_called, [])
        self.assertEqual(hook_service.run_pre_commit(REPO_ROOT, fix_callback=lambda: 0, lint_callback=lambda: (lint_called.append(1) or 0)), 0)
        self.assertEqual(lint_called, [1])


if __name__ == "__main__":
    unittest.main()
