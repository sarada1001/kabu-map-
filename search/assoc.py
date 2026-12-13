"""
連想の方法をくらべる（docs/design.md 1-4b）。PRF（search/expand.py）のほかに、次の言葉を選ぶ方法を3つ用意する

  pmi  ：同じ文の中での共起（PMI、自作）
         文の転置索引（語 → その語を含む文の番号）を作り、親の語を含む文の集合 S_q を取る。
         PMI(q, t) = log( c(q,t) × N文 / ( |S_q| × c(t) ) )
           c(q,t)：S_q のうち t を含む文の数、c(t)：t を含む文の数、N文：全文数
         「親の語といっしょに書かれやすい語」（ラーメン → スープ、店舗 のような、となりあう関係）
  emb  ：有報の文で学習した単語の埋め込み（自作）の、コサイン類似度
         word2vec（skip-gram＋負例サンプリング）は、「語×文脈語」の shifted PMI 行列を分解するのと同じになる
         （Levy & Goldberg 2014）。ここでは numpy などを使わず、その行列の行（PPMI ベクトル）をそのまま
         疎な埋め込みとして使う：
           ・文脈：同じ文の中で前後 WINDOW 語以内（自分を含む複合語の部品は除く）。窓 5・10・30 を試し、30（ほぼ文全体）が最も自然だった
           ・PPMI(w, c) = max(0, log( n(w,c) / n(w) / Pα(c) ))、Pα(c) = f(c)^α / Σ f^α（α=0.75、word2vec と同じなめらかさ）
           ・語ごとに PPMI の大きい EMB_TOP_CONTEXTS 個の文脈だけを残し、長さ1にそろえる
           ・類似度 cos(u, v) = Σ_c u_c v_c。文脈 → 語 の転置インデックスで、近い語をまとめて計算する
         「親の語と同じような文脈で使われる語」（ラーメン → うどん、牛丼 のような、置きかえられる関係）
  llm  ：LLM に「この語から連想する語」を挙げさせる（1周に1回まとめて聞く）。有報に出てこない語は使わない
  none ：連想なし（入力の泡だけで検索する）

0社の救済（rescue）：入力の泡が有報に1回も出てこない語のとき、埋め込みでいちばん近い有報の語に置きかえて検索する。
  有報に出てこない語にはベクトルがないので、fastText の考え方で、語の部分文字列（文字 n-gram）からベクトルを作る：
    n-gram g のベクトル = g を含む有報の語のベクトルの平均、泡のベクトル = その n-gram のベクトルの和（長い n-gram ほど重く）
  そのうえで、泡と部分文字列を共有する有報の語のうち、コサイン類似度がいちばん高い語を選ぶ

  python -m search.assoc build                 # data/assoc.pkl を作る（1分ほど）
  python -m search.assoc pmi ラーメン           # PMI の上位
  python -m search.assoc emb ラーメン           # 埋め込みで近い語
  python -m search.assoc rescue 早起き 机 二度寝
"""
import hashlib
import json
import math
import pickle
import re
import sys
import threading
import time
from array import array
from pathlib import Path

from search.tokenizer import tokenize

# ---- パラメータ ----
ASSOC_PATH = Path("data/assoc.pkl")
VOCAB_MIN_SENT = 5        # 語彙：5文以上に出る語（PMI の候補・埋め込みの対象と文脈）
PMI_MIN_CO = 2            # PMI：親の語と2文以上で共起した語だけを候補にする
PMI_MIN_QUERY_SENT = 3    # 親の語のすべての部品を含む文がこれより少なければ、どれかを含む文で数える
WINDOW = 30               # 埋め込みの文脈の窓（前後30語＝ほぼ同じ文全体。5・10 より近い語がまとまった：下の比較）
EMB_ALPHA = 0.75          # 文脈の分布のなめらかさ（word2vec と同じ 0.75）
EMB_MIN_PAIR = 1          # 1回でもいっしょに出た文脈を使う（2 にすると、出現の少ない語のベクトルがほぼ空になる）
EMB_TOP_CONTEXTS = 150    # 語ごとに残す文脈の数（疎なベクトルの次元）
RESCUE_NGRAMS = (2, 3)    # 0社の救済に使う文字 n-gram の長さ（1文字の漢字も使う。下の RESCUE_SINGLE_KANJI）
RESCUE_SINGLE_KANJI = True
RESCUE_MIN_COS = 0.5      # これより似ていない語には置きかえない（早起き → 早期入金 0.38 のような取りちがえを防ぐ。二度寝 → 寝具 は 0.92）
N_SHOWN = 8               # 「検索のなかみ」に出す候補の数
LLM_N_PROPOSE = 8         # LLM に挙げさせる語の数（1語あたり）
LLM_ASSOC_VERSION = 1     # プロンプトを変えたら上げる（キャッシュのキーに入る）
LLM_CHUNK = 12            # 1回に聞く語の数（36語を一度に聞くと返事が長すぎて途中で切れた）

METHODS = ("none", "prf", "pmi", "emb", "llm")
METHOD_NAMES = {"none": "連想なし", "prf": "PRF", "pmi": "共起（PMI）", "emb": "埋め込みの類似度", "llm": "LLM連想"}

_LOCK = threading.Lock()


# ---------- 準備：文の転置索引と埋め込み ----------
def _sentences(index):
    """全文を1列に並べ、文ごとの語（重複なし）のリストを返す"""
    out = []
    for sents in index["sentences"]:
        for f, _, _, terms in sents:
            out.append(terms)
    return out


def build(index, verbose=True):
    t0 = time.time()
    sents = _sentences(index)
    n_sent = len(sents)
    # 文の転置索引（語 → 文の番号）
    sent_post = {}
    for i, terms in enumerate(sents):
        for t in set(terms):
            p = sent_post.get(t)
            if p is None:
                p = sent_post[t] = array("i")
            p.append(i)
    vocab = {t for t, p in sent_post.items() if len(p) >= VOCAB_MIN_SENT}
    if verbose:
        print(f"文 {n_sent:,}、語 {len(sent_post):,}、語彙（{VOCAB_MIN_SENT}文以上）{len(vocab):,}  {time.time() - t0:.1f}s", file=sys.stderr)

    # 埋め込み：語×文脈語 の共起を、語ごとに数えて PPMI にし、上位の文脈だけ残す（全体の行列は持たない）
    freq = {}
    for terms in sents:
        for t in terms:
            if t in vocab:
                freq[t] = freq.get(t, 0) + 1
    z = sum(f ** EMB_ALPHA for f in freq.values())
    p_ctx = {t: f ** EMB_ALPHA / z for t, f in freq.items()}
    vec = {}
    for k, w in enumerate(sorted(vocab)):
        cnt = {}
        for si in sent_post[w]:
            terms = sents[si]
            for i, t in enumerate(terms):
                if t != w:
                    continue
                for j in range(max(0, i - WINDOW), min(len(terms), i + WINDOW + 1)):
                    c = terms[j]
                    if c in vocab and c != w and c not in w and w not in c:   # 自分を含む複合語・自分の部品は文脈にしない
                        cnt[c] = cnt.get(c, 0) + 1
        n_w = sum(cnt.values())
        if not n_w:
            continue
        ppmi = []
        for c, n in cnt.items():
            if n >= EMB_MIN_PAIR:
                v = math.log(n / n_w / p_ctx[c])
                if v > 0:
                    ppmi.append((v, c))
        ppmi.sort(reverse=True)
        ppmi = ppmi[:EMB_TOP_CONTEXTS]
        norm = math.sqrt(sum(v * v for v, _ in ppmi))
        if norm:
            vec[w] = {c: v / norm for v, c in ppmi}
        if verbose and k % 3000 == 0:
            print(f"  埋め込み {k:,}/{len(vocab):,}  {time.time() - t0:.1f}s", file=sys.stderr)
    data = {"n_docs": index["N"], "n_sent": n_sent, "vocab": vocab, "vec": vec,
            "params": {"VOCAB_MIN_SENT": VOCAB_MIN_SENT, "WINDOW": WINDOW, "EMB_ALPHA": EMB_ALPHA,
                       "EMB_MIN_PAIR": EMB_MIN_PAIR, "EMB_TOP_CONTEXTS": EMB_TOP_CONTEXTS}}
    ASSOC_PATH.parent.mkdir(parents=True, exist_ok=True)
    with ASSOC_PATH.open("wb") as f:
        pickle.dump(data, f)
    if verbose:
        print(f"埋め込み {len(vec):,}語 → {ASSOC_PATH}  {time.time() - t0:.1f}s", file=sys.stderr)
    data["sent_post"] = sent_post
    data["sents"] = sents
    return data


def get(index):
    """連想用のデータ（索引に覚えておく）。data/assoc.pkl がなければ作る"""
    if "_assoc" in index:
        return index["_assoc"]
    with _LOCK:
        if "_assoc" in index:
            return index["_assoc"]
        data = None
        want = {"VOCAB_MIN_SENT": VOCAB_MIN_SENT, "WINDOW": WINDOW, "EMB_ALPHA": EMB_ALPHA,
                "EMB_MIN_PAIR": EMB_MIN_PAIR, "EMB_TOP_CONTEXTS": EMB_TOP_CONTEXTS}
        if ASSOC_PATH.exists():
            with ASSOC_PATH.open("rb") as f:
                data = pickle.load(f)
            sents = _sentences(index)
            if data.get("n_docs") != index["N"] or data.get("n_sent") != len(sents) or data.get("params") != want:
                data = None
        if data is None:
            data = build(index)
        else:
            data["sents"] = sents
            sent_post = {}
            for i, terms in enumerate(sents):
                for t in set(terms):
                    p = sent_post.get(t)
                    if p is None:
                        p = sent_post[t] = array("i")
                    p.append(i)
            data["sent_post"] = sent_post
        # 文脈 → 語 の転置インデックス（コサイン類似度をまとめて計算するため）
        inv = {}
        for w, v in data["vec"].items():
            for c, x in v.items():
                inv.setdefault(c, []).append((w, x))
        data["ctx_inv"] = inv
        index["_assoc"] = data
        return data


# ---------- 共起（PMI） ----------
def query_sentences(A, query):
    """親の語（部品のリスト）を含む文の集合。すべての部品を含む文が少なければ、どれかを含む文"""
    posts = [set(A["sent_post"].get(t, ())) for t in query]
    posts = [p for p in posts if p]
    if not posts:
        return set()
    both = set.intersection(*posts)
    return both if len(both) >= PMI_MIN_QUERY_SENT else set.union(*posts)


def pmi_candidates(index, query):
    A = get(index)
    sq = query_sentences(A, query)
    if not sq:
        return [], 0
    co = {}
    for si in sq:
        for t in set(A["sents"][si]):
            co[t] = co.get(t, 0) + 1
    qs = set(query)
    n_sent = A["n_sent"]
    out = []
    for t, c in co.items():
        if c < PMI_MIN_CO or t in qs or t not in A["vocab"]:
            continue
        ct = len(A["sent_post"][t])
        out.append({"term": t, "pmi": math.log(c * n_sent / (len(sq) * ct)), "co": c, "sent_df": ct})
    out.sort(key=lambda x: (-x["pmi"], -x["co"], x["term"]))
    return out, len(sq)


# ---------- 埋め込み ----------
def query_vector(A, query):
    """部品のベクトルを足して長さ1にそろえる（ベクトルのない部品は飛ばす）"""
    acc = {}
    for t in query:
        for c, x in A["vec"].get(t, {}).items():
            acc[c] = acc.get(c, 0.0) + x
    norm = math.sqrt(sum(x * x for x in acc.values()))
    return {c: x / norm for c, x in acc.items()} if norm else {}


def nearest(A, qvec, limit=200, allowed=None):
    """コサイン類似度の高い語。文脈 → 語 の転置インデックスで、qvec と文脈を共有する語だけ計算する"""
    acc = {}
    for c, x in qvec.items():
        for w, y in A["ctx_inv"].get(c, ()):
            if allowed is None or w in allowed:
                acc[w] = acc.get(w, 0.0) + x * y
    return sorted(acc.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]


def emb_candidates(index, query):
    A = get(index)
    qv = query_vector(A, query)
    if not qv:
        return []
    qs = set(query)
    return [{"term": w, "cos": c} for w, c in nearest(A, qv) if w not in qs]


def similarity(index, a, b):
    A = get(index)
    va, vb = query_vector(A, a), query_vector(A, b)
    return sum(x * vb.get(c, 0.0) for c, x in va.items())


# ---------- 0社の救済 ----------
_KANJI = re.compile(r"[一-鿿]")


def _ngrams(word):
    out = []
    for n in RESCUE_NGRAMS:
        out += [word[i:i + n] for i in range(len(word) - n + 1)]
    if RESCUE_SINGLE_KANJI:
        out += [ch for ch in word if _KANJI.match(ch)]
    return list(dict.fromkeys(g for g in out if g))


def rescue(index, word, top=5):
    """有報に出てこない語 word を、埋め込みで近い有報の語に置きかえる候補。
    戻り値：{"word", "ngrams": {g: そのn-gramを含む有報の語の数}, "candidates": [{term, surface, cos}]}"""
    A = get(index)
    grams = _ngrams(word)
    has = {g: [w for w in A["vec"] if g in w] for g in grams}
    vec, sharing = {}, set()
    for g, ws in has.items():
        if not ws:
            continue
        sharing.update(ws)
        wgt = len(g)          # 長い n-gram ほど重く（その語らしさが強い）
        for w in ws:
            for c, x in A["vec"][w].items():
                vec[c] = vec.get(c, 0.0) + wgt * x / len(ws)
    norm = math.sqrt(sum(x * x for x in vec.values()))
    out = {"word": word, "ngrams": {g: len(ws) for g, ws in has.items()}, "candidates": []}
    if not norm:
        return out
    vec = {c: x / norm for c, x in vec.items()}
    for w, c in nearest(A, vec, limit=top, allowed=sharing):
        out["candidates"].append({"term": w, "surface": index["surface"].get(w, w), "cos": round(c, 3),
                                  "df": index["df"].get(w, 0)})
    return out


# ---------- LLM 連想 ----------
LLM_SYSTEM = "あなたは連想ゲームの名人です。指示された JSON だけを返してください。"
LLM_USER = """次の各語について、そこから連想する語を{n}個ずつ、連想の強い順に挙げてください。
・日本の上場企業の有価証券報告書に出てきそうな、具体的な名詞（2〜8文字）にする
・元の語そのもの、元の語を言いかえただけの語は避ける
・形式：{{"語": ["連想1", "連想2", ...], ...}}

語：{words}"""


def llm_propose(parents, llm="env"):
    """親の語のリスト → {親の語: [連想した語, ...]}。LLM_CHUNK 語ずつ聞く。LLM がなければ None"""
    from search import explain_llm as X
    if llm == "env":
        llm = X.llm_from_env()
    out = {}
    for i in range(0, len(parents), LLM_CHUNK):
        part = _llm_propose_chunk(parents[i:i + LLM_CHUNK], llm)
        if part is None:
            return None
        out.update(part)
    return out


def _llm_propose_chunk(parents, llm):
    """キャッシュ（data/llm_cache.json）を使う。返事が読めなかったときはキャッシュに入れない"""
    from search import explain_llm as X
    model = getattr(llm, "model", None) or "none"
    key = "assoc:" + hashlib.sha1(json.dumps([LLM_ASSOC_VERSION, model, parents], ensure_ascii=False)
                                  .encode("utf-8")).hexdigest()
    hit = X._cache_get(key)
    if hit is not None:
        return hit["proposals"]
    if llm is None:
        return None
    props = {}
    for attempt in range(2):
        raw = llm.chat(LLM_SYSTEM, LLM_USER.format(n=LLM_N_PROPOSE, words="、".join(parents)))
        m = re.search(r"\{.*\}", raw, re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            data = {}
        props = {p: [str(x).strip() for x in (data.get(p) or []) if str(x).strip()] for p in parents}
        if any(props.values()):
            break
    else:
        print(f"[assoc] LLM の返事を読めませんでした：{'、'.join(parents)[:60]}", file=sys.stderr)
        return props          # 空のまま（キャッシュしない）
    X._cache_put(key, {"proposals": props, "model": model, "parents": parents,
                       "version": LLM_ASSOC_VERSION, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    return props


def to_index_term(index, word):
    """LLM が挙げた語を、索引の語にする。そのままの語か、分かち書きでいちばん長い語が索引にあれば使う"""
    if index["df"].get(word):
        return word
    terms = tokenize(word, index.get("compound", False))
    if terms:
        t = max(terms, key=len)
        if index["df"].get(t) and len(t) >= len(word) - 1:
            return t
    return None


# ---------- 連想の方法をくらべる指標 ----------
SURPRISE_TOP = 10         # 意外度：上位10社のうち、
SURPRISE_BASE = 30        # 「連想なし」の上位30社に入っていない会社の割合
N_LANTERNS = 30           # 業界の数：灯り（上位30社）の業種の数（web/app.js の N_LANTERNS と同じ）


def grounding(index, expansion):
    """根拠率：親の語 → 子の語 のつながりのうち、有報のどこかの同じ文に両方が出てくるものの割合"""
    A = get(index)
    nodes = expansion["nodes"]
    edges = [n for n in nodes if n["parent"] is not None]
    ok = 0
    for n in edges:
        sq = query_sentences(A, nodes[n["parent"]]["query"])
        if sq and any(si in sq for si in A["sent_post"].get(n["term"], ())):
            ok += 1
    return {"rate": round(ok / len(edges), 3) if edges else None, "n_edges": len(edges), "n_grounded": ok}


def metrics(index, expansion, result, base_result):
    """根拠率・意外度・業界の数。base_result：同じ泡を「連想なし」で集計した結果"""
    base = {c["sec_code"] for c in base_result["companies"][:SURPRISE_BASE]}
    top = result["companies"][:SURPRISE_TOP]
    new = [c for c in top if c["sec_code"] not in base]
    lan = result["companies"][:N_LANTERNS]
    return {"grounding": grounding(index, expansion),
            "surprise": {"rate": round(len(new) / len(top), 3) if top else None, "n_new": len(new), "n_top": len(top),
                         "rule": f"上位{SURPRISE_TOP}社のうち、連想なしの上位{SURPRISE_BASE}社にない会社の割合"},
            "n_industries": len({c["industry"] for c in lan}), "n_lanterns": len(lan),
            "n_words": sum(len(r) for r in expansion["rounds"][1:])}


def main():
    from search.index import load
    if len(sys.argv) < 2:
        print(__doc__)
        return
    index = load("data/index.pkl")
    cmd, words = sys.argv[1], sys.argv[2:]
    if cmd == "build":
        build(index)
        return
    for w in words:
        q = tokenize(w, index.get("compound", False))
        if cmd == "pmi":
            cands, n = pmi_candidates(index, q)
            print(f"{w} {q}（{n}文）", " ".join(f"{c['term']}({c['pmi']:.2f},{c['co']})" for c in cands[:15]))
        elif cmd == "emb":
            print(w, q, " ".join(f"{c['term']}({c['cos']:.2f})" for c in emb_candidates(index, q)[:15]))
        elif cmd == "rescue":
            r = rescue(index, w)
            print(w, r["ngrams"], " ".join(f"{c['term']}({c['cos']})" for c in r["candidates"]))


if __name__ == "__main__":
    main()
