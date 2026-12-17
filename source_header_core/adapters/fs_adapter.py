# ---
# title: source_header_core/adapters/fs_adapter
# description: 순수 POSIX 파일시스템 메타데이터·탐색·원자적 치환·배타 생성(O_CREAT|O_EXCL|O_NOFOLLOW) 어댑터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 Path.write_text 인플레이스 쓰기는 SIGINT·ENOSPC 중단 시 0바이트 파손과 TOCTOU 덮어쓰기(E-05)를
#   일으켰고, fs_adapter가 SPDX/LICENSE/THIRD_PARTY_NOTICES 도메인 규약을 끌어안아 Layer 3 어댑터 경계
#   (Tom Hombergs, 만들면서 배우는 클린 아키텍처; Robert C. Martin, 클린 소프트웨어 SRP/DIP)를 침범했다.
#   도메인 정책을 workspace.py로 분리하고 POSIX 파일시스템 연산(lstat/stat/walk/atomic replace/O_EXCL)만 응집했다.
# [동작] 입력: 파일·디렉터리 경로, 프루닝 콜백, 바이트 내용, 선택적 사전 해시(expected_sha256) → 처리:
#   exists/is_symlink/is_regular_file(lstat)/is_dir/resolve_path/probe_path(ELOOP·NUL 구분)/walk_directory(심링크 파일·디렉터리 제외),
#   조상 심링크 차단 + O_RDONLY|O_NONBLOCK|O_NOFOLLOW + fstat(S_ISREG) TOCTOU 안전 읽기(CWE-59/CWE-367),
#   동일 디렉터리 임시 파일+fsync+조상/대상 심링크 및 해시 재검증+os.replace 원자 치환,
#   조상 심링크 차단 + O_CREAT|O_EXCL|O_NOFOLLOW 배타 생성(https://pubs.opengroup.org/onlinepubs/9699919799/functions/open.html, DDIA) → 출력: 바이트 또는 포트 DTO.
# [확인] test_source_header.py · test_fault_injection.py(FI-1/FI-2/FI-4/FI-6) · test_concurrency_toctou.py(CT-2/CT-3) ·
#   test_architectural_fitness.py(fs_adapter spdx 무의존성 · 계층 순수성) · test_round2_regressions.py ·
#   test_round4_runtime_and_fs.py · test_round5_security_regressions.py로 검증한다.
# [한계] 디렉터리 자체의 fsync는 macOS/POSIX 휴대성과 성능을 고려해 생략하며 파일 내용 fsync + os.replace까지 보장한다.
"""순수 POSIX 파일시스템 메타데이터·탐색·원자적 치환·배타 생성 어댑터 모듈."""

from __future__ import annotations

import errno
import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path

from source_header_core.model import (
    ConcurrentModificationError,
    FileSystemError,
    sha256_bytes,
)
from source_header_core.ports import DirectoryWalkResult, PathKind, PathProbe


def _error_detail(error: BaseException) -> str:
    """OSError의 strerror 또는 일반 예외 문자열에서 깨끗한 오류 설명만 추출한다."""
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return str(error)


def _format_stat_error(raw_label: str, stat_error: OSError) -> tuple[PathKind, str]:
    """os.lstat/os.stat 오류를 ELOOP/ENOENT 등 PathKind와 진단 문자열로 변환한다(E-15)."""
    if stat_error.errno == errno.ELOOP:
        return PathKind.SYMLINK_LOOP, f"{raw_label}: symlink loop"
    if stat_error.errno == errno.ENOENT:
        return PathKind.MISSING, f"{raw_label}: no such file or directory"
    return PathKind.ERROR, f"{raw_label}: {_error_detail(stat_error)}"


def _is_system_private_alias(candidate: Path) -> bool:
    """루트 시스템 별칭(/tmp->private/tmp, /var->private/var 등)만 예외로 식별한다."""
    if candidate.parent != Path("/"):
        return False
    try:
        return os.readlink(candidate) == f"private/{candidate.name}"
    except OSError:
        return False


def _check_ancestor_safe(ancestor: Path, target_path: Path) -> bool:
    """단일 조상 경로가 심링크가 아닌지 lstat으로 검증한다. 아직 없으면 False를 반환한다."""
    try:
        ancestor_stat = os.lstat(ancestor)
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as stat_error:
        raise FileSystemError(f"{target_path}: {_error_detail(stat_error)}") from stat_error
    if stat.S_ISLNK(ancestor_stat.st_mode) and not _is_system_private_alias(ancestor):
        raise FileSystemError(f"{target_path}: symbolic link ancestor is not allowed")
    return True


def _reject_symlink_ancestors(path: Path) -> None:
    """대상 경로의 모든 기존 조상 디렉터리에 심볼릭 링크가 없음을 검증한다(CWE-59)."""
    base_path = Path.cwd() / path
    current = Path(base_path.anchor)
    for part in base_path.parts[1:-1]:
        if part in ("", "."):
            continue
        current = current / part
        if not _check_ancestor_safe(current, path):
            break


class LocalFileSystem:
    """로컬 POSIX 파일시스템 어댑터(FileSystemPort 순수 구현체 — 도메인 정책 무의존)."""

    def exists(self, path: Path) -> bool:
        """경로가 파일시스템에 존재하는지 반환한다(NUL 바이트 안전)."""
        try:
            return path.exists()
        except (OSError, ValueError):
            return False

    def is_symlink(self, path: Path) -> bool:
        """경로가 심볼릭 링크인지 반환한다(NUL 바이트 안전)."""
        try:
            return path.is_symlink()
        except (OSError, ValueError):
            return False

    def is_regular_file(self, path: Path) -> bool:
        """심링크·깨진 링크·FIFO/소켓·NUL 경로를 제외하고 경로 자체가 정규 파일인지 lstat으로 판별한다(CWE-59/FI-6)."""
        try:
            stat_info = os.lstat(path)
        except (OSError, ValueError):
            return False
        return stat.S_ISREG(stat_info.st_mode)

    def is_dir(self, path: Path) -> bool:
        """경로가 디렉터리인지 stat 결과로 안전하게 판별한다(NUL 바이트 안전)."""
        try:
            stat_info = os.stat(path)
        except (OSError, ValueError):
            return False
        return stat.S_ISDIR(stat_info.st_mode)

    def resolve_path(self, path: Path) -> Path:
        """심볼릭 링크와 상대 경로를 정규화한 절대 경로를 반환한다."""
        try:
            return path.resolve()
        except (OSError, ValueError) as resolve_error:
            raise FileSystemError(f"{path}: {_error_detail(resolve_error)}") from resolve_error

    def probe_path(self, path: Path, raw_label: str) -> PathProbe:
        """lstat/stat으로 심링크 순환(ELOOP)·누락·NUL·정규 파일·디렉터리·특수 파일을 구분한다(E-15/FI-6/CWE-20)."""
        try:
            lstat_info = os.lstat(path)
        except OSError as lstat_error:
            kind, message = _format_stat_error(raw_label, lstat_error)
            return PathProbe(kind=kind, error_message=message)
        except ValueError as value_error:
            return PathProbe(kind=PathKind.ERROR, error_message=f"{raw_label}: {value_error}")
        is_link = stat.S_ISLNK(lstat_info.st_mode)
        try:
            stat_info = os.stat(path) if is_link else lstat_info
        except OSError as stat_error:
            kind, message = _format_stat_error(raw_label, stat_error)
            return PathProbe(kind=kind, is_symlink=is_link, error_message=message)
        if stat.S_ISREG(stat_info.st_mode):
            return PathProbe(kind=PathKind.FILE, is_symlink=is_link)
        if stat.S_ISDIR(stat_info.st_mode):
            return PathProbe(kind=PathKind.DIRECTORY, is_symlink=is_link)
        return PathProbe(
            kind=PathKind.SPECIAL,
            is_symlink=is_link,
            error_message=f"{raw_label}: unsupported special file",
        )

    def walk_directory(
        self,
        start_directory: Path,
        should_descend: Callable[[Path], bool],
    ) -> DirectoryWalkResult:
        """os.walk(onerror=...)로 접근 거부 디렉터리를 수집하며 심링크를 제외한 정규 파일 경로를 열거한다(E-07/E-09/CWE-59)."""
        discovered: list[Path] = []
        errors: list[str] = []

        def handle_walk_error(walk_error: OSError) -> None:
            problem_path = walk_error.filename or str(start_directory)
            errors.append(f"{problem_path}: {_error_detail(walk_error)}")

        for dir_path, dir_names, file_names in os.walk(start_directory, onerror=handle_walk_error, followlinks=False):
            base_dir = Path(dir_path)
            dir_names[:] = [
                dir_name
                for dir_name in sorted(dir_names)
                if dir_name != ".git"
                and not (base_dir / dir_name).is_symlink()
                and should_descend(base_dir / dir_name)
            ]
            for file_name in sorted(file_names):
                candidate_file = base_dir / file_name
                if not candidate_file.is_symlink():
                    discovered.append(candidate_file)
        return DirectoryWalkResult(file_paths=tuple(discovered), errors=tuple(errors))

    def _open_regular_file_readonly(self, path: Path) -> int:
        """조상 심링크 차단 + O_RDONLY|O_NONBLOCK|O_NOFOLLOW + fstat(S_ISREG)으로 TOCTOU 없이 연다(CWE-59/CWE-367)."""
        _reject_symlink_ancestors(path)
        open_flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            file_descriptor = os.open(path, open_flags)  # ---- 1
        except (OSError, ValueError) as open_error:
            raise FileSystemError(f"{path}: {_error_detail(open_error)}") from open_error
        try:
            stat_info = os.fstat(file_descriptor)
            if not stat.S_ISREG(stat_info.st_mode):
                raise FileSystemError(f"{path}: not a regular file")
        except BaseException:
            os.close(file_descriptor)
            raise
        return file_descriptor

    def file_size(self, path: Path) -> int:
        """심링크를 따라가지 않고 정규 파일의 바이트 크기를 반환한다(CWE-59)."""
        _reject_symlink_ancestors(path)
        try:
            stat_info = os.lstat(path)
        except (OSError, ValueError) as stat_error:
            raise FileSystemError(f"{path}: {_error_detail(stat_error)}") from stat_error
        if not stat.S_ISREG(stat_info.st_mode):
            raise FileSystemError(f"{path}: not a regular file")
        return stat_info.st_size

    def read_bytes(self, path: Path) -> bytes:
        """O_NOFOLLOW·fstat 정규 파일 검증으로 전체 바이트를 안전하게 읽는다. FIFO/심링크/권한 거부 시 FileSystemError(E-09/FI-6)."""
        file_descriptor = self._open_regular_file_readonly(path)
        try:
            with os.fdopen(file_descriptor, "rb") as handle:
                return handle.read()
        except OSError as read_error:
            raise FileSystemError(f"{path}: {_error_detail(read_error)}") from read_error

    def read_head_bytes(self, path: Path, max_bytes: int) -> bytes:
        """O_NOFOLLOW·fstat 정규 파일 검증으로 선두 max_bytes 바이트만 스트리밍 읽기한다(E-14/CWE-59)."""
        file_descriptor = self._open_regular_file_readonly(path)
        try:
            with os.fdopen(file_descriptor, "rb") as handle:
                return handle.read(max_bytes)
        except OSError as read_error:
            raise FileSystemError(f"{path}: {_error_detail(read_error)}") from read_error

    def _verify_expected_hash(self, path: Path, expected_sha256: str | None) -> None:
        if expected_sha256 is None:
            return
        current_bytes = self.read_bytes(path)
        if sha256_bytes(current_bytes) != expected_sha256:
            raise ConcurrentModificationError(
                f"{path}: file changed concurrently before write; refusing to overwrite"
            )  # ---- 2

    def _assert_not_symlink_target(self, path: Path) -> None:
        _reject_symlink_ancestors(path)
        if self.is_symlink(path):
            raise FileSystemError(f"{path}: refusing to overwrite symbolic link")

    def _capture_existing_mode(self, path: Path) -> int | None:
        try:
            stat_info = os.lstat(path)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as stat_error:
            raise FileSystemError(f"{path}: {_error_detail(stat_error)}") from stat_error
        if stat.S_ISLNK(stat_info.st_mode):
            raise FileSystemError(f"{path}: refusing to overwrite symbolic link")
        return stat.S_IMODE(stat_info.st_mode)

    def atomic_write_bytes(
        self,
        path: Path,
        content: bytes,
        expected_sha256: str | None = None,
    ) -> None:
        """조상·대상 심링크 차단 + 임시 파일 fsync + 해시 재검증 + os.replace로 원자적 치환한다(E-05/E-10/FI-2/FI-4/CWE-59)."""
        self._assert_not_symlink_target(path)
        self._verify_expected_hash(path, expected_sha256)
        existing_mode = self._capture_existing_mode(path)
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=path.parent,
                prefix=".source-header.tmp.",
                delete=False,
            ) as temp_handle:
                temp_path = Path(temp_handle.name)
                temp_handle.write(content)
                temp_handle.flush()
                os.fsync(temp_handle.fileno())
            if existing_mode is not None:
                os.chmod(temp_path, existing_mode)
            self._assert_not_symlink_target(path)
            self._verify_expected_hash(path, expected_sha256)
            os.replace(temp_path, path)  # ---- 3
            temp_path = None
        except (ConcurrentModificationError, FileSystemError):
            raise
        except (OSError, ValueError) as write_error:
            raise FileSystemError(f"{path}: {_error_detail(write_error)}") from write_error
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def exclusive_create_bytes(self, path: Path, content: bytes) -> None:
        """조상 심링크 차단 + POSIX O_CREAT|O_EXCL|O_NOFOLLOW로 새 파일을 배타 생성한다(E-05/CT-3/CWE-59)."""
        _reject_symlink_ancestors(path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except (OSError, ValueError) as mkdir_error:
            raise FileSystemError(f"{path.parent}: {_error_detail(mkdir_error)}") from mkdir_error
        _reject_symlink_ancestors(path)
        open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            file_descriptor = os.open(path, open_flags, 0o666)  # ---- 4
        except FileExistsError:
            raise
        except (OSError, ValueError) as open_error:
            raise FileSystemError(f"{path}: {_error_detail(open_error)}") from open_error
        try:
            with os.fdopen(file_descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException as write_error:
            path.unlink(missing_ok=True)
            if isinstance(write_error, OSError):
                raise FileSystemError(f"{path}: {_error_detail(write_error)}") from write_error
            raise


# ======== 노트 ========
# 1 O_RDONLY|O_NONBLOCK|O_NOFOLLOW + fstat(S_ISREG) TOCTOU 제거
#   설명: stat 후 open 사이의 심링크·FIFO 교체 경쟁 창을 없애기 위해 O_NOFOLLOW|O_NONBLOCK으로 FD를 연 직후 열린 FD에 os.fstat(S_ISREG)를 적용한다.
#   관련: CWE-59, CWE-367, https://pubs.opengroup.org/onlinepubs/9699919799/functions/open.html, Martin Kleppmann(DDIA), test_round4_runtime_and_fs.py::TestRound4FileSystemAndClockMutationKillers, test_round5_security_regressions.py
#   개념: 원자적 파일 핸들 검증
# 2 TOCTOU 해시 재검증
#   설명: 검사 직후와 os.replace 직전 두 차례 SHA-256을 대조해 외부 편집기가 저장한 미스테이징 변경을 덮어쓰는 사고를 막는다.
#   관련: CWE-367(TOCTOU Race Condition), Martin Kleppmann(DDIA — 낙관적 동시성 제어), test_concurrency_toctou.py::TestConcurrencyAndToctou::test_ct2_fix_staged_toctou_preserves_concurrent_user_edit
#   개념: 낙관적 동시성 제어
# 3 Crash-Consistent 원자적 치환
#   설명: 동일 디렉터리 임시 파일에 기록·fsync 후 POSIX rename(os.replace)으로 교체해 SIGINT/ENOSPC 중단 시 0바이트·반쪽 파일 파손을 원천 차단한다.
#   관련: https://pubs.opengroup.org/onlinepubs/9699919799/functions/rename.html, Martin Kleppmann(DDIA), test_fault_injection.py(FI-2/FI-4)
#   개념: 원자성
# 4 O_CREAT|O_EXCL|O_NOFOLLOW 배타 생성
#   설명: new 명령 병렬 실행 시 조상 심링크를 사전 차단하고 커널 수준에서 정확히 1개 프로세스만 생성에 성공하고 나머지는 FileExistsError로 안전 거절된다.
#   관련: https://pubs.opengroup.org/onlinepubs/9699919799/functions/open.html, CWE-59, CWE-367, test_concurrency_toctou.py::TestConcurrencyAndToctou::test_ct3_parallel_new_exclusive_create_exactly_one_wins
#   개념: 배타적 파일 생성
