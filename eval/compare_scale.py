"""
580社と全上場企業（3,820社）をくらべる（データの組は switch_data.py で切りかえる）

  uvicorn を起動しておいてから（KABU_API で別のポートも可）：
  python -m eval.compare_scale measure 580     # いまのサーバーで測って eval/scale_580.json に保存
  python -m eval.compare_scale measure 3820
  python -m eval.compare_scale report          # → eval/compare_scale.md

測るもの
  時間：デモの3セットの /api/expand と /api/result
    ・デモで見える時間：起動時に先に計算してあるセット（api.py の _warm_demo_sets）をそのまま呼ぶ
    ・はじめての入力の時間：同じ泡を逆の順で送る（展開のキャッシュに当たらない。結果は同じ）
  デモ3セットの灯りの上位10社と「◯社」（どれかの単語で BM25 の上位10社に入った会社の数）
  業界ランキング（上位5）と、業界の「ふだんの点」（data/industry_baseline.json）
"""
import json
import os
import statistics
import sys
import time
import unicodedata
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")

API = os.environ.get("KABU_API", "http://127.0.0.1:8000")
SETS_PATH = Path("web/demo_sets.json")
OUT_MD = Path("eval/compare_scale.md")
N_TOP = 10
N_IND = 5
REPEAT = 3     # 時間は3回測って中央値


def short(name):
    return unicodedata.normalize("NFKC", name).replace("株式会社", "").replace("ホールディングス", "HD").strip()


def timed(path, body):
    t = time.time()
    r = requests.post(f"{API}{path}", json=body, timeout=900)
    r.raise_for_status()
    return time.time() - t, r.json()


def measure(name):
    sets = sorted([s for s in json.loads(SETS_PATH.read_text(encoding="utf-8"))["sets"] if s.get("key")], key=lambda s: s["key"])
    out = {"name": name, "sets": []}
    for s in sets:
        w = s["words"]
        warm_e = statistics.median(timed("/api/expand", {"words": w})[0] for _ in range(REPEAT))
        warm_r, res = None, None
        ts = []
        for _ in range(REPEAT):
            t, res = timed("/api/result", {"words": w})
            ts.append(t)
        warm_r = statistics.median(ts)
        # はじめての入力：逆の順で送る（展開のキャッシュのキーが変わる。泡は五十音順に並べ替えて広げるので結果は同じ）
        cold_e, _ = timed("/api/expand", {"words": w[::-1]})
        cold_r, _ = timed("/api/result", {"words": w[::-1]})
        out["sets"].append({
            "key": s["key"], "words": w, "n_support": res["n_support"], "n_hit": res["n_hit"],
            "time": {"expand_warm": warm_e, "result_warm": warm_r, "expand_cold": cold_e, "result_cold": cold_r},
            "top": [{"name": c["name"], "industry": c["industry"], "path": c["path"]} for c in res["companies"][:N_TOP]],
            "industries": [{"industry": i["industry"], "score": i["score"], "mean_top": i.get("mean_top"),
                            "baseline": i.get("baseline"), "top": i["top"][:3]} for i in res["industries"][:N_IND]],
        })
        print(f"key {s['key']}: {res['n_support']}社  expand {warm_e:.2f}s/{cold_e:.2f}s  result {warm_r:.2f}s/{cold_r:.2f}s", flush=True)
    base = Path("data/industry_baseline.json")
    out["baseline"] = json.loads(base.read_text(encoding="utf-8")) if base.exists() else None
    p = Path(f"eval/scale_{name}.json")
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("保存しました:", p)


def report():
    a = json.loads(Path("eval/scale_580.json").read_text(encoding="utf-8"))
    b = json.loads(Path("eval/scale_3820.json").read_text(encoding="utf-8"))
    L = ["# 580社と全上場企業（3,820社）のくらべ", "",
         "`python -m eval.compare_scale`。時間は3回の中央値（はじめての入力は1回）。"
         "「デモ」＝起動時に先に計算してある展開を使ったとき（数字キー1〜3）、「はじめて」＝キャッシュのない入力（同じ泡を逆の順で送った）。", "",
         "## 時間（秒）", "", "| セット | 社数 | expand（デモ） | result（デモ） | expand（はじめて） | result（はじめて） |", "|---|---|---|---|---|---|"]
    for sa, sb in zip(a["sets"], b["sets"]):
        for d, s in (("580", sa), ("3,820", sb)):
            t = s["time"]
            L.append(f"| key {s['key']} | {d} | {t['expand_warm']:.2f} | {t['result_warm']:.2f} | {t['expand_cold']:.2f} | {t['result_cold']:.2f} |")
    L += ["", "## デモ3セット：「◯社」と灯りの上位10社", ""]
    for sa, sb in zip(a["sets"], b["sets"]):
        L += [f"### key {sa['key']}：{'・'.join(sa['words'])}", "",
              f"「◯社」（どれかの単語で BM25 の上位10社）：**580社 → {sa['n_support']}社**、**3,820社 → {sb['n_support']}社**"
              f"（スコアが付いた会社：{sa['n_hit']} → {sb['n_hit']}）", "",
              "| 順位 | 580社 | 3,820社 |", "|---|---|---|"]
        for k in range(N_TOP):
            cell = lambda s: (f"{short(s['top'][k]['name'])}（{s['top'][k]['industry']}）<br><small>{' → '.join(s['top'][k]['path'])}</small>"
                              if k < len(s["top"]) else "")
            L.append(f"| {k + 1} | {cell(sa)} | {cell(sb)} |")
        L += ["", "| 業界 | 580社 | 3,820社 |", "|---|---|---|"]
        for k in range(N_IND):
            cell = lambda s: (f"{s['industries'][k]['industry']}（{s['industries'][k]['score']:.2f}）<br><small>{'・'.join(short(x) for x in s['industries'][k]['top'])}</small>"
                              if k < len(s["industries"]) else "")
            L.append(f"| {k + 1}位 | {cell(sa)} | {cell(sb)} |")
        L.append("")
    # ふだんの点
    ba = (a.get("baseline") or {}).get("baseline") or {}
    bb = (b.get("baseline") or {}).get("baseline") or {}
    if ba or bb:
        L += ["## 業界の「ふだんの点」（一般的な入力8セットでの、業界の上位5社の平均）", "",
              "| 業界 | 580社 | 3,820社 | 差 |", "|---|---|---|---|"]
        inds = sorted(set(ba) | set(bb), key=lambda i: -(bb.get(i) or 0))
        for i in inds:
            x, y = ba.get(i), bb.get(i)
            d = f"{y - x:+.3f}" if x is not None and y is not None else ""
            L.append(f"| {i} | {'' if x is None else f'{x:.3f}'} | {'' if y is None else f'{y:.3f}'} | {d} |")
        L.append("")
    OUT_MD.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("保存しました:", OUT_MD)


if __name__ == "__main__":
    if sys.argv[1:2] == ["measure"]:
        measure(sys.argv[2])
    elif sys.argv[1:2] == ["report"]:
        report()
    else:
        print(__doc__)
