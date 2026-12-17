# ---
# title: source_header_core/rules
# description: PEP 562 지연 재수출을 제공하는 순수 린트 규칙 하위 패키지 진입점
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 하위 패키지 __init__.py의 즉시(eager) 임포트는 단일 규칙 모듈(schema_rules 등)을 임포트할 때도 모든 형제 모듈과
#   상위 코덱을 연쇄 적재해 계층 격리를 깨고 SDP 역전을 일으킨다(PEP 562; Neal Ford, 소프트웨어 아키텍처 The Hard Parts).
# [동작] 입력: 패키지 속성 접근(`from source_header_core.rules import ...`) → 처리: PEP 562 __getattr__로 요청된 심볼이
#   속한 하위 모듈만 지연 적재 → 출력: 공개 규칙 심볼 및 RuleEngine.
# [확인] test_architectural_fitness.py(하위 모듈 독립 임포트 격리 · SDP 무역전 · arch-fitness --strict)로 검증한다.
# [한계] 정적 분석 도구는 __all__ 목록과 개별 하위 모듈 경로를 함께 참조한다.
"""PEP 562 지연 재수출을 제공하는 순수 린트 규칙 하위 패키지 진입점."""

from __future__ import annotations

import importlib

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "DEFAULT_RULES": ("source_header_core.rules.engine", "DEFAULT_RULES"),
    "LintRule": ("source_header_core.ports", "LintRule"),
    "RuleEngine": ("source_header_core.rules.engine", "RuleEngine"),
    "extract_section_tags": ("source_header_core.rules.comment_rules", "extract_section_tags"),
    "iter_leading_comment_lines": ("source_header_core.rules.license_rules", "iter_leading_comment_lines"),
    "lint_document": ("source_header_core.rules.engine", "lint_document"),
    "parse_date": ("source_header_core.rules.schema_rules", "parse_date"),
    "rule_date_order": ("source_header_core.rules.lifecycle_rules", "rule_date_order"),
    "rule_dates": ("source_header_core.rules.schema_rules", "rule_dates"),
    "rule_duplicate_keys": ("source_header_core.rules.schema_rules", "rule_duplicate_keys"),
    "rule_license": ("source_header_core.rules.license_rules", "rule_license"),
    "rule_lifecycle": ("source_header_core.rules.lifecycle_rules", "rule_lifecycle"),
    "rule_note_markers": ("source_header_core.rules.comment_rules", "rule_note_markers"),
    "rule_required": ("source_header_core.rules.schema_rules", "rule_required"),
    "rule_sections": ("source_header_core.rules.comment_rules", "rule_sections"),
    "rule_status": ("source_header_core.rules.schema_rules", "rule_status"),
    "rule_types": ("source_header_core.rules.schema_rules", "rule_types"),
    "rule_unknown": ("source_header_core.rules.schema_rules", "rule_unknown"),
    "rule_updated_date_freshness": ("source_header_core.rules.freshness_rules", "rule_updated_date_freshness"),
    "rule_upstream": ("source_header_core.rules.license_rules", "rule_upstream"),
}

__all__ = [
    "DEFAULT_RULES",
    "LintRule",
    "RuleEngine",
    "extract_section_tags",
    "iter_leading_comment_lines",
    "lint_document",
    "parse_date",
    "rule_date_order",
    "rule_dates",
    "rule_duplicate_keys",
    "rule_license",
    "rule_lifecycle",
    "rule_note_markers",
    "rule_required",
    "rule_sections",
    "rule_status",
    "rule_types",
    "rule_unknown",
    "rule_updated_date_freshness",
    "rule_upstream",
]


def __getattr__(name: str) -> object:
    """요청된 공개 규칙 심볼을 원 소속 하위 모듈에서 지연 적재한다."""
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    value = getattr(importlib.import_module(module_name), attribute_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """공개 지연 재수출을 포함한 패키지 속성 목록을 반환한다."""
    return sorted(set(globals()) | set(__all__))
