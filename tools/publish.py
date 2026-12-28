#!/usr/bin/env python3
"""把工作台的一篇貼文發到 Instagram（manda_eat）。

用法：
  python3 tools/publish.py prepare POST.json IMG1 [IMG2 ...]   # 只調色、輸出 JPEG 到 out/<id>/，不上傳
  python3 tools/publish.py publish POST.json IMG1 [IMG2 ...]   # 調色 → 推上 GitHub → 發 IG → 刪圖並清紀錄
  python3 tools/publish.py stats MEDIA_ID [MEDIA_ID ...]       # 抓發布後數據，輸出 {media_id: stats}
  python3 tools/publish.py audience                            # 抓帳號粉絲數與粉絲上線時段（台北時間 0-23 點）

POST.json 是工作台 posts 集合裡的一篇（data 欄位），IMG 依 imgs 的順序給圖檔：
那張若有 out（工作台輸出的成品圖資產），就給成品圖，程式不再調色；沒有 out 才給原圖 img，由程式照 fx 調色。
權杖讀環境變數 IG_ACCESS_TOKEN（系統用戶權杖，走 graph.facebook.com）。
輸出最後一行是 JSON 結果：{"ok":true,"media_id":...,"permalink":...}。
"""
import json, os, subprocess, sys, time, urllib.parse, urllib.request, urllib.error

import numpy as np
from PIL import Image, ImageOps

API = "https://graph.facebook.com/v23.0"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = "https://raw.githubusercontent.com/Myrajjm/manda-eat-img/main/"
DEF = {"b": 100, "c": 100, "s": 100, "w": 0}
MAX_W = 1440
MIN_RATIO, MAX_RATIO = 4 / 5, 1.91  # IG 允許的寬高比範圍


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------- 調色：照 CSS filter 的公式，順序 brightness → contrast → saturate → sepia ----------
def css_filter(img, fx):
    f = {**DEF, **(fx or {})}
    a = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    a = np.clip(a * (f["b"] / 100), 0, 1)
    c = f["c"] / 100
    a = np.clip((a - 0.5) * c + 0.5, 0, 1)
    s = f["s"] / 100
    sat = np.array([
        [0.213 + 0.787 * s, 0.715 - 0.715 * s, 0.072 - 0.072 * s],
        [0.213 - 0.213 * s, 0.715 + 0.285 * s, 0.072 - 0.072 * s],
        [0.213 - 0.213 * s, 0.715 - 0.715 * s, 0.072 + 0.928 * s]], dtype=np.float32)
    a = np.clip(a @ sat.T, 0, 1)
    w = min(max(f["w"] / 100, 0), 1)
    sep = np.array([
        [0.393 + 0.607 * (1 - w), 0.769 - 0.769 * (1 - w), 0.189 - 0.189 * (1 - w)],
        [0.349 - 0.349 * (1 - w), 0.686 + 0.314 * (1 - w), 0.168 - 0.168 * (1 - w)],
        [0.272 - 0.272 * (1 - w), 0.534 - 0.534 * (1 - w), 0.131 + 0.869 * (1 - w)]], dtype=np.float32)
    a = np.clip(a @ sep.T, 0, 1)
    return Image.fromarray((a * 255 + 0.5).astype(np.uint8), "RGB")


def fit_ratio(img, ratio=None):
    """置中裁切到 IG 允許的比例；ratio 有給就裁成那個比例（輪播統一用封面比例）。"""
    w, h = img.size
    r = w / h
    target = ratio if ratio else min(max(r, MIN_RATIO), MAX_RATIO)
    if abs(r - target) > 0.005:
        if r > target:  # 太寬，裁左右
            nw = round(h * target); x = (w - nw) // 2; img = img.crop((x, 0, x + nw, h))
        else:  # 太高，裁上下
            nh = round(w / target); y = (h - nh) // 2; img = img.crop((0, y, w, y + nh))
    if img.width > MAX_W:
        img = img.resize((MAX_W, round(img.height * MAX_W / img.width)), Image.LANCZOS)
    return img, target


def prepare(post, files):
    items = post.get("imgs") or ([{"img": post["img"], "fx": post.get("fx")}] if post.get("img") else [])
    if len(items) != len(files):
        raise SystemExit(f"圖片數量不符：貼文有 {len(items)} 張，給了 {len(files)} 個檔")
    if not 1 <= len(items) <= 10:
        raise SystemExit("IG 一篇要 1 到 10 張圖")
    out = os.path.join(REPO, "out", post["id"]); os.makedirs(out, exist_ok=True)
    paths, ratio = [], None
    for i, (it, fn) in enumerate(zip(items, files), 1):
        im = ImageOps.exif_transpose(Image.open(fn))
        if not it.get("out"):  # 成品圖已由工作台調好色，不再重算
            im = css_filter(im, it.get("fx"))
        else:
            im = im.convert("RGB")
        im, r = fit_ratio(im, ratio)
        ratio = ratio or r
        p = os.path.join(out, f"{i}.jpg"); im.save(p, "JPEG", quality=92, optimize=True)
        paths.append(p); log(f"第 {i} 張：{im.width}x{im.height}")
    return paths


# ---------- Graph API ----------
def api(method, path, **params):
    tok = os.environ.get("IG_ACCESS_TOKEN")
    if not tok:
        raise SystemExit("讀不到 IG_ACCESS_TOKEN")
    data = urllib.parse.urlencode(params).encode() if method == "POST" else None
    url = f"{API}/{path}" + ("?" + urllib.parse.urlencode(params) if method == "GET" and params else "")
    req = urllib.request.Request(url, data=data, method=method, headers={"Authorization": f"Bearer {tok}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace").replace(tok, "[REDACTED]")
        raise RuntimeError(f"{method} {path} 失敗 {e.code}: {body}") from None


def ig_user_id():
    if os.environ.get("IG_USER_ID"):
        return os.environ["IG_USER_ID"]
    d = api("GET", "me/assigned_instagram_accounts", fields="id,username")["data"]
    acc = [a for a in d if a.get("username") == "manda_eat"] or d
    return acc[0]["id"]


def wait_ready(cid, tries=30):
    for _ in range(tries):
        st = api("GET", cid, fields="status_code,status")
        if st.get("status_code") == "FINISHED":
            return
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"IG 處理圖片失敗：{st}")
        time.sleep(3)
    raise RuntimeError("IG 處理圖片逾時")


def caption_of(post):
    tags = " ".join("#" + t.lstrip("#") for t in post.get("tags") or [])
    return "\n\n".join(x for x in [post.get("caption") or "", tags] if x)[:2200]


# ---------- GitHub ----------
def git(*a):
    subprocess.run(["git", "-C", REPO, "-c", "user.name=Myrajjm",
                    "-c", "user.email=219105440+Myrajjm@users.noreply.github.com", *a], check=True)


def sync_main():
    """切到最新的 main。圖片一定要推到 main，IG 才讀得到；執行環境可能停在別的分支。"""
    git("fetch", "-q", "origin", "main")
    git("checkout", "-q", "-B", "main", "FETCH_HEAD")


def push_images(post_id, paths):
    rels = []
    for p in paths:
        rel = f"img/{post_id}/{os.path.basename(p)}"
        os.makedirs(os.path.dirname(os.path.join(REPO, rel)), exist_ok=True)
        os.replace(p, os.path.join(REPO, rel)); rels.append(rel)
    git("add", "img"); git("commit", "-qm", f"Add images for {post_id}")
    git("-c", "push.negotiate=true", "push", "-q", "origin", "main")
    for rel in rels:  # 等公開網址可讀
        for _ in range(20):
            try:
                urllib.request.urlopen(urllib.request.Request(RAW + rel, method="HEAD"), timeout=20); break
            except Exception:
                time.sleep(3)
        else:
            raise RuntimeError(f"圖片網址讀不到：{RAW + rel}")
    return [RAW + r for r in rels]


def wipe_images():
    """刪掉所有圖片，並把紀錄壓成單一個沒有圖的版本，舊圖網址就找不到了。"""
    subprocess.run(["git", "-C", REPO, "rm", "-rq", "--ignore-unmatch", "img"], check=True)
    git("checkout", "-q", "--orphan", "clean")
    git("commit", "-qm", "Clean up published images", "--allow-empty")
    git("branch", "-D", "main"); git("branch", "-m", "main")
    git("push", "-qf", "origin", "main")


def publish(post, files):
    paths = prepare(post, files)
    sync_main()
    try:
        urls = push_images(post["id"], paths)
        ig = ig_user_id(); cap = caption_of(post)
        if len(urls) == 1:
            cid = api("POST", f"{ig}/media", image_url=urls[0], caption=cap)["id"]
        else:
            kids = []
            for u in urls:
                k = api("POST", f"{ig}/media", image_url=u, is_carousel_item="true")["id"]
                wait_ready(k); kids.append(k)
            cid = api("POST", f"{ig}/media", media_type="CAROUSEL", children=",".join(kids), caption=cap)["id"]
        wait_ready(cid)
        mid = api("POST", f"{ig}/media_publish", creation_id=cid)["id"]
        link = api("GET", mid, fields="permalink").get("permalink")
        result = {"ok": True, "media_id": mid, "permalink": link, "images": len(urls)}
    except Exception as e:
        result = {"ok": False, "error": str(e)}
    finally:
        wipe_images()  # 成功或失敗都把圖收掉，不留在網路上
    print(json.dumps(result, ensure_ascii=False))
    return result


def stats(mid):
    """讚數、留言數一定抓得到；觸及、觀看、分享、收藏要權杖有 instagram_manage_insights 才有。"""
    b = api("GET", mid, fields="like_count,comments_count")
    st = {"likes": b.get("like_count"), "comments": b.get("comments_count"),
          "reach": None, "views": None, "shares": None, "saves": None,
          "at": int(time.time() * 1000), "src": "ig"}
    try:
        for m in api("GET", f"{mid}/insights", metric="reach,views,shares,saved")["data"]:
            v = m["values"][0]["value"] if m.get("values") else m.get("total_value", {}).get("value")
            st["saves" if m["name"] == "saved" else m["name"]] = v
    except RuntimeError as e:
        st["insights_error"] = "沒有洞察權限" if "(#10)" in str(e) else str(e)[:200]
    return st


def audience():
    """粉絲上線時段要洞察權限，而且 IG 規定粉絲 100 人以上才有；拿不到就是 null 並附原因。"""
    ig = ig_user_id()
    b = api("GET", ig, fields="followers_count,media_count")
    out = {"followers": b.get("followers_count"), "media": b.get("media_count"),
           "hours": None, "note": None, "at": int(time.time() * 1000), "src": "ig"}
    if (out["followers"] or 0) < 100:
        out["note"] = "粉絲未滿 100 人，IG 不提供粉絲上線時段"
        return out
    try:
        d = api("GET", f"{ig}/insights", metric="online_followers", period="lifetime")["data"]
        vals = [v["value"] for v in d[0]["values"] if v.get("value")] if d else []
        if not vals:
            out["note"] = "IG 暫時沒有提供粉絲上線時段"; return out
        hours = [0.0] * 24  # key 視為 UTC 小時，轉成台北時間 +8；多日取平均
        for day in vals:
            for h, n in day.items():
                hours[(int(h) + 8) % 24] += n / len(vals)
        hours = [round(x) for x in hours]
        out["hours"] = hours
    except RuntimeError as e:
        out["note"] = "沒有洞察權限" if "(#10)" in str(e) else str(e)[:200]
    return out


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "audience":
        print(json.dumps(audience(), ensure_ascii=False)); sys.exit(0)
    if len(sys.argv) >= 3 and sys.argv[1] == "stats":
        res = {}
        for m in sys.argv[2:]:
            try:
                res[m] = stats(m)
            except RuntimeError as e:  # 例如貼文已在 IG 刪除
                res[m] = {"error": "IG 上找不到這篇（可能已刪除）" if "error_subcode\":33" in str(e) else str(e)[:200]}
        print(json.dumps(res, ensure_ascii=False)); sys.exit(0)
    if len(sys.argv) < 4 or sys.argv[1] not in ("prepare", "publish"):
        raise SystemExit(__doc__)
    post = json.load(open(sys.argv[2], encoding="utf-8"))
    post = post.get("data", post)
    if sys.argv[1] == "prepare":
        print(json.dumps({"ok": True, "files": prepare(post, sys.argv[3:])}, ensure_ascii=False))
    else:
        sys.exit(0 if publish(post, sys.argv[3:])["ok"] else 1)
