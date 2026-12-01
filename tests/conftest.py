"""테스트 공통 설정 (11-30)

사이트 데이터(data/reports)는 새 공고 반영으로 언제든 바뀐다. 화면·판정 테스트가 특정 공고(동서발전 접수 기간,
한전 변경점 등)를 기준으로 짜여 있어, 테스트는 11-30에 얼린 보관본 리포트로 돌린다 (evaluation/snapshot_1130).
지금 사이트 데이터 자체는 tests/contract(규격)와 tools/update_notices.py의 데이터 점검이 확인한다.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_REPORTS = ROOT / "evaluation" / "snapshot_1130" / "reports"

# 앱(app/report_data.py)은 src.report_repository.report_dir()로 리포트 폴더를 찾는다 → 보관본으로
os.environ.setdefault("GONGCHAE_REPORT_DIR", str(SNAPSHOT_REPORTS))

# 12-01: 화면 테스트가 동서발전 접수 기간(11.24~12.01) 같은 실제 날짜에 묶여 있어, 날이 지나면 깨졌다.
# 보관본과 같은 시점(접수 중)으로 시계를 고정한다. 특정 날짜를 보는 테스트는 monkeypatch.setenv로 바꾼다.
os.environ.setdefault("GONGCHAE_NOW", "2026-11-28T10:00")
