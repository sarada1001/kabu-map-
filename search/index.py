"""
転置インデックス（docs/design.md 1-2）。検索ライブラリは使わず dict と list だけで作る。

- 1社 = 1文書。どの本文をどの重みで入れるかは FIELD_CONFIGS で切り替える
- 表のような文（数字・記号が多い、数値が並ぶ、「うち」が並ぶ）は索引に入れない（table_reasons）
- 重み付きの語頻度：tf(t, D) = Σ_本文f  重み(f) × 本文f に t が出た回数
  文書の長さ：|D| = Σ_本文f  重み(f) × 本文f の語数
  （重み 0.3 の本文に1回出た語は、重み 1.0 の本文の 0.3 回ぶんと数える）
- 保存するもの
  postings: {語: [(文書番号, tf), ...]}   df: {語: 文書数}   doc_len: [|D|, ...]   avgdl   N
  sentences: 文書ごとの文のリスト [(本文名, 重み, 文, 語のタプル), ...]（根拠の引用用）
  surface:  {語: いちばん多く出た元の表記}（正規化で「御握り」になった語を「おにぎり」と表示するため）
"""
import pickle
import re
from collections import Counter, defaultdict

from search import tokenizer
from search.tokenizer import split_sentences, tokenize_with_surface

# ---- 設定：索引に入れる本文と重み ----
FIELD_CONFIGS = {
    "A": {"business": 1.0},                                # 事業の内容だけ
    "B": {"business": 1.0, "policy": 1.0},                 # ＋経営方針
    "C": {"business": 1.0, "policy": 0.6, "sales": 0.3},  # ＋MD&A（生産・受注・販売の実績を含む）
}
DEFAULT_CONFIG = "C"
ALL_FIELDS = ("business", "policy", "sales")

# ---- 表のような文を索引から外す ----
# 有報の本文には表が文字のまま入っている（「うち譲渡性預金 16,688,733 14,965 …」）。数字の羅列が検索や連想を
# 乱すので、次のどれかに当たる文は索引にも根拠の文にも使わない
TABLE_SYMBOL_RATIO = 0.3   # 数字と記号の割合がこれを超える（20文字以上の文）
TABLE_MIN_VALUES = 5       # 表の値らしい数（カンマ・小数点つき、または2桁以上。年月日や番号は数えない）がこれ以上
TABLE_MIN_UCHI = 2         # 表の見出しの「うち」（うち預金、うち貸出金…）がこれ以上
_SYM = set("0123456789０１２３４５６７８９,，.．%％△▲()（）-－−/／:：+＋~～")
_VALUE = re.compile(r"(?<![0-9０-９,，.．])(?:[0-9０-９]{1,3}(?:[,，][0-9０-９]{3})+|[0-9０-９]+[.．][0-9０-９]+|[0-9０-９]{2,})"
                    r"(?![0-9０-９,，.．]|[年月日期次ヶカか])")
_UCHI = re.compile(r"(?<![ぁ-ん])うち(?![ぁ-ん])")


def table_reasons(text):
    """表のような文なら、その理由のリストを返す（普通の文なら空）"""
    r = []
    if len(text) >= 20 and sum(c in _SYM for c in text) / len(text) > TABLE_SYMBOL_RATIO:
        r.append("数字・記号が多い")
    if len(_VALUE.findall(text)) >= TABLE_MIN_VALUES:
        r.append("数値が並ぶ")
    if len(_UCHI.findall(text)) >= TABLE_MIN_UCHI:
        r.append("「うち」が並ぶ")
    return r


def analyze(company, fields=ALL_FIELDS, compound=None):
    """1社ぶんの本文を文に分け、文ごとに分かち書きする。本文の設定によらず1回だけやればよい
    戻り値：{本文名: [(文, [(語, 表記), ...]), ...]}"""
    out = {}
    for f in fields:
        text = (company.get("sections") or {}).get(f, "")
        out[f] = [(s, tokenize_with_surface(s, compound)) for s in split_sentences(text) if not table_reasons(s)]
    return out


def build(companies, analyzed, weights, compound=None):
    """companies: companies.jsonl の行のリスト、analyzed: analyze() の結果のリスト、weights: {本文名: 重み}
    compound: analyze() に渡したのと同じ値（クエリも同じ設定で分かち書きするために索引に記録する）"""
    postings = defaultdict(list)
    doc_len, sentences, docs = [], [], []
    surface_count = defaultdict(Counter)

    for doc_id, (c, a) in enumerate(zip(companies, analyzed)):
        tf = defaultdict(float)
        length = 0.0
        sents = []
        for field, w in weights.items():
            if w <= 0:
                continue
            for text, toks in a.get(field, []):
                terms = tuple(t for t, _ in toks)
                for t, s in toks:
                    tf[t] += w
                    surface_count[t][s] += 1
                length += w * len(terms)
                if terms:
                    sents.append((field, w, text, terms))
        for t, v in tf.items():
            postings[t].append((doc_id, v))  # doc_id の昇順に並ぶ
        doc_len.append(length)
        sentences.append(sents)
        docs.append({k: c.get(k) for k in ("edinet_code", "sec_code", "name", "industry", "doc_id")})

    N = len(docs)
    return {
        "weights": dict(weights),
        "compound": tokenizer.COMPOUND if compound is None else compound,
        "N": N,
        "avgdl": sum(doc_len) / N if N else 0.0,
        "doc_len": doc_len,
        "postings": dict(postings),
        "df": {t: len(p) for t, p in postings.items()},
        "sentences": sentences,
        "surface": {t: c.most_common(1)[0][0] for t, c in surface_count.items()},
        "docs": docs,
    }


def save(index, path):
    with open(path, "wb") as f:
        pickle.dump(index, f, protocol=pickle.HIGHEST_PROTOCOL)


def load(path):
    with open(path, "rb") as f:
        return pickle.load(f)
