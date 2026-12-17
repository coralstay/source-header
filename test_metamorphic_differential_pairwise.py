# ---
# title: test_metamorphic_differential_pairwise
# description: 변형 테스트(MR-1~MR-8), 차분 테스트(DT-1~DT-4) 및 2-way Pairwise 조합 테스트(PW-1~PW-3) 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 오라클이 모호한 입출력 조합과 상류 사본(work_order.py)·독립 EBNF·Python 3.9 런타임 차이를
#   자동 검증하기 위해 변형·차분·조합 테스트를 독립 모듈로 응집해 arch-fitness FF-01/FF-03/FF-05/FF-06을 준수한다.
#   참고 문헌: Chen et al.(ACM Computing Surveys 2018 Metamorphic), McKeeman(1998 Differential),
#   NIST ACTS Pairwise(https://csrc.nist.gov/projects/automated-combinatorial-testing-for-software).
# [동작] 준비: IsolatedGitTestCase, 독립 EBNF SPDX 파서, 2-way greedy covering array 생성기 →
#   실행: MR-1~MR-8, DT-1~DT-4, PW-1~PW-3 검증 → 단언: 불변성·참조 오라클 동치·2-way 조합 100% 통과.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] DT-1(agile-hooks)과 DT-4(/usr/bin/python3)는 해당 외부 경로가 존재할 때만 실행된다.
from __future__ import annotations

import importlib.util
import os
import random
import sys
import unittest
from pathlib import Path

from source_header_core.adapters.fs_adapter import LocalFileSystem
from source_header_core.codec import (
    extract_body_without_header,
    extract_header,
    insert_header,
    render_header,
    replace_header_field,
)
from source_header_core.frontmatter_compat import parse_frontmatter
from source_header_core.model import DocumentSnapshot, LintOptions
from source_header_core.rules.engine import lint_document
from source_header_core.spdx import (
    LICENSE_REF_RE,
    SPDX_EXCEPTIONS,
    SPDX_IDS,
    SPDX_TOKEN_RE,
    extract_spdx_families,
    valid_spdx,
)
from source_header_core.workspace import (
    WorkspaceConfig,
    compile_glob_pattern,
    discover_target_paths,
)
from tests_support import (
    BASE_FIELDS,
    FOUR_SECTIONS,
    WORK_ORDER_PATH,
    IsolatedGitTestCase,
    make_py_doc,
    run_cli_bytes,
    run_cli_text,
)


def _is_valid_ebnf_ident(token: str) -> bool:
    if token.endswith("+"):
        base_id = token[:-1]
        if base_id.lower().endswith(("-only", "-or-later")) or LICENSE_REF_RE.match(base_id):
            return False
        return base_id.lower() in SPDX_IDS
    return token.lower() in SPDX_IDS or bool(LICENSE_REF_RE.match(token))


def _reference_ebnf_spdx(expression: str) -> bool:
    """독립 재귀 하강 SPDX Annex B 참조 오라클(DT-2)."""
    if not isinstance(expression, str) or SPDX_TOKEN_RE.sub("", expression).strip():
        return False
    tokens = SPDX_TOKEN_RE.findall(expression)
    cursor = [0]

    def peek() -> str | None:
        return tokens[cursor[0]] if cursor[0] < len(tokens) else None

    def pop() -> str:
        item = tokens[cursor[0]]
        cursor[0] += 1
        return item

    def parse_atom() -> bool:
        token = peek()
        if token is None or token == ")" or token.upper() in ("AND", "OR", "WITH"):
            return False
        if token == "(":
            pop()
            if not parse_or() or peek() != ")":
                return False
            pop()
            return True
        pop()
        if not _is_valid_ebnf_ident(token):
            return False
        if (peek() or "").upper() == "WITH":
            pop()
            exception_token = peek()
            if exception_token is None or exception_token.lower() not in SPDX_EXCEPTIONS:
                return False
            pop()
        return True

    def parse_and() -> bool:
        if not parse_atom():
            return False
        while (peek() or "").upper() == "AND":
            pop()
            if not parse_atom():
                return False
        return True

    def parse_or() -> bool:
        if not parse_and():
            return False
        while (peek() or "").upper() == "OR":
            pop()
            if not parse_and():
                return False
        return True

    return parse_or() and cursor[0] == len(tokens)


def _generate_fuzzed_frontmatter(rng: random.Random) -> str:
    keys = ("title", "description", "authors", "labels", "status", "id", "created_date")
    lines = ["---"]
    for _ in range(rng.randint(1, 6)):
        key = rng.choice(keys)
        kind = rng.choice(("scalar", "squote", "dquote", "inline", "block", "folded"))
        if kind == "scalar":
            lines.append(f"{key}: val_{rng.randint(0, 9)}")
        elif kind == "squote":
            lines.append(f"{key}: 'it''s {rng.randint(0, 9)}'")
        elif kind == "dquote":
            lines.append(f'{key}: "quoted {rng.randint(0, 9)}"')
        elif kind == "inline":
            items = [f"v{rng.randint(0, 5)}" for _ in range(rng.randint(0, 3))]
            lines.append(f"{key}: [{', '.join(items)}]")
        elif kind == "block":
            lines.append(f"{key}:")
            lines.extend(f"  - item_{rng.randint(0, 5)}" for _ in range(rng.randint(1, 3)))
        else:
            lines.append(f"{key}: >-")
            lines.append(f"  line {rng.randint(0, 9)}")
    lines.append("---")
    return "\n".join(lines) + "\nbody\n"


def _collect_two_way_pairs(domains: list[tuple]) -> set[tuple[int, object, int, object]]:
    pairs: set[tuple[int, object, int, object]] = set()
    for first_column in range(len(domains)):
        for second_column in range(first_column + 1, len(domains)):
            pairs.update(
                (first_column, first_value, second_column, second_value)
                for first_value in domains[first_column]
                for second_value in domains[second_column]
            )
    return pairs


def _pick_best_column_value(
    column_index: int,
    domain: tuple,
    candidate: list[object | None],
    uncovered: set[tuple[int, object, int, object]],
) -> object:
    best_value = domain[0]
    best_gain = -1
    for choice in domain:
        gain = sum(
            1
            for other_column, other_value in enumerate(candidate)
            if other_value is not None
            and (
                (
                    min(column_index, other_column),
                    choice if column_index < other_column else other_value,
                    max(column_index, other_column),
                    other_value if column_index < other_column else choice,
                )
                in uncovered
            )
        )
        if gain > best_gain:
            best_gain = gain
            best_value = choice
    return best_value


def _generate_pairwise_covering_array(domains: list[tuple]) -> list[tuple]:
    """모든 2-way 인자 쌍을 100% 덮는 결정론적 greedy covering array 생성기(NIST ACTS 원리)."""
    uncovered = _collect_two_way_pairs(domains)
    rows: list[tuple] = []
    while uncovered:
        seed_first_column, seed_first_value, seed_second_column, seed_second_value = next(
            iter(sorted(uncovered, key=str))
        )
        candidate: list[object | None] = [None] * len(domains)
        candidate[seed_first_column] = seed_first_value
        candidate[seed_second_column] = seed_second_value
        for column_index, domain in enumerate(domains):
            if candidate[column_index] is None:
                candidate[column_index] = _pick_best_column_value(column_index, domain, candidate, uncovered)
        row = tuple(candidate)
        rows.append(row)
        for first_column in range(len(domains)):
            for second_column in range(first_column + 1, len(domains)):
                uncovered.discard((first_column, row[first_column], second_column, row[second_column]))
    return rows


class TestMetamorphicRelations(IsolatedGitTestCase):
    """고급 테스트 #3: 8대 변형 관계(MR-1 ~ MR-8) 검증."""

    def test_mr1_lf_crlf_invariance(self) -> None:
        for fields in (BASE_FIELDS, {**BASE_FIELDS, "status": "bad", "owner": "x"}):
            lf_document = make_py_doc(fields, body="x = 1  # ---- 1\n\n# ======== 노트 ========\n# 1 ok\n")
            crlf_document = lf_document.replace("\n", "\r\n")
            options = LintOptions(strict=True)
            self.assertEqual(
                lint_document(DocumentSnapshot("a.py", self.temp_dir, lf_document), options),
                lint_document(DocumentSnapshot("a.py", self.temp_dir, crlf_document), options),
            )

    def test_mr2_comment_prefix_isomorphism(self) -> None:
        fields = {**BASE_FIELDS, "status": "review"}
        results = []
        for filename, prefix in (("a.py", "#"), ("a.ts", "//"), ("a.sql", "--")):
            sections = FOUR_SECTIONS.replace("# ", f"{prefix} ")
            doc = render_header(fields, prefix) + sections + "stmt\n"
            self.assertEqual(extract_header(doc, filename).fields, fields)
            findings = lint_document(DocumentSnapshot(filename, self.temp_dir, doc), LintOptions(strict=True))
            results.append([(item.line, item.level, item.code) for item in findings])
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[1], results[2])

    def test_mr3_utf8_bom_transparency(self) -> None:
        doc = make_py_doc({**BASE_FIELDS, "status": "nope"})
        bom_doc = "\ufeff" + doc
        self.assertEqual(extract_header(doc, "a.py").fields, extract_header(bom_doc, "a.py").fields)
        self.assertEqual(
            lint_document(DocumentSnapshot("a.py", self.temp_dir, doc), LintOptions(strict=True)),
            lint_document(DocumentSnapshot("a.py", self.temp_dir, bom_doc), LintOptions(strict=True)),
        )

    def test_mr4_yaml_inline_comment_invariance(self) -> None:
        base = make_py_doc(BASE_FIELDS)
        annotated = base.replace("# title: demo\n", "# title: demo  # 설명 주석\n")
        self.assertEqual(extract_header(base, "a.py").fields, extract_header(annotated, "a.py").fields)
        self.assertEqual(
            lint_document(DocumentSnapshot("a.py", self.temp_dir, base), LintOptions(strict=True)),
            lint_document(DocumentSnapshot("a.py", self.temp_dir, annotated), LintOptions(strict=True)),
        )
        self.assertIn("# 설명 주석", replace_header_field(annotated, "a.py", "title", "new_demo"))

    def test_mr5_field_permutation_canonical_invariance(self) -> None:
        keys = list(BASE_FIELDS.keys())
        rng = random.Random(42)
        canonical = render_header(BASE_FIELDS, "#")
        for _ in range(15):
            rng.shuffle(keys)
            self.assertEqual(render_header({key: BASE_FIELDS[key] for key in keys}, "#"), canonical)

    def test_mr6_strict_monotonic_escalation(self) -> None:
        doc = make_py_doc({**BASE_FIELDS, "unknown_key": "1", "status": "bogus"}, sections="", body="x = 1  # ---- 2\n")
        normal = lint_document(DocumentSnapshot("a.py", self.temp_dir, doc), LintOptions(strict=False))
        strict = lint_document(DocumentSnapshot("a.py", self.temp_dir, doc), LintOptions(strict=True))
        self.assertEqual({(item.path, item.line, item.code) for item in normal}, {(item.path, item.line, item.code) for item in strict})
        normal_map = {(item.line, item.code): item.level for item in normal}
        strict_map = {(item.line, item.code): item.level for item in strict}
        for key, normal_level in normal_map.items():
            strict_level = strict_map[key]
            if normal_level == "error":
                self.assertEqual(strict_level, "error")
            elif normal_level != strict_level:
                self.assertIn(key[1], {"F002", "Q001", "N001"})

    def test_mr7_cwd_invariance(self) -> None:
        self.init_git()
        self.write_bytes("sub/deep/bad.py", make_py_doc({**BASE_FIELDS, "status": "bogus"}).encode("utf-8"))
        self.write_bytes("top.py", make_py_doc(BASE_FIELDS).encode("utf-8"))
        root_result = run_cli_text(["lint", "."], self.temp_dir, env=self.env)
        deep_dir = self.temp_dir / "sub/deep"
        deep_result = run_cli_text(["lint", "../.."], deep_dir, env=self.env)
        self.assertEqual(root_result.returncode, deep_result.returncode)
        norm_root = {(os.path.normpath(str(self.temp_dir / line.split(":")[0])), line.split(":", 1)[1]) for line in root_result.stdout.splitlines()}
        norm_deep = {(os.path.normpath(str(deep_dir / line.split(":")[0])), line.split(":", 1)[1]) for line in deep_result.stdout.splitlines()}
        self.assertEqual(norm_root, norm_deep)

    def test_mr8_spdx_boolean_commutativity_and_associativity(self) -> None:
        pairs = (
            ("MIT OR Apache-2.0", "Apache-2.0 OR MIT"),
            ("MIT AND ISC", "ISC AND MIT"),
            ("(MIT AND Apache-2.0) AND ISC", "MIT AND (Apache-2.0 AND ISC)"),
            ("(MIT OR BSD-3-Clause)", "MIT OR BSD-3-Clause"),
        )
        for left, right in pairs:
            self.assertEqual(valid_spdx(left), valid_spdx(right))
            self.assertEqual(extract_spdx_families(left), extract_spdx_families(right))


class TestDifferentialOracles(IsolatedGitTestCase):
    """고급 테스트 #4: DT-1(agile-hooks 500건), DT-2(SPDX EBNF), DT-3(프루닝 vs 브루트포스), DT-4(Py3.9 vs Py3.14)."""

    @unittest.skipUnless(WORK_ORDER_PATH.exists(), "agile-hooks work_order.py 없음")
    def test_dt1_frontmatter_500_fuzzed_matches_agile_hooks(self) -> None:
        spec = importlib.util.spec_from_file_location("work_order_dt1", WORK_ORDER_PATH)
        assert spec is not None and spec.loader is not None
        reference_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reference_module)
        rng = random.Random(20261215)
        for _ in range(500):
            sample = _generate_fuzzed_frontmatter(rng)
            self.assertEqual(parse_frontmatter(sample), reference_module.parse_frontmatter(sample), sample)

    def test_dt2_spdx_iterative_matches_ebnf_oracle(self) -> None:
        rng = random.Random(20261216)
        vocab = (
            "(", ")", "MIT", "AGPL-3.0-only", "AGPL-3.0-only+", "GPL-2.0+",
            "LicenseRef-Foo", "LicenseRef-Foo+", "Apache-2.0", "AND", "OR", "WITH",
            "Classpath-exception-2.0", "Bad-1.0",
        )
        vectors = [
            "MIT", "AGPL-3.0-only+", "LicenseRef-Custom+", "GPL-2.0+",
            "GPL-2.0-only WITH Classpath-exception-2.0", "MIT WITH Bad",
            "(MIT OR Apache-2.0) AND ISC", "((MIT))", ")MIT", "MIT(",
            *[" ".join(rng.choice(vocab) for _ in range(rng.randint(1, 8))) for _ in range(180)],
        ]
        for expression in vectors:
            self.assertEqual(valid_spdx(expression), _reference_ebnf_spdx(expression), expression)

    def test_dt3_glob_pruning_matches_bruteforce_walk(self) -> None:
        tree_files = [
            "src/a.py", "src/xfile.py", "src/sub/b.py", "src/gen/c.py",
            "node_modules/pkg/d.py", "a/b/c/e.py", "한글/f.py",
        ]
        for relative_path in tree_files:
            self.write_bytes(relative_path, b"x = 1\n")
        filesystem = LocalFileSystem()
        exclude_sets = (["src/x**"], ["**/*x**"], ["**/x*"], ["src/gen/**", "**/node_modules/**"], ["a/**/c/**"], ["한글/**"], ["**"])
        for excludes in exclude_sets:
            with self.subTest(excludes=excludes):
                pruned_workspace = WorkspaceConfig(
                    cwd=self.temp_dir,
                    root=self.temp_dir,
                    include=(compile_glob_pattern("**"),),
                    exclude=tuple(compile_glob_pattern(pattern) for pattern in excludes),
                )
                pruned_paths = sorted(
                    item.repo_relative_path
                    for item in discover_target_paths([str(self.temp_dir)], pruned_workspace, filesystem).target_paths
                )
                brute_paths = sorted(
                    relative_path for relative_path in tree_files if pruned_workspace.is_target_selected(relative_path)
                )
                self.assertEqual(pruned_paths, brute_paths)

    @unittest.skipUnless(Path("/usr/bin/python3").exists(), "/usr/bin/python3 없음")
    def test_dt4_differential_python39_vs_current_python(self) -> None:
        self.init_git()
        self.write_bytes("LICENSE", b"MIT License\nPermission is hereby granted, free of charge\n")
        self.write_bytes("ok.py", make_py_doc({**BASE_FIELDS, "license": "MIT"}).encode("utf-8"))
        self.write_bytes("bad.py", make_py_doc({**BASE_FIELDS, "license": "MIT", "status": "bogus"}).encode("utf-8"))
        for args in (["--version"], ["lint", "."], ["lint", "--strict", "ok.py"], ["status"]):
            current_result = run_cli_bytes(args, self.temp_dir, env=self.env, python_exe=sys.executable)
            py39_result = run_cli_bytes(args, self.temp_dir, env=self.env, python_exe="/usr/bin/python3")
            self.assertEqual(
                (current_result.returncode, current_result.stdout, current_result.stderr),
                (py39_result.returncode, py39_result.stdout, py39_result.stderr),
                f"Py3.9 vs current mismatch on {args}",
            )


class TestCombinatorialPairwise(IsolatedGitTestCase):
    """고급 테스트 #5: 2-way Pairwise 조합 매트릭스(PW-1 코덱, PW-2 CLI+환경, PW-3 규칙 상호작용)."""

    def _assert_pw1_case(self, filename: str, prefix: str, has_bom: bool, line_ending: str, state: str) -> None:
        bom = "\ufeff" if has_bom else ""
        if state == "valid":
            document = bom + render_header(BASE_FIELDS, prefix).replace("\n", line_ending) + f"body{line_ending}"
            self.assertEqual(extract_header(document, filename).fields, BASE_FIELDS)
            patched = replace_header_field(document, filename, "title", "pw_ok")
            self.assertEqual(patched.startswith("\ufeff"), has_bom)
            self.assertEqual(extract_header(patched, filename).fields["title"], "pw_ok")
            return
        if state == "missing":
            document = bom + f"plain_body{line_ending}"
            self.assertIsNone(extract_header(document, filename))
            inserted = insert_header(document, filename, BASE_FIELDS)
            self.assertEqual(inserted.startswith("\ufeff"), has_bom)
            self.assertEqual(extract_body_without_header(inserted, filename), document)
            return
        lead = f"{prefix} " if prefix else ""
        document = bom + f"{lead}---{line_ending}{lead}title: half{line_ending}plain{line_ending}"
        self.assertIsNone(extract_header(document, filename))
        self.assertEqual(
            [item.code for item in lint_document(DocumentSnapshot(filename, self.temp_dir, document), LintOptions())],
            ["H002"],
        )

    def test_pw1_codec_pairwise_matrix(self) -> None:
        domains = [
            (("a.py", "#"), ("a.ts", "//"), ("a.sql", "--"), ("a.md", "")),
            (False, True),
            ("\n", "\r\n"),
            ("valid", "missing", "unclosed"),
        ]
        cases = _generate_pairwise_covering_array(domains)
        self.assertGreaterEqual(len(cases), 12)
        for (filename, prefix), has_bom, line_ending, state in cases:
            with self.subTest(filename=filename, has_bom=has_bom, line_ending=repr(line_ending), state=state):
                self._assert_pw1_case(filename, prefix, has_bom, line_ending, state)

    def test_pw2_cli_flags_and_env_pairwise_matrix(self) -> None:
        self.init_git()
        special_paths = ("normal.py", "한글 공백.py", "-dash.py")
        for path_name in special_paths:
            self.write_bytes(path_name, make_py_doc({**BASE_FIELDS, "owner": "x"}).encode("utf-8"))
        self.git("add", ".")
        domains = [(False, True), ("path", "staged"), ("1", ""), ("dumb", "xterm-256color"), special_paths]
        for strict, mode, no_color, term, path_name in _generate_pairwise_covering_array(domains):
            with self.subTest(strict=strict, mode=mode, no_color=no_color, term=term, path_name=path_name):
                args = ["lint", *(["--strict"] if strict else []), *(["--staged"] if mode == "staged" else ["--", path_name])]
                result = run_cli_text(args, self.temp_dir, env={**self.env, "NO_COLOR": no_color, "TERM": term})
                self.assertEqual(result.stderr, "")
                self.assertNotIn("\x1b", result.stdout)
                if strict:
                    self.assertEqual(result.returncode, 1)

    def test_pw3_rule_interaction_pairwise_matrix(self) -> None:
        domains = [("draft", "review", "published", "deprecated", "archived"), (True, False), (True, False), (False, True)]
        for status_value, has_reviewers, dates_ok, strict in _generate_pairwise_covering_array(domains):
            fields = {
                **BASE_FIELDS,
                "status": status_value,
                "created_date": "2026-10-10",
                "updated_date": "2026-10-12" if dates_ok else "2026-10-01",
            }
            if has_reviewers:
                fields["reviewers"] = ["human"]
            if status_value == "published":
                fields.update(reviewed_date="2026-10-11", published_date="2026-10-12")
            if status_value in ("deprecated", "archived"):
                fields.update(deprecated_date="2026-10-12", superseded_by="new.py")
            codes = {item.code for item in lint_document(DocumentSnapshot("a.py", self.temp_dir, make_py_doc(fields)), LintOptions(strict=strict))}
            self.assertEqual("B1" in codes, status_value != "draft" and not has_reviewers)
            self.assertEqual("B4" in codes, not dates_ok)


if __name__ == "__main__":
    unittest.main()
