# 정확도 측정 당시 자료 보관본 (2026-11-30에 얼림)

소개서·README의 정확도(판정 98.7% = 592/600, 가점 재현 85% · 정밀 91%)는 핵심 3곳(한전·한수원·중부발전)의
**이 공고**에서 AI가 뽑은 결과를 사람이 원문으로 만든 정답지(`evaluation/ground_truth/`)와 비교한 시험 기록이다.

11-30부터 사이트(`data/reports`)는 30곳 모두 새 공고로 갱신할 수 있다. 그래서 시험 당시 자료를 여기에 얼려 두고
- 정확도 채점(`tools/score_against_ground_truth.py`, `evaluation/evaluate.py`)은 이 보관본으로 한다 → 언제 다시 재도 같은 값
- 자동 테스트(`tests/`)도 이 보관본 리포트로 화면·판정을 검사한다 (`tests/conftest.py`) → 사이트 데이터가 바뀌어도 테스트가 깨지지 않음
- 지금 사이트 데이터는 `tools/update_notices.py`의 데이터 점검과 `tests/contract`의 규격 검사가 따로 확인한다

| 파일 | 내용 |
|---|---|
| `reports/report_*.json` | 11-30 기준 30곳 리포트 (화면이 읽는 것 그대로) |
| `ai_extracted/{kepco,khnp,komipo}_requirements.json` | 정확도를 잰 AI 추출 결과 |
| `demo_pairs.json` | 핵심 3곳 공고 짝 (공고 번호) |

이 폴더는 고치지 않는다. 새 공고로 정확도를 다시 재려면 그 공고의 정답지를 사람이 새로 만들고 보관본도 새 폴더로 만든다.
