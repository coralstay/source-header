# ---
# title: source_header_core/spdx
# description: SPDX 라이선스 식 검증·계열 추출 및 저장소 LICENSE 머리 텍스트 감지 도메인 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 spdx_ids가 WITH 뒤의 예외명까지 라이선스 계열에 섞어 L2 경고를 누락(E-18)하고, valid_spdx가
#   AGPL-3.0-only+·LicenseRef-Custom+를 잘못 허용하며, repo_license가 `SPDX-License-Identifier: MIT OR Apache-2.0`을
#   첫 토큰으로 절단(E-19)했다. Extract Class / Value Object(Martin Fowler, 리팩터링 2판; 조영호, 오브젝트)로
#   SPDX Annex B(https://spdx.github.io/spdx-spec/v3.0.1/annexes/spdx-license-expressions/)와
#   REUSE 3.3(https://reuse.software/spec-3.3/) 규칙을 자율적 도메인 객체로 응집했다.
# [동작] 입력: SPDX 식 문자열 또는 LICENSE 첫머리 텍스트 → 처리: 반복 스택리스 구문 검사(valid_spdx),
#   WITH 예외 분리 계열 추출(extract_spdx_families), 백트래킹 없는 O(N) 선형 SPDX 줄 파싱·본문 문구 시그니처 감지
#   (detect_license_from_head, CWE-1333 방어) → 출력: 유효성 불리언, 라이선스 계열 집합, 감지된 SPDX 식.
# [확인] test_source_header.py::TestLintLicense · test_properties_and_regressions.py(SPDX 500중첩 포함) ·
#   test_adversarial_rules.py(E-18/E-19) · test_metamorphic_differential_pairwise.py(MR-8/DT-2) ·
#   test_round4_rules_and_parsers.py · test_round5_security_regressions.py · test_ast_mutation.py로 검증한다.
# [한계] 오프라인 내장 SPDX_IDS는 자주 쓰는 라이선스 집합이며 목록 외 라이선스는 LicenseRef-로 표기한다.
"""SPDX 라이선스 식 검증·계열 추출 및 저장소 LICENSE 머리 텍스트 감지 도메인 모듈."""

from __future__ import annotations

import re
from dataclasses import dataclass

from source_header_core.model import SPDX_KEY

SPDX_IDS: dict[str, str] = {
    spdx_id.lower(): spdx_id
    for spdx_id in (
        "0BSD",
        "AFL-3.0",
        "AGPL-1.0-only",
        "AGPL-1.0-or-later",
        "AGPL-3.0-only",
        "AGPL-3.0-or-later",
        "Apache-1.1",
        "Apache-2.0",
        "Artistic-2.0",
        "BlueOak-1.0.0",
        "BSD-1-Clause",
        "BSD-2-Clause",
        "BSD-2-Clause-Patent",
        "BSD-3-Clause",
        "BSD-3-Clause-Clear",
        "BSD-4-Clause",
        "BSL-1.0",
        "CC-BY-4.0",
        "CC-BY-SA-4.0",
        "CC-BY-NC-4.0",
        "CC-BY-NC-SA-4.0",
        "CC-BY-ND-4.0",
        "CC0-1.0",
        "CDDL-1.0",
        "CDDL-1.1",
        "CECILL-2.1",
        "EPL-1.0",
        "EPL-2.0",
        "EUPL-1.2",
        "GFDL-1.3-only",
        "GFDL-1.3-or-later",
        "GPL-2.0-only",
        "GPL-2.0-or-later",
        "GPL-3.0-only",
        "GPL-3.0-or-later",
        "ISC",
        "LGPL-2.0-only",
        "LGPL-2.0-or-later",
        "LGPL-2.1-only",
        "LGPL-2.1-or-later",
        "LGPL-3.0-only",
        "LGPL-3.0-or-later",
        "LPPL-1.3c",
        "MIT",
        "MIT-0",
        "MPL-1.1",
        "MPL-2.0",
        "MPL-2.0-no-copyleft-exception",
        "MS-PL",
        "MS-RL",
        "MulanPSL-2.0",
        "NCSA",
        "ODbL-1.0",
        "OFL-1.1",
        "OpenSSL",
        "OSL-3.0",
        "PostgreSQL",
        "PSF-2.0",
        "Python-2.0",
        "Ruby",
        "SSPL-1.0",
        "Unicode-3.0",
        "Unicode-DFS-2016",
        "Unlicense",
        "UPL-1.0",
        "Vim",
        "W3C",
        "WTFPL",
        "X11",
        "Zlib",
        "ZPL-2.1",
        "GPL-2.0",
        "GPL-3.0",
        "LGPL-2.1",
        "LGPL-3.0",
        "AGPL-3.0",
    )
}

SPDX_EXCEPTIONS: set[str] = {
    exception_id.lower()
    for exception_id in (
        "Autoconf-exception-3.0",
        "Bison-exception-2.2",
        "Classpath-exception-2.0",
        "GCC-exception-2.0",
        "GCC-exception-3.1",
        "LLVM-exception",
        "OpenJDK-assembly-exception-1.0",
        "Qt-GPL-exception-1.0",
        "Qt-LGPL-exception-1.1",
        "Font-exception-2.0",
        "Linux-syscall-note",
        "openvpn-openssl-exception",
    )
}

SPDX_TOKEN_RE = re.compile(r"\(|\)|[A-Za-z0-9.+:-]+")
LICENSE_REF_RE = re.compile(r"^(DocumentRef-[A-Za-z0-9.-]+:)?LicenseRef-[A-Za-z0-9.-]+$")

LICENSE_SIGNATURES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("AGPL-3.0-only", ("gnu affero general public license", "version 3")),
    ("LGPL-3.0-only", ("gnu lesser general public license", "version 3")),
    ("LGPL-2.1-only", ("gnu lesser general public license", "version 2.1")),
    ("GPL-3.0-only", ("gnu general public license", "version 3")),
    ("GPL-2.0-only", ("gnu general public license", "version 2")),
    ("Apache-2.0", ("apache license", "version 2.0")),
    ("MPL-2.0", ("mozilla public license", "2.0")),
    ("BSD-3-Clause", ("redistribution and use in source and binary forms", "neither the name")),
    ("BSD-2-Clause", ("redistribution and use in source and binary forms",)),
    ("MIT", ("permission is hereby granted, free of charge",)),
    ("ISC", ("permission to use, copy, modify, and/or distribute this software",)),
    ("Unlicense", ("this is free and unencumbered software",)),
)


def _is_valid_license_identifier(token: str) -> bool:
    """SPDX Annex B 단일 라이선스 식별자 검증: +는 -only/-or-later 및 LicenseRef-에 붙일 수 없다(E-19)."""
    if token.endswith("+"):
        license_id = token[:-1]
        if license_id.lower().endswith(("-only", "-or-later")) or LICENSE_REF_RE.match(license_id):
            return False  # ---- 1
        return license_id.lower() in SPDX_IDS
    return token.lower() in SPDX_IDS or bool(LICENSE_REF_RE.match(token))


def _consume_spdx_atom(tokens: list[str], token_index: int) -> int | None:
    """현재 위치에서 단일 라이선스 원자(id['+'] [WITH exception])를 소비하고 다음 인덱스를 반환한다."""
    token = tokens[token_index]
    if token == ")" or token.upper() in ("AND", "OR", "WITH"):
        return None
    if not _is_valid_license_identifier(token):
        return None
    next_index = token_index + 1
    if next_index < len(tokens) and tokens[next_index].upper() == "WITH":
        exception_index = next_index + 1
        if exception_index >= len(tokens) or tokens[exception_index].lower() not in SPDX_EXCEPTIONS:
            return None
        return exception_index + 1
    return next_index


def valid_spdx(expression: str) -> bool:
    """반복 상태 머신으로 SPDX 라이선스 식을 검증한다(깊은 괄호 중첩에도 RecursionError 없음)."""
    if not isinstance(expression, str) or SPDX_TOKEN_RE.sub("", expression).strip():
        return False
    tokens = SPDX_TOKEN_RE.findall(expression)
    token_index = 0
    paren_depth = 0
    expect_atom = True
    while token_index < len(tokens):
        token = tokens[token_index]
        if expect_atom:
            if token == "(":
                paren_depth += 1
                token_index += 1
                continue
            advanced = _consume_spdx_atom(tokens, token_index)
            if advanced is None:
                return False
            token_index = advanced
            expect_atom = False
            continue
        if token == ")":
            paren_depth -= 1
            if paren_depth < 0:
                return False
            token_index += 1
        elif token.upper() in ("AND", "OR"):
            token_index += 1
            expect_atom = True
        else:
            return False
    return not expect_atom and paren_depth == 0


def extract_spdx_families(expression: str) -> set[str]:
    """SPDX 식에서 라이선스 계열명(-only/-or-later/+ 제거 소문자)만 추출한다. WITH 예외명은 제외한다(E-18)."""
    license_families: set[str] = set()
    skip_exception = False
    for token in SPDX_TOKEN_RE.findall(expression or ""):
        if skip_exception:
            skip_exception = False  # ---- 2
            continue
        if token.upper() == "WITH":
            skip_exception = True
            continue
        if token in "()" or token.upper() in ("AND", "OR"):
            continue
        license_families.add(re.sub(r"(-only|-or-later|\+)$", "", token.lower()))
    return license_families


def _strip_spdx_comment_value(raw_value: str) -> str:
    """SPDX-License-Identifier 뒤 원시 값에서 주석 닫기(*/·-->)와 바깥 따옴표를 O(N)으로 제거한다(CWE-1333)."""
    candidate = raw_value.strip()
    if candidate.endswith("*/"):
        candidate = candidate[:-2].strip()
    elif candidate.endswith("-->"):
        candidate = candidate[:-3].strip()
    if candidate and candidate[0] in ("'", '"'):
        candidate = candidate[1:]
    if candidate and candidate[-1] in ("'", '"'):
        candidate = candidate[:-1]
    return candidate.strip()


def detect_license_from_head(head_text: str) -> str | None:
    """LICENSE 첫머리에서 SPDX-License-Identifier 전체 식 또는 표준 라이선스 문구 시그니처를 O(N)으로 감지한다(E-19)."""
    marker = f"{SPDX_KEY}:"
    for line in head_text.splitlines():
        marker_index = line.find(marker)
        if marker_index == -1:
            continue
        candidate = _strip_spdx_comment_value(line[marker_index + len(marker) :])  # ---- 3
        if valid_spdx(candidate):
            return candidate
    lowered = " ".join(head_text.lower().split())
    for spdx_identifier, signature_phrases in LICENSE_SIGNATURES:
        if all(phrase in lowered for phrase in signature_phrases):
            return spdx_identifier
    return None


@dataclass(frozen=True)
class SpdxExpression:
    """SPDX 라이선스 식 Value Object(조영호, 오브젝트 — 자율적 도메인 객체)."""

    raw_expression: str

    def is_valid(self) -> bool:
        """이 SPDX 라이선스 식의 구문과 식별자 유효성을 반환한다."""
        return valid_spdx(self.raw_expression)

    def license_families(self) -> set[str]:
        """WITH 예외명을 제외한 라이선스 계열명 집합을 반환한다."""
        return extract_spdx_families(self.raw_expression)

    @classmethod
    def parse(cls, expression: str) -> SpdxExpression:
        """원시 SPDX 문자열로부터 불변 SpdxExpression 값 객체를 생성한다."""
        return cls(raw_expression=expression)


# ======== 노트 ========
# 1 SPDX Annex B '+' 연산자 제약
#   설명: SPDX v3.0.1 Annex B에 따라 '+' 연산자는 -only/-or-later 접미사가 없는 구형 ID에만 붙일 수 있으며 LicenseRef-에는 금지된다.
#   관련: SPDX v3.0.1 Annex B(https://spdx.github.io/spdx-spec/v3.0.1/annexes/spdx-license-expressions/), test_adversarial_rules.py(E-19), test_metamorphic_differential_pairwise.py::TestDifferentialOracles::test_dt2_spdx_iterative_matches_ebnf_oracle
#   개념: 문법 불변식
# 2 WITH 예외 토큰 분리
#   설명: `GPL-2.0-only WITH Classpath-exception-2.0`과 `Apache-2.0 WITH Classpath-exception-2.0`이 예외명 교집합으로 L2를 우회하지 않도록 WITH 다음 토큰을 계열 집합에서 제외한다.
#   관련: SPDX v3.0.1 Annex B(https://spdx.github.io/spdx-spec/v3.0.1/annexes/spdx-license-expressions/), source_header_core/rules/license_rules.py(rule_license), test_adversarial_rules.py(E-18)
#   개념: 도메인 정확성
# 3 O(N) 선형 SPDX 머리 줄 파싱
#   설명: 기존 `(.+?)['\"]?\s*(?:\*/|-->)?\s*$` 정규식은 공백 반복+비매칭 종결자에서 O(N^3) ReDoS를 유발했다. 문자열 슬라이싱으로 대체해 항상 O(N)을 보장한다.
#   관련: CWE-1333, Tom Long(굳코드 배드코드), test_round4_rules_and_parsers.py::TestRound4SpdxAndFrontmatterMutationKillers, test_round5_security_regressions.py
#   개념: 결정론적 선형 파싱
