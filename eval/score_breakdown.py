"""
1社の企業スコアがどう計算されたかを、木の単語ごとにすべて表にする（docs/design.md 1-5、search/aggregate.py と同じ計算）

  企業スコア(D) = Σ_入力i [ Σ_{w ∈ 入力iの木} 重み(w) × BM25(w, D) ] / max_D' [ 同じ和(D') ]

  python -m eval.score_breakdown 5332 一人暮らし トイレ 大学 コップ 机     # → eval/score_breakdown.md
"""
import sys
from collections import defaultdict
from pathlib import Path

from search import bm25
from search.aggregate import aggregate
from search.expand import expand, path_of
from search.index import load

sys.stdout.reconfigure(encoding="utf-8")
OUT = Path("eval/score_breakdown.md")


def main():
    sec, words = sys.argv[1], sys.argv[2:]
    index = load(Path("data/index.pkl"))
    docs = index["docs"]
    target = next(i for i, d in enumerate(docs) if d["sec_code"] == sec)
    ex = expand(index, words)
    nodes = ex["nodes"]
    root = {}
    for n in nodes:
        root[n["id"]] = n["id"] if n["parent"] is None else root[n["parent"]]

    # aggregate と同じ：全ノードで全社の BM25 を出し、入力（根）ごとに足す
    raw = defaultdict(dict)
    for n in nodes:
        for h in bm25.search(index, n["query"], top_k=None):
            raw[h["doc"]][n["id"]] = n["weight"] * h["score"]
    per_root = defaultdict(lambda: defaultdict(float))
    for d, parts in raw.items():
        for nid, v in parts.items():
            per_root[root[nid]][d] += v

    L = [f"# {docs[target]['name']}（{sec}）の企業スコアの内訳", "",
         f"入力：{'・'.join(words)}（`python -m eval.score_breakdown {sec} {' '.join(words)}`）", "",
         "重み：入力 1.0／1周目 0.6／2周目 0.36／3周目 0.216（search/expand.py の ROUND_WEIGHTS）。"
         "BM25 が 0 の単語（この会社の文書に出てこない語）は省略", ""]
    total = 0.0
    summary = []
    for r in [n["id"] for n in nodes if n["parent"] is None]:
        rw = nodes[r]["word"]
        L += [f"## 泡「{rw}」", "", "| 周 | 単語（道筋） | 検索語（分かち書き後） | BM25 | 重み | 重み×BM25 |", "|---:|---|---|---:|---:|---:|"]
        s = 0.0
        tree = [n for n in nodes if root[n["id"]] == r]
        for n in tree:
            v = raw[target].get(n["id"])
            if not v:
                continue
            b = v / n["weight"]
            s += v
            L.append(f"| {n['round']} | {' → '.join(path_of(ex, n['id']))} | {' '.join(n['query'])} | {b:.3f} | {n['weight']} | {v:.3f} |")
        n_hit = sum(1 for n in tree if raw[target].get(n["id"]))
        mx_doc, mx = max(per_root[r].items(), key=lambda x: x[1]) if per_root[r] else (None, 1.0)
        norm = s / mx if mx else 0.0
        total += norm
        L += ["", f"- 木の単語 {len(tree)} 語のうち、この会社に出てくる語：{n_hit} 語",
              f"- 泡ごとの合計：**{s:.3f}**",
              f"- この泡で最大の会社：{docs[mx_doc]['name'] if mx_doc is not None else '—'}（{mx:.3f}）",
              f"- 最大値で割った値：{s:.3f} ÷ {mx:.3f} = **{norm:.3f}**", ""]
        summary.append((rw, s, mx, docs[mx_doc]["name"] if mx_doc is not None else "—", norm))

    agg = aggregate(index, words, expansion=ex)
    rank = next(k for k, c in enumerate(agg["companies"]) if c["doc"] == target) + 1
    agg_score = agg["companies"][rank - 1]["score"]
    L += ["## 5つの泡の合計", "", "| 泡 | 泡ごとの合計 | その泡の最大値（会社） | 割った値 |", "|---|---:|---|---:|"]
    for rw, s, mx, mxn, norm in summary:
        L.append(f"| {rw} | {s:.3f} | {mx:.3f}（{mxn}） | {norm:.3f} |")
    L += [f"| **企業スコア** | | | **{total:.3f}** |", "",
          f"search/aggregate.py の結果：{agg_score}（{rank}位 / {len(agg['companies'])}社）。道筋：{' → '.join(agg['companies'][rank - 1]['path'])}"]
    OUT.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
