"""
企業スコアと業種ランキング（docs/design.md 1-5）

  入力 i ごとのスコア(D) = Σ_{w ∈ 入力 i から広げた木} 重み(w) × BM25(w, D)   （周の重み 1.0/0.6/0.36/0.216）
  企業スコア(D) = Σ_i 入力 i ごとのスコア(D) / max_D' 入力 i ごとのスコア(D')
  （入力ごとに最大値で割ってそろえてから足す。「ゲーム」のように何度も書かれる語の入力だけが上位を占めないように。
    1つの入力で1位の会社は 1.0 点、すべての入力で1位なら入力の数が満点）
  道筋          ：企業スコアにいちばん寄与した単語 w について「入力 → … → w」
  根拠の文      ：その企業の本文のうち、w がいちばん効いている文（bm25.best_sentence）
  業種の点      = その業種の上位 TOP_PER_INDUSTRY 社のスコアの平均（社数が多い業種が有利にならないように。
                  5社に満たない業種は、足りない分を 0 点として平均する）
  業種スコア    = 業種の点 ÷（ふだんの点 + EPS）……「ふだんの何倍か」で順位をつける（INDUSTRY_SCORE = "ratio"）
                  ふだんの点：一般的な入力（BASELINE_SETS）での業種の点の平均。社数が多く、どんな話題にも出てくる業種
                  （情報・通信業など）が、いつも1位になる偏りを減らす（eval/industry_bias.md）
                  EPS：全業種のふだんの点の平均。ふだんほぼ 0 点の業種が1社当たっただけで1位にならないように分母に足す

入力は1種類（興味もやりたいことも同じ泡）。モードの区別はなく、毎回「企業一覧」と「業種ランキング」の両方を返す。
画面の最後で「会社で見る／業界で見る」を切り替えるだけ。

  python -m search.aggregate コンビニ スマホゲーム 旅行
"""
import argparse
import json
import re
import statistics
import sys
import threading
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from search import bm25
from search.expand import expand, path_of

# ---- パラメータ ----
TOP_PER_INDUSTRY = 5   # 業種スコアに使う上位の社数
SUPPORT_TOP_K = 10     # 「支えている会社」：どれかの単語で BM25 の上位10社に入った会社
QUOTE_LEN = 90         # 根拠の文を画面に出すときの長さ
NORMALIZE_PER_INPUT = True  # 入力ごとに最大値で割ってそろえる
INDUSTRY_SCORE = "ratio"    # "ratio"：ふだんの何倍か（既定）／"mean"：上位5社の平均のまま
# 「ふだんの点」を測る一般的な入力（特定の業種に寄らない語）。変えると data/industry_baseline.json を作り直す
BASELINE_SETS = [
    ["生活", "仕事", "社会"], ["安心", "安全", "信頼"], ["未来", "成長", "挑戦"], ["地域", "家族", "暮らし"],
    ["便利", "快適", "品質"], ["世界", "日本", "人"], ["技術", "開発", "製品"], ["サービス", "お客様", "価値"],
]
BASELINE_PATH = Path("data/industry_baseline.json")


def snippet(text, words, length=QUOTE_LEN):
    """文のうち、単語のまわりだけを切り出す。短い文はそのまま、長い文は読点・括弧の切れ目から切る
    （「…ムは、」のように語の途中から始めない）"""
    text = re.sub(r"^[0-9０-９]*\s*【[^】]*】\s*", "", text)
    if len(text) <= length * 4 // 3:
        return text
    pos = min((p for p in (text.find(w) for w in words if w) if p >= 0), default=0)
    start = 0
    if pos > length // 2:
        # 単語より前で、いちばん近い切れ目（、。」）の直後から始める。近くになければ文の頭から
        cuts = [m.end() for m in re.finditer(r"[、。」）)]", text[:pos]) if pos - m.end() <= length * 2 // 3]
        start = cuts[0] if cuts else max(0, pos - length // 3)
    end = start + length
    if end < len(text):
        stops = [m.end() for m in re.finditer(r"[、。」]", text[start + length // 2:end + 15])]
        if stops:
            end = start + length // 2 + stops[-1]
    s = text[start:end]
    return ("…" if start > 0 else "") + s + ("…" if end < len(text) else "")


# ---- ふだんの点（案(b)の分母） ----
_BASELINE = None
_BASELINE_LOCK = threading.Lock()


def build_baseline(index):
    """BASELINE_SETS のそれぞれで業種の点（上位5社の平均）を出し、業種ごとに平均する"""
    sums = defaultdict(float)
    for words in BASELINE_SETS:
        for ind in aggregate(index, words, industry_score="mean")["industries"]:
            sums[ind["industry"]] += ind["mean_top"]
    inds = sorted({d["industry"] for d in index["docs"]})
    base = {i: round(sums.get(i, 0.0) / len(BASELINE_SETS), 4) for i in inds}
    return {"sets": BASELINE_SETS, "n_docs": len(index["docs"]), "top_per_industry": TOP_PER_INDUSTRY,
            "avgdl": round(index["avgdl"], 3),
            "baseline": base, "eps": round(statistics.mean(base.values()), 4),
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds")}


def industry_baseline(index):
    """ふだんの点を読む。ファイルがない・入力のセットや社数が変わったときは作り直して保存する"""
    global _BASELINE
    with _BASELINE_LOCK:
        if _BASELINE is None and BASELINE_PATH.exists():
            data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
            if (data.get("sets") == BASELINE_SETS and data.get("n_docs") == len(index["docs"])
                    and data.get("top_per_industry") == TOP_PER_INDUSTRY
                    and data.get("avgdl") == round(index["avgdl"], 3)):      # 索引を作り直したら作り直す
                _BASELINE = data
        if _BASELINE is None:
            _BASELINE = build_baseline(index)
            BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
            BASELINE_PATH.write_text(json.dumps(_BASELINE, ensure_ascii=False, indent=1), encoding="utf-8")
        return _BASELINE


def aggregate(index, words, expansion=None, top_n=None, industry_score=None):
    """words：泡の単語（興味でも、やりたいことでもよい）
    戻り値：{companies: [...スコアの高い順], industries: [...業種スコアの高い順], n_support, n_hit, expansion}"""
    expansion = expansion or expand(index, words)
    nodes = expansion["nodes"]
    raw = defaultdict(dict)          # 文書 → {単語ノード: 重み × BM25}
    support = set()
    for n in nodes:
        for rank, h in enumerate(bm25.search(index, n["query"], top_k=None)):
            raw[h["doc"]][n["id"]] = n["weight"] * h["score"]
            if rank < SUPPORT_TOP_K:
                support.add(h["doc"])

    # 入力（木の根）ごとの最大値で割ってそろえる
    root = {}
    for n in nodes:
        root[n["id"]] = n["id"] if n["parent"] is None else root[n["parent"]]
    per_root = defaultdict(lambda: defaultdict(float))  # 根 → 文書 → スコア
    for d, parts in raw.items():
        for nid, v in parts.items():
            per_root[root[nid]][d] += v
    scale = {r: (max(ds.values()) if NORMALIZE_PER_INPUT and ds else 1.0) for r, ds in per_root.items()}
    contrib = {d: {nid: v / scale[root[nid]] for nid, v in parts.items()} for d, parts in raw.items()}
    total = {d: sum(parts.values()) for d, parts in contrib.items()}
    by_input = {d: {nodes[r]["word"]: round(per_root[r].get(d, 0.0) / scale[r], 3) for r in per_root} for d in raw}


    docs = index["docs"]
    companies = []
    for d, score in sorted(total.items(), key=lambda x: (-x[1], x[0])):
        node_parts = contrib[d]
        best = max(node_parts, key=node_parts.get) if node_parts else None
        companies.append({
            "doc": d, **{k: docs[d][k] for k in ("sec_code", "name", "industry", "edinet_code")},
            "score": round(score, 3),
            "best_node": best,
            "path": path_of(expansion, best) if best is not None else [],
            "top_words": [{"word": nodes[k]["word"], "round": nodes[k]["round"], "score": round(v, 3)}
                          for k, v in sorted(node_parts.items(), key=lambda x: -x[1])[:3]],
            "by_input": by_input[d],
            "support": d in support,
        })

    # 業種ランキング
    by_ind = defaultdict(list)
    for c in companies:
        by_ind[c["industry"]].append(c)
    industries = []
    method = industry_score or INDUSTRY_SCORE
    bl = industry_baseline(index) if method == "ratio" else None
    for ind, cs in by_ind.items():
        top = cs[:TOP_PER_INDUSTRY]
        mean_top = sum(c["score"] for c in top) / TOP_PER_INDUSTRY
        if bl:
            base = bl["baseline"].get(ind, 0.0)
            score = mean_top / (base + bl["eps"])
        else:
            base, score = None, mean_top
        industries.append({"industry": ind, "score": round(score, 3), "method": method,
                           "mean_top": round(mean_top, 3), "baseline": base,
                           "n_companies": len(cs), "n_support": sum(c["support"] for c in cs),
                           "top": [c["name"] for c in top], "top_secs": [c["sec_code"] for c in top]})
    industries.sort(key=lambda x: (-x["score"], x["industry"]))

    return {"companies": companies[:top_n] if top_n else companies, "industries": industries,
            "n_support": len(support), "n_hit": len(companies), "expansion": expansion}


def _listy(text):
    """引用に向かない文：子会社名が並ぶ文、「…の運営…の運営」のような一覧"""
    return len(re.findall(r"\(株\)|㈱|株式会社", text)) >= 3 or text.count("、") >= 8


def add_evidence(index, result, n=20):
    """上位 n 社に根拠の文を付ける（全社にやると重いので、画面に出す分だけ）"""
    nodes = result["expansion"]["nodes"]
    for c in result["companies"][:n]:
        if c["best_node"] is None:
            c["evidence"] = None
            continue
        node = nodes[c["best_node"]]
        # 上位5文のうち、子会社名の並びや表の切れ端でない最初の文（なければ1位の文）
        tops = bm25.top_sentences(index, c["doc"], node["query"], k=5)
        best = next((t for t in tops if not _listy(t["text"])), tops[0] if tops else None)
        if best:
            words = [index["surface"].get(t, t) for t in node["query"]] + list(node["query"])
            c["evidence"] = {"field": best["field"], "text": best["text"], "snippet": snippet(best["text"], words)}
        else:
            c["evidence"] = None
    return result


def main():
    from search.index import load
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("words", nargs="*", default=["コンビニ", "スマホゲーム", "旅行"])
    p.add_argument("--top", type=int, default=20)
    args = p.parse_args()
    index = load("data/index.pkl")
    res = add_evidence(index, aggregate(index, args.words), args.top)
    print(f"入力：{'・'.join(args.words)}（入力ごとにそろえる：{NORMALIZE_PER_INPUT}）")
    print(f"スコアが付いた会社 {res['n_hit']}社／支えている会社（どれかの単語で上位{SUPPORT_TOP_K}社）{res['n_support']}社")
    for i, c in enumerate(res["companies"][:args.top], 1):
        ev = c["evidence"]["snippet"] if c.get("evidence") else ""
        print(f"{i:>2}. {c['name']}（{c['industry']}）{c['score']:.2f}　{' → '.join(c['path'])}　「{ev}」")
    print("業種ランキング（上位5社の平均）")
    for i, ind in enumerate(res["industries"][:10], 1):
        print(f"{i:>2}. {ind['industry']} {ind['score']:.2f}（{ind['n_support']}社）{'、'.join(ind['top'][:3])}")


if __name__ == "__main__":
    main()
