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
SMALL_RATIO = 0.5  # 새 공고 인원이 지금 공고의 절반 미만이면 '일부 분야' 공고로 본다


def load_pairs(root: Path = ROOT) -> dict[str, dict]:
    """기관 이름 → 지금 화면에 쓰는 짝 (핵심 3곳 + 자동 27곳)"""
    pairs = {}
    for name in ("demo_pairs.json", "auto_pairs.json"):
        path = root / "config" / name
        if path.exists():
            for pair in json.loads(path.read_text(encoding="utf-8")).get("pairs", []):
                pairs[pair["institution"]] = pair
    return pairs


def detail_item(root: Path, sn: str) -> dict:
    path = root / "data" / "api" / f"api_detail_{sn}.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return (data["result"][0] if isinstance(data.get("result"), list) else data.get("result")) or {}


def find_new(notices: list[dict], current_sn: str | None, current_start: date | None, since: date) -> list[dict]:
    """지금 공고보다 접수 시작이 늦은 신입 공채 공고 (최신 먼저).
    지금 짝이 없는 기관은 since(마지막 수집일) 이후에 시작한 공고."""
    floor = current_start or since
    found = []
    for item in notices:
        start = parse_ymd(item.get("pbancBgngYmd"))
        if not start or str(item.get("recrutPblntSn")) == str(current_sn or ""):
            continue
        if start > floor or (current_start is None and start >= since):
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
        pair = pairs.get(name) or {}
        current_sn = pair.get("curr_sn")
        current = detail_item(root, current_sn) if current_sn else {}
        try:
            notices = []
            for page in range(1, 6):
                result = client.get("list", pageNo=page, numOfRows=100, pblntInstCd=code).get("result") or []
                notices.extend(result)
                days = [parse_ymd(item.get("pbancBgngYmd")) for item in result]
                if len(result) < 100 or all(day is None or day < cutoff for day in days):
                    break
            new = find_new([item for item in notices if is_target(item)], current_sn,
                           parse_ymd(current.get("pbancBgngYmd")), since)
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
            core = False  # 11-30: 핵심 3곳도 똑같이 반영 (정확도는 evaluation/snapshot_1130 보관본으로 잼)
            # 11-30 첫 실행: 정비직·관제분야·감정평가사처럼 일부 분야만 뽑는 작은 공고가 잡혔다.
            # 지금 공고 인원의 절반이 안 되면 '일부 분야'로 표시하고, 갱신 스크립트는 기본으로 건너뛴다.
            small = headcount(item) < SMALL_RATIO * headcount(current) if current else False
            found.append({
                "institution": name,
                "core": core,
                "current_sn": current_sn,
                "current_title": current.get("recrutPbancTtl"),
                "new_sn": sn,
                "title": item.get("recrutPbancTtl"),
                "headcount": headcount(item),
                "current_headcount": headcount(current) if current else None,
                "small": small,
                "start": str(parse_ymd(item.get("pbancBgngYmd")) or ""),
                "end": str(parse_ymd(item.get("pbancEndYmd")) or ""),
                "status": status(item, today),
                "attachment": file_name,
                "attachment_kind": kind,
                "estimated_cost_usd": None if core else estimate_cost(kind),
            })
            log(f"  {name}: 새 공고 {sn} ({headcount(item)}명, {status(item, today)}) {item.get('recrutPbancTtl')}")
    return {"checked_at": today.isoformat(), "since": since.isoformat(), "new": found, "errors": errors,
            "api_calls": getattr(client, "calls", None)}


def render_markdown(result: dict) -> str:
    new = result["new"]
    lines = [f"# 새 공고 알림 ({result['checked_at']})", ""]
    if not new:
        lines.append("지금 화면에 쓰는 공고보다 새로운 신입 공채 공고가 없어요.")
    else:
        updatable = [row for row in new if not row["core"] and not row.get("small")]
        costs = [row["estimated_cost_usd"] for row in updatable if row["estimated_cost_usd"] is not None]
        lines += [f"새 공고 {len(new)}건 (반영 추천 {len(updatable)}건, 예상 비용 합계 약 ${sum(costs):.2f})", "",
                  "| 기관 | 새 공고 | 인원 | 접수 | 상태 | 공고문 | 반영 |",
                  "|---|---|---|---|---|---|---|"]
        for row in new:
            kind = {"pdf": "PDF", "image": "그림·한글(글자 옮기기 필요)", "none": "첨부 없음"}.get(row["attachment_kind"], "확인 못 함")
            cost = ("알림만 (정확도 채점 기준 공고라 자동 반영 안 함)" if row["core"] else
                    f"일부 분야 공고(지금 {row.get('current_headcount')}명)라 건너뜀" if row.get("small") else
                    f"${row['estimated_cost_usd']:.2f}" if row["estimated_cost_usd"] is not None else "-")
            if not row["core"] and not row.get("small") and row["estimated_cost_usd"] is not None:
                cost = f"추천 · 예상 ${row['estimated_cost_usd']:.2f}"
            lines.append(f"| {row['institution']} | {row['title']} ({row['new_sn']}) | {row['headcount']}명 | "
                         f"{row['start']} ~ {row['end']} | {row['status']} | {kind} | {cost} |")
        names = " ".join(dict.fromkeys(row["institution"] for row in updatable))
        if not updatable:
            lines += ["", "반영을 추천할 공고는 없어요 (핵심 3곳이거나 일부 분야만 뽑는 작은 공고). 할 일 없음."]
        else:
            lines += ["", "## 반영하려면", "",
                      "위 공고와 예상 비용을 보고 괜찮으면 **이 이슈에 댓글로 `반영`이라고 쓰세요.** "
                      "GitHub이 반영 추천 공고 전부를 처리하고, 점검·테스트를 통과하면 바로 사이트에 올려요 (10분쯤). "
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
