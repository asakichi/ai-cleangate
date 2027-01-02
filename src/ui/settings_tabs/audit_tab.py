"""設定モーダル：監査ログタブ（管理者専用：閲覧・整合性検証・提出用 USB エクスポート）."""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import streamlit as st

from src.audit_log import AuditLogger, AuditVerificationResult, resolve_export_date_range
from src.auth import AuthUser, has_permission
from src.common import JST
from src.config import USB_AUDIT_EXPORT_DIRNAME
from src.ui.helpers import (
    AUDIT_COLUMN_LABELS,
    dataframe_stretch_kwargs,
    format_audit_action_label,
    format_audit_status_label,
    operator_kwargs,
    select_target_usb,
)
from src.ui_components import render_audit_policy_card, render_audit_verify_banner


def render_audit_log_tab(logger: AuditLogger, current_user: AuthUser) -> None:
    """管理者専用：監査ログ閲覧・改ざん整合性検証・提出用 USB エクスポート（削除・編集は完全禁止）."""
    if not has_permission(current_user.role, "view_audit_logs"):
        st.error("この操作は管理者のみ実行できます。")
        return

    st.caption("※監査ログは追記専用・閲覧専用です（管理者を含め削除・編集はできません）。")

    # 1. 保持ポリシー（読み取り専用）
    policy = logger.get_plan_policy()
    st.markdown(
        render_audit_policy_card(
            policy.description,
            policy.audit_retention_days,
            fallback_reason=policy.fallback_reason,
        ),
        unsafe_allow_html=True,
    )

    # 2. 操作記録の改ざんチェック
    st.markdown("**操作記録の改ざんチェック（整合性確認）**")
    st.caption("記録が途中で書き換えられたり消されたりしていないかを自動点検します。")
    if st.button(
        "記録の改ざんチェックを実行",
        key="audit_verify_chain_btn",
    ):
        verify_res = logger.verify_chain(
            record_audit=True,
            **operator_kwargs(current_user),
        )
        st.session_state["last_audit_verify"] = verify_res

    last_verify: AuditVerificationResult | None = st.session_state.get("last_audit_verify")
    if last_verify is not None:
        st.markdown(
            render_audit_verify_banner(
                ok=last_verify.ok,
                total_rows=last_verify.total_rows,
                verified_rows=last_verify.verified_rows,
                legacy_rows=last_verify.legacy_rows,
                tampered_ids=last_verify.tampered_ids,
                checked_at=last_verify.checked_at,
            ),
            unsafe_allow_html=True,
        )
        if last_verify.issues:
            for issue in last_verify.issues[:10]:
                st.error(f"ID {issue.row_id}: {issue.reason}")
            if len(last_verify.issues) > 10:
                st.caption(f"…ほか {len(last_verify.issues) - 10} 件の不整合")

    # 3. 監査提出用 USB エクスポート
    st.divider()
    st.markdown(f"**監査提出用 USB エクスポート（USB / {USB_AUDIT_EXPORT_DIRNAME}）**")
    if has_permission(current_user.role, "export_audit_logs"):
        preset_labels = {
            "this_month": "今月",
            "last_month": "前月",
            "this_fiscal_year": "今年度（4月〜現在）",
            "all": "全期間",
            "custom": "任意期間を指定",
        }
        preset = st.selectbox(
            "出力対象期間",
            options=list(preset_labels.keys()),
            format_func=lambda k: preset_labels[k],
            key="audit_export_preset",
        )
        custom_from: date | None = None
        custom_to: date | None = None
        if preset == "custom":
            min_pick = date(2020, 1, 1)
            max_pick = date(2099, 12, 31)
            today_jst = datetime.now(JST).date()
            safe_today = max(min_pick, min(max_pick, today_jst))
            dc1, dc2 = st.columns(2)
            with dc1:
                custom_from = st.date_input(
                    "開始日",
                    value=safe_today.replace(day=1),
                    min_value=min_pick,
                    max_value=max_pick,
                    key="audit_exp_from",
                )
            with dc2:
                custom_to = st.date_input(
                    "終了日",
                    value=safe_today,
                    min_value=min_pick,
                    max_value=max_pick,
                    key="audit_exp_to",
                )

        target_usb = select_target_usb(
            USB_AUDIT_EXPORT_DIRNAME,
            key="audit_export_usb_select",
            empty_caption="USB メモリを接続すると監査提出用ファイル（CSV＋検証レポート）を書き出せます。",
        )

        if st.button(
            f"USB（{USB_AUDIT_EXPORT_DIRNAME}）へ出力する",
            type="primary",
            disabled=target_usb is None,
            key="audit_export_usb_btn",
        ):
            assert target_usb is not None
            try:
                d_from, d_to = resolve_export_date_range(
                    preset,
                    custom_from=custom_from,
                    custom_to=custom_to,
                )
                exp_res = logger.export_audit_package(
                    target_usb,
                    date_from=d_from,
                    date_to=d_to,
                    policy=policy,
                    **operator_kwargs(current_user),
                )
                st.session_state["last_audit_verify"] = exp_res.verification
                st.success(
                    f"{exp_res.exported_count} 件を書き出しました："
                    f"{exp_res.csv_path.name} / {exp_res.report_path.name}"
                )
                with st.expander("提出用ファイル確認値（SHA-256）を見る", expanded=False):
                    st.code(exp_res.csv_sha256, language=None)
            except (ValueError, OSError) as exc:
                st.error(f"監査ログの出力に失敗しました: {exc}")

    # 4. 操作記録一覧（直近 200 件・フィルタ付き）
    st.divider()
    st.markdown("**直近の操作記録（最大 200 件）**")
    action_filter = st.selectbox(
        "操作内容で絞り込み",
        options=[
            "ALL",
            "ANONYMIZE",
            "APPROVE_EXPORT",
            "APPROVE_DOWNLOAD",
            "QUARANTINE",
            "DISCARD",
            "DICT_ADD",
            "DICT_DELETE",
            "DICT_CATEGORY_ADD",
            "DICT_CATEGORY_DISABLE",
            "RECHECK_EXCL_ADD",
            "RECHECK_EXCL_DELETE",
            "DICT_EXPORT",
            "DICT_IMPORT",
            "DICT_PACK_IMPORT",
            "LOGIN_OK",
            "LOGIN_FAIL",
            "LOGOUT",
            "AUTO_LOCK",
            "USER_ADD",
            "USER_DISABLE",
            "USER_PIN_RESET",
            "SETTINGS_UPDATE",
            "AUDIT_VERIFY",
            "AUDIT_EXPORT",
            "RETENTION_PRUNE",
            "BACKUP_EXPORT",
            "BACKUP_RESTORE",
            "TIME_CHECK",
            "TIME_ADJUST",
            "CLOCK_ANOMALY",
            "USB_EJECT",
            "SYSTEM_POWEROFF",
            "SYSTEM_REBOOT",
            "MAINTENANCE_MODE_ENTER",
        ],
        format_func=format_audit_action_label,
        key="audit_log_action_filter",
    )
    show_tech = st.checkbox("技術情報（ユーザーID・詳細メモ・識別値）も表示する", value=False, key="audit_show_hashes_chk")
    logs = logger.fetch_recent(
        200,
        action=None if action_filter == "ALL" else action_filter,
    )
    if logs:
        df = pd.DataFrame(logs)
        if "action" in df.columns:
            df["action"] = df["action"].map(lambda v: format_audit_action_label(str(v or "")))
        if "status" in df.columns:
            df["status"] = df["status"].map(lambda v: format_audit_status_label(str(v or "")))
        for hash_col in ("input_sha256", "output_sha256", "dictionary_sha256"):
            if hash_col in df.columns:
                df[hash_col] = df[hash_col].map(lambda v: str(v)[:12] if v else "")
        if "manual_edited" in df.columns:
            df["manual_edited"] = df["manual_edited"].map(lambda v: "あり" if int(v or 0) else "なし")
        base_cols = (
            "id",
            "timestamp",
            "operator_name",
            "action",
            "status",
            "filename",
            "manual_edited",
            "recheck_warnings_count",
        )
        tech_cols = ("operator_id", "note", "input_sha256", "output_sha256", "dictionary_sha256")
        wanted = base_cols + (tech_cols if show_tech else ())
        cols = [c for c in wanted if c in df.columns]
        disp_df = df[cols].rename(columns=AUDIT_COLUMN_LABELS)
        st.dataframe(disp_df, hide_index=True, **dataframe_stretch_kwargs())
    else:
        if action_filter != "ALL":
            st.info(f"「{format_audit_action_label(action_filter)}」の記録は見つかりませんでした。")
            if st.button("絞り込みを解除してすべて表示", key="audit_reset_filter_btn"):
                st.session_state["audit_log_action_filter"] = "ALL"
                st.rerun()
        else:
            st.caption("まだ操作記録がありません。")
