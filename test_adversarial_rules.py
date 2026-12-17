# ---
# title: test_adversarial_rules
# description: 적대적 엣지케이스 E-18~E-28(SPDX 예외·REUSE 앵커·공백 우회·표식·ASCII 날짜·전각 폭·중복키·PEP263) 회귀 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] E-18~E-28 규칙·SPDX·코덱 적대적 엣지케이스를 별도 응집 모듈로 분리해 arch-fitness FF-06 임포트 상한을 준수한다.
#   참고 표준: SPDX v3.0.1 Annex B, REUSE v3.3, YAML 1.2.2 §5.4/§7.3.1, UAX #11/#15, PEP 263, RFC 3339.
# [동작] 준비: IsolatedGitTestCase → 실행: E-18~E-28 규칙·코덱·SPDX 검증 → 단언: 오탐 0 · 미탐 0.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] 파일시스템·Git 경계 엣지케이스(E-01~E-16)는 test_advanced_quality.py에서 검증한다.
from __future__ import annotations

import unicodedata
import unittest

from source_header_core.adapters import GitGateway, LocalFileSystem
from source_header_core.codec import extract_header, render_scalar, strip_yaml_comment
from source_header_core.model import (
    DocumentSnapshot,
    LintOptions,
    StatusRow,
    display_width,
    parse_date,
)
from source_header_core.rules import lint_document
from source_header_core.services import format_status_table
from source_header_core.spdx import (
    detect_license_from_head,
    extract_spdx_families,
    valid_spdx,
)
from source_header_core.workspace import compile_glob_pattern, detect_repo_license
from tests_support import (
    BASE_FIELDS,
    FOUR_SECTIONS,
    IsolatedGitTestCase,
    make_py_doc,
    run_cli_text,
)


class TestAdversarialRulesE18ToE28(IsolatedGitTestCase):
    """적대적 엣지케이스 E-18~E-28(SPDX·규칙·표시폭·중복키·상호배타·PEP263) 전수 검증."""

    def test_e18_e19_e20_spdx_exceptions_plus_repo_license_and_l1_anchoring(self) -> None:
        self.assertEqual(extract_spdx_families("GPL-2.0-only WITH Classpath-exception-2.0"), {"gpl-2.0"})
        self.assertEqual(extract_spdx_families("Apache-2.0 WITH Classpath-exception-2.0"), {"apache-2.0"})
        snap = DocumentSnapshot(
            display_path="a.py",
            repo_root=self.temp_dir,
            text=make_py_doc({**BASE_FIELDS, "license": "Apache-2.0 WITH Classpath-exception-2.0"}),
        )
        findings = lint_document(snap, LintOptions(default_license="GPL-2.0-only WITH Classpath-exception-2.0"))
        self.assertEqual([item.code for item in findings], ["L2"])

        self.assertFalse(valid_spdx("AGPL-3.0-only+"))
        self.assertFalse(valid_spdx("LicenseRef-Custom+"))
        self.assertTrue(valid_spdx("GPL-2.0+"))
        self.assertEqual(detect_license_from_head("SPDX-License-Identifier: MIT OR Apache-2.0\n"), "MIT OR Apache-2.0")
        self.assertEqual(detect_license_from_head("SPDX-License-Identifier: (MIT OR Apache-2.0)\n"), "(MIT OR Apache-2.0)")
        self.write_bytes("LICENSE", b"See COPYING for the actual license terms.\n")
        self.write_bytes("COPYING", b"MIT License\nPermission is hereby granted, free of charge\n")
        self.assertEqual(detect_repo_license(self.temp_dir, LocalFileSystem()), "MIT")

        tricky_doc = (
            "# ---\n# title: demo\n# description: desc\n# authors: [coralstay]\n"
            "# license: AGPL-3.0-only\n# SPDX-License-Identifier: AGPL-3.0-only  # REUSE comment\n"
            "# status: draft\n# created_date: '2026-10-01'\n# updated_date: '2026-10-01'\n# ---\n"
            "# [왜] 기존 파일 SPDX-License-Identifier: MIT 때문에 혼선이 있었다.\n"
            "# [동작] 검사\n# [확인] 테스트\n# [한계] 없음\nx = 1\n"
        )
        self.assertEqual(lint_document(DocumentSnapshot("a.py", self.temp_dir, tricky_doc), LintOptions(strict=True)), [])

    def test_e21_to_e24_blank_markers_ascii_date_and_yaml_quotes(self) -> None:
        blank_fields = {
            **BASE_FIELDS,
            "title": "   ",
            "authors": ["   "],
            "status": "deprecated",
            "reviewers": ["   "],
            "deprecated_date": "2026-10-15",
            "superseded_by": "   ",
        }
        blank_codes = {
            item.code
            for item in lint_document(DocumentSnapshot("a.py", self.temp_dir, make_py_doc(blank_fields)), LintOptions(strict=True))
        }
        self.assertTrue({"F005", "B1", "B3"}.issubset(blank_codes))

        doc_e22 = make_py_doc(
            {**BASE_FIELDS, "description": "example # ---- 1"},
            body='"""\nx = 1  # ---- 1\n"""\ny = 2  # ---- ١\n',
        )
        self.assertEqual(lint_document(DocumentSnapshot("a.py", self.temp_dir, doc_e22), LintOptions(strict=True)), [])
        cr_doc = make_py_doc(BASE_FIELDS, body="") + "a = 1  # ---- 1\r\r# ======== 노트 ========\r# 1 ok\r"
        self.assertEqual(lint_document(DocumentSnapshot("a.py", self.temp_dir, cr_doc), LintOptions(strict=True)), [])
        self.assertIsNone(parse_date("2026-01-01 ٠٩:٣٠"))
        self.assertEqual(strip_yaml_comment('title: "foo \\" #bar"'), 'title: "foo \\" #bar"')
        self.assertEqual(strip_yaml_comment('title: "foo \\\\"  # real'), 'title: "foo \\\\"')

    def test_e25_to_e28_display_width_duplicates_cli_mutex_and_pep263(self) -> None:
        self.assertEqual(display_width("한글.py"), 7)
        self.assertEqual(display_width(unicodedata.normalize("NFD", "한글.py")), 7)
        table = format_status_table(
            [
                StatusRow("draft", "한글.py", "TASK-1", "2026-12-12"),
                StatusRow("draft", "ascii.py", "TASK-2", "2026-12-12"),
            ]
        )
        task_cols = [display_width(line.split("TASK-")[0]) for line in table.splitlines()[1:]]
        self.assertEqual(len(set(task_cols)), 1)
        self.assertTrue(compile_glob_pattern("한글/**").match(unicodedata.normalize("NFD", "한글/demo.py")))

        dup_doc = (
            "# ---\n# title: demo\n# description: d\n# authors: [a]\n# license: MIT\n"
            "# status: draft\n# created_date: '2026-10-01'\n# updated_date: '2026-10-01'\n"
            "# status: bogus\n# ---\n" + FOUR_SECTIONS + "x = 1\n"
        )
        by_code = {item.code: item for item in lint_document(DocumentSnapshot("a.py", self.temp_dir, dup_doc), LintOptions(strict=True))}
        self.assertEqual((by_code["F006"].line, by_code["S001"].line), (9, 9))

        self.init_git()
        self.assertEqual(run_cli_text(["lint", "--staged", "--since", "HEAD"], self.temp_dir, env=self.env).returncode, 2)
        self.assertEqual(run_cli_text(["lint", "--staged", "a.py"], self.temp_dir, env=self.env).returncode, 2)
        self.assertEqual(run_cli_text(["lint", "--since", "HEAD", "a.py"], self.temp_dir, env=self.env).returncode, 2)
        self.git("config", "user.name", "--help")
        self.assertEqual(GitGateway().resolve_user(self.temp_dir), "--help")

        self.assertIsNone(extract_header("# decoding: utf-8 helper\n" + make_py_doc(BASE_FIELDS), "a.py"))
        self.assertEqual(
            len(render_scalar("line1\u2028line2\u2029line3\x0bline4\x0cline5\x1cline6\x1dline7\x1eline8\x85end").splitlines()),
            1,
        )


if __name__ == "__main__":
    unittest.main()
