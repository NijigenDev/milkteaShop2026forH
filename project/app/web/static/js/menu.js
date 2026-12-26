/* 点单页交互（渐进增强：禁用 JS 时静态表单照常可提交）
 *
 * 架构：
 *   1. 客户端内存购物车（cart 数组）：每行独立保存 productId / cupSpecId /
 *      sugarSpecId / iceSpecId / qty / toppingIds，支持同款饮品多种定制规格。
 *   2. 共享规格配置对话框（#drinkConfigurator）：新增默认 1 杯、实时显示单价与小计、
 *      支持 1–20 杯；编辑时回填对应购物车行，互不干扰。
 *   3. 表单同步：禁用静态兜底对话框里的控件，并在表单内写入与 _parse_items 完全一致的
 *      平行列表隐藏域（product_id / cup_spec_id / sugar_spec_id / ice_spec_id /
 *      qty / topping_id_N），保证删除或修改行后加料下标始终对齐。
 */
(function () {
  "use strict";

  var searchInput = document.querySelector("[data-menu-search]");
  var tabs = Array.prototype.slice.call(document.querySelectorAll("[data-menu-tab]"));
  var groups = Array.prototype.slice.call(document.querySelectorAll("[data-menu-group]"));
  var searchEmpty = document.querySelector("[data-menu-empty]");
  var searchClearBtn = document.querySelector("[data-menu-search-clear]");

  function setActiveTab(groupId) {
    tabs.forEach(function (tab) {
      tab.classList.toggle("is-active", tab.getAttribute("data-menu-tab") === groupId);
    });
  }

  function applySearch() {
    var q = searchInput ? searchInput.value.trim().toLowerCase() : "";
    var visibleTotal = 0;
    var firstVisibleGroup = null;

    groups.forEach(function (group) {
      var items = Array.prototype.slice.call(group.querySelectorAll("[data-menu-item]"));
      var groupVisible = 0;
      items.forEach(function (item) {
        var text = (item.getAttribute("data-search-text") || item.textContent || "").toLowerCase();
        var match = !q || text.indexOf(q) !== -1;
        item.hidden = !match;
        if (match) groupVisible += 1;
      });
      group.hidden = groupVisible === 0;
      visibleTotal += groupVisible;
      if (groupVisible > 0 && !firstVisibleGroup) {
        firstVisibleGroup = group.getAttribute("data-menu-group");
      }
    });

    if (searchEmpty) {
      searchEmpty.hidden = visibleTotal > 0 || !q;
    }
    if (firstVisibleGroup) {
      var activeTab = document.querySelector("[data-menu-tab].is-active");
      var activeId = activeTab ? activeTab.getAttribute("data-menu-tab") : "";
      var activeGroup = activeId ? document.querySelector('[data-menu-group="' + activeId + '"]') : null;
      if (!activeGroup || activeGroup.hidden) {
        setActiveTab(firstVisibleGroup);
      }
    }
  }

  if (searchInput) {
    searchInput.addEventListener("input", applySearch);
    searchInput.addEventListener("search", applySearch);
    searchInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter") e.preventDefault();
    });
  }

  if (searchClearBtn && searchInput) {
    searchClearBtn.addEventListener("click", function () {
      searchInput.value = "";
      applySearch();
      searchInput.focus();
    });
  }

  tabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      var targetId = tab.getAttribute("data-menu-tab");
      if (searchInput && searchInput.value.trim()) {
        var targetGroup = document.querySelector('[data-menu-group="' + targetId + '"]');
        if (targetGroup && targetGroup.hidden) {
          searchInput.value = "";
          applySearch();
        }
      }
      setActiveTab(targetId);
    });
  });

  if (groups.length && tabs.length && "IntersectionObserver" in window) {
    var navEl = document.querySelector(".navbar");
    var navCollapseEl = document.getElementById("mainNavbar");
    var toolbarEl = document.querySelector("[data-menu-toolbar]");
    var observer = null;
    var lastTopOffset = 0;

    function computeStickyOffset() {
      var navExpanded = navCollapseEl && navCollapseEl.classList.contains("show");
      var navH = (!navExpanded && navEl) ? Math.ceil(navEl.getBoundingClientRect().height) : 64;
      var barH = toolbarEl ? Math.ceil(toolbarEl.getBoundingClientRect().height) : 64;
      return { navH: navH, total: navH + barH + 12 };
    }

    function setupGroupObserver() {
      var metrics = computeStickyOffset();
      var topOffset = metrics.total;
      if (!navCollapseEl || !navCollapseEl.classList.contains("show")) {
        document.documentElement.style.setProperty("--navbar-height", metrics.navH + "px");
      }
      document.documentElement.style.setProperty("--sticky-menu-offset", topOffset + "px");
      if (observer && Math.abs(topOffset - lastTopOffset) <= 4) return;
      if (observer) observer.disconnect();
      lastTopOffset = topOffset;
      observer = new IntersectionObserver(
        function (entries) {
          entries.forEach(function (entry) {
            if (entry.isIntersecting && !entry.target.hidden) {
              setActiveTab(entry.target.getAttribute("data-menu-group"));
            }
          });
        },
        { rootMargin: "-" + topOffset + "px 0px -60% 0px", threshold: 0 }
      );
      groups.forEach(function (g) { observer.observe(g); });
    }

    setupGroupObserver();
    var resizeTimer = null;
    function scheduleObserverUpdate() {
      window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(setupGroupObserver, 120);
    }
    window.addEventListener("resize", scheduleObserverUpdate);
    if ("ResizeObserver" in window) {
      var ro = new ResizeObserver(scheduleObserverUpdate);
      if (navEl) ro.observe(navEl);
      if (toolbarEl) ro.observe(toolbarEl);
    }
    if (navCollapseEl) {
      navCollapseEl.addEventListener("hidden.bs.collapse", scheduleObserverUpdate);
    }
  }


  var MAX_LINES = 20;
  var MAX_QTY_PER_LINE = 20;

  var fallbackModals = Array.prototype.slice.call(document.querySelectorAll("[data-drink-modal]"));
  var configModal = document.querySelector("[data-drink-configurator]");
  var cards = Array.prototype.slice.call(document.querySelectorAll(".drink-card[data-product-id]"));
  var bar = document.querySelector("[data-cart-bar]");
  var countEl = document.querySelector("[data-cart-count]");
  var totalEl = document.querySelector("[data-cart-total]");
  var sheetCountEl = document.querySelector("[data-cart-sheet-count]");
  var sheetTotalEl = document.querySelector("[data-cart-sheet-total]");
  var submitBtns = Array.prototype.slice.call(document.querySelectorAll("[data-cart-submit]"));
  var pageSubmitBtns = Array.prototype.slice.call(document.querySelectorAll("[data-page-submit]"));
  var allOrderSubmitBtns = submitBtns.concat(pageSubmitBtns);
  var isSubmittingOrder = false;
  var hasRenderedCart = false;
  var listEl = document.querySelector("[data-cart-list]");
  var emptyEl = document.querySelector("[data-cart-empty]");
  var clearBtn = document.querySelector("[data-cart-clear]");
  var cartFeedbackEl = document.querySelector("[data-cart-feedback]");
  var hiddenContainer = document.querySelector("[data-cart-hidden-inputs]");
  var barCouponEl = document.querySelector("[data-cart-bar-coupon]");
  var barTotalLabelEl = document.querySelector("[data-cart-total-label]");
  var barSubtotalEl = document.querySelector("[data-cart-bar-subtotal]");
  var couponCard = document.querySelector("[data-coupon-card]");
  var couponPicker = document.querySelector("[data-coupon-picker]");
  var couponSelect = document.getElementById("coupon_id");
  var couponSection = document.querySelector("[data-cart-coupon-section]");
  var couponSlot = document.querySelector("[data-cart-coupon-slot]");
  var couponStatusEl = document.querySelector("[data-cart-coupon-status]");
  var couponStatusTextEl = document.querySelector("[data-cart-coupon-status-text]");
  var couponClearBtn = document.querySelector("[data-cart-coupon-clear]");
  var summaryEl = document.querySelector("[data-cart-summary]");
  var subtotalEl = document.querySelector("[data-cart-subtotal]");
  var discountRowEl = document.querySelector("[data-cart-discount-row]");
  var discountEl = document.querySelector("[data-cart-discount]");
  var payableLabelEl = document.querySelector("[data-cart-payable-label]");
  var payableEl = document.querySelector("[data-cart-payable]");
  var lastState = { cups: 0, couponIneligible: false };
  var draftKey = "milktea_cart_draft:" + window.location.pathname;
  var restoringDraft = false;

  if (!fallbackModals.length || !configModal) return;

  var orderForm = (hiddenContainer && hiddenContainer.closest("form")) ||
    (bar && bar.closest("form")) ||
    document.querySelector("form");

  var configTitle = configModal.querySelector("[data-config-title]");
  var configSub = configModal.querySelector("[data-config-sub]");
  var configFeedback = configModal.querySelector("[data-config-feedback]");
  var configCupGroup = configModal.querySelector("[data-config-cup-group]");
  var configSugarGroup = configModal.querySelector("[data-config-sugar-group]");
  var configIceGroup = configModal.querySelector("[data-config-ice-group]");
  var configQtyMinus = configModal.querySelector("[data-config-qty-minus]");
  var configQtyValue = configModal.querySelector("[data-config-qty-value]");
  var configQtyPlus = configModal.querySelector("[data-config-qty-plus]");
  var configSubtotal = configModal.querySelector("[data-config-subtotal]");
  var configSaveBtn = configModal.querySelector("[data-config-save]");
  var configToppings = Array.prototype.slice.call(configModal.querySelectorAll("[data-config-topping]"));

  var configState = {
    cupSpecId: 0,
    sugarSpecId: 0,
    iceSpecId: 0,
    qty: 1
  };

  var catalog = Object.create(null);
  var sugarNameById = Object.create(null);
  var iceNameById = Object.create(null);
  var toppingById = Object.create(null);

  if (configSugarGroup) {
    Array.prototype.slice.call(configSugarGroup.querySelectorAll("[data-config-sugar-option]")).forEach(function (btn) {
      sugarNameById[parseInt(btn.getAttribute("data-value"), 10)] = btn.textContent.trim();
    });
  }
  if (configIceGroup) {
    Array.prototype.slice.call(configIceGroup.querySelectorAll("[data-config-ice-option]")).forEach(function (btn) {
      iceNameById[parseInt(btn.getAttribute("data-value"), 10)] = btn.textContent.trim();
    });
  }
  configToppings.forEach(function (box) {
    var tid = parseInt(box.value, 10);
    toppingById[tid] = {
      id: tid,
      name: (box.dataset.toppingName || "").trim(),
      price: parseFloat(box.dataset.price || "0"),
      soldOut: Boolean(box.disabled)
    };
  });

  fallbackModals.forEach(function (modal) {
    var pidInput = modal.querySelector('input[name="product_id"]');
    if (!pidInput) return;
    var productId = parseInt(pidInput.value, 10);
    var titleEl = modal.querySelector(".modal-title");
    var subEl = modal.querySelector(".modal-sub");
    var cupSel = modal.querySelector("[data-cup]");
    var cups = [];
    var cupById = Object.create(null);

    if (cupSel) {
      Array.prototype.slice.call(cupSel.options).forEach(function (opt) {
        var cid = parseInt(opt.value, 10);
        var cup = {
          id: cid,
          name: (opt.dataset.cupName || opt.textContent.split("·")[0]).trim(),
          label: opt.textContent.trim(),
          price: parseFloat(opt.dataset.price || "0"),
          soldOut: Boolean(opt.disabled)
        };
        cups.push(cup);
        cupById[cid] = cup;
      });
    }

    catalog[productId] = {
      id: productId,
      name: titleEl ? titleEl.textContent.trim() : "",
      sub: subEl ? subEl.textContent.trim() : "",
      cups: cups,
      cupById: cupById
    };
  });

  var cart = [];
  var nextLineId = 0;
  var activeProductId = null;
  var editingLineId = null;
  var cartNotice = "";

  function money(n) {
    return "¥" + n.toFixed(2);
  }

  function sortIds(ids) {
    return ids.slice().sort(function (a, b) { return a - b; });
  }

  function variantKey(productId, cupSpecId, sugarSpecId, iceSpecId, toppingIds) {
    return [
      productId,
      cupSpecId,
      sugarSpecId,
      iceSpecId,
      sortIds(toppingIds).join(",")
    ].join("|");
  }

  function lineKey(line) {
    return variantKey(
      line.productId,
      line.cupSpecId,
      line.sugarSpecId,
      line.iceSpecId,
      line.toppingIds
    );
  }

  function lineUnitPrice(line) {
    var product = catalog[line.productId];
    var cup = product && product.cupById[line.cupSpecId];
    var sum = cup ? cup.price : 0;
    line.toppingIds.forEach(function (tid) {
      if (toppingById[tid]) sum += toppingById[tid].price;
    });
    return sum;
  }

  function disableFallbackInputs() {
    fallbackModals.forEach(function (modal) {
      modal.querySelectorAll("input, select, textarea").forEach(function (el) {
        el.disabled = true;
      });
    });
  }

  function appendHidden(container, name, value) {
    var input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = String(value);
    container.appendChild(input);
  }

  function syncHiddenInputs() {
    disableFallbackInputs();
    if (!hiddenContainer) return;
    hiddenContainer.innerHTML = "";
    cart.forEach(function (line, idx) {
      appendHidden(hiddenContainer, "product_id", line.productId);
      appendHidden(hiddenContainer, "cup_spec_id", line.cupSpecId);
      appendHidden(hiddenContainer, "sugar_spec_id", line.sugarSpecId);
      appendHidden(hiddenContainer, "ice_spec_id", line.iceSpecId);
      appendHidden(hiddenContainer, "qty", line.qty);
      line.toppingIds.forEach(function (tid) {
        appendHidden(hiddenContainer, "topping_id_" + idx, tid);
      });
    });
  }

  function showConfigFeedback(msg) {
    if (!configFeedback) return;
    if (msg) {
      configFeedback.textContent = msg;
      configFeedback.hidden = false;
    } else {
      configFeedback.textContent = "";
      configFeedback.hidden = true;
    }
  }

  function renderCartFeedback() {
    if (!cartFeedbackEl) return;
    var msg = cartNotice;
    if (!msg && cart.length >= MAX_LINES) {
      msg = "当前已达单笔订单 " + MAX_LINES + " 行上限，可修改已有项或直接提交订单。";
    }
    if (msg) {
      cartFeedbackEl.textContent = msg;
      cartFeedbackEl.hidden = false;
    } else {
      cartFeedbackEl.textContent = "";
      cartFeedbackEl.hidden = true;
    }
  }

  function selectPillInGroup(groupEl, attrName, value) {
    if (!groupEl) return 0;
    var pills = Array.prototype.slice.call(groupEl.querySelectorAll("[" + attrName + "]"));
    var target = value !== undefined && value !== null ? String(value) : "";
    var matched = null;
    pills.forEach(function (btn) {
      var isMatch = !btn.disabled && btn.getAttribute("data-value") === target;
      if (isMatch) matched = btn;
    });
    if (!matched) {
      matched = pills.filter(function (btn) { return !btn.disabled; })[0] || pills[0] || null;
    }
    pills.forEach(function (btn) {
      var active = btn === matched;
      btn.classList.toggle("is-selected", active);
      btn.setAttribute("aria-checked", active ? "true" : "false");
    });
    return matched ? parseInt(matched.getAttribute("data-value"), 10) : 0;
  }

  function setConfigQty(nextQty) {
    var clamped = Math.max(1, Math.min(MAX_QTY_PER_LINE, parseInt(nextQty, 10) || 1));
    configState.qty = clamped;
    if (configQtyValue) configQtyValue.textContent = String(clamped);
    if (configQtyMinus) configQtyMinus.disabled = clamped <= 1;
    if (configQtyPlus) configQtyPlus.disabled = clamped >= MAX_QTY_PER_LINE;
  }

  function readConfigState() {
    var qtyVal = Math.max(1, Math.min(MAX_QTY_PER_LINE, configState.qty || 1));

    var toppingIds = [];
    configToppings.forEach(function (box) {
      if (box.checked && !box.disabled) toppingIds.push(parseInt(box.value, 10));
    });
    toppingIds = sortIds(toppingIds);

    return {
      productId: activeProductId,
      cupSpecId: configState.cupSpecId,
      sugarSpecId: configState.sugarSpecId,
      iceSpecId: configState.iceSpecId,
      qty: qtyVal,
      toppingIds: toppingIds
    };
  }

  function refreshConfigSubtotal() {
    if (!configSubtotal || activeProductId === null) return;
    var draft = readConfigState();
    var unit = lineUnitPrice(draft);
    var sub = unit * draft.qty;
    configSubtotal.textContent = "";
    var labelSpan = document.createElement("span");
    labelSpan.className = "drink-subtotal-label";
    labelSpan.textContent = draft.qty > 1
      ? ("单价 " + money(unit) + " · 小计")
      : "小计";
    configSubtotal.appendChild(labelSpan);
    configSubtotal.appendChild(document.createTextNode(money(sub)));
  }

  function openConfigurator(productId, lineToEdit) {
    var product = catalog[productId];
    if (!product) return;

    activeProductId = productId;
    editingLineId = lineToEdit ? lineToEdit.id : null;

    if (configTitle) configTitle.textContent = product.name;
    if (configSub) configSub.textContent = product.sub;

    if (configCupGroup) {
      configCupGroup.textContent = "";
      product.cups.forEach(function (cup) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "option-pill tabular-nums";
        btn.setAttribute("role", "radio");
        btn.setAttribute("aria-checked", "false");
        btn.setAttribute("data-config-cup-option", "");
        btn.setAttribute("data-value", String(cup.id));
        btn.disabled = cup.soldOut;
        btn.textContent = cup.name + " " + money(cup.price) + (cup.soldOut ? "（售罄）" : "");
        configCupGroup.appendChild(btn);
      });
    }

    if (lineToEdit) {
      configState.cupSpecId = selectPillInGroup(configCupGroup, "data-config-cup-option", lineToEdit.cupSpecId);
      configState.sugarSpecId = selectPillInGroup(configSugarGroup, "data-config-sugar-option", lineToEdit.sugarSpecId);
      configState.iceSpecId = selectPillInGroup(configIceGroup, "data-config-ice-option", lineToEdit.iceSpecId);
      setConfigQty(lineToEdit.qty);
      var picked = Object.create(null);
      lineToEdit.toppingIds.forEach(function (tid) { picked[tid] = true; });
      configToppings.forEach(function (box) {
        box.checked = !box.disabled && Boolean(picked[parseInt(box.value, 10)]);
      });
      if (configSaveBtn) configSaveBtn.textContent = "保存修改";
    } else {
      var defaultCup = product.cups.filter(function (c) { return !c.soldOut; })[0] || product.cups[0];
      configState.cupSpecId = selectPillInGroup(
        configCupGroup,
        "data-config-cup-option",
        defaultCup ? defaultCup.id : null
      );
      configState.sugarSpecId = selectPillInGroup(configSugarGroup, "data-config-sugar-option", null);
      configState.iceSpecId = selectPillInGroup(configIceGroup, "data-config-ice-option", null);
      setConfigQty(1);
      configToppings.forEach(function (box) { box.checked = false; });
      if (configSaveBtn) configSaveBtn.textContent = "加入订单";
    }

    showConfigFeedback("");
    refreshConfigSubtotal();

    if (window.bootstrap && window.bootstrap.Modal) {
      window.bootstrap.Modal.getOrCreateInstance(configModal).show();
    }
  }

  function refreshCards() {
    var cupsByProduct = Object.create(null);
    cart.forEach(function (line) {
      cupsByProduct[line.productId] = (cupsByProduct[line.productId] || 0) + line.qty;
    });

    cards.forEach(function (card) {
      var pid = parseInt(card.dataset.productId, 10);
      var picked = card.querySelector("[data-picked]");
      if (!picked) return;
      var n = cupsByProduct[pid] || 0;
      if (n > 0) {
        picked.textContent = "已选 " + n + " 杯";
        picked.hidden = false;
        card.classList.add("is-picked");
      } else {
        picked.hidden = true;
        card.classList.remove("is-picked");
      }
    });
  }

  function buildCartRow(line) {
    var product = catalog[line.productId];
    var label = product ? product.name : "";
    var cup = product && product.cupById[line.cupSpecId];
    var cupName = cup ? cup.name : "";
    var sugarName = sugarNameById[line.sugarSpecId] || "";
    var iceName = iceNameById[line.iceSpecId] || "";
    var toppingNames = line.toppingIds
      .map(function (tid) { return toppingById[tid] ? toppingById[tid].name : ""; })
      .filter(Boolean);

    var row = document.createElement("div");
    row.className = "cart-line";
    row.dataset.lineId = String(line.id);

    var main = document.createElement("div");
    main.className = "cart-line-main";

    var name = document.createElement("span");
    name.className = "cart-line-name";
    name.textContent = label;

    var parts = [];
    if (cupName) parts.push(cupName);
    if (sugarName) parts.push(sugarName);
    if (iceName) parts.push(iceName);
    parts.push(line.qty + " 杯");
    if (toppingNames.length) parts.push("加料：" + toppingNames.join("、"));

    var sub = document.createElement("span");
    sub.className = "cart-line-sub";
    sub.textContent = parts.join(" · ");

    main.appendChild(name);
    main.appendChild(sub);

    var right = document.createElement("div");
    right.className = "cart-line-right";

    var price = document.createElement("span");
    price.className = "cart-line-price";
    price.textContent = money(lineUnitPrice(line) * line.qty);
    right.appendChild(price);

    var decBtn = document.createElement("button");
    decBtn.type = "button";
    decBtn.className = "btn btn-sm btn-outline-secondary";
    decBtn.textContent = "−";
    decBtn.setAttribute("aria-label", "减少 " + label + " 的数量");
    decBtn.addEventListener("click", function () {
      var idx = cart.indexOf(line);
      if (idx === -1) return;
      cartNotice = "";
      if (line.qty <= 1) {
        cart.splice(idx, 1);
      } else {
        line.qty -= 1;
      }
      renderCart();
    });
    right.appendChild(decBtn);

    var qtyBadge = document.createElement("span");
    qtyBadge.className = "cart-line-qty";
    qtyBadge.textContent = String(line.qty);
    qtyBadge.setAttribute("aria-label", "当前数量 " + line.qty + " 杯");
    right.appendChild(qtyBadge);

    var incBtn = document.createElement("button");
    incBtn.type = "button";
    incBtn.className = "btn btn-sm btn-outline-secondary";
    incBtn.textContent = "+";
    incBtn.setAttribute("aria-label", "增加 " + label + " 的数量");
    if (line.qty >= MAX_QTY_PER_LINE) {
      incBtn.disabled = true;
      incBtn.title = "单行最多 " + MAX_QTY_PER_LINE + " 杯";
    }
    incBtn.addEventListener("click", function () {
      if (line.qty >= MAX_QTY_PER_LINE) {
        cartNotice = "「" + label + "」已达单行上限 " + MAX_QTY_PER_LINE + " 杯。";
        renderCartFeedback();
        return;
      }
      line.qty += 1;
      cartNotice = line.qty >= MAX_QTY_PER_LINE
        ? "「" + label + "」已达单行上限 " + MAX_QTY_PER_LINE + " 杯。"
        : "";
      renderCart();
    });
    right.appendChild(incBtn);

    var editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-sm btn-outline-primary";
    editBtn.textContent = "改";
    editBtn.setAttribute("aria-label", "修改 " + label + " 的规格");
    editBtn.addEventListener("click", function () {
      var sheet = document.getElementById("cartSheet");
      if (sheet && window.bootstrap && window.bootstrap.Offcanvas) {
        var inst = window.bootstrap.Offcanvas.getInstance(sheet);
        if (inst) inst.hide();
      }
      openConfigurator(line.productId, line);
    });
    right.appendChild(editBtn);

    row.appendChild(main);
    row.appendChild(right);
    return row;
  }


  function toCents(val) {
    return Math.round((parseFloat(val) || 0) * 100);
  }

  function moneyCents(cents) {
    return "¥" + (cents / 100).toFixed(2);
  }

  function mountCouponPicker() {
    if (!couponSelect || !couponSlot || !couponSection) return;
    Array.prototype.slice.call(couponSelect.options).forEach(function (opt) {
      if (opt.value && !opt.dataset.baseLabel) {
        opt.dataset.baseLabel = opt.textContent.trim();
      }
    });
    couponSelect.style.maxWidth = "";
    couponSlot.appendChild(couponPicker || couponSelect);
    couponSection.hidden = false;
    if (couponCard) couponCard.hidden = true;
    if (discountRowEl) discountRowEl.hidden = false;
    if (barTotalLabelEl) barTotalLabelEl.hidden = false;

    couponSelect.addEventListener("change", renderCart);
    if (couponClearBtn) {
      couponClearBtn.addEventListener("click", function () {
        couponSelect.value = "";
        renderCart();
      });
    }
  }

  function evaluateCoupons(subtotalCents, cups) {
    var result = {
      selected: null,
      ineligible: false,
      shortfallCents: 0,
      discountCents: 0,
      minCents: 0
    };
    if (!couponSelect) return result;

    Array.prototype.slice.call(couponSelect.options).forEach(function (opt) {
      if (!opt.value) return;
      var base = opt.dataset.baseLabel || opt.textContent.trim();
      var minCents = toCents(opt.dataset.minAmount);
      var gapCents = Math.max(0, minCents - subtotalCents);
      opt.textContent = gapCents > 0
        ? base + "（差 " + moneyCents(gapCents) + " 可用）"
        : base + "（可用）";
    });

    var selOpt = couponSelect.options[couponSelect.selectedIndex];
    if (!selOpt || !selOpt.value) return result;

    var selMinCents = toCents(selOpt.dataset.minAmount);
    var selDiscountCents = toCents(selOpt.dataset.discount);
    var shortfallCents = Math.max(0, selMinCents - subtotalCents);

    result.selected = selOpt;
    result.minCents = selMinCents;
    result.shortfallCents = shortfallCents;
    if (shortfallCents > 0) {
      result.ineligible = true;
      result.discountCents = 0;
    } else {
      result.discountCents = cups > 0 ? Math.min(selDiscountCents, subtotalCents) : 0;
    }
    return result;
  }

  function triggerBadgePop(el) {
    if (!el) return;
    el.classList.remove("is-popping");
    void el.offsetWidth;
    el.classList.add("is-popping");
  }

  function renderCart() {
    syncHiddenInputs();

    var prevCups = lastState.cups;
    var cups = cart.reduce(function (s, line) { return s + line.qty; }, 0);
    var subtotalCents = cart.reduce(function (s, line) { return s + Math.round(lineUnitPrice(line) * line.qty * 100); }, 0);
    var couponState = evaluateCoupons(subtotalCents, cups);
    var payableCents = Math.max(0, subtotalCents - couponState.discountCents);
    var showBar = cups > 0 || Boolean(couponState.selected);

    lastState.cups = cups;
    lastState.couponIneligible = Boolean(couponState.selected && couponState.ineligible);

    refreshCards();

    if (countEl) countEl.textContent = cups + " 杯";
    if (totalEl) totalEl.textContent = moneyCents(payableCents);
    if (sheetCountEl) sheetCountEl.textContent = cups + " 杯";
    if (sheetTotalEl) sheetTotalEl.textContent = moneyCents(payableCents);
    if (hasRenderedCart && !restoringDraft && cups !== prevCups) {
      triggerBadgePop(countEl);
      triggerBadgePop(sheetCountEl);
    }
    hasRenderedCart = true;
    if (barSubtotalEl) {
      barSubtotalEl.hidden = couponState.discountCents === 0;
      barSubtotalEl.textContent = "原价 " + moneyCents(subtotalCents);
    }
    if (barCouponEl) {
      if (couponState.selected && couponState.ineligible) {
        barCouponEl.hidden = false;
        barCouponEl.className = "cart-bar-coupon is-ineligible tabular-nums";
        barCouponEl.textContent = "差 " + moneyCents(couponState.shortfallCents) + " 可用券";
      } else if (couponState.selected && cups > 0) {
        barCouponEl.hidden = false;
        barCouponEl.className = "cart-bar-coupon is-applied tabular-nums";
        barCouponEl.textContent = "券已省 " + moneyCents(couponState.discountCents);
      } else if (couponState.selected) {
        barCouponEl.hidden = false;
        barCouponEl.className = "cart-bar-coupon is-applied tabular-nums";
        barCouponEl.textContent = "已预选券";
      } else {
        barCouponEl.hidden = true;
      }
    }

    submitBtns.forEach(function (b) { b.disabled = cups === 0 || lastState.couponIneligible; });
    if (bar) bar.hidden = !showBar;
    document.body.classList.toggle("has-cart-bar", showBar);

    if (listEl) {
      listEl.innerHTML = "";
      cart.forEach(function (line) { listEl.appendChild(buildCartRow(line)); });
    }
    if (emptyEl) emptyEl.hidden = cart.length > 0;

    if (couponStatusEl && couponStatusTextEl) {
      if (couponState.selected && couponState.ineligible) {
        couponStatusEl.hidden = false;
        couponStatusEl.className = "cart-coupon-status is-ineligible";
        couponStatusTextEl.textContent =
          "还差 " + moneyCents(couponState.shortfallCents) +
          " 才达到该券门槛（满 " + moneyCents(couponState.minCents) + " 可用），请继续加购或取消用券";
        if (couponClearBtn) couponClearBtn.hidden = false;
      } else if (couponState.selected && cups > 0) {
        couponStatusEl.hidden = false;
        couponStatusEl.className = "cart-coupon-status is-applied";
        couponStatusTextEl.textContent =
          "已选「" + (couponState.selected.dataset.name || "优惠券") +
          "」，预计抵扣 " + moneyCents(couponState.discountCents);
        if (couponClearBtn) couponClearBtn.hidden = true;
      } else if (couponState.selected) {
        couponStatusEl.hidden = false;
        couponStatusEl.className = "cart-coupon-status is-applied";
        couponStatusTextEl.textContent =
          "已选「" + (couponState.selected.dataset.name || "优惠券") + "」，加入饮品后即可抵扣";
        if (couponClearBtn) couponClearBtn.hidden = false;
      } else {
        couponStatusEl.hidden = true;
      }
    }

    if (summaryEl) {
      summaryEl.hidden = !showBar;
      if (subtotalEl) subtotalEl.textContent = moneyCents(subtotalCents);
      if (discountEl) {
        discountEl.textContent = couponState.discountCents > 0
          ? ("-" + moneyCents(couponState.discountCents))
          : "¥0.00";
      }
      if (payableLabelEl) payableLabelEl.textContent = couponSelect ? "预计实付" : "合计";
      if (payableEl) payableEl.textContent = moneyCents(payableCents);
    }

    renderCartFeedback();
    saveDraft();
  }

  function handleSave() {
    if (activeProductId === null) return;
    var draft = readConfigState();
    var key = lineKey(draft);

    if (editingLineId !== null) {
      var editIdx = -1;
      for (var i = 0; i < cart.length; i++) {
        if (cart[i].id === editingLineId) {
          editIdx = i;
          break;
        }
      }
      if (editIdx === -1) {
        editingLineId = null;
      } else {
        var otherIdx = -1;
        for (var j = 0; j < cart.length; j++) {
          if (j !== editIdx && lineKey(cart[j]) === key) {
            otherIdx = j;
            break;
          }
        }
        if (otherIdx !== -1) {
          var combined = cart[otherIdx].qty + draft.qty;
          if (combined > MAX_QTY_PER_LINE) {
            showConfigFeedback(
              "相同规格已在购物车中有 " + cart[otherIdx].qty + " 杯，合并后超过单行上限 " +
              MAX_QTY_PER_LINE + " 杯。"
            );
            return;
          }
          cart[otherIdx].qty = combined;
          cart.splice(editIdx, 1);
        } else {
          cart[editIdx].cupSpecId = draft.cupSpecId;
          cart[editIdx].sugarSpecId = draft.sugarSpecId;
          cart[editIdx].iceSpecId = draft.iceSpecId;
          cart[editIdx].qty = draft.qty;
          cart[editIdx].toppingIds = draft.toppingIds;
        }
      }
    } else {
      var existingIdx = -1;
      for (var k = 0; k < cart.length; k++) {
        if (lineKey(cart[k]) === key) {
          existingIdx = k;
          break;
        }
      }
      if (existingIdx !== -1) {
        var existing = cart[existingIdx];
        if (existing.qty + draft.qty > MAX_QTY_PER_LINE) {
          var remain = MAX_QTY_PER_LINE - existing.qty;
          showConfigFeedback(
            remain > 0
              ? ("该规格购物车已有 " + existing.qty + " 杯，单行最多 " + MAX_QTY_PER_LINE +
                 " 杯，最多还可再加 " + remain + " 杯。")
              : ("该规格已达单行上限 " + MAX_QTY_PER_LINE + " 杯。")
          );
          return;
        }
        existing.qty += draft.qty;
      } else {
        if (cart.length >= MAX_LINES) {
          showConfigFeedback("一张订单最多 " + MAX_LINES + " 行商品，已达上限，请先调整或提交购物车。");
          return;
        }
        cart.push({
          id: ++nextLineId,
          productId: draft.productId,
          cupSpecId: draft.cupSpecId,
          sugarSpecId: draft.sugarSpecId,
          iceSpecId: draft.iceSpecId,
          qty: draft.qty,
          toppingIds: draft.toppingIds
        });
      }
    }

    cartNotice = "";
    editingLineId = null;
    if (window.bootstrap && window.bootstrap.Modal) {
      window.bootstrap.Modal.getOrCreateInstance(configModal).hide();
    }
    renderCart();
  }

  cards.forEach(function (card) {
    card.removeAttribute("data-bs-toggle");
    card.removeAttribute("data-bs-target");
    card.addEventListener("click", function () {
      var pid = parseInt(card.dataset.productId, 10);
      openConfigurator(pid, null);
    });
  });

  if (configCupGroup) {
    configCupGroup.addEventListener("click", function (e) {
      var btn = e.target.closest("[data-config-cup-option]");
      if (!btn || btn.disabled) return;
      configState.cupSpecId = selectPillInGroup(configCupGroup, "data-config-cup-option", btn.getAttribute("data-value"));
      showConfigFeedback("");
      refreshConfigSubtotal();
    });
  }

  if (configSugarGroup) {
    configSugarGroup.addEventListener("click", function (e) {
      var btn = e.target.closest("[data-config-sugar-option]");
      if (!btn || btn.disabled) return;
      configState.sugarSpecId = selectPillInGroup(configSugarGroup, "data-config-sugar-option", btn.getAttribute("data-value"));
      showConfigFeedback("");
      refreshConfigSubtotal();
    });
  }

  if (configIceGroup) {
    configIceGroup.addEventListener("click", function (e) {
      var btn = e.target.closest("[data-config-ice-option]");
      if (!btn || btn.disabled) return;
      configState.iceSpecId = selectPillInGroup(configIceGroup, "data-config-ice-option", btn.getAttribute("data-value"));
      showConfigFeedback("");
      refreshConfigSubtotal();
    });
  }

  if (configQtyMinus) {
    configQtyMinus.addEventListener("click", function () {
      if (configState.qty > 1) {
        setConfigQty(configState.qty - 1);
        showConfigFeedback("");
        refreshConfigSubtotal();
      }
    });
  }

  if (configQtyPlus) {
    configQtyPlus.addEventListener("click", function () {
      if (configState.qty < MAX_QTY_PER_LINE) {
        setConfigQty(configState.qty + 1);
        showConfigFeedback("");
        refreshConfigSubtotal();
      }
    });
  }

  configModal.addEventListener("change", function () {
    showConfigFeedback("");
    refreshConfigSubtotal();
  });

  configModal.addEventListener("hidden.bs.modal", function () {
    editingLineId = null;
    showConfigFeedback("");
  });

  if (configSaveBtn) {
    configSaveBtn.addEventListener("click", handleSave);
  }

  if (clearBtn) {
    clearBtn.addEventListener("click", function () {
      cart = [];
      cartNotice = "";
      if (couponSelect) couponSelect.value = "";
      clearDraft();
      renderCart();
    });
  }

  function setOrderSubmitLoading(loading) {
    allOrderSubmitBtns.forEach(function (btn) {
      if (loading) {
        if (btn.dataset.menuLoading !== "1") {
          btn.dataset.menuOrigHtml = btn.innerHTML;
          btn.dataset.menuLoading = "1";
        }
        btn.disabled = true;
        btn.classList.add("is-loading");
        btn.setAttribute("aria-busy", "true");
        btn.textContent = "";
        var spinner = document.createElement("span");
        spinner.className = "btn-spinner";
        spinner.setAttribute("aria-hidden", "true");
        var label = document.createElement("span");
        label.textContent = "提交中...";
        btn.appendChild(spinner);
        btn.appendChild(label);
      } else {
        if (btn.dataset.menuLoading === "1") {
          btn.innerHTML = btn.dataset.menuOrigHtml || "";
          delete btn.dataset.menuOrigHtml;
          delete btn.dataset.menuLoading;
        }
        btn.classList.remove("is-loading");
        btn.removeAttribute("aria-busy");
        btn.disabled = false;
      }
    });
  }

  if (orderForm) {
    orderForm.addEventListener("submit", function (e) {
      if (isSubmittingOrder) {
        e.preventDefault();
        return;
      }
      syncHiddenInputs();
      if (!cart.length || lastState.couponIneligible) {
        e.preventDefault();
        if (lastState.couponIneligible) {
          var sheet = document.getElementById("cartSheet");
          if (sheet && window.bootstrap && window.bootstrap.Offcanvas) {
            window.bootstrap.Offcanvas.getOrCreateInstance(sheet).show();
          }
        }
        return;
      }
      isSubmittingOrder = true;
      orderForm.dataset.submitting = "1";
      setOrderSubmitLoading(true);
    });

    window.addEventListener("pageshow", function () {
      if (!isSubmittingOrder && orderForm.dataset.submitting !== "1") return;
      isSubmittingOrder = false;
      delete orderForm.dataset.submitting;
      setOrderSubmitLoading(false);
      renderCart();
    });
  }


  function clearDraft() {
    try {
      window.sessionStorage.removeItem(draftKey);
    } catch (_err) {
      /* 受限浏览器禁用存储时静默降级 */
    }
  }

  function saveDraft() {
    if (restoringDraft) return;
    var couponVal = couponSelect ? String(couponSelect.value || "") : "";
    if (!cart.length && !couponVal) {
      clearDraft();
      return;
    }
    try {
      var serialized = cart.map(function (line) {
        return {
          productId: line.productId,
          cupSpecId: line.cupSpecId,
          sugarSpecId: line.sugarSpecId,
          iceSpecId: line.iceSpecId,
          qty: line.qty,
          toppingIds: line.toppingIds
        };
      });
      window.sessionStorage.setItem(
        draftKey,
        JSON.stringify({ lines: serialized, coupon: couponVal })
      );
    } catch (_err) {
      /* 忽略存储受限或配额异常 */
    }
  }

  function findEnabledOption(sel, value) {
    if (!sel || value === undefined || value === null || value === "") return null;
    var target = String(value);
    for (var i = 0; i < sel.options.length; i += 1) {
      var opt = sel.options[i];
      if (String(opt.value) === target && !opt.disabled) return opt;
    }
    return null;
  }

  function restoreDraft() {
    if (document.querySelector(".alert-success") || document.querySelector("[data-clear-cart-draft]")) {
      clearDraft();
      return;
    }
    var raw = null;
    try {
      raw = window.sessionStorage.getItem(draftKey);
    } catch (_err) {
      return;
    }
    if (!raw) return;

    var parsed = null;
    try {
      parsed = JSON.parse(raw);
    } catch (_err) {
      clearDraft();
      return;
    }
    if (!parsed || typeof parsed !== "object") return;

    restoringDraft = true;
    try {
      var lines = Array.isArray(parsed.lines) ? parsed.lines : [];
      var restored = [];
      lines.forEach(function (entry) {
        if (restored.length >= MAX_LINES || !entry || typeof entry !== "object") return;
        var pid = parseInt(entry.productId, 10);
        var prod = catalog[pid];
        if (!prod) return;
        var cupId = parseInt(entry.cupSpecId, 10);
        var cupOk = prod.cups && prod.cups.some(function (c) { return c.id === cupId && !c.soldOut; });
        if (!cupOk) return;
        var sugarId = parseInt(entry.sugarSpecId, 10);
        if (!sugarNameById[sugarId]) return;
        var iceId = parseInt(entry.iceSpecId, 10);
        if (!iceNameById[iceId]) return;
        var savedQty = parseInt(entry.qty, 10) || 0;
        if (savedQty <= 0) return;
        var validToppings = Array.isArray(entry.toppingIds)
          ? sortIds(entry.toppingIds.map(function (v) { return parseInt(v, 10); }).filter(function (id) { return Boolean(toppingById[id] && !toppingById[id].soldOut); }))
          : [];
        restored.push({
          id: ++nextLineId,
          productId: pid,
          cupSpecId: cupId,
          sugarSpecId: sugarId,
          iceSpecId: iceId,
          qty: Math.min(MAX_QTY_PER_LINE, savedQty),
          toppingIds: validToppings
        });
      });
      if (restored.length) {
        cart = restored;
      }
      if (couponSelect && parsed.coupon && !couponSelect.value) {
        var opt = findEnabledOption(couponSelect, parsed.coupon);
        if (opt) couponSelect.value = opt.value;
      }
    } finally {
      restoringDraft = false;
    }
  }

  mountCouponPicker();
  restoreDraft();

  if (bar) bar.hidden = true;
  document.querySelectorAll("[data-page-submit]").forEach(function (el) {
    el.hidden = true;
  });

  renderCart();
})();
