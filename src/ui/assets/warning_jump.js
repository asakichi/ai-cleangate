(function () {
  try {
    var frame = window.frameElement;
    if (frame) {
      var holder = frame.closest('[data-testid="stElementContainer"]') || frame.parentElement;
      if (holder) {
        holder.style.height = '0px';
        holder.style.margin = '0px';
        holder.style.padding = '0px';
        holder.style.overflow = 'hidden';
        holder.style.position = 'absolute';
        holder.style.pointerEvents = 'none';
      }
    }
    var parentWin = window.parent;
    var doc = parentWin && parentWin.document;
    if (!doc) return;

    var cfg = __CG_WARN_JUMP_CFG__;
    var prevState = parentWin.__cgWarnJumpState || null;
    var targetSig = cfg.targets.map(function (t) { return t.start + ':' + t.end + ':' + t.text; }).join('|');
    var prevStillConnected = Boolean(prevState && prevState.origBoxRef && prevState.origBoxRef.isConnected);
    var sameLiveSession = Boolean(prevState && prevState.itemId === cfg.itemId && prevStillConnected);
    var initialIdx = 0;
    if (sameLiveSession && typeof prevState.currentIndex === 'number' && cfg.targets.length > 0) {
      initialIdx = Math.max(0, Math.min(cfg.targets.length - 1, prevState.currentIndex));
    }
    var autoKey = cfg.itemId + '|' + (cfg.editMode ? 'edit' : 'view') + '|' + targetSig;
    var state = {
      itemId: cfg.itemId,
      editMode: cfg.editMode,
      targets: cfg.targets,
      currentIndex: initialIdx,
      lastAutoKey: sameLiveSession ? (prevState.lastAutoKey || '') : '',
      origBoxRef: sameLiveSession ? prevState.origBoxRef : null
    };
    parentWin.__cgWarnJumpState = state;

    function attrEq(selector, attrName, value) {
      var nodes = doc.querySelectorAll(selector);
      for (var i = 0; i < nodes.length; i++) {
        if (nodes[i].getAttribute(attrName) === value) return nodes[i];
      }
      return null;
    }

    function detachPreviousListeners() {
      if (parentWin.__cgWarnJumpClickHandler) {
        try {
          doc.removeEventListener('click', parentWin.__cgWarnJumpClickHandler, false);
        } catch (_rmClickErr) { /* ignore */ }
        parentWin.__cgWarnJumpClickHandler = null;
      }
      if (parentWin.__cgWarnJumpKeyHandler) {
        try {
          doc.removeEventListener('keydown', parentWin.__cgWarnJumpKeyHandler, true);
        } catch (_rmKeyErr) { /* ignore */ }
        parentWin.__cgWarnJumpKeyHandler = null;
      }
      if (parentWin.__cgWarnJumpObserver) {
        try {
          parentWin.__cgWarnJumpObserver.disconnect();
        } catch (_rmObsErr) { /* ignore */ }
        parentWin.__cgWarnJumpObserver = null;
      }
      parentWin.__cgWarnJumpListenerInstalled = false;
      parentWin.__cgWarnJumpKeyListenerInstalled = false;
    }

    function cleanupIfDetached() {
      if (parentWin.__cgWarnJumpState !== state) return;
      if (state.origBoxRef && !state.origBoxRef.isConnected) {
        var activeBar = attrEq('[data-cg-jump-bar="1"]', 'data-cg-item-id', state.itemId);
        if (!activeBar) {
          state.origBoxRef = null;
          detachPreviousListeners();
        }
      }
    }

    function prefersReducedMotion() {
      try {
        return Boolean(parentWin.matchMedia && parentWin.matchMedia('(prefers-reduced-motion: reduce)').matches);
      } catch (_e) { return false; }
    }

    function scrollBoxToElement(box, el, smooth) {
      if (!box || !el) return;
      var boxRect = box.getBoundingClientRect();
      var elRect = el.getBoundingClientRect();
      var relTop = (elRect.top - boxRect.top) + box.scrollTop;
      var offset = Math.max(24, (box.clientHeight - elRect.height) * 0.42);
      var maxScroll = Math.max(0, box.scrollHeight - box.clientHeight);
      var clamped = Math.max(0, Math.min(maxScroll, relTop - offset));
      if (typeof box.scrollTo === 'function') {
        box.scrollTo({ top: clamped, behavior: smooth ? 'smooth' : 'auto' });
      } else {
        box.scrollTop = clamped;
      }
    }

    function findEditTextarea(itemId) {
      var marker = attrEq('.cg-anon-editor-scope', 'data-cg-item-id', itemId);
      if (!marker) return null;
      var col = marker.closest('[data-testid="stColumn"]') || marker.closest('[data-testid="column"]') || marker.parentElement;
      if (!col) return null;
      return col.querySelector('textarea');
    }

    function resolveTextareaRange(val, target) {
      var s = Math.max(0, Math.min(val.length, target.start));
      var e = Math.max(s, Math.min(val.length, target.end));
      var needle = target.text || '';
      if (needle && val.slice(s, e) !== needle) {
        var bestPos = -1;
        var bestDist = Infinity;
        var searchFrom = 0;
        while (true) {
          var found = val.indexOf(needle, searchFrom);
          if (found === -1) break;
          var dist = Math.abs(found - s);
          if (dist < bestDist) {
            bestDist = dist;
            bestPos = found;
          }
          searchFrom = found + 1;
        }
        if (bestPos !== -1) {
          s = bestPos;
          e = Math.min(val.length, bestPos + needle.length);
        }
      }
      return { start: s, end: e };
    }

    function measureTextareaOffsetPx(textarea, charIndex) {
      var cs = parentWin.getComputedStyle(textarea);
      var mirror = doc.createElement('div');
      mirror.style.position = 'absolute';
      mirror.style.visibility = 'hidden';
      mirror.style.pointerEvents = 'none';
      mirror.style.top = '-99999px';
      mirror.style.left = '-99999px';
      mirror.style.whiteSpace = 'pre-wrap';
      mirror.style.wordBreak = 'break-word';
      mirror.style.overflowWrap = 'break-word';
      mirror.style.boxSizing = cs.boxSizing;
      mirror.style.width = textarea.clientWidth + 'px';
      mirror.style.fontFamily = cs.fontFamily;
      mirror.style.fontSize = cs.fontSize;
      mirror.style.fontWeight = cs.fontWeight;
      mirror.style.lineHeight = cs.lineHeight;
      mirror.style.letterSpacing = cs.letterSpacing;
      mirror.style.paddingTop = cs.paddingTop;
      mirror.style.paddingRight = cs.paddingRight;
      mirror.style.paddingBottom = cs.paddingBottom;
      mirror.style.paddingLeft = cs.paddingLeft;
      mirror.textContent = textarea.value.slice(0, charIndex);
      var pin = doc.createElement('span');
      pin.textContent = '\u200b';
      mirror.appendChild(pin);
      doc.body.appendChild(mirror);
      var topPx = pin.offsetTop;
      doc.body.removeChild(mirror);
      return topPx;
    }

    function scrollTextareaToTarget(textarea, target, smooth, focusField) {
      if (!textarea || !target) return false;
      var val = textarea.value || '';
      var rng = resolveTextareaRange(val, target);
      try {
        if (focusField && typeof textarea.focus === 'function') {
          textarea.focus({ preventScroll: true });
        }
        if (typeof textarea.setSelectionRange === 'function') {
          textarea.setSelectionRange(rng.start, rng.end);
        }
      } catch (_err) { /* ignore */ }
      try {
        var topPx = measureTextareaOffsetPx(textarea, rng.start);
        var offset = Math.max(24, textarea.clientHeight * 0.40);
        var maxScroll = Math.max(0, textarea.scrollHeight - textarea.clientHeight);
        var clamped = Math.max(0, Math.min(maxScroll, topPx - offset));
        if (typeof textarea.scrollTo === 'function') {
          textarea.scrollTo({ top: clamped, behavior: smooth ? 'smooth' : 'auto' });
        } else {
          textarea.scrollTop = clamped;
        }
      } catch (_err2) { /* ignore */ }
      return true;
    }

    function updateIndicators(curState, idx) {
      var total = curState.targets.length;
      var target = curState.targets[idx];
      if (!target) return;
      var bar = attrEq('[data-cg-jump-bar="1"]', 'data-cg-item-id', curState.itemId);
      if (bar) {
        var cntEl = bar.querySelector('[data-cg-jump-counter="1"]');
        if (cntEl) cntEl.textContent = (idx + 1) + ' / ' + total;
        var snipEl = bar.querySelector('[data-cg-jump-snippet="1"]');
        if (snipEl) {
          snipEl.textContent = '「' + target.snippet + '」';
          snipEl.setAttribute('title', target.message || target.text || '');
        }
      }
      var chipWrap = attrEq('[data-cg-jump-chips="1"]', 'data-cg-item-id', curState.itemId);
      if (chipWrap) {
        var chips = chipWrap.querySelectorAll('[data-cg-jump-idx]');
        for (var i = 0; i < chips.length; i++) {
          var cIdx = parseInt(chips[i].getAttribute('data-cg-jump-idx'), 10);
          chips[i].classList.toggle('is-active', cIdx === idx);
        }
      }
    }

    function jumpTo(idx, opts) {
      var curState = parentWin.__cgWarnJumpState;
      if (!curState || !curState.targets || curState.targets.length === 0) return false;
      var total = curState.targets.length;
      var normIdx = ((idx % total) + total) % total;
      curState.currentIndex = normIdx;
      var target = curState.targets[normIdx];
      var smooth = Boolean(opts && opts.smooth) && !prefersReducedMotion();
      var focusEditor = Boolean(opts && opts.focusEditor);

      var origBox = attrEq('[data-cg-pane="original"]', 'data-cg-item-id', curState.itemId);
      var anonBox = attrEq('[data-cg-pane="anonymized"]', 'data-cg-item-id', curState.itemId);
      var textarea = curState.editMode ? findEditTextarea(curState.itemId) : null;
      if (!origBox) return false;
      if (!curState.editMode && !anonBox) return false;
      if (curState.editMode && !textarea) return false;
      curState.origBoxRef = origBox;

      var oldOrig = origBox.querySelectorAll('.is-jump-active');
      for (var i = 0; i < oldOrig.length; i++) oldOrig[i].classList.remove('is-jump-active');
      var origEls = origBox.querySelectorAll('[data-cg-orig-warn-idx="' + normIdx + '"]');
      for (var j = 0; j < origEls.length; j++) origEls[j].classList.add('is-jump-active');
      if (origEls.length > 0) {
        scrollBoxToElement(origBox, origEls[0], smooth);
      }

      if (curState.editMode) {
        scrollTextareaToTarget(textarea, target, smooth, focusEditor);
      } else if (anonBox) {
        var oldAnon = anonBox.querySelectorAll('.is-jump-active');
        for (var k = 0; k < oldAnon.length; k++) oldAnon[k].classList.remove('is-jump-active');
        var anonEls = anonBox.querySelectorAll('[data-cg-anon-warn-idx="' + normIdx + '"]');
        for (var m = 0; m < anonEls.length; m++) anonEls[m].classList.add('is-jump-active');
        if (anonEls.length > 0) {
          scrollBoxToElement(anonBox, anonEls[0], smooth);
        }
      }
      updateIndicators(curState, normIdx);
      return true;
    }

    parentWin.__cgWarnJumpTo = jumpTo;
    detachPreviousListeners();

    var clickHandler = function (ev) {
      cleanupIfDetached();
      var curState = parentWin.__cgWarnJumpState;
      if (!curState || !curState.targets || curState.targets.length === 0) return;
      var el = ev.target;
      if (!el || typeof el.closest !== 'function') return;

      var navBtn = el.closest('[data-cg-jump-action]');
      if (navBtn) {
        var bar = navBtn.closest('[data-cg-jump-bar="1"]');
        if (!bar || bar.getAttribute('data-cg-item-id') !== curState.itemId) return;
        ev.preventDefault();
        var act = navBtn.getAttribute('data-cg-jump-action');
        if (act === 'prev') {
          parentWin.__cgWarnJumpTo(curState.currentIndex - 1, { smooth: true, focusEditor: true });
        } else if (act === 'next') {
          parentWin.__cgWarnJumpTo(curState.currentIndex + 1, { smooth: true, focusEditor: true });
        } else if (act === 'goto') {
          var gIdx = parseInt(navBtn.getAttribute('data-cg-jump-idx') || '0', 10);
          parentWin.__cgWarnJumpTo(isNaN(gIdx) ? 0 : gIdx, { smooth: true, focusEditor: true });
        }
        return;
      }

      var chipBtn = el.closest('[data-cg-jump-idx]');
      if (chipBtn && chipBtn.getAttribute('data-cg-item-id') === curState.itemId) {
        ev.preventDefault();
        var cIdx = parseInt(chipBtn.getAttribute('data-cg-jump-idx') || '0', 10);
        if (!isNaN(cIdx)) {
          parentWin.__cgWarnJumpTo(cIdx, { smooth: true, focusEditor: true });
        }
        return;
      }

      var anonMark = el.closest('[data-cg-anon-warn-idx]');
      if (anonMark) {
        var aPane = anonMark.closest('[data-cg-pane="anonymized"]');
        if (!aPane || aPane.getAttribute('data-cg-item-id') !== curState.itemId) return;
        var aIdx = parseInt(anonMark.getAttribute('data-cg-anon-warn-idx') || '0', 10);
        if (!isNaN(aIdx)) {
          parentWin.__cgWarnJumpTo(aIdx, { smooth: true, focusEditor: false });
        }
        return;
      }

      var origMark = el.closest('[data-cg-orig-warn-idx]');
      if (origMark) {
        var oPane = origMark.closest('[data-cg-pane="original"]');
        if (!oPane || oPane.getAttribute('data-cg-item-id') !== curState.itemId) return;
        var oIdx = parseInt(origMark.getAttribute('data-cg-orig-warn-idx') || '0', 10);
        if (!isNaN(oIdx)) {
          parentWin.__cgWarnJumpTo(oIdx, { smooth: true, focusEditor: true });
        }
      }
    };
    parentWin.__cgWarnJumpClickHandler = clickHandler;
    parentWin.__cgWarnJumpListenerInstalled = true;
    doc.addEventListener('click', clickHandler, false);

    var keyHandler = function (ev) {
      cleanupIfDetached();
      if (!ev.altKey || ev.ctrlKey || ev.metaKey) return;
      if (doc.querySelector('[role="dialog"]')) return;
      var curState = parentWin.__cgWarnJumpState;
      if (!curState || !curState.targets || curState.targets.length === 0) return;
      var activeBar = doc.querySelector('[data-cg-jump-bar="1"]');
      if (!activeBar || activeBar.getAttribute('data-cg-item-id') !== curState.itemId) return;
      var k = String(ev.key || '');
      if (k === 'ArrowDown' || k === 'j' || k === 'J') {
        if (parentWin.__cgWarnJumpTo(curState.currentIndex + 1, { smooth: true, focusEditor: curState.editMode })) {
          ev.preventDefault();
        }
      } else if (k === 'ArrowUp' || k === 'k' || k === 'K') {
        if (parentWin.__cgWarnJumpTo(curState.currentIndex - 1, { smooth: true, focusEditor: curState.editMode })) {
          ev.preventDefault();
        }
      }
    };
    parentWin.__cgWarnJumpKeyHandler = keyHandler;
    parentWin.__cgWarnJumpKeyListenerInstalled = true;
    doc.addEventListener('keydown', keyHandler, true);

    if (typeof parentWin.MutationObserver === 'function' && doc.body) {
      var obs = new parentWin.MutationObserver(function () {
        cleanupIfDetached();
      });
      obs.observe(doc.body, { childList: true, subtree: true });
      parentWin.__cgWarnJumpObserver = obs;
    }

    if (cfg.autoJumpFirst && cfg.targets.length > 0 && state.lastAutoKey !== autoKey) {
      var attempts = 0;
      function tryInitialJump() {
        attempts += 1;
        if (parentWin.__cgWarnJumpState !== state) return;
        if (jumpTo(state.currentIndex, { smooth: false, focusEditor: cfg.editMode })) {
          state.lastAutoKey = autoKey;
          return;
        }
        if (attempts < 24 && typeof parentWin.requestAnimationFrame === 'function') {
          parentWin.requestAnimationFrame(tryInitialJump);
        }
      }
      if (typeof parentWin.requestAnimationFrame === 'function') {
        parentWin.requestAnimationFrame(tryInitialJump);
      } else {
        tryInitialJump();
      }
    } else if (cfg.targets.length > 0) {
      var syncAttempts = 0;
      function syncVisualState() {
        syncAttempts += 1;
        if (parentWin.__cgWarnJumpState !== state) return;
        var origBox = attrEq('[data-cg-pane="original"]', 'data-cg-item-id', state.itemId);
        if (!origBox) {
          if (syncAttempts < 16 && typeof parentWin.requestAnimationFrame === 'function') {
            parentWin.requestAnimationFrame(syncVisualState);
          }
          return;
        }
        state.origBoxRef = origBox;
        var idx = state.currentIndex;
        var origEls = origBox.querySelectorAll('[data-cg-orig-warn-idx="' + idx + '"]');
        for (var i = 0; i < origEls.length; i++) origEls[i].classList.add('is-jump-active');
        if (!state.editMode) {
          var anonBox = attrEq('[data-cg-pane="anonymized"]', 'data-cg-item-id', state.itemId);
          if (anonBox) {
            var anonEls = anonBox.querySelectorAll('[data-cg-anon-warn-idx="' + idx + '"]');
            for (var j = 0; j < anonEls.length; j++) anonEls[j].classList.add('is-jump-active');
          }
        }
        updateIndicators(state, idx);
      }
      if (typeof parentWin.requestAnimationFrame === 'function') {
        parentWin.requestAnimationFrame(syncVisualState);
      } else {
        syncVisualState();
      }
    }
  } catch (_outerErr) {
    /* ignore */
  }
})();
