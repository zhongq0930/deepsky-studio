/* DeepSky Studio 静态站点：纯前端渲染 data.js 里的 window.DEEPSKY_DATA。
 * 无框架、无 CDN、无构建步骤；导出的 data.json 与 data.js 由
 * `deepsky site export` 生成（只读快照）。
 */
(function () {
  "use strict";

  var TABS = ["overview", "library", "plans", "screening"];

  function empty(tag, text, className) {
    var node = document.createElement(tag || "div");
    node.className = className || "empty";
    node.textContent = text;
    return node;
  }

  function cell(row, text, className) {
    var td = document.createElement("td");
    if (className) td.className = className;
    td.textContent = text === null || text === undefined || text === "" ? "—" : String(text);
    row.appendChild(td);
    return td;
  }

  function table(headers, rows, emptyText) {
    var wrap = document.createElement("div");
    if (!rows.length) {
      wrap.appendChild(empty("div", emptyText));
      return wrap;
    }
    var table = document.createElement("table");
    var thead = document.createElement("thead");
    var headRow = document.createElement("tr");
    headers.forEach(function (header) {
      var th = document.createElement("th");
      th.textContent = header;
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);
    table.appendChild(thead);
    var tbody = document.createElement("tbody");
    rows.forEach(function (cells) {
      var tr = document.createElement("tr");
      cells.forEach(function (item) {
        if (item && typeof item === "object") {
          cell(tr, item.text, item.className);
        } else {
          cell(tr, item);
        }
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

  function tag(text, kind) {
    return { text: text || "—", className: "tag " + (kind || "") };
  }

  function hours(value) {
    if (value === null || value === undefined) return "—";
    return Number(value).toFixed(2) + " h";
  }

  function number(value) {
    if (value === null || value === undefined) return "—";
    return String(value);
  }

  function stamp(value) {
    if (!value) return "—";
    var date = new Date(value);
    if (isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function card(label, value, sub, accent) {
    var box = document.createElement("div");
    box.className = "card" + (accent ? " accent" : "");
    var l = document.createElement("div");
    l.className = "label";
    l.textContent = label;
    var v = document.createElement("div");
    v.className = "value";
    v.textContent = value;
    if (sub) {
      var s = document.createElement("small");
      s.textContent = " " + sub;
      v.appendChild(s);
    }
    box.appendChild(l);
    box.appendChild(v);
    return box;
  }

  function renderMeta(data) {
    var version = document.getElementById("version-pill");
    var updated = document.getElementById("updated-pill");
    var note = document.getElementById("privacy-note");
    if (!data) {
      version.textContent = "版本 —";
      updated.textContent = "数据更新时间 —";
      if (note) note.textContent = "尚未导出数据：运行 deepsky site export";
      return;
    }
    version.textContent = "版本 " + (data.version || "—");
    updated.textContent = "数据更新 " + stamp(data.generated_at);
    if (note) {
      var privacy = data.privacy || {};
      note.textContent = privacy.include_paths
        ? "当前数据包含绝对路径（私有场景）"
        : "默认仅相对路径与聚合，无绝对路径";
    }
  }

  function renderOverview(data) {
    var cards = document.getElementById("overview-cards");
    var progress = document.getElementById("target-progress");
    var artifacts = document.getElementById("artifact-list");
    cards.innerHTML = "";
    progress.innerHTML = "";
    artifacts.innerHTML = "";
    if (!data) {
      cards.appendChild(empty("div", "还没有数据。先整理素材，再运行 deepsky site export，或加 ?demo=1 查看示例。", "empty"));
      return;
    }
    var o = data.overview || {};
    cards.appendChild(card("目标", number(o.targets), null, true));
    cards.appendChild(card("Session", number(o.sessions)));
    cards.appendChild(card("帧", number(o.frames), null, true));
    cards.appendChild(card("通过帧", number(o.accepted)));
    cards.appendChild(card("判废帧", number(o.rejected)));
    cards.appendChild(card("未筛帧", number(o.unscreened)));
    cards.appendChild(card("有效积分", hours(o.effective_hours), null, true));
    cards.appendChild(card("理想缺口", o.gap_hours === null || o.gap_hours === undefined ? "—" : hours(o.gap_hours)));
    cards.appendChild(card("观测夜", number(o.nights), o.last_capture ? "最近 " + o.last_capture : null));
    cards.appendChild(card("筛片待办", number(o.screening_pending), "帧"));

    var targets = (data.targets || []).slice(0, 12);
    if (!targets.length) {
      progress.appendChild(empty("div", "还没有目标进度：导入并通过筛片后会出现在这里。"));
    }
    targets.forEach(function (target) {
      var row = document.createElement("div");
      row.className = "progress-row";
      var head = document.createElement("div");
      head.className = "row-head";
      var name = document.createElement("span");
      name.className = "name";
      name.textContent = target.designation + (target.common_name ? " · " + target.common_name : "");
      var figure = document.createElement("span");
      figure.className = "figure";
      var ideal = target.ideal_hours || 0;
      var done = target.accumulated_hours || 0;
      figure.textContent = hours(done) + " / " + (ideal ? hours(ideal) : "理想待定");
      head.appendChild(name);
      head.appendChild(figure);
      row.appendChild(head);
      var bar = document.createElement("div");
      bar.className = "bar";
      var fill = document.createElement("span");
      fill.style.width = (ideal > 0 ? Math.min(100, (done / ideal) * 100) : 0) + "%";
      bar.appendChild(fill);
      row.appendChild(bar);
      if (target.channels && target.channels.length) {
        var channels = document.createElement("div");
        channels.className = "channels";
        target.channels.forEach(function (channel) {
          var chip = document.createElement("span");
          chip.className = "chip";
          chip.textContent = channel.channel + " " + hours(channel.accumulated_hours) +
            (channel.gap_hours ? "（缺 " + hours(channel.gap_hours) + "）" : "");
          channels.appendChild(chip);
        });
        row.appendChild(channels);
      }
      progress.appendChild(row);
    });

    var rows = (data.artifacts || []).map(function (item) {
      var decision = item.decision;
      var kind = decision === "ACCEPTED" ? "ok" : (decision === "REJECTED" ? "bad" : "");
      return [
        item.target,
        item.kind,
        item.file || "—",
        tag(decision || "未验收", kind),
        item.reviewed_at ? stamp(item.reviewed_at) : "—"
      ];
    });
    artifacts.appendChild(table(["目标", "类型", "文件", "验收", "验收时间"], rows, "还没有登记成品。"));
  }

  function renderLibrary(data) {
    var host = document.getElementById("session-table");
    host.innerHTML = "";
    var sessions = data ? (data.sessions || []) : [];
    if (!sessions.length) {
      host.appendChild(empty("div", "还没有素材：整理/入库后运行 deepsky site export。"));
      return;
    }
    var filterInput = document.getElementById("session-filter");
    function draw(keyword) {
      host.innerHTML = "";
      var needle = (keyword || "").trim().toLowerCase();
      var filtered = sessions.filter(function (item) {
        if (!needle) return true;
        return [item.target, item.device, item.night, item.filter]
          .join(" ").toLowerCase().indexOf(needle) >= 0;
      });
      var rows = filtered.map(function (item) {
        return [
          item.target,
          item.device,
          item.night,
          item.filter,
          item.exposure_s === null || item.exposure_s === undefined ? "—" : item.exposure_s + " s",
          number(item.gain),
          number(item.binning),
          item.frames,
          item.accepted,
          item.rejected,
          item.unscreened,
          hours(item.effective_hours),
          tag(item.screened ? "已筛" : "待筛", item.screened ? "ok" : "warn")
        ];
      });
      host.appendChild(table(
        ["目标", "机身", "天文夜", "滤镜", "曝光", "gain", "bin", "帧", "通过", "判废", "未筛", "有效积分", "筛片"],
        rows, "没有匹配的 session。"));
    }
    filterInput.oninput = function () { draw(filterInput.value); };
    draw("");
  }

  function renderPlans(data) {
    var host = document.getElementById("plan-table");
    host.innerHTML = "";
    var plans = data ? (data.plans || []) : [];
    if (!plans.length) {
      host.appendChild(empty("div", "当前没有活跃计划：运行 deepsky plan --apply 生成后重新导出。"));
      return;
    }
    var rows = plans.map(function (slot) {
      var status = slot.status || "—";
      var kind = status === "DONE" ? "ok" : (status === "PARTIAL" ? "warn" : "");
      return [
        slot.night,
        slot.device,
        slot.target,
        slot.filter,
        tag(status, kind),
        slot.planned_minutes === null || slot.planned_minutes === undefined ? "—" : slot.planned_minutes + " min",
        (slot.start_utc || "—") + " → " + (slot.end_utc || "—"),
        slot.max_alt_deg === null || slot.max_alt_deg === undefined ? "—" : slot.max_alt_deg + "°"
      ];
    });
    host.appendChild(table(["夜", "机身", "目标", "滤镜", "状态", "计划时长", "UTC 时段", "最高高度"], rows, ""));
  }

  function renderScreening(data) {
    var host = document.getElementById("screening-table");
    var contract = document.getElementById("csv-contract");
    host.innerHTML = "";
    contract.innerHTML = "";
    var screening = data ? (data.screening || {}) : {};
    var pending = screening.pending_sessions || [];
    if (!data) {
      host.appendChild(empty("div", "没有数据。"));
    } else if (!pending.length) {
      host.appendChild(empty("div", "没有待筛 session：所有帧都有外部筛片结论。"));
    } else {
      var rows = pending.map(function (item) {
        return [item.target, item.night, item.device, item.filter, item.frames, item.unscreened];
      });
      host.appendChild(table(["目标", "天文夜", "机身", "滤镜", "帧", "未筛"], rows, ""));
    }
    var csv = screening.csv_contract || {};
    var fields = [
      ["文件列", (csv.file_column || []).join(" / ")],
      ["判定列", (csv.status_column || []).join(" / ")],
      ["原因列", (csv.reason_column || []).join(" / ")],
      ["通过值", (csv.accepted_tokens || []).join(" / ")],
      ["判废值", (csv.rejected_tokens || []).join(" / ")]
    ];
    if (!data) {
      contract.appendChild(empty("div", "导出后显示 CSV 契约。"));
      return;
    }
    fields.forEach(function (pair) {
      var line = document.createElement("div");
      line.className = "line";
      var label = document.createElement("b");
      label.textContent = pair[0];
      var value = document.createElement("span");
      value.textContent = pair[1] || "—";
      line.appendChild(label);
      line.appendChild(value);
      contract.appendChild(line);
    });
  }

  function bindTabs() {
    var buttons = document.querySelectorAll(".tab");
    buttons.forEach(function (button) {
      button.addEventListener("click", function () {
        var name = button.getAttribute("data-tab");
        if (TABS.indexOf(name) < 0) return;
        buttons.forEach(function (other) { other.classList.remove("is-active"); });
        button.classList.add("is-active");
        TABS.forEach(function (tab) {
          var panel = document.getElementById("panel-" + tab);
          if (panel) panel.classList.toggle("is-active", tab === name);
        });
      });
    });
  }

  function boot() {
    var data = window.DEEPSKY_DATA || null;
    var notice = document.getElementById("notice");
    if (!data && notice) {
      notice.hidden = false;
      notice.textContent = "未找到 data.js：先运行 deepsky site export（或加 ?demo=1 查看示例数据）。";
    }
    renderMeta(data);
    renderOverview(data);
    renderLibrary(data);
    renderPlans(data);
    renderScreening(data);
    bindTabs();
  }

  if (document.readyState === "complete") {
    boot();
  } else {
    window.addEventListener("load", boot);
  }
})();
