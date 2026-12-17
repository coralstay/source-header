# ---
# title: source_header_core/rules/license_rules
# description: SPDX 식·REUSE 줄(단일/C 블록/들여쓰기 Markdown 주석)·저장소 라이선스 계열·THIRD_PARTY_NOTICES 순수 규칙(B5, B6, L1, L2)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 rule_upstream이 규칙 내부에서 디스크 I/O를 직접 수행해 도메인 순수성을 해쳤고(Vladimir Khorikov,
#   유닛 테스팅 단위 테스트; Tom Hombergs, 만들면서 배우는 클린 아키텍처), SPDX_LINE_RE가 비고정 검색이라
#   [왜] 문장이나 헤더 인라인 YAML 주석에서 L1 오탐(E-20)을 냈으며, iter_leading_comment_lines가 C 블록 주석(`/* ... */`)과
#   들여쓰기된 Markdown 주석(`  <!-- ... -->`)을 건너뛰어 L1 정규식 분기가 데드코드(Martin Fowler, 리팩터링 2판)가 되었다.
# [동작] 입력: 불변 DocumentSnapshot(사전 적재된 notices_text 포함) · LintOptions → 처리: B5 유효성,
#   C 블록·들여쓰기 HTML 주석을 포함하는 머리 주석 수집 및 백트래킹 없는 O(N) REUSE Spec v3.3 앵커 L1 비교
#   (https://reuse.software/spec-3.3/, CWE-1333 방어), L2 예외 제외 라이선스 계열 교집합 비교,
#   B6 주입된 notices_text 대조 → 출력: list[Finding].
# [확인] test_source_header.py::TestLintLicense · test_adversarial_rules.py(E-18~E-20) ·
#   test_round2_regressions.py(C 블록 주석 및 들여쓰기 Markdown L1 검출) ·
#   test_round4_rules_and_parsers.py · test_round5_security_regressions.py로 검증한다.
# [한계] THIRD_PARTY_NOTICES.md 디스크 읽기는 상위 서비스/어댑터 계층이 수행해 스냅샷에 주입해야 한다.
"""SPDX 식·REUSE 줄·저장소 라이선스 계열·THIRD_PARTY_NOTICES 순수 린트 규칙 모듈."""

from __future__ import annotations

from source_header_core.codec import split_bom, split_document_lines
from source_header_core.model import (
    SPDX_KEY,
    DocumentSnapshot,
    Finding,
    HeaderBlock,
    LintOptions,
    Severity,
)
from source_header_core.rules.schema_rules import build_finding
from source_header_core.spdx import extract_spdx_families, valid_spdx


def _strip_outer_spdx_quotes(raw_value: str) -> str | None:
    """SPDX 주석 값의 양끝 공백과 바깥 단일/이중 따옴표를 O(N)으로 벗기고 비어 있으면 None을 반환한다(CWE-1333)."""
    candidate = raw_value.strip()
    if candidate and candidate[0] in ("'", '"'):
        candidate = candidate[1:]
    if candidate and candidate[-1] in ("'", '"'):
        candidate = candidate[:-1]
    cleaned = candidate.strip()
    return cleaned or None


def _extract_spdx_after_key(comment_body: str, allow_c_closer: bool = False) -> str | None:
    """주석 접두사를 벗긴 문자열이 `SPDX-License-Identifier:`로 시작하면 값을 선형 추출한다."""
    key_prefix = f"{SPDX_KEY}:"
    trimmed = comment_body.lstrip()
    if not trimmed.startswith(key_prefix):
        return None
    remainder = trimmed[len(key_prefix) :].strip()
    if allow_c_closer and remainder.endswith("*/"):
        remainder = remainder[:-2].strip()
    return _strip_outer_spdx_quotes(remainder)


def _extract_anchored_spdx(raw_line: str, comment_prefix: str) -> str | None:
    """REUSE Spec v3.3 주석 줄 머리 앵커 SPDX 값을 백트래킹 없는 O(N) 문자열 파싱으로 추출한다(E-20, CWE-1333)."""
    line = raw_line.rstrip("\r")
    if not comment_prefix:
        stripped = line.strip()
        if not (stripped.startswith("<!--") and stripped.endswith("-->")):
            return None
        return _extract_spdx_after_key(stripped[4:-3])
    if comment_prefix == "//":
        if line.startswith("//"):
            return _extract_spdx_after_key(line[2:])
        stripped = line.strip()
        if stripped.startswith("/*") and stripped.endswith("*/"):
            return _extract_spdx_after_key(stripped[2:-2])
        if stripped.startswith("*"):
            return _extract_spdx_after_key(stripped[1:], allow_c_closer=True)
        return None
    if not line.startswith(comment_prefix):
        return None
    return _extract_spdx_after_key(line[len(comment_prefix) :])


def _open_block_comment(stripped_line: str, comment_prefix: str) -> tuple[bool, str | None]:
    """줄이 C 블록 주석(/*) 또는 Markdown HTML 주석(<!--) 시작인지와 다중 줄 종료 토큰을 반환한다."""
    if not comment_prefix and stripped_line.startswith("<!--"):
        return True, None if "-->" in stripped_line[4:] else "-->"
    if comment_prefix == "//" and stripped_line.startswith("/*"):
        return True, None if "*/" in stripped_line[2:] else "*/"
    return False, None


def iter_leading_comment_lines(text: str, header: HeaderBlock) -> list[tuple[int, str]]:
    """(1-based 줄 번호, 줄) — 파일 머리부터 헤더 뒤에 이어지는 주석 블록 끝까지(C 블록·들여쓰기 HTML 주석 포함)."""
    _, normalized_text = split_bom(text)
    lines, _ = split_document_lines(normalized_text)
    end_index = header.end_line
    block_closer: str | None = None
    while end_index < len(lines):
        raw_line = lines[end_index].rstrip("\r")
        if block_closer is not None:
            end_index += 1
            if block_closer in raw_line:
                block_closer = None
            continue
        if header.comment_prefix and raw_line.startswith(header.comment_prefix):
            end_index += 1
            continue
        opened_block, next_closer = _open_block_comment(raw_line.lstrip(), header.comment_prefix)
        if not opened_block:
            break
        block_closer = next_closer
        end_index += 1
    return list(enumerate(lines[:end_index], start=1))


def _check_spdx_comment_lines(snapshot: DocumentSnapshot, license_expression: str) -> list[Finding]:
    """헤더 내부는 파싱된 필드 값, 헤더 외부는 줄 머리 앵커 REUSE 주석으로 L1을 검사한다(E-20)."""
    header = snapshot.header
    findings: list[Finding] = []
    spdx_field_value = header.fields.get(SPDX_KEY)
    if isinstance(spdx_field_value, str) and spdx_field_value.strip() and spdx_field_value != license_expression:
        findings.append(
            build_finding(
                snapshot,
                SPDX_KEY,
                Severity.ERROR,
                "L1",
                f"{SPDX_KEY} '{spdx_field_value}' differs from license '{license_expression}'",
            )
        )  # ---- 1
    for line_number, raw_line in iter_leading_comment_lines(snapshot.text, header):
        if header.start_line <= line_number <= header.end_line:
            continue
        found_spdx = _extract_anchored_spdx(raw_line, header.comment_prefix)
        if found_spdx is None:
            continue
        if found_spdx != license_expression:
            findings.append(
                Finding(
                    path=snapshot.display_path,
                    line=line_number,
                    level=Severity.ERROR,
                    code="L1",
                    message=f"{SPDX_KEY} '{found_spdx}' differs from license '{license_expression}'",
                )
            )
    return findings


def rule_license(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """B5 SPDX 식 유효성, L1 SPDX-License-Identifier 불일치, L2 저장소 LICENSE와 다른 계열."""
    license_expression = snapshot.header.fields.get("license")
    if not isinstance(license_expression, str) or not license_expression.strip():
        return []
    findings: list[Finding] = []
    if not valid_spdx(license_expression):
        findings.append(
            build_finding(
                snapshot,
                "license",
                Severity.ERROR,
                "B5",
                f"license '{license_expression}' is not an SPDX identifier or expression",
            )
        )
    findings.extend(_check_spdx_comment_lines(snapshot, license_expression))
    if options.default_license and not (
        extract_spdx_families(options.default_license) & extract_spdx_families(license_expression)
    ):
        findings.append(
            build_finding(
                snapshot,
                "license",
                Severity.WARNING,
                "L2",
                f"license '{license_expression}' differs from repository LICENSE ({options.default_license})",
            )
        )
    return findings


def rule_upstream(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """B6 외부 출처(upstream)는 THIRD_PARTY_NOTICES.md 스냅샷에 기재되어 있어야 한다(순수 규칙)."""
    _ = options
    upstream_reference = snapshot.header.fields.get("upstream")
    if not isinstance(upstream_reference, str) or not upstream_reference.strip():
        return []
    notices_content = snapshot.notices_text or ""
    if upstream_reference in notices_content:
        return []
    return [
        build_finding(
            snapshot,
            "upstream",
            Severity.ERROR,
            "B6",
            f"upstream '{upstream_reference}' is not listed in THIRD_PARTY_NOTICES.md",
        )
    ]


# ======== 노트 ========
# 1 헤더 내부/외부 L1 분리 검사 및 O(N) 선형 파싱
#   설명: 헤더 내부는 YAML 주석이 이미 벗겨진 fields[SPDX_KEY]를 비교해 인라인 주석 오탐을 없애고, 헤더 바깥은 백트래킹 정규식 대신 결정론적 문자열 파싱으로 줄 머리 앵커 REUSE 주석을 O(N) 검사한다.
#   관련: REUSE Spec v3.3(https://reuse.software/spec-3.3/), CWE-1333, test_adversarial_rules.py(E-20), test_round2_regressions.py::TestRound2RulesImmutabilityAndCrlf::test_r2_d5_l1_detects_c_block_comments_and_indented_markdown_spdx, test_round5_security_regressions.py
#   개념: 오탐 제거 및 선형 파싱 경계
