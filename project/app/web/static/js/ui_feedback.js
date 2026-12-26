/* 全站统一交互反馈辅助层：
 *   1. setButtonLoading(btn, loading, text)：统一缓存原始按钮内容与禁用态，切换 .is-loading、
 *      aria-busy="true"、.btn-spinner 旋转指示器与标准「...」文案，复位时无损还原；
 *   2. showConfirmModal(options)：基于 Bootstrap 5 Modal 的主题化确认弹窗，返回 Promise<boolean>，
 *      支持在抽屉之上正确叠层并在关闭后将焦点归还触发控件。
 */
(function () {
  "use strict";

  var TONE_CONFIG = {
    danger: {
      btnClass: "btn-danger",
      iconClass: "bi-exclamation-triangle-fill",
      wrapClass: "confirm-modal-icon--danger"
    },
    warning: {
      btnClass: "btn-warning",
      iconClass: "bi-exclamation-circle-fill",
      wrapClass: "confirm-modal-icon--warning"
    },
    primary: {
      btnClass: "btn-primary",
      iconClass: "bi-question-circle-fill",
      wrapClass: "confirm-modal-icon--primary"
    }
  };

  function normalizeLoadingText(text, fallback) {
    var raw = typeof text === "string" && text.trim() ? text.trim() : fallback || "提交中...";
    return raw.replace(/…+$/g, "...");
  }

  function setButtonLoading(btn, loading, text) {
    if (!btn) return;
    if (loading) {
      if (btn.dataset.uiLoading !== "1") {
        btn.dataset.uiOrigHtml = btn.innerHTML;
        btn.dataset.uiOrigDisabled = btn.disabled ? "1" : "0";
        btn.dataset.uiLoading = "1";
      }
      btn.disabled = true;
      btn.classList.add("is-loading");
      btn.setAttribute("aria-busy", "true");

      btn.textContent = "";
      var spinner = document.createElement("span");
      spinner.className = "btn-spinner";
      spinner.setAttribute("aria-hidden", "true");
      var label = document.createElement("span");
      label.textContent = normalizeLoadingText(text, btn.dataset.loadingText || "提交中...");
      btn.appendChild(spinner);
      btn.appendChild(label);
    } else {
      if (btn.dataset.uiLoading === "1") {
        btn.innerHTML = btn.dataset.uiOrigHtml || "";
        btn.disabled = btn.dataset.uiOrigDisabled === "1";
        delete btn.dataset.uiOrigHtml;
        delete btn.dataset.uiOrigDisabled;
        delete btn.dataset.uiLoading;
      }
      btn.classList.remove("is-loading");
      btn.removeAttribute("aria-busy");
    }
  }

  var activeConfirmResolver = null;

  function showConfirmModal(options) {
    var opts = options || {};
    var modalEl = document.getElementById("globalConfirmModal");
    if (!modalEl || !window.bootstrap || !window.bootstrap.Modal) {
      return Promise.resolve(false);
    }

    if (activeConfirmResolver) {
      var prevResolve = activeConfirmResolver;
      activeConfirmResolver = null;
      prevResolve(false);
    }

    var titleEl = document.getElementById("globalConfirmTitle");
    var subEl = document.getElementById("globalConfirmSub");
    var msgEl = document.getElementById("globalConfirmMessage");
    var iconWrapEl = document.getElementById("globalConfirmIconWrap");
    var iconEl = document.getElementById("globalConfirmIcon");
    var okBtn = document.getElementById("globalConfirmOkBtn");
    var cancelBtn = document.getElementById("globalConfirmCancelBtn");

    var toneKey = opts.tone && TONE_CONFIG[opts.tone] ? opts.tone : "primary";
    var toneCfg = TONE_CONFIG[toneKey];

    if (titleEl) {
      titleEl.textContent = opts.title || "请确认操作";
    }
    if (subEl) {
      var subtitle = opts.subtitle || "";
      subEl.textContent = subtitle;
      subEl.hidden = !subtitle;
    }
    if (msgEl) {
      msgEl.textContent = opts.message || "";
    }
    if (iconWrapEl) {
      iconWrapEl.className = "confirm-modal-icon " + toneCfg.wrapClass;
    }
    if (iconEl) {
      iconEl.className = "bi " + toneCfg.iconClass;
    }
    if (okBtn) {
      okBtn.className = "btn btn-sm " + toneCfg.btnClass;
      okBtn.textContent = opts.confirmText || "确认";
    }
    if (cancelBtn) {
      cancelBtn.textContent = opts.cancelText || "取消";
    }

    var triggerEl =
      opts.triggerEl && typeof opts.triggerEl.focus === "function"
        ? opts.triggerEl
        : document.activeElement;

    var modal = window.bootstrap.Modal.getOrCreateInstance(modalEl);

    return new Promise(function (resolve) {
      var decided = false;
      var isShown = false;
      var pendingHide = false;
      activeConfirmResolver = resolve;

      function onOkClick() {
        decided = true;
        if (isShown) {
          modal.hide();
        } else {
          pendingHide = true;
        }
      }

      function onShow() {
        document.body.classList.add("has-global-confirm-modal");
      }

      function onShown() {
        isShown = true;
        if (pendingHide) {
          pendingHide = false;
          modal.hide();
        }
      }

      function onHidden() {
        document.body.classList.remove("has-global-confirm-modal");
        if (okBtn) okBtn.removeEventListener("click", onOkClick);
        modalEl.removeEventListener("show.bs.modal", onShow);
        modalEl.removeEventListener("shown.bs.modal", onShown);
        modalEl.removeEventListener("hidden.bs.modal", onHidden);

        if (activeConfirmResolver === resolve) {
          activeConfirmResolver = null;
        }

        if (
          triggerEl &&
          typeof triggerEl.focus === "function" &&
          document.contains(triggerEl) &&
          !triggerEl.disabled
        ) {
          window.requestAnimationFrame(function () {
            if (document.contains(triggerEl) && !triggerEl.disabled) {
              triggerEl.focus();
            }
          });
        }

        resolve(decided);
      }

      if (okBtn) okBtn.addEventListener("click", onOkClick);
      modalEl.addEventListener("show.bs.modal", onShow);
      modalEl.addEventListener("shown.bs.modal", onShown);
      modalEl.addEventListener("hidden.bs.modal", onHidden);

      modal.show();
    });
  }

  window.setButtonLoading = setButtonLoading;
  window.showConfirmModal = showConfirmModal;
  window.UiFeedback = {
    setButtonLoading: setButtonLoading,
    showConfirmModal: showConfirmModal
  };
})();
