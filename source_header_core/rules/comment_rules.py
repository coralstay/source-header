# ---
# title: source_header_core/rules/comment_rules
# description: 헤더 직후 4절([왜][동작][확인][한계], Q001) 및 본문 노트 표식(---- N, N001) 순수 규칙
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 rule_markers가 헤더 내부·다중 줄 문자열 안의 `# ---- 1`을 본문 표식으로 오탐하고, 유니코드 숫자(١)를
#   통과시키며, 단독 CR(\r)을 정규화하지 못했다(E-22). Extract Module(Martin Fowler, 리팩터링 2판)과
#   Python tokenize/re.ASCII(https://docs.python.org/3/library/re.html)로 헤더 이후 주석 문맥만 정밀 검사한다.
# [동작] 입력: DocumentSnapshot · LintOptions → 처리: BOM/CR 정규화 후 닫는 헤더 직후 4절 순서 검사(Q001),
#   헤더 이후 본문(.py는 tokenize.COMMENT, 타 언어는 주석 문맥 re.ASCII) 표식과 하단 노트를 자릿수 상한(<=9자리,
#   CWE-20 Python 4300자리 int DoS 방어)으로 변환해 1:1 검사(N001) → 출력: list[Finding].
# [확인] test_source_header.py::TestFourSections · test_adversarial_rules.py(E-22) ·
#   test_metamorphic_differential_pairwise.py(MR-1/MR-2/PW-3) ·
#   test_round4_rules_and_parsers.py · test_round5_security_regressions.py로 검증한다.
# [한계] 비-Python 언어의 다중 줄 블록 문자열 리터럴 내부까지 완전한 언어 파서를 두지는 않으며,
#   oversized(거대 파일 상한 초과) 문서는 OOM 방지를 위해 N001 본문 전체 스캔을 건너뛴다(E-14).
"""헤더 직후 4절(Q001) 및 본문 노트 표식(N001) 순수 린트 규칙 모듈."""

from __future__ import annotations

import io
import re
import tokenize
from pathlib import PurePath

from source_header_core.codec import split_bom, split_document_lines
from source_header_core.model import (
    NOTES_DIVIDER,
    SECTION_EXEMPT,
    SECTION_TAGS,
    DocumentSnapshot,
    Finding,
    LintOptions,
)
from source_header_core.rules.schema_rules import strict_or_warning_severity

MAX_MARKER_DIGITS = 9
OVERSIZED_MARKER_SENTINEL = -1


def _parse_bounded_marker_number(raw_digits: str) -> int:
    """자릿수 상한(<=9자리)을 강제해 Python 4300자리 int 문자열 변환 ValueError DoS를 차단한다(CWE-20)."""
    if len(raw_digits) > MAX_MARKER_DIGITS:
        return OVERSIZED_MARKER_SENTINEL  # ---- 1
    return int(raw_digits)


def extract_section_tags(lines: list[str], start_index: int, comment_prefix: str) -> list[str]:
    """start_index(0-based)부터 이어지는 `<prefix> [이름]` 절 이름 목록. 이어지는 줄은 `<prefix>   `."""
    found_tags: list[str] = []
    section_header_re = re.compile(rf"^{re.escape(comment_prefix)} \[([^\]]+)\]")
    for raw_line in lines[start_index:]:
        line = raw_line.rstrip("\r")
        tag_match = section_header_re.match(line)
        if tag_match:
            found_tags.append(tag_match.group(1))
        elif found_tags and line.startswith(comment_prefix + "   "):
            continue
        else:
            break
    return found_tags


def rule_sections(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """Q001 닫는 헤더 줄 바로 다음에 [왜] [동작] [확인] [한계] 4절이 정해진 순서로 있어야 한다."""
    header = snapshot.header
    if not header.comment_prefix or PurePath(snapshot.display_path).suffix.lower() in SECTION_EXEMPT:
        return []
    _, normalized_text = split_bom(snapshot.text)
    lines, _ = split_document_lines(normalized_text)
    tags = extract_section_tags(lines, header.end_line, header.comment_prefix)
    if tags[: len(SECTION_TAGS)] == list(SECTION_TAGS):
        return []
    expected_tags_display = " ".join(f"[{tag}]" for tag in SECTION_TAGS)
    return [
        Finding(
            path=snapshot.display_path,
            line=header.end_line + 1,
            level=strict_or_warning_severity(options),
            code="Q001",
            message=f"sections {expected_tags_display} must follow the header in this order (found: {tags or 'none'})",
        )
    ]


def _extract_python_comment_markers(body_text: str) -> list[int] | None:
    """Python tokenize로 실제 COMMENT 토큰 끝의 `# ---- N`만 추출해 docstring/문자열 오탐을 차단한다(E-22)."""
    marker_comment_re = re.compile(r"^# ---- (\d+)[ \t]*$", re.ASCII)
    markers: list[int] = []
    try:
        for token_info in tokenize.generate_tokens(io.StringIO(body_text).readline):
            if token_info.type != tokenize.COMMENT:
                continue
            comment_match = marker_comment_re.match(token_info.string)
            if comment_match:
                markers.append(_parse_bounded_marker_number(comment_match.group(1)))
    except (tokenize.TokenError, IndentationError):
        return None
    return markers  # ---- 2


def _extract_body_markers(body_text: str, display_path: str, comment_prefix: str) -> list[int]:
    """언어별 본문(헤더 이후)에서 ASCII `---- N` 표식 번호 목록을 추출한다(E-22)."""
    if PurePath(display_path).suffix.lower() == ".py":
        tokenized_markers = _extract_python_comment_markers(body_text)
        if tokenized_markers is not None:
            return tokenized_markers
    marker_re = re.compile(rf"{re.escape(comment_prefix)} ---- (\d+)[ \t]*$", re.MULTILINE | re.ASCII)
    return [_parse_bounded_marker_number(marker_number) for marker_number in marker_re.findall(body_text)]


def rule_note_markers(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """N001 헤더 이후 본문의 줄 끝 `---- N` 표식이 1..n 연속이고 하단 노트와 1:1인지 검사한다(E-22)."""
    header = snapshot.header
    comment_prefix = header.comment_prefix
    if not comment_prefix or snapshot.oversized:
        return []
    _, text_without_bom = split_bom(snapshot.text)
    normalized_text = text_without_bom.replace("\r\n", "\n").replace("\r", "\n")
    post_header_text = "\n".join(normalized_text.split("\n")[header.end_line :])
    divider_re = re.compile(
        rf"^{re.escape(comment_prefix)} {re.escape(NOTES_DIVIDER)}[ \t]*$",
        re.MULTILINE,
    )
    divider_matches = list(divider_re.finditer(post_header_text))
    notes_start_offset = divider_matches[-1].start() if divider_matches else len(post_header_text)
    body_section = post_header_text[:notes_start_offset]
    notes_section = post_header_text[notes_start_offset:]
    body_marker_numbers = _extract_body_markers(body_section, snapshot.display_path, comment_prefix)
    note_entry_re = re.compile(rf"^{re.escape(comment_prefix)} (\d+) \S", re.MULTILINE | re.ASCII)
    note_entry_numbers = [_parse_bounded_marker_number(entry_number) for entry_number in note_entry_re.findall(notes_section)]
    if not body_marker_numbers and not note_entry_numbers:
        return []
    expected_sequence = list(range(1, len(body_marker_numbers) + 1))
    if body_marker_numbers == expected_sequence and note_entry_numbers == expected_sequence:
        return []
    return [
        Finding(
            path=snapshot.display_path,
            line=header.start_line,
            level=strict_or_warning_severity(options),
            code="N001",
            message=(
                "note markers must run 1..n top to bottom and match the notes 1:1 "
                f"(markers {body_marker_numbers}, notes {note_entry_numbers})"
            ),
        )
    ]


# ======== 노트 ========
# 1 과대 자릿수 표식 DoS 방어
#   설명: Python 3.10.7+의 int 4300자리 문자열 변환 제한(ValueError) 크래시를 막기 위해 9자리를 넘는 숫자 토큰은 비연속 센티넬(-1)로 매핑해 N001로 안전 보고한다.
#   관련: CWE-20, CWE-755, Tom Long(굳코드 배드코드), test_round4_rules_and_parsers.py::TestRound4CommentRulesMutationKillers, test_round5_security_regressions.py
#   개념: 방어적 입력 경계
# 2 Python tokenize 기반 주석 표식 필터링
#   설명: docstring이나 멀티라인 문자열 내부의 `# ---- 1`은 tokenize.STRING으로 분류되어 제외되고, 실제 코드 줄 끝 주석(tokenize.COMMENT)만 N001 대상으로 집계된다.
#   관련: https://docs.python.org/3/library/tokenize.html, test_adversarial_rules.py::TestAdversarialRulesE18ToE28::test_e21_to_e24_blank_markers_ascii_date_and_yaml_quotes
#   개념: 구문 문맥 인식 파싱
