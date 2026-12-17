# ---
# title: source_header_core/services
# description: lint · init · fix · status · new · hook 유스케이스 서비스 계층(순수 포트 기반, OS 직접 호출 0건)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-17'
# ---
# [왜] 기존 서비스 계층이 FileSystemPort·EnvironmentPort를 우회해 Path.exists/is_symlink/is_file/resolve와
#   os.environ을 직접 호출하고, 구체 rules 배럴에 의존해 SDP 역전과 영어 stderr 결합·알고리즘 중복을 유발했다
#   (Tom Hombergs, 만들면서 배우는 클린 아키텍처; Robert C. Martin, 클린 소프트웨어 DIP/SDP;
#   Neal Ford, 소프트웨어 아키텍처 The Hard Parts). 모든 인프라 접근을 주입 포트와 DocumentLinter 추상으로 통일했다.
# [동작] 입력: 순수 요청 DTO(LintRequest 등) + VcsPort · FileSystemPort · ClockPort · EnvironmentPort · DocumentLinter →
#   처리: 지연 스트리밍 파일 처리, 원자적 바이트 패치·롤백, 단일 실행 고정 시계, 타입 VcsErrorKind 분기,
#   공용 is_body_unchanged/is_date_on_day 최신성 판정, StatusRow 표 정렬 → 출력: ExitCode 및 정화된 텍스트 출력.
# [확인] test_source_header.py · test_properties_and_regressions.py · test_advanced_quality.py(E-03/E-04) ·
#   test_fault_injection.py(FI-5) · test_concurrency_toctou.py(CT-1~CT-4) · test_round1_codec_and_staged.py ·
#   test_round2_regressions.py(인메모리 FakeFS/FakeVCS 전수 실행) · test_round4_git_and_services.py ·
#   test_round5_security_regressions.py(new 경로 경계·.git 차단) · test_architectural_fitness.py(계층 순수성 · SDP 무역전)로 검증한다.
# [한계] stdout/stderr 출력은 주입 가능한 텍스트 스트림으로 받으며 기본값은 sys.stdout/sys.stderr다.
"""lint · init · fix · status · new · hook 유스케이스 서비스 계층(순수 포트 기반)."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from types import MappingProxyType
from typing import TextIO

from source_header_core.codec import (
    comment_prefix_for,
    decode_document,
    extract_header,
    find_unclosed_header_line,
    insert_header_bytes,
    is_body_unchanged,
    render_header,
    replace_header_field_bytes,
)
from source_header_core.model import (
    CONFIG_NAME,
    MAX_FILE_BYTES,
    OVERSIZED_HEAD_BYTES,
    SECTION_EXEMPT,
    SECTION_SKELETON,
    SECTION_TAGS,
    SHEBANGS,
    ConcurrentModificationError,
    DocumentSnapshot,
    DocumentStatus,
    EncodingCorruptionError,
    ExitCode,
    FileSystemError,
    Finding,
    LintOptions,
    Severity,
    StatusRow,
    TargetPath,
    display_width,
    is_date_on_day,
    pad_display_width,
    sanitize_terminal_text,
    sha256_bytes,
)
from source_header_core.pipe_io import (
    format_lint_json,
    format_status_json,
    format_status_ndjson,
    format_status_ndjson_record,
)
from source_header_core.ports import (
    ClockPort,
    DocumentLinter,
    EnvironmentPort,
    FileSystemPort,
    StagedEntry,
    VcsErrorKind,
    VcsPort,
)
from source_header_core.workspace import (
    WorkspaceConfig,
    detect_repo_license,
    discover_target_paths,
    load_config_file,
    read_third_party_notices,
    validate_repo_write_target,
)


@dataclass(frozen=True)
class LintRequest:
    """lint 유스케이스 실행 입력 DTO."""

    paths: tuple[str, ...] = ()
    staged: bool = False
    since: str | None = None
    strict: bool = False
    output_format: str = "text"


@dataclass(frozen=True)
class InitRequest:
    """init 유스케이스 실행 입력 DTO."""

    paths: tuple[str, ...] = ()
    license_override: str | None = None


@dataclass(frozen=True)
class FixRequest:
    """fix 유스케이스 실행 입력 DTO."""

    staged: bool = False


@dataclass(frozen=True)
class StatusRequest:
    """status 유스케이스 실행 입력 DTO."""

    paths: tuple[str, ...] = ()
    status_filter: str | None = None
    task_filter: str | None = None
    output_format: str = "text"


@dataclass(frozen=True)
class NewFileRequest:
    """new 유스케이스 실행 입력 DTO."""

    path: str
    title: str
    task: str | None = None
    description: str | None = None
    license_override: str | None = None


@dataclass(frozen=True)
class ServiceDependencies:
    """서비스 조율에 필요한 Driven Port와 출력 스트림·린트 엔진 추상을 묶은 매개변수 객체(리팩터링 2판)."""

    vcs: VcsPort
    filesystem: FileSystemPort
    clock: ClockPort
    stdout: TextIO = field(default_factory=lambda: sys.stdout)
    stderr: TextIO = field(default_factory=lambda: sys.stderr)
    environ: EnvironmentPort = field(default_factory=lambda: MappingProxyType({}))
    linter: DocumentLinter | None = None
    repo_license_resolver: Callable[[Path], str | None] | None = None


def _emit(stream: TextIO, message: str) -> None:
    print(sanitize_terminal_text(message), file=stream)


def _emit_walk_diagnostics(errors: list[str], warnings: list[str], stderr: TextIO) -> None:
    for warning_message in warnings:
        _emit(stderr, f"source-header: warning: {warning_message}")
    for error_message in errors:
        _emit(stderr, f"source-header: {error_message}")


def _resolve_repo_license(dependencies: ServiceDependencies, repo_root: Path) -> str | None:
    if dependencies.repo_license_resolver is not None:
        return dependencies.repo_license_resolver(repo_root)
    return detect_repo_license(repo_root, dependencies.filesystem)


def _resolve_linter(dependencies: ServiceDependencies, override: DocumentLinter | None) -> DocumentLinter:
    if override is not None:
        return override
    if dependencies.linter is not None:
        return dependencies.linter
    from source_header_core.rules.engine import RuleEngine

    return RuleEngine()


def _fetch_staged_entries(
    vcs: VcsPort,
    workspace: WorkspaceConfig,
    stderr: TextIO,
) -> tuple[int, tuple[StagedEntry, ...]]:
    """Lint --staged와 fix --staged가 공유하는 스테이징 목록 조회(타입 VcsErrorKind 분기, clig.dev)."""
    staged_diff = vcs.staged_entries(workspace.root)
    if staged_diff.ok:
        return int(ExitCode.OK), staged_diff.entries
    git_result = staged_diff.git_result
    if git_result.error_kind is VcsErrorKind.NOT_A_GIT_REPO:
        _emit(stderr, "source-header: --staged requires a git repository")
        return int(ExitCode.USAGE_OR_CONFIG_ERROR), ()
    detail = git_result.stderr_text.strip()
    first_line = detail.splitlines()[0] if detail else f"exit {git_result.returncode}"
    _emit(stderr, f"source-header: git diff --cached failed: {first_line}")
    return int(ExitCode.USAGE_OR_CONFIG_ERROR), ()


def format_status_table(rows: Sequence[StatusRow]) -> str:
    """UAX #11 전각·조합문자 표시 폭과 터미널 제어문자 정화를 반영해 STATUS·FILE·TASK·UPDATED 표를 정렬한다(E-25/CWE-117)."""
    header_row = StatusRow(status="STATUS", display_path="FILE", task="TASK", updated_date="UPDATED")
    safe_rows = tuple(
        StatusRow(
            status=sanitize_terminal_text(row.status),
            display_path=sanitize_terminal_text(row.display_path),
            task=sanitize_terminal_text(row.task),
            updated_date=sanitize_terminal_text(row.updated_date),
        )
        for row in rows
    )
    table_rows = (header_row, *safe_rows)
    status_width = max(display_width(row.status) for row in table_rows)
    path_width = max(display_width(row.display_path) for row in table_rows)
    task_width = max(display_width(row.task) for row in table_rows)
    formatted_lines = [
        "  ".join(
            (
                pad_display_width(row.status, status_width),
                pad_display_width(row.display_path, path_width),
                pad_display_width(row.task, task_width),
                row.updated_date,
            )
        )
        for row in table_rows
    ]
    return "\n".join(formatted_lines)


class MetadataDeriver:
    """Git 이력과 LICENSE에서 새 헤더 필드를 유도한다(단일 고정 시계·주입 환경 포트 사용, E-17)."""

    def __init__(self, dependencies: ServiceDependencies) -> None:
        """헤더 메타데이터 유도에 필요한 포트 의존성을 저장한다."""
        self._dependencies = dependencies

    def derive(
        self,
        workspace: WorkspaceConfig,
        repo_relative_path: str,
        license_override: str | None,
    ) -> dict[str, object]:
        """Git 이력·사용자·저장소 LICENSE에서 기본 헤더 필드 사전을 유도한다."""
        today_iso = self._dependencies.clock.today_iso()
        created = self._dependencies.vcs.created_date(workspace.root, repo_relative_path) or today_iso
        updated = self._dependencies.vcs.last_modified_date(workspace.root, repo_relative_path) or today_iso
        authors = self._dependencies.vcs.file_authors(workspace.root, repo_relative_path)
        if not authors:
            fallback_user = (
                self._dependencies.vcs.resolve_user(workspace.root)
                or self._dependencies.environ.get("USER")
                or "unknown"
            )
            authors = [fallback_user]
        resolved_license = (
            license_override
            if license_override is not None
            else (_resolve_repo_license(self._dependencies, workspace.root) or "NOASSERTION")
        )
        return {
            "title": PurePath(repo_relative_path).stem,
            "description": "",
            "authors": authors,
            "license": resolved_license,
            "status": DocumentStatus.DRAFT.value,
            "created_date": created,
            "updated_date": max(created, updated),
        }


class LintService:
    """단일 파일 지연 스트리밍으로 헤더 규칙을 검사한다(E-14/E-17)."""

    def __init__(self, dependencies: ServiceDependencies, engine: DocumentLinter | None = None) -> None:
        """포트 의존성과 문서 린트 엔진을 바인딩한다."""
        self._dependencies = dependencies
        self._engine = _resolve_linter(dependencies, engine)

    def _read_for_lint(self, target_path: TargetPath) -> tuple[str, bool]:
        file_bytes_size = self._dependencies.filesystem.file_size(target_path.filesystem_path)
        if file_bytes_size > MAX_FILE_BYTES:
            _emit(
                self._dependencies.stderr,
                f"source-header: {target_path.display_path}: exceeds {MAX_FILE_BYTES} bytes; body scan skipped",
            )
            head_bytes = self._dependencies.filesystem.read_head_bytes(
                target_path.filesystem_path, OVERSIZED_HEAD_BYTES
            )
            return decode_document(head_bytes).text, True
        raw_bytes = self._dependencies.filesystem.read_bytes(target_path.filesystem_path)
        return decode_document(raw_bytes).text, False

    def _lint_staged(
        self,
        workspace: WorkspaceConfig,
        options: LintOptions,
        notices_text: str,
    ) -> tuple[int, list[Finding]]:
        fetch_status, staged_entries = _fetch_staged_entries(
            self._dependencies.vcs, workspace, self._dependencies.stderr
        )
        if fetch_status != int(ExitCode.OK):
            return fetch_status, []
        findings: list[Finding] = []
        has_read_error = False
        for entry in staged_entries:
            if not workspace.is_target_selected(entry.repo_relative_path):
                continue
            display_path = workspace.to_display_path(entry.repo_relative_path)
            index_result = self._dependencies.vcs.read_index_bytes(workspace.root, entry.repo_relative_path)
            if not index_result.ok:
                detail = index_result.stderr_text.strip()
                suffix = f": {detail.splitlines()[0]}" if detail else ""
                _emit(self._dependencies.stderr, f"source-header: {display_path}: cannot read staged content{suffix}")
                has_read_error = True
                continue
            head_result = self._dependencies.vcs.read_head_bytes(workspace.root, entry.repo_relative_path)
            head_text = decode_document(head_result.stdout_bytes).text if head_result.ok else None
            snapshot = DocumentSnapshot(
                display_path=display_path,
                repo_root=workspace.root,
                text=decode_document(index_result.stdout_bytes).text,
                head_text=head_text,
                notices_text=notices_text,
            )
            findings.extend(self._engine.lint_document(snapshot, options))
        return (int(ExitCode.ERROR) if has_read_error else int(ExitCode.OK)), findings

    def _lint_since(
        self,
        workspace: WorkspaceConfig,
        ref: str,
        options: LintOptions,
        notices_text: str,
    ) -> tuple[int, list[Finding]]:
        if not ref.strip():
            _emit(self._dependencies.stderr, f"source-header: unknown ref '{ref}'")
            return int(ExitCode.USAGE_OR_CONFIG_ERROR), []
        since_diff = self._dependencies.vcs.since_entries(workspace.root, ref)
        if not since_diff.ok:
            if since_diff.git_result.error_kind is VcsErrorKind.NOT_A_GIT_REPO:
                _emit(self._dependencies.stderr, "source-header: --since requires a git repository")
            else:
                _emit(self._dependencies.stderr, f"source-header: unknown ref '{ref}'")
            return int(ExitCode.USAGE_OR_CONFIG_ERROR), []
        findings: list[Finding] = []
        for entry in since_diff.entries:
            if not workspace.is_target_selected(entry.repo_relative_path):
                continue
            file_path = workspace.root / entry.repo_relative_path
            if self._dependencies.filesystem.is_symlink(file_path) or not self._dependencies.filesystem.is_regular_file(
                file_path
            ):
                continue
            target_path = TargetPath(
                entry.repo_relative_path, workspace.to_display_path(entry.repo_relative_path), file_path
            )
            text, oversized = self._read_for_lint(target_path)
            snapshot = DocumentSnapshot(
                display_path=target_path.display_path,
                repo_root=workspace.root,
                text=text,
                notices_text=notices_text,
                oversized=oversized,
            )
            findings.extend(self._engine.lint_document(snapshot, options))
        return int(ExitCode.OK), findings

    def _lint_paths(
        self,
        workspace: WorkspaceConfig,
        raw_paths: tuple[str, ...],
        options: LintOptions,
        notices_text: str,
    ) -> tuple[int, list[Finding]]:
        walk_outcome = discover_target_paths(list(raw_paths) or ["."], workspace, self._dependencies.filesystem)
        _emit_walk_diagnostics(walk_outcome.errors, walk_outcome.warnings, self._dependencies.stderr)
        if walk_outcome.errors:
            return int(ExitCode.USAGE_OR_CONFIG_ERROR), []
        findings: list[Finding] = []
        for target_path in walk_outcome.target_paths:
            text, oversized = self._read_for_lint(target_path)
            snapshot = DocumentSnapshot(
                display_path=target_path.display_path,
                repo_root=workspace.root,
                text=text,
                notices_text=notices_text,
                oversized=oversized,
            )
            findings.extend(self._engine.lint_document(snapshot, options))
        return int(ExitCode.OK), findings

    def run(self, request: LintRequest, cwd: Path) -> int:
        """지정 경로·스테이징·리비전 범위에 대해 헤더 린트를 실행하고 종료 코드를 반환한다."""
        workspace = WorkspaceConfig.from_ports(cwd, self._dependencies.vcs, self._dependencies.filesystem)
        default_license = _resolve_repo_license(self._dependencies, workspace.root)
        notices_text = read_third_party_notices(workspace.root, self._dependencies.filesystem)
        options = LintOptions(
            strict=request.strict,
            default_license=default_license,
            staged=request.staged,
            run_date=self._dependencies.clock.today_iso(),
        )
        if request.staged:
            status_code, findings = self._lint_staged(workspace, options, notices_text)
        elif request.since is not None:
            status_code, findings = self._lint_since(workspace, request.since, options, notices_text)
        else:
            status_code, findings = self._lint_paths(workspace, request.paths, options, notices_text)
        if status_code == int(ExitCode.USAGE_OR_CONFIG_ERROR):
            return status_code
        has_error = status_code != int(ExitCode.OK) or any(finding.level is Severity.ERROR for finding in findings)
        if request.output_format == "json":
            print(format_lint_json(findings, strict=request.strict, failed=has_error), file=self._dependencies.stdout)
        else:
            for finding in findings:
                _emit(self._dependencies.stdout, finding.format())
        if status_code != int(ExitCode.OK):
            return status_code
        return int(ExitCode.ERROR) if has_error else int(ExitCode.OK)


class InitService:
    """헤더가 없는 파일에 바이트 무손실·원자적 치환으로 유도 헤더를 삽입한다(E-01/E-02/E-05/E-14)."""

    def __init__(self, dependencies: ServiceDependencies, deriver: MetadataDeriver | None = None) -> None:
        """포트 의존성과 메타데이터 유도기를 바인딩한다."""
        self._dependencies = dependencies
        self._deriver = deriver or MetadataDeriver(dependencies)

    def _init_single_target(
        self,
        workspace: WorkspaceConfig,
        target_path: TargetPath,
        license_override: str | None,
    ) -> int:
        if self._dependencies.filesystem.file_size(target_path.filesystem_path) > MAX_FILE_BYTES:
            _emit(
                self._dependencies.stderr,
                f"source-header: {target_path.display_path}: exceeds size limit; skipped",
            )
            return int(ExitCode.ERROR)
        raw_bytes = self._dependencies.filesystem.read_bytes(target_path.filesystem_path)
        before_sha256 = sha256_bytes(raw_bytes)
        decoded = decode_document(raw_bytes)
        if extract_header(decoded.text, target_path.repo_relative_path) is not None:
            return int(ExitCode.OK)
        if find_unclosed_header_line(decoded.text, target_path.repo_relative_path) is not None:
            _emit(
                self._dependencies.stderr,
                f"source-header: {target_path.display_path}: header block is not closed; skipped",
            )
            return int(ExitCode.ERROR)
        fields = self._deriver.derive(workspace, target_path.repo_relative_path, license_override)
        try:
            updated_bytes = insert_header_bytes(raw_bytes, target_path.repo_relative_path, fields)
            self._dependencies.filesystem.atomic_write_bytes(
                target_path.filesystem_path,
                updated_bytes,
                expected_sha256=before_sha256,
            )
        except (EncodingCorruptionError, ConcurrentModificationError) as write_error:
            _emit(self._dependencies.stderr, f"source-header: {target_path.display_path}: {write_error}")
            return int(ExitCode.ERROR)
        _emit(self._dependencies.stdout, f"{target_path.display_path}: header added")
        return int(ExitCode.OK)

    def run(self, request: InitRequest, cwd: Path) -> int:
        """헤더가 없는 대상 파일에 유도 헤더를 멱등하게 삽입하고 종료 코드를 반환한다."""
        if request.license_override is not None and not request.license_override.strip():
            _emit(self._dependencies.stderr, "source-header: --license must not be empty")
            return int(ExitCode.USAGE_OR_CONFIG_ERROR)
        workspace = WorkspaceConfig.from_ports(cwd, self._dependencies.vcs, self._dependencies.filesystem)
        walk_outcome = discover_target_paths(list(request.paths) or ["."], workspace, self._dependencies.filesystem)
        _emit_walk_diagnostics(walk_outcome.errors, walk_outcome.warnings, self._dependencies.stderr)
        if walk_outcome.errors:
            return int(ExitCode.USAGE_OR_CONFIG_ERROR)
        exit_status = int(ExitCode.OK)
        for target_path in walk_outcome.target_paths:
            item_status = self._init_single_target(workspace, target_path, request.license_override)
            if item_status != int(ExitCode.OK):
                exit_status = item_status
        return exit_status


class FixService:
    """스테이징 파일의 updated_date를 Fail-Closed·원자적으로 갱신하고 재스테이징한다(E-01~E-05/E-10/E-17)."""

    def __init__(self, dependencies: ServiceDependencies) -> None:
        """스테이징 헤더 갱신에 필요한 포트 의존성을 바인딩한다."""
        self._dependencies = dependencies

    def _rollback_worktree(
        self,
        workspace: WorkspaceConfig,
        entry: StagedEntry,
        original_bytes: bytes,
        patched_bytes: bytes,
    ) -> None:
        current_index = self._dependencies.vcs.read_index_bytes(workspace.root, entry.repo_relative_path)
        if current_index.ok and current_index.stdout_bytes == patched_bytes:
            return
        worktree_path = workspace.root / entry.repo_relative_path
        try:
            self._dependencies.filesystem.atomic_write_bytes(
                worktree_path,
                original_bytes,
                expected_sha256=sha256_bytes(patched_bytes),
            )
        except (FileSystemError, ConcurrentModificationError):
            return
        post_index = self._dependencies.vcs.read_index_bytes(workspace.root, entry.repo_relative_path)
        if post_index.ok and post_index.stdout_bytes == patched_bytes:
            with suppress(FileSystemError, ConcurrentModificationError):
                self._dependencies.filesystem.atomic_write_bytes(
                    worktree_path,
                    patched_bytes,
                    expected_sha256=sha256_bytes(original_bytes),
                )

    def _check_clean_worktree(
        self,
        workspace: WorkspaceConfig,
        entry: StagedEntry,
        staged_bytes: bytes,
    ) -> tuple[bool, str | None]:
        display_path = workspace.to_display_path(entry.repo_relative_path)
        diff_result = self._dependencies.vcs.diff_worktree_vs_index(workspace.root, entry.repo_relative_path)
        if not diff_result.ok:
            _emit(
                self._dependencies.stderr,
                f"source-header: {display_path}: git diff failed (fail-closed): {diff_result.stderr_text.strip()}",
            )
            return False, None  # ---- 1
        if diff_result.stdout_bytes.strip():
            finding = Finding(
                display_path,
                1,
                Severity.ERROR,
                "B9",
                "partially staged; stage or stash the rest, then run fix again",
            )
            _emit(self._dependencies.stdout, finding.format())
            return False, None
        worktree_path = workspace.root / entry.repo_relative_path
        validated = validate_repo_write_target(str(worktree_path), workspace, self._dependencies.filesystem)
        if validated.target_path is None:
            _emit(self._dependencies.stderr, f"source-header: {display_path}: {validated.error_message}")
            return False, None
        if self._dependencies.filesystem.is_symlink(validated.target_path):
            _emit(self._dependencies.stderr, f"source-header: {display_path}: refusing to overwrite symbolic link")
            return False, None
        worktree_bytes = self._dependencies.filesystem.read_bytes(validated.target_path)
        if worktree_bytes != staged_bytes:
            finding = Finding(
                display_path,
                1,
                Severity.ERROR,
                "B9",
                "partially staged; stage or stash the rest, then run fix again",
            )
            _emit(self._dependencies.stdout, finding.format())
            return False, None
        return True, sha256_bytes(worktree_bytes)

    def _fix_single_entry(self, workspace: WorkspaceConfig, entry: StagedEntry) -> bool:
        display_path = workspace.to_display_path(entry.repo_relative_path)
        index_result = self._dependencies.vcs.read_index_bytes(workspace.root, entry.repo_relative_path)
        if not index_result.ok:
            _emit(self._dependencies.stderr, f"source-header: {display_path}: cannot read staged content")
            return False
        staged_bytes = index_result.stdout_bytes
        staged_document = decode_document(staged_bytes)
        header = extract_header(staged_document.text, entry.repo_relative_path)
        if header is None:
            return True
        is_clean, worktree_sha256 = self._check_clean_worktree(workspace, entry, staged_bytes)
        if not is_clean:
            return False
        head_result = self._dependencies.vcs.read_head_bytes(workspace.root, entry.repo_relative_path)
        head_text = decode_document(head_result.stdout_bytes).text if head_result.ok else None
        if is_body_unchanged(head_text, staged_document.text, entry.repo_relative_path):
            return True
        previous_updated_date = header.fields.get("updated_date")
        if is_date_on_day(previous_updated_date, self._dependencies.clock.today_iso()):
            return True
        return self._apply_and_restage(workspace, entry, staged_bytes, worktree_sha256, previous_updated_date)

    def _apply_and_restage(
        self,
        workspace: WorkspaceConfig,
        entry: StagedEntry,
        staged_bytes: bytes,
        worktree_sha256: str | None,
        previous_updated_date: object,
    ) -> bool:
        display_path = workspace.to_display_path(entry.repo_relative_path)
        worktree_path = workspace.root / entry.repo_relative_path
        new_updated_date = self._dependencies.clock.timestamp_like(previous_updated_date)
        try:
            patched_bytes = replace_header_field_bytes(
                staged_bytes, entry.repo_relative_path, "updated_date", new_updated_date
            )
            self._dependencies.filesystem.atomic_write_bytes(
                worktree_path,
                patched_bytes,
                expected_sha256=worktree_sha256,
            )
        except (EncodingCorruptionError, ConcurrentModificationError) as write_error:
            _emit(self._dependencies.stderr, f"source-header: {display_path}: {write_error}")
            return False
        add_result = self._dependencies.vcs.stage_file(workspace.root, entry.repo_relative_path)
        if not add_result.ok:
            self._rollback_worktree(workspace, entry, staged_bytes, patched_bytes)
            _emit(
                self._dependencies.stderr,
                f"source-header: {display_path}: git add failed: {add_result.stderr_text.strip()}",
            )
            return False  # ---- 2
        _emit(
            self._dependencies.stdout,
            f"{display_path}: updated_date {previous_updated_date} -> {new_updated_date}",
        )
        return True

    def run(self, request: FixRequest, cwd: Path) -> int:
        """스테이징된 대상 파일의 updated_date를 갱신하고 재스테이징한다."""
        if not request.staged:
            _emit(self._dependencies.stderr, "source-header: fix needs --staged")
            return int(ExitCode.USAGE_OR_CONFIG_ERROR)
        workspace = WorkspaceConfig.from_ports(cwd, self._dependencies.vcs, self._dependencies.filesystem)
        fetch_status, staged_entries = _fetch_staged_entries(
            self._dependencies.vcs, workspace, self._dependencies.stderr
        )
        if fetch_status != int(ExitCode.OK):
            return fetch_status
        exit_status = int(ExitCode.OK)
        for entry in staged_entries:
            if not workspace.is_target_selected(entry.repo_relative_path):
                continue
            if not self._fix_single_entry(workspace, entry):
                exit_status = int(ExitCode.ERROR)
        return exit_status


class StatusService:
    """헤더를 지연 스트리밍으로 모아 표시 폭 보정 표를 출력한다(E-14/E-25)."""

    def __init__(self, dependencies: ServiceDependencies) -> None:
        """상태 표 조회에 필요한 포트 의존성을 바인딩한다."""
        self._dependencies = dependencies

    def _emit_status_rows(self, rows: Sequence[StatusRow], output_format: str) -> None:
        if output_format == "json":
            print(format_status_json(rows), file=self._dependencies.stdout)
            return
        if output_format == "ndjson":
            rendered_ndjson = format_status_ndjson(rows)
            if rendered_ndjson:
                print(rendered_ndjson, file=self._dependencies.stdout)
            return
        _emit(self._dependencies.stdout, format_status_table(rows))

    def _build_status_row(self, target_path: TargetPath, request: StatusRequest) -> StatusRow | None:
        head_bytes = self._dependencies.filesystem.read_head_bytes(
            target_path.filesystem_path, OVERSIZED_HEAD_BYTES
        )
        header = extract_header(decode_document(head_bytes).text, target_path.repo_relative_path)
        if header is None:
            return None
        fields = header.fields
        status_text = str(fields.get("status") or "-")
        task_text = str(fields.get("task") or "-")
        if request.status_filter is not None and status_text != request.status_filter:
            return None
        if request.task_filter is not None and task_text.upper() != request.task_filter.upper():
            return None
        return StatusRow(
            status=status_text,
            display_path=target_path.display_path,
            task=task_text,
            updated_date=str(fields.get("updated_date") or "-"),
        )

    def run(self, request: StatusRequest, cwd: Path) -> int:
        """대상 파일의 헤더 상태를 수집해 필터링된 표 또는 스트리밍 NDJSON으로 출력한다."""
        workspace = WorkspaceConfig.from_ports(cwd, self._dependencies.vcs, self._dependencies.filesystem)
        walk_outcome = discover_target_paths(list(request.paths) or ["."], workspace, self._dependencies.filesystem)
        _emit_walk_diagnostics(walk_outcome.errors, walk_outcome.warnings, self._dependencies.stderr)
        if walk_outcome.errors:
            return int(ExitCode.USAGE_OR_CONFIG_ERROR)
        stream_ndjson = request.output_format == "ndjson"
        rows: list[StatusRow] = []
        for target_path in sorted(walk_outcome.target_paths, key=lambda entry: entry.display_path):
            row = self._build_status_row(target_path, request)
            if row is None:
                continue
            if stream_ndjson:
                print(format_status_ndjson_record(row), file=self._dependencies.stdout, flush=True)
            else:
                rows.append(row)
        if not stream_ndjson:
            self._emit_status_rows(rows, request.output_format)
        return int(ExitCode.OK)


class NewFileService:
    """O_CREAT|O_EXCL|O_NOFOLLOW 배타 생성으로 헤더와 4절 뼈대가 들어간 새 파일을 만든다(E-05/CT-3)."""

    def __init__(self, dependencies: ServiceDependencies, deriver: MetadataDeriver | None = None) -> None:
        """포트 의존성과 메타데이터 유도기를 바인딩한다."""
        self._dependencies = dependencies
        self._deriver = deriver or MetadataDeriver(dependencies)

    def _render_new_file_content(
        self,
        workspace: WorkspaceConfig,
        file_path: Path,
        repo_relative_path: str,
        comment_prefix: str,
        request: NewFileRequest,
    ) -> bytes:
        fields = self._deriver.derive(workspace, repo_relative_path, request.license_override)
        fields.update(title=request.title, description=request.description or "")
        if request.task:
            fields["task"] = request.task
        suffix = file_path.suffix.lower()
        shebang = SHEBANGS.get(suffix)
        rendered = (shebang + "\n" if shebang else "") + render_header(fields, comment_prefix)
        if comment_prefix and suffix not in SECTION_EXEMPT:
            rendered += "".join(f"{comment_prefix} [{tag}] {SECTION_SKELETON[tag]}\n" for tag in SECTION_TAGS)
        return rendered.encode("utf-8")

    def run(self, request: NewFileRequest, cwd: Path) -> int:
        """헤더와 4절 뼈대가 채워진 새 파일을 저장소 경계 내부에서 배타 생성하고 종료 코드를 반환한다(CWE-22/CWE-59)."""
        if request.license_override is not None and not request.license_override.strip():
            _emit(self._dependencies.stderr, "source-header: --license must not be empty")
            return int(ExitCode.USAGE_OR_CONFIG_ERROR)
        workspace = WorkspaceConfig.from_ports(cwd, self._dependencies.vcs, self._dependencies.filesystem)
        validated = validate_repo_write_target(request.path, workspace, self._dependencies.filesystem)  # ---- 3
        if validated.target_path is None or validated.repo_relative_path is None:
            _emit(self._dependencies.stderr, f"source-header: {validated.error_message}")
            return int(ExitCode.USAGE_OR_CONFIG_ERROR)
        file_path = validated.target_path
        comment_prefix = comment_prefix_for(file_path)
        if comment_prefix is None:
            _emit(self._dependencies.stderr, f"source-header: {request.path}: no comment syntax for this file type")
            return int(ExitCode.USAGE_OR_CONFIG_ERROR)
        if self._dependencies.filesystem.exists(file_path) or self._dependencies.filesystem.is_symlink(file_path):
            _emit(self._dependencies.stderr, f"source-header: {request.path}: already exists")
            return int(ExitCode.ERROR)
        content_bytes = self._render_new_file_content(
            workspace, file_path, validated.repo_relative_path, comment_prefix, request
        )
        try:
            self._dependencies.filesystem.exclusive_create_bytes(file_path, content_bytes)
        except FileExistsError:
            _emit(self._dependencies.stderr, f"source-header: {request.path}: already exists")
            return int(ExitCode.ERROR)
        _emit(self._dependencies.stdout, f"{request.path}: created")
        return int(ExitCode.OK)


class HookService:
    """Git pre-commit 훅 진입점: opt-in 확인, 설정 검증, 단일 고정 시계로 fix -> lint 순차 실행(E-12/E-17)."""

    def __init__(self, dependencies: ServiceDependencies) -> None:
        """훅 실행에 필요한 포트 의존성을 바인딩한다."""
        self._dependencies = dependencies

    def run_pre_commit(
        self,
        cwd: Path,
        fix_callback: Callable[[], int] | None = None,
        lint_callback: Callable[[], int] | None = None,
    ) -> int:
        """저장소 opt-in을 확인한 뒤 fix --staged와 lint --staged를 순차 실행한다."""
        resolved_cwd = self._dependencies.filesystem.resolve_path(cwd)
        repo_root = self._dependencies.filesystem.resolve_path(self._dependencies.vcs.find_repo_root(resolved_cwd))
        config_path = repo_root / CONFIG_NAME
        if not self._dependencies.filesystem.exists(config_path) and not self._dependencies.filesystem.is_symlink(
            config_path
        ):
            return int(ExitCode.OK)
        # 깨진/디렉터리/비UTF-8 설정을 opt-out으로 오인하지 않고 ConfigError(exit 2)로 보고(E-12)
        load_config_file(repo_root, self._dependencies.filesystem)
        fix_code = (
            fix_callback()
            if fix_callback is not None
            else FixService(self._dependencies).run(FixRequest(staged=True), cwd)
        )
        if fix_code != int(ExitCode.OK):
            return fix_code
        return (
            lint_callback()
            if lint_callback is not None
            else LintService(self._dependencies).run(LintRequest(staged=True, strict=False), cwd)
        )


# ======== 노트 ========
# 1 Fail-Closed 부분 스테이징 가드
#   설명: git diff가 비-0으로 실패하면 부분 스테이징이 아닌 것으로 오판하지 않고 즉시 수정 중단(exit 1)해 작업 트리 덮어쓰기를 방지한다.
#   관련: Tom Long(굳코드 배드코드), test_advanced_quality.py::TestAdversarialEdgeCasesE01ToE16::test_e04_git_diff_failure_is_fail_closed
#   개념: Fail-Closed
# 2 git add 실패 시 원자적 롤백 및 오류 전파
#   설명: .git/index.lock 경합 등으로 재스테이징이 실패하면 작업 트리를 원래 staged 바이트로 복원하고 stderr와 exit 1을 반환한다.
#   관련: https://git-scm.com/docs/api-lockfile, test_advanced_quality.py::TestAdversarialEdgeCasesE01ToE16::test_e03_index_lock_causes_fix_error_and_worktree_rollback, test_concurrency_toctou.py::TestConcurrencyAndToctou::test_ct1_parallel_fix_staged_never_corrupts_or_lies
#   개념: 원자성 및 일관성
# 3 new 쓰기 경계 및 .git/심링크 조상 차단
#   설명: source-header new가 ../·절대 경로 탈출, 심링크 조상 경유(O_NOFOLLOW 우회), .git/hooks 직접 생성을 하지 못하도록 validate_repo_write_target으로 사전 차단(exit 2)한다.
#   관련: CWE-22, CWE-59, Tom Long(굳코드 배드코드), test_round4_git_and_services.py::TestRound4ServicesMutationKillers, test_round5_security_regressions.py
#   개념: 경로 경계 격리
