# ---
# title: test_properties_and_regressions
# description: source-header.py 프로퍼티 기반 테스트(Hypothesis/stdlib 이중 호환)와 회귀·멱등성 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 기존 단위·통합 테스트는 고정 샘플 위주여서 탭+주석(`\t#`), 따옴표 상태 탈동기, 다중 줄·블록
#   리스트 `set_field`, CRLF 노트 표식, 중첩 SPDX 재귀 초과, 깨진 심볼릭 링크·비UTF-8 스테이징·닫히지
#   않은 헤더 중복 삽입 같은 경계 결함을 놓쳤다.
# [동작] 준비: importlib 로 source-header.py 를 불러오고 Hypothesis 가 있으면 테스트 메서드에 `@given` 을
#   직접 적용, 없으면 시드 고정 stdlib 생성기(120회)로 같은 불변식을 실행 → 실행: 프로퍼티 9종 + 임시 git
#   저장소 CLI 전 서브커맨드·템플릿 실행 파일 2회 연속 실행 → 단언: 왕복 무손실, 바이트 단위 멱등성,
#   비변이성, 무크래시
# [확인] python3 -m unittest(stdlib 120회), pytest+Hypothesis(활성 @given 120예시 통계 확인),
#   source-header lint --strict, ruff check 로 검증한다.
# [한계] 인프로세스 프로퍼티는 파서·렌더·규칙을 빠르게 검증하며, 실제 git 훅 디스패처(core.hooksPath)
#   설치 연동은 범위 밖이다.
from __future__ import annotations

import functools
import importlib.util
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

try:
    from hypothesis import HealthCheck, given, settings
    from hypothesis import strategies as hyp_strategies

    HAS_HYPOTHESIS = True
except ImportError:  # pragma: no cover - stdlib-only unittest fallback
    HAS_HYPOTHESIS = False

HERE = Path(__file__).resolve().parent
MODULE_PATH = HERE / "source-header.py"
spec = importlib.util.spec_from_file_location("source_header_pbt", MODULE_PATH)
assert spec is not None and spec.loader is not None
sh = importlib.util.module_from_spec(spec)
sys.modules["source_header_pbt"] = sh
spec.loader.exec_module(sh)

FALLBACK_ITERATIONS = 120
TODAY = sh.today()

# 프로퍼티 생성에 쓰는 공통 상수
PREFIX_FILES = (
    ("a.py", "#"),
    ("a.sh", "#"),
    ("a.rb", "#"),
    ("a.ts", "//"),
    ("a.go", "//"),
    ("a.rs", "//"),
    ("a.sql", "--"),
    ("a.lua", "--"),
    ("a.md", ""),
)
EXEMPT_FILES = (("cfg.toml", "#"), ("cfg.yml", "#"), ("cfg.yaml", "#"), ("doc.md", ""))
TRICKY_ALPHABET = "abc0123 \t#'\"[],:-|>!&*@`%\\한글가\u00a0"
SAFE_TEXT_ALPHABET = "abcxyz0123 한글-_./()가나다"
RAW_ALPHABET = "abc0123 \t\r\n#'\"[],:-/\\=()|!@한글\x00"
SPDX_SAMPLE_IDS = (
    "MIT",
    "AGPL-3.0-only",
    "Apache-2.0",
    "BSD-3-Clause",
    "GPL-2.0-or-later",
    "GPL-2.0+",
    "ISC",
    "LicenseRef-Custom-1.0",
    "DocumentRef-doc:LicenseRef-Acme.2",
)
SPDX_SAMPLE_EXCS = (
    "Classpath-exception-2.0",
    "LLVM-exception",
    "GCC-exception-3.1",
)
SPDX_SOUP_TOKENS = (
    "(", ")", "MIT", "Apache-2.0", "AGPL-3.0-only", "GPL-2.0+", "LicenseRef-X",
    "AND", "OR", "WITH", "LLVM-exception", "Bogus-1", "",
)
FIELD_KEYS = ("title", "description", "authors", "labels", "custom_k", "x-1")
SET_FIELD_SHAPES = ("commented", "multiline", "blocklist", "duplicate", "missing")
ALL_NAMES = ("a.py", "a.sh", "a.ts", "a.go", "a.sql", "a.md", "a.toml", "a.bak", "a.json")
BAK_EXTS = (".py.bak", ".sh.bak", ".md.bak", ".ts.bak", ".bak", ".BAK")


def run_cli(args: list[str], cwd: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(MODULE_PATH), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _is_valid_ref_spdx_ident(token: str) -> bool:
    """참조 SPDX 파서의 단일 라이선스 식별자 검증(SPDX Annex B '+' 제약 포함)."""
    if token.endswith("+"):
        base_id = token[:-1]
        if base_id.lower().endswith(("-only", "-or-later")) or sh.LICENSE_REF_RE.match(base_id):
            return False
        return base_id.lower() in sh.SPDX_IDS
    return token.lower() in sh.SPDX_IDS or bool(sh.LICENSE_REF_RE.match(token))


def _ref_recursive_valid_spdx(expr: str) -> bool:
    """기존 재귀 하강 SPDX 문법의 참조 구현(얕은 중첩에서 반복 구현과 동치 확인용)."""
    if not isinstance(expr, str) or sh.SPDX_TOKEN_RE.sub("", expr).strip():
        return False
    tokens = sh.SPDX_TOKEN_RE.findall(expr)
    cursor = 0

    def peek():
        return tokens[cursor] if cursor < len(tokens) else None

    def take():
        nonlocal cursor
        cursor += 1
        return tokens[cursor - 1]

    def atom() -> bool:
        token = peek()
        if token is None:
            return False
        if token == "(":
            take()
            if not or_expr() or peek() != ")":
                return False
            take()
            return True
        if token.upper() in ("AND", "OR", "WITH") or token == ")":
            return False
        take()
        if not _is_valid_ref_spdx_ident(token):
            return False
        if (peek() or "").upper() == "WITH":
            take()
            exception_token = peek()
            if exception_token is None or exception_token.lower() not in sh.SPDX_EXCEPTIONS:
                return False
            take()
        return True

    def and_expr() -> bool:
        if not atom():
            return False
        while (peek() or "").upper() == "AND":
            take()
            if not atom():
                return False
        return True

    def or_expr() -> bool:
        if not and_expr():
            return False
        while (peek() or "").upper() == "OR":
            take()
            if not and_expr():
                return False
        return True

    return or_expr() and cursor == len(tokens)


# --- stdlib 결정적 생성기 (Hypothesis 미설치 환경용 폴백) ---


def _rand_str(rng: random.Random, alphabet: str, min_length: int = 0, max_length: int = 14) -> str:
    length = rng.randint(min_length, max_length)
    return "".join(rng.choice(alphabet) for _ in range(length))


def _rand_fields(rng: random.Random, alphabet: str = TRICKY_ALPHABET) -> dict:
    keys = rng.sample(FIELD_KEYS, rng.randint(1, 5))
    out: dict = {}
    for field_key in keys:
        if rng.random() < 0.45:
            out[field_key] = [_rand_str(rng, alphabet, 0, 10) for _ in range(rng.randint(0, 4))]
        else:
            out[field_key] = _rand_str(rng, alphabet, 0, 14)
    return out


def _rand_valid_spdx(rng: random.Random, depth: int = 0) -> str:
    if depth >= 2 or rng.random() < 0.55:
        ident = rng.choice(SPDX_SAMPLE_IDS)
        if rng.random() < 0.3:
            return f"{ident} WITH {rng.choice(SPDX_SAMPLE_EXCS)}"
        return ident
    op = rng.choice(("AND", "OR", "and", "or"))
    left = _rand_valid_spdx(rng, depth + 1)
    right = _rand_valid_spdx(rng, depth + 1)
    expr = f"{left} {op} {right}"
    return f"({expr})" if rng.random() < 0.5 else expr


def _rand_valid_doc_inputs(rng: random.Random):
    filename, prefix = rng.choice(PREFIX_FILES + EXEMPT_FILES)
    base = date(2024, 1, 1) + timedelta(days=rng.randint(0, 700))
    d_created = base
    d_reviewed = d_created + timedelta(days=rng.randint(0, 30))
    d_published = d_reviewed + timedelta(days=rng.randint(0, 30))
    d_deprecated = d_published + timedelta(days=rng.randint(0, 30))
    d_updated = d_created + timedelta(days=rng.randint(0, 90))

    def fmt(day: date) -> str:
        if rng.random() < 0.35:
            return f"{day.isoformat()} {rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}"
        return day.isoformat()

    status = rng.choice(sh.STATUSES)
    fields: dict = {
        "title": _rand_str(rng, SAFE_TEXT_ALPHABET, 1, 12).strip() or "demo",
        "description": _rand_str(rng, SAFE_TEXT_ALPHABET, 1, 16).strip() or "설명",
        "authors": [
            _rand_str(rng, SAFE_TEXT_ALPHABET, 1, 10).strip() or "coralstay"
            for _ in range(rng.randint(1, 3))
        ],
        "license": _rand_valid_spdx(rng),
        "status": status,
        "created_date": fmt(d_created),
        "updated_date": fmt(d_updated),
    }
    if rng.random() < 0.5:
        fields["task"] = f"TASK-{rng.randint(1, 99)}"
    if rng.random() < 0.4:
        fields["labels"] = ["tool", "한글"]
    if status != "draft":
        fields["reviewers"] = ["reviewer-1"]
    if status == "published":
        fields["reviewed_date"] = fmt(d_reviewed)
        fields["published_date"] = fmt(d_published)
    if status in ("deprecated", "archived"):
        fields["deprecated_date"] = fmt(d_deprecated)
        fields["superseded_by"] = "new_file.py"

    shebang = rng.choice(("", "#!/usr/bin/env python3", "#!/usr/bin/env bash"))
    encoding_line = rng.choice(("", "# -*- coding: utf-8 -*-", "# coding=utf-8"))
    section_conts = [rng.choice(("", "이어지는 설명 한 줄")) for _ in range(4)]
    extra_memo = rng.choice((False, True))
    marker_count = rng.randint(0, 5)
    use_crlf = rng.choice((False, True))
    return (
        filename, prefix, fields, shebang, encoding_line,
        section_conts, extra_memo, marker_count, use_crlf,
    )


def _rand_body_spec(rng: random.Random):
    return (
        rng.choice(("", "#!/usr/bin/env python3", "#!/usr/bin/env bash")),
        rng.choice(("", "# -*- coding: utf-8 -*-", "# coding=utf-8")),
        [
            rng.choice(("", "x = 1", "한글 = '값'", "run()  # ---- 1", "# ======== 노트 ========"))
            for _ in range(rng.randint(0, 5))
        ],
        rng.choice((False, True)),
        rng.choice((False, True)),
    )


def _rand_value(rng: random.Random):
    if rng.random() < 0.45:
        return [_rand_str(rng, TRICKY_ALPHABET, 0, 10) for _ in range(rng.randint(0, 4))]
    return _rand_str(rng, TRICKY_ALPHABET, 0, 14)


# --- Hypothesis / stdlib 이중 호환 데코레이터 ---


def dual_property(seed: int, hyp_strategies_tuple, fallback_draw):
    """Hypothesis가 있으면 메서드에 @given을 직접 부착하고, 없으면 시드 고정 120회 폴백으로 감싼다."""
    if HAS_HYPOTHESIS:
        def decorator(test_func):
            return HYP_SETTINGS(given(*hyp_strategies_tuple)(test_func))

        return decorator

    def decorator(test_func):
        @functools.wraps(test_func)
        def wrapper(self):
            rng = random.Random(seed)
            for _ in range(FALLBACK_ITERATIONS):
                test_func(self, *fallback_draw(rng))

        return wrapper

    return decorator


if HAS_HYPOTHESIS:
    HYP_SETTINGS = settings(
        max_examples=120,
        derandomize=True,
        database=None,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    st_single_line = hyp_strategies.text(alphabet=hyp_strategies.sampled_from(TRICKY_ALPHABET), max_size=14)
    st_multiline = hyp_strategies.text(alphabet=hyp_strategies.sampled_from(TRICKY_ALPHABET + "\r\n"), max_size=14)
    st_val = hyp_strategies.one_of(st_single_line, hyp_strategies.lists(st_single_line, max_size=4))
    st_multiline_val = hyp_strategies.one_of(st_multiline, hyp_strategies.lists(st_multiline, max_size=3))
    st_fields = hyp_strategies.dictionaries(hyp_strategies.sampled_from(FIELD_KEYS), st_val, min_size=1, max_size=5)
    st_multiline_fields = hyp_strategies.dictionaries(
        hyp_strategies.sampled_from(FIELD_KEYS), st_multiline_val, min_size=1, max_size=4
    )
    st_prefix_file = hyp_strategies.sampled_from(PREFIX_FILES)
    st_body_spec = hyp_strategies.tuples(
        hyp_strategies.sampled_from(("", "#!/usr/bin/env python3", "#!/usr/bin/env bash")),
        hyp_strategies.sampled_from(("", "# -*- coding: utf-8 -*-", "# coding=utf-8")),
        hyp_strategies.lists(
            hyp_strategies.sampled_from(("", "x = 1", "한글 = '값'", "run()  # ---- 1", "# ======== 노트 ========")),
            max_size=5,
        ),
        hyp_strategies.booleans(),
        hyp_strategies.booleans(),
    )
    st_spdx_atom = hyp_strategies.one_of(
        hyp_strategies.sampled_from(SPDX_SAMPLE_IDS),
        hyp_strategies.tuples(
            hyp_strategies.sampled_from(SPDX_SAMPLE_IDS),
            hyp_strategies.sampled_from(SPDX_SAMPLE_EXCS),
        ).map(lambda pair: f"{pair[0]} WITH {pair[1]}"),
    )
    st_valid_spdx = hyp_strategies.recursive(
        st_spdx_atom,
        lambda children: hyp_strategies.one_of(
            hyp_strategies.tuples(children, hyp_strategies.sampled_from(("AND", "OR", "and", "or")), children).map(
                lambda triplet: f"{triplet[0]} {triplet[1]} {triplet[2]}"
            ),
            children.map(lambda child: f"({child})"),
        ),
        max_leaves=5,
    )
    st_spdx_soup = hyp_strategies.lists(hyp_strategies.sampled_from(SPDX_SOUP_TOKENS), max_size=12).map(" ".join)
    st_raw_text = hyp_strategies.text(alphabet=hyp_strategies.sampled_from(RAW_ALPHABET), max_size=140)
    st_bak_parts = hyp_strategies.lists(
        hyp_strategies.text(alphabet=hyp_strategies.sampled_from("abc 한글-_ "), min_size=1, max_size=8).map(
            lambda segment: segment.strip() or "d"
        ),
        min_size=1,
        max_size=4,
    )

    @hyp_strategies.composite
    def strategy_valid_doc(draw):
        filename, prefix = draw(hyp_strategies.sampled_from(PREFIX_FILES + EXEMPT_FILES))
        base = draw(hyp_strategies.dates(min_value=date(2020, 1, 1), max_value=date(2030, 1, 1)))
        reviewed_day = base + timedelta(days=draw(hyp_strategies.integers(0, 30)))
        published_day = reviewed_day + timedelta(days=draw(hyp_strategies.integers(0, 30)))
        deprecated_day = published_day + timedelta(days=draw(hyp_strategies.integers(0, 30)))
        updated_day = base + timedelta(days=draw(hyp_strategies.integers(0, 60)))

        def format_day(day: date) -> str:
            if draw(hyp_strategies.booleans()):
                hour = draw(hyp_strategies.integers(0, 23))
                minute = draw(hyp_strategies.integers(0, 59))
                return f"{day.isoformat()} {hour:02d}:{minute:02d}"
            return day.isoformat()

        status = draw(hyp_strategies.sampled_from(sh.STATUSES))
        safe_word = hyp_strategies.text(
            alphabet=hyp_strategies.sampled_from(SAFE_TEXT_ALPHABET), min_size=1, max_size=12
        ).map(lambda word: word.strip() or "val")
        fields: dict = {
            "title": draw(safe_word),
            "description": draw(safe_word),
            "authors": draw(hyp_strategies.lists(safe_word, min_size=1, max_size=3)),
            "license": draw(st_valid_spdx),
            "status": status,
            "created_date": format_day(base),
            "updated_date": format_day(updated_day),
        }
        if draw(hyp_strategies.booleans()):
            fields["task"] = f"TASK-{draw(hyp_strategies.integers(1, 999))}"
        if draw(hyp_strategies.booleans()):
            fields["labels"] = draw(hyp_strategies.lists(safe_word, max_size=3))
        if status != "draft":
            fields["reviewers"] = draw(hyp_strategies.lists(safe_word, min_size=1, max_size=2))
        if status == "published":
            fields["reviewed_date"] = format_day(reviewed_day)
            fields["published_date"] = format_day(published_day)
        if status in ("deprecated", "archived"):
            fields["deprecated_date"] = format_day(deprecated_day)
            fields["superseded_by"] = "successor.py"
        shebang = draw(hyp_strategies.sampled_from(("", "#!/usr/bin/env python3", "#!/usr/bin/env bash")))
        encoding_line = draw(hyp_strategies.sampled_from(("", "# -*- coding: utf-8 -*-", "# coding=utf-8")))
        section_conts = draw(
            hyp_strategies.lists(hyp_strategies.sampled_from(("", "이어지는 설명")), min_size=4, max_size=4)
        )
        extra_memo = draw(hyp_strategies.booleans())
        marker_count = draw(hyp_strategies.integers(0, 5))
        use_crlf = draw(hyp_strategies.booleans())
        return (
            filename, prefix, fields, shebang, encoding_line,
            section_conts, extra_memo, marker_count, use_crlf,
        )
else:  # pragma: no cover - placeholders when Hypothesis is not installed
    st_fields = st_multiline_fields = st_prefix_file = st_body_spec = None
    st_valid_spdx = st_spdx_soup = st_raw_text = st_bak_parts = st_val = None

    def strategy_valid_doc():
        return None


def _strat(*items):
    return items if HAS_HYPOTHESIS else ()


def _build_valid_sections(
    filename: str,
    prefix: str,
    section_conts: list[str],
    extra_memo: bool,
    eol: str,
) -> str:
    if not prefix or Path(filename).suffix.lower() in sh.SECTION_EXEMPT:
        return ""
    parts: list[str] = []
    for index, tag in enumerate(sh.SECTION_TAGS):
        parts.append(f"{prefix} [{tag}] 사실 근거 {index + 1}{eol}")
        if index < len(section_conts) and section_conts[index]:
            parts.append(f"{prefix}   {section_conts[index]}{eol}")
    if extra_memo:
        parts.append(f"{prefix} [설계 메모] 추가 설명{eol}")
    return "".join(parts)


def _build_valid_body_with_notes(prefix: str, marker_count: int, eol: str) -> str:
    if not prefix or marker_count <= 0:
        return "plain_body_line()" + eol
    body_lines = [f"stmt_{num}()  {prefix} ---- {num}" for num in range(1, marker_count + 1)]
    notes_lines = [f"{prefix} {sh.NOTES_DIVIDER}"]
    for num in range(1, marker_count + 1):
        notes_lines.append(f"{prefix} {num} 항목{num}")
        notes_lines.append(f"{prefix}   설명: 근거 {num}")
    return eol.join(body_lines) + eol + eol + eol.join(notes_lines) + eol


def _build_valid_document_text(spec_tuple: tuple) -> tuple[str, dict, str]:
    (
        filename, prefix, fields, shebang, encoding_line,
        section_conts, extra_memo, marker_count, use_crlf,
    ) = spec_tuple
    eol = "\r\n" if use_crlf else "\n"
    head = (shebang + eol if shebang and prefix else "") + (encoding_line + eol if encoding_line and prefix == "#" else "")
    header_block = sh.render_header(fields, prefix)
    if use_crlf:
        header_block = header_block.replace("\n", "\r\n")
    sections = _build_valid_sections(filename, prefix, section_conts, extra_memo, eol)
    body = _build_valid_body_with_notes(prefix, marker_count, eol)
    return filename, fields, head + header_block + sections + body


class TestProperties(unittest.TestCase):
    """Hypothesis 활성 시 @given(120예시), 미설치 시 stdlib 시드 고정 120회 생성기로 실행하는 프로퍼티 테스트."""

    @dual_property(
        20261211,
        _strat(st_fields, st_prefix_file),
        lambda rng: (_rand_fields(rng), rng.choice(PREFIX_FILES)),
    )
    def test_prop_header_roundtrip_and_idempotent(self, fields: dict, pair: tuple[str, str]) -> None:
        filename, prefix = pair
        rendered = sh.render_header(fields, prefix)
        header = sh.extract_header(rendered, filename)
        self.assertIsNotNone(header, f"failed to extract rendered header:\n{rendered!r}")
        self.assertEqual(header.fields, fields)
        self.assertEqual(sh.render_header(header.fields, prefix), rendered)

    @dual_property(
        20261212,
        _strat(st_multiline_fields, st_prefix_file),
        lambda rng: (_rand_fields(rng, TRICKY_ALPHABET + "\r\n"), rng.choice(PREFIX_FILES)),
    )
    def test_prop_multiline_scalar_sanitization(self, raw_fields: dict, pair: tuple[str, str]) -> None:
        filename, prefix = pair
        rendered = sh.render_header(raw_fields, prefix)
        header = sh.extract_header(rendered, filename)
        self.assertIsNotNone(header, f"newline broke rendered header:\n{rendered!r}")
        expected = {
            k: (
                [re.sub(r"\r\n|\r|\n", " ", x) for x in v]
                if isinstance(v, list)
                else re.sub(r"\r\n|\r|\n", " ", v)
            )
            for k, v in raw_fields.items()
        }
        self.assertEqual(header.fields, expected)
        self.assertEqual(sh.render_header(header.fields, prefix), rendered)

    @dual_property(
        20261213,
        _strat(strategy_valid_doc() if HAS_HYPOTHESIS else None),
        lambda rng: (_rand_valid_doc_inputs(rng),),
    )
    def test_prop_valid_document_roundtrip_strict_lint(self, spec_tuple: tuple) -> None:
        filename, fields, doc = _build_valid_document_text(spec_tuple)
        header = sh.extract_header(doc, filename)
        self.assertIsNotNone(header)
        self.assertEqual(header.fields, fields)
        ctx1 = sh.LintContext(path=filename, root=Path("/nonexistent-pbt-root"), strict=True)
        ctx2 = sh.LintContext(path=filename, root=Path("/nonexistent-pbt-root"), strict=True)
        f1 = sh.lint_text(doc, filename, ctx1)
        f2 = sh.lint_text(doc, filename, ctx2)
        self.assertEqual(f1, [], f"unexpected findings on valid doc:\n{doc}")
        self.assertEqual(f1, f2)

    @dual_property(
        20261214,
        _strat(st_prefix_file, st_body_spec, st_fields),
        lambda rng: (rng.choice(PREFIX_FILES), _rand_body_spec(rng), _rand_fields(rng)),
    )
    def test_prop_insert_header_preserves_body_and_idempotent(
        self, pair: tuple[str, str], bspec: tuple, fields: dict
    ) -> None:
        filename, prefix = pair
        shebang, enc, lines, use_crlf, trailing = bspec
        eol = "\r\n" if use_crlf else "\n"
        parts = []
        if shebang and prefix:
            parts.append(shebang)
        if enc and prefix == "#":
            parts.append(enc)
        parts.extend(lines)
        body = eol.join(parts) + (eol if trailing and parts else "")
        if sh.extract_header(body, filename) is not None or sh.header_opened(body, filename) is not None:
            return

        def apply_once(text: str) -> str:
            if sh.extract_header(text, filename) is not None:
                return text
            return sh.insert_header(text, filename, fields)

        once = apply_once(body)
        twice = apply_once(once)
        self.assertEqual(twice, once)
        header = sh.extract_header(once, filename)
        self.assertIsNotNone(header)
        self.assertEqual(header.fields, fields)
        self.assertEqual(sh.body_of(once, filename), body)

    @dual_property(
        20261215,
        _strat(
            st_prefix_file,
            hyp_strategies.sampled_from(SET_FIELD_SHAPES) if HAS_HYPOTHESIS else None,
            st_val,
            hyp_strategies.booleans() if HAS_HYPOTHESIS else None,
        ),
        lambda rng: (
            rng.choice(PREFIX_FILES),
            rng.choice(SET_FIELD_SHAPES),
            _rand_value(rng),
            rng.choice((False, True)),
        ),
    )
    def test_prop_set_field_idempotent_and_preserves_comments(
        self, pair: tuple[str, str], shape: str, new_value, use_crlf: bool
    ) -> None:
        filename, prefix = pair
        eol = "\r\n" if use_crlf else "\n"
        lead = f"{prefix} " if prefix else ""
        if shape == "commented":
            header_lines = [
                f"{lead}---",
                f"{lead}title: orig  # inline note",
                f"{lead}# optional_comment: keep",
                f"{lead}other: keep",
                f"{lead}---",
            ]
        elif shape == "multiline":
            header_lines = [
                f"{lead}---",
                f"{lead}title: >-  # inline note",
                f"{lead}  old line 1",
                f"{lead}  old line 2",
                f"{lead}other: keep",
                f"{lead}---",
            ]
        elif shape == "blocklist":
            header_lines = [
                f"{lead}---",
                f"{lead}title:  # inline note",
                f"{lead}  - old, one",
                f"{lead}  - old two",
                f"{lead}other: keep",
                f"{lead}---",
            ]
        elif shape == "duplicate":
            header_lines = [
                f"{lead}---",
                f"{lead}title: first  # inline note",
                f"{lead}other: keep",
                f"{lead}title: second",
                f"{lead}---",
            ]
        else:
            header_lines = [
                f"{lead}---",
                f"{lead}other: keep",
                f"{lead}---",
            ]
        body = f"body_line()  {lead}---- 1{eol}"
        doc = eol.join(header_lines) + eol + body

        out1 = sh.set_field(doc, filename, "title", new_value)
        out2 = sh.set_field(out1, filename, "title", new_value)
        self.assertEqual(out2, out1)

        header = sh.extract_header(out1, filename)
        self.assertIsNotNone(header)
        self.assertEqual(header.fields, {"title": new_value, "other": "keep"})
        if shape != "missing":
            self.assertIn("# inline note", out1)
        if shape == "commented":
            self.assertIn("optional_comment: keep", out1)
        self.assertEqual(sh.body_of(out1, filename), body)
        if use_crlf:
            self.assertTrue(all(line.endswith("\r") for line in out1.split("\n")[:-1]))

    @dual_property(
        20261216,
        _strat(st_raw_text, hyp_strategies.sampled_from(ALL_NAMES) if HAS_HYPOTHESIS else None),
        lambda rng: (_rand_str(rng, RAW_ALPHABET, 0, 140), rng.choice(ALL_NAMES)),
    )
    def test_prop_arbitrary_text_no_crash_and_deterministic(self, text: str, filename: str) -> None:
        _ = sh.extract_header(text, filename)
        _ = sh.header_opened(text, filename)
        _ = sh.body_of(text, filename)
        for line in text.split("\n")[:20]:
            _ = sh.strip_yaml_comment(line)
        context_first = sh.LintContext(path=filename, root=Path("/nonexistent-pbt-root"), strict=False, default_license="MIT")
        context_second = sh.LintContext(path=filename, root=Path("/nonexistent-pbt-root"), strict=False, default_license="MIT")
        f_a = sh.lint_text(text, filename, context_first)
        f_b = sh.lint_text(text, filename, context_second)
        self.assertEqual(f_a, f_b)
        context_strict = sh.LintContext(path=filename, root=Path("/nonexistent-pbt-root"), strict=True, default_license="MIT")
        f_s = sh.lint_text(text, filename, context_strict)
        self.assertIsInstance(f_s, list)
        for finding in f_s:
            self.assertIsInstance(finding.format(), str)

    @dual_property(
        20261217,
        _strat(st_valid_spdx),
        lambda rng: (_rand_valid_spdx(rng),),
    )
    def test_prop_valid_spdx_soundness(self, expr: str) -> None:
        self.assertTrue(sh.valid_spdx(expr), expr)
        self.assertTrue(_ref_recursive_valid_spdx(expr), expr)

    @dual_property(
        20261218,
        _strat(st_spdx_soup),
        lambda rng: (" ".join(rng.choice(SPDX_SOUP_TOKENS) for _ in range(rng.randint(0, 12))),),
    )
    def test_prop_spdx_iterative_matches_recursive_reference(self, expr: str) -> None:
        self.assertEqual(sh.valid_spdx(expr), _ref_recursive_valid_spdx(expr), expr)

    @dual_property(
        20261219,
        _strat(st_bak_parts, hyp_strategies.sampled_from(BAK_EXTS) if HAS_HYPOTHESIS else None),
        lambda rng: (
            [_rand_str(rng, "abc 한글-_ ", 1, 8).strip() or "d" for _ in range(rng.randint(1, 4))],
            rng.choice(BAK_EXTS),
        ),
    )
    def test_prop_bak_files_never_selected(self, parts: list[str], ext: str) -> None:
        workspace = sh.Workspace(
            cwd=HERE,
            root=HERE,
            include=[sh.glob_re("**")],
            exclude=[sh.glob_re(".git/**")],
        )
        rel = "/".join(parts) + ext
        self.assertIsNone(sh.prefix_for(rel))
        self.assertFalse(workspace.selected(rel))


class TestRegressions(unittest.TestCase):
    """실제 발견·수정한 멱등성·파싱·경계 결함의 회귀 테스트."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        empty = self.tmp.parent / f"{self.tmp.name}.gitconfig"
        empty.write_text("", encoding="utf-8")
        self.addCleanup(empty.unlink, missing_ok=True)
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": str(empty), "GIT_CONFIG_NOSYSTEM": "1"}

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args], cwd=self.tmp, capture_output=True, text=True, env=self.env, check=True
        )

    def init_git(self) -> None:
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "tester")
        self.git("config", "user.email", "tester@example.com")
        self.git("config", "commit.gpgsign", "false")

    def test_regression_tab_hash_and_quote_desync(self) -> None:
        for fields in (
            {"title": "foo\t#bar"},
            {"authors": ["a\t#b", "c"]},
            {"authors": ["a 'b", "c #d"]},
            {"authors": ["a:'b", "c #d"]},
            {"authors": ['a["b', "c #d"]},
        ):
            with self.subTest(fields=fields):
                rendered = sh.render_header(fields, "#")
                header = sh.extract_header(rendered, "a.py")
                self.assertIsNotNone(header)
                self.assertEqual(header.fields, fields)
                self.assertEqual(sh.render_header(header.fields, "#"), rendered)
        tmpl = "# ---\n# title: example  # 필수 · str\n# ---\n"
        out = sh.set_field(tmpl, "a.py", "title", "foo 'bar")
        self.assertEqual(sh.extract_header(out, "a.py").fields, {"title": "foo 'bar"})
        self.assertIn("# 필수 · str", out)
        self.assertEqual(sh.set_field(out, "a.py", "title", "foo 'bar"), out)

    def test_regression_newline_in_scalar_and_new_cli(self) -> None:
        rendered = sh.render_header({"title": "a\nimport os", "description": "x\r\ny"}, "#")
        header = sh.extract_header(rendered, "a.py")
        self.assertIsNotNone(header)
        self.assertEqual(header.fields, {"title": "a import os", "description": "x y"})
        self.init_git()
        result = run_cli(["new", "safe.py", "--title", "a\nb", "--description", "d1\nd2", "--license", "MIT"],
                         self.tmp, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        lint = run_cli(["lint", "--strict", "safe.py"], self.tmp, env=self.env)
        self.assertEqual((lint.returncode, lint.stdout), (0, ""))

    def test_regression_set_field_multiline_blocklist_comma_and_crlf(self) -> None:
        ml = "# ---\r\n# title: a\r\n# updated_date: >-\r\n#   2026-10-01\r\n# ---\r\nprint(1)\r\n"
        out = sh.set_field(ml, "a.py", "updated_date", "2026-12-11")
        self.assertEqual(sh.extract_header(out, "a.py").fields, {"title": "a", "updated_date": "2026-12-11"})
        self.assertEqual(sh.set_field(out, "a.py", "updated_date", "2026-12-11"), out)
        self.assertTrue(all(ln.endswith("\r") for ln in out.split("\n")[:-1]))

        lst = "# ---\n# authors: [alice]\n# ---\n"
        out_lst = sh.set_field(lst, "a.py", "authors", ["Hong, Gil-Dong", "bob"])
        self.assertEqual(sh.extract_header(out_lst, "a.py").fields, {"authors": ["Hong, Gil-Dong", "bob"]})
        self.assertEqual(sh.set_field(out_lst, "a.py", "authors", ["Hong, Gil-Dong", "bob"]), out_lst)

    def test_regression_rule_markers_crlf(self) -> None:
        good = (
            "# ---\r\n# title: a\r\n# description: d\r\n# authors: [x]\r\n# license: MIT\r\n"
            "# status: draft\r\n# created_date: '2026-10-01'\r\n# updated_date: '2026-10-01'\r\n# ---\r\n"
            "# [왜] a\r\n# [동작] b\r\n# [확인] c\r\n# [한계] d\r\n"
            "x = 1  # ---- 1\r\n\r\n# ======== 노트 ========\r\n# 1 ok\r\n"
        )
        bad = good.replace("# ---- 1", "# ---- 2")
        good_context = sh.LintContext(path="a.py", root=self.tmp, strict=True)
        bad_context = sh.LintContext(path="a.py", root=self.tmp, strict=True)
        self.assertEqual(sh.lint_text(good, "a.py", good_context), [])
        self.assertEqual([f.code for f in sh.lint_text(bad, "a.py", bad_context)], ["N001"])

    def test_regression_valid_spdx_deep_nesting_no_recursion_error(self) -> None:
        self.assertTrue(sh.valid_spdx("(" * 500 + "MIT" + ")" * 500))
        self.assertFalse(sh.valid_spdx("(" * 500 + "MIT" + ")" * 499))
        self.assertFalse(sh.valid_spdx("(" * 500))

    def test_regression_broken_symlink_walk_and_new(self) -> None:
        (self.tmp / "broken.py").symlink_to(self.tmp / "does_not_exist.py")
        result = run_cli(["lint", "."], self.tmp, env=self.env)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        new_result = run_cli(["new", "broken.py", "--title", "t"], self.tmp, env=self.env)
        self.assertEqual(new_result.returncode, 1)
        self.assertFalse((self.tmp / "does_not_exist.py").exists())

    def test_regression_non_utf8_staged_file_no_crash(self) -> None:
        self.init_git()
        (self.tmp / "latin.py").write_bytes(b"# ---\n# title: a\n# ---\n# \xff\xfe\n")
        self.git("add", "latin.py")
        result = run_cli(["lint", "--staged"], self.tmp, env=self.env)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("(F001)", result.stdout)

    def test_regression_init_skips_unclosed_header_idempotently(self) -> None:
        broken = "# ---\n# title: half\nprint(1)\n"
        (self.tmp / "half.py").write_text(broken, encoding="utf-8")
        r1 = run_cli(["init", "half.py"], self.tmp, env=self.env)
        r2 = run_cli(["init", "half.py"], self.tmp, env=self.env)
        self.assertEqual((r1.returncode, r2.returncode), (1, 1))
        self.assertEqual(r1.stderr, r2.stderr)
        self.assertIn("not closed", r1.stderr)
        self.assertEqual((self.tmp / "half.py").read_text(encoding="utf-8"), broken)

    def test_regression_missing_path_exits_2_without_mutation(self) -> None:
        (self.tmp / "untouched.py").write_text("print(1)\n", encoding="utf-8")
        for command in (["init", "untouched.py", "nope.py"], ["status", "nope.py"], ["lint", "nope.py"]):
            with self.subTest(command=command):
                result = run_cli(command, self.tmp, env=self.env)
                self.assertEqual(result.returncode, 2)
                self.assertIn("no such file", result.stderr)
        self.assertEqual((self.tmp / "untouched.py").read_text(encoding="utf-8"), "print(1)\n")

    def test_regression_invalid_config_json_exits_2(self) -> None:
        for payload in ("{broken", "[]", '{"include": "not-a-list"}', '{"exclude": [123]}'):
            with self.subTest(payload=payload):
                (self.tmp / ".source-header.json").write_text(payload, encoding="utf-8")
                result = run_cli(["lint", "."], self.tmp, env=self.env)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn(".source-header.json", result.stderr)

    def test_regression_empty_user_env_fallback(self) -> None:
        workspace = sh.Workspace(self.tmp, self.tmp, [sh.glob_re("**")], [sh.glob_re(".git/**")])
        with mock.patch.object(sh, "git_authors", return_value=[]), \
                mock.patch.object(sh, "git_user", return_value=None), \
                mock.patch.dict(os.environ, {"USER": ""}):
            fields = sh.derive_fields(workspace, "demo.py", "MIT")
        self.assertEqual(fields["authors"], ["unknown"])

    def _setup_idempotent_unicode_repo(self) -> tuple[bytes, str]:
        self.init_git()
        (self.tmp / "LICENSE").write_text(
            "MIT License\nPermission is hereby granted, free of charge\n", encoding="utf-8"
        )
        (self.tmp / ".source-header.json").write_text("{}\n", encoding="utf-8")
        bak_bytes = b"print('must never be touched')\n"
        (self.tmp / "keep.py.bak").write_bytes(bak_bytes)
        (self.tmp / "README.md.bak").write_bytes(b"# ignored bak\n")
        py_orig = (
            "#!/usr/bin/env python3\n"
            "# -*- coding: utf-8 -*-\n"
            "print('안녕')  # ---- 1\n"
            "\n"
            "# ======== 노트 ========\n"
            "# 1 인사\n"
            "#   설명: 출력\n"
        )
        (self.tmp / "한글 파일.py").write_text(py_orig, encoding="utf-8")
        (self.tmp / "script with space.sh").write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
        self.git("add", "LICENSE", ".source-header.json", "한글 파일.py", "script with space.sh")
        self.git("commit", "-q", "-m", "initial")
        return bak_bytes, py_orig

    def _assert_init_and_new_idempotent(self, bak_bytes: bytes, py_orig: str, new_rel: str) -> None:
        first_init = run_cli(["init", "."], self.tmp, env=self.env)
        snap1 = {item.name: item.read_bytes() for item in self.tmp.iterdir() if item.is_file()}
        second_init = run_cli(["init", "."], self.tmp, env=self.env)
        snap2 = {item.name: item.read_bytes() for item in self.tmp.iterdir() if item.is_file()}
        self.assertEqual((first_init.returncode, second_init.returncode), (0, 0))
        self.assertEqual(snap1, snap2)
        self.assertEqual(second_init.stdout, "")
        self.assertEqual(snap2["keep.py.bak"], bak_bytes)
        inited_py = (self.tmp / "한글 파일.py").read_text(encoding="utf-8")
        self.assertTrue(inited_py.startswith("#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n# ---\n"))
        self.assertEqual(sh.body_of(inited_py, "한글 파일.py"), py_orig)

        first_new = run_cli(["new", new_rel, "--title", "새 도구", "--description", "설명", "--task", "TASK-9"],
                            self.tmp, env=self.env)
        new_bytes = (self.tmp / new_rel).read_bytes()
        second_new = run_cli(["new", new_rel, "--title", "새 도구", "--description", "설명", "--task", "TASK-9"],
                             self.tmp, env=self.env)
        self.assertEqual((first_new.returncode, second_new.returncode), (0, 1))
        self.assertEqual((self.tmp / new_rel).read_bytes(), new_bytes)

    def _assert_lint_and_status_idempotent(self, new_rel: str) -> None:
        before_all = {
            str(item.relative_to(self.tmp)): item.read_bytes()
            for item in self.tmp.rglob("*")
            if item.is_file() and ".git" not in item.parts
        }
        lint_one = run_cli(["lint", "."], self.tmp, env=self.env)
        lint_two = run_cli(["lint", "."], self.tmp, env=self.env)
        self.assertEqual((lint_one.returncode, lint_one.stdout, lint_one.stderr), (lint_two.returncode, lint_two.stdout, lint_two.stderr))
        strict_one = run_cli(["lint", "--strict", new_rel], self.tmp, env=self.env)
        strict_two = run_cli(["lint", "--strict", new_rel], self.tmp, env=self.env)
        self.assertEqual((strict_one.returncode, strict_one.stdout), (0, ""))
        self.assertEqual((strict_one.returncode, strict_one.stdout), (strict_two.returncode, strict_two.stdout))
        after_all = {
            str(item.relative_to(self.tmp)): item.read_bytes()
            for item in self.tmp.rglob("*")
            if item.is_file() and ".git" not in item.parts
        }
        self.assertEqual(before_all, after_all)
        status_one = run_cli(["status"], self.tmp, env=self.env)
        status_two = run_cli(["status"], self.tmp, env=self.env)
        self.assertEqual((status_one.returncode, status_one.stdout), (0, status_two.stdout))
        self.assertIn("한글 파일.py", status_one.stdout)
        self.assertNotIn("keep.py.bak", status_one.stdout)

    def _assert_fix_and_hook_idempotent(self, new_rel: str) -> None:
        aged = sh.set_field((self.tmp / new_rel).read_text(encoding="utf-8"), new_rel, "created_date", "2026-01-01")
        aged = sh.set_field(aged, new_rel, "updated_date", "2026-01-02")
        (self.tmp / new_rel).write_text(aged, encoding="utf-8")
        self.git("add", new_rel)
        self.git("commit", "-q", "-m", "add new tool")
        (self.tmp / new_rel).write_text(aged + "print(42)\n", encoding="utf-8")
        self.git("add", new_rel)
        fix_one = run_cli(["fix", "--staged"], self.tmp, env=self.env)
        fixed_bytes = (self.tmp / new_rel).read_bytes()
        fixed_index = self.git("show", f":{new_rel}").stdout
        fix_two = run_cli(["fix", "--staged"], self.tmp, env=self.env)
        self.assertEqual((fix_one.returncode, fix_two.returncode), (0, 0))
        self.assertEqual((self.tmp / new_rel).read_bytes(), fixed_bytes)
        self.assertEqual(self.git("show", f":{new_rel}").stdout, fixed_index)
        self.assertEqual(fix_two.stdout, "")

        staged_one = run_cli(["lint", "--staged"], self.tmp, env=self.env)
        staged_two = run_cli(["lint", "--staged"], self.tmp, env=self.env)
        self.assertEqual((staged_one.returncode, staged_one.stdout), (0, ""))
        self.assertEqual((staged_one.returncode, staged_one.stdout), (staged_two.returncode, staged_two.stdout))
        since_one = run_cli(["lint", "--since", "HEAD~1"], self.tmp, env=self.env)
        since_two = run_cli(["lint", "--since", "HEAD~1"], self.tmp, env=self.env)
        self.assertEqual((since_one.returncode, since_one.stdout), (since_two.returncode, since_two.stdout))

        (self.tmp / new_rel).write_text(aged + "print(99)\n", encoding="utf-8")
        self.git("add", new_rel)
        hook_one = run_cli(["hook", "pre-commit"], self.tmp, env=self.env)
        hook_bytes = (self.tmp / new_rel).read_bytes()
        hook_two = run_cli(["hook", "pre-commit"], self.tmp, env=self.env)
        self.assertEqual((hook_one.returncode, hook_two.returncode), (0, 0))
        self.assertEqual((self.tmp / new_rel).read_bytes(), hook_bytes)
        self.assertEqual(hook_two.stdout, "")

    def test_cli_all_subcommands_2x_idempotent_unicode_spaces_and_bak(self) -> None:
        bak_bytes, py_orig = self._setup_idempotent_unicode_repo()
        new_rel = "dir with space/새 도구.py"
        self._assert_init_and_new_idempotent(bak_bytes, py_orig, new_rel)
        self._assert_lint_and_status_idempotent(new_rel)
        self._assert_fix_and_hook_idempotent(new_rel)

    def test_executable_templates_run_idempotently(self) -> None:
        for rel in ("templates/python.py", "templates/shell.sh"):
            exe = HERE / rel
            with self.subTest(exe=rel):
                r1 = subprocess.run([str(exe)], cwd=self.tmp, capture_output=True, text=True, check=False)
                r2 = subprocess.run([str(exe)], cwd=self.tmp, capture_output=True, text=True, check=False)
                self.assertEqual((r1.returncode, r2.returncode), (0, 0))
                self.assertEqual((r1.stdout, r1.stderr), (r2.stdout, r2.stderr))


if __name__ == "__main__":
    unittest.main()
