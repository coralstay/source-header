#!/usr/bin/env python3
# ---
# title: source-header
# description: 소스 파일 머리 주석의 YAML 헤더를 검사·유지하는 도구(실행 진입점 및 하위 호환 Strangler Facade)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# task: TASK-1
# created_date: '2026-10-31'
# updated_date: '2026-12-12'
# ---
# [왜] 프로젝트 상태·소스 관리의 SSOT를 소스 파일 머리 주석에 두기 위해 만든 도구(TASK-1)가 1,342줄 단일
#   모놀리스로 비대해져 8개 변경 축이 뒤엉켰다(Martin Fowler, 리팩터링 2판). 핵심 로직은 5계층 Clean
#   Architecture 패키지 source_header_core/로 분리하고, 이 파일은 ~/githubs/bin/source-header 심볼릭 링크와
#   기존 공개 심볼(rule_* · SPDX_LINE_RE · RULES · Workspace.load LSP · mock.patch Seam) 호환성을 온전히
#   보장하는 Strangler Facade로 유지한다(Michael Feathers, 레거시코드활용전략; Robert C. Martin, 클린 소프트웨어 LSP).
# [동작] 입력: CLI argv 또는 기존 테스트의 직접 모듈 임포트 → 처리: 패키지 경로 부트스트랩 후
#   실제 하위 계층 모듈에서 직접 임포트(메가 배럴 은폐 없음)해 레거시 규칙 어댑터·Workspace.load·공용 CLI 실행기로
#   위임 → 출력: 컴파일러식 진단(`path:line: level: message (code)`), 원자적 파일 갱신, 표준 종료 코드(0/1/2/130/141).
# [확인] test_source_header.py · test_properties_and_regressions.py · test_backlog_cleanup.py ·
#   test_advanced_quality.py · test_cli_contract.py · test_round1_regressions.py · test_round2_regressions.py ·
#   test_round5_security_regressions.py · test_architectural_fitness.py, Python 3.9/3.14, arch-fitness.py --strict,
#   ruff check, source-header lint --strict .
# [한계] Python 3.9+ 표준 라이브러리만 사용한다(dev-toolchain decision-26). parse_frontmatter는 agile-hooks
#   scripts/work_order.py 사본 규약을 따르므로 YAML 전체 문법을 다루지 않는다.
"""소스 파일 머리 주석 YAML 헤더 검사·유지 도구 CLI 진입점 및 Strangler Facade."""

from __future__ import annotations

import argparse
import inspect
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

try:
    import source_header_core.rules as _core_rules
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # ---- 1
    import source_header_core.rules as _core_rules

from source_header_core.adapters import (
    FrozenSystemClock,
    GitGateway,
    LocalFileSystem,
    SystemEnvironment,
    format_current_timestamp_like,
    local_today_iso,
)
from source_header_core.cli import (
    MetadataDeriver,
    build_default_dependencies,
    execute_fix_command,
    execute_hook_command,
    execute_init_command,
    execute_lint_command,
    execute_new_command,
    execute_status_command,
    run_cli,
)
from source_header_core.cli import (
    build_parser as _core_build_parser,
)
from source_header_core.codec import (
    comment_prefix_for,
    decode_document,
    extract_body_without_header,
    extract_header,
    find_header_start_index,
    find_unclosed_header_line,
    insert_header,
    render_header,
    render_scalar,
    render_value,
    replace_header_field,
    strip_yaml_comment,
)
from source_header_core.frontmatter_compat import (
    KEY_RE,
    parse_frontmatter,
)
from source_header_core.model import (
    COMMENT_PREFIX,
    CONFIG_NAME,
    DATE_FIELDS,
    DATE_RE,
    DEFAULT_EXCLUDE,
    DEFAULT_INCLUDE,
    ENCODING_RE,
    FIELD_ORDER,
    HOOKS,
    LIST_FIELDS,
    NOTES_DIVIDER,
    OPTIONAL,
    REQUIRED,
    SECTION_EXEMPT,
    SECTION_SKELETON,
    SECTION_TAGS,
    SHEBANGS,
    SPDX_KEY,
    STATUSES,
    ConfigError,
    DocumentSnapshot,
    Finding,
    Header,
    HeaderBlock,
    LintContext,
    LintOptions,
    Severity,
    Target,
    __version__,
    parse_date,
)
from source_header_core.spdx import (
    LICENSE_REF_RE,
    LICENSE_SIGNATURES,
    SPDX_EXCEPTIONS,
    SPDX_IDS,
    SPDX_TOKEN_RE,
    extract_spdx_families,
    valid_spdx,
)
from source_header_core.workspace import (
    WorkspaceConfig,
    compile_glob_pattern,
    detect_repo_license,
    discover_target_paths,
    read_third_party_notices,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from source_header_core.ports import (
        FileSystemPort,
        GitResult,
        LintRule,
        SinceDiffResult,
        StagedDiffResult,
    )
    from source_header_core.services import ServiceDependencies

# --- 하위 호환 공개 별칭 및 정규식 재수출 (기존 호출자 계약 보존) ---

_SPDX_WORD_PATTERN = r"(?:\(*(?:DocumentRef-[A-Za-z0-9.-]+:)?[A-Za-z0-9.+-]+\)*|[()]+)"
SPDX_LINE_RE = re.compile(
    SPDX_KEY
    + rf":[ \t]*['\"]?({_SPDX_WORD_PATTERN}(?:[ \t]+{_SPDX_WORD_PATTERN})*)['\"]?[ \t]*(?:(\*/|-->)[ \t]*)?$"
)  # ---- 2
prefix_for = comment_prefix_for
header_start = find_header_start_index
header_opened = find_unclosed_header_line
body_of = extract_body_without_header
set_field = replace_header_field
spdx_ids = extract_spdx_families
leading_comment = _core_rules.iter_leading_comment_lines
section_tags = _core_rules.extract_section_tags
glob_re = compile_glob_pattern
today = local_today_iso
stamp_like = format_current_timestamp_like

_DEFAULT_GIT = GitGateway()
_DEFAULT_FILESYSTEM = LocalFileSystem()
_DEFAULT_ENVIRONMENT = SystemEnvironment()


class Workspace(WorkspaceConfig):
    """기존 Workspace.load() 무인자 호출과 LSP 반환 타입 계약을 지키는 호환 파사드 클래스."""

    @classmethod
    def load(cls) -> Workspace:
        """현재 작업 디렉터리 기준 기본 Git·파일시스템 어댑터로 Workspace를 로드한다."""
        return cls.from_ports(Path.cwd(), _DEFAULT_GIT, _DEFAULT_FILESYSTEM)

    def to_repo_relative_posix(self, path: Path, filesystem: FileSystemPort | None = None) -> str | None:
        """지정 경로를 저장소 루트 기준 POSIX 상대 경로로 변환한다."""
        return super().to_repo_relative_posix(path, _DEFAULT_FILESYSTEM if filesystem is None else filesystem)

    rel = to_repo_relative_posix


def repo_license(root: Path) -> str | None:
    """저장소 루트의 LICENSE 파일에서 SPDX 라이선스 식을 감지한다."""
    return detect_repo_license(Path(root), _DEFAULT_FILESYSTEM)


def git(args: list[str], cwd: Path) -> str | None:
    """Git 하위 명령을 실행해 성공 시 UTF-8 표준 출력 텍스트를 반환한다."""
    result = _DEFAULT_GIT.run_git_bytes(args, cwd)
    return result.stdout_text if result.ok else None


def repo_root(cwd: Path) -> Path:
    """지정 디렉터리가 속한 Git 저장소 최상위 경로를 반환한다."""
    return _DEFAULT_GIT.find_repo_root(cwd)


def git_created_date(root: Path, repo_relative_path: str) -> str | None:
    """파일이 처음 추가된 Git 커밋 날짜(YYYY-MM-DD)를 반환한다."""
    return _DEFAULT_GIT.created_date(root, repo_relative_path)


def git_last_date(root: Path, repo_relative_path: str) -> str | None:
    """파일의 마지막 Git 커밋 날짜(YYYY-MM-DD)를 반환한다."""
    return _DEFAULT_GIT.last_modified_date(root, repo_relative_path)


def git_user(root: Path) -> str | None:
    """mailmap이 적용된 현재 Git 사용자 이름을 반환한다."""
    return _DEFAULT_GIT.resolve_user(root)


def git_authors(root: Path, repo_relative_path: str) -> list[str]:
    """파일의 Git 작성자 목록을 오래된 순으로 반환한다."""
    return _DEFAULT_GIT.file_authors(root, repo_relative_path)


def _resolve_header_for_legacy_rule(
    fields_override: Mapping[str, object] | None,
    lint_context: LintContext,
) -> HeaderBlock:
    existing = lint_context.header
    if fields_override is not None:
        if existing is not None:
            return HeaderBlock(
                fields=fields_override,
                start_line=existing.start_line,
                end_line=existing.end_line,
                comment_prefix=existing.comment_prefix,
                field_line_numbers=existing.field_line_numbers,
                duplicate_keys=existing.duplicate_keys,
            )
        return HeaderBlock(
            fields=fields_override,
            start_line=1,
            end_line=1,
            comment_prefix=comment_prefix_for(lint_context.path) or "",
        )
    if existing is not None:
        return existing
    extracted = extract_header(lint_context.text, lint_context.path) if lint_context.text else None
    if extracted is not None:
        return extracted
    return HeaderBlock(
        fields={},
        start_line=1,
        end_line=1,
        comment_prefix=comment_prefix_for(lint_context.path) or "",
    )


def _build_snapshot_and_options(
    lint_context: LintContext,
    header: HeaderBlock,
) -> tuple[DocumentSnapshot, LintOptions]:
    notices_text = lint_context.notices_text
    if notices_text is None:
        notices_text = read_third_party_notices(lint_context.root, _DEFAULT_FILESYSTEM)
    snapshot = DocumentSnapshot(
        display_path=lint_context.path,
        repo_root=lint_context.root,
        text=lint_context.text,
        header=header,
        head_text=lint_context.head_text,
        notices_text=notices_text,
    )
    options = LintOptions(
        strict=lint_context.strict,
        default_license=lint_context.default_license,
        staged=lint_context.staged,
        run_date=lint_context.run_date or today(),
    )
    return snapshot, options


def _wrap_legacy_rule(core_rule: LintRule, legacy_name: str) -> Callable[..., list[Finding]]:
    """구 (fields, ctx) 시그니처와 (ctx,) 단일 인자 호출을 모두 지원하는 호환 규칙 어댑터."""

    def legacy_rule(
        first_argument: Mapping[str, object] | LintContext,
        second_argument: LintContext | None = None,
    ) -> list[Finding]:
        if second_argument is None and isinstance(first_argument, LintContext):
            fields_override: Mapping[str, object] | None = None
            lint_context = first_argument
        elif isinstance(second_argument, LintContext) and not isinstance(first_argument, LintContext):
            fields_override = first_argument
            lint_context = second_argument
        else:
            raise TypeError(f"{legacy_name}() expects (fields, ctx) or (ctx,)")
        header = _resolve_header_for_legacy_rule(fields_override, lint_context)
        snapshot, options = _build_snapshot_and_options(lint_context, header)
        return core_rule(snapshot, options)

    legacy_rule.__name__ = legacy_name
    legacy_rule.__qualname__ = legacy_name
    legacy_rule._is_legacy_rule_adapter = True  # type: ignore[attr-defined]
    return legacy_rule


rule_required = _wrap_legacy_rule(_core_rules.rule_required, "rule_required")
rule_unknown = _wrap_legacy_rule(_core_rules.rule_unknown, "rule_unknown")
rule_types = _wrap_legacy_rule(_core_rules.rule_types, "rule_types")
rule_status = _wrap_legacy_rule(_core_rules.rule_status, "rule_status")
rule_dates = _wrap_legacy_rule(_core_rules.rule_dates, "rule_dates")
rule_duplicate_keys = _wrap_legacy_rule(_core_rules.rule_duplicate_keys, "rule_duplicate_keys")
rule_lifecycle = _wrap_legacy_rule(_core_rules.rule_lifecycle, "rule_lifecycle")
rule_date_order = _wrap_legacy_rule(_core_rules.rule_date_order, "rule_date_order")
rule_license = _wrap_legacy_rule(_core_rules.rule_license, "rule_license")
rule_upstream = _wrap_legacy_rule(_core_rules.rule_upstream, "rule_upstream")
rule_fresh = _wrap_legacy_rule(_core_rules.rule_updated_date_freshness, "rule_fresh")
rule_sections = _wrap_legacy_rule(_core_rules.rule_sections, "rule_sections")
rule_markers = _wrap_legacy_rule(_core_rules.rule_note_markers, "rule_markers")

RULES: list[Callable[..., list[Finding]]] = [
    rule_required,
    rule_unknown,
    rule_types,
    rule_status,
    rule_dates,
    rule_duplicate_keys,
    rule_lifecycle,
    rule_date_order,
    rule_license,
    rule_upstream,
    rule_fresh,
    rule_sections,
    rule_markers,
]
_ORIGINAL_RULES = tuple(RULES)


def _invoke_active_rule(
    active_rule: Callable[..., list[Finding]],
    evaluation_context: LintContext,
    snapshot: DocumentSnapshot,
    options: LintOptions,
) -> list[Finding]:
    if getattr(active_rule, "_is_legacy_rule_adapter", False):
        return active_rule(snapshot.header.fields, evaluation_context)
    parameters = [
        parameter
        for parameter in inspect.signature(active_rule).parameters.values()
        if parameter.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if len(parameters) == 1:
        return active_rule(evaluation_context)
    if len(parameters) >= 2 and parameters[1].name == "options":
        return active_rule(snapshot, options)
    return active_rule(snapshot.header.fields, evaluation_context)


def lint_text(text: str, path: str, lint_context: LintContext) -> list[Finding]:
    """기존 LintContext 호출 호환 래퍼. 호출자 객체를 변이하지 않고 활성 RULES와 사전 주입 header를 존중한다."""
    header = lint_context.header if lint_context.header is not None else extract_header(text, path)
    if header is None:
        opened_line = find_unclosed_header_line(text, path)
        if opened_line is not None:
            return [Finding(path, opened_line, Severity.ERROR, "H002", "header block is not closed")]
        return [Finding(path, 1, Severity.ERROR, "H001", "source header is missing")]
    notices_text = lint_context.notices_text
    if notices_text is None:
        notices_text = read_third_party_notices(lint_context.root, _DEFAULT_FILESYSTEM)
    evaluation_context = LintContext(
        path=path,
        root=lint_context.root,
        strict=lint_context.strict,
        default_license=lint_context.default_license,
        header=header,
        text=text,
        staged=lint_context.staged,
        head_text=lint_context.head_text,
        run_date=lint_context.run_date or today(),
        notices_text=notices_text,
    )
    snapshot, options = _build_snapshot_and_options(evaluation_context, header)
    findings: list[Finding] = []
    for active_rule in RULES:
        findings.extend(_invoke_active_rule(active_rule, evaluation_context, snapshot, options))
    return findings


def walk_targets(
    paths: list[str],
    workspace: WorkspaceConfig,
    missing: list[str] | None = None,
) -> list[Target]:
    """기존 walk_targets 호환 래퍼(내부 서비스는 지연 스트리밍 TargetPath 사용)."""
    outcome = discover_target_paths(paths, workspace, _DEFAULT_FILESYSTEM)
    for error_message in outcome.errors:
        print(f"source-header: {error_message}", file=sys.stderr)
        if missing is not None:
            missing.append(error_message)
    targets: list[Target] = []
    for target_path in outcome.target_paths:
        decoded = decode_document(_DEFAULT_FILESYSTEM.read_bytes(target_path.filesystem_path))
        targets.append(Target(target_path.repo_relative_path, target_path.display_path, decoded.text))
    return targets


def staged_paths(workspace: WorkspaceConfig) -> list[str]:
    """인덱스에 스테이징된 정규 파일의 저장소 상대 경로 목록을 반환한다."""
    staged_diff = _DEFAULT_GIT.staged_entries(workspace.root)
    return [entry.repo_relative_path for entry in staged_diff.entries]


def staged_targets(workspace: WorkspaceConfig) -> list[Target]:
    """인덱스에 스테이징된 대상 파일의 Target 목록을 반환한다."""
    targets: list[Target] = []
    for repo_relative_path in staged_paths(workspace):
        if not workspace.is_target_selected(repo_relative_path):
            continue
        index_result = _DEFAULT_GIT.read_index_bytes(workspace.root, repo_relative_path)
        if index_result.ok:
            targets.append(
                Target(
                    repo_relative_path,
                    workspace.to_display_path(repo_relative_path),
                    decode_document(index_result.stdout_bytes).text,
                )
            )
    return targets


def since_targets(workspace: WorkspaceConfig, ref: str) -> list[Target] | None:
    """지정 리비전 이후 변경된 정규 대상 파일의 Target 목록을 반환한다."""
    since_diff = _DEFAULT_GIT.since_entries(workspace.root, ref)
    if not since_diff.ok:
        return None
    targets: list[Target] = []
    for entry in since_diff.entries:
        file_path = workspace.root / entry.repo_relative_path
        if (
            workspace.is_target_selected(entry.repo_relative_path)
            and not _DEFAULT_FILESYSTEM.is_symlink(file_path)
            and _DEFAULT_FILESYSTEM.is_regular_file(file_path)
        ):
            decoded = decode_document(_DEFAULT_FILESYSTEM.read_bytes(file_path))
            targets.append(
                Target(entry.repo_relative_path, workspace.to_display_path(entry.repo_relative_path), decoded.text)
            )
    return targets


_ORIGINAL_TODAY = today
_ORIGINAL_STAMP_LIKE = stamp_like


class _FacadeClock:
    """평소엔 단일 고정 시계를 공유하고, 테스트가 sh.today/sh.stamp_like를 patch하면 이를 존중한다."""

    def __init__(self, base_clock: FrozenSystemClock | None = None) -> None:
        self._base_clock = base_clock or FrozenSystemClock()

    def today_iso(self) -> str:
        return today() if today is not _ORIGINAL_TODAY else self._base_clock.today_iso()

    def timestamp_like(self, previous_value: object) -> str:
        return (
            stamp_like(previous_value)
            if stamp_like is not _ORIGINAL_STAMP_LIKE
            else self._base_clock.timestamp_like(previous_value)
        )


class _FacadeVcs:
    """모듈 전역 git_* Seam 패치를 존중하면서 VcsPort 계약을 구현하는 얇은 프록시."""

    def find_repo_root(self, cwd: Path) -> Path:
        return repo_root(cwd)

    def staged_entries(self, root: Path) -> StagedDiffResult:
        return _DEFAULT_GIT.staged_entries(root)

    def since_entries(self, root: Path, ref: str) -> SinceDiffResult:
        return _DEFAULT_GIT.since_entries(root, ref)

    def read_index_bytes(self, root: Path, repo_relative_path: str) -> GitResult:
        return _DEFAULT_GIT.read_index_bytes(root, repo_relative_path)

    def read_head_bytes(self, root: Path, repo_relative_path: str) -> GitResult:
        return _DEFAULT_GIT.read_head_bytes(root, repo_relative_path)

    def diff_worktree_vs_index(self, root: Path, repo_relative_path: str) -> GitResult:
        return _DEFAULT_GIT.diff_worktree_vs_index(root, repo_relative_path)

    def stage_file(self, root: Path, repo_relative_path: str) -> GitResult:
        return _DEFAULT_GIT.stage_file(root, repo_relative_path)

    def created_date(self, root: Path, repo_relative_path: str) -> str | None:
        return git_created_date(root, repo_relative_path)

    def last_modified_date(self, root: Path, repo_relative_path: str) -> str | None:
        return git_last_date(root, repo_relative_path)

    def resolve_user(self, root: Path) -> str | None:
        return git_user(root)

    def file_authors(self, root: Path, repo_relative_path: str) -> list[str]:
        return git_authors(root, repo_relative_path)


class _FacadeLinter:
    """평소엔 RuleEngine을 쓰고, 호출자가 sh.RULES를 변경한 경우에만 활성 RULES로 위임한다."""

    def __init__(self) -> None:
        self._engine = _core_rules.RuleEngine()

    def lint_document(self, snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
        if tuple(RULES) == _ORIGINAL_RULES:
            return self._engine.lint_document(snapshot, options)
        context = LintContext(
            path=snapshot.display_path,
            root=snapshot.repo_root,
            strict=options.strict,
            default_license=options.default_license,
            header=snapshot.header,
            text=snapshot.text,
            staged=options.staged,
            head_text=snapshot.head_text,
            run_date=options.run_date,
            notices_text=snapshot.notices_text,
        )
        return lint_text(snapshot.text, snapshot.display_path, context)


def _build_facade_dependencies(clock: FrozenSystemClock | None = None) -> ServiceDependencies:
    return build_default_dependencies(
        clock=_FacadeClock(clock),
        vcs=_FacadeVcs(),
        filesystem=_DEFAULT_FILESYSTEM,
        environ=_DEFAULT_ENVIRONMENT,
        linter=_FacadeLinter(),
        repo_license_resolver=repo_license,
    )


def derive_fields(
    workspace: WorkspaceConfig,
    repo_relative_path: str,
    license_override: str | None,
) -> dict[str, object]:
    """Seam 래퍼: MetadataDeriver에 단일 위임하면서 sh.git_*/sh.today/sh.repo_license 패치를 존중한다."""
    return MetadataDeriver(_build_facade_dependencies()).derive(workspace, repo_relative_path, license_override)  # ---- 3


_ORIGINAL_DERIVE_FIELDS = derive_fields


class _FacadeMetadataDeriver(MetadataDeriver):
    """테스트가 sh.derive_fields를 patch하면 해당 함수를 호출하고, 평소엔 MetadataDeriver로 위임한다."""

    def derive(
        self,
        workspace: WorkspaceConfig,
        repo_relative_path: str,
        license_override: str | None,
    ) -> dict[str, object]:
        """패치된 derive_fields Seam이 있으면 우선 호출하고, 아니면 기본 유도기를 실행한다."""
        if derive_fields is not _ORIGINAL_DERIVE_FIELDS:
            return derive_fields(workspace, repo_relative_path, license_override)
        return super().derive(workspace, repo_relative_path, license_override)


def handle_lint_command(args: argparse.Namespace) -> int:
    """파사드 의존성으로 lint 하위 명령을 실행한다."""
    return execute_lint_command(args, _build_facade_dependencies())


def handle_init_command(args: argparse.Namespace) -> int:
    """파사드 의존성과 Seam 유도기로 init 하위 명령을 실행한다."""
    dependencies = _build_facade_dependencies()
    return execute_init_command(args, dependencies, deriver=_FacadeMetadataDeriver(dependencies))


def handle_fix_command(args: argparse.Namespace) -> int:
    """파사드 의존성으로 fix 하위 명령을 실행한다."""
    return execute_fix_command(args, _build_facade_dependencies())


def handle_status_command(args: argparse.Namespace) -> int:
    """파사드 의존성으로 status 하위 명령을 실행한다."""
    return execute_status_command(args, _build_facade_dependencies())


def handle_new_command(args: argparse.Namespace) -> int:
    """파사드 의존성과 Seam 유도기로 new 하위 명령을 실행한다."""
    dependencies = _build_facade_dependencies()
    return execute_new_command(args, dependencies, deriver=_FacadeMetadataDeriver(dependencies))


def handle_hook_command(args: argparse.Namespace) -> int:
    """Seam 래퍼: 평소엔 단일 고정 시계를 공유하고, 테스트가 cmd_fix/cmd_lint를 patch하면 이를 위임한다."""
    dependencies = _build_facade_dependencies(clock=FrozenSystemClock())
    active_fix_handler = globals()["cmd_fix"]
    active_lint_handler = globals()["cmd_lint"]
    if active_fix_handler is handle_fix_command and active_lint_handler is handle_lint_command:
        return execute_hook_command(args, dependencies)
    staged_namespace = argparse.Namespace(staged=True, since=None, paths=[], strict=False)
    return execute_hook_command(
        args,
        dependencies,
        fix_callback=lambda: active_fix_handler(staged_namespace),
        lint_callback=lambda: active_lint_handler(staged_namespace),
    )  # ---- 4


_LEGACY_COMMAND_HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "cmd_lint": handle_lint_command,
    "cmd_init": handle_init_command,
    "cmd_fix": handle_fix_command,
    "cmd_status": handle_status_command,
    "cmd_new": handle_new_command,
    "cmd_hook": handle_hook_command,
}
globals().update(_LEGACY_COMMAND_HANDLERS)


def _facade_handlers() -> dict[str, Callable[[argparse.Namespace], int]]:
    return {
        "lint": globals()["cmd_lint"],
        "init": globals()["cmd_init"],
        "fix": globals()["cmd_fix"],
        "status": globals()["cmd_status"],
        "new": globals()["cmd_new"],
        "hook": globals()["cmd_hook"],
    }


def build_parser() -> argparse.ArgumentParser:
    """파사드 핸들러가 연결된 표준 CLI 인자 파서를 생성한다."""
    return _core_build_parser(_facade_handlers())


def main(argv: list[str] | None = None) -> int:
    """파사드 CLI 진입점을 실행하고 표준 종료 코드를 반환한다."""
    return run_cli(argv, handlers=_facade_handlers())


__all__ = [
    "COMMENT_PREFIX",
    "CONFIG_NAME",
    "DATE_FIELDS",
    "DATE_RE",
    "DEFAULT_EXCLUDE",
    "DEFAULT_INCLUDE",
    "ENCODING_RE",
    "FIELD_ORDER",
    "HOOKS",
    "KEY_RE",
    "LICENSE_REF_RE",
    "LICENSE_SIGNATURES",
    "LIST_FIELDS",
    "NOTES_DIVIDER",
    "OPTIONAL",
    "REQUIRED",
    "RULES",
    "SECTION_EXEMPT",
    "SECTION_SKELETON",
    "SECTION_TAGS",
    "SHEBANGS",
    "SPDX_EXCEPTIONS",
    "SPDX_IDS",
    "SPDX_KEY",
    "SPDX_LINE_RE",
    "SPDX_TOKEN_RE",
    "STATUSES",
    "ConfigError",
    "Finding",
    "Header",
    "HeaderBlock",
    "LintContext",
    "Target",
    "Workspace",
    "__version__",
    "body_of",
    "build_parser",
    "derive_fields",
    "extract_header",
    "git",
    "git_authors",
    "git_created_date",
    "git_last_date",
    "git_user",
    "glob_re",
    "handle_fix_command",
    "handle_hook_command",
    "handle_init_command",
    "handle_lint_command",
    "handle_new_command",
    "handle_status_command",
    "header_opened",
    "header_start",
    "insert_header",
    "leading_comment",
    "lint_text",
    "main",
    "parse_date",
    "parse_frontmatter",
    "prefix_for",
    "render_header",
    "render_scalar",
    "render_value",
    "repo_license",
    "repo_root",
    "rule_date_order",
    "rule_dates",
    "rule_duplicate_keys",
    "rule_fresh",
    "rule_license",
    "rule_lifecycle",
    "rule_markers",
    "rule_required",
    "rule_sections",
    "rule_status",
    "rule_types",
    "rule_unknown",
    "rule_upstream",
    "section_tags",
    "set_field",
    "since_targets",
    "spdx_ids",
    "staged_paths",
    "staged_targets",
    "stamp_like",
    "strip_yaml_comment",
    "today",
    "valid_spdx",
    "walk_targets",
]
__all__.extend(sorted(_LEGACY_COMMAND_HANDLERS))

if __name__ == "__main__":
    sys.exit(main())  # ---- 5


# ======== 노트 ========
# 1 심볼릭 링크 · importlib 부트스트랩
#   설명: ~/githubs/bin/source-header 상대 심링크 실행이나 테스트의 spec_from_file_location 직접 로드 시에도 source_header_core 패키지를 확실히 찾도록 실제 파일 디렉터리를 sys.path에 추가한다.
#   관련: Martin Fowler(리팩터링 2판 — Strangler Fig), Michael Feathers(레거시코드활용전략), test_source_header.py::TestSymlinkInvocation, TASK-2
#   개념: Strangler Facade
# 2 ReDoS 안전 SPDX_LINE_RE 하위 호환 재수출
#   설명: 기존 `(.+?)['\"]?\s*(\*/|-->)?\s*$` 정규식의 O(N^3) 백트래킹을 제거하기 위해 토큰·공백 문자 집합을 분리해 50KB 적대적 입력에서도 O(N)으로 동작하도록 재작성했다.
#   관련: CWE-1333, Tom Long(굳코드 배드코드), test_round2_regressions.py, test_round5_security_regressions.py
#   개념: 선형 시간 정규식
# 3 derive_fields 단일 위임 + mock.patch 봉합점(Seam)
#   설명: MetadataDeriver 로직을 중복하지 않고 _FacadeVcs/_FacadeClock 프록시를 통해 단일 위임함으로써 sh.git_*/sh.today/sh.repo_license/sh.derive_fields 패치가 모두 일관되게 동작한다.
#   관련: Michael Feathers(레거시코드활용전략), Martin Fowler(리팩터링 2판), test_properties_and_regressions.py::TestRegressions::test_regression_empty_user_env_fallback, test_round2_regressions.py::TestRound2FacadeAndSeams::test_r2_d1_init_command_honors_patched_today_and_derive_fields
#   개념: Seam 패턴
# 4 cmd_hook 자정 일관성 + mock.patch 양립
#   설명: 정상 실행에서는 단일 FrozenSystemClock을 fix와 lint에 공유해 자정 경계 거짓 B8 오류를 막고, 테스트가 cmd_fix/cmd_lint를 패치한 경우에만 패치된 콜백을 호출한다.
#   관련: Vladimir Khorikov(유닛 테스팅 단위 테스트 — Clock 주입), Michael Feathers(레거시코드활용전략 — Seam), test_source_header.py::TestHookPreCommit::test_fix_exit_code_is_passed_through, test_concurrency_toctou.py::TestConcurrencyAndToctou::test_ct4_midnight_rollover_clock_consistency_in_hook
#   개념: Clock Port & Seam
# 5 종료 코드가 곧 결과
#   설명: 0이면 통과, 1이면 규칙·실행 오류, 2면 사용법·설정·권한·경로 오류, 130이면 SIGINT 중단이다. pre-commit 훅이 이 값으로 커밋을 제어한다.
#   관련: POSIX.1-2024, https://clig.dev/, source_header_core/cli.py, test_cli_contract.py::TestCrossRepoCliContract, test_round1_regressions.py::TestRound1AuditRegressions
#   개념: 횡단 CLI 계약
