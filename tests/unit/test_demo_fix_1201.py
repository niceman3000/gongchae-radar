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


# ---------------------------------------------------------------- 12-02 수정 요청 (정해근 메모)
def _pdf_text(data: bytes) -> str:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(data)
    return "\n".join(document[index].get_textpage().get_text_range() for index in range(len(document)))


def test_pdf_high_school_reason_same_as_web():
    """1번: 결과 PDF의 고졸 공고 이유도 웹 맞춤 공고와 같은 문구 (카드·표 둘 다)"""
    from src.result_pdf import _reason, build_result_pdf

    reports = _reports(ROOT / "data" / "reports")
    condition = UserCondition("전기", "부산·울산", ("전기기사",))
    results = evaluate_all(condition, reports)
    found = [item for item in results if high_school_only(item.title) and item.status == "ambiguous"]
    assert found
    for item in found:
        assert _reason(item).startswith(HIGH_SCHOOL_TEXT) and "관련 전공자인지 확인" not in _reason(item)
    by_id = {report["pair_id"]: report for report in reports}
    text = " ".join(_pdf_text(build_result_pdf(condition, [(item, by_id[item.pair_id], None) for item in results],
                                               made_at="2026.12.02")).split())
    # 카드 굵은 이유 줄·표 이유 칸마다 (아래 '확인할 점' 목록에는 원래 조건 그대로 남음)
    assert text.count(HIGH_SCHOOL_TEXT) >= len(found)


def test_pdf_table_names_notice_when_institution_repeats():
    """3번: 같은 기관의 다른 공고가 표에 두 줄이면 기관명 밑에 짧은 공고명 (한전 전기원 / 4직급 대졸)"""
    from src.result_pdf import build_result_pdf, notice_name

    reports = _reports(ROOT / "data" / "reports")
    condition = UserCondition("전기", "부산·울산", ("전기기사",))
    results = [item for item in evaluate_all(condition, reports) if item.institution == "한국전력공사"]
    by_id = {report["pair_id"]: report for report in reports}
    if len({item.pair_id for item in results}) < 2:
        return  # 사이트 데이터에 한전 공고가 하나뿐이면 볼 것 없음
    text = " ".join(_pdf_text(build_result_pdf(condition, [(item, by_id[item.pair_id], None) for item in results],
                                               made_at="2026.12.02")).split())
    for item in results:
        assert notice_name(item)[:8] in text, notice_name(item)
    assert notice_name(_result("2026년도 제5차 신입사원(고졸수준) 선발")) == "2026년도 제5차 신입사원 (고졸수준) 선발"


def test_qa_page_reads_notice_from_address_and_keeps_it():
    """2번: /qa?p=동서발전 으로 열면 동서발전이 골라지고, 주소에 p가 남아 새로고침해도 그대로"""
    from streamlit.testing.v1 import AppTest

    dongseo = next(report["pair_id"] for report in _reports(SNAPSHOT_REPORTS) if report["institution"] == "한국동서발전")
    app = AppTest.from_file(str(ROOT / "app" / "pages" / "qa.py"), default_timeout=15)
    app.query_params["p"] = dongseo
    app.run()
    assert not app.exception
    assert app.selectbox[0].value == dongseo
    assert dongseo in str(app.query_params["p"])
