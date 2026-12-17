# ---
# title: test_round4_codec_model_workspace
# description: Round 4 변이 감사 결함(model·codec·workspace) BVA·UAX #11·PEP 263·글롭·프루닝·어휘 정규화 변이 사살 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 4 독립 변이 감사에서 model.py(48.57%), workspace.py(61.26%), codec.py(74.37%)의 핵심 경계·
#   UAX #11·PEP 263·글롭(*, ?)·디렉터리 프루닝·어휘 경로 정규화 변이가 실 스위트를 통과했다.
#   3-value BVA, 동치 분할, 인메모리 포트 스파이 단위 테스트로 전 비동치 변이를 사살한다.
#   참고 도서·표준: Papadakis et al. 2019 (DOI: 10.1016/bs.adcom.2018.03.015), ISO/IEC/IEEE 29119-4:2021 Clause 5,
#   ISTQB CTFL v4.0.1 §4.2, PEP 263, RFC 3629, Unicode UAX #11/#15, YAML 1.2.2 §5.4/§7.3.1.
# [동작] 준비: 순수 문자열·바이트·인메모리 FakeFS/SpyFS 픽스처 →
#   실행: model·codec·workspace 전체 경계 함수 및 값 객체 직접 검증 →
#   단언: parse_date/is_date_on_day/surrogate/display_width, PEP 263, 글롭(*, ?)/프루닝/경로 정규화 변이 100% 사살.
# [확인] python3 -B -m unittest, pytest, mut-audit.py, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] 실제 OS 권한 비트·심링크·Git 서브프로세스 어댑터 경계는 test_round4_runtime_and_fs.py 및 test_round4_git_and_services.py에서 검증한다.
"""Round 4 model · codec · workspace 도메인 비동치 변이 사살 단위 테스트 스위트."""

from __future__ import annotations

import hashlib
import re
import unicodedata
import unittest
from pathlib import Path
from types import MappingProxyType
from unittest import mock

from source_header_core.codec import (
    comment_prefix_for,
    decode_document,
    detect_line_ending_bytes,
    detect_text_separator,
    extract_body_without_header,
    extract_header,
    find_header_start_index,
    find_unclosed_header_line,
    insert_header,
    insert_header_bytes,
    is_body_unchanged,
    is_encoding_declaration,
    render_field_lines,
    render_header,
    render_scalar,
    render_value,
    replace_header_field,
    replace_header_field_bytes,
    split_bom,
    split_document_lines,
    strip_yaml_comment,
)
from source_header_core.model import (
    CONFIG_MAX_BYTES,
    DEFAULT_EXCLUDE,
    ENCODING_RE,
    LICENSE_HEAD_MAX_BYTES,
    LICENSE_HEAD_MAX_LINES,
    MAX_FILE_BYTES,
    NOTICES_MAX_BYTES,
    OVERSIZED_HEAD_BYTES,
    ConfigError,
    DocumentStatus,
    EncodingCorruptionError,
    ExitCode,
    FileSystemError,
    Finding,
    HeaderBlock,
    ImmutableList,
    LineEnding,
    Severity,
    Target,
    contains_nul_byte,
    contains_surrogate,
    display_width,
    is_date_on_day,
    pad_display_width,
    parse_date,
    sanitize_terminal_text,
    sha256_bytes,
)
from source_header_core.ports import PathKind, PathProbe
from source_header_core.workspace import (
    GlobTokenKind,
    WorkspaceConfig,
    _normalize_lexical_path,
    compile_glob_pattern,
    detect_repo_license,
    discover_target_paths,
    load_config_file,
    read_third_party_notices,
    validate_repo_write_target,
)
from tests_support import BASE_FIELDS, InMemoryFileSystem, InMemoryVcs, make_py_doc


class TestRound4ModelBvaAndUnicodeMutationKillers(unittest.TestCase):
    """결함 #8: model.py 3-value BVA(parse_date/is_date_on_day/surrogate) 및 UAX #11 display_width 변이 사살."""

    def test_parse_date_and_is_date_on_day_three_value_boundaries(self) -> None:
        self.assertIsNotNone(parse_date("2026-10-31"))
        self.assertIsNotNone(parse_date("2026-10-31 00:00"))
        self.assertIsNotNone(parse_date("2026-10-31 23:59"))
        self.assertIsNone(parse_date("2026-10-31 24:00"))
        self.assertIsNone(parse_date("2026-10-31 25:00"))
        self.assertIsNotNone(parse_date("2026-10-31 09:59"))
        self.assertIsNone(parse_date("2026-10-31 09:60"))
        self.assertIsNone(parse_date("2026-10-31 09:99"))
        self.assertIsNone(parse_date("2026-02-30"))
        self.assertIsNone(parse_date("2026-01-01 ٠٩:٣٠"))
        self.assertIsNone(parse_date(20261031))

        self.assertTrue(is_date_on_day("2026-12-12 09:30", "2026-12-12"))
        self.assertTrue(is_date_on_day("2026-12-12", "2026-12-12"))
        self.assertFalse(is_date_on_day("2026-12-11 09:30", "2026-12-12"))
        self.assertFalse(is_date_on_day("2026-02-30", "2026-02-30"))
        self.assertFalse(is_date_on_day(None, "2026-12-12"))

    def test_surrogate_boundaries_terminal_sanitize_and_uax11_display_width(self) -> None:
        self.assertFalse(contains_surrogate("\ud7ff"))
        self.assertTrue(contains_surrogate("\ud800"))
        self.assertTrue(contains_surrogate("\udfff"))
        self.assertFalse(contains_surrogate("\ue000"))
        self.assertFalse(contains_surrogate("normal"))

        self.assertEqual(sanitize_terminal_text("plain"), "plain")
        escaped = sanitize_terminal_text("bad\ud800end")
        self.assertEqual(escaped, "bad\\ud800end")
        self.assertFalse(contains_surrogate(escaped))
        self.assertTrue(contains_nul_byte("a\x00b"))
        self.assertFalse(contains_nul_byte("ab"))
        self.assertEqual(
            sanitize_terminal_text("a\x00\x07\x08\t\n\x0b\x1b\x1f \x7e\x7f\x9f\xa0"),
            "a\\x00\\x07\\x08\t\n\\x0b\\x1b\\x1f \x7e\\x7f\\x9f\xa0",
        )
        self.assertEqual(CONFIG_MAX_BYTES, 1024 * 1024)
        self.assertEqual(NOTICES_MAX_BYTES, 1024 * 1024)
        self.assertIn("**/*.bak", DEFAULT_EXCLUDE)
        self.assertIn("**/*.bak/**", DEFAULT_EXCLUDE)
        self.assertIsNotNone(ENCODING_RE.match("# coding: utf-8:"))
        self.assertIsNone(ENCODING_RE.match("# coding: utf-8 extra"))

        self.assertEqual(display_width("a\u200bb"), 2)
        self.assertEqual(display_width("e\u0301x"), 2)
        self.assertEqual(display_width("x\u0301y"), 2)
        self.assertEqual(display_width("a\u20ddb"), 2)
        self.assertEqual(display_width("\u1100\u1161"), 2)
        self.assertEqual(display_width("a\u1160b"), 2)
        self.assertEqual(display_width("a\u11ffb"), 2)
        expected_d7af_width = 2 if unicodedata.east_asian_width("\ud7af") in ("W", "F") else 1
        self.assertEqual(display_width("\ud7af"), expected_d7af_width)
        self.assertEqual(display_width("\ud7b0"), 0)
        self.assertEqual(display_width("\ud7ff"), 0)
        self.assertEqual(display_width("\ue000"), 1)
        self.assertEqual(display_width("a\ud7afb"), 2 + expected_d7af_width)
        self.assertEqual(display_width("a\ud7b0b"), 2)
        self.assertEqual(display_width("a\ud7ffb"), 2)
        self.assertEqual(display_width("a\ue000b"), 3)
        self.assertEqual(display_width("한글"), 4)
        self.assertEqual(display_width("a\u115fb"), 4)
        self.assertEqual(display_width("a\u1200b"), 3)
        self.assertEqual(pad_display_width("한", 4), "한  ")
        self.assertEqual(pad_display_width("한글", 2), "한글")

    def test_value_objects_enums_immutable_list_and_sha256(self) -> None:
        self.assertEqual(MAX_FILE_BYTES, 10 * 1024 * 1024)
        self.assertEqual(OVERSIZED_HEAD_BYTES, 64 * 1024)
        self.assertEqual(LICENSE_HEAD_MAX_BYTES, 16 * 1024)
        self.assertEqual(LICENSE_HEAD_MAX_LINES, 40)
        self.assertEqual(
            (int(ExitCode.OK), int(ExitCode.ERROR), int(ExitCode.USAGE_OR_CONFIG_ERROR), int(ExitCode.INTERRUPTED), int(ExitCode.BROKEN_PIPE)),
            (0, 1, 2, 130, 141),
        )
        self.assertEqual(str(DocumentStatus.DRAFT), "draft")
        self.assertEqual(str(Severity.ERROR), "error")
        self.assertEqual(str(LineEnding.CRLF), "\r\n")

        frozen_list = ImmutableList(["alpha", "beta"])
        self.assertTrue(frozen_list == ["alpha", "beta"])
        self.assertFalse(frozen_list == ["alpha"])
        self.assertTrue(frozen_list != ["other"])
        self.assertFalse(frozen_list != ["alpha", "beta"])
        self.assertTrue(frozen_list == ("alpha", "beta"))
        self.assertEqual(hash(frozen_list), hash(("alpha", "beta")))

        header = HeaderBlock(
            fields={"title": "t", "nested": {"k": ["v"]}},
            start_line=2,
            end_line=5,
            comment_prefix="#",
            field_line_numbers={"title": 3},
        )
        self.assertIsInstance(header.fields["nested"], MappingProxyType)
        self.assertEqual(header.fields["nested"]["k"], ["v"])
        self.assertEqual((header.start, header.end, header.prefix, dict(header.lines)), (2, 5, "#", {"title": 3}))

        finding = Finding("a.py", 4, "warning", "F002", "unknown")
        self.assertIs(finding.level, Severity.WARNING)
        self.assertEqual(finding.format(), "a.py:4: warning: unknown (F002)")
        target = Target("dir/a.py", "a.py", "body")
        self.assertEqual((target.rel, target.display), ("dir/a.py", "a.py"))
        self.assertEqual(sha256_bytes(b"payload"), hashlib.sha256(b"payload").hexdigest())


class TestRound4CodecMutationKillers(unittest.TestCase):
    """결함 #10: codec.py PEP 263(L128/L175) 및 BOM·CR·CRLF·따옴표·렌더·바이트 패치 전수 검증."""

    def test_pep263_encoding_declaration_and_two_line_limit(self) -> None:
        self.assertFalse(is_encoding_declaration("# coding: bogus-nonexistent"))
        self.assertFalse(is_encoding_declaration("# decoding: utf-8"))
        self.assertTrue(is_encoding_declaration("# coding: utf-8"))
        self.assertTrue(is_encoding_declaration("# -*- coding: latin-1 -*-\r"))

        self.assertEqual(find_header_start_index([], "#"), 0)
        three_lines = ["#!/usr/bin/env python3", "# coding: utf-8", "# coding: latin-1", "# ---"]
        self.assertEqual(find_header_start_index(three_lines, "#"), 2)
        self.assertEqual(find_header_start_index(["#!/usr/bin/env python3", "# coding: utf-8", "# ---"], "#"), 2)
        self.assertEqual(find_header_start_index(["# coding: utf-8", "# ---"], "#"), 1)
        self.assertEqual(find_header_start_index(["#!/usr/bin/env bash", "# coding: utf-8"], "//"), 1)
        self.assertEqual(find_header_start_index(["#!/usr/bin/env bash"], ""), 0)

    def test_bom_line_endings_decode_and_yaml_comment_stripping(self) -> None:
        self.assertEqual(comment_prefix_for("A.PY"), "#")
        self.assertEqual(comment_prefix_for("README.md"), "")
        self.assertIsNone(comment_prefix_for("data.json"))
        self.assertEqual(split_bom("\ufeffhello"), (True, "hello"))
        self.assertEqual(split_bom("hello"), (False, "hello"))
        self.assertIs(detect_line_ending_bytes(b"a\r\nb\r\n"), LineEnding.CRLF)
        self.assertIs(detect_line_ending_bytes(b"a\rb\r"), LineEnding.CR)
        self.assertIs(detect_line_ending_bytes(b"a\nb\n"), LineEnding.LF)
        self.assertIs(detect_line_ending_bytes(b"a\rb\n"), LineEnding.LF)
        self.assertEqual(detect_text_separator("a\rb"), "\r")
        self.assertEqual(detect_text_separator("a\r\nb"), "\n")
        self.assertEqual(split_document_lines("a\rb"), (["a", "b"], "\r"))

        decoded_bad = decode_document(b"\xef\xbb\xbfhello\x00\xff\r\n")
        self.assertEqual((decoded_bad.has_bom, decoded_bad.has_nul_bytes, decoded_bad.is_valid_utf8), (True, True, False))
        self.assertIs(decoded_bad.line_ending, LineEnding.CRLF)

        self.assertEqual(strip_yaml_comment("  # comment"), "")
        self.assertEqual(strip_yaml_comment("'#keep' # cut"), "'#keep'")
        self.assertEqual(strip_yaml_comment("'a # keep' # cut"), "'a # keep'")
        self.assertEqual(strip_yaml_comment('"a # keep" # cut'), '"a # keep"')
        self.assertEqual(strip_yaml_comment("k: 'a' 'b # keep' # cut"), "k: 'a' 'b # keep'")
        self.assertEqual(strip_yaml_comment('k: "a" "b # keep" # cut'), 'k: "a" "b # keep"')
        self.assertEqual(strip_yaml_comment("a:  x'y # cut"), "a:  x'y")
        self.assertEqual(strip_yaml_comment("a: foo'bar # cut"), "a: foo'bar")
        self.assertEqual(strip_yaml_comment("k: 'a''' # cut"), "k: 'a'''")
        self.assertEqual(strip_yaml_comment("k: 'a' # cut"), "k: 'a'")
        self.assertEqual(strip_yaml_comment('k: "a" # cut'), 'k: "a"')
        self.assertEqual(strip_yaml_comment('k: "x" # cut'), 'k: "x"')
        self.assertEqual(strip_yaml_comment("k: 'it''s #keep'  # cut"), "k: 'it''s #keep'")
        self.assertEqual(strip_yaml_comment('k: "esc \\" #keep"  # cut'), 'k: "esc \\" #keep"')
        self.assertEqual(strip_yaml_comment('k: "slash \\\\" # cut'), 'k: "slash \\\\"')
        self.assertEqual(strip_yaml_comment('k: "trail\\'), 'k: "trail\\')
        self.assertEqual(strip_yaml_comment("k: v\t# tab"), "k: v")
        self.assertEqual(strip_yaml_comment("url: https://x#frag"), "url: https://x#frag")

    def test_extract_render_and_insert_edges(self) -> None:
        self.assertIsNone(find_unclosed_header_line("a", "data.json"))
        self.assertEqual(find_unclosed_header_line("\ufeff#!/usr/bin/env python3\n# ---\n# title: x\n", "a.py"), 2)
        self.assertIsNone(find_unclosed_header_line("#!/usr/bin/env python3", "a.py"))
        self.assertIsNone(find_unclosed_header_line("print(1)\n", "a.py"))

        self.assertIsNone(extract_header("# ---\n# ---\n", "data.json"))
        self.assertIsNone(extract_header("#!/usr/bin/env python3", "a.py"))
        self.assertIsNone(extract_header("# ---\nplain code\n# ---\n", "a.py"))
        self.assertIsNone(extract_header("# ---\n# title: unclosed", "a.py"))
        self.assertEqual(find_unclosed_header_line("# --- # open note\n# title: x\n", "a.py"), 1)
        smuggled_header = extract_header("# --- # open\n# title: ok\n# --- # close\n# extra: smuggled\n# ---\n", "a.py")
        self.assertIsNotNone(smuggled_header)
        assert smuggled_header is not None
        self.assertEqual((smuggled_header.start_line, smuggled_header.end_line), (1, 3))
        self.assertNotIn("extra", smuggled_header.fields)
        md_header = extract_header("---\ntitle: doc\n---\nbody\n", "a.md")
        self.assertIsNotNone(md_header)
        self.assertEqual((md_header.fields["title"], md_header.end_line), ("doc", 3))

        header_with_blank_comment = extract_header("# ---\n#\n# title: a\n# title: b\n# ---\n", "a.py")
        self.assertIsNotNone(header_with_blank_comment)
        self.assertEqual(header_with_blank_comment.fields["title"], "b")
        self.assertEqual(header_with_blank_comment.field_line_numbers["title"], 4)
        self.assertEqual(header_with_blank_comment.end_line, 5)
        self.assertEqual(len(header_with_blank_comment.duplicate_keys), 1)

        for plain_scalar in ("plain_ok", "foo'bar", "x'", 'a"b', "x["):
            self.assertEqual(render_scalar(plain_scalar), plain_scalar)
        for quoted_scalar in ("", " lead", "trail ", ">-", "[x]", "a 'b", "'a", "a,'b", "a #b", "-"):
            self.assertTrue(render_scalar(quoted_scalar).startswith("'"), quoted_scalar)
        self.assertEqual(render_scalar("a\u2028b"), "a b")
        self.assertEqual(render_scalar("2026-10-31"), "'2026-10-31'")
        self.assertEqual(render_value(["a", "b"]), "[a, b]")
        self.assertEqual(render_field_lines("authors", ["A, B", "C"]), ["authors:", "  - A, B", "  - C"])
        self.assertTrue(render_header({"title": "t", "custom_extra": "v"}, "").startswith("---\ntitle: t\ncustom_extra: v\n---\n"))

        inserted_lf = insert_header("x = 1\n", "a.py", {"title": "t"})
        self.assertNotIn("\r", inserted_lf)
        inserted_crlf = insert_header("\ufeff#!/usr/bin/env python3\r\nx = 1\r\n", "a.py", {"title": "t"})
        self.assertTrue(inserted_crlf.startswith("\ufeff#!/usr/bin/env python3\r\n# ---\r\n"))

        with self.assertRaises(EncodingCorruptionError):
            insert_header_bytes(b"a\x00b", "a.py", {"title": "t"})
        self.assertEqual(insert_header_bytes(b"", "a.py", {"title": "t"}), b"# ---\n# title: t\n# ---\n")
        self.assertEqual(
            insert_header_bytes(b"#!/usr/bin/env python3", "a.py", {"title": "t"}),
            b"#!/usr/bin/env python3\n# ---\n# title: t\n# ---\n",
        )
        self.assertEqual(
            insert_header_bytes(b"#!/usr/bin/env python3\nx = 1\n", "a.py", {"title": "t"}),
            b"#!/usr/bin/env python3\n# ---\n# title: t\n# ---\nx = 1\n",
        )
        self.assertEqual(
            insert_header_bytes(b"#!/usr/bin/env python3\rx = 1\r", "a.py", {"title": "t"}),
            b"#!/usr/bin/env python3\r# ---\r# title: t\r# ---\rx = 1\r",
        )
        self.assertEqual(insert_header_bytes(b"x = 1\n", "a.py", {"title": "t"}), b"# ---\n# title: t\n# ---\nx = 1\n")

    def test_body_extraction_and_replace_header_field_bytes_edges(self) -> None:
        doc_a = "#!/usr/bin/env python3\n" + make_py_doc({**BASE_FIELDS, "title": "one"}, body="x = 1\n")
        doc_b = "#!/usr/bin/env python3\n" + make_py_doc({**BASE_FIELDS, "title": "two"}, body="x = 1\n")
        self.assertFalse(is_body_unchanged(None, doc_a, "a.py"))
        self.assertTrue(is_body_unchanged(doc_a, doc_b, "a.py"))
        self.assertEqual(extract_body_without_header(doc_a, "a.py"), "#!/usr/bin/env python3\n" + make_py_doc(BASE_FIELDS, body="x = 1\n").split("# ---\n", 2)[2])
        self.assertEqual(extract_body_without_header("no header\n", "a.py"), "no header\n")
        self.assertTrue(extract_body_without_header("\ufeff" + doc_a, "a.py").startswith("\ufeff"))

        dup_multiline = (
            "\ufeff# ---\n# description: >-\n#   keep desc\n"
            "# authors:  # keep note\n#   - first\n# authors: [second]\n# ---\nbody\n"
        )
        replaced = replace_header_field(dup_multiline, "a.py", "authors", ["A, B", "C"])
        self.assertTrue(replaced.startswith("\ufeff# ---\n"))
        self.assertIn("#   keep desc\n", replaced)
        self.assertIn("# authors:  # keep note\n#   - A, B\n#   - C\n", replaced)
        self.assertNotIn("first", replaced)
        self.assertNotIn("second", replaced)

        inserted_lf_field = replace_header_field("# ---\n# title: old\n# ---\nbody\n", "a.py", "task", "T1")
        self.assertEqual(inserted_lf_field, "# ---\n# title: old\n# task: T1\n# ---\nbody\n")
        self.assertEqual(replace_header_field("# ---\r\n# ---", "a.py", "title", "a"), "# ---\r\n# title: a\r\n# ---")
        self.assertEqual(replace_header_field("plain\n", "a.py", "title", "x"), "plain\n")

        self.assertEqual(replace_header_field_bytes(b"plain\n", "a.py", "title", "x"), b"plain\n")
        patched_shebang = replace_header_field_bytes(
            b"\xef\xbb\xbf#!/usr/bin/env python3\n# ---\n# title: old\n# ---\nraw\xff\n",
            "a.py",
            "title",
            "new",
        )
        self.assertEqual(patched_shebang, b"\xef\xbb\xbf#!/usr/bin/env python3\n# ---\n# title: new\n# ---\nraw\xff\n")
        patched_cr = replace_header_field_bytes(b"# ---\r# title: old\r# ---\rbody\r", "a.py", "title", "new")
        self.assertEqual(patched_cr, b"# ---\r# title: new\r# ---\rbody\r")
        with self.assertRaises(EncodingCorruptionError):
            replace_header_field_bytes(b"# ---\n# title: x\x00\n# ---\n", "a.py", "title", "y")

    def test_codec_inline_list_crlf_eof_header_wrap_and_ascii_line_breaks(self) -> None:
        self.assertEqual(render_field_lines("authors", ["alice", "bob"]), ["authors: [alice, bob]"])
        self.assertEqual(render_field_lines("title", "hello, world"), ["title: hello, world"])

        crlf_no_trailing_newline = insert_header_bytes(
            b"#!/usr/bin/env python3\r\n# -*- coding: utf-8 -*-",
            "a.py",
            {"title": "t"},
        )
        self.assertEqual(
            crlf_no_trailing_newline,
            b"#!/usr/bin/env python3\r\n# -*- coding: utf-8 -*-\r\n# ---\r\n# title: t\r\n# ---\r\n",
        )
        self.assertNotIn(b"\n", crlf_no_trailing_newline.replace(b"\r\n", b""))

        lf_header_cr_eof_body = "# ---\n# title: old\n# ---\nbody\r"
        patched_mixed = replace_header_field(lf_header_cr_eof_body, "a.py", "task", "T1")
        self.assertEqual(patched_mixed, "# ---\n# title: old\n# task: T1\n# ---\nbody\r")

        for separator in ("\x1c", "\x1d", "\x1e", "\x0b", "\x0c", "\x85", "\u2028", "\u2029"):
            rendered = render_scalar(f"a{separator}b")
            self.assertEqual(len(rendered.splitlines()), 1, repr(separator))
            self.assertEqual(rendered, "a b")


class TestRound4WorkspaceMutationKillers(unittest.TestCase):
    """결함 #6: workspace.py 글롭(*, ?), 프루닝 증명, _normalize_lexical_path 및 설정/탐색 변이 사살."""

    def test_glob_star_question_mark_collapsing_and_subtree_pruning(self) -> None:
        self.assertEqual(str(GlobTokenKind.STAR), "STAR")
        star_matcher = compile_glob_pattern("src/*.py")
        self.assertTrue(star_matcher.match("src/a.py"))
        self.assertFalse(star_matcher.match("src/a/b.py"))

        qmark_matcher = compile_glob_pattern("src/?.py")
        self.assertTrue(qmark_matcher.match("src/a.py"))
        self.assertFalse(qmark_matcher.match("src//.py"))
        self.assertFalse(qmark_matcher.match("src/ab.py"))
        self.assertFalse(qmark_matcher.match("src/.py"))

        self.assertTrue(compile_glob_pattern("**/**/**/a.py").match("a.py"))
        self.assertTrue(compile_glob_pattern("**/**/**/a.py").match("x/y/a.py"))
        self.assertFalse(compile_glob_pattern("**/**/**/a.py").match("xa.py"))
        self.assertTrue(compile_glob_pattern("src/**/***.py").match("src/deep/file.py"))
        self.assertTrue(compile_glob_pattern("src/***/file.py").match("src/a/file.py"))
        self.assertTrue(compile_glob_pattern("a**b").match("ab"))
        self.assertTrue(compile_glob_pattern("a**b").match("axxxb"))
        self.assertFalse(compile_glob_pattern("a**b").match("axxxc"))
        self.assertFalse(compile_glob_pattern("src/**").match("other/a.py"))
        self.assertTrue(compile_glob_pattern("a/**/").match("a/"))
        self.assertTrue(compile_glob_pattern("a/**/").match("a/b/"))
        self.assertTrue(compile_glob_pattern("a/**/b").match("a/b"))
        self.assertFalse(compile_glob_pattern("a*").match("a/b"))
        self.assertFalse(compile_glob_pattern("*").match("/"))
        self.assertTrue(compile_glob_pattern("?").match("a"))
        self.assertFalse(compile_glob_pattern("?").match("/"))
        self.assertTrue(compile_glob_pattern("a?").match("ab"))
        self.assertTrue(compile_glob_pattern("?a").match("ba"))
        self.assertTrue(compile_glob_pattern("a*b").match("ab"))
        self.assertFalse(compile_glob_pattern("a*b").match("a/b"))
        self.assertTrue(compile_glob_pattern("x/**/**").match("x/a/b"))
        self.assertFalse(compile_glob_pattern("x/**/**").match("y/a"))

        gen_matcher = compile_glob_pattern("src/gen/**")
        self.assertTrue(gen_matcher.matches_directory_subtree("src/gen"))
        self.assertFalse(gen_matcher.matches_directory_subtree("other"))
        self.assertFalse(gen_matcher.matches_directory_subtree("src/other"))
        self.assertFalse(gen_matcher.matches_directory_subtree(""))
        self.assertTrue(compile_glob_pattern("/**").matches_directory_subtree("any"))
        self.assertTrue(compile_glob_pattern("**").matches_directory_subtree("any"))
        self.assertTrue(compile_glob_pattern("**/").matches_directory_subtree("any"))
        self.assertFalse(compile_glob_pattern("src/x**").matches_directory_subtree("src"))
        self.assertFalse(compile_glob_pattern("a/b").matches_directory_subtree("a"))
        self.assertFalse(compile_glob_pattern("a").matches_directory_subtree("a"))
        self.assertFalse(compile_glob_pattern("").matches_directory_subtree("src"))

    def test_lexical_path_normalization_relative_display_and_pruning_spy(self) -> None:
        abs_workspace = WorkspaceConfig(
            cwd=Path("/repo/sub"),
            root=Path("/repo"),
            include=("**",),
            exclude=("**/node_modules/**", ".git/**"),
        )
        self.assertEqual(abs_workspace.to_repo_relative_posix(Path("a.py")), "sub/a.py")
        self.assertEqual(abs_workspace.to_repo_relative_posix(Path("./nested/../a.py")), "sub/a.py")
        self.assertEqual(abs_workspace.to_repo_relative_posix(Path("../top.py")), "top.py")
        self.assertIsNone(abs_workspace.to_repo_relative_posix(Path("../../outside.py")))
        self.assertEqual(abs_workspace.to_repo_relative_posix(Path("/../../repo/x.py")), "x.py")
        self.assertEqual(abs_workspace.to_display_path("sub/a.py"), "a.py")
        self.assertEqual(abs_workspace.to_display_path("top.py"), "../top.py")
        self.assertEqual(abs_workspace.to_display_path("sub"), ".")

        rel_workspace = WorkspaceConfig(cwd=Path("repo/sub"), root=Path("repo"), include=("**",), exclude=())
        self.assertEqual(rel_workspace.to_repo_relative_posix(Path("../a.py")), "a.py")
        self.assertIsNone(rel_workspace.to_repo_relative_posix(Path("../../escape.py")))
        self.assertIsNone(rel_workspace.to_repo_relative_posix(Path("../../../deep_escape.py")))
        self.assertEqual(WorkspaceConfig(cwd=Path("."), root=Path(".")).to_repo_relative_posix(Path(".")), ".")

        self.assertFalse(abs_workspace.is_target_selected(None))
        self.assertFalse(abs_workspace.is_target_selected("data.json"))
        narrow_workspace = WorkspaceConfig(cwd=Path("/repo"), root=Path("/repo"), include=("src/**",), exclude=())
        self.assertFalse(narrow_workspace.is_target_selected("other/a.py"))
        self.assertFalse(abs_workspace.is_directory_pruned(""))
        self.assertTrue(abs_workspace.is_directory_pruned("node_modules"))
        self.assertFalse(abs_workspace.is_directory_pruned("src"))

        descended_dirs: list[Path] = []
        pruned_dirs: list[Path] = []

        class SpyFileSystem(InMemoryFileSystem):
            def walk_directory(self, start_directory, should_descend):
                def tracked(child_dir: Path) -> bool:
                    allowed = should_descend(child_dir)
                    (descended_dirs if allowed else pruned_dirs).append(child_dir)
                    return allowed

                return super().walk_directory(start_directory, tracked)

        spy_filesystem = SpyFileSystem(
            files={
                Path("/repo/src/ok.py"): b"x = 1\n",
                Path("/repo/node_modules/skip.py"): b"x = 2\n",
            }
        )
        root_workspace = WorkspaceConfig(
            cwd=Path("/repo"),
            root=Path("/repo"),
            include=("**",),
            exclude=("**/node_modules/**",),
        )
        outcome = discover_target_paths(["."], root_workspace, spy_filesystem)
        self.assertEqual([item.repo_relative_path for item in outcome.target_paths], ["src/ok.py"])
        self.assertIn(Path("/repo/src"), descended_dirs)
        self.assertIn(Path("/repo/node_modules"), pruned_dirs)

    def test_config_validation_and_license_notices_dirs(self) -> None:
        with self.assertRaises(ConfigError):
            WorkspaceConfig(cwd=Path("/r"), root=Path("/r"), include=(123,))  # type: ignore[arg-type]
        regex_workspace = WorkspaceConfig(cwd=Path("/r"), root=Path("/r"), include=(re.compile(r".*\.py$"),), exclude=())
        self.assertTrue(regex_workspace.is_target_selected("a.py"))

        for bad_payload in (
            b"[]",
            b'{"unknown": []}',
            b'{"include": "not-list"}',
            b'{"include": [123]}',
            b'{"include": ["bad\\ud800"]}',
            b"{invalid json",
            b"\xff\xfe",
        ):
            with self.subTest(bad_payload=bad_payload):
                filesystem = InMemoryFileSystem(files={Path("/r/.source-header.json"): bad_payload})
                with self.assertRaises(ConfigError):
                    load_config_file(Path("/r"), filesystem)

        dir_config_fs = InMemoryFileSystem(dirs={Path("/r/.source-header.json")})
        with self.assertRaises(ConfigError):
            load_config_file(Path("/r"), dir_config_fs)
        broken_config_fs = InMemoryFileSystem(symlinks={Path("/r/.source-header.json"): Path("/r/nope")})
        with self.assertRaises(ConfigError):
            load_config_file(Path("/r"), broken_config_fs)
        empty_fs = InMemoryFileSystem(dirs={Path("/r")})
        self.assertEqual(load_config_file(Path("/r"), empty_fs), {})
        self.assertIsNone(detect_repo_license(Path("/r"), empty_fs))
        self.assertEqual(read_third_party_notices(Path("/r"), empty_fs), "")
        valid_config_fs = InMemoryFileSystem(
            files={
                Path("/r/.source-header.json"): b'\xef\xbb\xbf{"include": ["src/**"]}\n',
                Path("/r/THIRD_PARTY_NOTICES.md"): b"notice-entry\n",
            }
        )
        self.assertEqual(load_config_file(Path("/r"), valid_config_fs), {"include": ["src/**"]})
        self.assertEqual(read_third_party_notices(Path("/r"), valid_config_fs), "notice-entry\n")
        loaded_workspace = WorkspaceConfig.from_ports(
            Path("/r"), InMemoryVcs(Path("/r"), filesystem=valid_config_fs), valid_config_fs
        )
        self.assertEqual(loaded_workspace.root, Path("/r"))
        broken_notices_fs = InMemoryFileSystem(symlinks={Path("/r/THIRD_PARTY_NOTICES.md"): Path("/r/missing")})
        with self.assertRaises(FileSystemError):
            read_third_party_notices(Path("/r"), broken_notices_fs)

        dir_license_fs = InMemoryFileSystem(
            files={Path("/r/COPYING"): b"Permission is hereby granted, free of charge\n"},
            dirs={Path("/r/LICENSE"), Path("/r/THIRD_PARTY_NOTICES.md")},
        )
        self.assertEqual(detect_repo_license(Path("/r"), dir_license_fs), "MIT")
        self.assertEqual(read_third_party_notices(Path("/r"), dir_license_fs), "")

    def test_round5_workspace_security_bounds_duplicate_keys_and_write_targets(self) -> None:
        dup_fs = InMemoryFileSystem(files={Path("/r/.source-header.json"): b'{"exclude": ["a/**"], "exclude": []}'})
        with self.assertRaises(ConfigError):
            load_config_file(Path("/r"), dup_fs)

        exact_config = b"{" + b" " * (CONFIG_MAX_BYTES - 2) + b"}"
        self.assertEqual(load_config_file(Path("/r"), InMemoryFileSystem(files={Path("/r/.source-header.json"): exact_config})), {})
        oversized_config = b"{" + b" " * (CONFIG_MAX_BYTES - 1) + b"}"
        with self.assertRaises(ConfigError):
            load_config_file(Path("/r"), InMemoryFileSystem(files={Path("/r/.source-header.json"): oversized_config}))

        with mock.patch("json.loads", side_effect=RecursionError("deep")), self.assertRaises(ConfigError):
            load_config_file(Path("/r"), InMemoryFileSystem(files={Path("/r/.source-header.json"): b"{}"}))

        sym_fs = InMemoryFileSystem(
            files={Path("/outside/secret.txt"): b"SPDX-License-Identifier: MIT\n"},
            symlinks={
                Path("/r/.source-header.json"): Path("/outside/secret.txt"),
                Path("/r/LICENSE"): Path("/outside/secret.txt"),
                Path("/r/THIRD_PARTY_NOTICES.md"): Path("/outside/secret.txt"),
            },
        )
        with self.assertRaises(ConfigError):
            load_config_file(Path("/r"), sym_fs)
        with self.assertRaises(FileSystemError):
            detect_repo_license(Path("/r"), sym_fs)
        with self.assertRaises(FileSystemError):
            read_third_party_notices(Path("/r"), sym_fs)

        class SpecialMetaFs(InMemoryFileSystem):
            def is_regular_file(self, path: Path) -> bool:
                return False

        special_fs = SpecialMetaFs(files={Path("/r/LICENSE"): b"MIT", Path("/r/THIRD_PARTY_NOTICES.md"): b"n"})
        with self.assertRaises(FileSystemError):
            detect_repo_license(Path("/r"), special_fs)
        with self.assertRaises(FileSystemError):
            read_third_party_notices(Path("/r"), special_fs)

        exact_notice = b"a" * NOTICES_MAX_BYTES
        self.assertEqual(len(read_third_party_notices(Path("/r"), InMemoryFileSystem(files={Path("/r/THIRD_PARTY_NOTICES.md"): exact_notice}))), NOTICES_MAX_BYTES)
        with self.assertRaises(FileSystemError):
            read_third_party_notices(Path("/r"), InMemoryFileSystem(files={Path("/r/THIRD_PARTY_NOTICES.md"): exact_notice + b"x"}))

        target_fs = InMemoryFileSystem(
            files={Path("/r/real.py"): b"x = 1\n"},
            dirs={Path("/r/pkg"), Path("/outside")},
            symlinks={Path("/r/esc"): Path("/outside"), Path("/r/link.py"): Path("/r/real.py")},
        )
        workspace = WorkspaceConfig(cwd=Path("/r"), root=Path("/r"), include=("**",), exclude=())
        nul_and_sym = discover_target_paths(["a\x00b.py", "link.py"], workspace, target_fs)
        self.assertEqual(len(nul_and_sym.errors), 2)
        self.assertTrue(any("NUL" in err for err in nul_and_sym.errors))
        self.assertTrue(any("symbolic links" in err for err in nul_and_sym.errors))

        for bad_target in ("", "a\x00b.py", "a\ud800b.py", "../out.py", "/outside/x.py", ".", ".git/hooks/a.sh", "esc/a.py"):
            validated = validate_repo_write_target(bad_target, workspace, target_fs)
            self.assertIsNone(validated.target_path, bad_target)
            self.assertIsNotNone(validated.error_message, bad_target)
        ok_target = validate_repo_write_target("pkg/new.py", workspace, target_fs)
        self.assertEqual((ok_target.target_path, ok_target.repo_relative_path), (Path("/r/pkg/new.py"), "pkg/new.py"))

    def test_discover_target_paths_edges_and_nfc_dedup(self) -> None:
        nfd_name = unicodedata.normalize("NFD", "한글.py")
        nfc_name = unicodedata.normalize("NFC", "한글.py")
        discover_fs = InMemoryFileSystem(
            files={
                Path(f"/r/{nfc_name}"): b"x = 1\n",
                Path(f"/r/{nfd_name}"): b"x = 1\n",
                Path("/r/data.json"): b"{}",
                Path("/outside/ext.py"): b"x = 1\n",
            },
            dirs={Path("/outside")},
        )
        workspace = WorkspaceConfig(cwd=Path("/r"), root=Path("/r"), include=("**",), exclude=())
        walk_outcome = discover_target_paths(["."], workspace, discover_fs)
        self.assertEqual(walk_outcome.warnings, [])
        result = discover_target_paths(
            ["bad\ud800.py", "missing.py", "data.json", "/outside/ext.py", "/outside", nfc_name, nfd_name],
            workspace,
            discover_fs,
        )
        self.assertEqual(len(result.target_paths), 1)
        self.assertEqual(len(result.warnings), 1)
        self.assertEqual(len(result.errors), 4)
        self.assertTrue(any("invalid unicode surrogate" in error_text for error_text in result.errors))
        self.assertIn("missing.py: no such file or directory", result.errors)
        self.assertIn("/outside/ext.py: path is outside repository root", result.errors)
        self.assertIn("/outside: path is outside repository root", result.errors)

        class EmptyErrorProbeFs(InMemoryFileSystem):
            def probe_path(self, path: Path, raw_label: str) -> PathProbe:
                _ = (path, raw_label)
                return PathProbe(kind=PathKind.ERROR, error_message=None)

        fallback_result = discover_target_paths(["weird.py"], workspace, EmptyErrorProbeFs())
        self.assertEqual(fallback_result.errors, ["weird.py: invalid path"])

    def test_glob_linear_triangulation_lexical_normalize_and_forced_git_exclude(self) -> None:
        self.assertFalse(compile_glob_pattern("src/*.py").match("src/a.txt"))
        self.assertFalse(compile_glob_pattern("a*b").match("axc"))
        self.assertFalse(compile_glob_pattern("src/**/**").match("srcX/a"))
        self.assertFalse(compile_glob_pattern("a**a").match("a"))
        self.assertTrue(compile_glob_pattern("**/a.py").match("/a.py"))
        self.assertTrue(compile_glob_pattern("a*").match("a"))
        self.assertFalse(compile_glob_pattern("**?a").match("a"))
        self.assertFalse(compile_glob_pattern("**aa").match("a"))
        self.assertTrue(compile_glob_pattern("").match(""))

        self.assertEqual(_normalize_lexical_path(Path("../a/../b"), Path(".")), Path("../b"))

        empty_exclude_fs = InMemoryFileSystem(
            files={Path("/r/.source-header.json"): b'{"exclude": []}\n'}
        )
        loaded_workspace = WorkspaceConfig.from_ports(
            Path("/r"), InMemoryVcs(Path("/r"), filesystem=empty_exclude_fs), empty_exclude_fs
        )
        self.assertFalse(loaded_workspace.is_target_selected(".git/hooks/a.sh"))
        self.assertFalse(loaded_workspace.is_target_selected("sub/.git/hooks/a.sh"))
        self.assertTrue(loaded_workspace.is_target_selected("src/a.sh"))


if __name__ == "__main__":
    unittest.main()
