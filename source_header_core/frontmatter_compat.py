# ---
# title: source_header_core/frontmatter_compat
# description: agile-hooks scripts/work_order.py 프론트매터 파서 원본 사본 격리 구역
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Backlog.md 카드를 파싱하는 claude-code-agile-hooks/scripts/work_order.py의 KEY_RE와 parse_frontmatter를
#   1:1 사본 계약(test_parser_matches_agile_hooks)으로 공유한다. 리팩터링 중 전처리(YAML 주석·BOM) 로직이
#   파서 본문에 섞여 드리프트되는 것을 막기 위해 Extract Module + 명시적 경계(Neal Ford, 소프트웨어 아키텍처
#   The Hard Parts; Tom Long, 굳코드 배드코드)로 단독 격리했다.
# [동작] 입력: 주석 접두사와 YAML 설명 주석이 이미 제거된 `---` 프론트매터 텍스트 → 처리: 상류 work_order.py와
#   동일한 키·스칼라·인라인/블록 리스트·다중 줄 파싱 수행 → 출력: dict[str, str | list[str]].
# [확인] test_source_header.py::TestExtractRender::test_parser_matches_agile_hooks 및
#   test_metamorphic_differential_pairwise.py::TestDifferentialOracles::test_dt1_frontmatter_500_fuzzed_matches_agile_hooks로 상류 파서와의 100% 동치를 검증한다.
# [한계] 상류 agile-hooks scripts/work_order.py의 파싱 의미론과 100% 동치를 유지하되(test_parser_matches_agile_hooks · DT-1),
#   순환 복잡도(Code Complete 2 Ch.7/19, FF-03 CC<=12) 준수를 위해 순수 보조 함수로 분해해 유지한다.
"""agile-hooks scripts/work_order.py 프론트매터 파서 원본 사본 격리 모듈."""

from __future__ import annotations

import re

# --- agile-hooks와 의미론을 공유하는 프론트매터 파서(scripts/work_order.py 호환 규약) ---

KEY_RE = re.compile(r"^([A-Za-z_][\w-]*):\s*(.*)$")  # ---- 1


def _unquote_frontmatter_value(value: str) -> str:
    """단일·이중 따옴표 스칼라를 work_order.py와 동일한 규칙으로 벗긴다."""
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1]
    return value


def _parse_frontmatter_value(raw_value: str) -> str | list[str]:
    """키-값 줄의 값 부분을 인라인 리스트, 접힘 블록, 일반 스칼라로 해석한다."""
    if raw_value.startswith("[") and raw_value.endswith("]"):
        inner = raw_value[1:-1].strip()
        return [_unquote_frontmatter_value(entry.strip()) for entry in inner.split(",")] if inner else []
    if raw_value in (">-", ">", "|", "|-"):
        return ""
    return _unquote_frontmatter_value(raw_value)


def _append_frontmatter_continuation(
    fields: dict[str, str | list[str]],
    active_key: str,
    item: str,
) -> None:
    """키 다음 줄의 블록 리스트 항목(`- x`) 또는 접힘 스칼라 이어붙이기를 반영한다."""
    if item == "-" or item.startswith("- "):
        if not isinstance(fields[active_key], list):
            fields[active_key] = []
        fields[active_key].append(_unquote_frontmatter_value(item[2:].strip()))
    elif isinstance(fields[active_key], str):
        fields[active_key] = (fields[active_key] + " " + item).strip()


def parse_frontmatter(text: str) -> dict[str, str | list[str]]:
    """Parse top-level keys of a `---` frontmatter block (work_order.py 호환 부분집합).

    Values are strings or lists for block (`- x`) and inline (`[x, y]`) lists.
    """
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return {}
    fields: dict[str, str | list[str]] = {}
    active_key: str | None = None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key_match = KEY_RE.match(line)
        if key_match:
            active_key = key_match.group(1)
            fields[active_key] = _parse_frontmatter_value(key_match.group(2).strip())
            continue
        item = line.strip()
        if active_key is None or not item:
            continue
        _append_frontmatter_continuation(fields, active_key, item)
    return fields


# ======== 노트 ========
# 1 agile-hooks work_order.py 호환 규약
#   설명: KEY_RE와 parse_frontmatter는 claude-code-agile-hooks/scripts/work_order.py와 100% 동일한 파싱 결과를 보장한다.
#   관련: test_source_header.py::TestExtractRender::test_parser_matches_agile_hooks, test_metamorphic_differential_pairwise.py::TestDifferentialOracles::test_dt1_frontmatter_500_fuzzed_matches_agile_hooks, Steve McConnell(Code Complete 2 Ch.7/19)
#   개념: SSOT 계약 경계
