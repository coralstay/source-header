---
id: TASK-44
title: '주석 4절 규칙: 헤더 아래 [왜] [동작] [확인] [한계] 규격 · 템플릿 · lint(Q001 · N001)'
status: In Progress
assignee: []
created_date: '2026-11-30T00:22:00Z'
updated_date: '2026-11-30T00:58:00Z'
labels:
  - format
  - lint
dependencies: []
references:
  - decision-1
documentation:
  - README.md
  - /Users/flynn_macpro/.claude/plans/happy-honking-bird.md
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## 배경
유저(2026-11-30): 모든 파일에 네 가지(왜 만들었나 · 어떻게 동작하나 · 무엇으로 확인했나 · 어디까지이고 한계는)를 주석으로 단다. 형식 = 헤더 바로 아래 고정 4절, 범위 = 소스 + 테스트, 순서 = 규칙 먼저 · 저장소별 카드(decision-1).
계획: ~/.claude/plans/happy-honking-bird.md (승인됨, 단계 A)

## 범위
- README.md 헤더 형식 절에 4절 규격 · 예시(소스 · 테스트), 범위(md · 설정 파일은 헤더만), 사실만 쓰는 원칙
- templates/(python · shell · sql · go · typescript)에 4절 자리
- source-header.py lint 규칙
  - Q001: 소스 · 테스트 파일에 4절 누락 · 순서 틀림 — warning(--strict 면 error)
  - N001: 줄 끝 표식 번호가 1부터 연속이 아니거나 하단 노트와 1:1 이 아님 — warning(--strict 면 error)
- new 명령이 4절 자리를 넣은 뼈대를 만든다

## 비즈니스 규칙
- B1 (AC #2) Q001 · N001 은 기본 warning 이라 기존 저장소의 lint · pre-commit 훅 결과(exit 0)를 바꾸지 않는다
- B2 (AC #2) md · 설정 파일(toml · yml · yaml · gradle.kts · json)은 Q001 대상이 아니다
- B3 (AC #3) 4절 순서는 [왜] → [동작] → [확인] → [한계] 이고 닫는 헤더 줄 바로 다음에서 시작한다

## 하지 않는 것
저장소별 4절 적용(저장소마다 카드), Q001 을 error 로 올리기(적용 끝난 뒤 별도 카드), 다른 담당 저장소 수정
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 README.md 에 4절 규격(형식 · 소스와 테스트 예시 · 대상 범위 · 사실만 쓰는 원칙)이 있고 templates/ 5개가 4절 자리를 갖는다
- [x] #2 lint 에 Q001(4절 누락 · 순서)과 N001(표식 번호 연속 · 노트 1:1)이 있고 기본 warning, --strict 면 error 다. md · 설정 파일은 Q001 대상이 아니다(B1 · B2)
- [x] #3 4절은 닫는 헤더 줄 바로 다음에서 [왜] → [동작] → [확인] → [한계] 순서로만 인정되고, new 가 그 뼈대를 만든다(B3)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 coverageCommand 출력과 source-header lint --strict(이 저장소) 결과를 Notes 에 첨부
- [x] #2 다른 내 담당 저장소 7곳에서 source-header lint 가 warning 만 내고 exit 0 임을 Notes 에 첨부
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
### Subjective
유저(2026-11-30): 모든 파일에 왜 · 동작 · 확인 · 한계 4가지 주석. 형식은 헤더 아래 고정 4절, 범위 소스 + 테스트, 규칙 먼저 · 저장소별 카드(decision-1).

### Objective
- source-header.py: RULES = (fields, ctx) -> [Finding] 목록, lint_text 가 헤더 없으면 H001 만. 접두사표 prefix_for. 규칙 코드 H/F/S/D. --strict 는 F002 만 error 로 올림
- README '본문 노트 표식'은 사람용 관례(번호 연속성 lint 는 후속 카드라고 적혀 있음)
- templates: go · markdown · python · shell · sql · typescript
- 점검(2026-11-29): agile-hooks backlog_commit_scope.py 표식 순서 …17 19 18

### Assessment
Q001 · N001 은 헤더 파싱 뒤 본문을 보는 규칙이라 RULES 의 (fields, ctx) 모양과 달리 텍스트가 필요하다 — ctx 에 본문 줄을 넣거나 lint_text 에서 따로 부른다. 기본 warning 으로 두어 기존 저장소 결과를 바꾸지 않는다.

### Plan
1. AC 1: README 규격 · templates — 템플릿이 Q001 을 통과하는 테스트 먼저.
2. AC 2: Q001 · N001 테스트(통과 · 누락 · 순서 · 표식 건너뜀 · 노트 짝 없음 · md/설정 제외 · warning/strict) → 구현.
3. AC 3: 순서 · 위치 규칙과 new 뼈대 테스트 → 구현.
4. coverage, 이 저장소 lint --strict, 다른 담당 7곳 lint exit 0 → Done → PR.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
구현(3c5464a): README '헤더 아래 4절' 절 + 규칙 표 Q001 · N001, templates 5개 4절, rule_sections(Q001) · rule_markers(N001) 기본 warning · --strict error, new 4절 뼈대. TestFourSections 7개 — 먼저 실패 확인(10 failed). 기존 테스트 2개(SPDX 줄 번호, fix 본문 비교)를 py_file 기본 4절에 맞춰 조정.
범위 밖이지만 필요해서 한 것: 이 저장소 자체 3파일(source-header.py · test_source_header.py · test_backlog_cleanup.py)에 4절 — 기존 TestSelfConformance 가 lint --strict 0 을 요구. source-header.py 표식 1~21 재번호.
N001 오탐 고침: 테스트 문자열 안의 노트 구분선을 구분선으로 보던 것 → 한 줄 전체일 때만.
검증 2026-11-30: coverageCommand → 104 passed, 135 subtests, TOTAL 85%(source-header.py 73%, 새 함수 641~690 덮임, CLI 경로는 subprocess 라 미집계 — 기존과 같음). source-header lint --strict(이 저장소) exit 0.
다른 담당 7곳 source-header lint: factory 0(Q001 1) · agent-orchestrator 0(Q001 35) · agile-hooks 0(Q001 94 · N001 1 = backlog_commit_scope.py 순서) · dev-toolchain 0(Q001 42) · troubleshooting 0(Q001 2) — 경고만. coding-agent-git-commit-tool 1(error 6) · upkeep 1(error 2)은 이 카드 전부터 있던 오류(md 헤더 항목 누락 · runbook 헤더 없음)로 개수가 같다.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
헤더 바로 아래 [왜] [동작] [확인] [한계] 4절 규칙을 source-header 에 넣었다: README 규격과 예시, 템플릿 5개, lint Q001(4절 누락 · 순서)과 N001(표식 번호 연속 · 노트 1:1), new 의 4절 뼈대. 두 규칙은 기본 경고라 다른 저장소의 lint 종료 코드를 바꾸지 않고 --strict 면 오류다. 이 저장소 자체에도 4절을 달아 lint --strict 0 을 유지했다. 테스트 104 통과.
<!-- SECTION:FINAL_SUMMARY:END -->
