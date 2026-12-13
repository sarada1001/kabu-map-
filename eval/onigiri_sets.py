"""
デモの5つの泡を決める：「おにぎり」を固定し、残り4つを大学生の毎日に近い言葉から選んだ組み合わせを比べる

  組み合わせごとに（灯り＝スコア上位30社）：
    ・ブランド名が社名と違う会社の数と一覧（例：ダスキン → ミスタードーナツ、コロワイド → 牛角）
      ブランド名は RAG の「知っている店・商品」（カードに出るもの）。社名に含まれる・社名を含むブランドは数えない
    ・優待ありの数、「◯社」（どれかの単語で BM25 の上位10社に入った会社）
    ・わらべや日洋・ダスキンが灯りに出るか（出るなら順位）
  上位3つ（ブランド名が社名と違う会社の数 → 優待あり → 「◯社」の順）は、灯りの上位10社と道筋も出す
  画面と同じ呼び方（/api/result → 灯りの30社に /api/company?path=道筋）なので、流した組み合わせはそのままキャッシュになる

  uvicorn を起動しておいてから：
  python -m eval.onigiri_sets            # → eval/onigiri_sets.md
"""
import json
import os
import re
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")

API = os.environ.get("KABU_API", "http://127.0.0.1:8000")
OUT = Path("eval/onigiri_sets.md")
N_LANTERNS = 30
N_TOP = 10
CONCURRENCY = 3
TIMEOUT = 600
FIXED = "おにぎり"
COMBOS = [
    ["コンビニ", "カフェ", "ラーメン", "ジム"],
    ["コーヒー", "ラーメン", "回転寿司", "料理"],
    ["カフェ", "回転寿司", "一人暮らし", "スニーカー"],
    ["コンビニ", "スマホゲーム", "マンガ", "旅行"],
    ["ラーメン", "ジム", "料理", "キャッシュレス"],
    ["カフェ", "ディズニー", "一人暮らし", "スマホ"],
    ["コーヒー", "回転寿司", "ディズニー", "ジム"],
    ["ジム", "ラーメン", "料理", "カフェ"],          # いまのキー1（ジム・ラーメン・おむすび・料理）にカフェを足した形
    ["スマホ", "マンガ", "回転寿司", "旅行"],
    ["コンビニ", "コーヒー", "ジム", "スニーカー"],
]
WATCH = {"わらべや日洋": "わらべや", "ダスキン": "ダスキン"}


def short(name):
    n = unicodedata.normalize("NFKC", name)
    for w in ("株式会社", "ホールディングス", "グループ本社", "HD"):
        n = n.replace(w, "")
    return n.strip()


def _norm(s):
    s = unicodedata.normalize("NFKC", s).lower()
    return re.sub(r"[\s・\-‐ー－＆&'’.、。「」]", "", s)


def other_brands(name, brands):
    """社名と違うブランド名（社名に含まれる・社名を含むものは除く）"""
    n = _norm(short(name))
    return [b for b in brands if _norm(b) and _norm(b) not in n and n not in _norm(b)]


def detail(c):
    for _ in range(2):
        try:
            r = requests.get(f"{API}/api/company/{c['sec_code']}", params={"path": ",".join(c["path"])}, timeout=TIMEOUT)
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            err = e
    print(f"  取れなかった：{c['name']}（{err}）", flush=True)
    return {"explanation": {}}


def run(words):
    res = requests.post(f"{API}/api/result", json={"words": words}, timeout=TIMEOUT).json()
    lan = res["companies"][:N_LANTERNS]
    with ThreadPoolExecutor(CONCURRENCY) as ex:
        details = list(ex.map(detail, lan))
    brand_cos = []
    for c, d in zip(lan, details):
        ob = other_brands(c["name"], d["explanation"].get("brands") or [])
        if ob:
            brand_cos.append((c, ob))
    watch = {}
    for label, key in WATCH.items():
        k = next((i for i, c in enumerate(lan) if key in unicodedata.normalize("NFKC", c["name"])), None)
        watch[label] = None if k is None else {"rank": k + 1, "path": lan[k]["path"]}
    return {"words": words, "n_support": res["n_support"], "lanterns": lan, "brand_cos": brand_cos,
            "benefit": sum(bool(c.get("has_benefit")) for c in lan),
            "llm_ok": sum(d["explanation"].get("status") == "llm" for d in details), "watch": watch}


def main():
    rows = []
    for rest in COMBOS:
        words = [FIXED] + rest
        r = run(words)
        rows.append(r)
        w = "・".join(f"{k}{'×' if v is None else v['rank']}" for k, v in r["watch"].items())
        print(f"{'・'.join(words)}：ブランド {len(r['brand_cos'])}・優待 {r['benefit']}・{r['n_support']}社・{w}・LLM {r['llm_ok']}/{N_LANTERNS}", flush=True)
    order = sorted(range(len(rows)), key=lambda i: (-len(rows[i]["brand_cos"]), -rows[i]["benefit"], -rows[i]["n_support"]))
    L = ["# デモの5つの泡：「おにぎり」を固定した組み合わせの比べ", "",
         f"`python -m eval.onigiri_sets`。数はすべて灯り（スコア上位{N_LANTERNS}社）のうち。"
         "ブランド名は RAG の「知っている店・商品」（カードに出るもの）で、社名に含まれる・社名を含むもの（例：ミニストップ → ミニストップ）は数えない。"
         "並びは「ブランド名が社名と違う会社」の多い順（同じなら優待あり、「◯社」の多い順）。", "",
         "| 順 | 5つの泡 | ブランド名が社名と違う会社 | 優待あり | 「◯社」 | わらべや日洋 | ダスキン |", "|---|---|---|---|---|---|---|"]
    for rank, i in enumerate(order, 1):
        r = rows[i]
        br = f"**{len(r['brand_cos'])}社**<br>" + "<br>".join(f"{short(c['name'])} → {'・'.join(b)}" for c, b in r["brand_cos"])
        wt = lambda v: "出ない" if v is None else f"{v['rank']}位<br><small>{' → '.join(v['path'])}</small>"
        L.append(f"| {rank} | {'・'.join(r['words'])} | {br} | {r['benefit']}社 | {r['n_support']}社 "
                 f"| {wt(r['watch']['わらべや日洋'])} | {wt(r['watch']['ダスキン'])} |")
    L += ["", "## 上位3つの組み合わせ：灯りの上位10社と道筋", ""]
    for rank, i in enumerate(order[:3], 1):
        r = rows[i]
        bmap = {c["sec_code"]: b for c, b in r["brand_cos"]}
        L += [f"### {rank}. {'・'.join(r['words'])}（{r['n_support']}社）", "", "| 順位 | 会社 | 業種 | 道筋 | 社名と違うブランド | 優待 |", "|---|---|---|---|---|---|"]
        for k, c in enumerate(r["lanterns"][:N_TOP], 1):
            L.append(f"| {k} | {short(c['name'])} | {c['industry']} | あなた → {' → '.join(c['path'])} | {'・'.join(bmap.get(c['sec_code'], []))} | {'あり' if c.get('has_benefit') else ''} |")
        L.append("")
    OUT.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("保存しました:", OUT)


if __name__ == "__main__":
    main()
