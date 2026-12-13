# kabumap（カブマップ）

- プロダクト名：**kabumap**／キャッチコピー：**日常があなたを株主へ**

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
**就活で企業研究を始めた大学生に、自分の毎日を支えている上場企業を見せて、「この会社の株主になってみたい」と思うきっかけを作るアプリ。**
- 問題：大学生に株式投資は浸透していない。入り口が狭く、企業が自分ごとにならないから。就活の企業研究でも、知っている有名企業しか見えていない。聴衆は就活生。
- 解決：興味もやりたいことも同じ「泡」として浮かべ、連想を3周広げ、有価証券報告書を検索して**自分の毎日を支えている上場企業**を見つける。結果は毎回「会社の一覧」と「業界のランキング」の両方を出し、最後に「会社で見る／業界で見る」を切り替えるだけ（モードの区別はない）。
- 「株主になってみたい」は、企業を自分ごとにする**きっかけ**まで。銘柄をすすめたり、売買を推奨したりはしない。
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
2. 興味でも、やりたいことでも、泡として浮かべる（3〜5個。入力は1種類）
3. 自分にもう一度触れると、輪が1周ずつ広がり、各周の単語が輪に浮かぶ（3周）。「検索のなかみ」パネルで分かち書き→転置索引→BM25→PRF を見せる
4. 結果：外側に企業の灯り。「47社の上場企業が、あなたの毎日を支えている」。「会社で見る／業界で見る」を切り替える
   - 会社で見る：灯りを押すとカード（社名・業種・道筋・根拠の文）
   - 業界で見る：灯りが業界ごとに色分けされ、業界ランキング（上位5社の平均）
5. 企業に潜る：道筋（あなた→…→企業）、なにをしている会社か（RAG の説明文と根拠）、売上の波（5年）、はたらく（平均年収など）、リスク、となりの灯り

## 技術構成
- OS：Windows（PowerShell）、エディタ：VS Code。プロジェクト：`%USERPROFILE%\dev\kabu-map`、仮想環境 `.venv`
- Python 3.11+ / requests / SudachiPy + sudachidict_core / FastAPI + uvicorn
- フロント：素の HTML・CSS・JavaScript（ビルドなし）。FastAPI から静的配信する
- LLM の位置づけ：**企業の説明文の生成（RAG・必須）**と、**連想の比較（任意）**。説明文は検索で引いた有報の文だけを根拠にし、数字と根拠の番号をプログラムで検証する（docs/design.md 1-6）
- LLM は `.env` の `OPENAI_API_KEY`・`OPENAI_BASE_URL`・`OPENAI_MODEL` で切り替える（OpenAI 互換の API。接続先の例：OpenRouter `https://openrouter.ai/api/v1`）。キーがない・失敗したときは有報の文をそのまま出すので、LLMなしでも全機能が動くこと

```
kabu-map/
├─ CLAUDE.md / .env / .gitignore
├─ fetch_edinet.py        # EDINET → data/companies.jsonl（済）
├─ search/
│   ├─ tokenizer.py       # SudachiPy 分かち書き・正規化・ストップワード
│   ├─ index.py           # 転置インデックスの構築・保存・読込（自作）
│   ├─ bm25.py            # BM25（自作）
│   ├─ expand.py          # PRF による連想・3周の展開（自作）
│   ├─ aggregate.py       # 企業スコア集計・業種ランキング
│   └─ explain_llm.py     # 企業の説明文（RAG：BM25で選んだ5文だけを根拠にLLMが言い換え・検証・キャッシュ）
├─ build_index.py         # companies.jsonl → data/index.pkl
├─ api.py                 # FastAPI
├─ start_demo.bat         # 発表用：ダブルクリックでサーバー起動→準備を待つ→ ?pitch=1 を全画面で開く（Shift_JIS で保存）
├─ check_demo.py          # 本番前の点検（キャッシュ・応答・外部通信）
├─ web/                   # index.html / style.css / app.js / fonts（Zen Maru Gothic。外部のフォントは読まない）
├─ eval/                  # 索引の設定の比較、RAGの試し、LLM連想 vs コーパス連想の比較（任意）
└─ docs/                  # design.md / plan.md / design-reference/
```

## 守ること
- **返答は日本語**で書く（コードのコメント・ドキュメントも日本語）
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
python check_demo.py            # 本番前の点検（サーバーを起動してから。OK / NG）
```
