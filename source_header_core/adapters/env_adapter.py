# ---
# title: source_header_core/adapters/env_adapter
# description: OS 프로세스 환경 변수(os.environ) 조회 Driven Adapter
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 서비스 계층(MetadataDeriver)이 os.environ.get("USER")를 직접 호출해 클린 아키텍처 DIP
#   (Robert C. Martin, 클린 소프트웨어; Tom Hombergs, 만들면서 배우는 클린 아키텍처)를 깨뜨렸다.
#   환경 변수 접근을 EnvironmentPort 어댑터로 격리해 순수 인메모리 테스트와 계층 순수성을 보장한다.
# [동작] 입력: 환경 변수 키 이름과 선택적 기본값 → 처리: 현재 프로세스의 os.environ 조회 → 출력: str | None.
# [확인] test_properties_and_regressions.py · test_round2_regressions.py(가상 환경 주입 검증)로 검증한다.
# [한계] 읽기 전용 조회만 제공하며 프로세스 환경 변수를 변경하지 않는다.
"""OS 프로세스 환경 변수(os.environ) 조회 Driven Adapter 모듈."""

from __future__ import annotations

import os


class SystemEnvironment:
    """실제 프로세스 os.environ을 조회하는 EnvironmentPort 구현체."""

    def get(self, key: str, default: str | None = None) -> str | None:
        """현재 프로세스 환경 변수에서 key를 조회하고 없으면 default를 반환한다."""
        return os.environ.get(key, default)
