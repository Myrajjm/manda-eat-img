#!/usr/bin/env python3
"""從 LINE 投稿（Google Apps Script）拉稿件，給排程匯入工作台。

用法：
  python3 tools/line_import.py list        # 列出待匯入稿件 JSON
  python3 tools/line_import.py fetch ID    # 下載該稿件的圖片到 /tmp/line/ID/，輸出 {post, files:[路徑...]}
  python3 tools/line_import.py done ID     # 標記已匯入（只在 asset 和 db 都寫成功後呼叫）

讀環境變數 LINE_GAS_URL、LINE_GAS_KEY。KEY 不會被印出。
"""
import base64, json, mimetypes, os, sys, urllib.parse, urllib.request

EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/heic": ".heic"}


def call(**params):
    url, key = os.environ.get("LINE_GAS_URL"), os.environ.get("LINE_GAS_KEY")
    if not url or not key:
        raise SystemExit("讀不到 LINE_GAS_URL 或 LINE_GAS_KEY")
    q = urllib.parse.urlencode({"k": key, **params})
    try:
        with urllib.request.urlopen(f"{url}?{q}", timeout=90) as r:  # 會自動跟 302 轉址
            d = json.load(r)
    except Exception as e:
        raise SystemExit(f"呼叫 Apps Script 失敗：{str(e).replace(key, '[REDACTED]')[:300]}")
    if not d.get("ok", True):
        raise SystemExit(f"Apps Script 回錯誤：{json.dumps(d, ensure_ascii=False)[:300]}")
    return d


def find(pid):
    for p in call(a="list").get("posts", []):
        if p.get("id") == pid:
            return p
    raise SystemExit(f"找不到稿件 {pid}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "list":
        print(json.dumps(call(a="list").get("posts", []), ensure_ascii=False))
    elif cmd == "fetch" and len(sys.argv) == 3:
        p = find(sys.argv[2]); out = f"/tmp/line/{p['id']}"; os.makedirs(out, exist_ok=True)
        files = []
        for i, f in enumerate(p.get("imgs", []), 1):
            d = call(a="img", f=f)
            mime = d.get("mime", "image/jpeg")
            path = os.path.join(out, f"{i}{EXT.get(mime) or mimetypes.guess_extension(mime) or '.jpg'}")
            open(path, "wb").write(base64.b64decode(d["b64"])); files.append(path)
        print(json.dumps({"post": p, "files": files}, ensure_ascii=False))
    elif cmd == "done" and len(sys.argv) == 3:
        print(json.dumps(call(a="done", id=sys.argv[2]), ensure_ascii=False))
    else:
        raise SystemExit(__doc__)
