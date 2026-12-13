"""
企業カードと「潜る画面」の説明を、検索で引いた有報の文だけを根拠に LLM が言い換える（RAG）

  1. 検索（Retrieval）：LLM に渡す材料の文を、プログラムで選ぶ
       - 道筋の単語を含む上位の文（BM25 で上位 3 文）
       - 「事業の内容」の冒頭の概要の文（定型文を飛ばして 3 文）
       - 「」付きの文（ブランド名の候補が多い順に 3 文。「ブランド：A、B、C」の並びも候補にする）
       - 「事業等のリスク」の見出しの文（(1)… で始まる文を 6 文）
     ブランド名の候補は、材料の文の「」の中身をプログラムで抜き出す
  2. 生成（Generation）：1回の呼び出しで JSON を返させる
       ひとこと（30字以内）、知っている店・商品名（候補から最大4つ）、2文の説明、気をつけていること（2〜3個の短い言葉）
  3. 検証：根拠の番号、数字が根拠の文にそのまま出てくるか、文字数、ブランド名が候補にあるか、
           投資の推奨・道筋の言い回しがないか、をプログラムで確かめる。だめなら理由を伝えて1回作り直し、
           それでもだめなら LLM の文は捨てて、元の文と見出しをそのまま返す
  4. キャッシュ：data/llm_cache.json に、使ったモデルIDと日時といっしょに保存する（同じ入力なら同じ結果）
     画面が裏で同時に何社も頼むので、キャッシュの読み書きと同じ会社の生成は鍵をかけて1つずつにする

LLM は差し替えられる：.model と .chat(system, user) -> str を持つオブジェクトなら何でもよい。
既定は OpenAI 互換の API（.env の OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL）。
OpenRouter を使うときは OPENAI_BASE_URL=https://openrouter.ai/api/v1。
キーがないとき・失敗したときは、材料の文をそのまま返す（LLM なしでも動く）。

  python -m search.explain_llm                 # 試しの会社を生成して eval/explain_samples.md に保存
"""
import hashlib
import json
import os
import re
import sys
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import requests

from search import bm25
from search.index import table_reasons
from search.tokenizer import split_sentences

# ---- 設定 ----
N_PATH = 3                # 道筋の単語を含む上位の文
N_OVERVIEW = 3            # 「事業の内容」の冒頭の概要の文
N_BRAND_SENT = 3          # 「」付きの文
N_RISK = 6                # 「事業等のリスク」の見出しの文
RISK_TEXT_LEN = 140       # リスクの文は長いので頭だけ渡す
MAX_BRANDS = 4            # 知っている店・商品名の数
ONELINE_MAX = 30          # ひとことの文字数
SENTENCE_MAX = 55         # 説明の1文の文字数（潜る画面の泡に収まるように）
RISK_WORD_MAX = 14        # 気をつけていることの1語の文字数
RISK_COUNT = (2, 3)       # 気をつけていることの数
FALLBACK_SENTENCES = 2    # LLM を使えないときに、そのまま返す文の数
OUTPUT_SENTENCES = 2      # 説明文は2文の型（1文目：何をしている会社か、2文目：道筋の言葉とのつながり）
TEMPERATURE = 0           # 受け付けないモデルなら自動で外して送り直す
MAX_TOKENS = 3000         # 推論するモデルは考える分もここに含まれるので多めに
TIMEOUT = 120
CACHE_PATH = Path("data/llm_cache.json")
COMPANIES_PATH = Path("data/companies.jsonl")
PROMPT_VERSION = 4        # プロンプトを変えたら上げる（古い版のキャッシュは作り直して上書きする）
FIELD_NAMES = {"business": "事業の内容", "policy": "経営方針", "sales": "経営成績の分析", "risks": "事業等のリスク"}
KIND_NAMES = {"path": "道筋の単語を含む文", "overview": "事業の概要", "brand": "店・商品の名前が出てくる文", "risk": "事業等のリスク"}
# 「事業の内容」の先頭で補うときに飛ばす定型文
BOILERPLATE = ["次のとおりであります", "次のとおりです", "インサイダー取引規制", "事業系統図", "特定上場会社等",
               "概要図", "位置付け", "報告セグメントと同一", "セグメント情報", "記載を省略", "区分を変更", "主要会社名", "系統図", "以下のとおり", "名称変更"]
# リスクの見出しのうち、リスクそのものではなく管理の仕組みを書いた見出し
RISK_GOVERNANCE = ["管理体制", "委員会", "定義", "評価", "体制", "活動", "方針", "プロセス", "マネジメント"]
# リスクの節の前置き（見出しの文が足りないときの補いから外す）
RISK_PREAMBLE = ["将来に関する事項", "投資者の判断", "投資家の判断", "網羅", "以下の", "主な事項", "限定されるもの"]
# ブランド名の候補にしない「」の中身（会社の方針・社内の仕組み・章の名前など）
NOT_BRAND = re.compile(r"(事業|委員会|憲章|規程|方針|戦略|計画|経営|実績|リスク|基準|収支|ビジョン|理念|体制|セグメント|"
                       r"等$|領域|部門|制度|プログラム|プロジェクト|宣言|目標|課題|指針|活動|グループ$|^当期$|^その他$)")
# 道筋そのものを説明する言い回し（出たら落として作り直す）
PATH_WORDS = ["道筋", "たどる", "たどっ", "たどり", "辿", "つながっています", "あなたから",
              "進んだ先", "から進ん", "広がった先", "行き着"]   # 「ラーメンから進んだ先の」「〜からたどる」など
MAX_RETRIES = 1           # 検証で落ちたとき、理由を伝えて作り直す回数
# 投資の推奨に当たる言い回し（説明文に出たら LLM の文を使わない）
INVEST_WORDS = ["買い時", "売り時", "購入をおすすめ", "購入をお勧め", "投資すべき", "投資をおすすめ", "買うべき",
                "売るべき", "株価が上が", "株価は上が", "おすすめの銘柄", "値上がりが期待"]

SYSTEM_PROMPT = f"""あなたは、就活を始めた大学生に上場企業を紹介する案内役です。聞いた人が「この会社、なんだろう」と興味を持てるように書きます。次のルールを必ず守ってください。
1. 使ってよい情報は、ユーザーが渡す「有価証券報告書の文」（番号つき）だけです。あなた自身の知識や推測は使わないでください。
2. 数字（金額・割合・年・件数など）は、渡した文に書かれているものだけを、書かれているとおりの表記で使ってください。計算・換算・四捨五入はしないでください。
3. 渡した文から「この会社がなにをしているか」が読み取れないときは、"insufficient" を true にしてください。
4. 株の売買をすすめる、株価や業績の今後を予想する、といった投資の推奨はしないでください。
5. "oneline"：この会社を{ONELINE_MAX}字以内でひとことで言う（例：「ファミレスを全国にチェーン展開する会社」）。専門用語は使わない。根拠の番号を "sources" に入れる。
6. "brands"：ユーザーが渡す「ブランド名の候補」の中から、一般の人が知っていそうな店・商品・サービスの名前を最大{MAX_BRANDS}つ、候補に書かれているとおりの表記で選ぶ。候補にない名前は絶対に出さない。会社の標語・社内の取り組み・事業の名前は選ばない。知っていそうなものがなければ空の配列。
7. "sentences"：説明をちょうど2文、それぞれ{SENTENCE_MAX}字以内で。
   - 1文目：この会社が何をしている会社か（主な事業）。
   - 2文目：道筋の言葉とこの会社がどうつながるか。道筋の言葉が、この会社のどの商品・事業・作業に当たるかを具体的に書く。1文目で使っていない根拠の文を少なくとも1つ使う。
   - 「道筋」「たどる」「つながっています」「〜から進んだ先」という言い回しは使わない。道筋の言葉を「AからB」「Aの次のB」のように並べてなぞらない。根拠の文に出てこない道筋の言葉は書かない。
8. "risks"：「事業等のリスク」の文から、この会社が気をつけていることを{RISK_COUNT[0]}〜{RISK_COUNT[1]}個、それぞれ{RISK_WORD_MAX}字以内の短い言葉で（例：「食品の安全」「原材料の値上がり」）。根拠はリスクの文の番号だけ。
9. 大学生にわかる、やさしい言葉にしてください。会社は「この会社」と呼んでかまいません。根拠の文に書かれていないことは書かないでください。
出力は次の形の JSON だけにしてください（前後に説明やコードブロックを付けないこと）。
{{"insufficient": false, "oneline": {{"text": "ひとこと", "sources": [1]}}, "brands": ["候補から選んだ名前"], "sentences": [{{"text": "何をしている会社か", "sources": [1, 3]}}, {{"text": "道筋の言葉とのつながり", "sources": [2]}}], "risks": [{{"text": "短い言葉", "sources": [9]}}]}}"""


# ---------- LLM（差し替えられる） ----------
def load_dotenv(path=".env"):
    """.env（KEY=値）を環境変数に読み込む。追加のライブラリは使わない
    OPENAI_ で始まる値は .env を優先する（Windows の環境変数に別のキーが入っていても、.env に書いたものを使う）"""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k.startswith("OPENAI_"):
                os.environ[k] = v
            else:
                os.environ.setdefault(k, v)


class OpenAICompatibleLLM:
    """OpenAI の Chat Completions 形式の API（OpenAI、OpenRouter など）"""

    def __init__(self, api_key, model, base_url="https://api.openai.com/v1"):
        self.api_key, self.model, self.base_url = api_key, model, base_url.rstrip("/")
        self.send_temperature = TEMPERATURE is not None

    def chat(self, system, user):
        body = {"model": self.model, "max_tokens": MAX_TOKENS,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if self.send_temperature:
            body["temperature"] = TEMPERATURE
        r = requests.post(f"{self.base_url}/chat/completions", json=body, timeout=TIMEOUT,
                          headers={"Authorization": f"Bearer {self.api_key}"})
        if r.status_code == 400 and self.send_temperature and "temperature" in r.text:
            self.send_temperature = False  # temperature を受け付けないモデル
            return self.chat(system, user)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"].get("content")
        if not content:
            raise ValueError("LLM の返答が空です")
        return content


def llm_from_env():
    """.env から既定の LLM を作る。キーがなければ None（LLM なしで動く）"""
    load_dotenv()
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        return None
    return OpenAICompatibleLLM(key, os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
                               os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))


# ---------- 1. 検索：材料の文を選ぶ ----------
_HEADER = re.compile(r"^[0-9０-９]*\s*【[^】]*】\s*")
_QUOTE = re.compile(r"「([^「」]{2,24})」")
_BRAND_LIST = re.compile(r"ブランド[：:]\s*([^。]+?)(?=\s|ブランドごと|その他|事業内容|$)")
_RISK_HEAD = re.compile(r"^\s*(?:[\(（]\s*[0-9０-９]{1,2}\s*[\)）]|[①-⑳])")
_RISKS = None
_RISKS_LOCK = threading.Lock()


def _boilerplate(text):
    """概要の文から外す、有報の定型文"""
    if re.fullmatch(r".{0,50}で構成されて(おります|います)。", text):      # 「…子会社107社で構成されております。」だけの文
        return True
    if len(re.findall(r"\(株\)|㈱|株式会社", text)) >= 3:                  # 子会社名の並び
        return True
    if re.match(r"^[（(]注", text):
        return True
    return any(p in text for p in BOILERPLATE) or len(text) < 20 or bool(table_reasons(text))


def _clean_candidate(name):
    n = unicodedata.normalize("NFKC", name).strip()
    if (not (2 <= len(n) <= 20) or NOT_BRAND.search(n) or re.search(r"\d+[\.．]|%|年度|目途", n)
            or re.fullmatch(r"[\d\s\W]+", n)):
        return None
    return n


def brand_candidates(text):
    """文の「」の中身と「ブランド：A、B、C」の並びから、ブランド名の候補を抜き出す"""
    found = [m for m in _QUOTE.findall(text)]
    for m in _BRAND_LIST.findall(text):
        found += [x for x in re.split(r"[、,，]", m)]
    out = []
    for f in found:
        f = re.sub(r"[（(][^）)]*[）)]$", "", f)          # 「魚屋路（ととやみち）」→「魚屋路」
        c = _clean_candidate(f)
        if c and c not in out:
            out.append(c)
    return out


def _risks_of(sec_code):
    """「事業等のリスク」の本文（索引には入れていないので companies.jsonl から読む）"""
    global _RISKS
    with _RISKS_LOCK:
        if _RISKS is None:
            _RISKS = {}
            if COMPANIES_PATH.exists():
                for line in COMPANIES_PATH.open(encoding="utf-8"):
                    if line.strip():
                        c = json.loads(line)
                        _RISKS[c["sec_code"]] = (c.get("sections") or {}).get("risks") or ""
    return _RISKS.get(sec_code, "")


def risk_sentences(risks_text, n=N_RISK):
    """リスクの節から、(1)… で始まる見出しの文を選ぶ。足りなければ「可能性があります」の文で補う"""
    sents = [_HEADER.sub("", s) for s in split_sentences(risks_text)]
    heads = [s for s in sents if _RISK_HEAD.match(s) and not any(g in s[:40] for g in RISK_GOVERNANCE)]
    if len(heads) < n:
        heads += [s for s in sents if s not in heads and "可能性" in s and not table_reasons(s)
                  and not any(p in s for p in RISK_PREAMBLE + RISK_GOVERNANCE)]
    return [s[:RISK_TEXT_LEN] for s in heads[:n]]


def retrieve(index, doc, path_words):
    """LLM に渡す材料の文を選ぶ。戻り値：([{no, kind, field, text, score}], ブランド名の候補)"""
    query = " ".join(path_words)
    picked, seen = [], set()

    def add(kind, field, text, score=0.0):
        text = _HEADER.sub("", text).strip()
        if text and text not in seen:
            seen.add(text)
            picked.append({"kind": kind, "field": field, "text": text, "score": round(score, 3)})
            return True
        return False

    for s in bm25.top_sentences(index, doc, query, N_PATH) if path_words else []:
        add("path", s["field"], s["text"], s["score"])
    sents = index["sentences"][doc]
    k = 0
    for field, _, text, _ in sents:
        if k >= N_OVERVIEW:
            break
        if field == "business" and not _boilerplate(_HEADER.sub("", text)):
            k += add("overview", field, text)
    # 「」付きの文：まだ出ていない候補が多い順に
    have = set()
    for s in picked:
        have.update(brand_candidates(s["text"]))
    scored = []
    for pos, (field, _, text, _) in enumerate(sents):
        c = [x for x in brand_candidates(text) if x not in have]
        if c and field in ("business", "sales") and not table_reasons(text):
            scored.append((field != "business", -len(c), pos, field, text))
    for _, _, _, field, text in sorted(scored)[:N_BRAND_SENT]:
        add("brand", field, text)
    company = index["docs"][doc]
    for text in risk_sentences(_risks_of(company["sec_code"])):
        add("risk", "risks", text)

    materials = [{"no": i, **s} for i, s in enumerate(picked, 1)]
    candidates = []
    for s in materials:
        if s["kind"] != "risk":
            for c in brand_candidates(s["text"]):
                if c not in candidates:
                    candidates.append(c)
    # 報告書のどこかで「」付きで出てくる名前が、材料の文に「」なしで出てくる場合も候補にする（例：ミスタードーナツ）
    elsewhere = []
    for field, _, text, _ in sents:
        if field in ("business", "sales"):
            elsewhere += [c for c in brand_candidates(text) if c not in elsewhere]
    body = unicodedata.normalize("NFKC", " ".join(s["text"] for s in materials if s["kind"] != "risk"))
    candidates += [c for c in elsewhere if c not in candidates and c in body]
    return materials, candidates


def build_user_prompt(company, path_words, materials, candidates):
    lines = [f"会社：{company['name']}（業種：{company['industry']}）",
             "この会社までの道筋：" + " → ".join(["あなた", *path_words, company["name"]]),
             "有価証券報告書の文："]
    lines += [f"[{s['no']}]（{KIND_NAMES[s['kind']]}・{FIELD_NAMES.get(s['field'], s['field'])}）{s['text']}"
              for s in materials]
    lines.append("ブランド名の候補：" + ("／".join(candidates) if candidates else "（なし）"))
    lines.append(f"2文目では、道筋の言葉（{'・'.join(path_words) or 'なし'}）とのつながりを書いてください。")
    return "\n".join(lines)


# ---------- 3. 検証 ----------
def _norm(text):
    """数字を比べるための正規化：全角→半角、数字のあいだのカンマを取る"""
    t = unicodedata.normalize("NFKC", text)
    return re.sub(r"(?<=\d),(?=\d)", "", t)


def numbers_in(text):
    return re.findall(r"\d+(?:\.\d+)?", _norm(re.sub(r"\[\d+\]", "", text)))


def number_in_source(num, source):
    return re.search(rf"(?<![\d.]){re.escape(num)}(?![\d.]|\.\d)", _norm(source)) is not None


def _check_text(text, srcs, by_no, allowed, max_len, what, path_words=()):
    """1つの文（または言葉）を確かめる。問題があれば理由を返す"""
    if not text:
        return f"{what}が空"
    if not srcs or any(n not in allowed for n in srcs):
        return f"{what}の根拠の番号が不正：{srcs}"
    if len(text) > max_len:
        return f"{what}が{max_len}字を超えている（{len(text)}字：「{text}」）"
    cited = " ".join(by_no[n] for n in srcs)
    missing = [n for n in numbers_in(text) if not number_in_source(n, cited)]
    if missing:
        return f"{what}に根拠の文にない数字：{missing}（「{text}」）"
    ng = [w for w in PATH_WORDS if w in text]
    if ng:
        return f"{what}に使わない言い回し：{ng}"
    up = unsupported_path_words(text, srcs, by_no, path_words)
    if up:
        return f"{what}に、根拠の文に出てこない道筋の言葉：{up}（道筋をなぞらず、根拠の文の言葉で書く）"
    bad = [w for w in INVEST_WORDS if w in text]
    if bad:
        return f"{what}に投資の推奨に当たる言い回し：{bad}"
    return None


def unsupported_path_words(text, srcs, by_no, path_words):
    """道筋の言葉を2つ以上並べ、そのうちに根拠の文に出てこない言葉があれば、その言葉を返す。
    「ラーメンの次のうどんでは」「おむすびから続く米飯」のように、道筋そのものを言葉でなぞるのを防ぐ
    （PATH_WORDS の言い回しを変えても効く）。道筋の言葉1つだけ（「料理に関わる事業として」）や、
    根拠の文に出てくる言葉どうし（「コーヒーなどの飲料」）は、事業の説明なので使ってよい"""
    used = [w for w in path_words if w and w in text]
    used = [w for w in used if not any(w != o and w in o for o in used)]   # 「フィットネス」と「フィットネスクラブ」は1つと数える
    if len(set(used)) < 2:
        return []
    cited = _norm(" ".join(by_no.get(n, "") for n in srcs))
    return [w for w in used if _norm(w) not in cited]


def stale_wording(hit):
    """キャッシュの説明文が、いまの確かめ方（PATH_WORDS と、根拠の文にない道筋の言葉）に合わなければ True（作り直す）"""
    if hit.get("status") != "llm":
        return False
    by_no = {s["no"]: s["text"] for s in hit.get("sentences") or []}
    path_words = hit.get("path") or []
    items = [hit.get("oneline") or {}, *(hit.get("explanation") or []), *(hit.get("risks") or [])]
    for it in items:
        x = it.get("text", "")
        if any(w in x for w in PATH_WORDS) or unsupported_path_words(x, it.get("sources") or [], by_no, path_words):
            return True
    return False


def parse_and_check(raw, materials, candidates, path_words=()):
    """LLM の返答を確かめる。戻り値：(status, payload, problem, notes)
    payload = {oneline, brands, sentences, risks}。notes は落とさずに直したこと（候補にないブランド名を外した など）"""
    m = re.search(r"\{.*\}", raw, re.S)  # コードブロックなどが付いていても JSON の部分だけ取る
    try:
        data = json.loads(m.group(0) if m else raw)
    except (json.JSONDecodeError, AttributeError):
        return "fallback_check", None, "JSON として読めない", []
    if data.get("insufficient"):
        return "insufficient", None, None, []
    by_no = {s["no"]: s["text"] for s in materials}
    risk_nos = {s["no"] for s in materials if s["kind"] == "risk"}
    main_nos = set(by_no) - risk_nos
    notes = []

    one = data.get("oneline") or {}
    one_text, one_src = str(one.get("text", "")).strip().strip("「」"), one.get("sources") or []
    p = _check_text(one_text, one_src, by_no, main_nos, ONELINE_MAX, "ひとこと", path_words)
    if p:
        return "fallback_check", None, p, notes

    items = data.get("sentences") or []
    if len(items) != OUTPUT_SENTENCES:
        return "fallback_check", None, f"説明の文の数が {len(items)}", notes
    sentences = []
    for it in items:
        text, srcs = str(it.get("text", "")).strip(), it.get("sources") or []
        p = _check_text(text, srcs, by_no, main_nos, SENTENCE_MAX, "説明の文", path_words)
        if p:
            return "fallback_check", None, p, notes
        sentences.append({"text": text, "sources": srcs})
    if not set(sentences[1]["sources"]) - set(sentences[0]["sources"]):
        return "fallback_check", None, (f"2文目が1文目で使っていない根拠の文を使っていない："
                                        f"{sentences[0]['sources']} / {sentences[1]['sources']}"), notes

    risks = []
    raw_risks = data.get("risks") or []
    if risk_nos:
        if not (RISK_COUNT[0] <= len(raw_risks) <= RISK_COUNT[1]):
            return "fallback_check", None, f"気をつけていることの数が {len(raw_risks)}", notes
        for it in raw_risks:
            text, srcs = str(it.get("text", "")).strip().strip("「」"), it.get("sources") or []
            p = _check_text(text, srcs, by_no, risk_nos, RISK_WORD_MAX, "気をつけていること", path_words)
            if p:
                return "fallback_check", None, p, notes
            risks.append({"text": text, "sources": srcs})

    # ブランド名：候補にない名前は外す（作り直しはしない）
    cand_norm = {unicodedata.normalize("NFKC", c): c for c in candidates}
    brands = []
    for b in data.get("brands") or []:
        b = unicodedata.normalize("NFKC", str(b)).strip().strip("「」")
        if b in cand_norm and cand_norm[b] not in brands:
            brands.append(cand_norm[b])
        else:
            notes.append(f"候補にないブランド名を外した：{b}")
    return "llm", {"oneline": {"text": one_text, "sources": one_src}, "brands": brands[:MAX_BRANDS],
                   "sentences": sentences, "risks": risks}, None, notes


def risk_words_from_headings(materials):
    """LLM を使えないとき：リスクの見出し「(1）経済状況の変化 …」から短い言葉を取る"""
    out = []
    for s in materials:
        if s["kind"] != "risk":
            continue
        t = _RISK_HEAD.sub("", s["text"]).strip()
        if "①" in t:
            t = t.split("①", 1)[1]
        t = re.split(r"\s|について|に関するリスク|に係るリスク|当社|当企業|①|②", t)[0]
        t = re.sub(r"(リスク|に関する|の変動リスク)$", "", t)
        if 2 <= len(t) <= RISK_WORD_MAX and t not in [o["text"] for o in out]:
            out.append({"text": t, "sources": [s["no"]]})
        if len(out) >= RISK_COUNT[1]:
            break
    return out


def fallback(materials):
    """LLM を使えないとき：材料の文をそのまま返す（ひとこと・ブランド名は出さない）"""
    main = [s for s in materials if s["kind"] in ("overview", "path")]
    return {"oneline": None, "brands": [],
            "sentences": [{"text": s["text"], "sources": [s["no"]]} for s in main[:FALLBACK_SENTENCES]],
            "risks": risk_words_from_headings(materials)}


# ---------- 4. キャッシュ（裏で同時に頼まれても壊れないように鍵をかける） ----------
_CACHE = None
_CACHE_LOCK = threading.Lock()
_INFLIGHT = {}
_INFLIGHT_LOCK = threading.Lock()


def _cache_get(key):
    global _CACHE
    with _CACHE_LOCK:
        if _CACHE is None:
            _CACHE = json.loads(CACHE_PATH.read_text(encoding="utf-8")) if CACHE_PATH.exists() else {}
        return _CACHE.get(key)


def _cache_put(key, value):
    """キャッシュに書く。ファイルに書けなくても（ほかのプログラムが開いているなど）画面への返答は止めない"""
    try:
        _cache_put_file(key, value)
    except OSError as e:
        with _CACHE_LOCK:
            _CACHE[key] = value          # このプロセスの中では使えるようにしておき、次に書けたときにファイルにも入る
        print(f"[explain_llm] キャッシュをファイルに書けませんでした：{e}", file=sys.stderr)


def _cache_put_file(key, value):
    with _CACHE_LOCK:
        if CACHE_PATH.exists():   # ほかのプロセス（試しのスクリプトなど）が書いた分を消さないように、読み直して合わせる
            try:
                disk = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
                _CACHE.update({k: v for k, v in disk.items() if k not in _CACHE})
            except json.JSONDecodeError:
                pass
        _CACHE[key] = value
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(_CACHE, ensure_ascii=False, indent=1), encoding="utf-8")
        for wait in (0.1, 0.3, 1.0, 2.0, None):   # Windows では、ほかのプログラムが一瞬開いていると置き換えに失敗するので少し待って試し直す
            try:
                tmp.replace(CACHE_PATH)
                break
            except PermissionError:
                if wait is None:
                    raise
                time.sleep(wait)


def _cache_key(company, path_words, materials, model):
    # 入力ごとに1件。プロンプトの版はキーに含めず、結果の prompt_version で見分けて古ければ上書きする
    raw = json.dumps([model, company["doc_id"], path_words, [s["text"] for s in materials]], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


# ---------- まとめ ----------
def explain(index, doc, path_words, llm="env", use_cache=True):
    """企業の説明を作る
    index: 索引、doc: 文書番号、path_words: 道筋の単語（例 ["おにぎり"]）、llm: "env"なら .env から、None なら使わない
    戻り値：{status, oneline, brands, explanation:[{text, sources}], risks:[{text, sources}],
             sentences:[材料の文 {no, kind, field, text, score}], candidates, model, created_at, problem}
      status：llm（LLM の説明）／insufficient（情報が足りません）／fallback_no_key／fallback_error／fallback_check"""
    company = index["docs"][doc]
    materials, candidates = retrieve(index, doc, path_words)
    if llm == "env":
        llm = llm_from_env()
    base = {"company": company["name"], "sec_code": company["sec_code"], "path": path_words,
            "sentences": materials, "candidates": candidates}

    def pack(status, payload, **extra):
        payload = payload or fallback(materials)
        return {**base, "status": status, "oneline": payload["oneline"], "brands": payload["brands"],
                "explanation": payload["sentences"], "risks": payload["risks"], **extra}

    if llm is None:
        return pack("fallback_no_key", None, model=None, created_at=None, problem="LLM のキーがない")

    key = _cache_key(company, path_words, materials, llm.model)
    with _INFLIGHT_LOCK:
        lock = _INFLIGHT.setdefault(key, threading.Lock())
    with lock:  # 同じ会社・同じ道筋を同時に頼まれたら、先の生成を待ってキャッシュを使う
        hit = _cache_get(key) if use_cache else None
        if hit and hit.get("prompt_version") == PROMPT_VERSION and not stale_wording(hit):
            return {**hit, "cached": True}

        user = build_user_prompt(company, path_words, materials, candidates)
        problems, notes = [], []
        for attempt in range(1 + MAX_RETRIES):
            try:
                raw = llm.chat(SYSTEM_PROMPT, user)
            except Exception as e:  # 通信の失敗など。キャッシュしない（次はもう一度試す）
                return pack("fallback_error", None, model=llm.model, created_at=None,
                            problem=f"{type(e).__name__}: {str(e)[:200]}")
            status, payload, problem, notes = parse_and_check(raw, materials, candidates, path_words)
            if status != "fallback_check":
                break
            problems.append(problem)
            user = (build_user_prompt(company, path_words, materials, candidates)
                    + f"\n\n前の答えはルールに合わないので使えませんでした（理由：{problem}）。ルールを守って作り直してください。")
        if status == "insufficient":
            payload = {**fallback(materials), "sentences": [{"text": "情報が足りません", "sources": []}]}
        result = pack(status, payload, problem=problem, notes=notes,
                      rejected=problems if status == "llm" else problems[:-1], attempts=attempt + 1,
                      model=llm.model, prompt_version=PROMPT_VERSION,
                      created_at=datetime.now().astimezone().isoformat(timespec="seconds"), raw=raw)
        if use_cache:
            _cache_put(key, result)
        return {**result, "cached": False}


# ---------- 株主優待のひとこと（RAG：「株主に対する特典」の文だけを根拠にする） ----------
N_BENEFIT_SENT = 4        # 渡す文の数（特典の欄の先頭から）
BENEFIT_SENT_LEN = 160    # 表が文になったものは長いので、この長さで区切る
BENEFIT_MAX = 40          # ひとこと要約の文字数
BENEFIT_PROMPT_VERSION = 3

BENEFIT_PROMPT = f"""あなたは、就活を始めた大学生に上場企業を紹介する案内役です。会社の「株主優待」（株主に対する特典）の内容を、ひとことで伝えます。次のルールを必ず守ってください。
1. 使ってよい情報は、ユーザーが渡す「有価証券報告書の文」（番号つき）だけです。あなた自身の知識や推測は使わないでください。
2. "text"：株主になると何がもらえるか（どこで使えるか）を{BENEFIT_MAX}字以内の1文で（例：「グループのレストランで使える食事券がもらえます」）。条件の細かい株数や期限は書かなくてよい。「当社」「弊社」とは書かず「この会社」と書く。
3. 数字を書くなら、渡した文に書かれているとおりの表記で。計算・換算はしない。
4. お得さをあおる言葉や、株の売買をすすめる言葉は使わない。
5. 根拠にした文の番号を "sources" に入れる。どこで使えるかが書かれていなければ、もらえるものだけでよい（例：「株主ご優待券がもらえます」）。"insufficient" を true にするのは、何がもらえるかさえ読み取れないときだけ。
出力は次の形の JSON だけにしてください。
{{"insufficient": false, "text": "ひとこと", "sources": [1]}}"""

BENEFIT_NG = ["お得", "おトク", "オトク", "今すぐ", "見逃せ", "チャンス"]


def benefit_materials(text):
    """特典の欄を、句点と長さで区切った番号つきの文にする"""
    parts = []
    for s in re.split(r"(?<=。)", text or ""):
        s = s.strip()
        while len(s) > BENEFIT_SENT_LEN:
            parts.append(s[:BENEFIT_SENT_LEN])
            s = s[BENEFIT_SENT_LEN:]
        if s:
            parts.append(s)
    return [{"no": i + 1, "kind": "benefit", "field": "株主に対する特典", "text": t}
            for i, t in enumerate(parts[:N_BENEFIT_SENT])]


def check_benefit(raw, materials):
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        data = json.loads(m.group(0) if m else raw)
    except (json.JSONDecodeError, AttributeError):
        return "fallback_check", None, "JSON として読めない"
    if data.get("insufficient"):
        return "insufficient", None, None
    by_no = {s["no"]: s["text"] for s in materials}
    text, srcs = str(data.get("text", "")).strip().strip("「」"), data.get("sources") or []
    p = _check_text(text, srcs, by_no, set(by_no), BENEFIT_MAX, "優待のひとこと")
    if not p:
        ng = [w for w in BENEFIT_NG if w in text]
        p = f"優待のひとことにあおる言葉：{ng}" if ng else None
    if p:
        return "fallback_check", None, p
    return "llm", {"text": text, "sources": srcs}, None


def benefit_fallback(materials):
    """LLM を使えないときは、特典の欄の最初の文をそのまま返す"""
    if not materials:
        return None
    t = materials[0]["text"]
    return {"text": t if len(t) <= 60 else t[:60] + "…", "sources": [materials[0]["no"]]}


def explain_benefit(company, llm="env", use_cache=True):
    """株主優待のひとこと要約。company は companies.jsonl の1社（benefit_text, has_benefit, doc_id, name）
    戻り値：{status, summary:{text, sources}, sentences, model, created_at, problem}。優待なしなら None"""
    if not company.get("has_benefit"):
        return None
    materials = benefit_materials(company.get("benefit_text"))
    if llm == "env":
        llm = llm_from_env()
    base = {"sentences": materials}
    if llm is None:
        return {**base, "status": "fallback_no_key", "summary": benefit_fallback(materials),
                "model": None, "created_at": None, "problem": "LLM のキーがない"}

    raw_key = json.dumps(["benefit", llm.model, company["doc_id"], [s["text"] for s in materials]], ensure_ascii=False)
    key = hashlib.sha1(raw_key.encode("utf-8")).hexdigest()
    with _INFLIGHT_LOCK:
        lock = _INFLIGHT.setdefault(key, threading.Lock())
    with lock:
        hit = _cache_get(key) if use_cache else None
        if hit and hit.get("prompt_version") == BENEFIT_PROMPT_VERSION:
            return {**hit, "cached": True}
        user = (f"会社：{company['name']}\n\n有価証券報告書の文（株主に対する特典）：\n"
                + "\n".join(f"[{s['no']}] {s['text']}" for s in materials))
        problems = []
        for attempt in range(1 + MAX_RETRIES):
            try:
                raw = llm.chat(BENEFIT_PROMPT, user)
            except Exception as e:
                return {**base, "status": "fallback_error", "summary": benefit_fallback(materials),
                        "model": llm.model, "created_at": None, "problem": f"{type(e).__name__}: {str(e)[:200]}"}
            status, summary, problem = check_benefit(raw, materials)
            if status != "fallback_check":
                break
            problems.append(problem)
            user += f"\n\n前の答えはルールに合わないので使えませんでした（理由：{problem}）。ルールを守って作り直してください。"
        result = {**base, "status": status, "summary": summary or benefit_fallback(materials),
                  "problem": problem, "rejected": problems if status == "llm" else problems[:-1],
                  "model": llm.model, "prompt_version": BENEFIT_PROMPT_VERSION, "raw": raw,
                  "created_at": datetime.now().astimezone().isoformat(timespec="seconds")}
        if use_cache:
            _cache_put(key, result)
        return {**result, "cached": False}


# ---------- 試しの会社 ----------
SAMPLES = [("3197", ["料理"]), ("4665", ["料理"]), ("7616", ["料理", "レストラン"]), ("2897", ["ラーメン"]),
           ("9946", ["おにぎり"]), ("8766", ["保険"])]


def main():
    from search.index import load
    sys.stdout.reconfigure(encoding="utf-8")
    index = load("data/index.pkl")
    by_sec = {d["sec_code"]: i for i, d in enumerate(index["docs"])}
    lines = ["# 企業の説明（RAG）の試し", ""]
    for sec, path in SAMPLES:
        r = explain(index, by_sec[sec], path)
        lines += [f"## {r['company']}（{sec}）　道筋：あなた → {' → '.join(path)} → {r['company']}", "",
                  f"- 状態：{r['status']}（試行 {r.get('attempts', 1)} 回）" + (f"（{r['problem']}）" if r.get("problem") else "")
                  + "".join(f"\n- 落とした答え：{x}" for x in r.get("rejected", []))
                  + "".join(f"\n- 直したこと：{x}" for x in r.get("notes", []))
                  + f"\n- モデル：{r['model']}　生成日時：{r['created_at']}" + ("（キャッシュ）" if r.get("cached") else ""), "",
                  "| 番号 | 種類 | 有報の文（材料） |", "|---|---|---|"]
        for s in r["sentences"]:
            lines.append(f"| [{s['no']}] | {KIND_NAMES[s['kind']]} | {s['text'].replace('|', '｜')} |")
        lines += ["", f"- ブランド名の候補：{'／'.join(r['candidates']) or 'なし'}", ""]
        one = r["oneline"]
        lines.append(f"**ひとこと**：{one['text'] if one else '（なし）'}　" + (f"（根拠：{one['sources']}）" if one else ""))
        lines.append(f"**知っている店・商品**：{'・'.join(r['brands']) or '（なし）'}")
        lines.append("**説明**")
        for e in r["explanation"]:
            lines.append(f"- {e['text']}　（根拠：{', '.join(f'[{n}]' for n in e['sources']) or 'なし'}）")
        lines.append(f"**気をつけていること**：{'・'.join(x['text'] for x in r['risks']) or '（なし）'}")
        lines.append("")
    text = "\n".join(lines)
    print(text)
    Path("eval/explain_samples.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
