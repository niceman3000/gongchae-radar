# -*- coding: utf-8 -*-
"""
새 공고 반영 (11-30, 반자동 갱신 2단계 · 사람이 고른 기관만 · AI 비용 상한)

순서 (한 줄로 이어서 실행)
  ① 수집: 고른 새 공고를 '올해 공고'로 고정하고 약 1년 전 공고와 다시 짝짓기, 상세·공고문 받기 (무료)
  ② 글자 옮기기: 공고문이 그림·스캔·한글이면 AI가 글자로 옮김 (유료, 필요한 곳만)
  ③ 비교: 작년 대비 변경 후보·일정·인원 (무료, 코드)
  ④ 자격·가점 추출: AI가 뽑고, 인용이 원문에 실제로 있는지 코드가 대조 (유료)
  ⑤ 데이터 점검: 리포트 규격, 추출 항목, 예시 조건 판정이 오류 없이 도는지 (무료)
  ⑥ 테스트: pytest
  끝나면 바뀐 기관·비용·점검 결과와 commit·push 명령을 보여 준다. push는 사람이 한다.

실행 (프로젝트 최상위 폴더, PowerShell)
  먼저 새 공고 찾기:  .\\.venv\\Scripts\\python.exe tools\\check_new_notices.py
  계획만 보기:       .\\.venv\\Scripts\\python.exe tools\\update_notices.py
  반영:             $env:ANTHROPIC_API_KEY = "키"   (JOB_API_KEY도 필요)
                     .\\.venv\\Scripts\\python.exe tools\\update_notices.py --run --only 한국가스공사 한국도로공사
  공고 번호를 직접:  --pick 한국가스공사=306123

되돌리기 (push 전): git restore config data evaluation results stage2
"""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import collect_institutions as collector  # noqa: E402
from tools.check_new_notices import COST_IMAGE, COST_PDF, OUT_DIR  # noqa: E402

UPDATE_LOG = OUT_DIR / "update_log.json"
CHANGED_PATHS = ["config", "data", "evaluation", "results", "stage2"]


def choose(new_rows: list[dict], only: list[str] | None, picks: dict[str, str]) -> tuple[list[dict], list[str]]:
    """반영할 (기관, 새 공고) 고르기. 기관마다 가장 최신 공고 하나. --pick이 있으면 그 번호.
    핵심 3곳(정답지 공고)은 뺀다. (고른 목록, 안내 문구)"""
    notes, chosen = [], {}
    for row in new_rows:
        name = row["institution"]
        if only and name not in only:
            continue
        if row.get("core"):
            note = f"{name}: 핵심 3곳은 정확도 채점의 정답지 공고라 자동 갱신하지 않아요 (알림만)"
            if note not in notes:
                notes.append(note)
            continue
        if name in picks and str(row["new_sn"]) != picks[name]:
            continue
        if row.get("small") and name not in picks:
            notes.append(f"{name}: {row['new_sn']} {row.get('title') or ''} → 지금 공고({row.get('current_headcount')}명)보다 "
                         f"작은 일부 분야 공고({row.get('headcount')}명)라 건너뜀 (꼭 하려면 --pick {name}={row['new_sn']})")
            continue
        chosen.setdefault(name, row)  # new_notices.json은 기관마다 최신 공고가 먼저
    for name, sn in picks.items():
        if name not in chosen:
            chosen[name] = {"institution": name, "new_sn": sn, "title": "(직접 지정)", "attachment_kind": "unknown"}
    for name in only or []:
        if name not in chosen and not any(name in note for note in notes):
            notes.append(f"{name}: 새 공고 목록에 없어요 (check_new_notices.py를 먼저 돌리거나 --pick {name}=공고번호)")
    return list(chosen.values()), notes


def planned_cost(rows: list[dict]) -> float:
    return sum(COST_IMAGE if row.get("attachment_kind") != "pdf" else COST_PDF for row in rows)


def spent_so_far(root: Path = ROOT) -> float:
    """지금까지 기록된 AI 사용액 합계 (추출 + 글자 옮기기)"""
    total = 0.0
    for path, key in ((root / "evaluation/ai_extracted/usage.json", "cost_usd"), (root / "data/ocr/usage.json", "cost")):
        if path.exists():
            total += sum(float(row.get(key) or 0) for row in json.loads(path.read_text(encoding="utf-8")))
    return total


def check_data(names: list[str], root: Path = ROOT) -> list[str]:
    """⑤ 데이터 점검. 문제 목록(빈 목록이면 통과). 오류(멈춤)와 주의(진행)를 문구로 구분한다."""
    from src.eligibility import UserCondition, evaluate  # noqa: PLC0415 - 무거운 모듈은 점검 때만
    from src.report_builder import validate_report  # noqa: PLC0415
    from tools.build_auto_reports import all_pairs  # noqa: PLC0415

    problems = []
    pairs = {pair["institution"]: pair for pair in all_pairs(root)}
    for name in names:
        pair = pairs.get(name)
        if not pair:
            problems.append(f"오류 · {name}: 짝 목록에 없음")
            continue
        prefix = str(pair["pair_id"]).split("-", 1)[0]
        path = root / "data" / "reports" / f"report_{prefix}.json"
        if not path.exists():
            problems.append(f"오류 · {name}: 리포트 파일 없음 ({path.name})")
            continue
        report = json.loads(path.read_text(encoding="utf-8"))
        try:
            validate_report(report)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"오류 · {name}: 리포트 규격 위반 ({str(exc)[:120]})")
            continue
        if report.get("pair_id") != pair["pair_id"]:
            problems.append(f"오류 · {name}: 리포트가 새 공고({pair['curr_sn']}) 것이 아님")
        extracted = root / "evaluation" / "ai_extracted" / f"{prefix}_requirements.json"
        data = json.loads(extracted.read_text(encoding="utf-8")) if extracted.exists() else {}
        if data.get("pair_id") != pair["pair_id"] or not data.get("items"):
            problems.append(f"주의 · {name}: 지원 자격·가점 추출이 없음 → 화면에서 '확인 필요'로 보여요")
        try:
            for track, certs in (("전기", ("전기기사",)), ("사무", ())):
                evaluate(UserCondition(track=track, region="서울", certificates=certs), report)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"오류 · {name}: 예시 조건 판정에서 오류 ({type(exc).__name__}: {str(exc)[:100]})")
    return problems


def run_tests(root: Path = ROOT) -> tuple[bool, str]:
    process = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=root,
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = "\n".join((process.stdout or "").strip().splitlines()[-15:])
    return process.returncode == 0, tail


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="새 공고 반영 (반자동)")
    parser.add_argument("--run", action="store_true", help="실제로 반영 (없으면 계획·예상 비용만)")
    parser.add_argument("--only", nargs="*", help="반영할 기관 이름")
    parser.add_argument("--pick", nargs="*", default=[], help="공고 번호 직접 지정: 기관이름=공고번호")
    parser.add_argument("--max-cost", type=float, default=3.0, help="이번 실행 AI 비용 상한 $ (기본 3)")
    parser.add_argument("--skip-tests", action="store_true", help="pytest 건너뛰기 (권장하지 않음)")
    args = parser.parse_args(argv)

    picks = dict(item.split("=", 1) for item in args.pick if "=" in item)
    new_path = OUT_DIR / "new_notices.json"
    new_rows = json.loads(new_path.read_text(encoding="utf-8")).get("new", []) if new_path.exists() else []
    if not new_rows and not picks:
        print("새 공고 목록이 없어요. 먼저 실행: .\\.venv\\Scripts\\python.exe tools\\check_new_notices.py")
        return 1
    rows, notes = choose(new_rows, args.only, picks)
    for note in notes:
        print(f"  - {note}")
    if not rows:
        print("반영할 공고가 없어요.")
        return 1

    print(f"\n반영 계획 {len(rows)}곳 (예상 AI 비용 약 ${planned_cost(rows):.2f}, 상한 ${args.max_cost})")
    for row in rows:
        print(f"  {row['institution']}: {row.get('current_sn') or '-'} → {row['new_sn']} {row.get('title') or ''}")
    if not args.run:
        print("\n실제로 반영하려면 --run 을 붙이세요. 반영할 기관만 --only 로 고르는 걸 추천해요.")
        return 0

    for key in ("JOB_API_KEY", "ANTHROPIC_API_KEY"):
        if not os.environ.get(key, "").strip():
            raise SystemExit(f"{key} 환경변수가 없습니다. 이 PowerShell 창에서 $env:{key} = \"키\" 를 먼저 입력하세요.")
    names = [row["institution"] for row in rows]
    start_spent = spent_so_far()

    print("\n① 수집 (무료)")
    config_path = ROOT / "config/institutions.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    client = collector.ApiClient(os.environ["JOB_API_KEY"].strip(), 400)
    result = collector.collect(client, config["institutions"], only=names,
                               pins={row["institution"]: str(row["new_sn"]) for row in rows})
    collector.save_results(config, config_path, result, names)
    done = {pair["institution"]: pair for pair in result["pairs"]}
    updated = [name for name in names if name in done and done[name]["curr_sn"] == str(
        next(row["new_sn"] for row in rows if row["institution"] == name))]
    for name in names:
        if name not in updated:
            print(f"  {name}: 새 공고로 짝을 짓지 못해 반영하지 않음 (위 수집 기록 참고)")
    if not updated:
        print("반영된 기관이 없어요. 바뀐 파일은 git restore 로 되돌릴 수 있어요.")
        return 1

    from tools import build_auto_reports, extract_requirements, ocr_notices  # noqa: PLC0415

    print("\n② 그림·스캔·한글 공고문 글자 옮기기 (필요한 곳만, 유료)")
    if ocr_notices.targets(updated, None):
        ocr_notices.main(["--run", "--only", *updated, "--max-cost", f"{max(args.max_cost / 2, 0.1):.2f}"])
    else:
        print("  모두 글자 PDF라 필요 없음")

    print("\n③ 작년 대비 비교 (무료)")
    build_auto_reports.build_all(only=updated)

    remaining = max(args.max_cost - (spent_so_far() - start_spent), 0.0)
    print(f"\n④ 지원 자격·가점 추출 (유료, 남은 상한 ${remaining:.2f})")
    if remaining > 0:
        extract_requirements.main(["--run", "--only", *updated, "--max-cost", f"{remaining:.2f}"])
        build_auto_reports.build_all(only=updated)
    else:
        print("  비용 상한에 닿아 건너뜀 → 나중에 extract_requirements.py --run --only ... 로 이어서")

    print("\n⑤ 데이터 점검")
    problems = check_data(updated)
    for problem in problems:
        print(f"  {problem}")
    errors = [problem for problem in problems if problem.startswith("오류")]
    if not problems:
        print("  통과")

    tests_ok, tail = (True, "건너뜀") if args.skip_tests else run_tests()
    print(f"\n⑥ 테스트: {'통과' if tests_ok else '실패'}\n{tail}")

    spent = spent_so_far() - start_spent
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    log = json.loads(UPDATE_LOG.read_text(encoding="utf-8")) if UPDATE_LOG.exists() else []
    log.append({"date": date.today().isoformat(),
                "updated": [{"institution": name, "curr_sn": done[name]["curr_sn"], "prev_sn": done[name]["prev_sn"],
                             "title": done[name]["pair_name"]} for name in updated],
                "cost_usd": round(spent, 4), "problems": problems, "tests_ok": tests_ok})
    UPDATE_LOG.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"\n반영 {len(updated)}곳 · 이번 AI 비용 ${spent:.3f}")
    if errors or not tests_ok:
        print("오류가 있어 올리지 않는 걸 권해요. 내용을 확인하고, 되돌리려면:")
        print("  git restore " + " ".join(CHANGED_PATHS))
        return 2
    print("올리려면 (한 줄씩):")
    print("  git add " + " ".join(CHANGED_PATHS))
    print(f'  git commit -m "새 공고 반영: {", ".join(updated)}"')
    print("  git push")
    print("그다음 Streamlit에서 Reboot app (옛 데이터가 남아 있지 않게)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
