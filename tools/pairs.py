# -*- coding: utf-8 -*-
"""공고 짝 목록 (표준 라이브러리만 사용, 11-30)

config/demo_pairs.json(핵심 3곳) + config/auto_pairs.json(자동 수집, 새 공고 반영)을 합친 목록.
한 기관에 공고 여러 개가 있을 수 있다. 파일 이름 열쇠(pair_key)가 같으면 auto_pairs가 이긴다.
GitHub Actions '새 공고 알림'은 설치 없이 돌아가므로 이 파일은 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def pair_key(pair: dict) -> str:
    """공고 짝의 파일 이름 열쇠: data/reports/report_<열쇠>.json, evaluation/ai_extracted/<열쇠>_requirements.json.
    기관의 기본 공고는 기관코드(c0066), 같은 기관에 '추가'한 공고는 기관코드_공고번호(c0066_305302) (11-30)"""
    return str(pair.get("key") or str(pair["pair_id"]).split("-", 1)[0])


def all_pairs(root: Path = ROOT) -> list[dict]:
    """30곳 전부: 핵심 3곳(config/demo_pairs.json) + 자동 수집 27곳(config/auto_pairs.json).
    11-19부터 30곳 모두 같은 방법(코드 비교 + AI 추출 조건)으로 리포트를 만든다.
    핵심 3곳의 원문 대조 결과(evaluation/ground_truth)는 화면에 쓰지 않고 채점용 정답지로만 쓴다."""
    pairs: dict[str, dict] = {}
    for name in ("demo_pairs.json", "auto_pairs.json"):  # 같은 열쇠면 auto_pairs가 이긴다. 한 기관에 공고 여러 개 가능 (11-30)
        path = root / "config" / name
        if path.exists():
            for pair in json.loads(path.read_text(encoding="utf-8")).get("pairs", []):
                pairs[pair_key(pair)] = pair
    return [{**pair, "tier": "auto"} for pair in pairs.values()]


