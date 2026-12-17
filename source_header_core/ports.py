# ---
# title: source_header_core/ports
# description: 외부 인프라 의존성 역전(DIP)용 순수 Driven Port 프로토콜 및 타입 결과 DTO 계약
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 ports.py에 POSIX FD/CLI 런타임 코드(os/sys/ColorPolicy/SIGPIPE)가 혼재하고 FileSystemPort에
#   SPDX/THIRD_PARTY_NOTICES 도메인 규약이 끼어 SRP·ISP·DIP(Robert C. Martin, 클린 소프트웨어;
#   Tom Hombergs, 만들면서 배우는 클린 아키텍처)와 Driving/Driven 경계를 침범했다.
#   또한 workspace/services의 경로 검사·환경 변수·규칙 엔진 추상화가 누락되어 가짜 포트 단위 검증과 SDP를 저해했다.
# [동작] 입력: 도메인·서비스 계층 임포트 → 처리: VcsErrorKind·GitResult·StagedEntry·StagedDiffResult·SinceDiffResult·
#   PathKind·PathProbe·DirectoryWalkResult·WalkOutcome DTO와 VcsPort·FileSystemPort·EnvironmentPort·ClockPort·
#   LintRule·DocumentLinter 순수 Protocol 정의 → 출력: OS/I/O 코드 0건인 Layer 1 계약 계층.
# [확인] test_round2_regressions.py(인메모리 FakeFS/FakeVCS 전수 실행) 및
#   test_architectural_fitness.py(FF-05 계층 순수성 · ports.py OS 무의존성 · SDP 무역전)로 검증한다.
# [한계] Layer 1 포트 모듈이므로 stdlib 타입 도구와 model 외 어떤 구현 어댑터나 OS/CLI 런타임도 임포트하지 않는다.
"""외부 인프라 의존성 역전(DIP)용 순수 Driven Port 프로토콜 및 결과 DTO 계약."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Protocol

from source_header_core.model import DocumentSnapshot, Finding, LintOptions, TargetPath


class VcsErrorKind(str, Enum):
    """VCS 실행 실패 원인 분류 열거형(영어 stderr 문자열 결합 제거, Connascence of Meaning)."""

    NONE = "none"
    NOT_A_GIT_REPO = "not_a_git_repo"
    GIT_NOT_FOUND = "git_not_found"
    UNKNOWN_REF = "unknown_ref"
    COMMAND_FAILED = "command_failed"

    def __str__(self) -> str:
        """오류 분류 문자열 값을 반환한다."""
        return self.value


@dataclass(frozen=True)
class GitResult:
    """Git 서브프로세스 단일 실행 결과. None으로 오류를 뭉개지 않고 Fail-Closed 판정을 가능하게 한다(E-03/E-04/E-11)."""

    ok: bool
    returncode: int
    stdout_bytes: bytes
    stderr_bytes: bytes
    error_kind: VcsErrorKind = VcsErrorKind.NONE

    @property
    def stdout_text(self) -> str:
        """원시 표준 출력 바이트를 UTF-8 대체 디코딩한 텍스트로 반환한다."""
        return self.stdout_bytes.decode("utf-8", errors="replace")

    @property
    def stderr_text(self) -> str:
        """원시 표준 오류 바이트를 UTF-8 대체 디코딩한 텍스트로 반환한다."""
        return self.stderr_bytes.decode("utf-8", errors="replace")


@dataclass(frozen=True)
class StagedEntry:
    """Git 인덱스/디프의 파일 항목과 모드(100644/100755 정규 파일만 선별, E-10)."""

    repo_relative_path: str
    mode: str
    status: str


@dataclass(frozen=True)
class StagedDiffResult:
    """git diff --cached 조회 결과 값 객체."""

    git_result: GitResult
    entries: tuple[StagedEntry, ...] = ()

    @property
    def ok(self) -> bool:
        """기반 Git 명령의 성공 여부를 반환한다."""
        return self.git_result.ok


@dataclass(frozen=True)
class SinceDiffResult:
    """git diff <ref> -- 조회 결과 값 객체(None 센티넬 제거)."""

    git_result: GitResult
    entries: tuple[StagedEntry, ...] = ()

    @property
    def ok(self) -> bool:
        """기반 Git 명령의 성공 여부를 반환한다."""
        return self.git_result.ok


class PathKind(str, Enum):
    """파일시스템 경로 분류 열거형(매직 문자열 'file'|'dir'|'error' 제거)."""

    FILE = "file"
    DIRECTORY = "dir"
    SPECIAL = "special"
    MISSING = "missing"
    SYMLINK_LOOP = "symlink_loop"
    ERROR = "error"

    def __str__(self) -> str:
        """경로 분류 문자열 값을 반환한다."""
        return self.value


@dataclass(frozen=True)
class PathProbe:
    """lstat/stat 기반 단일 경로 상태 조회 결과 값 객체(E-09/E-15/FI-6)."""

    kind: PathKind
    is_symlink: bool = False
    error_message: str | None = None


@dataclass(frozen=True)
class DirectoryWalkResult:
    """프루닝 콜백이 적용된 디렉터리 순회 결과 값 객체(E-07/E-09)."""

    file_paths: tuple[Path, ...] = ()
    errors: tuple[str, ...] = ()


@dataclass
class WalkOutcome:
    """Split Phase 1단계 경로 탐색 결과: 경로 목록, 치명 오류(누락·권한·순환·외부경로), 경고."""

    target_paths: list[TargetPath] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class VcsPort(Protocol):
    """Git 버전 관리 시스템 Driven Port."""

    def find_repo_root(self, cwd: Path) -> Path:
        """작업 디렉터리가 속한 Git 저장소 루트 경로를 반환한다."""
        ...

    def staged_entries(self, repo_root: Path) -> StagedDiffResult:
        """인덱스에 스테이징된 정규 파일 목록과 오류 분류를 반환한다."""
        ...

    def since_entries(self, repo_root: Path, ref: str) -> SinceDiffResult:
        """지정 커밋 참조 이후 변경된 정규 파일 목록을 반환한다."""
        ...

    def read_index_bytes(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        """인덱스(:path)에 저장된 원시 바이트 내용을 읽는다."""
        ...

    def read_head_bytes(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        """HEAD 커밋의 동일 경로 원시 바이트 내용을 읽는다."""
        ...

    def diff_worktree_vs_index(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        """작업 트리와 인덱스 사이의 차이 여부를 조회한다."""
        ...

    def stage_file(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        """지정 파일을 Git 인덱스에 다시 스테이징한다."""
        ...

    def created_date(self, repo_root: Path, repo_relative_path: str) -> str | None:
        """파일이 처음 추가된 커밋 날짜(YYYY-MM-DD)를 반환한다."""
        ...

    def last_modified_date(self, repo_root: Path, repo_relative_path: str) -> str | None:
        """파일의 마지막 커밋 날짜(YYYY-MM-DD)를 반환한다."""
        ...

    def resolve_user(self, repo_root: Path) -> str | None:
        """mailmap이 반영된 현재 Git 사용자 이름을 반환한다."""
        ...

    def file_authors(self, repo_root: Path, repo_relative_path: str) -> list[str]:
        """파일 이력의 정규화된 작성자 목록을 오래된 순으로 반환한다."""
        ...


class FileSystemPort(Protocol):
    """순수 파일시스템 메타데이터·탐색·바이트 입출력·원자적 치환 Driven Port(도메인 정책 없음)."""

    def exists(self, path: Path) -> bool:
        """경로 존재 여부를 반환한다."""
        ...

    def is_symlink(self, path: Path) -> bool:
        """경로가 심볼릭 링크인지 반환한다."""
        ...

    def is_regular_file(self, path: Path) -> bool:
        """경로가 일반 정규 파일인지 반환한다."""
        ...

    def is_dir(self, path: Path) -> bool:
        """경로가 디렉터리인지 반환한다."""
        ...

    def resolve_path(self, path: Path) -> Path:
        """경로를 정규화된 절대 경로로 해석한다."""
        ...

    def probe_path(self, path: Path, raw_label: str) -> PathProbe:
        """단일 경로의 종류(정규 파일·디렉터리·심링크 순환·누락·특수 파일)를 판별한다."""
        ...

    def walk_directory(
        self,
        start_directory: Path,
        should_descend: Callable[[Path], bool],
    ) -> DirectoryWalkResult:
        """프루닝 콜백을 적용해 디렉터리 아래 파일 경로와 접근 오류를 수집한다."""
        ...

    def read_bytes(self, path: Path) -> bytes:
        """정규 파일 전체를 원시 바이트로 읽는다."""
        ...

    def read_head_bytes(self, path: Path, max_bytes: int) -> bytes:
        """정규 파일 선두 최대 max_bytes 바이트만 스트리밍으로 읽는다."""
        ...

    def file_size(self, path: Path) -> int:
        """정규 파일 크기를 바이트 단위로 반환한다."""
        ...

    def atomic_write_bytes(
        self,
        path: Path,
        content: bytes,
        expected_sha256: str | None = None,
    ) -> None:
        """사전 해시 검증과 임시 파일 치환으로 바이트를 원자적으로 기록한다."""
        ...

    def exclusive_create_bytes(self, path: Path, content: bytes) -> None:
        """기존 파일 덮어쓰기 없이 새 파일을 배타적으로 생성해 기록한다."""
        ...


class EnvironmentPort(Protocol):
    """프로세스 환경 변수 조회 Driven Port."""

    def get(self, key: str, default: str | None = None) -> str | None:
        """지정 환경 변수 값을 조회하고 없으면 default를 반환한다."""
        ...


class ClockPort(Protocol):
    """단일 실행 중 자정 경계 일관성을 보장하는 시계 Driven Port(E-17)."""

    def today_iso(self) -> str:
        """고정된 실행 기준 오늘 날짜(YYYY-MM-DD)를 반환한다."""
        ...

    def timestamp_like(self, previous_value: object) -> str:
        """기존 날짜 형식(YYYY-MM-DD 또는 YYYY-MM-DD HH:MM)에 맞춘 실행 시각을 반환한다."""
        ...


class LintRule(Protocol):
    """순수 린트 규칙 프로토콜: 불변 스냅샷과 옵션을 받아 진단 목록만 반환한다."""

    def __call__(self, snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
        """단일 불변 문서 스냅샷에 규칙을 적용해 진단 목록을 반환한다."""
        ...


class DocumentLinter(Protocol):
    """안정된 문서 린트 엔진 추상 인터페이스(SDP 준수용, Robert C. Martin 클린 소프트웨어)."""

    def lint_document(self, snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
        """불변 문서 스냅샷에 활성 규칙 집합을 적용해 진단 목록을 반환한다."""
        ...
