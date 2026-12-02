"""冷啟動回補:用 Open-Meteo Previous Runs API 還原「N 天前發布的預報」(≈ 領先 24h),配上衛星觀測型真值(Himawari 有多年封存)。
設計成「時間預算內盡量做、可重複執行」:已經有的快照/真值會略過,新的日期優先;預算用完就乾淨結束,再跑一次會接著做。
省時:真值只讀「高峰附近 3 個 10 分鐘時段」,且各站點共用同一批衛星場景(場景在記憶體中快取)。
限制:只回補火燒雲/朝燒(雲海與琉璃光的測站觀測沒有歷史來源)。
用法: python -m fcf.backfill --days 30 --budget-min 40 --out data"""
import argparse
import os
import sys
import time
from datetime import timedelta

from . import events as ev, learn, scoring, store, truth
from .fetch import V_PATH, OpenMeteo, log
from .run import load_config
from .sat import from_config

V_BACK = V_PATH + ["precipitation", "relative_humidity_2m", "temperature_2m", "visibility"]


def run(cfg, now, om, out, days=30, hs=None, calib=None, deadline=None):
    tz, weights = cfg.get("tz_offset", 8), cfg.get("models")
    today = ev.local_today(now, tz)
    have_h = {(h["site"], h["kind"], h["date"]) for h in store.read_ndjson(os.path.join(out, "history"))}
    have_t = {(t["site"], t["kind"], t["date"]) for t in store.read_ndjson(os.path.join(out, "truth"))}
    jobs = []
    for d in range(1, days + 1):                                   # 新的日期優先
        day = today - timedelta(days=d)
        for s in cfg["sites"]:
            for kind in s["types"]:
                kk = (s["id"], kind, day.isoformat())
                if kind in ev.GLOW_SPAN and (kk not in have_h or (hs is not None and kk not in have_t)):
                    e = ev._event(s, kind, day, tz)
                    if e:
                        jobs.append(e)
    if not jobs:
        return 0, 0
    need = [e for e in jobs if (e["site"]["id"], e["kind"], e["date"]) not in have_h]
    pts = {ev.key(e["site"]["lat"], e["site"]["lon"]) for e in need} | {q for e in need for q in ev.path_keys(e["site"], e["az"])}
    data = om.get_prev(list(pts), V_BACK, day=1, past_days=days + 1) if pts else {}
    hist, trs = [], []

    def flush():
        store.append_ndjson(os.path.join(out, "history", "backfill.ndjson"), hist)
        store.append_ndjson(os.path.join(out, "truth", "backfill.ndjson"), trs)
        hist.clear(); trs.clear()
    nh = nt = 0
    for n, e in enumerate(jobs):
        if deadline and time.time() > deadline:
            log(f"[backfill] 時間預算用完:已處理 {n}/{len(jobs)} 項,再執行一次會接著做")
            break
        s, k = e["site"], e["kind"]
        kk = (s["id"], k, e["date"])
        p0 = data.get(ev.key(s["lat"], s["lon"]))
        pp = [data.get(q) for q in ev.path_keys(s, e["az"])]
        if kk not in have_h and p0 is not None and all(p is not None for p in pp):
            r = scoring.score_glow(k, e["ref"], s, [p0] + pp, learn.model_weights(calib or {}, k, weights))
            if r:
                hist.append({"gen_h": int(e["ref"] // 3600) - 24, "site": s["id"], "kind": k, "date": e["date"], "lead_h": 24.0,
                             "score": r["score"], "score_nc": None, "prob": None, "models": r["models"],
                             "factors": r["factors"], "ens": None, "peak_ts": r["peak_ts"], "backfill": True})
                nh += 1
        if hs is not None and kk not in have_t and now - e["t1"] > 3600:
            sfc = None
            if p0 is not None:
                vs = [v for m in (weights or {}) if (v := scoring.interp(p0, m, "temperature_2m", e["ref"])) is not None]
                sfc = sum(vs) / len(vs) + 273.15 if vs else None
            t = truth.sat_truth(hs, e, sfc or 299.0, (calib or {}).get("detector"), truth.peak_slots(k, e["ref"]), deadline)
            if t:
                trs.append({"site": s["id"], "kind": k, "date": e["date"], "ts": int(now), **t})
                nt += 1
        if n % 25 == 24:
            flush()
    flush()
    return nh, nt


def main(argv=None, om=None, hs=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/sites.json")
    ap.add_argument("--out", default="data")
    ap.add_argument("--cache", default=".cache/om.json")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--budget-min", type=float, default=40, help="時間預算(分鐘);用完就乾淨結束")
    ap.add_argument("--no-truth", action="store_true")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    now = time.time()
    om = om or OpenMeteo(a.cache, api_key=os.environ.get("OPEN_METEO_API_KEY"), budget=cfg.get("daily_budget", 8500), clock=lambda: now)
    hs = None if a.no_truth else (hs or from_config(cfg))
    calib = store.load_json(os.path.join(a.out, "model", "calibration.json"), {})
    nh, nt = run(cfg, now, om, a.out, a.days, hs, calib, time.time() + a.budget_min * 60)
    om.flush()
    log(f"backfill: +{nh} history, +{nt} truth")
    return 0


if __name__ == "__main__":
    sys.exit(main())
