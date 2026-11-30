# -*- coding: utf-8 -*-
"""
새 공고 반영 (11-30, 반자동 갱신 2단계 · 사람이 고른 기관만 · AI 비용 상한)

한 기관에 공고 여러 개 (11-30): 새 공고마다 '교체'(지금 공고와 직렬이 절반 이상 겹침 → 다음 차수·다음 해 같은 공채)
또는 '추가'(직렬이 다름 → 지금 공고 옆에 함께)를 tools/check_new_notices.py가 정해 두고, 여기서 그대로 처리한다.

순서 (한 줄로 이어서 실행)
  ① 수집: 고른 새 공고를 '올해 공고'로 고정하고 약 1년 전 공고와 다시 짝짓기, 상세·공고문 받기 (무료)
  ② 글자 옮기기: 공고문이 그림·스캔·한글이면 AI가 글자로 옮김 (유료, 필요한 곳만)
  ③ 비교: 작년 대비 변경 후보·일정·인원 (무료, 코드)
  ④ 자격·가점 추출: AI가 뽑고, 인용이 원문에 실제로 있는지 코드가 대조 (유료)
  ⑤ 데이터 점검: 리포트 규격, 추출 항목, 예시 조건 판정이 오류 없이 도는지 (무료)
  ⑥ 테스트: pytest
  끝나면 바뀐 기관·비용·점검 결과와 commit·push 명령을 보여 준다. push는 사람이 한다.
  종료 코드: 0 통과, 1 반영한 기관 없음, 2 오류(올리지 말 것), 3 주의 항목 있음(읽고 판단)
  GitHub에서는 Actions '새 공고 반영'이 이 스크립트를 돌리고 결과를 Pull request로 올린다 (.github/workflows/apply_new_notices.yml)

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
from tools.pairs import all_pairs, pair_key  # noqa: E402
from tools.check_new_notices import COST_IMAGE, COST_PDF, OUT_DIR, decide, detail_item  # noqa: E402

UPDATE_LOG = OUT_DIR / "update_log.json"
CHANGED_PATHS = ["config", "data", "evaluation", "results", "stage2"]


def choose(new_rows: list[dict], only: list[str] | None, picks: dict[str, str]) -> tuple[list[dict], list[str]]:
    """반영할 새 공고 고르기 (한 기관에 여러 개 가능). '건너뜀'은 뺀다. --pick 기관=번호면 그 기관은 그 공고만.
    (고른 목록, 안내 문구)"""
    notes, chosen = [], []
    for row in new_rows:
        name = row["institution"]
        if only and name not in only:
            continue
        if row.get("core"):  # 11-30 이전 목록
            note = f"{name}: 옛 알림 목록이에요. check_new_notices.py를 다시 돌려 주세요"
            if note not in notes:
                notes.append(note)
            continue
        if name in picks:
            if str(row["new_sn"]) == picks[name]:
                chosen.append(row)
            continue
        if row.get("action") == "건너뜀":
            notes.append(f"{name}: {row['new_sn']} {row.get('title') or ''} → 같은 공고를 더 새 공고가 교체해서 건너뜀")
            continue
        chosen.append(row)
    for name, sn in picks.items():
        if not any(row["institution"] == name for row in chosen):
            chosen.append({"institution": name, "new_sn": sn, "title": "(직접 지정)", "attachment_kind": "unknown"})
    for name in only or []:
        if not any(row["institution"] == name for row in chosen) and not any(name in note for note in notes):
            notes.append(f"{name}: 새 공고 목록에 없어요 (check_new_notices.py를 먼저 돌리거나 --pick {name}=공고번호)")
    return chosen, notes


def planned_cost(rows: list[dict]) -> float:
    return sum(COST_IMAGE if row.get("attachment_kind") != "pdf" else COST_PDF for row in rows)


def spent_so_far(root: Path = ROOT) -> float:
    """지금까지 기록된 AI 사용액 합계 (추출 + 글자 옮기기)"""
    total = 0.0
    for path, key in ((root / "evaluation/ai_extracted/usage.json", "cost_usd"), (root / "data/ocr/usage.json", "cost")):
        if path.exists():
            total += sum(float(row.get(key) or 0) for row in json.loads(path.read_text(encoding="utf-8")))
    return total


def place_pair(new: dict, action: str, replaced: dict | None, root: Path = ROOT) -> dict:
    """새 짝을 config/auto_pairs.json에 넣는다. 교체면 바꿀 짝을 빼고 그 자리(파일 이름 열쇠)를 이어받고,
    추가면 '기관코드_공고번호' 열쇠로 따로 둔다. 바꿀 짝이 핵심 3곳(demo_pairs)이면 거기서 뺀다. 넣은 짝을 돌려준다."""
    pair = dict(new)
    code = str(pair["pair_id"]).split("-", 1)[0]
    if action == "추가":
        pair["key"] = f"{code}_{pair['curr_sn']}"
    elif replaced and replaced.get("key"):
        pair["key"] = f"{code}_{pair['curr_sn']}"
    else:
        pair.pop("key", None)  # 기관의 기본 공고 자리 (report_<기관코드>.json)
    for name in ("auto_pairs.json", "demo_pairs.json"):
        path = root / "config" / name
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        kept = [item for item in data.get("pairs", [])
                if not (replaced and item.get("pair_id") == replaced.get("pair_id"))
                and not (item.get("institution") == pair["institution"] and item.get("curr_sn") == pair["curr_sn"])]
        if name == "auto_pairs.json":
            kept.append(pair)
        if kept != data.get("pairs", []):
            data["pairs"] = kept
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return pair


def retire_old(replaced_ids: set[str], root: Path = ROOT) -> list[str]:
    """교체된 공고의 옛 리포트 파일을 지운다 (화면에 두 번 나오지 않게). 지운 파일 이름 목록.
    정확도 측정 당시 자료는 evaluation/snapshot_1130에 따로 있다."""
    removed = []
    for path in sorted((root / "data" / "reports").glob("report_*.json")):
        if json.loads(path.read_text(encoding="utf-8")).get("pair_id") in replaced_ids:
            path.unlink()
            removed.append(path.name)
    return removed


def check_data(pair_ids: list[str], root: Path = ROOT) -> list[str]:
    """⑤ 데이터 점검 (공고 짝마다). 문제 목록(빈 목록이면 통과). '오류'(올리지 말 것)와 '주의'(읽고 판단)로 나눈다."""
    from src.eligibility import UserCondition, evaluate  # noqa: PLC0415 - 무거운 모듈은 점검 때만
    from src.report_builder import validate_report  # noqa: PLC0415

    problems = []
    pairs = {pair["pair_id"]: pair for pair in all_pairs(root)}
    for pair_id in pair_ids:
        pair = pairs.get(pair_id)
        if not pair:
            problems.append(f"오류 · {pair_id}: 짝 목록에 없음")
            continue
        name = f"{pair['institution']}({pair['curr_sn']})"
        key = pair_key(pair)
        path = root / "data" / "reports" / f"report_{key}.json"
        if not path.exists():
            problems.append(f"오류 · {name}: 리포트 파일 없음 ({path.name})")
            continue
        report = json.loads(path.read_text(encoding="utf-8"))
        try:
            validate_report(report)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"오류 · {name}: 리포트 규격 위반 ({str(exc)[:120]})")
            continue
        if report.get("pair_id") != pair_id:
            problems.append(f"오류 · {name}: 리포트가 이 공고 것이 아님")
        extracted = root / "evaluation" / "ai_extracted" / f"{key}_requirements.json"
        data = json.loads(extracted.read_text(encoding="utf-8")) if extracted.exists() else {}
        if data.get("pair_id") != pair_id or not data.get("items"):
            problems.append(f"주의 · {name}: 지원 자격·가점 추출이 없음 → 화면에서 '확인 필요'로 보여요")
        try:
            for track, certs in (("전기", ("전기기사",)), ("사무", ())):
                evaluate(UserCondition(track=track, region="서울", certificates=certs), report)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"오류 · {name}: 예시 조건 판정에서 오류 ({type(exc).__name__}: {str(exc)[:100]})")
    reports = {}
    for path in (root / "data" / "reports").glob("report_*.json"):
        pair_id = json.loads(path.read_text(encoding="utf-8")).get("pair_id")
        if pair_id in reports:
            problems.append(f"오류 · 같은 공고 리포트가 두 개: {reports[pair_id]}, {path.name}")
        reports[pair_id] = path.name
    return problems


KIND_NAMES = {"major": "지원 가능 전공", "accepted": "전공 대신 인정 자격증", "required": "필수 자격증", "bonus": "자격증 가점"}


def describe(done: dict, root: Path = ROOT, max_items: int = 12) -> list[str]:
    """반영 요약(기관·공고별): 교체/추가, 공고, 비교 결과, AI가 뽑은 자격·가점과 근거 쪽수"""
    pair = done["pair"]
    key = pair_key(pair)
    report_path = root / "data" / "reports" / f"report_{key}.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
    curr, prev = report.get("curr") or {}, report.get("prev") or {}

    def period(side: dict) -> str:
        days = side.get("period") or {}
        return "~".join(f"{str(day)[:4]}.{str(day)[4:6]}.{str(day)[6:8]}" for day in (days.get("start"), days.get("end")) if day)

    effect = (f"교체 ('{done['replaced_title']}' 대신)" if done["action"] == "교체" and done.get("replaced_title")
              else "교체" if done["action"] == "교체" else "추가 (지금 공고와 직렬이 달라 함께 보여 줌)")
    lines = [f"### {pair['institution']} · {effect}", "",
             f"- 올해(새) 공고: {curr.get('title', '-')} ({pair['curr_sn']}, 접수 {period(curr)})",
             f"- 작년(비교) 공고: {prev.get('title', '-')} ({pair['prev_sn']}, 접수 {period(prev)})",
             f"- 작년 대비 변경 후보 {len(report.get('changes') or [])}건"]
    extracted = root / "evaluation" / "ai_extracted" / f"{key}_requirements.json"
    data = json.loads(extracted.read_text(encoding="utf-8")) if extracted.exists() else {}
    items = (data.get("items") or []) if data.get("pair_id") == pair["pair_id"] else []
    if not items:
        return lines + ["- AI 지원 자격·가점 추출: **없음** (화면에서 '확인 필요'로 보임)", ""]
    counts = {kind: sum(1 for item in items if item.get("kind") == kind) for kind in KIND_NAMES}
    lines.append("- AI 지원 자격·가점 추출: " + ", ".join(f"{KIND_NAMES[kind]} {n}개" for kind, n in counts.items() if n)
                 + " (모두 인용이 원문 그 쪽에 있는지 코드로 대조 통과)")
    lines += ["", "| 종류 | 내용 | 점수 | 근거 쪽 |", "|---|---|---|---|"]
    for item in items[:max_items]:
        pages = ", ".join(sorted({str(ev.get("page")) for ev in item.get("evidence") or []}))
        points = f"{item['points']}{item.get('unit', '')}" if item.get("points") is not None else ""
        text = str(item.get("name", "")).replace("|", "/")
        lines.append(f"| {KIND_NAMES.get(item.get('kind'), item.get('kind'))} | {text} | {points} | {pages} |")
    if len(items) > max_items:
        lines.append(f"| … | 외 {len(items) - max_items}개 | | |")
    return lines + [""]


def write_summary(path: Path, done: list[dict], skipped: list[str], problems: list[str], tests_ok: bool,
                  tail: str, spent: float, root: Path = ROOT) -> None:
    errors = [problem for problem in problems if problem.startswith("오류")]
    verdict = ("⛔ **오류가 있어요. Merge하지 말고 Close하세요.**" if errors or not tests_ok
               else "⚠️ **주의 항목이 있어요.** 아래 '데이터 점검 결과'를 읽고, 괜찮으면 Merge하세요." if problems
               else "✅ 데이터 점검·테스트 통과.")
    names = ", ".join(f"{row['pair']['institution']}({row['action']})" for row in done) or "없음"
    lines = [f"## 새 공고 반영 ({date.today().isoformat()})", "", verdict, "",
             f"- 반영 {len(done)}건: {names}",
             f"- 이번 AI 비용: ${spent:.3f}",
             f"- 데이터 점검: {'통과' if not problems else str(len(problems)) + '건'}",
             f"- 테스트: {'통과' if tests_ok else '실패'}"]
    if skipped:
        lines += ["", "**반영하지 않은 것**", ""] + [f"- {note}" for note in skipped]
    if problems:
        lines += ["", "**데이터 점검 결과**", ""] + [f"- {problem}" for problem in problems]
    lines += ["", "---", ""]
    for row in done:
        lines += describe(row, root)
    lines += ["<details><summary>테스트 결과</summary>", "", "```", tail, "```", "</details>"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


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
    parser.add_argument("--summary", help="반영 요약을 마크다운으로 쓸 파일 (GitHub 실행 기록·확인 요청 본문)")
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
        if args.summary:
            write_summary(Path(args.summary), [], notes, [], True, "실행 안 함", 0.0)
        return 1

    print(f"\n반영 계획 {len(rows)}건 (예상 AI 비용 약 ${planned_cost(rows):.2f}, 상한 ${args.max_cost})")
    for row in rows:
        effect = row.get("action") or "수집 후 결정"
        print(f"  {row['institution']}: {row['new_sn']} {row.get('title') or ''} → {effect}")
    if not args.run:
        print("\n실제로 반영하려면 --run 을 붙이세요. 기관을 고르려면 --only 기관이름")
        return 0

    for key in ("JOB_API_KEY", "ANTHROPIC_API_KEY"):
        if not os.environ.get(key, "").strip():
            raise SystemExit(f"{key} 환경변수가 없습니다. 이 PowerShell 창에서 $env:{key} = \"키\" 를 먼저 입력하세요.")
    start_spent = spent_so_far()

    print("\n① 수집 (무료)")
    config_path = ROOT / "config/institutions.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    client = collector.ApiClient(os.environ["JOB_API_KEY"].strip(), 400)
    done: list[dict] = []
    replaced_ids: set[str] = set()
    for row in rows:
        name, sn = row["institution"], str(row["new_sn"])
        current = [(pair, detail_item(ROOT, str(pair["curr_sn"]))) for pair in all_pairs(ROOT) if pair["institution"] == name]
        result = collector.collect(client, config["institutions"], only=[name], pins={name: sn})
        collector.save_results(config, config_path, result, [name], merge_pairs=False)
        new = next((pair for pair in result["pairs"] if pair["curr_sn"] == sn), None)
        if not new:
            note = f"{name}: {sn} 공고로 짝을 짓지 못해 반영하지 않음 (위 수집 기록 참고)"
            notes.append(note)
            print(f"  {note}")
            continue
        action = row.get("action")
        replaced = next((pair for pair, _ in current if pair["pair_id"] == row.get("replaces_pair_id")), None)
        if action not in ("교체", "추가"):  # 직접 지정한 공고: 받은 상세의 직렬로 정한다
            action, replaced = decide(detail_item(ROOT, sn), current)
        if not current:
            action = "교체"  # 짝이 없던 기관이면 기본 공고로
        placed = place_pair(new, action, replaced)
        if replaced:
            replaced_ids.add(replaced["pair_id"])
        replaced_title = next((detail.get("recrutPbancTtl") for pair, detail in current if pair is replaced), None)
        done.append({"pair": placed, "action": action, "replaced_title": replaced_title})
        print(f"  {name}: {action} → {placed['pair_id']}" + (f" (대신: {replaced['pair_id']})" if replaced else ""))
    if not done:
        if args.summary:
            write_summary(Path(args.summary), [], notes, [], True, "실행 안 함", 0.0)
        print("반영된 공고가 없어요. 바뀐 파일은 git restore 로 되돌릴 수 있어요.")
        return 1
    names = list(dict.fromkeys(row["pair"]["institution"] for row in done))

    from tools import build_auto_reports, extract_requirements, ocr_notices  # noqa: PLC0415

    print("\n② 그림·스캔·한글 공고문 글자 옮기기 (필요한 곳만, 유료)")
    if ocr_notices.targets(names, None):
        ocr_notices.main(["--run", "--only", *names, "--max-cost", f"{max(args.max_cost / 2, 0.1):.2f}"])
    else:
        print("  모두 글자 PDF라 필요 없음")

    print("\n③ 작년 대비 비교 (무료)")
    build_auto_reports.build_all(only=names)
    for name in retire_old(replaced_ids):
        print(f"  교체된 옛 리포트 {name} 정리 (정확도 측정 자료는 evaluation/snapshot_1130에 따로 보관)")

    remaining = max(args.max_cost - (spent_so_far() - start_spent), 0.0)
    print(f"\n④ 지원 자격·가점 추출 (유료, 남은 상한 ${remaining:.2f})")
    if remaining > 0:
        extract_requirements.main(["--run", "--only", *names, "--max-cost", f"{remaining:.2f}"])
        build_auto_reports.build_all(only=names)
    else:
        print("  비용 상한에 닿아 건너뜀 → 나중에 extract_requirements.py --run --only ... 로 이어서")

    print("\n⑤ 데이터 점검")
    problems = check_data([row["pair"]["pair_id"] for row in done])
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
                "updated": [{"institution": row["pair"]["institution"], "action": row["action"],
                             "pair_id": row["pair"]["pair_id"], "curr_sn": row["pair"]["curr_sn"],
                             "prev_sn": row["pair"]["prev_sn"], "title": row["pair"]["pair_name"]} for row in done],
                "replaced": sorted(replaced_ids), "cost_usd": round(spent, 4), "problems": problems, "tests_ok": tests_ok})
    UPDATE_LOG.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.summary:
        write_summary(Path(args.summary), done, notes, problems, tests_ok, tail, spent)
    print(f"\n반영 {len(done)}건 · 이번 AI 비용 ${spent:.3f}")
    if errors or not tests_ok:
        print("오류가 있어 올리지 않는 걸 권해요. 내용을 확인하고, 되돌리려면:")
        print("  git restore " + " ".join(CHANGED_PATHS))
        return 2
    if problems:
        print("주의 항목이 있어요. 위 '⑤ 데이터 점검'을 읽고 괜찮으면 올리세요.")
    print("올리려면 (한 줄씩):")
    print("  git add " + " ".join(CHANGED_PATHS))
    print(f'  git commit -m "새 공고 반영: {", ".join(names)}"')
    print("  git push")
    print("데이터만 바뀌면 사이트가 알아서 새로 읽어요 (코드를 바꾼 게 아니면 Reboot 필요 없음)")
    return 3 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
