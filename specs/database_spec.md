# AI CleanGate データベース仕様書（SQLite）

- **文書版数**: v1.5（Version 1.40 実装同期：監査アクション 34 種・キオスク端末制御・priv_helper・カテゴリ／BCP 制約反映版）
- **作成日**: 2026-12-25（最終改訂：2027-01-02）
- **ステータス**: **実装準拠（SSOT）** — 現行実装コード（Version 1.40・SQLite 2DB 分離・全 9 テーブル・5 インデックス）に基づくデータベース構造の単一仕様書
- **文字コード / 改行**: UTF-8（BOM なし） / LF
- **関連文書**: [audit_and_auth_spec.md](audit_and_auth_spec.md) / [kiosk_spec.md](kiosk_spec.md) / [data_exchange_spec.md](data_exchange_spec.md) / [commercial_spec.md](commercial_spec.md)
- **対応ソースコード**:
  - パス・定数定義: [src/config.py](../src/config.py)
  - 共通 DB 接続・時刻・ハッシュ・操作者・表記ゆれ SSOT 基盤: [src/common.py](../src/common.py)
  - 認証・端末ロック・設定 DB 操作: [src/auth.py](../src/auth.py)
  - 監査ログ・メタデータ・保持ローテーション: [src/audit_log.py](../src/audit_log.py)
  - 監査スキーマ・旧 DB 移行: [src/audit_migration.py](../src/audit_migration.py)
  - 保持ポリシー読込・期間プリセット: [src/audit_policy.py](../src/audit_policy.py)
  - ハッシュチェーン検証・提出出力: [src/audit_verify.py](../src/audit_verify.py)
  - 育成辞書・カスタムカテゴリ・敬称チェック誤検出除外 DB 操作: [src/dictionary.py](../src/dictionary.py)
  - 匿名化・独立再検査・監査付き更新パイプライン: [src/anonymizer.py](../src/anonymizer.py) / [src/rechecker.py](../src/rechecker.py) / [src/pipeline.py](../src/pipeline.py)
  - 育成辞書エクスポート・インポート: [src/dict_transfer.py](../src/dict_transfer.py)
  - BCP バックアップ・復元: [src/bcp_backup.py](../src/bcp_backup.py) / [src/crypto_archive.py](../src/crypto_archive.py)
  - オフライン時刻防衛: [src/clock_guard.py](../src/clock_guard.py)
  - 特権分離デーモン通信・キオスク端末制御監査: [src/priv_helper.py](../src/priv_helper.py)
  - オフライン更新保護: [cleangate-install.sh](../cleangate-install.sh)

---

## 1. データベース全体アーキテクチャ

### 1.1 用途別 2DB 分離とファイル配置

AI CleanGate は永続データを SQLite 3 で管理し、ライフサイクルと権限特性が異なる **「監査・認証・設定領域」** と **「育成辞書領域」** を 2 つの物理 DB ファイルへ分離する。

```text
DATA/                                   # 既定: {PROJECT_ROOT}/DATA（環境変数 CLEANGATE_DATA_DIR で上書き可）
├── 02_Processing/
│   └── audit_log.db                    # 【旧MVP互換】存在時は起動時に DATA/db/audit.db へ自動コピー移行
└── db/                                 # 【永続DB領域】オフライン更新（cleangate-install.sh）でも保護
    ├── audit.db                        # DB1: 担当者マスタ・端末ロック・設定・追記専用監査ログ・メタデータ（5テーブル）
    ├── dictionary.db                   # DB2: マスタ＋オプション＋お客様育成辞書・取込履歴・カスタムカテゴリ・敬称チェック誤検出除外（4テーブル）
    └── _pre_restore_backups/           # BCP復元直前の既存ローカルDB自動退避領域
        └── pre_restore_YYYYMMDD_HHMMSS/
            ├── audit.db                # 退避済みスナップショット（DELETEジャーナル確定）
            ├── dictionary.db           # 退避済みスナップショット（DELETEジャーナル確定）
            └── plan_policy.json        # 退避時点の保持ポリシー控え（存在時）
```

**SQLite 外の関連設定ファイル（参考）**:
- `config/plan_policy.json`: 監査ログ保持期間（標準プラン `1825` 日／直販プラン `7` 日）。納品時固定・UI 変更不可。
- `config/local_dictionary.json`: 初期地元辞書シード（初回起動時に `dictionary.db` へ自動登録。以後も初期シード兼後方互換フォールバックとして保持）。
- `config/.custom_dict_categories`: カスタム辞書カテゴリ管理 UI の隠し機能フラグ（JSON 形式：`{"allow_custom_dictionary_categories": true, "max_categories": 12}`）。ファイル存在かつ `allow_custom_dictionary_categories === true` の二重条件で有効化（上限既定 `12`・最大 `50`）。環境変数 `CLEANGATE_CUSTOM_CATEGORIES_FLAG_PATH` でパス上書き可。開発リポジトリ上は `true` で Git 追跡され配布アーカイブにも同梱されるが、`cleangate-install.sh` の既定インストールでは新規配置せず、`--with-custom-categories` / `--without-custom-categories` で明示制御する（配置済みの契約端末では既存設定を保持）。

### 1.2 接続パラメータ・PRAGMA・トランザクション・共通規約

| 項目 | 仕様 | 実装箇所 |
| :--- | :--- | :--- |
| **DB エンジン** | Python 標準ライブラリ `sqlite3`（SQLite 3） | `src/common.py`, `src/auth.py`, `src/audit_log.py`, `src/dictionary.py`, `src/bcp_backup.py` |
| **ジャーナルモード** | `PRAGMA journal_mode=WAL;`（通常接続時）<br>※BCP スナップショット確定時のみ `PRAGMA wal_checkpoint(TRUNCATE);` 後に `PRAGMA journal_mode=DELETE;` へ切替え、`-wal`/`-shm`/`-journal` を除去して単一ファイル自己完結化 | `common.connect_sqlite`, `bcp_backup._finalize_snapshot_journal` |
| **外部キー設定** | `PRAGMA foreign_keys=ON;`（全通常接続で有効化） | `common.connect_sqlite` |
| **ロック待機** | 通常接続：`timeout=5.0` ＋ `PRAGMA busy_timeout=5000;`（`AuthStore`・`AuditLogger`・`LocalDictionary` 共通で `connect_sqlite` を使用）<br>BCP バックアップ接続：`timeout=10.0` ＋ `PRAGMA busy_timeout=10000;` | `common.connect_sqlite`, `bcp_backup._sqlite_online_backup` |
| **書込排他制御** | `AuditLogger` の初期化・追記（`log_event`）・異常記録・保持ローテーション（`prune_expired_logs`）は `isolation_level=None`（`manual_tx=True`）＋ `BEGIN IMMEDIATE` ～ `COMMIT` / `ROLLBACK` で直列化し、ハッシュチェーンの分岐・欠損を防止 | `src/audit_log.py`, `src/common.py` |
| **日時形式** | すべて **JST（UTC+09:00）ISO 8601 秒精度文字列**（例：`2026-12-25T15:30:00+09:00`） | `src/common.py`（`format_iso` / `now_jst_iso`） |
| **削除・改変原則** | ・`audit_logs`：UI／アプリからの手動削除・編集機能なし（保持期限超過時のシステム自動ローテーション `prune_expired_logs` のみ `RETENTION_PRUNE` チェックポイント付きで先頭連続削除）<br>・`users` / `dictionary_terms` / `dictionary_categories` / `recheck_exclusions`：物理削除せず `is_active = 0`（論理無効化） | `src/audit_log.py`, `src/auth.py`, `src/dictionary.py` |
| **生データ非保存** | 個人情報・生データ本文・PIN 平文・辞書語句本文の平文は監査ログ（`audit_logs`）へ一切保存しない | `src/audit_log.py`, `src/auth.py`, `src/dict_transfer.py` |

### 1.3 全テーブル一覧と論理 ER 図

| DB ファイル | テーブル名 | 種別 | 主キー | 独自インデックス | 実装モジュール |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `DATA/db/audit.db` | `users` | マスタ | `operator_id` | なし | `src/auth.py` |
| `DATA/db/audit.db` | `auth_terminal_state` | 状態（単一行） | `id` (`=1`) | なし | `src/auth.py` |
| `DATA/db/audit.db` | `app_settings` | 設定 KVS | `key` | なし | `src/auth.py` |
| `DATA/db/audit.db` | `audit_logs` | 追記ログ | `id` (`AUTOINCREMENT`) | `idx_audit_logs_ts`, `idx_audit_logs_action` | `src/audit_log.py` |
| `DATA/db/audit.db` | `audit_meta` | メタ KVS | `key` | なし | `src/audit_log.py` |
| `DATA/db/dictionary.db` | `dictionary_terms` | 辞書マスタ／育成 | `id` (`AUTOINCREMENT`) | `idx_dict_active_cat`, `idx_dict_source` | `src/dictionary.py` |
| `DATA/db/dictionary.db` | `dictionary_packs` | 取込履歴 | `pack_id` | なし | `src/dictionary.py` |
| `DATA/db/dictionary.db` | `dictionary_categories` | カスタムカテゴリ定義 | `category_key` | なし | `src/dictionary.py` |
| `DATA/db/dictionary.db` | `recheck_exclusions` | 敬称チェック誤検出除外 | `id` (`AUTOINCREMENT`) | `idx_recheck_excl_active` | `src/dictionary.py` |

> **参照整合性に関する注記**: 物理的な `FOREIGN KEY` 制約は定義していない。システム自動操作（`operator_id = 'SYSTEM'`）、未登録 ID での認証失敗記録、および DB 分離（`audit.db` ⇔ `dictionary.db`）を許容するため、テーブル間・DB 間の関連はアプリケーション層での**論理参照**として管理する。また、`CREATE TRIGGER` / `CREATE VIEW` は使用していない。

```mermaid
erDiagram
    users {
        TEXT operator_id PK
        TEXT display_name
        TEXT role
        TEXT pin_salt
        TEXT pin_hash
        INTEGER is_active
        INTEGER failed_attempts
        TEXT locked_until
        TEXT created_at
        TEXT updated_at
    }

    auth_terminal_state {
        INTEGER id PK
        INTEGER failed_attempts
        TEXT locked_until
        TEXT updated_at
    }

    app_settings {
        TEXT key PK
        TEXT value
        TEXT updated_at
        TEXT updated_by
    }

    audit_logs {
        INTEGER id PK
        TEXT timestamp
        TEXT operator_id
        TEXT operator_name
        TEXT operator_role
        TEXT action
        TEXT status
        TEXT filename
        TEXT input_sha256
        TEXT output_sha256
        TEXT dictionary_sha256
        TEXT entity_counts_json
        INTEGER recheck_warnings_count
        INTEGER manual_edited
        INTEGER processing_ms
        TEXT note
        TEXT prev_hash
        TEXT entry_hash
    }

    audit_meta {
        TEXT key PK
        TEXT value
    }

    dictionary_terms {
        INTEGER id PK
        TEXT category
        TEXT term
        TEXT source
        TEXT pack_id
        INTEGER is_active
        TEXT added_by
        TEXT note
        TEXT created_at
        TEXT updated_at
    }

    dictionary_packs {
        TEXT pack_id PK
        TEXT pack_name
        TEXT pack_type
        TEXT version
        TEXT file_sha256
        TEXT imported_by
        TEXT imported_at
        INTEGER added_count
        INTEGER updated_count
        INTEGER skipped_count
    }

    dictionary_categories {
        TEXT category_key PK
        TEXT display_label
        TEXT short_label
        TEXT bg_color
        TEXT fg_color
        INTEGER is_active
        TEXT created_by
        TEXT created_at
        TEXT updated_at
    }

    recheck_exclusions {
        INTEGER id PK
        TEXT term UK
        INTEGER is_active
        TEXT added_by
        TEXT note
        TEXT created_at
        TEXT updated_at
    }

    users ||--o{ audit_logs : "logical operator_id (or SYSTEM)"
    users ||--o{ app_settings : "logical updated_by (or SYSTEM)"
    users ||--o{ dictionary_terms : "logical added_by (cross-DB)"
    users ||--o{ dictionary_packs : "logical imported_by (cross-DB)"
    users ||--o{ dictionary_categories : "logical created_by (cross-DB)"
    users ||--o{ recheck_exclusions : "logical added_by (cross-DB)"
    dictionary_packs ||--o{ dictionary_terms : "logical pack_id (blank for user_custom)"
    dictionary_categories ||--o{ dictionary_terms : "logical category (for custom categories)"
```

---

## 2. `DATA/db/audit.db` テーブル仕様（5 テーブル・2 インデックス）

### 2.1 `users`（担当者マスタ）

アプリ入口の個人 PIN 認証およびロール権限分離（`operator` / `admin`）の基準マスタ。実装元：[src/auth.py](../src/auth.py)。

#### DDL
```sql
CREATE TABLE IF NOT EXISTS users (
    operator_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('operator', 'admin')),
    pin_salt TEXT NOT NULL,
    pin_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
```

#### カラム定義

| カラム名 | 型 | NULL | 既定値 | 制約 | 説明・値仕様 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| `operator_id` | `TEXT` |不可 | — | `PRIMARY KEY` | 担当者 ID。2〜32 文字の半角英数字・`-`・`_`（`^[A-Za-z0-9_-]{2,32}$`）。`system`（大文字小文字不問）は予約語のため禁止 |
| `display_name` | `TEXT` | 不可 | — | — | 表示名（氏名）。前後空白除去済み 1〜40 文字 |
| `role` | `TEXT` | 不可 | — | `CHECK (role IN ('operator', 'admin'))` | ロール区分。`'operator'`＝一般ユーザー、`'admin'`＝管理者 |
| `pin_salt` | `TEXT` | 不可 | — | — | ランダムソルト 16 バイトの小文字 16 進文字列（32 文字） |
| `pin_hash` | `TEXT` | 不可 | — | — | PIN（半角数字 4〜6 桁）の鍵導出ハッシュ。<br>・標準：`scrypt$16384$8$1$<64hex>`（`dklen=32`）<br>・`hashlib.scrypt` 非対応時フォールバック：`pbkdf2_sha256$600000$<64hex>` |
| `is_active` | `INTEGER` | 不可 | `1` | — | 有効フラグ。`1`＝有効、`0`＝論理無効化（削除扱い。ログイン不可・監査参照用に保持） |
| `failed_attempts` | `INTEGER` | 不可 | `0` | — | 個別連続認証失敗回数。`5` 回到達で `locked_until` に 60 秒後を設定。認証成功・PIN リセット・無効化・期限満了で `0` にリセット |
| `locked_until` | `TEXT` | 可 | `NULL` | — | 個別ロック解除予定日時（ISO 8601 JST）。ロック外は `NULL` |
| `created_at` | `TEXT` | 不可 | — | — | アカウント作成日時（ISO 8601 JST） |
| `updated_at` | `TEXT` | 不可 | — | — | 最終更新日時（ISO 8601 JST） |

#### アプリ層制約・運用ルール
- **最後の管理者保護**: `role = 'admin' AND is_active = 1` が 1 名のみの場合、その管理者の無効化を拒否する。
- **自己無効化禁止**: ログイン中担当者自身の `operator_id` に対する無効化を拒否する。
- **時刻異常時のロックデッドロック防止**: `(locked_until - now)` が `65` 秒（`LOCKOUT_SECONDS + 5`）を超える場合、CMOS 電池切れ等による時刻巻き戻し起因の異常ロックとみなし、ロック無効として扱う。

---

### 2.2 `auth_terminal_state`（端末全体認証ロック状態）

存在しない担当者 ID を含む端末全体への総当たり試行を抑止するための単一行状態テーブル。実装元：[src/auth.py](../src/auth.py)。

#### DDL
```sql
CREATE TABLE IF NOT EXISTS auth_terminal_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    updated_at TEXT NOT NULL
);
```

#### カラム定義

| カラム名 | 型 | NULL | 既定値 | 制約 | 説明・値仕様 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| `id` | `INTEGER` | 不可 | — | `PRIMARY KEY`, `CHECK (id = 1)` | 固定値 `1`（テーブル全体を 1 行に制限）。初期化時に `INSERT OR IGNORE` で自動生成 |
| `failed_attempts` | `INTEGER` | 不可 | `0` | — | 端末全体の連続認証失敗回数。`5` 回（`MAX_FAILED_ATTEMPTS`）到達で 60 秒間ロック |
| `locked_until` | `TEXT` | 可 | `NULL` | — | 端末ロック解除予定日時（ISO 8601 JST）。ロック外は `NULL` |
| `updated_at` | `TEXT` | 不可 | — | — | 最終更新日時（ISO 8601 JST） |

#### アプリ層制約・運用ルール
- 認証失敗時は `auth_terminal_state` と（有効ユーザーが存在すれば）`users` の双方の失敗カウンタを加算する。
- 認証成功時またはロック期限満了時は `failed_attempts = 0, locked_until = NULL` へリセットする。
- `users.locked_until` と同様、`(locked_until - now) > 65秒` の異常ロックは無効扱いとする。

---

### 2.3 `app_settings`（管理者詳細オプション KVS）

管理者（`admin`）が設定画面から変更できるアプリ動作オプションの永続ストア。実装元：[src/auth.py](../src/auth.py)。

#### DDL
```sql
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL
);
```

#### カラム定義

| カラム名 | 型 | NULL | 既定値 | 制約 | 説明・値仕様 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| `key` | `TEXT` | 不可 | — | `PRIMARY KEY` | 設定キー名（下表参照） |
| `value` | `TEXT` | 不可 | — | — | 設定値（文字列シリアライズ値） |
| `updated_at` | `TEXT` | 不可 | — | — | 最終更新日時（ISO 8601 JST） |
| `updated_by` | `TEXT` | 不可 | — | — | 最終更新者の `operator_id`（既定 `'SYSTEM'`） |

#### 管理対象キー一覧（実装定義 3 キー）

| `key` | 論理型 | 格納形式 | 許容範囲 | 未登録時の既定値 | 説明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `idle_timeout_minutes` | 整数（分） | 10 進整数文字列（例：`"3"`） | `1` 〜 `10` | `3` | 無操作自動ロック時間（分） |
| `score_threshold` | 浮動小数 | 小数点第 2 位文字列（例：`"0.50"`） | `0.10` 〜 `0.95` | `0.5` | Presidio AI 検出感度スコア閾値 |
| `delete_usb_source` | 真偽値 | `"1"`（ON） / `"0"`（OFF）<br>※読込時は `1`/`true`/`yes`/`on` を真 | `"0"` または `"1"` | `False` (`"0"`) | 保存後、USB 内の同一名・同一 SHA-256 元ファイルを自動削除するか |

※更新は `INSERT ... ON CONFLICT(key) DO UPDATE` で行い、変更時に `audit_logs` へ `SETTINGS_UPDATE` を記録する。

---

### 2.4 `audit_logs`（追記専用・ハッシュチェーン付き監査ログ）

匿名化・承認・認証・辞書編集・時刻防衛・BCP バックアップの全操作証跡を SHA-256 ハッシュチェーンで連結保持する中核テーブル。実装元：[src/audit_log.py](../src/audit_log.py)。

#### DDL およびインデックス
```sql
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    operator_id TEXT NOT NULL DEFAULT 'SYSTEM',
    operator_name TEXT NOT NULL DEFAULT 'システム',
    operator_role TEXT NOT NULL DEFAULT 'system',
    action TEXT NOT NULL,
    status TEXT NOT NULL,
    filename TEXT NOT NULL DEFAULT '',
    input_sha256 TEXT NOT NULL DEFAULT '',
    output_sha256 TEXT NOT NULL DEFAULT '',
    dictionary_sha256 TEXT NOT NULL DEFAULT '',
    entity_counts_json TEXT NOT NULL DEFAULT '{}',
    recheck_warnings_count INTEGER NOT NULL DEFAULT 0,
    manual_edited INTEGER NOT NULL DEFAULT 0,
    processing_ms INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_ts ON audit_logs(timestamp);
CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action);
```

#### カラム定義

| No | カラム名 | 型 | NULL | 既定値 | 制約 | 説明・値仕様 |
| :-: | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `id` | `INTEGER` | 不可 | 自動採番 | `PRIMARY KEY AUTOINCREMENT` | 単調増加シーケンス ID（削除後も再利用されない） |
| 2 | `timestamp` | `TEXT` | 不可 | — | — | イベント発生日時（ISO 8601 JST、秒精度） |
| 3 | `operator_id` | `TEXT` | 不可 | `'SYSTEM'` | — | 操作者 ID。システム自動処理時は `'SYSTEM'` |
| 4 | `operator_name` | `TEXT` | 不可 | `'システム'` | — | 操作時点の担当者表示名スナップショット（論理無効化後も当時の氏名を保持）。未ログイン画面からのキオスク端末操作時は `'未ログイン画面'`（`operator_id='SYSTEM'`, `operator_role='system'`）を格納 |
| 5 | `operator_role` | `TEXT` | 不可 | `'system'` | — | 操作時点のロール（`'operator'` / `'admin'` / `'system'`。未登録 ID での通常ログイン失敗・再認証失敗時は `'unknown'` を記録する場合あり） |
| 6 | `action` | `TEXT` | 不可 | — | — | イベント種別コード（下表の全 34 種） |
| 7 | `status` | `TEXT` | 不可 | — | — | 結果ステータス（`'PASS'` / `'WARN'` / `'ERROR'` / `'BLOCKED'` / `'INFO'`） |
| 8 | `filename` | `TEXT` | 不可 | `''` | — | 対象ファイル名（パス除外のファイル名のみ。該当なしは空文字） |
| 9 | `input_sha256` | `TEXT` | 不可 | `''` | — | 処理前ファイル・取込ファイル・復元アーカイブの SHA-256（小文字 64 桁 hex） |
| 10 | `output_sha256` | `TEXT` | 不可 | `''` | — | 承認出力ファイル・エクスポート CSV／辞書／BCP アーカイブの SHA-256 |
| 11 | `dictionary_sha256` | `TEXT` | 不可 | `''` | — | 処理時点の有効辞書（`dictionary.db`）の正規化 SHA-256（§3.1 参照） |
| 12 | `entity_counts_json` | `TEXT` | 不可 | `'{}'` | — | 検出エンティティ種別ごとの件数 JSON（`ensure_ascii=False, sort_keys=True`） |
| 13 | `recheck_warnings_count` | `INTEGER` | 不可 | `0` | — | 第 3 段階独立再検査の警告件数 |
| 14 | `manual_edited` | `INTEGER` | 不可 | `0` | — | 手動修正有無。`0`＝自動結果のまま、`1`＝担当者による手動修正あり |
| 15 | `processing_ms` | `INTEGER` | 不可 | `0` | — | 匿名化処理所要時間（ミリ秒） |
| 16 | `note` | `TEXT` | 不可 | `''` | — | 補足メタ情報（`key=value; ...` 形式またはチェックポイント JSON）。**生データ本文・PIN・辞書語句平文は格納厳禁** |
| 17 | `prev_hash` | `TEXT` | 不可 | — | — | 直前 `id` 行の `entry_hash`。チェーン起点行は `'GENESIS'`、旧 DB 移行行は `'LEGACY'` |
| 18 | `entry_hash` | `TEXT` | 不可 | — | — | 本行の改ざん検知ハッシュ（SHA-256 小文字 64 桁 hex）。旧 DB 移行行は `'LEGACY'` |

#### インデックス定義

| インデックス名 | 対象テーブル | カラム | 用途 |
| :--- | :--- | :--- | :--- |
| `idx_audit_logs_ts` | `audit_logs` | `(timestamp)` | 日時順参照・期間フィルタリング補助 |
| `idx_audit_logs_action` | `audit_logs` | `(action)` | アクション別フィルタリング（`fetch_recent(action=...)` 等） |

#### 記録対象 `action` 一覧（コード確認済み 34 種・`CLOCK_GUARD_BYPASS_ACTIONS` 全 17 種）

| カテゴリ | `action` | 時刻異常時バイパス (`CLOCK_GUARD_BYPASS_ACTIONS`) | 主な記録内容 |
| :--- | :--- | :---: | :--- |
| **認証・セッション** | `LOGIN_OK` | ✅ | ログイン成功 |
| | `LOGIN_FAIL` | ✅ | 認証・再認証失敗、連続失敗ロック発動（`locked_sec` 等） |
| | `LOGOUT` | ✅ | 明示ログアウト |
| | `AUTO_LOCK` | ✅ | 無操作タイムアウト自動ロック（`timeout_min`） |
| **匿名化・搬出・隔離** | `ANONYMIZE` | ❌（ブロック対象） | 匿名化実行（`input_sha256`, `dictionary_sha256`, `entity_counts_json`, `recheck_warnings_count`, `processing_ms`） |
| | `APPROVE_EXPORT` | ❌（ブロック対象） | USB 保存承認（`input_sha256`, `output_sha256`, `dictionary_sha256`, `manual_edited`） |
| | `APPROVE_DOWNLOAD` | ❌（ブロック対象） | ブラウザダウンロード承認 |
| | `QUARANTINE` | ❌（ブロック対象） | 隔離移動（`filename`, `input_sha256`, 隔離理由） |
| | `DISCARD` | ❌（ブロック対象） | 未保存作業破棄・前担当者作業破棄 |
| **辞書管理** | `DICT_ADD` | ❌（ブロック対象） | 語句追加・再有効化（カテゴリ・辞書ハッシュ。語句平文は非保存） |
| | `DICT_DELETE` | ❌（ブロック対象） | 語句論理無効化（カテゴリ・辞書ハッシュ。語句平文は非保存） |
| | `DICT_CATEGORY_ADD` | ❌（ブロック対象） | カスタム辞書カテゴリ追加・再有効化（隠しフラグ有効＋管理者のみ、`category_key`・辞書ハッシュ） |
| | `DICT_CATEGORY_DISABLE` | ❌（ブロック対象） | カスタム辞書カテゴリ論理無効化（隠しフラグ有効＋管理者のみ、`category_key`・辞書ハッシュ） |
| | `RECHECK_EXCL_ADD` | ❌（ブロック対象） | 敬称チェック誤検出除外語句の追加・再有効化（管理者のみ、`rule=REMAINING_HONORIFIC_NAME`, `exclusions_sha256`。語句平文は非保存） |
| | `RECHECK_EXCL_DELETE` | ❌（ブロック対象） | 敬称チェック誤検出除外語句の論理無効化（管理者のみ、`rule=REMAINING_HONORIFIC_NAME`, `exclusions_sha256`。語句平文は非保存） |
| | `DICT_EXPORT` | ❌（ブロック対象） | 管理者辞書エクスポート（`scope`, 件数, 暗号化有無, `output_sha256`, `dictionary_sha256`） |
| | `DICT_IMPORT` | ❌（ブロック対象） | 他拠点辞書マージ取込（形式, `pack_id`, `added`/`skipped`, `input_sha256`, `dictionary_sha256`） |
| | `DICT_PACK_IMPORT` | ❌（ブロック対象） | 署名付き更新辞書パック取込（`pack_id`, `pack_type`, `version`, 件数, ハッシュ） |
| **アカウント・設定** | `USER_ADD` | ✅ | 担当者登録（対象 `operator_id`, ロール） |
| | `USER_DISABLE` | ✅ | 担当者論理無効化（対象 `operator_id`） |
| | `USER_PIN_RESET` | ✅ | 担当者 PIN 再設定（PIN 値自体は記録しない） |
| | `SETTINGS_UPDATE` | ❌（ブロック対象） | 管理者詳細オプション更新（変更後値） |
| **監査・保持** | `AUDIT_VERIFY` | ✅ | 全件ハッシュチェーン整合性検証結果（`total`, `verified`, `legacy`, `tampered`） |
| | `AUDIT_EXPORT` | ✅ | 監査提出用 CSV＋検証レポート出力（`period`, 件数, `csv_sha256`） |
| | `RETENTION_PRUNE` | ✅ | 保持期間超過ローテーションのチェックポイント（下述 JSON） |
| **BCP・バックアップ** | `BACKUP_EXPORT` | ❌（ブロック対象） | 暗号化 BCP バックアップ作成（アーカイブ名, `output_sha256`, 各 DB 件数） |
| | `BACKUP_RESTORE` | ❌（復元時内部追記） | 暗号化 BCP バックアップ復元完了（`input_sha256`, `dictionary_sha256`, 退避先情報） |
| **オフライン時刻防衛** | `TIME_CHECK` | ✅ | 管理者時刻点検（ズレなし確認／30日超未来飛び解除アンカー） |
| | `TIME_ADJUST` | ✅ | 管理者時刻校正（`before`, `after`, `delta_sec`, `reason`。成功時は時刻アンカー更新） |
| | `CLOCK_ANOMALY` | ✅ | 時刻異常検知（`kind=rollback\|future_jump\|release_floor`, `now`, `reference`） |
| **キオスク端末制御** | `USB_EJECT` | ✅ | 承認済み USB の安全取り外し（`label=<name>[; error=...]`。UI 上はログイン後 3 画面から実行、API `src/priv_helper.py` は `current_user=None` も許容） |
| | `SYSTEM_POWEROFF` | ✅ | キオスク UI からの端末電源オフ（未ログイン画面からも実行可、`mode=poweroff; source=logged_in\|login_screen[; error=...]`、`src/priv_helper.py`） |
| | `SYSTEM_REBOOT` | ✅ | キオスク UI からの端末再起動（未ログイン画面からも実行可、`mode=reboot; source=logged_in\|login_screen[; error=...]`、`src/priv_helper.py`） |
| | `MAINTENANCE_MODE_ENTER` | ✅ | 保守モード切替（管理者 PIN 再認証＋DB 実ロール検証済、`trigger=admin_settings_reauth[; error=...]`、`src/priv_helper.py`） |

> ※上記の運用アクション 34 種とは別に、旧 DB 移行時に `action` 列が空の破損行が存在した場合の防御用フォールバックとして `action='LEGACY'`（`src/audit_migration.py`）を補完する場合がある。

#### ハッシュチェーン算出・検証規則

1. **`entry_hash` 算出（`audit_verify.compute_entry_hash`）**:
   以下の 16 キー（`id` と `entry_hash` を除く全項目）からなる辞書を `json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))` で正規化 JSON 文字列化し、UTF-8 バイト列の SHA-256（小文字 64 桁 hex）を算出する。
   - 対象キー：`prev_hash`, `timestamp`, `operator_id`, `operator_name`, `operator_role`, `action`, `status`, `filename`, `input_sha256`, `output_sha256`, `dictionary_sha256`, `entity_counts_json`, `recheck_warnings_count`（int）, `manual_edited`（int）, `processing_ms`（int）, `note`
2. **起点ハッシュ (`prev_hash`) 決定**:
   - テーブルが空、または直前末尾行の `entry_hash == 'LEGACY'` の場合 ➔ `'GENESIS'`
   - それ以外 ➔ 直前末尾行（`ORDER BY id DESC LIMIT 1`）の `entry_hash`
3. **検証アルゴリズム（`audit_verify.verify_audit_rows`）**:
   - 先頭に連続する `prev_hash == 'LEGACY' AND entry_hash == 'LEGACY'` のブロックを移行履歴として分離する。
   - 以降のチェーン行すべてについて：① `LEGACY` 混入なし、② `compute_entry_hash` の再計算一致、③ 隣接行で `row.prev_hash == prev_row.entry_hash` を検証する。
   - チェーン先頭行の `prev_hash` が `'GENESIS'` でない場合、チェーン内の最新の有効な `RETENTION_PRUNE` チェックポイントの `note` JSON における `pruned_tail_hash == first_row.prev_hash` かつ `pruned_until_id < first_row.id` を満たせば正規ローテーション済み（改ざん 0 件）と判定する。
4. **`RETENTION_PRUNE` の `note` JSON 構造**:
   ```json
   {
     "plan": "direct",
     "retention_days": 7,
     "pruned_count": 42,
     "pruned_until_id": 120,
     "pruned_from": "2026-12-01T09:00:00+09:00",
     "pruned_to": "2026-12-17T17:30:00+09:00",
     "pruned_tail_hash": "<削除末尾行のentry_hash>"
   }
   ```
5. **非信頼時刻マーカー (`clock_untrusted=1`)**:
   - 時刻異常発生中にバイパス許可された制御イベント（`CLOCK_ANOMALY` / `TIME_CHECK` / `TIME_ADJUST` 以外）や、バックアップ最新時刻から 30 日超経過した端末での `BACKUP_RESTORE` には、`note` へ `clock_untrusted=1` が付与される。
   - `clock_untrusted=1` を含む行、`CLOCK_ANOMALY` 行、および失敗した `TIME_CHECK` / `TIME_ADJUST` 行は、時刻防衛の信頼基準時刻 `T_last` 算出から除外される。

---

### 2.5 `audit_meta`（監査・マイグレーション・時刻防衛メタデータ KVS）

マイグレーション完了状態および 7 日ローテーション等で `audit_logs` から過去行が削除された後も保持すべき時刻防衛基準を永続化する KVS テーブル。実装元：[src/audit_log.py](../src/audit_log.py)。

#### DDL
```sql
CREATE TABLE IF NOT EXISTS audit_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
```

#### カラム定義

| カラム名 | 型 | NULL | 既定値 | 制約 | 説明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| `key` | `TEXT` | 不可 | — | `PRIMARY KEY` | メタデータキー名 |
| `value` | `TEXT` | 不可 | — | — | メタデータ値（文字列） |

#### 管理対象キー一覧（実装定義 7 キー）

| `key` | 値形式・例 | 用途・更新契機 |
| :--- | :--- | :--- |
| `schema_migrated_at` | ISO 8601 JST 日時 | Step A 以前の旧 `audit_logs` テーブルをインプレース移行した日時 |
| `legacy_db_migrated` | ISO 8601 JST 日時、または `skipped_chained_non_empty:<日時>` / `empty_source:<日時>` | 旧 `DATA/02_Processing/audit_log.db` の移行完了・スキップ記録（二重移行防止） |
| `legacy_db_migrated_count` | 整数文字列（例：`"15"`） | 旧 DB から先頭 `LEGACY` ブロックへ移行したレコード件数 |
| `last_clock_anomaly_signature` | `rollback:<ref_iso>` / `future_jump:<ref_iso>` / `release_floor:<floor_iso>` | 同一時刻異常エピソードにおける `CLOCK_ANOMALY` の重複記録抑止キー。成功した `TIME_CHECK` / `TIME_ADJUST` 記録時に `DELETE` される |
| `last_clock_check_at` | ISO 8601 JST 日時 | 最終の成功 `TIME_CHECK` または `TIME_ADJUST` 実施日時（ローテーション削除後も 30 日定期点検基準を維持） |
| `last_clock_check_action` | `'TIME_CHECK'` / `'TIME_ADJUST'` | `last_clock_check_at` に対応するアクション種別 |
| `clock_monitor_started_at` | ISO 8601 JST 日時 | 最古の信頼監査ログ日時（初回記録時に `INSERT OR IGNORE`、ローテーション時にも保全し未点検時の 30 日起算点を維持） |

---

## 3. `DATA/db/dictionary.db` テーブル仕様（4 テーブル・3 インデックス）

### 3.1 `dictionary_terms`（マスタ＋オプション＋お客様育成辞書）

ベンダ標準マスタ、買い切りオプション辞書、および現場で追加した顧客育成語句を一元管理し、更新辞書マージ時にも顧客育成資産・誤検出除外設定を非破壊で保護するテーブル。実装元：[src/dictionary.py](../src/dictionary.py)。

#### DDL およびインデックス
```sql
CREATE TABLE IF NOT EXISTS dictionary_terms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    term TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('vendor_master', 'option_pack', 'user_custom')),
    pack_id TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    added_by TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(category, term)
);

CREATE INDEX IF NOT EXISTS idx_dict_active_cat ON dictionary_terms(is_active, category);
CREATE INDEX IF NOT EXISTS idx_dict_source ON dictionary_terms(source);
```

#### カラム定義

| No | カラム名 | 型 | NULL | 既定値 | 制約 | 説明・値仕様 |
| :-: | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `id` | `INTEGER` | 不可 | 自動採番 | `PRIMARY KEY AUTOINCREMENT` | 内部サロゲートキー |
| 2 | `category` | `TEXT` | 不可 | — | `UNIQUE(category, term)` | カテゴリコード（前後空白除去済み）。標準 8 カテゴリ：`LOCAL_FACILITY`（施設名）／`LOCAL_ORG`（団体・企業名）／`LOCAL_AREA`（地域名）／`PERSON`（人名）／`LOCAL_PRODUCT`（商品名・サービス名）／`LOCAL_PROJECT`（プロジェクト・案件名）／`LOCAL_DEPT`（部署・チーム名）／`LOCAL_OTHER`（その他）。加えて、隠しフラグ有効時は `dictionary_categories` に登録したカスタムカテゴリ（`CUSTOM_01` 等）も利用可能 |
| 3 | `term` | `TEXT` | 不可 | — | `UNIQUE(category, term)` | 登録語句（前後空白除去済み） |
| 4 | `source` | `TEXT` | 不可 | — | `CHECK (source IN ('vendor_master', 'option_pack', 'user_custom'))` | 出自区分。<br>・`vendor_master`：初期シード／月額更新辞書マスタ<br>・`option_pack`：買い切りオプション辞書<br>・`user_custom`：現場追加・他拠点カスタム取込語句 |
| 5 | `pack_id` | `TEXT` | 不可 | `''` | — | 取込元パック ID（`dictionary_packs.pack_id` への論理参照）。`user_custom` は空文字 `''` |
| 6 | `is_active` | `INTEGER` | 不可 | `1` | — | 有効フラグ。`1`＝匿名化検出対象、`0`＝論理無効化（誤検出除外設定として永続保持） |
| 7 | `added_by` | `TEXT` | 不可 | — | — | 登録・再有効化した操作者の `operator_id`（初期シードは `'SYSTEM'`） |
| 8 | `note` | `TEXT` | 不可 | `''` | — | 任意メモ |
| 9 | `created_at` | `TEXT` | 不可 | — | — | 登録日時（ISO 8601 JST） |
| 10 | `updated_at` | `TEXT` | 不可 | — | — | 最終更新日時（ISO 8601 JST） |

#### インデックス定義

| インデックス名 | 対象テーブル | カラム | 用途 |
| :--- | :--- | :--- | :--- |
| `idx_dict_active_cat` | `dictionary_terms` | `(is_active, category)` | 起動時・変更時の有効語句ロード（`WHERE is_active = 1`）およびカテゴリ絞込 |
| `idx_dict_source` | `dictionary_terms` | `(source)` | 顧客育成語句（`source = 'user_custom'`）のみのエクスポート・棚卸し抽出 |

#### 非破壊運用・ハッシュ算出・コンパイル仕様
- **顧客資産 100% 非破壊マージ**:
  - 署名付き更新辞書パック取込（`import_dictionary_pack`）および他拠点カスタム辞書取込（`import_custom_terms`）では、`(category, term)` がすでに存在する場合、`source`（`user_custom` 等）および `is_active`（`0` の除外設定）を問わず**一切上書き・再有効化せずスキップ**する。
- **無効化・再有効化**:
  - `disable_term` は `is_active = 0` へ更新し物理削除しない。
  - `add_term` で既存の `is_active = 0` 語句を再登録した場合は、元の `source`・`pack_id` を維持したまま `is_active = 1` へ復帰させる。
- **正規化辞書ハッシュ（`dictionary_sha256`）算出規則**:
  - `WHERE is_active = 1` の `(category, term)` ペアを重複除去してタプル昇順ソートし、`json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))` の UTF-8 バイト列から SHA-256 を算出する。
  - これにより `VACUUM`・WAL チェックポイント・無効行・`note` 変更の影響を受けず、匿名化時に有効だった語句集合を決定論的に証明できる。
- **メモリ事前コンパイル**:
  - 起動時および辞書更新（`reload`）時に、有効語句をカテゴリ別の文字 Trie 最適化正規表現（`build_trie_regex`）へコンパイルしてメモリ保持する。

---

### 3.2 `dictionary_packs`（辞書パック・カスタム取込履歴）

初期シード、署名付き更新辞書 USB、買い切りオプション辞書、および他拠点カスタム辞書の取込履歴を管理するテーブル。実装元：[src/dictionary.py](../src/dictionary.py)。

#### DDL
```sql
CREATE TABLE IF NOT EXISTS dictionary_packs (
    pack_id TEXT PRIMARY KEY,
    pack_name TEXT NOT NULL,
    pack_type TEXT NOT NULL CHECK (pack_type IN ('vendor_master', 'option_pack', 'custom_import')),
    version TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    imported_by TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    added_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0
);
```

#### カラム定義

| No | カラム名 | 型 | NULL | 既定値 | 制約 | 説明・値仕様 |
| :-: | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `pack_id` | `TEXT` | 不可 | — | `PRIMARY KEY` | パック識別子。<br>・初期シード：`'initial_seed'`<br>・更新／オプションパック：パック JSON の `pack_id`<br>・カスタム取込：`'custom_YYYYMMDD_HHMMSS_<file_sha256先頭8文字>'` |
| 2 | `pack_name` | `TEXT` | 不可 | — | — | パック表示名（初期シードは `'初期地元辞書シード'`） |
| 3 | `pack_type` | `TEXT` | 不可 | — | `CHECK (pack_type IN ('vendor_master', 'option_pack', 'custom_import'))` | 取込種別（`'vendor_master'` / `'option_pack'` / `'custom_import'`） |
| 4 | `version` | `TEXT` | 不可 | — | — | パックバージョン文字列（初期シードは `'initial'`、カスタム取込は `'1.0'`） |
| 5 | `file_sha256` | `TEXT` | 不可 | — | — | 取込元ファイルまたは正規化 JSON の SHA-256（小文字 64 桁 hex） |
| 6 | `imported_by` | `TEXT` | 不可 | — | — | 取込実行者の `operator_id`（初期シードは `'SYSTEM'`） |
| 7 | `imported_at` | `TEXT` | 不可 | — | — | 取込日時（ISO 8601 JST） |
| 8 | `added_count` | `INTEGER` | 不可 | `0` | — | 新規追加された語句件数 |
| 9 | `updated_count` | `INTEGER` | 不可 | `0` | — | 更新された語句件数（現行非破壊マージ仕様では `0`） |
| 10 | `skipped_count` | `INTEGER` | 不可 | `0` | — | 既存登録・除外設定保護によりスキップされた語句件数 |

※同一 `pack_id` を再取込した場合は `INSERT OR REPLACE` により最新取込履歴で更新される。

---

### 3.3 `dictionary_categories`（カスタム辞書カテゴリ定義）

契約端末向けに隠し機能フラグ（`config/.custom_dict_categories`）が有効な場合のみ管理者 UI から追加・無効化・再有効化できるカスタム辞書カテゴリのメタデータ定義テーブル。実装元：[src/dictionary.py](../src/dictionary.py)。

#### DDL
```sql
CREATE TABLE IF NOT EXISTS dictionary_categories (
    category_key TEXT PRIMARY KEY,
    display_label TEXT NOT NULL,
    short_label TEXT NOT NULL,
    bg_color TEXT NOT NULL,
    fg_color TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
```

#### カラム定義

| No | カラム名 | 型 | NULL | 既定値 | 制約 | 説明・値仕様 |
| :-: | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `category_key` | `TEXT` | 不可 | — | `PRIMARY KEY` | 自動採番等のカテゴリ識別キー（例：`CUSTOM_01`） |
| 2 | `display_label` | `TEXT` | 不可 | — | — | 設定画面・プルダウン等で表示するカテゴリ名称 |
| 3 | `short_label` | `TEXT` | 不可 | — | — | 検出ハイライトチップ等で表示する短縮ラベル |
| 4 | `bg_color` | `TEXT` | 不可 | — | — | ハイライト表示用背景色コード |
| 5 | `fg_color` | `TEXT` | 不可 | — | — | ハイライト表示用文字色コード |
| 6 | `is_active` | `INTEGER` | 不可 | `1` | — | 有効フラグ。`1`＝有効、`0`＝論理無効化 |
| 7 | `created_by` | `TEXT` | 不可 | — | — | 作成者の `operator_id`（他拠点取込時は取込実行者等） |
| 8 | `created_at` | `TEXT` | 不可 | — | — | 作成日時（ISO 8601 JST） |
| 9 | `updated_at` | `TEXT` | 不可 | — | — | 最終更新日時（ISO 8601 JST） |

#### 運用・連携ルール・アプリ層バリデーション
- **キー・名称・配色の制約（`src/dictionary.py`）**:
  - `category_key`: `^[A-Z][A-Z0-9_]{1,23}$`（2〜24 文字・通常は `CUSTOM_01` 形式で自動採番）。標準 8 カテゴリおよび内部エンティティ・予約名を含む **予約キー 20 種**（`LOCAL_FACILITY`, `LOCAL_ORG`, `LOCAL_AREA`, `PERSON`, `LOCAL_PRODUCT`, `LOCAL_PROJECT`, `LOCAL_DEPT`, `LOCAL_OTHER`, `JP_PHONE`, `EMAIL_ADDRESS`, `JP_POSTAL_CODE`, `JP_ADDRESS`, `JP_MY_NUMBER`, `JP_DATE`, `DATE_TIME`, `LOCATION`, `ORG`, `ORGANIZATION`, `PII`, `ALL`）は作成・無効化禁止。
  - `display_label`: 1〜30 文字、標準 8 カテゴリ表示名および既存カスタムカテゴリ名との重複禁止。`short_label` は 6 文字以内（未指定時は `display_label[:4]`）。
  - `bg_color` / `fg_color`: 8 色 WCAG AA パステルパレット（`CUSTOM_CATEGORY_COLOR_PALETTE`）から自動割当（他拠点インポート時は `^#[0-9A-Fa-f]{6}$` を検証）。
- 辞書エクスポート／インポート（`.json` / `.cgdict`）では、`payload["category_metadata"]` を通じてカスタムカテゴリ定義も非破壊で引き継がれる（[src/dict_transfer.py](../src/dict_transfer.py)）。
- 隠しフラグ（`config/.custom_dict_categories`）が無効な端末でも、既存の DB テーブル・定義済みカスタムカテゴリ語句のデータ保全を妨げない。

---

### 3.4 `recheck_exclusions`（敬称チェック誤検出除外リスト）

独立再検査（[src/rechecker.py](../src/rechecker.py)）の敬称チェック（`REMAINING_HONORIFIC_NAME`）で誤って赤枠「要確認」となる一般語（例：`同様` / `仕様` / `模様`）のみを**管理者専用**で完全一致除外するテーブル。実装元：[src/dictionary.py](../src/dictionary.py) / [src/pipeline.py](../src/pipeline.py)。

#### DDL およびインデックス
```sql
CREATE TABLE IF NOT EXISTS recheck_exclusions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL UNIQUE,
    is_active INTEGER NOT NULL DEFAULT 1,
    added_by TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_recheck_excl_active ON recheck_exclusions(is_active);
```

#### カラム定義

| No | カラム名 | 型 | NULL | 既定値 | 制約 | 説明・値仕様 |
| :-: | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `id` | `INTEGER` | 不可 | 自動採番 | `PRIMARY KEY AUTOINCREMENT` | 内部サロゲートキー |
| 2 | `term` | `TEXT` | 不可 | — | `UNIQUE` | 除外対象語句（前後空白除去済み・2〜30 文字、`RECHECK_HONORIFIC_TERM_PATTERN` 完全一致必須） |
| 3 | `is_active` | `INTEGER` | 不可 | `1` | — | 有効フラグ。`1`＝除外有効、`0`＝論理無効化（解除・再有効化可能） |
| 4 | `added_by` | `TEXT` | 不可 | — | — | 登録・再有効化した管理者の `operator_id` |
| 5 | `note` | `TEXT` | 不可 | `''` | — | 任意メモ |
| 6 | `created_at` | `TEXT` | 不可 | — | — | 登録日時（ISO 8601 JST） |
| 7 | `updated_at` | `TEXT` | 不可 | — | — | 最終更新日時（ISO 8601 JST） |

#### インデックス定義

| インデックス名 | 対象テーブル | カラム | 用途 |
| :--- | :--- | :--- | :--- |
| `idx_recheck_excl_active` | `recheck_exclusions` | `(is_active)` | 起動時・変更時の有効除外語句ロード（`WHERE is_active = 1`） |

#### 運用・安全ガードレール
- **管理者専用＆二重権限検証**: 追加・無効化・再有効化は `pipeline.py`（`_assert_recheck_exclusion_admin`）にてロール権限（`manage_settings`）および `AuthStore` 上の有効管理者アカウントを二重検証し、操作時に `RECHECK_EXCL_ADD` / `RECHECK_EXCL_DELETE` を語句平文非保存（`exclusions_sha256` 記録）で監査ログへ記録する。
- **適用スコープ厳格限定**: `rechecker.py` において `rule_name == "REMAINING_HONORIFIC_NAME"` の**完全一致**のみを抑止する。電話番号・メール・郵便番号・マイナンバー・都道府県住所および地元辞書警告（`REMAINING_LOCAL_DICT(*)`）は一切抑止しない。
- **登録バリデーション（`validate_recheck_exclusion_term`）**: 2〜30 文字・制御文字禁止・`@` 禁止・数字/記号のみ禁止・`RECHECK_HONORIFIC_TERM_PATTERN` 完全一致必須（長文入力時は敬称部分語句を案内）。
- **処理待ち警告の即時再同期**: 追加・無効化・再有効化時に `refresh_pending_recheck_warnings` が保留中アイテムの `recheck_warnings` を最新設定で再計算する。
- **BCP バックアップ互換性**: `dictionary.db` のオンラインバックアップ（`sqlite3.Connection.backup()`）で `recheck_exclusions` も丸ごと保護・復元される（復元前必須テーブル検査は v1.22 以前バックアップとの後方互換のため `dictionary_terms`, `dictionary_packs` を必須とし、`recheck_exclusions` は起動時 DDL で自動保証する）。

---

## 4. マイグレーション・保持ローテーション・バックアップ／復元・保護仕様

### 4.1 初期化および自動マイグレーション

| 対象 DB | 移行パターン | 発動条件 | 処理内容 |
| :--- | :--- | :--- | :--- |
| `DATA/db/audit.db` | **インプレーススキーマ移行**（`audit_migration.migrate_inplace_schema`） | `audit_logs` が存在し、必須 6 列（`input_sha256`, `output_sha256`, `dictionary_sha256`, `manual_edited`, `prev_hash`, `entry_hash`）のいずれかが不足 | `audit_logs` を `audit_logs_legacy_tmp` へリネーム ➔ 新スキーマで `audit_logs` 作成 ➔ 旧 `file_sha256` を `input_sha256` へ引き継ぎつつ全行を `prev_hash='LEGACY', entry_hash='LEGACY'` で移送 ➔ 一時テーブル削除 ➔ `audit_meta.schema_migrated_at` 記録 |
| `DATA/db/audit.db` | **旧 DB ファイル移行**（`audit_migration.maybe_migrate_legacy_db`） | `DATA/02_Processing/audit_log.db` が存在し、`audit_meta.legacy_db_migrated` が未記録 | すでにハッシュチェーン行が存在する場合は `skipped_chained_non_empty:<日時>` を記録してスキップ。未存在時は旧 DB の全行を先頭 `LEGACY` ブロックとしてコピーし、`legacy_db_migrated`・`legacy_db_migrated_count` を記録（旧ファイル自体は非削除） |
| `DATA/db/dictionary.db` | **初期シード JSON 移行**（`_migrate_from_seed_json`） | `dictionary_terms` 0 件かつ `dictionary_packs` 0 件かつ `config/local_dictionary.json` が存在 | 全カテゴリ・語句を `source='vendor_master'`, `pack_id='initial_seed'`, `is_active=1`, `added_by='SYSTEM'` で登録し、`dictionary_packs` へ `'initial_seed'` を記録（元 JSON は保持） |

### 4.2 監査ログ保持ローテーション（`prune_expired_logs`）

- **保持期間基準**: `config/plan_policy.json` の `audit_retention_days`（標準プラン `1825` 日／直販プラン `7` 日）。ファイル欠損・破損時は安全側既定値（`1825` 日）へフォールバックする。
- **実行前の 2 大安全弁**:
  1. 事前ハッシュチェーン検証で不整合がある場合 ➔ 証拠保全のため削除中止（`skipped_reason="integrity_error"`）。
  2. OS 時刻異常（`now < T_last` の巻き戻し、または `now - T_last > 30日` の未来飛び）がある場合 ➔ 誤消去防止のため削除中止（`skipped_reason="clock_rollback_guard"` / `"clock_future_jump_guard"`）。
- **削除・チェックポイント手順（単一 `BEGIN IMMEDIATE` トランザクション内）**:
  1. 先頭から `timestamp < cutoff` の連続行を削除対象として収集する（非信頼時刻行は後続の信頼行が期限切れになるまで削除対象に含めない）。
  2. 削除によって最終点検日時・最古信頼時刻が失われないよう `audit_meta`（`last_clock_check_at`, `last_clock_check_action`, `clock_monitor_started_at`）へ保全する。
  3. 削除末尾行の `id`・`entry_hash`・期間・件数を JSON 化した `RETENTION_PRUNE` 行をチェーン末尾へ追記する。
  4. `DELETE FROM audit_logs WHERE id <= pruned_until_id` を実行して `COMMIT` する。

### 4.3 BCP オンラインバックアップおよび復元（`src/bcp_backup.py`）

- **オンラインスナップショット作成（`create_bcp_backup`）**:
  1. 稼働中ファイルへの直接コピーを禁止し、`sqlite3.Connection.backup()` により `audit.db` と `dictionary.db` の一貫スナップショットを取得する。
  2. スナップショット上の `audit.db` に対して全件ハッシュチェーン検証を実施（改ざん検知時は作成中止）。
  3. 両スナップショットへ `PRAGMA wal_checkpoint(TRUNCATE);` ➔ `PRAGMA journal_mode=DELETE;` を実行し `-wal`/`-shm`/`-journal` 残骸を排除したうえで `PRAGMA integrity_check;` を通過させる。
  4. `db/audit.db`, `db/dictionary.db`, `config/plan_policy.json`, `config/local_dictionary.json`, `backup_manifest.json`（全ファイル SHA-256・サイズ・件数・`dictionary_sha256`・検証結果。※`config/.custom_dict_categories` は端末契約フラグのため意図的に非同梱）を `scrypt`（`N=32768, r=8, p=1`）＋`AES-256-GCM`（マジック `CGBKP001`、アーカイブ／展開上限 512 MiB・200 ファイルの DoS 防御付き）で暗号化し、`USB:/バックアップ_出力/cleangate_backup_YYYYMMDD_HHMMSS.cgbackup`（＋`.sha256`）へ出力する。
  5. ライブ `audit.db` へ `BACKUP_EXPORT` を追記する。
- **復元 6 ステップ検証と自動ロールバック（`restore_bcp_backup`）**:
  1. `.sha256` 検証 ➔ パスフレーズ復号 ➔ `backup_manifest.json` の全ファイル構成・サイズ・SHA-256 照合。
  2. 両 DB の `PRAGMA integrity_check;`、必須テーブル存在確認（`audit.db`: `users`, `audit_logs` ／ `dictionary.db`: `dictionary_terms`, `dictionary_packs`。※`dictionary_categories`・`recheck_exclusions` も `dictionary.db` スナップショット内に丸ごと同梱・復元され、旧版バックアップ復元時は起動時初期化で自動補完）、`dictionary_sha256` 照合、`audit.db` 全件ハッシュチェーン検証（改ざん 0 件）、有効管理者 1 名以上の存在確認、および **3 下限時刻検証**（現在時刻がバックアップ内 `audit.db` の最新信頼時刻・`backup_manifest.json` の作成日時・ローカル `RELEASE_INFO.txt` のビルド日時のいずれより過去でないこと）。
  3. 既存ローカル DB を `DATA/db/_pre_restore_backups/pre_restore_YYYYMMDD_HHMMSS/` へオンラインバックアップ退避。
  4. `sqlite3.Connection.backup()` で復元適用（既存の `config/plan_policy.json` および `config/local_dictionary.json` は保護し、未存在時のみ復元配置）。
  5. 復元済み `audit.db` 末尾へ `BACKUP_RESTORE` を追記し、事後ハッシュチェーン検証を実施。途中失敗・検証 NG 時は退避ディレクトリから元の両 DB を自動ロールバック復元する。

### 4.4 オフライン更新時の永続データ保護

[cleangate-install.sh](../cleangate-install.sh) によるコード更新時、`src/`・`scripts/`・`tests/`・`assets/` のみがクリーン同期され、以下の永続 DB・設定領域は上書き・削除対象外として保護される（キオスク配置時は `/opt/ai-cleangate/` が `root:root` 読み取り専用で同期され、データ領域 `/var/lib/cleangate/DATA/` は別ディレクトリとして非接触保護される）。
- `DATA/`（`DATA/db/audit.db`, `DATA/db/dictionary.db`, `DATA/db/_pre_restore_backups/`, 旧 `DATA/02_Processing/audit_log.db` を含む）
- `config/local_dictionary.json`（既存優先でスキップ）
- `config/plan_policy.json`（既存優先でスキップ）
- `config/.custom_dict_categories`（既定は新規配置なし・契約端末の既存設定は保持。`--with-custom-categories` で配置／`--without-custom-categories` で削除）
