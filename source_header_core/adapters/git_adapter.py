# ---
# title: source_header_core/adapters/git_adapter
# description: 모든 git CLI 호출의 단일 바이트 게이트웨이(CRLF·비UTF-8 보존, 심링크 제외, 타입 오류 분류)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 git() 함수가 text=True + errors='replace'로 CRLF(E-01)·비UTF-8 바이트(E-02)를 손상시키고, 모든 실패를
#   None 하나로 뭉개거나 영어 stderr 부분 문자열("not a git repository")에 결합(Neal Ford, 소프트웨어 아키텍처
#   The Hard Parts Connascence of Meaning)시켰다. Gateway 패턴(Martin Fowler, 엔터프라이즈 애플리케이션 아키텍처 패턴)과
#   VcsErrorKind·StagedDiffResult·SinceDiffResult 타입 값 객체로 오류 분류를 구조화했다.
# [동작] 입력: git 인자 목록 · 작업 디렉터리 → 처리: text=False 원시 바이트 실행, rev-parse 작업 트리 사전 검증,
#   `--raw --diff-filter=ACMRT -z` 파싱으로 타입 변경(T, 심링크→정규 파일) 포함 정규 파일(100644/100755) 선별(CWE-636),
#   스테이지 0 명시(`:0:<path>`, CWE-88), `--` 옵션 경계 명시(https://git-scm.com/docs/git-diff,
#   https://git-scm.com/docs/gitrevisions, https://git-scm.com/docs/git-check-mailmap) →
#   출력: VcsErrorKind가 부착된 GitResult · StagedDiffResult · SinceDiffResult.
# [확인] test_source_header.py · test_advanced_quality.py(E-01/E-02/E-10/E-11) · test_adversarial_rules.py(E-27) ·
#   test_fault_injection.py(FI-3) · test_round2_regressions.py(비영어 stderr 타입 오류 분류) ·
#   test_round4_git_and_services.py · test_round5_security_regressions.py로 검증한다.
# [한계] git 바이너리가 PATH에 없으면 FileNotFoundError를 잡아 VcsErrorKind.GIT_NOT_FOUND(rc=127)로 반환해
#   비-git 저장소 폴백을 유지한다.
"""모든 git CLI 호출의 단일 바이트 게이트웨이 어댑터 모듈."""

from __future__ import annotations

import subprocess
from pathlib import Path

from source_header_core.ports import (
    GitResult,
    SinceDiffResult,
    StagedDiffResult,
    StagedEntry,
    VcsErrorKind,
)

REGULAR_GIT_MODES = frozenset({"100644", "100755"})


def parse_raw_diff_entries(raw_stdout: bytes) -> list[StagedEntry]:
    """`git diff --raw -z` 바이트 출력을 파싱해 정규 파일(100644/100755)만 추출한다(E-10)."""
    if not raw_stdout:
        return []
    parts = raw_stdout.split(b"\x00")
    entries: list[StagedEntry] = []
    cursor = 0
    while cursor < len(parts):
        header_bytes = parts[cursor]
        if not header_bytes:
            cursor += 1
            continue
        metadata_text = header_bytes.decode("utf-8", errors="replace")
        if not metadata_text.startswith(":"):
            cursor += 1
            continue
        metadata_fields = metadata_text[1:].split()
        if len(metadata_fields) < 5:
            cursor += 1
            continue
        new_mode = metadata_fields[1]
        status_code = metadata_fields[4]
        is_rename_or_copy = status_code.startswith(("R", "C"))
        path_offset = 2 if is_rename_or_copy else 1
        if cursor + path_offset >= len(parts):
            break
        repo_relative_path = parts[cursor + path_offset].decode("utf-8", errors="surrogateescape")
        cursor += path_offset + 1
        if new_mode in REGULAR_GIT_MODES and repo_relative_path:
            entries.append(
                StagedEntry(repo_relative_path=repo_relative_path, mode=new_mode, status=status_code)
            )  # ---- 1
    return entries


class GitGateway:
    """외부 git CLI 호출 단일 게이트웨이(VcsPort 구현체)."""

    def run_git_bytes(self, args: list[str], cwd: Path) -> GitResult:
        """Git 서브프로세스를 원시 bytes 모드로 실행해 CRLF·비UTF-8 손상 없이 결과를 반환한다(E-01/E-02)."""
        try:
            completed = subprocess.run(
                ["git", *args],
                cwd=cwd,
                capture_output=True,
                text=False,
                check=False,
            )  # ---- 2
        except FileNotFoundError as not_found_error:
            return GitResult(
                ok=False,
                returncode=127,
                stdout_bytes=b"",
                stderr_bytes=str(not_found_error).encode("utf-8", errors="replace"),
                error_kind=VcsErrorKind.GIT_NOT_FOUND,
            )
        is_ok = completed.returncode == 0
        return GitResult(
            ok=is_ok,
            returncode=completed.returncode,
            stdout_bytes=completed.stdout,
            stderr_bytes=completed.stderr,
            error_kind=VcsErrorKind.NONE if is_ok else VcsErrorKind.COMMAND_FAILED,
        )

    def find_repo_root(self, cwd: Path) -> Path:
        """cwd가 속한 git 저장소 최상위 경로. git 저장소가 아니면 cwd 자체."""
        result = self.run_git_bytes(["rev-parse", "--show-toplevel"], cwd)
        if result.ok:
            root_text = result.stdout_text.strip()
            if root_text:
                return Path(root_text)
        return cwd

    def _ensure_git_work_tree(self, repo_root: Path) -> GitResult | None:
        """repo_root가 git 작업 트리 내부인지 사전 확인해 비-git 10KB usage 덤프를 차단한다(clig.dev, POSIX.1-2024)."""
        probe_result = self.run_git_bytes(["rev-parse", "--is-inside-work-tree"], repo_root)
        if probe_result.ok and probe_result.stdout_text.strip() == "true":
            return None
        if probe_result.error_kind is VcsErrorKind.GIT_NOT_FOUND:
            return probe_result
        return GitResult(
            ok=False,
            returncode=probe_result.returncode or 128,
            stdout_bytes=b"",
            stderr_bytes=probe_result.stderr_bytes or b"not a git repository",
            error_kind=VcsErrorKind.NOT_A_GIT_REPO,
        )

    def staged_entries(self, repo_root: Path) -> StagedDiffResult:
        """인덱스에 stage된 정규 파일 항목(심링크→정규 T 포함, 심링크 120000·서브모듈 160000 제외, E-10/CWE-636)."""
        repo_error = self._ensure_git_work_tree(repo_root)
        if repo_error is not None:
            return StagedDiffResult(git_result=repo_error)
        result = self.run_git_bytes(
            ["diff", "--cached", "--raw", "--diff-filter=ACMRT", "-z"],
            repo_root,
        )  # ---- 3
        if not result.ok:
            return StagedDiffResult(git_result=result)
        return StagedDiffResult(git_result=result, entries=tuple(parse_raw_diff_entries(result.stdout_bytes)))

    def since_entries(self, repo_root: Path, ref: str) -> SinceDiffResult:
        """Ref 이후 바뀐 정규 파일 항목(타입 변경 T 포함). ref가 유효하지 않으면 UNKNOWN_REF 오류, `--` 경계 명시(E-11)."""
        verify_result = self.run_git_bytes(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], repo_root)
        if not verify_result.ok:
            typed_result = GitResult(
                ok=False,
                returncode=verify_result.returncode,
                stdout_bytes=verify_result.stdout_bytes,
                stderr_bytes=verify_result.stderr_bytes,
                error_kind=VcsErrorKind.UNKNOWN_REF,
            )
            return SinceDiffResult(git_result=typed_result)
        diff_result = self.run_git_bytes(
            ["diff", "--raw", "--diff-filter=ACMRT", "-z", ref, "--"],
            repo_root,
        )  # ---- 4
        if not diff_result.ok:
            return SinceDiffResult(git_result=diff_result)
        entries = tuple(
            sorted(parse_raw_diff_entries(diff_result.stdout_bytes), key=lambda entry: entry.repo_relative_path)
        )
        return SinceDiffResult(git_result=diff_result, entries=entries)

    def read_index_bytes(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        """인덱스 스테이지 0(:0:path)의 원시 바이트 내용을 읽는다(CWE-88 충돌 방어, CRLF·비UTF-8 무손실)."""
        return self.run_git_bytes(["show", f":0:{repo_relative_path}"], repo_root)  # ---- 5

    def read_head_bytes(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        """HEAD 커밋의 같은 파일 원시 바이트를 읽는다."""
        return self.run_git_bytes(["show", f"HEAD:{repo_relative_path}"], repo_root)

    def diff_worktree_vs_index(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        """작업 트리와 인덱스 차이 검사. 호출자는 result.ok를 검사해 Fail-Closed 해야 한다(E-04)."""
        return self.run_git_bytes(["diff", "--name-only", "--", repo_relative_path], repo_root)

    def stage_file(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        """파일을 인덱스에 다시 stage한다. index.lock 실패 시 ok=False를 전파한다(E-03)."""
        return self.run_git_bytes(["add", "--", repo_relative_path], repo_root)

    def created_date(self, repo_root: Path, repo_relative_path: str) -> str | None:
        """파일이 처음 추가된 커밋 날짜(YYYY-MM-DD). --follow로 이름 변경 이력을 추적한다."""
        result = self.run_git_bytes(
            ["log", "--diff-filter=A", "--follow", "--format=%as", "--", repo_relative_path],
            repo_root,
        )
        if not result.ok:
            return None
        lines = [line.strip() for line in result.stdout_text.splitlines() if line.strip()]
        return lines[-1] if lines else None

    def last_modified_date(self, repo_root: Path, repo_relative_path: str) -> str | None:
        """파일을 마지막으로 바꾼 커밋 날짜(YYYY-MM-DD)."""
        result = self.run_git_bytes(
            ["log", "-1", "--follow", "--format=%as", "--", repo_relative_path],
            repo_root,
        )
        if not result.ok:
            return None
        last_line = result.stdout_text.strip()
        return last_line or None

    def resolve_user(self, repo_root: Path) -> str | None:
        """Git 사용자 이름을 check-mailmap `--` 경계 보호로 정규화한다(E-27)."""
        name_result = self.run_git_bytes(["config", "user.name"], repo_root)
        email_result = self.run_git_bytes(["config", "user.email"], repo_root)
        user_name = name_result.stdout_text.strip() if name_result.ok else ""
        user_email = email_result.stdout_text.strip() if email_result.ok else ""
        if user_name and user_email:
            mailmap_result = self.run_git_bytes(["check-mailmap", "--", f"{user_name} <{user_email}>"], repo_root)
            if mailmap_result.ok:
                mapped_line = mailmap_result.stdout_text.strip()
                mapped_name = mapped_line.rsplit(" <", 1)[0].strip() if " <" in mapped_line else ""
                user_name = mapped_name or user_name
        return user_name or None

    def file_authors(self, repo_root: Path, repo_relative_path: str) -> list[str]:
        """파일을 고친 git 작성자 목록(오래된 순, mailmap 정규화, 중복 제거)."""
        result = self.run_git_bytes(
            ["log", "--follow", "--use-mailmap", "--format=%aN", "--", repo_relative_path],
            repo_root,
        )
        if not result.ok:
            return []
        author_names: list[str] = []
        for author_name in reversed(result.stdout_text.splitlines()):
            if author_name.strip() and author_name not in author_names:
                author_names.append(author_name)
        return author_names


# ======== 노트 ========
# 1 정규 파일 모드(100644/100755) 필터링
#   설명: git diff --cached --raw -z의 new_mode를 확인해 심볼릭 링크(120000)와 서브모듈(160000)이 H001 오탐을 내지 않도록 제외한다.
#   관련: https://git-scm.com/docs/git-diff, test_advanced_quality.py::TestAdversarialEdgeCasesE01ToE16::test_e10_git_symlink_120000_excluded_and_worktree_symlink_protected
#   개념: 모드 기반 필터링
# 2 text=False 원시 바이트 서브프로세스
#   설명: Python subprocess.run의 text=True는 universal newlines로 \r\n을 \n으로 파괴한다. 원시 bytes로 읽어 CRLF와 비-UTF-8 바이트를 보존한다.
#   관련: https://docs.python.org/3/library/subprocess.html, test_advanced_quality.py(E-01/E-02)
#   개념: 무손실 바이너리 I/O
# 3 타입 변경(T) Fail-Open 게이트 우회 차단
#   설명: 심링크(120000)를 정규 파일(100644/100755)로 교체하면 git은 상태를 T(Typechange)로 분류한다. `--diff-filter=ACMRT`를 포함하고 parse_raw_diff_entries의 REGULAR_GIT_MODES 필터로 정규→심링크만 안전 제외한다.
#   관련: CWE-636, https://git-scm.com/docs/git-diff, Tom Long(굳코드 배드코드), test_round4_git_and_services.py::TestRound4GitAdapterMutationKillers, test_round5_security_regressions.py
#   개념: Fail-Closed 정책 게이트
# 4 --since 리비전-경로 경계 명시
#   설명: 태그명(예: v1)과 같은 이름의 파일이 루트에 있을 때 `--` 없이 git diff를 부르면 모호성 오류로 실패한다. `<ref> --`로 리비전 경계를 고정한다.
#   관련: https://git-scm.com/docs/git-diff, Daniel J. Barrett(Efficient Linux at the Command Line), POSIX.1-2024, test_advanced_quality.py::TestAdversarialEdgeCasesE01ToE16::test_e11_since_ref_disambiguated_from_same_named_file
#   개념: POSIX 옵션 종단 규약
# 5 인덱스 스테이지 0 명시(:0:<path>)
#   설명: `git show :<path>`는 `0:good.py`를 good.py의 스테이지 0으로 오인해 린트를 우회하고 `1:valid.py`는 실패시킨다. `:0:<path>`로 스테이지 0을 고정해 파일명 콜론 충돌을 원천 제거한다.
#   관련: CWE-88, https://git-scm.com/docs/gitrevisions, Tom Long(굳코드 배드코드), test_round4_git_and_services.py::TestRound4GitAdapterMutationKillers, test_round5_security_regressions.py
#   개념: 구분자 주입 방어
