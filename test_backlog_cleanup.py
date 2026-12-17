# ---
# title: test_backlog_cleanup
# description: 미병합 브랜치 병합과 오래된 카드 정리(TASK-42) 결과를 git 이력과 백로그 파일로 확인하는 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# task: TASK-42
# created_date: '2026-11-22'
# updated_date: '2026-11-30'
# ---
# [왜] TASK-42 에서 미병합 브랜치 3개를 병합하고 오래된 카드를 정리했다. 그 결과(병합 · 카드 상태 · 보관 ·
#   손대지 않은 카드)가 나중에 몰래 바뀌지 않았는지 지키려고 만들었다.
# [동작] 준비: 이 저장소 자체(git 이력 · backlog 파일) → 실행: git merge-base · diff · log, 카드 파일 읽기 →
#   단언: 브랜치 끝이 HEAD 의 조상, 카드 상태 · Notes, 정리 커밋 범위(끝 = TASK-42 병합 31b80e0, TASK-43)
# [확인] 이 파일 자체. TASK-43 에서 끝을 고정한 뒤 TASK-28 상태 변경 커밋(404de33)의 커밋 전 테스트를 통과했다.
# [한계] 저장소 자신의 git 이력에 기댄다. 이력을 줄인 클론(--depth)에서는 확인하지 않았다.
# TASK-42: 미병합 브랜치(task/TASK-4·25·20) 병합과 오래된 카드 정리
# TASK-43: 정리 검사의 끝을 HEAD 가 아니라 TASK-42 병합 커밋에 고정한다
#
# The cleanup only moves history and backlog files, so these tests read the
# repository itself: the three branch tips must be ancestors of HEAD with the
# human Plan-Approved commits intact, closed cards must carry evidence notes,
# moved cards must sit in the archive, and the folded TASK-28 / DRAFT-14 must
# be byte-identical to before the cleanup. The checks end at the TASK-42 merge
# commit (TASK-43): later card or code changes are outside the cleanup.
import glob
import os
import re
import subprocess
import unittest

REPO = os.path.dirname(os.path.abspath(__file__))
# branch tips merged by TASK-42 (task/TASK-4 tip includes the TASK-42 card, its signature and In Progress)
TIPS = {
    "task/TASK-4": "4f9477b3c9e6d6ff88dcc7028520673b99afb4c5",
    "task/TASK-25": "4739a385d01ea0f4646fb79bce5771bf095b8044",
    "task/TASK-20": "625e3daaf354c5c08e2b8da2bddafd967b35982a",
}
# TASK-42 merge (PR #3): the cleanup checks end here, not at HEAD (TASK-43)
TASK42_MERGE = "31b80e0"
FOLDED = ("backlog/tasks/task-28 - *.md", "backlog/drafts/draft-14 - *.md")
CLOSED_WITH_EVIDENCE = ["TASK-4", "TASK-5", "TASK-6", "TASK-12", "TASK-13", "TASK-15", "TASK-24"]
MOVED_TO_UPKEEP = ["task-17", "task-18", "task-19", "task-20", "task-21", "task-22"]


def git(*args):
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", "-C", REPO, *args],
        capture_output=True,
        text=True,
        check=False,
    )


def card_text(task_id, folder="backlog/tasks"):
    task_number = task_id.split("-")[1]
    paths = glob.glob(os.path.join(REPO, folder, f"task-{task_number} - *.md"))
    assert len(paths) == 1, (task_id, paths)
    with open(paths[0], encoding="utf-8") as card_file:
        return card_file.read()


def _git(repo, *args):
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", "-C", repo, *args],
        capture_output=True,
        text=True,
        check=False,
    )


def folded_paths_changed(repo, end):
    """Folded TASK-28 / DRAFT-14 paths that differ between the pre-cleanup tip and `end`."""
    changed = []
    for pattern in FOLDED:
        path = os.path.relpath(glob.glob(os.path.join(repo, pattern))[0], repo)
        if _git(repo, "diff", "--quiet", TIPS["task/TASK-4"], end, "--", path).returncode != 0:
            changed.append(path)
    return changed


def cleanup_touched(repo, end):
    """Paths changed by non-merge commits after the task/TASK-4 tip up to `end`, excluding the merged branches."""
    log = _git(repo, "log", "--no-merges", "--format=%H", f"{TIPS['task/TASK-4']}..{end}", "--not",
               TIPS["task/TASK-25"], TIPS["task/TASK-20"]).stdout.split()
    touched = set()
    for sha in log:
        touched.update(_git(repo, "show", "--name-only", "--format=", sha).stdout.split("\n"))
    touched.discard("")
    return touched


def status(text):
    return re.search(r"^status: (.+)$", text, re.MULTILINE).group(1).strip()


# == AC/DoD ==


class TestBranchesMerged(unittest.TestCase):
    def test_tips_are_ancestors_of_head(self) -> None:
        """TASK-42#1 TASK-42#B2: each branch was merged (not rebased): its own tip commit is in HEAD's history."""
        for name, tip in TIPS.items():
            with self.subTest(branch=name):
                self.assertEqual(git("merge-base", "--is-ancestor", tip, "HEAD").returncode, 0)

    def test_plan_approved_commits_survive(self) -> None:
        """TASK-42#1 TASK-42#B2: the Plan-Approved commits of the round-2 cards and of TASK-42 are reachable unchanged."""
        subjects = set(git("log", "--format=%s", "HEAD").stdout.splitlines())
        for card_number in [*range(29, 35), *range(37, 42), 42]:  # TASK-35·36 were never approved
            with self.subTest(card=card_number):
                self.assertIn(f"Plan-Approved: TASK-{card_number}", subjects)


class TestCardsClassified(unittest.TestCase):
    def test_closed_cards_are_done_with_evidence(self) -> None:
        """TASK-42#2 TASK-42#B1: cards closed here are Done and their notes name the merged PR, lint and tests."""
        for task_id in CLOSED_WITH_EVIDENCE:
            with self.subTest(card=task_id):
                text = card_text(task_id)
                self.assertEqual(status(text), "Done")
                self.assertIn("병합 PR #", text)
                self.assertIn("lint --strict rc=0", text)
                self.assertIn("테스트·빌드:", text)

    def test_folded_work_is_untouched(self) -> None:
        """TASK-42#2 TASK-42#B3: TASK-28 and DRAFT-14 are byte-identical to before the cleanup (checked at the TASK-42 merge)."""
        self.assertEqual(folded_paths_changed(REPO, TASK42_MERGE), [])

    def test_cleanup_commits_touch_only_backlog(self) -> None:
        """TASK-42#2 TASK-42#B4: commits made for TASK-42 (not the merged branches) change backlog/ and this test file only."""
        touched = cleanup_touched(REPO, TASK42_MERGE)
        self.assertTrue(touched)
        self.assertTrue(all(p.startswith("backlog/") or p == "test_backlog_cleanup.py" for p in touched), touched)

class TestMovedAndOwned(unittest.TestCase):
    def test_upkeep_cards_are_archived(self) -> None:
        """TASK-42#3: TASK-17~22 moved to upkeep live in the archive, not on the board."""
        for stem in MOVED_TO_UPKEEP:
            with self.subTest(card=stem):
                self.assertEqual(glob.glob(os.path.join(REPO, "backlog/tasks", f"{stem} - *.md")), [])
                self.assertEqual(len(glob.glob(os.path.join(REPO, "backlog/archive/tasks", f"{stem} - *.md"))), 1)

    def test_other_owners_are_noted(self) -> None:
        """TASK-42#3: cards owned by Antigravity or another Claude session say so."""
        self.assertIn("Antigravity 담당", card_text("TASK-35"))
        for task_id in ("TASK-14", "TASK-36"):
            with self.subTest(card=task_id):
                self.assertIn("다른 Claude 세션", card_text(task_id))


class TestVerifiedAndRecorded(unittest.TestCase):
    def test_lint_is_clean_after_the_merge(self) -> None:
        """TASK-42#4: source-header lint --strict passes on the merged tree."""
        tool = os.path.join(REPO, "source-header.py")
        result = subprocess.run(["python3", tool, "lint", "--strict", "."], cwd=REPO, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_notes_carry_table_outputs_and_pr(self) -> None:
        """TASK-42#D1 TASK-42#D2 TASK-42#D3: the card notes hold the classification table, the test/lint output and the PR."""
        text = card_text("TASK-42")
        self.assertIn("분류표", text)
        self.assertIn("passed", text)
        self.assertIn("PR", text)
        self.assertIn("task/TASK-42", text)  # PR source branch; the PR number is appended once it exists


class TestPinnedToTask42Merge(unittest.TestCase):
    """TASK-43: the cleanup checks end at the TASK-42 merge commit, not HEAD."""

    def test_checks_end_at_the_task42_merge(self) -> None:
        """TASK-43#1 TASK-43#B1: at the TASK-42 merge the folded files are unchanged and the cleanup touched backlog/ only."""
        self.assertEqual(git("rev-parse", "--verify", f"{TASK42_MERGE}^{{commit}}").returncode, 0)
        self.assertEqual(folded_paths_changed(REPO, TASK42_MERGE), [])
        touched = cleanup_touched(REPO, TASK42_MERGE)
        self.assertTrue(touched)
        self.assertTrue(all(p.startswith("backlog/") or p == "test_backlog_cleanup.py" for p in touched), touched)

    def test_later_changes_do_not_break_the_checks(self) -> None:
        """TASK-43#2 TASK-43#B2: in a clone with a later TASK-28 status change and a code change, the pinned checks
        still pass while the old HEAD-ended checks would fail."""
        import shutil
        import tempfile

        temp_root = tempfile.mkdtemp()
        try:
            clone = os.path.join(temp_root, "clone")
            subprocess.run(["git", "clone", "-q", "--no-local", REPO, clone], check=True, capture_output=True)
            subprocess.run(["git", "-C", clone, "checkout", "-q", TASK42_MERGE], check=True, capture_output=True)
            task28 = glob.glob(os.path.join(clone, "backlog/tasks/task-28 - *.md"))[0]
            with open(task28, "a", encoding="utf-8") as task_file:
                task_file.write("\nlater note\n")
            with open(os.path.join(clone, "source-header.py"), "a", encoding="utf-8") as source_file:
                source_file.write("\n# later code change\n")
            env = {**os.environ, "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "commit.gpgsign",
                   "GIT_CONFIG_VALUE_0": "false", "GIT_CONFIG_KEY_1": "core.hooksPath", "GIT_CONFIG_VALUE_1": "/dev/null"}
            subprocess.run(["git", "-C", clone, "-c", "user.name=t", "-c", "user.email=t@example.com",
                            "commit", "-qam", "later"], check=True, capture_output=True, env=env)
            self.assertEqual(folded_paths_changed(clone, TASK42_MERGE), [])
            self.assertTrue(all(p.startswith("backlog/") or p == "test_backlog_cleanup.py"
                                for p in cleanup_touched(clone, TASK42_MERGE)))
            self.assertNotEqual(folded_paths_changed(clone, "HEAD"), [])
            self.assertIn("source-header.py", cleanup_touched(clone, "HEAD"))
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    def test_card_records_outputs_and_live_check(self) -> None:
        """TASK-43#D1 TASK-43#D2: the card notes hold the test/coverage output and the TASK-28 commit that passed the hook."""
        text = card_text("TASK-43")
        self.assertIn("passed", text)
        self.assertIn("lint", text)
        self.assertIn("- 증거: TASK-43#D2", text)


# == Coverage ==


class TestHelpers(unittest.TestCase):
    def test_status_reads_frontmatter(self) -> None:
        self.assertEqual(status("---\nid: X\nstatus: Done\n---\n"), "Done")


if __name__ == "__main__":
    unittest.main()
