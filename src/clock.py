"""오늘 날짜는 한국 시간으로 (11-22 새벽 점검 4번: 배포 서버는 UTC라 매일 0~9시에 D-day가 하루 틀림)."""

from __future__ import annotations

from datetime import date, datetime
import os
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")


def now_kst() -> datetime:
    """한국 시각 (시간대 정보 없이) — 접수 마감 '17시' 비교용.
    12-01: 환경변수 GONGCHAE_NOW(예: 2026-12-07T14:00)가 있으면 그 시각 — 테스트가 날짜에 따라 깨지지 않게 (사이트에는 없음)"""
    fixed = os.environ.get("GONGCHAE_NOW", "").strip()
    if fixed:
        return datetime.fromisoformat(fixed)
    return datetime.now(KST).replace(tzinfo=None)


def today_kst() -> date:
    return now_kst().date()
