"""
業界ランキングの偏りを調べる（docs/design.md 1-5 の業種スコア）

いろいろな分野の入力 25 セットで、業界の1位がどこになるかを3つのやり方で比べる。
API（/api/result）と同じ search.aggregate.aggregate を使う（全社のスコアが要るので、関数を直接呼ぶ）。

  今のやり方 ：業種スコア = その業種の上位5社のスコアの平均（5社に満たない分は 0 点）
  案 (a)     ：上位3社の平均
  案 (b)     ：「ふだんの点」に対する倍率。ふだんの点 = 一般的な入力（BASELINE_SETS）での今のやり方の業種スコアの平均。
                倍率 = 業種スコア / (ふだんの点 + EPS)。EPS は全業種のふだんの点の平均（ふだんの点がほぼ 0 の業種が
                1社当たっただけで1位にならないように、分母に足す）

  python -m eval.industry_bias          # → eval/industry_bias.md
"""
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from search.aggregate import BASELINE_SETS, aggregate, build_baseline
from search.expand import expand
from search.index import load

sys.stdout.reconfigure(encoding="utf-8")

TEST_SETS = [
    ["コンビニ", "スマホゲーム", "旅行"], ["ジム", "ラーメン", "おむすび", "料理"],
    ["プログラミング", "AI駆動開発", "データ分析", "機械学習"], ["化粧品", "ファッション", "美容"],
    ["電車", "飛行機", "物流"], ["家", "家具", "インテリア"], ["病院", "薬", "健康"],
    ["銀行", "保険", "お金"], ["電気", "ガス", "エネルギー"], ["車", "バイク", "ドライブ"],
    ["映画", "音楽", "アニメ"], ["サッカー", "野球", "スポーツ用品"], ["ビール", "お菓子", "コーヒー"],
    ["半導体", "スマホ", "カメラ"], ["建設", "橋", "道路"], ["農業", "米", "野菜"],
    ["鉄", "化学", "素材"], ["子育て", "教育", "塾"], ["ペット", "動物", "自然"],
    ["海外で働く", "商社", "貿易"], ["環境", "リサイクル", "脱炭素"], ["宇宙", "ロケット", "衛星"],
    ["不動産", "ホテル", "観光"], ["ドラッグストア", "洗剤", "日用品"], ["通信", "インターネット", "クラウド"],
]
# 「ふだんの点」を測る一般的な入力は search/aggregate.py の BASELINE_SETS（既定の業種スコアと同じ）
TOP_A = 3
OUT = Path("eval/industry_bias.md")


def industry_scores(companies, k):
    """業種 → 上位 k 社のスコアの平均（足りない分は 0 点）"""
    by = defaultdict(list)
    for c in companies:
        by[c["industry"]].append(c["score"])
    return {ind: sum(sorted(v, reverse=True)[:k]) / k for ind, v in by.items()}


def ranked(scores):
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


def main():
    index = load(Path("data/index.pkl"))
    n_by_ind = Counter(d["industry"] for d in index["docs"])

    def run(words):
        return aggregate(index, words, expansion=expand(index, words))["companies"]

    # ふだんの点（search/aggregate.py と同じ計算）
    bl = build_baseline(index)
    base, eps = bl["baseline"], bl["eps"]

    rows, firsts = [], {"now": Counter(), "a": Counter(), "b": Counter()}
    for words in TEST_SETS:
        cs = run(words)
        now = industry_scores(cs, 5)
        a = industry_scores(cs, TOP_A)
        b = {ind: v / (base.get(ind, 0.0) + eps) for ind, v in now.items()}
        r = {"now": ranked(now), "a": ranked(a), "b": ranked(b)}
        for m in firsts:
            firsts[m][r[m][0][0]] += 1
        rows.append((words, r))
        print("・".join(words), "|", " / ".join(f"{m}:{r[m][0][0]}" for m in r))

    L = ["# 業界ランキングの偏り（業界の1位の分布）", "",
         f"入力 {len(TEST_SETS)} セット。業種スコアの出し方を3つ比べる（`python -m eval.industry_bias`）。",
         "", "- 今：上位5社のスコアの平均（search/aggregate.py の TOP_PER_INDUSTRY=5）",
         f"- 案(a)：上位{TOP_A}社の平均",
         f"- 案(b)：今の業種スコア ÷（ふだんの点 + {eps:.3f}）。ふだんの点＝一般的な入力 {len(BASELINE_SETS)} セットでの業種スコアの平均。"
         "分母に全業種の平均を足して、ふだんほぼ 0 点の業種が1社だけで1位にならないようにしている", "",
         "## 1位になった業界の数", "", "| 業界 | 対象の社数 | 今 | 案(a) 上位3社 | 案(b) 倍率 |", "|---|---:|---:|---:|---:|"]
    inds = sorted(set().union(*[set(c) for c in firsts.values()]), key=lambda i: (-firsts["now"][i], -firsts["b"][i], i))
    for ind in inds:
        L.append(f"| {ind} | {n_by_ind[ind]} | {firsts['now'][ind]} | {firsts['a'][ind]} | {firsts['b'][ind]} |")
    L.append(f"| （1位になった業界の種類） | | {len(firsts['now'])} | {len(firsts['a'])} | {len(firsts['b'])} |")

    L += ["", "## セットごとの上位3業界", "", "| 入力 | 今（上位5社の平均） | 案(a)（上位3社の平均） | 案(b)（ふだんの何倍か） |", "|---|---|---|---|"]
    for words, r in rows:
        def top3(m, fmt):
            return "<br>".join(f"{k + 1}. {ind} {fmt(v)}" for k, (ind, v) in enumerate(r[m][:3]))
        L.append(f"| {'・'.join(words)} | {top3('now', lambda v: f'{v:.2f}')} | {top3('a', lambda v: f'{v:.2f}')} | {top3('b', lambda v: f'×{v:.1f}')} |")

    L += ["", "## ふだんの点（案(b)の分母に使う。高い順）", "", "| 業界 | ふだんの点 | 対象の社数 |", "|---|---:|---:|"]
    for ind, v in sorted(base.items(), key=lambda x: -x[1]):
        L.append(f"| {ind} | {v:.3f} | {n_by_ind[ind]} |")
    OUT.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("保存しました:", OUT)


if __name__ == "__main__":
    main()
