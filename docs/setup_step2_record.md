# AI CleanGate セットアップ記録：Step 2（最小試作 MVP 構築・オフライン評価）

本ドキュメントは、[setup_step1_record.md](setup_step1_record.md) に続く **セットアップ Step 2（MVP の実装とエアギャップ環境へのオフライン搬入・評価）** の手順および記録である。

---

## 1. MVP 実装構成（すべてオフライン・CPU 動作）

| ファイル / ディレクトリ | 役割 |
| :--- | :--- |
| [app.py](../app.py) | Streamlit ローカル Web UI（USB 取込・一括匿名化・並列目視確認・手動修正・承認/隔離・辞書・監査ログ） |
| [src/config.py](../src/config.py) | `DATA/01_RawData` 〜 `05_Error_Files` パス定義、USB 自動探索（`/run/media/$USER/` 等） |
| [src/loaders.py](../src/loaders.py) | `.txt` / `.csv` / `.docx` / `.xlsx` / テキスト `.pdf` 抽出、`UTF-8 (BOM なし)・LF` 出力 |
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

- [x] `pytest -v tests/test_mvp.py` が評価機 `.venv` 上で全件 PASS する（5 passed 確認済み）
- [x] サイドバーの「AI CleanGate」アイコンクリックで Firefox に画面が表示される
- [x] `tests/sample_data/dummy_consultation_01.txt` の匿名化・再検査 PASS を実機で確認済み（`ae35405` ハイブリッド検出修正後）
- [ ] `dummy_daily_report.csv` 等の別形式・目視承認 ➔ `04_CleanData` 出力を確認する
- [ ] USB（`DATA/01_RawData` ➔ `DATA/04_CleanData`）の取込・書き出しが画面上から完結する
- [ ] 出力ファイルが `UTF-8 (BOM なし)`・`LF` になっている
