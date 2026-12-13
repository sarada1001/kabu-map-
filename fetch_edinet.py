"""
EDINET から有価証券報告書を集めて、検索エンジン用の companies.jsonl を作るスクリプト。

使い方（3ステップ。どれも途中で止めても、もう一度実行すれば続きから再開します）
  export EDINET_API_KEY=xxxxxxxx          # Windows は set EDINET_API_KEY=xxxxxxxx
  python fetch_edinet.py list              # 1. 過去1年の書類一覧から、各社の最新の有報を探す
  python fetch_edinet.py download          # 2. 対象企業の有報を CSV 形式（type=5）でダウンロード
  python fetch_edinet.py parse             # 3. 本文と数字を抜き出して data/companies.jsonl に保存

対象企業の選び方（download のオプション）
  --codelist EdinetcodeDlInfo.csv   EDINETコードリスト（業種・資本金を使う。あると便利）
  --per-industry 8                  業種ごとに資本金の大きい順で N 社（既定 8 → 約260社）
  --codes my_codes.txt              追加したい企業の証券コード（4桁）を1行に1つ
  --max 300                         取得する上限
  --total 500                       全体の社数。各業種の枠 = max(--per-industry, 上場企業数に比例して配った数)
                                    （業種内は資本金の大きい順。下限があるので合計は total より多くなる）
                                    --codes の会社は枠とは別に必ず入る
  --dry-run                         選ぶだけでダウンロードしない（data/targets_dryrun.json に一覧）

中身を確かめる
  python fetch_edinet.py inspect data/raw/S100XXXX.zip   # 要素IDと項目名の一覧を表示
"""
import argparse
import csv
import html
import io
import json
import os
import re
import sys
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path

import requests

API = "https://api.edinet-fsa.go.jp/api/v2"
DATA = Path("data")
LISTS = DATA / "lists"
RAW = DATA / "raw"
INDEX = DATA / "doc_index.json"
OUT = DATA / "companies.jsonl"


def load_dotenv(path=".env"):
    """同じフォルダの .env（EDINET_API_KEY=xxxx）を読み込む。追加のライブラリは不要"""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def api_key():
    load_dotenv()
    key = os.environ.get("EDINET_API_KEY")
    if not key:
        sys.exit("環境変数 EDINET_API_KEY を設定してください（キーはコードに直接書かない）")
    return key


KEY_IN_TEXT = re.compile(r"(Subscription-Key=)[^&\s'\")]+")


def mask_key(text):
    """エラーやログに出す文字列から API キーを伏せる（URL の Subscription-Key=… と、キーそのもの）"""
    s = KEY_IN_TEXT.sub(r"\1***", str(text))
    key = os.environ.get("EDINET_API_KEY")
    return s.replace(key, "***") if key else s


def get(url, params, retries=3):
    params = {**params, "Subscription-Key": api_key()}
    for i in range(retries):
        try:
            r = requests.get(url, params=params, timeout=60)
            if r.status_code == 200:
                return r
            print(f"  HTTP {r.status_code}: {mask_key(url)}", file=sys.stderr)
        except requests.RequestException as e:
            print(f"  通信エラー: {mask_key(e)}", file=sys.stderr)
        time.sleep(3 * (i + 1))
    return None


# ---------- 1. 書類一覧から各社の最新の有報を探す ----------
def cmd_list(args):
    LISTS.mkdir(parents=True, exist_ok=True)
    end = date.today()
    start = end - timedelta(days=args.days)
    latest = {}
    d = start
    while d <= end:
        f = LISTS / f"{d.isoformat()}.json"
        if not f.exists():
            r = get(f"{API}/documents.json", {"date": d.isoformat(), "type": 2})
            if r is None:
                print(f"{d}: 取得失敗（あとで再実行すれば取り直します）")
                d += timedelta(days=1)
                continue
            f.write_text(r.text, encoding="utf-8")
            time.sleep(args.sleep)
        for doc in json.loads(f.read_text(encoding="utf-8")).get("results") or []:
            if (doc.get("docTypeCode") == "120"          # 有価証券報告書
                    and doc.get("ordinanceCode") == "010"
                    and doc.get("formCode") == "030000"
                    and doc.get("secCode")                # 上場企業のみ
                    and doc.get("csvFlag") == "1"
                    and doc.get("withdrawalStatus") == "0"):
                code = doc["edinetCode"]
                if code not in latest or doc["submitDateTime"] > latest[code]["submitDateTime"]:
                    latest[code] = {k: doc.get(k) for k in
                                    ("docID", "edinetCode", "secCode", "filerName", "periodEnd", "submitDateTime")}
        print(f"\r{d}  有報が見つかった企業: {len(latest)}", end="")
        d += timedelta(days=1)
    INDEX.write_text(json.dumps(latest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n保存しました: {INDEX}（{len(latest)}社）")


# ---------- 2. 対象を選んでダウンロード ----------
def read_codelist(path):
    """EDINETコードリスト（cp932、1行目は説明行）→ {EDINETコード: {...}}"""
    text = Path(path).read_bytes().decode("cp932", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    header = rows[1]
    out = {}
    for row in rows[2:]:
        rec = dict(zip(header, row))
        code = rec.get("ＥＤＩＮＥＴコード") or rec.get("EDINETコード")
        if code:
            out[code] = rec
    return out


def sec4(sec):
    return (sec or "")[:4]


MIN_PER_INDUSTRY = 1  # --total のとき、どの業種にも最低これだけの枠を配る


def allocate(total, counts):
    """全体 total 社を、業種ごとの上場企業数 counts={業種: 社数} に比例して割り振る（最大剰余法）
    1. まず各業種に MIN_PER_INDUSTRY 社
    2. 残りを上場企業数に比例して配り、小数点以下を切り捨てる
    3. 切り捨てで余った枠を、小数部分の大きい業種から1社ずつ配る"""
    quota = {ind: MIN_PER_INDUSTRY for ind in counts}
    rest = total - sum(quota.values())
    n_all = sum(counts.values())
    shares = {ind: rest * n / n_all for ind, n in counts.items()}
    for ind, s in shares.items():
        quota[ind] += int(s)
    left = total - sum(quota.values())
    for ind in sorted(shares, key=lambda i: shares[i] - int(shares[i]), reverse=True)[:left]:
        quota[ind] += 1
    return quota


def cmd_download(args):
    if not INDEX.exists():
        sys.exit("先に `python fetch_edinet.py list` を実行してください")
    docs = json.loads(INDEX.read_text(encoding="utf-8"))
    chosen = {}

    if args.codelist:
        cl = read_codelist(args.codelist)
        by_ind = {}
        for code, doc in docs.items():
            rec = cl.get(code)
            if not rec:
                continue
            doc["industry"] = rec.get("提出者業種", "")
            try:
                cap = float(rec.get("資本金") or 0)
            except ValueError:
                cap = 0
            by_ind.setdefault(doc["industry"], []).append((cap, code))
        if args.total:
            # 業種ごとの上場企業数（コードリストで「上場」かつ証券コードあり）に比例して枠を配る
            listed = {}
            for rec in cl.values():
                if rec.get("上場区分") == "上場" and rec.get("証券コード") and rec.get("提出者業種") in by_ind:
                    listed[rec["提出者業種"]] = listed.get(rec["提出者業種"], 0) + 1
            # 各業種の枠 = max(--per-industry, 比例で出した数)。下限があるので --per-industry だけのときの会社は必ず残る
            quota = {ind: max(args.per_industry, q) for ind, q in allocate(args.total, listed).items()}
            print(f"業種ごとの枠（上場企業数 → 枠 / 有報が見つかった社数）。枠の合計 {sum(min(q, len(by_ind[i])) for i, q in quota.items())}社")
            for ind in sorted(quota, key=lambda i: -listed[i]):
                print(f"  {ind:<12} {listed[ind]:>5}社 → {quota[ind]:>3} / {len(by_ind[ind])}")
        else:
            quota = {ind: args.per_industry for ind in by_ind}
        for ind, items in by_ind.items():
            for _, code in sorted(items, reverse=True)[:quota.get(ind, 0)]:  # 業種内は資本金の大きい順
                chosen[code] = docs[code]
    if args.codes:  # my_codes.txt の会社は枠とは別に必ず入れる
        wanted = {line.strip()[:4] for line in Path(args.codes).read_text(encoding="utf-8").splitlines() if line.strip()}
        for code, doc in docs.items():
            if sec4(doc["secCode"]) in wanted:
                chosen[code] = doc
    if not chosen:
        print("--codelist も --codes もないので、見つかった順に取得します")
        chosen = dict(list(docs.items())[:args.max])
    if not args.total:
        chosen = dict(list(chosen.items())[:args.max])

    if args.dry_run:
        out = DATA / "targets_dryrun.json"
        out.write_text(json.dumps(chosen, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"対象 {len(chosen)} 社（--dry-run のためダウンロードしません。一覧は {out}）")
        return

    RAW.mkdir(parents=True, exist_ok=True)
    (DATA / "targets.json").write_text(json.dumps(chosen, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"対象 {len(chosen)} 社をダウンロードします（data/targets.json に一覧）")
    for i, doc in enumerate(chosen.values(), 1):
        f = RAW / f"{doc['docID']}.zip"
        if f.exists():
            continue
        r = get(f"{API}/documents/{doc['docID']}", {"type": 5})
        if r is not None and r.content[:2] == b"PK":
            f.write_bytes(r.content)
        else:
            print(f"\n  取得できず: {doc['filerName']} ({doc['docID']})")
        print(f"\r{i}/{len(chosen)} {doc['filerName'][:20]:<20}", end="")
        time.sleep(args.sleep)
    print("\n完了")


# ---------- 3. CSV から本文と数字を抜き出す ----------
TEXT_SECTIONS = {
    # キー: (要素IDに含まれる文字列, 項目名に含まれる文字列)
    "business": ("DescriptionOfBusinessTextBlock", "事業の内容"),
    "risks": ("BusinessRisksTextBlock", "事業等のリスク"),
    "employees": ("InformationAboutEmployeesTextBlock", "従業員の状況"),
    "policy": ("BusinessPolicyBusinessEnvironmentIssuesToAddressEtcTextBlock", "経営方針"),
    # 今の様式では「生産、受注及び販売の実績」は独立したブロックがなく、
    # 「経営者による財政状態、経営成績及びキャッシュ・フローの状況の分析」（MD&A）の中にある
    "sales": ("ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock", "経営者による財政状態"),
}
SERIES = {
    # 主要な経営指標等の推移（5期分）。会計基準や業種で要素IDが違うので (要素ID, ラベル) の候補を並べる。
    # 年ごとに「値がある最初の候補」を使う。途中で会計基準を変えた会社（日本基準→IFRS）も
    # 5年分を候補をまたいで埋められる。連結の値が1年でもあれば連結だけを使い（欠けは None）、
    # 単体の値は連結がまったくない会社だけに使う（持株会社の単体の値が混ざると桁が変わるため）。
    # 使った要素のラベルは series_label に入れる（例：「売上高」「経常収益」「売上高→売上収益（IFRS）」）
    "net_sales": [("RevenueIFRSSummaryOfBusinessResults", "売上収益（IFRS）"),
                  ("NetSalesIFRSSummaryOfBusinessResults", "売上高（IFRS）"),
                  ("RevenuesUSGAAPSummaryOfBusinessResults", "売上高（米国基準）"),
                  ("NetSalesSummaryOfBusinessResults", "売上高"),
                  ("OperatingRevenue1SummaryOfBusinessResults", "営業収益"),
                  ("OperatingRevenue2SummaryOfBusinessResults", "営業収益"),
                  ("OrdinaryIncomeSummaryOfBusinessResults", "経常収益"),           # 銀行・保険
                  ("InsurancePremiumsAndOthersSummaryOfBusinessResults", "保険料等収入"),  # 会社独自の要素
                  ("InsurancePremiumsAndOtherSummaryOfBusinessResults", "保険料等収入"),
                  ("InsurancePremiumsAndOtherIncomeSummaryOfBusinessResults", "保険料等収入"),
                  ("OperatingRevenuesSummaryOfBusinessResults", "営業収益"),
                  ("BusinessRevenueSummaryOfBusinessResults", "事業収益"),
                  ("NetSalesAndOperatingRevenueSummaryOfBusinessResults", "売上高及び営業収入"),  # 会社独自（小売など）
                  ("NetSalesOfCompletedConstructionContractsSummaryOfBusinessResults", "完成工事高")],  # 会社独自（建設）
    "ordinary_income": [("ProfitLossBeforeTaxIFRSSummaryOfBusinessResults", "税引前利益（IFRS）"),
                        ("OrdinaryIncomeLossSummaryOfBusinessResults", "経常利益")],
    "profit": [("ProfitLossAttributableToOwnersOfParentIFRSSummaryOfBusinessResults", "親会社の所有者に帰属する当期利益（IFRS）"),
               ("ProfitLossAttributableToOwnersOfParentSummaryOfBusinessResults", "親会社株主に帰属する当期純利益"),
               ("NetIncomeLossSummaryOfBusinessResults", "当期純利益")],
}
SINGLE = {
    "avg_salary_yen": "AverageAnnualSalaryInformationAboutReportingCompanyInformationAboutEmployees",
    "avg_tenure_years": "AverageLengthOfServiceYearsInformationAboutReportingCompanyInformationAboutEmployees",
    "avg_age": "AverageAgeYearsInformationAboutReportingCompanyInformationAboutEmployees",
    "employees_single": "NumberOfEmployees",
}
# 1株あたり配当（主要な経営指標等の推移）。配当は提出会社（単体）の数字なので、単体の値を先に使い、
# なければ連結の値を使う。「－」（無配・記載なし）は None
DIVIDEND_EID = "DividendPaidPerShareSummaryOfBusinessResults"
# 株主優待：「提出会社の株式事務の概要」の中の「株主に対する特典」の欄。決まった要素はないので文字で切り出す
STOCK_ADMIN_EID = "OverviewOfOperationalProceduresForSharesTextBlock"
BENEFIT_HEAD = "株主に対する特典"
BENEFIT_END = re.compile(r"[（(]\s*注\s*[0-9０-９]?\s*[）)]")   # 欄のあとの「（注）」から先は定款の注記
NO_BENEFIT = re.compile(r"^(該当|特になし|特にありません|なし|ありません|[－\-―─ー]+$)")  # 該当事項はありません／該当する事項は…／──
CTX = re.compile(r"^(CurrentYear|Prior(\d)Year)(Duration|Instant)(_NonConsolidatedMember)?$")


def read_rows(zpath):
    rows = []
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():
            base = name.rsplit("/", 1)[-1]
            if base.startswith("jpcrp") and base.endswith(".csv"):
                text = z.read(name).decode("utf-16", errors="replace")
                rows += list(csv.reader(io.StringIO(text), delimiter="\t"))[1:]
    # 列: 要素ID, 項目名, コンテキストID, 相対年度, 連結・個別, 期間・時点, ユニットID, 単位, 値
    return [r for r in rows if len(r) >= 9]


def clean(text):
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)  # &amp; → & など、HTML の文字参照を戻す
    return re.sub(r"\s+", " ", text).strip()


def num(v):
    try:
        return float(v.replace(",", ""))
    except (ValueError, AttributeError):
        return None


def parse_one(zpath):
    rows = read_rows(zpath)
    sections = {}
    for key, (eid, label) in TEXT_SECTIONS.items():
        for r in rows:
            if eid in r[0] or (r[0].endswith("TextBlock") and label in r[1]):
                sections[key] = clean(r[8])
                break
    series, series_label = {}, {}
    for key, cands in SERIES.items():
        # found[(何年前, 単体か)] = (値, ラベル)。候補の順に見て、先に見つかった値を残す
        found = {}
        for eid, label in cands:
            for r in rows:
                if not r[0].endswith(":" + eid):
                    continue
                m = CTX.match(r[2])
                v = num(r[8])
                if not m or v is None:
                    continue
                ago = 0 if m.group(1) == "CurrentYear" else int(m.group(2))
                found.setdefault((ago, bool(m.group(4))), (v, label))
        if found:
            only_single = not any(not s for (_, s) in found)  # 連結の値がひとつもない
            picked = [found.get((a, only_single)) for a in range(4, -1, -1)]  # 古い→新しい
            series[key] = [p[0] if p else None for p in picked]
            labels = []
            for p in picked:
                if p and p[1] not in labels:
                    labels.append(p[1])
            series_label[key] = "→".join(labels) + ("（単体）" if only_single else "")
    single = {}
    for key, eid in SINGLE.items():
        for r in rows:
            if r[0].endswith(":" + eid) and r[2].startswith("CurrentYear"):
                v = num(r[8])
                if v is not None:
                    single[key] = v
                    if key != "employees_single" or "NonConsolidated" in r[2]:
                        break
    return sections, series, series_label, single


def parse_dividend(rows):
    """1株あたり配当の5年分（古い→新しい）。見つからなければ None"""
    found = {}
    for r in rows:
        if not r[0].endswith(":" + DIVIDEND_EID):
            continue
        m = CTX.match(r[2])
        if not m:
            continue
        ago = 0 if m.group(1) == "CurrentYear" else int(m.group(2))
        found.setdefault((ago, bool(m.group(4))), num(r[8]))
    if not found:
        return None
    single = any(s for (_, s) in found)
    return [found.get((a, single)) for a in range(4, -1, -1)]


def parse_benefit(rows):
    """(特典の文, 優待ありか)。欄が見つからなければ (None, None)。「該当事項はありません」などは ("なし", False)"""
    for r in rows:
        if r[0].endswith(STOCK_ADMIN_EID):
            text = clean(r[8])
            i = text.find(BENEFIT_HEAD)
            if i < 0:
                return None, None
            body = text[i + len(BENEFIT_HEAD):]
            m = BENEFIT_END.search(body)
            if m:
                body = body[:m.start()]
            body = body.strip(" 　：:")
            if not body or NO_BENEFIT.match(body):
                return "なし", False
            return body, True
    return None, None


def cmd_parse(args):
    targets = json.loads((DATA / "targets.json").read_text(encoding="utf-8"))
    n_ok = 0
    with OUT.open("w", encoding="utf-8") as out:
        for doc in targets.values():
            f = RAW / f"{doc['docID']}.zip"
            if not f.exists():
                continue
            try:
                sections, series, series_label, single = parse_one(f)
                rows = read_rows(f)
                dividend = parse_dividend(rows)
                benefit_text, has_benefit = parse_benefit(rows)
            except Exception as e:  # 1社の失敗で全体を止めない
                print(f"  解析できず: {doc['filerName']}: {mask_key(e)}")
                continue
            rec = {
                "edinet_code": doc["edinetCode"], "sec_code": sec4(doc["secCode"]),
                "name": doc["filerName"], "industry": doc.get("industry", ""),
                "doc_id": doc["docID"], "period_end": doc["periodEnd"],
                "sections": sections, "series": series, "series_label": series_label, **single,
                "dividend_per_share": dividend,          # 1株あたり配当（円、5年分 古い→新しい）
                "benefit_text": benefit_text,            # 株主に対する特典の文（なければ "なし"、欄がなければ None）
                "has_benefit": has_benefit,
            }
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n_ok += 1
            missing = [k for k in ("business", "risks") if k not in sections]
            if missing:
                print(f"  {doc['filerName']}: 本文が見つからない項目 {missing}")
    print(f"保存しました: {OUT}（{n_ok}社）")


def cmd_inspect(args):
    rows = read_rows(args.zip)
    seen = set()
    for r in rows:
        if r[0] in seen:
            continue
        seen.add(r[0])
        if args.all or r[0].endswith("TextBlock") or "SummaryOfBusinessResults" in r[0] or "Employees" in r[0]:
            print(f"{r[0]:<90} {r[1][:30]:<30} {r[2]:<40} {r[8][:30]}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("list"); a.add_argument("--days", type=int, default=365); a.add_argument("--sleep", type=float, default=1.0)
    b = sub.add_parser("download")
    b.add_argument("--codelist"); b.add_argument("--codes"); b.add_argument("--per-industry", type=int, default=8)
    b.add_argument("--max", type=int, default=400); b.add_argument("--sleep", type=float, default=2.0)
    b.add_argument("--total", type=int, help="全体の社数。業種の枠 = max(--per-industry, 上場企業数に比例した数)（--codelist が必要、--max は使わない）")
    b.add_argument("--dry-run", action="store_true", help="対象を選ぶだけでダウンロードしない")
    sub.add_parser("parse")
    c = sub.add_parser("inspect"); c.add_argument("zip"); c.add_argument("--all", action="store_true")
    args = p.parse_args()
    {"list": cmd_list, "download": cmd_download, "parse": cmd_parse, "inspect": cmd_inspect}[args.cmd](args)


if __name__ == "__main__":
    main()
