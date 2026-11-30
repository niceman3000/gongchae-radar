# -*- coding: utf-8 -*-
"""11-30 반자동 새 공고 갱신: 새 공고 찾기(무료), 교체/추가 판단, 반영 계획·저장 (API·AI 호출 없이 가짜 응답으로)"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path

from tools import collect_institutions as collector
from tools.check_new_notices import attachment_kind, check, decide, find_new, load_pairs, render_markdown, status
from tools.pairs import all_pairs, pair_key
from tools.update_notices import check_data, choose, place_pair, planned_cost, retire_old, write_summary

ROOT = Path(__file__).resolve().parents[2]


def notice(sn: str, start: str, end: str = "", title: str = "2026년 하반기 신입사원 채용", people: int = 100,
           ncs: str = "경영.회계.사무,기계,전기.전자") -> dict:
    return {"recrutPblntSn": sn, "pbancBgngYmd": start, "pbancEndYmd": end, "recrutPbancTtl": title,
            "recrutNope": people, "recrutSeNm": "신입", "hireTypeNmLst": "정규직", "ncsCdNmLst": ncs}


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


def write_detail(root: Path, item: dict) -> None:
    (root / "data/api").mkdir(parents=True, exist_ok=True)
    (root / f"data/api/api_detail_{item['recrutPblntSn']}.json").write_text(json.dumps({"result": [item]}), encoding="utf-8")


def write_pairs(root: Path, auto: list[dict], demo: list[dict] | None = None) -> None:
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config/auto_pairs.json").write_text(json.dumps({"pairs": auto}, ensure_ascii=False), encoding="utf-8")
    (root / "config/demo_pairs.json").write_text(json.dumps({"pairs": demo or []}, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------------------------ 새 공고 찾기
def test_find_new_skips_known_and_older_notices():
    found = find_new([notice("100", "20260901"), notice("200", "20261120"), notice("50", "20250901")],
                     known={"100", "50"}, floor=date(2026, 9, 1))
    assert [item["recrutPblntSn"] for item in found] == ["200"]


def test_status_and_attachment_kind():
    today = date(2026, 11, 30)
    assert status(notice("1", "20261201", "20261210"), today) == "접수 예정"
    assert status(notice("1", "20261125", "20261202"), today) == "접수 중"
    assert status(notice("1", "20261101", "20261110"), today) == "마감"
    assert attachment_kind({"files": [{"atchFileType": "A", "atchFileNm": "공고문.PDF"}]}) == ("공고문.PDF", "pdf")
    assert attachment_kind({"files": [{"atchFileType": "A", "atchFileNm": "공고문.hwp"}]})[1] == "image"
    assert attachment_kind({"files": []}) == ("", "none")


def test_decide_never_drops_a_track():
    """11-30 규칙: 지금 공고의 직렬이 전부 더 새 공고(들)에 있을 때만 정리(교체), 하나라도 남으면 추가"""
    second = ({"pair_id": "c9-1-2"}, notice("2", "20260707", ncs="기계,전기.전자"))
    # 다른 직렬 → 추가
    assert decide(notice("3", "20260923", ncs="경영.회계.사무,화학"), [second]) == ("추가", [], [])
    # 다음 해 같은 직렬(+사무) → 교체
    assert decide(notice("4", "20270707", ncs="기계,전기.전자,경영.회계.사무"), [second]) == ("교체", [second[0]], [])
    # 일부만 겹침(전기만) → 기계가 남으니 추가, 남는 직렬 알려 줌
    assert decide(notice("5", "20261001", ncs="전기.전자,경영.회계.사무"), [second]) == ("추가", [], ["기계"])
    # 그 뒤 기계·화학 공고 → 2차의 기계·전기가 더 새 공고들에 다 들어가 2차 정리
    added = ({"pair_id": "c9-6-5", "key": "c9_5"}, notice("5", "20261001", ncs="전기.전자,경영.회계.사무"))
    action, retired, _ = decide(notice("7", "20261101", ncs="기계,화학"), [second, added])
    assert action == "교체" and retired == [second[0]]
    # 철도: 600명 공채(5개 직렬) 뒤 관제분야(1개) → 추가
    rail = ({"pair_id": "c7-1-2"}, notice("2", "20260807", ncs="경영.회계.사무,운전.운송,기계,전기.전자,정보통신"))
    assert decide(notice("9", "20261120", ncs="운전.운송"), [rail])[0] == "추가"


def test_check_marks_replace_add_and_skip_and_writes_no_files(tmp_path):
    current = notice("100", "20260707", ncs="기계,전기.전자")
    write_detail(tmp_path, current)
    write_pairs(tmp_path, [{"institution": "중부", "pair_id": "c1-90-100", "prev_sn": "90", "curr_sn": "100"}])
    client = FakeClient({"C1": [current,
                                notice("300", "20261120", "20261204", ncs="기계,전기.전자"),       # 교체 (최신)
                                notice("250", "20261001", "20261010", ncs="기계"),                 # 직렬을 더 새 공고가 다 뽑음
                                notice("200", "20260923", "20261002", ncs="경영.회계.사무,화학")]},  # 추가
                        {"300": "공고문.pdf", "250": "a.pdf", "200": "공고.jpg"})
    result = check(client, [{"name": "중부", "pblntInstCd": "C1", "tier": "verified"}], load_pairs(tmp_path),
                   today=date(2026, 11, 30), since=date(2026, 11, 21), root=tmp_path, log=lambda *_: None)
    rows = {row["new_sn"]: row for row in result["new"]}
    assert rows["300"]["action"] == "교체" and rows["300"]["replaces_pair_ids"] == ["c1-90-100"]
    assert rows["250"]["action"] == "건너뜀"
    assert rows["200"]["action"] == "추가" and rows["200"]["estimated_cost_usd"] == 0.30
    assert not rows["300"]["core"]  # 핵심 3곳도 똑같이
    text = render_markdown(result)
    assert "교체: '2026년 하반기 신입사원 채용' 정리" in text and "추가: 지금 공고와 직렬이 달라" in text
    assert "건너뜀" in text and "댓글로 `반영`" in text and "예상 비용 합계 약 $0.50" in text
    assert sorted(path.name for path in (tmp_path / "data/api").iterdir()) == ["api_detail_100.json"]


def test_markdown_when_nothing_new():
    text = render_markdown({"checked_at": "2026-11-30", "new": [], "errors": []})
    assert "새로운 신입 공채 공고가 없어요" in text and "댓글로" not in text


# ------------------------------------------------------------------ 반영 계획·저장
def test_choose_keeps_several_per_institution_skips_and_picks():
    rows = [{"institution": "중부", "new_sn": "300", "action": "교체", "attachment_kind": "pdf"},
            {"institution": "중부", "new_sn": "250", "action": "건너뜀", "attachment_kind": "pdf"},
            {"institution": "중부", "new_sn": "200", "action": "추가", "attachment_kind": "image"}]
    chosen, notes = choose(rows, None, {})
    assert [row["new_sn"] for row in chosen] == ["300", "200"] and "건너뜀" in notes[0]
    assert planned_cost(chosen) == 0.5
    assert [row["new_sn"] for row in choose(rows, None, {"중부": "250"})[0]] == ["250"]
    chosen, notes = choose(rows, ["도로"], {})
    assert chosen == [] and "도로: 새 공고 목록에 없어요" in notes[0]


def test_place_pair_replace_add_and_core(tmp_path):
    write_pairs(tmp_path, [{"institution": "중부", "pair_id": "c1-90-100", "curr_sn": "100"}],
                demo=[{"institution": "한전", "pair_id": "kepco-old", "curr_sn": "5"},
                      {"institution": "한수원", "pair_id": "khnp-old", "curr_sn": "6"}])
    added = place_pair({"institution": "중부", "pair_id": "c1-80-200", "curr_sn": "200"}, "추가", [], tmp_path)
    assert added["key"] == "c1_200"
    replaced = place_pair({"institution": "중부", "pair_id": "c1-90-300", "curr_sn": "300"}, "교체",
                          [{"pair_id": "c1-90-100"}], tmp_path)
    assert "key" not in replaced                                   # 기본 공고 자리(report_c1.json)를 이어받음
    place_pair({"institution": "한전", "pair_id": "c2-4-7", "curr_sn": "7"}, "교체", [{"pair_id": "kepco-old"}], tmp_path)
    assert sorted(pair["pair_id"] for pair in all_pairs(tmp_path)) == ["c1-80-200", "c1-90-300", "c2-4-7", "khnp-old"]
    assert sorted(pair_key(pair) for pair in all_pairs(tmp_path)) == ["c1", "c1_200", "c2", "khnp"]


def test_retire_old_removes_only_replaced_reports(tmp_path):
    (tmp_path / "data/reports").mkdir(parents=True)
    for name, pair_id in (("report_kepco.json", "kepco-old"), ("report_c2.json", "c2-4-7"), ("report_c1_200.json", "c1-80-200")):
        (tmp_path / "data/reports" / name).write_text(json.dumps({"pair_id": pair_id}), encoding="utf-8")
    assert retire_old({"kepco-old"}, tmp_path) == ["report_kepco.json"]
    assert sorted(path.name for path in (tmp_path / "data/reports").iterdir()) == ["report_c1_200.json", "report_c2.json"]


def test_full_recollect_keeps_added_notices(tmp_path):
    """collect_institutions.py로 30곳을 다시 모아도 '추가'한 공고(key 있음)는 남는다"""
    write_pairs(tmp_path, [{"institution": "중부", "pair_id": "c1-90-100"},
                           {"institution": "중부", "pair_id": "c1-80-200", "key": "c1_200"}])
    (tmp_path / "data/api").mkdir(parents=True)
    result = {"pairs": [{"institution": "중부", "pair_id": "c1-91-101"}], "skipped": [], "details": [], "api_calls": 1}
    total = collector.save_results({"institutions": []}, tmp_path / "config/institutions.json", result, None, tmp_path)
    pairs = json.loads((tmp_path / "config/auto_pairs.json").read_text(encoding="utf-8"))["pairs"]
    assert total == 2 and [pair["pair_id"] for pair in pairs] == ["c1-91-101", "c1-80-200"]


def test_all_pairs_keeps_several_notices_per_institution(tmp_path):
    write_pairs(tmp_path, [{"institution": "중부", "pair_id": "c0099-1-2", "key": "c0099_2"},
                           {"institution": "가스", "pair_id": "c2-3-4"}, {"institution": "가스", "pair_id": "c2-5-6"}],
                demo=[{"institution": "중부", "pair_id": "komipo-old"}])
    pairs = all_pairs(tmp_path)
    assert [pair["pair_id"] for pair in pairs] == ["komipo-old", "c0099-1-2", "c2-5-6"]
    assert [pair_key(pair) for pair in pairs] == ["komipo", "c0099_2", "c2"]


def test_collect_pins_override_auto_rule_and_core_only_when_picked(monkeypatch):
    big = notice("2", "20260301", title="2026년 상반기 신입사원 채용", people=1800)
    small = notice("3", "20260807", title="2026년 하반기 신입사원 채용", people=600)
    last = notice("1", "20250805", title="2025년 하반기 신입사원 채용", people=700)
    monkeypatch.setattr(collector, "list_notices", lambda *args, **kwargs: [big, small, last])
    monkeypatch.setattr(collector, "save_detail", lambda client, sn, download: ({}, None))
    quiet = {"today": date(2026, 11, 30), "log": lambda *_: None}
    auto = [{"name": "철도", "category": "시장형", "pblntInstCd": "C9", "tier": "auto"}]
    result = collector.collect(FakeClient({}, {}), auto, pins={"철도": "3"}, **quiet)
    assert result["pairs"][0]["curr_sn"] == "3" and result["pairs"][0]["prev_sn"] == "1"
    core = [{"name": "한전", "category": "시장형", "pblntInstCd": "C2", "tier": "verified"}]
    assert collector.collect(FakeClient({}, {}), core, **quiet)["pairs"] == []
    assert collector.collect(FakeClient({}, {}), core, pins={"한전": "3"}, **quiet)["pairs"][0]["curr_sn"] == "3"


def test_summary_text(tmp_path):
    pair = next(pair for pair in all_pairs(ROOT) if pair["institution"] == "한국가스공사")
    path = tmp_path / "summary.md"
    write_summary(path, [{"pair": pair, "action": "추가", "replaced_title": None}], ["중부: 건너뜀"], [], True, "ok", 0.12)
    text = path.read_text(encoding="utf-8")
    assert "✅" in text and "한국가스공사(추가)" in text and "### 한국가스공사 · 추가" in text and "| 자격증 가점 |" in text
    write_summary(path, [], [], ["주의 · x"], True, "", 0)
    assert "⚠️" in path.read_text(encoding="utf-8")
    write_summary(path, [], [], [], False, "1 failed", 0)
    assert "⛔" in path.read_text(encoding="utf-8")


def test_current_data_passes_update_data_check():
    """⑤ 데이터 점검이 지금 사이트 데이터에서 오류 없이 도는지 (공고 짝마다 + 같은 공고 리포트 중복)"""
    pair_ids = [pair["pair_id"] for pair in all_pairs(ROOT)]
    assert len(pair_ids) >= 30
    assert [problem for problem in check_data(pair_ids, ROOT) if problem.startswith("오류")] == []
