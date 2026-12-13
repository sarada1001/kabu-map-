"""
分かち書き（docs/design.md 1-1）

- SudachiPy の分割モード C（なるべく長い単位で切る）
- normalized_form() で表記ゆれをそろえる（例：おにぎり → 御握り、ｽﾏｰﾄﾌｫﾝ → スマートフォン）
- 残すのは名詞（普通名詞・固有名詞）だけ。数詞・代名詞などは落とす
- 1文字の語、数字だけの語、ストップワード（有報の定型語）を落とす
- 文書とクエリに同じ関数 tokenize() をかける
- 複合語（COMPOUND）：名詞が続いたところでは、2〜MAX_COMPOUND_PARTS 語の並びをつないだ語も加える
  （例：包装／フィルム → 包装／フィルム／包装フィルム）。元の単語も残すので、どちらでも当たる。
  モードCでも辞書にない複合語は分かれてしまうための補い。ストップワード・数字はつなぎの切れ目になる
"""
import re
import unicodedata
import threading

from sudachipy import Dictionary, SplitMode

# ---- 設定 ----
KEEP_POS = {("名詞", "普通名詞"), ("名詞", "固有名詞")}
MIN_LEN = 2
COMPOUND = True           # 複合語を加えるか（索引に記録され、クエリも同じ設定で分かち書きする）
MAX_COMPOUND_PARTS = 3    # つなぐのは最大3語まで（表の見出しが長くつながるのを防ぐ）
STOPWORDS = {
    # docs/design.md に挙げた有報の定型語
    "当社", "当社グループ", "グループ", "連結", "子会社", "事業", "提供", "販売", "製造", "関係", "状況",
    "百万円", "年度", "前期", "当期",
    # 同じく定型的で、どの会社にも出る語
    "会社", "関連会社", "親会社", "持分", "セグメント", "部門", "主要", "当該", "記載", "事項", "以下", "上記",
    "前年", "前年度", "前連結会計年度", "当連結会計年度", "会計", "会計年度", "期間", "対象", "場合",
    "影響", "増加", "減少", "比較", "前年同期", "金額", "合計", "億円", "千円", "割合", "実績", "結果",
    "業績", "概要", "内容", "全体", "一部", "各種", "方針", "取組", "取り組み", "推進", "実施", "状態",
    "経営", "当事業年度", "事業年度", "同期", "計画", "見通し", "目的", "必要", "可能", "予定",
    # 外国の会社名の切れ端（Sdn. Bhd.、Co., Ltd.、Inc. など）。連想語に混ざらないように。正規化で小文字になる形も入れる
    "sdn", "bhd", "pte", "ltd", "ltd.", "ltda", "inc", "inc.", "co", "co.", "corp", "corp.", "llc", "plc",
    "gmbh", "fzco", "holdco", "limited", "Sdn", "Bhd", "Pte", "Ltd", "Ltd.", "Inc", "Inc.", "Co", "Co.",
    "Corp", "Corp.", "LLC", "PLC", "GmbH", "GMBH", "INC", "LTD",
}
# 表記ゆれの辞書：Sudachi の正規化でそろわない略語を、有報でふつうに使う語へそろえる（文書にもクエリにもかかる）
SYNONYMS = {"コンビニ": "コンビニエンスストア", "スマホ": "スマートフォン", "御結び": "御握り"}  # 御結び＝おむすび → おにぎり
# 複合語の部品にしない1文字の名詞（「2月期中間」→「月期中間」のような日付の切れ端を防ぐ）
# 品詞が「助数詞可能」の1文字（年・月・期・社・件…）と、次の語
NO_COMPOUND_CHARS = {"比", "等", "各", "別", "計", "当", "同", "毎", "他", "内", "外", "上", "下", "中", "後", "前"}
# Sudachi は1回に渡せる長さに上限がある（約49KB）。長い文はここで区切る
MAX_CHUNK = 2000

_DICT = Dictionary()
_LOCAL = threading.local()   # SudachiPy の Tokenizer は同時に1つしか使えないので、スレッドごとに作る（API は同時に何件も受ける）


def _tok():
    t = getattr(_LOCAL, "tok", None)
    if t is None:
        t = _LOCAL.tok = _DICT.tokenizer(mode=SplitMode.C)
    return t
_digits = re.compile(r"^[0-9０-９.,．，%％]+$")
_symbols = re.compile(r"^[\W_]+$")


def _chunks(text):
    for i in range(0, len(text), MAX_CHUNK):
        yield text[i:i + MAX_CHUNK]


def _no_compound_part(term, pos):
    """1文字で、複合語の部品にもしない名詞か（助数詞になれる語と NO_COMPOUND_CHARS）"""
    return len(term) < MIN_LEN and (pos[2] == "助数詞可能" or term in NO_COMPOUND_CHARS)


def _compounds(run):
    """続いた名詞の並び run=[(語, 表記), ...] から、2〜MAX_COMPOUND_PARTS 語をつないだ語を作る"""
    out = []
    for n in range(2, MAX_COMPOUND_PARTS + 1):
        for i in range(len(run) - n + 1):
            part = run[i:i + n]
            if all(len(t) < MIN_LEN for t, _ in part):
                continue  # 1文字どうしのつながり（「延人」など）は作らない
            term = "".join(t for t, _ in part)
            if term not in STOPWORDS:
                out.append((term, "".join(s for _, s in part)))
    return out


def reading(text):
    """読み（カタカナ）。泡を五十音順に並べるときに使う（「机」→「ツクエ」、「AI駆動開発」→ 英字はそのまま）"""
    out = []
    for m in _tok().tokenize(unicodedata.normalize("NFKC", text or "")):
        r = m.reading_form()
        out.append(r if r and r != "キゴウ" else m.surface())
    return "".join(out)


def tokenize_with_surface(text, compound=None):
    """[(正規化した語, 元の表記), ...] を返す。表示用の表記を残したいとき（索引づくり）に使う
    compound：複合語を加えるか（None なら設定 COMPOUND に従う）"""
    compound = COMPOUND if compound is None else compound
    out = []
    run = []  # いま続いている名詞の並び

    def flush():
        if compound and len(run) >= 2:
            out.extend(_compounds(run))
        run.clear()

    for chunk in _chunks(text or ""):
        for m in _tok().tokenize(chunk):
            term = SYNONYMS.get(m.normalized_form(), m.normalized_form())
            pos = m.part_of_speech()
            if (tuple(pos[:2]) not in KEEP_POS or term in STOPWORDS
                    or _digits.match(term) or _symbols.match(term) or _no_compound_part(term, pos)):
                flush()
                continue
            run.append((term, m.surface()))  # 1文字の名詞も複合語の部品には使う
            if len(term) >= MIN_LEN:
                out.append((term, m.surface()))
        flush()
    return out


def explain_tokens(text, compound=None):
    """「検索のなかみ」用：形態素ごとに、残したか・落とした理由を返す。最後に足した複合語も返す"""
    compound = COMPOUND if compound is None else compound
    rows, run, comps = [], [], []
    for chunk in _chunks(text or ""):
        for m in _tok().tokenize(chunk):
            term, pos = SYNONYMS.get(m.normalized_form(), m.normalized_form()), m.part_of_speech()
            if tuple(pos[:2]) not in KEEP_POS:
                reason = "品詞（" + "・".join(p for p in pos[:2] if p != "*") + "）"
            elif term in STOPWORDS:
                reason = "ストップワード"
            elif _digits.match(term) or _symbols.match(term):
                reason = "数字・記号"
            elif _no_compound_part(term, pos):
                reason = "1文字（助数詞など。複合語の部品にもしない）"
            elif len(term) < MIN_LEN:
                reason = "1文字（複合語の部品には使う）"
            else:
                reason = None
            if reason and not reason.startswith("1文字"):
                if compound and len(run) >= 2:
                    comps += _compounds(run)
                run = []
            else:
                run.append((term, m.surface()))
            rows.append({"surface": m.surface(), "normalized": term, "pos": "・".join(p for p in pos[:3] if p != "*"),
                         "kept": reason is None, "reason": reason})
        if compound and len(run) >= 2:
            comps += _compounds(run)
        run = []
    return {"morphemes": rows, "compounds": [{"term": t, "surface": s} for t, s in comps]}


def tokenize(text, compound=None):
    """文章 → 語のリスト。文書にもクエリにもこの関数を使う"""
    return [t for t, _ in tokenize_with_surface(text, compound)]


# 根拠の引用に使う「文」の区切り。句点で切り、表などで長すぎる部分はさらに空白で切る
MAX_SENTENCE = 300


def split_sentences(text):
    sentences = []
    for part in re.split(r"(?<=。)", text or ""):
        part = part.strip()
        while len(part) > MAX_SENTENCE:
            cut = part.rfind(" ", 0, MAX_SENTENCE)
            cut = cut if cut > MAX_SENTENCE // 2 else MAX_SENTENCE
            sentences.append(part[:cut].strip())
            part = part[cut:].strip()
        if part:
            sentences.append(part)
    return sentences


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    for q in sys.argv[1:] or ["当社グループは冷凍倉庫を３拠点で運営し、コンビニ向けにおにぎりを製造しております。"]:
        print(q, "→", tokenize(q))
