"""
連想の方法をくらべる（docs/design.md 1-4b）：連想なし／PRF／共起（PMI）／埋め込みの類似度／LLM連想

  デモの3セットそれぞれについて：
    ・まとめ：連想した語の数、根拠率、意外度、業界の数、かかった時間
    ・上位10社を方法ごとに横に並べた表
    ・評価用の表（会社・道筋・根拠の文と、「つながっている／いない」を書きこむ空欄）
    ・連想の木
  あわせて、0社の救済（有報に出てこない泡を、埋め込みで近い有報の語に置きかえる）を「早起き」「机」「二度寝」で試す

  指標
    根拠率：親の語 → 子の語 のつながりのうち、有報のどこかの同じ文に両方が出てくるものの割合
    意外度：上位10社のうち、同じ泡を「連想なし」で検索したときの上位30社に入っていない会社の割合
           （連想したからこそ届いた会社。連想なしは定義により 0%）
    業界の数：灯り（上位30社）の業種の数

  python -m eval.expand_methods          # → eval/expand_methods.md（LLM連想は data/llm_cache.json を使い、なければ聞く）
"""
import json
import sys
import time
import unicodedata
from pathlib import Path

from search import assoc
from search.aggregate import add_evidence, aggregate
from search.expand import expand, tree_lines
from search.index import load

sys.stdout.reconfigure(encoding="utf-8")

SETS_PATH = Path("web/demo_sets.json")
OUT = Path("eval/expand_methods.md")
METHODS = ["none", "prf", "pmi", "emb", "llm"]
N_TOP = 10
RESCUE_WORDS = ["早起き", "机", "二度寝"]


def short(name):
    return unicodedata.normalize("NFKC", name).replace("株式会社", "").replace("ホールディングス", "HD").strip()


def pct(x):
    return "―" if x is None else f"{x * 100:.0f}%"


def run(index, words, method, rescue=False):
    t = time.time()
    e = expand(index, words, method=method, rescue=rescue)
    sec = time.time() - t
    r = aggregate(index, words, expansion=e, top_n=None)
    add_evidence(index, r, N_TOP)
    return e, r, sec


def main():
    index = load("data/index.pkl")
    assoc.get(index)
    sets = [s for s in json.loads(SETS_PATH.read_text(encoding="utf-8"))["sets"] if s.get("key")]
    sets.sort(key=lambda s: s["key"])
    names = assoc.METHOD_NAMES
    L = ["# 連想の方法のくらべ", "",
         "`python -m eval.expand_methods` で作成。デモの3セット（数字キー 1〜3）を、5つの方法で広げて集計した。"
         "どの方法も、除外の規則（すでに出た語・一般的すぎる語・会計の語など）、1語から3語・3周・1周45語まで・周の重みは同じ。"
         "ちがうのは「次の言葉の候補をどう選び、どう順位をつけるか」だけ。", "",
         "| 方法 | 次の言葉の選び方 | 点数 |", "|---|---|---|",
         "| 連想なし | 広げない（入力の泡だけで検索） | ― |",
         "| PRF | 親の語で BM25 検索した上位10社の本文に共通して出る語 | 上位10社のうち含む社数/10 × IDF |",
         f"| 共起（PMI） | 親の語と同じ文に出る語（{assoc.PMI_MIN_CO}文以上で共起） | PMI = log( c(q,t)·N文 / (\\|S_q\\|·c(t)) ) |",
         f"| 埋め込みの類似度 | 親の語と似た文脈で使われる語（同じ文の前後{assoc.WINDOW}語を文脈にした PPMI ベクトル、語ごとに上位{assoc.EMB_TOP_CONTEXTS}文脈） | コサイン類似度 |",
         f"| LLM連想 | LLM（.env の OPENAI_MODEL）が挙げた{assoc.LLM_N_PROPOSE}語のうち、有報に出てくる語 | LLM が挙げた順 |", "",
         "**指標**　根拠率：親の語 → 子の語のつながりのうち、有報のどこかの同じ文に両方が出るものの割合。"
         f"意外度：上位{assoc.SURPRISE_TOP}社のうち、「連想なし」の上位{assoc.SURPRISE_BASE}社にない会社の割合（連想したから届いた会社）。"
         f"業界の数：灯り（上位{assoc.N_LANTERNS}社）の業種の数。", ""]
    summary = ["## まとめ", "", "| セット | 方法 | 連想した語 | 根拠率 | 意外度 | 業界の数 | 時間 |", "|---|---|---|---|---|---|---|"]
    body = []
    for s in sets:
        words = s["words"]
        runs = {}
        for m in METHODS:
            runs[m] = run(index, words, m)
            print(f"{s['id']} / {m}: {runs[m][2]:.1f}s", flush=True)
        base = runs["none"][1]
        title = f"key {s['key']}：{'・'.join(words)}"
        body += [f"## {title}", ""]
        # 上位10社を横に並べる
        body += ["### 上位10社", "", "| 順位 | " + " | ".join(names[m] for m in METHODS) + " |",
                 "|---|" + "---|" * len(METHODS)]
        for k in range(N_TOP):
            cells = []
            for m in METHODS:
                cs = runs[m][1]["companies"]
                if k < len(cs):
                    c = cs[k]
                    cells.append(f"{short(c['name'])}<br><small>{' → '.join(c['path'])}</small>")
                else:
                    cells.append("")
            body.append(f"| {k + 1} | " + " | ".join(cells) + " |")
        body.append("")
        for m in METHODS:
            e, r, sec = runs[m]
            mt = assoc.metrics(index, e, r, base)
            g = mt["grounding"]
            summary.append(f"| {title} | {names[m]} | {mt['n_words']} | {pct(g['rate'])}（{g['n_grounded']}/{g['n_edges']}） "
                           f"| {pct(mt['surprise']['rate'])}（{mt['surprise']['n_new']}/{mt['surprise']['n_top']}） "
                           f"| {mt['n_industries']}（{mt['n_lanterns']}社中） | {sec:.1f}s |")
        # 評価用の表
        body += ["### 評価用の表（「つながっている／いない」を書きこむ）", "",
                 "つながっている＝道筋と根拠の文を読んで、入力の泡とその会社のつながりに納得できる。", ""]
        for m in METHODS:
            e, r, _ = runs[m]
            if e.get("note"):
                body.append(f"> {e['note']}")
            body += [f"#### {names[m]}", "", "| 順位 | 会社 | 業種 | 道筋 | 根拠の文 | つながっている／いない |", "|---|---|---|---|---|---|"]
            for k, c in enumerate(r["companies"][:N_TOP]):
                ev = (c.get("evidence") or {}).get("snippet", "").replace("|", "｜").replace("\n", " ")
                body.append(f"| {k + 1} | {short(c['name'])} | {c['industry']} | {' → '.join(c['path'])} | {ev} |  |")
            body.append("")
        # 木
        body += ["### 連想の木", ""]
        for m in METHODS[1:]:
            e = runs[m][0]
            body += [f"<details><summary>{names[m]}（{sum(len(x) for x in e['rounds'][1:])}語）</summary>", "", "```",
                     *tree_lines(e), "```", "", "</details>", ""]

    # 0社の救済
    rs = ["## 0社の救済：有報に出てこない泡を、埋め込みで近い語に置きかえる", "",
          "有報に出てこない語にはベクトルがない。そこで fastText の考え方で、泡の部分文字列（2〜3文字と、漢字1文字）を"
          "含む有報の語のベクトルを平均して泡のベクトルを作り、部分文字列を共有する有報の語のうちコサイン類似度がいちばん高い語に置きかえる。"
          f"ただし類似度が {assoc.RESCUE_MIN_COS} 未満なら置きかえない（取りちがえを防ぐ）。どの泡も1つだけで、連想は PRF。", "",
          "| 泡 | 索引の語 | 部分文字列（それを含む有報の語の数） | 近い語の候補（コサイン類似度） | 救済なし | 救済あり：置きかえた語 → 社数・上位5社 |",
          "|---|---|---|---|---|---|"]
    from search.tokenizer import tokenize
    for w in RESCUE_WORDS:
        terms = tokenize(w, index.get("compound", False))
        info = assoc.rescue(index, w)
        _, r0, _ = run(index, [w], "prf")
        e1, r1, _ = run(index, [w], "prf", rescue=True)
        node = e1["nodes"][0]
        keep = assoc.RESCUE_MIN_COS
        assoc.RESCUE_MIN_COS = 0.0          # しきい値がなかったらどうなるか（参考）
        e2, r2, _ = run(index, [w], "prf", rescue=True)
        assoc.RESCUE_MIN_COS = keep
        grams = "、".join(f"{g}（{n}）" for g, n in info["ngrams"].items())
        cands = "、".join(f"{c['surface']}（{c['cos']}）" for c in info["candidates"]) or "（なし）"
        if node.get("rescued"):
            top = "<br>".join(f"{k + 1}. {short(c['name'])}（{' → '.join(c['path'])}）" for k, c in enumerate(r1["companies"][:5]))
            after = f"**{node['rescued']['surface']}** → {r1['n_hit']}社<br>{top}"
        elif e2["nodes"][0].get("rescued"):
            n2 = e2["nodes"][0]
            top = "<br>".join(f"{k + 1}. {short(c['name'])}（{' → '.join(c['path'])}）" for k, c in enumerate(r2["companies"][:5]))
            after = (f"置きかえない（いちばん近い「{n2['rescued']['surface']}」でも {n2['rescued']['cos']} ＜ {keep}）→ 0社のまま"
                     f"<br>参考：しきい値なしで置きかえると {r2['n_hit']}社<br>{top}")
        else:
            after = "置きかえる語が見つからない（部分文字列を含む有報の語がない）→ 0社のまま"
        rs.append(f"| {w} | {'・'.join(terms) or '（なし：索引に残る語がない）'}（df {[index['df'].get(t, 0) for t in terms]}） "
                  f"| {grams} | {cands} | {r0['n_hit']}社 | {after} |")
        print(f"救済 {w}: {node.get('rescued')}", flush=True)
    rs.append("")
    OUT.write_text("\n".join(L + summary + [""] + rs + body) + "\n", encoding="utf-8")
    print("保存しました:", OUT)


if __name__ == "__main__":
    main()
