"use strict";

(function () {
  if (typeof Chart === "undefined") {
    return; // 没加载成功就保持表格，不报错
  }

  var dataEl = document.getElementById("manager-charts-data");
  if (!dataEl) {
    return;
  }

  var data;
  try {
    data = JSON.parse(dataEl.textContent || "");
  } catch (_err) {
    return;
  }

  if (!data || typeof data !== "object") {
    return;
  }

  var rootStyle = window.getComputedStyle(document.documentElement);
  function cssToken(name, fallback) {
    var value = rootStyle.getPropertyValue(name);
    value = value ? value.trim() : "";
    return value || fallback;
  }
  var primaryRgb = cssToken("--md-primary-rgb", "20, 107, 86");
  var C = {
    primary: cssToken("--md-primary", "currentColor"),
    container: "rgba(" + primaryRgb + ", .45)",
    hover: "rgba(" + primaryRgb + ", .65)",
    amber: cssToken("--brand-amber", "currentColor"),
    grid: cssToken("--md-outline-variant", "transparent"),
    inverseSurface: cssToken("--md-inverse-surface", "currentColor"),
    inverseOnSurface: cssToken("--md-inverse-on-surface", "currentColor"),
    ink: cssToken("--md-on-surface", "currentColor"),
    muted: cssToken("--md-on-surface-variant", "currentColor"),
    surface: cssToken("--md-surface", "transparent"),
    gapTick: cssToken("--md-chart-gap-tick", "currentColor")
  };

  Chart.defaults.font.family = "'Roboto', 'PingFang SC', 'Hiragino Sans GB', 'Noto Sans SC', 'Microsoft YaHei', 'Segoe UI', sans-serif";
  Chart.defaults.font.size = 12;
  Chart.defaults.color = C.muted;

  var tooltipBase = {
    backgroundColor: C.inverseSurface,
    titleColor: C.inverseOnSurface,
    bodyColor: C.inverseOnSurface,
    borderColor: C.grid,
    borderWidth: 1,
    padding: 10,
    cornerRadius: 10
  };

  var trend = document.getElementById("trendChart");
  if (trend && data.trend && Array.isArray(data.trend.labels) && data.trend.labels.length) {
    new Chart(trend, {
      data: {
        labels: data.trend.labels,
        datasets: [
          {
            type: "bar",
            label: "实收（元）",
            data: data.trend.net,
            backgroundColor: C.container,
            hoverBackgroundColor: C.hover,
            borderColor: C.primary,
            borderWidth: 1,
            borderRadius: 6,
            maxBarThickness: 34,
            yAxisID: "y"
          },
          {
            type: "line",
            label: "订单数",
            data: data.trend.orders,
            borderColor: C.amber,
            backgroundColor: C.amber,
            borderWidth: 2.25,
            tension: 0.35,
            spanGaps: false, // 缺口处不连线（数据里那些 None）
            pointRadius: 3.5,
            pointHoverRadius: 5,
            pointBackgroundColor: C.surface,
            pointBorderColor: C.amber,
            pointBorderWidth: 2,
            yAxisID: "y1"
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { position: "bottom", labels: { usePointStyle: true, boxWidth: 8 } },
          tooltip: Object.assign({}, tooltipBase, {
            filter: function (item) { // 占位标签（None）不弹提示
              return item.parsed.y !== null;
            }
          })
        },
        scales: {
          y: {
            position: "left",
            beginAtZero: true,
            grid: { color: C.grid },
            title: { display: true, text: "实收（元）" }
          },
          y1: {
            position: "right",
            beginAtZero: true,
            grid: { display: false },
            title: { display: true, text: "订单数" }
          },
          x: {
            grid: { display: false },
            ticks: {
              color: function (ctx) { // 断档占位标签用低权重但达标 AA 的语义色
                var label = ctx && ctx.tick ? String(ctx.tick.label || "") : "";
                return label.indexOf("~") >= 0 ? C.gapTick : C.muted;
              }
            }
          }
        }
      }
    });
  }

  var top = document.getElementById("topChart");
  if (top && data.top && Array.isArray(data.top.labels) && data.top.labels.length) {
    new Chart(top, {
      type: "bar",
      data: {
        labels: data.top.labels,
        datasets: [{
          label: "杯数",
          data: data.top.cups,
          backgroundColor: C.container,
          hoverBackgroundColor: C.hover,
          borderColor: C.primary,
          borderWidth: 1,
          borderRadius: 6
        }]
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: Object.assign({}, tooltipBase, {
            callbacks: {
              afterLabel: function (item) {
                return "销售额 ¥" + data.top.amount[item.dataIndex].toFixed(2);
              }
            }
          })
        },
        scales: {
          x: { beginAtZero: true, grid: { color: C.grid }, title: { display: true, text: "杯数" } },
          y: { grid: { display: false } }
        }
      }
    });
  }
})();
