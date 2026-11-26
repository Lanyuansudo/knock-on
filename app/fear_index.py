"""CNN 恐慌贪婪指数。只用代码拉取，不调用模型。结果只留在内存。"""

from __future__ import annotations

import json
import threading
import urllib.request
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
SH = ZoneInfo("Asia/Shanghai")
OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)
SOURCE = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
# CNN 美股恐慌贪婪。加密货币的 Fear & Greed 是另一套指数，不在这里。
RATINGS = {
    "extreme fear": ("极度恐慌", "extreme"),
    "fear": ("恐慌", "fear"),
    "neutral": ("中性", "neutral"),
    "greed": ("贪婪", "greed"),
    "extreme greed": ("极度贪婪", "extreme-greed"),
}

_lock = threading.Lock()
_stop = threading.Event()
_reading: dict | None = None
_done: set[str] = set()
_noted_fail: set[str] = set()


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    shift = (weekday - first.weekday()) % 7
    return first + timedelta(days=shift + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        cursor = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        cursor = date(year, month + 1, 1) - timedelta(days=1)
    return cursor - timedelta(days=(cursor.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = ((h + ell - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed(day: date) -> date:
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def nyse_holidays(year: int) -> set[date]:
    """纽交所全天休市。不含临时哀悼日。"""
    days: set[date] = set()
    new_year = _observed(date(year, 1, 1))
    if new_year.year == year:
        days.add(new_year)
    if date(year + 1, 1, 1).weekday() == 5:
        days.add(date(year, 12, 31))
    days.add(_nth_weekday(year, 1, 0, 3))
    days.add(_nth_weekday(year, 2, 0, 3))
    days.add(_easter(year) - timedelta(days=2))
    days.add(_last_weekday(year, 5, 0))
    juneteenth = _observed(date(year, 6, 19))
    if juneteenth.year == year:
        days.add(juneteenth)
    independence = _observed(date(year, 7, 4))
    if independence.year == year:
        days.add(independence)
    days.add(_nth_weekday(year, 9, 0, 1))
    days.add(_nth_weekday(year, 11, 3, 4))
    christmas = _observed(date(year, 12, 25))
    if christmas.year == year:
        days.add(christmas)
    return days


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in nyse_holidays(day.year)


def close_clock(day: date) -> time:
    """常规 16:00。感恩节次日、平安夜、独立日前一日提前到 13:00。"""
    holidays = nyse_holidays(day.year)
    thanksgiving = _nth_weekday(day.year, 11, 3, 4)
    july4 = date(day.year, 7, 4)
    if day == thanksgiving + timedelta(days=1):
        return EARLY_CLOSE
    if day == date(day.year, 12, 24) and day not in holidays:
        return EARLY_CLOSE
    if day == date(day.year, 7, 3) and july4.weekday() < 5 and day not in holidays:
        return EARLY_CLOSE
    return REGULAR_CLOSE


def _label(score: float) -> str:
    if score < 25:
        return "极度恐慌"
    if score < 45:
        return "恐慌"
    if score < 55:
        return "中性"
    if score < 75:
        return "贪婪"
    return "极度贪婪"


def next_mark(now: datetime | None = None) -> tuple[datetime, str]:
    moment = now.astimezone(NY) if now else datetime.now(NY)
    for offset in range(0, 14):
        day = moment.date() + timedelta(days=offset)
        if not is_trading_day(day):
            continue
        slots = (("open", OPEN), ("close", close_clock(day)))
        for name, clock in slots:
            stamp = datetime.combine(day, clock, tzinfo=NY)
            if stamp > moment:
                return stamp, name
    raise RuntimeError("找不到下一个交易时段")


def _fetch() -> dict:
    request = urllib.request.Request(
        SOURCE,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://www.cnn.com/markets/fear-and-greed",
            "Origin": "https://www.cnn.com",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    raw = payload.get("fear_and_greed") if isinstance(payload, dict) else None
    if not isinstance(raw, dict) or raw.get("score") is None:
        raise RuntimeError("恐慌指数没有分数")
    score = float(raw["score"])
    score = max(0.0, min(100.0, score))
    rating = str(raw.get("rating") or "").strip().lower()
    label, zone = RATINGS.get(rating, (_label(score), ""))
    stamp = str(raw.get("timestamp") or "")
    source_label = ""
    if stamp:
        moment = datetime.fromisoformat(stamp)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=NY)
        source_label = moment.astimezone(NY).strftime("%m-%d %H:%M ET")
    previous = raw.get("previous_close")
    return {
        "score": score,
        "display": int(round(score)),
        "label": label,
        "zone": zone,
        "rating": rating,
        "source": "CNN",
        "source_at": stamp,
        "source_label": source_label,
        "previous_close": None if previous is None else round(float(previous), 1),
    }


def _note(level: str, message: str) -> None:
    try:
        import server
    except ImportError:
        return
    server.RUNLOG.add(level, message)


def refresh(session: str) -> dict:
    global _reading
    try:
        fresh = _fetch()
    except Exception as exc:
        if session not in _noted_fail:
            _noted_fail.add(session)
            _note("warn", f"恐慌指数没有更新 · {exc}")
        raise
    _noted_fail.discard(session)
    fresh["session"] = session
    fresh["fetched_at"] = datetime.now(SH).isoformat(timespec="seconds")
    fresh["error"] = ""
    with _lock:
        _reading = fresh
        return dict(_reading)


def snapshot() -> dict:
    with _lock:
        if _reading is None:
            return {
                "score": None,
                "display": None,
                "label": "",
                "zone": "",
                "rating": "",
                "source": "CNN",
                "source_at": "",
                "source_label": "",
                "previous_close": None,
                "session": "",
                "fetched_at": None,
                "error": "尚未取得",
            }
        return dict(_reading)


def _mark_key(stamp: datetime, name: str) -> str:
    return f"{stamp.date().isoformat()} {name}"


def _due(now: datetime) -> tuple[datetime, str] | None:
    if not is_trading_day(now.date()):
        return None
    slots = (("open", OPEN), ("close", close_clock(now.date())))
    for name, clock in slots:
        stamp = datetime.combine(now.date(), clock, tzinfo=NY)
        age = (now - stamp).total_seconds()
        if 0 <= age < 900:
            return stamp, name
    return None


def _loop() -> None:
    while not _stop.is_set() and snapshot().get("score") is None:
        try:
            refresh("latest")
        except Exception:
            if _stop.wait(60):
                return
    while not _stop.is_set():
        now = datetime.now(NY)
        hit = _due(now)
        if hit is not None:
            stamp, name = hit
            key = _mark_key(stamp, name)
            if key not in _done:
                try:
                    reading = refresh(name)
                except Exception:
                    if (now - stamp).total_seconds() > 840:
                        _done.add(key)
                else:
                    _done.add(key)
                    when = "开盘" if name == "open" else "收盘"
                    _note("info", f"恐慌指数 {reading['display']} · {reading['label']} · {when}")
        upcoming, _name = next_mark(now)
        delay = max(1.0, (upcoming - now).total_seconds())
        if _stop.wait(min(delay, 30)):
            return


def start() -> None:
    threading.Thread(target=_loop, name="fear-index", daemon=True).start()


def stop() -> None:
    _stop.set()
