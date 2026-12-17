# ---
# title: test_architectural_fitness
# description: 전 저장소 arch-fitness --strict 게이트, Clean Architecture 계층 순수성, SDP 무역전 및 지연 임포트 격리 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 TestArchitecturalFitness가 테스트 파일을 면제하고 Ce 팬아웃·로컬 명명·SDP 역전·workspace/services의
#   직접 OS 호출을 놓쳤다. engineering-baselines/arch-fitness.py --strict를 전 저장소에 직접 실행하고
#   계층 순수성·SDP 무역전·신규 프로세스 Layer 0 임포트 격리를 자동 강제한다(Neal Ford, Building Evolutionary Architectures ·
#   소프트웨어 아키텍처 The Hard Parts; Robert C. Martin, 클린 소프트웨어 ADP/SDP/DIP; Tom Hombergs, 만들면서 배우는 클린 아키텍처).
# [동작] 준비: 저장소 내 모든 .py 파일 및 arch-fitness.py 경로 → 실행: arch-fitness --strict, AST 순수성 검사,
#   SDP 안정도 그래프 검사, 신규 프로세스 임포트 격리 검사 → 단언: 위반 0건 · 역전 0건 · 외부 계층 적재 0건.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] engineering-baselines/arch-fitness.py 외부 도구가 없는 독립 복제본에서는 해당 테스트 1건만 skip한다.
from __future__ import annotations

import ast
import json
import subprocess
import sys
import unittest
from pathlib import Path

from tests_support import HERE, MODULE_PATH

ARCH_FITNESS_PATH = HERE.parent / "engineering-baselines/arch-fitness.py"

_FORBIDDEN_OS_PATH_ATTRS = frozenset(
    {
        "exists",
        "is_symlink",
        "is_file",
        "is_dir",
        "resolve",
        "read_text",
        "write_text",
        "read_bytes",
        "write_bytes",
        "stat",
        "lstat",
        "iterdir",
        "glob",
        "rglob",
        "mkdir",
        "unlink",
        "rename",
    }
)


def _is_injected_fs_port_call(node: ast.Call) -> bool:
    if not isinstance(node.func, ast.Attribute) or not node.args:
        return False
    receiver = node.func.value
    if isinstance(receiver, ast.Name) and receiver.id == "filesystem":
        return True
    return isinstance(receiver, ast.Attribute) and receiver.attr == "filesystem"


def _imported_module_names(tree: ast.Module) -> set[str]:
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    return imported


def _called_forbidden_fs_apis(tree: ast.Module, forbidden_attrs: frozenset[str]) -> list[str]:
    hits: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id == "open":
            hits.append(f"open@L{node.lineno}")
        elif (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in forbidden_attrs
            and not _is_injected_fs_port_call(node)
        ):
            hits.append(f".{node.func.attr}@L{node.lineno}")
    return hits


def _module_name_for_path(py_file: Path) -> str:
    if py_file == MODULE_PATH:
        return "source-header"
    parts = list(py_file.relative_to(HERE).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _toplevel_internal_edges(tree: ast.Module, module_name: str, known: set[str]) -> set[str]:
    edges: set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            edges.update(alias.name for alias in stmt.names if alias.name in known and alias.name != module_name)
        elif isinstance(stmt, ast.ImportFrom) and stmt.module and stmt.module in known and stmt.module != module_name:
            edges.add(stmt.module)
    return edges


class TestArchitecturalFitness(unittest.TestCase):
    """Neal Ford Architectural Fitness Functions: 전 저장소 arch-fitness --strict, 계층 순수성, SDP, 지연 격리."""

    @unittest.skipUnless(ARCH_FITNESS_PATH.exists(), "engineering-baselines/arch-fitness.py 없음")
    def test_arch_fitness_strict_zero_violations_across_entire_repo(self) -> None:
        result = subprocess.run(
            [sys.executable, "-B", str(ARCH_FITNESS_PATH), "--repo-root", str(HERE), "--strict", "--json", str(HERE)],
            capture_output=True,
            text=True,
            check=False,
        )
        payload = json.loads(result.stdout)
        self.assertEqual(
            (result.returncode, payload["verdict"], payload["summary"]["violations"]),
            (0, "PASS", 0),
            json.dumps(payload["violations"], ensure_ascii=False, indent=2),
        )

    def test_ff05_clean_architecture_layer_purity_strict(self) -> None:
        for layer0_file in (HERE / "source_header_core/model.py", HERE / "source_header_core/frontmatter_compat.py"):
            imported = _imported_module_names(ast.parse(layer0_file.read_text(encoding="utf-8"), str(layer0_file)))
            self.assertEqual([name for name in imported if name.startswith("source_header_core")], [], str(layer0_file))

        ports_tree = ast.parse((HERE / "source_header_core/ports.py").read_text(encoding="utf-8"))
        self.assertEqual(_imported_module_names(ports_tree) & {"os", "sys", "io", "subprocess"}, set())

        pure_files = [
            *sorted((HERE / "source_header_core/rules").glob("*.py")),
            HERE / "source_header_core/workspace.py",
            HERE / "source_header_core/services.py",
            HERE / "source_header_core/codec.py",
            HERE / "source_header_core/spdx.py",
        ]
        for pure_file in pure_files:
            tree = ast.parse(pure_file.read_text(encoding="utf-8"), str(pure_file))
            self.assertEqual(_imported_module_names(tree) & {"os", "subprocess"}, set(), str(pure_file))
            self.assertEqual(_called_forbidden_fs_apis(tree, _FORBIDDEN_OS_PATH_ATTRS), [], str(pure_file))

        services_tree = ast.parse((HERE / "source_header_core/services.py").read_text(encoding="utf-8"))
        forbidden_service_targets = {
            "source_header_core.adapters",
            "source_header_core.cli",
            "source_header_core.rules",
            "source_header_core.rules.engine",
        }
        self.assertEqual(
            _toplevel_internal_edges(services_tree, "source_header_core.services", forbidden_service_targets),
            set(),
        )

        fs_tree = ast.parse((HERE / "source_header_core/adapters/fs_adapter.py").read_text(encoding="utf-8"))
        self.assertNotIn("source_header_core.spdx", _imported_module_names(fs_tree))

    def test_sdp_zero_instability_inversions_in_production_graph(self) -> None:
        prod_files = [MODULE_PATH, *sorted((HERE / "source_header_core").rglob("*.py"))]
        known = {_module_name_for_path(py_file) for py_file in prod_files}
        edges: dict[str, set[str]] = {}
        afferent: dict[str, int] = {name: 0 for name in known}
        for py_file in prod_files:
            name = _module_name_for_path(py_file)
            tree = ast.parse(py_file.read_text(encoding="utf-8"), str(py_file))
            out_edges = _toplevel_internal_edges(tree, name, known)
            edges[name] = out_edges
            for callee in out_edges:
                afferent[callee] += 1
        instability = {
            name: (len(edges[name]) / (afferent[name] + len(edges[name])) if (afferent[name] + len(edges[name])) else 0.0)
            for name in known
        }
        inversions = [
            (caller, round(instability[caller], 3), callee, round(instability[callee], 3))
            for caller, callees in sorted(edges.items())
            for callee in sorted(callees)
            if instability[caller] < instability[callee]
        ]
        self.assertEqual(inversions, [], f"SDP inversions detected: {inversions}")

    def test_r2_d3_layer0_and_subpackage_imports_stay_isolated_in_fresh_process(self) -> None:
        probes = (
            ("from source_header_core.model import Finding", {"source_header_core", "source_header_core.model"}),
            (
                "from source_header_core.frontmatter_compat import parse_frontmatter",
                {"source_header_core", "source_header_core.frontmatter_compat"},
            ),
            (
                "from source_header_core.rules.schema_rules import rule_required",
                {
                    "source_header_core",
                    "source_header_core.model",
                    "source_header_core.rules",
                    "source_header_core.rules.schema_rules",
                },
            ),
            (
                "from source_header_core.adapters.clock_adapter import FrozenSystemClock",
                {
                    "source_header_core",
                    "source_header_core.model",
                    "source_header_core.adapters",
                    "source_header_core.adapters.clock_adapter",
                },
            ),
        )
        for import_stmt, expected_core in probes:
            with self.subTest(import_stmt=import_stmt):
                code = (
                    f"import json, sys; sys.path.insert(0, {str(HERE)!r}); "
                    f"{import_stmt}; "
                    "print(json.dumps({"
                    "'core': sorted(k for k in sys.modules if k.startswith('source_header_core')), "
                    "'heavy': sorted(k for k in ('argparse', 'subprocess', 'tempfile') if k in sys.modules)"
                    "}))"
                )
                completed = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, check=True)
                payload = json.loads(completed.stdout)
                self.assertEqual(set(payload["core"]), expected_core)
                self.assertEqual(payload["heavy"], [])


if __name__ == "__main__":
    unittest.main()
