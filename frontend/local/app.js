// Zero-build local demo client. Production React client lives in frontend/src.
const root = document.querySelector("#root");
const esc = (v) =>
  String(v ?? "—").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const $ = (selector) => document.querySelector(selector);
const compact = window.matchMedia("(max-width: 760px)");
compact.addEventListener("change", () => {
  if (!compact.matches && $(".shell.menu-open")) $("#close-menu").click();
});
const labels = {
  QUEUED: "排队中",
  RUNNING: "执行中",
  CANCEL_REQUESTED: "取消中",
  SUCCEEDED: "已成功",
  NEEDS_CLARIFICATION: "需要澄清",
  REJECTED: "已拒绝",
  FAILED: "执行失败",
  CANCELLED: "已取消",
};
const pages = {
  chat: "分析工作台",
  datasets: "数据字典",
  runs: "运行控制台",
  members: "成员管理",
};
const perPage = 12;
let profile = null,
  csrf = "",
  wid = "",
  did = "",
  selected = null,
  datasets = [],
  page = "chat",
  generation = 0,
  historyRequest = 0,
  stream,
  poll;
let historyFilter, runFilter;
const drafts = new Map();
const draftKey = () => `${wid}/${selected?.id || did}`;
const key = (name) => `dataagent:${profile.id}:${wid}:${name}`;
const membership = () =>
  profile.memberships.find((m) => m.workspace_id === wid);
const cleanFilters = () => ({ q: "", status: "", offset: 0 });
const localTime = (value) =>
  value
    ? new Date(value.endsWith("Z") ? value : value + "Z").toLocaleString(
        "zh-CN",
        {
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          hour12: false,
        },
      )
    : "—";
const statusOptions = (status) =>
  Object.entries({ "": "全部状态", ACTIVE: "进行中", ...labels })
    .map(
      ([v, text]) =>
        `<option value="${v}" ${status === v ? "selected" : ""}>${text}</option>`,
    )
    .join("");
const badge = (status) =>
  `<span class="tag ${status === "SUCCEEDED" ? "good" : ["FAILED", "REJECTED"].includes(status) ? "bad" : ""}">${esc(labels[status] || status)}</span>`;
const terminal = (s) =>
  [
    "SUCCEEDED",
    "FAILED",
    "REJECTED",
    "NEEDS_CLARIFICATION",
    "CANCELLED",
  ].includes(s);
const w = () => "/workspaces/" + encodeURIComponent(wid);
const examples = [
  "2026年6月各渠道销售额排名",
  "2026年4月每周销售额趋势",
  "最近7天订单数",
  "2026年6月华东地区客单价",
];
const stages = {
  queued: "等待执行",
  context: "加载业务上下文",
  interpret: "解析问题",
  validate: "验证指标与日期",
  compile: "编译 SQL",
  guard: "安全校验",
  execute: "执行只读查询",
  visualize: "构建分析结果",
  analysis_1: "查询对照数据",
  analysis_2: "核对分组并下钻",
  analysis_3: "复核拆解结果",
  persist: "保存结果",
  terminal: "处理完成",
};
async function api(path, method = "GET", body, key) {
  const headers = { "Content-Type": "application/json" };
  if (method !== "GET") headers["X-CSRF-Token"] = csrf;
  if (key) headers["Idempotency-Key"] = key;
  const res = await fetch("/api/v1" + path, {
    method,
    credentials: "same-origin",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const obj = await res.json().catch(() => null);
  if (!obj) throw new Error("暂时无法获取数据，请稍后重试。");
  if (!res.ok) {
    const e = new Error(obj.error?.message || "请求失败");
    e.status = res.status;
    throw e;
  }
  return obj;
}
function stop() {
  stream?.close();
  stream = null;
  clearTimeout(poll);
  generation++;
}
function report(e, stamp = generation) {
  if (stamp !== generation) return;
  if (e.status === 401) {
    logoutLocal();
    return;
  }
  const banner = $("#banner");
  if (banner) {
    banner.textContent = e.message || "网络连接异常，请重试";
    banner.hidden = false;
  } else if ($("#login-error")) {
    $("#login-error").textContent = e.message;
    $("#login-error").hidden = false;
  } else alert(e.message);
}
// Each render owns its network responses and its SSE subscription.
function run(task) {
  const stamp = generation;
  task.catch((error) => report(error, stamp));
}
function logoutLocal() {
  stop();
  drafts.clear();
  if (profile) {
    sessionStorage.removeItem(key("conversation"));
    sessionStorage.removeItem(key("offset"));
    sessionStorage.removeItem(`dataagent:${profile.id}:workspace`);
  }
  profile = null;
  csrf = "";
  selected = null;
  wid = "";
  did = "";
  login();
}
function login() {
  root.innerHTML =
    '<div class="login-page"><section class="login-art"><div class="brand light"><span class="logo">D</span> DataAgent</div><div class="login-text"><span class="eyebrow">INTELLIGENT DATA WORKSPACE</span><h1>让数据回答<br>每一个业务问题。</h1><p>用自然语言探索经营数据，获得可信、可追溯的分析结果。</p><div class="decor-chart">' +
    [28, 42, 36, 65, 50, 78, 69, 92, 82, 100]
      .map((h) => '<i style="height:' + h + '%"></i>')
      .join("") +
    '</div></div><small>固定虚构数据 · 受控只读查询</small></section><section class="login-form"><form id="login"><span class="eyebrow">WELCOME BACK</span><h2>登录分析工作台</h2><p class="muted">使用预置账号进入工作空间</p><label>邮箱<input name="email" type="email" value="analyst.a@demo.local" required></label><label>密码<input name="password" type="password" required></label><div id="login-error" hidden class="error"></div><button class="primary wide">登录</button><p class="hint">本地默认密码：123456<br>管理员：admin.a@demo.local</p></form></section></div>';
  document.querySelector("#login").onsubmit = async (e) => {
    e.preventDefault();
    const btn = e.target.querySelector("button");
    btn.disabled = true;
    try {
      profile = await api(
        "/auth/login",
        "POST",
        Object.fromEntries(new FormData(e.target)),
      );
      csrf = profile.csrf_token;
      await initialize();
    } catch (err) {
      const box = document.querySelector("#login-error");
      if (box) {
        box.hidden = false;
        box.textContent = err.message;
      }
    } finally {
      btn.disabled = false;
    }
  };
}
async function initialize() {
  const remembered = sessionStorage.getItem(
    `dataagent:${profile.id}:workspace`,
  );
  const workspace =
    profile.memberships.find((m) => m.workspace_id === remembered) ||
    profile.memberships[0];
  if (!workspace) throw new Error("暂无可用工作空间，请联系管理员。");
  await loadWorkspace(workspace.workspace_id);
}
async function loadWorkspace(id) {
  stop();
  const stamp = generation;
  wid = id;
  selected = null;
  historyFilter = cleanFilters();
  runFilter = cleanFilters();
  historyFilter.offset = Math.max(
    0,
    Number(sessionStorage.getItem(key("offset"))) || 0,
  );
  const remembered = sessionStorage.getItem(key("conversation"));
  root.innerHTML =
    '<div class="center"><div class="page-card"><p id="banner" role="alert" hidden class="error"></p><span id="loading">正在加载工作空间…</span></div></div>';
  try {
    const [data, last] = await Promise.all([
      api(w() + "/datasets"),
      remembered
        ? api(w() + "/conversations/" + encodeURIComponent(remembered)).catch(
            (e) => {
              if (e.status !== 404) throw e;
              return null;
            },
          )
        : null,
    ]);
    if (stamp !== generation) return;
    datasets = data;
    did = last?.dataset_id || datasets[0]?.id || "";
    sessionStorage.setItem(`dataagent:${profile.id}:workspace`, wid);
    openChat(last);
  } catch (e) {
    if (stamp !== generation) return;
    $("#loading").innerHTML = '<button id="reload">重新加载</button>';
    $("#reload").onclick = () => run(loadWorkspace(id));
    report(e);
  }
}
function openChat(conversation) {
  selected = conversation;
  if (selected) {
    did = selected.dataset_id;
    sessionStorage.setItem(key("conversation"), selected.id);
  } else sessionStorage.removeItem(key("conversation"));
  navigate("chat");
}
function navigate(next) {
  stop();
  page = next;
  const mem = membership();
  if (page === "chat" && selected) did = selected.dataset_id;
  const role = mem.role === "admin" ? "管理员" : "分析员";
  const links =
    mem.role === "admin" ? Object.keys(pages) : ["chat", "datasets"];
  root.innerHTML = `<div class="shell">
    <button id="shade" aria-label="关闭菜单" tabindex="-1"></button>
    <aside class="sidebar" id="sidebar">
     <div class="brand"><span class="logo">D</span><span>DataAgent<small>经营分析平台</small></span><button id="close-menu" aria-label="关闭侧栏">×</button></div>
     <label class="workspace-label">工作空间<select id="workspace">${profile.memberships.map((m) => `<option value="${esc(m.workspace_id)}" ${wid === m.workspace_id ? "selected" : ""}>${esc(m.name)}</option>`).join("")}</select></label>
     <button class="primary add" id="new" ${did ? "" : "disabled"}>＋ 新建分析</button>
     <nav>${links.map((p, i) => `<button data-page="${p}" class="${p === page ? "active" : ""}">${["◉", "▤", "◷", "♙"][i]} ${pages[p]}</button>`).join("")}</nav>
     <div class="history-title">历史分析</div>
     <form id="search" role="search"><div class="search-field"><input type="search" id="history-q" placeholder="搜索标题或提问" maxlength="120" aria-label="搜索标题或提问" value="${esc(historyFilter.q)}"><button>搜索</button></div>
     <select id="history-status" aria-label="最近任务状态">${statusOptions(historyFilter.status)}</select></form>
     <div class="history" id="history" aria-live="polite"></div>
     <div class="account"><div class="avatar">${esc(profile.email[0].toUpperCase())}</div><div><b>${esc(profile.email.split("@")[0])}</b><small>${role}</small></div><button class="icon-btn" id="logout" title="退出" aria-label="退出">↗</button></div>
    </aside>
    <main class="main">
      <header><button id="menu" aria-controls="sidebar" aria-expanded="false" aria-label="打开菜单">☰</button>
       <div class="heading"><small class="muted">${esc(mem.name)} / ${pages[page]}</small><h2 id="title">${esc(page === "chat" ? selected?.title || "新的分析" : pages[page])}</h2></div>
       ${["chat", "datasets"].includes(page) ? `<div class="top-right"><span class="tag good">● 演示数据</span><select aria-label="数据集" id="dataset" ${selected && page === "chat" ? "disabled" : ""}>${datasets.map((d) => `<option value="${esc(d.id)}" ${did === d.id ? "selected" : ""}>${esc(d.name)}</option>`).join("")}</select></div>` : ""}
      </header>
      <div class="error banner" id="banner" role="alert" hidden></div>
      <div id="content" class="${page === "chat" ? "chat-scroll" : "page-content"}"><span class="muted">加载中…</span></div>
      ${
        page === "chat" && did
          ? `<div class="composer-area"><form id="composer" class="composer">
       <textarea id="question" placeholder="例如：2026年6月各渠道销售额排名…" maxlength="2000" aria-label="分析问题"></textarea>
       <div class="compose-bottom"><span id="count"></span><button class="primary" disabled>发送分析 ↑</button></div></form>
       <small class="muted">固定虚构快照 · 结果可通过 SQL 与指标口径验证</small></div>`
          : ""
      }
    </main></div>`;
  function menu(visible) {
    $(".shell").classList.toggle("menu-open", visible);
    $("#menu").setAttribute("aria-expanded", String(visible));
    $(".main").inert = visible;
    (visible ? $("#close-menu") : $("#menu")).focus();
  }
  $("#menu").onclick = () => menu(true);
  $("#shade").onclick = $("#close-menu").onclick = () => menu(false);
  $(".shell").onkeydown = (e) => {
    if (e.key === "Escape" && $(".shell").classList.contains("menu-open"))
      menu(false);
  };
  $("#workspace").onchange = (e) => run(loadWorkspace(e.target.value));
  if ($("#dataset"))
    $("#dataset").onchange = (e) => {
      did = e.target.value;
      navigate(page);
    };
  $("#new").onclick = () => {
    historyFilter = cleanFilters();
    openChat(null);
    $("#question")?.focus();
  };
  $("#logout").onclick = () =>
    run(api("/auth/logout", "POST").then(logoutLocal));
  document
    .querySelectorAll("[data-page]")
    .forEach((el) => (el.onclick = () => navigate(el.dataset.page)));
  $("#search").onsubmit = (e) => {
    e.preventDefault();
    historyFilter = {
      offset: 0,
      q: $("#history-q").value.trim(),
      status: $("#history-status").value,
    };
    run(loadHistory());
  };
  $("#history-status").onchange = () => $("#search").requestSubmit();
  $("#history-q").oninput = (e) => {
    if (!e.target.value) $("#search").requestSubmit();
  };
  run(loadHistory());
  if (!did && ["chat", "datasets"].includes(page))
    $("#content").innerHTML = "<p>暂无可用数据集，请联系管理员。</p>";
  else run(loadContent());
}
function pager(offset, hasMore) {
  return `<div class="pager"><button data-delta="-1" ${!offset ? "disabled" : ""}>上一页</button><span>第 ${Math.floor(offset / perPage) + 1} 页</span><button data-delta="1" ${!hasMore ? "disabled" : ""}>下一页</button></div>`;
}
function bindPager(container, filter, refresh) {
  container.querySelectorAll("[data-delta]").forEach(
    (el) =>
      (el.onclick = () => {
        filter.offset = Math.max(
          0,
          filter.offset + Number(el.dataset.delta) * perPage,
        );
        run(refresh());
      }),
  );
}
async function loadHistory() {
  const request = ++historyRequest;
  const stamp = generation,
    box = $("#history");
  const filter = { ...historyFilter, limit: perPage + 1 };
  box.innerHTML = '<small class="muted">加载历史记录…</small>';
  let records;
  try {
    records = await api(w() + "/conversations?" + new URLSearchParams(filter));
  } catch (e) {
    if (stamp !== generation || request !== historyRequest) return;
    box.innerHTML = '<button class="link">重新加载历史</button>';
    box.querySelector("button").onclick = () => run(loadHistory());
    throw e;
  }
  if (stamp !== generation || request !== historyRequest) return;
  if (!records.length && filter.offset) {
    historyFilter.offset = 0;
    return loadHistory();
  }
  sessionStorage.setItem(
    key("offset"),
    String(filter.q || filter.status ? 0 : filter.offset),
  );
  const rows = records.slice(0, perPage);
  box.innerHTML = `<div class="history-list">${
    rows
      .map(
        (
          c,
          i,
        ) => `<div class="history-item ${selected?.id === c.id ? "selected" : ""}">
   <button data-cid="${esc(c.id)}" title="${esc(c.title)}"><span>${esc(c.title)}</span><small>${esc(localTime(c.updated_at))} · ${esc(labels[c.last_status] || "新建")} · ${c.turns} 轮</small></button>
   <button class="icon-btn" data-rename="${i}" title="重命名" aria-label="重命名">✎</button>
   <button class="icon-btn" data-delete="${i}" title="删除" aria-label="删除">×</button></div>`,
      )
      .join("") ||
    `<p class="muted">${filter.q || filter.status ? "没有匹配记录" : "还没有历史记录"}</p>`
  }</div>
   ${filter.offset || records.length > perPage ? pager(filter.offset, records.length > perPage) : ""}`;
  bindPager(box, historyFilter, loadHistory);
  box
    .querySelectorAll("[data-cid]")
    .forEach((el, i) => (el.onclick = () => openChat(rows[i])));
  box
    .querySelectorAll("[data-rename]")
    .forEach(
      (el) =>
        (el.onclick = () => run(edit(rows[Number(el.dataset.rename)], false))),
    );
  box
    .querySelectorAll("[data-delete]")
    .forEach(
      (el) =>
        (el.onclick = () => run(edit(rows[Number(el.dataset.delete)], true))),
    );
}
async function edit(c, remove) {
  const stamp = generation;
  const endpoint = w() + "/conversations/" + c.id;
  if (remove) {
    if (!confirm("删除此分析会话？进行中的任务也将取消。")) return;
    await api(endpoint, "DELETE");
    if (stamp !== generation) return;
    drafts.delete(`${wid}/${c.id}`);
    if (c.id === selected?.id) {
      openChat(null);
      return;
    }
  } else {
    const title = prompt("重命名会话", c.title)?.trim();
    if (!title || title === c.title) return;
    if (title.length > 120) throw new Error("标题最多 120 个字符。");
    await api(endpoint, "PATCH", { title });
    if (stamp !== generation) return;
    if (c.id === selected?.id) {
      selected.title = title;
      if (page === "chat") $("#title").textContent = title;
    }
  }
  await loadHistory();
}
function welcome() {
  return (
    '<div class="welcome"><div class="welcome-icon">✦</div><h1>今天想分析什么？</h1><p class="muted">提出一个经营问题，从查询结果中发现可信洞察。</p><div class="example-grid">' +
    examples
      .map(
        (e, i) =>
          '<button data-example="' +
          i +
          '"><span class="example-icon">' +
          ["▥", "⌁", "◷", "◇"][i] +
          "</span><b>" +
          esc(e) +
          "</b><span>↗</span></button>",
      )
      .join("") +
    "</div></div>"
  );
}
function dataGrid(columns, rows) {
  const headings = columns.map((c) =>
    "<th>" + esc(c.label) + (c.unit ? " · " + esc(c.unit) : "") + "</th>"
  ).join("");
  const body = rows.map((row) =>
    "<tr>" + row.map((v) => "<td>" + esc(v) + "</td>").join("") + "</tr>"
  ).join("");
  return '<div class="table-scroll"><table><thead><tr>' + headings +
    "</tr></thead><tbody>" + body + "</tbody></table></div>";
}

function analysisEvidence(r) {
  const a = r.analysis;
  let html = (r.corrections || []).map((s) => "<p>" + esc(s) + "</p>").join("");
  if (a) {
    html += "<h4>" + (a.mode === "compare" ? "跨月对比" : "深度分析") + " · " +
      esc(r.metrics[0].label) + "（" + esc(r.metrics[0].unit) + "）</h4>";
    if (a.rows?.length) {
      const labels = ["分组", "基期 " + a.steps[0].date_range.start.slice(0, 7),
        "本期 " + r.date_range.start.slice(0, 7), "差额", "变化率"];
      html += dataGrid(labels.map((label) => ({ label })), a.rows);
    }
    html += a.notes.map((note) => "<p>" + esc(note) + "</p>").join("");
    html += a.steps.map((s) => "<details><summary>" + esc(s.title) + " · " +
      esc(s.query.duration_ms) + " ms</summary>" + dataGrid(s.columns, s.rows) +
      "<pre>" + esc(s.query.sql) + "</pre><pre>" +
      esc(JSON.stringify(s.query.params, null, 2)) + "</pre></details>").join("");
  }
  return html + (r.references || []).map((doc) =>
    "<details><summary>" + esc(doc.title) + " · 第 " + esc(doc.paragraph) +
    " 段 · " + esc(doc.reason) + "</summary><p>" + esc(doc.body) + "</p></details>"
  ).join("");
}

function resultCard(r) {
  const metric =
    r.chart.type === "metric" && r.rows[0]
      ? '<div class="metric-grid">' +
        r.columns
          .map(
            (c, i) =>
              '<div class="metric"><span>' +
              esc(c.label) +
              "</span><strong>" +
              esc(r.rows[0][i]) +
              "</strong><small>" +
              esc(c.unit) +
              "</small></div>",
          )
          .join("") +
        "</div>"
      : "";
  function plot() {
    if (
      !["line", "bar"].includes(r.chart.type) ||
      !r.rows.length ||
      r.chart.y?.length !== 1
    )
      return "";
    const xi = r.columns.findIndex((c) => c.key === r.chart.x),
      yi = r.columns.findIndex((c) => c.key === r.chart.y[0]);
    if (xi < 0 || yi < 0) return "";
    const values = r.rows.map((row) =>
      row[yi] === null ? null : Number(row[yi]),
    );
    // Keep the exact response values in the table when plotting could lose precision.
    const scale = r.columns[yi].type === "decimal" ? 100 : 1;
    if (
      values.some(
        (v) =>
          v !== null &&
          (!Number.isFinite(v) ||
            Math.abs(v) * scale > Number.MAX_SAFE_INTEGER),
      )
    )
      return "";
    const max = Math.max(
      ...values.filter((v) => v !== null && Number.isFinite(v)),
      1,
    );
    if (r.chart.type === "bar") {
      return (
        '<div class="mini-chart"><small class="muted">' +
        esc(r.columns[yi].label) +
        " · " +
        esc(r.columns[yi].unit) +
        "</small>" +
        r.rows
          .map(
            (row, i) =>
              '<div class="mini-bar"><span>' +
              esc(row[xi]) +
              '</span><i style="width:' +
              Math.max(0, Math.min(60, (Number(values[i]) / max) * 60)) +
              '%"></i><b>' +
              esc(row[yi]) +
              "</b></div>",
          )
          .join("") +
        "</div>"
      );
    } else {
      const coords = values.map((v, i) =>
        v === null || !Number.isFinite(v)
          ? null
          : [
              40 + (i * 720) / Math.max(1, values.length - 1),
              220 - (v / max) * 180,
            ],
      );
      const lines = coords
        .map((p, i) =>
          p && i && coords[i - 1]
            ? '<line x1="' +
              coords[i - 1][0] +
              '" y1="' +
              coords[i - 1][1] +
              '" x2="' +
              p[0] +
              '" y2="' +
              p[1] +
              '" stroke="#0b8079" stroke-width="3"/>'
            : "",
        )
        .join("");
      return (
        '<svg viewBox="0 0 800 260" role="img" aria-label="趋势折线图" style="width:100%;height:auto"><line x1="40" y1="220" x2="760" y2="220" stroke="#d1dce1"/>' +
        lines +
        coords
          .map((p, i) =>
            p
              ? '<circle cx="' +
                p[0] +
                '" cy="' +
                p[1] +
                '" r="3" fill="#0b8079"><title>' +
                esc(r.rows[i][xi]) +
                " · " +
                esc(r.rows[i][yi]) +
                "</title></circle>"
              : "",
          )
          .join("") +
        '<text x="40" y="248" font-size="13" fill="#71818d">' +
        esc(r.rows[0][xi]) +
        '</text><text x="760" y="248" text-anchor="end" font-size="13" fill="#71818d">' +
        esc(r.rows.at(-1)[xi]) +
        '</text><text x="40" y="24" font-size="12" fill="#71818d">' +
        esc(r.columns[yi].label) +
        " · " +
        esc(r.columns[yi].unit) +
        "</text></svg>"
      );
    }
  }
  return (
    '<article class="result"><div class="result-head"><div><span class="tag good">✓ 已验证查询</span><h3>分析结果</h3></div><span class="muted">' +
    esc(r.query.duration_ms) +
    ' ms</span></div><p class="subtle">' +
    esc(
      r.scope ??
        r.date_range.start +
          " — " +
          r.date_range.end_exclusive +
          "（不含结束日）",
    ) +
    " · " +
    esc(r.row_count) +
    " 行" +
    (r.truncated ? " · 已截断" : "") +
    '</p><p class="finding">' +
    esc(r.summary) +
    "</p>" +
    metric +
    plot() +
    dataGrid(r.columns, r.rows) +
    analysisEvidence(r) +
    '<details><summary>查询证据与指标口径</summary><p class="muted">快照 ' +
    esc(r.snapshot_id) +
    " · 语义版本 " +
    esc(r.semantic_version) +
    "</p>" +
    r.metrics
      .map(
        (m) => "<p><b>" + esc(m.label) + "</b>：" + esc(m.definition) + "</p>",
      )
      .join("") +
    "<pre>" +
    esc(r.query.sql) +
    "</pre><pre>" +
    esc(JSON.stringify(r.query.params, null, 2)) +
    "</pre></details></article>"
  );
}
async function loadContent() {
  const stamp = generation,
    container = $("#content");
  try {
    if (page === "chat") await chat(container, stamp);
    else if (page === "datasets") await dictionary(container, stamp);
    else if (page === "runs") await runs(container, stamp);
    else await members(container, stamp);
  } catch (e) {
    if (stamp !== generation) return;
    if (e.status === 403 && ["runs", "members"].includes(page)) {
      const me = await api("/auth/me");
      if (stamp !== generation) return;
      profile = me;
      csrf = profile.csrf_token;
      navigate("chat");
      report(e);
      return;
    }
    container.innerHTML = '<button class="link">重新加载</button>';
    container.querySelector("button").onclick = () => navigate(page);
    throw e;
  }
}
function fill(value) {
  const q = $("#question");
  q.value = value;
  q.dispatchEvent(new Event("input"));
  q.focus();
}
function composer(stamp) {
  const form = $("#composer"),
    q = $("#question"),
    btn = form.querySelector("button");
  let sending = false,
    submissionKey = "",
    last = "";
  q.value = drafts.get(draftKey()) || "";
  q.oninput = () => {
    $("#count").textContent = `只读查询 · ${q.value.length}/2000`;
    drafts.set(draftKey(), q.value);
  };
  q.oninput();
  q.onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      if (!btn.disabled) form.requestSubmit();
    }
  };
  form.onsubmit = (e) => {
    e.preventDefault();
    if (!btn.disabled && !sending && q.value.trim())
      run(submit(q.value.trim()));
  };
  async function submit(question) {
    sending = true;
    btn.disabled = q.readOnly = true;
    btn.textContent = "提交中…";
    $("#banner").hidden = true;
    const oldDraft = draftKey(),
      base = w();
    try {
      if (!selected) {
        const created = await api(base + "/conversations", "POST", {
          dataset_id: did,
        });
        if (stamp !== generation) return;
        selected = created;
        sessionStorage.setItem(key("conversation"), created.id);
        drafts.delete(oldDraft);
        drafts.set(draftKey(), question);
        $("#dataset").disabled = true;
      }
      if (question !== last) {
        submissionKey = crypto.randomUUID();
        last = question;
      }
      await api(
        base + "/conversations/" + selected.id + "/runs",
        "POST",
        { question },
        submissionKey,
      );
      if (stamp !== generation) return;
      if (selected.title === "新分析") selected.title = question.slice(0, 45);
      drafts.delete(draftKey());
      historyFilter = cleanFilters();
      navigate("chat");
    } catch (e) {
      if (stamp !== generation) return;
      sending = false;
      btn.disabled = q.readOnly = false;
      btn.textContent = "发送分析 ↑";
      if (e.status === 409) navigate("chat");
      else {
        run(loadHistory());
        throw e;
      }
    }
  }
}
function watch(active, stamp) {
  const endpoint = w() + "/runs/" + active.run_id;
  const progress = $("#stage"),
    cancel = $("#cancel");
  const valid = () => generation === stamp;
  const update = (info) => {
    if (!valid() || info.run_id !== active.run_id) return;
    if (terminal(info.status)) {
      navigate("chat");
      return;
    }
    cancel.disabled = info.status === "CANCEL_REQUESTED";
    progress.textContent = cancel.disabled
      ? "正在取消…"
      : stages[info.stage] || labels[info.status];
  };
  update(active);
  cancel.onclick = () => {
    cancel.disabled = true;
    run(
      api(endpoint + "/cancel", "POST")
        .then(update)
        .catch((e) => {
          if (valid()) cancel.disabled = false;
          throw e;
        }),
    );
  };
  if (window.EventSource) {
    stream = new EventSource("/api/v1" + endpoint + "/events");
    for (const kind of ["queued", "stage", "retry", "terminal"]) {
      stream.addEventListener(kind, (e) => {
        if (valid()) update(JSON.parse(e.data));
      });
    }
    stream.onerror = () => {
      if (valid()) progress.textContent = "连接中断，正在恢复任务进度…";
    };
  }
  // EventSource handles Last-Event-ID. A single fallback poll covers silent disconnections.
  async function check() {
    if (!valid()) return;
    try {
      update(await api(endpoint));
    } catch (e) {
      if (!valid()) return;
      if ([401, 403, 404].includes(e.status)) {
        stop();
        report(e);
        return;
      }
      progress.textContent = "等待网络恢复…";
    }
    if (valid()) poll = setTimeout(check, 2500);
  }
  poll = setTimeout(check, 2500);
}

async function messageHtml(m) {
  if (m.role === "user") {
    const active = !terminal(m.run.status);
    return `<div class="user-message"><div class="user-bubble">${esc(m.content)}</div>
     <div class="question-meta">${esc(localTime(m.created_at))} ${active ? "" : `<button class="link" data-reask="${esc(m.id)}">重新提问</button>`}</div></div>
      ${active ? '<div class="progress" role="status"><span class="spinner"></span><span id="stage"></span><button id="cancel">取消</button></div>' : ""}`;
  }
  let card = `<div class="response ${["FAILED", "REJECTED"].includes(m.run.status) ? "error" : ""}">
    <b>${esc(labels[m.run.status])}</b><p>${esc(m.content)}</p>${m.run.error_code ? `<code>${esc(m.run.error_code)}</code>` : ""}</div>`;
  if (m.run.status === "SUCCEEDED") {
    try {
      card = resultCard(await api(w() + "/runs/" + m.run.run_id + "/result"));
    } catch (e) {
      if ([401, 403, 404].includes(e.status)) throw e;
      card = `<div class="error">${esc(e.message)} <button class="link" data-reload>重新加载</button></div>`;
    }
  }
  return `<div class="assistant"><span class="assistant-icon">✦</span><div>${card}</div></div>`;
}
async function chat(container, stamp) {
  composer(stamp);
  const endpoint = selected
    ? w() + "/conversations/" + selected.id + "/messages?latest=true&limit=21"
    : "";
  const questions = new Map();
  const btn = $("#composer button");
  const messages = endpoint ? await api(endpoint) : [];
  if (stamp !== generation) return;
  container.onclick = (e) => {
    const target = e.target.closest("button");
    if (!target) return;
    if (target.hasAttribute("data-example"))
      fill(examples[Number(target.dataset.example)]);
    if (target.hasAttribute("data-reask"))
      fill(questions.get(target.dataset.reask));
    if (target.hasAttribute("data-reload")) navigate("chat");
  };
  if (!messages.length) {
    container.innerHTML = welcome();
    btn.disabled = false;
    return;
  }
  container.innerHTML =
    '<button class="link" id="older" hidden>加载更早消息</button><div id="messages"></div>';
  const older = $("#older"),
    list = $("#messages");
  async function prepend(batch) {
    const items = batch.slice(-20);
    const html = await Promise.all(items.map(messageHtml));
    if (stamp !== generation) return;
    for (const m of items)
      if (m.role === "user") questions.set(m.id, m.content);
    const height = container.scrollHeight;
    list.insertAdjacentHTML("afterbegin", html.join(""));
    older.hidden = batch.length <= 20;
    container.scrollTop += container.scrollHeight - height;
    older.onclick = () => run(loadEarlier(items[0].id));
  }
  async function loadEarlier(id) {
    older.disabled = true;
    try {
      const batch = await api(endpoint + "&before=" + encodeURIComponent(id));
      if (stamp === generation) await prepend(batch);
    } finally {
      older.disabled = false;
    }
  }
  await prepend(messages);
  if (stamp !== generation) return;
  const active = messages.find(
    (m) => m.role === "user" && !terminal(m.run.status),
  )?.run;
  btn.disabled = !!active;
  if (active) watch(active, stamp);
  container.scrollTop = container.scrollHeight;
}

async function dictionary(container, g) {
  const s = await api(w() + "/datasets/" + did + "/semantic");
  if (g !== generation) return;
  container.innerHTML =
    '<div class="page-card"><h3>' +
    esc(s.name) +
    '</h3><p class="muted">' +
    esc(s.date_min) +
    " 至 " +
    esc(s.date_max) +
    " · " +
    esc(s.timezone) +
    " · 语义版本 " +
    esc(s.semantic_version) +
    '</p></div><h3>指标口径</h3><div class="dictionary-grid">' +
    s.metrics
      .map(
        (m) =>
          '<article class="page-card"><span class="tag">' +
          esc(m.unit) +
          "</span><h3>" +
          esc(m.label) +
          "</h3><p>" +
          esc(m.definition) +
          "</p><code>" +
          esc(m.id) +
          "</code></article>",
      )
      .join("") +
    '</div><h3>支持维度</h3><div class="page-card">' +
    Object.entries(s.dimensions)
      .map(
        ([k, v]) =>
          "<p><b>" +
          esc(v) +
          '</b> <span class="muted">' +
          esc((s.filter_values[k] || []).join(" / ")) +
          "</span></p>",
      )
      .join("") +
    "</div>";
}

const millis = (v) => (v == null ? "—" : `${v} ms`);
const cost = (v) => (v == null ? "—" : `$${v.toFixed(6)}`);
function runDetails(r) {
  return `<details class="run-detail"><summary>
      ${badge(r.status)} <code>${esc(r.run_id.slice(0, 8))}</code>
      ${esc(localTime(r.created_at))} · ${esc(stages[r.stage] || r.stage)} · ${millis(r.duration_ms)}
      ${r.error_code ? `<span class="tag bad">${esc(r.error_code)}</span>` : ""}
     </summary>
      <p>任务 ID <code>${esc(r.run_id)}</code></p>
      <p>排队 ${millis(r.queue_ms)} · 执行 ${millis(r.duration_ms)} · 尝试 ${r.attempt} 次</p>
      <p>${r.provider ? `模型 ${esc(r.provider)} · ${esc(r.tokens)} Token · 预估 ${cost(r.estimated_cost)}` : "无模型调用记录"}</p>
      ${r.calls.map((c) => `<p>${esc(c.model)} · ${esc(c.status)} · 输入 ${esc(c.input_tokens)} / 输出 ${esc(c.output_tokens)} Token · ${cost(c.estimated_cost)}</p>`).join("")}
      ${r.spans.length ? `<div class="table-scroll"><table><thead><tr><th>尝试</th><th>节点</th><th>状态</th><th>耗时</th></tr></thead><tbody>${r.spans.map((s) => `<tr><td>${s.attempt}</td><td>${esc(stages[s.node] || s.node)}</td><td>${esc(s.status)}</td><td>${millis(s.elapsed_ms)}</td></tr>`).join("")}</tbody></table></div>` : '<p class="muted">暂无节点追踪记录</p>'}
   </details>`;
}
async function runs(container, stamp) {
  const params = {
    status: runFilter.status,
    run_id: runFilter.q,
    error_code: runFilter.code || "",
    offset: runFilter.offset,
    limit: perPage,
  };
  const d = await api(w() + "/admin/runs?" + new URLSearchParams(params));
  if (stamp !== generation) return;
  if (!d.items.length && params.offset) {
    runFilter.offset = 0;
    navigate("runs");
    return;
  }
  const stats = d.stats;
  const values = [
    ["任务总数", d.total],
    [
      "终态成功率",
      stats.success_rate == null
        ? "—"
        : (100 * stats.success_rate).toFixed(1) + "%",
    ],
    ["执行 P50", millis(stats.p50_ms)],
    ["执行 P95", millis(stats.p95_ms)],
    ["排队 P95", millis(stats.queue_p95_ms)],
    ["模型调用", stats.model_calls],
    ["Token", stats.tokens],
    ["预估费用（美元）", cost(stats.estimated_cost)],
  ];
  container.innerHTML = `<h3>空间概览</h3>
    <div class="metric-grid monitor">${values.map(([k, v]) => `<div class="metric"><span>${k}</span><strong>${esc(v)}</strong></div>`).join("")}</div>
    <p class="subtle">耗时统计取最近 ${stats.sample_size} 条有执行起止时间的任务。成功率以全部终态任务为分母。</p>
    <p class="summary-tags">${Object.entries(d.counts)
      .map(([s, n]) => `<span>${badge(s)} ${n}</span>`)
      .join("")}</p>
    <section class="page-card"><h3>运行记录 · ${d.matched} 条</h3>
    <form id="filters">
      <select aria-label="任务状态" name="status">${statusOptions(params.status)}</select>
      <select aria-label="错误分类" name="code"><option value="">全部错误码</option>${Object.entries(
        d.errors,
      )
        .map(
          ([k, n]) =>
            `<option value="${esc(k)}" ${k === params.error_code ? "selected" : ""}>${esc(k)} (${n})</option>`,
        )
        .join("")}</select>
      <input type="search" name="q" placeholder="任务 ID 前缀" aria-label="任务 ID 前缀" maxlength="36" value="${esc(params.run_id)}">
      <button class="primary">查询</button><button type="reset">重置</button><button type="button" id="refresh">刷新</button>
    </form>
    ${d.items.map(runDetails).join("") || '<p class="muted">暂无匹配任务</p>'}
    ${d.matched > perPage ? pager(params.offset, params.offset + d.items.length < d.matched) : ""}</section>`;
  const form = $("#filters");
  form.onsubmit = (e) => {
    e.preventDefault();
    runFilter = { ...Object.fromEntries(new FormData(form)), offset: 0 };
    navigate("runs");
  };
  form.onreset = () => {
    runFilter = cleanFilters();
    navigate("runs");
  };
  form
    .querySelectorAll("select")
    .forEach((el) => (el.onchange = () => form.requestSubmit()));
  $("#refresh").onclick = () => navigate("runs");
  bindPager(container, runFilter, async () => navigate("runs"));
}
async function members(container, stamp) {
  const data = await api(w() + "/admin/members");
  if (stamp !== generation) return;
  const admins = data.filter((m) => m.role === "admin").length;
  container.innerHTML = `<section class="page-card"><h3>工作空间成员 · ${data.length} 人</h3>
     <p class="muted">有 ${admins} 位管理员。空间必须保留至少一位管理员。</p>
     <div class="table-scroll"><table><thead><tr><th>账号</th><th>角色</th></tr></thead><tbody>
       ${data
         .map(
           (
             m,
           ) => `<tr><td>${esc(m.email)}${m.user_id === profile.id ? "（我）" : ""}</td><td>
        <select aria-label="${esc(m.email)} 的角色" data-member="${esc(m.user_id)}" ${m.role === "admin" && admins === 1 ? 'disabled title="最后一位管理员"' : ""}>
        <option value="analyst" ${m.role === "analyst" ? "selected" : ""}>分析员</option>
        <option value="admin" ${m.role === "admin" ? "selected" : ""}>管理员</option></select></td></tr>`,
         )
         .join("")}
     </tbody></table></div></section>`;
  async function change(el, m) {
    const role = el.value;
    if (
      !confirm(
        `将 ${m.email} 的角色改为${role === "admin" ? "管理员" : "分析员"}？`,
      )
    ) {
      el.value = m.role;
      return;
    }
    el.disabled = true;
    try {
      await api(w() + "/admin/members/" + m.user_id, "PATCH", { role });
      if (stamp !== generation) return;
      if (profile.id === m.user_id) {
        membership().role = role;
        navigate("chat");
      } else navigate("members");
    } catch (e) {
      if (stamp !== generation) return;
      el.value = m.role;
      el.disabled = false;
      throw e;
    }
  }
  container
    .querySelectorAll("[data-member]")
    .forEach((el, i) => (el.onchange = () => run(change(el, data[i]))));
}
(async () => {
  try {
    profile = await api("/auth/me");
    csrf = profile.csrf_token;
    await initialize();
  } catch (e) {
    login();
    if (e.status !== 401) report(e);
  }
})();
