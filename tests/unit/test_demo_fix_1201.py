# -*- coding: utf-8 -*-
"""12-01 시연 전 수정 2건 (팀원 메모 '본선 시연 전 수정 요청'): 판정 규칙은 그대로, 화면 표시만"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.pages.conditions import EXAMPLE, example_preview, preview_period
from app.pages.matches import HIGH_SCHOOL_TEXT, _reason_line, _short_notice, high_school_only
from src.eligibility import UserCondition, evaluate_all
from tests.conftest import SNAPSHOT_REPORTS

ROOT = Path(__file__).resolve().parents[2]


def _reports(folder: Path) -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("report_*.json"))]


# ---------------------------------------------------------------- 1. 첫 화면 예시 카드
def test_preview_on_demo_day_is_dongseo_closed_with_year(monkeypatch):
    """12/7 본선 날: 동서발전(시연 주인공), 마감이라 '조건 맞음', 날짜에 연도와 '(마감)'"""
    monkeypatch.setenv("GONGCHAE_NOW", "2026-12-07T14:00")
    reports = _reports(SNAPSHOT_REPORTS)
    preview = example_preview(reports)
    assert preview["institution"] == "한국동서발전"
    assert preview["label"] == "조건 맞음" and preview["state"] == "closed"
    assert ("원서 접수", "2026.11.24 ~ 12.01 (마감)", None) in preview["rows"]
    # 카드에 적힌 조건으로 맞춤 공고를 돌리면 같은 공고가 같은 판정
    condition = UserCondition(EXAMPLE["track"], "·".join(EXAMPLE["regions"]), tuple(EXAMPLE["certificates"]))
    same = next(item for item in evaluate_all(condition, reports) if item.pair_id == preview["pair_id"])
    assert same.relevance == "match" and same.status == "eligible"


def test_preview_while_open_says_open(monkeypatch):
    monkeypatch.setenv("GONGCHAE_NOW", "2026-11-28T10:00")
    preview = example_preview(_reports(SNAPSHOT_REPORTS))
    assert preview["label"] == "지원 가능" and preview["state"] == "open"


def test_preview_never_says_open_for_closed_notice(monkeypatch):
    """어느 날이든 마감된 공고에 '지원 가능'이 붙지 않는다 (11-24 전·접수 중·마감 후·내년)"""
    reports = _reports(SNAPSHOT_REPORTS)
    for now in ("2026-11-20T09:00", "2026-12-01T18:00", "2026-12-07T14:00", "2027-03-02T09:00"):
        monkeypatch.setenv("GONGCHAE_NOW", now)
        preview = example_preview(reports)
        assert (preview["label"] == "지원 가능") == (preview["state"] == "open"), now
        period = dict((name, value) for name, value, _ in preview["rows"]).get("원서 접수", "")
        assert period[:4].isdigit(), period  # 연도로 시작


def test_preview_period_text():
    from datetime import date
    assert preview_period(date(2026, 11, 24), date(2026, 12, 1), "17시", "open") == "2026.11.24 ~ 12.01 17시"
    assert preview_period(date(2025, 12, 20), date(2026, 1, 5), "", "closed") == "2025.12.20 ~ 2026.01.05 (마감)"


# ---------------------------------------------------------------- 2. 고졸 공고 표시
def _result(title: str, status: str = "ambiguous", review: str = "") -> SimpleNamespace:
    return SimpleNamespace(institution="한국수력원자력", title=title, status=status, units=[], reasons=[],
                           review_items=[review] if review else [])


def test_short_notice_keeps_high_school_only():
    assert _short_notice(_result("2026년도 제5차 신입사원(고졸수준) 선발")) == "2026년도 제5차 신입사원 (고졸수준) 선발"
    assert "고졸수준" in _short_notice(_result("2026년도 하반기 신입사원(5급갑, 6급갑 고졸수준)"))
    # 대졸·고졸이 섞인 공고는 예전처럼 괄호를 뺀다 (동서발전)
    assert _short_notice(_result("2027년 상반기 신입직원(대졸수준(일반/보훈) 및 고졸) 선발")) == "2027년 상반기 신입직원 선발"
    assert _short_notice(_result("2026년 하반기 신입사원(일반) 채용공고")) == "2026년 하반기 신입사원"


def test_high_school_reason_replaces_major_reason_but_not_verdict():
    review = "관련 전공자인지 확인: 마이스터고 또는 원전 소재 기초자치단체 내 특성화고의 선발분야 관련학과 2학년 재학생"
    line = _reason_line(_result("2026년도 제5차 신입사원(고졸수준) 선발", review=review), "ambiguous")
    assert line.startswith(HIGH_SCHOOL_TEXT) and "특성화고·마이스터고 재학생 대상" in line
    assert "관련 전공자인지 확인" not in line
    mixed = _reason_line(_result("2027년 상반기 신입직원(대졸수준(일반/보훈) 및 고졸) 선발", review=review), "ambiguous")
    assert mixed.startswith("관련 전공자인지 확인")  # 섞인 공고는 그대로
    assert high_school_only("고졸수준") and not high_school_only("대졸수준 및 고졸")


def test_every_high_school_notice_on_site_shows_high_school():
    """지금 사이트 데이터에서 공고명에 '고졸'만 있는 공고는 맞춤 공고 카드 제목에 '고졸'이 보이고, '애매'면 학력 문구"""
    reports = _reports(ROOT / "data" / "reports")
    condition = UserCondition("전기", "부산·울산", ("전기기사",))
    found = [item for item in evaluate_all(condition, reports) if high_school_only(item.title)]
    for item in found:
        assert "고졸" in _short_notice(item), item.title
        if item.status == "ambiguous":
            assert HIGH_SCHOOL_TEXT in _reason_line(item, "ambiguous"), item.title
