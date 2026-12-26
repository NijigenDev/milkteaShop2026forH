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

  /* ── 4. 实盘盘点：实时盈亏计算、筛选、清空与批量确认弹窗 ──────── */
  var stocktakeForm = document.getElementById("stocktakeForm");
  if (stocktakeForm) {
    var stSearchInput = document.getElementById("stocktake-search");
    var stDiffOnly = document.getElementById("stocktake-diff-only");
    var stStatFilled = document.getElementById("stocktake-stat-filled");
    var stStatVariance = document.getElementById("stocktake-stat-variance");
    var stStatCost = document.getElementById("stocktake-stat-cost");
    var stDefaultRemark = document.getElementById("stocktake-default-remark");
    var stClearBtn = document.getElementById("stocktake-clear-btn");
    var stReviewBtn = document.getElementById("stocktake-review-btn");
    var stInlineAlert = document.getElementById("stocktake-inline-alert");
    var stInlineAlertText = stInlineAlert
      ? stInlineAlert.querySelector("[data-stocktake-alert-text]")
      : null;
    var stInlineAlertClose = stInlineAlert
      ? stInlineAlert.querySelector("[data-stocktake-alert-close]")
      : null;
    var stRows = Array.prototype.slice.call(
      stocktakeForm.querySelectorAll("tr[data-stocktake-row]")
    );
    var stEmptyRow = stocktakeForm.querySelector("[data-stocktake-empty]");

    var stModalEl = document.getElementById("stocktakeConfirmModal");
    var stModalSummary = stModalEl
      ? stModalEl.querySelector("[data-stocktake-modal-summary]")
      : null;
    var stModalBody = stModalEl
      ? stModalEl.querySelector("[data-stocktake-confirm-body]")
      : null;
    var stConfirmBtn = stModalEl
      ? stModalEl.querySelector("[data-stocktake-confirm]")
      : null;

    var ST_PREFIX = "[实盘盘点]";
    var ST_LEDGER_LABELS = {
      PURCHASE_IN: "采购入库",
      LOSS: "报损出库"
    };

    function variancePillClass(surplusCount, deficitCount) {
      if (surplusCount > 0 && deficitCount === 0) return "stocktake-pill-surplus";
      if (deficitCount > 0 && surplusCount === 0) return "stocktake-pill-deficit";
      return "stocktake-pill-neutral";
    }

    function showStAlert(msg) {
      if (!stInlineAlert || !stInlineAlertText) return;
      stInlineAlertText.textContent = msg;
      stInlineAlert.classList.remove("d-none");
    }

    function hideStAlert() {
      if (!stInlineAlert) return;
      stInlineAlert.classList.add("d-none");
    }

    if (stInlineAlertClose) {
      stInlineAlertClose.addEventListener("click", hideStAlert);
    }

    function hasMoreThanThreeDecimals(rawText) {
      var dot = rawText.indexOf(".");
      if (dot === -1) return false;
      var frac = rawText.slice(dot + 1).replace(/0+$/, "");
      return frac.length > 3;
    }

    function mergeStocktakeRemark(defaultText, rowText) {
      var base = (defaultText || "").trim();
      var detail = (rowText || "").trim();
      var body = base && detail ? base + "；" + detail : detail || base;
      if (!body) return "";
      return body.indexOf(ST_PREFIX) === 0 ? body : ST_PREFIX + " " + body;
    }

    function formatSignedCost(val) {
      var rounded = Math.round(val * 100) / 100;
      if (rounded > 0.0001) return "+¥" + rounded.toFixed(2);
      if (rounded < -0.0001) return "−¥" + Math.abs(rounded).toFixed(2);
      return "¥0.00";
    }

    function applyStocktakeFilters() {
      var query = stSearchInput ? stSearchInput.value.trim().toLowerCase() : "";
      var diffOnly = !!(stDiffOnly && stDiffOnly.checked);
      var visible = 0;

      stRows.forEach(function (row) {
        var haystack = row.dataset.search || "";
        var matchSearch = !query || haystack.indexOf(query) !== -1;
        var matchDiff = !diffOnly || row.dataset.hasDiff === "true";
        var show = matchSearch && matchDiff;
        row.hidden = !show;
        if (show) visible += 1;
      });

      if (stEmptyRow) stEmptyRow.hidden = visible > 0;
    }

    function recalculateStocktake() {
      var filledCount = 0;
      var surplusCount = 0;
      var deficitCount = 0;
      var totalImpact = 0;

      stRows.forEach(function (row) {
        if (row.dataset.disabled === "true") return;
        var input = row.querySelector("[data-stocktake-actual]");
        var diffCell = row.querySelector("[data-stocktake-diff]");
        var impactCell = row.querySelector("[data-stocktake-impact]");
        if (!input || !diffCell || !impactCell) return;

        var rawVal = input.value.trim();
        var bookVal = parseFloat(row.dataset.book || "0");
        var unitCost = parseFloat(row.dataset.cost || "0");
        var unit = row.dataset.unit || "";

        diffCell.classList.remove("stocktake-val-surplus", "stocktake-val-deficit", "text-muted");
        impactCell.classList.remove("stocktake-val-surplus", "stocktake-val-deficit", "text-muted");

        if (rawVal === "" || isNaN(parseFloat(rawVal))) {
          diffCell.textContent = "-";
          diffCell.classList.add("text-muted");
          impactCell.textContent = "-";
          impactCell.classList.add("text-muted");
          row.dataset.hasDiff = "false";
          return;
        }

        var actualVal = parseFloat(rawVal);
        if (actualVal < 0) {
          diffCell.textContent = "无效";
          diffCell.classList.add("stocktake-val-deficit");
          impactCell.textContent = "-";
          impactCell.classList.add("text-muted");
          row.dataset.hasDiff = "false";
          return;
        }

        filledCount += 1;
        var diff = Math.round((actualVal - bookVal) * 1000) / 1000;
        var impact = diff * unitCost;
        totalImpact += impact;

        if (diff > 0) {
          surplusCount += 1;
          row.dataset.hasDiff = "true";
          diffCell.textContent = "+" + formatQty(diff) + " " + unit;
          diffCell.classList.add("stocktake-val-surplus");
          impactCell.textContent = formatSignedCost(impact);
          impactCell.classList.add("stocktake-val-surplus");
        } else if (diff < 0) {
          deficitCount += 1;
          row.dataset.hasDiff = "true";
          diffCell.textContent = "−" + formatQty(Math.abs(diff)) + " " + unit;
          diffCell.classList.add("stocktake-val-deficit");
          impactCell.textContent = formatSignedCost(impact);
          impactCell.classList.add("stocktake-val-deficit");
        } else {
          row.dataset.hasDiff = "false";
          diffCell.textContent = "0 " + unit;
          diffCell.classList.add("text-muted");
          impactCell.textContent = "¥0.00";
          impactCell.classList.add("text-muted");
        }
      });

      if (stStatFilled) {
        stStatFilled.textContent = "已填 " + filledCount + " 项";
      }
      if (stStatVariance) {
        stStatVariance.classList.remove(
          "stocktake-pill-neutral",
          "stocktake-pill-surplus",
          "stocktake-pill-deficit"
        );
        stStatVariance.classList.add(variancePillClass(surplusCount, deficitCount));
        stStatVariance.textContent =
          "盘盈 " + surplusCount + " 项 / 盘亏 " + deficitCount + " 项";
      }
      if (stStatCost) {
        stStatCost.classList.remove(
          "stocktake-pill-neutral",
          "stocktake-pill-surplus",
          "stocktake-pill-deficit"
        );
        var roundedTotal = Math.round(totalImpact * 100) / 100;
        if (roundedTotal > 0.0001) {
          stStatCost.textContent = "估算成本净影响 +¥" + roundedTotal.toFixed(2);
          stStatCost.classList.add("stocktake-pill-surplus");
        } else if (roundedTotal < -0.0001) {
          stStatCost.textContent = "估算成本净影响 −¥" + Math.abs(roundedTotal).toFixed(2);
          stStatCost.classList.add("stocktake-pill-deficit");
        } else {
          stStatCost.textContent = "估算成本净影响 ¥0.00";
          stStatCost.classList.add("stocktake-pill-neutral");
        }
      }

      applyStocktakeFilters();
    }

    stRows.forEach(function (row) {
      if (row.dataset.disabled === "true") return;
      var input = row.querySelector("[data-stocktake-actual]");
      var remarkInput = row.querySelector("[data-stocktake-remark]");
      if (input) {
        input.addEventListener("input", function () {
          hideStAlert();
          recalculateStocktake();
        });
      }
      if (remarkInput) {
        remarkInput.addEventListener("input", hideStAlert);
      }
    });

    if (stDefaultRemark) {
      stDefaultRemark.addEventListener("input", hideStAlert);
    }
    if (stSearchInput) {
      stSearchInput.addEventListener("input", applyStocktakeFilters);
      stSearchInput.addEventListener("search", applyStocktakeFilters);
    }
    if (stDiffOnly) {
      stDiffOnly.addEventListener("change", applyStocktakeFilters);
    }

    var stResetBtn = stocktakeForm.querySelector("[data-stocktake-reset]");
    if (stResetBtn) {
      stResetBtn.addEventListener("click", function () {
        if (stSearchInput) stSearchInput.value = "";
        if (stDiffOnly) stDiffOnly.checked = false;
        applyStocktakeFilters();
        if (stSearchInput) stSearchInput.focus();
      });
    }

    if (stClearBtn) {
      stClearBtn.addEventListener("click", function () {
        stRows.forEach(function (row) {
          if (row.dataset.disabled === "true") return;
          var input = row.querySelector("[data-stocktake-actual]");
          var remarkInput = row.querySelector("[data-stocktake-remark]");
          if (input) input.value = "";
          if (remarkInput) remarkInput.value = "";
        });
        hideStAlert();
        recalculateStocktake();
      });
    }

    if (stReviewBtn) {
      stReviewBtn.addEventListener("click", function () {
        hideStAlert();
        var defaultRemarkVal = stDefaultRemark ? stDefaultRemark.value.trim() : "";
        var varianceItems = [];
        var surplusCount = 0;
        var deficitCount = 0;
        var totalImpact = 0;

        for (var idx = 0; idx < stRows.length; idx += 1) {
          var row = stRows[idx];
          if (row.dataset.disabled === "true") continue;
          var input = row.querySelector("[data-stocktake-actual]");
          if (!input) continue;
          var rawVal = input.value.trim();
          if (rawVal === "") continue;

          var name = row.dataset.name || "";
          var code = row.dataset.code || "";
          var unit = row.dataset.unit || "";
          var actualVal = parseFloat(rawVal);

          if (isNaN(actualVal) || actualVal < 0) {
            showStAlert("原料「" + name + "（" + code + "）」的实盘数量不能小于 0。");
            return;
          }
          if (hasMoreThanThreeDecimals(rawVal)) {
            showStAlert("原料「" + name + "（" + code + "）」的实盘数量最多保留 3 位小数。");
            return;
          }

          var bookVal = parseFloat(row.dataset.book || "0");
          var unitCost = parseFloat(row.dataset.cost || "0");
          var diff = Math.round((actualVal - bookVal) * 1000) / 1000;
          if (diff === 0) continue;

          var remarkInput = row.querySelector("[data-stocktake-remark]");
          var rowRemarkVal = remarkInput ? remarkInput.value.trim() : "";
          var mergedRemark = mergeStocktakeRemark(defaultRemarkVal, rowRemarkVal);
          if (!mergedRemark) {
            showStAlert(
              "请填写统一盘点说明，或为有差异的原料「" + name + "」填写行级备注。"
            );
            if (stDefaultRemark) stDefaultRemark.focus();
            return;
          }
          if (mergedRemark.length > 200) {
            showStAlert("原料「" + name + "」的盘点原因（含前缀）不能超过 200 个字符。");
            return;
          }

          var impact = diff * unitCost;
          totalImpact += impact;
          if (diff > 0) surplusCount += 1;
          else deficitCount += 1;

          varianceItems.push({
            code: code,
            name: name,
            unit: unit,
            bookVal: bookVal,
            actualVal: actualVal,
            diff: diff,
            ledgerType: diff > 0 ? "PURCHASE_IN" : "LOSS",
            impact: impact,
            remark: mergedRemark
          });
        }

        if (varianceItems.length === 0) {
          showStAlert("暂无差异项需要提交，请先录入与账面结存不同的实盘数量。");
          return;
        }

        if (!stModalEl || !stModalBody || !window.bootstrap || !window.bootstrap.Modal) {
          stocktakeForm.submit();
          return;
        }

        if (stModalSummary) {
          stModalSummary.textContent = "";
          var s1 = document.createElement("span");
          s1.className = "stocktake-pill stocktake-pill-neutral tabular-nums";
          s1.textContent = "共 " + varianceItems.length + " 项差异";
          var s2 = document.createElement("span");
          s2.className =
            "stocktake-pill tabular-nums " +
            variancePillClass(surplusCount, deficitCount);
          s2.textContent = "盘盈 " + surplusCount + " 项 / 盘亏 " + deficitCount + " 项";
          var s3 = document.createElement("span");
          var roundedNet = Math.round(totalImpact * 100) / 100;
          s3.className =
            "stocktake-pill tabular-nums fw-medium " +
            (roundedNet > 0.0001
              ? "stocktake-pill-surplus"
              : roundedNet < -0.0001
              ? "stocktake-pill-deficit"
              : "stocktake-pill-neutral");
          s3.textContent = "估算成本净影响 " + formatSignedCost(roundedNet);
          stModalSummary.appendChild(s1);
          stModalSummary.appendChild(s2);
          stModalSummary.appendChild(s3);
        }

        stModalBody.textContent = "";
        varianceItems.forEach(function (item) {
          var tr = document.createElement("tr");

          var tdName = document.createElement("td");
          tdName.className = "text-nowrap";
          var nameSpan = document.createElement("span");
          nameSpan.className = "fw-medium";
          nameSpan.textContent = item.name + " ";
          var codeEl = document.createElement("code");
          codeEl.className = "small";
          codeEl.textContent = item.code;
          tdName.appendChild(nameSpan);
          tdName.appendChild(codeEl);
          tr.appendChild(tdName);

          var tdBook = document.createElement("td");
          tdBook.className = "text-end tabular-nums text-nowrap";
          tdBook.textContent = formatQty(item.bookVal) + " " + item.unit;
          tr.appendChild(tdBook);

          var tdActual = document.createElement("td");
          tdActual.className = "text-end tabular-nums text-nowrap";
          tdActual.textContent = formatQty(item.actualVal) + " " + item.unit;
          tr.appendChild(tdActual);

          var tdDiff = document.createElement("td");
          tdDiff.className =
            "text-end tabular-nums fw-medium text-nowrap " +
            (item.diff > 0 ? "stocktake-val-surplus" : "stocktake-val-deficit");
          tdDiff.textContent =
            (item.diff > 0
              ? "+" + formatQty(item.diff)
              : "−" + formatQty(Math.abs(item.diff))) +
            " " +
            item.unit;
          tr.appendChild(tdDiff);

          var tdDir = document.createElement("td");
          tdDir.className = "text-nowrap";
          var badge = document.createElement("span");
          badge.className =
            "badge " +
            (item.ledgerType === "PURCHASE_IN"
              ? "ledger-badge-purchase_in"
              : "ledger-badge-loss");
          badge.textContent = ST_LEDGER_LABELS[item.ledgerType] || item.ledgerType;
          tdDir.appendChild(badge);
          tr.appendChild(tdDir);

          var tdImpact = document.createElement("td");
          tdImpact.className =
            "text-end tabular-nums fw-medium text-nowrap " +
            (item.diff > 0 ? "stocktake-val-surplus" : "stocktake-val-deficit");
          tdImpact.textContent = formatSignedCost(item.impact);
          tr.appendChild(tdImpact);

          var tdRemark = document.createElement("td");
          tdRemark.className = "text-muted";
          tdRemark.textContent = item.remark;
          tr.appendChild(tdRemark);

          stModalBody.appendChild(tr);
        });

        window.bootstrap.Modal.getOrCreateInstance(stModalEl).show();
      });
    }

    if (stConfirmBtn) {
      stConfirmBtn.addEventListener("click", function () {
        if (stocktakeForm.dataset.submitting === "1") return;
        stocktakeForm.dataset.submitting = "1";
        stConfirmBtn.disabled = true;
        stConfirmBtn.textContent = "正在提交盘点…";
        stocktakeForm.submit();
      });
      window.addEventListener("pageshow", function () {
        delete stocktakeForm.dataset.submitting;
        stConfirmBtn.disabled = false;
        stConfirmBtn.textContent = "确认提交盘点";
      });
    }

    recalculateStocktake();
  }
})();
