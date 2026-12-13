"""
data/companies.jsonl → 転置インデックス（data/index_A.pkl など）を作る

  python build_index.py              # FIELD_CONFIGS の全設定を作り、既定（C）を data/index.pkl にも保存
  python build_index.py --config B   # data/index.pkl に使う設定を変える
  python build_index.py --no-compound  # 複合語を加えない（比較用）

分かち書きは時間がかかるので1回だけ行い、その結果から設定ごとの索引を組み立てる。
"""
import argparse
import json
import sys
import time
from pathlib import Path

from search.index import ALL_FIELDS, DEFAULT_CONFIG, FIELD_CONFIGS, analyze, build, save

DATA = Path("data")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=DEFAULT_CONFIG, choices=FIELD_CONFIGS.keys(), help="data/index.pkl に使う設定")
    p.add_argument("--no-compound", action="store_true", help="複合語を加えない")
    args = p.parse_args()
    compound = not args.no_compound

    companies = [json.loads(l) for l in (DATA / "companies.jsonl").open(encoding="utf-8") if l.strip()]
    t0 = time.time()
    analyzed = []
    for i, c in enumerate(companies, 1):
        analyzed.append(analyze(c, ALL_FIELDS, compound))
        if i % 50 == 0:
            print(f"  分かち書き {i}/{len(companies)}社（{time.time() - t0:.0f}秒）")
    print(f"分かち書き完了：{len(companies)}社（{time.time() - t0:.0f}秒、複合語 {'あり' if compound else 'なし'}）")

    for name, weights in FIELD_CONFIGS.items():
        index = build(companies, analyzed, weights, compound)
        save(index, DATA / f"index_{name}.pkl")
        print(f"設定{name} {weights}：N={index['N']} 語彙={len(index['df']):,} 平均文書長={index['avgdl']:.0f}"
              f" → data/index_{name}.pkl")
        if name == args.config:
            save(index, DATA / "index.pkl")
            print(f"  data/index.pkl にも保存（設定{name}）")


if __name__ == "__main__":
    main()
