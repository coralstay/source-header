# ---
# title: source_header_core
# description: PEP 562 지연 재수출을 제공하는 source-header 5계층 Clean Architecture 핵심 패키지 진입점
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 source_header_core/__init__.py가 최상위에서 모든 하위 계층(cli · adapters · services · rules)을 즉시
#   임포트(eager mega-barrel)해 Layer 0 모듈(model · frontmatter_compat)만 불러와도 argparse · subprocess · tempfile이
#   함께 적재되고 계층 격리가 깨졌다(Neal Ford, 소프트웨어 아키텍처 The Hard Parts; Tom Hombergs, 만들면서 배우는 클린 아키텍처).
#   PEP 562 모듈 __getattr__ 지연 재수출로 전환해 5계층 임포트 격리를 100% 보장한다.
# [동작] 입력: `from source_header_core import <symbol>` 또는 하위 모듈 직접 임포트 → 처리: 하위 모듈 임포트 시
#   외부 계층 적재 0건, 루트 속성 접근 시에만 요청 심볼의 원 소속 모듈을 importlib로 지연 로드 → 출력: 공개 심볼.
# [확인] test_architectural_fitness.py(신규 프로세스 Layer 0 격리 임포트 · SDP 무역전 · arch-fitness --strict) 및
#   test_round2_regressions.py로 검증한다.
# [한계] Python 3.9+ 표준 라이브러리만 사용한다(dev-toolchain decision-26). 내부 모듈은 항상 원 소속 하위 모듈을 직접 참조한다.
"""PEP 562 지연 재수출을 제공하는 source-header 5계층 Clean Architecture 핵심 패키지 진입점."""

from __future__ import annotations

import importlib

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "COMMENT_PREFIX": ("source_header_core.model", "COMMENT_PREFIX"),
    "CONFIG_NAME": ("source_header_core.model", "CONFIG_NAME"),
    "DATE_FIELDS": ("source_header_core.model", "DATE_FIELDS"),
    "DATE_RE": ("source_header_core.model", "DATE_RE"),
    "DEFAULT_EXCLUDE": ("source_header_core.model", "DEFAULT_EXCLUDE"),
    "DEFAULT_INCLUDE": ("source_header_core.model", "DEFAULT_INCLUDE"),
    "DEFAULT_RULES": ("source_header_core.rules.engine", "DEFAULT_RULES"),
    "ENCODING_RE": ("source_header_core.model", "ENCODING_RE"),
    "FIELD_ORDER": ("source_header_core.model", "FIELD_ORDER"),
    "HOOKS": ("source_header_core.model", "HOOKS"),
    "KEY_RE": ("source_header_core.frontmatter_compat", "KEY_RE"),
    "LICENSE_REF_RE": ("source_header_core.spdx", "LICENSE_REF_RE"),
    "LICENSE_SIGNATURES": ("source_header_core.spdx", "LICENSE_SIGNATURES"),
    "LIST_FIELDS": ("source_header_core.model", "LIST_FIELDS"),
    "NOTES_DIVIDER": ("source_header_core.model", "NOTES_DIVIDER"),
    "OPTIONAL": ("source_header_core.model", "OPTIONAL"),
    "REQUIRED": ("source_header_core.model", "REQUIRED"),
    "SECTION_EXEMPT": ("source_header_core.model", "SECTION_EXEMPT"),
    "SECTION_SKELETON": ("source_header_core.model", "SECTION_SKELETON"),
    "SECTION_TAGS": ("source_header_core.model", "SECTION_TAGS"),
    "SHEBANGS": ("source_header_core.model", "SHEBANGS"),
    "SPDX_EXCEPTIONS": ("source_header_core.spdx", "SPDX_EXCEPTIONS"),
    "SPDX_IDS": ("source_header_core.spdx", "SPDX_IDS"),
    "SPDX_KEY": ("source_header_core.model", "SPDX_KEY"),
    "SPDX_TOKEN_RE": ("source_header_core.spdx", "SPDX_TOKEN_RE"),
    "STATUSES": ("source_header_core.model", "STATUSES"),
    "ColorPolicy": ("source_header_core.cli_runtime", "ColorPolicy"),
    "ConfigError": ("source_header_core.model", "ConfigError"),
    "DocumentSnapshot": ("source_header_core.model", "DocumentSnapshot"),
    "DocumentStatus": ("source_header_core.model", "DocumentStatus"),
    "DuplicateKeyOccurrence": ("source_header_core.model", "DuplicateKeyOccurrence"),
    "Finding": ("source_header_core.model", "Finding"),
    "FixRequest": ("source_header_core.services", "FixRequest"),
    "FixService": ("source_header_core.services", "FixService"),
    "FrozenSystemClock": ("source_header_core.adapters.clock_adapter", "FrozenSystemClock"),
    "GitGateway": ("source_header_core.adapters.git_adapter", "GitGateway"),
    "Header": ("source_header_core.model", "Header"),
    "HeaderBlock": ("source_header_core.model", "HeaderBlock"),
    "HookService": ("source_header_core.services", "HookService"),
    "InitRequest": ("source_header_core.services", "InitRequest"),
    "InitService": ("source_header_core.services", "InitService"),
    "LintContext": ("source_header_core.model", "LintContext"),
    "LintOptions": ("source_header_core.model", "LintOptions"),
    "LintRequest": ("source_header_core.services", "LintRequest"),
    "LintService": ("source_header_core.services", "LintService"),
    "LocalFileSystem": ("source_header_core.adapters.fs_adapter", "LocalFileSystem"),
    "NewFileRequest": ("source_header_core.services", "NewFileRequest"),
    "NewFileService": ("source_header_core.services", "NewFileService"),
    "RuleEngine": ("source_header_core.rules.engine", "RuleEngine"),
    "Severity": ("source_header_core.model", "Severity"),
    "StatusRequest": ("source_header_core.services", "StatusRequest"),
    "StatusRow": ("source_header_core.model", "StatusRow"),
    "StatusService": ("source_header_core.services", "StatusService"),
    "SystemEnvironment": ("source_header_core.adapters.env_adapter", "SystemEnvironment"),
    "Target": ("source_header_core.model", "Target"),
    "WorkspaceConfig": ("source_header_core.workspace", "WorkspaceConfig"),
    "__version__": ("source_header_core.model", "__version__"),
    "build_default_dependencies": ("source_header_core.cli", "build_default_dependencies"),
    "build_parser": ("source_header_core.cli", "build_parser"),
    "comment_prefix_for": ("source_header_core.codec", "comment_prefix_for"),
    "compile_glob_pattern": ("source_header_core.workspace", "compile_glob_pattern"),
    "decode_document": ("source_header_core.codec", "decode_document"),
    "detect_repo_license": ("source_header_core.workspace", "detect_repo_license"),
    "discover_target_paths": ("source_header_core.workspace", "discover_target_paths"),
    "extract_body_without_header": ("source_header_core.codec", "extract_body_without_header"),
    "extract_header": ("source_header_core.codec", "extract_header"),
    "extract_section_tags": ("source_header_core.rules.comment_rules", "extract_section_tags"),
    "extract_spdx_families": ("source_header_core.spdx", "extract_spdx_families"),
    "find_header_start_index": ("source_header_core.codec", "find_header_start_index"),
    "find_unclosed_header_line": ("source_header_core.codec", "find_unclosed_header_line"),
    "format_current_timestamp_like": ("source_header_core.adapters.clock_adapter", "format_current_timestamp_like"),
    "insert_header": ("source_header_core.codec", "insert_header"),
    "iter_leading_comment_lines": ("source_header_core.rules.license_rules", "iter_leading_comment_lines"),
    "lint_document": ("source_header_core.rules.engine", "lint_document"),
    "local_today_iso": ("source_header_core.adapters.clock_adapter", "local_today_iso"),
    "parse_date": ("source_header_core.model", "parse_date"),
    "parse_frontmatter": ("source_header_core.frontmatter_compat", "parse_frontmatter"),
    "read_third_party_notices": ("source_header_core.workspace", "read_third_party_notices"),
    "render_header": ("source_header_core.codec", "render_header"),
    "render_scalar": ("source_header_core.codec", "render_scalar"),
    "render_value": ("source_header_core.codec", "render_value"),
    "replace_header_field": ("source_header_core.codec", "replace_header_field"),
    "run_cli": ("source_header_core.cli", "run_cli"),
    "run_with_clean_sigpipe": ("source_header_core.cli_runtime", "run_with_clean_sigpipe"),
    "strip_yaml_comment": ("source_header_core.codec", "strip_yaml_comment"),
    "valid_spdx": ("source_header_core.spdx", "valid_spdx"),
}

__all__ = [
    "COMMENT_PREFIX",
    "CONFIG_NAME",
    "DATE_FIELDS",
    "DATE_RE",
    "DEFAULT_EXCLUDE",
    "DEFAULT_INCLUDE",
    "DEFAULT_RULES",
    "ENCODING_RE",
    "FIELD_ORDER",
    "HOOKS",
    "KEY_RE",
    "LICENSE_REF_RE",
    "LICENSE_SIGNATURES",
    "LIST_FIELDS",
    "NOTES_DIVIDER",
    "OPTIONAL",
    "REQUIRED",
    "SECTION_EXEMPT",
    "SECTION_SKELETON",
    "SECTION_TAGS",
    "SHEBANGS",
    "SPDX_EXCEPTIONS",
    "SPDX_IDS",
    "SPDX_KEY",
    "SPDX_TOKEN_RE",
    "STATUSES",
    "ColorPolicy",
    "ConfigError",
    "DocumentSnapshot",
    "DocumentStatus",
    "DuplicateKeyOccurrence",
    "Finding",
    "FixRequest",
    "FixService",
    "FrozenSystemClock",
    "GitGateway",
    "Header",
    "HeaderBlock",
    "HookService",
    "InitRequest",
    "InitService",
    "LintContext",
    "LintOptions",
    "LintRequest",
    "LintService",
    "LocalFileSystem",
    "NewFileRequest",
    "NewFileService",
    "RuleEngine",
    "Severity",
    "StatusRequest",
    "StatusRow",
    "StatusService",
    "SystemEnvironment",
    "Target",
    "WorkspaceConfig",
    "__version__",
    "build_default_dependencies",
    "build_parser",
    "comment_prefix_for",
    "compile_glob_pattern",
    "decode_document",
    "detect_repo_license",
    "discover_target_paths",
    "extract_body_without_header",
    "extract_header",
    "extract_section_tags",
    "extract_spdx_families",
    "find_header_start_index",
    "find_unclosed_header_line",
    "format_current_timestamp_like",
    "insert_header",
    "iter_leading_comment_lines",
    "lint_document",
    "local_today_iso",
    "parse_date",
    "parse_frontmatter",
    "read_third_party_notices",
    "render_header",
    "render_scalar",
    "render_value",
    "replace_header_field",
    "run_cli",
    "run_with_clean_sigpipe",
    "strip_yaml_comment",
    "valid_spdx",
]


def __getattr__(name: str) -> object:
    """요청된 공개 심볼을 원 소속 하위 모듈에서 지연 적재한다."""
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    value = getattr(importlib.import_module(module_name), attribute_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """공개 지연 재수출을 포함한 패키지 속성 목록을 반환한다."""
    return sorted(set(globals()) | set(__all__))
