# ---
# title: source_header_core/rules/engine
# description: 개방-폐쇄 원칙(OCP) 기반 순수 린트 규칙 레지스트리 및 무상태 RuleEngine 오케스트레이터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 규칙 오케스트레이터가 rules/__init__.py 배럴에 즉시 임포트되어 있어 단일 규칙 모듈(schema_rules 등)을 임포트할 때도
#   모든 형제 규칙과 코덱이 강제 적재되었고, services -> rules -> license_rules 간 SDP 역전이 발생했다
#   (Robert C. Martin, 클린 소프트웨어 ADP/SDP; Neal Ford, 소프트웨어 아키텍처 The Hard Parts).
#   오케스트레이터를 전용 모듈 engine.py로 분리하고 DocumentLinter 프로토콜을 구현해 안정 의존성 방향을 회복했다.
# [동작] 입력: 불변 DocumentSnapshot · LintOptions → 처리: 헤더 추출(H001/H002 단락 차단) 후 DEFAULT_RULES
#   순차 실행(부수효과 0) → 출력: list[Finding].
# [확인] test_source_header.py · test_properties_and_regressions.py · test_round2_regressions.py ·
#   test_architectural_fitness.py(SDP 무역전)로 검증한다.
# [한계] 순수 도메인 엔진이므로 THIRD_PARTY_NOTICES 텍스트와 기준 날짜(run_date)는 호출부(서비스·파사드)가 주입한다.
"""개방-폐쇄 원칙(OCP) 기반 순수 린트 규칙 레지스트리 및 무상태 RuleEngine 오케스트레이터."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from source_header_core.codec import extract_header, find_unclosed_header_line
from source_header_core.model import DocumentSnapshot, Finding, LintOptions, Severity
from source_header_core.ports import LintRule
from source_header_core.rules.comment_rules import rule_note_markers, rule_sections
from source_header_core.rules.freshness_rules import rule_updated_date_freshness
from source_header_core.rules.license_rules import rule_license, rule_upstream
from source_header_core.rules.lifecycle_rules import rule_date_order, rule_lifecycle
from source_header_core.rules.schema_rules import (
    rule_dates,
    rule_duplicate_keys,
    rule_required,
    rule_status,
    rule_types,
    rule_unknown,
)

DEFAULT_RULES: tuple[LintRule, ...] = (
    rule_required,
    rule_unknown,
    rule_types,
    rule_status,
    rule_dates,
    rule_duplicate_keys,
    rule_lifecycle,
    rule_date_order,
    rule_license,
    rule_upstream,
    rule_updated_date_freshness,
    rule_sections,
    rule_note_markers,
)


class RuleEngine:
    """무상태 린트 규칙 실행기(DocumentLinter 프로토콜 구현). 호출자 객체를 절대 변이하지 않는다."""

    def __init__(self, rules: Sequence[LintRule] = DEFAULT_RULES) -> None:
        """실행할 순수 린트 규칙 시퀀스를 불변 튜플로 저장한다."""
        self._rules = tuple(rules)

    def lint_document(self, snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
        """단일 불변 문서 스냅샷에 모든 규칙을 적용한다. 헤더 부재 시 H001/H002만 보고한다."""
        header = snapshot.header
        if header is None:
            header = extract_header(snapshot.text, snapshot.display_path)
        if header is None:
            opened_line = find_unclosed_header_line(snapshot.text, snapshot.display_path)
            if opened_line is not None:
                return [
                    Finding(
                        snapshot.display_path,
                        opened_line,
                        Severity.ERROR,
                        "H002",
                        "header block is not closed",
                    )
                ]
            return [
                Finding(
                    snapshot.display_path,
                    1,
                    Severity.ERROR,
                    "H001",
                    "source header is missing",
                )
            ]
        resolved_snapshot = replace(snapshot, header=header)
        findings: list[Finding] = []
        for rule in self._rules:
            findings.extend(rule(resolved_snapshot, options))
        return findings


def lint_document(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """기본 규칙 세트로 불변 문서 스냅샷을 검사하는 편의 함수."""
    return RuleEngine(DEFAULT_RULES).lint_document(snapshot, options)
