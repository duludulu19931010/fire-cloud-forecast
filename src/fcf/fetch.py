"""資料層:Open-Meteo(預報 / 集合 / 空品 / 歷史預報)+ 磁碟快取(NWP 每 3 小時才重抓,逐時重算)。
資料點格式: {"time":[unix...], "elev":m, "m":{來源名:{變數:[...], "_time":[選填,該來源自己的時間軸]}}}"""
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

MODELS = ["ecmwf_ifs025", "icon_seamless", "gfs_seamless"]
LEVELS = [1000, 975, 950, 925, 900, 850, 800, 700, 600]
V_PATH = ["cloud_cover_low", "cloud_cover_mid", "cloud_cover_high"]
V_SITE = V_PATH + ["relative_humidity_2m", "temperature_2m", "precipitation", "wind_speed_10m", "visibility"]
V_PLEV = (["surface_pressure", "relative_humidity_2m", "temperature_2m"]
          + [f"{v}_{p}hPa" for p in LEVELS for v in ("relative_humidity", "temperature", "geopotential_height")])
V_AIR = ["aerosol_optical_depth", "dust", "pm2_5"]

HOSTS = {"fc": "https://api.open-meteo.com/v1/forecast",
         "air": "https://air-quality-api.open-meteo.com/v1/air-quality",
         "ens": "https://ensemble-api.open-meteo.com/v1/ensemble",
         "prev": "https://previous-runs-api.open-meteo.com/v1/forecast"}


def log(*a):
    print(*a, file=sys.stderr)


HEALTH = {}                      # 各資料來源本輪成功/失敗次數與最後錯誤 → status.json,網頁頁尾顯示


def note(name, ok=True, msg=None, n=1):
    h = HEALTH.setdefault(name, {"ok": 0, "fail": 0, "last_error": None})
    h["ok" if ok else "fail"] += n
    if not ok and msg:
        h["last_error"] = str(msg)[:200]


def get_json(url, retries=4, timeout=60, sleep=time.sleep):
    """GET JSON。429 優先依伺服器的 Retry-After 等待(上限 90 秒),其餘暫時性錯誤指數退避。"""
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "fire-cloud-forecast/2.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and i < retries - 1:
                ra = e.headers.get("Retry-After") if e.headers else None
                sleep(min(90, float(ra)) if ra and ra.replace(".", "", 1).isdigit() else min(60, 5 * 2 ** i))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if i < retries - 1:
                sleep(5 * (i + 1))
                continue
            raise


def parse_models(r, models):
    h = r["hourly"]
    m = {mod: {} for mod in models}
    for k, arr in h.items():
        if k == "time":
            continue
        if len(models) == 1:
            m[models[0]][k] = arr
            continue
        for mod in models:
            if k.endswith("_" + mod):
                m[mod][k[: -len(mod) - 1]] = arr
                break
    return {"time": h["time"], "elev": r.get("elevation"), "m": m}


def parse_ens(r, variables, model):
    """集合預報:控制成員 → ens00,第 n 個成員 → ensNN。對「變數_memberNN[_模式]」格式容錯。"""
    h, m = r["hourly"], {}
    for k, arr in h.items():
        if k == "time":
            continue
        mm = re.match(r"^(.+?)_member(\d+)(?:_" + re.escape(model) + r")?$", k)
        if mm:
            var, n = mm.group(1), int(mm.group(2))
        else:
            kk = k[: -len(model) - 1] if k.endswith("_" + model) else k
            if kk not in variables:
                continue
            var, n = kk, 0
        m.setdefault(f"ens{n:02d}", {})[var] = arr
    return {"time": h["time"], "elev": r.get("elevation"), "m": m}


def parse_prev(r, variables, models, day):
    """歷史預報:把「變數_previous_dayN[_模式]」還原成一般變數名。"""
    h, m = r["hourly"], {mod: {} for mod in models}
    suf = f"_previous_day{day}"
    for k, arr in h.items():
        if k == "time" or suf not in k:
            continue
        base, _, rest = k.partition(suf)
        mod = rest[1:] if rest.startswith("_") else (models[0] if len(models) == 1 else None)
        if mod in m:
            m[mod][base] = arr
    return {"time": h["time"], "elev": r.get("elevation"), "m": m}


def merge(dst, src):
    """把 src 的各來源併進 dst(時間軸不同時保留各自的 _time)。"""
    if not dst or not src:
        return dst
    for name, d in src["m"].items():
        if d:
            d = dict(d)
            if src["time"] != dst["time"]:
                d["_time"] = src["time"]
            dst["m"][name] = d
    return dst


class OpenMeteo:
    def __init__(self, cache_path=".cache/om.json", max_age=4 * 3600, api_key=None, clock=time.time, chunk=40, budget=8500):
        """budget:每日加權呼叫數上限(免費版 10,000/日,留餘裕);用完就改用舊快取,不再硬打而吃 429。"""
        self.path, self.max_age, self.key, self.clock, self.chunk, self.budget = cache_path, max_age, api_key, clock, chunk, budget
        self.cache = {}
        if os.path.exists(cache_path):
            try:
                with open(cache_path, encoding="utf-8") as f:
                    self.cache = json.load(f)
            except (OSError, ValueError):
                self.cache = {}

    @staticmethod
    def _k(group, p):
        return f"{group}|{p[0]:.4f},{p[1]:.4f}"

    def _url(self, api, params):
        base = HOSTS[api]
        if self.key:
            base = base.replace("://", "://customer-", 1)
            params = dict(params, apikey=self.key)
        return base + "?" + urllib.parse.urlencode(params, safe=",")

    def _spend(self, w):
        from datetime import datetime, timezone
        day = datetime.fromtimestamp(self.clock(), timezone.utc).strftime("%Y-%m-%d")
        b = self.cache.get("_budget") or {}
        if b.get("day") != day:
            b = {"day": day, "used": 0}
        if not self.key and b["used"] + w > self.budget:
            self.cache["_budget"] = b
            return False
        b["used"] += w
        self.cache["_budget"] = b
        return True

    def _cached(self, group, points, fetch_part, ttl=None, weight=len):
        now, ttl = self.clock(), ttl or self.max_age
        pts = sorted(set(points))
        todo = [p for p in pts if self._k(group, p) not in self.cache
                or now - self.cache[self._k(group, p)]["t"] > ttl]
        for i in range(0, len(todo), self.chunk):
            part = todo[i:i + self.chunk]
            if not self._spend(weight(part)):
                log(f"[fetch] {group}: 今日額度已用完({self.cache['_budget']['used']}/{self.budget}),改用舊快取")
                note(f"open_meteo:{group}", ok=False, msg="daily budget exhausted", n=len(todo) - i)
                break
            try:
                for p, d in zip(part, fetch_part(part)):
                    self.cache[self._k(group, p)] = {"t": now, "d": d}
                note(f"open_meteo:{group}", n=len(part))
            except Exception as e:                 # 失敗時退回舊快取,不讓整條管線掛掉
                log(f"[fetch] {group} chunk {i} failed: {e}")
                note(f"open_meteo:{group}", ok=False, msg=e, n=len(part))
        return {p: self.cache[self._k(group, p)]["d"] for p in pts if self._k(group, p) in self.cache}

    @staticmethod
    def _q(pts, variables, **kw):
        q = {"latitude": ",".join(f"{p[0]:.4f}" for p in pts), "longitude": ",".join(f"{p[1]:.4f}" for p in pts),
             "hourly": ",".join(variables), "timeformat": "unixtime"}
        q.update(kw)
        return q

    @staticmethod
    def _list(res):
        return [res] if isinstance(res, dict) else res

    def get(self, points, variables, group, days=3, past_days=2, models=MODELS):
        def part(pts):
            q = self._q(pts, variables, models=",".join(models), forecast_days=days, past_days=past_days,
                        wind_speed_unit="ms")
            return [parse_models(r, models) for r in self._list(get_json(self._url("fc", q)))]
        return self._cached(group, points, part, weight=lambda ps: len(ps) * math.ceil(len(variables) / 10) * len(models))

    def get_air(self, points, days=3, past_days=2):
        def part(pts):
            q = self._q(pts, V_AIR, forecast_days=days, past_days=past_days)
            out = []
            for r in self._list(get_json(self._url("air", q))):
                d = parse_models(r, ["cams"])
                out.append(d)
            return out
        return self._cached("air", points, part, ttl=6 * 3600)

    def get_ens(self, points, variables=tuple(V_PATH), model="ecmwf_ifs025", days=2):
        def part(pts):
            q = self._q(pts, variables, models=model, forecast_days=days)
            return [parse_ens(r, set(variables), model) for r in self._list(get_json(self._url("ens", q)))]
        return self._cached("ens", points, part, ttl=12 * 3600, weight=lambda ps: len(ps) * 10)    # 集合預報成員多,權重保守估

    def get_prev(self, points, variables, day=1, past_days=30, models=MODELS):
        """Previous Runs API:N 天前發布的預報(回補冷啟動歷史用)。"""
        vs = [f"{v}_previous_day{day}" for v in variables]

        def part(pts):
            q = self._q(pts, vs, models=",".join(models), past_days=past_days, forecast_days=1)
            return [parse_prev(r, variables, models, day) for r in self._list(get_json(self._url("prev", q)))]
        return self._cached(f"prev{day}", points, part, ttl=12 * 3600,
                            weight=lambda ps: len(ps) * math.ceil(len(vs) / 10) * len(models) * math.ceil((past_days + 1) / 14))

    def flush(self, keep_age=24 * 3600):
        now = self.clock()
        self.cache = {k: v for k, v in self.cache.items() if k == "_budget" or now - v["t"] < keep_age}
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.cache, f, separators=(",", ":"))
