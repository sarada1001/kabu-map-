"""
作り方の違う索引どうし（企業を足す前後、複合語のあり・なし など）を同じクエリで比べる

  python -m eval.compare_versions --out eval/compare_versions.md ^
      "前=data/index_C_before.pkl" "①企業追加=data/index_C_mycodes.pkl" "①＋②複合語=data/index_C.pkl" ^
      -q おにぎり 包装フィルム 冷凍食品
"""
import argparse
import sys
from pathlib import Path

from eval.compare_fields import compare_table
from search.index import load


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("indexes", nargs="+", help="ラベル=索引ファイル")
    p.add_argument("-q", "--queries", nargs="+", required=True)
    p.add_argument("--out")
    args = p.parse_args()
    indexes = {}
    for spec in args.indexes:
        label, path = spec.split("=", 1)
        indexes[label] = load(path)
    lines = ["# 索引の作り方の比較（BM25 上位5社）", ""]
    for label, idx in indexes.items():
        lines.append(f"- {label}：{idx['N']}社、本文の重み {idx['weights']}、複合語 {'あり' if idx.get('compound') else 'なし'}、"
                     f"語彙 {len(idx['df']):,}、平均文書長 {idx['avgdl']:.0f}")
    for q in args.queries:
        lines += [""] + compare_table(indexes, q)
    text = "\n".join(lines) + "\n"
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
