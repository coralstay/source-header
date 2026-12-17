# ---
# title: source_header_core/rules/freshness_rules
# description: 스테이징 본문 변경 대비 updated_date 최신성 순수 규칙(B8)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 rule_fresh가 전역 today()를 직접 호출해 자정 경계(23:59:59 -> 00:00:00)에 fix 직후 lint가 거짓
#   B8 오류를 일으켰고(E-17), HEAD 본문·오늘 날짜 비교 알고리즘이 services.py와 중복(Connascence of Algorithm,
#   Neal Ford 소프트웨어 아키텍처 The Hard Parts)되었다. Clock Port(Vladimir Khorikov, 유닛 테스팅 단위 테스트;
#   Tom Hombergs, 만들면서 배우는 클린 아키텍처)와 공용 도메인 술어(is_body_unchanged · is_date_on_day)로 통일했다.
# [동작] 입력: DocumentSnapshot(staged 텍스트 · HEAD 텍스트) · LintOptions(staged, run_date) → 처리:
#   공용 is_body_unchanged 및 is_date_on_day로 본문 변경 대비 updated_date 최신성을 검증해 B8 오류 생성 → 출력: list[Finding].
# [확인] test_source_header.py::TestFixStaged · test_concurrency_toctou.py::TestConcurrencyAndToctou::test_ct4_midnight_rollover_clock_consistency_in_hook · test_round2_regressions.py로 검증한다.
# [한계] options.run_date가 None이면 날짜 비교를 생략한다(호출부에서 ClockPort.today_iso()를 반드시 주입해야 한다).
"""스테이징 본문 변경 대비 updated_date 최신성 순수 규칙(B8) 모듈."""

from __future__ import annotations

from source_header_core.codec import is_body_unchanged
from source_header_core.model import (
    DocumentSnapshot,
    Finding,
    LintOptions,
    Severity,
    is_date_on_day,
)
from source_header_core.rules.schema_rules import build_finding, parse_date


def rule_updated_date_freshness(snapshot: DocumentSnapshot, options: LintOptions) -> list[Finding]:
    """B8 (--staged 전용) 본문이 HEAD와 달라졌는데 updated_date가 실행 기준 날짜(run_date)가 아님(E-17)."""
    if not options.staged or not options.run_date:
        return []
    if is_body_unchanged(snapshot.head_text, snapshot.text, snapshot.display_path):
        return []
    updated_value = snapshot.header.fields.get("updated_date")
    if parse_date(updated_value) is None or is_date_on_day(updated_value, options.run_date):
        return []
    return [
        build_finding(
            snapshot,
            "updated_date",
            Severity.ERROR,
            "B8",
            f"content changed but updated_date is {updated_value}; run 'source-header fix --staged'",
        )
    ]
