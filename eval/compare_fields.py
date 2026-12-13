"""
索引に入れる本文の設定（A/B/C）を比べる。クエリごと・設定ごとに上位5社と、各社でいちばんスコアの高い文を表にする

  python build_index.py
  python -m eval.compare_fields                      # 結果を eval/compare_fields.md にも保存
  python -m eval.compare_fields 冷凍食品 物流
"""
import sys
from pathlib import Path

from search import bm25
from search.index import FIELD_CONFIGS, load
from search.tokenizer import tokenize_with_surface

QUERIES = ["おにぎり", "半導体", "鉄道", "包装フィルム", "通信"]
TOP = 5
SNIPPET = 70
FIELD_NAMES = {"business": "事業", "policy": "方針", "sales": "MD&A"}


def snippet(text, words):
    """文のうち、クエリ語のまわりだけを切り出す"""
    pos = min((p for p in (text.find(w) for w in words) if p >= 0), default=0)
    start = max(0, pos - SNIPPET // 3)
    s = text[start:start + SNIPPET]
    return ("…" if start > 0 else "") + s + ("…" if start + SNIPPET < len(text) else "")


def compare_table(indexes, q, top=TOP):
    """indexes: {ラベル: 索引}。1つのクエリについて、索引ごとの上位 top 社を表（markdown の行のリスト）にする"""
    lines = []
    shown_terms = []
    rows = []
    for name, idx in indexes.items():
        toks = tokenize_with_surface(q, idx.get("compound", False))
        terms = list(dict.fromkeys(t for t, _ in toks))
        shown_terms.append(f"{name}：{' / '.join(terms)}")
        n_hit = len({d for t in terms for d, _ in idx["postings"].get(t, [])})
        words = sorted({s for _, s in toks} | {idx["surface"].get(t, t) for t in terms} | set(terms), key=len, reverse=True)
        res = bm25.search(idx, terms, top_k=top)
        if not res:
            rows.append(f"| {name} | 0 | – | （該当なし） | | |")
        for rank, r in enumerate(res, 1):
            d = idx["docs"][r["doc"]]
            best = bm25.best_sentence(idx, r["doc"], terms)
            quote = f"〔{FIELD_NAMES[best['field']]}〕" + snippet(best["text"], words).replace("|", "｜") if best else ""
            rows.append(f"| {name if rank == 1 else ''} | {n_hit if rank == 1 else ''} | {rank} | "
                        f"{d['name']}（{d['industry']}） | {r['score']:.2f} | {quote} |")
    lines += [f"## 「{q}」", "", "クエリの語　" + "　｜　".join(shown_terms), ""]
    lines += ["| 索引 | 該当社数 | 順位 | 企業（業種） | スコア | いちばん効いている文 |", "|---|---|---|---|---|---|"]
    return lines + rows


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    queries = sys.argv[1:] or QUERIES
    indexes = {name: load(Path("data") / f"index_{name}.pkl") for name in FIELD_CONFIGS}
    lines = ["# 索引に入れる本文の比較（BM25 上位5社）", ""]
    for name, w in FIELD_CONFIGS.items():
        lines.append(f"- 設定{name}：" + "・".join(f"{FIELD_NAMES[f]} {v}" for f, v in w.items()))
    for q in queries:
        lines += [""] + compare_table(indexes, q)
    text = "\n".join(lines) + "\n"
    print(text)
    if not sys.argv[1:]:
        Path("eval/compare_fields.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
