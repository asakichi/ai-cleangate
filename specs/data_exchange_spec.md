# Windows（業務用PC）⇔ Ubuntu（データ安全化PC）データ受け渡し・コード更新仕様

本ドキュメントは、AI CleanGate（ゾーン2：物理的エアギャップ環境）と業務用 PC（ゾーン1：Windows）の間で、USB メモリを介して安全にデータを搬入・搬出する手順、およびプログラム・設定ファイルをオフラインで更新反映する標準仕様を定める。

---

## 1. 媒体・フォーマット・文字コード規定

| 項目 | 規定値 | 理由・補足 |
| :--- | :--- | :--- |
| **受け渡し手段** | USB メモリ（物理搬送） | データ安全化 PC（Ubuntu）は有線／無線の通信経路を完全遮断しているため |
| **ファイルシステム** | **`exFAT`** | Windows / Ubuntu 双方で標準読み書き可能、4GB 超ファイル対応、NTFS の Read-Only 化トラブル回避 |
| **文字コード** | **`UTF-8`（BOM なし）**（例外：監査・辞書 CSV は `UTF-8 BOM 付き`） | Python / Linux ツールでのパースエラー（`\ufeff` 混入）防止。ただし Windows Excel で直接開く監査提出 CSV（`audit_log_*.csv`）および辞書棚卸し CSV（`dictionary_*.csv`）のみ `utf-8-sig`（BOM 付き）を例外規定とする |
| **改行コード** | **`LF`（`\n`）** | シェルスクリプト・Python / Linux 環境での誤動作防止（※Windows 配布生成スクリプト `scripts/*.ps1` のみ `GEMINI.md` に従い UTF-8 BOM 付きを許可） |

> [!NOTE]
> `exFAT` 上では Linux の実行権限（`chmod +x`）は保持されないため、スクリプトやプログラムは USB 上から直接実行せず、必ず Ubuntu 側のローカルディレクトリへコピーしてから実行する。
> 搬入する入力ファイル（`.txt` / `.csv`）については、[src/loaders.py](../src/loaders.py) が **UTF-8 (BOM 付き) → UTF-8 → Shift-JIS (`cp932`)** の順で自動判定し、`CRLF` / `CR` / 混在改行を `LF` へ正規化して取り込む（`.docx` / `.xlsx` / `.pdf` のテキスト抽出にも対応）。
> また、本仕様で規定する「データ受け渡し用 USB（`exFAT`）」とは別に、OS 起動時の LUKS 自動復号に使用する **起動鍵 USB（`ext4` / `LABEL=CG_BOOTKEY`、生涯オフライン専用・オンライン Windows PC 接続厳禁）** は物理的に別媒体として厳格分離する（詳細：[docs/ubuntu_install_guide.md](../docs/ubuntu_install_guide.md) §8.5）。起動鍵 USB には `udev` ルール（`UDISKS_IGNORE=1`）が適用されるため、OS 起動後は自動マウント・デスクトップ表示・AI CleanGate の USB 一覧から完全除外される。
> キオスク専用機モード（[kiosk_spec.md](kiosk_spec.md)）では、承認済みデータ交換 USB のみ USBGuard（`cleangate-usbguard`：`VID:PID`＋固有シリアル＋純粋マスストレージ `08:06:50` / USB 3.0 UASP `08:06:62` の厳密集合一致検証）で許可され、専用 `udev`＋`systemd` により `/run/cleangate-usb/<LABEL>` へ `streamlit-svc` 専用権限（`noexec,nosuid,nodev,fmask=0077,dmask=0077`）で自動マウントされる。取り外しはアプリ UI の「⏏️ USB を安全に取り外す」（初期／追加の USB 選択画面右上・USB 空画面・保存完了画面の 3 か所、`cleangate-privd` 経由）から実行する。

---

## 2. フォルダ構成（USB 側のフォルダ前提撤廃と Ubuntu 内部領域の分離）

### 2.1 USB メモリ側（フォルダ前提なし・自動出力）

利用者に事前のフォルダ作成や配置ルールを課さないよう、**USB メモリ上のフォルダ構成は不問**とする。

- **入力（搬入）**: USB 内のどの場所（直下・任意のサブフォルダ）にあるファイルでも、初期画面・追加画面の **USB 内ファイル直接選択 UI**（フォルダ絞り込み・一括選択・番号範囲選択・個別チェック対応。出力フォルダ `安全化済み/`・`要確認_隔離/`・`監査ログ_出力/`・`辞書_出力/`・`バックアップ_出力/`・`UPDATE/`・隠し要素および `UDISKS_IGNORE=1` 対象の起動鍵 USB は自動除外）から直接読み込める。
- **出力（搬出・自動生成）**: 保存時にアプリが USB 直下へ以下のフォルダを自動作成して書き出す（事前の初期化スクリプト実行は不要）。

```text
USB:/
├── 安全化済み/           # 【自動作成・搬出・実装済み】目視確認・自動チェック済みの安全データ（<元名>_安全化.txt）
├── 要確認_隔離/          # 【自動作成・隔離・実装済み】詳細画面で「問題あり（隔離）」または読み取り失敗した調査用ファイル
├── 監査ログ_出力/        # 【自動作成・管理者専用・実装済み】監査提出用 CSV (utf-8-sig) ＋ 改ざん検証レポート TXT（audit_and_auth_spec.md §4.5）
├── 辞書_出力/            # 【自動作成・管理者専用・実装済み】育成辞書の棚卸し・拠点展開用 CSV / JSON / .cgdict（機密警告確認＋再認証付き）
└── バックアップ_出力/    # 【自動作成・管理者専用・実装済み】故障BCP・5年後移行用 暗号化バックアップ (.cgbackup) ＋ .sha256（audit_and_auth_spec.md §8.5）
```

> [!NOTE]
> `監査ログ_出力/`・`辞書_出力/`・`バックアップ_出力/` は管理者（`admin`）がそれぞれのエクスポート・バックアップ機能を実行した際のみ自動生成される（一般業務の匿名化保存では生成されない）。また、保守管理者（`cg-admin`）がキオスク保守・診断スクリプトを実行した際は、接続中 USB へ保守用レポートフォルダ（`KIOSK_AUDIT_REPORT/`・`KIOSK_SETUP_REPORT/`・`KIOSK_IME_REPORT/`・`KIOSK_PREP_REPORT/`）が自動作成される。オフライン専用端末としての運用徹底のため、UI 上の PC 直接ダウンロード画面は廃止し、USB 未接続時は USB を再接続のうえ「USB を再検出」して保存する仕様とする（過去バージョンの `APPROVE_DOWNLOAD` 監査ログ表示互換のみ維持）。USB 探索・デーモン接続・通信状態テスト用の環境変数オーバーライドとして `CLEANGATE_USB_ROOT` / `CLEANGATE_USB_MOUNT_BASE` / `CLEANGATE_PRIVD_SOCKET` / `CLEANGATE_FORCE_NET_STATUS` を備える（[src/config.py](../src/config.py) / [src/network_status.py](../src/network_status.py)）。詳細は [audit_and_auth_spec.md](audit_and_auth_spec.md) および [database_spec.md](database_spec.md) を参照。

### 2.2 Ubuntu 本体側（LUKS 暗号化ローカルディスク内の内部作業・永続領域）

Ubuntu 内のローカル作業ディレクトリ（キオスク専用機モード：`/var/lib/cleangate/DATA/`［`streamlit-svc:streamlit-svc 0700`］、アプリ本体は `/opt/ai-cleangate/`［`root:root` 読み取り専用］／通常デスクトップ構成：`~/ai-cleangate/DATA/`）は、**利用者には見せない裏側の安全な処理パイプライン領域（5 フォルダ）**と、**永続管理 DB 領域（`db/`）**で構成する。

```text
~/ai-cleangate/DATA/
├── 01_RawData/       # 【内部一時・実装済み】画面投入直後の生データ一時領域（処理後即消去）
├── 02_Processing/    # 【内部一時・実装済み】処理中コピー・メタ・mappings/*.mapping.json・手動修正ドラフト保護 (*.draft.json)（承認・隔離・破棄・例外時に即消去）
├── 03_Anonymized/    # 【内部一時・実装済み】仮匿名化済み・詳細確認／手動修正中（保存・隔離・破棄時に即消去）
├── 04_CleanData/     # 【後方互換・実装済み】承認済み一時領域
├── 05_Error_Files/   # 【内部隔離・実装済み】読み取り失敗・手動隔離ファイルの一時保管領域
└── db/               # 【永続管理・実装済み】用途別 2DB 分離（audit.db：監査・認証5テーブル［追記専用］／dictionary.db：マスタ＋育成辞書・カスタムカテゴリ・敬称チェック誤検出除外4テーブル／_pre_restore_backups/）
```

**データフロー**：`USB（任意フォルダ）` ➔（USB 内ファイル直接選択）➔ `Ubuntu 内部処理・自動匿名化` ➔（2 ペイン確認・要確認左右連動ジャンプ／手動修正）➔ `USB:/安全化済み/`（完了と同時に Ubuntu 内部の一時生データ・仮匿名化ファイル・対照表 `mappings/*.mapping.json` を自動消去）

---

## 3. セキュリティ運用ルール（USB とローカル領域の分離）

[匿名化サーバー（AI安全活用基盤／AI CleanGate）.txt](匿名化サーバー（AI安全活用基盤／AI%20CleanGate）.txt)（§6.2 データの分離保管・暗号化とライフサイクル管理）および [audit_and_auth_spec.md](audit_and_auth_spec.md) に基づき、情報漏洩・持ち出し事故を防ぐため以下を徹底する。

1. **USB 媒体上の元データ（生データ）の扱い**：
   - 意図しない消失による現場混乱を防ぐため、保存後の USB 内元ファイル自動削除は**既定 OFF**とする。
   - 厳格運用が必要な場合は、画面右上「⚙️ 管理・保守 ➔ 動作設定・隔離」で「保存後、USB 内の元ファイルを自動削除する」を ON にできる（ON 時は、保護対象の 10 フォルダ［`安全化済み` / `要確認_隔離` / `監査ログ_出力` / `辞書_出力` / `バックアップ_出力` / `辞書_更新` / `UPDATE_DICT` / `UPDATE` / `04_CleanData` / `05_Error_Files`］および隠しディレクトリを除外したうえで、接続中 USB 内から**ファイル名かつ SHA-256 ハッシュが完全一致する元ファイルのみ**を安全に削除する）。
2. **中間データの外部持ち出し禁止**：
   - `02_Processing`（`mappings/` 対照表含む）および `03_Anonymized` は、原則として **Ubuntu 本体（LUKS 暗号化ディスク内）のローカル作業領域** でのみ扱う。
   - 搬出先 `USB:/安全化済み/` には、自動チェックまたは人間による目視確認を通過した匿名化済みデータのみを書き出す（エラー調査が必要な場合のみ設定画面または完了画面から `USB:/要確認_隔離/` へ書き出す）。
3. **処理済みローカル元データ・対照表の自動消去**：
   - `USB:/安全化済み/` への保存、隔離、やり直し破棄、および処理中例外時のすべてにおいて、Ubuntu 内部の処理済み元データコピー・メタ JSON・仮匿名化ファイル・平文 PII 対照表（`02_Processing/mappings/{item_id}.mapping.json`）は自動消去される。
4. **専用 USB メモリの利用**：
   - 本番運用時は組織が管理・承認した暗号化機能付き専用 USB メモリのみを使用する。
5. **管理データ出力（監査ログ・育成辞書・BCP バックアップ）の保護運用（実装済み）**：
   - `USB:/監査ログ_出力/`・`USB:/辞書_出力/`・`USB:/バックアップ_出力/` への書き出しおよび取り込みは**管理者（`admin`）専用**とし、全操作を監査ログへ記録する。
   - **育成辞書（`USB:/辞書_出力/`）**には職員名・取引先名等の機密語句が含まれるため、出力前に機密警告確認＋管理者 PIN 再認証を必須とし、組織承認の暗号化 USB 以外への持ち出しを禁止する（任意で `.cgdict` パスフレーズ暗号化出力に対応）。更新辞書パック自動検出時は `辞書_更新` / `UPDATE_DICT` / `UPDATE` / `辞書_出力` / USB 直下の `.json`＋`.sha256` を探索する。
   - **故障 BCP・5 年後移行用バックアップ（`USB:/バックアップ_出力/`）**は `sqlite3.Connection.backup()` による一貫性スナップショットをパスフレーズ（12〜256 文字）暗号化アーカイブ（`.cgbackup`）＋ `.sha256` として出力し、復号パスフレーズは USB 媒体とは分離してオフライン金庫等で厳重保管する。

---

## 4. コード・設定ファイルのオフライン更新反映手法

評価検証機・本番機（ゾーン2）に **SSH 鍵や GitHub アクセストークン（PAT）等の認証情報を残さず**、かつエアギャップ状態（`cleangate-airgap on`）を維持したままプログラムを更新するため、コード反映は以下のオフライン手法で行う。

> [!IMPORTANT]
> 業務データ受け渡し用の領域（`DATA/`）とプログラム更新用ファイルは混同しないよう、別 USB または USB 内の別フォルダ（例：`UPDATE/`）で管理する。

### 手法 A：ホワイトリスト配布アーカイブによるオフライン更新（推奨・標準）

営業資料・スクリーンショット・開発用スクリプト等を除外し、評価機・本番機に必要なファイルのみを `git archive` で固め、SHA-256 整合性検証付きで安全に同期する標準手法。

1. **Windows 側（開発機）で配布アーカイブ作成**：
   ```powershell
   # 変更をコミットした状態で実行（pwsh 7.x 優先・PowerShell 5.1 フォールバック。接続中 USB 自動検出、未挿入時・完了時は Enter 待機）
   # 主なオプション: [Drive] / -WithBenchmarks / -OutDir <path> / -Force / -NoWait / -Help
   .\cleangate-bundle.bat
   ```
   標準ホワイトリスト（**67 項目**／`-WithBenchmarks` 指定時 **72 項目**）をアーカイブ化し、USB の `UPDATE/` フォルダへ以下の 4 ファイルが出力される：
   - `cleangate-release.tar.gz`（ホワイトリスト配布本体）
   - `cleangate-release.tar.gz.sha256`（改ざん・破損検知用 SHA-256）
   - `cleangate-install.sh`（初回導入・初回移行時に USB から直接実行するための最新インストーラ）
   - `RELEASE_INFO.txt`（Version・Build No・ビルド日時・HEAD コミット・同梱ファイル一覧）

   > [!IMPORTANT]
   > **外販顧客納品前の必須チェック**：開発・テスト用リポジトリの `config/local_dictionary.json` には評価用地域語句が含まれるため、顧客端末への初回納品時は必ず顧客別の固有辞書および契約プランに応じた `config/plan_policy.json`（`standard` 1825 日 / `direct` 7 日）へ置換してから初期起動すること。

2. **Ubuntu 側（安全化 PC）での取り込み・反映**：
   * **キオスク専用機モードでの保守更新（`cg-admin` 保守モードで実行）**：
     ```bash
     # 1. システム更新用 USB を今回限り一時許可して /run/cleangate-usb/<LABEL> へ安全マウント
     sudo cleangate-usb mount
     # 2. /opt/ai-cleangate を更新し、キオスクシステム設定を自動同期
     sudo bash /opt/ai-cleangate/cleangate-install.sh
     # 3. ダーティビット防止＋一時許可の自動再ブロックを行って安全に抜去
     cd ~ && sudo cleangate-usb umount
     # 4. 正鍵 USB へ差し替え、キオスク自動ログインを復元して再起動
     sudo cleangate-exit-maintenance && sudo reboot
     ```
     （`/opt/ai-cleangate` 存在＋root 実行時は自動でキオスクモードとなり、`/run/cleangate-usb/` 配下の `UPDATE/cleangate-release.tar.gz` を自動探索して `/opt/ai-cleangate` を `root:root` 読み取り専用で更新・キオスク関連コマンド＆設定 12 項目を自動同期・一時ディレクトリ `CLEANGATE_DATA_DIR` で隔離 `pytest` を実行後に `cleangate-app.service` を安全に再起動する）
   * **通常デスクトップ構成での更新（2 回目以降）**：
     ```bash
     bash ~/ai-cleangate/cleangate-install.sh
     ```
   * **主なオプション（詳細は `--help` で表示）**：
     * `--app-dir <path>`：インストール先アプリディレクトリを明示指定（省略時は root 実行かつ `/opt/ai-cleangate/app.py` 存在時 `/opt/ai-cleangate`、それ以外は `$HOME/ai-cleangate`）
     * `--with-custom-categories`：カスタム辞書カテゴリ機能を有効化してインストール（`config/.custom_dict_categories` を配置）
     * `--without-custom-categories`：カスタム辞書カテゴリ機能を無効化（既存の `config/.custom_dict_categories` を削除）
     * `-h`, `--help`：オプション一覧と実行例を表示して終了
     * 既定（オプションなし）では `config/.custom_dict_categories` を新規配置せず、すでに配置済みの契約端末では既存設定を保持する。完了サマリーには `custom-categories` の適用状態を表示する。
   * **初回導入・旧方式からの初回移行**：
     ```bash
     # 通常デスクトップ環境（環境により /media/$USER/）
     bash /run/media/$USER/<USB名>/UPDATE/cleangate-install.sh
     # キオスク旧環境（cleangate-usb 未導入時）
     sudo bash /run/cleangate-usb/<USB名>/UPDATE/cleangate-install.sh
     ```
   * 実行内容：SHA-256 自動検証 ➔ アーカイブ展開・**新版 `cleangate-install.sh` 検知時の 1 回限り自己再実行（v1.35：`bash -n` 検証後に新版プロセスへ切替、新版で追加された配備処理を初回更新から適用）** ➔ `.venv/`・`DATA/`・既存 `config/local_dictionary.json`・既存 `config/plan_policy.json`・既存 `config/.custom_dict_categories` を保護しつつ `src/`・`scripts/`・`tests/`・`assets/` をクリーン同期 ➔ `RELEASE_INFO.txt` のローカル控え配置（オフライン時刻防衛下限用）➔ 権限・改行コード整備 ➔ Streamlit 停止およびキオスク時 12 項目自動同期（`cleangate-privd.py` 同期＆再起動、`cleangate-set-time` / `cleangate-usbguard` / `cleangate-airgap` 既存同期、`cleangate-usb`・`cleangate-ime-test` 常時配備、旧 `cleangate-sysusb` state 自動移行＆残骸削除、Chrome ポリシー・キオスクセッション＆専用 dconf・auditd ルール・USB 自動マウント同期）／通常デスクトップ時は Dock 同期 ➔ `.venv` 必須 Python パッケージ（`cryptography` 等）チェック ➔ `pytest` 実行（キオスク時は一時 `CLEANGATE_DATA_DIR` で隔離実行後に `cleangate-app.service` 再起動）➔ 通常デスクトップ時はシステム側設定 3 種（タッチパッド恒久対策／時刻校正ヘルパー／Firefox ポリシー）の差分検知・対話案内、キオスク時は保守完了案内（`cleangate-usb umount`・`cleangate-exit-maintenance`）を表示。

### 手法 B：コードフォルダの直接コピー（簡易・緊急時）

* USB から Ubuntu 側の作業ディレクトリへ `src/` や `scripts/` などのソースコードのみをコピーする。
* **注意点**：
  * Ubuntu 側の仮想環境（`.venv/`）や処理データ（`DATA/`）を上書き・削除しないこと。
  * `exFAT` では実行権限が消えるため、シェルスクリプト等はコピー後に `chmod +x` を再付与する（改行コードが混在した場合は `dos2unix` を実行）。
