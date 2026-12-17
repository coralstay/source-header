# ---
# title: source_header_core/adapters
# description: PEP 562 지연 재수출을 제공하는 Git · 파일시스템 · 시계 · 환경 Driven Adapter 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 어댑터 패키지 __init__.py의 즉시(eager) 임포트는 단일 어댑터(clock_adapter 등)를 가져올 때도 subprocess와
#   tempfile을 강제 적재하고 SDP 역전을 유발한다(PEP 562; Robert C. Martin, 클린 소프트웨어 SDP).
# [동작] 입력: 어댑터 패키지 속성 접근 → 처리: PEP 562 __getattr__로 요청된 어댑터 모듈만 지연 적재 → 출력: 어댑터 클래스·함수.
# [확인] test_architectural_fitness.py(지연 임포트 격리 · SDP 무역전 · arch-fitness --strict)로 검증한다.
# [한계] Layer 3 어댑터 패키지는 ports와 model에만 의존하며 상위 services/cli를 알지 않는다.
"""PEP 562 지연 재수출을 제공하는 Git · 파일시스템 · 시계 · 환경 Driven Adapter 패키지."""

from __future__ import annotations

import importlib

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "FrozenSystemClock": ("source_header_core.adapters.clock_adapter", "FrozenSystemClock"),
    "GitGateway": ("source_header_core.adapters.git_adapter", "GitGateway"),
    "LocalFileSystem": ("source_header_core.adapters.fs_adapter", "LocalFileSystem"),
    "SystemEnvironment": ("source_header_core.adapters.env_adapter", "SystemEnvironment"),
    "format_current_timestamp_like": ("source_header_core.adapters.clock_adapter", "format_current_timestamp_like"),
    "local_today_iso": ("source_header_core.adapters.clock_adapter", "local_today_iso"),
}

__all__ = [
    "FrozenSystemClock",
    "GitGateway",
    "LocalFileSystem",
    "SystemEnvironment",
    "format_current_timestamp_like",
    "local_today_iso",
]


def __getattr__(name: str) -> object:
    """요청된 어댑터 심볼을 원 소속 어댑터 모듈에서 지연 적재한다."""
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    value = getattr(importlib.import_module(module_name), attribute_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """공개 지연 재수출을 포함한 어댑터 패키지 속성 목록을 반환한다."""
    return sorted(set(globals()) | set(__all__))
