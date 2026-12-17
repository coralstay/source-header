# ---
# title: test_stateful_models
# description: Stateful Model-Based 테스트(SM-1 Git 라이프사이클 · SM-2 바이트 코덱 · SM-3 설정 핫리로드 · SM-4 수명주기 전이)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 다단계 상태 전이(Git 작업트리·인덱스·HEAD, BOM/CRLF/비UTF-8 바이트 코덱, 설정 핫리로드, 문서 수명주기 상태기계)
#   에서 단일 호출 테스트가 놓치는 누적 불변식 위반을 Hypothesis/stdlib 이중 호환 상태기계로 검증한다
#   (Hypothesis Stateful, https://hypothesis.readthedocs.io/en/latest/stateful.html).
# [동작] 준비: IsolatedGitTestCase 및 _LifecycleStateModel/_CodecByteModel → 실행: SM-1~SM-4 상태 전이 시퀀스 →
#   단언: 매 단계 후 참조 모델과 실제 엔진 출력 100% 일치.
# [확인] python3 -B -m unittest, pytest+Hypothesis, arch-fitness.py --strict, ruff check, source-header lint --strict . 로 검증한다.
# [한계] Hypothesis 미설치 환경에서는 결정론적 시드 기반 stdlib 전이 루프로 동일한 상태 불변식을 검증한다.
from __future__ import annotations

import io
import random
import unittest
from datetime import datetime, timezone
from pathlib import Path

from source_header_core.adapters import FrozenSystemClock, GitGateway, LocalFileSystem
from source_header_core.codec import (
    decode_document,
    extract_header,
    insert_header_bytes,
    replace_header_field_bytes,
)
from source_header_core.model import DocumentSnapshot, LintOptions, parse_date
from source_header_core.rules import lint_document
from source_header_core.services import (
    FixRequest,
    FixService,
    HookService,
    ServiceDependencies,
)
from tests_support import BASE_FIELDS, IsolatedGitTestCase, make_py_doc, run_cli_text

try:
    from hypothesis import settings as hyp_settings
    from hypothesis import strategies as hyp_strategies
    from hypothesis.stateful import (
        RuleBasedStateMachine,
        invariant,
        rule,
        run_state_machine_as_test,
    )

    HAS_HYPOTHESIS = True
except ImportError:
    HAS_HYPOTHESIS = False


def _is_blank_text(fields: dict, key: str) -> bool:
    return not str(fields.get(key) or "").strip()


def _has_lifecycle_date_violation(fields: dict) -> bool:
    chain = [
        parse_date(fields.get(key))
        for key in ("created_date", "reviewed_date", "published_date", "deprecated_date")
        if parse_date(fields.get(key)) is not None
    ]
    if any(chain[index + 1] < chain[index] for index in range(len(chain) - 1)):
        return True
    created_date = parse_date(fields.get("created_date"))
    updated_date = parse_date(fields.get("updated_date"))
    return bool(created_date and updated_date and updated_date < created_date)


class _LifecycleStateModel:
    """SM-4 상태 전이 모델(Hypothesis RuleBasedStateMachine 및 stdlib 폴백 공용)."""

    def __init__(self) -> None:
        self.fields: dict = dict(BASE_FIELDS)

    def set_status(self, new_status: str) -> None:
        self.fields["status"] = new_status

    def set_reviewers(self, reviewers: list[str] | None) -> None:
        if reviewers is None:
            self.fields.pop("reviewers", None)
        else:
            self.fields["reviewers"] = reviewers

    def set_date(self, field_name: str, day_num: int | None) -> None:
        if day_num is None:
            self.fields.pop(field_name, None)
        else:
            self.fields[field_name] = f"2026-10-{day_num:02d}"

    def set_superseded(self, value: str | None) -> None:
        if value is None:
            self.fields.pop("superseded_by", None)
        else:
            self.fields["superseded_by"] = value

    def expected_lifecycle_codes(self) -> set[str]:
        expected: set[str] = set()
        status_value = self.fields["status"]
        reviewers = self.fields.get("reviewers")
        reviewers_blank = not reviewers or all(not item.strip() for item in reviewers)
        if status_value in ("review", "published", "deprecated", "archived") and reviewers_blank:
            expected.add("B1")
        if status_value == "published" and (_is_blank_text(self.fields, "reviewed_date") or _is_blank_text(self.fields, "published_date")):
            expected.add("B2")
        if status_value in ("deprecated", "archived") and (_is_blank_text(self.fields, "deprecated_date") or _is_blank_text(self.fields, "superseded_by")):
            expected.add("B3")
        if _has_lifecycle_date_violation(self.fields):
            expected.add("B4")
        return expected

    def assert_matches_engine(self) -> None:
        doc = make_py_doc(self.fields)
        findings = lint_document(DocumentSnapshot("m.py", Path("."), doc), LintOptions(strict=True))
        actual_codes = {item.code for item in findings if item.code in {"B1", "B2", "B3", "B4"}}
        assert actual_codes == self.expected_lifecycle_codes(), (actual_codes, self.expected_lifecycle_codes(), self.fields)


class _CodecByteModel:
    """SM-2 바이트 무손실 코덱 모델(BOM·CRLF·비UTF-8 본문 보존 + 멱등성)."""

    def __init__(self, use_bom: bool, use_crlf: bool, raw_tail: bytes) -> None:
        self.eol = b"\r\n" if use_crlf else b"\n"
        self.bom = b"\xef\xbb\xbf" if use_bom else b""
        self.body_tail = b"print(1)" + self.eol + b"# " + raw_tail + self.eol
        self.raw = self.bom + self.body_tail
        self.has_header = False
        self.expected_fields: dict = {}

    def apply_insert(self, title_value: str) -> None:
        fields = {**BASE_FIELDS, "title": title_value}
        if not self.has_header:
            self.raw = insert_header_bytes(self.raw, "codec.py", fields)
            self.has_header = True
            self.expected_fields = dict(fields)
        self.assert_invariants()

    def apply_set_field(self, field_name: str, new_value: str) -> None:
        if not self.has_header:
            return
        once = replace_header_field_bytes(self.raw, "codec.py", field_name, new_value)
        twice = replace_header_field_bytes(once, "codec.py", field_name, new_value)
        assert once == twice, "set_field_bytes must be byte-idempotent"
        self.raw = once
        self.expected_fields[field_name] = new_value
        self.assert_invariants()

    def assert_invariants(self) -> None:
        assert self.raw.startswith(self.bom)
        assert self.raw.endswith(self.body_tail)
        if self.has_header:
            header = extract_header(decode_document(self.raw).text, "codec.py")
            assert header is not None
            assert header.fields == self.expected_fields


if HAS_HYPOTHESIS:

    class _HypothesisLifecycleMachine(RuleBasedStateMachine):
        def __init__(self) -> None:
            super().__init__()
            self.model = _LifecycleStateModel()

        @rule(new_status=hyp_strategies.sampled_from(("draft", "review", "published", "deprecated", "archived")))
        def transition_status(self, new_status: str) -> None:
            self.model.set_status(new_status)

        @rule(reviewers=hyp_strategies.sampled_from((None, [], ["   "], ["alice"], ["alice", "bob"])))
        def change_reviewers(self, reviewers) -> None:
            self.model.set_reviewers(reviewers)

        @rule(
            field_name=hyp_strategies.sampled_from(("created_date", "updated_date", "reviewed_date", "published_date", "deprecated_date")),
            day_num=hyp_strategies.sampled_from((None, 1, 5, 10, 15, 20)),
        )
        def change_date(self, field_name: str, day_num) -> None:
            if field_name in ("created_date", "updated_date") and day_num is None:
                return
            self.model.set_date(field_name, day_num)

        @rule(successor=hyp_strategies.sampled_from((None, "", "  ", "next.py")))
        def change_superseded(self, successor) -> None:
            self.model.set_superseded(successor)

        @invariant()
        def check_model_matches_engine(self) -> None:
            self.model.assert_matches_engine()

    class _HypothesisCodecMachine(RuleBasedStateMachine):
        def __init__(self) -> None:
            super().__init__()
            self.model = _CodecByteModel(use_bom=True, use_crlf=True, raw_tail=b"\xff\xfe\xc7\xd1")

        @rule(title_value=hyp_strategies.sampled_from(("alpha", "beta # hash", "gamma 'q'", "delta")))
        def insert_once(self, title_value: str) -> None:
            self.model.apply_insert(title_value)

        @rule(
            field_name=hyp_strategies.sampled_from(("title", "description", "updated_date")),
            new_value=hyp_strategies.sampled_from(("v1", "v2 # c", "2026-11-11", "한글 값")),
        )
        def patch_field(self, field_name: str, new_value: str) -> None:
            self.model.apply_set_field(field_name, new_value)

        @invariant()
        def check_bytes_preserved(self) -> None:
            self.model.assert_invariants()


class TestStatefulModelBased(IsolatedGitTestCase):
    """고급 테스트 #2: SM-1(Git 라이프사이클), SM-2(바이트 코덱), SM-3(설정 핫리로드), SM-4(수명주기 전이)."""

    def _run_sm1_step(self, action: str, step: int, deps: ServiceDependencies) -> None:
        app_path = self.temp_dir / "app.py"
        if action == "edit_body":
            self.write_bytes("app.py", app_path.read_bytes() + f"step_{step} = {step}\n".encode())
            self.git("add", "app.py")
            self.assertEqual(HookService(deps).run_pre_commit(self.temp_dir), 0)
            self.assertEqual(app_path.read_bytes(), self.git("show", ":app.py").stdout)
        elif action == "edit_header":
            current = app_path.read_bytes()
            before_date = extract_header(decode_document(current).text, "app.py").fields["updated_date"]
            patched = replace_header_field_bytes(current, "app.py", "description", f"desc {step}")
            self.write_bytes("app.py", patched)
            self.git("add", "app.py")
            self.git("commit", "-q", "-m", f"sync-{step}")
            self.write_bytes("app.py", replace_header_field_bytes(patched, "app.py", "description", f"hdr-only {step}"))
            self.git("add", "app.py")
            self.assertEqual(FixService(deps).run(FixRequest(staged=True), self.temp_dir), 0)
            after_date = extract_header(decode_document(self.git("show", ":app.py").stdout).text, "app.py").fields["updated_date"]
            self.assertEqual(after_date, before_date)
        elif action == "partial_edit":
            current = app_path.read_bytes()
            self.write_bytes("app.py", current + f"staged_{step} = 1\n".encode())
            self.git("add", "app.py")
            before_index = self.git("show", ":app.py").stdout
            unstaged = current + f"unstaged_{step} = 2\n".encode()
            self.write_bytes("app.py", unstaged)
            self.assertEqual(FixService(deps).run(FixRequest(staged=True), self.temp_dir), 1)
            self.assertEqual(self.git("show", ":app.py").stdout, before_index)
            self.assertEqual(app_path.read_bytes(), unstaged)
            self.git("add", "app.py")
        elif action == "commit":
            self.git("add", "app.py")
            if self.git("diff", "--cached", "--quiet", check=False).returncode != 0:
                self.git("commit", "-q", "-m", f"commit-{step}")

    def test_sm1_git_worktree_index_head_lifecycle_machine(self) -> None:
        self.init_git()
        self.write_bytes(".source-header.json", b"{}\n")
        current_day = 10
        base_doc = make_py_doc({**BASE_FIELDS, "created_date": "2026-10-01", "updated_date": "2026-10-02"}, "x = 1\n").encode("utf-8")
        self.write_bytes("app.py", base_doc)
        self.git("add", "app.py", ".source-header.json")
        self.git("commit", "-q", "-m", "initial")

        rng = random.Random(20261212)
        for step in range(18):
            action = rng.choice(("edit_body", "edit_header", "partial_edit", "advance_day", "commit"))
            if action == "advance_day":
                current_day += 1
                continue
            clock = FrozenSystemClock(datetime(2026, 10, current_day, 12, 0, tzinfo=timezone.utc))
            deps = ServiceDependencies(
                vcs=GitGateway(),
                filesystem=LocalFileSystem(),
                clock=clock,
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            )
            self._run_sm1_step(action, step, deps)

    def _run_codec_fallback(self, use_bom: bool, use_crlf: bool, rng: random.Random) -> None:
        model = _CodecByteModel(use_bom, use_crlf, b"\xff\xfe\x80\x81")
        for _ in range(25):
            if rng.random() < 0.35:
                model.apply_insert(rng.choice(("a", "b # c", "한글")))
            else:
                model.apply_set_field(
                    rng.choice(("title", "description", "updated_date")),
                    rng.choice(("v1", "v2 'x'", "2026-12-12")),
                )

    def test_sm2_codec_byte_lossless_state_machine(self) -> None:
        if HAS_HYPOTHESIS:
            run_state_machine_as_test(
                _HypothesisCodecMachine,
                settings=hyp_settings(max_examples=30, stateful_step_count=15, database=None, deadline=None),
            )
            return
        rng = random.Random(20261213)
        for use_bom in (False, True):
            for use_crlf in (False, True):
                self._run_codec_fallback(use_bom, use_crlf, rng)

    def test_sm3_config_hot_reload_and_hook_opt_in_out(self) -> None:
        self.init_git()
        self.write_bytes("bad.py", make_py_doc({**BASE_FIELDS, "status": "bogus"}).encode("utf-8"))
        self.git("add", "bad.py")
        config_path = self.temp_dir / ".source-header.json"

        absent_result = run_cli_text(["hook", "pre-commit"], self.temp_dir, env=self.env)
        self.assertEqual((absent_result.returncode, absent_result.stdout, absent_result.stderr), (0, "", ""))

        config_path.write_text("{}\n", encoding="utf-8")
        self.assertEqual(run_cli_text(["hook", "pre-commit"], self.temp_dir, env=self.env).returncode, 1)

        config_path.write_bytes(b"\xef\xbb\xbf{}\n")
        self.assertEqual(run_cli_text(["hook", "pre-commit"], self.temp_dir, env=self.env).returncode, 1)

        config_path.write_text("{broken", encoding="utf-8")
        bad_result = run_cli_text(["hook", "pre-commit"], self.temp_dir, env=self.env)
        self.assertEqual(bad_result.returncode, 2)
        self.assertNotIn("Traceback", bad_result.stderr)

        config_path.unlink()
        back_result = run_cli_text(["hook", "pre-commit"], self.temp_dir, env=self.env)
        self.assertEqual((back_result.returncode, back_result.stdout, back_result.stderr), (0, "", ""))

    def test_sm4_lifecycle_status_transition_machine(self) -> None:
        if HAS_HYPOTHESIS:
            run_state_machine_as_test(
                _HypothesisLifecycleMachine,
                settings=hyp_settings(max_examples=40, stateful_step_count=20, database=None, deadline=None),
            )
            return
        rng = random.Random(20261214)
        model = _LifecycleStateModel()
        for _ in range(150):
            action = rng.choice(("status", "reviewers", "date", "superseded"))
            if action == "status":
                model.set_status(rng.choice(("draft", "review", "published", "deprecated", "archived")))
            elif action == "reviewers":
                model.set_reviewers(rng.choice((None, [], ["   "], ["alice"])))
            elif action == "date":
                key = rng.choice(("created_date", "updated_date", "reviewed_date", "published_date", "deprecated_date"))
                day = rng.choice((1, 5, 10, 15)) if key in ("created_date", "updated_date") else rng.choice((None, 1, 5, 10, 15))
                model.set_date(key, day)
            else:
                model.set_superseded(rng.choice((None, "", "  ", "next.py")))
            model.assert_matches_engine()


if __name__ == "__main__":
    unittest.main()
