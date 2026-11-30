---
id: DRAFT-15
title: '주석 4절 규칙: 헤더 아래 [왜] [동작] [확인] [한계] 규격 · 템플릿 · lint(Q001 · N001)'
status: Draft
assignee: []
created_date: '2026-11-30T00:22:00Z'
labels:
  - format
  - lint
dependencies: []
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
