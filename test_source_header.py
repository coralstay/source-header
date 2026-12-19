# ---
# title: test_source_header
# description: source-header.py 단위·통합 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# task: TASK-1
# created_date: '2026-10-31'
# updated_date: '2026-12-19'
# ---
# [왜] lint · init · fix · hook 규칙은 저장소마다 커밋을 막는 도구라, 규칙을 더하거나 바꿀 때 기존 동작이
#   깨지지 않았는지 기계로 지켜야 한다.
# [동작] 준비: importlib 로 source-header.py 를 불러오고 임시 디렉터리 · 임시 git 저장소를 만든다 →
#   실행: 함수를 직접 부르거나 CLI 를 subprocess 로 돌린다 → 단언: Finding 의 코드 · 수준 · 줄,
#   종료 코드, 파일 내용
# [확인] 이 파일 자체. 2026-11-30 실행에서 이 파일과 test_backlog_cleanup.py 를 합쳐 통과(카드 TASK-44 Notes)
# [한계] 실제 저장소에 설치된 훅 경로(core.hooksPath)로 커밋을 막는 흐름은 덮지 않는다(TASK-28 범위).
# TASK-1: source-header 1단계 - 헤더 스키마·파서·lint·init·fix·status·new
# TASK-2: source-header 2단계 - hook pre-commit 진입점 · bin 링크 · LICENSE
# TASK-3: source-header 6단계 - 기존 파일 적용 · .mailmap 기반 authors 정규화
# TASK-44: 주석 4절 규칙 - 헤더 아래 [왜] [동작] [확인] [한계] · lint Q001 · N001
#
# 하이픈이 든 source-header.py는 import 문으로 못 불러오므로 importlib로 로드한다.
# git이 필요한 테스트는 임시 디렉터리에 저장소를 새로 만들어 CLI를 subprocess로 돌린다.
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
MODULE_PATH = HERE / "source-header.py"
spec = importlib.util.spec_from_file_location("source_header", MODULE_PATH)
assert spec is not None and spec.loader is not None
sh = importlib.util.module_from_spec(spec)
sys.modules["source_header"] = sh
spec.loader.exec_module(sh)  # ---- 1

# ~/githubs 아래 이웃 저장소(claude-code-agile-hooks)의 work_order.py. 없으면 관련 테스트는 건너뛴다.
WORK_ORDER = (
    HERE.parents[1]
    / "coralstay-software-factory/components/claude-code-agile-hooks/scripts/work_order.py"
)

CANONICAL_FIELDS = {
    "title": "demo",
    "description": "데모 파일",
    "authors": ["coralstay"],
    "license": "AGPL-3.0-only",
    "status": "draft",
    "task": "TASK-1",
    "created_date": "2026-10-01",
    "updated_date": "2026-10-31 09:30",
}


def commented(block: str, prefix: str) -> str:
    """`---` 블록 텍스트의 각 줄에 주석 접두사를 붙인다."""
    return "".join(f"{prefix} {line}".rstrip() + "\n" for line in block.splitlines())


FOUR = (
    "# [왜] 겪은 불편\n"
    "# [동작] 입력 → 처리 → 출력\n"
    "#   이어지는 줄\n"
    "# [확인] 테스트\n"
    "# [한계] 남은 한계\n"
)


def py_file(fields: dict, body: str = "print(1)\n", sections: str = FOUR) -> str:
    return sh.render_header(fields, "#") + sections + body


def fields_with(**changes) -> dict:
    """CANONICAL_FIELDS에서 값을 바꾸거나(None이면 지운다) 더한 사본."""
    out = dict(CANONICAL_FIELDS)
    for key, value in changes.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def run_cli(args: list[str], cwd) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(MODULE_PATH), *args],
        cwd=cwd, capture_output=True, text=True, check=False,  # ---- 2
    )


def codes(findings) -> list[str]:
    return [f.code for f in findings]


class TempDirCase(unittest.TestCase):
    """임시 디렉터리 하나를 쓰는 테스트 기반 클래스."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def lint(self, fields: dict, strict: bool = False, **context_kwargs) -> list:
        context = sh.LintContext(path="a.py", root=self.tmp, strict=strict, **context_kwargs)
        return sh.lint_text(py_file(fields), "a.py", context)


def load_work_order():
    module_spec = importlib.util.spec_from_file_location("work_order_ref", WORK_ORDER)
    assert module_spec is not None and module_spec.loader is not None
    mod = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(mod)
    return mod


PARSER_SAMPLES = [
    "---\ntitle: a\nauthors: [x, y]\n---\n",
    "---\nid: TASK-1\nlabels:\n  - tool\n  - ssot\ncreated_date: '2026-10-30 18:57'\n---\nbody\n",
    "---\ndescription: >-\n  여러 줄\n  설명\nstatus: \"In Progress\"\nempty: []\n---\n",
    "---\nk: 'it''s'\nlist:\n  -\n  - b\n---\n",
    "no frontmatter\n",
]


# == AC/DoD ==


class TestExtractRender(unittest.TestCase):
    """TASK-1#1 헤더 추출·렌더"""

    def test_prefix_table(self) -> None:
        """TASK-1#1 확장자별 주석 접두사(# // --, .md는 접두사 없음)"""
        cases = {
            "a.py": "#", "a.sh": "#", "a.yaml": "#", "a.toml": "#", "a.rb": "#",
            "a.ts": "//", "a.go": "//", "a.rs": "//", "a.java": "//", "a.cpp": "//",
            "a.sql": "--", "a.lua": "--", "a.md": "",
        }
        for name, prefix in cases.items():
            with self.subTest(name=name):
                self.assertEqual(sh.prefix_for(name), prefix)
        self.assertIsNone(sh.prefix_for("a.json"))

    def test_extract_each_prefix(self) -> None:
        """TASK-1#1 # // -- 접두사 헤더를 같은 필드로 읽는다"""
        block = sh.render_header(CANONICAL_FIELDS, "")
        for name, prefix in (("a.py", "#"), ("a.ts", "//"), ("a.sql", "--")):
            with self.subTest(name=name):
                text = commented(block, prefix) + "body\n"
                header = sh.extract_header(text, name)
                self.assertIsNotNone(header)
                self.assertEqual(header.fields, CANONICAL_FIELDS)
                self.assertEqual((header.start, header.end), (1, 10))
                self.assertEqual(header.lines["status"], 6)

    def test_markdown_plain_block(self) -> None:
        """TASK-1#1 .md는 1번 줄의 일반 --- 블록이다"""
        text = sh.render_header(CANONICAL_FIELDS, "") + "# 제목\n"
        header = sh.extract_header(text, "README.md")
        self.assertEqual(header.fields, CANONICAL_FIELDS)
        self.assertEqual(header.prefix, "")

    def test_skips_shebang_and_encoding(self) -> None:
        """TASK-1#1 shebang·encoding 줄 다음의 헤더를 찾는다"""
        text = (
            "#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n"
            + commented(sh.render_header(CANONICAL_FIELDS, ""), "#")
            + "print(1)\n"
        )
        header = sh.extract_header(text, "x.py")
        self.assertEqual(header.fields, CANONICAL_FIELDS)
        self.assertEqual(header.start, 3)

    def test_no_header(self) -> None:
        """TASK-1#1 헤더가 없거나 닫히지 않으면 None"""
        self.assertIsNone(sh.extract_header("print(1)\n", "x.py"))
        self.assertIsNone(sh.extract_header("# ---\n# title: a\nprint(1)\n", "x.py"))
        self.assertIsNone(sh.extract_header("x", "x.json"))

    def _assert_sample_matches_agile_hooks(self, sample: str, ref) -> None:
        self.assertEqual(sh.parse_frontmatter(sample), ref.parse_frontmatter(sample))
        if not sample.startswith("---"):
            return
        block = sample.split("---\n", 2)
        header_text = "---\n" + block[1] + "---\n"
        for name, prefix in (("a.py", "#"), ("a.go", "//")):
            header = sh.extract_header(commented(header_text, prefix), name)
            self.assertEqual(header.fields, ref.parse_frontmatter(sample))

    @unittest.skipUnless(WORK_ORDER.exists(), "agile-hooks work_order.py 없음")
    def test_parser_matches_agile_hooks(self) -> None:
        """TASK-1#1 접두사 제거 후 파싱 결과가 agile-hooks parse_frontmatter와 같다"""
        ref = load_work_order()
        self.assertEqual(sh.KEY_RE.pattern, ref.KEY_RE.pattern)
        for sample in PARSER_SAMPLES:
            with self.subTest(sample=sample):
                self._assert_sample_matches_agile_hooks(sample, ref)

    def test_render_field_order_and_unknown(self) -> None:
        """TASK-1#1 render는 FIELD_ORDER를 고정하고 모르는 필드는 뒤에 보존한다"""
        fields = {"zeta": "1", "updated_date": "2026-10-31", "title": "t", "alpha": ["a"]}
        out = sh.render_header(fields, "#").splitlines()
        self.assertEqual(
            out,
            [
                "# ---",
                "# title: t",
                "# updated_date: '2026-10-31'",
                "# zeta: 1",
                "# alpha: [a]",
                "# ---",
            ],
        )

    def test_round_trip_lossless(self) -> None:
        """TASK-1#1 extract→render 왕복이 무손실이다"""
        tricky = dict(
            CANONICAL_FIELDS,
            description="콜론: 과 # 해시, 'quote'",
            labels=[],
            reviewers=["a", "b"],
            upstream="https://example.com/x#frag",
            extra="[not a list]",
            blank="",
        )
        for name, prefix in (("a.py", "#"), ("a.ts", "//"), ("a.sql", "--"), ("a.md", "")):
            with self.subTest(name=name):
                block = sh.render_header(tricky, prefix)
                text = ("#!/bin/x\n" if prefix == "#" else "") + block + "rest\n"
                header = sh.extract_header(text, name)
                self.assertEqual(header.fields, tricky)
                self.assertEqual(sh.render_header(header.fields, prefix), block)

    def test_yaml_comments_are_ignored(self) -> None:
        """TASK-1#1 헤더 안 YAML 주석(템플릿의 필드 설명)은 값에 섞이지 않는다"""
        text = textwrap.dedent(
            """\
            # ---
            # title: demo  # 필수 · str · 파일 이름
            # # reviewers: []  # 선택
            # upstream: 'a #b'  # 따옴표 안의 #은 값
            # ---
            """
        )
        header = sh.extract_header(text, "a.py")
        self.assertEqual(header.fields, {"title": "demo", "upstream": "a #b"})


class TestLintFormat(TempDirCase):
    """TASK-1#2 lint 형식 규칙과 출력 형식"""

    def test_valid_header_has_no_findings(self) -> None:
        """TASK-1#2 올바른 헤더는 아무것도 보고하지 않는다"""
        self.assertEqual(self.lint(CANONICAL_FIELDS), [])

    def test_missing_required_field(self) -> None:
        """TASK-1#2 필수 필드 누락은 오류(F001)이고 헤더 시작 줄을 가리킨다"""
        for key in sh.REQUIRED:
            with self.subTest(key=key):
                found = self.lint(fields_with(**{key: None}))
                self.assertIn("F001", codes(found))
                miss = next(f for f in found if f.code == "F001")
                self.assertEqual((miss.level, miss.line), ("error", 1))
                self.assertIn(key, miss.message)

    def test_no_header(self) -> None:
        """TASK-1#2 헤더가 없으면 H001, 닫히지 않았으면 H002"""
        lint_context = sh.LintContext(path="a.py", root=self.tmp)
        self.assertEqual(codes(sh.lint_text("print(1)\n", "a.py", lint_context)), ["H001"])
        self.assertEqual(codes(sh.lint_text("# ---\n# title: a\nx = 1\n", "a.py", lint_context)), ["H002"])

    def test_status_enum(self) -> None:
        """TASK-1#2 status는 draft·review·published·deprecated·archived 중 하나(S001)"""
        found = self.lint(fields_with(status="done"))
        self.assertEqual(codes(found), ["S001"])
        self.assertEqual(found[0].line, 6)
        self.assertEqual(found[0].level, "error")

    def test_date_format_and_real_date(self) -> None:
        """TASK-1#2 날짜는 YYYY-MM-DD 또는 YYYY-MM-DD HH:MM이고 실존해야 한다(D001)"""
        for bad in ("2026/10/31", "2026-02-30", "2026-10-31 25:00", "31-10-2026", "2026-10-31T09:00"):
            with self.subTest(bad=bad):
                self.assertIn("D001", codes(self.lint(fields_with(updated_date=bad))))
        for good in ("2026-10-31", "2026-10-31 09:30", "2024-02-29"):
            with self.subTest(good=good):
                self.assertEqual(self.lint(fields_with(created_date=good, updated_date=good)), [])

    def test_list_field_types(self) -> None:
        """TASK-1#2 authors·reviewers·labels는 리스트(F003), 나머지는 스칼라(F004)"""
        self.assertEqual(codes(self.lint(fields_with(authors="coralstay"))), ["F003"])
        self.assertEqual(codes(self.lint(fields_with(labels="tool"))), ["F003"])
        self.assertEqual(codes(self.lint(fields_with(title=["a"]))), ["F004"])

    def test_empty_values(self) -> None:
        """TASK-1#2 빈 필수 값은 오류(F005), 단 description은 init이 비워 두므로 경고"""
        self.assertEqual(codes(self.lint(fields_with(title=""))), ["F005"])
        self.assertEqual(codes(self.lint(fields_with(authors=[]))), ["F005"])
        found = self.lint(fields_with(description=""))
        self.assertEqual([(f.code, f.level) for f in found], [("F005", "warning")])

    def test_unknown_field_warning_or_strict_error(self) -> None:
        """TASK-1#2 모르는 필드는 경고, --strict면 오류(F002)"""
        found = self.lint(fields_with(owner="x"))
        self.assertEqual([(f.code, f.level) for f in found], [("F002", "warning")])
        found = self.lint(fields_with(owner="x"), strict=True)
        self.assertEqual([(f.code, f.level) for f in found], [("F002", "error")])

    def test_finding_format(self) -> None:
        """TASK-1#2 출력은 path:line: level: message (code)"""
        finding = sh.Finding("a.py", 6, "error", "S001", "bad status")
        self.assertEqual(finding.format(), "a.py:6: error: bad status (S001)")

    def test_cli_exit_codes(self) -> None:
        """TASK-1#2 CLI: 오류가 있으면 exit 1, 경고만 있으면 exit 0, --strict면 모르는 필드도 exit 1"""
        self.write("ok.py", py_file(CANONICAL_FIELDS))
        self.write("warn.py", py_file(fields_with(owner="x")))
        result = run_cli(["lint", "ok.py", "warn.py"], self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"^warn\.py:\d+: warning: .* \(F002\)$")
        self.assertEqual(run_cli(["lint", "--strict", "warn.py"], self.tmp).returncode, 1)
        self.write("bad.py", py_file(fields_with(status="nope")))
        result = run_cli(["lint", "bad.py"], self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("bad.py:6: error:", result.stdout)


PUBLISHED = fields_with(
    status="published",
    reviewers=["human"],
    reviewed_date="2026-10-10",
    published_date="2026-10-11",
    updated_date="2026-10-31",
)


class TestLintLifecycle(TempDirCase):
    """TASK-1#3 상태 조건·날짜 순서 규칙"""

    def test_reviewers_required_from_review(self) -> None:
        """TASK-1#3 TASK-1#B1 review·published·deprecated·archived면 reviewers가 있어야 한다"""
        self.assertEqual(codes(self.lint(fields_with(status="review", reviewers=["h"]))), [])
        self.assertEqual(codes(self.lint(fields_with(status="review"))), ["B1"])
        self.assertEqual(codes(self.lint(fields_with(status="review", reviewers=[]))), ["B1"])
        self.assertEqual(codes(self.lint(fields_with(reviewers=None))), [])  # draft는 무관
        no_reviewers = {k: v for k, v in PUBLISHED.items() if k != "reviewers"}
        self.assertIn("B1", codes(self.lint(no_reviewers)))

    def test_published_needs_review_and_publish_dates(self) -> None:
        """TASK-1#3 TASK-1#B2 published면 reviewed_date와 published_date가 있어야 한다"""
        self.assertEqual(self.lint(PUBLISHED), [])
        for key in ("reviewed_date", "published_date"):
            with self.subTest(key=key):
                found = self.lint(dict(PUBLISHED, **{key: ""}))
                self.assertEqual(codes(found), ["B2"])
                self.assertIn(key, found[0].message)

    def test_deprecated_needs_date_and_successor(self) -> None:
        """TASK-1#3 TASK-1#B3 deprecated·archived면 deprecated_date와 superseded_by가 있어야 한다"""
        for status in ("deprecated", "archived"):
            ok = fields_with(status=status, reviewers=["h"], deprecated_date="2026-10-31",
                             superseded_by="new.py")
            with self.subTest(status=status):
                self.assertEqual(self.lint(ok), [])
                self.assertEqual(codes(self.lint(dict(ok, superseded_by=""))), ["B3"])
                self.assertEqual(codes(self.lint(dict(ok, deprecated_date=""))), ["B3"])

    def test_date_order(self) -> None:
        """TASK-1#3 TASK-1#B4 created ≤ reviewed ≤ published ≤ deprecated, created ≤ updated"""
        self.assertEqual(codes(self.lint(fields_with(updated_date="2026-09-30"))), ["B4"])
        self.assertEqual(codes(self.lint(dict(PUBLISHED, reviewed_date="2026-10-12"))), ["B4"])
        self.assertEqual(codes(self.lint(dict(PUBLISHED, reviewed_date="2026-09-01"))), ["B4"])
        dep = dict(PUBLISHED, status="deprecated", superseded_by="x.py",
                   deprecated_date="2026-10-05")
        self.assertEqual(codes(self.lint(dep)), ["B4"])
        # 같은 날의 시각 차이는 순서 위반으로 보지 않는다(날짜 단위 비교)
        same_day = fields_with(created_date="2026-10-31 10:00", updated_date="2026-10-31")
        self.assertEqual(self.lint(same_day), [])
        # 형식이 틀린 날짜는 D001만 보고하고 순서 비교에서는 뺀다
        self.assertEqual(codes(self.lint(fields_with(updated_date="2026-13-01"))), ["D001"])


LICENSE_TEXTS = {
    "AGPL-3.0-only": "                    GNU AFFERO GENERAL PUBLIC LICENSE\n"
                     "                       Version 3, 19 November 2007\n",
    "GPL-3.0-only": "                    GNU GENERAL PUBLIC LICENSE\n"
                    "                       Version 3, 29 June 2007\n",
    "MIT": "MIT License\n\nCopyright (c) 2026 coralstay\n\n"
           "Permission is hereby granted, free of charge, to any person obtaining a copy\n",
    "Apache-2.0": "\n                                 Apache License\n"
                  "                           Version 2.0, January 2004\n",
    "BSD-3-Clause": "Copyright (c) 2026\n\nRedistribution and use in source and binary forms, "
                    "with or without\nmodification, are permitted provided that ...\n"
                    "3. Neither the name of the copyright holder nor the names of its\n",
}


class TestLintLicense(TempDirCase):
    """TASK-1#4 라이선스 규칙"""

    def test_spdx_expression(self) -> None:
        """TASK-1#4 TASK-1#B5 license는 SPDX 식별자 또는 AND/OR/WITH 식이어야 한다"""
        for good in ("MIT", "AGPL-3.0-only", "(MIT OR Apache-2.0)", "Apache-2.0 AND MIT",
                     "GPL-2.0-or-later WITH Classpath-exception-2.0", "LicenseRef-Proprietary",
                     "mit", "MIT AND (BSD-3-Clause OR Apache-2.0)", "GPL-2.0+"):
            with self.subTest(good=good):
                self.assertTrue(sh.valid_spdx(good))
                self.assertEqual(self.lint(fields_with(license=good)), [])
        for bad in ("MIT License", "GPL", "MIT OR", "MIT WITH Apache-2.0", "(MIT",
                    "Foo-1.0", "MIT Apache-2.0", "AND MIT"):
            with self.subTest(bad=bad):
                self.assertFalse(sh.valid_spdx(bad))
                self.assertEqual(codes(self.lint(fields_with(license=bad))), ["B5"])

    def test_spdx_identifier_line(self) -> None:
        """TASK-1#4 SPDX-License-Identifier 줄(헤더 필드 또는 머리 주석)은 license와 같아야 한다"""
        lint_context = sh.LintContext(path="a.py", root=self.tmp)
        same = py_file(fields_with(), "# SPDX-License-Identifier: AGPL-3.0-only\nx = 1\n")
        self.assertEqual(sh.lint_text(same, "a.py", lint_context), [])
        other = py_file(fields_with(), "# SPDX-License-Identifier: MIT\nx = 1\n")
        found = sh.lint_text(other, "a.py", sh.LintContext(path="a.py", root=self.tmp))
        self.assertEqual([(f.code, f.level, f.line) for f in found], [("L1", "error", 11 + FOUR.count("\n"))])
        as_field = fields_with(**{"SPDX-License-Identifier": "MIT"})
        self.assertEqual(codes(self.lint(as_field)), ["L1"])
        as_field_ok = fields_with(**{"SPDX-License-Identifier": "AGPL-3.0-only"})
        self.assertEqual(self.lint(as_field_ok), [])  # 알려진 키라 F002도 아니다

    def test_repo_license_detection(self) -> None:
        """TASK-1#4 저장소 LICENSE 첫머리에서 SPDX 식별자를 감지한다"""
        self.assertIsNone(sh.repo_license(self.tmp))
        for spdx, text in LICENSE_TEXTS.items():
            with self.subTest(spdx=spdx):
                self.write("LICENSE", text)
                self.assertEqual(sh.repo_license(self.tmp), spdx)

    def test_differs_from_repo_license_warns(self) -> None:
        """TASK-1#4 저장소 기본 라이선스와 다르면 경고(L2), 같은 계열(-only/-or-later)이나 식에 들어 있으면 통과"""
        found = self.lint(fields_with(license="MIT"), default_license="AGPL-3.0-only")
        self.assertEqual([(f.code, f.level) for f in found], [("L2", "warning")])
        for ok in ("AGPL-3.0-only", "AGPL-3.0-or-later", "MIT OR AGPL-3.0-only"):
            with self.subTest(ok=ok):
                self.assertEqual(self.lint(fields_with(license=ok), default_license="AGPL-3.0-only"), [])
        self.write("LICENSE", LICENSE_TEXTS["MIT"])
        self.write("a.py", py_file(CANONICAL_FIELDS))
        result = run_cli(["lint", "a.py"], self.tmp)
        self.assertEqual(result.returncode, 0)
        self.assertIn("(L2)", result.stdout)

    def test_upstream_needs_third_party_notice(self) -> None:
        """TASK-1#4 TASK-1#B6 upstream이 있는 파일은 THIRD_PARTY_NOTICES.md에 그 출처가 있어야 한다"""
        url = "https://github.com/karanb192/claude-code-hooks"
        found = self.lint(fields_with(upstream=url))
        self.assertEqual(codes(found), ["B6"])
        self.write("THIRD_PARTY_NOTICES.md", "# Notices\n\n- other (MIT)\n")
        self.assertEqual(codes(self.lint(fields_with(upstream=url))), ["B6"])
        self.write("THIRD_PARTY_NOTICES.md", f"# Notices\n\n- {url} (MIT)\n")
        self.assertEqual(self.lint(fields_with(upstream=url)), [])


class GitCase(TempDirCase):
    """임시 git 저장소 하나를 쓰는 테스트 기반 클래스."""

    def setUp(self) -> None:
        super().setUp()
        # TASK-3#4 사용자 전역·시스템 git 설정(mailmap.file, hooksPath 등)이 결과를 바꾸지 않게
        # 빈 전역 설정으로 격리한다. 하위 프로세스와 도구 내부의 git 호출이 모두 이 환경을 물려받는다.
        empty = self.tmp.parent / f"{self.tmp.name}.gitconfig"
        empty.write_text("", encoding="utf-8")
        self.addCleanup(empty.unlink, missing_ok=True)
        patcher = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(empty),
                                               "GIT_CONFIG_NOSYSTEM": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "tester")
        self.git("config", "user.email", "tester@example.com")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args: str, env: dict | None = None) -> str:
        result = subprocess.run(
            ["git", *args], cwd=self.tmp, capture_output=True, text=True, check=True,
            env={**os.environ, **(env or {})},
        )
        return result.stdout

    def commit(self, message: str, date: str | None = None, author: str | None = None) -> None:
        env = {}
        if date:
            env.update(GIT_AUTHOR_DATE=f"{date}T12:00:00", GIT_COMMITTER_DATE=f"{date}T12:00:00")
        args = ["commit", "-q", "-m", message]
        if author:
            args += ["--author", author]
        self.git(*args, env=env)

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return run_cli(list(args), self.tmp)


BAD = py_file(fields_with(status="bogus"))
GOOD = py_file(CANONICAL_FIELDS)


class TestLintTargets(GitCase):
    """TASK-1#5 lint 대상 선택"""

    def test_directory_recursion_and_default_excludes(self) -> None:
        """TASK-1#5 디렉터리는 재귀로 펼치고 기본 제외 경로와 모르는 확장자는 건너뛴다"""
        self.write("src/deep/a.py", BAD)
        self.write("src/b.ts", sh.render_header(fields_with(status="bogus"), "//"))
        for skipped in ("node_modules/x.py", ".venv/x.py", "backlog/tasks/x.md",
                        "opensource/x.py", "sub/node_modules/y.js", "data.json"):
            self.write(skipped, "no header\n")
        result = self.cli("lint", ".")
        self.assertEqual(result.returncode, 1)
        reported = sorted({line.split(":")[0] for line in result.stdout.splitlines()})
        self.assertEqual(reported, ["src/b.ts", "src/deep/a.py"])
        self.assertEqual(self.cli("lint").stdout, result.stdout)  # 인자가 없으면 "."

    def test_config_include_exclude(self) -> None:
        """TASK-1#5 .source-header.json의 include/exclude 글롭을 따른다"""
        self.write(".source-header.json", '{"include": ["src/**"], "exclude": ["src/gen/**"]}')
        self.write("src/a.py", BAD)
        self.write("src/gen/b.py", BAD)
        self.write("tools/c.py", BAD)
        result = self.cli("lint", ".")
        self.assertEqual([line.split(":")[0] for line in result.stdout.splitlines()], ["src/a.py"])

    def test_staged_reads_index_not_worktree(self) -> None:
        """TASK-1#5 --staged는 git show :path로 커밋될 내용을 검사한다"""
        # --staged는 최신성 규칙(B8)도 적용하므로 날짜를 오늘로 둔다 — 고정 날짜면 그날만 통과한다
        good = py_file(fields_with(updated_date=sh.today()))
        self.write("a.py", BAD)
        self.git("add", "a.py")
        self.write("a.py", good)  # 작업 트리만 고친다
        self.write("untracked.py", BAD)  # stage 안 된 파일은 대상이 아니다
        result = self.cli("lint", "--staged")
        self.assertEqual(result.returncode, 1)
        self.assertEqual({line.split(":")[0] for line in result.stdout.splitlines()}, {"a.py"})
        self.git("add", "a.py")
        self.write("a.py", BAD)  # 이번엔 index가 맞고 작업 트리가 틀렸다
        result = self.cli("lint", "--staged")
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_since_ref(self) -> None:
        """TASK-1#5 --since <ref>는 그 이후 바뀐 파일만 검사한다"""
        self.write("old.py", BAD)
        self.git("add", ".")
        self.commit("base")
        self.git("tag", "base")
        self.write("new.py", BAD)
        self.git("add", "new.py")
        self.commit("next")
        self.write("old_untouched.py", BAD)  # 추적되지 않은 파일은 diff에 없다
        result = self.cli("lint", "--since", "base")
        self.assertEqual(result.returncode, 1)
        self.assertEqual({line.split(":")[0] for line in result.stdout.splitlines()}, {"new.py"})
        bad_ref = self.cli("lint", "--since", "no-such-ref")
        self.assertEqual(bad_ref.returncode, 2)
        self.assertIn("no-such-ref", bad_ref.stderr)

    def test_paths_reported_relative_to_cwd(self) -> None:
        """TASK-1#5 하위 디렉터리에서 실행해도 --staged 경로는 cwd 기준으로 보인다"""
        self.write("pkg/a.py", BAD)
        self.git("add", ".")
        result = run_cli(["lint", "--staged"], self.tmp / "pkg")
        self.assertTrue(result.stdout.startswith("a.py:"), result.stdout)


TODAY = sh.today()


class TestInit(GitCase):
    """TASK-1#6 init"""

    def make_history(self) -> None:
        """alice가 1월에 추가하고, 2월에 이름을 바꾸고, bob이 3월에 고친 파일."""
        self.write("LICENSE", LICENSE_TEXTS["MIT"])
        self.write("tool_old.py", "#!/usr/bin/env python3\nprint(1)\n")
        self.git("add", ".")
        self.commit("add", "2026-01-05", "alice <a@example.com>")
        self.git("mv", "tool_old.py", "tool.py")
        self.commit("rename", "2026-02-01", "alice <a@example.com>")
        self.write("tool.py", "#!/usr/bin/env python3\nprint(2)\n")
        self.git("add", ".")
        self.commit("edit", "2026-03-01", "bob <b@example.com>")

    def test_git_derived_facts(self) -> None:
        """TASK-1#6 TASK-1#B7 created_date는 처음 추가된 커밋 날짜, authors는 git 작성자, license는 LICENSE"""
        self.make_history()
        self.assertEqual(sh.git_created_date(self.tmp, "tool.py"), "2026-01-05")
        self.assertEqual(sh.git_authors(self.tmp, "tool.py"), ["alice", "bob"])
        self.assertEqual(sh.repo_license(self.tmp), "MIT")
        self.assertIsNone(sh.git_created_date(self.tmp, "nope.py"))

    def test_init_inserts_derived_header(self) -> None:
        """TASK-1#6 TASK-1#B7 init은 git 유도 헤더 + status: draft + 빈 description을 shebang 뒤에 넣는다"""
        self.make_history()
        result = self.cli("init", "tool.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = (self.tmp / "tool.py").read_text()
        self.assertTrue(text.startswith("#!/usr/bin/env python3\n# ---\n"))
        self.assertTrue(text.endswith("# ---\nprint(2)\n"))
        header = sh.extract_header(text, "tool.py")
        self.assertEqual(header.fields, {
            "title": "tool",
            "description": "",
            "authors": ["alice", "bob"],
            "license": "MIT",
            "status": "draft",
            "created_date": "2026-01-05",
            "updated_date": "2026-03-01",
        })
        lint = self.cli("lint", "tool.py")
        self.assertEqual(lint.returncode, 0)  # 빈 description 경고만 남는다
        self.assertIn("(F005)", lint.stdout)

    def test_init_is_idempotent(self) -> None:
        """TASK-1#6 여러 번 실행해도 결과가 같다"""
        self.make_history()
        self.write("docs/guide.md", "# Guide\n")
        self.cli("init", ".")
        first = {p: (self.tmp / p).read_text() for p in ("tool.py", "docs/guide.md")}
        result = self.cli("init", ".")
        self.assertEqual(result.returncode, 0)
        second = {p: (self.tmp / p).read_text() for p in ("tool.py", "docs/guide.md")}
        self.assertEqual(first, second)
        self.assertTrue(first["docs/guide.md"].startswith("---\ntitle: guide\n"))

    def test_init_untracked_file_and_license_fallback(self) -> None:
        """TASK-1#6 TASK-1#B7 추적 안 된 파일은 오늘 날짜·git 사용자, LICENSE가 없으면 --license 또는 NOASSERTION"""
        self.write("new.ts", "export const x = 1;\n")
        self.cli("init", "new.ts")
        fields = sh.extract_header((self.tmp / "new.ts").read_text(), "new.ts").fields
        self.assertEqual(fields["created_date"], TODAY)
        self.assertEqual(fields["updated_date"], TODAY)
        self.assertEqual(fields["authors"], ["tester"])
        self.assertEqual(fields["license"], "NOASSERTION")
        self.write("other.sql", "select 1;\n")
        self.cli("init", "--license", "AGPL-3.0-only", "other.sql")
        text = (self.tmp / "other.sql").read_text()
        self.assertTrue(text.startswith("-- ---\n"))
        self.assertEqual(sh.extract_header(text, "other.sql").fields["license"], "AGPL-3.0-only")


OLD = fields_with(created_date="2026-10-01", updated_date="2026-10-02")


class TestFixStaged(GitCase):
    """TASK-1#7 fix --staged"""

    def setUp(self) -> None:
        super().setUp()
        self.write("a.py", py_file(OLD, "x = 1\n"))
        self.git("add", ".")
        self.commit("base")

    def updated(self, where: str = "worktree") -> str:
        text = self.git("show", ":a.py") if where == "index" else (self.tmp / "a.py").read_text()
        return sh.extract_header(text, "a.py").fields["updated_date"]

    def test_body_change_sets_today_and_restages(self) -> None:
        """TASK-1#7 TASK-1#B8 본문이 HEAD와 달라진 staged 파일의 updated_date는 오늘이고 다시 stage된다"""
        self.write("a.py", py_file(OLD, "x = 2\n"))
        self.git("add", "a.py")
        result = self.cli("fix", "--staged")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.updated(), TODAY)
        self.assertEqual(self.updated("index"), TODAY)
        self.assertEqual(self.git("diff", "--name-only"), "")  # 작업 트리 = 인덱스
        self.assertIn("a.py", result.stdout)
        # 고친 결과는 lint --staged를 통과한다
        self.assertEqual(self.cli("lint", "--staged").returncode, 0)

    def test_header_only_change_keeps_date(self) -> None:
        """TASK-1#7 TASK-1#B8 헤더만 바뀌고 본문이 HEAD와 같으면 updated_date를 건드리지 않는다"""
        self.write("a.py", py_file(dict(OLD, description="새 설명"), "x = 1\n"))
        self.git("add", "a.py")
        result = self.cli("fix", "--staged")
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertEqual(self.updated("index"), "2026-10-02")

    def test_new_file_gets_today(self) -> None:
        """TASK-1#7 TASK-1#B8 HEAD에 없던 새 파일도 본문이 달라진 것으로 본다"""
        self.write("b.py", py_file(OLD, "y = 1\n"))
        self.git("add", "b.py")
        self.assertEqual(self.cli("fix", "--staged").returncode, 0)
        text = self.git("show", ":b.py")
        self.assertEqual(sh.extract_header(text, "b.py").fields["updated_date"], TODAY)

    def test_partially_staged_is_refused(self) -> None:
        """TASK-1#7 TASK-1#B9 일부만 staged된 파일은 수정하지 않고 오류로 멈춘다(exit 1)"""
        self.write("a.py", py_file(OLD, "x = 2\n"))
        self.git("add", "a.py")
        self.write("a.py", py_file(OLD, "x = 3\n"))  # stage 안 한 변경
        before_index = self.git("show", ":a.py")
        before_tree = (self.tmp / "a.py").read_text()
        result = self.cli("fix", "--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("a.py", result.stdout + result.stderr)
        self.assertIn("B9", result.stdout + result.stderr)
        self.assertEqual(self.git("show", ":a.py"), before_index)
        self.assertEqual((self.tmp / "a.py").read_text(), before_tree)

    def test_preserves_comment_and_time_format(self) -> None:
        """TASK-1#7 TASK-1#B8 updated_date 줄만 바꾸고 그 줄의 설명 주석과 HH:MM 형식은 유지한다"""
        text = py_file(OLD, "x = 9\n").replace(
            "# updated_date: '2026-10-02'", "# updated_date: '2026-10-02 08:00'  # 커밋 때 자동"
        )
        self.write("a.py", text)
        self.git("add", "a.py")
        self.assertEqual(self.cli("fix", "--staged").returncode, 0)
        new_text = (self.tmp / "a.py").read_text()
        line = next(x for x in new_text.splitlines() if "updated_date" in x)
        self.assertRegex(line, rf"^# updated_date: '{TODAY} \d\d:\d\d'  # 커밋 때 자동$")
        self.assertEqual(new_text.replace(line, ""), text.replace(
            "# updated_date: '2026-10-02 08:00'  # 커밋 때 자동", ""))

    def test_lint_staged_reports_stale_date(self) -> None:
        """TASK-1#7 TASK-1#B8 fix를 건너뛴 커밋도 lint --staged가 옛 updated_date를 오류(B8)로 잡는다"""
        self.write("a.py", py_file(OLD, "x = 2\n"))
        self.git("add", "a.py")
        result = self.cli("lint", "--staged")
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stdout, r"^a\.py:\d+: error: .* \(B8\)$")
        self.assertEqual(self.cli("lint", "a.py").returncode, 0)  # 작업 트리 검사에는 HEAD 비교가 없다
        self.cli("fix", "--staged")
        self.assertEqual(self.cli("lint", "--staged").returncode, 0)


class TestStatusAndNew(GitCase):
    """TASK-1#8 status·new 명령"""

    def setUp(self) -> None:
        super().setUp()
        self.write("src/a.py", py_file(fields_with(task="TASK-1", updated_date="2026-10-30")))
        self.write("b.ts", sh.render_header(dict(PUBLISHED, task="TASK-2"), "//") + "x\n")
        self.write("c.py", py_file(fields_with(task=None)))
        self.write("plain.py", "print(1)\n")

    def test_status_table(self) -> None:
        """TASK-1#8 status는 헤더를 모아 STATUS·FILE·TASK·UPDATED 표를 출력한다"""
        result = self.cli("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [line.split() for line in result.stdout.splitlines()]
        self.assertEqual(rows, [
            ["STATUS", "FILE", "TASK", "UPDATED"],
            ["published", "b.ts", "TASK-2", "2026-10-31"],
            ["draft", "c.py", "-", "2026-10-31", "09:30"],
            ["draft", "src/a.py", "TASK-1", "2026-10-30"],
        ])
        # 열이 맞춰져 있다: 모든 줄에서 FILE 열이 같은 위치에서 시작한다
        starts = {line.index(row[1]) for line, row in zip(result.stdout.splitlines(), rows)}
        self.assertEqual(len(starts), 1)

    def test_status_filters(self) -> None:
        """TASK-1#8 --status/--task로 거른다"""
        result = self.cli("status", "--status", "published")
        self.assertEqual([line.split()[1] for line in result.stdout.splitlines()[1:]], ["b.ts"])
        result = self.cli("status", "--task", "TASK-1")
        self.assertEqual([line.split()[1] for line in result.stdout.splitlines()[1:]], ["src/a.py"])
        result = self.cli("status", "--task", "task-1")  # Backlog.md ID는 대소문자를 가리지 않는다
        self.assertEqual([line.split()[1] for line in result.stdout.splitlines()[1:]], ["src/a.py"])

    def test_new_creates_file_with_header(self) -> None:
        """TASK-1#8 new는 헤더가 들어간 새 파일을 만든다"""
        result = self.cli("new", "pkg/tool.sh", "--title", "tool", "--task", "TASK-9",
                          "--description", "도구 설명", "--license", "MIT")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = (self.tmp / "pkg/tool.sh").read_text()
        self.assertTrue(text.startswith("#!/usr/bin/env bash\n# ---\n"))
        self.assertEqual(sh.extract_header(text, "tool.sh").fields, {
            "title": "tool",
            "description": "도구 설명",
            "authors": ["tester"],
            "license": "MIT",
            "status": "draft",
            "task": "TASK-9",
            "created_date": TODAY,
            "updated_date": TODAY,
        })
        self.assertEqual(self.cli("lint", "pkg/tool.sh").returncode, 0)

    def test_new_refuses_existing_or_unknown(self) -> None:
        """TASK-1#8 이미 있는 파일은 덮지 않고(exit 1), 주석을 못 다는 형식은 거부한다(exit 2)"""
        before = (self.tmp / "plain.py").read_text()
        self.assertEqual(self.cli("new", "plain.py", "--title", "x").returncode, 1)
        self.assertEqual((self.tmp / "plain.py").read_text(), before)
        self.assertEqual(self.cli("new", "data.json", "--title", "x").returncode, 2)
        self.assertFalse((self.tmp / "data.json").exists())


TEMPLATES = ("python.py", "shell.sh", "typescript.ts", "go.go", "sql.sql", "markdown.md")
RULE_CODES = ("H001", "H002", "F001", "F002", "F003", "F004", "F005", "S001", "D001",
              "B1", "B2", "B3", "B4", "B5", "B6", "B8", "B9", "L1", "L2")


def find_ruff() -> str | None:
    local = Path.home() / "githubs/bin/ruff"
    if local.exists():
        return str(local)
    import shutil

    return shutil.which("ruff")


class TestDocsTemplatesDogfood(unittest.TestCase):
    """TASK-1#9 README·templates·자기 lint·ruff"""

    def test_templates_have_commented_fields(self) -> None:
        """TASK-1#9 언어별 템플릿은 필드마다 설명 주석을 달고, 헤더로 읽히며 lint 오류가 없다"""
        for name in TEMPLATES:
            with self.subTest(name=name):
                path = HERE / "templates" / name
                text = path.read_text(encoding="utf-8")
                header = sh.extract_header(text, name)
                self.assertIsNotNone(header)
                for key in sh.REQUIRED:
                    self.assertIn(key, header.fields)
                lines = text.split("\n")
                for key, lineno in header.lines.items():
                    self.assertRegex(lines[lineno - 1], r"\S\s+# \S", f"{key} 줄에 설명 주석 없음")
                lint_context = sh.LintContext(path=name, root=HERE)
                errors = [f for f in sh.lint_text(text, name, lint_context) if f.level == "error"]
                self.assertEqual(errors, [])

    def test_self_lint_passes(self) -> None:
        """TASK-1#9 TASK-1#D3 도구 자신의 소스·테스트·문서·템플릿이 자기 lint를 오류 없이 통과한다"""
        result = run_cli(["lint", "."], HERE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("error", result.stdout)
        status = run_cli(["status"], HERE).stdout
        for name in ("source-header.py", "test_source_header.py", "README.md", *TEMPLATES):
            self.assertIn(name, status)

    @unittest.skipUnless(find_ruff(), "ruff 없음")
    def test_ruff_passes(self) -> None:
        """TASK-1#9 TASK-1#D2 ruff check 통과"""
        result = subprocess.run([find_ruff(), "check", "."], cwd=HERE, capture_output=True, text=True,
                                check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_readme_documents_rules(self) -> None:
        """TASK-1#9 TASK-1#D5 README가 docs/GUIDE.md를 연결하고 GUIDE에 규칙 표·status 전이·사용법이 있다"""
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        guide = (HERE / "docs/GUIDE.md").read_text(encoding="utf-8")
        self.assertIn("docs/GUIDE.md", readme)
        for code in RULE_CODES:
            self.assertRegex(guide, rf"\|\s*{code}\s*\|", f"규칙 표에 {code} 없음")
        for section in ("## 규칙", "## status 전이", "## 사용법"):
            self.assertIn(section, guide)
        for status in sh.STATUSES:
            self.assertIn(status, guide)
        for command in ("lint", "init", "fix --staged", "status", "new"):
            self.assertIn(f"source-header {command}", readme)
            self.assertIn(f"source-header {command}", guide)

    def test_unittest_discovers_suite(self) -> None:
        """TASK-1#D1 python3 -m unittest로도 이 모듈의 테스트를 모두 찾는다(pytest 전용 기능 미사용)"""
        suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
        self.assertGreaterEqual(suite.countTestCases(), 40)


class TestBrokenSamples(GitCase):
    """TASK-1#D4 깨뜨린 샘플에서 예상 오류와 exit 1"""

    def test_broken_samples(self) -> None:
        """TASK-1#D4 필수 누락·잘못된 status·옛 updated_date·라이선스 불일치"""
        self.write("LICENSE", LICENSE_TEXTS["AGPL-3.0-only"])
        self.write("missing.py", py_file(fields_with(license=None)))
        self.write("status.py", py_file(fields_with(status="wip")))
        self.write("license.py", py_file(fields_with(), "# SPDX-License-Identifier: MIT\n"))
        self.write("stale.py", py_file(OLD, "x = 1\n"))
        self.git("add", "stale.py")
        self.commit("base")
        result = self.cli("lint", "missing.py", "status.py", "license.py")
        self.assertEqual(result.returncode, 1)
        got = {(line.split(":")[0], line.rsplit("(", 1)[1].rstrip(")")) for line in result.stdout.splitlines()}
        self.assertEqual(got, {("missing.py", "F001"), ("status.py", "S001"), ("license.py", "L1")})
        self.write("stale.py", py_file(OLD, "x = 2\n"))
        self.git("add", "stale.py")
        result = self.cli("lint", "--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("(B8)", result.stdout)
        self.assertEqual(self.cli("fix", "--staged").returncode, 0)
        self.assertEqual(self.cli("lint", "--staged").returncode, 0)


class TestHookPreCommit(GitCase):
    """TASK-2#1 hook pre-commit: fix --staged → lint --staged"""

    def setUp(self) -> None:
        super().setUp()
        self.write("a.py", py_file(OLD, "x = 1\n"))
        self.git("add", ".")
        self.commit("base")

    def opt_in(self) -> None:
        self.write(sh.CONFIG_NAME, "{}\n")

    def test_pass_runs_fix_then_lint(self) -> None:
        """TASK-2#1 설정이 있는 저장소에서 fix가 updated_date를 고치고 lint가 통과하면 exit 0"""
        self.opt_in()
        self.write("a.py", py_file(OLD, "x = 2\n"))
        self.git("add", "a.py")
        result = self.cli("hook", "pre-commit")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("updated_date", result.stdout)  # fix가 돌았다
        text = self.git("show", ":a.py")
        self.assertEqual(sh.extract_header(text, "a.py").fields["updated_date"], TODAY)

    def test_lint_error_blocks(self) -> None:
        """TASK-2#1 staged 파일에 lint 오류가 있으면 exit 1로 커밋을 막는다"""
        self.opt_in()
        self.write("b.py", BAD)
        self.git("add", "b.py")
        result = self.cli("hook", "pre-commit")
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stdout, r"b\.py:\d+: error: .*\(S001\)")

    def test_no_config_is_noop(self) -> None:
        """TASK-2#1 TASK-2#B2 .source-header.json이 없는 저장소는 깨진 파일이 있어도 조용히 exit 0"""
        self.write("b.py", BAD)
        self.git("add", "b.py")
        before = self.git("show", ":b.py")
        result = self.cli("hook", "pre-commit")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertEqual(self.git("show", ":b.py"), before)

    def test_fix_failure_skips_lint(self) -> None:
        """TASK-2#1 TASK-2#B1 fix가 실패(부분 staged)하면 lint를 돌리지 않고 같은 코드로 끝낸다"""
        self.opt_in()
        broken = py_file(dict(OLD, status="bogus"), "x = 2\n")
        self.write("a.py", broken)
        self.git("add", "a.py")
        self.write("a.py", broken + "y = 3\n")  # stage 안 한 변경 → fix B9
        result = self.cli("hook", "pre-commit")
        self.assertEqual(result.returncode, 1)
        self.assertIn("(B9)", result.stdout)
        self.assertNotIn("(S001)", result.stdout)  # lint가 돌았다면 S001이 나왔을 것

    def test_fix_exit_code_is_passed_through(self) -> None:
        """TASK-2#1 TASK-2#B1 fix의 exit 코드를 그대로 돌려주고 lint는 부르지 않는다. 성공하면 lint 코드를 돌려준다"""
        self.opt_in()
        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            with mock.patch.object(sh, "cmd_fix", return_value=3), \
                    mock.patch.object(sh, "cmd_lint", return_value=0) as lint:
                self.assertEqual(sh.main(["hook", "pre-commit"]), 3)
                lint.assert_not_called()
            with mock.patch.object(sh, "cmd_fix", return_value=0) as fix, \
                    mock.patch.object(sh, "cmd_lint", return_value=1) as lint:
                self.assertEqual(sh.main(["hook", "pre-commit"]), 1)
                self.assertTrue(fix.call_args.args[0].staged)
                self.assertTrue(lint.call_args.args[0].staged)
        finally:
            os.chdir(cwd)


class TestSymlinkInvocation(GitCase):
    """TASK-2#2 ~/githubs/bin 심볼릭 링크로 실행"""

    def test_runs_through_relative_symlink(self) -> None:
        """TASK-2#2 상대 경로 심볼릭 링크를 PATH에 두고 다른 디렉터리에서 --help·hook pre-commit이 동작한다"""
        self.assertTrue(os.access(MODULE_PATH, os.X_OK), "source-header.py에 실행 권한 없음")
        # macOS 임시 디렉터리는 /var → /private/var 링크 아래라, 상대 링크의 ..가 실제 경로를 따르도록 resolve한다
        bindir = self.tmp.resolve() / "bin"
        bindir.mkdir()
        (bindir / "source-header").symlink_to(os.path.relpath(MODULE_PATH, bindir))
        env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}"}

        def run(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(["source-header", *args], cwd=self.tmp, env=env,
                                  capture_output=True, text=True, check=False)

        result = run("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("hook", result.stdout)
        self.assertEqual(run("hook", "pre-commit").returncode, 0)  # 설정 없는 저장소 → opt-out

    def test_bin_link_exists(self) -> None:
        """TASK-2#2 ~/githubs/bin/source-header가 이 스크립트를 가리키는 상대 링크다"""
        link = Path.home() / "githubs/bin/source-header"
        if not link.is_symlink():
            self.skipTest("~/githubs/bin/source-header 없음(다른 머신)")
        self.assertFalse(os.path.isabs(os.readlink(link)))
        self.assertEqual(link.resolve(), MODULE_PATH)


class TestLicenseFile(unittest.TestCase):
    """TASK-2#3 LICENSE · README 라이선스 절"""

    def test_repo_license_is_agpl_and_no_l2(self) -> None:
        """TASK-2#3 저장소 LICENSE에서 AGPL-3.0을 감지하고 자기 lint에 L2 경고가 없다"""
        self.assertEqual(sh.repo_license(HERE), "AGPL-3.0-only")
        result = run_cli(["lint", "."], HERE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("(L2)", result.stdout)

    def test_readme_documents_license_and_hook(self) -> None:
        """TASK-2#3 README와 docs/GUIDE.md에 라이선스 절(AGPL-3.0-only)과 hook pre-commit 사용법이 있다"""
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        guide = (HERE / "docs/GUIDE.md").read_text(encoding="utf-8")
        self.assertIn("## 5. 적용 경계 및 라이선스", readme)
        readme_section = readme.split("## 5. 적용 경계 및 라이선스", 1)[1]
        self.assertIn("AGPL-3.0-only", readme_section)
        self.assertIn("source-header hook pre-commit", readme)
        self.assertIn("## 라이선스", guide)
        guide_section = guide.split("## 라이선스", 1)[1]
        self.assertIn("AGPL-3.0-only", guide_section)
        self.assertIn("source-header hook pre-commit", guide)


class TestMailmapAuthors(GitCase):
    """TASK-3#4 authors는 git mailmap으로 정규화한다

    계정 이름이 바뀌어 옛 커밋에 옛 이름이 남아 있는 경우를 다룬다.
    .mailmap을 직접 파싱하지 않고 git의 %aN·check-mailmap에 맡기므로 mailmap.file·
    mailmap.blob 설정도 같이 따른다."""

    MAILMAP = (
        "coralstay <coralstay@example.com> old-me <old-me@example.com>\n"
        "coralstay <coralstay@example.com> <12345+old-name@users.noreply.github.com>\n"
    )

    def make_history(self) -> None:
        """옛 이름 두 개(old-me, old-name)로 차례로 고친 파일."""
        self.write("tool.py", "print(1)\n")
        self.git("add", ".")
        self.commit("add", "2026-01-05", "old-me <old-me@example.com>")
        self.write("tool.py", "print(2)\n")
        self.git("add", ".")
        self.commit("edit", "2026-02-01", "old-name <12345+old-name@users.noreply.github.com>")

    def init_authors(self) -> list[str]:
        result = self.cli("init", "tool.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return sh.extract_header((self.tmp / "tool.py").read_text(), "tool.py").fields["authors"]

    def test_without_mailmap_old_names_remain(self) -> None:
        """TASK-3#4 .mailmap이 없으면 옛 이름이 처음 등장한 순서대로 그대로 남는다"""
        self.make_history()
        self.assertEqual(self.init_authors(), ["old-me", "old-name"])

    def test_mailmap_merges_renamed_identities(self) -> None:
        """TASK-3#4 .mailmap이 두 옛 이름을 coralstay로 묶으면 init은 authors: [coralstay]를 쓴다"""
        self.make_history()
        self.write(".mailmap", self.MAILMAP)
        self.assertEqual(self.init_authors(), ["coralstay"])

    def test_mailmap_file_config(self) -> None:
        """TASK-3#4 저장소 밖 파일도 mailmap.file 설정으로 따른다(git이 해석하므로)"""
        self.make_history()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        outside = Path(holder.name)
        (outside / "mailmap").write_text(self.MAILMAP, encoding="utf-8")
        self.git("config", "mailmap.file", str(outside / "mailmap"))
        self.assertEqual(sh.git_authors(self.tmp, "tool.py"), ["coralstay"])

    def test_untracked_file_uses_mailmapped_git_user(self) -> None:
        """TASK-3#4 추적 안 된 파일의 git 사용자 이름도 mailmap을 거친다"""
        self.git("config", "user.name", "old-me")
        self.git("config", "user.email", "old-me@example.com")
        self.write(".mailmap", self.MAILMAP)
        self.assertEqual(sh.git_user(self.tmp), "coralstay")
        self.git("config", "user.name", "someone")
        self.git("config", "user.email", "someone@example.com")
        self.assertEqual(sh.git_user(self.tmp), "someone")


PLAIN_BODY = "def main():\n    run()\n    return 0\n"
MARKED_BODY = (
    "def main():\n"
    "    run()  # ---- 1\n"
    "    return 0  # ---- 2\n"
    "\n"
    "# ======== 노트 ========\n"
    "# 1 진입점\n"
    "#   설명: 실행의 시작\n"
    "#   관련: README.md\n"
    "#   개념: 멱등\n"
    "# 2 종료 코드\n"
    "#   설명: 0이면 성공\n"
)


class TestBodyNoteMarkers(GitCase):
    """TASK-23#3 본문 줄 끝 `# ---- N` 표식과 하단 노트 구역은 헤더 파서·lint·init·fix 결과를 바꾸지 않는다"""

    def test_lint_same_with_and_without_markers(self) -> None:
        """TASK-23#3 닫는 헤더 줄 `# ---`와 본문 `# ---- 1`이 섞여도 헤더 필드와 lint 결과가 같다"""
        plain = py_file(CANONICAL_FIELDS, PLAIN_BODY)
        marked = py_file(CANONICAL_FIELDS, MARKED_BODY)
        h_plain = sh.extract_header(plain, "a.py")
        h_marked = sh.extract_header(marked, "a.py")
        self.assertEqual(h_marked.fields, h_plain.fields)
        self.assertEqual(h_marked.end, h_plain.end)
        lint_context = sh.LintContext(path="a.py", root=self.tmp)
        self.assertEqual(codes(sh.lint_text(marked, "a.py", lint_context)),
                         codes(sh.lint_text(plain, "a.py", lint_context)))
        self.assertEqual(sh.lint_text(marked, "a.py", lint_context), [])
        # 헤더가 없는 파일에서 본문 `# ---- 1`을 헤더로 오인하지 않는다
        self.assertEqual(codes(sh.lint_text(MARKED_BODY, "a.py", lint_context)),
                         codes(sh.lint_text(PLAIN_BODY, "a.py", lint_context)))

    def test_init_keeps_body_untouched(self) -> None:
        """TASK-23#3 init은 표식이 든 본문을 그대로 두고 표식 없는 파일과 같은 헤더를 넣는다"""
        self.write("m.py", MARKED_BODY)
        self.write("p.py", PLAIN_BODY)
        self.git("add", ".")
        self.commit("add", "2026-01-05")
        self.assertEqual(self.cli("init", "m.py", "p.py").returncode, 0)
        marked = (self.tmp / "m.py").read_text()
        plain = (self.tmp / "p.py").read_text()
        self.assertTrue(marked.endswith("# ---\n" + MARKED_BODY))
        fields_m = dict(sh.extract_header(marked, "m.py").fields, title="")
        fields_p = dict(sh.extract_header(plain, "p.py").fields, title="")
        self.assertEqual(fields_m, fields_p)
        # 임시 저장소에 LICENSE가 없어 B5 오류가 나는 것은 양쪽 같다. 표식 유무로 결과가 갈리지 않는다.
        lint_m = self.cli("lint", "m.py")
        lint_p = self.cli("lint", "p.py")
        self.assertEqual(lint_m.returncode, lint_p.returncode)
        self.assertEqual(lint_m.stdout.replace("m.py", "x"), lint_p.stdout.replace("p.py", "x"))

    def test_fix_staged_same_with_markers(self) -> None:
        """TASK-23#3 fix --staged는 표식 본문에서도 updated_date만 바꾸고 본문은 건드리지 않는다"""
        old = dict(CANONICAL_FIELDS, updated_date="2026-10-02")
        self.write("a.py", py_file(old, MARKED_BODY))
        self.git("add", ".")
        self.commit("base")
        changed = MARKED_BODY.replace("return 0  # ---- 2", "return 1  # ---- 2")
        self.write("a.py", py_file(old, changed))
        self.git("add", "a.py")
        result = self.cli("fix", "--staged")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = (self.tmp / "a.py").read_text()
        self.assertEqual(sh.extract_header(text, "a.py").fields["updated_date"], TODAY)
        self.assertTrue(text.endswith("# ---\n" + FOUR + changed))
        self.assertEqual(self.cli("lint", "--staged").returncode, 0)


class TestNoteMarkerSpec(unittest.TestCase):
    """TASK-23#1 TASK-23#2 TASK-23#4 본문 노트 표식 규격 문서와 템플릿"""

    def readme(self) -> str:
        return (HERE / "docs/GUIDE.md").read_text(encoding="utf-8")

    def test_readme_has_note_marker_section(self) -> None:
        """TASK-23#1 TASK-23#B1 TASK-23#B2 TASK-23#D2 GUIDE에 형식·하단 노트 구역·번호 규칙·예시가 있다"""
        self.assertIn("docs/GUIDE.md", (HERE / "README.md").read_text(encoding="utf-8"))
        text = self.readme()
        self.assertIn("## 본문 노트 표식", text)
        for needle in ("---- N", "======== 노트 ========", "설명:", "관련:", "개념:",
                       "1부터 연속", "일대일"):
            self.assertIn(needle, text)

    def test_readme_has_conversion_rules(self) -> None:
        """TASK-23#4 TASK-23#B4 TASK-23#D2 GUIDE에 기존 주석 변환 규칙(@file/@path/@book 배너, 설명 주석)이 있다"""
        text = self.readme()
        self.assertIn("### 기존 주석 변환", text)
        for needle in ("@file", "@path", "@book", "프론트매터", "정보를 버리지"):
            self.assertIn(needle, text)
        # 사용자 결정(2026-11-06): @path는 title로 옮긴다
        self.assertIn("`@path` 배너 (저장소 기준 경로) | 프론트매터 `title`에 경로를 그대로 쓴다", text)

    def test_templates_have_marker_example(self) -> None:
        """TASK-23#2 TASK-23#B3 TASK-23#D1 templates 5개에 언어별 접두사의 `---- N` 표식과 노트 구역이 있다"""
        prefixes = {"python.py": "#", "shell.sh": "#", "typescript.ts": "//", "go.go": "//",
                    "sql.sql": "--"}
        for name, prefix in prefixes.items():
            with self.subTest(name=name):
                text = (HERE / "templates" / name).read_text(encoding="utf-8")
                self.assertRegex(text, rf"(?m)\S  {re.escape(prefix)} ---- 1$")
                self.assertIn(f"{prefix} ======== 노트 ========", text)
                self.assertRegex(text, rf"(?m)^{re.escape(prefix)} 1 \S")
                self.assertRegex(text, rf"(?m)^{re.escape(prefix)}   설명: \S")
                lint_context = sh.LintContext(path=name, root=HERE, strict=True)
                self.assertEqual(sh.lint_text(text, name, lint_context), [])


MAILMAP_LINE = re.compile(
    r"^(?:[^<>#\s][^<>]*? )?<[^<>\s]+>(?: [^<>]+? <[^<>\s]+>| <[^<>\s]+>)?$|^[^<>#][^<>]*? <[^<>\s]+>$"
)


def tracked(path: str) -> bool:
    result = subprocess.run(["git", "ls-files", "--error-unmatch", path], cwd=HERE,
                            capture_output=True, text=True, check=False)
    return result.returncode == 0


class TestSelfConformance(unittest.TestCase):
    """TASK-6 source-header 저장소가 자기 규격을 지키는지"""

    def test_mailmap_is_tracked_and_valid(self) -> None:
        """TASK-6#1 .mailmap이 저장소에 추적되고, 주석이 아닌 줄은 모두 유효한 mailmap 줄이다"""
        if not (HERE / ".git").exists():
            self.skipTest("git 저장소가 아님")
        path = HERE / ".mailmap"
        self.assertTrue(path.is_file())
        self.assertTrue(tracked(".mailmap"), ".mailmap이 git에 추적되지 않는다")
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines, ".mailmap이 비어 있다")
        for line in lines:
            if not line.strip() or line.startswith("#"):
                continue
            with self.subTest(line=line):
                self.assertRegex(line, MAILMAP_LINE)
        # 어떤 신원도 coralstay가 아닌 이름으로 정규화되지 않는다(authors는 coralstay로 나와야 한다)
        for line in lines:
            if line.strip() and not line.startswith("#"):
                self.assertTrue(line.startswith("coralstay "), line)

    def test_license_is_agpl_text_and_readme_states_it(self) -> None:
        """TASK-6#2 LICENSE는 GNU AGPL 3 원문이고, README·GUIDE 라이선스 절이 AGPL-3.0-only를 선언하며, 모든 소스 헤더가 같은 값을 쓴다"""
        text = (HERE / "LICENSE").read_text(encoding="utf-8")
        head = [ln.strip() for ln in text.splitlines() if ln.strip()][:2]
        self.assertEqual(head, ["GNU AFFERO GENERAL PUBLIC LICENSE", "Version 3, 19 November 2007"])
        self.assertIn("END OF TERMS AND CONDITIONS", text)
        self.assertEqual(sh.repo_license(HERE), "AGPL-3.0-only")
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        readme_section = readme.split("\n## 5. 적용 경계 및 라이선스\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn("AGPL-3.0-only", readme_section)
        guide = (HERE / "docs/GUIDE.md").read_text(encoding="utf-8")
        section = guide.split("\n## 라이선스\n", 1)[1].split("\n## ", 1)[0]
        first = next(ln for ln in section.splitlines() if ln.strip())
        self.assertTrue(first.startswith("AGPL-3.0-only."), first)
        for name in ("source-header.py", "test_source_header.py", "README.md", "docs/GUIDE.md"):
            header = sh.extract_header((HERE / name).read_text(encoding="utf-8"), name)
            self.assertEqual(header.fields["license"], "AGPL-3.0-only", name)

    def test_config_valid_and_strict_lint_clean(self) -> None:
        """TASK-6#3 .source-header.json이 유효하고, 실제 소스 파일이 모두 대상이며, description이 비어 있지 않고, lint --strict .가 출력 없이 0으로 끝난다"""
        import json
        config = json.loads((HERE / ".source-header.json").read_text(encoding="utf-8"))
        self.assertEqual(set(config), {"include", "exclude"})
        for key in ("include", "exclude"):
            self.assertIsInstance(config[key], list)
            self.assertTrue(all(isinstance(g, str) for g in config[key]))
        # 정직한 설정: 소스 파일(py·템플릿)은 제외 목록에 걸리지 않고 모두 lint 대상이다
        excluded = [sh.glob_re(g) for g in config["exclude"]]
        # README.md는 이 도구의 설계·규격 문서라 대상에 남긴다(헤더가 있고 TASK-1 테스트가 status에서 확인한다)
        sources = ["source-header.py", "test_source_header.py", "README.md",
                   *sorted(f"templates/{p.name}" for p in (HERE / "templates").iterdir())]
        for rel in sources:
            with self.subTest(rel=rel):
                self.assertFalse(any(p.match(rel) for p in excluded))
                header = sh.extract_header((HERE / rel).read_text(encoding="utf-8"), rel)
                self.assertTrue(str(header.fields.get("description", "")).strip())
        result = run_cli(["lint", "--strict", "."], HERE)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))  # ---- 3

    def _note_detail_lines(self, notes: list[str], note_re: re.Pattern, marker_num: int) -> list[str]:
        start = next(
            index
            for index, line in enumerate(notes)
            if (match := note_re.match(line)) and int(match.group(1)) == marker_num
        )
        detail: list[str] = []
        for line in notes[start + 1 :]:
            if note_re.match(line):
                break
            detail.append(line)
        return detail

    def _assert_source_note_markers(
        self,
        name: str,
        rule: str,
        marker_re: re.Pattern,
        note_re: re.Pattern,
    ) -> None:
        lines = (HERE / name).read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines.count(rule), 1, "노트 구분선은 정확히 하나")
        cut = lines.index(rule)
        body, notes = lines[:cut], lines[cut + 1 :]
        marks = [int(match.group(1)) for line in body if (match := marker_re.search(line))]
        self.assertTrue(marks, "표식이 하나 이상")
        self.assertEqual(marks, list(range(1, len(marks) + 1)), "위에서 아래로 1부터 연속")
        titles = [int(match.group(1)) for line in notes if (match := note_re.match(line))]
        self.assertEqual(titles, marks, "표식과 노트는 일대일")
        self.assertTrue(all(line.startswith("#") for line in notes), "노트 구역은 모두 주석")
        for marker_num in marks:
            detail = self._note_detail_lines(notes, note_re, marker_num)
            self.assertTrue(any(line.startswith("#   설명: ") for line in detail), f"노트 {marker_num}에 설명 줄 없음")

    def test_own_sources_have_consecutive_one_to_one_note_markers(self) -> None:
        """TASK-6#4 source-header.py·test_source_header.py의 줄 끝 표식은 1부터 연속이고 하단 노트와 일대일이며 각 노트에 설명이 있다"""
        rule = "# " + "=" * 8 + " 노트 " + "=" * 8
        marker_re = re.compile(r"\S  # " + "-" * 4 + r" (\d+)$")
        note_re = re.compile(r"# (\d+) \S")
        for name in ("source-header.py", "test_source_header.py"):
            with self.subTest(name=name):
                self._assert_source_note_markers(name, rule, marker_re, note_re)


class TestLinterConflictDoc(unittest.TestCase):
    """TASK-25 docs/GUIDE.md의 린터 충돌 안내와 표식 방침"""

    def section(self) -> str:
        text = (HERE / "docs/GUIDE.md").read_text(encoding="utf-8")
        self.assertIn("\n## 린터와의 충돌\n", text)
        return text.split("\n## 린터와의 충돌\n", 1)[1].split("\n## ", 1)[0]

    def test_readme_explains_era001_conflict(self) -> None:
        """TASK-25#1 GUIDE '린터와의 충돌' 절이 ERA001 오탐 원인·doctree 사례·per-file-ignores 해결을 담고 노트 표식 절과 템플릿 절 사이에 있다"""
        text = (HERE / "docs/GUIDE.md").read_text(encoding="utf-8")
        order = [text.index(h) for h in ("\n## 본문 노트 표식\n", "\n## 린터와의 충돌\n", "\n## 템플릿\n")]
        self.assertEqual(order, sorted(order))
        section = self.section()
        for needle in ("ERA001", "ERA", "# title:", "# 1 제목", "306", "268", "38",
                       "per-file-ignores", "3304c28", "282"):
            self.assertIn(needle, section)

    def test_readme_example_toml_parses_with_era001_ignored(self) -> None:
        """TASK-25#2 GUIDE 예시의 toml 코드 블록이 tomllib으로 파싱되고 per-file-ignores에 ERA001을 담는다"""
        blocks = re.findall(r"(?ms)^```toml\n(.*?)^```$", self.section())
        self.assertEqual(len(blocks), 1)
        try:
            import tomllib
        except ImportError:
            self.assertIn("[tool.ruff.lint.per-file-ignores]", blocks[0])
            self.assertIn('"src/**/*.py" = ["ERA001"]', blocks[0])
            self.assertIn('"tests/**/*.py" = ["ERA001"]', blocks[0])
            return
        ignores = tomllib.loads(blocks[0])["tool"]["ruff"]["lint"]["per-file-ignores"]
        self.assertEqual(ignores, {"src/**/*.py": ["ERA001"], "tests/**/*.py": ["ERA001"]})

    def test_readme_states_markers_only_in_source_files(self) -> None:
        """TASK-25#3 GUIDE 본문 노트 표식 절에 '표식은 소스 파일에만, 테스트 파일은 헤더만' 방침이 한 줄로 있다"""
        text = (HERE / "docs/GUIDE.md").read_text(encoding="utf-8")
        section = text.split("\n## 본문 노트 표식\n", 1)[1].split("\n## ", 1)[0]
        policy = [ln for ln in section.splitlines()
                  if "소스 파일에만" in ln and "테스트 파일" in ln and "헤더만" in ln]
        self.assertEqual(len(policy), 1, policy)


class TestFourSections(TempDirCase):
    """TASK-44 4절([왜] [동작] [확인] [한계]) 규칙 Q001 과 표식 규칙 N001"""

    def quality_findings(self, text: str, path: str = "a.py", strict: bool = False) -> list:
        lint_context = sh.LintContext(path=path, root=self.tmp, strict=strict)
        return [finding for finding in sh.lint_text(text, path, lint_context) if finding.code in ("Q001", "N001")]

    def test_templates_carry_the_four_sections(self) -> None:
        """TASK-44#1 templates/ 의 소스 템플릿은 4절을 갖고 Q001 · N001 이 없다"""
        for name in ("python.py", "shell.sh", "sql.sql", "go.go", "typescript.ts"):
            with self.subTest(template=name):
                text = (HERE / "templates" / name).read_text(encoding="utf-8")
                self.assertEqual(self.quality_findings(text, name, strict=True), [])

    def test_readme_describes_the_four_sections(self) -> None:
        """TASK-44#1 README와 docs/GUIDE.md에 4절 규격 · 범위 · 사실만 쓰는 원칙이 있다"""
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        guide = (HERE / "docs/GUIDE.md").read_text(encoding="utf-8")
        self.assertIn("docs/GUIDE.md", readme)
        for tag in ("[왜]", "[동작]", "[확인]", "[한계]"):
            self.assertIn(tag, readme)
        for phrase in ("[왜]", "[동작]", "[확인]", "[한계]", "Q001", "N001", "미검증", "사실만"):
            self.assertIn(phrase, guide)

    def test_missing_sections_warn_and_strict_errors(self) -> None:
        """TASK-44#2 TASK-44#B1 4절이 없으면 Q001 경고, --strict 면 오류"""
        text = py_file(CANONICAL_FIELDS, sections="")
        self.assertEqual([(finding.code, finding.level) for finding in self.quality_findings(text)], [("Q001", "warning")])
        self.assertEqual([(finding.code, finding.level) for finding in self.quality_findings(text, strict=True)], [("Q001", "error")])
        self.assertEqual(self.quality_findings(py_file(CANONICAL_FIELDS)), [])

    def test_config_and_markdown_are_not_q001_targets(self) -> None:
        """TASK-44#2 TASK-44#B2 md · toml · yml · yaml 은 4절이 없어도 Q001 이 없다"""
        for path in ("a.toml", "a.yml", "a.yaml"):
            with self.subTest(path=path):
                self.assertEqual(self.quality_findings(sh.render_header(CANONICAL_FIELDS, "#") + "k = 1\n", path), [])
        self.assertEqual(self.quality_findings(sh.render_header(CANONICAL_FIELDS, "") + "본문\n", "a.md"), [])

    def test_order_and_position(self) -> None:
        """TASK-44#3 TASK-44#B3 4절은 닫는 헤더 줄 바로 다음에서 정해진 순서여야 한다"""
        swapped = FOUR.replace("[동작]", "[X]").replace("[확인]", "[동작]").replace("[X]", "[확인]")
        late = "# 다른 주석\n" + FOUR
        missing = FOUR.replace("# [한계] 남은 한계\n", "")
        interrupted = "# [왜] 이유\nx = 1\n# [동작] 동작\n# [확인] 확인\n# [한계] 한계\n"
        for name, sections in (("swapped", swapped), ("late", late), ("missing", missing), ("interrupted", interrupted)):
            with self.subTest(case=name):
                doc_text = py_file(CANONICAL_FIELDS, sections=sections)
                found = self.quality_findings(doc_text)
                self.assertEqual(codes(found), ["Q001"])
                self.assertEqual(found[0].line, sh.extract_header(doc_text, "a.py").end + 1)
        self.assertIn("found: none", self.quality_findings(py_file(CANONICAL_FIELDS, sections=""))[0].message)
        self.assertIn("found: ['왜']", self.quality_findings(py_file(CANONICAL_FIELDS, sections=interrupted))[0].message)
        slash = sh.render_header(CANONICAL_FIELDS, "//") + FOUR.replace("# ", "// ").replace("#   ", "//   ") + "x\n"
        self.assertEqual(self.quality_findings(slash, "a.go"), [])

    def test_markers_must_be_sequential_and_match_notes(self) -> None:
        """TASK-44#2 줄 끝 표식은 1부터 위에서 아래로 연속이고 하단 노트와 1:1 이어야 한다(N001)"""
        notes = "\n# ======== 노트 ========\n# 1 하나\n#   설명: a\n# 2 둘\n#   설명: b\n"
        good = "a = 1  # ---- 1\nb = 2  # ---- 2\n" + notes
        out_of_order = "a = 1  # ---- 2\nb = 2  # ---- 1\n" + notes
        gap = "a = 1  # ---- 1\nb = 2  # ---- 3\n" + notes
        unmatched = "a = 1  # ---- 1\n" + notes
        no_notes = "a = 1  # ---- 1\n"
        orphan_notes = "a = 1\n# ======== 노트 ========\n# 1 고아\n"
        prose_divider = "# ======== 노트 ========\na = 1  # ---- 1\n# ======== 노트 ========\n# 1 진짜\n"
        token_err_unmatched = 'broken = "unclosed\na = 1  # ---- 1\n'
        self.assertEqual(self.quality_findings(py_file(CANONICAL_FIELDS, body=good)), [])
        self.assertEqual(self.quality_findings(py_file(CANONICAL_FIELDS, body="print(1)\n")), [])
        self.assertEqual(self.quality_findings(py_file(CANONICAL_FIELDS, body=prose_divider)), [])
        for name, body in (
            ("order", out_of_order),
            ("gap", gap),
            ("unmatched", unmatched),
            ("no_notes", no_notes),
            ("orphan_notes", orphan_notes),
            ("token_err", token_err_unmatched),
        ):
            with self.subTest(case=name):
                found = self.quality_findings(py_file(CANONICAL_FIELDS, body=body))
                self.assertEqual([(finding.code, finding.level) for finding in found], [("N001", "warning")])
        strict = self.quality_findings(py_file(CANONICAL_FIELDS, body=gap), strict=True)
        self.assertEqual([(finding.code, finding.level) for finding in strict], [("N001", "error")])

    def test_new_writes_the_four_section_skeleton(self) -> None:
        """TASK-44#3 new 가 만든 파일은 4절 자리를 갖고 Q001 이 없다"""
        subprocess.run(["git", "init", "-q"], cwd=self.tmp, check=True)
        result = run_cli(["new", "pkg/tool.py", "--title", "tool", "--description", "d"], self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = (self.tmp / "pkg/tool.py").read_text(encoding="utf-8")
        for tag in ("[왜]", "[동작]", "[확인]", "[한계]"):
            self.assertIn(tag, text)
        self.assertEqual(self.quality_findings(text, "pkg/tool.py", strict=True), [])

    def test_card_records_outputs(self) -> None:
        """TASK-44#D1 TASK-44#D2 카드 Notes 에 coverage · 이 저장소 lint --strict · 다른 저장소 lint 결과가 있다"""
        card = next((HERE / "backlog/tasks").glob("task-44 - *.md")).read_text(encoding="utf-8")
        for phrase in ("passed", "lint --strict", "다른 담당 7곳"):
            self.assertIn(phrase, card)


# == Coverage ==


class TestCoverageEdges(TempDirCase):
    """규칙이 아니라 경계 동작을 채우는 테스트"""

    def test_list_with_comma_uses_block_form(self) -> None:
        fields = {"title": "t", "authors": ["Hong, Gil-Dong", "b"]}
        block = sh.render_header(fields, "//")
        self.assertIn("//   - Hong, Gil-Dong", block)
        self.assertEqual(sh.extract_header(block, "a.ts").fields, fields)

    def test_set_field_inserts_missing_key(self) -> None:
        text = py_file(fields_with(updated_date=None))
        out = sh.set_field(text, "a.py", "updated_date", "2026-10-31")
        self.assertEqual(sh.extract_header(out, "a.py").fields["updated_date"], "2026-10-31")
        self.assertEqual(sh.set_field("x = 1\n", "a.py", "k", "v"), "x = 1\n")

    def test_glob_semantics(self) -> None:
        self.assertTrue(sh.glob_re("**/node_modules/**").match("node_modules/a.js"))
        self.assertTrue(sh.glob_re("**/node_modules/**").match("a/b/node_modules/c/d.js"))
        self.assertTrue(sh.glob_re("src/*.py").match("src/a.py"))
        self.assertFalse(sh.glob_re("src/*.py").match("src/a/b.py"))
        self.assertTrue(sh.glob_re("src/?.py").match("src/a.py"))
        self.assertFalse(sh.glob_re("src/?.py").match("src//.py"))
        self.assertFalse(sh.glob_re("src/?.py").match("src/ab.py"))
        self.assertFalse(sh.glob_re("a[1].py").match("a1.py"))  # [ 는 글자 그대로

    def test_cli_misc_errors(self) -> None:
        self.assertEqual(run_cli(["fix"], self.tmp).returncode, 2)
        result = run_cli(["lint", "nope.py"], self.tmp)
        self.assertIn("no such file", result.stderr)
        self.assertEqual(result.returncode, 2)

    def test_crlf_and_encoding_line(self) -> None:
        text = "# -*- coding: utf-8 -*-\n" + py_file(CANONICAL_FIELDS)
        self.assertEqual(sh.extract_header(text, "a.py").start, 2)
        crlf = py_file(CANONICAL_FIELDS).replace("\n", "\r\n")
        self.assertEqual(sh.extract_header(crlf, "a.py").fields["status"], "draft")


if __name__ == "__main__":
    unittest.main()


# ======== 노트 ========
# 1 하이픈 파일명은 importlib로 로드
#   설명: source-header.py는 이름에 하이픈이 있어 import 문으로 못 불러온다. 파일 경로로 모듈을 만들어
#   sys.modules에 등록한 뒤 실행하므로, 테스트는 도구를 설치 없이 소스 그대로 검사한다.
#   관련: source-header.py
# 2 CLI는 subprocess로
#   설명: git이 필요한 테스트는 같은 인터프리터로 CLI를 별도 프로세스에서 돌린다. 종료 코드와 출력이
#   실제 훅이 보는 값과 같아야 하기 때문이다. capture_output으로 출력을 모아 단언한다.
#   관련: TASK-2
# 3 lint --strict가 조용해야 한다
#   설명: 종료 코드 0뿐 아니라 stdout·stderr가 비어 있어야 통과다. 경고가 남아도 0일 수 있으므로
#   출력 없음까지 확인해 이 저장소가 자기 규격을 완전히 지킨다고 못 박는다.
#   관련: .source-header.json, TASK-6
