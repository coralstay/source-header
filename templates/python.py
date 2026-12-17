#!/usr/bin/env python3
# ---
# title: example  # 필수 · str · 파일을 부르는 이름(보통 파일 이름)
# description: 이 파일이 하는 일 한 줄  # 필수 · str · 한 줄 요약(init은 비워 두고 경고)
# authors: [coralstay]  # 필수 · list · git 작성자(init이 git log에서 채움)
# license: AGPL-3.0-only  # 필수 · SPDX 식 · 저장소 LICENSE와 다르면 경고
# status: draft  # 필수 · draft|review|published|deprecated|archived
# task: TASK-1  # 선택 · str · 이 파일을 만든·바꾼 Backlog.md 카드 ID
# created_date: '2026-10-31'  # 필수 · date · 처음 추가된 커밋 날짜(init이 채움)
# updated_date: '2026-10-31'  # 필수 · date · 본문이 바뀐 커밋 날짜(fix --staged가 갱신)
# # 아래 선택 필드는 필요할 때 앞의 '# '를 지우고 쓴다
# # reviewers: [name]  # review 이상에서 필수 · list · 검토한 사람
# # reviewed_date: '2026-11-01'  # published에서 필수 · date · 검토한 날
# # published_date: '2026-11-02'  # published에서 필수 · date · 공개한 날
# # deprecated_date: '2026-12-01'  # deprecated·archived에서 필수 · date
# # superseded_by: path/to/new.py  # deprecated·archived에서 필수 · 대신 쓸 파일
# # labels: [tool]  # 선택 · list · 분류 태그
# # version: 1.0.0  # 선택 · str · 파일 단위 버전
# # upstream: https://example.com/repo  # 선택 · 외부 출처, 있으면 THIRD_PARTY_NOTICES.md에 기록
# ---
# [왜] 이 파일을 만들게 된 실제 불편 · 사고(카드 · 날짜)와 기존 기능으로 안 된 이유
# [동작] 입력: 무엇을 받는가 → 처리: 어떤 순서로 검사 · 처리하는가 → 출력: 무엇을 내는가
#   (이어지는 줄은 접두사 뒤 두 칸 더 들여쓴다)
# [확인] 테스트 파일 · 개수 · 결과, 실측 · 실사용. 근거가 없으면 '미검증 — <이유>'
# [한계] 일부러 안 만든 것 · 남은 한계 · 감수한 불편. 없으면 '알려진 한계 없음(날짜 기준)'
# [설계 메모] 무엇을 왜 이렇게 했는지 자유롭게 적는다.
"""Python 파일용 source-header 시작 템플릿."""


def main() -> int:
    """템플릿 진입점 예시."""
    return 0  # ---- 1

# ======== 노트 ========
# 1 진입점
#   설명: 줄 끝에 번호만 달고 설명은 이 노트 구역에 모은다. 표식과 노트는 일대일이고 번호는 1부터 연속이다.
#   관련: README.md (본문 노트 표식)
#   개념: 표식 / 노트 구역
