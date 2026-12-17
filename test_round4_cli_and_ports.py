# ---
# title: test_round4_cli_and_ports
# description: Round 4 변이 감사 보강(cli·ports) Composition Root · 파서 검증 · 서러게이트 차단 · 오류 매핑 변이 사살 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] source_header_core/cli.py와 ports.py의 Composition Root 의존성 기본값, argparse 컬러 가드,
#   상호배타·서러게이트 검증, 도메인 예외->종료코드 변환까지 100% 인메모리 단위 테스트로 덮어
#   전 source_header_core/* 패키지의 mut-audit.py 모듈별 변이 점수를 >=85%로 통일한다.
#   참고 도서·표준: Papadakis et al. 2019 (DOI: 10.1016/bs.adcom.2018.03.015), clig.dev, POSIX.1-2024, RFC 3629.
# [동작] 준비: 인메모리 ServiceDependencies · 커스텀 핸들러 맵 · 가짜 TTY 스트림 →
#   실행: build_default_dependencies · execute_*_command · _parser_color_kwargs · build_parser · run_cli · ports DTO 검증 →
#   단언: 모든 CLI/포트 분기의 비동치 변이 사살.
# [확인] python3 -B -m unittest, pytest, mut-audit.py, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] 실제 PTY/파이프 서브프로세스 검증은 test_cli_contract.py와 test_round1_regressions.py에서 별도로 수행한다.
"""Round 4 cli Driving Adapter 및 ports DTO 비동치 변이 사살 단위 테스트 스위트."""

from __future__ import annotations

import argparse
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

from source_header_core.cli import (
    _parser_color_kwargs,
    build_default_dependencies,
    build_parser,
    execute_fix_command,
    execute_hook_command,
    execute_init_command,
    execute_lint_command,
    execute_new_command,
    execute_status_command,
    run_cli,
)
from source_header_core.model import (
    ConcurrentModificationError,
    ConfigError,
    EncodingCorruptionError,
    ExitCode,
    FileSystemError,
)
from source_header_core.ports import (
    GitResult,
    PathKind,
    SinceDiffResult,
    StagedDiffResult,
    VcsErrorKind,
)
from source_header_core.rules.engine import RuleEngine
from source_header_core.services import ServiceDependencies
from tests_support import (
    BASE_FIELDS,
    FixedClock,
    InMemoryFileSystem,
    InMemoryVcs,
    make_py_doc,
)

VIRTUAL_CWD = Path("/virtual-cli-repo")


class _TtyStub:
    def __init__(self, tty: bool) -> None:
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class TestRound4CliAndPortsMutationKillers(unittest.TestCase):
    """cli.py Composition Root·파서 검증·오류 매핑 및 ports.py 열거형/DTO 변이 사살."""

    def test_ports_enums_and_result_dtos(self) -> None:
        self.assertEqual(str(VcsErrorKind.NOT_A_GIT_REPO), "not_a_git_repo")
        self.assertEqual(str(PathKind.SYMLINK_LOOP), "symlink_loop")
        ok_git = GitResult(True, 0, b"out", b"err")
        self.assertEqual((ok_git.stdout_text, ok_git.stderr_text), ("out", "err"))
        self.assertTrue(StagedDiffResult(git_result=ok_git).ok)
        self.assertTrue(SinceDiffResult(git_result=ok_git).ok)
        fail_git = GitResult(False, 1, b"", b"fail")
        self.assertFalse(StagedDiffResult(git_result=fail_git).ok)
        self.assertFalse(SinceDiffResult(git_result=fail_git).ok)

    def test_default_dependencies_and_execute_commands_in_memory(self) -> None:
        default_deps = build_default_dependencies()
        self.assertIsNotNone(default_deps.vcs)
        self.assertIsNotNone(default_deps.filesystem)
        self.assertIsNotNone(default_deps.clock)
        self.assertIsNotNone(default_deps.environ)
        self.assertIsNotNone(default_deps.linter)

        custom_env = {"USER": "custom"}
        custom_deps = build_default_dependencies(environ=custom_env)
        self.assertIs(custom_deps.environ, custom_env)

        filesystem = InMemoryFileSystem(
            files={
                VIRTUAL_CWD / "ok.py": make_py_doc(BASE_FIELDS).encode("utf-8"),
                VIRTUAL_CWD / "plain.py": b"x = 1\n",
            }
        )
        vcs = InMemoryVcs(repo_root=VIRTUAL_CWD, filesystem=filesystem)
        dependencies = ServiceDependencies(
            vcs=vcs,
            filesystem=filesystem,
            clock=FixedClock("2026-12-12"),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
            environ={},
            linter=RuleEngine(),
        )
        with mock.patch.object(Path, "cwd", return_value=VIRTUAL_CWD):
            self.assertEqual(
                execute_lint_command(argparse.Namespace(paths=["ok.py"], staged=False, since=None, strict=True), dependencies),
                0,
            )
            self.assertEqual(
                execute_init_command(argparse.Namespace(paths=["plain.py"], license="MIT"), dependencies),
                0,
            )
            self.assertEqual(execute_fix_command(argparse.Namespace(staged=False), dependencies), 2)
            self.assertEqual(
                execute_status_command(argparse.Namespace(paths=["ok.py"], status=None, task=None), dependencies),
                0,
            )
            self.assertEqual(
                execute_new_command(
                    argparse.Namespace(path="created.py", title="t", task=None, description=None, license="MIT"),
                    dependencies,
                ),
                0,
            )
            self.assertEqual(execute_hook_command(argparse.Namespace(name="pre-commit"), dependencies), 0)

    def test_init_and_status_scope_to_explicit_paths_only(self) -> None:
        filesystem = InMemoryFileSystem(
            files={
                VIRTUAL_CWD / "ok.py": make_py_doc(BASE_FIELDS).encode("utf-8"),
                VIRTUAL_CWD / "other.py": make_py_doc({**BASE_FIELDS, "title": "other"}).encode("utf-8"),
                VIRTUAL_CWD / "plain.py": b"x = 1\n",
                VIRTUAL_CWD / "untouched.py": b"y = 2\n",
            }
        )
        vcs = InMemoryVcs(repo_root=VIRTUAL_CWD, filesystem=filesystem)
        stdout_capture = io.StringIO()
        dependencies = ServiceDependencies(
            vcs=vcs,
            filesystem=filesystem,
            clock=FixedClock("2026-12-12"),
            stdout=stdout_capture,
            stderr=io.StringIO(),
            environ={},
            linter=RuleEngine(),
        )
        with mock.patch.object(Path, "cwd", return_value=VIRTUAL_CWD):
            self.assertEqual(
                execute_init_command(argparse.Namespace(paths=["plain.py"], license="MIT"), dependencies),
                0,
            )
            self.assertIn(b"# ---\n", filesystem.read_bytes(VIRTUAL_CWD / "plain.py"))
            self.assertEqual(filesystem.read_bytes(VIRTUAL_CWD / "untouched.py"), b"y = 2\n")

            stdout_capture.truncate(0)
            stdout_capture.seek(0)
            self.assertEqual(
                execute_status_command(argparse.Namespace(paths=["ok.py"], status=None, task=None), dependencies),
                0,
            )
            status_output = stdout_capture.getvalue()
            self.assertIn("ok.py", status_output)
            self.assertNotIn("other.py", status_output)

    def test_parser_color_validation_surrogates_and_run_cli_error_mapping(self) -> None:
        for older_version in ((3, 9, 6), (3, 13, 9)):
            with self.subTest(older_version=older_version), mock.patch.object(sys, "version_info", older_version):
                self.assertEqual(_parser_color_kwargs(), {})
        for supported_version in ((3, 14), (3, 14, 0), (3, 14, 1)):
            with (
                self.subTest(supported_version=supported_version),
                mock.patch.object(sys, "version_info", supported_version),
                mock.patch.dict("os.environ", {}, clear=True),
            ):
                with mock.patch.object(sys, "stdout", _TtyStub(True)), mock.patch.object(sys, "stderr", _TtyStub(True)):
                    self.assertEqual(_parser_color_kwargs(), {"color": True})
                with mock.patch.object(sys, "stdout", _TtyStub(True)), mock.patch.object(sys, "stderr", _TtyStub(False)):
                    self.assertEqual(_parser_color_kwargs(), {"color": False})

        parser = build_parser({"lint": lambda _args: 0})
        self.assertIsNotNone(parser)
        self.assertEqual(run_cli(["lint", "ok.py"], handlers={"lint": lambda _args: 0}), 0)

        for bad_argv in (
            ["lint", "--staged", "ok.py"],
            ["lint", "--since", "HEAD", "ok.py"],
            ["lint", "--since", "", "ok.py"],
            ["new", "a.py", "--title", "bad\ud800title"],
            ["lint", "bad\ud800.py"],
            ["new", "a.py", "--title", "bad\x00title"],
            ["lint", "bad\x00.py"],
        ):
            with self.subTest(bad_argv=bad_argv), mock.patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit) as exit_err:
                run_cli(bad_argv, handlers={"lint": lambda _args: 0, "new": lambda _args: 0})
            self.assertEqual(exit_err.exception.code, int(ExitCode.USAGE_OR_CONFIG_ERROR))

        for raised_error, expected_code in (
            (ConfigError("bad cfg"), int(ExitCode.USAGE_OR_CONFIG_ERROR)),
            (FileSystemError("bad fs"), int(ExitCode.USAGE_OR_CONFIG_ERROR)),
            (EncodingCorruptionError("bad utf8"), int(ExitCode.ERROR)),
            (ConcurrentModificationError("race"), int(ExitCode.ERROR)),
        ):
            with self.subTest(raised_error=type(raised_error).__name__), mock.patch.object(sys, "stderr", io.StringIO()) as stderr_capture:
                code = run_cli(
                    ["lint", "ok.py"],
                    handlers={"lint": lambda _args, exc=raised_error: (_ for _ in ()).throw(exc)},
                )
            self.assertEqual(code, expected_code)
            self.assertIn("source-header:", stderr_capture.getvalue())


if __name__ == "__main__":
    unittest.main()
