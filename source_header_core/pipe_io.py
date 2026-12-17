# ---
# title: source_header_core/pipe_io
# description: AE-01 · AE-09 명령줄 간 파이프 전용 입출력(JSON/NDJSON 봉투 렌더링 및 stdin 경로·JSON 파이프 파서)
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-17'
# ---
# [왜] 기존 source-header는 사람용 텍스트 출력만 제공해 타 명령줄 도구(dev-toolchain · cli-audit · jq · 오케스트레이터)와
#   파이프로 구조화 데이터를 주고받을 수 없었다. engineering-baselines AE-01 · AE-09(명령줄 간 파이프 전용 통신 제약)에 따라
#   표준 RFC 8259 JSON/NDJSON 봉투 직렬화와 유계 stdin 파이프 파싱을 순수 모듈로 분리한다.
# [동작] 입력: Finding·StatusRow 시퀀스 또는 stdin 텍스트 스트림 →
#   처리: schema_version=1 · tool="source-header" · verdict · summary · items 봉투 직렬화,
#   유계(2 MiB) stdin 읽기 및 일반 줄 경로 / JSON 봉투 items / NDJSON 객체에서 path·relative_path 추출 →
#   출력: RFC 8259 UTF-8 JSON/NDJSON 문자열 또는 경로 튜플(OS/서브프로세스 직접 호출 0건)
# [확인] test_pipe_io_contract.py · test_architectural_fitness.py(FF-01~FF-08 · SDP 무역전) · cli-audit --pipe-probe로 검증한다.
# [한계] stdin --files-from 입력은 최대 2 MiB(2,097,152 바이트)로 제한하며 초과 시 ConfigError로 안전하게 거부한다.
"""AE-01/AE-09 명령줄 간 파이프 JSON/NDJSON 입출력 순수 모듈."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import TextIO

from source_header_core.model import (
    ConfigError,
    Finding,
    Severity,
    StatusRow,
    contains_nul_byte,
    contains_surrogate,
)

PIPE_SCHEMA_VERSION = 1
PIPE_TOOL_NAME = "source-header"
MAX_PIPE_STDIN_BYTES = 2 * 1024 * 1024


def _serialize_finding(finding: Finding) -> dict[str, object]:
    return {
        "path": finding.path,
        "line": finding.line,
        "level": finding.level.value,
        "code": finding.code,
        "message": finding.message,
    }


def _serialize_status_row(row: StatusRow) -> dict[str, object]:
    return {
        "status": row.status,
        "path": row.display_path,
        "task": row.task,
        "updated_date": row.updated_date,
    }


def format_lint_json(findings: Sequence[Finding], *, strict: bool, failed: bool) -> str:
    """Lint 진단 결과를 AE-01 표준 RFC 8259 JSON 봉투로 직렬화한다."""
    error_count = sum(1 for item in findings if item.level is Severity.ERROR)
    warning_count = sum(1 for item in findings if item.level is Severity.WARNING)
    if failed or error_count > 0:
        verdict = "FAIL"
    elif warning_count > 0:
        verdict = "WARN"
    else:
        verdict = "PASS"
    payload = {
        "schema_version": PIPE_SCHEMA_VERSION,
        "tool": PIPE_TOOL_NAME,
        "command": "lint",
        "strict": strict,
        "verdict": verdict,
        "summary": {
            "total": len(findings),
            "errors": error_count,
            "warnings": warning_count,
        },
        "items": [_serialize_finding(item) for item in findings],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def format_status_json(rows: Sequence[StatusRow]) -> str:
    """Status 수집 결과를 AE-01 표준 RFC 8259 JSON 봉투로 직렬화한다."""
    payload = {
        "schema_version": PIPE_SCHEMA_VERSION,
        "tool": PIPE_TOOL_NAME,
        "command": "status",
        "verdict": "PASS",
        "summary": {"total": len(rows)},
        "items": [_serialize_status_row(row) for row in rows],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def format_status_ndjson_record(row: StatusRow) -> str:
    """단일 StatusRow를 줄바꿈 구분 JSON(NDJSON) 1줄로 직렬화한다."""
    record: dict[str, object] = {
        "schema_version": PIPE_SCHEMA_VERSION,
        "tool": PIPE_TOOL_NAME,
        "command": "status",
        "verdict": "PASS",
        **_serialize_status_row(row),
    }
    return json.dumps(record, ensure_ascii=False)


def format_status_ndjson(rows: Sequence[StatusRow]) -> str:
    """Status 수집 결과를 줄바꿈 구분 JSON(NDJSON) 스트림으로 직렬화한다."""
    return "\n".join(format_status_ndjson_record(row) for row in rows)


def _extract_path_from_mapping(record: dict[str, object]) -> str | None:
    for candidate_key in ("path", "relative_path", "rel_path", "file", "file_path"):
        value = record.get(candidate_key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _extract_paths_from_json_object(parsed: object) -> list[str] | None:
    if not isinstance(parsed, dict):
        return None
    for list_key in ("items", "results", "findings"):
        if list_key not in parsed:
            continue
        entries = parsed.get(list_key)
        if not isinstance(entries, list):
            raise ConfigError(
                f"invalid JSON envelope on --from-stdin / --files-from: '{list_key}' must be a list"
            )
        extracted = [
            candidate
            for entry in entries
            if isinstance(entry, dict)
            for candidate in (_extract_path_from_mapping(entry),)
            if candidate is not None
        ]
        return extracted
    single_path = _extract_path_from_mapping(parsed)
    return [single_path] if single_path is not None else []


def _parse_single_pipe_line(line: str) -> str | None:
    if not line:
        return None
    if not line.startswith("{"):
        return line
    try:
        line_object = json.loads(line)
    except json.JSONDecodeError as decode_error:
        raise ConfigError(f"invalid NDJSON line on --files-from stdin: {decode_error.msg}") from decode_error
    if isinstance(line_object, dict):
        return _extract_path_from_mapping(line_object)
    return None


def _parse_pipe_text_to_paths(raw_text: str) -> tuple[str, ...]:
    stripped = raw_text.strip()
    if not stripped:
        return ()
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            parsed = None
        extracted = _extract_paths_from_json_object(parsed)
        if extracted is not None:
            return tuple(dict.fromkeys(extracted))
    paths = [
        candidate
        for raw_line in raw_text.splitlines()
        for candidate in (_parse_single_pipe_line(raw_line.strip()),)
        if candidate is not None
    ]
    return tuple(dict.fromkeys(paths))


def read_pipe_paths(stdin_stream: TextIO, *, max_bytes: int = MAX_PIPE_STDIN_BYTES) -> tuple[str, ...]:
    """Stdin 파이프에서 경로 줄·JSON 봉투·NDJSON 스트림을 유계 읽기해 경로 튜플을 반환한다."""
    chunks: list[str] = []
    total_bytes = 0
    while True:
        try:
            chunk = stdin_stream.read(65536)
        except UnicodeDecodeError as decode_error:
            raise ConfigError(
                f"--from-stdin / --files-from stdin is not valid UTF-8: {decode_error.reason}"
            ) from decode_error
        if not chunk:
            break
        if contains_nul_byte(chunk) or contains_surrogate(chunk):
            raise ConfigError("--from-stdin / --files-from stdin contains invalid NUL or unicode surrogate")
        total_bytes += len(chunk.encode("utf-8"))
        if total_bytes > max_bytes:
            raise ConfigError(f"--from-stdin / --files-from stdin exceeds {max_bytes} bytes limit")
        chunks.append(chunk)
    return _parse_pipe_text_to_paths("".join(chunks))
