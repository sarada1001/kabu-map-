# kabumap（カブマップ）

**日常があなたを株主へ**

> あなたは今日、何社の上場企業に助けられましたか？

身近な言葉（「おにぎり」「コーヒー」「うどん」など）から連想を3周広げ、有価証券報告書を全文検索して、**自分の毎日を支えている上場企業**を見つけるアプリです。
就活で企業研究を始めた大学生が「この会社の株主になってみたい」と思う**きっかけ**をつくることを目的にしています（銘柄の推奨や売買の推奨はしません）。

情報検索特論（2026年度）の自由課題として制作しました。

## デモ

<!-- GitHub の編集画面で動画ファイルをここにドラッグ＆ドロップすると、再生できる形で埋め込まれます -->
https://github.com/user-attachments/assets/（デモ動画のURL）

## ChatGPT に聞くのと何が違うか

| 観点 | ChatGPT に聞く | kabumap |
|---|---|---|
| 根拠 | 出典なし | 全企業に有価証券報告書の引用と証券コード |
| 網羅性 | 有名企業を数社 | 対象の全社を同じ基準でスコアづけ・順位づけ |
| 再現性 | 聞くたびに変わる | 同じ入力なら同じ結果。スコアの内訳を表示 |
| 数字の鮮度 | 学習時点で古くなりがち | 最新の有価証券報告書（XBRL）から |
| 連想の理由 | 説明できない | 企業の文章で実際に共起した語（PRF） |
| 意外さ | 有名企業に寄る | 2〜3周先の素材・部品・物流企業まで届く |

「ChatGPT はそれらしい会社名を返す。kabumap は根拠のある会社の一覧を返す。」

## しくみ

![全体の流れ](docs/architecture.png)

**事前に1回だけ**
1. EDINET API v2 から有価証券報告書を取得（580社）
2. SudachiPy で分かち書きし、転置インデックスを作る

**入力のたびに**
1. **入力**：身近な言葉を3〜5個
2. **検索**：言葉ごとに BM25 で全社を順位づけ
3. **連想（擬似適合フィードバック／PRF）**：上位10社を「当たり」とみなし、そこに共通する特徴語で検索し直す。これを3周くり返し、遠い言葉ほど重みを下げる（1.0 → 0.6 → 0.36 → 0.216）
4. **集計**：言葉ごとの点を 0〜1 にそろえて重みつきで合計 → 会社ランキング／業界ランキング（上位5社の平均）
5. **LLM（RAG）**：BM25 で選んだ有報の文だけを根拠に企業の説明文を作り、数字・根拠番号・禁止語をプログラムで検証する。キーがない・失敗したときは有報の文をそのまま出す
6. **画面**：水面に輪が広がり、会社が灯りとして浮かぶ。「会社で見る／業界で見る」を切り替え、企業を選ぶと道筋・事業の説明・売上の推移・平均年収・リスクなどを表示

**検索の中核（転置インデックス・IDF・BM25・PRF）はすべて自作**です。検索・スコアリング用のライブラリ（Elasticsearch、rank_bm25、scikit-learn など）は使っていません。外部ライブラリは分かち書きの SudachiPy だけです。

アルゴリズムと画面の詳細は [docs/design.md](docs/design.md) にあります。

## 構成

```
kabu-map/
├─ fetch_edinet.py        # EDINET → data/companies.jsonl
├─ build_index.py         # companies.jsonl → data/index.pkl
├─ search/
│   ├─ tokenizer.py       # SudachiPy 分かち書き・正規化・ストップワード
│   ├─ index.py           # 転置インデックス（自作）
│   ├─ bm25.py            # BM25（自作）
│   ├─ expand.py          # PRF による連想・3周の展開（自作）
│   ├─ aggregate.py       # 企業スコア集計・業界ランキング
│   └─ explain_llm.py     # 企業の説明文（RAG＋検証＋キャッシュ）
├─ api.py                 # FastAPI
├─ web/                   # 素の HTML / CSS / JavaScript（ビルドなし）
├─ eval/                  # 索引の設定・連想方式・RAG の比較実験
└─ docs/                  # 設計・計画
```

## 動かし方（Windows PowerShell）

Python 3.11 以上が必要です。

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install requests sudachipy sudachidict_core fastapi uvicorn
```

`.env` をつくります（Git には入れません）。

```
EDINET_API_KEY=xxxxxxxx          # EDINET API のキー（データ取得に必要）
OPENAI_API_KEY=xxxxxxxx          # 任意。なくても全機能が動く
OPENAI_BASE_URL=https://openrouter.ai/api/v1
OPENAI_MODEL=xxxxxxxx
```

LLM は OpenAI 互換の API なら切り替えて使えます。

データを取得して索引を作り、サーバーを起動します。

```powershell
python fetch_edinet.py list
python fetch_edinet.py download --codelist EdinetcodeDlInfo.csv --codes my_codes.txt
python fetch_edinet.py parse
python build_index.py
uvicorn api:app --reload
```

http://127.0.0.1:8000 を開きます。`EdinetcodeDlInfo.csv` は EDINET のサイトからダウンロードしてください。`data/` は容量と再配布の都合でリポジトリに含めていません。

## 注意

- 投資の勧誘や売買の推奨を目的としたものではありません。企業を知る入口としてお使いください。
- 企業の情報は EDINET で公開されている有価証券報告書にもとづきます。
