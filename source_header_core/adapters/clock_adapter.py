# ---
# title: source_header_core/adapters/clock_adapter
# description: 단일 CLI·훅 실행 동안 기준 시각을 1회 고정하는 FrozenSystemClock 어댑터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 today()·stamp_like()가 호출마다 datetime.now()를 재조회해 23:59:59 -> 00:00:00 자정 경계에서
#   hook pre-commit의 fix와 lint가 서로 다른 날짜를 보며 거짓 B8 실패를 일으켰다(E-17).
#   시간 의존성 주입(Vladimir Khorikov, 유닛 테스팅 단위 테스트; Tom Hombergs, 만들면서 배우는 클린 아키텍처)으로
#   실행 시작 시점의 로컬 시각을 1회 스냅샷 고정했다.
# [동작] 입력: 선택적 초기 datetime → 처리: 로컬 시간대 기준 오늘 ISO 날짜(YYYY-MM-DD)와 기존 형식 보존
#   타임스탬프(YYYY-MM-DD[ HH:MM]) 계산 → 출력: 일관된 날짜·시각 문자열.
# [확인] test_source_header.py · test_concurrency_toctou.py::TestConcurrencyAndToctou::test_ct4_midnight_rollover_clock_consistency_in_hook · test_round2_regressions.py로 검증한다.
# [한계] 실행 중 시스템 시간대가 변경되어도 시작 시점 스냅샷을 유지한다(의도된 일관성 계약).
"""단일 CLI·훅 실행 동안 기준 시각을 1회 고정하는 FrozenSystemClock 어댑터 모듈."""

from __future__ import annotations

from datetime import datetime

from source_header_core.model import parse_date


class FrozenSystemClock:
    """단일 실행 동안 동일한 기준 시각을 반환하는 시계 어댑터(ClockPort 구현체, E-17)."""

    def __init__(self, now: datetime | None = None) -> None:
        """지정 시각 또는 현재 로컬 시각을 스냅샷으로 고정한다."""
        self._frozen_now = now if now is not None else datetime.now().astimezone()

    def today_iso(self) -> str:
        """로컬 시간대 기준 고정된 오늘 날짜(YYYY-MM-DD)."""
        return self._frozen_now.date().isoformat()

    def timestamp_like(self, previous_value: object) -> str:
        """기존 값에 HH:MM이 있었으면 고정 시각의 HH:MM까지, 아니면 YYYY-MM-DD를 반환한다."""
        if isinstance(previous_value, str) and parse_date(previous_value) and " " in previous_value:
            return self._frozen_now.strftime("%Y-%m-%d %H:%M")
        return self.today_iso()


def local_today_iso() -> str:
    """현재 로컬 시간대의 오늘 날짜(YYYY-MM-DD)."""
    return datetime.now().astimezone().date().isoformat()


def format_current_timestamp_like(previous_value: object) -> str:
    """현재 로컬 시각을 기존 날짜 형식에 맞춰 반환한다."""
    return FrozenSystemClock().timestamp_like(previous_value)
