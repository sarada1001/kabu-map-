"""
BM25（docs/design.md 1-3）

  IDF(t)      = log( (N − df + 0.5) / (df + 0.5) + 1 )
  score(D, q) = Σ_t IDF(t) · tf·(k1+1) / ( tf + k1·(1 − b + b·|D|/avgdl) )

転置インデックスから、クエリ語を含む文書だけを取り出して計算する。
"""
import math
from collections import defaultdict

from search.tokenizer import tokenize

# ---- パラメータ ----
K1 = 1.2
B = 0.75


def idf(index, term):
    N, df = index["N"], index["df"].get(term, 0)
    return math.log((N - df + 0.5) / (df + 0.5) + 1)


def query_terms(index, query):
    """クエリ（文字列 or 語のリスト）→ 重複を除いた語のリスト。複合語の設定は索引に合わせる"""
    terms = tokenize(query, index.get("compound", False)) if isinstance(query, str) else list(query)
    return list(dict.fromkeys(terms))


def search(index, query, top_k=10):
    """[{"doc": 文書番号, "score": スコア, "terms": {語: その語の寄与}}, ...] をスコアの高い順に返す（top_k=None なら全件）"""
    avgdl, doc_len = index["avgdl"], index["doc_len"]
    scores = defaultdict(float)
    parts = defaultdict(dict)
    for t in query_terms(index, query):
        w = idf(index, t)
        for doc, tf in index["postings"].get(t, []):
            s = w * tf * (K1 + 1) / (tf + K1 * (1 - B + B * doc_len[doc] / avgdl))
            scores[doc] += s
            parts[doc][t] = s
    ranked = sorted(scores.items(), key=lambda x: (-x[1], x[0]))
    if top_k is not None:  # None なら全件
        ranked = ranked[:top_k]
    return [{"doc": d, "score": s, "terms": parts[d]} for d, s in ranked]


def top_sentences(index, doc, query, k=5):
    """文書の中で、クエリ語がよく効いている文を上位 k 文まで返す（同じ文面は1回だけ）
    文のスコア = 本文の重み × Σ_t IDF(t) × 文の中の t の回数"""
    terms = query_terms(index, query)
    scored, seen = [], set()
    for pos, (field, w, text, sterms) in enumerate(index["sentences"][doc]):
        s = w * sum(idf(index, t) * sterms.count(t) for t in terms)
        if s > 0 and text not in seen:
            seen.add(text)
            scored.append({"score": s, "field": field, "text": text, "pos": pos})
    scored.sort(key=lambda x: (-x["score"], x["pos"]))  # 同点なら本文の前のほう
    return scored[:k]


def best_sentence(index, doc, query):
    """文書の中で、クエリ語がいちばん効いている文（根拠の引用）を返す"""
    top = top_sentences(index, doc, query, k=1)
    return top[0] if top else None
