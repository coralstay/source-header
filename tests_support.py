# ---
# title: tests_support
# description: 고급 품질·회귀 테스트 스위트 공용 픽스처, CLI 실행 헬퍼 및 인메모리 포트 테스트 더블
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 test_advanced_quality.py가 2,518줄·35개 임포트로 비대해져 FF-06(모듈 임포트 상한)과
#   FF-01/FF-03/FF-05 위반을 누적했다(Neal Ford, Building Evolutionary Architectures; Martin Fowler, 리팩터링 2판).
#   공용 테스트 픽스처와 인메모리 FakeFS/FakeVCS/FakeClock 테스트 더블을 분리해 각 테스트 모듈을 응집도 높게 유지한다.
# [동작] 입력: 테스트 클래스 임포트 → 처리: 임시 격리 git 환경 베이스(IsolatedGitTestCase), CLI 실행 헬퍼,
#   OS 파일시스템·Git에 전혀 닿지 않는 InMemoryFileSystem · InMemoryVcs · FixedClock 제공 → 출력: 재사용 테스트 기반.
# [확인] test_advanced_quality.py · test_adversarial_rules.py · test_ast_mutation.py · test_stateful_models.py ·
#   test_metamorphic_differential_pairwise.py · test_fault_injection.py · test_concurrency_toctou.py ·
#   test_cli_contract.py · test_architectural_fitness.py · test_round1_regressions.py · test_round2_regressions.py 및
#   arch-fitness.py --strict로 검증한다.
# [한계] InMemoryFileSystem은 POSIX 정규 파일·디렉터리·심링크 모델에 초점을 맞추며 FIFO/권한 비트까지는 모사하지 않는다.
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from source_header_core.codec import render_header
from source_header_core.model import (
    ConcurrentModificationError,
    FileSystemError,
    parse_date,
    sha256_bytes,
)
from source_header_core.ports import (
    DirectoryWalkResult,
    GitResult,
    PathKind,
    PathProbe,
    SinceDiffResult,
    StagedDiffResult,
    StagedEntry,
    VcsErrorKind,
)

MODULE_PATH = HERE / "source-header.py"
WORK_ORDER_PATH = (
    HERE.parents[1]
    / "coralstay-software-factory/components/claude-code-agile-hooks/scripts/work_order.py"
)

FOUR_SECTIONS = (
    "# [왜] 겪은 불편\n"
    "# [동작] 입력 -> 처리 -> 출력\n"
    "# [확인] 단위 테스트\n"
    "# [한계] 없음\n"
)

BASE_FIELDS: dict[str, object] = {
    "title": "demo",
    "description": "데모 설명",
    "authors": ["coralstay"],
    "license": "AGPL-3.0-only",
    "status": "draft",
    "created_date": "2026-10-01",
    "updated_date": "2026-10-10",
}


def load_facade_module(alias_name: str = "source_header_facade_test"):
    """source-header.py Strangler Facade를 지정 모듈명으로 로드한다."""
    if alias_name in sys.modules:
        return sys.modules[alias_name]
    spec = importlib.util.spec_from_file_location(alias_name, MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[alias_name] = module
    spec.loader.exec_module(module)
    return module


def make_py_doc(fields: dict | None = None, body: str = "x = 1\n", sections: str = FOUR_SECTIONS) -> str:
    return render_header(fields or BASE_FIELDS, "#") + sections + body


def run_cli_bytes(
    args: list[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    python_exe: str | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [python_exe or sys.executable, "-B", str(MODULE_PATH), *args],
        cwd=cwd,
        capture_output=True,
        text=False,
        env=env,
        timeout=timeout,
        check=False,
    )


def run_cli_text(
    args: list[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    python_exe: str | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [python_exe or sys.executable, "-B", str(MODULE_PATH), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
        check=False,
    )


class IsolatedGitTestCase(unittest.TestCase):
    """격리된 임시 디렉터리 + 빈 전역 git 설정을 제공하는 테스트 베이스."""

    def setUp(self) -> None:
        self._temp_holder = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp_holder.cleanup)
        self.temp_dir = Path(self._temp_holder.name).resolve()
        self._empty_gitconfig = self.temp_dir.parent / f"{self.temp_dir.name}.adv.gitconfig"
        self._empty_gitconfig.write_text("", encoding="utf-8")
        self.addCleanup(self._empty_gitconfig.unlink, missing_ok=True)
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": str(self._empty_gitconfig),
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def init_git(self) -> None:
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "tester")
        self.git("config", "user.email", "tester@example.com")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args],
            cwd=self.temp_dir,
            capture_output=True,
            text=False,
            env=self.env,
            check=check,
        )

    def write_bytes(self, relative_path: str, data: bytes) -> Path:
        target = self.temp_dir / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target


def _normalize_virtual_path(path: Path) -> Path:
    anchor = path.anchor or "/"
    segments: list[str] = []
    for part in path.parts[1 if path.anchor else 0 :]:
        if part in ("", "."):
            continue
        if part == "..":
            if segments:
                segments.pop()
        else:
            segments.append(part)
    return Path(anchor, *segments)


class InMemoryFileSystem:
    """OS 파일시스템에 전혀 닿지 않는 순수 인메모리 FileSystemPort 테스트 더블."""

    def __init__(
        self,
        files: dict[Path, bytes] | None = None,
        dirs: set[Path] | None = None,
        symlinks: dict[Path, Path] | None = None,
    ) -> None:
        self.files: dict[Path, bytes] = {}
        self.dirs: set[Path] = {Path("/")}
        self.symlinks: dict[Path, Path] = {}
        for file_path, content in (files or {}).items():
            self.add_file(file_path, content)
        for dir_path in dirs or set():
            self._register_parents(_normalize_virtual_path(dir_path), include_self=True)
        for link_path, target_path in (symlinks or {}).items():
            normalized_link = _normalize_virtual_path(link_path)
            self._register_parents(normalized_link, include_self=False)
            self.symlinks[normalized_link] = _normalize_virtual_path(target_path)

    def _register_parents(self, path: Path, include_self: bool) -> None:
        current = path if include_self else path.parent
        while current not in self.dirs:
            self.dirs.add(current)
            if current.parent == current:
                break
            current = current.parent

    def add_file(self, path: Path, content: bytes) -> None:
        normalized_path = _normalize_virtual_path(path)
        self._register_parents(normalized_path, include_self=False)
        self.files[normalized_path] = content

    def exists(self, path: Path) -> bool:
        normalized_path = _normalize_virtual_path(path)
        if normalized_path in self.symlinks:
            target = self.symlinks[normalized_path]
            return target in self.files or target in self.dirs
        return normalized_path in self.files or normalized_path in self.dirs

    def is_symlink(self, path: Path) -> bool:
        return _normalize_virtual_path(path) in self.symlinks

    def is_regular_file(self, path: Path) -> bool:
        normalized_path = _normalize_virtual_path(path)
        if normalized_path in self.symlinks:
            return False
        return normalized_path in self.files

    def is_dir(self, path: Path) -> bool:
        normalized_path = _normalize_virtual_path(path)
        if normalized_path in self.symlinks:
            return self.symlinks[normalized_path] in self.dirs
        return normalized_path in self.dirs

    def resolve_path(self, path: Path) -> Path:
        normalized_path = _normalize_virtual_path(path)
        return self.symlinks.get(normalized_path, normalized_path)

    def probe_path(self, path: Path, raw_label: str) -> PathProbe:
        normalized_path = _normalize_virtual_path(path)
        is_link = normalized_path in self.symlinks
        target = self.symlinks.get(normalized_path, normalized_path)
        if target in self.files:
            return PathProbe(kind=PathKind.FILE, is_symlink=is_link)
        if target in self.dirs:
            return PathProbe(kind=PathKind.DIRECTORY, is_symlink=is_link)
        return PathProbe(kind=PathKind.MISSING, is_symlink=is_link, error_message=f"{raw_label}: no such file or directory")

    def walk_directory(
        self,
        start_directory: Path,
        should_descend: Callable[[Path], bool],
    ) -> DirectoryWalkResult:
        root_dir = _normalize_virtual_path(start_directory)
        collected: list[Path] = []
        queue: list[Path] = [root_dir]
        while queue:
            current_dir = queue.pop(0)
            child_dirs = sorted(
                candidate
                for candidate in self.dirs
                if candidate != current_dir and candidate.parent == current_dir and candidate.name != ".git"
            )
            for child_dir in child_dirs:
                if child_dir not in self.symlinks and should_descend(child_dir):
                    queue.append(child_dir)
            child_files = sorted(file_path for file_path in self.files if file_path.parent == current_dir)
            collected.extend(child_files)
        return DirectoryWalkResult(file_paths=tuple(collected))

    def file_size(self, path: Path) -> int:
        return len(self.read_bytes(path))

    def read_bytes(self, path: Path) -> bytes:
        normalized_path = _normalize_virtual_path(path)
        if normalized_path in self.symlinks:
            raise FileSystemError(f"{path}: symbolic links are not allowed")
        if normalized_path not in self.files:
            raise FileSystemError(f"{path}: no such file")
        return self.files[normalized_path]

    def read_head_bytes(self, path: Path, max_bytes: int) -> bytes:
        return self.read_bytes(path)[:max_bytes]

    def atomic_write_bytes(
        self,
        path: Path,
        content: bytes,
        expected_sha256: str | None = None,
    ) -> None:
        normalized_path = _normalize_virtual_path(path)
        if normalized_path in self.symlinks:
            raise FileSystemError(f"{path}: refusing to overwrite symbolic link")
        if expected_sha256 is not None and sha256_bytes(self.read_bytes(normalized_path)) != expected_sha256:
            raise ConcurrentModificationError(f"{path}: file changed concurrently")
        self.add_file(normalized_path, content)

    def exclusive_create_bytes(self, path: Path, content: bytes) -> None:
        normalized_path = _normalize_virtual_path(path)
        if normalized_path in self.files or normalized_path in self.symlinks:
            raise FileExistsError(str(path))
        self.add_file(normalized_path, content)


class FixedClock:
    """고정 날짜를 반환하는 순수 인메모리 ClockPort 테스트 더블."""

    def __init__(self, iso_day: str = "2026-12-12", time_hhmm: str = "09:30") -> None:
        self._iso_day = iso_day
        self._time_hhmm = time_hhmm

    def today_iso(self) -> str:
        return self._iso_day

    def timestamp_like(self, previous_value) -> str:
        if isinstance(previous_value, str) and parse_date(previous_value) and " " in previous_value:
            return f"{self._iso_day} {self._time_hhmm}"
        return self._iso_day


class InMemoryVcs:
    """OS git 프로세스 없이 동작하는 순수 인메모리 VcsPort 테스트 더블."""

    def __init__(
        self,
        repo_root: Path,
        staged: dict[str, bytes] | None = None,
        head: dict[str, bytes] | None = None,
        since_by_ref: dict[str, list[str]] | None = None,
        filesystem: InMemoryFileSystem | None = None,
        is_git_repo: bool = True,
        user_name: str | None = "virtual-dev",
    ) -> None:
        self.repo_root = _normalize_virtual_path(repo_root)
        self.staged: dict[str, bytes] = dict(staged or {})
        self.head: dict[str, bytes] = dict(head or {})
        self.since_by_ref: dict[str, list[str]] = dict(since_by_ref or {})
        self.filesystem = filesystem
        self.is_git_repo = is_git_repo
        self.user_name = user_name
        self.staged_calls: list[str] = []

    def find_repo_root(self, cwd: Path) -> Path:
        return self.repo_root

    def staged_entries(self, repo_root: Path) -> StagedDiffResult:
        _ = repo_root
        if not self.is_git_repo:
            error_result = GitResult(False, 128, b"", b"fatal: pas un depot git", error_kind=VcsErrorKind.NOT_A_GIT_REPO)
            return StagedDiffResult(git_result=error_result)
        entries = tuple(StagedEntry(relative_path, "100644", "M") for relative_path in sorted(self.staged))
        return StagedDiffResult(git_result=GitResult(True, 0, b"", b""), entries=entries)

    def since_entries(self, repo_root: Path, ref: str) -> SinceDiffResult:
        _ = repo_root
        if not self.is_git_repo:
            error_result = GitResult(False, 128, b"", b"fatal: not a repo", error_kind=VcsErrorKind.NOT_A_GIT_REPO)
            return SinceDiffResult(git_result=error_result)
        if ref not in self.since_by_ref:
            error_result = GitResult(False, 128, b"", b"", error_kind=VcsErrorKind.UNKNOWN_REF)
            return SinceDiffResult(git_result=error_result)
        entries = tuple(
            StagedEntry(relative_path, "100644", "M") for relative_path in sorted(self.since_by_ref[ref])
        )
        return SinceDiffResult(git_result=GitResult(True, 0, b"", b""), entries=entries)

    def read_index_bytes(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        _ = repo_root
        if repo_relative_path not in self.staged:
            return GitResult(False, 128, b"", b"not in index", error_kind=VcsErrorKind.COMMAND_FAILED)
        return GitResult(True, 0, self.staged[repo_relative_path], b"")

    def read_head_bytes(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        _ = repo_root
        if repo_relative_path not in self.head:
            return GitResult(False, 128, b"", b"not in HEAD", error_kind=VcsErrorKind.COMMAND_FAILED)
        return GitResult(True, 0, self.head[repo_relative_path], b"")

    def diff_worktree_vs_index(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        if self.filesystem is not None and repo_relative_path in self.staged:
            target_path = repo_root / repo_relative_path
            if self.filesystem.is_symlink(target_path):
                return GitResult(True, 0, b"", b"")
            worktree_bytes = self.filesystem.read_bytes(target_path)
            if worktree_bytes != self.staged[repo_relative_path]:
                return GitResult(True, 0, repo_relative_path.encode("utf-8"), b"")
        return GitResult(True, 0, b"", b"")

    def stage_file(self, repo_root: Path, repo_relative_path: str) -> GitResult:
        self.staged_calls.append(repo_relative_path)
        if self.filesystem is not None:
            self.staged[repo_relative_path] = self.filesystem.read_bytes(repo_root / repo_relative_path)
        return GitResult(True, 0, b"", b"")

    def created_date(self, repo_root: Path, repo_relative_path: str) -> str | None:
        _ = (repo_root, repo_relative_path)
        return None

    def last_modified_date(self, repo_root: Path, repo_relative_path: str) -> str | None:
        _ = (repo_root, repo_relative_path)
        return None

    def resolve_user(self, repo_root: Path) -> str | None:
        _ = repo_root
        return self.user_name

    def file_authors(self, repo_root: Path, repo_relative_path: str) -> list[str]:
        _ = (repo_root, repo_relative_path)
        return []
