"""
FastAPI（docs/design.md 2）。web/ を / で静的配信する

  .venv\\Scripts\\activate
  uvicorn api:app --reload        # http://127.0.0.1:8000 （API の一覧は http://127.0.0.1:8000/docs）

  POST /api/expand                 {words, method} → 周ごとの単語（親・重みつき）と、親ごとの候補（方法ごとの点数）
                                   method：prf（既定）/ pmi / emb / llm / none（search/assoc.py）
  GET  /api/explain?term=          「検索のなかみ」：分かち書き、df、ポスティングの先頭、BM25上位、候補語（スコアと除外理由）
  POST /api/result                 {words, method} → 企業一覧と業種ランキングの両方（モードの指定なし）と、根拠率・意外度・業界の数
  GET  /api/company/{sec_code}?path=おにぎり,パン   企業詳細と、RAG の説明（ひとこと・店や商品・2文・気をつけていること。キャッシュがなければ生成）
"""
import json
import statistics
import threading
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from search import assoc, bm25
from search.aggregate import SUPPORT_TOP_K, add_evidence, aggregate, industry_baseline
from search.expand import explain_word, expand
from search.explain_llm import explain, explain_benefit
from search.index import load

# ---- 設定 ----
INDEX_PATH = Path("data/index.pkl")
COMPANIES_PATH = Path("data/companies.jsonl")
MAX_WORDS = 5            # 泡の数の上限
RESULT_TOP = 60          # /api/result で返す企業の数（灯りの数）
EVIDENCE_TOP = 60        # そのうち根拠の文を付ける数
TEXT_LIMIT = 1200        # 企業詳細で返す本文の長さ
N_NEIGHBORS = 5          # となりの灯り
N_IND_DETAIL = 5         # 「業界で見る」で色を付ける上位の業界の数。その業界の上位の会社も返す（一覧から押せるように）

app = FastAPI(title="kabumap API")
INDEX = load(INDEX_PATH)
COMPANIES = {}
for line in COMPANIES_PATH.open(encoding="utf-8"):
    if line.strip():
        c = json.loads(line)
        COMPANIES[c["sec_code"]] = c
DOC_BY_SEC = {d["sec_code"]: i for i, d in enumerate(INDEX["docs"])}
industry_baseline(INDEX)   # 業種スコアの「ふだんの点」（なければここで作って data/industry_baseline.json に保存）
assoc.get(INDEX)          # 連想の方法をくらべる準備（文の転置索引と埋め込み。data/assoc.pkl がなければ作る）


def _industry_work():
    """業種ごとの平均年収・平均勤続年数の中央値（提出会社単体の値。対象の会社のうち値がある会社で）"""
    by = {}
    for c in COMPANIES.values():
        by.setdefault(c.get("industry", ""), []).append(c)
    out = {}
    for ind, cs in by.items():
        sal = [c["avg_salary_yen"] for c in cs if c.get("avg_salary_yen")]
        ten = [c["avg_tenure_years"] for c in cs if c.get("avg_tenure_years") is not None]
        out[ind] = {"n_companies": len(cs), "n_salary": len(sal), "n_tenure": len(ten),
                    "median_salary_yen": statistics.median(sal) if sal else None,
                    "median_tenure_years": statistics.median(ten) if ten else None}
    return out


IND_WORK = _industry_work()


DEFAULT_METHOD = "prf"   # 連想の方法の既定（「検索のなかみ」パネルで切りかえられる）


class WordsIn(BaseModel):
    words: list[str] = Field(..., min_length=1, max_length=MAX_WORDS, examples=[["コンビニ", "旅行"]])
    method: str = Field(DEFAULT_METHOD, description="連想の方法：prf / pmi / emb / llm / none")
    rescue: bool = Field(False, description="有報に出てこない泡を、埋め込みで近い有報の語に置きかえる（試し）")


def _method(m):
    if m not in assoc.METHODS:
        raise HTTPException(422, f"method は {', '.join(assoc.METHODS)} のどれかです")
    return m


def _clean_words(words):
    ws = [w.strip() for w in words if w and w.strip()]
    if not ws:
        raise HTTPException(422, "words が空です")
    return tuple(dict.fromkeys(ws))[:MAX_WORDS]


@lru_cache(maxsize=128)
def _expansion_cached(words, method, rescue):
    return expand(INDEX, list(words), method=method, rescue=rescue)


_EXP_LOCKS = defaultdict(threading.Lock)


def _expansion(words, method=DEFAULT_METHOD, rescue=False):
    # /api/expand と /api/result は同時に来るので、同じ入力の展開（LLM連想なら LLM への問い合わせ）を2回しないように鍵をかける
    with _EXP_LOCKS[(words, method, rescue)]:
        return _expansion_cached(words, method, rescue)


@lru_cache(maxsize=64)
def _base_result(words, rescue=False):
    """「連想なし」の集計（意外度の基準）"""
    return aggregate(INDEX, list(words), expansion=_expansion(words, "none", rescue), top_n=None)


def _warm_demo_sets():
    """デモのセット（数字キー1〜3）の展開と集計を、起動直後に裏で計算しておく。
    PRF の展開は初回に数秒かかり、短くした輪のアニメーション（約6.7秒）より遅れることがあるため"""
    try:
        sets = json.loads(Path("web/demo_sets.json").read_text(encoding="utf-8"))["sets"]
        for st in sets:
            if st.get("key"):
                words = _clean_words(st["words"])
                _base_result(words)
                aggregate(INDEX, list(words), expansion=_expansion(words), top_n=None)
    except Exception as e:   # 温めに失敗しても API は動かす
        print(f"[api] デモのセットの事前計算に失敗：{e}")


threading.Thread(target=_warm_demo_sets, daemon=True).start()


def _node_out(n):
    out = {k: n[k] for k in ("id", "word", "term", "parent", "round", "weight", "score")}
    if n.get("rescued"):
        out["rescued"] = n["rescued"]
    return out


def _latest_sales(c):
    s = (c.get("series") or {}).get("net_sales") or []
    latest = next((v for v in reversed(s) if v is not None), None)
    return {"value_oku_yen": round(latest / 1e8) if latest is not None else None,
            "label": (c.get("series_label") or {}).get("net_sales"), "period_end": c.get("period_end")}


@app.post("/api/expand")
def api_expand(body: WordsIn):
    words = _clean_words(body.words)
    method = _method(body.method)
    res = _expansion(words, method, body.rescue)
    return {"words": list(words), "method": method, "method_name": assoc.METHOD_NAMES[method], "note": res["note"],
            "rounds": [[_node_out(res["nodes"][i]) for i in r] for r in res["rounds"]],
            "steps": {str(k): v for k, v in res["steps"].items()}}


@app.get("/api/explain")
def api_explain(term: str = Query(..., min_length=1)):
    return explain_word(INDEX, term.strip())


@app.post("/api/result")
def api_result(body: WordsIn):
    words = _clean_words(body.words)
    method = _method(body.method)
    expansion = _expansion(words, method, body.rescue)
    res = aggregate(INDEX, list(words), expansion=expansion, top_n=None)
    metrics = assoc.metrics(INDEX, expansion, res, _base_result(words, body.rescue))
    # 上位 RESULT_TOP 社に、色を付ける上位の業界の「上位の会社」（業種スコアに使った会社）を足す
    picked = res["companies"][:RESULT_TOP]
    have = {c["sec_code"] for c in picked}
    want = {s for ind in res["industries"][:N_IND_DETAIL] for s in ind["top_secs"]}
    picked += [c for c in res["companies"][RESULT_TOP:] if c["sec_code"] in want and c["sec_code"] not in have]
    res["companies"] = picked
    add_evidence(INDEX, res, len(picked))
    companies = []
    for c in res["companies"]:
        companies.append({
            **{k: c[k] for k in ("sec_code", "name", "industry", "score", "best_node", "path", "top_words", "by_input", "support")},
            "evidence": c.get("evidence"),
            "net_sales": _latest_sales(COMPANIES.get(c["sec_code"], {})),
            "has_benefit": bool(COMPANIES.get(c["sec_code"], {}).get("has_benefit")),
        })
    return {"words": list(words), "method": method, "method_name": assoc.METHOD_NAMES[method], "metrics": metrics,
            "n_support": res["n_support"], "n_hit": res["n_hit"],
            "support_rule": f"どれかの単語で BM25 の上位{SUPPORT_TOP_K}社に入った会社",
            "companies": companies,
            "industries": [{**ind, "work": IND_WORK.get(ind["industry"])} for ind in res["industries"]],
            "work_note": "平均年収・平均勤続年数は、その業種の対象企業（提出会社単体）の中央値"}


@app.get("/api/company/{sec_code}")
def api_company(sec_code: str, path: str = ""):
    c = COMPANIES.get(sec_code)
    doc = DOC_BY_SEC.get(sec_code)
    if c is None or doc is None:
        raise HTTPException(404, f"証券コード {sec_code} の会社はありません")
    path_words = [w for w in path.replace("、", ",").split(",") if w.strip()]
    ex = explain(INDEX, doc, path_words)
    sec = c.get("sections") or {}

    # となりの灯り：道筋の最後の単語で検索して、自分以外の上位。道筋がなければ同じ業種
    if path_words:
        hits = bm25.search(INDEX, path_words[-1], top_k=N_NEIGHBORS + 1)
        near = [INDEX["docs"][h["doc"]] for h in hits if h["doc"] != doc][:N_NEIGHBORS]
    else:
        near = [d for d in INDEX["docs"] if d["industry"] == c["industry"] and d["sec_code"] != sec_code][:N_NEIGHBORS]

    return {
        "sec_code": sec_code, "name": c["name"], "industry": c["industry"],
        "period_end": c.get("period_end"), "doc_id": c.get("doc_id"), "edinet_code": c.get("edinet_code"),
        "path": path_words,
        "explanation": {k: ex.get(k) for k in ("status", "oneline", "brands", "explanation", "risks", "sentences",
                                               "candidates", "model", "created_at", "problem", "cached")},
        "business": sec.get("business", "")[:TEXT_LIMIT],
        "risks": sec.get("risks", "")[:TEXT_LIMIT],
        "series": c.get("series"), "series_label": c.get("series_label"),
        "work": {k: c.get(k) for k in ("avg_salary_yen", "avg_tenure_years", "avg_age", "employees_single")},
        "work_note": "平均年収・平均勤続年数・平均年齢・従業員数は提出会社（単体）の値",
        "neighbors": [{k: d[k] for k in ("sec_code", "name", "industry")} for d in near],
        "shareholder": _shareholder(c),
    }


def _shareholder(c):
    """「株主になると」：株主優待のひとこと（RAG）と、1株あたり配当の5年分"""
    b = explain_benefit(c)
    return {
        "has_benefit": c.get("has_benefit"),   # True／False（「該当事項はありません」など）／None（欄が見つからない）
        "benefit": None if b is None else {k: b.get(k) for k in ("status", "summary", "sentences", "model",
                                                                  "created_at", "problem", "cached")},
        "dividend_per_share": c.get("dividend_per_share"),   # 円、古い→新しい。None は「－」（無配・記載なし）
        "dividend_label": "1株あたり配当額（提出会社）",
        "note": "有価証券報告書の提出時点の情報です",
    }


# web/ を / で配信する（API のあとに置く）
app.mount("/", StaticFiles(directory="web", html=True), name="web")
