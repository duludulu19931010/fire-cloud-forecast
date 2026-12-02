"""衛星模組驗證(GitHub 上用 tools 工作流程 task=sat-probe;或本機 PYTHONPATH=src python -m fcf.probe [UTC 時間])。
依序確認:S3 目錄 → 檔名 → HSD 檔頭 → 關鍵檔頭值 → 台北附近像素 → 兩種範圍的場景 → 預覽圖(紅線=台灣海岸)與偵測器特徵。輸出圖:probe_out/probe.png"""
import re
import sys
import time
from datetime import datetime, timezone

from . import sat
from .run import load_config


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ts = datetime.fromisoformat(argv[0].replace("Z", "+00:00")).timestamp() if argv and argv[0] else time.time() - 3600
    cfg = load_config("config/sites.json") or {}
    hs = sat.from_config(cfg)
    print("1) bucket 根目錄:", sat.s3_list("", delimiter="/")[:30])
    keys = hs._slot_keys(ts)
    print(f"2) 前綴 {hs.prefix} 列出 {len(keys)} 個檔;範例:", keys[:2])
    idx = {}
    for k in keys:
        m = re.search(r"_B(\d\d)_FLDK_R(\d\d)_S(\d\d)(\d\d)\.DAT", k)
        if m:
            idx[(int(m.group(1)), int(m.group(3)))] = k
    print("   可辨認的 (波段,段):", len(idx), "(預期 160)")
    ok = bool(idx)
    for name, bb in (("nowcast(紅外)", hs.bbox), ("truth(可見光)", hs.truth_bbox)):
        print(f"3) {name} bbox={bb}:各波段需要的段 =", {b: hs.needed_segments(b, bbox=bb) for b in (13, 1, 3)})
    for band in (13, 1, 3):
        segs = hs.needed_segments(band, bbox=hs.truth_bbox)
        if not segs or (band, segs[0]) not in idx:
            print(f"   ✗ B{band:02d} 找不到對應檔案"); ok = False; continue
        t0 = time.time()
        try:
            p = sat.parse_hsd(hs._blob(idx[(band, segs[0])]))
        except Exception as e:
            print(f"   ✗ B{band:02d} HSD 解析失敗:{type(e).__name__}: {e}"); ok = False; continue
        pix = sat.geo_to_pix(25.05, 121.5, p)
        row = (pix[1] - p["first_line"]) if pix else -1
        inside = bool(pix) and 0 <= row < p["nline"] and 1 <= pix[0] <= p["ncol"]
        v = sat.convert(p, p["counts"][row * p["ncol"] + pix[0] - 1]) if inside else None
        print(f"   B{band:02d}: 波長 {p['wl']:.3f}µm ncol={p['ncol']} 第 {p['segno']}/{p['nseg']} 段;台北 col/line={pix} 在本段內={inside} 值={None if v is None else round(v, 3)} (解析 {time.time() - t0:.1f}s)")
    sc = hs.scene(ts, True, bbox=hs.truth_bbox) if ok else None
    print("4) 場景:", None if sc is None else f"{sc.ny}x{sc.nx}, ts={sc.ts}", "" if sc else f"最後錯誤:{hs.last_error}")
    if sc:
        flat = [v for r in sc.bt for v in r if v is not None]
        print(f"   紅外亮溫有值格數 {len(flat)}/{sc.ny * sc.nx};範圍 {min(flat):.1f}–{max(flat):.1f} K")
        print("   預覽圖(紅線=台灣粗略海岸線):", sat.preview(sc, "probe_out/probe.png", outline=sat.TAIWAN_OUTLINE))
        f = sat.glow_features(sc, {"lat": 25.15, "lon": 121.43}, 250.0, 299.0)
        if f:
            print(f"   偵測器特徵(八里,朝西;扇形 {f['n']} 格):雲覆蓋 {f['cloud_frac']}、頭頂低雲 {f['low_overhead']}、被照亮(≥{sat.LIT_DEFAULT}){f['lit_frac']}")
            print("      亮度下限  被照亮 | " + "  ".join(f"≥{c:>4}" for c in ("1.1", "1.4", "2.0", "3.0")))
            for L, rw in f["red_by_lit"].items():
                print(f"      {L:>8}  {f['lit_by_lit'][L]:>6} | " + "  ".join(f"{rw[c]:>6}" for c in ("1.1", "1.4", "2.0", "3.0")))
            print("   glow_index(先驗):", round(sat.glow_index(f, 1.4, lit_min=sat.LIT_DEFAULT), 3), "(≥0.4 判成「有發生」)")
        else:
            print("   偵測器特徵:None(扇形內可用像素不足)")


if __name__ == "__main__":
    main()
