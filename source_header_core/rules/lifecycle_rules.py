# ---
# title: source_header_core/rules/lifecycle_rules
# description: 상태 전이 필수 필드(B1~B3) 및 수명주기 날짜 순서(B4) 순수 규칙
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Python 3.10+ 전용 itertools.pairwise 사용으로 시스템 Python 3.9(decision-26)에서 ImportError가 발생했고,
#   공백 문자열 reviewers/superseded_by가 B1/B3를 우회(E-21)했다. Extract Module(Martin Fowler, 리팩터링 2판)과
#   DocumentStatus 열거형(Neal Ford, 소프트웨어 아키텍처 The Hard Parts)으로 수명주기 규칙을 분리했다.
# [동작] 입력: 불변 DocumentSnapshot · LintOptions → 처리: DocumentStatus 기반 review/published/deprecated/archived
#   필수 필드 공백 인식 검증(B1~B3) 및 created<=reviewed<=published<=deprecated, created<=updated 날짜 순서 검증(B4)
#   → 출력: list[Finding].
# [확인] test_source_header.py::TestLintLifecycle · test_stateful_models.py(SM-4) · test_ast_mutation.py ·
#   test_adversarial_rules.py(E-21) · test_metamorphic_differential_pairwise.py(DT-4/PW-3)로 검증한다.
# [한계] 날짜 비교는 날짜 단위(YYYY-MM-DD)로만 수행하며 같은 날 HH:MM 차이는 위반으로 보지 않는다.
"""상태 전이 필수 필드(B1~B3) 및 수명주기 날짜 순서(B4) 순수 린트 규칙 모듈."""

from __future__ import annotations

from source_header_core.model import (
    DATE_FIELDS,
    DocumentSnapshot,
    DocumentStatus,
    Finding,
    LintOptions,
    Severity,
)
from source_header_core.rules.schema_rules import (
    build_finding,
    is_field_blank,
    parse_date,
)

_REVIEWED_STATUSES = frozenset(
    {
        DocumentStatus.REVIEW.value,
        DocumentStatus.PUBLISHED.value,
        DocumentStatus.DEPRECATED.value,
        DocumentStatus.ARCHIVED.value,
    }
)
_RETIRED_STATUSES = frozenset(
    {
        DocumentStatus.DEPRECATED.value,
        DocumentStatus.ARCHIVED.value,
    }
)


def _adjacent_pairs(items: list[str]) -> list[tuple[str, str]]:
    """Python 3.9 호환 인접 쌍 생성기(itertools.pairwise 대체, dev-toolchain decision-26)."""
    return [(items[index], items[index + 1]) for index in range(len(items) - 1)]  # ---- 1


def rule_lifecycle(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """B1~B3 상태별 필수 근거 필드(reviewers, reviewed_date, published_date, deprecated_date, superseded_by)."""
    _ = options
    fields = snapshot.header.fields
    status_value = fields.get("status")
    findings: list[Finding] = []
    if status_value in _REVIEWED_STATUSES and is_field_blank(fields, "reviewers"):
        findings.append(
            build_finding(snapshot, "status", Severity.ERROR, "B1", f"status '{status_value}' requires reviewers")
        )
    if status_value == DocumentStatus.PUBLISHED.value:
        for required_field in ("reviewed_date", "published_date"):
            if is_field_blank(fields, required_field):
                findings.append(
                    build_finding(
                        snapshot, "status", Severity.ERROR, "B2", f"status 'published' requires {required_field}"
                    )
                )
    if status_value in _RETIRED_STATUSES:
        for required_field in ("deprecated_date", "superseded_by"):
            if is_field_blank(fields, required_field):
                findings.append(
                    build_finding(
                        snapshot,
                        "status",
                        Severity.ERROR,
                        "B3",
                        f"status '{status_value}' requires {required_field}",
                    )
                )
    return findings


def rule_date_order(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """B4 수명주기 날짜 단조 증가 순서(created <= reviewed <= published <= deprecated, created <= updated)."""
    _ = options
    fields = snapshot.header.fields
    parsed_dates = {}
    for date_field in DATE_FIELDS:
        parsed = parse_date(fields.get(date_field))
        if parsed is not None:
            parsed_dates[date_field] = parsed
    lifecycle_chain = [
        date_field
        for date_field in ("created_date", "reviewed_date", "published_date", "deprecated_date")
        if date_field in parsed_dates
    ]
    date_pairs = _adjacent_pairs(lifecycle_chain)
    if "created_date" in parsed_dates and "updated_date" in parsed_dates:
        date_pairs.append(("created_date", "updated_date"))
    return [
        build_finding(
            snapshot,
            later_field,
            Severity.ERROR,
            "B4",
            f"{later_field} ({parsed_dates[later_field]}) is before {earlier_field} ({parsed_dates[earlier_field]})",
        )
        for earlier_field, later_field in date_pairs
        if parsed_dates[later_field] < parsed_dates[earlier_field]
    ]


# ======== 노트 ========
# 1 Python 3.9 호환 인접 쌍 순회
#   설명: itertools.pairwise는 Python 3.10에 도입되어 macOS 기본 /usr/bin/python3(3.9.6)에서 ImportError를 일으킨다.
#   관련: dev-toolchain decision-26, https://docs.python.org/3/library/itertools.html#itertools.pairwise, test_metamorphic_differential_pairwise.py::TestDifferentialOracles::test_dt4_differential_python39_vs_current_python
#   개념: 런타임 하위 호환성
