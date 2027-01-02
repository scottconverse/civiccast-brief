(function () {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var POLL_MS = 30000;
  var FETCH_TIMEOUT_MS = 8000;
  var DAY_MS = 86400000;
  var NOT_CONNECTED_FALLBACK = "Not connected - needs a read-only Cloudflare key (see docs)";

  var snapshot = null;
  var ageBaseSeconds = 0;
  var ageBaseAt = Date.now();
  var stale = false;
  var fetchInFlight = false;

  function byId(id) {
    return document.getElementById(id);
  }

  function obj(value) {
    return value && typeof value === "object" && !Array.isArray(value) ? value : {};
  }

  function list(value) {
    return Array.isArray(value) ? value : [];
  }

  function numeric(value, fallback) {
    if (value === null || value === undefined || value === "" || typeof value === "boolean") {
      return fallback;
    }
    var number = Number(value);
    return Number.isFinite(number) ? number : fallback;
  }

  function clear(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
    return node;
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgNode(tag, attrs, text) {
    var node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        if (attrs[key] !== null && attrs[key] !== undefined) {
          node.setAttribute(key, String(attrs[key]));
        }
      });
    }
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function setText(id, text) {
    var node = byId(id);
    if (node) node.textContent = text === null || text === undefined ? "—" : String(text);
  }

  function parseDate(value) {
    if (!value) return null;
    var text = String(value);
    if (/^\d{4}-\d{2}-\d{2}$/.test(text)) text += "T12:00:00";
    var date = new Date(text);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  function formatMoment(value, includeTime) {
    var date = parseDate(value);
    if (!date) return "—";
    var options = { month: "short", day: "numeric" };
    if (includeTime) {
      options.hour = "2-digit";
      options.minute = "2-digit";
    }
    return date.toLocaleString(undefined, options);
  }

  function formatDateOnly(value) {
    var date = parseDate(value);
    if (!date) return "—";
    return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  function formatClock(date) {
    return date.toLocaleTimeString(undefined, { hour12: false });
  }

  function formatNumber(value) {
    var number = numeric(value, 0);
    return Math.round(number).toLocaleString("en-US");
  }

  function formatCompact(value) {
    var number = numeric(value, 0);
    var abs = Math.abs(number);
    if (abs >= 1000000) return (number / 1000000).toFixed(abs >= 10000000 ? 1 : 2) + "M";
    if (abs >= 1000) return (number / 1000).toFixed(abs >= 100000 ? 0 : 1) + "k";
    return String(Math.round(number));
  }

  function formatPercent(value) {
    var number = numeric(value, null);
    if (number === null) return "—";
    var rounded = Math.round(number * 10) / 10;
    return (Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1)) + "%";
  }

  function formatSeconds(value) {
    var seconds = numeric(value, null);
    if (seconds === null) return "—";
    if (seconds < 60) {
      var one = Math.round(seconds * 10) / 10;
      return (Number.isInteger(one) ? String(one) : one.toFixed(1)) + " s";
    }
    if (seconds < 3600) {
      var minutes = Math.floor(seconds / 60);
      var rest = Math.round(seconds % 60);
      return minutes + "m " + String(rest).padStart(2, "0") + "s";
    }
    var hours = Math.floor(seconds / 3600);
    var mins = Math.floor((seconds % 3600) / 60);
    return hours + "h " + String(mins).padStart(2, "0") + "m";
  }

  function formatBytes(value) {
    var bytes = numeric(value, 0);
    if (bytes >= 1099511627776) return (bytes / 1099511627776).toFixed(2) + " TB";
    if (bytes >= 1073741824) return (bytes / 1073741824).toFixed(2) + " GB";
    if (bytes >= 1048576) return (bytes / 1048576).toFixed(1) + " MB";
    if (bytes >= 1024) return (bytes / 1024).toFixed(1) + " KB";
    return Math.round(bytes) + " B";
  }

  function formatAgeHours(value) {
    var hours = numeric(value, null);
    if (hours === null) return "—";
    if (hours < 48) return (Math.round(hours * 10) / 10) + " h";
    var days = Math.floor(hours / 24);
    var rest = Math.round(hours % 24);
    return days + "d " + rest + "h";
  }

  function formatUpdated(seconds) {
    var whole = Math.max(0, Math.floor(seconds));
    if (whole < 60) return whole + "s";
    if (whole < 3600) return Math.floor(whole / 60) + "m";
    if (whole < 86400) {
      var hours = Math.floor(whole / 3600);
      var minutes = Math.floor((whole % 3600) / 60);
      return hours + "h " + minutes + "m";
    }
    return Math.floor(whole / 86400) + "d";
  }

  function countdown(value) {
    var date = parseDate(value);
    if (!date) return "";
    var ms = date.getTime() - Date.now();
    if (ms <= 0) return "due now";
    var totalMinutes = Math.floor(ms / 60000);
    if (totalMinutes < 1) return "in under 1m";
    var days = Math.floor(totalMinutes / 1440);
    var hours = Math.floor((totalMinutes % 1440) / 60);
    var minutes = totalMinutes % 60;
    if (days > 0) return "in " + days + "d " + hours + "h";
    if (hours > 0) return "in " + hours + "h " + minutes + "m";
    return "in " + minutes + "m";
  }

  function titleCase(value) {
    var text = String(value || "").trim();
    if (!text) return "";
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  function calmState(tone, glyph, text) {
    var box = el("div", "calm-state" + (tone ? " " + tone : ""));
    box.appendChild(el("span", "status-glyph", glyph));
    box.appendChild(el("span", null, text));
    return box;
  }

  function appendLine(container, label, value, className) {
    var line = el("div", "city-line");
    line.appendChild(el("span", "city-label", label));
    line.appendChild(el("span", "city-value" + (className ? " " + className : ""), value));
    container.appendChild(line);
    return line;
  }

  function setStale(isStale, message) {
    stale = isStale;
    var banner = byId("stale-banner");
    if (banner) banner.hidden = !isStale;
    if (message) setText("stale-text", message);
    updateLiveClock();
  }

  function updateLiveClock() {
    var now = new Date();
    setText("clock", formatClock(now));

    if (!snapshot) {
      setText("freshness", stale ? "stale" : "starting");
      var idleFresh = byId("freshness");
      if (idleFresh) idleFresh.className = "freshness" + (stale ? " stale" : "");
      return;
    }

    if (snapshot.ready === false) {
      setText("freshness", "collecting");
      var pendingFresh = byId("freshness");
      if (pendingFresh) pendingFresh.className = "freshness";
      setText("next-run", "Checking schedule");
      return;
    }

    var age = ageBaseSeconds + Math.max(0, (Date.now() - ageBaseAt) / 1000);
    var label = "updated " + formatUpdated(age) + " ago";
    var freshNode = byId("freshness");
    if (freshNode) {
      freshNode.textContent = stale ? "stale · " + label : label;
      freshNode.className = "freshness" + (stale ? " stale" : "");
    }

    var nextRun = snapshot.next_run;
    if (!nextRun || !nextRun.at) {
      setText(
        "next-run",
        snapshot.next_run_note === "No enabled weekly runs" ? "No enabled weekly runs" : "No scheduled run found"
      );
    } else {
      var place = nextRun.city || nextRun.task || "Task";
      if (nextRun.kind === "weekly") place = titleCase(String(place).toLowerCase());
      setText("next-run", place + " · " + countdown(nextRun.at));
    }
  }

  function renderOverall(data) {
    var overall = obj(data.overall);
    var level = overall.level === "green" || overall.level === "red" ? overall.level : "amber";
    var reason = overall.reason || "Status collected";
    if (data.ready === false) {
      level = "amber";
      reason = "Collecting status data";
    }
    var node = byId("overall");
    if (node) node.dataset.level = level;
    setText("overall-reason", reason);
    setText("machine-name", data.machine_name || "Unknown");
  }

  function renderProblems(data) {
    var container = clear(byId("problems-list"));
    var pill = byId("problem-count");
    var problems = list(data.problems);

    if (data.ready === false) {
      container.appendChild(calmState("amber", "…", "Waiting for the first check…"));
      if (pill) {
        pill.textContent = "Checking";
        pill.className = "count-pill amber";
      }
      return;
    }

    if (data.problems_available === false) {
      container.appendChild(calmState("amber", "!", "Problem check unavailable"));
      if (pill) {
        pill.textContent = "Unavailable";
        pill.className = "count-pill amber";
      }
      return;
    }

    if (!problems.length) {
      container.appendChild(calmState("good", "✓", "No problems"));
      if (pill) {
        pill.textContent = "0 open";
        pill.className = "count-pill green";
      }
      return;
    }

    var hasRed = false;
    problems.forEach(function (problem) {
      var severity = problem && problem.severity === "amber" ? "amber" : "red";
      if (severity === "red") hasRed = true;
      var row = el("div", "problem-row" + (severity === "amber" ? " amber" : ""));
      row.appendChild(el("span", "severity-badge", severity === "amber" ? "AMBER" : "RED"));
      var copy = el("div", "problem-copy");
      copy.appendChild(
        el("div", "problem-message", problem && problem.message ? problem.message : "Unknown problem")
      );
      if (problem && problem.reason) {
        copy.appendChild(el("div", "problem-reason", problem.reason));
      }
      if (problem && problem.evidence) {
        copy.appendChild(el("div", "problem-evidence", problem.evidence));
      }
      row.appendChild(copy);
      container.appendChild(row);
    });

    if (pill) {
      pill.textContent = problems.length + " open";
      pill.className = "count-pill " + (hasRed ? "red" : "amber");
    }
  }

  function cityRoundupStatus(city) {
    var item = obj(city.roundup_item);
    var roundup = obj(city.roundup);
    var itemStatus = String(item.status || "");
    if (itemStatus === "held") return { text: "Held for review", tone: "warn", title: item.title || "" };
    if (itemStatus === "review") return { text: "In review", tone: "warn", title: item.title || "" };
    if (itemStatus === "published") return { text: "Published", tone: "ok", title: item.title || "" };
    if (itemStatus === "killed") return { text: "Killed", tone: "muted", title: item.title || "" };

    var status = String(roundup.status || "");
    if (status === "done") {
      var count = numeric(roundup.meetings, 0);
      return { text: "Done" + (count ? " · " + count + " meetings" : ""), tone: "ok", title: "" };
    }
    if (status === "failed") return { text: "Failed", tone: "bad", title: roundup.error || "" };
    if (status === "pending") return { text: "Pending", tone: "warn", title: "" };
    if (status === "off") return { text: "Off", tone: "muted", title: "" };
    if (status === "not_made") return { text: "Not made", tone: "muted", title: "" };
    if (status === "none") return { text: "None", tone: "muted", title: "" };
    return { text: "—", tone: "muted", title: "" };
  }

  function cityRunText(city) {
    var run = obj(city.last_run);
    if (city.logs_error) return { text: "Logs unreadable", tone: "warn", title: city.logs_error };
    if (!run.started_at && !run.status) return { text: "—", tone: "muted", title: "" };
    var when = formatMoment(run.started_at, true);
    var status = String(run.status || "unknown");
    if (status === "ok") return { text: when + " · OK", tone: "ok", title: run.log || "" };
    if (status === "failed") {
      var code = run.exit_code;
      return {
        text: when + " · Failed" + (code !== null && code !== undefined ? " (exit " + code + ")" : ""),
        tone: "bad",
        title: run.log || ""
      };
    }
    if (status === "running") return { text: when + " · Running", tone: "warn", title: run.log || "" };
    return { text: when + " · Did not finish", tone: "warn", title: run.log || "" };
  }

  function citySiteText(city) {
    var site = obj(city.site);
    if (!site.available) return { text: "Unavailable", tone: "muted", title: site.error || "" };
    if (site.ok) {
      var ms = numeric(site.ms, null);
      return {
        text: "Up" + (ms !== null ? " · " + Math.round(ms) + " ms" : ""),
        tone: "ok",
        title: site.url || ""
      };
    }
    var status = site.status_code;
    return {
      text: status ? "Down · HTTP " + status : "Down · unreachable",
      tone: "bad",
      title: site.url || site.error || ""
    };
  }

  function cityOverallPill(city) {
    if (!city.available) return { text: "Unavailable", className: "muted" };
    var run = obj(city.last_run);
    var site = obj(city.site);
    var item = obj(city.roundup_item);
    var roundup = obj(city.roundup);
    if (site.available && !site.ok) return { text: "Site down", className: "bad" };
    if (String(run.status || "") === "failed") return { text: "Run failed", className: "bad" };
    if (city.last_deploy && city.last_deploy.ok === false) return { text: "Deploy failed", className: "bad" };
    if (String(roundup.status || "") === "failed") return { text: "Roundup failed", className: "bad" };
    if (city.logs_error || String(run.status || "") === "unknown") return { text: "Run unknown", className: "warn" };
    if (city.desk_error) return { text: "Desk unreadable", className: "warn" };
    if (String(item.status || "") === "held") return { text: "Held", className: "warn" };
    if (String(item.status || "") === "review") return { text: "Review", className: "warn" };
    if (String(run.status || "") === "running") return { text: "Running", className: "warn" };
    if (String(run.status || "") === "ok") return { text: "OK", className: "" };
    return { text: "Ready", className: "muted" };
  }

  function cityTask(data, city) {
    var tasks = obj(obj(data.health).tasks);
    var items = list(tasks.items);
    var wanted = [];
    if (city.name) wanted.push(("CivicCast Brief weekly (" + city.name + ")").toLowerCase());
    if (city.slug) wanted.push(("CivicCast Brief weekly (" + city.slug + ")").toLowerCase());
    for (var i = 0; i < items.length; i += 1) {
      var task = obj(items[i]);
      if (wanted.indexOf(String(task.name || "").toLowerCase()) !== -1) return task;
    }
    return null;
  }

  function numOrDash(value) {
    var number = numeric(value, null);
    return number === null ? "—" : formatNumber(number);
  }

  function renderCities(data) {
    var grid = clear(byId("cities-grid"));
    var cities = list(data.cities);
    if (data.ready === false) {
      if (!cities.length) {
        grid.appendChild(calmState("calm", "…", "Collecting…"));
        return;
      }
      cities.forEach(function (city) {
        var card = el("article", "city-card collecting");
        var head = el("div", "city-head");
        var title = el("div");
        title.appendChild(el("div", "city-name", city.name || city.slug || "City"));
        title.appendChild(el("div", "city-folder", "waiting for the first check"));
        head.appendChild(title);
        head.appendChild(el("span", "city-pill muted", "Checking"));
        card.appendChild(head);
        card.appendChild(calmState("calm", "…", "Collecting…"));
        grid.appendChild(card);
      });
      return;
    }
    if (!cities.length) {
      grid.appendChild(calmState("amber", "!", "City data unavailable"));
      return;
    }

    cities.forEach(function (city) {
      var card = el("article", "city-card" + (city.available ? "" : " unavailable"));
      var task = cityTask(data, city);
      var taskInstalled = Boolean(task && task.installed === true);
      var taskDisabled = taskInstalled && task.state === "Disabled";
      var head = el("div", "city-head");
      var title = el("div");
      title.appendChild(el("div", "city-name", city.name || city.slug || "City"));
      var folderText = "folder status unknown";
      if (city.latest_week) folderText = "week of " + formatMoment(city.latest_week, false);
      else if (city.folder_exists === true) folderText = "weekly folder";
      else if (city.folder_exists === false) folderText = "folder missing";
      title.appendChild(el("div", "city-folder", folderText));
      var pillInfo = cityOverallPill(city);
      var pill = el("span", "city-pill" + (pillInfo.className ? " " + pillInfo.className : ""), pillInfo.text);
      if (city.error) pill.title = city.error;
      head.appendChild(title);
      head.appendChild(pill);
      card.appendChild(head);

      if (!city.available) {
        card.appendChild(calmState("amber", "!", "Run data unavailable" + (city.error ? " · " + city.error : "")));
        if (taskDisabled) {
          var disabledLines = el("div", "city-grid-lines");
          appendLine(disabledLines, "Next run", "Task disabled", "muted");
          card.appendChild(disabledLines);
        }
      } else {
        var lines = el("div", "city-grid-lines");
        var run = cityRunText(city);
        var runLine = appendLine(lines, "Last run", run.text, run.tone);
        if (run.title) runLine.title = run.title;

        var next = obj(city.next_run);
        var nextText = "—";
        var nextTone = "muted";
        if (taskDisabled) {
          nextText = "Task disabled";
        } else if (taskInstalled && next.at) {
          nextText = formatMoment(next.at, true);
          nextTone = "";
        }
        appendLine(lines, "Next run", nextText, nextTone);

        appendLine(
          lines,
          "This week",
          numOrDash(city.meetings_found) + " found · " + numOrDash(city.meetings_built) + " built",
          numeric(city.meetings_found, 0) > 0 ? "" : "muted"
        );

        var roundup = cityRoundupStatus(city);
        var roundupLine = appendLine(lines, "Roundup", roundup.text, roundup.tone);
        if (roundup.title) roundupLine.title = roundup.title;

        var deploy = obj(city.last_deploy);
        appendLine(
          lines,
          "Last deploy",
          deploy.at ? formatMoment(deploy.at, true) + (deploy.ok === false ? " · Failed" : "") : "—",
          deploy.at ? (deploy.ok === false ? "bad" : "ok") : "muted"
        );

        var site = citySiteText(city);
        var siteLine = appendLine(lines, "Site", site.text, site.tone);
        if (site.title) siteLine.title = site.title;

        appendLine(lines, "Last episode", formatMoment(city.last_episode_date, false), city.last_episode_date ? "" : "muted");
        card.appendChild(lines);

        var items = obj(city.items);
        var itemGrid = el("div", "city-items");
        [
          ["published", "Published", numeric(items.published, 0)],
          ["held", "Held", numeric(items.held, 0)],
          ["review", "In review", numeric(items.review, 0)]
        ].forEach(function (entry) {
          var cell = el("div", "city-item " + entry[0]);
          cell.appendChild(el("strong", null, formatNumber(entry[2])));
          cell.appendChild(el("span", null, entry[1]));
          itemGrid.appendChild(cell);
        });
        card.appendChild(itemGrid);
      }
      grid.appendChild(card);
    });
  }

  function eventColor(event) {
    if (event.ok === false) return "#ff6673";
    if (event.kind === "deploy") return "#a991ff";
    if (event.kind === "backup") return "#58a6ff";
    return "#52d7ff";
  }

  function timelineTickDate(now, offset) {
    return new Date(now.getTime() + offset * DAY_MS).toLocaleDateString(undefined, {
      month: "short",
      day: "numeric"
    });
  }

  function renderTimelineGroup(heading, events, emptyText) {
    var group = el("div", "timeline-group");
    group.appendChild(el("h3", null, heading));
    var ul = el("ul", "timeline-list");
    if (!events.length) {
      ul.appendChild(el("li", "timeline-chip", emptyText));
    } else {
      events.forEach(function (event) {
        var chip = el("li", "timeline-chip " + (event.ok === false ? "fail" : "ok"));
        var dotClass = event.kind === "deploy" ? "deploy" : (event.kind === "backup" ? "backup" : "run");
        chip.appendChild(el("span", "legend-dot " + dotClass));
        chip.appendChild(el("span", "time", formatMoment(event.at, true)));
        chip.appendChild(el("span", null, event.label || titleCase(event.kind || "event") + (event.ok === false ? " · failed" : "")));
        ul.appendChild(chip);
      });
    }
    group.appendChild(ul);
    return group;
  }

  function renderTimeline(data) {
    var container = clear(byId("timeline-content"));
    var timeline = obj(data.timeline);
    if (timeline.available === false) {
      container.appendChild(calmState("amber", "!", "Timeline unavailable"));
      return;
    }

    var past = list(timeline.past);
    var future = list(timeline.future);
    var now = parseDate(data.server_time) || new Date();
    var pastStart = now.getTime() - 7 * DAY_MS;
    var nowMs = now.getTime();
    var futureEnd = nowMs + 7 * DAY_MS;

    var wrap = el("div", "timeline-svg-wrap");
    var svg = svgNode("svg", {
      viewBox: "0 0 1120 116",
      class: "timeline-svg",
      role: "img",
      "aria-label": "Activity timeline from seven days ago through seven days ahead"
    });

    svg.appendChild(svgNode("line", {
      x1: 48, y1: 54, x2: 1072, y2: 54, stroke: "#27536b", "stroke-width": 1
    }));

    for (var day = -7; day <= 7; day += 1) {
      var x = 560 + (day / 7) * 512;
      svg.appendChild(svgNode("line", {
        x1: x.toFixed(1), y1: 48, x2: x.toFixed(1), y2: 60,
        stroke: day === 0 ? "#52d7ff" : "#23475d", "stroke-width": day === 0 ? 2 : 1
      }));
      if (day === -7 || day === -4 || day === -1 || day === 0 || day === 1 || day === 4 || day === 7) {
        var anchor = day === -7 ? "start" : (day === 7 ? "end" : "middle");
        svg.appendChild(svgNode("text", {
          x: x.toFixed(1), y: 104, "text-anchor": anchor, class: "chart-axis-label",
          fill: day === 0 ? "#52d7ff" : "#7494a6"
        }, day === 0 ? "NOW" : timelineTickDate(now, day)));
      }
    }

    svg.appendChild(svgNode("line", {
      x1: 560, y1: 14, x2: 560, y2: 90, stroke: "#52d7ff", "stroke-width": 1,
      "stroke-dasharray": "4 5", opacity: 0.65
    }));
    svg.appendChild(svgNode("text", {
      x: 560, y: 12, "text-anchor": "middle", fill: "#52d7ff",
      "font-size": 9, "font-weight": 700, "letter-spacing": "1px"
    }, "NOW"));

    past.forEach(function (event, index) {
      var at = parseDate(event && event.at);
      if (!at || at.getTime() < pastStart || at.getTime() > nowMs) return;
      var fraction = (at.getTime() - pastStart) / (nowMs - pastStart);
      var markerX = 48 + Math.max(0, Math.min(1, fraction)) * 512;
      var markerY = 54 + ((index % 3) - 1) * 9;
      var marker = svgNode("circle", {
        cx: markerX.toFixed(1), cy: markerY, r: 4.4, fill: eventColor(event),
        stroke: "#06101a", "stroke-width": 1.5
      });
      marker.appendChild(svgNode("title", null,
        (event.label || titleCase(event.kind)) + " — " + formatMoment(event.at, true) + (event.ok === false ? " (failed)" : "")
      ));
      svg.appendChild(marker);
    });

    future.forEach(function (event) {
      var at = parseDate(event && event.at);
      if (!at || at.getTime() < nowMs || at.getTime() > futureEnd) return;
      var fraction = (at.getTime() - nowMs) / (futureEnd - nowMs);
      var markerX = 560 + Math.max(0, Math.min(1, fraction)) * 512;
      var marker = svgNode("circle", {
        cx: markerX.toFixed(1), cy: 54, r: 4.6, fill: "#47e39a",
        stroke: "#06101a", "stroke-width": 1.5
      });
      marker.appendChild(svgNode("title", null,
        (event.label || "Scheduled run") + " — " + formatMoment(event.at, true)
      ));
      svg.appendChild(marker);
    });

    wrap.appendChild(svg);
    container.appendChild(wrap);

    var eventsWrap = el("div", "timeline-events");
    eventsWrap.appendChild(renderTimelineGroup("Last 7 days", past.slice().sort(function (a, b) {
      return (parseDate(b.at) || 0) - (parseDate(a.at) || 0);
    }).slice(0, 10), "No runs, deploys or backups in the last 7 days"));
    eventsWrap.appendChild(renderTimelineGroup("Next 7 days", future.slice().sort(function (a, b) {
      return (parseDate(a.at) || 0) - (parseDate(b.at) || 0);
    }), "No scheduled runs in the next 7 days"));
    container.appendChild(eventsWrap);
  }

  function sparkline(series, color, maxValue, ariaLabel, className) {
    var values = [];
    list(series).forEach(function (row) {
      var value = numeric(row && row.v, null);
      if (value !== null) values.push(value);
    });
    if (!values.length) return null;

    var width = 120;
    var height = 30;
    var max = numeric(maxValue, null);
    if (max === null) max = Math.max.apply(null, values.concat([1]));
    if (max <= 0) max = 1;
    var points = values.map(function (value, index) {
      var x = values.length === 1 ? 60 : 2 + (index / (values.length - 1)) * 116;
      var y = height - 3 - (Math.max(0, Math.min(max, value)) / max) * (height - 6);
      return x.toFixed(1) + "," + y.toFixed(1);
    });
    var svg = svgNode("svg", {
      viewBox: "0 0 " + width + " " + height,
      preserveAspectRatio: "none",
      class: className || "sparkline",
      role: "img",
      "aria-label": ariaLabel || "24 hour trend"
    });
    if (points.length === 1) {
      var flatY = points[0].split(",")[1];
      points = ["2," + flatY, "118," + flatY];
    }
    svg.appendChild(svgNode("polyline", {
      points: points.join(" "),
      fill: "none",
      stroke: color,
      "stroke-width": 2,
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
      "vector-effect": "non-scaling-stroke"
    }));
    return svg;
  }

  function metricTone(key, value) {
    if (value === null) return "";
    if (key === "gpu_temp") return value >= 85 ? "red" : (value >= 75 ? "amber" : "");
    if (key === "disk_c" || key === "disk_f") return value < 10 ? "red" : (value < 20 ? "amber" : "green");
    if (key === "cpu" || key === "ram") return value >= 92 ? "red" : (value >= 80 ? "amber" : "green");
    if (key === "gpu_util" || key === "vram") return value >= 92 ? "red" : (value >= 80 ? "amber" : "");
    return "";
  }

  function renderMachine(data) {
    var container = clear(byId("machine-content"));
    var machine = obj(data.machine);
    if (machine.available === false) {
      container.appendChild(calmState("amber", "!", machine.error || "Machine metrics unavailable"));
      return;
    }

    var cpu = obj(machine.cpu);
    var ram = obj(machine.ram);
    var gpu = obj(machine.gpu);
    var disk = obj(machine.disk);
    var diskC = obj(disk.c);
    var diskF = obj(disk.f);
    var spark = obj(machine.sparklines);

    var gpuAvailable = gpu.available === true;
    var gpuName = gpuAvailable ? String(gpu.name || "NVIDIA GPU") : "Unavailable";
    var metrics = [
      {
        key: "cpu", label: "CPU", value: numeric(cpu.percent, null), max: 100,
        display: formatPercent(cpu.percent), sub: "whole machine",
        series: spark.cpu, color: "#52d7ff"
      },
      {
        key: "ram", label: "RAM", value: numeric(ram.percent, null), max: 100,
        display: formatPercent(ram.percent),
        sub: ram.used_gb !== undefined ? numeric(ram.used_gb, 0).toFixed(1) + " / " + numeric(ram.total_gb, 0).toFixed(1) + " GB" : "Unavailable",
        series: spark.ram, color: "#58a6ff"
      },
      {
        key: "gpu_util", label: "GPU util", value: gpuAvailable ? numeric(gpu.utilization, null) : null, max: 100,
        display: gpuAvailable ? formatPercent(gpu.utilization) : "—",
        sub: gpuName, series: spark.gpu_util, color: "#a991ff"
      },
      {
        key: "vram", label: "VRAM", value: gpuAvailable ? numeric(gpu.vram_percent, null) : null, max: 100,
        display: gpuAvailable ? formatPercent(gpu.vram_percent) : "—",
        sub: gpuAvailable && gpu.vram_total_gb !== undefined
          ? numeric(gpu.vram_used_gb, 0).toFixed(1) + " / " + numeric(gpu.vram_total_gb, 0).toFixed(1) + " GB"
          : "Unavailable",
        series: spark.vram, color: "#a991ff"
      },
      {
        key: "gpu_temp", label: "GPU temp", value: gpuAvailable ? numeric(gpu.temperature_c, null) : null, max: 100,
        display: gpuAvailable && gpu.temperature_c !== null && gpu.temperature_c !== undefined ? Math.round(numeric(gpu.temperature_c, 0)) + "°C" : "—",
        sub: "shared GPU total", series: spark.gpu_temp, color: "#ffc857"
      },
      {
        key: "disk_c", label: "Disk C free", value: diskC.available ? numeric(diskC.free_percent, null) : null, max: 100,
        display: diskC.available ? formatPercent(diskC.free_percent) : "—",
        sub: diskC.available ? numeric(diskC.free_gb, 0).toFixed(1) + " GB free" : "Unavailable",
        series: spark.disk_c, color: "#47e39a"
      },
      {
        key: "disk_f", label: "Disk F free", value: diskF.available ? numeric(diskF.free_percent, null) : null, max: 100,
        display: diskF.available ? formatPercent(diskF.free_percent) : "—",
        sub: diskF.available ? numeric(diskF.free_gb, 0).toFixed(1) + " GB free" : "Unavailable",
        series: spark.disk_f, color: "#47e39a"
      }
    ];

    var grid = el("div", "metric-grid");
    metrics.forEach(function (metric) {
      var card = el("div", "metric-card");
      var top = el("div", "metric-top");
      top.appendChild(el("span", "metric-label", metric.label));
      top.appendChild(el("span", "metric-value", metric.display));
      card.appendChild(top);

      if (metric.value !== null) {
        var tone = metricTone(metric.key, metric.value);
        var bar = document.createElement("progress");
        bar.className = "gauge" + (tone ? " " + tone : "");
        bar.max = 100;
        bar.value = Math.max(0, Math.min(metric.max || 100, metric.value));
        card.appendChild(bar);
      }

      card.appendChild(el("span", "metric-sub", metric.sub));
      var trend = sparkline(metric.series, metric.color, metric.max, metric.label + " 24 hour trend");
      if (trend) card.appendChild(trend);
      grid.appendChild(card);
    });
    container.appendChild(grid);
  }

  function periodBlock(label, period) {
    var card = el("div", "period-card");
    card.appendChild(el("span", "label", label));
    card.appendChild(el("span", "big", formatNumber(period.calls) + (numeric(period.calls, 0) === 1 ? " call" : " calls")));
    card.appendChild(el("span", "small",
      formatNumber(period.tokens_in) + " in / " + formatNumber(period.tokens_out) + " out tokens"
    ));
    card.appendChild(el("span", "small", formatSeconds(period.seconds) + " model time"));
    return card;
  }

  function shareBar(share) {
    var claude = numeric(share.claude, 0);
    var deepseek = numeric(share.deepseek, 0);
    var other = numeric(share.other, 0);
    var total = claude + deepseek + other;
    var svg = svgNode("svg", {
      viewBox: "0 0 100 10",
      preserveAspectRatio: "none",
      class: "share-svg",
      role: "img",
      "aria-label": "Claude and DeepSeek model call share"
    });
    if (total <= 0) {
      svg.appendChild(svgNode("rect", { x: 0, y: 0, width: 100, height: 10, rx: 1, fill: "#102b3c" }));
      return svg;
    }
    var x = 0;
    [
      ["Claude", claude, "#7d9dff"],
      ["DeepSeek (Ollama, Command Code, OpenCode)", deepseek, "#4fd3f4"],
      ["Other", other, "#6b7f8d"]
    ].forEach(function (part) {
      if (part[1] <= 0) return;
      var width = (part[1] / total) * 100;
      var rect = svgNode("rect", { x: x.toFixed(2), y: 0, width: width.toFixed(2), height: 10, fill: part[2] });
      rect.appendChild(svgNode("title", null, part[0] + ": " + part[1] + " calls"));
      svg.appendChild(rect);
      x += width;
    });
    return svg;
  }

  function dailyUsageChart(rows) {
    var data = list(rows);
    var width = 720;
    var height = 124;
    var left = 30;
    var right = 8;
    var top = 10;
    var bottom = 24;
    var plotW = width - left - right;
    var plotH = height - top - bottom;
    var max = 1;
    data.forEach(function (row) {
      max = Math.max(max, numeric(row.total, 0));
    });
    var svg = svgNode("svg", {
      viewBox: "0 0 " + width + " " + height,
      class: "chart-svg",
      role: "img",
      "aria-label": "Model calls by day for the last 30 days"
    });

    [0, 0.5, 1].forEach(function (fraction) {
      var y = top + plotH - fraction * plotH;
      svg.appendChild(svgNode("line", {
        x1: left, y1: y.toFixed(1), x2: width - right, y2: y.toFixed(1), class: "chart-grid-line"
      }));
      svg.appendChild(svgNode("text", {
        x: left - 5, y: (y + 3).toFixed(1), "text-anchor": "end", class: "chart-axis-label"
      }, formatCompact(fraction * max)));
    });

    if (!data.length) {
      svg.appendChild(svgNode("text", {
        x: width / 2, y: height / 2, "text-anchor": "middle", class: "chart-axis-label"
      }, "No model calls in the last 30 days"));
      return svg;
    }

    var step = plotW / data.length;
    var barW = Math.max(3, step * 0.68);
    data.forEach(function (row, index) {
      var total = numeric(row.total, 0);
      var x = left + index * step + (step - barW) / 2;
      var group = svgNode("g");
      group.appendChild(svgNode("title", null,
        String(row.date || "") + ": " + total + " calls (Claude " + numeric(row.claude, 0) +
        ", DeepSeek " + numeric(row.deepseek, 0) + ", other " + numeric(row.other, 0) + ")"
      ));
      var cursor = top + plotH;
      [
        ["claude", "#7d9dff"],
        ["deepseek", "#4fd3f4"],
        ["other", "#6b7f8d"]
      ].forEach(function (part) {
        var count = numeric(row[part[0]], 0);
        if (count <= 0) return;
        var barH = (count / max) * plotH;
        cursor -= barH;
        group.appendChild(svgNode("rect", {
          x: x.toFixed(2), y: cursor.toFixed(2), width: barW.toFixed(2), height: Math.max(1, barH).toFixed(2),
          fill: part[1]
        }));
      });
      svg.appendChild(group);
    });

    var labelIndices = [0, 7, 14, 23, data.length - 1].filter(function (value, index, all) {
      return value >= 0 && value < data.length && all.indexOf(value) === index;
    });
    labelIndices.forEach(function (index) {
      var x = left + index * step + step / 2;
      var date = parseDate(data[index].date);
      var label = date ? date.toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "";
      svg.appendChild(svgNode("text", {
        x: x.toFixed(1), y: height - 7, "text-anchor": "middle", class: "chart-axis-label"
      }, label));
    });
    return svg;
  }

  function renderModels(data) {
    var container = clear(byId("models-content"));
    var usage = obj(data.model_usage);
    if (usage.available === false) {
      container.appendChild(calmState("amber", "!", "Model receipts unavailable"));
      return;
    }

    var periods = obj(usage.periods);
    var today = obj(periods.today);
    var seven = obj(periods["7d"]);
    var thirty = obj(periods["30d"]);

    var periodGrid = el("div", "period-grid");
    periodGrid.appendChild(periodBlock("Today", today));
    periodGrid.appendChild(periodBlock("7 days", seven));
    periodGrid.appendChild(periodBlock("30 days", thirty));
    container.appendChild(periodGrid);

    var share = obj(usage.share);
    var shareRow = el("div", "share-row");
    shareRow.appendChild(el("span", "share-label", "30d call mix"));
    shareRow.appendChild(shareBar(share));
    container.appendChild(shareRow);

    var shareLegend = el("div", "share-legend");
    var claudeShare = el("span", null, "Claude ");
    claudeShare.appendChild(el("strong", null, formatPercent(share.claude_percent)));
    var dsShare = el("span", null, "DeepSeek / OpenCode ");
    dsShare.appendChild(el("strong", null, formatPercent(share.deepseek_percent)));
    var fallbackShare = el("span", null, "Fallback calls ");
    fallbackShare.appendChild(el("strong", null, formatNumber(share.fallback)));
    shareLegend.appendChild(claudeShare);
    shareLegend.appendChild(dsShare);
    shareLegend.appendChild(fallbackShare);
    container.appendChild(shareLegend);

    var periodDefs = [["today", "Today"], ["7d", "7 days"], ["30d", "30 days"]];
    var rowMap = {};
    periodDefs.forEach(function (definition) {
      var period = obj(periods[definition[0]]);
      list(period.models).forEach(function (model) {
        var key = String(model.provider || "") + "|" + String(model.model || "");
        if (!rowMap[key]) {
          rowMap[key] = { provider: String(model.provider || ""), model: String(model.model || ""), cells: {} };
        }
        rowMap[key].cells[definition[0]] = model;
      });
    });
    var rows = Object.keys(rowMap).map(function (key) { return rowMap[key]; });
    rows.sort(function (a, b) {
      var aCalls = numeric(obj(a.cells["30d"]).calls, 0);
      var bCalls = numeric(obj(b.cells["30d"]).calls, 0);
      if (bCalls !== aCalls) return bCalls - aCalls;
      return (a.provider + a.model).localeCompare(b.provider + b.model);
    });

    if (!rows.length) {
      container.appendChild(calmState("calm", "i", "No model receipts found in the last 30 days"));
    } else {
      var wrap = el("div", "table-wrap");
      var table = el("table", "data-table");
      var thead = el("thead");
      var headRow = el("tr");
      ["Provider", "Model", "Today", "7 days", "30 days"].forEach(function (heading, index) {
        headRow.appendChild(el("th", index >= 2 ? "num" : "", heading));
      });
      thead.appendChild(headRow);
      table.appendChild(thead);
      var tbody = el("tbody");
      rows.forEach(function (row) {
        var tr = el("tr");
        tr.appendChild(el("td", "name", row.provider));
        tr.appendChild(el("td", null, row.model));
        periodDefs.forEach(function (definition) {
          var cell = obj(row.cells[definition[0]]);
          var text = cell.calls === undefined ? "—" : (
            formatNumber(cell.calls) + " call" + (numeric(cell.calls, 0) === 1 ? "" : "s") + " · " +
            formatNumber(cell.tokens_in) + " in / " + formatNumber(cell.tokens_out) + " out · " +
            formatSeconds(cell.seconds)
          );
          var td = el("td", "num", text);
          if (cell.calls !== undefined) {
            td.title = "Calls " + formatNumber(cell.calls) + ", tokens in " + formatNumber(cell.tokens_in) +
              ", tokens out " + formatNumber(cell.tokens_out) + ", seconds " + formatSeconds(cell.seconds);
          }
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      wrap.appendChild(table);
      container.appendChild(wrap);
    }

    var chartNote = el("p", "panel-footnote", "Daily calls by model family · last 30 days");
    container.appendChild(chartNote);
    container.appendChild(dailyUsageChart(usage.by_day));
  }

  function summaryStat(label, value, sub, tone) {
    var node = el("div", "summary-stat");
    node.appendChild(el("span", "label", label));
    node.appendChild(el("strong", tone || "", value));
    if (sub) node.appendChild(el("small", null, sub));
    return node;
  }

  function outputChart(weeks) {
    var data = list(weeks);
    var width = 720;
    var height = 132;
    var left = 30;
    var right = 10;
    var top = 20;
    var bottom = 26;
    var plotW = width - left - right;
    var plotH = height - top - bottom;
    var max = 1;
    data.forEach(function (week) { max = Math.max(max, numeric(week.episodes, 0)); });
    var svg = svgNode("svg", {
      viewBox: "0 0 " + width + " " + height,
      class: "chart-svg",
      role: "img",
      "aria-label": "Episodes published per week for the last eight weeks"
    });
    [0, 0.5, 1].forEach(function (fraction) {
      var y = top + plotH - fraction * plotH;
      svg.appendChild(svgNode("line", {
        x1: left, y1: y.toFixed(1), x2: width - right, y2: y.toFixed(1), class: "chart-grid-line"
      }));
      svg.appendChild(svgNode("text", {
        x: left - 5, y: (y + 3).toFixed(1), "text-anchor": "end", class: "chart-axis-label"
      }, String(Math.round(fraction * max))));
    });
    if (!data.length) {
      svg.appendChild(svgNode("text", {
        x: width / 2, y: height / 2, "text-anchor": "middle", class: "chart-axis-label"
      }, "No output history"));
      return svg;
    }
    var step = plotW / data.length;
    var barW = Math.min(48, step * 0.58);
    data.forEach(function (week, index) {
      var count = numeric(week.episodes, 0);
      var barH = (count / max) * plotH;
      var x = left + index * step + (step - barW) / 2;
      var y = top + plotH - barH;
      var group = svgNode("g");
      group.appendChild(svgNode("title", null, (week.label || week.week_start || "") + ": " + count + " episodes"));
      if (barH > 0) {
        group.appendChild(svgNode("rect", {
          x: x.toFixed(2), y: y.toFixed(2), width: barW.toFixed(2), height: barH.toFixed(2),
          rx: 2, fill: "#38b9dd"
        }));
      }
      group.appendChild(svgNode("text", {
        x: (x + barW / 2).toFixed(1), y: Math.max(10, y - 5).toFixed(1),
        "text-anchor": "middle", class: "chart-total-label"
      }, String(count)));
      group.appendChild(svgNode("text", {
        x: (x + barW / 2).toFixed(1), y: height - 7,
        "text-anchor": "middle", class: "chart-axis-label"
      }, String(week.label || "")));
      svg.appendChild(group);
    });
    return svg;
  }

  function renderOutput(data) {
    var container = clear(byId("output-content"));
    var output = obj(data.output);
    if (output.available === false) {
      container.appendChild(calmState("amber", "!", "Output statistics unavailable"));
      return;
    }

    var cities = list(output.cities);
    var publishedItems = 0;
    cities.forEach(function (city) { publishedItems += numeric(city.published_items, 0); });

    var strip = el("div", "summary-strip");
    strip.appendChild(summaryStat("Episodes (8 wk)", formatNumber(output.episodes_published), "published episodes"));
    strip.appendChild(summaryStat("Meetings processed", formatNumber(output.meetings_processed), "all tracked weeks"));
    strip.appendChild(summaryStat("Audio", formatNumber(output.audio_minutes) + " min", "approved episodes"));
    strip.appendChild(summaryStat("Published items", formatNumber(publishedItems), "desk items"));
    container.appendChild(strip);

    container.appendChild(outputChart(output.weeks));

    if (!cities.length) {
      container.appendChild(calmState("calm", "i", "No city output totals yet"));
      return;
    }

    var wrap = el("div", "table-wrap");
    var table = el("table", "data-table");
    var thead = el("thead");
    var hrow = el("tr");
    ["City", "Episodes", "Meetings", "Audio min", "Published", "Held", "Review"].forEach(function (heading, index) {
      hrow.appendChild(el("th", index > 0 ? "num" : "", heading));
    });
    thead.appendChild(hrow);
    table.appendChild(thead);
    var tbody = el("tbody");
    cities.forEach(function (city) {
      var tr = el("tr");
      tr.appendChild(el("td", "name", city.name || city.slug || "City"));
      tr.appendChild(el("td", "num", formatNumber(city.episodes)));
      tr.appendChild(el("td", "num", formatNumber(city.meetings_processed)));
      tr.appendChild(el("td", "num", formatNumber(city.audio_minutes)));
      tr.appendChild(el("td", "num", formatNumber(city.published_items)));
      tr.appendChild(el("td", "num", formatNumber(city.held_items)));
      tr.appendChild(el("td", "num", formatNumber(city.review_items)));
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    container.appendChild(wrap);
  }

  function renderAudience(data) {
    var container = clear(byId("audience-content"));
    var audience = obj(data.audience);
    var note = byId("audience-note");
    var state = String(audience.state || "");

    if (state === "not_connected" || (audience.available === false && audience.connected !== true && state !== "unavailable")) {
      if (note) note.textContent = "Not connected";
      var box = el("div", "not-connected");
      box.appendChild(el("div", "calm-icon", "CF"));
      var copy = el("div");
      copy.appendChild(el("strong", null, "Audience not connected"));
      copy.appendChild(el("p", null, audience.message || NOT_CONNECTED_FALLBACK));
      box.appendChild(copy);
      container.appendChild(box);
      return;
    }

    if (audience.available === false || state === "unavailable") {
      if (note) note.textContent = "Unavailable";
      container.appendChild(calmState("amber", "!", audience.message || "Cloudflare stats unavailable"));
      return;
    }

    if (note) note.textContent = "Connected";
    var totals = obj(audience.totals);
    var strip = el("div", "summary-strip");
    strip.appendChild(summaryStat("Visitors 30d", formatNumber(totals.visitors_30d), "RUM visits"));
    strip.appendChild(summaryStat("Pageviews 30d", formatNumber(totals.pageviews_30d), "RUM pageviews"));
    strip.appendChild(summaryStat("Visitors 7d", formatNumber(totals.visitors_7d), "last seven days"));
    strip.appendChild(summaryStat("Subscribers", formatNumber(totals.subscribers), "confirmed in D1"));
    container.appendChild(strip);

    var sites = list(audience.sites);
    if (!sites.length) {
      container.appendChild(calmState("calm", "i", "Connected, but no city statistics were returned"));
      return;
    }

    var wrap = el("div", "table-wrap");
    var table = el("table", "data-table audience-table");
    var thead = el("thead");
    var hrow = el("tr");
    [
      ["City", ""],
      ["Visitors 1 / 7 / 30d", "num"],
      ["Pageviews 1 / 7 / 30d", "num"],
      ["Subscribers ep / news", "num"],
      ["30d pageview trend", "spark-cell"]
    ].forEach(function (heading) {
      hrow.appendChild(el("th", heading[1], heading[0]));
    });
    thead.appendChild(hrow);
    table.appendChild(thead);
    var tbody = el("tbody");
    sites.forEach(function (site) {
      var tr = el("tr");
      tr.appendChild(el("td", "name", site.name || site.slug || "City"));
      var visitors = obj(site.visitors);
      var pageviews = obj(site.pageviews);
      var subs = obj(site.subscribers);
      tr.appendChild(el("td", "num",
        formatNumber(visitors["1d"]) + " / " + formatNumber(visitors["7d"]) + " / " + formatNumber(visitors["30d"])
      ));
      tr.appendChild(el("td", "num",
        formatNumber(pageviews["1d"]) + " / " + formatNumber(pageviews["7d"]) + " / " + formatNumber(pageviews["30d"])
      ));
      tr.appendChild(el("td", "num", formatNumber(subs.episodes) + " / " + formatNumber(subs.newsletter)));
      var sparkCell = el("td", "spark-cell");
      var series = list(site.daily).map(function (row) { return { v: row.pageviews }; });
      var spark = sparkline(series, "#52d7ff", null, (site.name || site.slug) + " 30 day pageviews", "mini-spark");
      if (spark) sparkCell.appendChild(spark);
      else sparkCell.appendChild(el("span", "muted", "—"));
      tr.appendChild(sparkCell);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    container.appendChild(wrap);
    container.appendChild(el("p", "panel-footnote", "Cloudflare Web Analytics RUM and D1 confirmed subscriptions · token is read-only"));
  }

  function renderBackups(data) {
    var container = clear(byId("backups-content"));
    var backups = obj(data.backups);
    if (!backups.available) {
      container.appendChild(calmState("amber", "!", backups.error || "Backup data unavailable"));
      return;
    }

    var last = obj(backups.last_result);
    var hasLast = backups.last_result && typeof backups.last_result === "object" && Object.keys(last).length > 0;
    var status = String(last.status || "").toUpperCase();
    var resultText = hasLast ? (status || "Recorded") + " · " + formatMoment(last.at, true) : "No result recorded";
    var resultTone = status === "FAIL" ? "bad" : (status === "OK" ? "ok" : "muted");

    var grid = el("div", "backup-grid");
    grid.appendChild(summaryStat("Last result", resultText, last.reason || last.raw || "", resultTone));
    grid.appendChild(summaryStat("Age", formatAgeHours(backups.age_hours), "since last result"));
    grid.appendChild(summaryStat("Days kept", formatNumber(backups.days_kept) + " / " + formatNumber(backups.retention_days), "daily folders"));
    grid.appendChild(summaryStat("Total size", formatBytes(backups.total_bytes), numeric(backups.total_gb, 0).toFixed(2) + " GB"));
    container.appendChild(grid);

    var folders = list(backups.folders);
    if (folders.length) {
      var folderWrap = el("div", "backup-folders");
      folders.slice(0, 14).forEach(function (folder) {
        var chip = el("span", "folder-chip", String(folder.date || ""));
        chip.appendChild(el("span", null, " · " + formatNumber(folder.size_mb) + " MB"));
        folderWrap.appendChild(chip);
      });
      container.appendChild(folderWrap);
      if (folders.length > 14) {
        container.appendChild(el("p", "panel-footnote", "Plus " + (folders.length - 14) + " older retained daily folders"));
      }
    } else {
      container.appendChild(calmState("calm", "i", "No retained daily backup folders"));
    }
    if (backups.path) {
      container.appendChild(el("p", "panel-footnote", "Backup location: " + backups.path));
    }
  }

  function renderAll(data) {
    renderOverall(data);
    renderProblems(data);
    renderCities(data);
    renderTimeline(data);
    renderMachine(data);
    renderModels(data);
    renderOutput(data);
    renderAudience(data);
    renderBackups(data);
    updateLiveClock();
  }

  function renderNoSnapshot() {
    if (byId("overall")) byId("overall").dataset.level = "amber";
    setText("overall-reason", "Status API not answering");
    var problems = clear(byId("problems-list"));
    problems.appendChild(calmState("amber", "!", "Status API not answering"));
    var pill = byId("problem-count");
    if (pill) {
      pill.textContent = "Stale";
      pill.className = "count-pill amber";
    }
    var cities = clear(byId("cities-grid"));
    cities.appendChild(calmState("amber", "!", "City data unavailable while the API is not answering"));
    var timeline = clear(byId("timeline-content"));
    timeline.appendChild(calmState("amber", "!", "Timeline unavailable"));
    var machine = clear(byId("machine-content"));
    machine.appendChild(calmState("amber", "!", "Machine metrics unavailable"));
    var models = clear(byId("models-content"));
    models.appendChild(calmState("amber", "!", "Model usage unavailable"));
    var output = clear(byId("output-content"));
    output.appendChild(calmState("amber", "!", "Output statistics unavailable"));
    var audience = clear(byId("audience-content"));
    audience.appendChild(calmState("amber", "!", "Audience data unavailable"));
    var backups = clear(byId("backups-content"));
    backups.appendChild(calmState("amber", "!", "Backup data unavailable"));
  }

  function fetchStatus() {
    if (fetchInFlight) return;
    fetchInFlight = true;
    var controller = typeof AbortController === "function" ? new AbortController() : null;
    var timer = controller ? window.setTimeout(function () { controller.abort(); }, FETCH_TIMEOUT_MS) : null;

    fetch("/api/status", {
      method: "GET",
      cache: "no-store",
      headers: { "Accept": "application/json" },
      signal: controller ? controller.signal : undefined
    })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (data) {
        if (!data || typeof data !== "object" || Array.isArray(data)) {
          throw new Error("invalid status response");
        }
        snapshot = data;
        ageBaseSeconds = Math.max(0, numeric(data.updated_seconds_ago, 0));
        ageBaseAt = Date.now();
        setStale(false, "");
        renderAll(data);
      })
      .catch(function () {
        var message = snapshot
          ? "Status API not answering — showing last snapshot from " + formatMoment(snapshot.updated_at, true) + "."
          : "Status API not answering — waiting to reconnect.";
        setStale(true, message);
        if (!snapshot) renderNoSnapshot();
      })
      .finally(function () {
        if (timer !== null) window.clearTimeout(timer);
        fetchInFlight = false;
      });
  }

  function init() {
    updateLiveClock();
    fetchStatus();
    window.setInterval(updateLiveClock, 1000);
    window.setInterval(fetchStatus, POLL_MS);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
