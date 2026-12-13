# わたしの上場企業マップ（仮称）

情報検索特論（植松先生）の自由課題。「検索＋LLM」を使ったアプリを作り、デモ付きで発表する。

- 発表：**12/16**（最大5分＋質疑3分、デモ必須、最終回に全員の無記名投票で優勝を決める）
- 提出：発表後に markdown を LETUS へ（プロダクト名／氏名と学籍番号／アイデア（目的）／工夫したところ・苦労したところ）
- レポート締切：**12/31 23:59:59**
- 画面とアルゴリズムの詳細 → `docs/design.md`、日程とタスク → `docs/plan.md`

## 授業の要件（必ず満たす）
1. **情報検索を自分で実装する**（授業で習った転置インデックス等）
2. **「ChatGPTに直接聞くだけでは、なぜ解決できないのか」に答えられる設計にする**
3. 発表で**デモ**を見せる
4. 「問題解決型」「データ活用型」「検索の速度・精度の向上（LLMの比較など研究的要素）」の1つ以上の工夫
5. オリジナリティ

## コンセプト
- 問題：大学生に株式投資は浸透していない。入り口が狭く、企業が自分ごとにならないから。聴衆は就活生。
- 解決：自分の「興味」から連想を3周広げ、有価証券報告書を検索して**自分の生活を支えている上場企業**を見つける。就活モードでは企業を業界に分けてランキングし、興味のある業界がわかる。
- つかみの一言：「あなたは今日、何社の上場企業に助けられましたか？」
- 質疑での一言：「ChatGPTはそれらしい会社名を返す。このアプリは根拠のある会社の一覧を返す。」

### ChatGPTとの違い（発表で使う）
| 観点 | ChatGPTに聞く | このアプリ |
|---|---|---|
| 根拠 | 出典なし | 全企業に有価証券報告書の引用と証券コード |
| 網羅性 | 有名企業を数社 | 対象全社を同じ基準でスコアづけ・順位づけ |
| 再現性 | 聞くたびに変わる | 同じ入力なら同じ結果、スコアの内訳を表示 |
| 数字の鮮度 | 学習時点で不正確になりがち | 最新の有価証券報告書（XBRL）から |
| 連想の理由 | 説明できない | 企業の文章で実際に共起した語（PRF） |
| 意外さ | 有名企業に寄る | 2〜3周先の素材・部品・物流企業まで届く |

## 体験の流れ（画面は水面のメタファー。詳細は docs/design.md）
1. 水面に浮かぶ自分 → 触れるとはじまる
2. 興味を泡として浮かべる（3〜5個）。生活／就活モードの切替
3. 自分にもう一度触れると、輪が1周ずつ広がり、各周の単語が輪に浮かぶ（3周）。「検索のなかみ」パネルで分かち書き→転置索引→BM25→PRF を見せる
4. 結果（生活）：外側に企業の灯り。「47社の上場企業が、あなたの毎日を支えている」。灯りを押すとカード
5. 結果（就活）：灯りが業界ごとに色分け、業界ランキング
6. 企業に潜る：道筋（あなた→…→企業）、事業の内容、売上の波（5年）、はたらく（平均年収など）、リスク、となりの灯り

## 技術構成
- OS：Windows（PowerShell）、エディタ：VS Code。プロジェクト：`%USERPROFILE%\dev\kabu-map`、仮想環境 `.venv`
- Python 3.11+ / requests / SudachiPy + sudachidict_core / FastAPI + uvicorn
- フロント：素の HTML・CSS・JavaScript（ビルドなし）。FastAPI から静的配信する
- LLM は**任意**（連想の比較と解説文のみ）。LLMなしでも全機能が動くこと

```
kabu-map/
├─ AGENTS.md / .env / .gitignore
├─ fetch_edinet.py        # EDINET → data/companies.jsonl（済）
├─ search/
│   ├─ tokenizer.py       # SudachiPy 分かち書き・正規化・ストップワード
│   ├─ index.py           # 転置インデックスの構築・保存・読込（自作）
│   ├─ bm25.py            # BM25（自作）
│   ├─ expand.py          # PRF による連想・3周の展開（自作）
│   └─ aggregate.py       # 企業スコア集計・業種ランキング
├─ build_index.py         # companies.jsonl → data/index.pkl
├─ api.py                 # FastAPI
├─ web/                   # index.html / style.css / app.js
├─ eval/                  # LLM連想 vs コーパス連想の比較（任意）
└─ docs/                  # design.md / plan.md / design-reference/
```

## 守ること
- **検索の中核（転置インデックス・IDF・BM25・PRF）は自作する。** Elasticsearch、Whoosh、rank_bm25、scikit-learn の TfidfVectorizer などの検索・スコアリング用ライブラリは使わない。外部ライブラリは分かち書き（SudachiPy）だけ
- 数式どおりの素直な実装にし、発表で説明できるようにする（パラメータは定数として上部にまとめる）
- APIキーは `.env` のみ。コードや Git に入れない。`data/` も Git に入れない
- 投資の売買推奨はしない。「企業を知る入口」という位置づけ
- 画面に出すダミーは「ダミー」と明示する
- コマンドは Windows PowerShell で動く形で示す（`.venv\Scripts\activate` など）
- 1日で終わる単位で小さく作り、毎回動作確認してから次へ進む

## データ（data/companies.jsonl、1行1社）
```json
{"edinet_code": "E0xxxx", "sec_code": "1234", "name": "株式会社〇〇", "industry": "化学",
 "doc_id": "S100XXXX", "period_end": "2026-03-31",
 "sections": {"business": "...", "risks": "...", "employees": "...", "policy": "...", "sales": "..."},
 "series": {"net_sales": [5年分 古い→新しい], "ordinary_income": [...], "profit": [...]},
 "avg_salary_yen": 8120000, "avg_tenure_years": 16.2, "avg_age": 41.3, "employees_single": 4120}
```
取得：`python fetch_edinet.py list` → `download --codelist EdinetcodeDlInfo.csv --codes my_codes.txt` → `parse`

## よく使うコマンド
```
.venv\Scripts\activate
pip install requests sudachipy sudachidict_core fastapi uvicorn
python build_index.py
uvicorn api:app --reload        # http://127.0.0.1:8000
```
