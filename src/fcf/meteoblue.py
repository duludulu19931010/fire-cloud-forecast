"""Meteoblue Forecast API(選填;需 METEOBLUE_API_KEY,Free Weather API 試用 1 年)。
免費方案的 clouds 套件只有 3 小時解析度,這裡線性內插成逐時,權重在共識裡應低於 ECMWF;支援 asl(依實際海拔修正)。
meteoblue 的雲層定義與 Open-Meteo 略不同(低 ≤2 km、中 ≤7 km、高 ≤13 km AGL)。
限流:API 一次只能問一個地點,所以逐點「節流」請求(預設每秒不到 1 次),被 429 就依 Retry-After 等,
連續被擋就整輪停止、改用快取與其他來源共識,下次再補(快取 3 小時,所以會逐輪補齊)。"""
import calendar
import re
import time
import urllib.error
import urllib.parse

from .fetch import get_json, log, note

URL = "https://my.meteoblue.com/packages/basic-1h_clouds-3h"
NAMES = {"cloud_cover_low": ("lowclouds", "low_clouds"), "cloud_cover_mid": ("midclouds", "mid_clouds"),
         "cloud_cover_high": ("highclouds", "high_clouds"), "visibility": ("visibility",),
         "precipitation": ("precipitation",), "relative_humidity_2m": ("relativehumidity", "relative_humidity"),
         "temperature_2m": ("temperature",), "wind_speed_10m": ("windspeed",)}


def _ts(v):
    if isinstance(v, (int, float)):
        return int(v)
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d)", str(v))
    return calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0)) if m else None


def parse(res):
    """→ 逐時資料點(來源名 meteoblue);回傳 None 表示認不得格式。"""
    blocks = [(res.get(k) or {}) for k in ("data_1h", "data_3h")]
    series = {}
    for blk in blocks:
        ts = [_ts(t) for t in blk.get("time", [])]
        if not ts or None in ts:
            continue
        for var, names in NAMES.items():
            for n in names:
                if n in blk and var not in series:
                    series[var] = (ts, blk[n])
    if not any(v.startswith("cloud_cover") for v in series):
        log("[meteoblue] 認不得欄位,實際 keys:", {k: list((res.get(k) or {}).keys())[:12] for k in ("data_1h", "data_3h")})
        return None
    lo = min(s[0][0] for s in series.values())
    hi = max(s[0][-1] for s in series.values())
    axis = list(range(lo // 3600 * 3600, hi + 1, 3600))
    out = {}
    for var, (ts, vals) in series.items():
        arr, j = [], 0
        for t in axis:
            while j + 1 < len(ts) and ts[j + 1] <= t:
                j += 1
            if t < ts[0] or t > ts[-1] or vals[j] is None:
                arr.append(None)
            elif j + 1 < len(ts) and vals[j + 1] is not None and ts[j + 1] > ts[j]:
                arr.append(vals[j] + (vals[j + 1] - vals[j]) * (t - ts[j]) / (ts[j + 1] - ts[j]))
            else:
                arr.append(vals[j])
        if var == "wind_speed_10m":
            arr = [None if v is None else v / 3.6 for v in arr]      # 預設 km/h → m/s
        out[var] = arr
    return {"time": axis, "elev": None, "m": {"meteoblue": out}}


def fetch_points(points, key, interval=1.1, budget_s=150.0, getter=get_json, sleep=time.sleep, clock=time.monotonic):
    """points: [(lat, lon, asl|None)] → {(lat, lon): 資料點}。逐點節流;連續 429 或超過時間預算就停止(其餘下輪補)。"""
    out, t0, last, blocked = {}, clock(), None, 0
    for p in points:
        if clock() - t0 > budget_s:
            log(f"[meteoblue] 本輪時間預算 {budget_s:.0f}s 用完,已取得 {len(out)}/{len(points)} 點,其餘下輪補")
            note("meteoblue", ok=False, msg="time budget", n=len(points) - len(out) - blocked)
            break
        if last is not None and clock() - last < interval:
            sleep(interval - (clock() - last))
        q = {"lat": f"{p[0]:.4f}", "lon": f"{p[1]:.4f}", "apikey": key, "format": "json", "tz": "UTC", "history_days": 2}
        if p[2] is not None:
            q["asl"] = int(p[2])
        last = clock()
        try:
            d = parse(getter(URL + "?" + urllib.parse.urlencode(q), retries=3, sleep=sleep))
            if d:
                out[(p[0], p[1])] = d
                blocked = 0
                note("meteoblue")
            else:
                note("meteoblue", ok=False, msg="unrecognised fields")
        except urllib.error.HTTPError as e:
            note("meteoblue", ok=False, msg=f"HTTP {e.code}")
            if e.code == 429:
                blocked += 1
                if blocked >= 2:                                   # 連續兩點在重試後仍被限流 → 停手,別再硬打
                    log(f"[meteoblue] 連續被限流(429),本輪停止;已取得 {len(out)}/{len(points)} 點,其餘改用快取與其他來源")
                    break
            else:
                log(f"[meteoblue] {p[:2]} failed: HTTP {e.code}")
        except Exception as e:
            note("meteoblue", ok=False, msg=e)
            log(f"[meteoblue] {p[:2]} failed: {e}")
    return out


class Cached:
    """快取(與 Open-Meteo 同一份):3 小時內不重打。逐輪補齊,不會因為一次被限流就整批沒資料。"""
    def __init__(self, store, key, ttl=3 * 3600, clock=time.time, **kw):
        self.store, self.key, self.ttl, self.clock, self.kw = store, key, ttl, clock, kw

    def get(self, points):
        now, out, todo = self.clock(), {}, []
        for p in points:
            e = self.store.get(f"mb|{p[0]:.4f},{p[1]:.4f}|{p[2]}")
            if e and now - e["t"] <= self.ttl:
                out[(p[0], p[1])] = e["d"]
            elif e:
                out[(p[0], p[1])] = e["d"]              # 過期但可用:先給舊資料,同時排入重抓
                todo.append(p)
            else:
                todo.append(p)
        todo.sort(key=lambda p: (self.store.get(f"mb|{p[0]:.4f},{p[1]:.4f}|{p[2]}") or {"t": 0})["t"])   # 最久沒更新的優先
        for k, d in fetch_points(todo, self.key, **self.kw).items():
            asl = next((p[2] for p in todo if (p[0], p[1]) == k), None)
            self.store[f"mb|{k[0]:.4f},{k[1]:.4f}|{asl}"] = {"t": now, "d": d}
            out[k] = d
        return out
