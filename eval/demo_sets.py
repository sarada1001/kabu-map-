"""
デモ用の入力セットを API で流して比べる（web/demo_sets.json）。同時に、そのセットの説明（RAG）のキャッシュも作る

  セットごとに：灯りの上位10社／ブランド名が出た会社の数／優待ありの数／2〜3周目の語から来た会社／業界の上位3つ
  画面と同じ呼び方（/api/result → 灯りの30社それぞれに /api/company?path=道筋）なので、
  流し終えたセットは、デモで灯りを押してもすぐにカード・潜る画面が出る

  uvicorn api:app を起動しておいてから：
  python -m eval.demo_sets                 # 全セット → eval/demo_sets.md
  python -m eval.demo_sets --ids ai ramen  # 一部だけ（キャッシュの事前生成にも使う）
  python -m eval.demo_sets --ids onigiri ai disney --methods none prf pmi emb llm   # 連想の方法ごとのキャッシュ
"""
import argparse
import json
import os
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")

API = os.environ.get("KABU_API", "http://127.0.0.1:8000")   # 別のポートで流すとき：KABU_API=http://127.0.0.1:8001
SETS_PATH = Path("web/demo_sets.json")
OUT = Path("eval/demo_sets.md")
N_LANTERNS = 30          # 画面の灯りの数（web/app.js の N_LANTERNS と同じ）
N_TOP = 10
N_IND = 5                # 業界で見るで色を付ける業界の数（web/app.js の N_IND）
CONCURRENCY = 3          # 画面の裏の生成と同じ（web/app.js の PREFETCH_CONCURRENCY）
TIMEOUT = 600


def short(name):
    n = unicodedata.normalize("NFKC", name).replace("株式会社", "").replace("ホールディングス", "HD")
    return n.strip()


def detail(c):
    for attempt in range(2):   # 一時的な失敗（サーバーの再読み込み中など）は1回だけ試し直す
        try:
            r = requests.get(f"{API}/api/company/{c['sec_code']}", params={"path": ",".join(c["path"])}, timeout=TIMEOUT)
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            err = e
    print(f"  取れなかった：{c['name']}（{err}）")
    return {"explanation": {}}


def run_set(s, method="prf"):
    requests.post(f"{API}/api/expand", json={"words": s["words"], "method": method}, timeout=TIMEOUT).raise_for_status()
    res = requests.post(f"{API}/api/result", json={"words": s["words"], "method": method}, timeout=TIMEOUT).json()
    lanterns = res["companies"][:N_LANTERNS]
    # 業界で見るときだけ出る灯り（上位5業界の上位5社のうち30社に入っていない会社）も、画面と同じく用意する
    want = {s for ind in res["industries"][:N_IND] for s in ind.get("top_secs", [])}
    extras = [c for c in res["companies"][N_LANTERNS:] if c["sec_code"] in want]
    with ThreadPoolExecutor(CONCURRENCY) as ex:
        details = list(ex.map(detail, lanterns + extras))[:len(lanterns)]
    brands = [(c, d["explanation"].get("brands") or []) for c, d in zip(lanterns, details)]
    llm_ok = sum(d["explanation"].get("status") == "llm" for d in details)
    deep = [c for c in lanterns if len(c["path"]) >= 3]      # 入力 → 1周目 → 2周目（→ 3周目）
    return {
        "set": s, "n_support": res["n_support"], "llm_ok": llm_ok,
        "top": lanterns[:N_TOP],
        "brand_cos": [(c, b) for c, b in brands if b],
        "benefit": sum(c.get("has_benefit") for c in lanterns),
        "deep": deep,
        "industries": res["industries"][:3],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--methods", nargs="*", help="連想の方法（既定 prf のみ）。指定するとキャッシュだけ作り、表は書かない")
    args = ap.parse_args()
    sets = json.loads(SETS_PATH.read_text(encoding="utf-8"))["sets"]
    if args.ids:
        sets = [s for s in sets if s["id"] in args.ids]
    if args.methods:
        for s in sets:
            for m in args.methods:
                r = run_set(s, m)
                print(f"{s['id']} / {m}: 灯り{N_LANTERNS}社・LLM {r['llm_ok']}/{N_LANTERNS}・2〜3周目 {len(r['deep'])}", flush=True)
        return
    rows = []
    for s in sets:
        r = run_set(s)
        rows.append(r)
        print(f"{s['id']}（key {s.get('key')}）: 灯り{N_LANTERNS}社のうちブランドあり {len(r['brand_cos'])}・優待あり {r['benefit']}・2〜3周目 {len(r['deep'])}・LLM {r['llm_ok']}/{N_LANTERNS}")
    if args.ids:
        return
    L = ["# デモ用の入力セットの比べ", "", f"`python -m eval.demo_sets`。数はすべて灯り（スコア上位{N_LANTERNS}社）のうち。", "",
         "| セット | 灯りの上位10社 | ブランド名が出た会社 | 優待あり | 2〜3周目の語から来た会社 | 業界の上位3つ |",
         "|---|---|---|---|---|---|"]
    for r in rows:
        s = r["set"]
        top = "<br>".join(f"{k + 1}. {short(c['name'])}（{' → '.join(c['path'])}）" for k, c in enumerate(r["top"]))
        br = f"**{len(r['brand_cos'])}社**<br>" + "<br>".join(f"{short(c['name'])}：{'・'.join(b)}" for c, b in r["brand_cos"])
        deep = f"**{len(r['deep'])}社**<br>" + "<br>".join(f"{short(c['name'])}（{' → '.join(c['path'])}）" for c in r["deep"])
        ind = "<br>".join(f"{k + 1}. {x['industry']}" for k, x in enumerate(r["industries"]))
        L.append(f"| {s['id']}<br>{'・'.join(s['words'])}<br>（{r['n_support']}社） | {top} | {br} | **{r['benefit']}社** | {deep} | {ind} |")
    OUT.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("保存しました:", OUT)


if __name__ == "__main__":
    main()
