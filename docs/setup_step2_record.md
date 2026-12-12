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

## 2. 評価機（Ubuntu・エアギャップ ON）へのオフライン搬入・起動手順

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
- [ ] v0.5.0 新 UI にて 5 形式サンプル（`sample_01`〜`sample_05`）および Shift-JIS/CRLF（`sample_06`）の変換表示を確認する
- [ ] USB 直下 `安全化済み/` への出力および `UTF-8 (BOM なし)`・`LF` を実機で確認する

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
