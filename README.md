---
title: source-header
description: 소스 파일 머리 주석 YAML 헤더와 4절 주석·본문 노트 표식의 규칙 및 유지 도구
authors: [coralstay]
license: AGPL-3.0-only
status: draft
task: TASK-1
created_date: '2026-10-31'
updated_date: '2026-12-19'
---

# source-header

- **소개**: 프로젝트 상태·소스 관리의 단일 정본(Single Source of Truth)을 소스 파일 자체의 머리 주석 YAML 헤더와 4절 주석(`[왜]`·`[동작]`·`[확인]`·`[한계]`)에 두고, 형식·규칙 검사(`H001`~`L2`), `git` 이력 기반 메타데이터 유도, 커밋 전 `updated_date` 자동 갱신을 수행하는 명령줄 도구입니다.
- **실측 · 특징**: 외부 의존성 없이 Python 3.9 이상 표준 라이브러리와 `git`만으로 동작하며, 5계층 Clean Architecture(`source_header_core/`)와 하위 호환 Strangler Facade(`source-header.py`)로 분리되어 있습니다. `JSON`/`NDJSON` 파이프 입출력, `POSIX` 원자적 파일 치환(`O_NOFOLLOW`·`O_EXCL`), 선형 동적 계획법 글롭 매처를 제공합니다.
- **설치 · CLI**: `~/githubs/bin/source-header` (`lint` · `init` · `fix` · `status` · `new` · `hook pre-commit` · `--version`/`-V`) · [상세 사용법 및 규칙 (`docs/GUIDE.md`)](docs/GUIDE.md)
- **설계 · 운영 문서**: [상세 가이드 · 아키텍처 · CLI · 보안 경계 (`docs/GUIDE.md`)](docs/GUIDE.md) · [언어별 템플릿 (`templates/`)](templates/) · [전체 문서 (`docs/`)](docs/)
- **실측 · 근거**: [표준 검증 리포트 (`VERIFICATION.md`)](docs/docsync/VERIFICATION.md) · [사실 원장 (`facts.v1.json`)](docs/docsync/facts.v1.json) · [증거 매니페스트 (`evidence.v1.json`)](docs/docsync/evidence.v1.json)

---

## 1. 핵심 구조

```mermaid
flowchart LR
    CLI["CLI 진입점 및 파사드\nsource-header.py · cli.py"] --> Services["유스케이스 서비스\nlint · init · fix · status · new · hook"]
    Services --> Rules["순수 규칙 엔진\nRuleEngine (H001~L2)"]
    Services --> Codec["코덱 · 워크스페이스 · 파이프\ncodec · workspace · pipe_io"]
    Services --> Adapters["POSIX · Git · 시계 어댑터\nfs_adapter · git_adapter · clock_adapter"]
    Rules --> Model["Layer 0 불변 도메인 모델\nmodel · frontmatter_compat · spdx"]
    Codec --> Model
```

| 계층 | 담당 모듈 | 역할 |
| :--- | :--- | :--- |
| **Layer 0 순수 도메인** | `model.py`, `frontmatter_compat.py`, `spdx.py` | 스키마 상수, 깊은 불변 값 객체, `agile-hooks` 호환 프론트매터 파서, SPDX 식 검증 |
| **Layer 1 코덱 · 탐색 · 파이프** | `codec.py`, `workspace.py`, `pipe_io.py`, `ports.py` | 언어별 주석 접두사(`#`, `//`, `--`, `.md`) 코덱, `.source-header.json` 검증·글롭 매처, `JSON`/`NDJSON` 파이프 |
| **Layer 2 순수 규칙 엔진** | `rules/engine.py`, `schema_rules.py`, `lifecycle_rules.py`, `license_rules.py`, `freshness_rules.py`, `comment_rules.py` | 필수·중복(`F006`)·상태 전이·라이선스(`L1`/`L2`)·최신성(`B8`)·4절(`Q001`)·노트 표식(`N001`) 무상태 검사 |
| **Layer 3 서비스 · 어댑터** | `services.py`, `adapters/fs_adapter.py`, `git_adapter.py`, `clock_adapter.py`, `env_adapter.py` | 유스케이스 조율, `O_NOFOLLOW`/`O_EXCL` 원자 치환, 원시 바이트 `git` 게이트웨이, 고정 시계 |
| **Layer 4 진입점 · 파사드** | `cli.py`, `cli_runtime.py`, `source-header.py` | `argparse` 검증, `NO_COLOR`/`SIGPIPE` 처리, PEP 562 지연 재수출, `~/githubs/bin/source-header` 진입점 |

```python
# ---
# title: example
# description: 파일 머리 주석 YAML 헤더와 4절 주석 최소 예시
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] 겪은 문제와 배경
# [동작] 입력 → 처리 → 출력
# [확인] 테스트·실측 근거
# [한계] 적용 경계와 남은 한계
```

헤더 문법, 4절(`[왜]`·`[동작]`·`[확인]`·`[한계]`) 사실 기록 원칙, 전체 규칙 표 22종, `status` 전이, 본문 노트 표식(`---- N`)·기존 주석 변환, `ruff` `ERA001` 충돌 해결은 [docs/GUIDE.md](docs/GUIDE.md)에 수록되어 있습니다.

---

## 2. 저장소 구조

```text
source-header/
├── source-header.py           # 실행 진입점 및 하위 호환 Strangler Facade (~/githubs/bin/source-header 대상)
├── source_header_core/        # 5계층 Clean Architecture 핵심 패키지 (모델·코덱·규칙·서비스·어댑터·CLI)
├── templates/                 # 6개 언어별 표준 YAML 머리말·4절·본문 노트 템플릿
├── test_*.py                  # 규칙·적대적 입력·아키텍처 피트니스·AST 변이·보안·CLI 및 파이프 계약 테스트
├── docs/                      # 상세 가이드(GUIDE.md) 및 docsync 검증 산출물(docsync/)
├── .source-header.json        # 대상 포함·제외 글롭 및 opt-in pre-commit 훅 설정
└── LICENSE                    # GNU Affero General Public License v3.0 전문
```

---

## 3. 빠른 시작

```sh
source-header --version                       # 버전 출력(-V 동일) 후 exit 0
source-header lint --strict .                 # 전체 규칙·모르는 필드·4절·표식 엄격 검사
source-header lint --strict --json .          # RFC 8259 JSON 봉투(schema_version=1) 출력
source-header init .                          # 헤더 없는 파일에 git 이력 기반 헤더 삽입(멱등)
source-header fix --staged                    # 본문이 바뀐 staged 파일의 updated_date 갱신 후 재-stage
source-header status --format ndjson .        # 헤더 요약(STATUS·FILE·TASK·UPDATED) 스트리밍 출력
source-header new pkg/tool.py --title tool    # 헤더와 4절 뼈대가 채워진 새 파일 생성
source-header hook pre-commit                 # git pre-commit 진입점: fix --staged → lint --staged
```

- **종료 코드**: `0` 통과, `1` 규칙 위반·실행 오류, `2` 인자·`.source-header.json` 설정·경로·권한 오류(`USAGE_OR_CONFIG_ERROR`, `exit 2`), `130` `SIGINT` 중단, `141` `SIGPIPE` 조기 종료.
- **자체 검증**: `python3 -B -m unittest -q`, `ruff check .`, `python3 source-header.py lint --strict .`, `docsync check . --strict`.

---

## 4. 문서 지도

| 문서 | 경로 | 내용 |
| :--- | :--- | :--- |
| **상세 규격 및 사용 가이드** | [`docs/GUIDE.md`](docs/GUIDE.md) | 5계층 아키텍처, 헤더·4절 문법, 전체 규칙 표(`H001`~`L2`), `status` 전이, CLI·파이프·훅·`.source-header.json`·`.mailmap`, 본문 노트 표식·주석 변환, `ruff` `ERA001` 충돌, 보안 경계 |
| **표준 검증 리포트** | [`docs/docsync/VERIFICATION.md`](docs/docsync/VERIFICATION.md) | `docsync v2` 표준 기계 실측 검증 리포트 |
| **사실 원장 · 증거 매니페스트** | [`docs/docsync/facts.v1.json`](docs/docsync/facts.v1.json) · [`evidence.v1.json`](docs/docsync/evidence.v1.json) | `docsync` 오프라인 결정론 사실 원장과 `SHA-256` 증거 매니페스트 |
| **언어별 시작 템플릿** | [`templates/`](templates/) | `python.py`, `shell.sh`, `typescript.ts`, `go.go`, `sql.sql`, `markdown.md` 표준 시작 파일 |
| **전체 문서 디렉터리** | [`docs/`](docs/) | 상세 가이드 및 `docsync` 산출물 디렉터리 |
| **라이선스 전문** | [`LICENSE`](LICENSE) | GNU Affero General Public License v3.0 원문 |

---

## 5. 적용 경계 및 라이선스

- **적용 경계**: 외부 패키지 없이 Python 3.9 이상 표준 라이브러리와 `git`만 사용합니다(`dev-toolchain decision-26`). `JSON`·lock 파일 등 주석을 지원하지 않는 형식은 대상에서 제외하며, 마크다운(`.md`)과 설정 파일(`.toml`·`.yml`·`.yaml`)은 4절(`Q001`) 검사 대상이 아닙니다. 저장소 `core.hooksPath` 훅 설치는 `coding-agent-git-commit-tool`에 위임하며, 별도 CI/CD 워크플로 파일 없이 로컬 훅과 `unittest`·`ruff`·`arch-fitness`로 검증합니다.
- **라이선스**: `AGPL-3.0-only`. 전문은 [LICENSE](LICENSE)에 있으며(GNU Affero General Public License v3.0 원문), 이 저장소의 모든 소스·문서 파일 헤더는 `AGPL-3.0-only`를 사용합니다. 저장소 `LICENSE`와 헤더 `license` 계열이 다르면 `L2` 경고를 출력합니다.
