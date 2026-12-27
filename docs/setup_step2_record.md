# AI CleanGate セットアップ記録：Step 2（最小試作 MVP 構築・オフライン評価）

本ドキュメントは、[setup_step1_record.md](setup_step1_record.md) に続く **セットアップ Step 2（MVP の実装とエアギャップ環境へのオフライン搬入・評価）** の手順および記録である。

---

## 1. MVP 実装構成（すべてオフライン・CPU 動作）

| ファイル / ディレクトリ | 役割 |
| :--- | :--- |
| [app.py](../app.py) | Streamlit ローカル Web UI（極限シンプル 1 画面・詳細モーダル・設定モーダル・変換結果の控えめ表示） |
| [src/config.py](../src/config.py) | ローカル `DATA/` パス定義、フォルダ不問 USB 自動探索（`find_usb_mounts`）、出力フォルダ定義 |
| [src/loaders.py](../src/loaders.py) | `.txt` / `.csv` / `.docx` / `.xlsx` / `.pdf` 抽出、Shift-JIS ➔ UTF-8 / CRLF ➔ LF 自動変換・判定、`UTF-8 (BOM なし)・LF` 出力 |
| [src/anonymizer.py](../src/anonymizer.py) | `Presidio` + `spaCy (ja_core_news_md)` + 日本語正規表現 + 地元辞書、一貫タグ置換 |
| [src/rechecker.py](../src/rechecker.py) | 独立した正規表現＋地元辞書＋敬称チェックによる出力前再検査 |
| [src/audit_log.py](../src/audit_log.py) | SQLite 監査ログ（本文非保存、SHA-256・件数・再検査警告数・承認状態・処理時間記録） |
| [src/pipeline.py](../src/pipeline.py) | `01_RawData` ➔ `02_Processing` ➔ `03_Anonymized` ➔ `04_CleanData` / `05_Error_Files` フロー |
| [config/local_dictionary.json](../config/local_dictionary.json) | 地元固有表現・要注意語句辞書（Web UI からも追記可能） |
| [scripts/launch-cleangate-ui.sh](../scripts/launch-cleangate-ui.sh) | `.venv` の Streamlit をローカル限定（`127.0.0.1:8501`）で起動し Firefox で開くランチャー |
| [scripts/desktop/cleangate-ui.desktop](../scripts/desktop/cleangate-ui.desktop) | サイドバー登録用の「AI CleanGate」起動アイコン |
| [tests/sample_data/](../tests/sample_data/) | 日本語ダミー相談記録（`.txt`）・日報（`.csv`） |
| [tests/test_mvp.py](../tests/test_mvp.py) | `pytest` 用ユニットテスト |

---

## 2. 評価機（Ubuntu・エアギャップ ON）へのオフライン搬入・起動手順（※Step 2 当時の旧手順記録）

> [!WARNING]
> **現行運用では本セクションの旧手動コピー手順（`git bundle` ＋ `cp -r ... config ...`）は使用しないでください。**
> `config/` を丸ごと上書きすると既存の `config/local_dictionary.json` および `config/plan_policy.json` が破壊され、さらに `assets/`・`requirements.txt`・`RELEASE_INFO.txt` も反映されません。
> **現行の標準更新手順は `.\cleangate-bundle.bat` および `bash ~/ai-cleangate/cleangate-install.sh`** です（正本：[specs/data_exchange_spec.md](../specs/data_exchange_spec.md) §4 / [docs/ubuntu_install_guide.md](ubuntu_install_guide.md) §8）。以下は Step 2 実施当時（v0.5.0 前後）の履歴記録として保持しています。

### 2.1 Windows 側（バンドル作成またはコピー）
1. リポジトリの変更をコミット後、USB メモリ（`exFAT`）の `UPDATE\` にバンドルを作成：
   ```powershell
   git bundle create E:\UPDATE\ai-cleangate.bundle --all
   ```

### 2.2 Ubuntu 側（`cleangate-airgap on` のまま実行）
1. USB を挿してマウント後、バンドルからコードを展開し既存の `~/ai-cleangate/`（`.venv/` 保持）へ反映：
   ```bash
   git clone /run/media/$USER/*/UPDATE/ai-cleangate.bundle ~/ai-cleangate-repo
   cp -r ~/ai-cleangate-repo/{app.py,src,config,scripts,tests,pyproject.toml,.streamlit} ~/ai-cleangate/
   ```
2. ユニットテストの実行（`Presidio` + `ja_core_news_md` 含むフル環境確認）：
   ```bash
   cd ~/ai-cleangate
   source .venv/bin/activate
   pytest -v tests/test_mvp.py
   ```
3. サイドバーへ「AI CleanGate」起動アイコンを登録：
   ```bash
   bash ~/ai-cleangate/scripts/install-desktop-shortcuts.sh
   ```
4. 以降は端末を開かず、サイドバーの **「AI CleanGate」アイコンをクリック** するだけで Firefox 上にローカル Web UI が起動する。

---

## 3. 実機検証チェックリスト（実施後に記録）

- [x] `pytest -v tests/test_mvp.py` が評価機 `.venv` 上で全件 PASS する（5 passed 確認済み、v0.5.0 では 14 テストへ拡充）
- [x] サイドバーの「AI CleanGate」アイコンクリックで Firefox に画面が表示される
- [x] `tests/sample_data/dummy_consultation_01.txt` の匿名化・再検査 PASS を実機で確認済み（`ae35405` ハイブリッド検出修正後）
- [x] 50 件評価データセット（`tests/eval_dataset_50.json`）による定量測定を実機で完了（下記 §4 参照）
- [x] v0.5.0 新 UI にて 5 形式サンプル（`sample_01`〜`sample_05`）および Shift-JIS/CRLF（`sample_06`）の変換表示を確認する
- [x] USB 直下 `安全化済み/` への出力および `UTF-8 (BOM なし)`・`LF` を実機で確認する

---

## 4. 定量評価結果（仕様書 8.2：50 件評価データセット実測）

- **実施日時**: 2026-12-12
- **スクリプト / データ**: [scripts/benchmark_50.py](../scripts/benchmark_50.py) / [tests/eval_dataset_50.json](../tests/eval_dataset_50.json)（50 件 / 4,574 文字）

### 4.1 Ubuntu 評価機（本番相当 CPU 構成：`iiyama NS70MU` / Core i7-1165G7）

| 項目 | 実測値 |
| :--- | :--- |
| **動作エンジン** | `presidio+spacy(ja_core_news_md)+regex+dict` |
| **検出漏れ率 (FNR)** | **`0.43%`** (`1 / 235`) |
| **再検査後 実効漏れ率** | **`0.43%`**（再検査警告による追加捕捉 `0` 件） |
| **誤検出率 (FPR)** | **`0.0%`** (`0 / 125`) |
| **CPU 処理時間（合計）** | **`282.36 ms`** |
| **CPU 処理時間（平均 / 中央 / p95）** | **`5.65 ms/件`** / **`5.47 ms/件`** / **`7.22 ms/件`** |
| **検出漏れ内訳** | `EVAL-17: 山崎剛`（未捕捉 1 件のみ） |

### 4.2 参考：Windows 開発機（ルールベース＋地元辞書フォールバック）

| 項目 | 実測値 |
| :--- | :--- |
| **動作エンジン** | `regex+dict_fallback(no_presidio)` |
| **検出漏れ率 (FNR)** | `17.02%` (`40 / 235`) ／ 再検査後 実効 `14.89%`（敬称付き 5 件を捕捉） |
| **誤検出率 (FPR)** | `0.0%` (`0 / 125`) |
| **CPU 処理時間（合計 / 平均 / p95）** | `3.43 ms` / `0.07 ms/件` / `0.11 ms/件` |

> **所見**: 日本語 NER（`ja_core_news_md`）の併用により検出漏れ率は `17.02%` ➔ `0.43%` へ大幅に低減し、CPU のみで 50 件を約 0.28 秒で処理できた。一方で 1 件（`山崎剛`）の取りこぼしが発生したため、「自動チェック通過ファイルでも詳細画面で目視確認・手動修正できる」設計の妥当性が実測により裏付けられた。

---

## 5. 第1フェーズ完了判定と第2段階（Ollama + Gemma 4）の適用例

実機検証（Step 1・Step 2）の完了を受け、次段階の方針を以下の通り整理した。

- **OCR（スキャン PDF・画像対応）**: **不要**（テキスト抽出対象のみで運用を進める）
- **第2段階（Ollama + Gemma 4）**: 試作・評価を実施する（まずは評価機 `iiyama NS70MU` の CPU 環境で品質・処理時間を実測し、専用 GPU 機の要否を判断する）

### 5.1 第1段階と第2段階（Ollama + Gemma 4）の対応範囲比較

第1段階（Presidio ＋ `ja_core_news_md` ＋ 正規表現 ＋ 地元辞書）が**「単語・定型パターンの機械的なタグ置換」**を担うのに対し、第2段階は**「文脈や意味を理解した書き換え（抽象化）」**を行う。

| パターン | 原文の例 | 第1段階（現状）の限界 | 第2段階（Ollama + Gemma 4）の出力例 |
| :--- | :--- | :--- | :--- |
| **1. 固有名詞以外の「状況・エピソード」からの再識別防止** | 「駅前の**赤い屋根のパン屋**で働いていた」「**〇〇病院の整形外科**に入院」 | 施設名や店名が辞書になければ**そのまま素通り**し、地元住民なら個人を特定できてしまう | 「**市内の商業店舗**で勤務」「**医療機関**に通院」へ抽象化し、支援文脈だけを残す |
| **2. 分析価値を残した「年代・属性」への丸め** | 「山田さん（**72歳**・1954年4月生）は**〇〇病**を患い、娘の**花子**から相談…」 | 年齢や希少疾患は素通り。生年月日は `[JP_DATE_001]` に消え、**「70代」という分析用属性が失われる** | 「**70代男性（A氏）・持病あり**。**家族（B氏）**から相談あり」（仕様書 5.2 準拠） |
| **3. 登場人物の「役割」を保った仮名化** | 「相談者の**佐藤**と、支援員の**鈴木**と、紹介元の**高橋課長**で面談」 | すべて `[PERSON_001]` `[PERSON_002]` `[PERSON_003]` になり、**誰が相談者で誰が職員か区別しづらい** | 「**[相談者A]**と、**[支援員1]**と、**[関係機関担当者]**で面談」と役割を保持 |
| **4. 勤務先・学校名の「業種・規模」への変換** | 「**六甲ロジスティクス有限会社**を退職後、**県立〇〇高校**の事務に応募」 | 辞書外の中小企業は素通りするか `[ORG_001]` となり、**業種・規模の傾向分析ができなくなる** | 「**[地元中小運送業]**を退職後、**[公立学校]**の事務に応募」へ意味変換 |
| **5. ひらがな・通称・文脈依存の取りこぼし補完** | 「きのう、**ひまわり**で**やまだくん**と面談した」 | ひらがな人名や事業所愛称は NER・正規表現でほぼ拾えず**素通り**しやすい | 前後の文脈（「面談した」「〜くん」）から人名・施設と判断し `[知人]` 等へ置換 |

---

## 6. 第2段階アーキテクチャ方針・設計記録（2026-12-13）

### 6.1 基本思想：安全環境先行と「単一標準ゲート」

- **基本方針**: 利活用の方法が先にあるのではなく、**「先に安心して AI を利用できる安全な環境を整える」**。業務における人と AI の協働の進化に応じて活用方法は変化するため、用途ごとに人間が処理モードを選び分けるのではなく、**「CleanGate を通せば将来のどんな AI 活用にも安心して使える安全データになる」**という単一の標準ゲートを確立する。
- **標準パイプライン**:
  1. **第 1 段階（CPU・約 5.6 ms/件）**: Presidio + `ja_core_news_md` + 正規表現 + 地元辞書による定型 PII・地元固有名詞の一次遮断（絶対的な防壁）。
  2. **第 2 段階（Ollama + Gemma 4）**: 文脈からの再識別リスクの抽象化と、分析に耐える文脈・構造の保持（二次防壁）。大量投入時も現場を止めないよう非同期の順次処理とする。
  3. **第 3 段階（独立再検査 ＋ 目視確認 ＋ 監査ログ）**: 別方式の機械再検査と人間による最終承認・証跡記録。

### 6.2 将来の活用進化に備える設計ポイント

1. **匿名化プロファイル（プロンプト）の外出し**
   - 第 2 段階の加工方針をコードにハードコードせず、外部設定（プロファイル）として差し替え可能な構造とする。
   - 初期標準は仕様書 §5.2 準拠の「課題・介入・変化を論理整理する形式」としつつ、将来の協働の進化（例：「原文の段落構造を保った書き換え」「CSV/表形式の構造維持」等）に合わせて出力粒度を柔軟に育てられるようにする。
2. **25 万円クラス機（RAM 32GB / VRAM 8GB）での安定運用設計**
   - 第 1・第 3 段階は CPU のみで極めて軽量に動作するため、VRAM 8GB はすべて第 2 段階（Ollama）に専念させる（Ubuntu デスクトップ描画は内蔵 GPU 側に逃がす構成を想定）。
   - CPU 実測（`iiyama NS70MU`・短文プロンプト 4 パターン）では、`eval rate` が `5.60 〜 29.26 tokens/s` であり、所要時間の多く（`734 〜 3,243 tokens`）を `Thinking` が占めることを確認した。本番実装および評価ベンチマーク（[scripts/benchmark_llm.py](../scripts/benchmark_llm.py) / [tests/eval_300_txt/](../tests/eval_300_txt/)）では **`"think": false` 制御**を前提としてモデルサイズ・速度・品質を評価する。
