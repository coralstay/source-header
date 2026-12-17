# ---
# title: source_header_core/cli_runtime
# description: CLI Driving 계층 전용 터미널 ANSI 색상 정책(ColorPolicy) 및 SIGPIPE/SIGINT 안전 종료 런타임
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 터미널 색상 판정(os.environ · isatty)과 POSIX 파일 디스크립터 SIGPIPE 정리(os.open/dup2/close · sys.stdout/stderr)는
#   CLI Driving 계층의 관심사다. 이를 Layer 1 Driven Ports(ports.py)에서 분리해 SRP와 Driving/Driven 경계
#   (Robert C. Martin, 클린 소프트웨어; Tom Hombergs, 만들면서 배우는 클린 아키텍처; ISO/IEC/IEEE 42010)를 지킨다.
# [동작] 입력: 환경 변수 매핑, stdout/stderr 스트림, CLI 진입 콜백 → 처리: NO_COLOR/TERM=dumb/FORCE_COLOR/스트림별 isatty()
#   판정(https://no-color.org/, https://clig.dev/) 및 BrokenPipeError 시 깨진 fd의 /dev/null 치환·비-0 코드 보존
#   (https://docs.python.org/3/library/signal.html#note-on-sigpipe, POSIX.1-2024) → 출력: 색상 불리언 또는 표준 종료 코드.
# [확인] test_cli_contract.py(NO_COLOR/TERM=dumb PTY · SIGPIPE) · test_round1_regressions.py(비-TTY stderr ANSI 차단 ·
#   SIGPIPE stdout/stderr/non-fd 회귀) · test_architectural_fitness.py(ports.py OS 무의존성 검증)로 검증한다.
# [한계] POSIX 파일 디스크립터가 없는 메모리 스트림(io.StringIO)에서는 fileno() 예외를 잡아 fd 리다이렉션을 건너뛴다.
"""CLI Driving 계층 전용 터미널 ANSI 색상 정책 및 SIGPIPE/SIGINT 안전 종료 런타임."""

from __future__ import annotations

import io
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TextIO

from source_header_core.model import ExitCode


@dataclass(frozen=True)
class ColorPolicy:
    """no-color.org 및 clig.dev 규약에 따른 ANSI 색상 활성화 판정 정책."""

    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)

    def should_color(self, stream: object) -> bool:
        """NO_COLOR(비공백), TERM=dumb, FORCE_COLOR, 스트림별 독립 isatty() 순으로 판정한다."""
        if self.environ.get("NO_COLOR", "") != "":
            return False  # ---- 1
        if self.environ.get("TERM", "") == "dumb":
            return False
        if self.environ.get("FORCE_COLOR", "") != "":
            return True
        isatty_method = getattr(stream, "isatty", None)
        return bool(isatty_method and isatty_method())


def _silence_stream_descriptor(stream: TextIO | None) -> None:
    """닫힌 파이프(BrokenPipeError) 종료 시 파이썬 최종 flush 오류(rc=120)를 막기 위해 스트림 fd를 /dev/null로 연결한다."""
    if stream is None:
        return
    try:
        stream_descriptor = stream.fileno()
    except (AttributeError, io.UnsupportedOperation, ValueError, OSError):
        return
    try:
        devnull_descriptor = os.open(os.devnull, os.O_WRONLY)
    except OSError:
        return
    try:
        os.dup2(devnull_descriptor, stream_descriptor)
    except OSError:
        pass
    finally:
        os.close(devnull_descriptor)


def _flush_or_silence_stream(stream: TextIO | None) -> bool:
    """스트림을 flush하고 BrokenPipeError 시 해당 fd를 /dev/null로 돌려 재발을 차단한다."""
    if stream is None:
        return False
    try:
        stream.flush()
        return False
    except BrokenPipeError:
        _silence_stream_descriptor(stream)
        return True


def _flush_standard_streams() -> bool:
    """stdout과 stderr를 모두 점검해 깨진 파이프가 하나라도 있으면 True를 반환한다."""
    stdout_broken = _flush_or_silence_stream(sys.stdout)
    stderr_broken = _flush_or_silence_stream(sys.stderr)
    return stdout_broken or stderr_broken


def _exit_code_on_broken_pipe(raw_code: object) -> int:
    """BrokenPipeError 정리 시 비-0 SystemExit 코드는 보존하고 0/None은 BROKEN_PIPE(141)로 반환한다."""
    if raw_code is None:
        return int(ExitCode.BROKEN_PIPE)
    if isinstance(raw_code, int):
        return int(raw_code) if raw_code != 0 else int(ExitCode.BROKEN_PIPE)
    return int(ExitCode.ERROR)


def run_with_clean_sigpipe(entry_point: Callable[[], int]) -> int:
    """조기 파이프 종료(SIGPIPE/BrokenPipeError, SystemExit 포함)와 SIGINT 시 트레이스백 없이 종료한다(EC-04)."""
    try:
        exit_code = entry_point()
        if _flush_standard_streams():
            return exit_code if exit_code != int(ExitCode.OK) else int(ExitCode.BROKEN_PIPE)
        return exit_code
    except SystemExit as system_exit:
        if _flush_standard_streams():
            return _exit_code_on_broken_pipe(system_exit.code)
        raise
    except BrokenPipeError:
        _flush_standard_streams()
        return int(ExitCode.BROKEN_PIPE)  # ---- 2
    except KeyboardInterrupt:
        return int(ExitCode.INTERRUPTED)


# ======== 노트 ========
# 1 no-color.org 비공백 규칙
#   설명: NO_COLOR가 빈 문자열("")이면 무시하고, 비공백 값(예: "1", "0")이 설정된 경우에만 색상을 끈다.
#   관련: https://no-color.org/, https://clig.dev/, test_cli_contract.py::TestCrossRepoCliContract::test_no_color_and_dumb_term_pty_emit_zero_ansi
#   개념: 횡단 CLI 계약
# 2 Python 공식 SIGPIPE 정리 패턴
#   설명: 파이프 소비자가 먼저 닫혀 BrokenPipeError가 나면 stdout·stderr 중 깨진 파일 디스크립터를 /dev/null로 돌려 파이썬 종료 시점 flush 오류(rc=120)를 차단하고, 비-0 오류 코드는 보존하되 그 외는 POSIX SIGPIPE 종료 코드(141)를 반환한다.
#   관련: https://docs.python.org/3/library/signal.html#note-on-sigpipe, POSIX.1-2024, https://clig.dev/, Daniel J. Barrett(Efficient Linux at the Command Line)
#   개념: POSIX 파이프라인 안전성
