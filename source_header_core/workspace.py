# ---
# title: source_header_core/workspace
# description: .source-header.json 스키마 검증, ReDoS 안전 선형 DP 글롭 매처, 포트 기반 경로 탐색 및 저장소 메타데이터 조회
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 workspace.py가 FileSystemPort를 우회해 os.lstat/os.stat/os.walk/Path.exists/resolve를 직접 호출해
#   클린 아키텍처 의존성 규칙(Tom Hombergs, 만들면서 배우는 클린 아키텍처; Robert C. Martin, 클린 소프트웨어 DIP)을
#   어겼고, 글롭 토큰·경로 분류에 위치·의미 결합 튜플(Neal Ford, 소프트웨어 아키텍처 The Hard Parts)을 썼으며,
#   WorkspaceConfig가 가변 dataclass였다(조영호, 오브젝트). 또한 저장소 LICENSE·THIRD_PARTY_NOTICES 정책을
#   fs_adapter에서 분리해 포트 기반 순수 도메인/워크스페이스 계층으로 응집했다.
# [동작] 입력: .source-header.json, CLI 경로 인자, FileSystemPort/VcsPort → 처리: RFC 8259 §4/§9 중복 키·재귀 차단 +
#   UTF-8 BOM 허용 + 심링크/크기 상한 검증(https://datatracker.ietf.org/doc/html/rfc8259, CWE-59/CWE-674),
#   UAX #15 NFC 정규화(https://www.unicode.org/reports/tr15/), GlobToken/DirectoryPruneRule 기반 O(|P|*|T|) 선형 DP 글롭 매칭,
#   포트 경유 경로 검사·프루닝 디렉터리 순회·쓰기 경계 검증(CWE-22/CWE-59), 포트 경유 정규 LICENSE/COPYING·THIRD_PARTY_NOTICES.md 조회
#   → 출력: 불변 WorkspaceConfig, WalkOutcome, WriteTargetValidation.
# [확인] test_source_header.py::TestLintTargets · test_advanced_quality.py(E-07/E-08/E-12/E-15/E-16) ·
#   test_fault_injection.py(FI-1/FI-6) · test_adversarial_rules.py(E-25) · test_metamorphic_differential_pairwise.py(DT-3) ·
#   test_ast_mutation.py · test_round2_regressions.py(인메모리 FakeFS·불변 WorkspaceConfig) ·
#   test_round4_codec_model_workspace.py · test_round5_security_regressions.py ·
#   test_architectural_fitness.py(계층 순수성)로 검증한다.
# [한계] macOS 대소문자 비구분 파일시스템의 대소문자 별칭까지는 정규화하지 않고 POSIX/NFC 경로 기준으로 매칭한다.
"""설정 스키마 검증, 선형 DP 글롭 매처, 포트 기반 경로 탐색 및 저장소 메타데이터 조회 모듈."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PurePath

from source_header_core.codec import comment_prefix_for
from source_header_core.model import (
    CONFIG_MAX_BYTES,
    CONFIG_NAME,
    DEFAULT_EXCLUDE,
    DEFAULT_INCLUDE,
    LICENSE_HEAD_MAX_BYTES,
    LICENSE_HEAD_MAX_LINES,
    NOTICES_MAX_BYTES,
    ConfigError,
    FileSystemError,
    TargetPath,
    contains_nul_byte,
    contains_surrogate,
)
from source_header_core.ports import FileSystemPort, PathKind, VcsPort, WalkOutcome
from source_header_core.spdx import detect_license_from_head

ALLOWED_CONFIG_KEYS = frozenset({"include", "exclude"})
LICENSE_CANDIDATE_NAMES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING")
NOTICES_FILENAME = "THIRD_PARTY_NOTICES.md"


class GlobTokenKind(str, Enum):
    """선형 DP 글롭 토큰 종류 열거형(문자열 매직 상수 및 위치 결합 제거)."""

    STARSTAR_SLASH = "STARSTAR_SLASH"
    STARSTAR = "STARSTAR"
    STAR = "STAR"
    QUESTION_MARK = "QUESTION_MARK"
    LITERAL = "LITERAL"

    def __str__(self) -> str:
        """토큰 종류 문자열 값을 반환한다."""
        return self.value


@dataclass(frozen=True)
class GlobToken:
    """정규화된 글롭 패턴의 단일 토큰 값 객체."""

    kind: GlobTokenKind
    literal: str = ""


@dataclass(frozen=True)
class DirectoryPruneRule:
    """디렉터리 서브트리 프루닝 규칙 값 객체(E-07)."""

    prunes_all: bool
    prefix_tokens: tuple[GlobToken, ...] | None = None


@dataclass(frozen=True)
class ClassifiedPath:
    """명시적 CLI 경로 인자의 분류 결과 값 객체."""

    kind: PathKind
    resolved_path: Path | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class WriteTargetValidation:
    """저장소 내부 쓰기 대상 경로 경계 검증 결과 값 객체(CWE-22/CWE-59)."""

    target_path: Path | None = None
    repo_relative_path: str | None = None
    error_message: str | None = None


def _tokenize_glob(pattern: str) -> tuple[GlobToken, ...]:
    """NFC 정규화된 글롭 패턴을 선형 DP 토큰으로 변환하고 연속 와일드카드를 축약한다(E-08)."""
    normalized = unicodedata.normalize("NFC", pattern)
    tokens: list[GlobToken] = []
    cursor = 0
    while cursor < len(normalized):
        if normalized.startswith("**/", cursor):
            tokens.append(GlobToken(GlobTokenKind.STARSTAR_SLASH))
            cursor += 3
        elif normalized.startswith("**", cursor):
            tokens.append(GlobToken(GlobTokenKind.STARSTAR))
            cursor += 2
        elif normalized[cursor] == "*":
            tokens.append(GlobToken(GlobTokenKind.STAR))
            cursor += 1
        elif normalized[cursor] == "?":
            tokens.append(GlobToken(GlobTokenKind.QUESTION_MARK))
            cursor += 1
        else:
            tokens.append(GlobToken(GlobTokenKind.LITERAL, normalized[cursor]))
            cursor += 1
    return _collapse_wildcards(tokens)


def _collapse_wildcards(tokens: list[GlobToken]) -> tuple[GlobToken, ...]:
    """연속 `**/`·`**`·`*` 중복을 의미 보존 상태로 축약해 ReDoS와 불필요한 상태를 제거한다(E-08)."""
    collapsed: list[GlobToken] = []
    for token in tokens:
        if not collapsed:
            collapsed.append(token)
            continue
        previous_kind = collapsed[-1].kind
        current_kind = token.kind
        if previous_kind is GlobTokenKind.STARSTAR and current_kind in (
            GlobTokenKind.STARSTAR,
            GlobTokenKind.STARSTAR_SLASH,
            GlobTokenKind.STAR,
        ):
            continue
        if previous_kind is GlobTokenKind.STARSTAR_SLASH and current_kind is GlobTokenKind.STARSTAR_SLASH:
            continue
        if previous_kind is GlobTokenKind.STARSTAR_SLASH and current_kind is GlobTokenKind.STARSTAR:
            collapsed[-1] = GlobToken(GlobTokenKind.STARSTAR)
            continue
        if previous_kind is GlobTokenKind.STAR and current_kind is GlobTokenKind.STAR:
            continue
        collapsed.append(token)
    return tuple(collapsed)


def _step_starstar(previous_states: list[bool], text_length: int) -> list[bool]:
    """`**` 토큰의 O(|text|) 전이 테이블을 계산한다(E-08)."""
    next_states = [False] * (text_length + 1)
    reached = False
    for index in range(text_length + 1):
        if previous_states[index]:
            reached = True
        next_states[index] = reached
    return next_states


def _step_starstar_slash(previous_states: list[bool], text: str) -> list[bool]:
    """`**/` 토큰의 O(|text|) 전이 테이블을 계산한다(E-08)."""
    text_length = len(text)
    next_states = [False] * (text_length + 1)
    reached = False
    for index in range(text_length + 1):
        if index > 0 and text[index - 1] == "/" and reached:
            next_states[index] = True
        if previous_states[index]:
            next_states[index] = True
            reached = True
    return next_states


def _step_star(previous_states: list[bool], text: str) -> list[bool]:
    """`*` 단일 경로 세그먼트 토큰의 O(|text|) 전이 테이블을 계산한다(E-08)."""
    text_length = len(text)
    next_states = [False] * (text_length + 1)
    segment_reached = False
    for index in range(text_length + 1):
        if index > 0 and text[index - 1] == "/":
            segment_reached = False
        if previous_states[index]:
            segment_reached = True
        next_states[index] = segment_reached
    return next_states


def _step_glob_token(previous_states: list[bool], token: GlobToken, text: str) -> list[bool]:
    """글롭 토큰 1개에 대해 O(|text|) 전이 테이블을 계산한다(백트래킹 0, E-08)."""
    text_length = len(text)
    if token.kind is GlobTokenKind.STARSTAR:
        return _step_starstar(previous_states, text_length)
    if token.kind is GlobTokenKind.STARSTAR_SLASH:
        return _step_starstar_slash(previous_states, text)
    if token.kind is GlobTokenKind.STAR:
        return _step_star(previous_states, text)
    next_states = [False] * (text_length + 1)
    if token.kind is GlobTokenKind.QUESTION_MARK:
        for index in range(1, text_length + 1):
            next_states[index] = previous_states[index - 1] and text[index - 1] != "/"
        return next_states
    for index in range(1, text_length + 1):
        next_states[index] = previous_states[index - 1] and text[index - 1] == token.literal
    return next_states


def _match_tokens(tokens: tuple[GlobToken, ...], text: str) -> bool:
    """선형 DP로 전체 문자열 매칭 여부를 판정한다(최악 시간 O(|P|*|T|), E-08)."""
    states = [False] * (len(text) + 1)
    states[0] = True
    for token in tokens:
        states = _step_glob_token(states, token, text)
        if not any(states):
            return False
    return states[-1]


def _extract_dir_prune_tokens(tokens: tuple[GlobToken, ...]) -> DirectoryPruneRule:
    """디렉터리 하위 전체를 무조건 매칭하는 패턴(`**`, `<prefix>/**`)만 프루닝 대상으로 추출한다(E-07)."""
    if not tokens:
        return DirectoryPruneRule(prunes_all=False)
    if tokens in (
        (GlobToken(GlobTokenKind.STARSTAR),),
        (GlobToken(GlobTokenKind.STARSTAR_SLASH),),
    ):
        return DirectoryPruneRule(prunes_all=True)  # ---- 1
    if (
        len(tokens) >= 2
        and tokens[-1] == GlobToken(GlobTokenKind.STARSTAR)
        and tokens[-2] == GlobToken(GlobTokenKind.LITERAL, "/")
    ):
        prefix_tokens = tokens[:-2]
        if not prefix_tokens:
            return DirectoryPruneRule(prunes_all=True)
        return DirectoryPruneRule(prunes_all=False, prefix_tokens=prefix_tokens)
    return DirectoryPruneRule(prunes_all=False)


class GlobMatcher:
    """ReDoS 안전 선형 DP 글롭 매처 겸 건전한 디렉터리 프루닝 판정기(E-07/E-08/E-25)."""

    def __init__(self, pattern: str) -> None:
        """글롭 문자열을 선형 DP 토큰과 건전한 디렉터리 프루닝 규칙으로 컴파일한다."""
        self.pattern = pattern
        self._tokens = _tokenize_glob(pattern)
        self._prune_rule = _extract_dir_prune_tokens(self._tokens)

    def match(self, repo_relative_path: str) -> bool:
        """저장소 상대 경로(NFC 정규화 후) 전체와 매치하면 True."""
        normalized_path = unicodedata.normalize("NFC", repo_relative_path)
        return _match_tokens(self._tokens, normalized_path)

    def matches_directory_subtree(self, repo_relative_directory: str) -> bool:
        """해당 디렉터리 아래의 모든 파일이 반드시 제외되는 경우에만 True(거짓 양성 0, E-07)."""
        if not repo_relative_directory:
            return False
        if self._prune_rule.prunes_all:
            return True
        if self._prune_rule.prefix_tokens is None:
            return False
        normalized_directory = unicodedata.normalize("NFC", repo_relative_directory).rstrip("/")
        return _match_tokens(self._prune_rule.prefix_tokens, normalized_directory)


def compile_glob_pattern(pattern: str) -> GlobMatcher:
    """저장소 상대 경로 글롭을 선형 DP GlobMatcher로 컴파일한다(E-07/E-08)."""
    return GlobMatcher(pattern)


def _coerce_matcher(item: object) -> GlobMatcher | re.Pattern[str]:
    if isinstance(item, (GlobMatcher, re.Pattern)):
        return item
    if isinstance(item, str):
        return compile_glob_pattern(item)
    raise ConfigError(f"{CONFIG_NAME}: unsupported glob matcher type: {type(item).__name__}")


def _validate_config_object(config_data: object) -> dict[str, list[str]]:
    """파싱된 .source-header.json 객체의 스키마·허용 키·서러게이트를 엄격 검증한다(E-12/E-13)."""
    if not isinstance(config_data, dict):
        raise ConfigError(f"{CONFIG_NAME}: top-level value must be a JSON object")
    unknown_keys = sorted(set(config_data) - ALLOWED_CONFIG_KEYS)
    if unknown_keys:
        raise ConfigError(f"{CONFIG_NAME}: unknown key(s): {', '.join(unknown_keys)}")  # ---- 2
    validated: dict[str, list[str]] = {}
    for key_name in ("include", "exclude"):
        if key_name not in config_data:
            continue
        raw_list = config_data[key_name]
        if not isinstance(raw_list, list) or not all(isinstance(glob_pattern, str) for glob_pattern in raw_list):
            raise ConfigError(f"{CONFIG_NAME}: '{key_name}' must be a list of glob strings")
        if any(contains_surrogate(glob_pattern) for glob_pattern in raw_list):
            raise ConfigError(f"{CONFIG_NAME}: '{key_name}' contains invalid unicode surrogate")
        validated[key_name] = raw_list
    return validated


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """RFC 8259 §4 중복 JSON 객체 키를 ConfigError(exit 2)로 거절한다."""
    parsed_object: dict[str, object] = {}
    for key, value in pairs:
        if key in parsed_object:
            raise ConfigError(f"{CONFIG_NAME}: duplicate JSON key: '{key}'")
        parsed_object[key] = value
    return parsed_object


def load_config_file(repo_root: Path, filesystem: FileSystemPort) -> dict[str, list[str]]:
    """저장소 루트의 .source-header.json을 심링크 차단·크기 상한·중복 키/재귀 방어와 함께 로드한다(E-12/CWE-59)."""
    config_path = repo_root / CONFIG_NAME
    if filesystem.is_symlink(config_path):
        raise ConfigError(f"{CONFIG_NAME}: symbolic links are not allowed")  # ---- 3
    if not filesystem.exists(config_path):
        return {}
    if not filesystem.is_regular_file(config_path):
        raise ConfigError(f"{CONFIG_NAME}: must be a regular file")
    try:
        raw_bytes = filesystem.read_head_bytes(config_path, CONFIG_MAX_BYTES + 1)
    except OSError as read_error:
        raise ConfigError(f"{CONFIG_NAME}: cannot read config: {read_error}") from read_error
    if len(raw_bytes) > CONFIG_MAX_BYTES:
        raise ConfigError(f"{CONFIG_NAME}: exceeds maximum size ({CONFIG_MAX_BYTES} bytes)")
    try:
        decoded_text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as decode_error:
        raise ConfigError(f"{CONFIG_NAME}: invalid UTF-8: {decode_error}") from decode_error
    try:
        parsed = json.loads(decoded_text, object_pairs_hook=_reject_duplicate_json_keys)
    except (json.JSONDecodeError, RecursionError) as json_error:
        raise ConfigError(f"{CONFIG_NAME}: invalid JSON: {json_error}") from json_error
    return _validate_config_object(parsed)


def detect_repo_license(repo_root: Path, filesystem: FileSystemPort) -> str | None:
    """FileSystemPort를 통해 저장소 루트의 정규 LICENSE/COPYING(심링크 차단) 선두에서 SPDX를 감지한다(E-09/E-14/E-19/CWE-59)."""
    root_path = Path(repo_root)
    for candidate_name in LICENSE_CANDIDATE_NAMES:
        candidate_path = root_path / candidate_name
        if filesystem.is_symlink(candidate_path):
            raise FileSystemError(f"{candidate_name}: symbolic links are not allowed")
        if not filesystem.exists(candidate_path) or filesystem.is_dir(candidate_path):
            continue
        if not filesystem.is_regular_file(candidate_path):
            raise FileSystemError(f"{candidate_name}: must be a regular file")
        head_bytes = filesystem.read_head_bytes(candidate_path, LICENSE_HEAD_MAX_BYTES)
        head_lines = head_bytes.decode("utf-8", errors="replace").splitlines()[:LICENSE_HEAD_MAX_LINES]
        detected = detect_license_from_head("\n".join(head_lines))
        if detected is not None:
            return detected
    return None


def read_third_party_notices(repo_root: Path, filesystem: FileSystemPort) -> str:
    """FileSystemPort를 통해 저장소 루트의 정규 THIRD_PARTY_NOTICES.md(심링크 차단·크기 상한)를 읽는다(E-09/CWE-59)."""
    notices_path = Path(repo_root) / NOTICES_FILENAME
    if filesystem.is_symlink(notices_path):
        raise FileSystemError(f"{NOTICES_FILENAME}: symbolic links are not allowed")
    if not filesystem.exists(notices_path) or filesystem.is_dir(notices_path):
        return ""
    if not filesystem.is_regular_file(notices_path):
        raise FileSystemError(f"{NOTICES_FILENAME}: must be a regular file")
    raw_bytes = filesystem.read_head_bytes(notices_path, NOTICES_MAX_BYTES + 1)
    if len(raw_bytes) > NOTICES_MAX_BYTES:
        raise FileSystemError(f"{NOTICES_FILENAME}: exceeds maximum size ({NOTICES_MAX_BYTES} bytes)")
    return raw_bytes.decode("utf-8", errors="replace")


def _normalize_lexical_path(path: Path, base: Path) -> Path:
    """OS 파일시스템 접근 없이 경로의 `.`·`..` 세그먼트를 어휘적으로 정규화한다."""
    candidate = path if path.is_absolute() else (base / path)
    anchor = candidate.anchor
    segments: list[str] = []
    for part in candidate.parts[1 if anchor else 0 :]:
        if part in ("", "."):
            continue
        if part == "..":
            if segments and segments[-1] != "..":
                segments.pop()
            elif not anchor:
                segments.append(part)
        else:
            segments.append(part)
    if anchor:
        return Path(anchor, *segments)
    return Path(*segments) if segments else Path(".")


def _relative_display_path(target: PurePath, base: PurePath) -> str:
    """OS 호출 없이 두 경로 사이의 POSIX 상대 표시 경로를 계산한다."""
    target_parts = target.parts
    base_parts = base.parts
    common_prefix_length = 0
    for left_part, right_part in zip(target_parts, base_parts):
        if left_part != right_part:
            break
        common_prefix_length += 1
    up_parts = [".."] * (len(base_parts) - common_prefix_length)
    down_parts = list(target_parts[common_prefix_length:])
    combined = up_parts + down_parts
    return "/".join(combined) if combined else "."


@dataclass(frozen=True)
class WorkspaceConfig:
    """불변 워크스페이스 위치·글롭 값 객체. 모든 경로 정규화와 매칭은 OS 비의존/포트 경유로 수행한다."""

    cwd: Path
    root: Path
    include: tuple[GlobMatcher | re.Pattern[str], ...] = ()
    exclude: tuple[GlobMatcher | re.Pattern[str], ...] = ()

    def __post_init__(self) -> None:
        """include·exclude 패턴 시퀀스를 컴파일된 불변 튜플로 정규화한다."""
        object.__setattr__(self, "include", tuple(_coerce_matcher(pattern) for pattern in self.include))
        object.__setattr__(self, "exclude", tuple(_coerce_matcher(pattern) for pattern in self.exclude))

    @classmethod
    def from_ports(cls, cwd: Path, vcs: VcsPort, filesystem: FileSystemPort) -> WorkspaceConfig:
        """VcsPort와 FileSystemPort만 경유해 저장소 루트·설정·글롭을 조립한다."""
        resolved_cwd = filesystem.resolve_path(cwd)
        resolved_root = filesystem.resolve_path(vcs.find_repo_root(resolved_cwd))
        config_data = load_config_file(resolved_root, filesystem)
        include_patterns = tuple(
            compile_glob_pattern(glob_pattern) for glob_pattern in config_data.get("include", DEFAULT_INCLUDE)
        )
        exclude_patterns = tuple(
            compile_glob_pattern(glob_pattern)
            for glob_pattern in [*config_data.get("exclude", DEFAULT_EXCLUDE), ".git/**", "**/.git/**"]
        )
        return cls(cwd=resolved_cwd, root=resolved_root, include=include_patterns, exclude=exclude_patterns)

    def to_repo_relative_posix(
        self,
        path: Path,
        filesystem: FileSystemPort | None = None,
    ) -> str | None:
        """저장소 루트 기준 posix 경로. 저장소 밖이거나 순환 심링크(ELOOP)이면 None."""
        try:
            resolved = (
                filesystem.resolve_path(path)
                if filesystem is not None
                else _normalize_lexical_path(path, self.cwd)
            )
            return resolved.relative_to(self.root).as_posix()
        except (ValueError, OSError):
            return None

    def to_display_path(self, repo_relative_path: str) -> str:
        """사람에게 보일 경로(cwd 기준)."""
        return _relative_display_path(self.root / repo_relative_path, self.cwd)

    def is_target_selected(self, repo_relative_path: str | None) -> bool:
        """헤더를 달 수 있는 확장자이고 include에 걸리며 exclude에 안 걸리는지 판정한다(NFC 정규화, E-25)."""
        if repo_relative_path is None:
            return False
        if comment_prefix_for(repo_relative_path) is None:
            return False
        normalized_relative_path = unicodedata.normalize("NFC", repo_relative_path)
        if not any(pattern.match(normalized_relative_path) for pattern in self.include):
            return False
        return not any(pattern.match(normalized_relative_path) for pattern in self.exclude)

    def is_directory_pruned(self, repo_relative_directory: str) -> bool:
        """디렉터리 하위 전체가 `<dir>/**` 제외 패턴에 걸릴 때만 True(E-07)."""
        if not repo_relative_directory:
            return False
        for exclude_pattern in self.exclude:
            if isinstance(exclude_pattern, GlobMatcher) and exclude_pattern.matches_directory_subtree(
                repo_relative_directory
            ):
                return True
        return False

    # 기존 테스트·호출자 하위 호환 별칭
    rel = to_repo_relative_posix
    display = to_display_path
    selected = is_target_selected
    pruned = is_directory_pruned


def _has_symlink_ancestor_under_root(
    repo_root: Path,
    ancestor_parts: tuple[str, ...],
    filesystem: FileSystemPort,
) -> bool:
    """저장소 루트 아래 조상 디렉터리 중 심링크가 하나라도 있으면 True를 반환한다(CWE-59)."""
    current = repo_root
    for part in ancestor_parts:
        current = current / part
        if filesystem.is_symlink(current):
            return True
    return False


def validate_repo_write_target(
    raw_path_argument: str,
    workspace: WorkspaceConfig,
    filesystem: FileSystemPort,
) -> WriteTargetValidation:
    """쓰기 경로가 저장소 루트 내부이고 `.git`과 심링크 조상을 침범하지 않음을 검증한다(CWE-22/CWE-59)."""
    if not raw_path_argument or contains_surrogate(raw_path_argument) or contains_nul_byte(raw_path_argument):
        return WriteTargetValidation(error_message=f"{raw_path_argument}: invalid target path")
    lexical_target = _normalize_lexical_path(Path(raw_path_argument), workspace.cwd)
    try:
        relative_path = lexical_target.relative_to(workspace.root)
    except ValueError:
        return WriteTargetValidation(error_message=f"{raw_path_argument}: path is outside repository root")
    if not relative_path.parts:
        return WriteTargetValidation(error_message=f"{raw_path_argument}: path points to repository root")
    if ".git" in relative_path.parts:
        return WriteTargetValidation(error_message=f"{raw_path_argument}: refusing to write inside .git directory")
    if _has_symlink_ancestor_under_root(workspace.root, relative_path.parts[:-1], filesystem):
        return WriteTargetValidation(
            error_message=f"{raw_path_argument}: refusing to traverse symbolic link ancestor"
        )
    return WriteTargetValidation(
        target_path=lexical_target,
        repo_relative_path=relative_path.as_posix(),
    )


def _classify_explicit_path(
    raw_path_argument: str,
    base_cwd: Path,
    filesystem: FileSystemPort,
) -> ClassifiedPath:
    """명시적 CLI 경로 인자를 FileSystemPort.probe_path로 분류한다(E-09/E-15/FI-6/CWE-20)."""
    if contains_surrogate(raw_path_argument):
        return ClassifiedPath(
            kind=PathKind.ERROR,
            error_message=f"{raw_path_argument}: path contains invalid unicode surrogate",
        )
    if contains_nul_byte(raw_path_argument):
        return ClassifiedPath(
            kind=PathKind.ERROR,
            error_message=f"{raw_path_argument}: path contains invalid NUL byte",
        )
    raw_candidate = Path(raw_path_argument)
    candidate = raw_candidate if raw_candidate.is_absolute() else (base_cwd / raw_candidate)
    probe = filesystem.probe_path(candidate, raw_path_argument)
    if probe.kind in (PathKind.FILE, PathKind.DIRECTORY):
        return ClassifiedPath(kind=probe.kind, resolved_path=candidate)
    return ClassifiedPath(
        kind=probe.kind,
        error_message=probe.error_message or f"{raw_path_argument}: invalid path",
    )


def _walk_directory_paths(
    start_directory: Path,
    workspace: WorkspaceConfig,
    filesystem: FileSystemPort,
    outcome: WalkOutcome,
) -> tuple[Path, ...]:
    """FileSystemPort.walk_directory로 프루닝과 접근 오류 수집을 위임해 정규 파일 경로를 열거한다(E-07/E-09)."""

    def should_descend(child_directory: Path) -> bool:
        repo_relative_directory = workspace.to_repo_relative_posix(child_directory, filesystem)
        return repo_relative_directory is not None and not workspace.is_directory_pruned(repo_relative_directory)

    walk_result = filesystem.walk_directory(start_directory, should_descend)
    outcome.errors.extend(walk_result.errors)
    return walk_result.file_paths


def _record_target_file(
    file_path: Path,
    raw_argument: str,
    explicit: bool,
    workspace: WorkspaceConfig,
    filesystem: FileSystemPort,
    seen_nfc_keys: dict[str, TargetPath],
    outcome: WalkOutcome,
) -> None:
    """발견된 파일 1건을 포트 경유 심링크 배제·정규성·저장소 경계·선택 규칙·NFC 중복 제거로 검증한다(E-16/E-25/CWE-59)."""
    if filesystem.is_symlink(file_path):
        if explicit:
            outcome.errors.append(f"{raw_argument}: symbolic links are not supported")
        return
    if not filesystem.is_regular_file(file_path):
        return
    repo_relative_path = workspace.to_repo_relative_posix(file_path, filesystem)
    if repo_relative_path is None:
        if explicit:
            outcome.errors.append(f"{raw_argument}: path is outside repository root")
        return
    if not workspace.is_target_selected(repo_relative_path):
        if explicit and comment_prefix_for(repo_relative_path) is None:
            outcome.warnings.append(f"{raw_argument}: unsupported file type; skipped")
        return
    nfc_key = unicodedata.normalize("NFC", repo_relative_path)
    if nfc_key in seen_nfc_keys:
        return
    target_entry = TargetPath(
        repo_relative_path=repo_relative_path,
        display_path=workspace.to_display_path(repo_relative_path),
        filesystem_path=file_path,
        explicit=explicit,
    )
    seen_nfc_keys[nfc_key] = target_entry
    outcome.target_paths.append(target_entry)


def discover_target_paths(
    raw_path_arguments: list[str],
    workspace: WorkspaceConfig,
    filesystem: FileSystemPort,
) -> WalkOutcome:
    """Split Phase 1단계: FileSystemPort만 경유해 대상 파일 경로 목록과 오류를 수집한다(E-09/E-14/E-15/E-16)."""
    outcome = WalkOutcome()
    seen_nfc_keys: dict[str, TargetPath] = {}
    for raw_path_argument in raw_path_arguments:
        classified = _classify_explicit_path(raw_path_argument, workspace.cwd, filesystem)
        if classified.resolved_path is None or classified.kind not in (PathKind.FILE, PathKind.DIRECTORY):
            outcome.errors.append(classified.error_message or f"{raw_path_argument}: invalid path")
            continue
        if classified.kind is PathKind.FILE:
            _record_target_file(
                classified.resolved_path, raw_path_argument, True, workspace, filesystem, seen_nfc_keys, outcome
            )
            continue
        if workspace.to_repo_relative_posix(classified.resolved_path, filesystem) is None:
            outcome.errors.append(f"{raw_path_argument}: path is outside repository root")
            continue
        for file_path in _walk_directory_paths(classified.resolved_path, workspace, filesystem, outcome):
            _record_target_file(file_path, raw_path_argument, False, workspace, filesystem, seen_nfc_keys, outcome)
    return outcome


# ======== 노트 ========
# 1 건전한 서브트리 프루닝 조건
#   설명: 오직 '**' 단독 또는 '<prefix>/**' 형태로 끝나는 패턴만 디렉터리 하위 전체 제외로 컴파일한다. 'src/x**'나 '**/*x**'처럼 파일명 접두·중간 조건이 붙은 패턴은 프루닝하지 않는다.
#   관련: Steve McConnell(Code Complete 2 Ch.8 — 방어적 불변식), test_advanced_quality.py::TestAdversarialEdgeCasesE01ToE16::test_e07_glob_pruning_has_zero_false_positives, test_metamorphic_differential_pairwise.py::TestDifferentialOracles::test_dt3_glob_pruning_matches_bruteforce_walk
#   개념: 건전성 불변식
# 2 엄격한 설정 키 검증
#   설명: {"excludes": [...]} 같은 오타 키나 중복 JSON 키가 조용히 무시되어 제외 규칙이 빠지는 사고를 막기 위해 ALLOWED_CONFIG_KEYS 외 키와 중복 키를 ConfigError(exit 2)로 거부한다.
#   관련: RFC 8259(https://datatracker.ietf.org/doc/html/rfc8259), test_advanced_quality.py::TestAdversarialEdgeCasesE01ToE16::test_e12_hostile_config_bom_invalid_utf8_dir_broken_symlink_unknown_key, test_round5_security_regressions.py
#   개념: Fail-Fast 스키마 검증
# 3 메타데이터 파일 심링크 탈출 및 OOM 차단
#   설명: .source-header.json · LICENSE · THIRD_PARTY_NOTICES.md의 심볼릭 링크를 거부해 저장소 외부 비밀 유출 오라클·JSON 키 노출·설정 덮어쓰기를 차단하고 크기 상한으로 OOM을 막는다.
#   관련: CWE-59, CWE-200, CWE-674, Tom Long(굳코드 배드코드), test_round4_codec_model_workspace.py::TestRound4WorkspaceMutationKillers, test_round5_security_regressions.py
#   개념: 경계 격리 및 자원 제한
