# ---
# title: test_pipe_io_contract
# description: source-header AE-01 · AE-09 파이프 전용 입출력(--format json/ndjson · --files-from -) 단위·변이·서브프로세스 파이프 테스트
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-17'
# ---
# [왜] source-header가 타 명령줄 도구와 표준 스트림 파이프로만 데이터를 교환할 수 있는지
#   (JSON/NDJSON 봉투 규격, --files-from - 파이프 입력, 경계 초과·NUL·서로게이트 차단)
#   결정론적 단위·서브프로세스·변이 테스트(>=85% 사살률)로 검증해야 한다.
# [동작] 준비: 단위 스트림·Finding/StatusRow 픽스처·실제 서브프로세스 파이프 →
#   실행: format_lint_json/format_status_json/format_status_ndjson/read_pipe_paths 및
#   lint/status --format json/ndjson · --json · --files-from - →
#   단언: schema_version=1 봉투, verdict 분기(PASS/WARN/FAIL), 오류 경계 및 종료 코드 일치.
# [확인] `python3 -B -m unittest test_pipe_io_contract.py test_architectural_fitness.py`,
#   `mut-audit.py`, `cli-audit --pipe-probe` 통과.
# [한계] 실제 원격 Git 푸시 동작은 포함하지 않으며 로컬 파일시스템과 표준 스트림 파이프를 검증한다.
"""AE-01/AE-09 pipe JSON/NDJSON I/O contract tests for source-header."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import unittest

from source_header_core.model import ConfigError, Finding, Severity, StatusRow
from source_header_core.pipe_io import (
    MAX_PIPE_STDIN_BYTES,
    PIPE_SCHEMA_VERSION,
    PIPE_TOOL_NAME,
    format_lint_json,
    format_status_json,
    format_status_ndjson,
    read_pipe_paths,
)
from tests_support import HERE, MODULE_PATH


class TestSourceHeaderPipeContract(unittest.TestCase):
    """Verify source-header JSON/NDJSON pipe output and --files-from - stdin pipe input."""

    def test_format_lint_json_verdicts_and_finding_serialization(self) -> None:
        self.assertEqual(PIPE_SCHEMA_VERSION, 1)
        self.assertEqual(PIPE_TOOL_NAME, "source-header")
        self.assertEqual(MAX_PIPE_STDIN_BYTES, 2 * 1024 * 1024)

        pass_payload = json.loads(format_lint_json((), strict=False, failed=False))
        self.assertEqual(pass_payload["schema_version"], 1)
        self.assertEqual(pass_payload["tool"], "source-header")
        self.assertEqual(pass_payload["command"], "lint")
        self.assertIs(pass_payload["strict"], False)
        self.assertEqual(pass_payload["verdict"], "PASS")
        self.assertEqual(pass_payload["summary"], {"total": 0, "errors": 0, "warnings": 0})
        self.assertEqual(pass_payload["items"], [])

        warning_finding = Finding("a.py", 12, Severity.WARNING, "W01", "warn msg")
        warn_payload = json.loads(format_lint_json((warning_finding,), strict=False, failed=False))
        self.assertEqual(warn_payload["verdict"], "WARN")
        self.assertEqual(warn_payload["summary"], {"total": 1, "errors": 0, "warnings": 1})
        self.assertEqual(
            warn_payload["items"],
            [{"path": "a.py", "line": 12, "level": "warning", "code": "W01", "message": "warn msg"}],
        )

        strict_fail_payload = json.loads(format_lint_json((warning_finding,), strict=True, failed=True))
        self.assertEqual(strict_fail_payload["verdict"], "FAIL")
        self.assertIs(strict_fail_payload["strict"], True)

        error_finding = Finding("b.py", 3, Severity.ERROR, "E01", "err msg")
        error_payload = json.loads(format_lint_json((error_finding,), strict=False, failed=False))
        self.assertEqual(error_payload["verdict"], "FAIL")
        self.assertEqual(error_payload["summary"], {"total": 1, "errors": 1, "warnings": 0})

    def test_format_status_json_and_ndjson_payloads(self) -> None:
        rows = (
            StatusRow("draft", "README.md", "TASK-1", "2026-12-17"),
            StatusRow("published", "a.py", "-", "2026-12-16"),
        )
        json_payload = json.loads(format_status_json(rows))
        self.assertEqual(json_payload["schema_version"], 1)
        self.assertEqual(json_payload["tool"], "source-header")
        self.assertEqual(json_payload["command"], "status")
        self.assertEqual(json_payload["verdict"], "PASS")
        self.assertEqual(json_payload["summary"], {"total": 2})
        self.assertEqual(
            json_payload["items"],
            [
                {"status": "draft", "path": "README.md", "task": "TASK-1", "updated_date": "2026-12-17"},
                {"status": "published", "path": "a.py", "task": "-", "updated_date": "2026-12-16"},
            ],
        )

        ndjson_lines = format_status_ndjson(rows).splitlines()
        self.assertEqual(len(ndjson_lines), 2)
        first_record = json.loads(ndjson_lines[0])
        self.assertEqual(first_record["schema_version"], 1)
        self.assertEqual(first_record["tool"], "source-header")
        self.assertEqual(first_record["command"], "status")
        self.assertEqual(first_record["verdict"], "PASS")
        self.assertEqual(first_record["path"], "README.md")
        self.assertEqual(format_status_ndjson(()), "")

    def test_read_pipe_paths_formats_dedup_and_boundaries(self) -> None:
        self.assertEqual(read_pipe_paths(io.StringIO("   \n\n")), ())

        envelope_text = json.dumps(
            {
                "schema_version": 1,
                "items": [
                    {"path": " README.md "},
                    {"relative_path": "a.py"},
                    {"rel_path": "b.py"},
                    {"file": "c.py"},
                    {"file_path": "d.py"},
                    {"path": "   "},
                    {"path": 123},
                    "ignored-non-dict",
                    {"path": "README.md"},
                ],
            }
        )
        self.assertEqual(
            read_pipe_paths(io.StringIO(envelope_text)),
            ("README.md", "a.py", "b.py", "c.py", "d.py"),
        )

        results_envelope = json.dumps({"results": [{"path": "x.py"}]})
        self.assertEqual(read_pipe_paths(io.StringIO(results_envelope)), ("x.py",))
        findings_envelope = json.dumps({"findings": [{"file_path": "y.py"}]})
        self.assertEqual(read_pipe_paths(io.StringIO(findings_envelope)), ("y.py",))

        single_object = json.dumps({"path": "solo.py"})
        self.assertEqual(read_pipe_paths(io.StringIO(single_object)), ("solo.py",))
        empty_object = json.dumps({"unrelated": "value"})
        self.assertEqual(read_pipe_paths(io.StringIO(empty_object)), ())

        mixed_lines = "\nplain.py\n{\"path\": \"ndjson.py\"}\n{\"unrelated\": 1}\nplain.py\n"
        self.assertEqual(read_pipe_paths(io.StringIO(mixed_lines)), ("plain.py", "ndjson.py"))

        with self.assertRaises(ConfigError):
            read_pipe_paths(io.StringIO("{\"broken\":\n"))
        with self.assertRaises(ConfigError):
            read_pipe_paths(io.StringIO("a\x00b"))
        with self.assertRaises(ConfigError):
            read_pipe_paths(io.StringIO("a\ud800b"))

        self.assertEqual(read_pipe_paths(io.StringIO("abcd"), max_bytes=4), ("abcd",))
        with self.assertRaises(ConfigError):
            read_pipe_paths(io.StringIO("abcde"), max_bytes=4)

    def test_cli_lint_and_status_json(self) -> None:
        lint_completed = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "lint", "--strict", "--json", "README.md"],
            cwd=str(HERE),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(lint_completed.returncode, 0, lint_completed.stderr)
        lint_envelope = json.loads(lint_completed.stdout)
        self.assertEqual(lint_envelope["schema_version"], 1)
        self.assertEqual(lint_envelope["tool"], "source-header")
        self.assertEqual(lint_envelope["command"], "lint")
        self.assertEqual(lint_envelope["verdict"], "PASS")
        self.assertEqual(lint_envelope["summary"]["errors"], 0)
        self.assertEqual(lint_envelope["items"], [])

        status_json_run = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "status", "--format", "json", "README.md"],
            cwd=str(HERE),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(status_json_run.returncode, 0, status_json_run.stderr)
        status_envelope = json.loads(status_json_run.stdout)
        self.assertEqual(status_envelope["command"], "status")
        self.assertEqual(status_envelope["summary"]["total"], 1)

    def test_cli_ndjson_and_files_from_pipe(self) -> None:
        status_json_run = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "status", "--format", "json", "README.md"],
            cwd=str(HERE),
            capture_output=True,
            text=True,
            check=False,
        )
        status_ndjson_run = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "status", "--format", "ndjson", "README.md"],
            cwd=str(HERE),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(status_ndjson_run.returncode, 0, status_ndjson_run.stderr)

        piped_lint = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "lint", "--strict", "--files-from", "-", "--format", "json"],
            cwd=str(HERE),
            input=status_ndjson_run.stdout,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(piped_lint.returncode, 0, piped_lint.stderr)
        self.assertEqual(json.loads(piped_lint.stdout)["verdict"], "PASS")

        piped_status = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "status", "--files-from", "-", "--json"],
            cwd=str(HERE),
            input=status_json_run.stdout,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(piped_status.returncode, 0, piped_status.stderr)
        self.assertEqual(json.loads(piped_status.stdout)["summary"]["total"], 1)

        bad_files_from = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "lint", "--files-from", "not-stdin"],
            cwd=str(HERE),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad_files_from.returncode, 2)

    def test_cli_empty_and_malformed_from_stdin(self) -> None:
        empty_lint_json = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "lint", "--from-stdin", "--json"],
            cwd=str(HERE),
            input="",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(empty_lint_json.returncode, 0, empty_lint_json.stderr)
        self.assertEqual(json.loads(empty_lint_json.stdout)["summary"]["total"], 0)

        empty_lint_text = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "lint", "--from-stdin"],
            cwd=str(HERE),
            input="",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(empty_lint_text.returncode, 0, empty_lint_text.stderr)
        self.assertEqual(empty_lint_text.stdout, "")

        empty_status_json = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "status", "--from-stdin", "--json"],
            cwd=str(HERE),
            input="",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(empty_status_json.returncode, 0, empty_status_json.stderr)
        self.assertEqual(json.loads(empty_status_json.stdout)["summary"]["total"], 0)

        empty_status_ndjson = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "status", "--from-stdin", "--format", "ndjson"],
            cwd=str(HERE),
            input="",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(empty_status_ndjson.returncode, 0, empty_status_ndjson.stderr)
        self.assertEqual(empty_status_ndjson.stdout, "")

        empty_status_text = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "status", "--from-stdin"],
            cwd=str(HERE),
            input="",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(empty_status_text.returncode, 0, empty_status_text.stderr)
        self.assertEqual(empty_status_text.stdout.strip(), "STATUS  FILE  TASK  UPDATED")

        bad_utf8 = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "lint", "--from-stdin", "--json"],
            cwd=str(HERE),
            input=b"\xff\xfe\x80",
            capture_output=True,
            check=False,
        )
        self.assertEqual(bad_utf8.returncode, 2)
        self.assertNotIn(b"Traceback", bad_utf8.stderr)

        bad_items_type = subprocess.run(
            [sys.executable, "-B", str(MODULE_PATH), "lint", "--from-stdin", "--json"],
            cwd=str(HERE),
            input='{"items":"bad"}',
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad_items_type.returncode, 2)


if __name__ == "__main__":
    unittest.main()
