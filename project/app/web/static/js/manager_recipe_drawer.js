(function () {
  "use strict";

  var refEl = document.getElementById("manager-editor-ref");
  var archiveSection = document.getElementById("product-archive-section");
  var drawer = document.getElementById("recipe-drawer");
  var backdrop = document.getElementById("recipe-drawer-backdrop");
  if (!refEl || !archiveSection || !drawer) return;

  var EDITOR_REF;
  try {
    EDITOR_REF = JSON.parse(refEl.textContent || "{}");
  } catch (_err) {
    EDITOR_REF = {};
  }

  var csrfToken = archiveSection.getAttribute("data-csrf-token") || "";
  var saveNewUrl = archiveSection.getAttribute("data-save-new-url") || "/manager/product/save";

  var cups = EDITOR_REF.cups || [];
  var sugars = EDITOR_REF.sugars || [];
  var ingredients = EDITOR_REF.ingredients || [];
  var ingredientMap = {};
  ingredients.forEach(function (ing) {
    ingredientMap[String(ing.ingredient_id)] = ing;
  });

  var els = {
    search: document.getElementById("product-archive-search"),
    archiveSearchEmpty: document.getElementById("product-archive-search-empty"),
    btnOpenNew: document.getElementById("btn-open-new-product"),
    btnClose: document.getElementById("btn-close-drawer"),
    title: document.getElementById("drawer-title"),
    code: document.getElementById("drawer-product-code"),
    name: document.getElementById("drawer-product-name"),
    category: document.getElementById("drawer-category-id"),
    basePrice: document.getElementById("drawer-base-price"),
    statusText: document.getElementById("drawer-status-text"),
    statusBadge: document.getElementById("drawer-status-badge"),
    statusBadgeLabel: document.getElementById("drawer-status-badge-label"),
    scaleWrap: document.getElementById("scale-helper-wrap"),
    scaleFactor: document.getElementById("scale-factor-input"),
    btnScaleSync: document.getElementById("btn-scale-sync"),
    btnScaleSyncLabel: document.getElementById("btn-scale-sync-label"),
    cupChips: document.getElementById("drawer-cup-chips"),
    cupTabs: document.getElementById("drawer-cup-tabs"),
    tbody: document.getElementById("drawer-ingredient-tbody"),
    btnAddIng: document.getElementById("btn-add-ingredient"),
    btnToggleSugar: document.getElementById("btn-toggle-sugar"),
    sugarSummary: document.getElementById("sugar-summary-text"),
    sugarChevron: document.getElementById("sugar-chevron"),
    sugarPanel: document.getElementById("sugar-panel"),
    sugarIngSelect: document.getElementById("sugar-ingredient-select"),
    btnFillSugar: document.getElementById("btn-fill-standard-sugar"),
    btnClearSugar: document.getElementById("btn-clear-sugar"),
    sugarTierGrid: document.getElementById("sugar-tier-grid"),
    errorBanner: document.getElementById("drawer-error-banner"),
    errorText: document.getElementById("drawer-error-text"),
    readinessBanner: document.getElementById("drawer-readiness-banner"),
    readinessIcon: document.getElementById("drawer-readiness-icon"),
    readinessText: document.getElementById("drawer-readiness-text"),
    btnSaveDraft: document.getElementById("btn-save-draft"),
    btnSavePublish: document.getElementById("btn-save-publish")
  };

  var state = {
    mode: "create",
    productId: null,
    saveUrl: saveNewUrl,
    enabledCups: {},
    activeCupId: null,
    baseRows: {},
    sugarIngredient: {},
    sugarRows: {},
    sugarExtraRows: {},
    inactiveIngredientMap: {},
    sugarOpen: false,
    loading: false,
    saving: false,
    savingTarget: null,
    openRequestSeq: 0,
    fetchController: null
  };

  function stripZero(num) {
    var n = Number(num);
    if (!isFinite(n)) return "0";
    return String(parseFloat(n.toFixed(3)));
  }

  function formatStock(qty, unit) {
    var n = Number(qty) || 0;
    if (unit === "ml" && n >= 1000) return (n / 1000).toFixed(1).replace(/\.0$/, "") + "L";
    if (unit === "g" && n >= 1000) return (n / 1000).toFixed(1).replace(/\.0$/, "") + "kg";
    return stripZero(n) + (unit || "");
  }

  function resolveIngredient(ingId) {
    if (ingId === null || typeof ingId === "undefined" || ingId === "") return null;
    var key = String(ingId);
    if (ingredientMap[key]) {
      return {
        ingredient_id: ingredientMap[key].ingredient_id,
        ingredient_name: ingredientMap[key].ingredient_name,
        unit: ingredientMap[key].unit,
        qty_on_hand: ingredientMap[key].qty_on_hand,
        is_active: true
      };
    }
    if (state.inactiveIngredientMap[key]) {
      return state.inactiveIngredientMap[key];
    }
    return null;
  }

  function defaultSweetenerId() {
    for (var i = 0; i < ingredients.length; i++) {
      if (ingredients[i].ingredient_name.indexOf("果糖") >= 0) {
        return ingredients[i].ingredient_id;
      }
    }
    for (var j = 0; j < ingredients.length; j++) {
      if (ingredients[j].ingredient_name.indexOf("糖") >= 0) {
        return ingredients[j].ingredient_id;
      }
    }
    return ingredients.length ? ingredients[0].ingredient_id : null;
  }

  function ensureCupStore(cupId) {
    var k = String(cupId);
    if (!state.baseRows[k]) state.baseRows[k] = [];
    if (typeof state.sugarIngredient[k] === "undefined") {
      state.sugarIngredient[k] = defaultSweetenerId();
    }
    if (!state.sugarRows[k]) state.sugarRows[k] = {};
    if (!state.sugarExtraRows[k]) state.sugarExtraRows[k] = [];
  }

  function showError(msg) {
    els.errorText.textContent = msg || "保存失败，请检查输入内容";
    els.errorBanner.classList.remove("d-none");
  }

  function clearError() {
    els.errorText.textContent = "";
    els.errorBanner.classList.add("d-none");
  }

  function setButtonSaveState(btn, defaultLabel, isSavingThis) {
    if (!btn) return;
    if (typeof window.setButtonLoading === "function") {
      window.setButtonLoading(btn, isSavingThis, "保存中...");
      if (!isSavingThis && !btn.textContent.trim()) {
        btn.textContent = defaultLabel;
      }
      return;
    }
    btn.textContent = isSavingThis ? "保存中..." : defaultLabel;
  }

  function syncActionButtons() {
    var disabled = state.saving || state.loading || !state.saveUrl;
    setButtonSaveState(els.btnSaveDraft, "存为下架草稿", state.saving && state.savingTarget === "OFF_SALE");
    setButtonSaveState(els.btnSavePublish, "保存并上架", state.saving && state.savingTarget === "ON_SALE");
    els.btnSaveDraft.disabled = disabled;
    els.btnSavePublish.disabled = disabled;
  }

  function cancelPendingFetch() {
    state.openRequestSeq += 1;
    if (state.fetchController) {
      try {
        state.fetchController.abort();
      } catch (_err) {
        // ignore abort error
      }
      state.fetchController = null;
    }
    state.loading = false;
  }

  function setDrawerOpen(open) {
    if (open) {
      backdrop.classList.add("is-open");
      backdrop.setAttribute("aria-hidden", "false");
      drawer.classList.add("is-open");
      drawer.setAttribute("aria-hidden", "false");
    } else {
      backdrop.classList.remove("is-open");
      backdrop.setAttribute("aria-hidden", "true");
      drawer.classList.remove("is-open");
      drawer.setAttribute("aria-hidden", "true");
    }
  }

  function closeDrawer() {
    cancelPendingFetch();
    setDrawerOpen(false);
    syncActionButtons();
  }

  function updateStatusPreview(status) {
    if (status === "OFF_SALE") {
      els.statusText.textContent = "已下架";
      els.statusBadge.className = "manager-status-pill manager-status-pill--off";
      els.statusBadgeLabel.textContent = "下架草稿";
    } else if (status === "LOADING") {
      els.statusText.textContent = "加载中...";
      els.statusBadge.className = "manager-status-pill manager-status-pill--pending";
      els.statusBadgeLabel.textContent = "正在读取";
    } else {
      els.statusText.textContent = "在售";
      els.statusBadge.className = "manager-status-pill manager-status-pill--sale";
      els.statusBadgeLabel.textContent = "立即上架";
    }
  }

  function getEnabledCupList() {
    return cups.filter(function (c) {
      return !!state.enabledCups[String(c.spec_option_id)];
    });
  }

  function getScaleTargetCup() {
    if (cups.length < 2) return null;
    var activeIdx = -1;
    for (var i = 0; i < cups.length; i++) {
      if (Number(cups[i].spec_option_id) === Number(state.activeCupId)) {
        activeIdx = i;
        break;
      }
    }
    if (activeIdx < 0) return cups[1];
    return cups[(activeIdx + 1) % cups.length];
  }

  function countBaseRowsForCup(cupId) {
    var k = String(cupId);
    var count = 0;
    (state.baseRows[k] || []).forEach(function (r) {
      if (r.ingredient_id && parseFloat(r.qty) > 0) count += 1;
    });
    return count;
  }

  function countSugarRowsForCup(cupId) {
    var k = String(cupId);
    var count = 0;
    var sMap = state.sugarRows[k] || {};
    Object.keys(sMap).forEach(function (sid) {
      var entry = sMap[sid];
      var ingId = entry && entry.ingredient_id ? entry.ingredient_id : state.sugarIngredient[k];
      if (entry && ingId && parseFloat(entry.qty) > 0) count += 1;
    });
    (state.sugarExtraRows[k] || []).forEach(function (r) {
      if (r.ingredient_id && parseFloat(r.qty) > 0) count += 1;
    });
    return count;
  }

  function countValidRowsForCup(cupId) {
    return countBaseRowsForCup(cupId) + countSugarRowsForCup(cupId);
  }

  function collectRecipes() {
    var list = [];
    var seen = {};
    var hasDuplicate = false;
    var hasInactive = false;

    getEnabledCupList().forEach(function (cup) {
      var k = String(cup.spec_option_id);
      (state.baseRows[k] || []).forEach(function (r) {
        var q = parseFloat(r.qty);
        if (r.ingredient_id && q > 0) {
          var ing = resolveIngredient(r.ingredient_id);
          if (!ing || !ing.is_active) hasInactive = true;
          var key = k + "|null|" + String(r.ingredient_id);
          if (seen[key]) hasDuplicate = true;
          seen[key] = true;
          list.push({
            cup_spec_id: cup.spec_option_id,
            sugar_spec_id: null,
            ingredient_id: Number(r.ingredient_id),
            qty: stripZero(q)
          });
        }
      });

      var sMap = state.sugarRows[k] || {};
      sugars.forEach(function (sg) {
        var sid = String(sg.spec_option_id);
        var entry = sMap[sid];
        if (!entry) return;
        var q = parseFloat(entry.qty);
        var ingId = entry.ingredient_id || state.sugarIngredient[k];
        if (ingId && q > 0) {
          var ing = resolveIngredient(ingId);
          if (!ing || !ing.is_active) hasInactive = true;
          var key = k + "|" + sid + "|" + String(ingId);
          if (seen[key]) hasDuplicate = true;
          seen[key] = true;
          list.push({
            cup_spec_id: cup.spec_option_id,
            sugar_spec_id: sg.spec_option_id,
            ingredient_id: Number(ingId),
            qty: stripZero(q)
          });
        }
      });

      (state.sugarExtraRows[k] || []).forEach(function (r) {
        var q = parseFloat(r.qty);
        if (r.ingredient_id && r.sugar_spec_id && q > 0) {
          var ing = resolveIngredient(r.ingredient_id);
          if (!ing || !ing.is_active) hasInactive = true;
          var key = k + "|" + String(r.sugar_spec_id) + "|" + String(r.ingredient_id);
          if (seen[key]) hasDuplicate = true;
          seen[key] = true;
          list.push({
            cup_spec_id: cup.spec_option_id,
            sugar_spec_id: Number(r.sugar_spec_id),
            ingredient_id: Number(r.ingredient_id),
            qty: stripZero(q)
          });
        }
      });
    });

    return { list: list, hasDuplicate: hasDuplicate, hasInactive: hasInactive };
  }

  function updateReadiness() {
    if (state.loading) {
      els.readinessBanner.className = "readiness-banner is-warning";
      els.readinessIcon.className = "bi bi-hourglass-split";
      els.readinessText.textContent = "正在加载商品与配方数据，请稍候...";
      return;
    }

    var enabled = getEnabledCupList();
    var readyCups = 0;
    var emptyCups = [];
    var sugarOnlyCups = [];

    enabled.forEach(function (c) {
      var baseCnt = countBaseRowsForCup(c.spec_option_id);
      var sugarCnt = countSugarRowsForCup(c.spec_option_id);
      if (baseCnt > 0) {
        readyCups += 1;
      } else if (sugarCnt > 0) {
        sugarOnlyCups.push(c.spec_name);
      } else {
        emptyCups.push(c.spec_name);
      }
    });

    var collected = collectRecipes();

    if (collected.hasInactive) {
      els.readinessBanner.className = "readiness-banner is-warning";
      els.readinessIcon.className = "bi bi-exclamation-triangle";
      els.readinessText.textContent = "配方中包含已停用原料，请更换为在用原料或删除对应行后再保存";
      return;
    }

    if (collected.hasDuplicate) {
      els.readinessBanner.className = "readiness-banner is-warning";
      els.readinessIcon.className = "bi bi-exclamation-triangle";
      els.readinessText.textContent = "存在重复的原料行（同杯型与糖度），请合并或删除重复项";
      return;
    }

    if (sugarOnlyCups.length > 0) {
      els.readinessBanner.className = "readiness-banner is-warning";
      els.readinessIcon.className = "bi bi-exclamation-triangle";
      els.readinessText.textContent =
        "「" + sugarOnlyCups.join("、") + "」仅配置了糖度原料，缺少基础原料（无糖时无法下单），请补全基础原料";
      return;
    }

    if (readyCups > 0) {
      els.readinessBanner.className = "readiness-banner is-ready";
      els.readinessIcon.className = "bi bi-check-circle";
      var msg = "已配置 " + readyCups + " 个杯型（共 " + collected.list.length + " 项），保存后立即在顾客菜单与收银台可见";
      if (emptyCups.length > 0) {
        msg += "；" + emptyCups.join("、") + " 尚未添加原料";
      }
      els.readinessText.textContent = msg;
    } else {
      els.readinessBanner.className = "readiness-banner is-warning";
      els.readinessIcon.className = "bi bi-exclamation-triangle";
      els.readinessText.textContent = "尚未配置有效基础原料：请至少为 1 个杯型添加基础原料后上架，或点击「存为下架草稿」";
    }
  }

  function updateScaleSyncLabel() {
    var target = getScaleTargetCup();
    if (target) {
      els.scaleWrap.classList.remove("d-none");
      els.btnScaleSyncLabel.textContent = "同步至" + target.spec_name;
    } else {
      els.scaleWrap.classList.add("d-none");
    }
  }

  function renderCupChips() {
    var base = parseFloat(els.basePrice.value);
    if (!isFinite(base) || base < 0) base = 0;
    els.cupChips.textContent = "";
    cups.forEach(function (cup) {
      var checked = !!state.enabledCups[String(cup.spec_option_id)];
      var price = (base + (Number(cup.extra_price) || 0)).toFixed(2);
      var label = document.createElement("label");
      label.className = "cup-chip tabular-nums" + (checked ? " is-checked" : "");
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "form-check-input";
      cb.checked = checked;
      cb.disabled = state.loading;
      cb.setAttribute("data-cup-id", String(cup.spec_option_id));
      cb.addEventListener("change", function () {
        state.enabledCups[String(cup.spec_option_id)] = cb.checked;
        if (cb.checked) {
          ensureCupStore(cup.spec_option_id);
          state.activeCupId = cup.spec_option_id;
        } else {
          var remaining = getEnabledCupList();
          state.activeCupId = remaining.length ? remaining[0].spec_option_id : null;
        }
        renderAllCupSections();
      });
      var span = document.createElement("span");
      span.textContent = cup.spec_name + " ¥" + price;
      label.appendChild(cb);
      label.appendChild(span);
      els.cupChips.appendChild(label);
    });
    updateScaleSyncLabel();
  }

  function renderCupTabs() {
    var enabled = getEnabledCupList();
    els.cupTabs.textContent = "";
    if (state.loading) {
      els.cupTabs.setAttribute("aria-busy", "true");
      var srStatus = document.createElement("span");
      srStatus.className = "visually-hidden";
      srStatus.setAttribute("role", "status");
      srStatus.setAttribute("aria-live", "polite");
      srStatus.textContent = "正在加载杯型配方...";
      els.cupTabs.appendChild(srStatus);

      var placeholderCount = Math.max(2, Math.min(cups.length || 2, 3));
      for (var i = 0; i < placeholderCount; i++) {
        var pill = document.createElement("span");
        pill.className = "cup-seg-skeleton";
        pill.setAttribute("aria-hidden", "true");
        var bar = document.createElement("span");
        bar.className = "skeleton-bar";
        pill.appendChild(bar);
        els.cupTabs.appendChild(pill);
      }
      return;
    }
    els.cupTabs.setAttribute("aria-busy", "false");
    if (!enabled.length) {
      var hint = document.createElement("div");
      hint.className = "cup-tabs-hint";
      hint.setAttribute("role", "status");
      var hintIcon = document.createElement("i");
      hintIcon.className = "bi bi-cup-straw";
      hintIcon.setAttribute("aria-hidden", "true");
      var hintText = document.createElement("span");
      hintText.textContent = "请至少勾选 1 个可售杯型";
      hint.appendChild(hintIcon);
      hint.appendChild(hintText);
      els.cupTabs.appendChild(hint);
      return;
    }
    if (!state.activeCupId || !state.enabledCups[String(state.activeCupId)]) {
      state.activeCupId = enabled[0].spec_option_id;
    }
    enabled.forEach(function (cup) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("role", "tab");
      var active = Number(state.activeCupId) === Number(cup.spec_option_id);
      btn.className = "cup-seg-btn" + (active ? " is-active" : "");
      btn.setAttribute("aria-selected", active ? "true" : "false");
      btn.setAttribute("data-cup-tab", String(cup.spec_option_id));
      var cnt = countValidRowsForCup(cup.spec_option_id);
      btn.appendChild(document.createTextNode(cup.spec_name + "配方"));
      var cntSpan = document.createElement("span");
      cntSpan.className = "cup-seg-count";
      cntSpan.textContent = "(" + cnt + ")";
      btn.appendChild(cntSpan);
      btn.addEventListener("click", function () {
        state.activeCupId = cup.spec_option_id;
        updateScaleSyncLabel();
        renderCupTabs();
        renderIngredientsTable();
        renderSugarSection();
      });
      els.cupTabs.appendChild(btn);
    });
  }

  function buildCompactEmptyState(options) {
    var opts = typeof options === "string" ? { title: options } : options || {};
    var box = document.createElement("div");
    box.className = "empty-state empty-state--compact";
    box.setAttribute("role", "status");

    var iconWrap = document.createElement("div");
    iconWrap.className = "empty-state-icon";
    iconWrap.setAttribute("aria-hidden", "true");
    var iconEl = document.createElement("i");
    iconEl.className = "bi " + (opts.icon || "bi-inbox");
    iconWrap.appendChild(iconEl);
    box.appendChild(iconWrap);

    if (opts.title) {
      var titleEl = document.createElement("div");
      titleEl.className = "empty-state-title";
      titleEl.textContent = opts.title;
      box.appendChild(titleEl);
    }

    if (opts.subtitle) {
      var subEl = document.createElement("p");
      subEl.className = "empty-state-subtitle";
      subEl.textContent = opts.subtitle;
      box.appendChild(subEl);
    }

    if (opts.actionLabel && typeof opts.onAction === "function") {
      var actions = document.createElement("div");
      actions.className = "empty-state-actions";
      var actionBtn = document.createElement("button");
      actionBtn.type = "button";
      actionBtn.className = "btn btn-sm btn-outline-primary empty-state-action";
      actionBtn.textContent = opts.actionLabel;
      actionBtn.addEventListener("click", opts.onAction);
      actions.appendChild(actionBtn);
      box.appendChild(actions);
    }

    return box;
  }

  function appendMessageRow(options) {
    var tr = document.createElement("tr");
    var td = document.createElement("td");
    td.colSpan = 5;
    td.appendChild(buildCompactEmptyState(options));
    tr.appendChild(td);
    els.tbody.appendChild(tr);
  }

  function buildIngredientSelect(selectedId) {
    var sel = document.createElement("select");
    sel.className = "form-select form-select-sm recipe-ing-select";
    sel.setAttribute("aria-label", "选择原料");
    var optBlank = document.createElement("option");
    optBlank.value = "";
    optBlank.textContent = "请选择原料...";
    sel.appendChild(optBlank);

    var foundInActive = false;
    ingredients.forEach(function (ing) {
      var opt = document.createElement("option");
      opt.value = String(ing.ingredient_id);
      opt.textContent = ing.ingredient_name;
      if (String(selectedId) === String(ing.ingredient_id)) {
        opt.selected = true;
        foundInActive = true;
      }
      sel.appendChild(opt);
    });

    if (selectedId && !foundInActive) {
      var inactiveInfo = state.inactiveIngredientMap[String(selectedId)];
      var optInactive = document.createElement("option");
      optInactive.value = String(selectedId);
      optInactive.selected = true;
      optInactive.setAttribute("data-inactive", "1");
      optInactive.textContent =
        "[已停用] " + (inactiveInfo ? inactiveInfo.ingredient_name : "原料 #" + selectedId);
      sel.appendChild(optInactive);
    }

    return sel;
  }

  function appendSkeletonRows(count) {
    var srRow = document.createElement("tr");
    srRow.className = "visually-hidden";
    var srTd = document.createElement("td");
    srTd.colSpan = 5;
    srTd.setAttribute("role", "status");
    srTd.setAttribute("aria-live", "polite");
    srTd.textContent = "正在加载商品与配方...";
    srRow.appendChild(srTd);
    els.tbody.appendChild(srRow);

    var widths = ["82%", "70%", "60%", "75%", "60%"];
    for (var i = 0; i < count; i++) {
      var tr = document.createElement("tr");
      tr.className = "skeleton-row";
      tr.setAttribute("aria-hidden", "true");
      widths.forEach(function (w, colIdx) {
        var td = document.createElement("td");
        if (colIdx === 1 || colIdx === 3) td.className = "text-end";
        var bar = document.createElement("span");
        bar.className = "skeleton-bar";
        bar.style.width = w;
        td.appendChild(bar);
        tr.appendChild(td);
      });
      els.tbody.appendChild(tr);
    }
  }

  function renderIngredientsTable() {
    els.tbody.textContent = "";
    if (state.loading) {
      els.tbody.setAttribute("aria-busy", "true");
      appendSkeletonRows(3);
      els.btnAddIng.disabled = true;
      return;
    }
    els.tbody.setAttribute("aria-busy", "false");
    if (!state.activeCupId) {
      appendMessageRow({
        icon: "bi-cup-straw",
        title: "请先勾选可售杯型",
        subtitle: "在上方勾选至少 1 个杯型后，即可配置对应的基础原料用量。"
      });
      els.btnAddIng.disabled = true;
      return;
    }
    els.btnAddIng.disabled = false;
    var k = String(state.activeCupId);
    ensureCupStore(state.activeCupId);
    var rows = state.baseRows[k];

    if (!rows.length) {
      appendMessageRow({
        icon: "bi-basket2",
        title: "尚未添加基础原料",
        subtitle: "添加茶底、奶基底或小料用量，保存后即可用于成本核算与自动扣料。",
        actionLabel: "添加原料",
        onAction: function () {
          if (els.btnAddIng && !els.btnAddIng.disabled) {
            els.btnAddIng.click();
          }
        }
      });
      return;
    }

    rows.forEach(function (row, idx) {
      var tr = document.createElement("tr");

      var tdIng = document.createElement("td");
      var sel = buildIngredientSelect(row.ingredient_id);
      tdIng.appendChild(sel);

      var tdQty = document.createElement("td");
      tdQty.className = "text-end";
      var qtyInput = document.createElement("input");
      qtyInput.type = "number";
      qtyInput.min = "0.001";
      qtyInput.step = "any";
      qtyInput.className = "form-control form-control-sm recipe-qty-input tabular-nums";
      qtyInput.value = row.qty !== undefined && row.qty !== null ? String(row.qty) : "";
      qtyInput.placeholder = "0";
      qtyInput.setAttribute("aria-label", "原料用量");
      tdQty.appendChild(qtyInput);

      var curIng = resolveIngredient(row.ingredient_id);
      var tdUnit = document.createElement("td");
      tdUnit.className = "text-muted";
      tdUnit.textContent = curIng && curIng.unit ? curIng.unit : "-";

      var tdStock = document.createElement("td");
      if (curIng && !curIng.is_active) {
        tdStock.className = "text-end text-danger small";
        tdStock.textContent = "已停用";
      } else {
        tdStock.className = "text-end text-muted tabular-nums";
        tdStock.textContent = curIng ? formatStock(curIng.qty_on_hand, curIng.unit) : "-";
      }

      var tdDel = document.createElement("td");
      tdDel.className = "text-center";
      var delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "recipe-del-btn";
      delBtn.setAttribute("aria-label", "删除该原料");
      var trashIcon = document.createElement("i");
      trashIcon.className = "bi bi-trash3";
      delBtn.appendChild(trashIcon);
      delBtn.addEventListener("click", function () {
        rows.splice(idx, 1);
        renderCupTabs();
        renderIngredientsTable();
        updateReadiness();
      });
      tdDel.appendChild(delBtn);

      sel.addEventListener("change", function () {
        row.ingredient_id = sel.value ? Number(sel.value) : null;
        var picked = resolveIngredient(row.ingredient_id);
        tdUnit.textContent = picked && picked.unit ? picked.unit : "-";
        if (picked && !picked.is_active) {
          tdStock.className = "text-end text-danger small";
          tdStock.textContent = "已停用";
        } else {
          tdStock.className = "text-end text-muted tabular-nums";
          tdStock.textContent = picked ? formatStock(picked.qty_on_hand, picked.unit) : "-";
        }
        renderCupTabs();
        updateReadiness();
      });

      qtyInput.addEventListener("input", function () {
        row.qty = qtyInput.value;
        renderCupTabs();
        updateReadiness();
      });

      tr.appendChild(tdIng);
      tr.appendChild(tdQty);
      tr.appendChild(tdUnit);
      tr.appendChild(tdStock);
      tr.appendChild(tdDel);
      els.tbody.appendChild(tr);
    });
  }

  function populateSugarIngredientSelect(selectedId) {
    els.sugarIngSelect.textContent = "";
    var foundInActive = false;
    ingredients.forEach(function (ing) {
      var opt = document.createElement("option");
      opt.value = String(ing.ingredient_id);
      opt.textContent = ing.ingredient_name + " (" + ing.unit + ")";
      if (String(selectedId) === String(ing.ingredient_id)) {
        opt.selected = true;
        foundInActive = true;
      }
      els.sugarIngSelect.appendChild(opt);
    });
    if (selectedId && !foundInActive) {
      var inactiveInfo = state.inactiveIngredientMap[String(selectedId)];
      var optInactive = document.createElement("option");
      optInactive.value = String(selectedId);
      optInactive.selected = true;
      optInactive.textContent =
        "[已停用] " + (inactiveInfo ? inactiveInfo.ingredient_name : "原料 #" + selectedId);
      els.sugarIngSelect.appendChild(optInactive);
    }
  }

  function updateSugarSummaryText(k) {
    var defaultIng = resolveIngredient(state.sugarIngredient[k]);
    var sMap = state.sugarRows[k] || {};
    var parts = [];
    sugars.forEach(function (sg) {
      var entry = sMap[String(sg.spec_option_id)];
      if (!entry) return;
      var q = parseFloat(entry.qty);
      if (q > 0) {
        var tierIng = resolveIngredient(entry.ingredient_id || state.sugarIngredient[k]);
        var tierUnit = tierIng && tierIng.unit ? tierIng.unit : "ml";
        var prefix =
          tierIng && defaultIng && Number(tierIng.ingredient_id) !== Number(defaultIng.ingredient_id)
            ? sg.spec_name + "(" + tierIng.ingredient_name + ") "
            : sg.spec_name + " ";
        parts.push(prefix + stripZero(q) + tierUnit);
      }
    });
    var extraCount = (state.sugarExtraRows[k] || []).filter(function (r) {
      return r.ingredient_id && parseFloat(r.qty) > 0;
    }).length;
    if (extraCount > 0) {
      parts.push("另含 " + extraCount + " 项附加糖度原料");
    }
    if (parts.length) {
      els.sugarSummary.textContent =
        "糖度" + (defaultIng ? defaultIng.ingredient_name : "甜味") + "梯度：" + parts.join(" / ");
    } else {
      els.sugarSummary.textContent = "糖度果糖梯度：未配置（可选，点击展开配置）";
    }
  }

  function renderSugarSection() {
    if (state.loading) {
      els.sugarSummary.setAttribute("aria-busy", "true");
      els.sugarSummary.textContent = "";
      var wrap = document.createElement("span");
      wrap.className = "sugar-summary-skeleton";
      var prefix = document.createElement("span");
      prefix.textContent = "糖度果糖梯度：";
      var bar = document.createElement("span");
      bar.className = "skeleton-bar";
      bar.setAttribute("aria-hidden", "true");
      var sr = document.createElement("span");
      sr.className = "visually-hidden";
      sr.setAttribute("role", "status");
      sr.setAttribute("aria-live", "polite");
      sr.textContent = "正在加载糖度梯度...";
      wrap.appendChild(prefix);
      wrap.appendChild(bar);
      wrap.appendChild(sr);
      els.sugarSummary.appendChild(wrap);
      els.sugarTierGrid.textContent = "";
      return;
    }
    els.sugarSummary.setAttribute("aria-busy", "false");
    if (!state.activeCupId) {
      els.sugarSummary.textContent = "";
      var hintIcon = document.createElement("i");
      hintIcon.className = "bi bi-droplet-half me-1 text-primary";
      hintIcon.setAttribute("aria-hidden", "true");
      var hintSpan = document.createElement("span");
      hintSpan.textContent = "糖度果糖梯度：请先选择杯型";
      els.sugarSummary.appendChild(hintIcon);
      els.sugarSummary.appendChild(hintSpan);

      els.sugarTierGrid.textContent = "";
      els.sugarTierGrid.appendChild(
        buildCompactEmptyState({
          icon: "bi-droplet-half",
          title: "请先选择可售杯型",
          subtitle: "勾选杯型后即可配置各糖度档位的果糖用量。"
        })
      );
      return;
    }
    var k = String(state.activeCupId);
    ensureCupStore(state.activeCupId);
    var sIngId = state.sugarIngredient[k];
    populateSugarIngredientSelect(sIngId);
    updateSugarSummaryText(k);

    var sMap = state.sugarRows[k];
    els.sugarTierGrid.textContent = "";
    sugars.forEach(function (sg) {
      var sid = String(sg.spec_option_id);
      var entry = sMap[sid] || null;
      var tierIngId = entry && entry.ingredient_id ? entry.ingredient_id : sIngId;
      var tierIng = resolveIngredient(tierIngId);
      var unit = tierIng && tierIng.unit ? tierIng.unit : "ml";
      var isCustomIng =
        entry &&
        entry.ingredient_id &&
        Number(entry.ingredient_id) !== Number(sIngId);

      var row = document.createElement("div");
      row.className = "sugar-tier-row";
      var lbl = document.createElement("span");
      lbl.className = tierIng && !tierIng.is_active ? "text-danger" : "text-muted";
      lbl.textContent = isCustomIng && tierIng
        ? sg.spec_name + " · " + tierIng.ingredient_name
        : sg.spec_name;

      var wrap = document.createElement("div");
      wrap.className = "d-inline-flex align-items-center gap-1";
      var inp = document.createElement("input");
      inp.type = "number";
      inp.min = "0";
      inp.step = "any";
      inp.className = "form-control form-control-sm recipe-qty-input tabular-nums";
      inp.style.width = "4rem";
      inp.placeholder = "0";
      inp.value = entry && entry.qty ? String(entry.qty) : "";
      inp.setAttribute("aria-label", sg.spec_name + "用量");
      inp.addEventListener("input", function () {
        var val = inp.value;
        if (!val || parseFloat(val) <= 0) {
          delete sMap[sid];
        } else {
          sMap[sid] = {
            ingredient_id: entry && entry.ingredient_id ? entry.ingredient_id : state.sugarIngredient[k],
            qty: val
          };
          entry = sMap[sid];
        }
        renderCupTabs();
        updateReadiness();
        updateSugarSummaryText(k);
      });
      var uSpan = document.createElement("span");
      uSpan.className = "small text-muted";
      uSpan.textContent = unit;
      wrap.appendChild(inp);
      wrap.appendChild(uSpan);
      row.appendChild(lbl);
      row.appendChild(wrap);
      els.sugarTierGrid.appendChild(row);
    });
  }

  function renderAllCupSections() {
    renderCupChips();
    renderCupTabs();
    renderIngredientsTable();
    renderSugarSection();
    updateReadiness();
  }

  function resetState() {
    state.enabledCups = {};
    state.activeCupId = null;
    state.baseRows = {};
    state.sugarIngredient = {};
    state.sugarRows = {};
    state.sugarExtraRows = {};
    state.inactiveIngredientMap = {};
    state.sugarOpen = false;
    els.sugarPanel.classList.add("d-none");
    els.sugarChevron.classList.remove("is-open");
    els.btnToggleSugar.setAttribute("aria-expanded", "false");
    clearError();
  }

  function openCreateDrawer() {
    cancelPendingFetch();
    resetState();
    state.mode = "create";
    state.productId = null;
    state.saveUrl = saveNewUrl;
    els.title.textContent = "新建商品与配方";
    els.code.value = "";
    els.code.readOnly = false;
    els.name.value = "";
    if (els.category.options.length) els.category.selectedIndex = 0;
    els.basePrice.value = "10.00";
    updateStatusPreview("ON_SALE");

    cups.forEach(function (c, idx) {
      if (idx < 2) {
        state.enabledCups[String(c.spec_option_id)] = true;
        ensureCupStore(c.spec_option_id);
      }
    });
    state.activeCupId = cups.length ? cups[0].spec_option_id : null;
    renderAllCupSections();
    syncActionButtons();
    setDrawerOpen(true);
    els.code.focus();
  }

  function openEditDrawer(productId, recipeUrl, saveUrl) {
    cancelPendingFetch();
    resetState();

    var reqSeq = state.openRequestSeq;
    var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    state.fetchController = controller;
    state.mode = "edit";
    state.productId = productId;
    state.saveUrl = null;
    state.loading = true;

    // 立即清空旧字段、锁定编码并禁用保存按钮，防止竞态覆盖或残留新建草稿
    els.title.textContent = "编辑商品与配方";
    els.code.value = "";
    els.code.readOnly = true;
    els.name.value = "";
    els.basePrice.value = "";
    updateStatusPreview("LOADING");
    renderAllCupSections();
    syncActionButtons();
    setDrawerOpen(true);

    var fetchOpts = { headers: { Accept: "application/json" } };
    if (controller) fetchOpts.signal = controller.signal;

    fetch(recipeUrl, fetchOpts)
      .then(function (resp) {
        return resp.json().then(function (data) {
          if (!resp.ok) throw new Error((data && data.message) || "读取商品配方失败");
          return data;
        });
      })
      .then(function (data) {
        if (reqSeq !== state.openRequestSeq || (controller && controller.signal.aborted)) {
          return;
        }
        state.loading = false;
        state.fetchController = null;
        state.saveUrl = saveUrl;

        var p = data.product || {};
        els.code.value = p.product_code || "";
        els.code.readOnly = true;
        els.name.value = p.product_name || "";
        if (p.category_id) els.category.value = String(p.category_id);
        els.basePrice.value = p.base_price || "0.00";
        updateStatusPreview(p.product_status || "ON_SALE");

        var recipes = data.recipes || [];
        var seenCups = {};
        var firstSugarIngByCup = {};

        recipes.forEach(function (r) {
          var ingKey = String(r.ingredient_id);
          if (!ingredientMap[ingKey]) {
            state.inactiveIngredientMap[ingKey] = {
              ingredient_id: Number(r.ingredient_id),
              ingredient_name: r.ingredient_name || "原料 #" + r.ingredient_id,
              unit: r.unit || "",
              qty_on_hand: 0,
              is_active: false
            };
          }

          var ck = String(r.cup_spec_id);
          seenCups[ck] = true;
          state.enabledCups[ck] = true;
          ensureCupStore(r.cup_spec_id);

          if (r.sugar_spec_id === null || typeof r.sugar_spec_id === "undefined") {
            state.baseRows[ck].push({
              ingredient_id: Number(r.ingredient_id),
              qty: stripZero(r.qty)
            });
          } else {
            var sid = String(r.sugar_spec_id);
            if (!firstSugarIngByCup[ck]) {
              firstSugarIngByCup[ck] = Number(r.ingredient_id);
              state.sugarIngredient[ck] = Number(r.ingredient_id);
            }
            if (!state.sugarRows[ck][sid]) {
              state.sugarRows[ck][sid] = {
                ingredient_id: Number(r.ingredient_id),
                qty: stripZero(r.qty)
              };
            } else {
              state.sugarExtraRows[ck].push({
                sugar_spec_id: Number(r.sugar_spec_id),
                ingredient_id: Number(r.ingredient_id),
                qty: stripZero(r.qty)
              });
            }
          }
        });

        if (!Object.keys(seenCups).length && cups.length) {
          cups.slice(0, 2).forEach(function (c) {
            state.enabledCups[String(c.spec_option_id)] = true;
            ensureCupStore(c.spec_option_id);
          });
        }
        var enabled = getEnabledCupList();
        state.activeCupId = enabled.length ? enabled[0].spec_option_id : null;
        renderAllCupSections();
        syncActionButtons();
      })
      .catch(function (err) {
        if (reqSeq !== state.openRequestSeq || (err && err.name === "AbortError")) {
          return;
        }
        state.loading = false;
        state.fetchController = null;
        state.saveUrl = null;
        els.code.readOnly = true;
        renderAllCupSections();
        syncActionButtons();
        showError((err && err.message) || "无法加载商品信息");
      });
  }

  function submitDrawer(targetStatus) {
    if (state.saving || state.loading || !state.saveUrl) return;
    clearError();

    var collected = collectRecipes();
    if (collected.hasDuplicate) {
      showError("同一杯型与糖度下存在重复原料，请合并或删除重复行后再保存");
      return;
    }
    if (collected.hasInactive) {
      showError("配方中包含已停用的原料，请更换为在用原料或删除对应行后再保存");
      return;
    }

    var payload = {
      product_code: els.code.value.trim(),
      product_name: els.name.value.trim(),
      category_id: els.category.value,
      base_price: els.basePrice.value,
      product_status: targetStatus,
      recipes: collected.list
    };

    state.saving = true;
    state.savingTarget = targetStatus;
    syncActionButtons();

    fetch(state.saveUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        "X-CSRF-Token": csrfToken
      },
      body: JSON.stringify(payload)
    })
      .then(function (resp) {
        return resp.json().then(function (data) {
          return { ok: resp.ok, data: data };
        });
      })
      .then(function (res) {
        if (!res.ok) {
          showError((res.data && res.data.message) || "保存失败，请检查输入");
          return;
        }
        window.location.reload();
      })
      .catch(function () {
        showError("网络请求失败，请稍后重试");
      })
      .finally(function () {
        state.saving = false;
        state.savingTarget = null;
        syncActionButtons();
      });
  }

  populateSugarIngredientSelect(defaultSweetenerId());

  function applyArchiveSearch() {
    if (!els.search) return;
    var q = els.search.value.trim().toLowerCase();
    var rows = document.querySelectorAll("tr[data-product-row]");
    var visibleCount = 0;
    rows.forEach(function (tr) {
      var text = tr.getAttribute("data-search-text") || "";
      var match = !q || text.indexOf(q) >= 0;
      tr.style.display = match ? "" : "none";
      if (match) visibleCount += 1;
    });
    if (els.archiveSearchEmpty) {
      els.archiveSearchEmpty.hidden = !(q && rows.length > 0 && visibleCount === 0);
    }
  }

  if (els.search) {
    els.search.addEventListener("input", applyArchiveSearch);
    els.search.addEventListener("search", applyArchiveSearch);
  }

  document.querySelectorAll("[data-archive-search-clear]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (!els.search) return;
      els.search.value = "";
      applyArchiveSearch();
      els.search.focus();
    });
  });

  document.querySelectorAll("[data-open-new-product]").forEach(function (btn) {
    btn.addEventListener("click", openCreateDrawer);
  });

  els.btnOpenNew.addEventListener("click", openCreateDrawer);
  els.btnClose.addEventListener("click", closeDrawer);
  backdrop.addEventListener("click", closeDrawer);
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && drawer.classList.contains("is-open")) {
      if (
        document.body.classList.contains("has-global-confirm-modal") ||
        document.querySelector(".modal.show")
      ) {
        return;
      }
      closeDrawer();
    }
  });

  document.querySelectorAll(".js-open-edit-drawer").forEach(function (btn) {
    btn.addEventListener("click", function () {
      openEditDrawer(
        Number(btn.getAttribute("data-product-id")),
        btn.getAttribute("data-recipe-url"),
        btn.getAttribute("data-save-url")
      );
    });
  });

  els.basePrice.addEventListener("input", renderCupChips);

  els.btnAddIng.addEventListener("click", function () {
    if (state.loading || !state.activeCupId) return;
    var k = String(state.activeCupId);
    ensureCupStore(state.activeCupId);
    state.baseRows[k].push({ ingredient_id: null, qty: "" });
    renderIngredientsTable();
    updateReadiness();
  });

  els.btnToggleSugar.addEventListener("click", function () {
    state.sugarOpen = !state.sugarOpen;
    els.sugarPanel.classList.toggle("d-none", !state.sugarOpen);
    els.sugarChevron.classList.toggle("is-open", state.sugarOpen);
    els.btnToggleSugar.setAttribute("aria-expanded", state.sugarOpen ? "true" : "false");
  });

  els.sugarIngSelect.addEventListener("change", function () {
    if (!state.activeCupId) return;
    var k = String(state.activeCupId);
    var prevIng = state.sugarIngredient[k];
    var nextIng = els.sugarIngSelect.value ? Number(els.sugarIngSelect.value) : null;
    state.sugarIngredient[k] = nextIng;
    var sMap = state.sugarRows[k] || {};
    Object.keys(sMap).forEach(function (sid) {
      if (!sMap[sid].ingredient_id || Number(sMap[sid].ingredient_id) === Number(prevIng)) {
        sMap[sid].ingredient_id = nextIng;
      }
    });
    renderSugarSection();
    updateReadiness();
  });

  els.btnFillSugar.addEventListener("click", function () {
    if (state.loading || !state.activeCupId) return;
    var activeCupAtClick = state.activeCupId;
    var k = String(activeCupAtClick);
    ensureCupStore(activeCupAtClick);

    function applyStandardSugar() {
      var defaults = { S30: 15, S50: 25, S70: 35, FULL: 45 };
      var activeCup = cups.find(function (c) {
        return Number(c.spec_option_id) === Number(activeCupAtClick);
      });
      var isBaseCup = !activeCup || (cups.length > 0 && Number(activeCup.spec_option_id) === Number(cups[0].spec_option_id));
      var factor = isBaseCup ? 1 : (parseFloat(els.scaleFactor.value) || 1.4);
      var defaultIng = state.sugarIngredient[k] || defaultSweetenerId();
      state.sugarIngredient[k] = defaultIng;
      state.sugarRows[k] = {};
      state.sugarExtraRows[k] = [];

      sugars.forEach(function (sg) {
        if (defaults[sg.spec_code]) {
          state.sugarRows[k][String(sg.spec_option_id)] = {
            ingredient_id: defaultIng,
            qty: stripZero(Math.round(defaults[sg.spec_code] * factor * 10) / 10)
          };
        }
      });
      renderCupTabs();
      renderSugarSection();
      updateReadiness();
    }

    if (countSugarRowsForCup(activeCupAtClick) > 0) {
      if (typeof window.showConfirmModal !== "function") return;
      window
        .showConfirmModal({
          title: "覆盖糖度梯度",
          message: "当前杯型已有糖度梯度配置，确定用标准梯度覆盖吗？",
          confirmText: "确认覆盖",
          cancelText: "取消",
          tone: "warning",
          triggerEl: els.btnFillSugar
        })
        .then(function (confirmed) {
          if (!confirmed || state.loading || Number(state.activeCupId) !== Number(activeCupAtClick)) {
            return;
          }
          applyStandardSugar();
        });
      return;
    }

    applyStandardSugar();
  });

  els.btnClearSugar.addEventListener("click", function () {
    if (state.loading || !state.activeCupId) return;
    var k = String(state.activeCupId);
    state.sugarRows[k] = {};
    state.sugarExtraRows[k] = [];
    renderCupTabs();
    renderSugarSection();
    updateReadiness();
  });

  els.btnScaleSync.addEventListener("click", function () {
    if (state.loading || cups.length < 2 || !state.activeCupId) return;
    var factor = parseFloat(els.scaleFactor.value);
    if (!isFinite(factor) || factor <= 0) {
      showError("缩放倍率必须大于 0");
      return;
    }
    var dstCup = getScaleTargetCup();
    if (!dstCup) return;
    var activeCupAtClick = state.activeCupId;
    var srcKey = String(activeCupAtClick);
    var dstKey = String(dstCup.spec_option_id);
    ensureCupStore(activeCupAtClick);
    ensureCupStore(dstCup.spec_option_id);

    function applyScaleSync() {
      clearError();
      state.enabledCups[dstKey] = true;

      state.baseRows[dstKey] = (state.baseRows[srcKey] || []).map(function (r) {
        var ing = resolveIngredient(r.ingredient_id);
        var q = parseFloat(r.qty);
        var scaled = "";
        if (isFinite(q) && q > 0) {
          scaled = ing && ing.unit === "个"
            ? stripZero(q)
            : stripZero(Math.round(q * factor * 10) / 10);
        }
        return { ingredient_id: r.ingredient_id, qty: scaled };
      });

      state.sugarIngredient[dstKey] = state.sugarIngredient[srcKey];
      state.sugarRows[dstKey] = {};
      var srcSugar = state.sugarRows[srcKey] || {};
      Object.keys(srcSugar).forEach(function (sid) {
        var entry = srcSugar[sid];
        var sq = entry ? parseFloat(entry.qty) : 0;
        if (isFinite(sq) && sq > 0) {
          state.sugarRows[dstKey][sid] = {
            ingredient_id: entry.ingredient_id,
            qty: stripZero(Math.round(sq * factor * 10) / 10)
          };
        }
      });
      state.sugarExtraRows[dstKey] = (state.sugarExtraRows[srcKey] || []).map(function (r) {
        var sq = parseFloat(r.qty);
        return {
          sugar_spec_id: r.sugar_spec_id,
          ingredient_id: r.ingredient_id,
          qty: isFinite(sq) && sq > 0 ? stripZero(Math.round(sq * factor * 10) / 10) : ""
        };
      });

      state.activeCupId = dstCup.spec_option_id;
      renderAllCupSections();
    }

    if (countValidRowsForCup(dstCup.spec_option_id) > 0) {
      if (typeof window.showConfirmModal !== "function") return;
      window
        .showConfirmModal({
          title: "覆盖目标杯型配方",
          message: "「" + dstCup.spec_name + "」已有配方数据，确定按 " + factor + "x 覆盖同步吗？",
          confirmText: "确认覆盖同步",
          cancelText: "取消",
          tone: "warning",
          triggerEl: els.btnScaleSync
        })
        .then(function (confirmed) {
          if (!confirmed || state.loading || Number(state.activeCupId) !== Number(activeCupAtClick)) {
            return;
          }
          applyScaleSync();
        });
      return;
    }

    applyScaleSync();
  });

  els.btnSaveDraft.addEventListener("click", function () {
    submitDrawer("OFF_SALE");
  });

  els.btnSavePublish.addEventListener("click", function () {
    submitDrawer("ON_SALE");
  });
})();
