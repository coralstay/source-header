# ---
# title: test_round5_security_regressions
# description: Round 5 보안·신뢰성 결함 10종(CWE-59/200/1333/22/88/636/436/20/674/367/117/150, RFC 8259) 종단·단위 회귀 스위트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 5 독립 검증에서 보고된 심링크 탈출(CWE-59/200), O(N^3)/O(N^2) ReDoS(CWE-1333),
#   new 경로 순회·.git/hooks 쓰기(CWE-22), Git 인덱스 스테이지 충돌(CWE-88), 타입 변경 T 게이트 우회(CWE-636),
#   프론트매터 `# --- # comment` 구분자 밀수(CWE-436), 4301자리 표식/깊은 중첩 JSON 크래시(CWE-20/674),
#   저장소 내 심링크 오염·조상 심링크 덮어쓰기/TOCTOU(CWE-367), RFC 8259 중복 키·*.bak 격리 누락,
#   ANSI/OSC 터미널 이스케이프 주입·NUL 경로 크래시(CWE-117/150/20)를 실증 회귀 테스트로 영구 고정한다.
#   참고 표준·도서: MITRE CWE-20/22/59/88/94/117/150/200/367/436/636/674/755/1333, OWASP ASVS v5.0 V5.2/V5.3,
#   NIST SP 800-218 SSDF PW.7/PW.8, RFC 8259 §4/§9, POSIX.1-2024 open(2), git-diff(1), gitrevisions(7),
#   Andrew Hunt · David Thomas(실용주의 프로그래머), Tom Long(굳코드 배드코드), Martin Kleppmann(DDIA).
# [동작] 준비: IsolatedGitTestCase 격리 저장소 및 외부 시크릿·타깃 디렉터리 →
#   실행: 결함 #1~#10의 공격 시나리오를 CLI 및 어댑터·도메인 경계에서 재현 →
#   단언: Fail-Closed 종료 코드, O(N) 실행 시간(<50ms), 비밀·ANSI 무유출, 0 트레이스백, 외부 쓰기 0건.
# [확인] python3 -B -m unittest, pytest, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] 시스템 Python 3.9(`/usr/bin/python3`) 재귀 JSON 하위 검사는 해당 바이너리가 존재할 때만 추가로 실행한다.
"""Round 5 보안·신뢰성 결함 10종 영구 회귀 방지 테스트 스위트."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from source_header_core.adapters import GitGateway, LocalFileSystem
from source_header_core.codec import extract_header, find_unclosed_header_line
from source_header_core.model import (
    CONFIG_MAX_BYTES,
    DEFAULT_EXCLUDE,
    DEFAULT_INCLUDE,
    ENCODING_RE,
    NOTICES_MAX_BYTES,
    ConfigError,
    FileSystemError,
    sha256_bytes,
)
from source_header_core.ports import PathKind
from source_header_core.spdx import detect_license_from_head
from source_header_core.workspace import (
    WorkspaceConfig,
    load_config_file,
    read_third_party_notices,
)
from tests_support import (
    BASE_FIELDS,
    FOUR_SECTIONS,
    IsolatedGitTestCase,
    load_facade_module,
    make_py_doc,
    run_cli_text,
)

facade = load_facade_module("source_header_round5_sec")


class TestRound5SecurityRegressions(IsolatedGitTestCase):
    """Round 5 독립 검증 보고 결함 10종 종단·경계 회귀 스위트."""

    def test_r5_d1_symlink_escape_blocked_in_notices_config_and_license(self) -> None:
        self.init_git()
        outside_holder = tempfile.TemporaryDirectory()
        self.addCleanup(outside_holder.cleanup)
        outside_dir = Path(outside_holder.name).resolve()

        secret_file = outside_dir / "external_secret.txt"
        secret_file.write_text("AWS_SECRET_ACCESS_KEY=SuperSecret999\n", encoding="utf-8")
        creds_file = outside_dir / "external_creds.json"
        creds_file.write_text('{"aws_secret_access_key":"x","db_root_password":"y"}\n', encoding="utf-8")
        disable_file = outside_dir / "external_disable.json"
        disable_file.write_text('{"include": []}\n', encoding="utf-8")
        license_file = outside_dir / "external_lic.txt"
        license_file.write_text("SPDX-License-Identifier: MIT\n", encoding="utf-8")

        self.write_bytes(
            "hit.py",
            make_py_doc({**BASE_FIELDS, "upstream": "AWS_SECRET_ACCESS_KEY=SuperSecret999"}).encode("utf-8"),
        )
        notices_link = self.temp_dir / "THIRD_PARTY_NOTICES.md"
        notices_link.symlink_to(secret_file)
        notices_result = run_cli_text(["lint", "hit.py"], self.temp_dir, env=self.env)
        self.assertEqual(notices_result.returncode, 2)
        self.assertNotIn("SuperSecret999", notices_result.stdout + notices_result.stderr)
        notices_link.unlink()

        config_link = self.temp_dir / ".source-header.json"
        config_link.symlink_to(creds_file)
        creds_result = run_cli_text(["lint", "."], self.temp_dir, env=self.env)
        self.assertEqual(creds_result.returncode, 2)
        self.assertNotIn("aws_secret_access_key", creds_result.stderr)
        self.assertNotIn("db_root_password", creds_result.stderr)
        config_link.unlink()

        self.write_bytes("broken.py", b"print('no header')\n")
        config_link.symlink_to(disable_file)
        disable_result = run_cli_text(["lint", "."], self.temp_dir, env=self.env)
        self.assertEqual(disable_result.returncode, 2)
        config_link.unlink()

        license_link = self.temp_dir / "LICENSE"
        license_link.symlink_to(license_file)
        license_result = run_cli_text(["lint", "hit.py"], self.temp_dir, env=self.env)
        self.assertEqual(license_result.returncode, 2)
        self.assertNotIn("(L2)", license_result.stdout)
        license_link.unlink()

        self.write_bytes(".source-header.json", b"{" + b" " * (CONFIG_MAX_BYTES + 16) + b"}")
        with self.assertRaises(ConfigError):
            load_config_file(self.temp_dir, LocalFileSystem())
        (self.temp_dir / ".source-header.json").unlink()

        self.write_bytes("THIRD_PARTY_NOTICES.md", b"x" * (NOTICES_MAX_BYTES + 16))
        with self.assertRaises(FileSystemError):
            read_third_party_notices(self.temp_dir, LocalFileSystem())

    def test_r5_d2_redos_linear_time_on_50kb_adversarial_inputs(self) -> None:
        adversarial_spdx = "SPDX-License-Identifier: a" + (" " * 50_000) + "!"
        adversarial_repeated = ("SPDX-License-Identifier: " * 2_000) + "!"
        adversarial_encoding = "# coding:utf-8" + (" " * 50_000) + "!"

        for label, probe in (
            ("detect_license_from_head", lambda: detect_license_from_head(adversarial_spdx)),
            ("SPDX_LINE_RE_spaces", lambda: facade.SPDX_LINE_RE.search(adversarial_spdx)),
            ("SPDX_LINE_RE_repeat", lambda: facade.SPDX_LINE_RE.search(adversarial_repeated)),
            ("ENCODING_RE_spaces", lambda: ENCODING_RE.match(adversarial_encoding)),
        ):
            started = time.process_time()
            probe()
            elapsed = time.process_time() - started
            self.assertLess(elapsed, 0.05, f"{label} took {elapsed:.4f}s CPU on 50KB input")

        self.write_bytes("LICENSE", ("SPDX-License-Identifier: a" + (" " * 15_000) + "!\n").encode("utf-8"))
        self.write_bytes("ok.py", make_py_doc(BASE_FIELDS).encode("utf-8"))
        evil_c = (
            facade.render_header(BASE_FIELDS, "//")
            + FOUR_SECTIONS.replace("# ", "// ")
            + "/*\n * SPDX-License-Identifier: a"
            + (" " * 50_000)
            + "!\n */\nint main(void) { return 0; }\n"
        )
        self.write_bytes("evil.c", evil_c.encode("utf-8"))

        cli_result = run_cli_text(["lint", "ok.py", "evil.c"], self.temp_dir, env=self.env, timeout=5)
        self.assertEqual(cli_result.returncode, 1)
        self.assertIn("(L1)", cli_result.stdout)

    def test_r5_d3_new_rejects_traversal_absolute_symlink_ancestor_and_dot_git(self) -> None:
        self.init_git()
        outside_holder = tempfile.TemporaryDirectory()
        self.addCleanup(outside_holder.cleanup)
        outside_dir = Path(outside_holder.name).resolve()

        escape_link = self.temp_dir / "escape_dir"
        escape_link.symlink_to(outside_dir)

        blocked_targets = (
            "../created_outside/pwned.py",
            str(outside_dir / "abs_pwned.py"),
            "escape_dir/sym_pwned.py",
            ".git/hooks/injected.sh",
            "nested/.git/hooks/injected.sh",
        )
        for bad_target in blocked_targets:
            with self.subTest(bad_target=bad_target):
                result = run_cli_text(
                    ["new", bad_target, "--title", "evil", "--license", "MIT"],
                    self.temp_dir,
                    env=self.env,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

        self.assertFalse((self.temp_dir.parent / "created_outside").exists())
        self.assertFalse((outside_dir / "abs_pwned.py").exists())
        self.assertFalse((outside_dir / "sym_pwned.py").exists())
        self.assertFalse((self.temp_dir / ".git/hooks/injected.sh").exists())

        legit = run_cli_text(["new", "pkg/legit.py", "--title", "ok", "--license", "MIT"], self.temp_dir, env=self.env)
        self.assertEqual(legit.returncode, 0, legit.stderr)
        self.assertTrue((self.temp_dir / "pkg/legit.py").is_file())

    def test_r5_d4_git_index_stage_zero_prevents_colon_filename_bypass(self) -> None:
        self.init_git()
        valid_doc = make_py_doc({**BASE_FIELDS, "updated_date": facade.today()}).encode("utf-8")
        self.write_bytes("good.py", valid_doc)
        self.git("add", "good.py")
        self.git("commit", "-q", "-m", "base")

        self.write_bytes("0:good.py", b"print('NO HEADER AT ALL')\n")
        self.git("add", "0:good.py")
        bypass_check = run_cli_text(["lint", "--staged"], self.temp_dir, env=self.env)
        self.assertEqual(bypass_check.returncode, 1)
        self.assertIn("0:good.py", bypass_check.stdout)
        self.assertIn("(H001)", bypass_check.stdout)

        self.git("reset", "-q", "HEAD", "--", "0:good.py")
        (self.temp_dir / "0:good.py").unlink()

        for weird_name in ("1:valid.py", ":leading.py"):
            self.write_bytes(weird_name, valid_doc)
            self.git("add", "--", f"./{weird_name}")
        valid_check = run_cli_text(["lint", "--staged"], self.temp_dir, env=self.env)
        self.assertEqual((valid_check.returncode, valid_check.stdout, valid_check.stderr), (0, "", ""))

        gateway = GitGateway()
        self.assertEqual(gateway.read_index_bytes(self.temp_dir, "1:valid.py").stdout_bytes, valid_doc)
        self.assertEqual(gateway.read_index_bytes(self.temp_dir, ":leading.py").stdout_bytes, valid_doc)

    def test_r5_d5_git_typechange_symlink_to_regular_file_enforced(self) -> None:
        self.init_git()
        self.write_bytes(".source-header.json", b"{}\n")
        self.write_bytes("target.txt", b"placeholder\n")
        (self.temp_dir / "bypass.py").symlink_to("target.txt")
        self.git("add", ".source-header.json", "target.txt", "bypass.py")
        self.git("commit", "-q", "-m", "commit symlink")

        (self.temp_dir / "bypass.py").unlink()
        self.write_bytes("bypass.py", b"print('bypassed without header')\n")
        self.git("add", "bypass.py")

        for args in (["lint", "--staged"], ["hook", "pre-commit"], ["lint", "--since", "HEAD"]):
            with self.subTest(args=args):
                result = run_cli_text(args, self.temp_dir, env=self.env)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("bypass.py", result.stdout)
                self.assertIn("(H001)", result.stdout)

        stale_doc = make_py_doc({**BASE_FIELDS, "updated_date": "2026-01-01"}).encode("utf-8")
        self.write_bytes("bypass.py", stale_doc)
        self.git("add", "bypass.py")
        fix_result = run_cli_text(["fix", "--staged"], self.temp_dir, env=self.env)
        self.assertEqual(fix_result.returncode, 0, fix_result.stderr)
        self.assertIn("bypass.py: updated_date", fix_result.stdout)

        self.git("commit", "-q", "-m", "regular file")
        (self.temp_dir / "bypass.py").unlink()
        (self.temp_dir / "bypass.py").symlink_to("target.txt")
        self.git("add", "bypass.py")
        reverse_result = run_cli_text(["lint", "--staged"], self.temp_dir, env=self.env)
        self.assertEqual((reverse_result.returncode, reverse_result.stdout), (0, ""))

    def test_r5_d6_frontmatter_delimiter_comment_smuggling_blocked(self) -> None:
        smuggled = (
            "# ---\n"
            "# title: ok\n"
            "# description: ok\n"
            "# authors: [coralstay]\n"
            "# license: AGPL-3.0-only\n"
            "# status: draft\n"
            "# created_date: '2026-10-01'\n"
            "# updated_date: '2026-10-10'\n"
            "# --- # smuggled delimiter comment\n"
            "# SPDX-License-Identifier: GPL-3.0-only\n"
            "# upstream: https://unlisted.example.com/stolen\n"
            "# unknown_secret_field: leaked\n"
            "# ---\n"
            + FOUR_SECTIONS
            + "x = 1\n"
        )
        header = extract_header(smuggled, "smuggled.py")
        self.assertIsNotNone(header)
        assert header is not None
        self.assertEqual(header.end_line, 9)
        self.assertEqual(find_unclosed_header_line("# --- # open comment\n# title: x\n", "a.py"), 1)

        self.write_bytes("smuggled.py", smuggled.encode("utf-8"))
        result = run_cli_text(["lint", "--strict", "smuggled.py"], self.temp_dir, env=self.env)
        self.assertEqual(result.returncode, 1)
        self.assertIn("(L1)", result.stdout)
        self.assertIn("(Q001)", result.stdout)

    def test_r5_d7_huge_note_marker_digits_and_deep_nested_json_no_crash(self) -> None:
        huge = "9" * 5_000
        self.write_bytes("huge_py.py", make_py_doc(BASE_FIELDS, body=f"x = 1  # ---- {huge}\n").encode("utf-8"))
        sh_doc = (
            "#!/usr/bin/env bash\n"
            + facade.render_header(BASE_FIELDS, "#")
            + FOUR_SECTIONS
            + f"echo ok  # ---- {huge}\n"
        )
        self.write_bytes("huge_sh.sh", sh_doc.encode("utf-8"))
        notes_doc = make_py_doc(BASE_FIELDS, body=f"x = 1\n# ======== 노트 ========\n# {huge} huge note\n")
        self.write_bytes("huge_notes.py", notes_doc.encode("utf-8"))

        for filename in ("huge_py.py", "huge_sh.sh", "huge_notes.py"):
            with self.subTest(filename=filename):
                result = run_cli_text(["lint", "--strict", filename], self.temp_dir, env=self.env)
                self.assertEqual(result.returncode, 1)
                self.assertIn("(N001)", result.stdout)
                self.assertNotIn("Traceback", result.stderr)

        nested_json = ('{"include":' + ("[" * 2_500) + ("]" * 2_500) + "}").encode("utf-8")
        self.write_bytes(".source-header.json", nested_json)
        interpreters = [sys.executable]
        if Path("/usr/bin/python3").is_file():
            interpreters.append("/usr/bin/python3")
        for interpreter in interpreters:
            with self.subTest(interpreter=interpreter):
                result = run_cli_text(["lint", "."], self.temp_dir, env=self.env, python_exe=interpreter)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("RecursionError", result.stderr)

    def test_r5_d8_intra_repo_symlink_poisoning_and_fs_adapter_toctou_hardening(self) -> None:
        self.init_git()
        self.write_bytes("z_real.py", b"print('needs header')\n")
        (self.temp_dir / "a_link.py").symlink_to("z_real.py")

        init_result = run_cli_text(["init", "--license", "MIT", "."], self.temp_dir, env=self.env)
        self.assertEqual(init_result.returncode, 0, init_result.stderr)
        self.assertIn("# ---", (self.temp_dir / "z_real.py").read_text(encoding="utf-8"))
        self.assertTrue((self.temp_dir / "a_link.py").is_symlink())

        outside_holder = tempfile.TemporaryDirectory()
        self.addCleanup(outside_holder.cleanup)
        outside_write = Path(outside_holder.name).resolve()
        victim = outside_write / "victim.py"
        victim.write_bytes(b"ORIGINAL_OUTSIDE\n")
        (self.temp_dir / "sub_link").symlink_to(outside_write)

        filesystem = LocalFileSystem()
        with self.assertRaises(FileSystemError):
            filesystem.atomic_write_bytes(self.temp_dir / "sub_link" / "victim.py", b"OVERWRITTEN\n")
        self.assertEqual(victim.read_bytes(), b"ORIGINAL_OUTSIDE\n")

        real_file = self.write_bytes("same_hash_real.py", b"same = 1\n")
        swapped_link = self.temp_dir / "swapped_target.py"
        swapped_link.symlink_to(real_file)
        same_digest = sha256_bytes(b"same = 1\n")
        with self.assertRaises(FileSystemError):
            filesystem._verify_expected_hash(swapped_link, same_digest)
        with self.assertRaises(FileSystemError):
            filesystem.read_bytes(swapped_link)
        with self.assertRaises(FileSystemError):
            filesystem.read_head_bytes(swapped_link, 16)

        fifo_path = self.temp_dir / "toctou_fifo.py"
        os.mkfifo(fifo_path)
        with self.assertRaises(FileSystemError):
            filesystem.read_bytes(fifo_path)

    def test_r5_d9_duplicate_json_keys_rejected_and_bak_quarantined_by_default(self) -> None:
        self.write_bytes(".source-header.json", b'{"include": ["**"], "exclude": ["secret/**"], "exclude": []}\n')
        self.write_bytes("secret/a.py", b"print('no header')\n")
        dup_result = run_cli_text(["lint", "."], self.temp_dir, env=self.env)
        self.assertEqual(dup_result.returncode, 2)
        self.assertIn("duplicate JSON key", dup_result.stderr)

        workspace = WorkspaceConfig(
            cwd=Path("/repo"),
            root=Path("/repo"),
            include=tuple(DEFAULT_INCLUDE),
            exclude=tuple(DEFAULT_EXCLUDE),
        )
        self.assertFalse(workspace.is_target_selected("backup.bak/foo.py"))
        self.assertFalse(workspace.is_target_selected("dir/sub.bak/script.sh"))
        self.assertTrue(workspace.is_directory_pruned("backup.bak"))
        self.assertTrue(workspace.is_directory_pruned("dir/sub.bak"))
        self.assertTrue(workspace.is_target_selected("src/normal.py"))

    def test_r5_d10_terminal_escape_neutralization_and_nul_byte_rejection(self) -> None:
        ansi_license = make_py_doc({**BASE_FIELDS, "license": "\x1b]52;c;cHduZWQ=\x07"})
        ansi_task = make_py_doc({**BASE_FIELDS, "task": "TASK-\x1b[31mRED\x1b[0m"})
        self.write_bytes("ansi.py", ansi_license.encode("utf-8"))
        self.write_bytes("ansi2.py", ansi_task.encode("utf-8"))

        no_color_env = {**self.env, "NO_COLOR": "1"}
        lint_result = run_cli_text(["lint", "ansi.py"], self.temp_dir, env=no_color_env)
        self.assertEqual(lint_result.returncode, 1)
        self.assertNotIn("\x1b", lint_result.stdout + lint_result.stderr)
        self.assertNotIn("\x07", lint_result.stdout + lint_result.stderr)
        self.assertIn("\\x1b", lint_result.stdout)

        status_result = run_cli_text(["status", "ansi2.py"], self.temp_dir, env=no_color_env)
        self.assertEqual(status_result.returncode, 0)
        self.assertNotIn("\x1b", status_result.stdout + status_result.stderr)
        self.assertIn("\\x1b", status_result.stdout)

        filesystem = LocalFileSystem()
        nul_path = Path("a\x00b.py")
        self.assertEqual(filesystem.probe_path(nul_path, "a\x00b.py").kind, PathKind.ERROR)
        self.assertFalse(filesystem.is_regular_file(nul_path))
        self.assertFalse(filesystem.is_dir(nul_path))
        self.assertFalse(filesystem.exists(nul_path))
        self.assertFalse(filesystem.is_symlink(nul_path))

        with mock.patch.object(sys, "stderr", io.StringIO()) as err_stream, self.assertRaises(SystemExit) as exit_info:
            facade.main(["lint", "bad\x00path.py"])
        self.assertEqual(exit_info.exception.code, 2)
        self.assertIn("NUL", err_stream.getvalue())


if __name__ == "__main__":
    unittest.main()
