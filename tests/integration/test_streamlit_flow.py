import json
from pathlib import Path

from streamlit.testing.v1 import AppTest
from tests.conftest import SNAPSHOT_REPORTS  # 11-30: 사이트 데이터 대신 얼린 보관본으로 검사


ROOT = Path(__file__).resolve().parents[2]
DETAIL_PAGE = "app/pages/detail.py"
CONDITION = {"tracks": ["전기"], "track": "전기", "region": "부산·울산", "certificates": ["전기기사"]}
KEPCO = "kepco-2025-2026-h2"


def _app():
    return AppTest.from_file(ROOT / "streamlit_app.py", default_timeout=15).run()


def _open_detail(pair_id=KEPCO, condition=CONDITION):
    """③ 공고 비교 (11-21 저녁 절충안: 메뉴 4개, 이동은 switch_page, 공고는 session_state로 넘김)"""
    app = _app()
    if condition:
        app.session_state["user_condition"] = dict(condition)
    app.session_state["selected_pair_id"] = pair_id
    return app.switch_page(DETAIL_PAGE).run()


def _text(app):
    return " ".join(item.value for item in app.markdown)


def _pair(institution):
    import json

    for path in (SNAPSHOT_REPORTS).glob("*.json"):
        report = json.loads(path.read_text(encoding="utf-8"))
        if report["institution"] == institution:
            return report["pair_id"]
    raise KeyError(institution)


def test_kepco_detail_shows_verdict_five_rows_and_schedule():
    """한전 공고 비교: 기관 선택 → 공고 띠 → 판정 3줄 → 달라진 점 5줄 → 일정 → 원문 대조(접힘)"""
    app = _open_detail()

    assert not app.exception
    text = _text(app)
    assert "2026년도 하반기 4직급 대졸수준 신입사원 채용공고" in text
    assert "나는 지원할 수 있나" in text and "조건 맞음" in text
    assert "토익 700점 이상" in text                                   # 판정 2줄째: 이유·토익·내 가점
    assert "자격증 반영 전기기사 10점 (19쪽)" in text  # 한전 (AI 추출, 정답지와 같은 값) + 근거 쪽 (질문 테스트 5번)
    assert any(item.label.startswith("자세히: 공통 조건 · 모집단위별 판정 · 근거") for item in app.expander)
    assert "작년 공고: 2025년도 하반기 대졸수준 (2025.09 공고)" in text  # 연도만 쓰지 않음
    assert "421명 → 490명 (+69명)" in text                         # 완료 확인 4
    assert "전기(배전·송변전) 서류 15배수 → 10배수" in text
    assert "청년청렴 Auditor" in text and 's-new">새로' in text
    assert "올해 일정" in text
    assert "공고문에 물어보기" not in [item.label for item in app.text_input]  # 질문 구역은 상세에서 뺌
    assert len(app.selectbox[0].options) == 30
    assert app.toggle and app.toggle[0].value is False                # 원문 대조는 접힘
    assert "자동으로 정리했어요" in " ".join(item.value for item in app.caption)


def test_raw_comparison_keeps_cards_when_opened():
    """원문 대조를 펼치면 예전 카드 모양 그대로 (증감 색, 바뀐 조각 제목, 범례는 한 번)"""
    app = _open_detail()
    app.toggle[0].set_value(True).run()

    assert not app.exception
    text = _text(app)
    assert "인원: 421명 → 490명" in text and '<span class="up">(+69명)</span>' in text
    assert "전기(배전, 송변전) 10배수 신설" in text
    assert 'class="diff-added"' in text
    assert text.count('class="c-legend"') == 1


def test_dongseo_detail_follows_spec_checks():
    """인원 '비교 어려움', 가점 '30% 그대로, 대상에서 IT 빠짐'(11-22 15시 2번), 요약에 '신설' 없음, 일정 5칸, 원문 대조 접힘"""
    app = _open_detail(_pair("한국동서발전"))

    assert not app.exception
    text = _text(app)
    table = text[text.index('<table class="s-table">'):text.index("</table>", text.index('<table class="s-table">'))]
    assert 's-hard">비교 어려움' in table and "고졸 전형이 새로 들어가" in table
    assert "30% 그대로, 대상에서 IT 빠짐" in table
    assert "신설" not in table
    assert text[text.index('class="timeline"'):].count('class="t-name"') == 5
    assert app.toggle[0].value is False


def test_user_can_pick_any_company_even_without_condition():
    """완료 확인 4: 결과에 없던 기관(강원랜드)도 기관 선택 상자로 비교"""
    app = _open_detail(condition=None)
    app.selectbox[0].set_value(_pair("강원랜드")).run()

    assert not app.exception
    text = _text(app)
    assert "강원랜드" in text and "421명 → 490명" not in text
    assert "조건을 넣으면" in text


def test_flow_conditions_matches_detail_qa_without_personal_data(monkeypatch):
    """완료 확인 1~3·5: 조건 입력 → 맞춤 공고(바뀐 점 없음, 동서발전 맨 위) → 공고 비교(동서발전 선택) → 질문(같은 공고)"""
    monkeypatch.setenv("GONGCHAE_IGNORE_SECRETS", "1")
    app = _app()
    assert not app.exception
    assert any("처음이라면 예시로" in item.value for item in app.markdown)  # 예시는 입력칸 아래 버튼 2개 (화면 정리 1번)
    assert any("작년과 달라진 점 5줄" in item.value for item in app.markdown)  # 미리보기 대신 하는 일 3가지
    # 입력 칸은 직렬·지역·자격증 세 개뿐이고 이름·연락처 같은 입력은 없다
    assert len(app.text_input) == 0 and len(app.number_input) == 0
    assert [item.label.split(" (")[0] for item in app.multiselect] == ["희망 직렬", "근무 지역", "보유 자격증"]

    app.multiselect[0].set_value(["전기"])
    app.multiselect[1].set_value(["부산", "울산"])
    app.multiselect[2].set_value(["전기기사"])
    [button for button in app.button if button.label == "공고 찾기"][0].click().run()

    assert not app.exception
    text = _text(app)
    assert "내 조건에 맞는 공고" in text and "전기 직렬 공고 <b>" in text
    assert "바뀐 점" not in text                                          # 목록은 판정 이유만
    assert "내 지역 <b>16건</b>" in text and "+ 다른 지역 8건" in text      # 화면 정리 2번: 내 지역 / 다른 지역
    dongseo_row = text[text.index("한국동서발전"):].split('class="m-inst"')[0]
    assert "가점" not in dongseo_row and "자격증 반영 10점" in dongseo_row
    water = text[text.index("한국수자원공사"):].split('class="m-inst"')[0]
    assert "자격증 반영" not in water                                      # 안 맞는 공고는 점수 숨김
    assert text.index("한국동서발전") < text.index("한전KPS")             # 접수 중 맨 위
    more = [button for button in app.button if button.label.startswith("지난 공고")]
    if more:
        more[0].click().run()
    assert "작년엔 9월 9일 접수 시작" in _text(app)                         # 한전 지난 공고
    downloads = app.get("download_button")
    assert len(downloads) == 1 and "PDF" in downloads[0].proto.label     # T047

    dongseo = _pair("한국동서발전")
    [button for button in app.button if button.key == f"go-{dongseo}"][0].click().run()
    assert not app.exception
    assert app.selectbox[0].value == dongseo                              # 새로고침 없이 공고 비교, 동서발전 선택

    [button for button in app.button if button.label == "이 공고에 물어보기 ›"][0].click().run()
    assert not app.exception
    assert app.selectbox[0].value == dongseo                              # 질문 화면도 같은 공고


def test_second_example_card_goes_to_matches_with_open_notice():
    """예시 카드를 누르면 바로 맞춤 공고. 두 번째 예시(자격증 없음)도 접수 중이 0건이 아님"""
    app = _app()
    [button for button in app.button if button.key == "example-2"][0].click().run()

    assert not app.exception
    text = _text(app)  # 11.24 전에는 '접수 예정', 이후엔 '지금 접수 중' (11-22 오류 수정 작업서 01)
    assert "지금 접수 중 <b>1</b>건" in text or "접수 예정</span>" in text


def _open_qa_page(pair_id=KEPCO):
    app = _app()
    app.session_state["selected_pair_id"] = pair_id
    return app.switch_page("app/pages/qa.py").run()


def test_qa_without_api_key_shows_original_excerpts(monkeypatch):
    """T030: 키 없이 실행하면 AI 답 대신 원문 발췌를 보여준다."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GONGCHAE_IGNORE_SECRETS", "1")  # PC의 .streamlit/secrets.toml 키도 쓰지 않게 (안 그러면 실제 AI 호출)
    app = _open_qa_page()

    assert not app.exception
    app.text_input(key="qa_question").set_value("토익 몇 점 필요해?")
    [button for button in app.button if button.label == "물어보기"][0].click().run()

    assert not app.exception
    assert any("AI 답변을 만들 수 없어요" in item.value for item in app.warning)
    assert any("공고문 원문" in item.label for item in app.expander)


def test_qa_question_not_in_notice_is_not_found_without_ai(monkeypatch):
    """T030: 공고문에 없는 질문은 AI를 부르지 않고 '공고문에 명시 없음'."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    app = _open_qa_page()
    app.text_input(key="qa_question").set_value("기숙사 제공돼?")
    [button for button in app.button if button.label == "물어보기"][0].click().run()

    assert not app.exception
    assert any("공고문에서 정확한 답을 찾지 못했어요" in item.value for item in app.info)
    used = app.session_state["qa_used"] if "qa_used" in app.session_state else 0
    assert used == 0  # AI를 부르지 않았으니 질문 횟수도 안 셈


def test_matches_page_without_condition_asks_for_input():
    app = _app()
    app.switch_page("app/pages/matches.py").run()

    assert not app.exception
    assert any("먼저 희망 직렬·지역·자격증을 입력해 주세요" in item.value for item in app.warning)


def test_open_notice_from_other_region_is_on_top():
    """새벽 점검 1번: '사무 · 서울'이어도 유일한 접수 중 동서발전이 맨 위 '지금 접수 중'에 '희망 지역 밖'으로"""
    app = _app()
    app.session_state["user_condition"] = {"tracks": ["사무"], "track": "사무", "region": "서울", "certificates": []}
    app.switch_page("app/pages/matches.py").run()

    assert not app.exception
    text = _text(app)
    head = text.index("지금 접수 중</span>")
    assert text.index("한국동서발전", head) < text.index("다음 채용 대비", head)   # 접수 중이든 접수 예정이든 지난 공고보다 위
    assert "희망 지역 밖" in text
    assert app.query_params["t"] == ["사무"] or app.query_params["t"] == "사무"   # 15번: 주소에 조건


def test_detail_header_period_query_and_raw_consistency():
    """2·15·16·17·18번: 접수 11.24 ~ 12.01 17시, 주소에 공고, 일정 줄 짝 없음, 인원은 5줄과 같은 판단"""
    dongseo = _pair("한국동서발전")
    app = _open_detail(dongseo)
    text = _text(app)
    assert "접수 2026.11.24 ~ 12.01 17시" in text
    assert dongseo in str(app.query_params["p"])
    app.toggle[0].set_value(True).run()
    raw = _text(app)[_text(app).index('<a id="raw"></a>'):]
    assert "신체검사" not in raw and "2026.03.15" not in raw
    assert "단순 비교가 어려워요" in raw and "뽑는 인원이 늘었어요" not in raw


def test_raw_titles_match_summary_and_plain_words():
    """11-22 15시 애매한 표현: 원문 대조 가점 제목 = 5줄, 개발자 말투·낱말 나열·'명시 없음' 없음, 목록은 '작년에만 있음'"""
    app = _open_detail(_pair("한국동서발전"))
    app.toggle[0].set_value(True).run()
    raw = _text(app)[_text(app).index('<a id="raw"></a>'):]
    assert "본사이전 지역인재 30% 그대로, 대상에서 IT 빠짐" in raw and "본사이전 지역인재 우대 신설" not in raw
    assert "한 장으로 묶었어요" not in raw and "명시 없음" not in raw and " 관련 변경 " not in raw
    assert "작년에만 있음" in raw and "빠진 직무분야(NCS) 2개: 운전.운송, 정보통신" in raw
    import re
    titles = re.findall(r'<div class="c-title">([^<]*)', raw)
    assert titles and not any(re.search(r"^[○ㅇ□※-]|: [○ㅇ□※-] ", title) for title in titles)


def test_application_state_by_korean_time():
    """11-22 오류 수정 작업서 01·02: 동서발전 접수 11.24 ~ 12.01 17시 → 시작 전 '접수 예정', 17시 지나면 마감, '지금'은 기간 안에서만"""
    from datetime import date, datetime

    from src.change_summary import application_state, schedule

    report = next(json.loads(path.read_text(encoding="utf-8")) for path in (SNAPSHOT_REPORTS).glob("*.json")
                  if json.loads(path.read_text(encoding="utf-8"))["institution"] == "한국동서발전")
    cases = {datetime(2026, 11, 22, 12): "upcoming", datetime(2026, 11, 24, 9): "open",
             datetime(2026, 12, 1, 16, 59): "open", datetime(2026, 12, 1, 17, 1): "closed", datetime(2026, 12, 2): "closed"}
    for now, expected in cases.items():
        assert application_state(report, now)[0] == expected, now
    assert not any(cell["current"] for cell in schedule(report, date(2026, 11, 22)))
    assert next(cell for cell in schedule(report, date(2026, 11, 24)) if cell["current"])["name"] == "지원서 접수"
    assert not any(cell["current"] for cell in schedule(report, date(2026, 12, 10)))   # 단계 사이 공백
