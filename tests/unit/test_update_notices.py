# -*- coding: utf-8 -*-
"""11-30 반자동 새 공고 갱신: 새 공고 찾기(무료)와 반영 계획 고르기 (API·AI 호출 없이 가짜 응답으로)"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path

from tools import collect_institutions as collector
from tools.check_new_notices import attachment_kind, check, find_new, load_pairs, render_markdown, status
from tools.update_notices import check_data, choose, planned_cost

ROOT = Path(__file__).resolve().parents[2]


def notice(sn: str, start: str, end: str = "", title: str = "2026년 하반기 신입사원 채용", people: int = 100) -> dict:
    return {"recrutPblntSn": sn, "pbancBgngYmd": start, "pbancEndYmd": end, "recrutPbancTtl": title,
            "recrutNope": people, "recrutSeNm": "신입", "hireTypeNmLst": "정규직"}


class FakeClient:
    """목록·상세 API 가짜. 호출 수를 센다."""

    def __init__(self, lists: dict[str, list[dict]], files: dict[str, str]) -> None:
        self.lists, self.files, self.calls = lists, files, 0

    def get(self, path: str, **params) -> dict:
        self.calls += 1
        if path == "list":
            rows = self.lists.get(params.get("pblntInstCd"), []) if params.get("pageNo") == 1 else []
            return {"result": rows}
        name = self.files.get(params["sn"])
        return {"result": {"files": [{"atchFileType": "A", "atchFileNm": name}] if name else []}}


def test_find_new_keeps_only_notices_after_current_start():
    current = notice("100", "20260901")
    newer = notice("200", "20261120", people=50)
    older = notice("50", "20250901")
    found = find_new([current, newer, older], "100", date(2026, 9, 1), since=date(2026, 11, 21))
    assert [item["recrutPblntSn"] for item in found] == ["200"]


def test_find_new_without_current_pair_uses_last_collect_date():
    found = find_new([notice("7", "20261125"), notice("6", "20261101")], None, None, since=date(2026, 11, 21))
    assert [item["recrutPblntSn"] for item in found] == ["7"]


def test_status_and_attachment_kind():
    today = date(2026, 11, 30)
    assert status(notice("1", "20261201", "20261210"), today) == "접수 예정"
    assert status(notice("1", "20261125", "20261202"), today) == "접수 중"
    assert status(notice("1", "20261101", "20261110"), today) == "마감"
    assert attachment_kind({"files": [{"atchFileType": "A", "atchFileNm": "공고문.PDF"}]}) == ("공고문.PDF", "pdf")
    assert attachment_kind({"files": [{"atchFileType": "A", "atchFileNm": "공고문.hwp"}]})[1] == "image"
    assert attachment_kind({"files": []}) == ("", "none")


def test_check_lists_new_notices_treats_core_same_and_writes_no_files(tmp_path):
    """11-30: 핵심 3곳(tier=verified)도 다른 곳과 똑같이 '반영 추천' (정확도는 보관본으로 잼)"""
    (tmp_path / "data/api").mkdir(parents=True)
    (tmp_path / "data/api/api_detail_100.json").write_text(
        json.dumps({"result": [notice("100", "20260901")]}), encoding="utf-8")
    institutions = [{"name": "가스", "pblntInstCd": "C1", "tier": "auto"},
                    {"name": "한전", "pblntInstCd": "C2", "tier": "verified"}]
    pairs = {"가스": {"curr_sn": "100"}, "한전": {"curr_sn": "999"}}
    client = FakeClient({"C1": [notice("100", "20260901"), notice("200", "20261120", "20261204")],
                         "C2": [notice("300", "20261125", "20261205")]},
                        {"200": "공고문.pdf", "300": "공고.jpg"})
    result = check(client, institutions, pairs, today=date(2026, 11, 30), since=date(2026, 11, 21), root=tmp_path,
                   log=lambda *_: None)
    rows = {row["institution"]: row for row in result["new"]}
    assert rows["가스"]["new_sn"] == "200" and rows["가스"]["status"] == "접수 중"
    assert rows["가스"]["estimated_cost_usd"] == 0.20
    assert not rows["한전"]["core"] and rows["한전"]["estimated_cost_usd"] == 0.30
    text = render_markdown(result)
    assert "새 공고 2건 (반영 추천 2건" in text and "--only 가스 한전" in text and "댓글로 `반영`" in text
    assert sorted(path.name for path in (tmp_path / "data/api").iterdir()) == ["api_detail_100.json"]


def test_markdown_when_nothing_new():
    text = render_markdown({"checked_at": "2026-11-30", "new": [], "errors": []})
    assert "새로운 신입 공채 공고가 없어요" in text


def test_choose_skips_core_takes_latest_per_institution_and_respects_pick():
    rows = [{"institution": "가스", "new_sn": "201", "core": False, "attachment_kind": "pdf"},
            {"institution": "가스", "new_sn": "200", "core": False, "attachment_kind": "pdf"},
            {"institution": "한전", "new_sn": "300", "core": True, "attachment_kind": "pdf"}]
    chosen, notes = choose(rows, None, {})
    assert [(row["institution"], row["new_sn"]) for row in chosen] == [("가스", "201")]
    assert any("핵심 3곳" in note for note in notes)
    chosen, _ = choose(rows, ["가스"], {"가스": "200"})
    assert chosen[0]["new_sn"] == "200"
    rows.append({"institution": "한전", "new_sn": "301", "core": True, "attachment_kind": "pdf"})
    assert sum("핵심 3곳" in note for note in choose(rows, None, {})[1]) == 1   # 같은 안내는 한 번만
    small = [{"institution": "철도", "new_sn": "9", "core": False, "small": True, "headcount": 30,
              "current_headcount": 600, "attachment_kind": "pdf"}]
    chosen, notes = choose(small, None, {})
    assert chosen == [] and "일부 분야 공고(30명)" in notes[0]
    assert choose(small, None, {"철도": "9"})[0][0]["new_sn"] == "9"
    chosen, notes = choose(rows, ["도로"], {})
    assert chosen == [] and "도로: 새 공고 목록에 없어요" in notes[0]
    assert planned_cost([{"attachment_kind": "pdf"}, {"attachment_kind": "image"}]) == 0.5


def test_collect_pins_override_auto_rule(monkeypatch):
    """반영 때 사람이 고른 새 공고(작은 하반기 공고)가 '가장 큰 공채' 규칙보다 우선"""
    big = notice("2", "20260301", title="2026년 상반기 신입사원 채용", people=1800)
    small = notice("3", "20260807", title="2026년 하반기 신입사원 채용", people=600)
    last = notice("1", "20250805", title="2025년 하반기 신입사원 채용", people=700)
    monkeypatch.setattr(collector, "list_notices", lambda *args, **kwargs: [big, small, last])
    monkeypatch.setattr(collector, "save_detail", lambda client, sn, download: ({}, None))
    institutions = [{"name": "철도", "category": "시장형", "pblntInstCd": "C9", "tier": "auto"}]
    result = collector.collect(FakeClient({}, {}), institutions, today=date(2026, 11, 30), pins={"철도": "3"}, log=lambda *_: None)
    assert result["pairs"][0]["curr_sn"] == "3" and result["pairs"][0]["prev_sn"] == "1"


def test_current_data_passes_update_data_check():
    """⑤ 데이터 점검이 지금 30곳 데이터에서 오류 없이 도는지"""
    names = list(load_pairs(ROOT))
    assert len(names) == 30
    assert [problem for problem in check_data(names, ROOT) if problem.startswith("오류")] == []


def test_small_new_notice_is_marked_not_recommended(tmp_path):
    """11-30 첫 실행: 철도 600명 공고 뒤의 관제분야 공고처럼 작은 공고는 '일부 분야'로 표시"""
    (tmp_path / "data/api").mkdir(parents=True)
    (tmp_path / "data/api/api_detail_100.json").write_text(
        json.dumps({"result": [notice("100", "20260901", people=600)]}), encoding="utf-8")
    client = FakeClient({"C1": [notice("200", "20261120", "20261204", people=30)]}, {"200": "공고문.pdf"})
    result = check(client, [{"name": "철도", "pblntInstCd": "C1", "tier": "auto"}], {"철도": {"curr_sn": "100"}},
                   today=date(2026, 11, 30), since=date(2026, 11, 21), root=tmp_path, log=lambda *_: None)
    assert result["new"][0]["small"] and result["new"][0]["current_headcount"] == 600
    text = render_markdown(result)
    assert "반영 추천 0건" in text and "일부 분야 공고(지금 600명)라 건너뜀" in text and "반영을 추천할 공고는 없어요" in text and "댓글로" not in text


def test_summary_for_pull_request(tmp_path):
    """반영 요청서 본문: 판정(✅/⚠️/⛔), 기관별 공고·AI 추출 요약·근거 쪽"""
    from tools.update_notices import write_summary

    path = tmp_path / "summary.md"
    write_summary(path, ["한국가스공사"], ["한국철도공사: 일부 분야 공고라 건너뜀"], [], True, "189 passed", 0.12)
    text = path.read_text(encoding="utf-8")
    assert text.startswith("## 새 공고 반영 요청") and "✅" in text and "$0.120" in text
    assert "### 한국가스공사" in text and "| 자격증 가점 |" in text and "반영하지 않은 것" in text
    write_summary(path, ["한국가스공사"], [], ["주의 · 한국가스공사: 지원 자격·가점 추출이 없음"], True, "", 0)
    assert "⚠️" in path.read_text(encoding="utf-8")
    write_summary(path, ["한국가스공사"], [], [], False, "1 failed", 0)
    assert "⛔" in path.read_text(encoding="utf-8")


def test_retire_old_removes_previous_report_and_core_demo_pair(tmp_path):
    """새 공고로 바꾼 기관의 옛 리포트는 지우고(화면에 두 번 안 나오게), 핵심 3곳이면 demo_pairs에서도 뺀다"""
    from tools.update_notices import retire_old

    (tmp_path / "data/reports").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    for name, pair_id in (("report_kepco.json", "kepco-old"), ("report_c0001.json", "c0001-1-2"), ("report_c0066.json", "c0066-a-b")):
        institution = "한국동서발전" if "c0066" in name else "한국전력공사"
        (tmp_path / "data/reports" / name).write_text(json.dumps({"institution": institution, "pair_id": pair_id}), encoding="utf-8")
    (tmp_path / "config/demo_pairs.json").write_text(json.dumps({"pairs": [
        {"institution": "한국전력공사"}, {"institution": "한국수력원자력"}]}), encoding="utf-8")
    removed = retire_old(["한국전력공사"], {"한국전력공사": "c0001-1-2"}, tmp_path)
    assert removed == ["report_kepco.json"]
    assert sorted(path.name for path in (tmp_path / "data/reports").iterdir()) == ["report_c0001.json", "report_c0066.json"]
    pairs = json.loads((tmp_path / "config/demo_pairs.json").read_text(encoding="utf-8"))["pairs"]
    assert [pair["institution"] for pair in pairs] == ["한국수력원자력"]


def test_all_pairs_prefers_new_auto_pair_over_core_demo_pair(tmp_path):
    from tools.build_auto_reports import all_pairs

    (tmp_path / "config").mkdir()
    (tmp_path / "config/demo_pairs.json").write_text(json.dumps({"pairs": [
        {"institution": "한국전력공사", "pair_id": "kepco-old"}]}), encoding="utf-8")
    (tmp_path / "config/auto_pairs.json").write_text(json.dumps({"pairs": [
        {"institution": "한국전력공사", "pair_id": "c0001-1-2"}, {"institution": "가스", "pair_id": "c2-3-4"}]}), encoding="utf-8")
    assert [pair["pair_id"] for pair in all_pairs(tmp_path)] == ["c0001-1-2", "c2-3-4"]


def test_collect_skips_core_unless_picked(monkeypatch):
    big = notice("3", "20260807", people=600)
    last = notice("1", "20250805", title="2025년 하반기 신입사원 채용", people=700)
    monkeypatch.setattr(collector, "list_notices", lambda *args, **kwargs: [big, last])
    monkeypatch.setattr(collector, "save_detail", lambda client, sn, download: ({}, None))
    institutions = [{"name": "한전", "category": "시장형", "pblntInstCd": "C2", "tier": "verified"}]
    quiet = {"today": date(2026, 11, 30), "log": lambda *_: None}
    assert collector.collect(FakeClient({}, {}), institutions, **quiet)["pairs"] == []
    assert collector.collect(FakeClient({}, {}), institutions, pins={"한전": "3"}, **quiet)["pairs"][0]["curr_sn"] == "3"
