/* 点单页交互（可选增强：禁用 JS 时表单照常可提交）
 *
 * 四块能力：
 *   1. 纯函数折扣计算模块：严格镜像 dbo.fn_discount_amount（优惠券与满减
 *      满30减3/满50减8 取较优，再叠加会员立减 ¥1，总折扣不超过商品小计）
 *   2. 二级菜单对话框：选杯型/数量/加料时实时算「小计」；点「加入订单」把数量
 *      置为 1（若还是 0）并关闭；关闭后卡片上显示「已选 N 杯」
 *   3. 底部悬浮栏：常驻显示「N 杯 · 预计实付 ¥X」，有优惠时展示划线原价与已省金额
 *   4. 购物车面板（底部弹出）：满减凑单提示条、已选饮品列表（−/+ 与「改」）、
 *      内联优惠券选择（自动选最优 + 禁用未达门槛券并提示差额）与逐项费用明细
 *
 * 全部状态都存在原生表单控件上（qty select 与 #coupon_id），提交给服务端的始终是
 * 那套平行列表，_parse_items 一行不用改，最终金额仍由服务端 dbo.usp_create_order 校验。
 */
(function () {
  "use strict";

  /* ==================== 纯函数折扣计算模块 ==================== */

  function round2(n) {
    return Math.round((Number(n) || 0) * 100) / 100;
  }

  function fullReductionTier(gross) {
    var amount = round2(gross);
    if (amount >= 50) return 8;
    if (amount >= 30) return 3;
    return 0;
  }

  function calculateDiscount(opts) {
    var gross = round2(opts && opts.gross);
    var isMember = Boolean(opts && opts.isMember);
    var coupon = (opts && opts.coupon) || null;

    if (gross <= 0) {
      return {
        gross: 0,
        couponDiscount: 0,
        tierDiscount: 0,
        bestDiscount: 0,
        bestSource: "none",
        bestLabel: "",
        memberBonus: 0,
        totalDiscount: 0,
        payable: 0
      };
    }

    var couponDiscount = 0;
    if (coupon && gross >= round2(coupon.minOrderAmount)) {
      couponDiscount = Math.min(round2(coupon.discountAmount), gross);
      if (couponDiscount < 0) couponDiscount = 0;
    }

    var tierDiscount = fullReductionTier(gross);
    var bestDiscount = couponDiscount > tierDiscount ? couponDiscount : tierDiscount;
    var bestSource = "none";
    var bestLabel = "";
    if (couponDiscount > tierDiscount && couponDiscount > 0) {
      bestSource = "coupon";
      bestLabel = coupon && coupon.name ? "优惠券抵扣（" + coupon.name + "）" : "优惠券抵扣";
    } else if (tierDiscount > 0) {
      bestSource = "tier";
      bestLabel = gross >= 50 ? "满减优惠（满 50 减 8）" : "满减优惠（满 30 减 3）";
    }

    var rawMemberBonus = isMember ? 1 : 0;
    var totalDiscount = round2(bestDiscount + rawMemberBonus);
    if (totalDiscount > gross) totalDiscount = gross;
    if (totalDiscount < 0) totalDiscount = 0;

    var effectiveMemberBonus = round2(Math.max(0, totalDiscount - bestDiscount));
    var payable = round2(gross - totalDiscount);

    return {
      gross: gross,
      couponDiscount: couponDiscount,
      tierDiscount: tierDiscount,
      bestDiscount: bestDiscount,
      bestSource: bestSource,
      bestLabel: bestLabel,
      memberBonus: effectiveMemberBonus,
      totalDiscount: totalDiscount,
      payable: payable
    };
  }

  function pickBestCoupon(gross, coupons) {
    var amount = round2(gross);
    if (amount <= 0 || !coupons || !coupons.length) return null;

    var tier = fullReductionTier(amount);
    var best = null;
    var bestDisc = tier;

    for (var i = 0; i < coupons.length; i++) {
      var c = coupons[i];
      if (amount < round2(c.minOrderAmount)) continue;
      var disc = Math.min(round2(c.discountAmount), amount);
      if (disc > bestDisc) {
        best = c;
        bestDisc = disc;
      } else if (best && disc === bestDisc && disc > tier) {
        if (c.validTo && best.validTo && c.validTo < best.validTo) {
          best = c;
        }
      }
    }
    return best;
  }

  function getUpsellInfo(gross) {
    var amount = round2(gross);
    if (amount <= 0 || amount >= 50) return null;
    if (amount < 30) {
      return {
        target: 30,
        save: 3,
        remaining: round2(30 - amount),
        currentTier: null,
        progressPct: Math.max(0, Math.min(100, Math.round((amount / 30) * 100)))
      };
    }
    return {
      target: 50,
      save: 8,
      remaining: round2(50 - amount),
      currentTier: { threshold: 30, save: 3 },
      progressPct: Math.max(0, Math.min(100, Math.round((amount / 50) * 100)))
    };
  }

  var pricingApi = {
    round2: round2,
    fullReductionTier: fullReductionTier,
    calculateDiscount: calculateDiscount,
    pickBestCoupon: pickBestCoupon,
    getUpsellInfo: getUpsellInfo
  };

  if (typeof window !== "undefined") {
    window.MilkTeaPricing = pricingApi;
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = pricingApi;
  }
  if (typeof document === "undefined") {
    return;
  }

  /* ==================== 页面 DOM 交互 ==================== */

  var modals = Array.prototype.slice.call(document.querySelectorAll("[data-drink-modal]"));
  var bar = document.querySelector("[data-cart-bar]");
  var sheet = document.getElementById("cartSheet");
  var countEl = document.querySelector("[data-cart-count]");
  var totalEl = document.querySelector("[data-cart-total]");
  var originalEl = document.querySelector("[data-cart-original]");
  var savedEl = document.querySelector("[data-cart-saved]");
  var submitBtns = Array.prototype.slice.call(document.querySelectorAll("[data-cart-submit]"));
  var drawerSubmitLabelEl = document.querySelector("[data-cart-submit-label]");
  var listEl = document.querySelector("[data-cart-list]");
  var emptyEl = document.querySelector("[data-cart-empty]");
  var clearBtn = document.querySelector("[data-cart-clear]");

  var upsellEl = document.querySelector("[data-cart-upsell]");
  var upsellTextEl = document.querySelector("[data-cart-upsell-text]");
  var upsellBarEl = document.querySelector("[data-cart-upsell-bar]");

  var couponSectionEl = document.querySelector("[data-cart-coupons]");
  var couponSelect = document.getElementById("coupon_id");
  var couponCardsEl = document.querySelector("[data-coupon-cards]");

  var breakdownEl = document.querySelector("[data-cart-breakdown]");
  var breakdownGrossEl = document.querySelector("[data-breakdown-gross]");
  var breakdownBestRowEl = document.querySelector("[data-breakdown-best-row]");
  var breakdownBestLabelEl = document.querySelector("[data-breakdown-best-label]");
  var breakdownBestAmountEl = document.querySelector("[data-breakdown-best-amount]");
  var breakdownMemberRowEl = document.querySelector("[data-breakdown-member-row]");
  var breakdownMemberAmountEl = document.querySelector("[data-breakdown-member-amount]");
  var breakdownWasEl = document.querySelector("[data-breakdown-was]");
  var breakdownPayableEl = document.querySelector("[data-breakdown-payable]");

  if (!modals.length) return;

  var isMember = Boolean(
    (bar && bar.dataset.isMember === "1") ||
    (sheet && sheet.dataset.isMember === "1")
  );

  var coupons = [];
  if (couponSelect) {
    Array.prototype.slice.call(couponSelect.options).forEach(function (opt) {
      if (!opt.value) return;
      opt.dataset.baseLabel = opt.textContent.trim();
      coupons.push({
        id: opt.value,
        name: opt.dataset.name || opt.textContent.trim(),
        minOrderAmount: parseFloat(opt.dataset.minOrder || "0") || 0,
        discountAmount: parseFloat(opt.dataset.discount || "0") || 0,
        validTo: opt.dataset.validTo || "",
        optionEl: opt
      });
    });
    if (couponCardsEl) {
      couponSelect.classList.add("visually-hidden");
    }
  }

  /* "auto" = 随购物车变动自动挑最优券；"manual" = 保留会员主动选择的券或主动选「不使用」 */
  var couponSelectionMode = "auto";

  function money(n) {
    return "¥" + round2(n).toFixed(2);
  }

  function qty(modal) {
    var sel = modal.querySelector("[data-qty]");
    return sel ? parseInt(sel.value, 10) || 0 : 0;
  }

  function setQty(modal, n) {
    var sel = modal.querySelector("[data-qty]");
    if (!sel) return;
    var max = sel.options.length - 1;
    n = Math.max(0, Math.min(max, n));
    sel.value = String(n);
    sel.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function chosenCup(modal) {
    var sel = modal.querySelector("[data-cup]");
    if (!sel) return null;
    return sel.options[sel.selectedIndex] || null;
  }

  function cupPrice(modal) {
    var opt = chosenCup(modal);
    return opt ? parseFloat(opt.dataset.price || "0") : 0;
  }

  function cupLabel(modal) {
    var opt = chosenCup(modal);
    if (!opt) return "";
    return opt.textContent.split("·")[0].trim();
  }

  function selectText(modal, name) {
    var sel = modal.querySelector('select[name="' + name + '"]');
    if (!sel || sel.selectedIndex < 0) return "";
    return sel.options[sel.selectedIndex].textContent.trim();
  }

  function toppingTotal(modal) {
    var sum = 0;
    modal.querySelectorAll("[data-topping]:checked").forEach(function (box) {
      sum += parseFloat(box.dataset.price || "0");
    });
    return sum;
  }

  function toppingNames(modal) {
    var names = [];
    modal.querySelectorAll("[data-topping]:checked").forEach(function (box) {
      var label = box.parentElement ? box.parentElement.querySelector("span") : null;
      if (label) {
        names.push(label.textContent.trim().split(" ")[0]);
      }
    });
    return names;
  }

  function unitPrice(modal) {
    return round2(cupPrice(modal) + toppingTotal(modal));
  }

  function title(modal) {
    var el = modal.querySelector(".modal-title");
    return el ? el.textContent.trim() : "";
  }

  function findCouponById(id) {
    if (!id) return null;
    for (var i = 0; i < coupons.length; i++) {
      if (coupons[i].id === String(id)) return coupons[i];
    }
    return null;
  }

  function refreshSubtotal(modal) {
    var out = modal.querySelector("[data-subtotal]");
    if (!out) return;
    var each = unitPrice(modal);
    var n = qty(modal);
    out.textContent = n > 0
      ? "小计 " + money(each * n) + "（" + money(each) + " × " + n + "）"
      : "请选择数量";
  }

  function refreshCard(modal) {
    var card = document.querySelector('[data-bs-target="#' + modal.id + '"]');
    if (!card) return;
    var picked = card.querySelector("[data-picked]");
    if (!picked) return;
    var n = qty(modal);
    if (n > 0) {
      picked.textContent = "已选 " + n + " 杯";
      picked.hidden = false;
      card.classList.add("is-picked");
    } else {
      picked.hidden = true;
      card.classList.remove("is-picked");
    }
  }

  function cartLine(modal) {
    var n = qty(modal);
    var label = title(modal);
    var extras = toppingNames(modal);
    var specParts = [cupLabel(modal), selectText(modal, "sugar_spec_id"), selectText(modal, "ice_spec_id")].filter(Boolean);
    if (extras.length) {
      specParts.push("加" + extras.join("、"));
    }

    var row = document.createElement("div");
    row.className = "cart-line";

    var main = document.createElement("div");
    main.className = "cart-line-main";
    var name = document.createElement("span");
    name.className = "cart-line-name";
    name.textContent = label;
    var sub = document.createElement("span");
    sub.className = "cart-line-sub";
    sub.textContent = specParts.join(" · ");
    main.appendChild(name);
    main.appendChild(sub);

    var right = document.createElement("div");
    right.className = "cart-line-right";
    var price = document.createElement("span");
    price.className = "cart-line-price tabular-nums";
    price.textContent = money(unitPrice(modal) * n);
    right.appendChild(price);

    var minusBtn = document.createElement("button");
    minusBtn.type = "button";
    minusBtn.className = "btn btn-sm btn-outline-secondary cart-qty-btn";
    minusBtn.textContent = "−";
    minusBtn.setAttribute("aria-label", "减少 " + label + " 的数量");
    minusBtn.addEventListener("click", function () {
      setQty(modal, qty(modal) - 1);
      refreshSubtotal(modal);
      renderCart();
    });
    right.appendChild(minusBtn);

    var qtyBadge = document.createElement("span");
    qtyBadge.className = "cart-qty-value tabular-nums";
    qtyBadge.textContent = String(n);
    right.appendChild(qtyBadge);

    var plusBtn = document.createElement("button");
    plusBtn.type = "button";
    plusBtn.className = "btn btn-sm btn-primary cart-qty-btn";
    plusBtn.textContent = "+";
    plusBtn.setAttribute("aria-label", "增加 " + label + " 的数量");
    plusBtn.addEventListener("click", function () {
      setQty(modal, qty(modal) + 1);
      refreshSubtotal(modal);
      renderCart();
    });
    right.appendChild(plusBtn);

    var edit = document.createElement("button");
    edit.type = "button";
    edit.className = "btn btn-sm btn-outline-primary";
    edit.textContent = "改";
    edit.setAttribute("aria-label", "修改 " + label + " 的规格");
    edit.addEventListener("click", function () {
      if (sheet && window.bootstrap && window.bootstrap.Offcanvas) {
        var inst = window.bootstrap.Offcanvas.getInstance(sheet);
        if (inst) inst.hide();
      }
      if (window.bootstrap && window.bootstrap.Modal) {
        window.bootstrap.Modal.getOrCreateInstance(modal).show();
      }
    });
    right.appendChild(edit);

    row.appendChild(main);
    row.appendChild(right);
    return row;
  }

  function syncCoupons(gross) {
    if (!couponSelect || !coupons.length) return null;

    if (gross <= 0) {
      couponSelectionMode = "auto";
      couponSelect.value = "";
      coupons.forEach(function (c) {
        c.optionEl.disabled = true;
      });
      if (couponSectionEl) couponSectionEl.hidden = true;
      return null;
    }

    if (couponSectionEl) couponSectionEl.hidden = false;

    /* 更新每个 <option> 的可用状态与差额文案 */
    coupons.forEach(function (c) {
      var eligible = gross >= round2(c.minOrderAmount);
      c.optionEl.disabled = !eligible;
      if (eligible) {
        c.optionEl.textContent = c.optionEl.dataset.baseLabel || c.name;
      } else {
        var shortfall = round2(c.minOrderAmount - gross);
        c.optionEl.textContent = c.name + " · 还差 " + money(shortfall) + " 可用";
      }
    });

    var currentId = couponSelect.value;
    var currentCoupon = findCouponById(currentId);
    var currentEligible = currentCoupon && gross >= round2(currentCoupon.minOrderAmount);

    /* 若已选券因减杯而不再达门槛，立即取消选中并切回自动最优 */
    if (currentId && !currentEligible) {
      couponSelect.value = "";
      currentId = "";
      currentCoupon = null;
      couponSelectionMode = "auto";
    }

    var autoBest = pickBestCoupon(gross, coupons);
    var isAutoSelected = false;

    if (couponSelectionMode === "auto") {
      if (autoBest) {
        couponSelect.value = autoBest.id;
        currentId = autoBest.id;
        currentCoupon = autoBest;
        isAutoSelected = true;
      } else {
        couponSelect.value = "";
        currentId = "";
        currentCoupon = null;
      }
    } else if (currentCoupon && autoBest && currentCoupon.id === autoBest.id) {
      isAutoSelected = false;
    }

    renderCouponCards(gross, currentId, isAutoSelected);
    return currentCoupon;
  }

  function renderCouponCards(gross, selectedId, isAutoSelected) {
    if (!couponCardsEl) return;
    couponCardsEl.innerHTML = "";

    var eligibleCoupons = [];
    var ineligibleCoupons = [];
    coupons.forEach(function (c) {
      if (gross >= round2(c.minOrderAmount)) {
        eligibleCoupons.push(c);
      } else {
        ineligibleCoupons.push(c);
      }
    });

    /* 可用券排前面，未达门槛券排后面 */
    var ordered = eligibleCoupons.concat(ineligibleCoupons);

    ordered.forEach(function (c) {
      var eligible = gross >= round2(c.minOrderAmount);
      var selected = eligible && selectedId === c.id;
      var shortfall = round2(c.minOrderAmount - gross);

      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "cart-coupon-item" + (selected ? " is-selected" : "") + (!eligible ? " is-disabled" : "");
      btn.disabled = !eligible;
      btn.setAttribute("role", "radio");
      btn.setAttribute("aria-checked", selected ? "true" : "false");
      btn.dataset.couponId = c.id;

      var left = document.createElement("span");
      left.className = "cart-coupon-main";

      var icon = document.createElement("i");
      icon.className = "bi " + (selected ? "bi-check-circle-fill" : "bi-circle");
      left.appendChild(icon);

      var text = document.createElement("span");
      text.className = "cart-coupon-text";
      if (eligible) {
        text.textContent = c.name + " · 减 " + money(c.discountAmount);
      } else {
        text.textContent = c.name + " · 还差 " + money(shortfall) + " 可用";
      }
      left.appendChild(text);
      btn.appendChild(left);

      if (selected && isAutoSelected) {
        var badge = document.createElement("span");
        badge.className = "cart-coupon-badge";
        badge.textContent = "已自动选最优";
        btn.appendChild(badge);
      } else if (eligible && c.validTo) {
        var expiry = document.createElement("span");
        expiry.className = "cart-coupon-expiry";
        expiry.textContent = "至 " + c.validTo;
        btn.appendChild(expiry);
      }

      if (eligible) {
        btn.addEventListener("click", function () {
          couponSelectionMode = "manual";
          if (couponSelect.value === c.id) {
            couponSelect.value = "";
          } else {
            couponSelect.value = c.id;
          }
          renderCart();
        });
      }

      couponCardsEl.appendChild(btn);
    });

    /* 有可用券且当前选中了券时，提供「不使用优惠券」显式选项 */
    if (eligibleCoupons.length > 0) {
      var noneSelected = !selectedId;
      var noneBtn = document.createElement("button");
      noneBtn.type = "button";
      noneBtn.className = "cart-coupon-item cart-coupon-none" + (noneSelected ? " is-selected" : "");
      noneBtn.setAttribute("role", "radio");
      noneBtn.setAttribute("aria-checked", noneSelected ? "true" : "false");
      noneBtn.dataset.couponId = "";

      var noneLeft = document.createElement("span");
      noneLeft.className = "cart-coupon-main";
      var noneIcon = document.createElement("i");
      noneIcon.className = "bi " + (noneSelected ? "bi-check-circle-fill" : "bi-circle");
      noneLeft.appendChild(noneIcon);
      var noneText = document.createElement("span");
      noneText.className = "cart-coupon-text";
      noneText.textContent = "不使用优惠券";
      noneLeft.appendChild(noneText);
      noneBtn.appendChild(noneLeft);

      noneBtn.addEventListener("click", function () {
        couponSelectionMode = "manual";
        couponSelect.value = "";
        renderCart();
      });

      couponCardsEl.appendChild(noneBtn);
    }
  }

  function renderUpsell(gross) {
    if (!upsellEl) return;
    if (!isMember || gross <= 0) {
      upsellEl.hidden = true;
      return;
    }
    var info = getUpsellInfo(gross);
    if (!info) {
      upsellEl.hidden = true;
      return;
    }
    upsellEl.hidden = false;
    if (upsellTextEl) {
      var msg = "再加 " + money(info.remaining) + " 享满 " + info.target + " 减 " + info.save;
      if (info.currentTier) {
        msg += "（当前已享满 " + info.currentTier.threshold + " 减 " + info.currentTier.save + "）";
      }
      upsellTextEl.textContent = msg;
    }
    if (upsellBarEl) {
      upsellBarEl.style.width = info.progressPct + "%";
    }
  }

  function renderBreakdown(cups, pricing) {
    if (!breakdownEl) return;
    if (!isMember || cups === 0) {
      breakdownEl.hidden = true;
      return;
    }
    breakdownEl.hidden = false;

    if (breakdownGrossEl) {
      breakdownGrossEl.textContent = money(pricing.gross);
    }
    if (breakdownBestRowEl) {
      if (pricing.bestDiscount > 0) {
        breakdownBestRowEl.hidden = false;
        if (breakdownBestLabelEl) breakdownBestLabelEl.textContent = pricing.bestLabel;
        if (breakdownBestAmountEl) breakdownBestAmountEl.textContent = "-" + money(pricing.bestDiscount);
      } else {
        breakdownBestRowEl.hidden = true;
      }
    }
    if (breakdownMemberRowEl) {
      if (pricing.memberBonus > 0) {
        breakdownMemberRowEl.hidden = false;
        if (breakdownMemberAmountEl) breakdownMemberAmountEl.textContent = "-" + money(pricing.memberBonus);
      } else {
        breakdownMemberRowEl.hidden = true;
      }
    }
    if (breakdownWasEl) {
      if (pricing.totalDiscount > 0) {
        breakdownWasEl.textContent = money(pricing.gross);
        breakdownWasEl.hidden = false;
      } else {
        breakdownWasEl.hidden = true;
      }
    }
    if (breakdownPayableEl) {
      breakdownPayableEl.textContent = money(pricing.payable);
    }
  }

  function renderCart() {
    var chosen = modals.filter(function (m) { return qty(m) > 0; });
    var cups = chosen.reduce(function (s, m) { return s + qty(m); }, 0);
    var gross = round2(chosen.reduce(function (s, m) { return s + unitPrice(m) * qty(m); }, 0));

    modals.forEach(refreshCard);

    var selectedCoupon = isMember ? syncCoupons(gross) : null;
    var pricing = isMember
      ? calculateDiscount({ gross: gross, isMember: true, coupon: selectedCoupon })
      : { gross: gross, bestDiscount: 0, memberBonus: 0, totalDiscount: 0, payable: gross };

    if (countEl) countEl.textContent = cups + " 杯";
    if (totalEl) totalEl.textContent = money(pricing.payable);

    if (originalEl) {
      if (isMember && cups > 0 && pricing.totalDiscount > 0) {
        originalEl.textContent = money(pricing.gross);
        originalEl.hidden = false;
      } else {
        originalEl.hidden = true;
      }
    }
    if (savedEl) {
      if (isMember && cups > 0 && pricing.totalDiscount > 0) {
        savedEl.textContent = "已省 " + money(pricing.totalDiscount);
        savedEl.hidden = false;
      } else {
        savedEl.hidden = true;
      }
    }

    if (drawerSubmitLabelEl) {
      drawerSubmitLabelEl.textContent = (isMember && cups > 0)
        ? "提交订单 · " + money(pricing.payable)
        : "提交订单";
    }

    submitBtns.forEach(function (b) { b.disabled = cups === 0; });
    if (bar) bar.hidden = cups === 0;
    document.body.classList.toggle("has-cart-bar", cups > 0);

    if (listEl) {
      listEl.innerHTML = "";
      chosen.forEach(function (modal) { listEl.appendChild(cartLine(modal)); });
    }
    if (emptyEl) emptyEl.hidden = chosen.length > 0;

    renderUpsell(gross);
    renderBreakdown(cups, pricing);
  }

  if (couponSelect) {
    couponSelect.addEventListener("change", function () {
      couponSelectionMode = "manual";
      renderCart();
    });
  }

  modals.forEach(function (modal) {
    modal.addEventListener("change", function () {
      refreshSubtotal(modal);
      renderCart();
    });
    modal.addEventListener("hidden.bs.modal", function () {
      refreshCard(modal);
      renderCart();
    });

    var add = modal.querySelector("[data-add]");
    if (add) {
      add.addEventListener("click", function () {
        if (qty(modal) === 0) setQty(modal, 1);
        refreshSubtotal(modal);
        if (window.bootstrap && window.bootstrap.Modal) {
          window.bootstrap.Modal.getOrCreateInstance(modal).hide();
        }
        renderCart();
      });
    }

    refreshSubtotal(modal);
  });

  if (clearBtn) {
    clearBtn.addEventListener("click", function () {
      couponSelectionMode = "auto";
      if (couponSelect) couponSelect.value = "";
      modals.forEach(function (m) {
        var sel = m.querySelector("[data-qty]");
        if (sel) {
          sel.value = "0";
          sel.dispatchEvent(new Event("change", { bubbles: true }));
        }
        refreshSubtotal(m);
      });
      renderCart();
    });
  }

  if (bar) bar.hidden = true;          /* 有商品后由 renderCart 显示 */
  document.querySelectorAll("[data-page-submit]").forEach(function (el) {
    el.hidden = true;          /* 有悬浮栏就不再需要页面底部那颗按钮 */
  });

  renderCart();
})();
