/* 点单页交互（可选增强：禁用 JS 时表单照常可提交）
 *
 * 独立多规格购物车状态（不依赖对话框 DOM 存状态）：
 *   1. 内存数组 cart 保存每一条独立规格行，按 (productId, cupSpecId, sugarSpecId,
 *      iceSpecId, sortedToppingIds) 生成唯一键；
 *   2. 相同规格自动合并数量（单行上限 20 杯），不同规格独立成行（整单上限 20 行）；
 *   3. 卡片角标汇总该饮品所有规格的总杯数；购物车抽屉逐行展示完整规格与加料名称，
 *      支持 −/+ 步进、编辑单行（修改后若与已有行相同则自动合并）、删除与清空；
 *   4. 初始化时剥离静态弹窗控件的 name 属性（保留无 JS 静态回退），并在 [data-cart-payload]
 *      中同步生成平行隐藏域，供服务端 _parse_items 原样解析，同时保留 csrf_token /
 *      coupon_id / member_phone。
 */
(function () {
  "use strict";

  var MAX_LINES = 20;
  var MAX_QTY_PER_LINE = 20;

  var modals = Array.prototype.slice.call(document.querySelectorAll("[data-drink-modal]"));
  if (!modals.length) return;

  var form = modals[0].closest("form");
  var bar = document.querySelector("[data-cart-bar]");
  var countEl = document.querySelector("[data-cart-count]");
  var totalEl = document.querySelector("[data-cart-total]");
  var submitBtns = Array.prototype.slice.call(document.querySelectorAll("[data-cart-submit]"));
  var listEl = document.querySelector("[data-cart-list]");
  var emptyEl = document.querySelector("[data-cart-empty]");
  var clearBtn = document.querySelector("[data-cart-clear]");
  var cartErrorEl = document.querySelector("[data-cart-error]");
  var sheetSummaryEl = document.querySelector("[data-cart-sheet-summary]");
  var sheetCountEl = document.querySelector("[data-cart-sheet-count]");
  var sheetTotalEl = document.querySelector("[data-cart-sheet-total]");
  var payloadEl = document.querySelector("[data-cart-payload]");

  var modalByProductId = {};
  var cart = [];
  var nextLineId = 1;
  var editingLineId = null;

  function money(n) {
    return "¥" + n.toFixed(2);
  }

  function showError(el, msg) {
    if (!el) return;
    el.textContent = msg;
    el.hidden = false;
  }

  function hideError(el) {
    if (!el) return;
    el.textContent = "";
    el.hidden = true;
  }

  function showModalError(modal, msg) {
    showError(modal.querySelector("[data-modal-error]"), msg);
  }

  function hideModalError(modal) {
    hideError(modal.querySelector("[data-modal-error]"));
  }

  function productIdOf(modal) {
    if (modal.dataset.productId) return String(modal.dataset.productId);
    var hidden = modal.querySelector('input[type="hidden"]');
    return hidden ? String(hidden.value) : "";
  }

  function titleOf(modal) {
    var el = modal.querySelector(".modal-title");
    return el ? el.textContent.trim() : "";
  }

  function selectedOption(sel) {
    if (!sel || sel.selectedIndex < 0) return null;
    return sel.options[sel.selectedIndex] || null;
  }

  function firstEnabledOptionValue(sel) {
    if (!sel) return "";
    for (var i = 0; i < sel.options.length; i++) {
      if (!sel.options[i].disabled) return sel.options[i].value;
    }
    return sel.options.length ? sel.options[0].value : "";
  }

  function buildVariantKey(productId, cupSpecId, sugarSpecId, iceSpecId, toppings) {
    var ids = toppings.map(function (t) { return String(t.id); });
    return [productId, cupSpecId, sugarSpecId, iceSpecId, ids.join(",")].join("|");
  }

  function readModalDraft(modal) {
    var productId = productIdOf(modal);
    var cupSel = modal.querySelector("[data-cup]");
    var sugarSel = modal.querySelector("[data-sugar]");
    var iceSel = modal.querySelector("[data-ice]");
    var qtySel = modal.querySelector("[data-qty]");

    var cupOpt = selectedOption(cupSel);
    var sugarOpt = selectedOption(sugarSel);
    var iceOpt = selectedOption(iceSel);

    var cupSpecId = cupOpt ? String(cupOpt.value) : "";
    var cupName = cupOpt ? cupOpt.textContent.split("·")[0].trim() : "";
    var cupPrice = cupOpt ? parseFloat(cupOpt.dataset.price || "0") : 0;

    var sugarSpecId = sugarOpt ? String(sugarOpt.value) : "";
    var sugarName = sugarOpt ? sugarOpt.textContent.trim() : "";

    var iceSpecId = iceOpt ? String(iceOpt.value) : "";
    var iceName = iceOpt ? iceOpt.textContent.trim() : "";

    var qtyVal = qtySel ? parseInt(qtySel.value, 10) : 1;
    if (!qtyVal || qtyVal < 1) qtyVal = 1;
    if (qtyVal > MAX_QTY_PER_LINE) qtyVal = MAX_QTY_PER_LINE;

    var toppings = [];
    modal.querySelectorAll("[data-topping]:checked").forEach(function (box) {
      var name = box.dataset.toppingName;
      if (!name) {
        var span = box.parentElement ? box.parentElement.querySelector("span") : null;
        name = span ? span.textContent.replace(/\s*\+[\d.]+$/, "").trim() : String(box.value);
      }
      toppings.push({
        id: String(box.value),
        name: name,
        price: parseFloat(box.dataset.price || "0")
      });
    });

    toppings.sort(function (a, b) {
      var na = parseInt(a.id, 10);
      var nb = parseInt(b.id, 10);
      if (!isNaN(na) && !isNaN(nb) && na !== nb) return na - nb;
      return a.id < b.id ? -1 : (a.id > b.id ? 1 : 0);
    });

    var toppingSum = toppings.reduce(function (s, t) { return s + t.price; }, 0);
    var unitPrice = cupPrice + toppingSum;

    return {
      key: buildVariantKey(productId, cupSpecId, sugarSpecId, iceSpecId, toppings),
      productId: productId,
      productName: titleOf(modal),
      cupSpecId: cupSpecId,
      cupName: cupName,
      cupPrice: cupPrice,
      sugarSpecId: sugarSpecId,
      sugarName: sugarName,
      iceSpecId: iceSpecId,
      iceName: iceName,
      toppings: toppings,
      qty: qtyVal,
      unitPrice: unitPrice
    };
  }

  function resetModalToDefaults(modal) {
    var cupSel = modal.querySelector("[data-cup]");
    var sugarSel = modal.querySelector("[data-sugar]");
    var iceSel = modal.querySelector("[data-ice]");
    var qtySel = modal.querySelector("[data-qty]");

    if (cupSel) cupSel.value = firstEnabledOptionValue(cupSel);
    if (sugarSel && sugarSel.options.length) sugarSel.selectedIndex = 0;
    if (iceSel && iceSel.options.length) iceSel.selectedIndex = 0;
    if (qtySel) qtySel.value = "1";

    modal.querySelectorAll("[data-topping]").forEach(function (box) {
      box.checked = false;
    });

    var addBtn = modal.querySelector("[data-add]");
    if (addBtn) addBtn.textContent = "加入订单";
    hideModalError(modal);
    refreshSubtotal(modal);
  }

  function prefillModalFromLine(modal, line) {
    var cupSel = modal.querySelector("[data-cup]");
    var sugarSel = modal.querySelector("[data-sugar]");
    var iceSel = modal.querySelector("[data-ice]");
    var qtySel = modal.querySelector("[data-qty]");

    if (cupSel) cupSel.value = line.cupSpecId;
    if (sugarSel) sugarSel.value = line.sugarSpecId;
    if (iceSel) iceSel.value = line.iceSpecId;
    if (qtySel) qtySel.value = String(line.qty);

    var selectedIds = {};
    line.toppings.forEach(function (t) { selectedIds[t.id] = true; });
    modal.querySelectorAll("[data-topping]").forEach(function (box) {
      box.checked = Boolean(selectedIds[String(box.value)]);
    });

    var addBtn = modal.querySelector("[data-add]");
    if (addBtn) addBtn.textContent = "保存修改";
    hideModalError(modal);
    refreshSubtotal(modal);
  }

  function refreshSubtotal(modal) {
    var out = modal.querySelector("[data-subtotal]");
    if (!out) return;
    var draft = readModalDraft(modal);
    out.textContent =
      "小计 " + money(draft.unitPrice * draft.qty) +
      "（" + money(draft.unitPrice) + " × " + draft.qty + "）";
  }

  function formatModifiers(line) {
    var parts = [line.cupName, line.sugarName, line.iceName];
    if (line.toppings.length) {
      parts.push(line.toppings.map(function (t) { return t.name; }).join("、"));
    }
    return parts.filter(Boolean).join(" · ");
  }

  function findLineById(id) {
    for (var i = 0; i < cart.length; i++) {
      if (cart[i].id === id) return cart[i];
    }
    return null;
  }

  function findLineIndexById(id) {
    for (var i = 0; i < cart.length; i++) {
      if (cart[i].id === id) return i;
    }
    return -1;
  }

  function findLineByKey(key, excludeId) {
    for (var i = 0; i < cart.length; i++) {
      if (cart[i].key === key && cart[i].id !== excludeId) return cart[i];
    }
    return null;
  }

  function syncPayload() {
    if (!payloadEl) return;
    payloadEl.innerHTML = "";
    cart.forEach(function (line, idx) {
      var fields = [
        ["product_id", line.productId],
        ["cup_spec_id", line.cupSpecId],
        ["sugar_spec_id", line.sugarSpecId],
        ["ice_spec_id", line.iceSpecId],
        ["qty", String(line.qty)]
      ];
      fields.forEach(function (pair) {
        var inp = document.createElement("input");
        inp.type = "hidden";
        inp.name = pair[0];
        inp.value = pair[1];
        payloadEl.appendChild(inp);
      });
      line.toppings.forEach(function (t) {
        var tp = document.createElement("input");
        tp.type = "hidden";
        tp.name = "topping_id_" + idx;
        tp.value = t.id;
        payloadEl.appendChild(tp);
      });
    });
  }

  function refreshAllCards() {
    var countsByProduct = {};
    cart.forEach(function (line) {
      countsByProduct[line.productId] = (countsByProduct[line.productId] || 0) + line.qty;
    });

    modals.forEach(function (modal) {
      var card = document.querySelector('[data-bs-target="#' + modal.id + '"]');
      if (!card) return;
      var picked = card.querySelector("[data-picked]");
      if (!picked) return;
      var n = countsByProduct[productIdOf(modal)] || 0;
      if (n > 0) {
        picked.textContent = "已选 " + n + " 杯";
        picked.hidden = false;
        card.classList.add("is-picked");
      } else {
        picked.textContent = "";
        picked.hidden = true;
        card.classList.remove("is-picked");
      }
    });
  }

  function renderCartRow(line) {
    var row = document.createElement("div");
    row.className = "cart-line";
    row.dataset.lineId = String(line.id);

    var main = document.createElement("div");
    main.className = "cart-line-main";
    var name = document.createElement("span");
    name.className = "cart-line-name";
    name.textContent = line.productName;
    var sub = document.createElement("span");
    sub.className = "cart-line-sub";
    sub.textContent = formatModifiers(line);
    main.appendChild(name);
    main.appendChild(sub);

    var right = document.createElement("div");
    right.className = "cart-line-right";

    var price = document.createElement("span");
    price.className = "cart-line-price";
    price.textContent = money(line.unitPrice * line.qty);
    right.appendChild(price);

    var stepper = document.createElement("div");
    stepper.className = "cart-stepper";

    var minusBtn = document.createElement("button");
    minusBtn.type = "button";
    minusBtn.className = "cart-stepper-btn";
    minusBtn.textContent = "−";
    minusBtn.setAttribute("aria-label", "减少 " + line.productName + " 的数量");
    minusBtn.addEventListener("click", function () {
      hideError(cartErrorEl);
      var idx = findLineIndexById(line.id);
      if (idx === -1) return;
      if (cart[idx].qty > 1) {
        cart[idx].qty -= 1;
      } else {
        cart.splice(idx, 1);
      }
      renderCart();
    });

    var qtyText = document.createElement("span");
    qtyText.className = "cart-stepper-qty";
    qtyText.textContent = String(line.qty);

    var plusBtn = document.createElement("button");
    plusBtn.type = "button";
    plusBtn.className = "cart-stepper-btn";
    plusBtn.textContent = "+";
    plusBtn.setAttribute("aria-label", "增加 " + line.productName + " 的数量");
    plusBtn.addEventListener("click", function () {
      var idx = findLineIndexById(line.id);
      if (idx === -1) return;
      if (cart[idx].qty >= MAX_QTY_PER_LINE) {
        showError(cartErrorEl, "单行最多 " + MAX_QTY_PER_LINE + " 杯，无法继续增加");
        return;
      }
      hideError(cartErrorEl);
      cart[idx].qty += 1;
      renderCart();
    });

    stepper.appendChild(minusBtn);
    stepper.appendChild(qtyText);
    stepper.appendChild(plusBtn);
    right.appendChild(stepper);

    var editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-sm btn-outline-primary";
    editBtn.textContent = "编辑";
    editBtn.setAttribute("aria-label", "编辑 " + line.productName + " 的规格");
    editBtn.addEventListener("click", function () {
      hideError(cartErrorEl);
      var modal = modalByProductId[line.productId];
      if (!modal) return;
      editingLineId = line.id;
      var sheet = document.getElementById("cartSheet");
      if (sheet && window.bootstrap && window.bootstrap.Offcanvas) {
        var inst = window.bootstrap.Offcanvas.getInstance(sheet);
        if (inst) inst.hide();
      }
      if (window.bootstrap && window.bootstrap.Modal) {
        window.bootstrap.Modal.getOrCreateInstance(modal).show();
      }
    });
    right.appendChild(editBtn);

    var removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "cart-line-remove";
    removeBtn.setAttribute("aria-label", "删除 " + line.productName);
    var trashIcon = document.createElement("i");
    trashIcon.className = "bi bi-trash3";
    trashIcon.setAttribute("aria-hidden", "true");
    removeBtn.appendChild(trashIcon);
    removeBtn.addEventListener("click", function () {
      hideError(cartErrorEl);
      var idx = findLineIndexById(line.id);
      if (idx !== -1) {
        cart.splice(idx, 1);
        renderCart();
      }
    });
    right.appendChild(removeBtn);

    row.appendChild(main);
    row.appendChild(right);
    return row;
  }

  function renderCart() {
    var cups = cart.reduce(function (s, l) { return s + l.qty; }, 0);
    var total = cart.reduce(function (s, l) { return s + l.unitPrice * l.qty; }, 0);

    refreshAllCards();
    syncPayload();

    if (countEl) countEl.textContent = cups + " 杯";
    if (totalEl) totalEl.textContent = money(total);
    if (sheetCountEl) sheetCountEl.textContent = String(cups);
    if (sheetTotalEl) sheetTotalEl.textContent = money(total);
    if (sheetSummaryEl) sheetSummaryEl.hidden = cups === 0;

    submitBtns.forEach(function (b) { b.disabled = cups === 0; });
    if (clearBtn) clearBtn.disabled = cups === 0;
    if (bar) bar.hidden = cups === 0;
    document.body.classList.toggle("has-cart-bar", cups > 0);

    if (listEl) {
      listEl.innerHTML = "";
      cart.forEach(function (line) { listEl.appendChild(renderCartRow(line)); });
    }
    if (emptyEl) emptyEl.hidden = cart.length > 0;
  }

  function handleModalSave(modal) {
    var draft = readModalDraft(modal);

    if (editingLineId !== null) {
      var editIdx = findLineIndexById(editingLineId);
      if (editIdx === -1) {
        editingLineId = null;
      } else {
        var duplicate = findLineByKey(draft.key, editingLineId);
        if (duplicate) {
          var mergedQty = duplicate.qty + draft.qty;
          if (mergedQty > MAX_QTY_PER_LINE) {
            showModalError(
              modal,
              "修改后的规格与购物车中已有条目相同，合并后共 " + mergedQty +
                " 杯，超过单行 " + MAX_QTY_PER_LINE + " 杯上限"
            );
            return;
          }
          duplicate.qty = mergedQty;
          cart.splice(editIdx, 1);
        } else {
          draft.id = editingLineId;
          cart[editIdx] = draft;
        }
        editingLineId = null;
        hideModalError(modal);
        hideError(cartErrorEl);
        if (window.bootstrap && window.bootstrap.Modal) {
          window.bootstrap.Modal.getOrCreateInstance(modal).hide();
        }
        renderCart();
        return;
      }
    }

    var existing = findLineByKey(draft.key, null);
    if (existing) {
      var nextQty = existing.qty + draft.qty;
      if (nextQty > MAX_QTY_PER_LINE) {
        var remaining = MAX_QTY_PER_LINE - existing.qty;
        showModalError(
          modal,
          "该规格组合单行最多 " + MAX_QTY_PER_LINE + " 杯（购物车已有 " + existing.qty +
            " 杯，最多还可加 " + remaining + " 杯）"
        );
        return;
      }
      existing.qty = nextQty;
    } else {
      if (cart.length >= MAX_LINES) {
        showModalError(
          modal,
          "一张订单最多 " + MAX_LINES + " 种不同规格的饮品，请先删减或合并购物车中的条目"
        );
        return;
      }
      draft.id = nextLineId++;
      cart.push(draft);
    }

    hideModalError(modal);
    hideError(cartErrorEl);
    if (window.bootstrap && window.bootstrap.Modal) {
      window.bootstrap.Modal.getOrCreateInstance(modal).hide();
    }
    renderCart();
  }

  modals.forEach(function (modal) {
    modalByProductId[productIdOf(modal)] = modal;

    /* 剥离静态弹窗表单项的 name，避免与 [data-cart-payload] 重复提交；
       无 JS 时这段代码不执行，静态表单照常可用。 */
    modal.querySelectorAll("input, select, textarea").forEach(function (ctrl) {
      if (ctrl.hasAttribute("name")) {
        ctrl.dataset.origName = ctrl.getAttribute("name");
        ctrl.removeAttribute("name");
      }
    });

    /* JS 模式下移除数量下拉中的 0 杯选项，新开弹窗默认 1 杯 */
    var qtySel = modal.querySelector("[data-qty]");
    if (qtySel) {
      var zeroOpt = qtySel.querySelector('option[value="0"]');
      if (zeroOpt) zeroOpt.remove();
      qtySel.value = "1";
    }

    modal.addEventListener("show.bs.modal", function () {
      if (editingLineId !== null) {
        var line = findLineById(editingLineId);
        if (line && line.productId === productIdOf(modal)) {
          prefillModalFromLine(modal, line);
          return;
        }
        editingLineId = null;
      }
      resetModalToDefaults(modal);
    });

    modal.addEventListener("hidden.bs.modal", function () {
      editingLineId = null;
      hideModalError(modal);
    });

    modal.addEventListener("change", function () {
      hideModalError(modal);
      refreshSubtotal(modal);
    });

    var addBtn = modal.querySelector("[data-add]");
    if (addBtn) {
      addBtn.addEventListener("click", function () {
        handleModalSave(modal);
      });
    }

    refreshSubtotal(modal);
  });

  if (clearBtn) {
    clearBtn.addEventListener("click", function () {
      hideError(cartErrorEl);
      cart = [];
      renderCart();
    });
  }

  if (form) {
    form.addEventListener("submit", function (e) {
      if (cart.length === 0) {
        e.preventDefault();
        return;
      }
      syncPayload();
    });
  }

  if (bar) bar.hidden = true;
  document.querySelectorAll("[data-page-submit]").forEach(function (el) {
    el.hidden = true;
  });

  renderCart();
})();
