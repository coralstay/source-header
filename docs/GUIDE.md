---
title: source-header-guide
description: source-header 아키텍처·헤더 문법·4절 주석·전체 규칙 표·status 전이·CLI 및 파이프 계약·본문 노트 표식·린터 충돌·보안 경계 정본 안내서
authors: [coralstay, ai-antigravity]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# source-header 상세 가이드

<!-- [왜] 루트 README.md를 통일 가독성 규격(5단 요약·5절·185줄 이하)으로 유지하면서 헤더 문법·4절 규칙·전체 진단 코드 표·CLI 및 파이프 계약·본문 노트 표식·린터 충돌·보안 경계를 손실 없이 보존한다. -->
<!-- [동작] source-header의 5계층 Clean Architecture 구성, 확장자별 헤더·4절·본문 노트 표식 문법, 전체 규칙 표(H001~L2), status 전이, CLI·파이프·pre-commit 훅·설정·보안 경계를 정본으로 기술한다. -->
<!-- [확인] ~/githubs/bin/source-header lint --strict docs/GUIDE.md, ~/githubs/bin/docsync check . --strict, python3 -B -m unittest test_source_header.py test_round3_regressions.py 로 검증한다. -->
<!-- [한계] Python 3.9 이상 표준 라이브러리와 git 범위의 동작만 다루며, 저장소 훅 설치(core.hooksPath)는 coding-agent-git-commit-tool에 위임한다. -->

루트 요약 문서는 [README.md](../README.md)에 있으며, 이 문서는 `source-header`의 전체 규격과 상세 사용법을 담는다.

## 아키텍처 및 계층 구조

프로젝트 상태 관리와 간단한 소스 코드 관리의 단일 정본(Single Source of Truth)은 **소스 파일 자체와 그 머리 주석**이다.
`source-header`는 파일 맨 위 주석 안의 YAML 헤더(Backlog.md 필드 관례)를 검사하고, `git`에서 알 수 있는 값을 채우며, 커밋 시 `updated_date`를 맞춘다.

- 핵심 로직은 5계층 Clean Architecture 패키지(`source_header_core/`)로 분리되어 있고, `source-header.py`가 실행 진입점 및 하위 호환 Strangler Facade 역할을 한다.
- 외부 의존성 없이 Python 3.9 이상 표준 라이브러리와 `git`만 쓴다(`dev-toolchain decision-26`).
- 루트 패키지 `source_header_core/__init__.py`는 PEP 562 `__getattr__` 지연 재수출을 사용해 Layer 0 모듈(`model.py`, `frontmatter_compat.py`)을 임포트할 때 `argparse`·`subprocess`·`tempfile`이 함께 적재되지 않도록 격리한다.
- 헤더 파서(`source_header_core/frontmatter_compat.py`)는 `agile-hooks` `scripts/work_order.py`의 `parse_frontmatter` 사본 규약을 따르며, 원본과 동일한 결과를 내는지 테스트가 확인한다.
- 이 저장소의 라이선스는 [LICENSE](../LICENSE)(GNU Affero General Public License v3.0 원문)이며, 모든 소스 파일 헤더는 `AGPL-3.0-only`를 쓴다.

| 계층 | 모듈 | 역할 |
| :--- | :--- | :--- |
| Layer 0 순수 도메인 모델 | `model.py`, `frontmatter_compat.py`, `spdx.py` | 스키마 상수, 깊은 불변 값 객체(`HeaderBlock`, `Finding`, `ExitCode`), 프론트매터 파서, SPDX 식 검증 |
| Layer 1 코덱 · 워크스페이스 · 파이프 | `codec.py`, `workspace.py`, `pipe_io.py`, `ports.py` | 주석 접두사 코덱, `.source-header.json` 검증·선형 동적 계획법 글롭 매처, `JSON`/`NDJSON` 파이프 입출력, 포트 인터페이스 |
| Layer 2 순수 규칙 엔진 | `rules/engine.py`, `schema_rules.py`, `lifecycle_rules.py`, `license_rules.py`, `freshness_rules.py`, `comment_rules.py` | 무상태 `RuleEngine`과 22종 린트 규칙(`H001`~`L2`) |
| Layer 3 서비스 · 어댑터 | `services.py`, `adapters/fs_adapter.py`, `git_adapter.py`, `clock_adapter.py`, `env_adapter.py` | `lint`·`init`·`fix`·`status`·`new`·`hook` 유스케이스 서비스 및 POSIX 파일시스템·Git·고정 시계·환경 어댑터 |
| Layer 4 CLI 진입점 · 파사드 | `cli.py`, `cli_runtime.py`, `source-header.py` | `argparse` 인자 검증, `NO_COLOR`/`SIGPIPE` 처리, `~/githubs/bin/source-header` 실행 진입점 및 하위 호환 파사드 |

## 헤더 형식

shebang·encoding 줄 다음에, 언어의 주석 접두사를 붙인 `---` YAML 블록을 둔다. 닫는 `---` 뒤의 주석은 자유 서술(설계 메모)이다.

```python
#!/usr/bin/env python3
# ---
# title: source-header
# description: 소스 파일 머리 주석의 YAML 헤더를 검사·유지하는 도구
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# task: TASK-1
# created_date: '2026-10-31'
# updated_date: '2026-10-31'
# ---
# [설계 메모] 이후 자유 서술
```

| 접두사 | 확장자 |
| :--- | :--- |
| `#` | py sh bash yaml yml toml rb |
| `//` | js ts tsx jsx go rs java c h cpp hpp kt swift |
| `--` | sql lua |
| (없음) | md — 1번 줄의 일반 `---` 블록 |

그 밖의 형식(`JSON`, lock 파일 등 주석을 못 다는 파일)은 대상이 아니다.

- 값은 Backlog.md가 쓰는 YAML 부분집합이다: 스칼라, 따옴표 문자열, `[a, b]`, `- item` 블록 리스트.
- 날짜는 `YYYY-MM-DD` 또는 `YYYY-MM-DD HH:MM`(따옴표는 있어도 없어도 된다). 실존하는 날짜여야 한다.
- 헤더 안의 YAML 주석(` # ...`, `# ...` 줄)은 무시한다. 그래서 템플릿처럼 필드마다 설명을 달 수 있다. 값에 ` #`이 들어가야 하면 따옴표로 감싼다.
- `SPDX-License-Identifier:` 줄(REUSE 관례)은 헤더 필드로 써도, 헤더 바로 뒤 주석에 써도 된다. 없어도 되고, 있으면 `license`와 같아야 한다.

### 필드

| 필드 | 필수 | 형식 | 누가 채우나 |
| :--- | :--- | :--- | :--- |
| title | 필수 | str | 사람 (init은 파일 이름) |
| description | 필수 | str | 사람 (init은 비워 두고 F005 경고) |
| authors | 필수 | list | git 작성자 (init) |
| license | 필수 | SPDX 식 | 저장소 LICENSE (init), 없으면 `--license` 또는 NOASSERTION |
| status | 필수 | draft · review · published · deprecated · archived | 사람 |
| created_date | 필수 | date | 처음 추가된 커밋 날짜 (init) |
| updated_date | 필수 | date | 본문이 바뀐 커밋 날짜 (fix --staged) |
| task | 선택 | str | 사람 — Backlog.md 카드 ID |
| reviewers | 선택 | list | 사람 |
| reviewed_date · published_date · deprecated_date | 선택 | date | 사람 |
| superseded_by | 선택 | str | 사람 — 대신 쓸 파일 |
| labels | 선택 | list | 사람 |
| version | 선택 | str | 사람 |
| upstream | 선택 | str | 사람 — 외부에서 가져온 파일의 출처 |

`render`는 필드를 위 순서(`FIELD_ORDER`)로 쓰고, 모르는 필드는 그 뒤에 원래 순서대로 보존한다.

## 헤더 아래 4절

헤더는 파일이 무엇인지를 말한다. 그 바로 아래 4절은 **왜 만들었고, 어떻게 돌고, 어디까지 확인됐고, 무엇이 남았는지**를 말한다(`decision-1`, `TASK-44`). 카드와 커밋을 뒤지지 않고 파일만 열어도 이 네 가지를 알 수 있게 하려는 것이다.

| 절 | 쓰는 것 |
| :--- | :--- |
| `[왜]` | 에이전트(또는 업무)를 쓰며 실제로 겪은 불편 · 사고(카드 · 날짜), 기존 기능만으로 안 된 이유 |
| `[동작]` | 입력 → 처리 순서(검사 · 처리) → 출력(종료 코드 · 파일 · 메시지) |
| `[확인]` | 테스트 파일 · 개수 · 결과, 실측 · 실사용(카드 Notes 근거), 어디까지 검증됐나 |
| `[한계]` | 일부러 안 만든 것(선을 그은 곳), 남은 한계, 감수한 불편 |

```python
# ---
# title: backlog_commit_scope
# ...
# ---
# [왜] 상태 전환 커밋에 코드가 섞여 카드 이력을 따라갈 수 없었다(TASK-…).
#   기존 git 훅은 backlog 카드를 모른다.
# [동작] 입력: git commit 명령 · 대상 저장소 스테이징 → 처리: 규칙 1~5 →
#   출력: 통과(0) / 차단(2) + 사유
# [확인] test_backlog_commit_scope*.py, 커버리지 100%. 실전: TASK-42 충돌 병합
# [한계] cherry-pick · rebase 진행 중은 예외 없이 검사한다.
```

- **위치와 순서.** 닫는 헤더 줄 바로 다음 줄부터 `[왜]` → `[동작]` → `[확인]` → `[한계]` 순서로 쓴다. 이어지는 줄은 접두사 뒤에 두 칸을 더 들여쓴다. `[설계 메모]` 같은 자유 서술은 4절 뒤에 둔다.
- **대상.** 실행되는 소스 파일과 테스트 파일. md · 설정 파일(toml · yml · yaml)은 헤더만 둔다.
- **테스트 파일.** `[왜]` 지키는 규칙 · AC, `[동작]` 준비 → 실행 → 단언, `[확인]` 이 파일 자체와 마지막 실행 결과, `[한계]` 덮지 않는 경우.
- **사실만 쓴다.** 근거는 카드(Notes · final summary) · decision · 커밋 · 테스트다. 근거가 없으면 지어내지 않고 `[확인] 미검증 — <이유>`, `[한계] 알려진 한계 없음(YYYY-MM-DD 기준)`처럼 적는다.
- **검사.** `lint`가 4절(`Q001`)과 줄 끝 표식 번호(`N001`)를 본다. 처음엔 경고라 기존 저장소의 `lint` · `pre-commit` 결과를 바꾸지 않는다. 담당 저장소 적용이 끝나면 별도 카드로 오류로 올린다. `new`는 4절 자리를 채운 뼈대를 만든다(`[확인]`은 "미검증"으로 시작).

## 규칙

출력은 `path:line: level: message (code)`이고, 규칙 위반·실행 오류가 하나라도 있으면 `exit 1`, 잘못된 인자·`.source-header.json` 설정·경로·권한 오류(`ExitCode.USAGE_OR_CONFIG_ERROR`)면 `exit 2`, 정상이면 `exit 0`이다.

| 코드 | 수준 | 내용 |
| :--- | :--- | :--- |
| H001 | error | 헤더가 없다 |
| H002 | error | 헤더 블록이 닫히지 않았다 |
| F001 | error | 필수 필드 누락 |
| F002 | warning (`--strict`면 error) | 모르는 필드 |
| F003 | error | authors · reviewers · labels가 리스트가 아니다 |
| F004 | error | 스칼라여야 하는 필드가 리스트다 |
| F005 | error (description만 warning) | 필수 필드 값이 비었다 |
| F006 | error | 헤더 안에 같은 필드가 중복 선언됐다 |
| S001 | error | status가 정해진 다섯 값이 아니다 |
| D001 | error | 날짜 형식이 틀렸거나 없는 날짜다 |
| Q001 | warning (`--strict`면 error) | 헤더 바로 아래 4절([왜] [동작] [확인] [한계])이 없거나 순서가 틀렸다. md · toml · yml · yaml은 대상이 아니다 |
| N001 | warning (`--strict`면 error) | 줄 끝 `---- N` 표식이 1부터 위에서 아래로 연속이 아니거나 하단 노트와 1:1이 아니다 |
| B1 | error | review · published · deprecated · archived면 reviewers가 있어야 한다 |
| B2 | error | published면 reviewed_date와 published_date가 있어야 한다 |
| B3 | error | deprecated · archived면 deprecated_date와 superseded_by가 있어야 한다 |
| B4 | error | created ≤ reviewed ≤ published ≤ deprecated, created ≤ updated (날짜 단위 비교) |
| B5 | error | license가 SPDX 식별자 또는 AND/OR/WITH 식이 아니다 |
| B6 | error | upstream이 THIRD_PARTY_NOTICES.md에 적혀 있지 않다 |
| B8 | error | (`lint --staged`) 본문이 HEAD와 다른데 updated_date가 오늘이 아니다 |
| B9 | error | (`fix --staged`) 일부만 staged된 파일이라 고치지 않았다 |
| L1 | error | SPDX-License-Identifier 줄이 license와 다르다 |
| L2 | warning | license가 저장소 LICENSE와 다른 계열이다 (-only/-or-later 차이는 같은 계열) |

`B1`~`B9`는 `TASK-1` 카드의 비즈니스 규칙 번호와 같다. `B7`은 `init`이 값을 유도하는 규칙(`created_date` = 처음 추가된 커밋, `authors` = git 작성자, `license` = 저장소 `LICENSE`)이라 lint 코드가 없다.

SPDX 식별자는 흔히 쓰는 것만 도구 안 목록(`SPDX_IDS`)에 있다. 목록에 없는 라이선스는 `LicenseRef-<이름>`으로 쓴다. 저장소 `LICENSE` 감지는 `AGPL-3.0`, `LGPL`, `GPL-3.0/2.0`, `Apache-2.0`, `MPL-2.0`, `BSD-3/2-Clause`, `MIT`, `ISC`, `Unlicense` 본문 첫머리와 `SPDX-License-Identifier:` 줄을 본다.

## status 전이

| status | 뜻 | 들어가려면 |
| :--- | :--- | :--- |
| draft | 작성 중. 새 파일과 init의 기본값 | — |
| review | 검토 중 | reviewers (B1) |
| published | 검토를 마치고 쓰는 중 | reviewers, reviewed_date, published_date (B1, B2) |
| deprecated | 아직 있지만 쓰지 말 것 | reviewers, deprecated_date, superseded_by (B1, B3) |
| archived | 더 이상 유지하지 않음 | reviewers, deprecated_date, superseded_by (B1, B3) |

보통 흐름은 `draft → review → published → deprecated → archived`이고, 검토에서 되돌아가면 `review → draft`다. 도구는 전이 순서 자체를 막지 않고, 각 `status`에 필요한 필드와 날짜 순서(`B4`)만 검사한다.

## 사용법

```sh
source-header --version                # 버전 출력(-V 동일) 후 exit 0
source-header lint [paths...]          # 파일·디렉터리(재귀) 검사. 기본은 현재 디렉터리
source-header lint --strict .          # 모르는 필드·4절·표식도 오류
source-header lint --strict --json .   # RFC 8259 JSON 봉투(schema_version=1) 출력
source-header lint --staged            # 인덱스(git show :path)의 커밋될 내용 검사 + B8
source-header lint --since origin/main # CI: 그 ref 이후 바뀐 파일만
source-header lint --from-stdin        # stdin 파이프(줄·JSON·NDJSON)로 검사 경로 수신
source-header init [paths...] [--license SPDX]   # 헤더 없는 파일에 git 유도 헤더 삽입(멱등)
source-header fix --staged             # staged 파일의 updated_date를 오늘로 맞추고 다시 git add
source-header status [--status published] [--task TASK-1]   # STATUS·FILE·TASK·UPDATED 표
source-header status --format ndjson . # 레코드별 스트리밍 NDJSON 출력
source-header new path/to/file.py --title 이름 [--task TASK-1] [--description 설명] [--license SPDX]
source-header hook pre-commit          # git pre-commit 진입점: fix --staged → lint --staged
```

종료 코드: `0` 통과, `1` 규칙 위반·실행 오류, `2` 사용법·설정(`.source-header.json`)·경로·권한 오류(`USAGE_OR_CONFIG_ERROR`, `exit 2`), `130` `SIGINT` 중단, `141` `SIGPIPE` 조기 종료.

실행 파일은 `~/githubs/bin/source-header` → `../dev-tools/source-header/source-header.py` 심볼릭 링크다. `~/githubs/bin`을 `PATH`에 두면 어디서든 `source-header`로 부를 수 있다.

### 파이프 입출력 및 환경 변수 계약

- `lint` 출력 형식: `--format text|json` (`--json`은 `--format json` 별칭). `JSON` 출력은 `schema_version=1`, `tool="source-header"`, `verdict`, `summary`, `items` 봉투를 사용한다.
- `status` 출력 형식: `--format text|json|ndjson` (`--json`은 `--format json` 별칭). `ndjson`은 레코드마다 즉시 플러시한다.
- 표준 입력(`stdin`) 경로 수신: `lint`와 `status`는 `--from-stdin`(하위 호환 별칭 `--files-from -`)으로 일반 줄 경로, `JSON` 봉투 `items`, `NDJSON` 객체에서 `path`/`relative_path`를 추출한다. 빈 목록은 현재 디렉터리 전수 탐색이 아니라 대상 `0`건으로 처리한다.
- 상호 배타 검증: `lint`에서 `--staged`, `--since`, `--from-stdin`, `--files-from -`는 서로 조합할 수 없고, `--staged`/`--since`는 명시적 `paths` 인자와 함께 쓸 수 없다(`exit 2`).
- 환경 변수 `NO_COLOR`: 비어 있지 않은 값이 설정되거나 비-TTY 스트림이면 ANSI 제어문자를 출력하지 않는다.

### git pre-commit 훅 `source-header hook pre-commit`

- 저장소 루트에 `.source-header.json`이 없으면 아무것도 하지 않고 `exit 0`이다(opt-in, `B2`). 헤더를 도입한 저장소만 빈 `{}`라도 이 파일을 두면 된다.
- 있으면 `fix --staged`를 먼저 돌린다. `fix`가 실패하면(예: 일부만 staged된 파일, `B9`) `lint`를 돌리지 않고 그 exit 코드로 끝낸다(`B1`).
- `fix`가 성공하면 `lint --staged`를 돌리고 그 exit 코드를 돌려준다. 오류가 있으면 `1`이라 커밋이 막힌다.

저장소에 훅을 거는 일은 이 도구가 하지 않는다. `coding-agent-git-commit-tool`의 `.githooks` 디스패처(`core.hooksPath`)가 `pre-commit.d/20-source-header`에서 이 명령을 부른다.

### 대상 선택 `.source-header.json`

저장소 루트에 두면 대상 파일을 거른다. 글롭은 저장소 기준 경로 전체에 맞춘다. `**`는 `/`를 넘고(`**/`는 0단계도 포함), `*`·`?`는 넘지 않는다.

```json
{ "include": ["src/**", "*.py"], "exclude": ["src/generated/**"] }
```

- 키가 있으면 그 키의 기본값을 대체한다. `.git`은 언제나 제외한다.
- 기본값: `include` `**`, `exclude` `**/node_modules/**`, `**/.venv/**`, `**/venv/**`, `**/__pycache__/**`, `**/opensource/**`, `**/.opensource/**`, `**/backlog/**` 및 격리 백업 확장자 파일·디렉터리(`source_header_core/model.py`의 `DEFAULT_EXCLUDE` 정의).
- 어느 경우든 주석 접두사를 아는 확장자만 대상이다.

### fix가 하는 일과 하지 않는 일

- 본문(헤더를 뺀 나머지)이 `HEAD`와 다르거나 `HEAD`에 없는 새 파일이면 `updated_date`를 오늘로 바꾼다(`B8`). 헤더만 바뀐 경우는 그대로 둔다. 기존 값에 `HH:MM`이 있었으면 지금 시각까지 쓴다.
- `updated_date` 줄 하나만 바꾸므로 다른 줄과 줄 끝 설명 주석은 그대로다.
- 일부만 staged된 파일(작업 트리에 stage하지 않은 변경이 더 있는 파일)은 고치지 않고 `B9` 오류로 `exit 1`이다. 고친 뒤 `git add`하면 stage하지 않은 변경까지 커밋에 섞이기 때문이다.

### authors와 `.mailmap`

`init`·`new`의 `authors`는 `git mailmap`을 거친 이름이다(`git log --use-mailmap --format=%aN`, 추적 안 된 파일의 `git` 사용자는 `git check-mailmap`). 도구가 `.mailmap`을 직접 읽지 않고 `git`에 맡기므로 저장소의 `.mailmap`뿐 아니라 `mailmap.file`·`mailmap.blob` 설정도 그대로 따른다. 같은 사람이 여러 이름으로 나오면 처음 등장한 순서로 한 번만 쓴다.

계정 이름이 바뀌어 옛 커밋에 옛 이름·이메일이 남아 있으면 저장소 루트 `.mailmap`에 정규 이름으로 묶는다.

```text
# 정규 이름 <정규 이메일>  옛 이름 <옛 이메일>
new-name <new-name@example.com> old-me <old-me@example.com>
new-name <new-name@example.com> <12345+old-name@users.noreply.github.com>
```

저장소마다 두기 싫으면 `git config --global mailmap.file ~/.mailmap`으로 한 파일을 함께 쓴다.

## 본문 노트 표식

헤더가 파일 전체를 설명한다면, 본문 노트 표식은 **중요한 코드 줄 몇 곳**을 설명한다. 줄 끝에는 번호만 달고, 설명은 파일 맨 아래 노트 구역에 모은다. 그래야 코드 줄이 길어지지 않고, 설명을 한 곳에서 읽을 수 있다. 표식 번호의 연속 · 노트 1:1은 `lint`의 `N001`이 검사한다(기본 경고).

### 표식 형식

중요한 코드 줄의 **맨 끝**에 `<코드>  <접두사> ---- N`을 단다. `N`은 번호만 쓴다(제목·설명을 줄 끝에 쓰지 않는다). 접두사는 [헤더 형식](#헤더-형식)의 확장자 표를 그대로 쓴다.

| 접두사 | 표식 예 | 확장자 |
| :--- | :--- | :--- |
| `#` | `run()  # ---- 1` | py sh bash yaml yml toml rb |
| `//` | `run()  // ---- 1` | js ts tsx jsx go rs java c h cpp hpp kt swift |
| `--` | `select 1  -- ---- 1` | sql lua |

`md`는 대상이 아니다(문서는 본문이 곧 설명이다). 닫는 헤더 줄 `# ---`는 파일 맨 위에만 있고 표식은 항상 코드 뒤에 붙으므로 서로 섞이지 않는다(`test_source_header.py`의 23#3 테스트가 확인).

### 하단 노트 구역

파일 맨 아래에 구분선 `<접두사> ======== 노트 ========`를 두고, 그 아래에 번호마다 한 항목을 쓴다.

```text
<접두사> N 제목
<접두사>   설명: 이 줄이 왜 이렇게 생겼는지, 무엇을 지키는지
<접두사>   관련: 함께 읽을 파일·카드·결정 (경로, TASK-N, decision-N)
<접두사>   개념: 이 줄에 쓰인 개념·용어 (멱등, SSOT 등)
```

- 항목은 `N 제목` 줄 하나와, 두 칸 들여쓴 `설명:` · `관련:` · `개념:` 줄로 이뤄진다. 순서는 이 순서대로이고, 없는 항목은 줄을 생략한다.
- 설명이 길면 `설명:` 줄을 이어 쓰되 같은 들여쓰기(`<접두사>   `)를 유지한다.
- 표식과 노트는 일대일이다. 본문에 `---- N`이 있으면 노트에 `N 제목`이 있고, 그 반대도 같다.

### 번호 규칙

- 번호는 파일 안에서 **1부터 연속**이다. 건너뛰거나 겹치지 않는다.
- 위에서 아래로 읽는 순서대로 매긴다. 중간에 표식을 넣거나 빼면 뒤 번호와 노트를 함께 다시 매긴다.
- 번호는 파일마다 새로 시작한다. 다른 파일의 번호와 무관하다.
- 중요한 곳에만 단다: 진입점, 불변식, 자명하지 않은 결정, 외부 연동. 줄마다 달지 않는다.
- 표식은 소스 파일에만 다는 것이 기본이고, 테스트 파일은 헤더만 둔다. 이 도구 자신의 테스트 파일처럼 표식을 일부러 다는 예외는 허용하되, 그때도 번호 연속과 노트 1:1은 지킨다.

### 예시

```python
def main() -> int:
    args = parse_args()
    root = repo_root()  # ---- 1
    return run(args, root)  # ---- 2


# ======== 노트 ========
# 1 저장소 루트 기준
#   설명: 모든 경로는 cwd가 아니라 git 루트 기준으로 푼다. 하위 디렉터리에서 불러도 같은 결과여야 한다.
#   관련: README.md, TASK-4
#   개념: 불변식
# 2 종료 코드가 곧 결과
#   설명: 0이면 통과, 1이면 오류. 훅이 이 값으로 커밋을 막는다.
```

`templates/`의 다섯 언어 템플릿에도 같은 모양의 예시가 있다.

### 기존 주석 변환

이미 주석이 있는 파일도 같은 포맷으로 바꾼다. 기준은 **정보를 버리지 않는다**는 것이다. 옮길 곳이 없는 정보는 지우지 말고 노트의 `설명:`으로 옮긴다.

| 기존 주석 | 옮길 곳 |
| :--- | :--- |
| `@path` 배너 (저장소 기준 경로) | 프론트매터 `title`에 경로를 그대로 쓴다 |
| `@file` 배너 (파일 이름) | `@path`의 마지막 이름과 같으면 `title`에 이미 있으므로 따로 적지 않는다. 다르면(예: 풀어쓴 긴 이름) 닫는 `---` 뒤 `[설계 메모]`에 옮긴다 |
| `@book` · 설명 배너 (파일이 하는 일) | 프론트매터 `description` 한 줄. 길면 첫 문장만 `description`에, 나머지는 닫는 `---` 뒤 `[설계 메모]` 자유 서술에 둔다 |
| `@author` · `@license` · `@created` · `@version` 따위 | 대응하는 프론트매터 필드(`authors` · `license` · `created_date` · `version`) |
| 코드 줄 옆·위의 설명 주석 | 그 줄 끝에 `---- N` 표식, 설명은 하단 노트의 `설명:` |
| 주석에 적힌 참조(파일·카드·링크) | 노트의 `관련:` |
| 주석에 적힌 용어 풀이 | 노트의 `개념:` |
| 자명한 주석(코드를 그대로 읽어 주는 것), TODO·ruff·type 지시 주석 | 변환 대상이 아니다. 지시 주석(`# noqa`, `# type:` 등)은 그대로 둔다 |

순서는 이렇다.

1. 배너의 정보를 프론트매터로 옮기고 배너를 지운다(`source-header init`이 만든 헤더를 채운다).
2. 남은 설명 주석 중 중요한 것(진입점, 불변식, 자명하지 않은 결정, 외부 연동)만 골라 줄 끝 표식 + 하단 노트로 바꾼다. 위에서부터 1, 2, 3 순으로 번호를 매긴다.
3. 중요하지 않은 주석은 없애되, 정보가 있으면 가까운 노트의 `설명:`에 합친다.
4. 변환 전후로 코드 동작이 같은지(테스트·lint)를 확인한다. 주석만 바꾸는 변경이라 코드 줄은 표식 외에는 바뀌지 않아야 한다.

## 린터와의 충돌

ruff에서 `ERA` 규칙 묶음을 고르면(`select`에 `ERA` 또는 `ERA001`) 이 헤더와 노트가 오류로 잡힌다. ERA001은 **주석 처리된 코드**를 찾는 규칙인데, 프론트매터 줄(`# title: ...`)은 타입 주석이 붙은 코드(`title: ...`)처럼 파싱되고, 하단 노트(`# 1 제목`)도 코드 조각처럼 보이기 때문이다.

실제 사례: `doctree`에 헤더와 노트를 적용하자 `main`에서 0이던 `ERA001`이 **306개**가 됐다(헤더만으로 268개, 노트에서 38개). `ERA`를 고르지 않은 다른 저장소는 영향이 없었다.

해결은 헤더가 있는 경로의 `ERA001`만 끄는 것이다. `pyproject.toml`에 이렇게 쓴다(`doctree`에 커밋한 설정 그대로, 커밋 `3304c28`).

```toml
[tool.ruff.lint.per-file-ignores]
"src/**/*.py" = ["ERA001"]
"tests/**/*.py" = ["ERA001"]
```

이 설정을 넣은 뒤 `doctree`에서 `ruff check src tests`가 통과했고 테스트 282개도 통과했다.

대가: 그 경로에서는 진짜 주석 처리된 코드도 `ERA001`이 더는 잡아 주지 않는다. 헤더 때문에 규칙을 통째로 포기하는 셈이므로, 경로를 `src`와 `tests`처럼 필요한 곳으로만 좁힌다.

## 템플릿

[templates/](../templates/)에 언어별 시작 파일이 있다(`python.py`, `shell.sh`, `typescript.ts`, `go.go`, `sql.sql`, `markdown.md`). 필드마다 `# 필수 · date · ...` 꼴의 설명 주석이 붙어 있고, 선택 필드는 주석 처리돼 있다. 복사해서 값만 바꿔 쓰면 된다.

## 보안 및 입출력 경계

- **POSIX 파일시스템 보호 (`adapters/fs_adapter.py`)**: 조상 심볼릭 링크를 차단하고 `O_RDONLY|O_NONBLOCK|O_NOFOLLOW`와 `fstat(S_ISREG)`로 정규 파일만 읽는다(`CWE-59`/`CWE-367`). 파일 수정은 동일 디렉터리 임시 파일·`fsync`·사전 `SHA-256` 해시 재검증·`os.replace`로 원자 치환하며, 신규 파일은 `O_CREAT|O_EXCL|O_NOFOLLOW`로 배타 생성한다. `.git` 내부 경로와 저장소 경계 외부 쓰기를 거부한다.
- **설정·글롭·입력 방어 (`workspace.py`, `pipe_io.py`, `cli.py`, `model.py`)**: `.source-header.json`은 `RFC 8259` 중복 키와 허용 목록 외 키를 차단한다. 글롭 매칭은 선형 동적 계획법(Dynamic Programming)으로 구현해 정규식 서비스 거부(Regular Expression Denial of Service)를 방지한다. `stdin` 파이프 입력은 최대 `2 MiB`(2,097,152 바이트)로 제한하며, 유니코드 서러게이트(`RFC 3629`)·`NUL` 바이트(`CWE-20`)·터미널 제어문자(`CWE-117`/`CWE-150`)를 거부하거나 정화한다.
- **Git 바이트 게이트웨이 (`adapters/git_adapter.py`)**: 모든 `git` 호출을 `text=False` 원시 바이트로 수행해 `CRLF`와 비-`UTF-8` 바이트를 보존한다. `--raw --diff-filter=ACMRT -z`로 정규 파일(`100644`/`100755`)만 선별하고, 스테이지 0(`:0:<path>`)과 `--` 옵션 경계를 명시한다.

## 개발

```sh
python3 -B -m unittest -q
uvx --with pytest pytest -q -p no:cacheprovider
ruff check .
python3 source-header.py lint --strict .
docsync check . --strict
```

## 라이선스

AGPL-3.0-only. 전문은 [LICENSE](../LICENSE)에 있다(형제 저장소 `claude-code-agile-hooks`의 `LICENSE`와 같은 GNU Affero General Public License v3.0 원문).

이 저장소의 소스 파일 헤더는 `license: AGPL-3.0-only`를 쓴다. `source-header lint`는 저장소 `LICENSE`에서 `AGPL-3.0`을 감지해 헤더의 `license`와 계열이 다르면 `L2` 경고를 낸다.
