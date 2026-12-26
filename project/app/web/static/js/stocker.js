/* 库管员工作台交互（原生 JS + Bootstrap 5）：
 *   1. 标签页切换时同步 URL 的 ?tab= 参数，刷新页面仍停留在当前页签；
 *   2. 库存与报损表支持即时搜索（名称/编码）与状态筛选胶囊；
 *   3. 报损表单提交前弹出共用确认弹窗，展示当前结存、报损量、预计结存与原因。
 */
(function () {
  "use strict";

  function formatQty(value) {
    var rounded = Math.round(value * 1000) / 1000;
    if (Object.is(rounded, -0) || rounded === 0) return "0";
    return String(rounded);
  }

  /* ── 1. 标签页 URL 同步 ───────────────────────────────────────── */
  var tabButtons = Array.prototype.slice.call(
    document.querySelectorAll('#stockerTabs [data-bs-toggle="tab"]')
  );
  var ledgerTabInput = document.querySelector("[data-ledger-tab-input]");
  tabButtons.forEach(function (btn) {
    btn.addEventListener("shown.bs.tab", function () {
      var tabKey = btn.dataset.tab;
      if (ledgerTabInput && tabKey) {
        ledgerTabInput.value = tabKey;
      }
      if (!tabKey || !window.history || !window.history.replaceState) return;
      try {
        var url = new URL(window.location.href);
        url.searchParams.set("tab", tabKey);
        window.history.replaceState(null, "", url.toString());
      } catch (_err) {
        /* 忽略非法 URL */
      }
    });
  });

  /* ── 1a. 空态快捷切页签按钮 ────────────────────────────────────── */
  Array.prototype.slice
    .call(document.querySelectorAll("[data-switch-tab]"))
    .forEach(function (trigger) {
      trigger.addEventListener("click", function () {
        var targetKey = trigger.getAttribute("data-switch-tab");
        if (!targetKey) return;
        var targetBtn = document.querySelector('#stockerTabs [data-tab="' + targetKey + '"]');
        if (!targetBtn) return;
        if (window.bootstrap && window.bootstrap.Tab) {
          window.bootstrap.Tab.getOrCreateInstance(targetBtn).show();
        } else {
          targetBtn.click();
        }
      });
    });

  /* ── 1b. 店长低库存预警勾选与采购单按钮联动 ─────────────────── */
  var selectAllLowStock = document.getElementById("select-all-low-stock");
  var lowStockCheckboxes = Array.prototype.slice.call(
    document.querySelectorAll(".low-stock-checkbox")
  );
  var generatePoBtn = document.getElementById("generate-po-btn");

  function syncPoRowState(cb) {
    var row = cb.closest("tr[data-po-row]");
    if (!row) return;
    var fields = Array.prototype.slice.call(row.querySelectorAll("[data-po-field]"));
    fields.forEach(function (field) {
      field.disabled = !cb.checked;
    });
    row.classList.toggle("table-light", !cb.checked);
  }

  function updateSelectedPoCount() {
    var checkedCount = lowStockCheckboxes.filter(function (c) {
      return c.checked;
    }).length;
    if (generatePoBtn) {
      generatePoBtn.textContent = "生成采购单（已选 " + checkedCount + " 项）";
      generatePoBtn.disabled = checkedCount === 0;
    }
    if (selectAllLowStock && lowStockCheckboxes.length > 0) {
      selectAllLowStock.checked = checkedCount === lowStockCheckboxes.length;
      selectAllLowStock.indeterminate =
        checkedCount > 0 && checkedCount < lowStockCheckboxes.length;
    }
  }

  var poFromAlertsForm = document.getElementById("poFromAlertsForm");
  if (poFromAlertsForm) {
    poFromAlertsForm.addEventListener("submit", function (event) {
      if (poFromAlertsForm.dataset.submitting === "1") {
        event.preventDefault();
        return;
      }
      if (
        typeof poFromAlertsForm.reportValidity === "function" &&
        !poFromAlertsForm.reportValidity()
      ) {
        event.preventDefault();
        return;
      }
      var checkedCount = lowStockCheckboxes.filter(function (c) {
        return c.checked;
      }).length;
      if (checkedCount === 0) {
        event.preventDefault();
        return;
      }
      poFromAlertsForm.dataset.submitting = "1";
      if (generatePoBtn) {
        generatePoBtn.disabled = true;
        generatePoBtn.classList.add("is-loading");
        generatePoBtn.setAttribute("aria-busy", "true");
        generatePoBtn.textContent = "";
        var poSpinner = document.createElement("span");
        poSpinner.className = "btn-spinner";
        poSpinner.setAttribute("aria-hidden", "true");
        var poLabel = document.createElement("span");
        poLabel.textContent = "正在生成采购单...";
        generatePoBtn.appendChild(poSpinner);
        generatePoBtn.appendChild(poLabel);
      }
    });
    window.addEventListener("pageshow", function () {
      delete poFromAlertsForm.dataset.submitting;
      if (generatePoBtn) {
        generatePoBtn.classList.remove("is-loading");
        generatePoBtn.removeAttribute("aria-busy");
      }
      updateSelectedPoCount();
    });
  }

  if (lowStockCheckboxes.length > 0) {
    lowStockCheckboxes.forEach(function (cb) {
      syncPoRowState(cb);
      cb.addEventListener("change", function () {
        syncPoRowState(cb);
        updateSelectedPoCount();
      });
    });
    if (selectAllLowStock) {
      selectAllLowStock.addEventListener("change", function () {
        lowStockCheckboxes.forEach(function (cb) {
          cb.checked = selectAllLowStock.checked;
          syncPoRowState(cb);
        });
        updateSelectedPoCount();
      });
    }
    updateSelectedPoCount();
  }

  /* ── 2. 库存表的即时搜索与状态筛选 ────────────────────────────── */
  var searchInput = document.querySelector("[data-inventory-search]");
  var filterButtons = Array.prototype.slice.call(
    document.querySelectorAll("[data-status-filter]")
  );
  var rows = Array.prototype.slice.call(
    document.querySelectorAll("tr[data-ingredient-row]")
  );
  var countEl = document.querySelector("[data-inventory-count]");
  var emptyRow = document.querySelector("[data-inventory-empty]");
  var activeFilter = "all";

  function matchesFilter(row, filterKey) {
    if (filterKey === "low") return row.dataset.lowStock === "1";
    if (filterKey === "sold_out") return row.dataset.soldOut === "1";
    if (filterKey === "inactive") return row.dataset.inactive === "1";
    return true;
  }

  function applyInventoryFilter() {
    var query = searchInput ? searchInput.value.trim().toLowerCase() : "";
    var visible = 0;

    rows.forEach(function (row) {
      var haystack = row.dataset.search || "";
      var hitQuery = !query || haystack.indexOf(query) !== -1;
      var hitStatus = matchesFilter(row, activeFilter);
      var show = hitQuery && hitStatus;
      row.hidden = !show;
      if (show) visible += 1;
    });

    if (countEl) countEl.textContent = String(visible);
    if (emptyRow) emptyRow.hidden = visible > 0;
  }

  if (searchInput) {
    searchInput.addEventListener("input", applyInventoryFilter);
    searchInput.addEventListener("search", applyInventoryFilter);
  }

  var inventoryResetBtn = document.querySelector("[data-inventory-reset]");
  if (inventoryResetBtn) {
    inventoryResetBtn.addEventListener("click", function () {
      if (searchInput) searchInput.value = "";
      activeFilter = "all";
      filterButtons.forEach(function (btn) {
        btn.classList.toggle("is-active", btn.dataset.statusFilter === "all");
      });
      applyInventoryFilter();
      if (searchInput) searchInput.focus();
    });
  }

  filterButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      activeFilter = btn.dataset.statusFilter || "all";
      filterButtons.forEach(function (other) {
        other.classList.toggle("is-active", other === btn);
      });
      applyInventoryFilter();
    });
  });

  /* ── 3. 报损录入与确认弹窗 ────────────────────────────────────── */
  var modalEl = document.getElementById("lossConfirmModal");
  var lossForm = document.getElementById("lossModalForm");
  var ingredientIdInput = modalEl ? modalEl.querySelector("[data-loss-ingredient-id]") : null;
  var qtyInput = modalEl ? modalEl.querySelector("[data-loss-qty]") : null;
  var unitEl = modalEl ? modalEl.querySelector("[data-loss-unit]") : null;
  var qtyErrorEl = modalEl ? modalEl.querySelector("[data-loss-qty-error]") : null;
  var remarkInput = modalEl ? modalEl.querySelector("[data-loss-remark]") : null;
  var confirmBtn = modalEl ? modalEl.querySelector("[data-loss-confirm]") : null;

  var fieldIngredient = modalEl ? modalEl.querySelector("[data-confirm-ingredient]") : null;
  var fieldBefore = modalEl ? modalEl.querySelector("[data-confirm-before]") : null;
  var fieldAfter = modalEl ? modalEl.querySelector("[data-confirm-after]") : null;

  var activeOnHand = 0;
  var activeUnit = "";

  function updateLossPreview() {
    if (!qtyInput || !fieldAfter) return;
    var raw = qtyInput.value.trim();
    qtyInput.setCustomValidity("");
    if (qtyErrorEl) {
      qtyErrorEl.textContent = "";
      qtyErrorEl.classList.add("d-none");
    }

    if (!raw) {
      fieldAfter.textContent = formatQty(activeOnHand) + " " + activeUnit;
      fieldAfter.classList.remove("text-danger");
      fieldAfter.classList.add("loss-preview-value");
      return;
    }

    var qtyVal = parseFloat(raw);
    if (isNaN(qtyVal) || qtyVal <= 0) {
      qtyInput.setCustomValidity("报损数量必须大于 0");
      fieldAfter.textContent = formatQty(activeOnHand) + " " + activeUnit;
      fieldAfter.classList.remove("text-danger");
      fieldAfter.classList.add("loss-preview-value");
      return;
    }

    if (qtyVal > activeOnHand) {
      var msg = "报损数量不能超过当前结存（" + formatQty(activeOnHand) + " " + activeUnit + "）";
      qtyInput.setCustomValidity(msg);
      if (qtyErrorEl) {
        qtyErrorEl.textContent = msg;
        qtyErrorEl.classList.remove("d-none");
      }
      fieldAfter.textContent = "超出当前结存";
      fieldAfter.classList.remove("loss-preview-value");
      fieldAfter.classList.add("text-danger");
      return;
    }

    var afterVal = Math.max(0, activeOnHand - qtyVal);
    fieldAfter.textContent = formatQty(afterVal) + " " + activeUnit;
    fieldAfter.classList.remove("text-danger");
    fieldAfter.classList.add("loss-preview-value");
  }

  Array.prototype.slice
    .call(document.querySelectorAll("[data-loss-trigger]"))
    .forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (!modalEl || !lossForm || !window.bootstrap || !window.bootstrap.Modal) {
          return;
        }
        var id = btn.dataset.ingredientId || "";
        var name = btn.dataset.ingredientName || "";
        var code = btn.dataset.ingredientCode || "";
        activeUnit = btn.dataset.unit || "";
        activeOnHand = parseFloat(btn.dataset.onHand || "0") || 0;

        if (ingredientIdInput) ingredientIdInput.value = id;
        if (fieldIngredient) {
          fieldIngredient.textContent = code ? name + " · " + code : name;
        }
        if (fieldBefore) {
          fieldBefore.textContent = formatQty(activeOnHand) + " " + activeUnit;
        }
        if (unitEl) {
          unitEl.textContent = activeUnit || "—";
        }
        if (qtyInput) {
          qtyInput.value = "";
          qtyInput.max = formatQty(activeOnHand);
          qtyInput.setCustomValidity("");
        }
        if (remarkInput) {
          remarkInput.value = "";
          remarkInput.setCustomValidity("");
        }
        if (confirmBtn) {
          confirmBtn.disabled = false;
        }
        delete lossForm.dataset.submitting;
        updateLossPreview();

        window.bootstrap.Modal.getOrCreateInstance(modalEl).show();
      });
    });

  if (qtyInput) {
    qtyInput.addEventListener("input", updateLossPreview);
  }

  if (remarkInput) {
    remarkInput.addEventListener("input", function () {
      remarkInput.setCustomValidity("");
    });
  }

  var confirmOrigHtml = confirmBtn ? confirmBtn.innerHTML : "确认报损";
  var modalDismissBtns = modalEl
    ? Array.prototype.slice.call(modalEl.querySelectorAll('[data-bs-dismiss="modal"]'))
    : [];

  function resetLossConfirmState() {
    if (lossForm) delete lossForm.dataset.submitting;
    if (confirmBtn) {
      delete confirmBtn.dataset.submitting;
      confirmBtn.disabled = false;
      confirmBtn.classList.remove("is-loading");
      confirmBtn.removeAttribute("aria-busy");
      confirmBtn.innerHTML = confirmOrigHtml;
    }
    modalDismissBtns.forEach(function (btn) {
      btn.disabled = false;
    });
  }

  if (lossForm) {
    lossForm.addEventListener("submit", function (event) {
      if (lossForm.dataset.submitting === "1") {
        event.preventDefault();
        return;
      }
      updateLossPreview();
      if (remarkInput) {
        if (!remarkInput.value.trim()) {
          remarkInput.setCustomValidity("请填写报损原因");
        } else {
          remarkInput.setCustomValidity("");
        }
      }
      if (typeof lossForm.reportValidity === "function" && !lossForm.reportValidity()) {
        event.preventDefault();
        return;
      }
      lossForm.dataset.submitting = "1";
      if (confirmBtn) {
        confirmBtn.dataset.submitting = "1";
        confirmBtn.disabled = true;
        confirmBtn.classList.add("is-loading");
        confirmBtn.setAttribute("aria-busy", "true");
        confirmBtn.textContent = "";
        var spinner = document.createElement("span");
        spinner.className = "btn-spinner";
        spinner.setAttribute("aria-hidden", "true");
        var label = document.createElement("span");
        label.textContent = "提交中...";
        confirmBtn.appendChild(spinner);
        confirmBtn.appendChild(label);
      }
      modalDismissBtns.forEach(function (btn) {
        btn.disabled = true;
      });
    });
  }

  window.addEventListener("pageshow", function () {
    resetLossConfirmState();
  });

  if (modalEl) {
    modalEl.addEventListener("shown.bs.modal", function () {
      if (qtyInput) qtyInput.focus();
    });
    modalEl.addEventListener("hidden.bs.modal", function () {
      resetLossConfirmState();
    });
  }
})();
