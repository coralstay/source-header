---
id: DRAFT-15
title: TASK-42 정리 테스트를 TASK-42 병합 시점에 고정한다 — 뒤의 정상 변경이 테스트를 깨지 않게
status: Draft
assignee: []
created_date: '2026-11-30T00:03:00Z'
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
