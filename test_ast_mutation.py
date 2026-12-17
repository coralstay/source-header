# ---
# title: test_ast_mutation
# description: 핵심 도메인 AST Mutation Kill Rate(>=85%) 및 source-header.py · 전 source_header_core/* 모듈 실 스위트 mut-audit 게이트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 단순 라인 커버리지로는 약한 단언(변이 생존)을 검출할 수 없으며, 기존 하네스가 sys.modules 미등록으로
#   @dataclass 모듈의 무변이 기준선 임포트 크래시를 거짓 KILLED로 집계하는 결함이 있었다.
#   무변이 기준선 사전 통과·임포트 오류 분리·optimize=0 TCE·모듈별 >=85% 게이트와
#   실제 단위 테스트 스위트 기반 mut-audit.py 모듈별 >=85% 게이트를 함께 강제한다.
#   참고 도서·표준: Papadakis et al. 2019 (DOI: 10.1016/bs.adcom.2018.03.015),
#   Vladimir Khorikov(유닛 테스팅 단위 테스트 Ch.1 & Ch.4), ISTQB CTFL v4.0.1 Ch.4.
# [동작] 준비: sys.modules 등록/정리 로더 · optimize=0 TCE · 도메인 오라클 + mut-audit.py 실 스위트 매트릭스 →
#   실행: (1) 모든 대상 모듈의 무변이 기준선 적재·통과 검증, (2) 함수 본문 AST 변이 오라클 사살률(임포트 오류 0건) 측정,
#   (3) engineering-baselines/mut-audit.py로 source-header.py(shadow)와 모든 source_header_core/*(__init__.py 포함) 모듈별 실 테스트 스위트 변이 점수 측정 →
#   단언: 모든 모듈의 기준선 통과, 임포트 크래시 0건, 오라클 호출 횟수 일치, 모듈별 Kill Rate >= 85%.
# [확인] python3 -B -m unittest, pytest, /usr/bin/python3 -B -m unittest test_ast_mutation,
#   arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] engineering-baselines/mut-audit.py 외부 도구가 없는 독립 복제본에서는 mut-audit 실 스위트 하위 테스트 1건만 건너뛴다.
from __future__ import annotations

import ast
import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

from source_header_core.codec import extract_header
from source_header_core.model import DocumentSnapshot, LintOptions
from tests_support import BASE_FIELDS, HERE, make_py_doc

MUT_AUDIT_PATH = HERE.parent / "engineering-baselines/mut-audit.py"

_CMP_FLIP = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
}

_MUTANT_KILL_ERRORS = (
    AssertionError,
    TypeError,
    ValueError,
    KeyError,
    IndexError,
    AttributeError,
    RecursionError,
    ZeroDivisionError,
    RuntimeError,
    LookupError,
)


class _SingleSiteMutator(ast.NodeTransformer):
    """단일 AST 노드 위치에 1개 변이만 주입하는 결정론적 AST 변환기."""

    def __init__(self, target_lineno: int, target_col: int, replacement: ast.AST) -> None:
        self._lineno = target_lineno
        self._col = target_col
        self._replacement = replacement
        self.applied = False

    def visit(self, node: ast.AST) -> ast.AST:
        if (
            not self.applied
            and getattr(node, "lineno", None) == self._lineno
            and getattr(node, "col_offset", None) == self._col
            and type(node) is type(self._replacement)
        ):
            self.applied = True
            return ast.copy_location(self._replacement, node)
        return super().visit(node)


def _code_fingerprint(code_obj: types.CodeType) -> tuple:
    consts = tuple(
        _code_fingerprint(item) if isinstance(item, types.CodeType) else (type(item).__name__, repr(item))
        for item in code_obj.co_consts
    )
    return (code_obj.co_code, consts, code_obj.co_names)


def _node_mutation_replacement(func_name: str, node: ast.AST) -> tuple[str, ast.AST] | None:
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _CMP_FLIP:
        mutated = copy.deepcopy(node)
        mutated.ops = [_CMP_FLIP[type(node.ops[0])]()]
        return f"{func_name}:{node.lineno}:CMP", mutated
    if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
        mutated = copy.deepcopy(node)
        mutated.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        return f"{func_name}:{node.lineno}:BOOL", mutated
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return f"{func_name}:{node.lineno}:BOOL_CONST", ast.Constant(value=not node.value)
    return None


def _try_build_mutant(
    orig_tree: ast.Module,
    orig_fingerprint: tuple,
    node: ast.AST,
    replacement: ast.AST,
) -> ast.Module | None:
    tree_copy = copy.deepcopy(orig_tree)
    transformer = _SingleSiteMutator(node.lineno, node.col_offset, replacement)
    mutated_tree = ast.fix_missing_locations(transformer.visit(tree_copy))
    if not transformer.applied:
        return None
    if _code_fingerprint(compile(mutated_tree, "<tce>", "exec", optimize=0)) == orig_fingerprint:
        return None
    return mutated_tree


def _collect_targeted_mutants(source_text: str, target_functions: set[str]) -> list[tuple[str, ast.Module]]:
    orig_tree = ast.parse(source_text)
    orig_fingerprint = _code_fingerprint(compile(orig_tree, "<tce>", "exec", optimize=0))
    mutants: list[tuple[str, ast.Module]] = []
    for func_node in ast.walk(orig_tree):
        if not isinstance(func_node, ast.FunctionDef) or func_node.name not in target_functions:
            continue
        for node in ast.walk(func_node):
            candidate = _node_mutation_replacement(func_node.name, node)
            if candidate is None:
                continue
            label, replacement = candidate
            mutated_tree = _try_build_mutant(orig_tree, orig_fingerprint, node, replacement)
            if mutated_tree is not None:
                mutants.append((label, mutated_tree))
    return mutants


def _exec_mutated_module(mutated_tree: ast.Module, module_name: str, scratch_dir: Path) -> types.ModuleType:
    """sys.modules 등록·정리를 보장해 @dataclass 및 PEP 563 모듈을 크래시 없이 실행한다."""
    mutated_path = scratch_dir / f"{module_name}.py"
    mutated_path.write_text(ast.unparse(mutated_tree), encoding="utf-8")
    spec = importlib.util.spec_from_file_location(module_name, mutated_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(module_name, None)
    return module


def _snapshot_from_fields(fields: dict) -> DocumentSnapshot:
    doc_text = make_py_doc(fields)
    return DocumentSnapshot("a.py", Path("."), doc_text, extract_header(doc_text, "a.py"))


def _oracle_codec(mutated_module: types.ModuleType) -> None:
    assert mutated_module.strip_yaml_comment("# full comment") == ""
    assert mutated_module.strip_yaml_comment("   # indented comment") == ""
    assert mutated_module.strip_yaml_comment("title: demo  # inline") == "title: demo"
    assert mutated_module.strip_yaml_comment("title: demo\t# tab") == "title: demo"
    assert mutated_module.strip_yaml_comment("title: 'it''s #ok'  # tail") == "title: 'it''s #ok'"
    assert mutated_module.strip_yaml_comment('title: "foo \\" #bar"') == 'title: "foo \\" #bar"'
    assert mutated_module.strip_yaml_comment('title: "foo \\\\"  # tail') == 'title: "foo \\\\"'
    assert mutated_module.strip_yaml_comment('title: "trailing\\') == 'title: "trailing\\'
    assert mutated_module.strip_yaml_comment("url: https://x#frag") == "url: https://x#frag"
    assert mutated_module.strip_yaml_comment("a: foo'bar # c") == "a: foo'bar"
    assert mutated_module.strip_yaml_comment("a: [ 'x # y' ]  # c") == "a: [ 'x # y' ]"
    for quoted_value in ("", " lead", "trail ", ">-", "[x]", "- item", "-", "a #b", "a\t#b", "a 'b", "2026-10-31"):
        assert mutated_module._needs_quote(quoted_value) is True
    for plain_value in ("plain_ok", "foo'bar"):
        assert mutated_module._needs_quote(plain_value) is False
    assert mutated_module.render_scalar("plain_ok") == "plain_ok"
    assert mutated_module.render_scalar("a\u2028b") == "a b"
    assert mutated_module.render_scalar("2026-10-31") == "'2026-10-31'"
    document_patch = "# ---\n# title: old  # keep\n# other: x\n# ---\nbody\n"
    patched = mutated_module.replace_header_field(document_patch, "a.py", "title", "new")
    assert "# title: new  # keep\n" in patched and "# other: x\n" in patched
    assert "# task: TASK-1\n# ---\n" in mutated_module.replace_header_field(document_patch, "a.py", "task", "TASK-1")
    assert mutated_module.replace_header_field("\ufeff" + document_patch, "a.py", "title", "new").startswith("\ufeff# ---\n")
    assert mutated_module.replace_header_field("plain\n", "a.py", "title", "new") == "plain\n"


def _oracle_spdx(mutated_module: types.ModuleType) -> None:
    for expression in (
        "MIT",
        "GPL-2.0+",
        "LicenseRef-Custom",
        "(MIT OR Apache-2.0)",
        "GPL-2.0-only WITH Classpath-exception-2.0",
        "MIT AND (Apache-2.0 OR ISC)",
    ):
        assert mutated_module.valid_spdx(expression) is True
    for expression in (
        "AGPL-3.0-only+",
        "LicenseRef-Custom+",
        "Bogus-1.0+",
        ")MIT",
        "MIT)",
        "MIT) OR (Apache-2.0",
        "(MIT",
        "MIT OR",
        "AND MIT",
        "MIT Apache-2.0",
        "MIT WITH",
        "MIT WITH Apache-2.0",
        "MIT $",
        123,
    ):
        assert mutated_module.valid_spdx(expression) is False
    assert mutated_module.extract_spdx_families("GPL-2.0-only WITH Classpath-exception-2.0") == {"gpl-2.0"}
    assert mutated_module.extract_spdx_families("(MIT OR AGPL-3.0-or-later)") == {"mit", "agpl-3.0"}
    assert mutated_module.detect_license_from_head("SPDX-License-Identifier: MIT OR Apache-2.0\n") == "MIT OR Apache-2.0"
    assert mutated_module.detect_license_from_head("SPDX-License-Identifier: NotReal\n") is None
    assert mutated_module.detect_license_from_head("Permission is hereby granted, free of charge") == "MIT"
    assert mutated_module.detect_license_from_head("unrelated text") is None


def _oracle_lifecycle(mutated_module: types.ModuleType) -> None:
    options = LintOptions(strict=True)
    assert mutated_module.rule_lifecycle(_snapshot_from_fields(BASE_FIELDS), options) == []
    assert [item.code for item in mutated_module.rule_lifecycle(_snapshot_from_fields({**BASE_FIELDS, "status": "review"}), options)] == ["B1"]
    assert mutated_module.rule_lifecycle(_snapshot_from_fields({**BASE_FIELDS, "status": "review", "reviewers": ["r"]}), options) == []
    published_fields = {**BASE_FIELDS, "status": "published", "reviewers": ["r"], "reviewed_date": "2026-10-02", "published_date": "2026-10-03"}
    assert mutated_module.rule_lifecycle(_snapshot_from_fields(published_fields), options) == []
    assert [item.code for item in mutated_module.rule_lifecycle(_snapshot_from_fields({**published_fields, "reviewed_date": ""}), options)] == ["B2"]
    assert [item.code for item in mutated_module.rule_lifecycle(_snapshot_from_fields({**published_fields, "published_date": "  "}), options)] == ["B2"]
    deprecated_fields = {**BASE_FIELDS, "status": "deprecated", "reviewers": ["r"], "deprecated_date": "2026-10-05", "superseded_by": "b.py"}
    assert mutated_module.rule_lifecycle(_snapshot_from_fields(deprecated_fields), options) == []
    assert [item.code for item in mutated_module.rule_lifecycle(_snapshot_from_fields({**deprecated_fields, "superseded_by": "   "}), options)] == ["B3"]
    assert [item.code for item in mutated_module.rule_lifecycle(_snapshot_from_fields({**deprecated_fields, "status": "archived", "deprecated_date": ""}), options)] == ["B3"]
    assert mutated_module.rule_date_order(_snapshot_from_fields({**BASE_FIELDS, "created_date": "2026-10-01", "updated_date": "2026-10-01"}), options) == []
    assert [item.code for item in mutated_module.rule_date_order(_snapshot_from_fields({**BASE_FIELDS, "created_date": "2026-10-05", "updated_date": "2026-10-01"}), options)] == ["B4"]
    assert mutated_module.rule_date_order(_snapshot_from_fields({**BASE_FIELDS, "updated_date": "not-a-date"}), options) == []
    assert [item.code for item in mutated_module.rule_date_order(_snapshot_from_fields({**published_fields, "reviewed_date": "2026-10-04", "published_date": "2026-10-03"}), options)] == ["B4"]


def _oracle_schema_required(mutated_module: types.ModuleType) -> None:
    assert mutated_module.is_field_blank({}, "k") is True
    assert mutated_module.is_field_blank({"k": "   "}, "k") is True
    assert mutated_module.is_field_blank({"k": "ok"}, "k") is False
    assert mutated_module.is_field_blank({"k": []}, "k") is True
    assert mutated_module.is_field_blank({"k": ["  "]}, "k") is True
    assert mutated_module.is_field_blank({"k": ["a"]}, "k") is False
    assert mutated_module.is_field_blank({"k": 123}, "k") is False
    assert mutated_module.strict_or_warning_severity(LintOptions(strict=True)) == "error"
    assert mutated_module.strict_or_warning_severity(LintOptions(strict=False)) == "warning"
    assert mutated_module.rule_required(_snapshot_from_fields(BASE_FIELDS), LintOptions()) == []
    no_title = {key: value for key, value in BASE_FIELDS.items() if key != "title"}
    assert [item.code for item in mutated_module.rule_required(_snapshot_from_fields(no_title), LintOptions())] == ["F001"]
    assert [(item.code, item.level) for item in mutated_module.rule_required(_snapshot_from_fields({**BASE_FIELDS, "description": "  "}), LintOptions())] == [("F005", "warning")]
    assert [(item.code, item.level) for item in mutated_module.rule_required(_snapshot_from_fields({**BASE_FIELDS, "title": "  "}), LintOptions())] == [("F005", "error")]
    assert [(item.code, item.level) for item in mutated_module.rule_required(_snapshot_from_fields({**BASE_FIELDS, "authors": ["a", "  "]}), LintOptions())] == [("F005", "error")]


def _oracle_schema_types_and_dates(mutated_module: types.ModuleType) -> None:
    assert [item.code for item in mutated_module.rule_types(_snapshot_from_fields({**BASE_FIELDS, "authors": "scalar"}), LintOptions())] == ["F003"]
    assert mutated_module.rule_types(_snapshot_from_fields({**BASE_FIELDS, "authors": ""}), LintOptions()) == []
    assert [item.code for item in mutated_module.rule_types(_snapshot_from_fields({**BASE_FIELDS, "title": ["a"]}), LintOptions())] == ["F004"]
    assert [item.code for item in mutated_module.rule_types(_snapshot_from_fields({**BASE_FIELDS, "version": ["1"]}), LintOptions())] == ["F004"]
    assert mutated_module.rule_types(_snapshot_from_fields({**BASE_FIELDS, "extra_list": ["a", "b"]}), LintOptions()) == []
    assert mutated_module.rule_types(_snapshot_from_fields(BASE_FIELDS), LintOptions()) == []
    assert [item.code for item in mutated_module.rule_status(_snapshot_from_fields({**BASE_FIELDS, "status": "bogus"}), LintOptions())] == ["S001"]
    assert mutated_module.rule_status(_snapshot_from_fields({**BASE_FIELDS, "status": ""}), LintOptions()) == []
    no_status = {key: value for key, value in BASE_FIELDS.items() if key != "status"}
    assert mutated_module.rule_status(_snapshot_from_fields(no_status), LintOptions()) == []
    assert mutated_module.rule_status(_snapshot_from_fields(BASE_FIELDS), LintOptions()) == []
    assert [item.code for item in mutated_module.rule_dates(_snapshot_from_fields({**BASE_FIELDS, "updated_date": "2026-02-30"}), LintOptions())] == ["D001"]
    assert mutated_module.rule_dates(_snapshot_from_fields(BASE_FIELDS), LintOptions()) == []


def _oracle_schema(mutated_module: types.ModuleType) -> None:
    _oracle_schema_required(mutated_module)
    _oracle_schema_types_and_dates(mutated_module)


def _oracle_glob(mutated_module: types.ModuleType) -> None:
    assert mutated_module.compile_glob_pattern("**/node_modules/**").match("node_modules/a.js") is True
    assert mutated_module.compile_glob_pattern("**/node_modules/**").match("a/b/node_modules/c.js") is True
    assert mutated_module.compile_glob_pattern("src/*.py").match("src/a.py") is True
    assert mutated_module.compile_glob_pattern("src/*.py").match("src/a/b.py") is False
    assert mutated_module.compile_glob_pattern("src/?.py").match("src/a.py") is True
    assert mutated_module.compile_glob_pattern("src/?.py").match("src//.py") is False
    assert mutated_module.compile_glob_pattern("src/?.py").match("src/ab.py") is False
    assert mutated_module.compile_glob_pattern("src/x**").matches_directory_subtree("src") is False
    assert mutated_module.compile_glob_pattern("**/*x**").matches_directory_subtree("any") is False
    assert mutated_module.compile_glob_pattern("src/gen/**").matches_directory_subtree("src/gen") is True
    assert mutated_module.compile_glob_pattern("src/gen/**").matches_directory_subtree("other") is False
    assert mutated_module.compile_glob_pattern("src/gen/**").matches_directory_subtree("src/other") is False
    assert mutated_module.compile_glob_pattern("src/gen/**").matches_directory_subtree("") is False
    assert mutated_module.compile_glob_pattern("**").matches_directory_subtree("anything") is True
    assert mutated_module.compile_glob_pattern("**/").matches_directory_subtree("anything") is True
    assert mutated_module.compile_glob_pattern("a.py").matches_directory_subtree("a") is False
    assert mutated_module.compile_glob_pattern("").matches_directory_subtree("a") is False


_MUTATION_TARGETS = (
    ("source_header_core/codec.py", {"_advance_inside_quote", "strip_yaml_comment", "_needs_quote", "render_scalar", "replace_header_field"}, _oracle_codec),
    ("source_header_core/spdx.py", {"_is_valid_license_identifier", "_consume_spdx_atom", "valid_spdx", "extract_spdx_families", "detect_license_from_head"}, _oracle_spdx),
    ("source_header_core/rules/lifecycle_rules.py", {"rule_lifecycle", "rule_date_order"}, _oracle_lifecycle),
    ("source_header_core/rules/schema_rules.py", {"is_field_blank", "strict_or_warning_severity", "rule_required", "rule_types", "rule_status", "rule_dates"}, _oracle_schema),
    ("source_header_core/workspace.py", {"_extract_dir_prune_tokens", "matches_directory_subtree"}, _oracle_glob),
)

_MUT_AUDIT_REAL_SUITE_PLAN = (
    ("source-header.py", "-B -m unittest test_round4_facade_and_lazy_init.TestRound4FacadeMutationKillers", "shadow"),
    ("source_header_core/__init__.py", "-B -m unittest test_round4_facade_and_lazy_init.TestRound4LazyPackageInitMutationKillers", "metapath"),
    ("source_header_core/adapters/__init__.py", "-B -m unittest test_round4_facade_and_lazy_init.TestRound4LazyPackageInitMutationKillers", "metapath"),
    ("source_header_core/rules/__init__.py", "-B -m unittest test_round4_facade_and_lazy_init.TestRound4LazyPackageInitMutationKillers", "metapath"),
    ("source_header_core/rules/license_rules.py", "-B -m unittest test_round4_rules_and_parsers.TestRound4LicenseRulesMutationKillers", "metapath"),
    ("source_header_core/rules/comment_rules.py", "-B -m unittest test_round4_rules_and_parsers.TestRound4CommentRulesMutationKillers", "metapath"),
    ("source_header_core/rules/schema_rules.py", "-B -m unittest test_round4_rules_and_parsers.TestRound4SchemaFreshnessLifecycleAndEngine", "metapath"),
    ("source_header_core/rules/freshness_rules.py", "-B -m unittest test_round4_rules_and_parsers.TestRound4SchemaFreshnessLifecycleAndEngine", "metapath"),
    ("source_header_core/rules/lifecycle_rules.py", "-B -m unittest test_round4_rules_and_parsers.TestRound4SchemaFreshnessLifecycleAndEngine", "metapath"),
    ("source_header_core/rules/engine.py", "-B -m unittest test_round4_rules_and_parsers.TestRound4SchemaFreshnessLifecycleAndEngine", "metapath"),
    ("source_header_core/spdx.py", "-B -m unittest test_round4_rules_and_parsers.TestRound4SpdxAndFrontmatterMutationKillers", "metapath"),
    ("source_header_core/frontmatter_compat.py", "-B -m unittest test_round4_rules_and_parsers.TestRound4SpdxAndFrontmatterMutationKillers", "metapath"),
    ("source_header_core/model.py", "-B -m unittest test_round4_codec_model_workspace.TestRound4ModelBvaAndUnicodeMutationKillers", "metapath"),
    ("source_header_core/codec.py", "-B -m unittest test_round4_codec_model_workspace.TestRound4CodecMutationKillers", "metapath"),
    ("source_header_core/workspace.py", "-B -m unittest test_round4_codec_model_workspace.TestRound4WorkspaceMutationKillers", "metapath"),
    ("source_header_core/cli_runtime.py", "-B -m unittest test_round4_runtime_and_fs.TestRound4CliRuntimeMutationKillers", "metapath"),
    ("source_header_core/adapters/fs_adapter.py", "-B -m unittest test_round4_runtime_and_fs.TestRound4FileSystemAndClockMutationKillers", "metapath"),
    ("source_header_core/adapters/clock_adapter.py", "-B -m unittest test_round4_runtime_and_fs.TestRound4FileSystemAndClockMutationKillers", "metapath"),
    ("source_header_core/adapters/env_adapter.py", "-B -m unittest test_round4_runtime_and_fs.TestRound4FileSystemAndClockMutationKillers", "metapath"),
    ("source_header_core/adapters/git_adapter.py", "-B -m unittest test_round4_git_and_services.TestRound4GitAdapterMutationKillers", "metapath"),
    ("source_header_core/pipe_io.py", "-B -m unittest test_pipe_io_contract.TestSourceHeaderPipeContract", "metapath"),
    ("source_header_core/services.py", "-B -m unittest test_round4_git_and_services.TestRound4ServicesMutationKillers test_pipe_io_contract.TestSourceHeaderPipeContract", "metapath"),
    ("source_header_core/cli.py", "-B -m unittest test_round4_cli_and_ports.TestRound4CliAndPortsMutationKillers test_pipe_io_contract.TestSourceHeaderPipeContract", "metapath"),
    ("source_header_core/ports.py", "-B -m unittest test_round4_cli_and_ports.TestRound4CliAndPortsMutationKillers", "metapath"),
)


class TestAstMutationKillRate(unittest.TestCase):
    """고급 테스트 #1: 무변이 기준선·임포트 오류 분리 AST 변이 및 전 모듈 mut-audit 실 스위트 >= 85% 게이트."""

    def _run_mutation_suite(
        self,
        relative_path: str,
        target_functions: set[str],
        oracle_callback,
        scratch_dir: Path,
    ) -> tuple[int, int, int, list[str]]:
        source_text = (HERE / relative_path).read_text(encoding="utf-8")
        module_tag = Path(relative_path).stem
        baseline_name = f"baseline_{module_tag}"
        baseline_module = _exec_mutated_module(ast.parse(source_text), baseline_name, scratch_dir)
        self.assertNotIn(baseline_name, sys.modules)
        oracle_callback(baseline_module)

        mutants = _collect_targeted_mutants(source_text, target_functions)
        self.assertGreater(len(mutants), 0, f"no mutants generated for {relative_path}")
        killed = 0
        oracle_invocations = 0
        survivors: list[str] = []
        for index, (label, mutated_tree) in enumerate(mutants):
            mutant_name = f"mut_{module_tag}_{index}"
            mutated_module = _exec_mutated_module(mutated_tree, mutant_name, scratch_dir)
            self.assertNotIn(mutant_name, sys.modules)
            oracle_invocations += 1
            try:
                oracle_callback(mutated_module)
                survivors.append(label)
            except _MUTANT_KILL_ERRORS:
                killed += 1
        return killed, len(mutants), oracle_invocations, survivors

    def test_unmutated_baseline_loads_and_passes_all_oracles(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            scratch = Path(temp_dir)
            for relative_path, _, oracle_callback in _MUTATION_TARGETS:
                with self.subTest(relative_path=relative_path):
                    source_text = (HERE / relative_path).read_text(encoding="utf-8")
                    probe_name = f"unmutated_probe_{Path(relative_path).stem}"
                    loaded = _exec_mutated_module(ast.parse(source_text), probe_name, scratch)
                    self.assertNotIn(probe_name, sys.modules)
                    oracle_callback(loaded)

    def test_mutation_kill_rate_across_core_domain_modules(self) -> None:
        total_killed = 0
        total_mutants = 0
        all_survivors: list[str] = []
        with tempfile.TemporaryDirectory() as temp_dir:
            scratch = Path(temp_dir)
            for relative_path, target_functions, oracle_callback in _MUTATION_TARGETS:
                killed, count, invocations, survivors = self._run_mutation_suite(
                    relative_path, target_functions, oracle_callback, scratch
                )
                self.assertEqual(invocations, count, f"oracle skipped on {relative_path}")
                module_rate = killed / count
                self.assertGreaterEqual(
                    module_rate,
                    0.85,
                    f"{relative_path} kill rate {module_rate:.1%} ({killed}/{count}) < 85%; survivors={survivors}",
                )
                total_killed += killed
                total_mutants += count
                all_survivors.extend(survivors)
        kill_rate = total_killed / total_mutants
        self.assertGreaterEqual(
            kill_rate,
            0.85,
            f"Aggregate mutation kill rate {kill_rate:.1%} ({total_killed}/{total_mutants}) < 85%; survivors={all_survivors}",
        )

    def test_mut_audit_plan_covers_every_production_module(self) -> None:
        planned = {target_path for target_path, _, _ in _MUT_AUDIT_REAL_SUITE_PLAN}
        production = {"source-header.py"} | {
            path.relative_to(HERE).as_posix() for path in (HERE / "source_header_core").rglob("*.py")
        }
        self.assertEqual(planned, production)

    @unittest.skipUnless(MUT_AUDIT_PATH.exists(), "engineering-baselines/mut-audit.py 없음")
    def test_mut_audit_real_suite_per_module_gate_across_core_modules(self) -> None:
        worker_count = str(min(8, max(1, os.cpu_count() or 4)))
        for target_path, test_command, sandbox_mode in _MUT_AUDIT_REAL_SUITE_PLAN:
            with self.subTest(target_path=target_path):
                completed = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        str(MUT_AUDIT_PATH),
                        "--repo-root",
                        str(HERE),
                        "--python",
                        sys.executable,
                        "--sandbox",
                        sandbox_mode,
                        "--workers",
                        worker_count,
                        "--no-coverage-guided",
                        "--test-cmd",
                        test_command,
                        "--min-score",
                        "85",
                        "--json",
                        target_path,
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, f"{target_path} failed: {completed.stdout}\n{completed.stderr}")
                payload = json.loads(completed.stdout)
                summary = payload["summary"]
                self.assertEqual(payload["verdict"], "PASS", payload)
                self.assertEqual(summary["error"], 0, payload)
                self.assertGreaterEqual(summary["mutation_score_percent"], 85.0, payload)


if __name__ == "__main__":
    unittest.main()
