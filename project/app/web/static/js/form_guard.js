/* 全站 POST 表单轻量防重提交、声明式确认弹窗与加载态辅助：
 *   1. 拦截带 data-confirm-message 的表单提交，弹出主题化 #globalConfirmModal，确认后自动放行；
 *   2. 拦截未自定义防重锁的 POST 表单，提交时禁用提交按钮并复用 setButtonLoading 展示加载态；
 *   3. 若触发提交的按钮带 name 属性，在禁用前注入临时隐藏域以保留原生 submitter 参数；
 *   4. 监听 pageshow（浏览器前进/后退 bfcache 恢复）自动复位按钮与表单状态，避免卡死。
 */
(function () {
  "use strict";

  var trackedForms = [];

  function applyButtonLoading(btn, loading, label) {
    if (!btn) return;
    if (typeof window.setButtonLoading === "function") {
      window.setButtonLoading(btn, loading, label);
    }
  }

  function restoreForm(form) {
    if (!form) return;
    delete form.dataset.submitting;
    delete form.dataset.guardLocked;
    delete form.dataset.confirmApproved;
    delete form.dataset.confirmPending;

    Array.prototype.slice
      .call(form.querySelectorAll("input[data-submitter-proxy]"))
      .forEach(function (el) {
        if (el.parentNode) el.parentNode.removeChild(el);
      });

    Array.prototype.slice
      .call(form.querySelectorAll('button[type="submit"], button:not([type]), input[type="submit"]'))
      .forEach(function (btn) {
        if (btn.dataset.guardLoading === "1") {
          applyButtonLoading(btn, false);
          delete btn.dataset.guardLoading;
        }
        if (btn.dataset.guardDisabled === "1") {
          btn.disabled = btn.dataset.guardOrigDisabled === "1";
          delete btn.dataset.guardDisabled;
          delete btn.dataset.guardOrigDisabled;
        }
      });
  }

  function lockAndShowLoading(form, submitter) {
    if (submitter && submitter.name) {
      var proxy = document.createElement("input");
      proxy.type = "hidden";
      proxy.name = submitter.name;
      proxy.value = submitter.value || "";
      proxy.setAttribute("data-submitter-proxy", "1");
      form.appendChild(proxy);
    }

    form.dataset.submitting = "1";
    form.dataset.guardLocked = "1";
    if (trackedForms.indexOf(form) === -1) {
      trackedForms.push(form);
    }

    var submitControls = Array.prototype.slice.call(
      form.querySelectorAll('button[type="submit"], button:not([type]), input[type="submit"]')
    );
    var activeBtn =
      submitter && submitter.tagName === "BUTTON"
        ? submitter
        : submitControls.find(function (el) {
            return el.tagName === "BUTTON";
          }) || null;

    submitControls.forEach(function (btn) {
      btn.dataset.guardOrigDisabled = btn.disabled ? "1" : "0";
      btn.dataset.guardDisabled = "1";
      btn.disabled = true;
    });

    if (activeBtn) {
      activeBtn.dataset.guardLoading = "1";
      applyButtonLoading(activeBtn, true, activeBtn.dataset.loadingText || "提交中...");
    }
  }

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || form.tagName !== "FORM") return;
    if (event.defaultPrevented) return;

    var method = String(form.getAttribute("method") || "get").toLowerCase();
    if (method !== "post") return;

    if (form.dataset.submitting === "1") {
      if (form.dataset.guardLocked === "1") {
        event.preventDefault();
      }
      return;
    }

    if (!form.noValidate && typeof form.checkValidity === "function" && !form.checkValidity()) {
      return;
    }

    var submitter = event.submitter || null;
    var confirmMessage = form.dataset.confirmMessage;
    if (confirmMessage && form.dataset.confirmApproved !== "1") {
      event.preventDefault();
      if (form.dataset.confirmPending === "1") return;
      if (typeof window.showConfirmModal !== "function") return;

      form.dataset.confirmPending = "1";
      window
        .showConfirmModal({
          title: form.dataset.confirmTitle || "请确认操作",
          message: confirmMessage,
          confirmText: form.dataset.confirmOk || "确认",
          cancelText: form.dataset.confirmCancel || "取消",
          tone: form.dataset.confirmTone || "danger",
          triggerEl: submitter || document.activeElement
        })
        .then(function (confirmed) {
          delete form.dataset.confirmPending;
          if (!confirmed) return;
          form.dataset.confirmApproved = "1";
          if (typeof form.requestSubmit === "function") {
            if (submitter && form.contains(submitter)) {
              form.requestSubmit(submitter);
            } else {
              form.requestSubmit();
            }
          } else {
            delete form.dataset.confirmApproved;
            if (form.dataset.noSubmitGuard !== "1") {
              lockAndShowLoading(form, submitter);
            }
            form.submit();
          }
        });
      return;
    }

    if (form.dataset.confirmApproved === "1") {
      delete form.dataset.confirmApproved;
    }

    if (form.dataset.noSubmitGuard === "1") return;

    lockAndShowLoading(form, submitter);
  });

  window.addEventListener("pageshow", function () {
    trackedForms.forEach(restoreForm);
    trackedForms = [];
  });
})();
