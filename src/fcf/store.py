"""小工具:ndjson / json 讀寫(原子替換)。"""
import glob
import json
import os
import re
from datetime import datetime, timezone


def read_ndjson(d):
    for path in sorted(glob.glob(os.path.join(d, "*.ndjson"))):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    yield json.loads(line)
                except ValueError:
                    pass


def append_ndjson(path, rows):
    if not rows:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def dump_json(path, obj, indent=None):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent, separators=None if indent else (",", ":"))
    os.replace(tmp, path)               # 原子替換,前端不會讀到寫一半的檔


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def prune_months(d, keep_months, now):
    """刪除 d 底下早於 keep_months 個月的 YYYY-MM.ndjson(其他檔名如 backfill.ndjson 不動)。"""
    t = datetime.fromtimestamp(now, timezone.utc)
    limit = t.year * 12 + t.month - keep_months
    for path in glob.glob(os.path.join(d, "*.ndjson")):
        m = re.fullmatch(r"(\d{4})-(\d{2})\.ndjson", os.path.basename(path))
        if m and int(m.group(1)) * 12 + int(m.group(2)) < limit:
            os.remove(path)
