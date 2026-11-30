---
id: TASK-43
title: TASK-42 정리 테스트를 TASK-42 병합 시점에 고정한다 — 뒤의 정상 변경이 테스트를 깨지 않게
status: In Progress
assignee: []
created_date: '2026-11-30T00:03:00Z'
updated_date: '2026-11-30T00:09:00Z'
labels:
  - test
  - bug
dependencies: []
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## 배경
2026-11-30 TASK-26 · 27 · 28 을 유저 결정으로 To Do 로 되돌리고 주석 4절 규칙(decision-1) 카드를 시작하려 했는데, 커밋 전 테스트(testCommand)가 실패해 이 저장소의 모든 커밋이 막혔다.
test_backlog_cleanup.py(TASK-42)의 두 테스트가 비교 끝을 HEAD 로 잡고 있다:
- test_folded_work_is_untouched: task-28 · draft-14 가 정리 전(task/TASK-4 tip)과 HEAD 에서 같은지 — 유저가 TASK-28 상태를 바꾸면 깨진다
- test_cleanup_commits_touch_only_backlog: task/TASK-4 tip..HEAD 의 모든 커밋이 backlog/ 만 건드리는지 — 이후 코드를 바꾸는 커밋은 전부 깨진다
두 테스트가 지키려던 것은 "TASK-42 정리 작업이" backlog 만 건드렸고 TASK-28 · DRAFT-14 를 그대로 뒀다는 사실이다. 끝을 TASK-42 병합 커밋(31b80e0, PR #3)으로 고정해야 한다.

## 비즈니스 규칙
- B1 (AC #1) 두 테스트의 비교 끝은 HEAD 가 아니라 TASK-42 병합 커밋이다 — 원래 의미(정리 작업의 범위)는 그대로다
- B2 (AC #2) TASK-42 이후의 정상 변경(카드 상태 변경 · 코드 변경)은 이 테스트를 깨지 않는다

## 하지 않는 것
TASK-42 의 다른 테스트 변경, TASK-28 내용 변경(상태만 이 카드 뒤에 To Do 로)
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 test_folded_work_is_untouched 와 test_cleanup_commits_touch_only_backlog 의 비교 끝이 TASK-42 병합 커밋(31b80e0)이고, 그 시점 기준으로 지금처럼 통과한다(B1)
- [ ] #2 TASK-42 뒤에 카드 상태를 바꾸거나 backlog/ 밖 파일을 바꾸는 커밋이 있어도 두 테스트가 통과함을 보이는 테스트가 있다(B2)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 testCommand · coverageCommand 출력을 Notes 에 첨부
- [ ] #2 이 카드 Done 뒤 TASK-28 상태를 To Do 로 바꾼 커밋에서 testCommand 가 통과함을 Notes 에 첨부
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
### Subjective
유저(2026-11-30): TASK-26 · 27 · 28 을 To Do 로 되돌리고 주석 4절 규칙 카드를 진행한다. 이 테스트 결함은 별도 카드로 고친다("아뇨 만드세요").

### Objective
- test_backlog_cleanup.py TIPS: task/TASK-4 4f9477b · task/TASK-25 4739a38 · task/TASK-20 625e3da. TASK-42 병합 커밋 31b80e0(PR #3)
- 두 테스트가 HEAD 와 비교해 TASK-28 상태 변경 · 이후 코드 커밋에서 실패한다(재현: TASK-28 To Do 커밋 시 1 failed)

### Assessment
비교 끝을 상수 TASK42_MERGE = 31b80e0 으로 바꾼다. 의미(정리 작업의 범위)는 같고 뒤의 변경과 무관해진다.

### Plan
1. 테스트 먼저: 끝을 HEAD 로 두면 실패하는 상황을 임시 저장소로 재현하지 않고, 고정 상수를 쓰는지 · 그 시점 기준 통과를 검사한다(AC 표식).
2. 두 테스트 수정.
3. testCommand · coverage → Done → TASK-28 To Do 커밋으로 실전 확인 → PR.
<!-- SECTION:PLAN:END -->
