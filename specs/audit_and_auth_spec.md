# AI CleanGate 認証・監査・オフライン時刻防衛 設計仕様書

- **文書版数**: v1.1（育成辞書 SQLite 2DB 分離・エクスポート・BCP バックアップ仕様追加版）
- **作成日**: 2026-12-24（最終改訂：2026-12-25）
- **ステータス**: **設計確定（未実装）** — 現行の最小監査ログ実装（[src/audit_log.py](../src/audit_log.py)）および単一 JSON 辞書（[src/dictionary.py](../src/dictionary.py)）から本仕様へ段階的に移行する。
- **関連文書**: [commercial_spec.md](commercial_spec.md) / [data_exchange_spec.md](data_exchange_spec.md) / [setup_step1_record.md](../docs/setup_step1_record.md)
- **想定適合水準**: 個人情報保護法ガイドライン、厚生労働省「医療情報システムの安全管理に関するガイドライン 第6.0版」、金融機関（FISC 安全対策基準）、自治体・行政受託案件および士業法人の内部監査・外部監査要件。

---

## 1. 設計の基本原則

1. **現場で形骸化しない実効性（キオスク型＋アプリ層 3 秒認証）**:
   - Ubuntu の OS アカウントを人数分作成する方式は、切り替えの手間（20〜40秒）・Streamlit ポート競合・USB マウント権限トラブルを招き、現場で「共用ログインしっぱなし」に形骸化するため採用しない。
   - OS は単一の非管理者アカウント（`cleangate`）＋ LUKS フルディスク暗号化のアプライアンス構成に固定し、**利用者の識別・認証はアプリ層の入口（個人 PIN 必須）**で行う。
2. **生データ本文の非保存原則（維持）**:
   - 変更前・変更後の生データ本文を監査ログ DB に保存すると、監査ログ自体が個人情報・要配慮個人情報の蓄積庫となり漏洩リスクを生むため、**本文は一切保存しない**。
   - 代わりに、**入力ファイルハッシュ（`input_sha256`）・出力ファイルハッシュ（`output_sha256`）・使用辞書ハッシュ（`dictionary_sha256`）・検出件数サマリ・手修正有無**によって処理の正当性を暗号学的に証明する。
3. **追記専用（Append-Only）と改ざん検知**:
   - **監査ログは管理者を含め UI／アプリから一切削除・改変不可**とする。
   - 全レコードを SHA-256 ハッシュチェーンで連結し、SQLite ファイルの直接書き換えや行欠損を自動検知可能にする。
4. **オフライン（NTP 不使用）環境での時刻信頼性確保**:
   - エアギャップ端末特有の RTC ドリフトおよび CMOS ボタン電池（CR2032）切れによる日付リセットを前提とし、ソフトウェア側の異常検知ガード＋管理者専用時刻校正（証跡強制記録）＋定期点検・予防交換で防衛する。
5. **永続データの用途別 2DB 分離と安全な持ち出し・復元（SQLite 採用）**:
   - ライフサイクルと権限が異なる**監査・認証領域（`DATA/db/audit.db`：追記専用・削除不可）**と**辞書育成領域（`DATA/db/dictionary.db`：日常編集・更新USBマージ・他拠点複製対応）**を物理的に 2 つの SQLite DB へ分離する。
   - 非管理者キオスク＋フルディスク暗号化端末でも故障時の代替機復元・5年後リプレイス・外部監査提出・辞書棚卸しを確実に行えるよう、**管理者専用の 2 系統エクスポート（① 提出・棚卸し用 CSV/JSON ＋ ② 故障 BCP 用パスフレーズ暗号化 SQLite バックアップアーカイブ）**を標準装備する。

---

## 2. 認証・セッション管理仕様

### 2.1 入口認証（個人 PIN 必須固定・1 名完結）
- **認証方式**: アプリ入口にて **担当者選択（または ID 入力）＋ 個人 PIN（4〜6 桁数字）** を必須とする（PIN 省略モードは設けない）。
- **承認体制**: **1 名完結**（作業者＝最終確認者）。ログイン中の担当者（`operator_id`）を、投入・匿名化・目視修正・辞書編集・保存・隔離のすべての操作ログへ自動付与する。
- **PIN 保護**:
  - 平文保存を禁止し、ユーザー個別のランダムソルト付き鍵導出ハッシュ（Python 標準 `hashlib.scrypt` または `pbkdf2_hmac("sha256", ...)`）で保存する。
  - **連続失敗ロック**: 同一担当者または端末全体で連続 5 回認証失敗した場合、60 秒間ロックし `LOGIN_FAIL` を監査ログへ記録する。
- **初期セットアップ**:
  - 初回起動時（管理者未登録時）のみ「初期管理者アカウント作成ウィザード」を表示し、管理者 ID・氏名・初期 PIN を設定する（ハードコードされた固定パスワードを残さない）。

### 2.2 自動ロックと連続作業の両立
- **完了画面の導線**: USB 保存完了画面に以下の 2 ボタンを並置する。
  1. **「終了してロック（次の人へ）」**（主ボタン・推奨）➔ 即座にログアウト（`LOGOUT` 記録）し、入口認証画面へ戻る。
  2. **「続けて別のファイルを処理する」** ➔ 同一担当者のまま連続処理可能。
- **無操作タイムアウト**:
  - 画面操作なしで **既定 3 分**（管理者が 1〜10 分の範囲で設定変更可）経過すると自動的にロックし、`AUTO_LOCK` を記録する。
- **未保存作業（確認待ちファイル）の扱い**:
  - 自動ロック発生時に確認待ちの一時ファイルが存在する場合、データは自動削除せず画面のみロックする。
  - **同一担当者**が再ログインした場合 ➔ そのまま続きから作業再開。
  - **別担当者**がログインした場合 ➔ 「前担当者（〇〇）の未保存作業が残っています」と明示警告し、**「前担当者の未保存作業を破棄して新規開始」**（`DISCARD` を記録）または **「キャンセルしてロックへ戻る」** を選択させる。

---

## 3. ロール・権限分離

ロールは **一般担当者（`operator`）** と **管理者（`admin`）** の 2 種類とする。

| 機能カテゴリ | 一般担当者 (`operator`) | 管理者 (`admin`) | 監査ログ記録 |
| :--- | :---: | :---: | :--- |
| ファイル投入・匿名化・目視確認・手修正・隔離・USB 保存 | ✅ | ✅ | 自動記録 |
| **地元辞書の編集（追加・削除）** | ✅ | ✅ | **自動記録**（操作者・語句カテゴリ・操作種別） |
| 担当者管理（追加・削除［内部論理無効化］・PIN リセット） | ❌ | ✅ | 自動記録 |
| 詳細オプション設定（無操作ロック時間・元ファイル削除既定等） | ❌ | ✅ | 自動記録 |
| 監査ログ閲覧・改ざん整合性検証・期間指定 USB エクスポート | ❌ | ✅ | 自動記録 |
| 育成辞書の USB エクスポート／マージインポート・更新辞書 USB 取込 | ❌ | ✅ | 自動記録（機密警告確認＋管理者再認証） |
| 故障 BCP・移行用まるごとバックアップ／復元（暗号化アーカイブ） | ❌ | ✅ | 自動記録 |
| オフライン時刻確認・時刻校正 | ❌ | ✅ | 自動記録 |
| **監査ログの手動削除・編集・初期化** | **❌ 不可** | **❌ 不可** | **UI／アプリから完全禁止** |

### 3.1 担当者削除時の内部処理（論理無効化）
- 管理者が設定画面から担当者を「削除」した場合、過去の監査ログとの整合性・追跡性を保つため DB レコードは物理削除せず **`is_active = 0`（論理無効化）** とする。
- 無効化された担当者は入口の選択一覧から非表示となりログイン不可になるが、監査ログ上の `operator_id`・`operator_name` は永続保持される。
- 最後の有効な管理者（`admin`）が 1 名のみの場合は誤って無効化できないようガードする。

---

## 4. 監査ログ仕様（DB スキーマ・改ざん検知・保持ポリシー・提出出力）

### 4.1 SQLite スキーマ設計（`DATA/db/audit.db`）

- 永続 DB の正式配置先を `DATA/db/audit.db` とし、`DATA/db/dictionary.db`（§8 参照）と物理分離する。
- 電源断耐性（ACID）および参照整合性確保のため、接続時に `PRAGMA journal_mode=WAL;` および `PRAGMA foreign_keys=ON;` を適用する。

#### テーブル 1：`users`（担当者マスタ）
```sql
CREATE TABLE IF NOT EXISTS users (
    operator_id TEXT PRIMARY KEY,          -- 例: "emp001", "admin01"
    display_name TEXT NOT NULL,            -- 表示名（例: "山田 太郎"）
    role TEXT NOT NULL CHECK (role IN ('operator', 'admin')),
    pin_salt TEXT NOT NULL,                -- ランダムソルト（hex）
    pin_hash TEXT NOT NULL,                -- scrypt / PBKDF2 ハッシュ（hex）
    is_active INTEGER NOT NULL DEFAULT 1,  -- 1=有効, 0=無効化（削除扱い）
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,                     -- ISO8601 (JST) または NULL
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
```

#### テーブル 2：`audit_logs`（追記専用・ハッシュチェーン付き監査ログ）
```sql
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,               -- ISO8601 (JST, 秒精度)
    operator_id TEXT NOT NULL,             -- 操作者ID（システム自動処理時は "SYSTEM"）
    operator_name TEXT NOT NULL,           -- 操作時点の表示名スナップショット
    operator_role TEXT NOT NULL,           -- 'operator' / 'admin' / 'system'
    action TEXT NOT NULL,                  -- 下記 4.2 のイベント種別
    status TEXT NOT NULL,                  -- 'PASS' / 'WARN' / 'ERROR' / 'BLOCKED' / 'INFO'
    filename TEXT NOT NULL DEFAULT '',
    input_sha256 TEXT NOT NULL DEFAULT '', -- 処理前ファイルの SHA-256
    output_sha256 TEXT NOT NULL DEFAULT '',-- 匿名化・承認後出力ファイルの SHA-256
    dictionary_sha256 TEXT NOT NULL DEFAULT '', -- 処理時点の有効辞書（dictionary.db）の正規化 SHA-256（§8.3）
    entity_counts_json TEXT NOT NULL DEFAULT '{}',
    recheck_warnings_count INTEGER NOT NULL DEFAULT 0,
    manual_edited INTEGER NOT NULL DEFAULT 0,   -- 0=自動結果のまま, 1=手動修正あり
    processing_ms INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',         -- 生データ本文は絶対に格納しない
    prev_hash TEXT NOT NULL,               -- 直前行の entry_hash（先頭は "GENESIS"）
    entry_hash TEXT NOT NULL               -- 本行全フィールド＋prev_hash の SHA-256
);
```

> **既存 DB からのマイグレーション方針**: 既存の `DATA/02_Processing/audit_log.db`（旧 `audit_logs` テーブル・`file_sha256` カラム等）が存在する場合は、起動時に `DATA/db/audit.db` へ安全にコピー移行した上で新カラムを追加（または既存行を `LEGACY` として引き継ぎ、以降のレコードからハッシュチェーンを開始）し、過去のログを失わないようにする。

### 4.2 記録対象イベント（`action` 一覧）

| カテゴリ | `action` | 主な記録内容 |
| :--- | :--- | :--- |
| **認証・セッション** | `LOGIN_OK` / `LOGIN_FAIL` / `LOGOUT` / `AUTO_LOCK` | 認証成否・連続失敗ロック発動・ロック契機 |
| **匿名化業務** | `ANONYMIZE` | `filename`, `input_sha256`, `dictionary_sha256`, 検出件数, 警告件数, 処理時間 |
| **承認・搬出** | `APPROVE_EXPORT` / `APPROVE_DOWNLOAD` | `filename`, `input_sha256`, **`output_sha256`**, `dictionary_sha256`, `manual_edited`, 元ファイル自動削除有無 |
| **隔離・破棄** | `QUARANTINE` / `DISCARD` | 隔離理由・破棄対象ファイル名・前担当者作業の破棄記録 |
| **辞書管理** | `DICT_ADD` / `DICT_DELETE` / `DICT_EXPORT` / `DICT_IMPORT` / `DICT_PACK_IMPORT` | 変更・出力・取込したカテゴリ・件数・パック ID・変更後 `dictionary_sha256`・出力ファイル SHA-256（※語句自体が個人情報に該当し得るため、語句本文は監査ログへ平文保存せず、監査要件に応じて語句の記録粒度は「カテゴリ＋件数＋辞書ハッシュ」または「登録語句ハッシュ」を基本とする） |
| **アカウント・設定** | `USER_ADD` / `USER_DISABLE` / `USER_PIN_RESET` / `SETTINGS_UPDATE` | 対象 `operator_id`・変更項目（PIN 値は一切記録しない） |
| **監査・保持** | `AUDIT_VERIFY` / `AUDIT_EXPORT` / `RETENTION_PRUNE` | 検証結果（改ざん件数）・エクスポート期間と CSV ハッシュ・自動ローテーション境界チェックポイント |
| **BCP・バックアップ** | `BACKUP_EXPORT` / `BACKUP_RESTORE` | バックアップアーカイブ SHA-256・対象 DB スナップショット件数・復元元検証結果（ハッシュチェーン検証 PASS/FAIL） |
| **オフライン時刻** | `TIME_CHECK` / `TIME_ADJUST` / `CLOCK_ANOMALY` | 点検確認結果・変更前後時刻＆補正秒数・巻き戻し／異常ジャンプ検知内容 |

### 4.3 改ざん検知（ハッシュチェーン）と検証機能
- 各レコード挿入時、`prev_hash`（直前 `id` の `entry_hash`。初回は `"GENESIS"`）および本行の全主要フィールドを正規化 JSON で結合し、SHA-256 を算出して `entry_hash` へ保存する。
- 管理者は設定画面「監査ログ」タブの **「整合性検証」** ボタンで、全レコードの `prev_hash` 連鎖および `entry_hash` 再計算を一括検証できる（検証結果自体も `AUDIT_VERIFY` として記録）。
- もし SQLite ファイルが外部ツールで 1 文字でも改変・途中行削除されていれば、不整合が発生した `id` を特定して赤色警告する。

### 4.4 保持期間制御（設定ファイル固定・プラン差別化）
- 保持期間は **設定ファイル `config/plan_policy.json`** により納品時に固定し、**UI からの変更は不可**とする（画面には現在の保持ポリシーを読み取り専用表示）。

```json
{
  "plan": "standard",
  "audit_retention_days": 1825,
  "description": "標準プラン（5年間保持）"
}
```

- **標準プラン**: `plan = "standard"`, `audit_retention_days = 1825`（5 年間保持）
- **直販プラン**: `plan = "direct"`, `audit_retention_days = 7`（7 日間ローテーション）
- **ローテーション時のハッシュチェーン整合性維持**:
  - 保持期限を超過した古いレコードを自動削除する際、削除前に最古残存行の直前ハッシュ（削除末尾の `entry_hash`・削除件数・削除期間）を **`RETENTION_PRUNE` チェックポイント行** として記録する。
  - 整合性検証アルゴリズムは、最古残存行の `prev_hash` が直前の `RETENTION_PRUNE` 記録と一致していれば「正規ローテーション済み・改ざん 0 件」と判定する。

### 4.5 監査提出用エクスポート（USB 出力）
- 管理者が期間（例：今月・前月・今年度・任意期間・全期間）を指定し、接続中の USB の **`USB:/監査ログ_出力/`** へ以下 2 ファイルを自動出力する（同時に `AUDIT_EXPORT` を記録）。
  1. **`audit_log_YYYYMMDD_YYYYMMDD.csv`**:
     - Excel での文字化けを防ぐ UTF-8（または指定エンコード）形式で、期間内の全監査項目（`id`, `timestamp`, `operator_id`, `operator_name`, `action`, `status`, `filename`, `input_sha256`, `output_sha256`, `dictionary_sha256`, `entity_counts_json`, `recheck_warnings_count`, `manual_edited`, `note`, `prev_hash`, `entry_hash`）を出力。
  2. **`audit_verify_report_YYYYMMDD.txt`**:
     - 全件ハッシュチェーン検証結果（`PASS: 改ざん検知 0 件` / 対象レコード数 / 検証日時）
     - 保持ポリシー（標準 5 年 / 直販 7 日）および `RETENTION_PRUNE` 履歴有無
     - 期間内の `CLOCK_ANOMALY`（時刻異常）および `TIME_ADJUST`（時刻校正）件数一覧
     - 出力を実行した管理者 ID・氏名
     - 同梱 CSV ファイル本体の SHA-256 ハッシュ
- ※本出力は外部監査・委託元への閲覧提出用である。故障時の代替機復元や 5 年後リプレイスに伴う DB 丸ごと退避・復元（ハッシュチェーン継続状態の移行）には、§8.5 の BCP バックアップ機能を使用する。

---

## 5. オフライン時刻ズレ・CMOS 電池切れ防衛仕様

### 5.1 標準機能（全端末に組み込み・追加ハードウェア不要）

#### ① 時刻異常の自動検知＆保護ガード
- アプリ起動時およびログ書込直前に、OS の現在時刻 `T_now` と直前監査ログの最大時刻 `T_last` を比較する。
- 以下のいずれかに該当する場合、**誤った日付で監査ログが汚染されるのを防ぐため匿名化・承認処理を一時ブロック**し、画面上部へ赤色警告を表示するとともに `CLOCK_ANOMALY` を記録する：
  1. **時刻巻き戻し検知**: `T_now < T_last`（CMOS ボタン電池切れによる `1970-01-01` 等へのリセット、または大幅な逆行。数秒以内の微小な校正戻しは `TIME_ADJUST` 承認時のみ許容）
  2. **異常な未来飛び検知**: `T_now > T_last + 30日`（※長期休業明けの正当な経過である場合は、管理者が時刻確認・承認を行うことで `TIME_CHECK` 記録の上、ブロック解除）
  3. **USB 下限チェック（補助）**: 更新 USB 内の `RELEASE_INFO.txt` 作成日時より `T_now` が過去である場合も電池切れ異常として警告。

#### ② 管理者専用のオフライン時刻校正 UI ＋ 最小権限ヘルパー
- 業務ユーザー（`cleangate`）に汎用 `sudo` 権限を与えず、時刻設定のみを行う専用スクリプト `/usr/local/sbin/cleangate-set-time`（`timedatectl set-time` および `hwclock --systohc` を実行し、入力フォーマットを厳格検証）のみを `/etc/sudoers.d/cleangate-time` で限定許可する。
- 管理者はスマートフォン等の正確な時計と照合し、設定画面「時刻点検・校正」から現在時刻を入力して校正できる。
- 校正実行時、**変更前時刻・変更後時刻・補正差分（秒）・実施管理者 ID** を `TIME_ADJUST` として監査ログへ強制記録する。

#### ③ 30 日定期点検リマインド ＋ 5 年サイクルでの電池予防交換
- 最終の `TIME_CHECK` または `TIME_ADJUST` から **30 日以上経過**している場合、管理者ログイン時に控えめな通知バーを表示する（月次辞書 USB 取込時などに 10 秒で確認し、ズレがなければ「ズレなし確認」ボタンで `TIME_CHECK` を記録）。
- マザーボードの CMOS ボタン電池（CR2032：寿命 3〜5 年）については、標準プランの **5 年経過後アップグレードプラン**（既存端末継続時の標準作業）または法定耐用年数（4〜5 年）での端末リプレイス時に**必ず予防交換**する運用とする。

### 5.2 上位オプション（秒単位の自動時刻同期を必須とする顧客向け）
- 金融機関本部・大規模医療機関など常時 ±1 秒以内の自動同期が必要な案件向けには、**送信機能・IP 通信を一切持たない受信専用デバイス**によるオフライン自動時刻同期を個別オプションとして提供する：
  - **USB 標準電波（JJY）受信機** ＋ `chrony` ローカル参照クロック連携
  - **USB GPS タイムレシーバー** ＋ `gpsd` / `chrony` 連携
  - ※いずれも設置場所の電波受信環境（窓際・アンテナ配線等）の事前確認を前提とする。

---

## 6. 配布・アップグレード時のデータ保護ルール

[cleangate-install.sh](../cleangate-install.sh) によるオフライン更新時は、以下のファイル・ディレクトリを**上書き・削除対象外として厳格保護**する：
- `.venv/`（Python 仮想環境・日本語 NER モデル）
- `DATA/`（永続 DB 領域 `DATA/db/audit.db`・`DATA/db/dictionary.db`、および旧 `DATA/02_Processing/audit_log.db` を含む）
- `config/local_dictionary.json`（初期シード兼用・既存優先で保持）
- `config/plan_policy.json`（納品時のプラン保持ポリシー設定。既存優先で保持）

---

## 7. 段階的実装ロードマップ

| フェーズ | 実装対象 | 主な成果物 |
| :--- | :--- | :--- |
| **Step A** | 認証・担当者管理・権限分離 | `src/auth.py`（PIN ハッシュ・ロックアウト・`users` CRUD）、入口認証画面、無操作自動ロック、権限ガード、単体テスト |
| **Step B** | 監査ログ高度化・保持ポリシー・提出出力 | `src/audit_log.py` 刷新（新スキーマ・ハッシュチェーン・検証・5年/7日ローテーション・CSV＋検証レポート USB 出力）、`config/plan_policy.json`、既存 DB マイグレーション、単体テスト |
| **Step C** | オフライン時刻防衛 | 時刻異常検知ガード、`TIME_CHECK` / `TIME_ADJUST` / `CLOCK_ANOMALY` 記録、30日リマインド、Ubuntu 側 `scripts/cleangate-set-time.sh` ＋ sudoers 設定、ホワイトリスト更新 |
| **Step D** | 育成辞書 SQLite 化・エクスポート・BCP バックアップ | `src/dictionary.py` の `DATA/db/dictionary.db` 移行（既存 JSON 自動初期取込・正規化ハッシュ算出・更新辞書 USB 安全マージ）、管理者専用辞書エクスポート／マージインポート、`sqlite3.Connection.backup()` による暗号化 BCP バックアップ／復元、単体テスト |

---

## 8. 育成辞書 DB（SQLite）・エクスポート・BCP バックアップ仕様

### 8.1 用途別 2DB 分離の採用理由と配置構成
- 監査・認証データと育成辞書データは、以下の理由から単一 DB 統合ではなく**用途別 2DB 分離**を採用する：
  1. **誤操作・ロック競合の構造的遮断**: 削除厳禁・追記専用の監査ログ（`audit.db`）と、現場で日常的に追加・無効化・更新 USB マージを行う育成辞書（`dictionary.db`）を物理分離し、ローテーションや辞書編集の影響を互いに遮断する。
  2. **ライフサイクルと持ち出し単位の分離**: 「育成辞書だけを他拠点へ複製する」「監査ログだけを長期保管する」運用を独立して安全に行える。

```text
DATA/
└── db/                      # 【永続管理領域】オフライン更新時も厳格保護
    ├── audit.db             # 追記専用：users / audit_logs（ハッシュチェーン・5年/7日保持）
    └── dictionary.db        # 育成対応：dictionary_terms / dictionary_packs（source区分・論理無効化）
```

### 8.2 SQLite スキーマ設計（`DATA/db/dictionary.db`）

#### テーブル 1：`dictionary_terms`（マスタ＋お客様育成辞書）
```sql
CREATE TABLE IF NOT EXISTS dictionary_terms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,                -- 例: "地名", "駅名", "企業・団体", "医療機関", "学校", "人名・職員"
    term TEXT NOT NULL,                    -- 前後空白除去済みの語句
    source TEXT NOT NULL CHECK (source IN ('vendor_master', 'option_pack', 'user_custom')),
    pack_id TEXT NOT NULL DEFAULT '',      -- 取込元パックID（user_custom の場合は空文字）
    is_active INTEGER NOT NULL DEFAULT 1,  -- 1=有効, 0=論理無効化（マスタ語句の除外設定を保持）
    added_by TEXT NOT NULL,                -- 登録者 operator_id（初期シード等は "SYSTEM"）
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,              -- ISO8601 (JST)
    updated_at TEXT NOT NULL,              -- ISO8601 (JST)
    UNIQUE(category, term)
);

CREATE INDEX IF NOT EXISTS idx_dict_active_cat ON dictionary_terms(is_active, category);
CREATE INDEX IF NOT EXISTS idx_dict_source ON dictionary_terms(source);
```

#### テーブル 2：`dictionary_packs`（更新辞書 USB・オプション辞書取込履歴）
```sql
CREATE TABLE IF NOT EXISTS dictionary_packs (
    pack_id TEXT PRIMARY KEY,              -- 例: "master_202612", "opt_nagano_medical_v1"
    pack_name TEXT NOT NULL,               -- パック表示名
    pack_type TEXT NOT NULL CHECK (pack_type IN ('vendor_master', 'option_pack', 'custom_import')),
    version TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,             -- 取込元パッケージの SHA-256
    imported_by TEXT NOT NULL,             -- 実行管理者 operator_id
    imported_at TEXT NOT NULL,             -- ISO8601 (JST)
    added_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0
);
```

- **既存 JSON からの自動初期マイグレーション**: 初回起動時に `DATA/db/dictionary.db` が未作成で `config/local_dictionary.json` が存在する場合、全語句を `source = 'vendor_master'`・`pack_id = 'initial_seed'`・`is_active = 1`・`added_by = 'SYSTEM'` として自動登録する（元の `config/local_dictionary.json` は削除せず初期シード兼フォールバックとして保持）。
- **検索・検出パフォーマンス方針（`【未検証】`）**: 数千件規模（辞書カスタマイズオプション複数導入時）でも高速検出を維持するため、アプリ起動時および辞書変更・取込時に有効語句（`is_active = 1`）をメモリへ事前コンパイル展開する構成とし、大量辞書ベンチマークで実測確認する。

### 8.3 正規化辞書ハッシュ（`dictionary_sha256`）算出規則
- SQLite ファイル本体のバイナリハッシュは `VACUUM` や WAL チェックポイント、無効行やメモ列の編集だけで変化してしまうため、監査証跡用の `dictionary_sha256` には使用しない。
- 代わりに、`dictionary_terms` から `is_active = 1` の `(category, term)` を全件抽出し、`(category, term)` の UTF-8 昇順でソートした配列を正規化 JSON（`ensure_ascii=False`, `separators=(",", ":")`）へ変換した UTF-8 バイト列の SHA-256 を `dictionary_sha256` とする。
- これにより、匿名化実行時点で有効だった語句集合をバージョン・DB 物理状態に依存せず決定論的に証明できる。

### 8.4 育成辞書のエクスポート／インポート ＆ 更新辞書 USB 安全マージ
育成辞書には職員名・取引先名・地域施設名など機密性の高い情報が含まれるため、すべての出力・一括取込は**管理者（`admin`）専用**とし、必ず監査ログへ記録する。

1. **棚卸し・拠点展開用エクスポート（`USB:/辞書_出力/`）**:
   - **出力前ガード**: 「育成辞書には職員名・取引先名等の機密情報が含まれるため、組織承認済みの暗号化 USB のみを使用してください」の明示警告確認 ＋ **管理者 PIN 再認証**を必須とする。
   - **出力対象選択**: 「お客様育成辞書（`user_custom`）のみ」または「有効な全辞書（マスタ＋育成）」を選択可能。
   - **出力形式**:
     - 棚卸し確認用 CSV（UTF-8、`category,term,source,is_active,added_by,updated_at`）
     - 他拠点展開・再取込用 JSON（＋ 改ざん・破損検知用 `.sha256`）
     - ※任意オプションとしてパスフレーズ付き暗号化アーカイブ出力も選択可能とする。
   - 実行時に `DICT_EXPORT`（出力対象区分・件数・出力ファイル SHA-256）を監査ログへ記録する。
2. **他拠点辞書・CSV/JSON のマージインポート**:
   - 管理者が USB 内の辞書 JSON/CSV を取り込む際、既存レコードを破壊せず新規語句のみ `source = 'user_custom'` として重複スキップ追加し、`DICT_IMPORT` を記録する。
3. **更新辞書 USB（月額サービス／買い切りオプション）の安全マージ取込**:
   - 署名付き（`.sha256` 同梱）更新辞書パッケージを管理者が UI からワンクリックで取り込む。
   - **顧客育成資産 100% 非破壊ルール**:
     - `source = 'user_custom'` の語句は更新 USB により一切上書き・削除しない。
     - 現場で誤検出回避のため `is_active = 0`（論理無効化）したマスタ語句は、更新 USB を再取込しても無効状態を維持し、意図せず復活させない。
     - 新規語句のみを追加し、結果を `dictionary_packs` および監査ログ `DICT_PACK_IMPORT` へ記録する。

### 8.5 故障 BCP・5 年後リプレイス用 まるごとバックアップ／復元（`USB:/バックアップ_出力/`）
端末故障時の代替機復元（代替機提供保証）および 5 年経過後アップグレード／端末入替時に、育成辞書・担当者マスタ・設定・ハッシュチェーン継続状態の監査ログを安全かつ再現性高く移行するため、**用途別 2 系統保護（案A：BCP 暗号化アーカイブ）**を標準採用する。

1. **オンラインスナップショット生成（DB 破損防止）**:
   - アプリ稼働中の単純ファイルコピーは禁止し、Python 標準の **`sqlite3.Connection.backup()`** を用いて `DATA/db/audit.db` と `DATA/db/dictionary.db` のトランザクション整合性が保たれたスナップショットを取得する。
2. **同梱ファイル構成**:
   - `audit.db`（`users`・`audit_logs` の完全スナップショット）
   - `dictionary.db`（`dictionary_terms`・`dictionary_packs` の完全スナップショット）
   - `config/plan_policy.json` およびアプリ設定ファイル
   - `backup_manifest.json`（アプリ版数、バックアップ作成日時、実行管理者 ID、各ファイルの SHA-256、スナップショット時点の `audit.db` ハッシュチェーン検証結果）
3. **暗号化保護と出力形式（管理者専用）**:
   - 管理者が入力したバックアップ用パスフレーズを用いて上記一式を**暗号化アーカイブ**（例：`cleangate_backup_YYYYMMDD_HHMMSS.cgbackup`）へ格納し、改ざん・破損検知用 `.sha256` と合わせて `USB:/バックアップ_出力/` へ出力する。
   - 実行時に `BACKUP_EXPORT`（アーカイブ SHA-256・各 DB 件数）を監査ログへ記録する。
   - **運用上のトレードオフと必須ルール**: 非暗号化 USB を誤用した場合の育成辞書・担当者ハッシュ・監査履歴流出を防止できる反面、**バックアップ用パスフレーズを紛失すると復元不能**となるため、導入時運用ガイドにてパスフレーズのオフライン厳重保管（金庫保管等）を徹底する。
4. **代替機・新端末での復元手順**:
   - 管理者設定画面（または初期セットアップ画面の「バックアップから復元」導線）から USB 内のバックアップアーカイブを指定する。
   - ① `.sha256` 整合性検証 ➔ ② パスフレーズ復号 ➔ ③ `backup_manifest.json` 照合 ➔ ④ `audit.db` の全件ハッシュチェーン検証（改ざん 0 件確認）➔ ⑤ 既存ローカル DB の自動退避のうえ復元適用 ➔ ⑥ 復元完了イベント **`BACKUP_RESTORE`** を復元済み `audit.db` のハッシュチェーン末尾へ追記記録し、代替機・新端末での監査証跡の連続性を維持する。
