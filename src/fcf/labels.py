"""把 GitHub Issue 表單(觀測回報)寫進 labels.csv(main 分支根目錄)。環境變數 ISSUE_BODY;訊息印到 stdout 供 workflow 回覆;
exit 0 = 已記錄,1 = 內容不合法。地點可填「名稱(含別名)或 id」,找不到時回覆相近名稱。
用法: python -m fcf.labels --config config/sites.json --out labels.csv"""
import argparse
import csv
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone

from . import sites as sitesmod
from .events import KINDS
from .run import load_config


def parse(body):
    return {m.group(1).strip(): m.group(2).strip()
            for m in re.finditer(r"###\s+(.+?)\n+(.*?)(?=\n###\s|\Z)", body + "\n", re.S)}


def main(argv=None, body=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/sites.json")
    ap.add_argument("--out", default="labels.csv")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    f = parse(os.environ.get("ISSUE_BODY", "") if body is None else body)
    try:
        d = date.fromisoformat(f["日期"].split()[0])
        label = int(f["評級"].split()[0])
        kind = f["類型"].split()[0]
        text = f["地點"]
    except (KeyError, ValueError, IndexError) as e:
        print(f"欄位解析失敗:{e!r}")
        return 1
    site, sug = sitesmod.resolve(cfg["sites"], text)
    if site is None:
        print(f"找不到地點「{text}」。" + (f"你是不是要找:{'、'.join(sug)}?請改用其中一個名稱(或 id)重新送出。" if sug else "請用 config/spots.csv 裡的名稱。"))
        return 1
    today = (datetime.now(timezone.utc) + timedelta(hours=cfg.get("tz_offset", 8))).date()
    if kind not in KINDS or kind not in site["types"] or not 0 <= label <= 3 or d > today:
        print(f"內容不合法:地點={site['name']}(支援 {','.join(site['types'])}) 類型={kind} 日期={d} 評級={label}")
        return 1
    new = not os.path.exists(a.out)
    note = "" if (f.get("備註") or "").startswith("_No response_") else (f.get("備註") or "").replace("\n", " ")[:200]
    with open(a.out, "a", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["date", "site", "kind", "label", "source", "note"])
        w.writerow([d.isoformat(), site["id"], kind, label, "issue", note])
    print(f"已記錄:{d} {site['name']} {kind} 評級 {label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
