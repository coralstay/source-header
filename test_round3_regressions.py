# ---
# title: test_round3_regressions
# description: Round 3 독립 검증 결함(테스트 인용 무결성 · 노트 출처 · 축약 식별자 · PEP 484/257/E402 · README/decision-1) 회귀 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-19'
# ---
# [왜] Round 3 감사에서 보고된 삭제·오귀속 테스트 인용, 존재하지 않는 audit-*.md 노트 참조,
#   축약 식별자 잔존, PEP 484/257/E402 린트 누락, README·decision-1 문서 드리프트가 재발하지 않도록
#   정적·실증 회귀 검증으로 고정한다.
#   참고 도서·표준: source-header decision-1, 읽기 쉬운 코드(Ch.2/3/5), 굳코드 배드코드(Ch.2/4),
#   Code Complete 2(Ch.11/32), Google Python Style Guide §3.8/§3.16, PEP 8, PEP 257, PEP 484.
# [동작] 준비: 저장소 프로덕션 모듈 · tests_support.py · README.md · decision-1 경로 →
#   실행: 테스트 인용 AST 실존 검사, 노트 출처·audit-*.md 금지 검사, 축약 식별자 AST 검사,
#   ruff N/ANN/I/E4/D 게이트, README/decision-1 정합성 검사 → 단언: 5종 결함 0건.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] ruff 바이너리가 없는 환경에서는 ruff N/ANN/I/E4/D 하위 테스트 1건만 건너뛴다.
"""Round 3 독립 검증 결함 5종 영구 회귀 방지 테스트 스위트."""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from source_header_core.workspace import GlobTokenKind
from tests_support import HERE, MODULE_PATH

_TEST_SYMBOL_RE = re.compile(r"(test_[a-z0-9_]+\.py)(?:::([A-Za-z_][A-Za-z0-9_]*)(?:::([A-Za-z_][A-Za-z0-9_]*))?)?")
_RAW_LINE_CITATION_RE = re.compile(r"test_[a-z0-9_]+\.py:\d+")
_DANGLING_AUDIT_DOC_RE = re.compile(r"audit-[a-z0-9_-]+\.md")
_PROVENANCE_TOKENS = (
    "https://",
    "RFC ",
    "PEP ",
    "POSIX",
    "SPDX",
    "REUSE",
    "YAML ",
    "CWE-",
    "GNU ",
    "Fowler",
    "Feathers",
    "Khorikov",
    "Kleppmann",
    "McConnell",
    "Barrett",
    "Tom Long",
    "Andrew Hunt",
    "decision-",
    "TASK-",
)
_FORBIDDEN_ABBREVIATIONS = frozenset(
    {
        "staged_ns",
        "_DEFAULT_FS",
        "_DEFAULT_ENV",
        "_ORIG_RULES",
        "_ORIG_TODAY",
        "_ORIG_STAMP_LIKE",
        "_ORIG_DERIVE_FIELDS",
        "_ORIG_CMD_FIX",
        "_ORIG_CMD_LINT",
        "eol_bytes",
        "split_sep",
        "header_start_idx",
        "header_end_idx",
        "QMARK",
        "prev_kind",
        "cur_kind",
        "text_len",
        "common_len",
        "normalized_rel",
        "repo_rel_dir",
        "isatty_fn",
        "entry_fn",
        "stream_fd",
        "devnull_fd",
        "warning_msg",
        "error_msg",
        "staged_doc",
        "marker_num",
        "entry_num",
        "license_expr",
        "meta_text",
        "meta_fields",
        "fs_path",
        "attr_name",
        "attr_value",
        "surrogate_arg",
        "deps",
        "_deps",
    }
)


def _production_python_files() -> list[Path]:
    return [MODULE_PATH, *sorted((HERE / "source_header_core").rglob("*.py"))]


def _find_ruff_binary() -> str | None:
    local_bin = HERE.parents[1] / "bin/ruff"
    if local_bin.is_file():
        return str(local_bin)
    return shutil.which("ruff")


def _collect_citation_lines(source_file: Path) -> list[str]:
    lines = source_file.read_text(encoding="utf-8").splitlines()
    selected: list[str] = []
    in_verify_section = False
    for line in lines:
        if line.startswith("# [확인]"):
            in_verify_section = True
            selected.append(line)
            continue
        if in_verify_section:
            if line.startswith("#   "):
                selected.append(line)
                continue
            in_verify_section = False
        if line.startswith("#   관련:"):
            selected.append(line)
    return selected


def _test_module_symbols(test_file: Path) -> dict[str, set[str]]:
    tree = ast.parse(test_file.read_text(encoding="utf-8"), str(test_file))
    symbols: dict[str, set[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = {
                member.name
                for member in node.body
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            symbols[node.name] = methods
    return symbols


def _collect_ast_identifiers(source_file: Path) -> set[str]:
    tree = ast.parse(source_file.read_text(encoding="utf-8"), str(source_file))
    identifiers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            identifiers.add(node.id)
        elif isinstance(node, ast.arg):
            identifiers.add(node.arg)
        elif isinstance(node, ast.Attribute):
            identifiers.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            identifiers.add(node.name)
    return identifiers


def _extract_markdown_section_body(markdown_text: str, heading: str) -> str:
    pattern = rf"(?ms)^## {re.escape(heading)}\n(.*?)(?=^## |\Z)"
    match = re.search(pattern, markdown_text)
    return match.group(1).strip() if match else ""


class TestRound3QualityRegressions(unittest.TestCase):
    """Round 3 독립 검증 결함 5종(인용·출처·명명·PEP484/257/E402·문서 SSOT) 회귀 방지 스위트."""

    def _assert_line_citations_exist(
        self,
        source_file: Path,
        line: str,
        symbol_cache: dict[str, dict[str, set[str]]],
    ) -> None:
        self.assertIsNone(_RAW_LINE_CITATION_RE.search(line), f"raw line citation in {source_file}: {line}")
        for filename, class_name, method_name in _TEST_SYMBOL_RE.findall(line):
            test_path = HERE / filename
            self.assertTrue(test_path.is_file(), f"missing cited test {filename} in {source_file}")
            if not class_name:
                continue
            symbols = symbol_cache.setdefault(filename, _test_module_symbols(test_path))
            self.assertIn(class_name, symbols, f"missing class {filename}::{class_name} in {source_file}")
            if method_name:
                self.assertIn(
                    method_name,
                    symbols[class_name],
                    f"missing method {filename}::{class_name}::{method_name} in {source_file}",
                )

    def test_r3_d1_all_test_citations_in_headers_and_notes_exist(self) -> None:
        symbol_cache: dict[str, dict[str, set[str]]] = {}
        files_to_check = [*_production_python_files(), HERE / "tests_support.py"]
        for source_file in files_to_check:
            for line in _collect_citation_lines(source_file):
                self._assert_line_citations_exist(source_file, line, symbol_cache)

    def test_r3_d2_no_dangling_audit_doc_citations_and_notes_have_provenance(self) -> None:
        for source_file in _production_python_files():
            text = source_file.read_text(encoding="utf-8")
            self.assertIsNone(_DANGLING_AUDIT_DOC_RE.search(text), f"dangling audit doc ref in {source_file}")
            related_lines = [line for line in text.splitlines() if line.startswith("#   관련:")]
            for related_line in related_lines:
                has_authoritative = any(token in related_line for token in _PROVENANCE_TOKENS)
                self.assertTrue(has_authoritative, f"note lacks authoritative standard/book provenance: {source_file}: {related_line}")

    def test_r3_d3_no_cryptic_abbreviated_identifiers_in_production_modules(self) -> None:
        for source_file in _production_python_files():
            identifiers = _collect_ast_identifiers(source_file)
            found_forbidden = sorted(identifiers & _FORBIDDEN_ABBREVIATIONS)
            self.assertEqual(found_forbidden, [], f"forbidden abbreviations in {source_file}: {found_forbidden}")
        self.assertEqual(GlobTokenKind.QUESTION_MARK.value, "QUESTION_MARK")
        self.assertEqual(GlobTokenKind.LITERAL.value, "LITERAL")

    @unittest.skipUnless(_find_ruff_binary(), "ruff 바이너리 없음")
    def test_r3_d4_ruff_pep484_pep257_e402_zero_violations_on_production(self) -> None:
        ruff_binary = _find_ruff_binary()
        assert ruff_binary is not None
        default_result = subprocess.run(
            [ruff_binary, "check", "--no-cache", str(HERE)],
            cwd=HERE,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(default_result.returncode, 0, default_result.stdout + default_result.stderr)
        strict_result = subprocess.run(
            [
                ruff_binary,
                "check",
                "--no-cache",
                "--select",
                "N,ANN,I,E4,D",
                str(MODULE_PATH),
                str(HERE / "source_header_core"),
                str(HERE / "templates/python.py"),
            ],
            cwd=HERE,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(strict_result.returncode, 0, strict_result.stdout + strict_result.stderr)

    def test_r3_d5_readme_spec_and_decision1_are_accurate_and_complete(self) -> None:
        readme_text = (HERE / "README.md").read_text(encoding="utf-8")
        guide_text = (HERE / "docs/GUIDE.md").read_text(encoding="utf-8")
        self.assertIn("source_header_core/", readme_text)
        self.assertIn("Python 3.9", readme_text)
        self.assertIn("docs/GUIDE.md", readme_text)
        self.assertNotIn("아직 `LICENSE` 파일이 없다", readme_text)
        self.assertNotIn("아직 `LICENSE` 파일이 없다", guide_text)
        self.assertRegex(guide_text, r"\|\s*F006\s*\|")
        self.assertIn("--version", readme_text)
        self.assertIn("-V", readme_text)
        self.assertIn("USAGE_OR_CONFIG_ERROR", readme_text)
        self.assertIn("exit 2", readme_text)

        decision_files = list((HERE / "backlog/decisions").glob("decision-1*.md"))
        self.assertEqual(len(decision_files), 1)
        decision_text = decision_files[0].read_text(encoding="utf-8")
        for heading in ("Context", "Decision", "Consequences"):
            body = _extract_markdown_section_body(decision_text, heading)
            self.assertGreaterEqual(len(body), 80, f"decision-1 ## {heading} body is empty or too short")


if __name__ == "__main__":
    unittest.main()
