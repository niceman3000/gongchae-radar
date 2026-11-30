# -*- coding: utf-8 -*-
"""
새 공고 찾기 (11-30, 반자동 갱신 1단계 · 무료 · AI 호출 없음)

하는 일
  기관마다 정부 채용정보 API에서 최근 공고를 보고, 지금 화면에 쓰는 '올해 공고'보다 접수 시작이 늦은
  신입 공채 공고가 있으면 '새 공고'로 모은다. 사이트 데이터는 바꾸지 않는다.
  결과: data/updates/new_notices.json (갱신 스크립트가 읽음), data/updates/new_notices.md (사람이 읽음)

실행 (프로젝트 최상위 폴더, PowerShell)
  $env:JOB_API_KEY = "data.go.kr 일반 인증키(Decoding)"
  .\\.venv\\Scripts\\python.exe tools\\check_new_notices.py

그다음 (사람이 목록을 보고 반영할 기관을 고름)
  .\\.venv\\Scripts\\python.exe tools\\update_notices.py              ← 계획·예상 비용만 (돈 안 듦)
  .\\.venv\\Scripts\\python.exe tools\\update_notices.py --run --only 한국가스공사

GitHub Actions(.github/workflows/check_new_notices.yml)가 매일 이 스크립트를 돌려 새 공고가 있으면 이슈로 알린다.
핵심 3곳(한전·한수원·중부발전)도 다른 곳과 똑같이 다룬다. 정확도 기록은 evaluation/snapshot_1130 보관본으로 잰다.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.collect_institutions import (  # noqa: E402  (표준 라이브러리만 쓰는 모듈)
    ApiClient,
    headcount,
    is_target,
    parse_ymd,
    resolve_codes,
)

OUT_DIR = ROOT / "data" / "updates"
RECENT_DAYS = 400  # 새 공고는 최근 1년 남짓만 본다 (목록 쪽 수를 아끼려고)

# 공고 1곳 갱신 예상 비용(달러). evaluation/ai_extracted/usage.json 실제 기록 기준:
# 자격·가점 추출(Sonnet 5.5) 곳당 약 $0.10~0.20, 그림·스캔 공고는 글자 옮기기(Haiku 5.5) 약 $0.05가 더 든다.
COST_PDF = 0.20
COST_IMAGE = 0.30
# 교체·추가 규칙 (11-30): 어떤 직렬도 사라지지 않게
#   지금 공고의 직렬(NCS 분류)이 전부 더 새 공고(들)에 들어 있으면 그 공고는 정리(교체), 하나라도 남으면 그대로 두고 추가
#   예) 2차(기계·전기) + 새 공고(전기·사무) → 기계가 남으니 추가. 그 뒤 새 공고(기계·화학) → 2차의 직렬이 다 덮여 2차 정리


def load_pairs(root: Path = ROOT) -> dict[str, list[dict]]:
    """기관 이름 → 지금 화면에 쓰는 짝 목록 (한 기관에 공고 여러 개일 수 있음, 11-30)"""
    from tools.pairs import all_pairs  # noqa: PLC0415 - 표준 라이브러리만 쓰는 모듈

    pairs: dict[str, list[dict]] = {}
    for pair in all_pairs(root):
        pairs.setdefault(pair["institution"], []).append(pair)
    return pairs


def tracks(item: dict) -> set[str]:
    """공고의 직렬 = NCS 대분류 목록 (예: 기계, 전기.전자, 경영.회계.사무)"""
    return {value.strip() for value in str(item.get("ncsCdNmLst") or "").split(",") if value.strip()}


def decide(item: dict, current: list[tuple[dict, dict]]) -> tuple[str, list[dict], list[str]]:
    """새 공고 item이 들어오면 정리될 지금 공고들과 남는 직렬.
    current = [(짝, 그 짝 올해 공고 상세)]. 돌려줌: ('교체' 또는 '추가', 정리될 짝 목록, 새 공고에 없어 남는 직렬)
    - 지금 공고마다, 그 공고보다 새 공고들(새 공고 포함)의 직렬을 합쳐 그 공고 직렬을 다 덮으면 정리한다
    - 새 공고 직렬 정보가 없으면 기본 공고(열쇠 없는 것)를 교체한다 (예전 규칙)"""
    new = tracks(item)
    if not new:
        primary = next((pair for pair, _ in current if not pair.get("key")), None)
        return ("교체", [primary], []) if primary else ("추가", [], [])
    new_start = parse_ymd(item.get("pbancBgngYmd")) or date.max
    retired = []
    for pair, detail in current:
        old = tracks(detail)
        start = parse_ymd(detail.get("pbancBgngYmd")) or date.min
        newer = set(new)
        for other, other_detail in current:
            if other is not pair and (parse_ymd(other_detail.get("pbancBgngYmd")) or date.min) > start:
                newer |= tracks(other_detail)
        if old and start < new_start and old <= newer:
            retired.append(pair)
    kept = [(pair, tracks(detail)) for pair, detail in current if pair not in retired]
    closest = max(kept, key=lambda row: len(row[1] & new), default=(None, set()))
    missing = sorted(closest[1] - new) if closest[0] is not None and closest[1] & new else []
    return ("교체" if retired else "추가"), retired, missing


def detail_item(root: Path, sn: str) -> dict:
    path = root / "data" / "api" / f"api_detail_{sn}.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return (data["result"][0] if isinstance(data.get("result"), list) else data.get("result")) or {}


def find_new(notices: list[dict], known: set[str], floor: date) -> list[dict]:
    """아직 화면에 없는(known에 없는) 공고 중 floor 뒤에 접수를 시작한 신입 공채 (최신 먼저).
    floor = 그 기관 지금 공고들 중 가장 이른 접수 시작일, 짝이 없으면 마지막 수집일."""
    found = []
    for item in notices:
        start = parse_ymd(item.get("pbancBgngYmd"))
        if start and str(item.get("recrutPblntSn")) not in known and start > floor:
            found.append(item)
    return sorted(found, key=lambda item: (parse_ymd(item["pbancBgngYmd"]), headcount(item)), reverse=True)


def status(item: dict, today: date) -> str:
    start, end = parse_ymd(item.get("pbancBgngYmd")), parse_ymd(item.get("pbancEndYmd"))
    if start and today < start:
        return "접수 예정"
    if end and today > end:
        return "마감"
    return "접수 중"


def attachment_kind(detail: dict) -> tuple[str, str]:
    """(공고문 파일 이름, 종류: pdf / image / none)"""
    files = [file for file in detail.get("files") or [] if file.get("atchFileType") == "A"]
    if not files:
        return "", "none"
    name = str(files[0].get("atchFileNm") or "")
    return name, "pdf" if name.lower().endswith(".pdf") else "image"


def estimate_cost(kind: str) -> float | None:
    return {"pdf": COST_PDF, "image": COST_IMAGE}.get(kind)


def check(client, institutions: list[dict], pairs: dict[str, dict], *, today: date, since: date,
          root: Path = ROOT, max_details: int = 40, log=print) -> dict:
    resolve_codes(client, [item for item in institutions if not item.get("pblntInstCd")], max_pages=30, log=log)
    cutoff = today - timedelta(days=RECENT_DAYS)
    found, errors, details = [], [], 0
    for institution in institutions:
        name = institution["name"]
        code = institution.get("pblntInstCd")
        if not code:
            errors.append({"institution": name, "reason": "기관코드 못 찾음"})
            continue
        current = [(pair, detail_item(root, str(pair["curr_sn"]))) for pair in pairs.get(name, [])]
        known = {str(pair[side]) for pair, _ in current for side in ("prev_sn", "curr_sn")}
        starts = [parse_ymd(detail.get("pbancBgngYmd")) for _, detail in current]
        floor = min([day for day in starts if day] or [since])
        try:
            notices = []
            for page in range(1, 6):
                result = client.get("list", pageNo=page, numOfRows=100, pblntInstCd=code).get("result") or []
                notices.extend(result)
                days = [parse_ymd(item.get("pbancBgngYmd")) for item in result]
                if len(result) < 100 or all(day is None or day < cutoff for day in days):
                    break
            new = find_new([item for item in notices if is_target(item)], known, floor)
        except RuntimeError as exc:
            errors.append({"institution": name, "reason": f"API 오류: {exc}"})
            continue
        for item in new:
            sn = str(item["recrutPblntSn"])
            file_name, kind = "", "unknown"
            if details < max_details:
                try:
                    data = client.get("detail", sn=sn)
                    detail = data["result"][0] if isinstance(data.get("result"), list) else data.get("result") or {}
                    file_name, kind = attachment_kind(detail)
                    details += 1
                except RuntimeError as exc:
                    log(f"  {name} {sn}: 상세 못 받음 ({exc})")
            action, retired, missing = decide(item, current)
            titles = [detail.get("recrutPbancTtl") for pair, detail in current if pair in retired]
            found.append({
                "institution": name,
                "core": False,  # 11-30: 핵심 3곳도 똑같이 반영 (정확도는 evaluation/snapshot_1130 보관본으로 잼)
                "action": action,
                "replaces_pair_ids": [pair["pair_id"] for pair in retired],
                "replaces_titles": titles,
                "kept_tracks": missing,   # 겹치는 지금 공고에서 새 공고에 없어 남는 직렬 (그래서 그 공고는 유지)
                "current_titles": [detail.get("recrutPbancTtl") for _, detail in current],
                "new_sn": sn,
                "title": item.get("recrutPbancTtl"),
                "headcount": headcount(item),
                "tracks": sorted(tracks(item)),
                "start": str(parse_ymd(item.get("pbancBgngYmd")) or ""),
                "end": str(parse_ymd(item.get("pbancEndYmd")) or ""),
                "status": status(item, today),
                "attachment": file_name,
                "attachment_kind": kind,
                "estimated_cost_usd": estimate_cost(kind),
            })
            # 같은 기관의 더 새 새공고들이 이 공고 직렬을 다 덮으면 건너뜀 (최신 공고가 먼저 처리됨)
            newer_new = set()
            for row in found[:-1]:
                if row["institution"] == name:
                    newer_new |= set(row["tracks"])
            if found[-1]["tracks"] and set(found[-1]["tracks"]) <= newer_new:
                found[-1]["action"] = "건너뜀"
            log(f"  {name}: 새 공고 {sn} ({headcount(item)}명, {status(item, today)}) {item.get('recrutPbancTtl')}")
    return {"checked_at": today.isoformat(), "since": since.isoformat(), "new": found, "errors": errors,
            "api_calls": getattr(client, "calls", None)}


def render_markdown(result: dict) -> str:
    new = result["new"]
    lines = [f"# 새 공고 알림 ({result['checked_at']})", ""]
    if not new:
        lines.append("지금 화면에 쓰는 공고보다 새로운 신입 공채 공고가 없어요.")
    else:
        costs = [row["estimated_cost_usd"] for row in new
                 if row["estimated_cost_usd"] is not None and row.get("action") != "건너뜀"]
        lines += [f"새 공고 {len(new)}건 (예상 비용 합계 약 ${sum(costs):.2f})", "",
                  "| 기관 | 새 공고 | 인원 | 직렬 | 접수 | 상태 | 반영하면 | 예상 비용 |",
                  "|---|---|---|---|---|---|---|---|"]
        for row in new:
            if row.get("action") == "건너뜀":
                effect = "건너뜀: 이 공고 직렬을 더 새 공고가 다 뽑음"
            elif row.get("action") == "교체":
                gone = ", ".join(f"'{title}'" for title in row.get("replaces_titles") or []) or "지금 공고"
                effect = f"교체: {gone} 정리 (그 공고 직렬이 모두 새 공고에 있음)"
            elif row.get("kept_tracks"):
                effect = f"추가: 지금 공고 유지 ({', '.join(row['kept_tracks'])} 직렬이 새 공고에 없음)"
            else:
                effect = "추가: 지금 공고와 직렬이 달라 함께 보여 줌"
            kind = "" if row["attachment_kind"] == "pdf" else " (그림 공고, 글자 옮기기 포함)"
            cost = f"${row['estimated_cost_usd']:.2f}{kind}" if row["estimated_cost_usd"] is not None else "공고문 없음"
            lines.append(f"| {row['institution']} | {row['title']} ({row['new_sn']}) | {row['headcount']}명 | "
                         f"{', '.join(row.get('tracks') or []) or '-'} | {row['start']} ~ {row['end']} | {row['status']} | "
                         f"{effect} | {cost} |")
        updatable = [row for row in new if row.get("action") != "건너뜀"]
        names = " ".join(dict.fromkeys(row["institution"] for row in updatable))
        if updatable:
            lines += ["", "## 반영하려면", "",
                      "위 공고와 예상 비용을 보고 괜찮으면 **이 이슈에 댓글로 `반영`이라고 쓰세요.** "
                      "GitHub이 위 공고 전부('건너뜀' 빼고)를 처리하고, 점검·테스트를 통과하면 바로 사이트에 올려요 (10분쯤). "
                      "점검에서 문제가 나오면 사이트는 그대로 두고 확인 요청을 댓글로 남겨요.", "",
                      f"몇 곳만 하려면 댓글에 기관 이름을 같이 쓰세요. 예: `반영 {names.split()[0]}` "
                      "(적은 기관만 반영, 안 적은 기관은 그대로)", "",
                      "<details><summary>PC에서 하려면</summary>", "", "```",
                      ".\\.venv\\Scripts\\python.exe tools\\check_new_notices.py",
                      f".\\.venv\\Scripts\\python.exe tools\\update_notices.py --run --only {names}", "```",
                      "</details>"]
    if result["errors"]:
        lines += ["", "## 확인하지 못한 기관", ""] + [f"- {row['institution']}: {row['reason']}" for row in result["errors"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="새 공고 찾기 (무료, AI 호출 없음)")
    parser.add_argument("--max-calls", type=int, default=400, help="API 호출 상한 (data.go.kr 개발계정은 하루 1,000회)")
    parser.add_argument("--out", default=str(OUT_DIR), help="결과를 쓸 폴더")
    args = parser.parse_args(argv)

    key = os.environ.get("JOB_API_KEY", "").strip()
    if not key:
        raise SystemExit("JOB_API_KEY 환경변수가 없습니다. 파일 맨 위의 실행 방법을 보세요.")
    config = json.loads((ROOT / "config/institutions.json").read_text(encoding="utf-8"))
    log_path = ROOT / "data/api/collect_log.json"
    since = parse_ymd(str(json.loads(log_path.read_text(encoding="utf-8")).get("collected_at", "")).replace("-", "")) \
        if log_path.exists() else None
    today = date.today()
    result = check(ApiClient(key, args.max_calls), config["institutions"], load_pairs(),
                   today=today, since=since or today - timedelta(days=30))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "new_notices.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    markdown = render_markdown(result)
    (out / "new_notices.md").write_text(markdown, encoding="utf-8")
    print("\n" + markdown)
    print(f"API 호출 {result['api_calls']}회 → {out / 'new_notices.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
