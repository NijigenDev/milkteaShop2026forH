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

  var C = {
    primary: "#146b56",
    container: "rgba(20, 107, 86, .20)",
    hover: "rgba(20, 107, 86, .32)",
    variant: "#dfeee8",
    ink: "#14201b",
    muted: "#43564d"
  };

  Chart.defaults.font.family = "Roboto, 'Microsoft YaHei', sans-serif";
  Chart.defaults.font.size = 12;
  Chart.defaults.color = C.muted;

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
            borderColor: C.primary,
            backgroundColor: C.primary,
            borderWidth: 2,
            tension: 0.35,
            spanGaps: false, // 缺口处不连线（数据里那些 None）
            pointRadius: 3,
            pointBackgroundColor: "#fff",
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
          tooltip: {
            filter: function (item) { // 占位标签（None）不弹提示
              return item.parsed.y !== null;
            }
          }
        },
        scales: {
          y: {
            position: "left",
            beginAtZero: true,
            grid: { color: C.variant },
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
              color: function (ctx) { // 断档占位标签用浅色
                var label = ctx && ctx.tick ? String(ctx.tick.label || "") : "";
                return label.indexOf("~") >= 0 ? "#a8c2b7" : C.muted;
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
          tooltip: {
            callbacks: {
              afterLabel: function (item) {
                return "销售额 ¥" + data.top.amount[item.dataIndex].toFixed(2);
              }
            }
          }
        },
        scales: {
          x: { beginAtZero: true, grid: { color: C.variant }, title: { display: true, text: "杯数" } },
          y: { grid: { display: false } }
        }
      }
    });
  }
})();
