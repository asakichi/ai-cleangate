"""確認画面の要確認ジャンプ機能（原文⇔匿名化後の精密位置マッピング・UI・連動 JS）."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import html
import json
from typing import Any, Mapping, Sequence


# 編集済み巨大テキストで SequenceMatcher が極端に遅くならないための安全上限
_MAX_DIFF_CHARS = 40_000


@dataclass(frozen=True)
class WarningJumpTarget:
    """確認画面でジャンプ対象となる 1 件の要確認箇所（匿名化後 ⇔ 原文対応）."""

    index: int
    rule_name: str
    matched_text: str
    message: str
    anon_start: int
    anon_end: int
    orig_start: int
    orig_end: int


def deduplicate_warnings(
    text: str,
    warnings: Sequence[Any],
) -> list[tuple[int, int, str, str, str]]:
    """再検査警告を位置順に整列・重複排除し (start, end, rule_name, matched_text, message) を返す.

    同一開始位置では長いスパンを優先し、先行スパンと重なる後続警告は統合する。
    """
    text_len = len(text)
    if text_len == 0 or not warnings:
        return []

    ordered = sorted(
        warnings,
        key=lambda x: (int(getattr(x, "start", 0)), -int(getattr(x, "end", 0))),
    )
    selected: list[tuple[int, int, str, str, str]] = []
    for w in ordered:
        s = max(0, min(text_len, int(getattr(w, "start", 0))))
        e = max(s, min(text_len, int(getattr(w, "end", s))))
        if e <= s:
            continue
        if selected and s < selected[-1][1]:
            continue
        rule_name = str(getattr(w, "rule_name", "WARN"))
        matched_text = text[s:e]
        message = str(getattr(w, "message", ""))
        selected.append((s, e, rule_name, matched_text, message))
    return selected


def _build_initial_anonymized_segments(
    original_text: str,
    matches: Sequence[Mapping[str, Any]],
) -> tuple[str, list[tuple[int, int, int, int, bool]]]:
    """原文と matches から初期匿名化テキストおよび区間対応表を構築する.

    JapaneseAnonymizer.anonymize() と同一の決定論的タグ採番規則を用いて、
    (orig_start, orig_end, anon_start, anon_end, is_replaced) の非重複セグメント列を返す。
    """
    orig_len = len(original_text)
    if orig_len == 0:
        return "", []

    ordered = sorted(
        matches,
        key=lambda m: (int(m.get("start", 0)), -int(m.get("end", 0))),
    )

    value_to_tag: dict[tuple[str, str], str] = {}
    type_counters: dict[str, int] = {}
    segments: list[tuple[int, int, int, int, bool]] = []
    out_chunks: list[str] = []
    orig_cursor = 0
    anon_cursor = 0

    for m in ordered:
        start = max(0, min(orig_len, int(m.get("start", 0))))
        end = max(start, min(orig_len, int(m.get("end", start))))
        if start < orig_cursor or end <= start:
            continue

        if start > orig_cursor:
            gap = original_text[orig_cursor:start]
            out_chunks.append(gap)
            next_anon = anon_cursor + len(gap)
            segments.append((orig_cursor, start, anon_cursor, next_anon, False))
            anon_cursor = next_anon

        ent = str(m.get("entity_type", "PII"))
        matched_val = str(m.get("text", "")) or original_text[start:end]
        key = (ent, matched_val)
        if key not in value_to_tag:
            cnt = type_counters.get(ent, 0) + 1
            type_counters[ent] = cnt
            value_to_tag[key] = f"[{ent}_{cnt:03d}]"
        tag = value_to_tag[key]

        out_chunks.append(tag)
        next_anon = anon_cursor + len(tag)
        segments.append((start, end, anon_cursor, next_anon, True))
        anon_cursor = next_anon
        orig_cursor = end

    if orig_cursor < orig_len:
        tail = original_text[orig_cursor:orig_len]
        out_chunks.append(tail)
        next_anon = anon_cursor + len(tail)
        segments.append((orig_cursor, orig_len, anon_cursor, next_anon, False))

    return "".join(out_chunks), segments


def _map_edited_span_to_base(
    span_start: int,
    span_end: int,
    *,
    edited_len: int,
    base_len: int,
    opcodes: Sequence[tuple[str, int, int, int, int]] | None,
) -> tuple[int, int]:
    """編集後テキスト上の区間 [span_start, span_end) を初期匿名化テキスト上の区間へ写像する."""
    if opcodes is None:
        s = max(0, min(base_len, span_start))
        e = max(s, min(base_len, span_end))
        return s, e

    mapped_starts: list[int] = []
    mapped_ends: list[int] = []

    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "delete":
            continue
        if j2 <= span_start or j1 >= span_end:
            continue

        ov_s = max(span_start, j1)
        ov_e = min(span_end, j2)
        if tag == "equal":
            mapped_starts.append(i1 + (ov_s - j1))
            mapped_ends.append(i1 + (ov_e - j1))
        elif tag == "insert":
            mapped_starts.append(i1)
            mapped_ends.append(i1)
        elif tag == "replace":
            j_len = max(1, j2 - j1)
            i_len = max(0, i2 - i1)
            if i_len == 0:
                mapped_starts.append(i1)
                mapped_ends.append(i1)
            else:
                rel_s = (ov_s - j1) / j_len
                rel_e = (ov_e - j1) / j_len
                bs = i1 + int(rel_s * i_len)
                be = i1 + int(round(rel_e * i_len))
                if be <= bs and bs < i2:
                    be = min(i2, bs + 1)
                mapped_starts.append(max(i1, min(i2, bs)))
                mapped_ends.append(max(i1, min(i2, be)))

    if mapped_starts and mapped_ends:
        bs = max(0, min(base_len, min(mapped_starts)))
        be = max(bs, min(base_len, max(mapped_ends)))
        return bs, be

    # フォールバック（空文字列や境界外など）
    if edited_len <= 0 or base_len <= 0:
        return 0, 0
    approx_s = int((span_start / edited_len) * base_len)
    approx_e = int((span_end / edited_len) * base_len)
    approx_s = max(0, min(base_len, approx_s))
    approx_e = max(approx_s, min(base_len, approx_e))
    return approx_s, approx_e


def _map_base_point_to_original(
    pos: int,
    segments: Sequence[tuple[int, int, int, int, bool]],
    orig_len: int,
) -> int:
    """初期匿名化テキスト上の単一オフセットを原文上のオフセットへ変換する."""
    if not segments or orig_len <= 0:
        return 0
    if pos <= 0:
        return 0

    for orig_s, orig_e, anon_s, anon_e, is_replaced in segments:
        if pos < anon_s:
            return max(0, min(orig_len, orig_s))
        if anon_s <= pos <= anon_e:
            if not is_replaced:
                return max(0, min(orig_len, orig_s + (pos - anon_s)))
            if pos == anon_e:
                return max(0, min(orig_len, orig_e))
            return max(0, min(orig_len, orig_s))
    return orig_len


def _map_base_span_to_original(
    base_start: int,
    base_end: int,
    segments: Sequence[tuple[int, int, int, int, bool]],
    orig_len: int,
) -> tuple[int, int]:
    """初期匿名化テキスト上の区間 [base_start, base_end) を原文上の対応区間へ変換する."""
    if orig_len <= 0 or not segments:
        return 0, 0

    if base_end <= base_start:
        pt = _map_base_point_to_original(base_start, segments, orig_len)
        return pt, pt

    orig_starts: list[int] = []
    orig_ends: list[int] = []
    for orig_s, orig_e, anon_s, anon_e, is_replaced in segments:
        if anon_e <= base_start or anon_s >= base_end:
            continue
        if not is_replaced:
            ov_s = max(base_start, anon_s)
            ov_e = min(base_end, anon_e)
            orig_starts.append(orig_s + (ov_s - anon_s))
            orig_ends.append(orig_s + (ov_e - anon_s))
        else:
            orig_starts.append(orig_s)
            orig_ends.append(orig_e)

    if orig_starts and orig_ends:
        os_pos = max(0, min(orig_len, min(orig_starts)))
        oe_pos = max(os_pos, min(orig_len, max(orig_ends)))
        return os_pos, oe_pos

    pt = _map_base_point_to_original(base_start, segments, orig_len)
    return pt, pt


def build_warning_jump_targets(
    original_text: str,
    matches: Sequence[Mapping[str, Any]],
    edited_text: str,
    warnings: Sequence[Any],
) -> list[WarningJumpTarget]:
    """重複排除された要確認一覧と、それぞれの対となる原文対応区間を構築する."""
    deduped = deduplicate_warnings(edited_text, warnings)
    if not deduped:
        return []

    initial_anon, segments = _build_initial_anonymized_segments(original_text, matches)
    orig_len = len(original_text)
    edited_len = len(edited_text)
    base_len = len(initial_anon)

    opcodes: list[tuple[str, int, int, int, int]] | None = None
    if edited_text != initial_anon:
        autojunk = (base_len + edited_len) > _MAX_DIFF_CHARS
        matcher = SequenceMatcher(None, initial_anon, edited_text, autojunk=autojunk)
        opcodes = matcher.get_opcodes()

    targets: list[WarningJumpTarget] = []
    for idx, (a_start, a_end, rule_name, matched_text, message) in enumerate(deduped):
        b_start, b_end = _map_edited_span_to_base(
            a_start,
            a_end,
            edited_len=edited_len,
            base_len=base_len,
            opcodes=opcodes,
        )
        o_start, o_end = _map_base_span_to_original(b_start, b_end, segments, orig_len)
        targets.append(
            WarningJumpTarget(
                index=idx,
                rule_name=rule_name,
                matched_text=matched_text,
                message=message,
                anon_start=a_start,
                anon_end=a_end,
                orig_start=o_start,
                orig_end=o_end,
            )
        )
    return targets


def normalize_jump_item_id(item_id: str) -> str:
    """DOM 属性・JS 間で完全一致する単一行 item_id へ正規化する（先頭/末尾空白は保持）."""
    return str(item_id).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


def _normalize_inline_text(text: str) -> str:
    """属性値・単一行表示用に改行文字（\\r / \\n）を半角スペースへ正規化する."""
    return " ".join(str(text).splitlines()).strip()


def _truncate_snippet(text: str, max_chars: int = 26) -> str:
    cleaned = _normalize_inline_text(text)
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 1] + "…"


def render_warning_jump_bar(
    item_id: str,
    targets: Sequence[WarningJumpTarget],
) -> str:
    """左右プレビュー直上に表示する要確認ジャンプ操作バーの 1 行 HTML を返す（XSS 安全）."""
    total = len(targets)
    if total == 0:
        return ""

    first = targets[0]
    esc_item_id = html.escape(normalize_jump_item_id(item_id), quote=True)
    esc_first_snippet = html.escape(_truncate_snippet(first.matched_text))
    esc_first_title = html.escape(
        _normalize_inline_text(first.message or first.matched_text),
        quote=True,
    )

    if total == 1:
        nav_html = (
            '<button type="button" class="cg-jump-nav-btn cg-jump-nav-btn-primary" '
            'data-cg-jump-action="goto" data-cg-jump-idx="0" '
            'title="要確認箇所と原文の位置へ移動（Alt+↓ / Alt+J）" '
            'aria-label="要確認箇所と原文の位置へ移動">📍 要確認箇所へ移動</button>'
        )
    else:
        nav_html = (
            '<button type="button" class="cg-jump-nav-btn" '
            'data-cg-jump-action="prev" '
            'title="前の要確認箇所へ移動（Alt+↑ / Alt+K）" '
            'aria-label="前の要確認箇所へ移動">◀ 前の箇所</button>'
            '<button type="button" class="cg-jump-nav-btn cg-jump-nav-btn-primary" '
            'data-cg-jump-action="next" '
            'title="次の要確認箇所へ移動（Alt+↓ / Alt+J）" '
            'aria-label="次の要確認箇所へ移動">次の箇所 ▶</button>'
        )

    return (
        f'<div class="cg-jump-bar" data-cg-jump-bar="1" data-cg-item-id="{esc_item_id}" data-cg-total="{total}">'
        '<div class="cg-jump-bar-info">'
        '<span class="cg-jump-bar-label">⚠️ 要確認箇所へジャンプ</span>'
        f'<span class="cg-jump-counter" data-cg-jump-counter="1">1 / {total}</span>'
        f'<span class="cg-jump-snippet" data-cg-jump-snippet="1" title="{esc_first_title}">「{esc_first_snippet}」</span>'
        "</div>"
        f'<div class="cg-jump-bar-actions">{nav_html}</div>'
        "</div>"
    )


def render_warning_jump_chips(
    item_id: str,
    targets: Sequence[WarningJumpTarget],
    *,
    max_visible: int = 20,
) -> str:
    """クリックで該当の要確認位置＋原文位置へ同時ジャンプできるチップ群の 1 行 HTML を返す（XSS 安全）."""
    if not targets:
        return ""

    esc_item_id = html.escape(normalize_jump_item_id(item_id), quote=True)
    buttons: list[str] = []
    for t in targets[:max_visible]:
        active_cls = " is-active" if t.index == 0 else ""
        esc_text = html.escape(_truncate_snippet(t.matched_text, max_chars=36))
        inline_matched = _normalize_inline_text(t.matched_text)
        inline_message = _normalize_inline_text(t.message)
        title_raw = f"{t.index + 1}件目へ移動：{inline_matched}"
        if inline_message:
            title_raw += f"（{inline_message}）"
        esc_title = html.escape(title_raw, quote=True)
        buttons.append(
            f'<button type="button" class="cg-warn-chip cg-warn-chip-btn{active_cls}" '
            f'data-cg-jump-idx="{t.index}" data-cg-item-id="{esc_item_id}" '
            f'title="{esc_title}" aria-label="{esc_title}">'
            f'<span class="cg-warn-chip-no">{t.index + 1}</span>'
            f"<span>⚠️ {esc_text}</span>"
            "</button>"
        )

    return (
        f'<div class="cg-chip-wrap" data-cg-jump-chips="1" data-cg-item-id="{esc_item_id}">'
        f'{"".join(buttons)}'
        "</div>"
    )


def build_warning_jump_script(
    item_id: str,
    targets: Sequence[WarningJumpTarget],
    *,
    edit_mode: bool,
    auto_jump_first: bool = True,
) -> str:
    """親ドキュメント上で左右ペイン同時スクロール・強調・textarea選択を行う完全オフライン JS HTML を生成する."""
    payload = {
        "itemId": normalize_jump_item_id(item_id),
        "editMode": bool(edit_mode),
        "autoJumpFirst": bool(auto_jump_first),
        "targets": [
            {
                "index": t.index,
                "start": t.anon_start,
                "end": t.anon_end,
                "text": t.matched_text,
                "snippet": _truncate_snippet(t.matched_text),
                "message": t.message,
            }
            for t in targets
        ],
    }
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    return (
        "<script>"
        "(function () {"
        "  try {"
        "    var frame = window.frameElement;"
        "    if (frame) {"
        "      var holder = frame.closest('[data-testid=\"stElementContainer\"]') || frame.parentElement;"
        "      if (holder) {"
        "        holder.style.height = '0px';"
        "        holder.style.margin = '0px';"
        "        holder.style.padding = '0px';"
        "        holder.style.overflow = 'hidden';"
        "        holder.style.position = 'absolute';"
        "        holder.style.pointerEvents = 'none';"
        "      }"
        "    }"
        "    var parentWin = window.parent;"
        "    var doc = parentWin && parentWin.document;"
        "    if (!doc) return;"
        f"    var cfg = {safe_json};"
        "    var prevState = parentWin.__cgWarnJumpState || null;"
        "    var targetSig = cfg.targets.map(function (t) { return t.start + ':' + t.end + ':' + t.text; }).join('|');"
        "    var prevStillConnected = Boolean(prevState && prevState.origBoxRef && prevState.origBoxRef.isConnected);"
        "    var sameLiveSession = Boolean(prevState && prevState.itemId === cfg.itemId && prevStillConnected);"
        "    var initialIdx = 0;"
        "    if (sameLiveSession && typeof prevState.currentIndex === 'number' && cfg.targets.length > 0) {"
        "      initialIdx = Math.max(0, Math.min(cfg.targets.length - 1, prevState.currentIndex));"
        "    }"
        "    var autoKey = cfg.itemId + '|' + (cfg.editMode ? 'edit' : 'view') + '|' + targetSig;"
        "    var state = {"
        "      itemId: cfg.itemId,"
        "      editMode: cfg.editMode,"
        "      targets: cfg.targets,"
        "      currentIndex: initialIdx,"
        "      lastAutoKey: sameLiveSession ? (prevState.lastAutoKey || '') : '',"
        "      origBoxRef: sameLiveSession ? prevState.origBoxRef : null"
        "    };"
        "    parentWin.__cgWarnJumpState = state;"
        ""
        "    function attrEq(selector, attrName, value) {"
        "      var nodes = doc.querySelectorAll(selector);"
        "      for (var i = 0; i < nodes.length; i++) {"
        "        if (nodes[i].getAttribute(attrName) === value) return nodes[i];"
        "      }"
        "      return null;"
        "    }"
        ""
        "    function prefersReducedMotion() {"
        "      try {"
        "        return Boolean(parentWin.matchMedia && parentWin.matchMedia('(prefers-reduced-motion: reduce)').matches);"
        "      } catch (_e) { return false; }"
        "    }"
        ""
        "    function scrollBoxToElement(box, el, smooth) {"
        "      if (!box || !el) return;"
        "      var boxRect = box.getBoundingClientRect();"
        "      var elRect = el.getBoundingClientRect();"
        "      var relTop = (elRect.top - boxRect.top) + box.scrollTop;"
        "      var offset = Math.max(24, (box.clientHeight - elRect.height) * 0.42);"
        "      var maxScroll = Math.max(0, box.scrollHeight - box.clientHeight);"
        "      var clamped = Math.max(0, Math.min(maxScroll, relTop - offset));"
        "      if (typeof box.scrollTo === 'function') {"
        "        box.scrollTo({ top: clamped, behavior: smooth ? 'smooth' : 'auto' });"
        "      } else {"
        "        box.scrollTop = clamped;"
        "      }"
        "    }"
        ""
        "    function findEditTextarea(itemId) {"
        "      var marker = attrEq('.cg-anon-editor-scope', 'data-cg-item-id', itemId);"
        "      if (!marker) return null;"
        "      var col = marker.closest('[data-testid=\"stColumn\"]') || marker.closest('[data-testid=\"column\"]') || marker.parentElement;"
        "      if (!col) return null;"
        "      return col.querySelector('textarea');"
        "    }"
        ""
        "    function resolveTextareaRange(val, target) {"
        "      var s = Math.max(0, Math.min(val.length, target.start));"
        "      var e = Math.max(s, Math.min(val.length, target.end));"
        "      var needle = target.text || '';"
        "      if (needle && val.slice(s, e) !== needle) {"
        "        var bestPos = -1;"
        "        var bestDist = Infinity;"
        "        var searchFrom = 0;"
        "        while (true) {"
        "          var found = val.indexOf(needle, searchFrom);"
        "          if (found === -1) break;"
        "          var dist = Math.abs(found - s);"
        "          if (dist < bestDist) {"
        "            bestDist = dist;"
        "            bestPos = found;"
        "          }"
        "          searchFrom = found + 1;"
        "        }"
        "        if (bestPos !== -1) {"
        "          s = bestPos;"
        "          e = Math.min(val.length, bestPos + needle.length);"
        "        }"
        "      }"
        "      return { start: s, end: e };"
        "    }"
        ""
        "    function measureTextareaOffsetPx(textarea, charIndex) {"
        "      var cs = parentWin.getComputedStyle(textarea);"
        "      var mirror = doc.createElement('div');"
        "      mirror.style.position = 'absolute';"
        "      mirror.style.visibility = 'hidden';"
        "      mirror.style.pointerEvents = 'none';"
        "      mirror.style.top = '-99999px';"
        "      mirror.style.left = '-99999px';"
        "      mirror.style.whiteSpace = 'pre-wrap';"
        "      mirror.style.wordBreak = 'break-word';"
        "      mirror.style.overflowWrap = 'break-word';"
        "      mirror.style.boxSizing = cs.boxSizing;"
        "      mirror.style.width = textarea.clientWidth + 'px';"
        "      mirror.style.fontFamily = cs.fontFamily;"
        "      mirror.style.fontSize = cs.fontSize;"
        "      mirror.style.fontWeight = cs.fontWeight;"
        "      mirror.style.lineHeight = cs.lineHeight;"
        "      mirror.style.letterSpacing = cs.letterSpacing;"
        "      mirror.style.paddingTop = cs.paddingTop;"
        "      mirror.style.paddingRight = cs.paddingRight;"
        "      mirror.style.paddingBottom = cs.paddingBottom;"
        "      mirror.style.paddingLeft = cs.paddingLeft;"
        "      mirror.textContent = textarea.value.slice(0, charIndex);"
        "      var pin = doc.createElement('span');"
        "      pin.textContent = '\\u200b';"
        "      mirror.appendChild(pin);"
        "      doc.body.appendChild(mirror);"
        "      var topPx = pin.offsetTop;"
        "      doc.body.removeChild(mirror);"
        "      return topPx;"
        "    }"
        ""
        "    function scrollTextareaToTarget(textarea, target, smooth, focusField) {"
        "      if (!textarea || !target) return false;"
        "      var val = textarea.value || '';"
        "      var rng = resolveTextareaRange(val, target);"
        "      try {"
        "        if (focusField && typeof textarea.focus === 'function') {"
        "          textarea.focus({ preventScroll: true });"
        "        }"
        "        if (typeof textarea.setSelectionRange === 'function') {"
        "          textarea.setSelectionRange(rng.start, rng.end);"
        "        }"
        "      } catch (_err) { /* ignore */ }"
        "      try {"
        "        var topPx = measureTextareaOffsetPx(textarea, rng.start);"
        "        var offset = Math.max(24, textarea.clientHeight * 0.40);"
        "        var maxScroll = Math.max(0, textarea.scrollHeight - textarea.clientHeight);"
        "        var clamped = Math.max(0, Math.min(maxScroll, topPx - offset));"
        "        if (typeof textarea.scrollTo === 'function') {"
        "          textarea.scrollTo({ top: clamped, behavior: smooth ? 'smooth' : 'auto' });"
        "        } else {"
        "          textarea.scrollTop = clamped;"
        "        }"
        "      } catch (_err2) { /* ignore */ }"
        "      return true;"
        "    }"
        ""
        "    function updateIndicators(curState, idx) {"
        "      var total = curState.targets.length;"
        "      var target = curState.targets[idx];"
        "      if (!target) return;"
        "      var bar = attrEq('[data-cg-jump-bar=\"1\"]', 'data-cg-item-id', curState.itemId);"
        "      if (bar) {"
        "        var cntEl = bar.querySelector('[data-cg-jump-counter=\"1\"]');"
        "        if (cntEl) cntEl.textContent = (idx + 1) + ' / ' + total;"
        "        var snipEl = bar.querySelector('[data-cg-jump-snippet=\"1\"]');"
        "        if (snipEl) {"
        "          snipEl.textContent = '「' + target.snippet + '」';"
        "          snipEl.setAttribute('title', target.message || target.text || '');"
        "        }"
        "      }"
        "      var chipWrap = attrEq('[data-cg-jump-chips=\"1\"]', 'data-cg-item-id', curState.itemId);"
        "      if (chipWrap) {"
        "        var chips = chipWrap.querySelectorAll('[data-cg-jump-idx]');"
        "        for (var i = 0; i < chips.length; i++) {"
        "          var cIdx = parseInt(chips[i].getAttribute('data-cg-jump-idx'), 10);"
        "          chips[i].classList.toggle('is-active', cIdx === idx);"
        "        }"
        "      }"
        "    }"
        ""
        "    function jumpTo(idx, opts) {"
        "      var curState = parentWin.__cgWarnJumpState;"
        "      if (!curState || !curState.targets || curState.targets.length === 0) return false;"
        "      var total = curState.targets.length;"
        "      var normIdx = ((idx % total) + total) % total;"
        "      curState.currentIndex = normIdx;"
        "      var target = curState.targets[normIdx];"
        "      var smooth = Boolean(opts && opts.smooth) && !prefersReducedMotion();"
        "      var focusEditor = Boolean(opts && opts.focusEditor);"
        ""
        "      var origBox = attrEq('[data-cg-pane=\"original\"]', 'data-cg-item-id', curState.itemId);"
        "      var anonBox = attrEq('[data-cg-pane=\"anonymized\"]', 'data-cg-item-id', curState.itemId);"
        "      var textarea = curState.editMode ? findEditTextarea(curState.itemId) : null;"
        "      if (!origBox) return false;"
        "      if (!curState.editMode && !anonBox) return false;"
        "      if (curState.editMode && !textarea) return false;"
        "      curState.origBoxRef = origBox;"
        ""
        "      var oldOrig = origBox.querySelectorAll('.is-jump-active');"
        "      for (var i = 0; i < oldOrig.length; i++) oldOrig[i].classList.remove('is-jump-active');"
        "      var origEls = origBox.querySelectorAll('[data-cg-orig-warn-idx=\"' + normIdx + '\"]');"
        "      for (var j = 0; j < origEls.length; j++) origEls[j].classList.add('is-jump-active');"
        "      if (origEls.length > 0) {"
        "        scrollBoxToElement(origBox, origEls[0], smooth);"
        "      }"
        ""
        "      if (curState.editMode) {"
        "        scrollTextareaToTarget(textarea, target, smooth, focusEditor);"
        "      } else if (anonBox) {"
        "        var oldAnon = anonBox.querySelectorAll('.is-jump-active');"
        "        for (var k = 0; k < oldAnon.length; k++) oldAnon[k].classList.remove('is-jump-active');"
        "        var anonEls = anonBox.querySelectorAll('[data-cg-anon-warn-idx=\"' + normIdx + '\"]');"
        "        for (var m = 0; m < anonEls.length; m++) anonEls[m].classList.add('is-jump-active');"
        "        if (anonEls.length > 0) {"
        "          scrollBoxToElement(anonBox, anonEls[0], smooth);"
        "        }"
        "      }"
        "      updateIndicators(curState, normIdx);"
        "      return true;"
        "    }"
        ""
        "    parentWin.__cgWarnJumpTo = jumpTo;"
        ""
        "    if (parentWin.__cgWarnJumpClickHandler) {"
        "      try { doc.removeEventListener('click', parentWin.__cgWarnJumpClickHandler, false); } catch (_rmClickErr) { /* ignore */ }"
        "    }"
        "    var clickHandler = function (ev) {"
        "      var curState = parentWin.__cgWarnJumpState;"
        "      if (!curState || !curState.targets || curState.targets.length === 0) return;"
        "      var el = ev.target;"
        "      if (!el || typeof el.closest !== 'function') return;"
        ""
        "      var navBtn = el.closest('[data-cg-jump-action]');"
        "      if (navBtn) {"
        "        var bar = navBtn.closest('[data-cg-jump-bar=\"1\"]');"
        "        if (!bar || bar.getAttribute('data-cg-item-id') !== curState.itemId) return;"
        "        ev.preventDefault();"
        "        var act = navBtn.getAttribute('data-cg-jump-action');"
        "        if (act === 'prev') {"
        "          parentWin.__cgWarnJumpTo(curState.currentIndex - 1, { smooth: true, focusEditor: true });"
        "        } else if (act === 'next') {"
        "          parentWin.__cgWarnJumpTo(curState.currentIndex + 1, { smooth: true, focusEditor: true });"
        "        } else if (act === 'goto') {"
        "          var gIdx = parseInt(navBtn.getAttribute('data-cg-jump-idx') || '0', 10);"
        "          parentWin.__cgWarnJumpTo(isNaN(gIdx) ? 0 : gIdx, { smooth: true, focusEditor: true });"
        "        }"
        "        return;"
        "      }"
        ""
        "      var chipBtn = el.closest('[data-cg-jump-idx]');"
        "      if (chipBtn && chipBtn.getAttribute('data-cg-item-id') === curState.itemId) {"
        "        ev.preventDefault();"
        "        var cIdx = parseInt(chipBtn.getAttribute('data-cg-jump-idx') || '0', 10);"
        "        if (!isNaN(cIdx)) {"
        "          parentWin.__cgWarnJumpTo(cIdx, { smooth: true, focusEditor: true });"
        "        }"
        "        return;"
        "      }"
        ""
        "      var anonMark = el.closest('[data-cg-anon-warn-idx]');"
        "      if (anonMark) {"
        "        var aPane = anonMark.closest('[data-cg-pane=\"anonymized\"]');"
        "        if (!aPane || aPane.getAttribute('data-cg-item-id') !== curState.itemId) return;"
        "        var aIdx = parseInt(anonMark.getAttribute('data-cg-anon-warn-idx') || '0', 10);"
        "        if (!isNaN(aIdx)) {"
        "          parentWin.__cgWarnJumpTo(aIdx, { smooth: true, focusEditor: false });"
        "        }"
        "        return;"
        "      }"
        ""
        "      var origMark = el.closest('[data-cg-orig-warn-idx]');"
        "      if (origMark) {"
        "        var oPane = origMark.closest('[data-cg-pane=\"original\"]');"
        "        if (!oPane || oPane.getAttribute('data-cg-item-id') !== curState.itemId) return;"
        "        var oIdx = parseInt(origMark.getAttribute('data-cg-orig-warn-idx') || '0', 10);"
        "        if (!isNaN(oIdx)) {"
        "          parentWin.__cgWarnJumpTo(oIdx, { smooth: true, focusEditor: true });"
        "        }"
        "      }"
        "    };"
        "    parentWin.__cgWarnJumpClickHandler = clickHandler;"
        "    parentWin.__cgWarnJumpListenerInstalled = true;"
        "    doc.addEventListener('click', clickHandler, false);"
        ""
        "    if (parentWin.__cgWarnJumpKeyHandler) {"
        "      try { doc.removeEventListener('keydown', parentWin.__cgWarnJumpKeyHandler, true); } catch (_rmKeyErr) { /* ignore */ }"
        "    }"
        "    var keyHandler = function (ev) {"
        "      if (!ev.altKey || ev.ctrlKey || ev.metaKey) return;"
        "      if (doc.querySelector('[role=\"dialog\"]')) return;"
        "      var curState = parentWin.__cgWarnJumpState;"
        "      if (!curState || !curState.targets || curState.targets.length === 0) return;"
        "      var activeBar = doc.querySelector('[data-cg-jump-bar=\"1\"]');"
        "      if (!activeBar || activeBar.getAttribute('data-cg-item-id') !== curState.itemId) return;"
        "      var k = String(ev.key || '');"
        "      if (k === 'ArrowDown' || k === 'j' || k === 'J') {"
        "        if (parentWin.__cgWarnJumpTo(curState.currentIndex + 1, { smooth: true, focusEditor: curState.editMode })) {"
        "          ev.preventDefault();"
        "        }"
        "      } else if (k === 'ArrowUp' || k === 'k' || k === 'K') {"
        "        if (parentWin.__cgWarnJumpTo(curState.currentIndex - 1, { smooth: true, focusEditor: curState.editMode })) {"
        "          ev.preventDefault();"
        "        }"
        "      }"
        "    };"
        "    parentWin.__cgWarnJumpKeyHandler = keyHandler;"
        "    parentWin.__cgWarnJumpKeyListenerInstalled = true;"
        "    doc.addEventListener('keydown', keyHandler, true);"
        ""
        "    if (cfg.autoJumpFirst && cfg.targets.length > 0 && state.lastAutoKey !== autoKey) {"
        "      var attempts = 0;"
        "      function tryInitialJump() {"
        "        attempts += 1;"
        "        if (parentWin.__cgWarnJumpState !== state) return;"
        "        if (jumpTo(state.currentIndex, { smooth: false, focusEditor: cfg.editMode })) {"
        "          state.lastAutoKey = autoKey;"
        "          return;"
        "        }"
        "        if (attempts < 24 && typeof parentWin.requestAnimationFrame === 'function') {"
        "          parentWin.requestAnimationFrame(tryInitialJump);"
        "        }"
        "      }"
        "      if (typeof parentWin.requestAnimationFrame === 'function') {"
        "        parentWin.requestAnimationFrame(tryInitialJump);"
        "      } else {"
        "        tryInitialJump();"
        "      }"
        "    } else if (cfg.targets.length > 0) {"
        "      var syncAttempts = 0;"
        "      function syncVisualState() {"
        "        syncAttempts += 1;"
        "        if (parentWin.__cgWarnJumpState !== state) return;"
        "        var origBox = attrEq('[data-cg-pane=\"original\"]', 'data-cg-item-id', state.itemId);"
        "        if (!origBox) {"
        "          if (syncAttempts < 16 && typeof parentWin.requestAnimationFrame === 'function') {"
        "            parentWin.requestAnimationFrame(syncVisualState);"
        "          }"
        "          return;"
        "        }"
        "        var idx = state.currentIndex;"
        "        var origEls = origBox.querySelectorAll('[data-cg-orig-warn-idx=\"' + idx + '\"]');"
        "        for (var i = 0; i < origEls.length; i++) origEls[i].classList.add('is-jump-active');"
        "        if (!state.editMode) {"
        "          var anonBox = attrEq('[data-cg-pane=\"anonymized\"]', 'data-cg-item-id', state.itemId);"
        "          if (anonBox) {"
        "            var anonEls = anonBox.querySelectorAll('[data-cg-anon-warn-idx=\"' + idx + '\"]');"
        "            for (var j = 0; j < anonEls.length; j++) anonEls[j].classList.add('is-jump-active');"
        "          }"
        "        }"
        "        updateIndicators(state, idx);"
        "      }"
        "      if (typeof parentWin.requestAnimationFrame === 'function') {"
        "        parentWin.requestAnimationFrame(syncVisualState);"
        "      } else {"
        "        syncVisualState();"
        "      }"
        "    }"
        "  } catch (_outerErr) {"
        "    /* ignore */"
        "  }"
        "})();"
        "</script>"
    )
