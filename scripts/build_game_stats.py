#!/usr/bin/env python3
"""게임별 영구 통계 만들기 — 원시 관측(30일 보존) → 일단위 집계(영구) + 요약 색인.

왜 필요한가: live_game_history.json 은 보존 기간이 짧아(30일) 역대 최고·장기 추이를 못 본다.
그래서 매 회차마다 관측을 UTC 날짜로 접어 games/{universeId}.json 에 누적하고,
목록 화면용 요약을 games/index.json 으로 낸다.

입력(모두 site-data/public/data 기준)
  live_game_history.json   우리 수집기의 원시 관측(1시간 간격, 토요일 이벤트 시간대는 15분)
  games_wayback.json       웨이백에 남은 Roblox 공식 탐색 API 사본으로 만든 과거 일단위 값(2024-02~)
  game_history_daily.json  옛 아카이브(early_shift_daily)
  platform_romonitor.json  플랫폼 동접 — 같은 날 비중 계산용
출력
  games/{id}.json          일별 [날짜, 피크, 평균, 관측수, 출처] + 기록
  games/index.json         게임별 요약(현재·기간별 피크/평균·역대 최고·변화율)

원칙: 관측값만 저장한다. 보간·0 대체·DAU 환산 없음. 출처가 다른 값은 섞지 않고 우선순위로 고른다.
"""
import json, os, sys, math, datetime as dt
from collections import defaultdict

MIN_PEAK = 5000          # 이 값 미만만 관측된 게임은 개별 파일을 만들지 않는다(파일 수 관리)
MIN_INDEX_PEAK = 20000   # 목록 화면 색인에 넣는 기준(파일 크기 관리)
SRC_RANK = {"live": 3, "wayback": 2, "legacy": 1}
MAX_BUILD_GAP_H = 20     # 플랫폼이 멈춰 있어도 이만큼 지나면 그냥 다시 만든다(하루 한 번은 보장)


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return default


def write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))


def day_of(ts):
    return str(ts)[:10]


def add(acc, uid, date, peak, avg, n, src):
    if peak is None and avg is None:
        return
    cur = acc[uid].get(date)
    cand = {"peak": peak, "avg": avg, "n": n or 0, "src": src}
    if cur is None:
        acc[uid][date] = cand
        return
    # 같은 날 여러 출처: 피크는 더 큰 값, 평균·관측수는 관측이 촘촘한 쪽을 쓴다.
    if (peak or 0) > (cur["peak"] or 0):
        cur["peak"] = peak
    better = (n or 0, SRC_RANK.get(src, 0)) > (cur["n"], SRC_RANK.get(cur["src"], 0))
    if better and avg is not None:
        cur["avg"], cur["n"], cur["src"] = avg, n or 0, src


def load_live(data_dir, acc, meta):
    payload = read_json(os.path.join(data_dir, "live_game_history.json"), {})
    if payload.get("format") != "compact-v1":
        return 0
    times, games = payload["times"], payload.get("games", {})
    per = defaultdict(lambda: defaultdict(list))
    for ti, uid, ccu, *_rest in payload.get("rows", []):
        if ccu is None:
            continue
        per[str(uid)][day_of(times[ti])].append(ccu)
    for uid, days in per.items():
        for date, vals in days.items():
            add(acc, uid, date, max(vals), sum(vals) / len(vals), len(vals), "live")
        m = games.get(uid) or []
        if m:
            meta[uid] = {"name": m[0], "genre": m[1], "creator": m[2],
                         "maturity": m[3] if len(m) > 3 else None}
    return len(per)


def load_wayback(data_dir, acc, meta):
    payload = read_json(os.path.join(data_dir, "games_wayback.json"), {})
    for uid, rows in (payload.get("games") or {}).items():
        for date, peak, avg, n in rows:
            add(acc, uid, date, peak, avg, n, "wayback")
        name = (payload.get("names") or {}).get(uid)
        if name and uid not in meta:
            meta[uid] = {"name": name, "genre": None, "creator": None, "maturity": None}
    return len(payload.get("games") or {})


def load_legacy(data_dir, acc, meta):
    rows = read_json(os.path.join(data_dir, "game_history_daily.json"), [])
    rows = rows if isinstance(rows, list) else rows.get("data", [])
    seen = set()
    for r in rows:
        uid = str(r.get("universeId") or "")
        if not uid.isdigit() or uid == "0":
            continue
        seen.add(uid)
        add(acc, uid, day_of(r.get("date")), r.get("peak"), r.get("avg"), 0, "legacy")
        if uid not in meta and r.get("name") and not str(r["name"]).startswith("게임 "):
            meta[uid] = {"name": r["name"], "genre": r.get("genre"), "creator": None, "maturity": None}
    return len(seen)


def platform_by_day(data_dir):
    """RoMonitor 30분 값 → UTC 날짜별 피크·평균(게임 비중 계산의 분모)."""
    payload = read_json(os.path.join(data_dir, "platform_romonitor.json"), {})
    per = defaultdict(list)
    for ts, v in payload.get("points", []):
        if v:
            per[day_of(ts)].append(v)
    return {d: {"peak": max(v), "avg": sum(v) / len(v), "n": len(v)} for d, v in per.items()}


def rnd(v):
    return None if v is None else int(round(v))


def pct(a, b):
    if not a or not b:
        return None
    return round((a / b - 1) * 100, 1)


def window(days, dates, k):
    """최근 k일(관측이 있는 날짜 기준이 아니라 달력 기준)의 피크·평균."""
    if not dates:
        return None, None
    end = dates[-1]
    y, m, d = int(end[:4]), int(end[5:7]), int(end[8:10])
    import datetime as dt
    start = (dt.date(y, m, d) - dt.timedelta(days=k - 1)).isoformat()
    sel = [days[x] for x in dates if x >= start]
    peaks = [s["peak"] for s in sel if s["peak"] is not None]
    avgs = [(s["avg"], s["n"] or 1) for s in sel if s["avg"] is not None]
    peak = max(peaks) if peaks else None
    avg = (sum(a * n for a, n in avgs) / sum(n for _, n in avgs)) if avgs else None
    return peak, avg


SHARE_MIN_PCT = 6.0      # 이 점유율을 넘긴 적이 있어야 "히트"로 보고 선을 그린다
SHARE_MIN_DAYS = 3       # 그 점유율을 넘긴 날이 이만큼은 있어야 함(하루짜리 사고 제외)
SHARE_MIN_GAMES = 40     # 그날 관측된 게임이 이보다 적으면 사본이 반쪽이라 합계를 못 믿는다
SHARE_MIN_SLOTS = 40     # 플랫폼 30분 칸(하루 48개)이 이보다 적은 날은 하루 평균을 못 믿는다


def build_share_history(acc, plat, meta, out_dir):
    """날짜별 '플랫폼 하루 평균 대비 게임 하루 평균' 점유율 — 언제 어떤 게임이 플랫폼을 끌었는지용.

    피크끼리 나누지 않는 이유: 게임마다 피크 시각이 달라서 토요일 이벤트 날은 상위 10개 피크 합이
    플랫폼 피크의 140%까지 나온다(2025-09-20 실측). 하루 평균끼리 나누면 같은 하루를 분모·분자가
    같이 덮어서 합이 100%를 넘지 않는다(같은 구간 실측 최대 63.7%).
    """
    per_date = defaultdict(list)          # 날짜 → [게임 하루 평균]
    share = {}                            # uid → 날짜 → 점유율%
    for uid, days in acc.items():
        s = {}
        for d, v in days.items():
            av, p = v["avg"], plat.get(d)
            if not av or not p or p["n"] < SHARE_MIN_SLOTS:
                continue
            per_date[d].append(av)
            s[d] = round(av / p["avg"] * 100, 2)
        if sum(1 for v in s.values() if v >= SHARE_MIN_PCT) >= SHARE_MIN_DAYS:
            share[uid] = s
    dates = sorted(per_date)
    if not dates:
        return 0
    top10, observed = [], []
    for d in dates:
        vals = sorted(per_date[d], reverse=True)
        observed.append(len(vals))
        top10.append(round(sum(vals[:10]) / plat[d]["avg"] * 100, 2)
                     if len(vals) >= SHARE_MIN_GAMES else None)
    picks = sorted(share, key=lambda u: -max(share[u].values()))[:12]
    games = []
    for uid in picks:
        m = meta.get(uid) or {}
        games.append({"id": uid, "name": m.get("name") or f"게임 {uid}",
                      "peakShare": max(share[uid].values()),
                      "peakShareDate": max(share[uid], key=share[uid].get),
                      "values": [share[uid].get(d) for d in dates]})
    games.sort(key=lambda g: g["peakShareDate"])
    write_json(os.path.join(out_dir, "share_history.json"), {
        "policy": ("그날 게임 하루 평균 CCU ÷ 그날 플랫폼(RoMonitor) 하루 평균 CCU. "
                   f"플랫폼 30분 칸이 {SHARE_MIN_SLOTS}개 미만인 날과, 관측된 게임이 "
                   f"{SHARE_MIN_GAMES}개 미만인 날의 상위10합은 비움."),
        "basis": "dailyAverage",
        "dates": dates,
        "platformAvg": [rnd(plat[d]["avg"]) for d in dates],
        "platformPeak": [plat[d]["peak"] for d in dates],
        "gamesObserved": observed,
        "top10Share": top10,
        "pickRule": f"하루 평균 점유율 {SHARE_MIN_PCT}%를 {SHARE_MIN_DAYS}일 넘게 넘긴 게임 중 최고 점유율 상위 12개",
        "games": games,
    })
    return len(games)


def stale_reason(data_dir, out_dir):
    """--if-stale 일 때 "지금 다시 만들어야 하는가"를 판정. 이유 문자열, 아니면 None.

    UTC 00시에만 돌리던 걸 이걸로 바꿈. RoMonitor 가 로컬 PC 예약작업으로 올라와서
    00시에 PC 가 꺼져 있으면 최근 날짜가 통째로 잘렸다(2026-09-25: 곡선이 09-22 에서 멈춤).
    그래서 '플랫폼이 새 날짜를 채웠나'와 '마지막 빌드가 언제였나' 두 가지로 판정한다.
    """
    idx = read_json(os.path.join(out_dir, "index.json"), None)
    if not idx:
        return "색인이 없음"
    built = idx.get("builtAt")
    if not built:
        return "직전 빌드 시각이 기록돼 있지 않음"
    try:
        age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(built.replace("Z", "+00:00")))
    except ValueError:
        return f"직전 빌드 시각을 못 읽음({built})"
    if not os.path.exists(os.path.join(out_dir, "supply_daily.json")):
        return "신작 비중 시계열이 없음"
    if age >= dt.timedelta(hours=MAX_BUILD_GAP_H):
        return f"마지막 빌드 후 {age.total_seconds() / 3600:.1f}시간 지남"
    plat = platform_by_day(data_dir)
    full = sorted(d for d, v in plat.items() if v["n"] >= SHARE_MIN_SLOTS)
    if not full:
        return None
    dates = (read_json(os.path.join(out_dir, "share_history.json"), None) or {}).get("dates") or []
    if not dates:
        return "점유율 곡선이 없음"
    last = dates[-1]
    if last < full[-1]:
        return f"플랫폼이 {full[-1]} 까지 찼는데 점유율 곡선은 {last} 에서 멈춰 있음"
    return None


SUPPLY_TOPS = (100, 200, 500, 1000)


def fill_created(data_dir, uids, cap=6000):
    """created 를 모르는 게임만 Roblox 게임 API 로 채운다(생성일은 바뀌지 않음).
    삭제·비공개라 안 돌아오는 게임은 game_created_missing.json 에 적어 다시 묻지 않는다."""
    import time, urllib.request
    cpath = os.path.join(data_dir, "game_created.json")
    mpath = os.path.join(data_dir, "game_created_missing.json")
    cdoc = read_json(cpath, {})
    created = cdoc.get("created", {})
    missing = set(read_json(mpath, {}).get("ids", []))
    todo = [u for u in uids if u not in created and u not in missing][:cap]
    got = 0
    for i in range(0, len(todo), 50):
        batch = todo[i:i + 50]
        data = None
        for k in range(3):
            try:
                req = urllib.request.Request("https://games.roblox.com/v1/games?universeIds=" + ",".join(batch),
                                             headers={"User-Agent": "roblox-usage-observatory"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.load(r).get("data", [])
                break
            except Exception as err:  # noqa: BLE001
                print(f"created 보충 실패({k + 1}/3): {err}")
                time.sleep(3 * (k + 1))
        if data is None:
            continue   # 이번엔 못 받음 — 다음 회차에 다시 묻는다
        back = {str(x["id"]): (x.get("created") or "")[:10] for x in data}
        for u in batch:
            if back.get(u):
                created[u] = back[u]
                got += 1
            else:
                missing.add(u)
        time.sleep(0.3)
    if todo:
        write_json(cpath, {"policy": cdoc.get("policy") or "Roblox 게임 API created(UTC 날짜). 게임마다 처음 관측될 때 저장.",
                           "count": len(created), "created": dict(sorted(created.items()))})
        write_json(mpath, {"policy": "게임 API 가 돌려주지 않은 게임(삭제·비공개). created 를 다시 묻지 않음.",
                           "ids": sorted(missing)})
    print(f"created 보충: 물음 {len(todo)} / 받음 {got} / 확보 {len(created)} / 못 받음 누계 {len(missing)}")
    return created


def build_supply(root, data_dir, acc, out_dir, since="2024-02-01"):
    """신작 비중·업데이트 빈도 일별 시계열 → games/supply_daily.json (2026-12-04 추가, 같은 날 상위 N 확장).

    순위: 그날 하루 평균 CCU(playing) 상위 N(100·200·500·1000). 우리 원시 보관(archive/live_games)이 있는 날은 그 값,
      그 전(2024-02~2026-09 중순)은 웨이백 사본·옛 아카이브 값. 웨이백 구간은 탐색 보드에 오른 게임만 남아 있어
      그날 관측된 게임 수(ranked)가 N 의 1.5배(원시 보관 구간은 N)보다 적으면 상위 N 은 비운다(null). 「우리가 관측한 게임 안에서의 순위」다.
      로블록스 주주서한 차트(최근 28일 이용시간 순위)와 기준이 달라 수준 비교는 못 하고 방향만 본다.
    신작: created 가 그날 기준 90일(30일) 안. created 를 모르는 게임은 분모에서 빼고, 상위 N 의 60% 미만만 알면 비운다.
    업데이트: 원시 보관의 updated 값으로 「최근 7일 중 업데이트가 있었던 날 수」(0~7). updated 는 이름·설정 변경에도 바뀐다.
    """
    import csv, gzip, glob, statistics
    upd = defaultdict(set)
    live = defaultdict(lambda: defaultdict(list))   # date -> uid -> [playing]
    for path in sorted(glob.glob(os.path.join(root, "archive", "live_games", "*.csv.gz"))):
        try:
            with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    if row.get("observed_at") == "observed_at":   # 이어 붙인 gzip 멤버의 머리 줄
                        continue
                    uid = row.get("universe_id")
                    if not uid:
                        continue
                    u = (row.get("updated") or "")[:19]
                    if u:
                        upd[uid].add(u)
                    if row.get("playing") not in (None, ""):
                        live[row["observed_at"][:10]][uid].append(float(row["playing"]))
        except (OSError, EOFError) as err:
            print(f"공급 지표: {path} 읽기 실패 {err}")
    by_date = defaultdict(dict)   # date -> uid -> avg
    src_of = {}
    for uid, days in acc.items():
        for d, v in days.items():
            if d >= since and v["avg"] is not None:
                by_date[d][uid] = v["avg"]
    for d, games in live.items():   # 원시 보관이 있는 날은 그것만 쓴다(관측 범위가 가장 넓음)
        by_date[d] = {u: sum(v) / len(v) for u, v in games.items()}
        src_of[d] = "live"
    dates = sorted(d for d in by_date if d >= since)
    rankings = {}
    need = set()
    for d in dates:
        ranked = sorted(((v, u) for u, v in by_date[d].items()), reverse=True)
        rankings[d] = ranked
        need.update(u for v, u in ranked[:max(SUPPLY_TOPS)])
    created = fill_created(data_dir, sorted(need))
    out = []
    for d in dates:
        dd = dt.date.fromisoformat(d)
        ranked = rankings[d]
        row = {"date": d, "src": src_of.get(d, "wayback"), "ranked": len(ranked)}
        for n in SUPPLY_TOPS:
            top = ranked[:n]
            known = [(v, u) for v, u in top if u in created]
            # 웨이백 구간은 관측 게임 수가 N 의 1.5배는 돼야 「상위 N」이 「관측된 전부」와 달라진다
            if len(ranked) < (n if d in live else n * 1.5) or len(known) < n * 0.6:
                row[f"top{n}"] = None
                continue
            age = {u: (dd - dt.date.fromisoformat(created[u])).days for v, u in known}
            tot = sum(v for v, u in known) or 1
            row[f"top{n}"] = {
                "known": len(known),
                "new90": round(sum(1 for v, u in known if 0 <= age[u] <= 90) / len(known) * 100, 1),
                "new30": round(sum(1 for v, u in known if 0 <= age[u] <= 30) / len(known) * 100, 1),
                "new90Ccu": round(sum(v for v, u in known if 0 <= age[u] <= 90) / tot * 100, 1),
            }
        if d in live:
            lo = (dd - dt.timedelta(days=6)).isoformat()
            top100 = [u for v, u in ranked[:100]]
            cnt = [len({t[:10] for t in upd.get(u, ()) if lo <= t[:10] <= d}) for u in top100 if u in upd]  # 업데이트가 있었던 날 수(0~7)
            if cnt:
                row["upd7"] = {"games": len(cnt),
                               "updatedShare": round(sum(1 for c in cnt if c) / len(cnt) * 100, 1),
                               "median": statistics.median(cnt), "mean": round(sum(cnt) / len(cnt), 2)}
        out.append(row)
    write_json(os.path.join(out_dir, "supply_daily.json"), {
        "builtAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "policy": build_supply.__doc__.strip(), "tops": list(SUPPLY_TOPS), "createdKnown": len(created), "days": out})
    return len(out)


def main():
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    flags = {x for x in sys.argv[1:] if x.startswith("--")}
    root = os.path.abspath(args[0] if args else ".")
    data_dir = os.path.join(root, "public", "data")
    out_dir = os.path.join(data_dir, "games")
    if "--if-stale" in flags:
        why = stale_reason(data_dir, out_dir)
        if not why:
            print("게임 통계: 최신이라 건너뜀")
            return 0
        print(f"게임 통계 재계산 이유: {why}")
    acc, meta = defaultdict(dict), {}
    n_live = load_live(data_dir, acc, meta)
    n_way = load_wayback(data_dir, acc, meta)
    n_leg = load_legacy(data_dir, acc, meta)
    # 이전 회차가 만든 집계를 합쳐 보존 기간 밖의 과거를 지킨다.
    n_prev = 0
    if os.path.isdir(out_dir):
        for fn in os.listdir(out_dir):
            if fn in ("index.json", "share_history.json", "supply_daily.json") or not fn.endswith(".json"):
                continue
            uid = fn[:-5]
            prev = read_json(os.path.join(out_dir, fn), {})
            for date, peak, avg, n, src in prev.get("days", []):
                add(acc, uid, date, peak, avg, n, src)
            if uid not in meta and prev.get("name"):
                meta[uid] = {"name": prev["name"], "genre": prev.get("genre"),
                             "creator": prev.get("creator"), "maturity": prev.get("maturity")}
            n_prev += 1
    plat = platform_by_day(data_dir)

    index, written = [], 0
    for uid, days in acc.items():
        dates = sorted(days)
        peaks = [(days[d]["peak"], d) for d in dates if days[d]["peak"] is not None]
        if not peaks:
            continue
        all_peak, all_peak_date = max(peaks)
        if all_peak < MIN_PEAK:
            continue
        m = meta.get(uid) or {}
        rows = [[d, days[d]["peak"], round(days[d]["avg"], 1) if days[d]["avg"] is not None else None,
                 days[d]["n"], days[d]["src"]] for d in dates]
        share = None
        p = plat.get(all_peak_date)
        if p and p["peak"]:
            share = round(all_peak / p["peak"] * 100, 1)
        last = dates[-1]
        d1p, d1a = window(days, dates, 1)
        d7p, d7a = window(days, dates, 7)
        d30p, d30a = window(days, dates, 30)
        prev7 = [days[d]["avg"] for d in dates if d < last][-7:]
        payload = {
            "id": uid, "name": m.get("name") or f"게임 {uid}", "genre": m.get("genre"),
            "creator": m.get("creator"), "maturity": m.get("maturity"),
            "columns": ["date", "peak", "avg", "observations", "source"],
            "policy": "UTC 날짜 기준. 관측값만 저장하고 보간하지 않음. source=live(우리 수집)·wayback(웨이백 사본)·legacy(옛 아카이브)",
            "records": {"peak": all_peak, "peakDate": all_peak_date, "peakShareOfPlatform": share,
                        "firstSeen": dates[0], "lastSeen": last, "daysTracked": len(dates)},
            "days": rows,
        }
        write_json(os.path.join(out_dir, f"{uid}.json"), payload)
        written += 1
        if all_peak < MIN_INDEX_PEAK:
            continue
        index.append({
            "id": uid, "name": payload["name"], "genre": m.get("genre"), "creator": m.get("creator"),
            "last": last, "lastPeak": days[last]["peak"], "lastAvg": rnd(days[last]["avg"]),
            "d1Peak": d1p, "d1Avg": rnd(d1a), "d7Peak": d7p, "d7Avg": rnd(d7a), "d30Peak": d30p, "d30Avg": rnd(d30a),
            "allPeak": all_peak, "allPeakDate": all_peak_date, "peakShare": share,
            "chg1d": pct(d1a, prev7[-1] if prev7 else None),
            "chg7d": pct(d7a, (sum(x for x in prev7 if x is not None) / max(1, len([x for x in prev7 if x is not None]))) if prev7 else None),
            "days": len(dates), "firstSeen": dates[0],
        })

    index.sort(key=lambda r: (r["d1Avg"] or r["lastAvg"] or 0), reverse=True)
    for i, r in enumerate(index, 1):
        r["rank"] = i
    write_json(os.path.join(out_dir, "index.json"), {
        "updatedAt": max((r["last"] for r in index), default=None),
        "builtAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "policy": "UTC 날짜 기준 일단위 집계. 순위는 우리가 추적하는 게임 안에서의 순위임.",
        "minPeakKept": MIN_PEAK, "minPeakIndexed": MIN_INDEX_PEAK,
        "count": len(index),
        "games": index,
    })
    n_share = build_share_history(acc, plat, meta, out_dir)
    n_supply = build_supply(root, data_dir, acc, out_dir)
    print(f"게임 통계: live {n_live} / wayback {n_way} / legacy {n_leg} / 기존 {n_prev} → "
          f"파일 {written}개, 색인 {len(index)}개, 비중 곡선 {n_share}개, 공급 지표 {n_supply}일")
    return 0


if __name__ == "__main__":
    sys.exit(main())
