# ---
# title: source_header_core/codec
# description: 주석 접두사, BOM·CRLF·CR·바이트 무손실 헤더 추출·렌더·삽입·필드 패치·본문 분리 코덱
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 source-header.py가 universal newlines와 errors='replace'로 CRLF(E-01)·비-UTF-8 바이트(E-02)를
#   영구 파괴하고, UTF-8 BOM을 헤더 누락으로 오탐(E-06), YAML 큰따옴표 \" 이스케이프를 절단(E-24),
#   중복 키 줄 번호를 오지목(E-26), PEP 263 과매칭·U+2028 줄바꿈 누출(E-28) 및 EOF 닫는 `---` 직전 CRLF 삽입 시
#   bare LF 누출 결함을 일으켰다. Extract Module · Split Phase · Replace Primitive with Object
#   (Martin Fowler, 리팩터링 2판; Neal Ford, 소프트웨어 아키텍처 The Hard Parts)로 Layer 1 코덱을 응집했다.
# [동작] 입력: 원시 bytes 또는 str 문서, 파일 경로, 필드 매핑 → 처리: RFC 3629 BOM 분리
#   (https://datatracker.ietf.org/doc/html/rfc3629), PEP 263 인코딩 선언 검증(https://peps.python.org/pep-0263/),
#   YAML 1.2.2 따옴표 주석 제거·유니코드 줄구분자 정화·단독 CR/CRLF 개행 보존(https://yaml.org/spec/1.2.2/ §5.4,
#   Steve McConnell Code Complete 2 Ch.8), frontmatter_compat 파싱, FieldEditPlan 기반 바이트 무손실 헤더 삽입/패치,
#   본문 변경 비교(is_body_unchanged) → 출력: 깊은 불변 HeaderBlock, 렌더·패치된 문서.
# [확인] test_source_header.py · test_properties_and_regressions.py · test_advanced_quality.py(E-01/E-02/E-06) ·
#   test_adversarial_rules.py(E-24/E-26/E-28) · test_ast_mutation.py · test_stateful_models.py(SM-2) ·
#   test_round1_codec_and_staged.py(단독 CR) · test_round2_regressions.py(EOF CRLF 삽입) ·
#   test_round4_codec_model_workspace.py · test_round5_security_regressions.py(구분자 밀수 차단)로 검증한다.
# [한계] 헤더 바이트 자체가 유효하지 않은 UTF-8이거나 파일에 NUL 바이트가 포함된 경우 쓰기 연산은
#   데이터 손상을 막기 위해 EncodingCorruptionError로 Fail-Closed 중단한다.
"""주석 접두사, BOM·CRLF·CR·바이트 무손실 헤더 추출·렌더·삽입·필드 패치·본문 분리 코덱."""

from __future__ import annotations

import codecs
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePath

from source_header_core.frontmatter_compat import KEY_RE, parse_frontmatter
from source_header_core.model import (
    COMMENT_PREFIX,
    DATE_RE,
    ENCODING_RE,
    FIELD_ORDER,
    DecodedDocument,
    DuplicateKeyOccurrence,
    EncodingCorruptionError,
    HeaderBlock,
    LineEnding,
)

UTF8_BOM_BYTES = b"\xef\xbb\xbf"
UTF8_BOM_CHAR = "\ufeff"
# YAML 1.2.2 §5.4 및 Python str.splitlines() 전체 줄 구분자 집합(E-28)
UNICODE_LINE_BREAK_RE = re.compile(r"\r\n|[\r\n\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")  # ---- 1


@dataclass(frozen=True)
class FieldEditPlan:
    """replace_header_field 편집 계획 값 객체(위치 결합 4-튜플 대체)."""

    first_match_index: int | None
    inline_comment: str
    cr_suffix: str
    lines_to_delete: frozenset[int]


def comment_prefix_for(path: str | PurePath) -> str | None:
    """확장자의 주석 접두사. 모르는 형식(JSON 등 주석을 못 다는 파일)은 None."""
    return COMMENT_PREFIX.get(PurePath(str(path)).suffix.lower())


def split_bom(text: str) -> tuple[bool, str]:
    """문서 선두 단일 UTF-8 BOM(U+FEFF)을 분리해 (has_bom, body_without_bom)으로 반환한다(E-06)."""
    if text.startswith(UTF8_BOM_CHAR):
        return True, text[1:]
    return False, text


def detect_line_ending_bytes(raw_bytes: bytes) -> LineEnding:
    """원시 바이트에서 지배적 개행 스타일을 판별한다(E-01)."""
    if b"\r\n" in raw_bytes:
        return LineEnding.CRLF
    if b"\r" in raw_bytes and b"\n" not in raw_bytes:
        return LineEnding.CR
    return LineEnding.LF


def detect_text_separator(text: str) -> str:
    r"""텍스트의 주 줄 구분자(단독 CR 파일은 '\r', LF·CRLF·혼합은 '\n')를 반환한다(YAML 1.2.2 §5.4)."""
    if "\r" in text and "\n" not in text:
        return "\r"
    return "\n"


def split_document_lines(text: str) -> tuple[list[str], str]:
    r"""BOM 제거 후 텍스트를 줄 목록과 원본 줄 구분자('\n' 또는 '\r')로 분리한다(Code Complete 2 Ch.8)."""
    separator = detect_text_separator(text)
    return text.split(separator), separator


def decode_document(raw_bytes: bytes) -> DecodedDocument:
    """원시 바이트를 무손실 메타데이터(BOM·개행·UTF-8 유효성·NUL 여부)와 함께 디코딩한다(E-01/E-02/E-06)."""
    has_bom = raw_bytes.startswith(UTF8_BOM_BYTES)
    has_nul_bytes = b"\x00" in raw_bytes
    line_ending = detect_line_ending_bytes(raw_bytes)
    try:
        decoded_text = raw_bytes.decode("utf-8")
        is_valid_utf8 = True
    except UnicodeDecodeError:
        decoded_text = raw_bytes.decode("utf-8", errors="replace")
        is_valid_utf8 = False
    return DecodedDocument(
        raw_bytes=raw_bytes,
        text=decoded_text,
        has_bom=has_bom,
        line_ending=line_ending,
        is_valid_utf8=is_valid_utf8,
        has_nul_bytes=has_nul_bytes,
    )


def is_encoding_declaration(line: str) -> bool:
    """PEP 263 공식 인코딩 선언 줄인지 실제 코덱 조회까지 교차 검증한다(E-28)."""
    stripped_line = line.rstrip("\r")
    encoding_match = ENCODING_RE.match(stripped_line)
    if encoding_match is None:
        return False
    try:
        codecs.lookup(encoding_match.group(1))
    except LookupError:
        return False
    return True


def _advance_inside_quote(line: str, char_index: int, active_quote: str) -> tuple[int, str | None]:
    r"""따옴표 내부에서 YAML 이스케이프('', \", \\)를 안전하게 건너뛴다(E-24)."""
    current_char = line[char_index]
    if active_quote == "'":
        if current_char == "'" and line[char_index + 1 : char_index + 2] == "'":
            return char_index + 2, active_quote
        if current_char == "'":
            return char_index + 1, None
        return char_index + 1, active_quote
    if current_char == "\\" and char_index + 1 < len(line):
        return char_index + 2, active_quote  # ---- 2
    if current_char == '"':
        return char_index + 1, None
    return char_index + 1, active_quote


def strip_yaml_comment(line: str) -> str:
    r"""따옴표 밖의 YAML 주석(` #...`, `\t#...`, 줄 머리 `#`)을 제거한다(E-24)."""
    if line.lstrip().startswith("#"):
        return ""
    active_quote: str | None = None
    char_index = 0
    while char_index < len(line):
        if active_quote is not None:
            char_index, active_quote = _advance_inside_quote(line, char_index, active_quote)
            continue
        current_char = line[char_index]
        if current_char in "'\"" and (char_index == 0 or line[char_index - 1] in " \t[,:-"):
            active_quote = current_char
        elif current_char == "#" and char_index > 0 and line[char_index - 1] in " \t":
            return line[:char_index].rstrip()
        char_index += 1
    return line


def find_header_start_index(lines: list[str], comment_prefix: str) -> int:
    """헤더가 시작할 수 있는 0-based 줄 인덱스를 반환한다. shebang과 PEP 263 줄을 건너뛴다(E-28)."""
    line_index = 0
    if comment_prefix and line_index < len(lines) and lines[line_index].startswith("#!"):
        line_index += 1
    while (
        comment_prefix == "#"
        and line_index < len(lines)
        and line_index < 2
        and is_encoding_declaration(lines[line_index])
    ):
        line_index += 1
    return line_index


def _strip_comment_prefix(line: str, comment_prefix: str) -> str | None:
    """`<prefix> text`에서 text를 꺼낸다. 접두사가 아니면 None(헤더 밖)."""
    stripped = line.rstrip("\r")
    if not comment_prefix:
        return stripped
    if stripped == comment_prefix:
        return ""
    if stripped.startswith(comment_prefix + " "):
        return stripped[len(comment_prefix) + 1 :]
    return None


def _is_header_delimiter(unprefixed_line: str | None) -> bool:
    """YAML 인라인 주석 제거 후 `---` 구분자 줄인지 판정해 extract_header와 parse_frontmatter 경계를 동기화한다(CWE-436)."""
    return unprefixed_line is not None and strip_yaml_comment(unprefixed_line).strip() == "---"


def find_unclosed_header_line(text: str, path: str | PurePath) -> int | None:
    """헤더 시작 위치에 여는 `---`가 있으면 1-based 줄 번호, 없으면 None(BOM·CR 지원, E-06)."""
    comment_prefix = comment_prefix_for(path)
    if comment_prefix is None:
        return None
    _, normalized_text = split_bom(text)
    lines, _ = split_document_lines(normalized_text)
    start_index = find_header_start_index(lines, comment_prefix)
    if start_index < len(lines) and _is_header_delimiter(_strip_comment_prefix(lines[start_index], comment_prefix)):
        return start_index + 1
    return None


def _collect_field_lines(
    body_entries: list[tuple[int, str]],
) -> tuple[dict[str, int], tuple[DuplicateKeyOccurrence, ...]]:
    """필드별 최종 유효 줄 번호와 중복 키 목록을 수집한다(E-26)."""
    field_line_numbers: dict[str, int] = {}
    first_seen_lines: dict[str, int] = {}
    duplicates: list[DuplicateKeyOccurrence] = []
    for line_number, stripped_line in body_entries:
        key_match = KEY_RE.match(stripped_line)
        if not key_match:
            continue
        field_name = key_match.group(1)
        if field_name in first_seen_lines:
            duplicates.append(
                DuplicateKeyOccurrence(
                    field_name=field_name,
                    first_line=first_seen_lines[field_name],
                    duplicate_line=line_number,
                )
            )
        else:
            first_seen_lines[field_name] = line_number
        # parse_frontmatter가 마지막 값을 채택하므로 줄 번호도 유효 값 줄로 맞춘다(E-26)
        field_line_numbers[field_name] = line_number
    return field_line_numbers, tuple(duplicates)


def extract_header(text: str, path: str | PurePath) -> HeaderBlock | None:
    """파일 텍스트에서 헤더를 찾아 필드와 줄 위치를 돌려준다. 없거나 닫히지 않으면 None(E-06/E-26)."""
    comment_prefix = comment_prefix_for(path)
    if comment_prefix is None:
        return None
    _, normalized_text = split_bom(text)
    lines, _ = split_document_lines(normalized_text)
    open_index = find_header_start_index(lines, comment_prefix)
    if open_index >= len(lines):
        return None
    if not _is_header_delimiter(_strip_comment_prefix(lines[open_index], comment_prefix)):
        return None
    body_entries: list[tuple[int, str]] = []
    for scan_index in range(open_index + 1, len(lines)):
        unprefixed_line = _strip_comment_prefix(lines[scan_index], comment_prefix)
        if unprefixed_line is None:
            return None
        stripped_line = strip_yaml_comment(unprefixed_line)
        if stripped_line.strip() == "---":  # ---- 3
            block = "\n".join(["---", *(entry_text for _, entry_text in body_entries), "---"])
            field_line_numbers, duplicate_keys = _collect_field_lines(body_entries)
            return HeaderBlock(
                fields=parse_frontmatter(block),
                start_line=open_index + 1,
                end_line=scan_index + 1,
                comment_prefix=comment_prefix,
                field_line_numbers=field_line_numbers,
                duplicate_keys=duplicate_keys,
            )
        body_entries.append((scan_index + 1, stripped_line))
    return None


def _has_quote_trigger(value: str) -> bool:
    """YAML 주석 제거기·스칼라 파서가 따옴표 시작으로 해석할 위치가 있는지 판별한다."""
    return any(
        current_char in "'\"" and (char_index == 0 or value[char_index - 1] in " \t[,:-")
        for char_index, current_char in enumerate(value)
    )


def _needs_quote(value: str) -> bool:
    if value == "" or value != value.strip():
        return True
    if value in (">-", ">", "|", "|-") or value[0] in "'\"[{&*!%@`|>":
        return True
    if value.startswith(("- ", "#")) or value == "-" or " #" in value or "\t#" in value:
        return True
    return _has_quote_trigger(value) or bool(DATE_RE.match(value))


def render_scalar(value: str) -> str:
    """YAML 스칼라 한 줄 렌더링. 모든 유니코드 줄 구분자를 공백으로 정화한다(E-28)."""
    single_line_value = UNICODE_LINE_BREAK_RE.sub(" ", value)
    if _needs_quote(single_line_value):
        return "'" + single_line_value.replace("'", "''") + "'"
    return single_line_value


def render_value(value: object) -> str:
    """값 하나를 YAML 스칼라 또는 인라인 리스트로 직렬화한다."""
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(render_scalar(str(item)) for item in value) + "]"
    return render_scalar(str(value))


def render_field_lines(field_name: str, value: object) -> list[str]:
    """필드 하나를 YAML 줄 목록으로 변환한다. 쉼표가 든 리스트는 블록 리스트로 쓴다."""
    if isinstance(value, (list, tuple)) and any("," in str(item) for item in value):
        return [f"{field_name}:", *(f"  - {render_scalar(str(item))}" for item in value)]
    return [f"{field_name}: {render_value(value)}"]


def render_header(fields: Mapping[str, object], comment_prefix: str) -> str:
    """필드를 FIELD_ORDER 고정 순서 헤더 블록 텍스트로 렌더링한다."""
    ordered_keys = [field_name for field_name in FIELD_ORDER if field_name in fields] + [
        field_name for field_name in fields if field_name not in FIELD_ORDER
    ]
    yaml_lines = ["---"]
    for field_name in ordered_keys:
        yaml_lines.extend(render_field_lines(field_name, fields[field_name]))
    yaml_lines.append("---")
    if not comment_prefix:
        return "\n".join(yaml_lines) + "\n"
    return "".join(f"{comment_prefix} {yaml_line}\n" for yaml_line in yaml_lines)


def insert_header(text: str, path: str | PurePath, fields: Mapping[str, object]) -> str:
    """헤더를 BOM·shebang·encoding 줄 바로 뒤에 끼워 넣는다(CRLF·CR·BOM 보존, E-01/E-06)."""
    has_bom, body_text = split_bom(text)
    comment_prefix = comment_prefix_for(path) or ""
    lines, separator = split_document_lines(body_text)
    insert_index = find_header_start_index(lines, comment_prefix)
    cr_suffix = "\r" if separator == "\n" and "\r\n" in body_text else ""
    header_block_lines = [
        rendered_line + cr_suffix
        for rendered_line in render_header(fields, comment_prefix).rstrip("\n").split("\n")
    ]
    joined = separator.join(lines[:insert_index] + header_block_lines + lines[insert_index:])
    return (UTF8_BOM_CHAR + joined) if has_bom else joined


def insert_header_bytes(raw_bytes: bytes, path: str | PurePath, fields: Mapping[str, object]) -> bytes:
    """바이트 수준에서 헤더를 삽입해 본문의 CRLF·CR과 비-UTF-8 바이트를 100% 무손실 보존한다(E-01/E-02/E-06)."""
    if b"\x00" in raw_bytes:
        raise EncodingCorruptionError("binary file containing NUL bytes cannot be modified")
    has_bom = raw_bytes.startswith(UTF8_BOM_BYTES)
    bom_bytes = UTF8_BOM_BYTES if has_bom else b""
    content_bytes = raw_bytes[len(UTF8_BOM_BYTES) :] if has_bom else raw_bytes
    comment_prefix = comment_prefix_for(path) or ""
    line_ending = detect_line_ending_bytes(content_bytes)
    line_ending_bytes = line_ending.value.encode("ascii")
    split_separator = b"\r" if line_ending is LineEnding.CR else b"\n"
    byte_lines = content_bytes.split(split_separator)
    head_preview = [line_bytes.decode("utf-8", errors="replace") for line_bytes in byte_lines[:3]]
    insert_index = find_header_start_index(head_preview, comment_prefix)
    rendered_text = render_header(fields, comment_prefix)
    rendered_bytes = rendered_text.replace("\n", line_ending.value).encode("utf-8")
    if not content_bytes:
        return bom_bytes + rendered_bytes
    before_bytes = split_separator.join(byte_lines[:insert_index])
    after_bytes = split_separator.join(byte_lines[insert_index:])
    if insert_index == 0:
        return bom_bytes + rendered_bytes + after_bytes
    if insert_index >= len(byte_lines):
        return bom_bytes + before_bytes + line_ending_bytes + rendered_bytes
    return bom_bytes + before_bytes + split_separator + rendered_bytes + after_bytes


def extract_body_without_header(text: str, path: str | PurePath) -> str:
    """헤더 줄만 뺀 나머지 본문을 반환한다(BOM·CR 보존, E-06)."""
    header = extract_header(text, path)
    if header is None:
        return text
    has_bom, body_text = split_bom(text)
    lines, separator = split_document_lines(body_text)
    remaining = separator.join(lines[: header.start_line - 1] + lines[header.end_line :])
    return (UTF8_BOM_CHAR + remaining) if has_bom else remaining


def is_body_unchanged(head_text: str | None, current_text: str, path: str | PurePath) -> bool:
    """HEAD 문서와 현재 문서의 헤더 제외 본문이 동일한지 판정한다(B8/fix 공용 SSOT)."""
    if head_text is None:
        return False
    return extract_body_without_header(head_text, path) == extract_body_without_header(current_text, path)


def _header_uses_crlf(lines: list[str], header: HeaderBlock) -> bool:
    """헤더 구간(여는 `---` 포함)에 CR 접미사가 있는지 판정한다(EOF 닫는 `---` CRLF 보존, E-01)."""
    return any(lines[line_index].endswith("\r") for line_index in range(header.start_line - 1, header.end_line))


def _locate_field_edits(
    lines: list[str],
    header: HeaderBlock,
    target_field: str,
) -> FieldEditPlan:
    """replace_header_field용 기존 키 위치·설명 주석·개행 접미사·삭제 줄 집합을 계산한다."""
    first_match_index: int | None = None
    inline_comment = ""
    cr_suffix = "\r" if _header_uses_crlf(lines, header) else ""
    lines_to_delete: set[int] = set()
    active_field: str | None = None
    for line_index in range(header.start_line, header.end_line - 1):
        unprefixed = _strip_comment_prefix(lines[line_index], header.comment_prefix) or ""
        stripped = strip_yaml_comment(unprefixed)
        key_match = KEY_RE.match(stripped)
        if key_match:
            active_field = key_match.group(1)
            if active_field != target_field:
                continue
            if first_match_index is None:
                first_match_index = line_index
                inline_comment = unprefixed[len(stripped) :]
                cr_suffix = "\r" if lines[line_index].endswith("\r") else ""
            else:
                lines_to_delete.add(line_index)
        elif active_field == target_field and stripped.strip():
            lines_to_delete.add(line_index)
    return FieldEditPlan(
        first_match_index=first_match_index,
        inline_comment=inline_comment,
        cr_suffix=cr_suffix,
        lines_to_delete=frozenset(lines_to_delete),
    )


def replace_header_field(text: str, path: str | PurePath, field_name: str, value: object) -> str:
    """헤더의 특정 필드 한 줄만 갱신한다. 다른 줄·설명 주석·BOM·CRLF·CR을 보존한다(E-01/E-06)."""
    header = extract_header(text, path)
    if header is None:
        return text
    has_bom, body_text = split_bom(text)
    lines, separator = split_document_lines(body_text)
    comment_lead = f"{header.comment_prefix} " if header.comment_prefix else ""
    rendered_lines = render_field_lines(field_name, value)
    edit_plan = _locate_field_edits(lines, header, field_name)
    replacement_lines = [
        comment_lead + rendered_lines[0] + edit_plan.inline_comment + edit_plan.cr_suffix,
        *(comment_lead + extra_line + edit_plan.cr_suffix for extra_line in rendered_lines[1:]),
    ]
    if edit_plan.first_match_index is not None:
        updated_lines: list[str] = []
        for line_index, original_line in enumerate(lines):
            if line_index == edit_plan.first_match_index:
                updated_lines.extend(replacement_lines)
            elif line_index not in edit_plan.lines_to_delete:
                updated_lines.append(original_line)
        result_text = separator.join(updated_lines)
    else:
        lines[header.end_line - 1 : header.end_line - 1] = replacement_lines
        result_text = separator.join(lines)
    return (UTF8_BOM_CHAR + result_text) if has_bom else result_text


def replace_header_field_bytes(raw_bytes: bytes, path: str | PurePath, field_name: str, value: object) -> bytes:
    """바이트 수준에서 헤더 구간만 UTF-8 검증 후 패치해 본문 원시 바이트를 100% 보존한다(E-01/E-02/E-06)."""
    if b"\x00" in raw_bytes:
        raise EncodingCorruptionError("binary file containing NUL bytes cannot be modified")
    has_bom = raw_bytes.startswith(UTF8_BOM_BYTES)
    bom_bytes = UTF8_BOM_BYTES if has_bom else b""
    content_bytes = raw_bytes[len(UTF8_BOM_BYTES) :] if has_bom else raw_bytes
    decoded_preview = content_bytes.decode("utf-8", errors="replace")
    header = extract_header(decoded_preview, path)
    if header is None:
        return raw_bytes
    line_ending = detect_line_ending_bytes(content_bytes)
    split_separator = b"\r" if line_ending is LineEnding.CR else b"\n"
    byte_lines = content_bytes.split(split_separator)
    header_start_index = header.start_line - 1
    header_end_index = header.end_line
    header_chunk_bytes = split_separator.join(byte_lines[header_start_index:header_end_index])
    try:
        header_utf8_text = header_chunk_bytes.decode("utf-8")
    except UnicodeDecodeError as decode_error:
        raise EncodingCorruptionError(f"header block contains invalid UTF-8: {decode_error}") from decode_error  # ---- 4
    patched_header_text = replace_header_field(header_utf8_text, path, field_name, value)
    patched_header_bytes = patched_header_text.encode("utf-8")
    reassembled = split_separator.join(
        [*byte_lines[:header_start_index], patched_header_bytes, *byte_lines[header_end_index:]]
    )
    return bom_bytes + reassembled


# ======== 노트 ========
# 1 유니코드 전체 줄 구분자 정화
#   설명: Python str.splitlines()는 \u2028, \u2029, \x0b, \x0c, \x1c-\x1e, \x85를 줄 경계로 나눈다. 모두 공백 치환해 단일 줄 불변식을 보장한다.
#   관련: YAML 1.2.2 §5.4(https://yaml.org/spec/1.2.2/), test_adversarial_rules.py::TestAdversarialRulesE18ToE28::test_e25_to_e28_display_width_duplicates_cli_mutex_and_pep263
#   개념: 불변식
# 2 큰따옴표 백슬래시 이스케이프 처리
#   설명: YAML 1.2.2 §7.3.1 큰따옴표 문자열 내 \" 및 \\ 이스케이프를 건너뛰어 값 내부 # 문자가 주석으로 잘리지 않게 한다.
#   관련: YAML 1.2.2 §7.3.1(https://yaml.org/spec/1.2.2/), test_adversarial_rules.py::TestAdversarialRulesE18ToE28::test_e21_to_e24_blank_markers_ascii_date_and_yaml_quotes
#   개념: 상태 머신 파싱
# 3 프론트매터 닫기 구분자 동기화(CWE-436 밀수 차단)
#   설명: `# --- # comment` 줄에서 YAML 주석을 먼저 제거한 뒤 `---`를 판정해 extract_header와 parse_frontmatter의 헤더 경계가 어긋나 L1/B5/B6/F002가 우회되는 해석 충돌을 원천 차단한다.
#   관련: CWE-436, CWE-94, Tom Long(굳코드 배드코드), test_round4_codec_model_workspace.py::TestRound4CodecMutationKillers, test_round5_security_regressions.py
#   개념: 파서 경계 단일 진실 원천
# 4 바이트 수준 헤더 격리 패치 Fail-Closed
#   설명: 본문에 Latin-1/CP949/원시 바이트가 있어도 본문은 절대 디코딩·재인코딩하지 않고 보존하며, 헤더 영역 자체가 비-UTF-8이면 즉시 수정 거부한다.
#   관련: RFC 3629 §4(https://datatracker.ietf.org/doc/html/rfc3629), PEP 383, test_advanced_quality.py::TestAdversarialEdgeCasesE01ToE16::test_e02_non_utf8_body_preserved_and_non_utf8_header_fail_closed
#   개념: Fail-Closed 데이터 무결성
