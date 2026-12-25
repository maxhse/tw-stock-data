"""整理給網站讀的檔：共用的讀寫。輸出資料夾＝`site` 分支（說明在那個分支的 README.md）。"""
import json
from pathlib import Path


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def save(path, obj, stamp=""):
    """存成 JSON。stamp＝產生時間的欄位名：除了時間以外都沒變就不重寫，免得每次執行都多一個沒內容的 commit。回傳有沒有寫"""
    path = Path(path)
    if stamp and path.exists():
        old = json.loads(path.read_bytes())
        if {**old, stamp: ""} == {**json.loads(dump(obj)), stamp: ""}:
            return False
    raw = dump(obj)
    if path.exists() and path.read_bytes() == raw:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return True
