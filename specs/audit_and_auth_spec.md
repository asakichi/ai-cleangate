# AI CleanGate 認証・監査・オフライン時刻防衛 設計仕様書

- **文書版数**: v1.9（Version 1.41 実装同期：全画面ウィンドウ幅最適化・トップバー 1 行固定・左ペインラジオ CSS 修正・WCAG 2.2 2.5.8 ターゲットサイズ・要確認キーボードジャンプ反映版）
- **作成日**: 2026-12-24（最終改訂：2027-01-02）
- **ステータス**: **実装・自動テスト検証済み（Version 1.41 準拠）** — 認証（[src/auth.py](../src/auth.py)）・監査ログ（[src/audit_log.py](../src/audit_log.py) / [src/audit_migration.py](../src/audit_migration.py) / [src/audit_policy.py](../src/audit_policy.py) / [src/audit_verify.py](../src/audit_verify.py)）・時刻防衛（[src/clock_guard.py](../src/clock_guard.py)）・特権分離クライアント（[src/priv_helper.py](../src/priv_helper.py)）・育成辞書 2DB ＆ 敬称誤検出除外 ＆ 転送（[src/dictionary.py](../src/dictionary.py) / [src/dict_transfer.py](../src/dict_transfer.py)）・匿名化／独立再検査エンジン（[src/common.py](../src/common.py) / [src/anonymizer.py](../src/anonymizer.py) / [src/rechecker.py](../src/rechecker.py)）・暗号化 BCP バックアップ（[src/bcp_backup.py](../src/bcp_backup.py) / [src/crypto_archive.py](../src/crypto_archive.py)）・通信遮断検知（[src/network_status.py](../src/network_status.py)）・UI 群（`src/ui/`・[src/ui/warning_jump.py](../src/ui/warning_jump.py)）・起動鍵 USB ＆ OS 自動ログイン（[scripts/cleangate-bootkey.sh](../scripts/cleangate-bootkey.sh) / [scripts/setup-kiosk-autologin.sh](../scripts/setup-kiosk-autologin.sh)）・キオスク専用機化スクリプト群（`scripts/kiosk/`）まで実装・開発機ユニットテスト（**113 passed**）および 300 ファイル評価コーパス検証済み（Ubuntu 評価機でのキオスク実機確認進捗は [kiosk_spec.md](kiosk_spec.md) §8 参照：5 大項目のうち 3 項目`【確認済み】`、残 2 項目`【未検証】`）。
- **関連文書**: [kiosk_spec.md](kiosk_spec.md) / [commercial_spec.md](commercial_spec.md) / [database_spec.md](database_spec.md) / [data_exchange_spec.md](data_exchange_spec.md) / [setup_step1_record.md](../docs/setup_step1_record.md)
- **想定適合水準**: 個人情報保護法ガイドライン、厚生労働省「医療情報システムの安全管理に関するガイドライン 第6.0版」、金融機関（FISC 安全対策基準）、自治体・行政受託案件および士業法人の内部監査・外部監査要件。

---

## 1. 設計の基本原則

1. **現場で形骸化しない実効性（キオスク型＋アプリ層 3 秒認証）**:
   - Ubuntu の OS アカウントを人数分作成する方式は、切り替えの手間（20〜40秒）・Streamlit ポート競合・USB マウント権限トラブルを招き、現場で「共用ログインしっぱなし」に形骸化するため採用しない。
   - OS はキオスク専用機モードでは **3 アカウント分離**（保守管理者 `cg-admin` ／ キオスク表示専用 `cleangate` ／ アプリ実行専用 `streamlit-svc`、[kiosk_spec.md](kiosk_spec.md) 参照）、通常デスクトップ互換環境では単一の非管理者アカウント（`cleangate`）＋ LUKS フルディスク暗号化のアプライアンス構成に固定し、**利用者の識別・認証はアプリ層の入口（個人 PIN 必須）**で行う。
   - **起動鍵 USB ＋ OS 自動ログインによる現場運用最適化（実装・実機確認済み）**: 朝の起動操作を簡素化しつつ盗難時のディスク保護を維持するため、生涯オフライン専用の起動鍵 USB（`ext4` / `LABEL=CG_BOOTKEY`、正鍵＝既定スロット 1・予備合鍵＝既定スロット 2、スロット 0 の手動パスフレーズは永久保護・未挿し時 8 秒フォールバック、`UDISKS_IGNORE=1` で OS 起動後非表示かつ即時抜去保管可）と、OS 自動ログイン（GDM3）・AI CleanGate 自動起動・日中サスペンド時 OS ロック抑止を組み合わせ、**「朝＝起動鍵 USB（物理鍵）」「日中＝CleanGate 個人 PIN（4〜6 桁）＋無操作 3 分自動ロック」**へ認証を一本化できる（[scripts/cleangate-bootkey.sh](../scripts/cleangate-bootkey.sh), [scripts/setup-kiosk-autologin.sh](../scripts/setup-kiosk-autologin.sh)。キオスク専用機モードでは Chrome 起動オプション `--password-store=basic` による Keyring ダイアログ抑止およびアプリ起動時の起動鍵 USB 抜去保管ポップアップ・常時警告帯も自動動作する）。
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
- **ブラウザ側のパスワード保存・自動生成の完全禁止（実装済み）**:
  - キオスク専用機モード（[kiosk_spec.md](kiosk_spec.md)）では Google Chrome Stable（`.deb`）マネージドポリシー（[scripts/kiosk/setup-chrome-policy.sh](../scripts/kiosk/setup-chrome-policy.sh) → `/etc/opt/chrome/policies/managed/cleangate-kiosk.json`）でパスワード保存・自動入力・履歴・ファイル選択・印刷・DevTools・任意 URL 遷移を強制遮断する。通常デスクトップ互換環境では Firefox エンタープライズポリシー（[scripts/setup-firefox-policy.sh](../scripts/setup-firefox-policy.sh) → `/etc/firefox/policies/policies.json`）を維持し、さらに UI 上の全パスワード／PIN／パスフレーズ入力欄に `autocomplete="off"` を設定する。
- **初期セットアップ**:
  - 初回起動時（有効な管理者が 0 名の場合）のみ「初回セットアップ（管理者登録 / バックアップ復元）」画面を表示し、管理者 ID・氏名・初期 PIN を設定する（ハードコードされた固定パスワードを残さない）。代替機移行時は同画面の「バックアップから復元」タブから `.cgbackup` で復元可能。

### 2.2 自動ロックと連続作業の両立
- **完了画面の導線 ＆ USB 安全取外しボタン（実装済み）**: USB 保存完了画面には以下のボタンを配置する（※オフライン専用端末としての運用徹底のため、PC 直接ダウンロード画面は廃止し USB 未接続時は再接続して保存する。過去の `APPROVE_DOWNLOAD` 監査ログ表示互換のみ維持）。
  1. **「終了してログアウト（次のユーザーへ）」**（主ボタン・推奨）➔ 即座にログアウト（`LOGOUT` 記録）し、入口ログイン画面へ戻る。
  2. **「⏏️ USB を安全に取り外す」**（キオスク稼働時 `is_privd_available()` かつ USB 接続時のみ表示。複数 USB 接続時はマウント別ラベルで個別表示）➔ `cleangate-privd` 経由で安全解除（`USB_EJECT` 記録）。同ボタンは初期／追加の USB ファイル選択画面右上および USB 接続・未処理ファイルなし画面にも配置する。
  3. **「続けて別のファイルを処理する」** ➔ 同一ユーザーのまま連続処理可能。
  4. **「隔離ファイル（N件）を USB へ書き出す」**（隔離ファイルあり＋書込可能 USB 接続時のみカード外下部に表示）。
- **処理待ち一覧の 2 ペイン確認・2 系統連続確定・重複ファイル名保護（実装済み）**:
  - 投入ファイルは USB フォルダ絞り込み・一括選択・番号範囲選択・個別チェックに対応し、異なるサブフォルダ内の同名・同一ハッシュファイルでも一意な `item_id`（`_allocate_item_id`）および `proc_filename` を採番して衝突を防止する。
  - 確認画面はワイド 2 ペイン構成（左：絞り込み付きカードリスト一覧、右：選択中ファイルの原文／匿名化後常時プレビュー）を採用し、「中身を見る」押下の往復操作を廃止。右ペイン下部に **`✓ 確認OK → 次の未確認へ`**（残り 0 件時は `✓ 確認OK（確定）`）と **`✓ 確認OK → 次の⚠️要確認へ`**（他の要確認 0 件時は無効化）の 2 ボタン、および上部に **`← 前へ` / `次へ →`** を配置する。
  - 「自動チェック済」と人間による「確認済」の件数を独立軸で集計し（`summarize_pending_counts`）、確認済へ切り替えても投入時の要確認有無・ファイル名昇順による行順は変動しない（`sort_items`）。ファイル切替時および自動ロック時の編集中ドラフト保護も維持する。
  - **要確認箇所の原文⇔匿名化後 左右連動ジャンプ（実装済み：[src/ui/warning_jump.py](../src/ui/warning_jump.py)）**: 確認画面に要確認箇所がある際、上部のジャンプバー（1 件時は「`📍 要確認箇所へ移動`」、複数件時は「`◀ 前の箇所` / `次の箇所 ▶`」＋件数表示）、要確認チップ、およびキーボードショートカット（`Alt+↓` / `Alt+J` で次箇所、`Alt+↑` / `Alt+K` で前箇所、モーダル展開時は無効）から該当箇所へ即座にスクロール移動し、対となる**原文ペインの対応位置も左右同時にジャンプ＆強調表示**する。2 段階位置マッピングにより手動修正後も正確な原文位置を追従し、原文に存在しない手動追記語句の場合は原文側へ挿入点ピンを表示する（HTML タグ非交差・単一行出力・XSS 防御・巨大テキスト `SequenceMatcher` 上限保護付き）。
  - **確認画面ウィンドウ全幅活用 ＆ 下部フッター 1 行化 ＆ 1 画面 1 主アクション原則（実装済み）**: 確認画面（2 ペイン構成）ではウィンドウ全幅（`max-width: 100%`、左一覧 24%・右比較 76%・プレビュー高 `clamp(240px, 34vh, 300px)`／編集欄 `300px`）を活用し、通常画面は中央 `1040px`（左右 24px 余白）で全画面共通のトップバー 1 行収まりを維持する。下部アクションを 1 行へ統合し（左：`USB に保存`・`＋ ファイルを追加`、右端：`最初からやり直す（すべて取り消し）`［2 段階確認付き］）、全件確認済かつ未保存編集・確認ダイアログ・ファイル追加欄が非展開のときのみ下部保存ボタンを Primary へ昇格させる（[src/ui/workspace_views.py](../src/ui/workspace_views.py) / [src/ui/minimal.css](../src/ui/minimal.css)）。
- **トップバー構成・アカウント切替・ヘルプ・電源メニュー・起動鍵抜去ガイド・フッター表記（実装済み）**:
  - 2 段トップバーを採用（1 段目：公式マーク SVG `cleangate-mark.svg`＋`AI CleanGate`＋外部通信状態バッジ、2 段目ログイン済：左に氏名・ロールバッジ、右に「アカウント切替」ポップオーバー［他有効ユーザーへの切替／ログアウト］＋全員共通「📖 地元辞書」＋管理者のみ表示「⚙️ 管理・保守」＋全画面共通「❓ 困ったとき」ヘルプダイアログ［WCAG 2.2 3.2.6 準拠］＋「⏻ 電源」ポップオーバー［`⏻ 電源を切る` / `🔄 再起動する` → 2 段階確認モーダル、`cleangate-privd` 稼働時有効］。未ログイン／初回セットアップ時も 2 段目右寄せで「❓ 困ったとき」＋「⏻ 電源」を表示し、ログイン前から電源操作可能）。
  - **ログイン・初回登録の 1 パス認証 ＆ 固定スロット描画（実装済み）**: ログインフォーム・初回管理者登録フォーム送信を `on_click` コールバックによる 1 パス処理とし、上部通知帯・フォーム内メッセージ・メイン画面領域を常設 `st.empty()` スロットへ固定（およびキャッシュ済み初回以降の `st.spinner` 抑止）することで、ログイン遷移時の二重描画・ちらつきを防止する（[app.py](../app.py) / [src/ui/auth_views.py](../src/ui/auth_views.py)）。
  - **起動鍵 USB 抜去保管ポップアップ ＆ 上部常時警告帯（実装済み）**: `request_bootkey_status()` で起動鍵 USB の挿入継続を検知した場合、初回は「🔑 起動鍵 USB を抜いて保管してください」ポップアップ（`show_bootkey_reminder_dialog`：「✅ 抜いたことを確認」／「あとで抜く（閉じる）」、未抜去のまま押下時は赤エラー再警告、抜去確認で緑フラッシュ通知）を表示する。閉鎖後も挿入継続中であれば上部に常時警告帯（`render_bootkey_reminder_bar`＋再確認ボタン）を表示し続ける。モーダル優先順は **電源確認 ＞ 起動鍵抜去 ＞ 管理・保守 ＞ 地元辞書 ＞ ヘルプ** に統制する（[app.py](../app.py) / [src/ui/workspace_views.py](../src/ui/workspace_views.py)）。
  - 全画面最下部フッターに `AI CleanGate Version X.YY (Build YYYYMMDDNN)`（`src/config.py:format_app_version()` 経由）を常時表示する。
  - **誤操作防止・アクセシビリティ強化（実装済み）**: 破壊的操作（一覧「最初からやり直す」、詳細「問題あり（隔離）」、前ユーザー未保存作業の破棄、隔離ファイル消去、ユーザー無効化）への 2 段階確認ガード、残存疑い残存時の誤確定防止チェック＋手動修正支援（書き換え目安・残存疑いチップ・一括 `[マスク済]` 置換・再チェック）、主要管理フォームのエラー時入力保持（`clear_on_submit=False`）・全角 PIN/ID の自動半角正規化・BCP 復元パスワードのセッション内再利用による 2 重入力省略（WCAG 2.2 3.3.7）、WCAG 2.2 AA コントラスト比・ターゲットサイズ最低 24×24px（パスワード表示切替 32px・モーダル閉じるボタン 36px 確保）・フォーカス可視化対応、`zenity --progress` による起動待機表示を備える。
- **無操作タイムアウト ＆ 手動修正ドラフト自動保護（実装済み）**:
  - 画面操作なしで **既定 3 分**（管理者が 1〜10 分の範囲で設定変更可、`app_settings.idle_timeout_minutes`）経過すると自動的にロックし、`AUTO_LOCK` を記録する（`@st.fragment(run_every=15)` による定期監視＋リクエスト時検証の二重ガード）。残り 60 秒以内でカウントダウン警告バー＋「作業を続ける」延長ボタンを表示する。
  - 詳細画面で手動修正中のテキストは `DATA/02_Processing/{item_id}.draft.json` へ自動退避され、自動ロック後に**同一ユーザー**が再ログインした際に自動復元される（確定・隔離・破棄時は自動消去）。
- **未保存作業（確認待ちファイル）の扱い**:
  - 自動ロック発生時に確認待ちの一時ファイルが存在する場合、データは自動削除せず画面のみロックする。
  - **同一ユーザー**が再ログインした場合 ➔ そのまま続きから作業再開（手動修正ドラフトも復元）。
  - **別ユーザー**がログインした場合 ➔ 「⚠️ 前ユーザー（氏名 / ID）の未保存作業が残っています」と明示警告し、**「キャンセルしてログイン画面へ戻る」**（主ボタン）または **「前ユーザーの未保存作業を破棄して新規開始」**（2 段階確認付き、`DISCARD` を記録）を選択させる。

---

## 3. ロール・権限分離

ロールは **一般ユーザー（`operator`）** と **管理者（`admin`）** の 2 種類とする（UI 表示名も「一般ユーザー」「管理者」に統一）。

| 機能カテゴリ | 一般ユーザー (`operator`) | 管理者 (`admin`) | 監査ログ記録 |
| :--- | :---: | :---: | :--- |
| ファイル投入・匿名化・目視確認・手修正・隔離・USB 保存 | ✅ | ✅ | 自動記録 |
| **地元辞書の日常育成（閲覧・追加・無効化・再有効化）** | ✅ | ✅ | **自動記録**（操作者・語句カテゴリ・操作種別） |
| **カスタム辞書カテゴリ管理（隠し機能フラグ有効時）** | ❌ | ✅ | **自動記録**（`DICT_CATEGORY_ADD` / `DICT_CATEGORY_DISABLE`・二重管理者権限検証） |
| **敬称チェック誤検出の除外リスト管理（閲覧・追加・無効化・再有効化）** | ❌ | ✅ | **自動記録**（`RECHECK_EXCL_ADD` / `RECHECK_EXCL_DELETE`・語句平文非保存・保留中警告の即時再同期） |
| ユーザー管理（追加・削除［内部論理無効化］・PIN リセット） | ❌ | ✅ | 自動記録 |
| 動作設定・隔離管理（無操作ロック時間・AI検出感度・元ファイル削除既定・隔離ファイル管理） | ❌ | ✅ | 自動記録 |
| 端末保守（外部通信状態・稼働モード・バージョン確認・キオスク保守モード切替） | ❌ | ✅ | 自動記録（`MAINTENANCE_MODE_ENTER`） |
| 監査ログ閲覧・改ざん整合性検証・期間指定 USB エクスポート | ❌ | ✅ | 自動記録 |
| 育成辞書の USB エクスポート／マージインポート・更新辞書 USB 取込 | ❌ | ✅ | 自動記録（機密警告確認＋管理者再認証） |
| 故障 BCP・移行用まるごとバックアップ／復元（暗号化アーカイブ） | ❌ | ✅ | 自動記録 |
| オフライン時刻確認・時刻校正 | ❌ | ✅ | 自動記録 |
| 端末電源オフ／再起動（キオスク UI 経由・未ログイン画面可）・承認済み USB の安全取り外し（キオスク UI 経由・ログイン後 3 画面） | ✅ | ✅ | 自動記録（`SYSTEM_POWEROFF` / `SYSTEM_REBOOT` / `USB_EJECT`。未ログイン画面からの電源操作時は `operator_name="未ログイン画面"`） |
| キオスク保守モードへの切替（`cg-admin` 切替・管理者 PIN 再認証＋2 段階確認） | ❌ | ✅ | 自動記録（`MAINTENANCE_MODE_ENTER`） |
| **監査ログの手動削除・編集・初期化** | **❌ 不可** | **❌ 不可** | **UI／アプリから完全禁止** |

> **実装上の権限キー体系（`src/auth.py:ROLE_PERMISSIONS`）**: `operator` は 5 権限（`anonymize`, `review`, `quarantine`, `export_usb`, `edit_dictionary`）、`admin` はこれに 8 権限（`manage_users`, `manage_settings`, `view_audit_logs`, `export_audit_logs`, `manage_dictionary_transfer`, `manage_backup`, `manage_clock`, `manage_maintenance`）を加えた全 13 権限を保持する。
> **モーダル分離と権限制御（実装済み：[src/ui/settings_dialog.py](../src/ui/settings_dialog.py)）**: トップバーを **全員共通の「📖 地元辞書」** と **管理者のみ表示される「⚙️ 管理・保守」** の 2 モーダルへ分離している。
> - **「📖 地元辞書」モーダル**：一般ユーザーには簡潔な案内・「管理者へ切替（ログアウト）」ボタンおよび地元辞書の日常編集（閲覧・追加・無効化・再有効化）のみ表示し、管理者には日常編集の下部に管理者専用の敬称チェック誤検出除外リスト・カスタム辞書カテゴリ管理（隠しフラグ有効時）・辞書 USB 書き出し／取り込みを表示する。
> - **「⚙️ 管理・保守」モーダル（管理者専用・固定 6 タブ）**：`ユーザー管理` / `動作設定・隔離` / `操作の記録（監査ログ）` / `時計の点検・合わせ` / `バックアップと復元` / `端末保守`（空間記憶保護のため並び順を完全固定）。「動作設定・隔離」タブは AI 検出感度 3 段階プリセット（「厳しめ」0.30 / 「標準（おすすめ）」0.50 / 「やや緩め」0.70）・無操作自動ロック時間・USB 元ファイル自動削除・隔離ファイル管理へ純化し、「端末保守」タブ（[maintenance_tab.py](../src/ui/settings_tabs/maintenance_tab.py)）へ外部通信状態・稼働モード・バージョン確認および「🔧 保守モードへ切替（端末メンテナンス用）」を集約している。役割比較表の展開 UI は一般ユーザー画面では非表示とし、管理者の「ユーザー管理」タブ内のみ存置する。

### 3.1 ユーザー削除時の内部処理（論理無効化）
- 管理者が設定画面からユーザーを「削除」した場合、過去の監査ログとの整合性・追跡性を保つため DB レコードは物理削除せず **`is_active = 0`（論理無効化）** とする。
- 無効化されたユーザーは入口の選択一覧から非表示となりログイン不可になるが、監査ログ上の `operator_id`・`operator_name` は永続保持される。
- ログイン中の自分自身および最後の有効な管理者（`admin`）が 1 名のみの場合は無効化できないようガードする。

---

## 4. 監査ログ仕様（DB スキーマ・改ざん検知・保持ポリシー・提出出力）

### 4.1 SQLite スキーマ設計（`DATA/db/audit.db`）

- 永続 DB の正式配置先を `DATA/db/audit.db` とし、`DATA/db/dictionary.db`（§8 参照）と物理分離する。全 5 テーブル（`users`, `auth_terminal_state`, `app_settings`, `audit_logs`, `audit_meta`）＋ 2 インデックスの詳細 DDL・制約・キー定義の正本（SSOT）は [database_spec.md](database_spec.md) を参照。
- 電源断耐性（ACID）および参照整合性確保のため、接続時に `PRAGMA journal_mode=WAL;`、`PRAGMA foreign_keys=ON;`、`PRAGMA busy_timeout=5000;` を適用する。

#### テーブル 1：`users`（ユーザーマスタ）
```sql
CREATE TABLE IF NOT EXISTS users (
    operator_id TEXT PRIMARY KEY,          -- 例: "emp001", "admin01"（2〜32文字、system予約禁止）
    display_name TEXT NOT NULL,            -- 表示名（1〜40文字、例: "山田 太郎"）
    role TEXT NOT NULL CHECK (role IN ('operator', 'admin')),
    pin_salt TEXT NOT NULL,                -- ランダムソルト（16B hex）
    pin_hash TEXT NOT NULL,                -- scrypt$16384$8$1$<hex>（フォールバック pbkdf2_sha256$600000$<hex>）
    is_active INTEGER NOT NULL DEFAULT 1,  -- 1=有効, 0=無効化（削除扱い）
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,                     -- ISO8601 (JST) または NULL
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
```

#### テーブル 2・3：`auth_terminal_state`（端末全体ロックアウト状態）・`app_settings`（アプリ永続設定）
- `auth_terminal_state`（`id = 1` 単一行固定）：ユーザー横断の総当たり対策として端末全体の連続失敗回数・60 秒ロック期限を保持。時刻巻き戻し起因のデッドロックを防ぐため `(locked_until - now) > 65秒` は無効扱いとする。
- `app_settings`（`key`, `value`, `updated_at`, `updated_by`）：`idle_timeout_minutes`（既定 `3`、1〜10分）、`score_threshold`（既定 `0.50`、0.10〜0.95）、`delete_usb_source`（既定 `0`）の 3 設定を永続化。

#### テーブル 4：`audit_logs`（追記専用・ハッシュチェーン付き監査ログ）
```sql
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,               -- ISO8601 (JST, 秒精度)
    operator_id TEXT NOT NULL DEFAULT 'SYSTEM',     -- 操作者ID（システム自動処理時は "SYSTEM"）
    operator_name TEXT NOT NULL DEFAULT 'システム', -- 操作時点の表示名スナップショット
    operator_role TEXT NOT NULL DEFAULT 'system',   -- 'operator' / 'admin' / 'system' / 'unknown'
    action TEXT NOT NULL,                  -- 下記 4.2 のイベント種別（全34種）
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
CREATE INDEX IF NOT EXISTS idx_audit_logs_ts ON audit_logs(timestamp);
CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action);
```

#### テーブル 5：`audit_meta`（移行状態・時刻監視アンカーメタデータ）
- `schema_migrated_at`, `legacy_db_migrated`, `legacy_db_migrated_count`, `last_clock_anomaly_signature`, `last_clock_check_at`, `last_clock_check_action`, `clock_monitor_started_at` の 7 キーを保持し、7 日ローテーションで古いログが削除されても 30 日定期点検基準および異常重複抑止を維持する。

> **既存 DB からのマイグレーション方針**: 既存の `DATA/02_Processing/audit_log.db`（旧 `audit_logs` テーブル・`file_sha256` カラム等）が存在する場合は、起動時に `DATA/db/audit.db` へ安全にコピー移行した上で新カラムを追加（または既存行を `LEGACY` として引き継ぎ、以降のレコードからハッシュチェーンを開始）し、過去のログを失わないようにする。

### 4.2 記録対象イベント（`action` 一覧）

| カテゴリ | `action` | 主な記録内容 |
| :--- | :--- | :--- |
| **認証・セッション** | `LOGIN_OK` / `LOGIN_FAIL` / `LOGOUT` / `AUTO_LOCK` | 認証成否・連続失敗ロック発動・ロック契機 |
| **匿名化業務** | `ANONYMIZE` | `filename`, `input_sha256`, `dictionary_sha256`, 検出件数, 警告件数, 処理時間 |
| **承認・搬出** | `APPROVE_EXPORT` / `APPROVE_DOWNLOAD` | `filename`, `input_sha256`, **`output_sha256`**, `dictionary_sha256`, `manual_edited`, 元ファイル自動削除有無 |
| **隔離・破棄** | `QUARANTINE` / `DISCARD` | 隔離理由・破棄対象ファイル名・前担当者作業の破棄記録 |
| **辞書管理** | `DICT_ADD` / `DICT_DELETE` / `DICT_CATEGORY_ADD` / `DICT_CATEGORY_DISABLE` / `RECHECK_EXCL_ADD` / `RECHECK_EXCL_DELETE` / `DICT_EXPORT` / `DICT_IMPORT` / `DICT_PACK_IMPORT` | 変更・出力・取込したカテゴリ・カスタムカテゴリキー・誤検出除外ハッシュ（`exclusions_sha256`）・件数・パック ID・変更後 `dictionary_sha256`・出力ファイル SHA-256（※語句自体が個人情報に該当し得るため、辞書語句・誤検出除外語句の本文は監査ログへ平文保存しない） |
| **アカウント・設定** | `USER_ADD` / `USER_DISABLE` / `USER_PIN_RESET` / `SETTINGS_UPDATE` | 対象 `operator_id`・変更項目（PIN 値は一切記録しない） |
| **監査・保持** | `AUDIT_VERIFY` / `AUDIT_EXPORT` / `RETENTION_PRUNE` | 検証結果（改ざん件数）・エクスポート期間と CSV ハッシュ・自動ローテーション境界チェックポイント |
| **BCP・バックアップ** | `BACKUP_EXPORT` / `BACKUP_RESTORE` | バックアップアーカイブ SHA-256・対象 DB スナップショット件数・復元元検証結果（ハッシュチェーン検証 PASS/FAIL） |
| **オフライン時刻** | `TIME_CHECK` / `TIME_ADJUST` / `CLOCK_ANOMALY` | 点検確認結果・変更前後時刻＆補正秒数・巻き戻し／異常ジャンプ検知内容 |
| **キオスク端末制御** | `USB_EJECT` / `SYSTEM_POWEROFF` / `SYSTEM_REBOOT` / `MAINTENANCE_MODE_ENTER` | 安全取外し対象 USB ラベル・電源操作種別・保守モード切替（管理者 PIN 再認証済） |

### 4.3 改ざん検知（ハッシュチェーン）と検証機能
- 各レコード挿入時、`prev_hash`（直前 `id` の `entry_hash`。初回は `"GENESIS"`）および本行の全主要フィールドを正規化 JSON で結合し、SHA-256 を算出して `entry_hash` へ保存する。
- 管理者は設定画面「操作の記録（監査ログ）」タブの **「記録の改ざんチェックを実行」** ボタンで、全レコードの `prev_hash` 連鎖および `entry_hash` 再計算を一括検証できる（検証結果自体も `AUDIT_VERIFY` として記録）。なお、一覧表は既定で平易な日本語 8 列を表示し、「技術情報（ユーザーID・詳細メモ・識別値）も表示する」チェックボックスで 5 列を追加開示できる。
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
     - Excel での文字化けを防ぐ **`UTF-8 (BOM 付き / utf-8-sig)`・改行 LF** 形式で、期間内の規定 16 カラム（`id`, `timestamp`, `operator_id`, `operator_name`, `action`, `status`, `filename`, `input_sha256`, `output_sha256`, `dictionary_sha256`, `entity_counts_json`, `recheck_warnings_count`, `manual_edited`, `note`, `prev_hash`, `entry_hash`）を出力。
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
  1. **時刻巻き戻し検知（`rollback`）**: `T_now < T_last`（許容閾値 0 秒。1 秒でも過去なら検知し、時刻校正による復旧を要求）
  2. **異常な未来飛び検知（`future_jump`）**: `T_now > T_last + 30日`（※長期休業明けの正当な経過である場合は、管理者が時刻確認・承認を行うことで `TIME_CHECK` 記録の上、ブロック解除）
  3. **USB／ローカル控えリリース下限チェック（`release_floor`）**: 接続中 USB の `UPDATE/RELEASE_INFO.txt`・USB 直下 `RELEASE_INFO.txt`・ローカル控え `PROJECT_ROOT/RELEASE_INFO.txt` の最新 `Built At` 日時より `T_now` が過去である場合も電池切れ異常として警告・ブロック。
- **時刻異常時のバイパス許可 17 アクションと非信頼時刻マーカー（実装済み）**:
  - 復旧・監査・認証・端末終了を阻害しないため、`CLOCK_GUARD_BYPASS_ACTIONS` の 17 種（`CLOCK_ANOMALY`, `TIME_CHECK`, `TIME_ADJUST`, `LOGIN_OK`, `LOGIN_FAIL`, `LOGOUT`, `AUTO_LOCK`, `USER_ADD`, `USER_DISABLE`, `USER_PIN_RESET`, `AUDIT_VERIFY`, `AUDIT_EXPORT`, `RETENTION_PRUNE`, `USB_EJECT`, `SYSTEM_POWEROFF`, `SYSTEM_REBOOT`, `MAINTENANCE_MODE_ENTER`）のみ異常時も記録を許可し、時刻系 3 種以外のイベントには `note` へ `clock_untrusted=1` を自動付与して信頼基準時刻 `T_last` 算出から除外する。同一異常エピソード中の `CLOCK_ANOMALY` 重複記録は `audit_meta.last_clock_anomaly_signature` で抑止する。

#### ② 管理者専用のオフライン時刻校正 UI ＋ 最小権限ヘルパー
- キオスク専用機モード（[kiosk_spec.md](kiosk_spec.md)）では `cleangate-app.service`（`User=streamlit-svc`, `NoNewPrivileges=yes`）から専用ローカル特権ヘルパーデーモン **`cleangate-privd`**（Unix ソケット `/run/cleangate-privd/control.sock`、環境変数 `CLEANGATE_PRIVD_SOCKET` で上書き可、`SO_PEERCRED` 検証、クライアント側 [src/priv_helper.py](../src/priv_helper.py) タイムアウト `10.0` 秒）経由で `/usr/local/sbin/cleangate-set-time` を呼び出す。非キオスク互換環境では従来通り `/etc/sudoers.d/cleangate-time` による最小権限 `sudo -n`（タイムアウト `15` 秒）へフォールバックする（[scripts/setup-clock-helper.sh](../scripts/setup-clock-helper.sh)）。
- 管理者はスマートフォン等の正確な時計と照合し、設定画面「時計の点検・合わせ」タブから現在時刻を入力＋管理者 PIN 再認証のうえ校正できる（**1 分超の巻き戻し［`> 60秒`］または 1 日超の変更［`> 86400秒`］時は変更理由の入力が必須**）。
- 校正実行時、**変更前時刻・変更後時刻・補正差分（秒）・実施管理者 ID** を `TIME_ADJUST` として監査ログへ強制記録する。

#### ③ 30 日定期点検リマインド ＋ 5 年サイクルでの電池予防交換
- 最終の `TIME_CHECK` または `TIME_ADJUST`（7 日ローテーションでログ削除後も `audit_meta.last_clock_check_at` / `clock_monitor_started_at` で基準保全）から **30 日以上経過**している場合、管理者ログイン時に控えめな通知バーを表示する（月次辞書 USB 取込時などに 10 秒で確認し、ズレがなければ「ズレなし確認」ボタンで `TIME_CHECK` を記録）。
- マザーボードの CMOS ボタン電池（CR2032：寿命 3〜5 年）については、標準プランの **5 年経過後アップグレードプラン**（既存端末継続時の標準作業）または法定耐用年数（4〜5 年）での端末リプレイス時に**必ず予防交換**する運用とする。

### 5.2 上位オプション（秒単位の自動時刻同期を必須とする顧客向け）
- 金融機関本部・大規模医療機関など常時 ±1 秒以内の自動同期が必要な案件向けには、**送信機能・IP 通信を一切持たない受信専用デバイス**によるオフライン自動時刻同期を個別オプションとして提供する：
  - **USB 標準電波（JJY）受信機** ＋ `chrony` ローカル参照クロック連携
  - **USB GPS タイムレシーバー** ＋ `gpsd` / `chrony` 連携
  - ※いずれも設置場所の電波受信環境（窓際・アンテナ配線等）の事前確認を前提とする。

---

## 6. 配布・アップグレード時のデータ保護ルール

[cleangate-install.sh](../cleangate-install.sh) によるオフライン更新時（アーカイブ内の新版スクリプトを検知した際の 1 回限り自己再実行機構付き）は、以下のファイル・ディレクトリを**上書き・削除対象外として厳格保護**する（キオスク配置時は `/opt/ai-cleangate/` を `root:root` 読み取り専用で同期し、`/var/lib/cleangate/DATA/` は分離ディレクトリとして保護する）：
- `.venv/`（Python 仮想環境・日本語 NER モデル）
- `DATA/`（永続 DB 領域 `DATA/db/audit.db`・`DATA/db/dictionary.db`、および旧 `DATA/02_Processing/audit_log.db` を含む）
- `config/local_dictionary.json`（初期シード兼用・既存優先で保持）
- `config/plan_policy.json`（納品時のプラン保持ポリシー設定。既存優先で保持）
- `config/.custom_dict_categories`（カスタム辞書カテゴリ管理の隠し機能フラグ。既定は新規配置なし・契約端末の既存設定は保持し、`--with-custom-categories` / `--without-custom-categories` で明示制御）

---

## 7. 段階的実装ステータス（全ステップ完了）

| フェーズ | 実装対象 | 主な成果物・状態 |
| :--- | :--- | :--- |
| **Step A** | 認証・ユーザー管理・権限分離 | ✅ 実装済：`src/auth.py`, `src/ui/auth_views.py`, `src/ui/settings_tabs/users_tab.py`, `scripts/setup-firefox-policy.sh`, `tests/test_auth.py` |
| **Step B** | 監査ログ高度化・保持ポリシー・提出出力 | ✅ 実装済：`src/audit_log.py`, `src/audit_migration.py`, `src/audit_policy.py`, `src/audit_verify.py`, `config/plan_policy.json`, `src/ui/settings_tabs/audit_tab.py`, `tests/test_audit_log.py` |
| **Step C** | オフライン時刻防衛 | ✅ 実装済：`src/clock_guard.py`, `scripts/cleangate-set-time.sh`, `scripts/setup-clock-helper.sh`, `src/ui/settings_tabs/clock_tab.py`, `tests/test_clock_guard.py` |
| **Step D** | 育成辞書 SQLite 化・エクスポート・BCP バックアップ | ✅ 実装済：`src/dictionary.py`, `src/dict_transfer.py`, `src/bcp_backup.py`, `src/crypto_archive.py`, `src/ui/settings_tabs/dictionary_tab.py`, `src/ui/settings_tabs/bcp_tab.py`, `scripts/benchmark_dictionary.py`, `tests/test_dictionary_db.py`, `tests/test_dict_transfer.py`, `tests/test_bcp_backup.py` |

---

## 8. 育成辞書 DB（SQLite）・エクスポート・BCP バックアップ仕様

### 8.1 用途別 2DB 分離の採用理由と配置構成
- 監査・認証データと育成辞書データは、以下の理由から単一 DB 統合ではなく**用途別 2DB 分離**を採用する：
  1. **誤操作・ロック競合の構造的遮断**: 削除厳禁・追記専用の監査ログ（`audit.db`）と、現場で日常的に追加・無効化・更新 USB マージを行う育成辞書（`dictionary.db`）を物理分離し、ローテーションや辞書編集の影響を互いに遮断する。
  2. **ライフサイクルと持ち出し単位の分離**: 「育成辞書だけを他拠点へ複製する」「監査ログだけを長期保管する」運用を独立して安全に行える。

```text
DATA/
└── db/                      # 【永続管理領域】オフライン更新時も厳格保護
    ├── audit.db             # 追記専用：users / auth_terminal_state / app_settings / audit_logs / audit_meta
    ├── dictionary.db        # 育成対応：dictionary_terms / dictionary_packs / dictionary_categories / recheck_exclusions（source区分・論理無効化）
    └── _pre_restore_backups/# BCP 復元前の既存 DB 自動退避領域
```

### 8.2 SQLite スキーマ設計（`DATA/db/dictionary.db`）

#### テーブル 1：`dictionary_terms`（マスタ＋お客様育成辞書）
```sql
CREATE TABLE IF NOT EXISTS dictionary_terms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,                -- 標準8カテゴリ（LOCAL_FACILITY/LOCAL_ORG/LOCAL_AREA/PERSON/LOCAL_PRODUCT/LOCAL_PROJECT/LOCAL_DEPT/LOCAL_OTHER）＋カスタムカテゴリ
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

- **カスタム辞書カテゴリ（隠し機能フラグ・管理者向け）**: `config/.custom_dict_categories` が存在し JSON 内の `"allow_custom_dictionary_categories"` が厳密に `true` の場合のみ、`dictionary_categories` テーブルへのカテゴリ追加・無効化・再有効化 UI を管理者向けに表示する（既定上限 `12`、最大 `50`）。辞書エクスポート／インポート（`.json` / `.cgdict`）時は `category_metadata` としてカテゴリ定義も引き継がれる。
- **敬称チェック誤検出の除外リスト（管理者専用・実装済み）**: `dictionary.db` 内の `recheck_exclusions` テーブル（`term UNIQUE`, `is_active`, `added_by`, `note`, `created_at`, `updated_at` ＋ `idx_recheck_excl_active`）により、独立再検査の敬称チェック（`REMAINING_HONORIFIC_NAME`）で誤警告となる一般語（例：`同様` / `仕様` / `模様`）のみを**完全一致で抑止**する。管理者権限（ロール＋DB 上の有効管理者）を二重検証した上で登録・論理無効化・再有効化でき、語句平文を保存せず `RECHECK_EXCL_ADD` / `RECHECK_EXCL_DELETE`（`exclusions_sha256` 付記）を監査記録しつつ保留中ファイルの再検査警告を即時再同期する。電話番号・メール・郵便番号・マイナンバー・住所・地元辞書（`REMAINING_LOCAL_DICT(*)`）の警告は一切抑止しない（詳細：[database_spec.md](database_spec.md) §3.4）。
- **既存 JSON からの自動初期マイグレーション**: 初回起動時に `DATA/db/dictionary.db` が未作成で `config/local_dictionary.json` が存在する場合、全語句を `source = 'vendor_master'`・`pack_id = 'initial_seed'`・`is_active = 1`・`added_by = 'SYSTEM'` として自動登録する（元の `config/local_dictionary.json` は削除せず初期シード兼フォールバックとして保持）。
- **検索・検出パフォーマンス方針（実装済み）**: 数千件規模（辞書カスタマイズオプション複数導入時）でも高速検出を維持するため、アプリ起動時および辞書変更・取込時に有効語句（`is_active = 1`）をカテゴリ別 Trie 最適化正規表現（`build_trie_regex`）へ事前コンパイル展開する構成とし、大量辞書ベンチマークスクリプト（[scripts/benchmark_dictionary.py](../scripts/benchmark_dictionary.py)）を整備済み。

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
     - 棚卸し確認用 CSV（Excel 文字化け防止の `UTF-8 (BOM 付き / utf-8-sig)`・LF、`category,term,source,is_active,added_by,updated_at`）
     - 他拠点展開・再取込用 JSON（UTF-8 BOM なし ＋ 改ざん・破損検知用 `.sha256`）
     - 任意オプション：パスフレーズ（**12〜256 文字**）付き AES-256-GCM 暗号化アーカイブ（`.cgdict` ＋ `.cgdict.sha256`）
   - 実行時に `DICT_EXPORT`（出力対象区分・件数・出力ファイル SHA-256）を監査ログへ記録する。
2. **他拠点辞書・CSV/JSON/暗号化 `.cgdict` のマージインポート**:
   - 管理者が USB 内の辞書ファイル（`.json` / `.csv` / 暗号化 `.cgdict`［既定で `.sha256` 検証必須］）を取り込む際、既存レコードを破壊せず新規語句のみ `source = 'user_custom'` として重複スキップ追加し、`DICT_IMPORT` を記録する。`.json` / `.cgdict` に `category_metadata` が含まれる場合はカスタム辞書カテゴリ定義も非破壊で復元する。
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
   - `db/audit.db`（5 テーブルの完全スナップショット、WAL チェックポイント＋DELETE ジャーナル確定済）
   - `db/dictionary.db`（4 テーブルの完全スナップショット：`dictionary_terms` / `dictionary_packs` / `dictionary_categories` / `recheck_exclusions`、同上）
   - `config/plan_policy.json` および `config/local_dictionary.json`（存在時同梱。※`config/.custom_dict_categories` は端末契約フラグのため意図的に非同梱）
   - `backup_manifest.json`（アプリ版数、バックアップ作成日時、実行管理者 ID・氏名、各ファイルの SHA-256・サイズ・件数、`dictionary_sha256`、スナップショット時点の `audit.db` ハッシュチェーン検証結果）
3. **暗号化保護と出力形式（管理者専用）**:
   - 管理者が入力したバックアップ用パスフレーズ（**12〜256 文字**、`src/config.py:MIN_PASSPHRASE_LENGTH`）と KDF（`scrypt`）＋ **`AES-256-GCM`**（ヘッダ AAD 認証付き）を用いて上記一式を暗号化アーカイブ（`cleangate_backup_YYYYMMDD_HHMMSS.cgbackup`）へ格納し、改ざん・破損検知用 `.sha256` と合わせて `USB:/バックアップ_出力/` へ出力する。
   - 実行時に `BACKUP_EXPORT`（アーカイブ SHA-256・各 DB 件数）を監査ログへ記録する。
   - **運用上のトレードオフと必須ルール**: 非暗号化 USB を誤用した場合の育成辞書・ユーザーハッシュ・監査履歴流出を防止できる反面、**バックアップ用パスフレーズを紛失すると復元不能**となるため、導入時運用ガイドにてパスフレーズのオフライン厳重保管（金庫保管等）を徹底する。
4. **代替機・新端末での復元手順**:
   - 管理者設定画面（稼働中端末：現行管理者 PIN 再認証必須）または初回セットアップ画面の「バックアップから復元」タブ（有効管理者 0 名時：バックアップ内 `audit.db` の有効管理者 ID・PIN で照合）から USB 内の `.cgbackup` を指定する。
   - ① `.sha256` 整合性検証 ➔ ② パスフレーズ復号・展開（パストラバーサル／DoS 防御付き）➔ ③ `backup_manifest.json` 構成・SHA-256・サイズ照合 ➔ ④ 両 DB `PRAGMA integrity_check`・必須テーブル確認・`dictionary_sha256` 照合・`audit.db` 全件ハッシュチェーン検証（改ざん 0 件）・有効管理者 1 名以上確認・**3 下限時刻検証**（バックアップ内 `audit.db` 最新信頼時刻・`backup_manifest.json` 作成日時・ローカル `RELEASE_INFO.txt` ビルド日時より現在時刻が過去でないこと） ➔ ⑤ 既存ローカル DB の `DATA/db/_pre_restore_backups/pre_restore_YYYYMMDD_HHMMSS/` への自動退避のうえ復元適用（**既存 `config/plan_policy.json` および `config/local_dictionary.json` は保護し未存在時のみ配置**）➔ ⑥ 復元完了イベント **`BACKUP_RESTORE`** を復元済み `audit.db` のハッシュチェーン末尾へ追記記録し事後検証（異常時は退避領域から自動ロールバック）。

### 8.6 匿名化・独立再検査エンジンの精度・安全仕様（Version 1.24 実装済み）
オフライン端末上の第 1 段階匿名化（[src/anonymizer.py](../src/anonymizer.py)）および第 3 段階独立再検査（[src/rechecker.py](../src/rechecker.py)）において、誤結合による構造化 PII の取りこぼし・表記ゆれ漏れ・同一文書内の敬称付き人名見落としを防ぐため、以下を実装・検証済みである。

1. **優先順位制・非重複スパン解決による連鎖押し出し防止（`_resolve_overlaps`）**:
   - 従来の開始位置順の上書き方式では、Presidio の誤結合スパン（例：電話番号の一部＋直後のメールアドレス一部を結合した `DATE_TIME`）が先行する `JP_PHONE` を押し出し、さらに後続の `EMAIL_ADDRESS` がその誤結合スパンを押し出すことで電話番号が丸ごと露出する事象（連鎖押し出し／ドミノ消失）が発生し得た。
   - 現行実装では、定型フォーマットで高精度な構造化正規表現（`EMAIL_ADDRESS`・`JP_PHONE`・`JP_MY_NUMBER`・`〒` 付き `JP_POSTAL_CODE`）を最優先層、それ以外（`JP_ADDRESS`・裸の 3 桁-4 桁 `JP_POSTAL_CODE`・`JP_DATE`・地元辞書・Presidio NER）を通常層として優先順位順に非重複採用する。これにより連鎖押し出しを構造的に遮断しつつ、地番付き住所や建物名・部屋番号を含む長い `Presidio LOCATION` を分断しない。
   - `JP_ADDRESS`（47 都道府県 SSOT）と重複する `Presidio LOCATION` については、末尾が括弧・区切り記号・改行（`（最寄駅` 等）へはみ出す誤結合を除外する一方、都道府県部分を欠落させつつ建物名・部屋番号へ自然に続くスパンは開始位置を都道府県先頭まで前方拡張して双方を漏れなくマスクする。
2. **表記ゆれ・改行跨ぎ誤結合抑止の SSOT 統一（[src/common.py](../src/common.py)）**:
   - 各種 Unicode ハイフン（`HYPHEN_CHAR_CLASS`：波ダッシュ `〜`/`～` を除外し勤務時間等の誤検出を防止）および 47 都道府県完全列挙パターン（`JP_PREFECTURE_PATTERN`：`〒460-0008愛知県…` のようなスペースなし連結住所での直前数字巻き込みを防止）を `src/common.py` へ集約し、`anonymizer.py` と `rechecker.py` の双方から単一参照する。
   - 電話番号（全角数字・Unicode ハイフン・括弧・国際表記 `+81`/`＋８１`・フリーダイヤル/ナビダイヤル）・郵便番号・マイナンバーの空白許容は、改行を含まない水平空白 `_HSPACE = r"[ \t\u3000]"` へ双方統一し、改行を跨ぐ数値列や `〒\n665-0035` 等の誤結合を抑止する。
3. **同一文書内 `PERSON` の敬称付き再出現補完（`_extract_doc_person_stems` / `_propagate_doc_persons`）**:
   - 同一文書内で確定済みの `PERSON` スパンから安全な語幹を抽出し、spaCy NER が文脈により見落とした敬称付き再出現箇所（`様` / `さん` / `氏` / `くん` / `ちゃん`）へ既存採用スパンと一切重複しない非破壊方式で補完する。
   - 誤伝播防止のため、漢字始まり語幹限定（ひらがな愛称の途中語一致防止）、`〜本＋部長` の姓保護（`山本部長`→`山本`・`藤本部長`→`藤本`）・単独役職（`支店長`・`本部長`・`副部長` 等）の除外、曜日・一般語 1 文字ノイズ除外（`_NON_NAME_1CHAR_STEMS`）、および代表的 1 文字姓 27 種（`_COMMON_1CHAR_SURNAMES`）からの安全なフルネーム先頭 1 文字姓抽出を組み合わせている。
   - `【確認済み】` 300 ファイル評価コーパス（`tests/eval_300_txt`）における v1.23→v1.24 実測にて、構造化 PII 再検査警告 5 種すべて **0 件**、実人名の敬称見落とし **96/116 件（82.8%）解消**・誤伝播 **0 件**・一般語 `同様` 全 100 件保持・建物名/部屋番号の露出退行 **0 件**を確認済み（なお、v1.23 で直前メール行と改行跨ぎ誤結合して `client.` を露出させていた 3 件［`EMP-064/072/100.txt`］では、`EMAIL_ADDRESS` 優先によりメール露出 3 件を解消したトレードオフとして、誤結合に巻き込まれていた出身高校名行 3 件［`県立西宮東高等学校` 1 件・`県立宝塚北高等学校` 2 件］が非マスク化している。学校名の一律マスクが必要な運用では地元辞書または学校名オプション辞書への登録を前提とする）。
