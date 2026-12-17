# ---
# title: source_header_core/model
# description: 헤더 스키마 상수, 깊은 불변 도메인 값 객체, 열거형, 도메인 오류 및 유니코드 표시 폭 유틸리티
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 source-header.py가 원시 문자열·딕셔너리·가변 LintContext·위치 의존 튜플에 의존해 실행 순서·위치 결합
#   (Neal Ford, 소프트웨어 아키텍처 The Hard Parts Ch.3), 얕은 frozen 누수(조영호, 오브젝트),
#   날짜 비-ASCII 매칭(E-23)·서러게이트 크래시(E-13)·전각 폭 밀림(E-25)·ENCODING_RE ReDoS(CWE-1333)·
#   ANSI/OSC 터미널 이스케이프 주입(CWE-117/CWE-150)·*.bak 격리 누락 결함이 발생했다.
#   Replace Primitive with Object · Change Reference to Value(Martin Fowler, 리팩터링 2판)와 깊은 불변 Value Object
#   (최범균, 도메인 주도 개발 시작하기; 조영호, 오브젝트)를 적용해 Layer 0 순수 도메인 모델을 격리했다.
# [동작] 입력: 표준 라이브러리 데이터 → 처리: 스키마 상수(CONFIG_MAX_BYTES·NOTICES_MAX_BYTES·*.bak 기본 제외 포함),
#   DocumentStatus·Severity·ExitCode·LineEnding 열거형, MappingProxyType + ImmutableList로 깊은 불변을 강제하는
#   HeaderBlock, DuplicateKeyOccurrence·StatusRow·Finding·DecodedDocument·LintOptions·DocumentSnapshot·TargetPath 값 객체,
#   UAX #11 표시 폭(https://www.unicode.org/reports/tr11/), RFC 3629 서러게이트·CWE-20 NUL 검사·CWE-117/150 제어문자 정화 제공 → 출력: 불변 도메인 타입.
# [확인] test_source_header.py · test_properties_and_regressions.py · test_advanced_quality.py(E-13) ·
#   test_adversarial_rules.py(E-23/E-25/E-28) · test_round2_regressions.py(깊은 불변성·타입 열거형) ·
#   test_round4_codec_model_workspace.py · test_round5_security_regressions.py ·
#   test_architectural_fitness.py(Layer 0 무의존성)로 검증한다.
# [한계] Layer 0 모듈이므로 stdlib 외 어떤 내부 모듈도 임포트하지 않는다(Robert C. Martin, 클린 소프트웨어 ADP/SDP).
"""헤더 스키마 상수, 깊은 불변 도메인 값 객체, 열거형, 도메인 오류 및 유니코드 표시 폭 유틸리티."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from enum import Enum, IntEnum
from pathlib import Path
from types import MappingProxyType

# --- 버전 및 헤더 스키마 상수 ---

__version__ = "2.0.0"

COMMENT_PREFIX: dict[str, str] = {
    **dict.fromkeys((".py", ".sh", ".bash", ".yaml", ".yml", ".toml", ".rb"), "#"),
    **dict.fromkeys(
        (
            ".js",
            ".ts",
            ".tsx",
            ".jsx",
            ".go",
            ".rs",
            ".java",
            ".c",
            ".h",
            ".cpp",
            ".hpp",
            ".kt",
            ".swift",
        ),
        "//",
    ),
    **dict.fromkeys((".sql", ".lua"), "--"),
    ".md": "",
}

SPDX_KEY = "SPDX-License-Identifier"
REQUIRED = (
    "title",
    "description",
    "authors",
    "license",
    "status",
    "created_date",
    "updated_date",
)
OPTIONAL = (
    "task",
    "reviewers",
    "reviewed_date",
    "published_date",
    "deprecated_date",
    "superseded_by",
    "labels",
    "version",
    "upstream",
    SPDX_KEY,
)
FIELD_ORDER = (
    "title",
    "description",
    "authors",
    "reviewers",
    "license",
    "status",
    "task",
    "labels",
    "version",
    "upstream",
    "superseded_by",
    "created_date",
    "updated_date",
    "reviewed_date",
    "published_date",
    "deprecated_date",
)
LIST_FIELDS = ("authors", "reviewers", "labels")
DATE_FIELDS = (
    "created_date",
    "updated_date",
    "reviewed_date",
    "published_date",
    "deprecated_date",
)


class DocumentStatus(str, Enum):
    """헤더 status 필드 허용 수명주기 상태 열거형."""

    DRAFT = "draft"
    REVIEW = "review"
    PUBLISHED = "published"
    DEPRECATED = "deprecated"
    ARCHIVED = "archived"

    def __str__(self) -> str:
        """열거형 상태 문자열 값을 반환한다."""
        return self.value


STATUSES: tuple[str, ...] = tuple(status.value for status in DocumentStatus)

# ISO 8601 / RFC 3339 ASCII 숫자 전용 날짜 형식(E-23)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?$", re.ASCII)  # ---- 1

SECTION_TAGS = ("왜", "동작", "확인", "한계")
SECTION_EXEMPT = (".toml", ".yml", ".yaml")
SECTION_SKELETON = {
    "왜": "겪은 불편 · 사고, 기존 기능으로 안 된 이유",
    "동작": "입력 → 처리 순서 → 출력",
    "확인": "미검증 — 테스트 · 실측 · 사용 결과를 적는다",
    "한계": "일부러 안 만든 것 · 남은 한계 · 감수한 불편",
}
NOTES_DIVIDER = "======== 노트 ========"

# PEP 263 인코딩 선언 공식 형식(E-28, CWE-1333 선형 시간 보장, https://peps.python.org/pep-0263/)
ENCODING_RE = re.compile(
    r"^[ \t\f]*#.*?(?<![A-Za-z0-9_])(?:fileen|en)?coding[:=][ \t]*"
    r"([-_.a-zA-Z0-9]+)[ \t]*(?:(?:-\*-|:)[ \t]*)?$",
    re.ASCII,
)  # ---- 2

CONFIG_NAME = ".source-header.json"
DEFAULT_INCLUDE = ["**"]
DEFAULT_EXCLUDE = [
    "**/node_modules/**",
    "**/.venv/**",
    "**/venv/**",
    "**/__pycache__/**",
    "**/opensource/**",
    "**/.opensource/**",
    "**/backlog/**",
    "**/*.bak",
    "**/*.bak/**",
]
SHEBANGS = {".sh": "#!/usr/bin/env bash", ".bash": "#!/usr/bin/env bash"}
HOOKS = ["pre-commit"]

# 거대 파일·설정·고지 OOM 방어 상한(E-14, OWASP ASVS v5.0 V5.2, Code Complete 2 리소스 경계)
MAX_FILE_BYTES = 10 * 1024 * 1024
OVERSIZED_HEAD_BYTES = 64 * 1024
CONFIG_MAX_BYTES = 1 * 1024 * 1024
NOTICES_MAX_BYTES = 1 * 1024 * 1024
LICENSE_HEAD_MAX_BYTES = 16 * 1024
LICENSE_HEAD_MAX_LINES = 40

# C0/C1 터미널 제어 문자(개행 \n 및 탭 \t 제외, CWE-117/CWE-150)
_TERMINAL_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


# --- 열거형 ---


class Severity(str, Enum):
    """린트 진단 수준. Python 3.9~3.14 문자열 호환을 위해 __str__을 명시한다."""

    ERROR = "error"
    WARNING = "warning"

    def __str__(self) -> str:
        """열거형 상태 문자열 값을 반환한다."""
        return self.value


class ExitCode(IntEnum):
    """횡단 CLI 표준 종료 코드(POSIX / clig.dev)."""

    OK = 0
    ERROR = 1
    USAGE_OR_CONFIG_ERROR = 2
    INTERRUPTED = 130
    BROKEN_PIPE = 141


class LineEnding(str, Enum):
    """원본 문서의 지배적 개행 스타일(E-01)."""

    LF = "\n"
    CRLF = "\r\n"
    CR = "\r"

    def __str__(self) -> str:
        """열거형 상태 문자열 값을 반환한다."""
        return self.value


# --- 도메인 예외 ---


class ConfigError(ValueError):
    """잘못되었거나 읽을 수 없는 .source-header.json 설정 오류(exit 2)."""


class FileSystemError(OSError):
    """권한 거부(EACCES)·심링크 순환(ELOOP)·특수 파일 등 파일시스템 경계 오류(exit 2)."""


class VcsError(RuntimeError):
    """Git 서브프로세스 실패 또는 알 수 없는 리비전 오류."""


class EncodingCorruptionError(ValueError):
    """쓰기 명령에서 헤더 바이트가 유효한 UTF-8이 아니거나 바이너리(NUL)일 때 Fail-Closed 오류(E-02)."""


class ConcurrentModificationError(RuntimeError):
    """검사 시점과 쓰기 시점 사이에 파일이 외부에서 변경되었을 때 TOCTOU 충돌 오류(E-05)."""


# --- 깊은 불변 컬렉션 및 도메인 값 객체 ---


class ImmutableList(tuple):
    """리스트 동등성 계약을 유지하면서 append·인덱스 대입 변이를 구조적으로 차단하는 불변 시퀀스."""

    def __eq__(self, other: object) -> bool:
        """일반 list 및 tuple과 원소 단위 동등성을 비교한다."""
        if isinstance(other, list):
            return list(self) == other
        return super().__eq__(other)

    def __ne__(self, other: object) -> bool:
        """일반 list 및 tuple과의 비동등성을 비교한다."""
        return not self.__eq__(other)

    __hash__ = tuple.__hash__


def _freeze_field_value(value: object) -> object:
    if isinstance(value, (list, tuple)):
        return ImmutableList(_freeze_field_value(item) for item in value)
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_field_value(item) for key, item in value.items()})
    return value


@dataclass(frozen=True)
class DuplicateKeyOccurrence:
    """헤더 내 동일 키 중복 선언 위치 값 객체(E-26, Connascence of Position 제거)."""

    field_name: str
    first_line: int
    duplicate_line: int


@dataclass(frozen=True)
class StatusRow:
    """status 하위 명령 표의 단일 행 값 객체(E-25, Connascence of Position 제거)."""

    status: str
    display_path: str
    task: str
    updated_date: str


@dataclass(frozen=True)
class DecodedDocument:
    """원시 바이트와 메타데이터(BOM·개행·UTF-8 유효성·NUL 여부)를 함께 보존하는 문서 표현(E-01/E-02/E-06)."""

    raw_bytes: bytes
    text: str
    has_bom: bool
    line_ending: LineEnding
    is_valid_utf8: bool
    has_nul_bytes: bool


@dataclass(frozen=True)
class HeaderBlock:
    """파일 안 헤더 하나. fields·field_line_numbers는 깊은 불변 뷰로 캡슐화된다(조영호, 오브젝트)."""

    fields: Mapping[str, object]
    start_line: int
    end_line: int
    comment_prefix: str
    field_line_numbers: Mapping[str, int] = field(default_factory=dict)
    duplicate_keys: tuple[DuplicateKeyOccurrence, ...] = ()

    def __post_init__(self) -> None:
        """내부 필드 매핑과 줄 번호 맵을 깊은 불변 뷰로 동결한다."""
        frozen_fields = {key: _freeze_field_value(value) for key, value in self.fields.items()}
        object.__setattr__(self, "fields", MappingProxyType(frozen_fields))
        object.__setattr__(self, "field_line_numbers", MappingProxyType(dict(self.field_line_numbers)))
        object.__setattr__(self, "duplicate_keys", tuple(self.duplicate_keys))

    @property
    def start(self) -> int:
        """헤더 여는 줄 번호의 하위 호환 별칭."""
        return self.start_line

    @property
    def end(self) -> int:
        """헤더 닫는 줄 번호의 하위 호환 별칭."""
        return self.end_line

    @property
    def prefix(self) -> str:
        """주석 접두사의 하위 호환 별칭."""
        return self.comment_prefix

    @property
    def lines(self) -> Mapping[str, int]:
        """필드별 1-based 줄 번호 매핑의 하위 호환 별칭."""
        return self.field_line_numbers


Header = HeaderBlock


@dataclass(frozen=True)
class Finding:
    """규칙 위반 하나. code는 문서·억제에 쓰는 안정된 식별자다."""

    path: str
    line: int
    level: Severity
    code: str
    message: str

    def __post_init__(self) -> None:
        """문자열 진단 수준 입력을 Severity 열거형으로 정규화한다."""
        if not isinstance(self.level, Severity):
            object.__setattr__(self, "level", Severity(self.level))

    def format(self) -> str:
        """컴파일러식 단일 줄 진단 문자열로 포맷한다."""
        return f"{self.path}:{self.line}: {self.level.value}: {self.message} ({self.code})"


@dataclass(frozen=True)
class LintOptions:
    """불변 린트 실행 옵션(주입된 기준 날짜 run_date 포함, E-17)."""

    strict: bool = False
    default_license: str | None = None
    staged: bool = False
    run_date: str | None = None


@dataclass(frozen=True)
class DocumentSnapshot:
    """순수 규칙 엔진에 전달되는 불변 문서 스냅샷(외부 디스크·시계 I/O 없음)."""

    display_path: str
    repo_root: Path
    text: str
    header: HeaderBlock | None = None
    head_text: str | None = None
    notices_text: str | None = None
    oversized: bool = False


@dataclass
class LintContext:
    """기존 테스트·호출자 호환용 컨텍스트 객체. 내부 실행은 불변 DocumentSnapshot으로 변환된다."""

    path: str
    root: Path
    strict: bool = False
    default_license: str | None = None
    header: HeaderBlock | None = None
    text: str = ""
    staged: bool = False
    head_text: str | None = None
    run_date: str | None = None
    notices_text: str | None = None


@dataclass(frozen=True)
class TargetPath:
    """Split Phase 1단계(경로 탐색)의 결과. 본문 바이트를 RAM에 선독하지 않는다(E-14)."""

    repo_relative_path: str
    display_path: str
    filesystem_path: Path
    explicit: bool = False


@dataclass(frozen=True)
class Target:
    """하위 호환용 검사 대상(경로 + 텍스트)."""

    repo_relative_path: str
    display_path: str
    text: str

    @property
    def rel(self) -> str:
        """저장소 루트 기준 상대 POSIX 경로의 하위 호환 별칭."""
        return self.repo_relative_path

    @property
    def display(self) -> str:
        """현재 작업 디렉터리 기준 표시 경로의 하위 호환 별칭."""
        return self.display_path


# --- 유니코드 · 날짜 경계 유틸리티 ---


def parse_date(value: object) -> date | None:
    """헤더 날짜의 날짜 부분. ASCII ISO 형식(YYYY-MM-DD[ HH:MM])이 아니거나 실존하지 않으면 None(E-23)."""
    if not isinstance(value, str) or not DATE_RE.match(value):
        return None
    date_part, _, time_part = value.partition(" ")
    if time_part and not (int(time_part[:2]) < 24 and int(time_part[3:]) < 60):
        return None
    try:
        return date.fromisoformat(date_part)
    except ValueError:
        return None


def is_date_on_day(value: object, target_iso_day: str) -> bool:
    """헤더 날짜 값이 유효한 ASCII ISO 날짜이고 날짜 부분이 target_iso_day와 일치하는지 판정한다(E-17/E-23)."""
    return isinstance(value, str) and parse_date(value) is not None and value[:10] == target_iso_day


def sha256_bytes(data: bytes) -> str:
    """바이트 내용의 SHA-256 16진 다이제스트를 계산한다(TOCTOU 재검증용, E-05)."""
    return hashlib.sha256(data).hexdigest()


def contains_surrogate(value: str) -> bool:
    """RFC 3629 §3 금지 영역인 UTF-16 서러게이트(U+D800..U+DFFF) 포함 여부를 반환한다(E-13)."""
    return any(0xD800 <= ord(character) <= 0xDFFF for character in value)


def contains_nul_byte(value: str) -> bool:
    """경로·CLI 인자에 ValueError와 C 문자열 절단을 유발하는 NUL 바이트 포함 여부를 반환한다(CWE-20)."""
    return "\x00" in value


def sanitize_terminal_text(value: str) -> str:
    """서러게이트와 C0/C1 터미널 제어 시퀀스(ESC·BEL·OSC·CSI 등)를 안전하게 이스케이프한다(E-13, CWE-117/150)."""
    safe_text = (
        value.encode("utf-8", errors="backslashreplace").decode("utf-8")
        if contains_surrogate(value)
        else value
    )
    return _TERMINAL_CONTROL_RE.sub(lambda match: f"\\x{ord(match.group(0)):02x}", safe_text)  # ---- 3


def display_width(text: str) -> int:
    """Unicode UAX #11 동아시아 전각 폭과 조합문자·한글 NFD 자모(0폭)를 반영한 터미널 표시 폭을 계산한다(E-25)."""
    normalized = unicodedata.normalize("NFC", text)
    total_width = 0
    for character in normalized:
        code_point = ord(character)
        if (
            unicodedata.combining(character)
            or unicodedata.category(character) in ("Mn", "Me", "Cf")
            or (0x1160 <= code_point <= 0x11FF)
            or (0xD7B0 <= code_point <= 0xD7FF)
        ):
            continue
        total_width += 2 if unicodedata.east_asian_width(character) in ("W", "F") else 1
    return total_width


def pad_display_width(text: str, target_width: int) -> str:
    """전각·조합문자를 고려해 오른쪽에 공백을 채워 열 정렬을 맞춘다(E-25)."""
    padding = max(0, target_width - display_width(text))
    return text + (" " * padding)


# ======== 노트 ========
# 1 ASCII 숫자 전용 DATE_RE
#   설명: Python 기본 re의 \d는 아랍-인도 숫자(٠٩)까지 매치한다. re.ASCII를 명시해 ISO 8601 ASCII 숫자만 허용한다.
#   관련: RFC 3339(https://datatracker.ietf.org/doc/html/rfc3339), test_adversarial_rules.py::TestAdversarialRulesE18ToE28::test_e21_to_e24_blank_markers_ascii_date_and_yaml_quotes
#   개념: 입력 정규화 경계
# 2 엄격한 PEP 263 인코딩 정규식(선형 시간 ReDoS 방어)
#   설명: `# decoding: utf-8 helper` 같은 일반 주석을 PEP 263 선언으로 오인하지 않도록 경계를 강제하고, 인접 `[ \t]*` 중첩을 제거해 50KB 적대적 줄에서도 O(N)으로 판정한다.
#   관련: PEP 263(https://peps.python.org/pep-0263/), CWE-1333, test_adversarial_rules.py::TestAdversarialRulesE18ToE28::test_e25_to_e28_display_width_duplicates_cli_mutex_and_pep263, test_round5_security_regressions.py
#   개념: 방어적 선형 파싱
# 3 터미널 제어 시퀀스 중화
#   설명: 신뢰할 수 없는 헤더 값·파일명의 ESC/BEL/OSC/CSI C0·C1 제어 바이트와 서러게이트를 이스케이프해 NO_COLOR=1 환경에서도 터미널 이스케이프 주입을 차단한다.
#   관련: CWE-117, CWE-150, Tom Long(굳코드 배드코드), https://no-color.org/, test_round5_security_regressions.py
#   개념: 출력 중화
