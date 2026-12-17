# ---
# title: test_round4_rules_and_parsers
# description: Round 4 변이 감사 결함(license_rules·comment_rules·schema_rules·freshness_rules·lifecycle·engine·spdx·frontmatter_compat) 회귀 및 변이 사살 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 4 독립 변이 감사에서 license_rules(76.56%), comment_rules(81.63%), spdx(L182/L203/SpdxExpression),
#   frontmatter_compat(L33/L35), schema_rules(L129/L142), freshness_rules(L38)의 비동치 변이가 실 스위트를 통과했다.
#   순수 인메모리 경계값·분기·구문 단위 테스트로 전 규칙·파서 모듈의 변이 사살률을 >=85%로 끌어올린다.
#   참고 도서·표준: Papadakis et al. 2019 (DOI: 10.1016/bs.adcom.2018.03.015), Vladimir Khorikov(유닛 테스팅 단위 테스트 Ch.4),
#   Kent Beck(테스트 주도 개발), ISO/IEC/IEEE 29119-4:2021, ISTQB CTFL v4.0.1 §4.3, REUSE Spec v3.3, SPDX v3.0.1 Annex B.
# [동작] 준비: 순수 DocumentSnapshot · LintOptions 및 경계 문자열 픽스처 →
#   실행: license_rules·comment_rules·schema_rules·freshness_rules·lifecycle_rules·engine·spdx·frontmatter_compat 직접 검증 →
#   단언: 모든 비동치 변이(L1 경계·블록 주석·4절 연속성·N001 누락/고아·SPDX 비허용 문자/괄호·따옴표 경계·F002/F004/F005/S001/B8) 100% 사살.
# [확인] python3 -B -m unittest, pytest, mut-audit.py, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] 디스크·Git·CLI 런타임 경계 변이는 test_round4_codec_model_workspace.py 및 test_round4_runtime_* 모듈에서 분리 검증한다.
"""Round 4 규칙 엔진 및 SPDX/프론트매터 파서 비동치 변이 사살 단위 테스트 스위트."""

from __future__ import annotations

import unittest
from pathlib import Path

from source_header_core.codec import extract_header, render_header
from source_header_core.frontmatter_compat import parse_frontmatter
from source_header_core.model import DocumentSnapshot, LintOptions, Severity
from source_header_core.rules import (
    RuleEngine,
    extract_section_tags,
    iter_leading_comment_lines,
    lint_document,
    rule_date_order,
    rule_dates,
    rule_duplicate_keys,
    rule_license,
    rule_lifecycle,
    rule_note_markers,
    rule_required,
    rule_sections,
    rule_status,
    rule_types,
    rule_unknown,
    rule_updated_date_freshness,
    rule_upstream,
)
from source_header_core.rules.license_rules import _extract_anchored_spdx
from source_header_core.rules.schema_rules import field_line_number, is_field_blank
from source_header_core.spdx import (
    SpdxExpression,
    detect_license_from_head,
    extract_spdx_families,
    valid_spdx,
)
from tests_support import BASE_FIELDS, FOUR_SECTIONS, make_py_doc

VIRTUAL_ROOT = Path("/virtual-repo")


def _build_snapshot(
    text: str,
    display_path: str = "sample.py",
    head_text: str | None = None,
    notices_text: str | None = None,
    oversized: bool = False,
) -> DocumentSnapshot:
    return DocumentSnapshot(
        display_path=display_path,
        repo_root=VIRTUAL_ROOT,
        text=text,
        header=extract_header(text, display_path),
        head_text=head_text,
        notices_text=notices_text,
        oversized=oversized,
    )


def _make_c_doc(after_sections: str, license_value: str = "AGPL-3.0-only") -> str:
    fields = {**BASE_FIELDS, "license": license_value}
    sections = FOUR_SECTIONS.replace("# ", "// ")
    return render_header(fields, "//") + sections + after_sections


def _make_md_doc(after_header: str, license_value: str = "AGPL-3.0-only") -> str:
    fields = {**BASE_FIELDS, "license": license_value}
    return render_header(fields, "") + after_header


class TestRound4LicenseRulesMutationKillers(unittest.TestCase):
    """결함 #2: license_rules.py 머리 주석 경계·블록 주석·오프셋·B5/B6/L1/L2 전수 검증."""

    def test_spdx_comment_after_executable_code_never_triggers_l1(self) -> None:
        py_after_code = make_py_doc(BASE_FIELDS, body="value = 1\n# SPDX-License-Identifier: MIT\n")
        c_after_code = _make_c_doc("int value = 1;\n/* SPDX-License-Identifier: MIT */\n")
        md_after_body = _make_md_doc("Body text\n<!-- SPDX-License-Identifier: MIT -->\n")
        for path_name, document_text in (
            ("sample.py", py_after_code),
            ("sample.c", c_after_code),
            ("sample.md", md_after_body),
        ):
            with self.subTest(path_name=path_name):
                snapshot = _build_snapshot(document_text, display_path=path_name)
                self.assertEqual(rule_license(snapshot, LintOptions()), [])
                leading = iter_leading_comment_lines(document_text, snapshot.header)
                self.assertTrue(all("SPDX-License-Identifier" not in line for _, line in leading))

    def test_multiline_c_and_html_block_comments_and_closer_bounds(self) -> None:
        c_multiline = _make_c_doc(
            "/*\n"
            " * header note\n"
            " * SPDX-License-Identifier: MIT\n"
            " */\n"
            "int value = 1;\n"
            "/* SPDX-License-Identifier: Apache-2.0 */\n"
        )
        c_findings = rule_license(_build_snapshot(c_multiline, "demo.c"), LintOptions())
        self.assertEqual([(item.code, item.level) for item in c_findings], [("L1", Severity.ERROR)])
        self.assertIn("MIT", c_findings[0].message)
        self.assertNotIn("Apache-2.0", c_findings[0].message)

        c_line2 = _make_c_doc("/*\n * SPDX-License-Identifier: MIT\n */\nint value = 1;\n")
        self.assertEqual([item.code for item in rule_license(_build_snapshot(c_line2, "line2.c"), LintOptions())], ["L1"])

        md_multiline = _make_md_doc(
            "<!--\n"
            "  leading note line 1\n"
            "  leading note line 2\n"
            "-->\n"
            "<!-- SPDX-License-Identifier: MIT -->\n"
            "Body paragraph\n"
            "<!-- SPDX-License-Identifier: Apache-2.0 -->\n"
        )
        md_findings = rule_license(_build_snapshot(md_multiline, "demo.md"), LintOptions())
        self.assertEqual([(item.code, item.level) for item in md_findings], [("L1", Severity.ERROR)])
        self.assertIn("MIT", md_findings[0].message)

    def test_edge_block_delimiters_empty_and_overlapping_openers(self) -> None:
        empty_c_closed = _make_c_doc("/**/\nint value = 1;\n/* SPDX-License-Identifier: MIT */\n")
        self.assertEqual(rule_license(_build_snapshot(empty_c_closed, "empty.c"), LintOptions()), [])

        unclosed_c_slash = _make_c_doc("/*/\nstill comment\n*/\n/* SPDX-License-Identifier: MIT */\n")
        self.assertEqual(
            [item.code for item in rule_license(_build_snapshot(unclosed_c_slash, "slash.c"), LintOptions())],
            ["L1"],
        )

        empty_html_closed = _make_md_doc("<!---->\nBody text\n<!-- SPDX-License-Identifier: MIT -->\n")
        self.assertEqual(rule_license(_build_snapshot(empty_html_closed, "empty.md"), LintOptions()), [])

        unclosed_html_overlap = _make_md_doc("<!--->\nstill inside comment\n-->\n<!-- SPDX-License-Identifier: MIT -->\n")
        self.assertEqual(
            [item.code for item in rule_license(_build_snapshot(unclosed_html_overlap, "overlap.md"), LintOptions())],
            ["L1"],
        )

    def test_leading_comments_reaching_eof_and_every_offset(self) -> None:
        eof_comments_only = render_header(BASE_FIELDS, "#") + FOUR_SECTIONS.rstrip("\n")
        snapshot_eof = _build_snapshot(eof_comments_only, "eof.py")
        leading = iter_leading_comment_lines(eof_comments_only, snapshot_eof.header)
        self.assertEqual(len(leading), len(eof_comments_only.split("\n")))
        self.assertEqual(rule_license(snapshot_eof, LintOptions()), [])

        for offset in (0, 1, 2):
            prefix_comments = "".join(f"# leading {line_num}\n" for line_num in range(offset))
            py_doc = make_py_doc(BASE_FIELDS, body=prefix_comments + "# SPDX-License-Identifier: MIT\nvalue = 1\n")
            py_findings = rule_license(_build_snapshot(py_doc, f"off_{offset}.py"), LintOptions())
            self.assertEqual([item.code for item in py_findings], ["L1"], f"py offset={offset}")

            html_prefix = "".join(f"<!-- leading {line_num} -->\n" for line_num in range(offset))
            md_doc = _make_md_doc(html_prefix + "<!-- SPDX-License-Identifier: MIT -->\nBody\n")
            md_findings = rule_license(_build_snapshot(md_doc, f"off_{offset}.md"), LintOptions())
            self.assertEqual([item.code for item in md_findings], ["L1"], f"md offset={offset}")

        odd_code_barrier = make_py_doc(
            BASE_FIELDS,
            body="# lead\nvalue = 1\n# SPDX-License-Identifier: MIT\n",
        )
        self.assertEqual(rule_license(_build_snapshot(odd_code_barrier, "odd_barrier.py"), LintOptions()), [])
        self.assertEqual(leading[0][0], 1)

    def test_license_b5_l1_field_l2_and_upstream_b6_edges(self) -> None:
        blank_license_snap = _build_snapshot(make_py_doc({**BASE_FIELDS, "license": "   "}))
        self.assertEqual(rule_license(blank_license_snap, LintOptions(default_license="MIT")), [])

        self.assertEqual(
            [item.code for item in rule_license(_build_snapshot(make_py_doc(BASE_FIELDS, body="# SPDX-License-Identifier: 'MIT'\n")), LintOptions())],
            ["L1"],
        )
        self.assertEqual(
            [item.code for item in rule_license(_build_snapshot(make_py_doc(BASE_FIELDS, body='# SPDX-License-Identifier: "MIT"\n')), LintOptions())],
            ["L1"],
        )
        self.assertEqual(
            rule_license(_build_snapshot(make_py_doc(BASE_FIELDS, body="# SPDX-License-Identifier:   \n")), LintOptions()),
            [],
        )
        self.assertEqual(
            rule_license(_build_snapshot(_make_c_doc("/* SPDX-License-Identifier: MIT\n */\n"), "unclosed.c"), LintOptions()),
            [],
        )
        self.assertEqual(
            [item.code for item in rule_license(_build_snapshot(_make_c_doc("/*\n * SPDX-License-Identifier: 'MIT' */\n"), "starclose.c"), LintOptions())],
            ["L1"],
        )
        self.assertEqual(
            [item.code for item in rule_license(_build_snapshot(_make_c_doc("// SPDX-License-Identifier: MIT\n"), "linec.c"), LintOptions())],
            ["L1"],
        )
        self.assertEqual(
            rule_license(_build_snapshot(_make_md_doc("<!-- SPDX-License-Identifier: MIT\n-->\n"), "unclosed.md"), LintOptions()),
            [],
        )

        invalid_snap = _build_snapshot(make_py_doc({**BASE_FIELDS, "license": "Not-A-License"}))
        invalid_codes = [item.code for item in rule_license(invalid_snap, LintOptions(default_license="MIT"))]
        self.assertEqual(invalid_codes, ["B5", "L2"])

        spdx_field_mismatch = _build_snapshot(
            make_py_doc({**BASE_FIELDS, "SPDX-License-Identifier": "MIT"})
        )
        l1_findings = rule_license(spdx_field_mismatch, LintOptions())
        self.assertEqual([(item.code, item.level) for item in l1_findings], [("L1", Severity.ERROR)])

        spdx_field_blank = _build_snapshot(make_py_doc({**BASE_FIELDS, "SPDX-License-Identifier": "   "}))
        self.assertEqual(rule_license(spdx_field_blank, LintOptions()), [])

        upstream_doc = make_py_doc({**BASE_FIELDS, "upstream": "https://example.org/lib"})
        self.assertEqual(
            [item.code for item in rule_upstream(_build_snapshot(upstream_doc, notices_text=None), LintOptions())],
            ["B6"],
        )
        self.assertEqual(
            rule_upstream(_build_snapshot(upstream_doc, notices_text="uses https://example.org/lib"), LintOptions()),
            [],
        )
        blank_upstream = _build_snapshot(make_py_doc({**BASE_FIELDS, "upstream": "  "}))
        self.assertEqual(rule_upstream(blank_upstream, LintOptions()), [])

    def test_anchored_spdx_linear_parsing_boundaries_and_matching_forms(self) -> None:
        self.assertEqual(_extract_anchored_spdx("# SPDX-License-Identifier: 'AGPL-3.0-only'", "#"), "AGPL-3.0-only")
        self.assertEqual(_extract_anchored_spdx('# SPDX-License-Identifier: "AGPL-3.0-only"', "#"), "AGPL-3.0-only")
        self.assertEqual(_extract_anchored_spdx("# SPDX-License-Identifier: 'MIT'", "#"), "MIT")
        self.assertEqual(_extract_anchored_spdx("<!--SPDX-License-Identifier: AGPL-3.0-only-->", ""), "AGPL-3.0-only")
        self.assertIsNone(_extract_anchored_spdx("<!-- SPDX-License-Identifier: MIT   ", ""))
        self.assertEqual(_extract_anchored_spdx("//SPDX-License-Identifier: AGPL-3.0-only", "//"), "AGPL-3.0-only")
        self.assertEqual(_extract_anchored_spdx("/*SPDX-License-Identifier: AGPL-3.0-only*/", "//"), "AGPL-3.0-only")
        self.assertEqual(_extract_anchored_spdx("*SPDX-License-Identifier: AGPL-3.0-only*/", "//"), "AGPL-3.0-only")
        self.assertIsNone(_extract_anchored_spdx("plain text", "#"))
        self.assertIsNone(_extract_anchored_spdx("plain text", "//"))

        for path_name, doc_text in (
            ("match_quote.py", make_py_doc(BASE_FIELDS, body="# SPDX-License-Identifier: 'AGPL-3.0-only'\n")),
            ("match_c.c", _make_c_doc("/*SPDX-License-Identifier: AGPL-3.0-only*/\n")),
            ("match_star.c", _make_c_doc("/*\n*SPDX-License-Identifier: AGPL-3.0-only*/\n")),
            ("match_line.c", _make_c_doc("//SPDX-License-Identifier: AGPL-3.0-only\n")),
            ("match_md.md", _make_md_doc("<!--SPDX-License-Identifier: AGPL-3.0-only-->\n")),
        ):
            with self.subTest(path_name=path_name):
                self.assertEqual(rule_license(_build_snapshot(doc_text, path_name), LintOptions()), [])


class TestRound4CommentRulesMutationKillers(unittest.TestCase):
    """결함 #3: comment_rules.py Q001 연속성·줄 번호·메시지 및 N001 누락/고아/구분선/tokenize 폴백 검증."""

    def test_q001_contiguity_line_number_and_found_message(self) -> None:
        stray_between = (
            "# [왜] 이유\n"
            "value = 1\n"
            "# [동작] 동작\n"
            "# [확인] 확인\n"
            "# [한계] 한계\n"
        )
        snap_between = _build_snapshot(make_py_doc(BASE_FIELDS, sections=stray_between))
        findings_between = rule_sections(snap_between, LintOptions(strict=True))
        self.assertEqual(len(findings_between), 1)
        self.assertEqual(findings_between[0].code, "Q001")
        self.assertEqual(findings_between[0].line, snap_between.header.end_line + 1)
        self.assertIn("found: ['왜']", findings_between[0].message)

        comment_between = "# [왜] 이유\n# stray comment\n# [동작] 동작\n# [확인] 확인\n# [한계] 한계\n"
        self.assertEqual(
            [item.code for item in rule_sections(_build_snapshot(make_py_doc(BASE_FIELDS, sections=comment_between)), LintOptions())],
            ["Q001"],
        )

        leading_continuation = "#   orphan indented\n" + FOUR_SECTIONS
        snap_leading = _build_snapshot(make_py_doc(BASE_FIELDS, sections=leading_continuation))
        findings_leading = rule_sections(snap_leading, LintOptions(strict=False))
        self.assertEqual([(item.code, item.level, item.line) for item in findings_leading], [("Q001", Severity.WARNING, snap_leading.header.end_line + 1)])
        self.assertIn("found: none", findings_leading[0].message)

        tags_with_continuation = extract_section_tags(
            ["# [왜] a\r", "#   continued\r", "# [동작] b\r"], 0, "#"
        )
        self.assertEqual(tags_with_continuation, ["왜", "동작"])
        self.assertEqual(rule_sections(_build_snapshot(make_py_doc(BASE_FIELDS)), LintOptions(strict=True)), [])
        self.assertEqual(rule_sections(_build_snapshot(_make_md_doc("body\n"), "exempt.md"), LintOptions()), [])
        yaml_doc = render_header(BASE_FIELDS, "#") + "key: value\n"
        self.assertEqual(rule_sections(_build_snapshot(yaml_doc, "exempt.yaml"), LintOptions()), [])

    def test_n001_missing_notes_orphan_notes_duplicate_divider_and_token_error_fallback(self) -> None:
        markers_without_notes = _build_snapshot(make_py_doc(BASE_FIELDS, body="value = 1  # ---- 1\n"))
        findings_no_notes = rule_note_markers(markers_without_notes, LintOptions(strict=True))
        self.assertEqual([(item.code, item.level) for item in findings_no_notes], [("N001", Severity.ERROR)])
        self.assertIn("markers [1], notes []", findings_no_notes[0].message)

        orphan_notes = _build_snapshot(
            make_py_doc(BASE_FIELDS, body="value = 1\n# ======== 노트 ========\n# 1 고아 노트\n")
        )
        findings_orphan = rule_note_markers(orphan_notes, LintOptions(strict=False))
        self.assertEqual([(item.code, item.level) for item in findings_orphan], [("N001", Severity.WARNING)])
        self.assertIn("markers [], notes [1]", findings_orphan[0].message)

        prose_divider_before_real = _build_snapshot(
            make_py_doc(
                BASE_FIELDS,
                body=(
                    "# ======== 노트 ========\n"
                    "value = 1  # ---- 1\n"
                    "# ======== 노트 ========\n"
                    "# 1 진짜 노트\n"
                ),
            )
        )
        self.assertEqual(rule_note_markers(prose_divider_before_real, LintOptions(strict=True)), [])

        broken_py_no_note = _build_snapshot(
            make_py_doc(BASE_FIELDS, body='broken = "unclosed\nvalue = 1  # ---- 1\n')
        )
        self.assertEqual([item.code for item in rule_note_markers(broken_py_no_note, LintOptions())], ["N001"])

        broken_py_with_note = _build_snapshot(
            make_py_doc(
                BASE_FIELDS,
                body='broken = "unclosed\nvalue = 1  # ---- 1\n# ======== 노트 ========\n# 1 설명\n',
            )
        )
        self.assertEqual(rule_note_markers(broken_py_with_note, LintOptions()), [])

        oversized_markers = _build_snapshot(make_py_doc(BASE_FIELDS, body="value = 1  # ---- 1\n"), oversized=True)
        self.assertEqual(rule_note_markers(oversized_markers, LintOptions()), [])
        self.assertEqual(rule_note_markers(_build_snapshot(_make_md_doc("body\n"), "a.md"), LintOptions()), [])

        go_doc = _make_c_doc("value := 1  // ---- 1\n// ======== 노트 ========\n// 1 ok\n")
        self.assertEqual(rule_note_markers(_build_snapshot(go_doc, "a.go"), LintOptions()), [])
        go_arabic_marker = _make_c_doc("value := 1  // ---- \u0661\n")
        self.assertEqual(rule_note_markers(_build_snapshot(go_arabic_marker, "arabic.go"), LintOptions(strict=True)), [])
        py_arabic_note = make_py_doc(BASE_FIELDS, body="value = 1\n# ======== 노트 ========\n# \u0661 arabic note\n")
        self.assertEqual(rule_note_markers(_build_snapshot(py_arabic_note, "arabic_note.py"), LintOptions(strict=True)), [])
        docstring_marker = _build_snapshot(make_py_doc(BASE_FIELDS, body='"""\n# ---- 1\n"""\nvalue = 1\n'))
        self.assertEqual(rule_note_markers(docstring_marker, LintOptions(strict=True)), [])

        nine_digit_py = _build_snapshot(make_py_doc(BASE_FIELDS, body="value = 1  # ---- 999999999\n"))
        nine_findings = rule_note_markers(nine_digit_py, LintOptions(strict=True))
        self.assertIn("markers [999999999]", nine_findings[0].message)
        ten_digit_py = _build_snapshot(make_py_doc(BASE_FIELDS, body="value = 1  # ---- 1000000000\n"))
        ten_findings = rule_note_markers(ten_digit_py, LintOptions(strict=True))
        self.assertIn("markers [-1]", ten_findings[0].message)
        huge_sh = _build_snapshot(make_py_doc(BASE_FIELDS, body=f"echo 1  # ---- {'9' * 5000}\n"), display_path="huge.sh")
        self.assertIn("markers [-1]", rule_note_markers(huge_sh, LintOptions(strict=True))[0].message)
        huge_note = _build_snapshot(make_py_doc(BASE_FIELDS, body=f"value = 1\n# ======== 노트 ========\n# {'9' * 5000} big\n"))
        self.assertIn("notes [-1]", rule_note_markers(huge_note, LintOptions(strict=True))[0].message)


class TestRound4SchemaFreshnessLifecycleAndEngine(unittest.TestCase):
    """결함 #10: schema_rules(L129/L142), freshness_rules(L38) 및 lifecycle_rules·engine 전수 검증."""

    def test_unknown_list_emits_only_f002_and_blank_status_emits_only_f005(self) -> None:
        unknown_list_doc = make_py_doc({**BASE_FIELDS, "extra_list": ["a", "b"]})
        unknown_findings = lint_document(_build_snapshot(unknown_list_doc), LintOptions())
        self.assertEqual([item.code for item in unknown_findings], ["F002"])

        optional_list_doc = make_py_doc({**BASE_FIELDS, "version": ["1", "2"]})
        self.assertEqual([item.code for item in rule_types(_build_snapshot(optional_list_doc), LintOptions())], ["F004"])

        blank_status_doc = make_py_doc({**BASE_FIELDS, "status": ""})
        blank_status_snap = _build_snapshot(blank_status_doc)
        self.assertEqual(rule_status(blank_status_snap, LintOptions()), [])
        self.assertEqual([item.code for item in lint_document(blank_status_snap, LintOptions())], ["F005"])

        whitespace_status_snap = _build_snapshot(make_py_doc({**BASE_FIELDS, "status": "   "}))
        self.assertEqual(rule_status(whitespace_status_snap, LintOptions()), [])
        no_status_fields = {key: value for key, value in BASE_FIELDS.items() if key != "status"}
        self.assertEqual(rule_status(_build_snapshot(make_py_doc(no_status_fields)), LintOptions()), [])
        self.assertEqual(rule_status(_build_snapshot(make_py_doc(BASE_FIELDS)), LintOptions()), [])
        self.assertEqual(
            [item.code for item in rule_status(_build_snapshot(make_py_doc({**BASE_FIELDS, "status": "bogus"})), LintOptions())],
            ["S001"],
        )
        self.assertEqual(
            [item.code for item in rule_types(_build_snapshot(make_py_doc({**BASE_FIELDS, "authors": "solo"})), LintOptions())],
            ["F003"],
        )
        self.assertEqual(rule_types(_build_snapshot(make_py_doc({**BASE_FIELDS, "authors": ""})), LintOptions()), [])

    def test_schema_helpers_and_all_rules_branches(self) -> None:
        no_header_snap = DocumentSnapshot("plain.py", VIRTUAL_ROOT, "x = 1\n", header=None)
        self.assertEqual(field_line_number(no_header_snap, "title"), 1)
        valid_snap = _build_snapshot(make_py_doc(BASE_FIELDS))
        self.assertEqual(field_line_number(valid_snap, None), valid_snap.header.start_line)
        self.assertEqual(field_line_number(valid_snap, "description"), 3)
        self.assertEqual(field_line_number(valid_snap, "missing_field"), valid_snap.header.start_line)

        self.assertTrue(is_field_blank({}, "k"))
        self.assertTrue(is_field_blank({"k": "  "}, "k"))
        self.assertFalse(is_field_blank({"k": "ok"}, "k"))
        self.assertTrue(is_field_blank({"k": []}, "k"))
        self.assertTrue(is_field_blank({"k": [" "]}, "k"))
        self.assertFalse(is_field_blank({"k": ["ok"]}, "k"))
        self.assertFalse(is_field_blank({"k": 42}, "k"))

        missing_title = {key: value for key, value in BASE_FIELDS.items() if key != "title"}
        self.assertEqual([item.code for item in rule_required(_build_snapshot(make_py_doc(missing_title)), LintOptions())], ["F001"])
        self.assertEqual(
            [(item.code, item.level) for item in rule_required(_build_snapshot(make_py_doc({**BASE_FIELDS, "description": ""})), LintOptions())],
            [("F005", Severity.WARNING)],
        )
        self.assertEqual(
            [(item.code, item.level) for item in rule_required(_build_snapshot(make_py_doc({**BASE_FIELDS, "authors": ["a", " "]})), LintOptions())],
            [("F005", Severity.ERROR)],
        )
        self.assertEqual(
            [(item.code, item.level) for item in rule_unknown(_build_snapshot(make_py_doc({**BASE_FIELDS, "extra": "v"})), LintOptions(strict=True))],
            [("F002", Severity.ERROR)],
        )
        self.assertEqual(
            [item.code for item in rule_dates(_build_snapshot(make_py_doc({**BASE_FIELDS, "updated_date": "2026-02-30"})), LintOptions())],
            ["D001"],
        )
        dup_text = "# ---\n# title: a\n# title: b\n# ---\n"
        self.assertEqual([(item.code, item.line) for item in rule_duplicate_keys(_build_snapshot(dup_text), LintOptions())], [("F006", 3)])

    def test_freshness_b8_header_only_and_body_changed_branches(self) -> None:
        head_doc = make_py_doc({**BASE_FIELDS, "updated_date": "2026-10-01"}, body="value = 1\n")
        header_only_edit = make_py_doc({**BASE_FIELDS, "title": "renamed", "updated_date": "2026-10-01"}, body="value = 1\n")
        staged_options = LintOptions(staged=True, run_date="2026-12-12")

        snap_header_only = _build_snapshot(header_only_edit, head_text=head_doc)
        self.assertEqual(rule_updated_date_freshness(snap_header_only, staged_options), [])
        self.assertEqual(lint_document(snap_header_only, staged_options), [])

        body_changed_stale = _build_snapshot(
            make_py_doc({**BASE_FIELDS, "updated_date": "2026-10-01"}, body="value = 2\n"),
            head_text=head_doc,
        )
        self.assertEqual([item.code for item in rule_updated_date_freshness(body_changed_stale, staged_options)], ["B8"])

        body_changed_fresh = _build_snapshot(
            make_py_doc({**BASE_FIELDS, "updated_date": "2026-12-12 09:30"}, body="value = 2\n"),
            head_text=head_doc,
        )
        self.assertEqual(rule_updated_date_freshness(body_changed_fresh, staged_options), [])
        self.assertEqual(rule_updated_date_freshness(body_changed_stale, LintOptions(staged=False, run_date="2026-12-12")), [])
        self.assertEqual(rule_updated_date_freshness(body_changed_stale, LintOptions(staged=True, run_date=None)), [])

        invalid_date_staged = _build_snapshot(
            make_py_doc({**BASE_FIELDS, "updated_date": "bad"}, body="value = 2\n"),
            head_text=head_doc,
        )
        self.assertEqual(rule_updated_date_freshness(invalid_date_staged, staged_options), [])

    def test_lifecycle_date_order_and_rule_engine_short_circuits(self) -> None:
        published = {**BASE_FIELDS, "status": "published", "reviewers": ["r"], "reviewed_date": "2026-10-02", "published_date": "2026-10-03"}
        deprecated_ok = {**BASE_FIELDS, "status": "deprecated", "reviewers": ["r"], "deprecated_date": "2026-10-04", "superseded_by": "new.py"}
        self.assertEqual(rule_lifecycle(_build_snapshot(make_py_doc(published)), LintOptions()), [])
        self.assertEqual(rule_lifecycle(_build_snapshot(make_py_doc(deprecated_ok)), LintOptions()), [])
        self.assertEqual([item.code for item in rule_lifecycle(_build_snapshot(make_py_doc({**published, "published_date": ""})), LintOptions())], ["B2"])
        self.assertEqual(
            [item.code for item in rule_lifecycle(_build_snapshot(make_py_doc({**deprecated_ok, "status": "archived", "superseded_by": ""})), LintOptions())],
            ["B3"],
        )
        self.assertEqual(
            [item.code for item in rule_date_order(_build_snapshot(make_py_doc({**published, "reviewed_date": "2026-10-05", "published_date": "2026-10-03"})), LintOptions())],
            ["B4"],
        )
        self.assertEqual(
            [item.code for item in rule_date_order(_build_snapshot(make_py_doc({**BASE_FIELDS, "created_date": "2026-10-12", "updated_date": "2026-10-01"})), LintOptions())],
            ["B4"],
        )
        self.assertEqual(
            rule_date_order(_build_snapshot(make_py_doc({key: value for key, value in BASE_FIELDS.items() if key != "created_date"})), LintOptions()),
            [],
        )
        self.assertEqual(
            rule_date_order(_build_snapshot(make_py_doc({key: value for key, value in BASE_FIELDS.items() if key != "updated_date"})), LintOptions()),
            [],
        )

        engine = RuleEngine()
        h001 = engine.lint_document(DocumentSnapshot("no_hdr.py", VIRTUAL_ROOT, "print(1)\n"), LintOptions())
        self.assertEqual([(item.code, item.line) for item in h001], [("H001", 1)])
        h002 = engine.lint_document(DocumentSnapshot("unclosed.py", VIRTUAL_ROOT, "# ---\n# title: x\n"), LintOptions())
        self.assertEqual([(item.code, item.line) for item in h002], [("H002", 1)])
        pre_header = extract_header(make_py_doc(BASE_FIELDS), "pre.py")
        pre_findings = engine.lint_document(DocumentSnapshot("pre.py", VIRTUAL_ROOT, "", header=pre_header), LintOptions())
        self.assertNotIn("H001", [item.code for item in pre_findings])


class TestRound4SpdxAndFrontmatterMutationKillers(unittest.TestCase):
    """결함 #7: spdx.py(L182/L203/SpdxExpression) 및 frontmatter_compat.py(L33/L35) 비동치 변이 사살."""

    def test_spdx_junk_chars_unbalanced_parens_and_value_object(self) -> None:
        for valid_expr in (
            "MIT",
            "GPL-2.0+",
            "LicenseRef-Custom",
            "(MIT OR Apache-2.0)",
            "MIT AND (Apache-2.0 OR ISC)",
            "(GPL-2.0-only WITH Classpath-exception-2.0) AND MIT",
        ):
            with self.subTest(valid_expr=valid_expr):
                self.assertTrue(valid_spdx(valid_expr))
        for invalid_expr in (
            "MIT $",
            "MIT; rm -rf",
            "MIT@2",
            "MIT) OR (Apache-2.0",
            ")MIT",
            "MIT)",
            "(MIT",
            "((MIT)",
            "MIT WITH",
            "MIT WITH Apache-2.0",
            "AGPL-3.0-only+",
            "LicenseRef-Custom+",
            "Bogus-1.0+",
            "MIT Apache-2.0",
            "OR MIT",
            "MIT AND",
            "WITH MIT",
            "",
        ):
            with self.subTest(invalid_expr=invalid_expr):
                self.assertFalse(valid_spdx(invalid_expr))
        self.assertFalse(valid_spdx(123))  # type: ignore[arg-type]

        valid_vo = SpdxExpression.parse("GPL-2.0-only WITH Classpath-exception-2.0")
        self.assertEqual(valid_vo.raw_expression, "GPL-2.0-only WITH Classpath-exception-2.0")
        self.assertTrue(valid_vo.is_valid())
        self.assertEqual(valid_vo.license_families(), {"gpl-2.0"})

        invalid_vo = SpdxExpression.parse("MIT $")
        self.assertFalse(invalid_vo.is_valid())

        self.assertEqual(extract_spdx_families("(MIT OR GPL-2.0+)"), {"mit", "gpl-2.0"})
        self.assertEqual(extract_spdx_families(""), set())
        self.assertEqual(detect_license_from_head("SPDX-License-Identifier: NotReal\nSPDX-License-Identifier: MIT\n"), "MIT")
        self.assertEqual(detect_license_from_head("/* SPDX-License-Identifier: 'MIT' */\n"), "MIT")
        self.assertEqual(detect_license_from_head('<!-- SPDX-License-Identifier: "Apache-2.0" -->\n'), "Apache-2.0")
        self.assertIsNone(detect_license_from_head("SPDX-License-Identifier:   \n"))
        self.assertEqual(detect_license_from_head("Permission is hereby granted, free of charge"), "MIT")
        self.assertIsNone(detect_license_from_head("plain unrelated text"))

    def test_frontmatter_quote_edges_lists_and_continuations(self) -> None:
        block = (
            "---\n"
            "  orphan before first key\n"
            "single_apos: '\n"
            'single_double: "\n'
            "unclosed_single: 'abc\n"
            "trailing_apos: abc'\n"
            'unclosed_double: "abc\n'
            "empty_single: ''\n"
            'empty_double: ""\n'
            "escaped_single: 'it''s'\n"
            'quoted_double: "hello"\n'
            "mismatched: 'abc\"\n"
            "open_bracket: [abc\n"
            "close_bracket: abc]\n"
            "empty_list: []\n"
            "inline_list: [a, 'b', \"\"]\n"
            "folded: >-\n"
            "  first line\n"
            "\n"
            "  second line\n"
            "block_list:\n"
            "  - item one\n"
            "  -\n"
            "---\n"
        )
        parsed = parse_frontmatter(block)
        self.assertEqual(parsed["single_apos"], "'")
        self.assertEqual(parsed["single_double"], '"')
        self.assertEqual(parsed["unclosed_single"], "'abc")
        self.assertEqual(parsed["trailing_apos"], "abc'")
        self.assertEqual(parsed["unclosed_double"], '"abc')
        self.assertEqual(parsed["empty_single"], "")
        self.assertEqual(parsed["empty_double"], "")
        self.assertEqual(parsed["escaped_single"], "it's")
        self.assertEqual(parsed["quoted_double"], "hello")
        self.assertEqual(parsed["mismatched"], "'abc\"")
        self.assertEqual(parsed["open_bracket"], "[abc")
        self.assertEqual(parsed["close_bracket"], "abc]")
        self.assertEqual(parsed["empty_list"], [])
        self.assertEqual(parsed["inline_list"], ["a", "b", ""])
        self.assertEqual(parsed["folded"], "first line second line")
        self.assertEqual(parsed["block_list"], ["item one", ""])
        self.assertEqual(parse_frontmatter("---\nfirst_key: first_val\n---\n"), {"first_key": "first_val"})
        self.assertEqual(parse_frontmatter("not frontmatter\n"), {})


if __name__ == "__main__":
    unittest.main()
