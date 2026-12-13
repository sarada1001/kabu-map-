"""
本番前の点検（kabumap の発表 12/16 用）。サーバーを起動してから：

  python check_demo.py          # 点検して OK / NG を出す
  python check_demo.py --wait   # サーバーの準備ができるまで待つだけ（start_demo.bat が使う）

確かめること
  1. サーバーが応答するか（トップページ・フォント・デモのセット・/api/expand・/api/result）
  2. キー1・キー2の灯り（上位30社＋業界で見るで足す会社）の説明がキャッシュにあるか
     （/api/company を呼んで cached を見る。キャッシュになかった会社は、この点検で作ったことになるので NG と出す。
      もう一度流せば OK になる。ネットがないときは、有報の文がそのまま出る）
  3. JT（日本たばこ産業）・ダスキン・わらべや日洋のカードと潜る画面（同じ /api/company）が、
     LLM の説明文と株主優待のひとことまでキャッシュにあるか
  4. 外部への通信がないか
     - web/ の HTML・CSS・JS に外部の URL がないか（Google Fonts など）
     - 点検の間に、サーバーのプロセスが 127.0.0.1 以外へ TCP でつないでいないか
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")

API = os.environ.get("KABU_API", "http://127.0.0.1:8000")
WEB = Path("web")
KEYS = ["1", "2"]                    # 説明のキャッシュを確かめるセット（数字キー）
N_LANTERNS = 30                      # 画面の灯りの数（web/app.js の N_LANTERNS）
MUST = {"JT（日本たばこ産業）": "日本たばこ", "ダスキン": "ダスキン", "わらべや日洋": "わらべや"}
WAIT_SEC = 300
TIMEOUT = 120
# 外部の URL として数えないもの（SVG の名前空間は通信しない）
URL_OK = re.compile(r"https?://(127\.0\.0\.1|localhost|www\.w3\.org/2000/svg)")

results = []   # (ok, 項目, 詳しく)
generated = []  # キャッシュになく、この点検で LLM を呼んで作った会社（＝外部へ通信した）


def report(ok, item, detail=""):
    results.append((ok, item, detail))
    print(f"[{'OK' if ok else 'NG'}] {item}" + (f"：{detail}" if detail else ""), flush=True)


def wait_ready():
    """トップページが返るまで待ち、キー1の展開と結果を一度呼んで温めておく"""
    t0 = time.time()
    while True:
        try:
            if requests.get(API + "/", timeout=5).status_code == 200:
                break
        except requests.RequestException:
            pass
        if time.time() - t0 > WAIT_SEC:
            print(f"[NG] {WAIT_SEC}秒たってもサーバーが応答しません（{API}）")
            return False
        time.sleep(0.7)
    words = demo_sets()["1"]
    requests.post(API + "/api/expand", json={"words": words}, timeout=TIMEOUT).raise_for_status()
    res = requests.post(API + "/api/result", json={"words": words}, timeout=TIMEOUT).json()
    print(f"準備OK（{time.time() - t0:.0f}秒）キー1：{'・'.join(words)} → {res['n_support']}社")
    return True


def demo_sets():
    sets = json.loads((WEB / "demo_sets.json").read_text(encoding="utf-8"))["sets"]
    return {s["key"]: s["words"] for s in sets if s.get("key")}


def server_pids():
    """8000 番で待ち受けているプロセスと、その子プロセス（uvicorn の作業プロセス）"""
    port = API.rsplit(":", 1)[-1].strip("/")
    ps = (f"$l = Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique;"
          "$c = foreach ($p in $l) { Get-CimInstance Win32_Process -Filter \"ParentProcessId=$p\" | Select-Object -ExpandProperty ProcessId };"
          "@($l) + @($c) | Where-Object { $_ } | ForEach-Object { $_ }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout
    return sorted({int(x) for x in out.split() if x.isdigit()})


def outside_connections(pids):
    """サーバーのプロセスが、127.0.0.1・::1 以外へつないでいる TCP の一覧"""
    if not pids:
        return []
    ps = (f"Get-NetTCPConnection -OwningProcess {','.join(map(str, pids))} -ErrorAction SilentlyContinue | "
          "Where-Object { $_.RemoteAddress -notin @('127.0.0.1','::1','0.0.0.0','::') -and $_.State -ne 'Listen' } | "
          "ForEach-Object { \"$($_.RemoteAddress):$($_.RemotePort) $($_.State)\" }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout
    return [x for x in out.splitlines() if x.strip()]


def check_static_urls():
    found = []
    for f in sorted(WEB.rglob("*")):
        if f.suffix not in (".html", ".css", ".js", ".json") or f.name.startswith("_"):
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for m in re.finditer(r"https?://[^\s\"'<>)]+", line):
                if not URL_OK.match(m.group(0)):
                    found.append(f"{f}:{n} {m.group(0)}")
    report(not found, "web/ に外部の URL がない", "; ".join(found[:5]) if found else "")


def check_server():
    try:
        r = requests.get(API + "/", timeout=10)
        html = r.text
        report(r.status_code == 200 and "kabumap" in html, "サーバーが応答する（トップページ）", f"{API} → {r.status_code}")
    except requests.RequestException as e:
        report(False, "サーバーが応答する（トップページ）", f"{API} に つながらない：{type(e).__name__}")
        return False
    fonts = re.findall(r'url\("(fonts/[^"]+)"\)', (WEB / "style.css").read_text(encoding="utf-8"))
    bad = [f for f in fonts if requests.get(f"{API}/{f}", timeout=30).status_code != 200]
    report(bool(fonts) and not bad, "フォントをサーバーから読める（web/fonts）", f"{len(fonts)}個" + (f"、読めない：{bad}" if bad else ""))
    return True


def company_checked(c, need_llm=False):
    """/api/company を呼び、説明（と優待）がキャッシュから返ったかを見る"""
    d = requests.get(f"{API}/api/company/{c['sec_code']}", params={"path": ",".join(c["path"])}, timeout=TIMEOUT).json()
    ex = d.get("explanation") or {}
    bn = ((d.get("shareholder") or {}).get("benefit") or {})
    cached = bool(ex.get("cached")) and (not bn or bn.get("cached") is not False)
    if not cached and ex.get("status") != "fallback_no_key":
        generated.append(c["name"])
    return d, ex, bn, cached


def check_set(key, words):
    t0 = time.time()
    requests.post(API + "/api/expand", json={"words": words}, timeout=TIMEOUT).raise_for_status()
    res = requests.post(API + "/api/result", json={"words": words}, timeout=TIMEOUT).json()
    sec = time.time() - t0
    comps = res["companies"]       # 上位30社＋業界で見るで足す会社（画面と同じ）
    report(len(comps) >= N_LANTERNS, f"キー{key}の結果（{'・'.join(words)}）", f"{res['n_support']}社、灯り{len(comps)}社、{sec:.1f}秒")
    n_llm = n_fb = 0
    miss = []
    for c in comps:
        _, ex, _, cached = company_checked(c)
        if not cached:
            miss.append(c["name"])
        if ex.get("status") == "llm":
            n_llm += 1
        else:
            n_fb += 1
    report(not miss, f"キー{key}の灯りの説明がキャッシュにある",
           f"{len(comps)}社中 LLM の説明 {n_llm}社・有報の文そのまま {n_fb}社"
           + (f"／キャッシュになかった（いま作った）{len(miss)}社：{'、'.join(miss[:6])}。もう一度流せば OK" if miss else ""))
    return comps


def check_cards(comps):
    for label, pat in MUST.items():
        i = next((k for k, c in enumerate(comps) if pat in c["name"]), None)
        if i is None:
            report(False, f"{label}のカード", "キー1の灯りにいない")
            continue
        c = comps[i]
        d, ex, bn, cached = company_checked(c)
        one = (ex.get("oneline") or {}).get("text", "")
        perk = "優待あり" if (d.get("shareholder") or {}).get("has_benefit") else "優待なし"
        ok = cached and ex.get("status") == "llm"
        report(ok, f"{label}のカードと潜る画面",
               f"{i + 1}位（{' → '.join(c['path'])}）「{one}」{perk}"
               + ("" if cached else "／キャッシュになかった（いま作った）")
               + ("" if ex.get("status") == "llm" else f"／LLM の説明ではない（{ex.get('status')}）"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", action="store_true", help="サーバーの準備ができるまで待つだけ")
    args = ap.parse_args()
    if args.wait:
        sys.exit(0 if wait_ready() else 1)

    print(f"kabumap 本番前の点検（{API}）\n")
    check_static_urls()
    if not check_server():
        return finish()
    pids = server_pids()
    before = outside_connections(pids)
    sets = demo_sets()
    comps1 = None
    for key in KEYS:
        if key not in sets:
            report(False, f"キー{key}のセット", "web/demo_sets.json にない")
            continue
        comps = check_set(key, sets[key])
        if key == "1":
            comps1 = comps
    if comps1:
        check_cards(comps1)
    after = outside_connections(pids)
    if not pids:
        report(False, "点検の間に外部への通信がない", "サーバーのプロセスが見つからない")
    else:
        gen = sorted(set(generated))
        report(not (before or after or gen), "点検の間に外部への通信がない",
               f"サーバーのプロセス {pids}" + (f"／外へのつながり：{sorted(set(before + after))}" if before or after else "")
               + (f"／キャッシュになく LLM を呼んだ {len(gen)}社" if gen else ""))
    finish()


def finish():
    ng = [r for r in results if not r[0]]
    print("\n" + ("すべて OK" if not ng else f"NG が {len(ng)}件あります"))
    sys.exit(1 if ng else 0)


if __name__ == "__main__":
    main()
