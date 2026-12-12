"""AI CleanGate MVP ローカル Web UI (Streamlit)."""

from __future__ import annotations

import json
import shutil

import pandas as pd
import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.config import (
    APP_VERSION,
    AUDIT_DB_PATH,
    BUILD_TIMESTAMP,
    DIR_RAW,
    LOCAL_DICT_PATH,
    SUPPORTED_EXTENSIONS,
    ensure_data_dirs,
    find_usb_data_roots,
)
from src.loaders import write_utf8_lf
from src.pipeline import (
    approve_to_clean,
    list_clean_files,
    list_error_files,
    list_pending_reviews,
    list_raw_files,
    process_raw_file,
    quarantine_item,
)
from src.rechecker import recheck_anonymized_text

st.set_page_config(
    page_title="AI CleanGate — 匿名化ゲートウェイ",
    page_icon="🛡️",
    layout="wide",
)

# 画面全体の文字サイズ・ステップボタンの視認性を調整（caption は控えめ）
st.markdown(
    """
    <style>
    html, body, [class*="css"] {
        font-size: 18px;
    }
    .stMarkdown p, .stMarkdown li, label, .stCheckbox label p, .stSelectbox label p {
        font-size: 1.08rem !important;
        line-height: 1.6;
    }
    .stButton button {
        font-size: 1.06rem !important;
        font-weight: 700 !important;
        padding: 0.55rem 1.0rem !important;
        border-width: 2px !important;
    }
    textarea {
        font-size: 1.08rem !important;
        line-height: 1.6 !important;
    }
    [data-testid="stMetricLabel"] p {
        font-size: 1.02rem !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

ensure_data_dirs()

if "active_step" not in st.session_state:
    st.session_state["active_step"] = 1


def go_step(step_num: int) -> None:
    st.session_state["active_step"] = step_num


@st.cache_resource
def get_anonymizer() -> JapaneseAnonymizer:
    return JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=True)


def get_logger() -> AuditLogger:
    return AuditLogger(AUDIT_DB_PATH)


anonymizer = get_anonymizer()
logger = get_logger()

st.title("🛡️ AI CleanGate（ローカル安全化・匿名化ゲートウェイ）")
st.caption(
    f"Version: `{APP_VERSION}` (Build: `{BUILD_TIMESTAMP}`) ｜ "
    f"動作エンジン: `{anonymizer.engine_mode}` ｜ 出力形式: `UTF-8 (BOMなし) / LF`"
)

# rerun をまたいで完了メッセージを表示
if "flash_success" in st.session_state:
    st.success(st.session_state.pop("flash_success"))
if "flash_warning" in st.session_state:
    st.warning(st.session_state.pop("flash_warning"))

# 現在の件数を取得
raw_files = list_raw_files()
pending_items = list_pending_reviews()
clean_files = list_clean_files()
error_files = list_error_files()

# 全体フローの進捗ガイド
g1, g2, g3, g4 = st.columns(4)
g1.metric("ステップ 1・2：処理待ち (01_RawData)", f"{len(raw_files)} 件")
g2.metric("ステップ 3：目視確認待ち (03_Anonymized)", f"{len(pending_items)} 件")
g3.metric("ステップ 4：搬出待ち (04_CleanData)", f"{len(clean_files)} 件")
g4.metric("隔離済み (05_Error_Files)", f"{len(error_files)} 件")

# 状態に応じた「次のステップ」ナビゲーションバナー
if raw_files:
    st.info(f"👉 **次の操作：「ステップ 2：匿名化実行」へ進み、{len(raw_files)} 件の匿名化を実行してください。**")
elif pending_items:
    st.info(f"👉 **次の操作：「ステップ 3：目視確認・承認」へ進み、{len(pending_items)} 件の内容を確認・承認してください。**")
elif clean_files:
    st.info(f"👉 **次の操作：「ステップ 4：USB 搬出・完了」へ進み、{len(clean_files)} 件を USB へ書き出してください。**")
else:
    st.info("👉 **次の操作：「ステップ 1：USB 取込」から、USB メモリ内の生データを取り込んでください。**")

# サイドバー：設定とローカル状態
with st.sidebar:
    st.header("⚙️ 設定・状態")
    if st.button("🔄 USB・画面を最新状態に更新", use_container_width=True):
        st.rerun()

    st.divider()
    score_threshold = st.slider(
        "NER 検出感度しきい値",
        min_value=0.1,
        max_value=0.95,
        value=0.5,
        step=0.05,
        help="下げるほど多く検出（安全側）、上げるほど誤検出を抑制します。",
    )
    st.info("完全オフライン（ローカル専用）で動作しています。")
    st.caption(f"AI CleanGate `{APP_VERSION}`  \nBuild: `{BUILD_TIMESTAMP}`")

# ステップ切り替えナビゲーション（rerun しても勝手にステップ 1 に戻らない）
STEP_LABELS = [
    (1, "ステップ 1：USB 取込"),
    (2, "ステップ 2：匿名化実行"),
    (3, "ステップ 3：目視確認・承認"),
    (4, "ステップ 4：USB 搬出・完了"),
    (5, "管理：地元辞書・ログ"),
]
nav_cols = st.columns(len(STEP_LABELS))
active_step = st.session_state["active_step"]
for col, (s_num, s_label) in zip(nav_cols, STEP_LABELS):
    with col:
        btn_type = "primary" if active_step == s_num else "secondary"
        st.button(
            s_label,
            key=f"nav_step_{s_num}",
            type=btn_type,
            use_container_width=True,
            on_click=go_step,
            args=(s_num,),
        )

# 枠線付きオペレーション領域
with st.container(border=True):
    # ==========================================================================
    # ステップ 1: USB 取込
    # ==========================================================================
    if active_step == 1:
        st.subheader("ステップ 1：USB メモリから生データを取り込む")
        st.markdown("1. `DATA/01_RawData` を含む USB メモリを PC に挿入してください（アプリ起動後に挿しても問題ありません）。")
        st.markdown("2. 認識されない場合は下の **「🔄 USB の接続状態を再確認」** を押してください。")

        if st.button("🔄 USB の接続状態を再確認", key="refresh_usb_import"):
            st.rerun()

        usb_roots = find_usb_data_roots()
        if usb_roots:
            selected_usb = st.selectbox(
                "検出された USB（DATA フォルダ）",
                options=usb_roots,
                format_func=lambda p: str(p),
            )
            usb_raw_dir = selected_usb / "01_RawData"
            if usb_raw_dir.is_dir():
                usb_raw_files = sorted(
                    p for p in usb_raw_dir.iterdir()
                    if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
                )
                st.write(f"USB 内の取込対象ファイル数: **{len(usb_raw_files)} 件**")
                if usb_raw_files:
                    st.write("対象:", ", ".join(p.name for p in usb_raw_files))
                remove_from_usb = st.checkbox(
                    "取込後に USB 側の元ファイルを削除する（推奨：生データ残存防止）",
                    value=True,
                )
                if st.button("📥 USB から検証環境へ取り込む", type="primary", disabled=len(usb_raw_files) == 0):
                    for src in usb_raw_files:
                        shutil.copy2(src, DIR_RAW / src.name)
                        if remove_from_usb:
                            src.unlink(missing_ok=True)
                    st.session_state["flash_success"] = f"{len(usb_raw_files)} 件を取り込みました。続いて「ステップ 2：匿名化実行」を行ってください。"
                    st.session_state["active_step"] = 2
                    st.rerun()
            else:
                st.warning(f"`{usb_raw_dir}` フォルダが見つかりません。")
        else:
            st.info("現在、対象 USB（`DATA/` フォルダ付き）は接続されていません。USB を挿入してから上の「🔄 USB の接続状態を再確認」を押してください。")

        if raw_files:
            st.success(f"✅ 現在 {len(raw_files)} 件が取り込み済みです。")
            st.button("👉 次へ進む（ステップ 2：匿名化実行）", type="primary", on_click=go_step, args=(2,))

    # ==========================================================================
    # ステップ 2: 匿名化実行
    # ==========================================================================
    elif active_step == 2:
        st.subheader("ステップ 2：取り込んだデータの匿名化を実行する")
        if "step2_details" in st.session_state:
            st.markdown("**直前の匿名化処理結果：**")
            for line in st.session_state.pop("step2_details"):
                st.markdown(line)

        if raw_files:
            st.write(f"処理待ちファイル（**{len(raw_files)} 件**）:")
            for rf in raw_files:
                st.write(f"- 📄 `{rf.name}` ({rf.stat().st_size} bytes)")

            if st.button("🚀 すべての待機ファイルを匿名化する", type="primary"):
                progress = st.progress(0.0)
                outcomes = []
                for idx, rf in enumerate(raw_files):
                    out = process_raw_file(rf, anonymizer, logger, score_threshold=score_threshold)
                    outcomes.append(out)
                    progress.progress((idx + 1) / len(raw_files))

                ok_cnt = sum(1 for o in outcomes if o.success)
                ng_cnt = len(outcomes) - ok_cnt
                details = []
                for o in outcomes:
                    if o.success:
                        warn_txt = f"（再検査警告 {len(o.recheck_warnings)} 件）" if o.recheck_warnings else "（再検査 PASS）"
                        details.append(f"- ✅ `{o.filename}` — {o.processing_ms} ms {warn_txt}")
                    else:
                        details.append(f"- ❌ `{o.filename}` — {o.error_message}")
                st.session_state["step2_details"] = details
                st.session_state["flash_success"] = (
                    f"匿名化完了（成功 {ok_cnt} 件 / エラー隔離 {ng_cnt} 件）。"
                    "下のボタンから「ステップ 3：目視確認・承認」へ進んでください。"
                )
                st.rerun()
        else:
            if pending_items:
                st.success(f"✅ 匿名化が完了しています（確認待ち {len(pending_items)} 件）。")
                st.button("👉 次へ進む（ステップ 3：目視確認・承認）", type="primary", on_click=go_step, args=(3,))
            else:
                st.info("処理待ちのファイルはありません。")
                st.button("◀ ステップ 1：USB 取込へ戻る", on_click=go_step, args=(1,))

    # ==========================================================================
    # ステップ 3: 目視確認・承認
    # ==========================================================================
    elif active_step == 3:
        st.subheader("ステップ 3：匿名化結果を目視確認し、承認する")

        if not pending_items:
            if clean_files:
                st.success(f"✅ すべての目視確認が完了しています（搬出待ち {len(clean_files)} 件）。")
                st.button("👉 次へ進む（ステップ 4：USB 搬出・完了）", type="primary", on_click=go_step, args=(4,))
            else:
                st.info("目視確認待ちのファイルはありません。")
                st.button("◀ ステップ 2：匿名化実行へ戻る", on_click=go_step, args=(2,))
        else:
            selected_idx = st.selectbox(
                "確認するファイルを選択",
                options=range(len(pending_items)),
                format_func=lambda i: (
                    f"{pending_items[i]['filename']} "
                    f"({'⚠️要確認' if pending_items[i]['recheck_warnings'] else '✅再検査PASS'})"
                ),
            )
            item = pending_items[selected_idx]
            item_id = item["item_id"]

            st.markdown(f"**ファイル名**: `{item['filename']}` ｜ **SHA-256**: `{item['file_sha256'][:12]}...`")
            if item.get("entity_counts"):
                st.write("検出内訳:", item["entity_counts"])

            left_col, right_col = st.columns(2)
            with left_col:
                st.markdown("**📄 原文（抽出テキスト・ローカル確認用）**")
                st.text_area(
                    "原文",
                    value=item["original_text"],
                    height=380,
                    disabled=True,
                    key=f"orig_{item_id}",
                    label_visibility="collapsed",
                )

            with right_col:
                st.markdown("**🛡️ 匿名化後テキスト（ここで手動修正も可能です）**")
                edited_text = st.text_area(
                    "匿名化後",
                    value=item["anonymized_text"],
                    height=380,
                    key=f"edit_{item_id}",
                    label_visibility="collapsed",
                )

            current_warnings = recheck_anonymized_text(edited_text, LOCAL_DICT_PATH)
            if current_warnings:
                st.warning(f"⚠️ 出力前再検査で {len(current_warnings)} 件の残存疑いが検出されました：")
                for w in current_warnings:
                    st.write(f"- **[{w.rule_name}]** `{w.matched_text}` — {w.message}")
            else:
                st.success("✅ 出力前再検査 PASS：個人情報の残存パターンは検出されませんでした。")

            btn_col1, btn_col2, _ = st.columns([2, 2, 4])
            with btn_col1:
                if st.button("✅ 承認して 04_CleanData へ確定出力", type="primary", key=f"approve_{item_id}"):
                    out_path = approve_to_clean(item_id, edited_text, logger)
                    remaining = len(pending_items) - 1
                    if remaining > 0:
                        st.session_state["flash_success"] = f"確定出力しました: `{out_path.name}`（残り {remaining} 件の確認を続けてください）。"
                    else:
                        st.session_state["flash_success"] = f"確定出力しました: `{out_path.name}`。全件の確認が完了しました！"
                    st.rerun()
            with btn_col2:
                if st.button("🚫 NG として 05_Error_Files へ隔離", key=f"ng_{item_id}"):
                    quarantine_item(item_id, "目視確認により隔離（NG判定）", logger)
                    st.session_state["flash_warning"] = "`05_Error_Files` へ隔離しました。"
                    st.rerun()

    # ==========================================================================
    # ステップ 4: USB 搬出・完了
    # ==========================================================================
    elif active_step == 4:
        st.subheader("ステップ 4：承認済みデータを USB へ書き出し、作業を完了する")
        if st.button("🔄 USB の接続状態を再確認", key="refresh_usb_export"):
            st.rerun()

        if clean_files:
            st.write(f"搬出対象ファイル（**{len(clean_files)} 件**）:")
            for cf in clean_files:
                st.write(f"- 📄 `{cf.name}` ({cf.stat().st_size} bytes)")

            usb_roots = find_usb_data_roots()
            if usb_roots:
                target_usb = st.selectbox(
                    "書き出し先 USB",
                    options=usb_roots,
                    format_func=lambda p: str(p),
                    key="export_usb_select",
                )
                remove_after_export = st.checkbox(
                    "書き出し後に Ubuntu 本体の 04_CleanData を自動消去する（推奨：完了後に 0 件へリセット）",
                    value=True,
                )
                if st.button("📤 04_CleanData を USB へ書き出して完了する", type="primary"):
                    dest_dir = target_usb / "04_CleanData"
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    exported_cnt = len(clean_files)
                    for cf in clean_files:
                        shutil.copy2(cf, dest_dir / cf.name)
                        if remove_after_export:
                            cf.unlink(missing_ok=True)
                    if remove_after_export:
                        st.session_state["flash_success"] = (
                            f"{exported_cnt} 件を `{dest_dir}` へ書き出し、Ubuntu 本体の処理済みデータを消去しました。"
                            "サイドバーの USB アイコン右クリック ➔「取り外し」で抜去してください。"
                        )
                    else:
                        st.session_state["flash_success"] = (
                            f"{exported_cnt} 件を `{dest_dir}` へ書き出しました（本体側にも保持しています）。"
                        )
                    st.rerun()
            else:
                st.info("書き出し先の USB（`DATA/` フォルダ付き）が検出されていません。USB を挿入して上の「🔄 USB の接続状態を再確認」を押してください。")

            st.divider()
            if st.button("🧹 搬出完了後に Ubuntu 本体の 04_CleanData を消去する"):
                for cf in clean_files:
                    cf.unlink(missing_ok=True)
                st.session_state["flash_success"] = "Ubuntu 側の `04_CleanData` を消去しました。すべての処理が完了しました！"
                st.rerun()
        else:
            st.info("`04_CleanData` に搬出待ちファイルはありません。")

        if error_files:
            st.divider()
            st.subheader("⚠️ 隔離済みファイル（05_Error_Files）")
            for ef in error_files:
                st.write(f"- `{ef.name}`")
            usb_roots_err = find_usb_data_roots()
            err_col1, err_col2 = st.columns(2)
            with err_col1:
                if usb_roots_err and st.button("📤 エラーファイルを USB の 05_Error_Files へ書き出す"):
                    err_dest = usb_roots_err[0] / "05_Error_Files"
                    err_dest.mkdir(parents=True, exist_ok=True)
                    for ef in error_files:
                        shutil.copy2(ef, err_dest / ef.name)
                    st.success(f"{len(error_files)} 件を `{err_dest}` へ書き出しました。")
            with err_col2:
                if st.button("🧹 Ubuntu 本体の 05_Error_Files を消去する"):
                    for ef in error_files:
                        ef.unlink(missing_ok=True)
                    st.session_state["flash_success"] = "Ubuntu 側の `05_Error_Files` を消去しました。"
                    st.rerun()

    # ==========================================================================
    # 管理: 地元辞書・監査ログ
    # ==========================================================================
    elif active_step == 5:
        col_dict, col_log = st.columns([1, 2])
        with col_dict:
            st.subheader("📖 地元辞書（カスタム登録）")
            dict_data = json.loads(LOCAL_DICT_PATH.read_text(encoding="utf-8"))
            categories = dict_data.get("categories", {})
            for cat, terms in categories.items():
                st.markdown(f"**{cat}**: {', '.join(terms)}")

            with st.form("add_dict_term"):
                new_cat = st.selectbox("カテゴリ", options=list(categories.keys()) or ["LOCAL_FACILITY", "LOCAL_ORG", "LOCAL_AREA"])
                new_term = st.text_input("追加する固有名詞（例：〇〇小学校、〇〇センター）")
                if st.form_submit_button("辞書に追加"):
                    term = new_term.strip()
                    if term:
                        categories.setdefault(new_cat, [])
                        if term not in categories[new_cat]:
                            categories[new_cat].append(term)
                            write_utf8_lf(LOCAL_DICT_PATH, json.dumps(dict_data, ensure_ascii=False, indent=2))
                            anonymizer.reload_dictionary()
                            st.session_state["flash_success"] = f"「{term}」を {new_cat} に追加しました。"
                            st.rerun()

        with col_log:
            st.subheader("📜 監査ログ（直近 100 件 / 本文は記録されません）")
            logs = logger.fetch_recent(100)
            if logs:
                df = pd.DataFrame(logs)
                st.dataframe(
                    df[["timestamp", "filename", "action", "status", "recheck_warnings_count", "processing_ms", "note"]],
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info("監査ログはまだありません。")
