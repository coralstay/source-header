# ---
# title: source_header_core/rules/schema_rules
# description: 헤더 필수·미지·타입·상태·날짜·중복키 순수 스키마 규칙(F001~F006, S001, D001)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 공백 전용 값이나 빈 리스트 원소가 필수 규칙을 통과하고(E-21), 아랍-인도 숫자가 날짜 검증을 우회하며(E-23),
#   중복 키가 첫 줄을 오지목하거나 위치 결합 튜플로 전달되던 결함(E-26, Neal Ford 소프트웨어 아키텍처 The Hard Parts)을
#   고치고, 스키마 규칙을 응집도 높게 분리했다(Kent Beck, 켄트 벡의 Tidy First; Steve McConnell, Code Complete 2).
# [동작] 입력: 불변 DocumentSnapshot · LintOptions → 처리: parse_date(ASCII 전용), is_field_blank(공백/빈 원소,
#   list·tuple·ImmutableList 지원), DuplicateKeyOccurrence 기반 F006 및 F001~F005/S001/D001 순수 검증
#   (YAML 1.2.2 §3.2.1.1 https://yaml.org/spec/1.2.2/) → 출력: list[Finding].
# [확인] test_source_header.py::TestLintFormat · test_adversarial_rules.py(E-21/E-23/E-26) ·
#   test_ast_mutation.py · test_round2_regressions.py로 검증한다.
# [한계] 디스크·시계·Git에 전혀 접근하지 않는 순수 규칙 모듈이다.
"""헤더 필수·미지·타입·상태·날짜·중복키 순수 스키마 규칙(F001~F006, S001, D001) 모듈."""

from __future__ import annotations

from collections.abc import Mapping

from source_header_core.model import (
    DATE_FIELDS,
    LIST_FIELDS,
    OPTIONAL,
    REQUIRED,
    STATUSES,
    DocumentSnapshot,
    Finding,
    LintOptions,
    Severity,
    parse_date,
)


def field_line_number(snapshot: DocumentSnapshot, field_name: str | None = None) -> int:
    """필드가 적힌 1-based 줄 번호. 필드가 없으면 헤더 시작 줄."""
    header = snapshot.header
    if header is None:
        return 1
    if field_name is None:
        return header.start_line
    return header.field_line_numbers.get(field_name, header.start_line)


def build_finding(
    snapshot: DocumentSnapshot,
    field_name: str | None,
    level: Severity,
    code: str,
    message: str,
) -> Finding:
    """규칙 위반 Finding 값 객체를 생성한다."""
    return Finding(
        path=snapshot.display_path,
        line=field_line_number(snapshot, field_name),
        level=level,
        code=code,
        message=message,
    )


def is_field_blank(fields: Mapping[str, object], field_name: str) -> bool:
    """필드가 없거나 공백 문자열이거나 유효 원소가 없는 빈 리스트/튜플인지 판정한다(E-21)."""
    value = fields.get(field_name)
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple)):
        return not value or all(not str(item).strip() for item in value)
    return False


def strict_or_warning_severity(options: LintOptions) -> Severity:
    """--strict면 Severity.ERROR, 기본은 Severity.WARNING을 반환한다."""
    return Severity.ERROR if options.strict else Severity.WARNING


def rule_required(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """F001 필수 필드 누락, F005 빈/공백 전용 필수 값 또는 리스트 내 빈 원소(E-21)."""
    _ = options
    fields = snapshot.header.fields
    findings: list[Finding] = []
    for field_name in REQUIRED:
        if field_name not in fields:
            findings.append(
                build_finding(snapshot, None, Severity.ERROR, "F001", f"required field '{field_name}' is missing")
            )
            continue
        value = fields[field_name]
        if is_field_blank(fields, field_name):
            level = Severity.WARNING if field_name == "description" else Severity.ERROR
            findings.append(build_finding(snapshot, field_name, level, "F005", f"field '{field_name}' is empty"))
        elif isinstance(value, (list, tuple)) and any(not str(item).strip() for item in value):
            findings.append(
                build_finding(
                    snapshot, field_name, Severity.ERROR, "F005", f"field '{field_name}' contains an empty item"
                )
            )
    return findings


def rule_unknown(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """F002 모르는 필드. 기본은 경고, --strict면 오류."""
    level = strict_or_warning_severity(options)
    fields = snapshot.header.fields
    return [
        build_finding(snapshot, field_name, level, "F002", f"unknown field '{field_name}'")
        for field_name in fields
        if field_name not in REQUIRED and field_name not in OPTIONAL
    ]


def rule_types(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """F003 리스트 필드에 비공백 스칼라, F004 스칼라 필드에 리스트."""
    _ = options
    findings: list[Finding] = []
    for field_name, value in snapshot.header.fields.items():
        if field_name in LIST_FIELDS and not isinstance(value, (list, tuple)) and str(value).strip() != "":
            findings.append(
                build_finding(snapshot, field_name, Severity.ERROR, "F003", f"field '{field_name}' must be a list")
            )
        elif (
            field_name not in LIST_FIELDS
            and (field_name in REQUIRED or field_name in OPTIONAL)
            and isinstance(value, (list, tuple))
        ):
            findings.append(
                build_finding(snapshot, field_name, Severity.ERROR, "F004", f"field '{field_name}' must be a scalar")
            )
    return findings


def rule_status(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """S001 status 값이 정해진 다섯 가지가 아님."""
    _ = options
    status_value = snapshot.header.fields.get("status")
    if status_value is None or (isinstance(status_value, str) and not status_value.strip()):
        return []
    if status_value in STATUSES:
        return []
    return [
        build_finding(
            snapshot,
            "status",
            Severity.ERROR,
            "S001",
            f"status '{status_value}' is not one of {', '.join(STATUSES)}",
        )
    ]


def rule_dates(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """D001 날짜 형식(ASCII YYYY-MM-DD[ HH:MM]) 및 실존 날짜."""
    _ = options
    findings: list[Finding] = []
    fields = snapshot.header.fields
    for date_field in DATE_FIELDS:
        value = fields.get(date_field)
        if value is None or isinstance(value, (list, tuple)) or (isinstance(value, str) and not value.strip()):
            continue
        if parse_date(value) is None:
            findings.append(
                build_finding(
                    snapshot,
                    date_field,
                    Severity.ERROR,
                    "D001",
                    f"'{date_field}' must be a real date as YYYY-MM-DD or YYYY-MM-DD HH:MM",
                )
            )
    return findings


def rule_duplicate_keys(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """F006 헤더 내 동일 키 중복 선언 금지(YAML 1.2.2 §3.2.1.1, E-26)."""
    _ = options
    findings: list[Finding] = []
    for occurrence in snapshot.header.duplicate_keys:
        findings.append(
            Finding(
                path=snapshot.display_path,
                line=occurrence.duplicate_line,
                level=Severity.ERROR,
                code="F006",
                message=f"duplicate field '{occurrence.field_name}' (first defined on line {occurrence.first_line})",
            )
        )
    return findings
