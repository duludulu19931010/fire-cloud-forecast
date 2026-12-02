"""景點清單 → 站點設定。config/spots.csv 是唯一的景點來源(欄位同 Excel:天氣景觀,區域,區域排名,攝影地點,緯度,經度)。
同一地點出現在多個類別會合併成一個站點(座標相距 <0.5 km 視為同一點);海拔由 Open-Meteo 的 90 m DEM 自動取得;
雲海/琉璃光站點自動配「低地參考點」(用來估濕層頂高)與山下燈火強度先驗。"""
import csv
import difflib
import math
import re

CAT = {"日落火燒雲": "sunset", "日出火燒雲": "sunrise", "日出雲海": "sea_of_clouds", "琉璃光": "ryuli"}
ORDER = ("sunset", "sunrise", "sea_of_clouds", "ryuli")
MERGE_KM = 0.5
LIGHT = {"北部": 0.9, "中部": 0.7, "南部": 0.8, "東部": 0.4}          # 山下燈火強度先驗(依區域),可在 sites.json 的 overrides 覆寫
EAST = (("宜蘭平原", 24.75, 121.76), ("花蓮平原", 23.98, 121.60), ("花東縱谷", 23.33, 121.31), ("台東平原", 22.76, 121.14))
WEST = (("台北盆地", 25.05, 121.53), ("宜蘭平原", 24.75, 121.76), ("桃竹苗平原", 24.80, 121.05), ("苗栗平原", 24.57, 120.82),
        ("台中盆地", 24.15, 120.68), ("埔里盆地", 23.96, 120.97), ("彰雲平原", 23.75, 120.45), ("嘉義平原", 23.48, 120.45),
        ("台南平原", 23.00, 120.20), ("高屏平原", 22.65, 120.40))


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742.0 * math.asin(math.sqrt(h))


def site_id(lat, lon):
    return f"n{round(lat * 1000):05d}e{round(lon * 1000):06d}"


def nearest_lowland(lat, lon, region):
    cands = EAST if region == "東部" else WEST
    n, la, lo = min(cands, key=lambda c: km((lat, lon), (c[1], c[2])))
    return [la, lo]


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f)
        next(rd, None)
        for r in rd:
            if len(r) < 6 or not r[3].strip():
                continue
            try:
                yield {"cat": r[0].strip(), "region": r[1].strip(), "rank": int(float(r[2] or 99)), "name": r[3].strip(),
                       "lat": float(r[4]), "lon": float(r[5])}
            except ValueError:
                continue


def load_sites(path, overrides=None):
    sites = []
    for r in read_rows(path):
        kind = CAT.get(r["cat"])
        if not kind:
            continue
        s = next((x for x in sites if km((x["lat"], x["lon"]), (r["lat"], r["lon"])) < MERGE_KM), None)
        if s is None:
            s = {"id": None, "name": r["name"], "lat": r["lat"], "lon": r["lon"], "types": [], "region": r["region"],
                 "ranks": {}, "aliases": [], "_best": (r["rank"], len(r["name"]))}
            sites.append(s)
        if kind not in s["types"]:
            s["types"].append(kind)
        s["ranks"][kind] = [r["region"], r["rank"]]
        if r["name"] != s["name"] and r["name"] not in s["aliases"]:
            s["aliases"].append(r["name"])
        if (r["rank"], len(r["name"])) < s["_best"]:                         # 名稱取「排名最前、其次最短」的那個
            s["aliases"] = [a for a in s["aliases"] + [s["name"]] if a != r["name"]]
            s["name"], s["_best"] = r["name"], (r["rank"], len(r["name"]))
    used = set()
    for s in sites:
        s["types"].sort(key=ORDER.index)
        s.pop("_best")
        s["id"] = site_id(s["lat"], s["lon"])
        while s["id"] in used:
            s["id"] += "x"
        used.add(s["id"])
        if {"sea_of_clouds", "ryuli"} & set(s["types"]):
            s["light"] = LIGHT.get(s["region"], 0.6)
            s["base"] = nearest_lowland(s["lat"], s["lon"], s["region"])
    for key, ov in (overrides or {}).items():
        s, _ = resolve(sites, key)
        if s:
            s.update(ov)
    return sites


def _norm(t):
    return re.sub(r"[\s（）()\-_/]+", "", t).lower()


def resolve(sites, text):
    """名稱 / id / 別名 → (站點或 None, 相近候選名稱)。依序:id 完全相符、名稱/別名完全相符、互相包含、模糊比對。"""
    q = _norm(text)
    if not q:
        return None, []
    for s in sites:
        if q == _norm(s["id"]):
            return s, []
    names = [(_norm(n), s) for s in sites for n in [s["name"]] + s.get("aliases", [])]
    for n, s in names:
        if q == n:
            return s, []
    hits = {s["id"]: s for n, s in names if len(q) >= 2 and (q in n or n in q)}
    if len(hits) == 1:
        return next(iter(hits.values())), []
    pool = [s for s in hits.values()] or sites
    cand = difflib.get_close_matches(q, [n for n, _ in names], n=5, cutoff=0.4)
    sug = []
    for c in cand:
        nm = next(s["name"] for n, s in names if n == c)
        if nm not in sug:
            sug.append(nm)
    if len(hits) > 1:
        sug = [s["name"] for s in hits.values()][:5]
    return None, sug
