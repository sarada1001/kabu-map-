"""
データの組（companies.jsonl と索引など）を切りかえる。580社と全上場企業（3,820社）を行き来するため

  python switch_data.py save 580      # いま使っているデータを data/set580/ に保存する
  python switch_data.py use 580       # data/set580/ のデータを、いま使うデータにする（uvicorn は起動しなおす）
  python switch_data.py list          # 保存してある組と、いま使っている組

切りかえるもの（FILES）：会社のデータ、ダウンロードの対象、索引（A/B/C と既定）、業界の「ふだんの点」、連想用のデータ
切りかえないもの：data/raw/（有報の zip。共有）、data/llm_cache.json（会社の書類番号ごとにキーが違うので共有できる）
"""
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

DATA = Path("data")
FILES = ["companies.jsonl", "targets.json", "index.pkl", "index_A.pkl", "index_B.pkl", "index_C.pkl",
         "industry_baseline.json", "assoc.pkl"]
ACTIVE = DATA / "active_set.json"


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("save", "use", "list"):
        print(__doc__)
        return
    cmd = sys.argv[1]
    if cmd == "list":
        active = json.loads(ACTIVE.read_text(encoding="utf-8")) if ACTIVE.exists() else {}
        print("いま使っている組：", active.get("name", "（不明）"))
        for d in sorted(DATA.glob("set*")):
            info = d / "info.json"
            print(" ", d.name, info.read_text(encoding="utf-8") if info.exists() else "")
        return
    name = sys.argv[2]
    d = DATA / f"set{name}"
    if cmd == "save":
        d.mkdir(exist_ok=True)
        for f in FILES:
            if (DATA / f).exists():
                shutil.copy2(DATA / f, d / f)
        n = sum(1 for line in (DATA / "companies.jsonl").open(encoding="utf-8") if line.strip())
        (d / "info.json").write_text(json.dumps({"name": name, "companies": n, "saved_at": datetime.now().isoformat(timespec="seconds")},
                                                ensure_ascii=False), encoding="utf-8")
        print(f"保存しました：{d}（{n}社）")
    else:
        if not d.exists():
            sys.exit(f"{d} がありません")
        for f in FILES:
            if (d / f).exists():
                shutil.copy2(d / f, DATA / f)
            elif (DATA / f).exists():
                (DATA / f).unlink()      # その組にないファイル（作りなおすもの）は消して、次の起動で作らせる
        ACTIVE.write_text(json.dumps({"name": name, "used_at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
        print(f"{d} のデータに切りかえました。uvicorn を起動しなおしてください")


if __name__ == "__main__":
    main()
