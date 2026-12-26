/* 全站 POST 表单轻量防重提交与加载态辅助：
 *   1. 拦截未自定义防重锁的 POST 表单，提交时禁用提交按钮并注入旋转指示器与「提交中...」文案；
 *   2. 若触发提交的按钮带 name 属性，在禁用前注入临时隐藏域以保留原生 submitter 参数；
 *   3. 监听 pageshow（浏览器前进/后退 bfcache 恢复）自动复位按钮状态，避免卡死。
 */
(function () {
  "use strict";

  var trackedForms = [];

  function setButtonLoading(btn, label) {
    if (!btn || btn.dataset.guardLoading === "1") return;
    btn.dataset.guardLoading = "1";
    btn.dataset.guardOrigHtml = btn.innerHTML;
    btn.classList.add("is-loading");
    btn.setAttribute("aria-busy", "true");

    btn.textContent = "";
    var spinner = document.createElement("span");
    spinner.className = "btn-spinner";
    spinner.setAttribute("aria-hidden", "true");
    var text = document.createElement("span");
    text.textContent = label || btn.dataset.loadingText || "提交中...";
    btn.appendChild(spinner);
    btn.appendChild(text);
  }

  function restoreForm(form) {
    if (!form) return;
    delete form.dataset.submitting;
    delete form.dataset.guardLocked;

    Array.prototype.slice
      .call(form.querySelectorAll("input[data-submitter-proxy]"))
      .forEach(function (el) {
        if (el.parentNode) el.parentNode.removeChild(el);
      });

    Array.prototype.slice
      .call(form.querySelectorAll('button[type="submit"], button:not([type]), input[type="submit"]'))
      .forEach(function (btn) {
        if (btn.dataset.guardLoading === "1") {
          btn.innerHTML = btn.dataset.guardOrigHtml || "";
          delete btn.dataset.guardOrigHtml;
          delete btn.dataset.guardLoading;
          btn.classList.remove("is-loading");
          btn.removeAttribute("aria-busy");
        }
        if (btn.dataset.guardDisabled === "1") {
          btn.disabled = btn.dataset.guardOrigDisabled === "1";
          delete btn.dataset.guardDisabled;
          delete btn.dataset.guardOrigDisabled;
        }
      });
  }

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || form.tagName !== "FORM") return;
    if (event.defaultPrevented) return;

    var method = String(form.getAttribute("method") || "get").toLowerCase();
    if (method !== "post") return;
    if (form.dataset.noSubmitGuard === "1") return;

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
      setButtonLoading(activeBtn, activeBtn.dataset.loadingText || "提交中...");
    }
  });

  window.addEventListener("pageshow", function () {
    trackedForms.forEach(restoreForm);
    trackedForms = [];
  });
})();
