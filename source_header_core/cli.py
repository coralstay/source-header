# ---
# title: source_header_core/cli
# description: CLI Driving Adapter 및 Composition Root(--version, 상호배타 검증, 서러게이트 차단, SIGPIPE 정리, 공용 커맨드 실행기)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-17'
# ---
# [왜] 기존 CLI는 --version 미지원(EC-14), SIGPIPE 크래시(EC-04), 상호배타 누락(E-27), 서러게이트 크래시(E-13)가 있었고,
#   6개 cmd_* 핸들러가 source-header.py와 cli.py에 중복(Martin Fowler, 리팩터링 2판; Neal Ford, The Hard Parts)되어 있었다.
#   Driving Adapter / Composition Root(Tom Hombergs, 만들면서 배우는 클린 아키텍처), clig.dev(https://clig.dev/),
#   POSIX.1-2024 규약으로 커맨드 실행기를 단일 SSOT로 통합하고 cli_runtime과 어댑터를 조립한다.
# [동작] 입력: CLI argv, 환경변수(NO_COLOR/TERM), 선택적 핸들러·포트 → 처리: argparse 파싱(--version, 상호배타, POSIX --),
#   서러게이트·NUL 바이트 검증(E-13/CWE-20), 단일 실행 FrozenSystemClock·SystemEnvironment·RuleEngine 조립,
#   공용 execute_*_command 실행, SIGPIPE/도메인 예외 종료 코드 매핑 → 출력: 표준 종료 코드(0/1/2/130/141).
# [확인] test_source_header.py · test_properties_and_regressions.py · test_cli_contract.py ·
#   test_adversarial_rules.py(E-27) · test_round1_regressions.py · test_round2_regressions.py ·
#   test_round4_cli_and_ports.py · test_round5_security_regressions.py로 검증한다.
# [한계] 본문 출력은 단순 텍스트이며 Python 3.14+ argparse 컬러 출력은 stdout·stderr 모두가
#   ColorPolicy(no-color.org · clig.dev)를 통과할 때만 활성화해 비-TTY 스트림 ANSI 누출을 차단한다.
"""CLI Driving Adapter 및 Composition Root 모듈."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from source_header_core.adapters.clock_adapter import FrozenSystemClock
from source_header_core.adapters.env_adapter import SystemEnvironment
from source_header_core.adapters.fs_adapter import LocalFileSystem
from source_header_core.adapters.git_adapter import GitGateway
from source_header_core.cli_runtime import ColorPolicy, run_with_clean_sigpipe
from source_header_core.model import (
    HOOKS,
    STATUSES,
    ConcurrentModificationError,
    ConfigError,
    EncodingCorruptionError,
    ExitCode,
    FileSystemError,
    VcsError,
    __version__,
    contains_nul_byte,
    contains_surrogate,
    sanitize_terminal_text,
)
from source_header_core.pipe_io import (
    format_lint_json,
    format_status_json,
    read_pipe_paths,
)
from source_header_core.ports import (
    ClockPort,
    DocumentLinter,
    EnvironmentPort,
    FileSystemPort,
    VcsPort,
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
    format_status_table,
)

CLI_DESCRIPTION = "소스 파일 머리 주석의 YAML 헤더를 검사·유지하는 도구"


def build_default_dependencies(
    clock: ClockPort | None = None,
    vcs: VcsPort | None = None,
    filesystem: FileSystemPort | None = None,
    environ: EnvironmentPort | None = None,
    linter: DocumentLinter | None = None,
    repo_license_resolver: Callable[[Path], str | None] | None = None,
) -> ServiceDependencies:
    """실제 OS·Git·단일 고정 시계·환경·규칙 엔진을 조립하는 Composition Root 팩토리."""
    return ServiceDependencies(
        vcs=vcs or GitGateway(),
        filesystem=filesystem or LocalFileSystem(),
        clock=clock or FrozenSystemClock(),
        stdout=sys.stdout,
        stderr=sys.stderr,
        environ=environ if environ is not None else SystemEnvironment(),
        linter=linter or RuleEngine(),
        repo_license_resolver=repo_license_resolver,
    )


def _resolve_output_format(args: argparse.Namespace) -> str:
    if bool(getattr(args, "output_json", False)):
        return "json"
    return str(getattr(args, "output_format", None) or "text")


def _is_stdin_pipe_mode(args: argparse.Namespace) -> bool:
    return getattr(args, "files_from", None) == "-" or bool(getattr(args, "from_stdin", False))


def _resolve_input_paths(args: argparse.Namespace) -> tuple[str, ...]:
    base_paths = list(args.paths or ())
    if _is_stdin_pipe_mode(args):
        base_paths.extend(read_pipe_paths(sys.stdin))
    return tuple(base_paths)


def execute_lint_command(args: argparse.Namespace, dependencies: ServiceDependencies) -> int:
    """파싱된 lint 인자를 LintRequest로 변환해 LintService를 실행한다."""
    resolved_paths = _resolve_input_paths(args)
    output_format = _resolve_output_format(args)
    if _is_stdin_pipe_mode(args) and not resolved_paths:
        if output_format == "json":
            print(format_lint_json((), strict=bool(args.strict), failed=False), file=dependencies.stdout)
        return 0
    request = LintRequest(
        paths=resolved_paths,
        staged=bool(args.staged),
        since=args.since,
        strict=bool(args.strict),
        output_format=output_format,
    )
    return LintService(dependencies).run(request, Path.cwd())


def execute_init_command(
    args: argparse.Namespace,
    dependencies: ServiceDependencies,
    deriver: MetadataDeriver | None = None,
) -> int:
    """파싱된 init 인자를 InitRequest로 변환해 InitService를 실행한다."""
    request = InitRequest(paths=tuple(args.paths or ()), license_override=args.license)
    return InitService(dependencies, deriver=deriver).run(request, Path.cwd())


def execute_fix_command(args: argparse.Namespace, dependencies: ServiceDependencies) -> int:
    """파싱된 fix 인자를 FixRequest로 변환해 FixService를 실행한다."""
    return FixService(dependencies).run(FixRequest(staged=bool(args.staged)), Path.cwd())


def execute_status_command(args: argparse.Namespace, dependencies: ServiceDependencies) -> int:
    """파싱된 status 인자를 StatusRequest로 변환해 StatusService를 실행한다."""
    resolved_paths = _resolve_input_paths(args)
    output_format = _resolve_output_format(args)
    if _is_stdin_pipe_mode(args) and not resolved_paths:
        if output_format == "json":
            print(format_status_json(()), file=dependencies.stdout)
        elif output_format != "ndjson":
            print(format_status_table(()), file=dependencies.stdout)
        return 0
    request = StatusRequest(
        paths=resolved_paths,
        status_filter=args.status,
        task_filter=args.task,
        output_format=output_format,
    )
    return StatusService(dependencies).run(request, Path.cwd())


def execute_new_command(
    args: argparse.Namespace,
    dependencies: ServiceDependencies,
    deriver: MetadataDeriver | None = None,
) -> int:
    """파싱된 new 인자를 NewFileRequest로 변환해 NewFileService를 실행한다."""
    request = NewFileRequest(
        path=args.path,
        title=args.title,
        task=args.task,
        description=args.description,
        license_override=args.license,
    )
    return NewFileService(dependencies, deriver=deriver).run(request, Path.cwd())


def execute_hook_command(
    args: argparse.Namespace,
    dependencies: ServiceDependencies,
    fix_callback: Callable[[], int] | None = None,
    lint_callback: Callable[[], int] | None = None,
) -> int:
    """파싱된 hook 인자를 받아 HookService.run_pre_commit을 실행한다."""
    _ = args
    return HookService(dependencies).run_pre_commit(
        Path.cwd(),
        fix_callback=fix_callback,
        lint_callback=lint_callback,
    )


def _default_handlers() -> dict[str, Callable[[argparse.Namespace], int]]:
    return {
        "lint": lambda args: execute_lint_command(args, build_default_dependencies()),
        "init": lambda args: execute_init_command(args, build_default_dependencies()),
        "fix": lambda args: execute_fix_command(args, build_default_dependencies()),
        "status": lambda args: execute_status_command(args, build_default_dependencies()),
        "new": lambda args: execute_new_command(args, build_default_dependencies()),
        "hook": lambda args: execute_hook_command(args, build_default_dependencies()),
    }


def _parser_color_kwargs() -> dict[str, object]:
    """Python 3.14+ argparse 컬러는 stdout·stderr 모두 ColorPolicy를 통과할 때만 켠다(clig.dev, no-color.org)."""
    if sys.version_info >= (3, 14):
        policy = ColorPolicy()
        return {"color": policy.should_color(sys.stdout) and policy.should_color(sys.stderr)}
    return {}


def _add_lint_subparser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
    handler: Callable[[argparse.Namespace], int],
) -> None:
    subparser = subparsers.add_parser("lint", help="헤더 규칙 검사", **_parser_color_kwargs())
    subparser.add_argument("paths", nargs="*", help="파일·디렉터리(재귀). 기본은 현재 디렉터리")
    source_group = subparser.add_mutually_exclusive_group()
    source_group.add_argument("--staged", action="store_true", help="인덱스에 stage된 내용을 검사")
    source_group.add_argument("--since", metavar="REF", help="REF 이후 바뀐 파일만 검사(CI용)")
    source_group.add_argument("--files-from", choices=("-",), help="하위 호환 별칭: stdin 파이프('-')에서 검사 경로 수신")
    source_group.add_argument("--from-stdin", action="store_true", help="stdin 파이프(줄·JSON·NDJSON)에서 검사 경로 수신")
    subparser.add_argument("--strict", action="store_true", help="모르는 필드·4절·표식도 오류로")
    subparser.add_argument("--format", choices=("text", "json"), default="text", dest="output_format", help="출력 형식")
    subparser.add_argument("--json", action="store_true", dest="output_json", help="--format json 별칭")
    subparser.set_defaults(func=handler)


def _add_remaining_subparsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
    handlers: Mapping[str, Callable[[argparse.Namespace], int]],
) -> None:
    color_kwargs = _parser_color_kwargs()
    init_parser = subparsers.add_parser("init", help="헤더 없는 파일에 git에서 유도한 헤더를 넣는다", **color_kwargs)
    init_parser.add_argument("paths", nargs="*", help="파일·디렉터리(재귀). 기본은 현재 디렉터리")
    init_parser.add_argument("--license", help="저장소 LICENSE 대신 쓸 SPDX 식")
    init_parser.set_defaults(func=handlers["init"])

    fix_parser = subparsers.add_parser("fix", help="staged 파일의 updated_date를 고치고 다시 stage", **color_kwargs)
    fix_parser.add_argument("--staged", action="store_true", help="stage된 파일을 대상으로(필수)")
    fix_parser.set_defaults(func=handlers["fix"])

    status_parser = subparsers.add_parser("status", help="헤더를 모아 STATUS·FILE·TASK·UPDATED 표 출력", **color_kwargs)
    status_parser.add_argument("paths", nargs="*", help="파일·디렉터리(재귀). 기본은 현재 디렉터리")
    status_parser.add_argument("--status", choices=STATUSES, help="이 status만")
    status_parser.add_argument("--task", help="이 task ID만(대소문자 무시)")
    status_parser.add_argument("--files-from", choices=("-",), help="하위 호환 별칭: stdin 파이프('-')에서 대상 경로 수신")
    status_parser.add_argument("--from-stdin", action="store_true", help="stdin 파이프(줄·JSON·NDJSON)에서 대상 경로 수신")
    status_parser.add_argument(
        "--format", choices=("text", "json", "ndjson"), default="text", dest="output_format", help="출력 형식"
    )
    status_parser.add_argument("--json", action="store_true", dest="output_json", help="--format json 별칭")
    status_parser.set_defaults(func=handlers["status"])

    new_parser = subparsers.add_parser("new", help="헤더가 들어간 새 파일 만들기", **color_kwargs)
    new_parser.add_argument("path")
    new_parser.add_argument("--title", required=True)
    new_parser.add_argument("--task")
    new_parser.add_argument("--description")
    new_parser.add_argument("--license", help="저장소 LICENSE 대신 쓸 SPDX 식")
    new_parser.set_defaults(func=handlers["new"])

    hook_parser = subparsers.add_parser("hook", help="git 훅 진입점(.source-header.json이 있는 저장소에서만 동작)", **color_kwargs)
    hook_parser.add_argument("name", choices=HOOKS, help="pre-commit: fix --staged 후 lint --staged")
    hook_parser.set_defaults(func=handlers["hook"])


def build_parser(
    handlers: Mapping[str, Callable[[argparse.Namespace], int]] | None = None,
) -> argparse.ArgumentParser:
    """표준 CLI 인자 파서(--version, 명시적 description, 상호 배타 그룹, POSIX -- 지원)."""
    resolved_handlers = dict(_default_handlers())
    if handlers:
        resolved_handlers.update(handlers)
    parser = argparse.ArgumentParser(
        prog="source-header",
        description=CLI_DESCRIPTION,
        epilog=(
            "Examples:\n"
            "  source-header lint --strict --json .\n"
            "  source-header status --format ndjson . | req-lint check --from-stdin --strict --json\n\n"
            "Common Subcommand Flags: --format text|json (status: text|json|ndjson), --json, --from-stdin, --strict\n\n"
            "Exit Codes:\n"
            "  0    정상 완료 또는 검증 통과\n"
            "  1    헤더 규칙 위반 또는 실행 실패\n"
            "  2    인자 문법 오류 · 설정/인코딩 오류\n"
            "  130  SIGINT 중단  |  141  SIGPIPE 조기 종료\n\n"
            "Environment:\n"
            "  NO_COLOR   비어 있지 않은 값 설정 시 ANSI 제어문자 출력 금지"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        **_parser_color_kwargs(),
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )  # ---- 1
    subparsers = parser.add_subparsers(dest="command", required=True)
    _add_lint_subparser(subparsers, resolved_handlers["lint"])
    _add_remaining_subparsers(subparsers, resolved_handlers)
    return parser


def _find_invalid_argument(
    parsed_args: argparse.Namespace,
    predicate: Callable[[str], bool],
) -> str | None:
    """파싱된 CLI 인자 중 predicate에 걸리는 첫 인자 이름을 반환한다(E-13/CWE-20)."""
    for attribute_name, attribute_value in vars(parsed_args).items():
        if attribute_name == "func":
            continue
        if isinstance(attribute_value, str) and predicate(attribute_value):
            return attribute_name
        if isinstance(attribute_value, list) and any(
            isinstance(item, str) and predicate(item) for item in attribute_value
        ):
            return attribute_name
    return None


def _validate_parsed_args(parser: argparse.ArgumentParser, parsed_args: argparse.Namespace) -> None:
    """상호 배타 옵션 조합(E-27), 유니코드 서러게이트(E-13), NUL 바이트(CWE-20)를 실행 전 차단한다."""
    if parsed_args.command == "lint" and (parsed_args.staged or parsed_args.since is not None) and parsed_args.paths:
        parser.error("--staged and --since cannot be combined with explicit paths")  # ---- 2
    surrogate_argument = _find_invalid_argument(parsed_args, contains_surrogate)
    if surrogate_argument is not None:
        parser.error(f"argument '{surrogate_argument}' contains invalid unicode surrogate")
    nul_argument = _find_invalid_argument(parsed_args, contains_nul_byte)
    if nul_argument is not None:
        parser.error(f"argument '{nul_argument}' contains invalid NUL byte")


def run_cli(
    argv: list[str] | None = None,
    handlers: Mapping[str, Callable[[argparse.Namespace], int]] | None = None,
) -> int:
    """CLI 실행 진입점: 인자 검증, 도메인 오류 종료 코드 변환, SIGPIPE/SIGINT 안전 종료."""

    def execute() -> int:
        parser = build_parser(handlers)
        parsed_args = parser.parse_args(argv)
        _validate_parsed_args(parser, parsed_args)
        try:
            return int(parsed_args.func(parsed_args))
        except (ConfigError, FileSystemError, VcsError) as boundary_error:
            print(sanitize_terminal_text(f"source-header: {boundary_error}"), file=sys.stderr)
            return int(ExitCode.USAGE_OR_CONFIG_ERROR)
        except (EncodingCorruptionError, ConcurrentModificationError) as runtime_error:
            print(sanitize_terminal_text(f"source-header: {runtime_error}"), file=sys.stderr)
            return int(ExitCode.ERROR)

    return run_with_clean_sigpipe(execute)


__all__ = [
    "CLI_DESCRIPTION",
    "MetadataDeriver",
    "build_default_dependencies",
    "build_parser",
    "execute_fix_command",
    "execute_hook_command",
    "execute_init_command",
    "execute_lint_command",
    "execute_new_command",
    "execute_status_command",
    "format_status_table",
    "run_cli",
]


# ======== 노트 ========
# 1 횡단 CLI --version 계약
#   설명: GNU Coding Standards · clig.dev · cli-audit CLI-02 계약에 따라 --version/-V가 stdout으로 버전 문자열을 출력하고 exit 0으로 끝난다.
#   관련: https://clig.dev/, GNU Coding Standards(--version), test_cli_contract.py::TestCrossRepoCliContract::test_version_and_help_description
#   개념: 횡단 CLI 계약
# 2 --staged/--since 와 paths 상호 배타 차단
#   설명: 기존에는 --staged 뒤에 --since나 경로를 붙여도 조용히 무시하거나 --since ""가 진리값 평가로 우회되어 exit 0을 반환했다. 명시적 `is not None` 검사로 모호한 조합을 exit 2로 즉시 거절한다.
#   관련: Andrew Hunt · David Thomas(실용주의 프로그래머), Steve McConnell(Code Complete 2 Ch.8), POSIX.1-2024, test_adversarial_rules.py(E-27), test_round1_regressions.py
#   개념: Fail-Fast 인자 검증
