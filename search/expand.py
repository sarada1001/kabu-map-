"""
連想：擬似適合性フィードバック（PRF、docs/design.md 1-4）

単語 w から次の単語を選ぶ手順
  1. w で BM25 検索し、上位 K_DOCS 文書を取る（「w について書いている会社」を、適合しているとみなす）
  2. 上位文書に出てくる各語 t について  score(t) = (上位文書のうち t を含む文書数 / K_DOCS) × IDF(t)
     （上位の会社に共通して出る語ほど、ほかの会社では珍しい語ほど高い）
  3. 除外：すでに出た語、df/N > MAX_DF_RATIO の一般的すぎる語、ストップワードなど（EXCLUDE_REASONS）
  4. 上位 TERMS_PER_WORD 語を「次の単語」として採用し、親の単語を記録する
これを ROUNDS 周くり返す。周の重み：入力 1.0 → 1周目 0.6 → 2周目 0.36 → 3周目 0.216

連想の方法は method で切りかえられる（既定は PRF）。手順 1〜2 だけを差しかえ、3〜4（除外・採用・周の重み）は共通：
  prf：上のとおり（BM25 上位の会社に共通する語）
  pmi：同じ文の中での共起の強さ（PMI）、emb：埋め込みのコサイン類似度、llm：LLM が挙げた語（search/assoc.py）
  none：連想なし（入力だけ）

  python -m search.expand コンビニ スマホゲーム 旅行
"""
import sys

from search import bm25
from search.tokenizer import explain_tokens, reading, tokenize

# ---- パラメータ ----
K_DOCS = 10               # 適合とみなす上位文書の数
TERMS_PER_WORD = 3        # 1語から広げる語の数
ROUNDS = 3                # 周の数
MAX_WORDS_PER_ROUND = 45  # 1周あたりの語数の上限
MAX_DF_RATIO = 0.2        # これより多くの文書に出る語は一般的すぎるので使わない
ROUND_WEIGHTS = [1.0, 0.6, 0.36, 0.216]
N_CANDIDATES_SHOWN = 20   # 「検索のなかみ」に出す候補語の数
# 連想の候補語をどの本文から選ぶか（検索そのものは索引の設定 C のまま）
# MD&A（sales）は「客単価・客数」のような業績の説明が多いので、候補語の元からは外せるようにする
PRF_FIELDS = ("business", "policy")  # 比較：eval/expand_compare_fields.txt
# PRF_FIELDS にない本文（MD&A）からは、検索語を含む文の語だけを候補にする（True）か、まったく使わない（False）か
PRF_MATCHING_SENTENCES = True
# 意外さ：候補語を含む会社のうち、親の語の上位 K_DOCS 社に無い業種の会社の割合 r を使い、
# score × (1 + SURPRISE × r) にする（0 で無効）。親と違う業種へ届く語を少し優先する
SURPRISE = 0.0
# 親の語のうしろにこれが付いただけの語は、親の言い換えにすぎないので使わない（例：ゲーム → ゲーム市場）
GENERIC_SUFFIXES = {"市場", "需要", "事業", "関連", "分野", "向け", "業界", "部門", "領域", "ビジネス", "全般",
                    "全体", "業務", "業", "用", "向"}

# 連想で目立った、有報の定型語（tokenizer のストップワードに加えて、連想のときだけ除く）
EXPAND_STOPWORDS = set()
# 都道府県名（地域スーパーなどの所在地が連想語になるのを防ぐ）
PREFECTURES = set("""北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県
新潟県 富山県 石川県 福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県
鳥取県 島根県 岡山県 広島県 山口県 徳島県 香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県""".split())
# この部品を含む語は連想に使わない（決算の表から来る「経常利益営業外収益」のような語）
ACCOUNTING_PARTS = ["利益", "損失", "収益", "収入", "費用", "営業外", "経常", "決算", "定期"]


# ---------- 準備：文書ごとの語の集合（前向きインデックス） ----------
def doc_terms(index, fields=None):
    """文書番号 → その文書の本文 fields に出る語の集合。転置インデックスの逆向き。初回に作って索引に覚えておく"""
    fields = tuple(fields or PRF_FIELDS)
    key = "_doc_terms_" + "_".join(fields)
    if key not in index:
        index[key] = [set(t for f, _, _, terms in sents if f in fields for t in terms) for sents in index["sentences"]]
    return index[key]


def surface(index, term):
    return index["surface"].get(term, term)


# ---------- 1語ぶんの PRF ----------
def exclude_reason(index, term, seen, n_docs=None, parents=()):
    """候補語を使わない理由（使えるなら None）
    n_docs：上位文書のうちその語を含む数、parents：親の語（この語を広げるときの検索語）"""
    if term in seen:
        return "すでに出た語"
    # 集合をそのまま回すと、見る順番が Python の起動ごとに変わり、2つ以上に当てはまる語で理由の文が揺れる。
    # 並べ替えた順で見て、表示まで毎回同じにする（除外するかどうかは順番によらない）
    seen = sorted(seen)
    if n_docs is not None and index["df"][term] <= n_docs:
        return "上位の会社にしか出ない（新しい会社に届かない）"
    for w in seen:
        if len(w) < 2:
            continue
        if term in w:
            return f"すでに出た語「{surface(index, w)}」に含まれる"
        if w in term:
            if w not in parents:
                return f"すでに出た語「{surface(index, w)}」を含む"
            if term.startswith(w) and term[len(w):] in GENERIC_SUFFIXES:
                return f"親の語「{surface(index, w)}」に一般語「{term[len(w):]}」が付いただけ"
            # 親の語を含む語（例：ゲーム → モバイルゲーム）は許す
    over = next((w for w in seen if _overlap(w, term)), None)
    if over:
        return f"すでに出た語「{surface(index, over)}」と重なる切れ端"
    if term in EXPAND_STOPWORDS:
        return "ストップワード（連想用）"
    if term in PREFECTURES:
        return "地名（都道府県）"
    if term.startswith("うち"):
        return "表の見出し（「うち」で始まる）"
    acc = next((a for a in ACCOUNTING_PARTS if a in term), None)
    if acc:
        return f"会計の語（「{acc}」を含む）"
    if index["df"][term] / index["N"] > MAX_DF_RATIO:
        return f"一般的すぎる（df/N > {MAX_DF_RATIO}）"
    return None


def _overlap(a, b, min_len=2):
    """a の末尾と b の先頭（または b の末尾と a の先頭）が2文字以上重なるか
    「生活防衛」と「防衛意識」、「ブロックチェーン」と「チェーン技術」のような、長い複合語の切れ端どうし"""
    for x, y in ((a, b), (b, a)):
        for n in range(min_len, min(len(x), len(y))):
            if x[-n:] == y[:n]:
                return True
    return False


def prf_step(index, query, seen, n_pick=TERMS_PER_WORD, prf_fields=None):
    """query（文字列 or 語のリスト）で検索し、次の単語の候補を作る
    戻り値：{"hits": BM25上位, "candidates": [{term, surface, n_docs, df, idf, score, excluded}], "picked": [...]}"""
    parents = set(bm25.query_terms(index, query))
    hits = bm25.search(index, query, top_k=K_DOCS)
    fields = tuple(prf_fields or PRF_FIELDS)
    dt = doc_terms(index, fields)
    count = {}
    for h in hits:
        terms = dt[h["doc"]]
        if PRF_MATCHING_SENTENCES:  # ほかの本文は、検索語を含む文の語だけを足す
            terms = terms | {t for f, _, _, st in index["sentences"][h["doc"]]
                             if f not in fields and parents.intersection(st) for t in st}
        for t in terms:
            count[t] = count.get(t, 0) + 1
    docs = index["docs"]
    parent_inds = {docs[h["doc"]]["industry"] for h in hits}

    def other_industry(t):
        """候補語を含む会社のうち、親の語の上位の会社に無い業種の会社の割合"""
        posting = index["postings"][t]
        return sum(docs[d]["industry"] not in parent_inds for d, _ in posting) / len(posting)

    cands = []
    for t, n in count.items():
        idf = bm25.idf(index, t)
        base = n / K_DOCS * idf
        c = {"term": t, "n_docs": n, "df": index["df"][t], "idf": round(idf, 3), "base": round(base, 4)}
        if SURPRISE:      # 意外さを点に入れるときだけ、全候補で割合を数える（重いので、ふだんは下で表示する分だけ）
            c["other_industry"] = round(other_industry(t), 3)
            c["score"] = round(base * (1 + SURPRISE * c["other_industry"]), 4)
        else:
            c["score"] = round(base, 4)
        cands.append(c)
    cands.sort(key=lambda c: (-c["score"], c["term"]))
    # 除外の判定は、点の高い順に「3語を採り終え、かつ表示する上位 N_CANDIDATES_SHOWN 語を見終える」まで。
    # それより下の候補は採用にも表示にも使わないので判定しない（1語あたり約3,000語 × すでに出た語との重なりの
    # 判定が、展開の時間のほとんどを占めていた。採用される語と表示は、全部を判定していたときと同じ）
    picked, taken = [], set(seen)
    for i, c in enumerate(cands):
        if len(picked) >= n_pick and i >= N_CANDIDATES_SHOWN:
            cands = cands[:i]
            break
        c["surface"] = surface(index, c["term"])
        if "other_industry" not in c:
            c["other_industry"] = round(other_industry(c["term"]), 3)
        c["excluded"] = exclude_reason(index, c["term"], seen, c["n_docs"], parents)
        if c["excluded"] is None and len(picked) < n_pick:
            c["excluded"] = exclude_reason(index, c["term"], taken, parents=parents)  # 同じ周で先に選んだ語とも重ならないように
            if c["excluded"] is None:
                picked.append(c)
                taken.add(c["term"])
    return {"hits": hits, "candidates": cands, "picked": picked}


# ---------- ほかの連想の方法（手順 1〜2 の差しかえ。search/assoc.py） ----------
def _pick(index, cands, seen, parents, n_pick):
    """候補（よい順）に除外の理由をつけ、上位 n_pick 語を採用する（PRF と同じ規則）"""
    picked, taken = [], set(seen)
    for i, c in enumerate(cands):
        if len(picked) >= n_pick and i >= N_CANDIDATES_SHOWN:   # PRF と同じく、採用と表示に使う分だけ判定する
            del cands[i:]
            break
        c["surface"] = surface(index, c["term"])
        c["excluded"] = exclude_reason(index, c["term"], seen, parents=parents)
        if c["excluded"] is None and len(picked) < n_pick:
            c["excluded"] = exclude_reason(index, c["term"], taken, parents=parents)
            if c["excluded"] is None:
                picked.append(c)
                taken.add(c["term"])
    return picked


def pmi_step(index, query, seen, n_pick=TERMS_PER_WORD):
    from search import assoc
    cands, n_sent = assoc.pmi_candidates(index, query)
    for c in cands:
        c["score"] = round(c["pmi"], 3)
        c["pmi"] = round(c["pmi"], 3)
    return {"candidates": cands, "picked": _pick(index, cands, seen, set(query), n_pick), "n_sent": n_sent}


def emb_step(index, query, seen, n_pick=TERMS_PER_WORD):
    from search import assoc
    cands = assoc.emb_candidates(index, query)
    for c in cands:
        c["cos"] = round(c["cos"], 3)
        c["score"] = c["cos"]
    return {"candidates": cands, "picked": _pick(index, cands, seen, set(query), n_pick)}


def llm_step(index, query, seen, proposals, n_pick=TERMS_PER_WORD):
    """proposals：LLM が挙げた語（連想の強い順）。有報の語にならない語は使わない"""
    from search import assoc
    cands, used = [], set()
    for k, w in enumerate(proposals or []):
        t = assoc.to_index_term(index, w)
        c = {"proposed": w, "rank": k + 1, "score": k + 1}
        if t is None:
            c.update(term=w, surface=w, excluded="有報に出てこない語")
        elif t in used:
            c.update(term=t, surface=surface(index, t), excluded="同じ語の言いかえ")
        else:
            used.add(t)
            c["term"] = t
        cands.append(c)
    ok = [c for c in cands if "excluded" not in c]
    picked = _pick(index, ok, seen, set(query), n_pick)
    return {"candidates": cands, "picked": picked}


STEP_FIELDS = {"prf": ("n_docs", "idf"), "pmi": ("pmi", "co", "sent_df"), "emb": ("cos",), "llm": ("proposed", "rank")}


def _brief(method, step):
    """「検索のなかみ」に出す候補の一覧（方法ごとの点数つき）"""
    from search.assoc import N_SHOWN
    keys = STEP_FIELDS.get(method, ())
    out = []
    for c in step["candidates"]:
        if len(out) >= N_SHOWN and c not in step["picked"]:
            continue
        out.append({"surface": c.get("surface") or c["term"], "score": c.get("score"),
                    "picked": c in step["picked"], "excluded": c.get("excluded"),
                    **{k: c[k] for k in keys if k in c}})
        if len(out) >= N_SHOWN + TERMS_PER_WORD:
            break
    return out


# ---------- 3周の展開 ----------
def expand(index, words, rounds=ROUNDS, trace=False, prf_fields=None, method="prf", rescue=False, llm="env"):
    """words：入力の単語（泡）。method：prf / pmi / emb / llm / none。rescue：有報に出てこない泡を、埋め込みで近い語に置きかえる
    戻り値：
      nodes:  [{id, word, term, parent, round, weight, score}]（round 0 が入力）
      rounds: [[node id, ...], ...]
      steps:  {親の node id: 候補の一覧（方法ごとの点数と除外の理由）}
      traces: {node id: その語から広げたときの中間結果}（trace=True のとき。PRF のみ）"""
    nodes, traces, steps = [], {}, {}
    seen = set()
    frontier = []
    note = None
    # 泡は五十音順（読み）に並べ替えてから広げる。泡どうしで語を取り合う（seen）ので、
    # 並べ替えないと浮かべた順番で結果が変わる。返す rounds[0] は浮かべた順に戻す（画面の泡の並び）
    for w in sorted(words, key=lambda x: (reading(x), x)):
        terms = tokenize(w, index.get("compound", False))
        node = {"id": len(nodes), "word": w, "term": w, "query": terms, "parent": None, "round": 0,
                "weight": ROUND_WEIGHTS[0], "score": None}
        if rescue and not any(index["df"].get(t) for t in terms):
            from search import assoc
            r = assoc.rescue(index, w)
            if r["candidates"] and r["candidates"][0]["cos"] >= assoc.RESCUE_MIN_COS:
                best = r["candidates"][0]
                node["query"] = [best["term"]]
                node["rescued"] = {"term": best["term"], "surface": best["surface"], "cos": best["cos"]}
                terms = [best["term"]]
        seen.update(terms)
        nodes.append(node)
        frontier.append(node)
    order = {w: k for k, w in enumerate(words)}
    by_round = [[n["id"] for n in sorted(frontier, key=lambda n: order[n["word"]])]]
    if method == "none":
        rounds = 0

    for r in range(1, rounds + 1):
        nxt = []
        parents = _interleave(nodes, frontier)
        proposals = None
        if method == "llm" and parents:
            from search import assoc
            proposals = assoc.llm_propose([p["word"] for p in parents], llm=llm)
            if proposals is None:
                note = "LLM を使えないので、連想なしで検索しました"
                break
        for parent in parents:
            if len(nxt) >= MAX_WORDS_PER_ROUND:
                break
            if method == "prf":
                step = prf_step(index, parent["query"], seen, prf_fields=prf_fields)
            elif method == "pmi":
                step = pmi_step(index, parent["query"], seen)
            elif method == "emb":
                step = emb_step(index, parent["query"], seen)
            elif method == "llm":
                step = llm_step(index, parent["query"], seen, proposals.get(parent["word"]))
            else:
                raise ValueError(f"連想の方法が不明です：{method}")
            if trace and method == "prf":
                traces[parent["id"]] = _trace(index, parent, step)
            steps[parent["id"]] = _brief(method, step)
            for c in step["picked"]:
                if len(nxt) >= MAX_WORDS_PER_ROUND:
                    break
                seen.add(c["term"])
                node = {"id": len(nodes), "word": c["surface"], "term": c["term"], "query": [c["term"]],
                        "parent": parent["id"], "round": r, "weight": ROUND_WEIGHTS[r], "score": c["score"]}
                nodes.append(node)
                nxt.append(node)
        by_round.append([n["id"] for n in nxt])
        frontier = nxt
    return {"nodes": nodes, "rounds": by_round, "traces": traces, "steps": steps, "method": method, "note": note}


def _root(nodes, node):
    while node["parent"] is not None:
        node = nodes[node["parent"]]
    return node["id"]


def _interleave(nodes, frontier):
    """入力ごとに順番に並べ直す（入力A の1語目, 入力B の1語目, …）。1周の上限を入力のあいだで公平に分けるため"""
    groups = {}
    for n in frontier:
        groups.setdefault(_root(nodes, n), []).append(n)
    out, i = [], 0
    while len(out) < len(frontier):
        for g in groups.values():
            if i < len(g):
                out.append(g[i])
        i += 1
    return out


def path_of(result, node_id):
    """入力 → … → この語 の単語の列"""
    nodes = result["nodes"]
    out = []
    while node_id is not None:
        out.append(nodes[node_id]["word"])
        node_id = nodes[node_id]["parent"]
    return out[::-1]


# ---------- 「検索のなかみ」用の中間結果 ----------
def _trace(index, node, step):
    docs = index["docs"]
    return {
        "query_terms": [{"term": t, "surface": surface(index, t), "df": index["df"].get(t, 0),
                         "idf": round(bm25.idf(index, t), 3)} for t in node["query"]],
        "bm25_top": [{"name": docs[h["doc"]]["name"], "industry": docs[h["doc"]]["industry"],
                      "score": round(h["score"], 3), "terms": {k: round(v, 3) for k, v in h["terms"].items()}}
                     for h in step["hits"]],
        "candidates": step["candidates"][:N_CANDIDATES_SHOWN],
        "picked": [c["term"] for c in step["picked"]],
    }


def explain_word(index, word, seen=(), n_postings=5):
    """1語について、検索の各段階を返す：分かち書き → df → ポスティングの先頭 → BM25上位 → 候補語（スコアと除外理由）"""
    compound = index.get("compound", False)
    toks = explain_tokens(word, compound)
    terms = list(dict.fromkeys(tokenize(word, compound)))
    docs = index["docs"]
    postings = {t: {"df": index["df"].get(t, 0), "idf": round(bm25.idf(index, t), 3),
                    "head": [{"doc": d, "name": docs[d]["name"], "tf": round(tf, 2)}
                             for d, tf in index["postings"].get(t, [])[:n_postings]]}
                for t in terms}
    step = prf_step(index, terms, set(seen) | set(terms))
    node = {"query": terms}
    return {"word": word, "tokens": toks, "terms": terms, "N": index["N"], "avgdl": round(index["avgdl"], 1),
            "postings": postings, "params": {"k1": bm25.K1, "b": bm25.B, "K_DOCS": K_DOCS,
                                             "MAX_DF_RATIO": MAX_DF_RATIO, "TERMS_PER_WORD": TERMS_PER_WORD},
            **_trace(index, node, step)}


# ---------- 木の表示 ----------
def tree_lines(result):
    nodes = result["nodes"]
    children = {}
    for n in nodes:
        children.setdefault(n["parent"], []).append(n)
    lines = []

    def walk(n, prefix, last):
        mark = "" if n["round"] == 0 else ("└─ " if last else "├─ ")
        extra = "" if n["score"] is None else f"（{n['score']:.2f}）"
        lines.append(f"{prefix}{mark}{n['word']}{extra}")
        kids = children.get(n["id"], [])
        for i, c in enumerate(kids):
            walk(c, prefix + ("" if n["round"] == 0 else ("   " if last else "│  ")), i == len(kids) - 1)

    for root in children.get(None, []):
        walk(root, "", True)
    return lines


def main():
    from search.index import load
    sys.stdout.reconfigure(encoding="utf-8")
    index = load("data/index.pkl")
    words = sys.argv[1:] or ["コンビニ", "スマホゲーム", "旅行"]
    res = expand(index, words)
    print("\n".join(tree_lines(res)))
    print("周ごとの語数：", [len(r) for r in res["rounds"]])


if __name__ == "__main__":
    main()
