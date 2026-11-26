const VIEWS = [
  ["timeline", "时间线", "events"],
  ["position", "持仓", "holdings"],
  ["watchlist", "观察", "watching"],
  ["config", "配置", "sources"],
  ["runlog", "日志", "logs"],
];

const TYPE_LABEL = {
  earnings: "财报", product: "产品", legal: "诉讼", mna: "并购",
  policy: "政策", election: "选举", conflict: "战争", geopol: "地缘",
  management: "人事", other: "其他",
};
const SCOPE_LABEL = { market: "全局", industry: "行业", company: "公司" };
const SEVERITY_LABEL = { low: "低", medium: "中", high: "高", critical: "严重" };
const STATUS_LABEL = { open: "跟踪中", watching: "观察", closed: "已结束" };

const state = {
  view: "timeline",
  eventId: null,
  data: null,
  open: new Set(),
  filter: "all",
  query: "",
  sending: false,
  logs: [],
  fear: null,
};

const nav = document.getElementById("nav");
const stage = document.getElementById("stage");
const log = document.getElementById("log");
const form = document.getElementById("composer");
const draft = document.getElementById("draft");
const context = document.getElementById("context");
const prompts = document.getElementById("prompts");
const railFoot = document.getElementById("rail-foot");

const PROMPTS = [
  "把握最高的分支会怎样传到持仓？",
  "这条事件的有效期该怎么定？",
  "现在的信息源盖住了哪些代码？",
];

function esc(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function todayISO() {
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
}

function fmtDate(iso) {
  if (!iso) return "—";
  const [y, m, d] = iso.split("-");
  return `${y}.${m}.${d}`;
}

function pct(value) {
  return `${Math.round(Number(value || 0) * 100)}%`;
}

function events() { return state.data?.events || []; }
function book() { return state.data?.book || []; }
function currentEvent() { return events().find((item) => item.id === state.eventId) || null; }

function isUpcoming(item) {
  return Boolean(item.date) && item.date >= todayISO();
}

function daysUntil(iso) {
  const start = new Date(`${todayISO()}T00:00:00`);
  const end = new Date(`${iso}T00:00:00`);
  return Math.round((end - start) / 86400000);
}

function whenLabel(item) {
  if (!item.date) return "日期未定";
  if (!isUpcoming(item)) return fmtDate(item.date);
  const days = daysUntil(item.date);
  if (days === 0) return "今天";
  if (days === 1) return "明天";
  return `${days} 天后 · ${fmtDate(item.date)}`;
}
function isDue(item) {
  return item.status !== "closed" && item.review_on && item.review_on <= todayISO();
}
function isExpired(item) {
  return item.status !== "closed" && item.valid_until && item.valid_until < todayISO();
}

function touches(symbol, sector) {
  return events().filter((item) =>
    item.scope === "market"
    || (item.tickers || []).includes(symbol)
    || (item.chains || []).includes(symbol)
    || (item.scope === "industry" && sector && (item.industries || []).includes(sector))
  );
}

function counts() {
  const rows = book();
  return {
    events: events().filter(isUpcoming).length,
    holdings: rows.filter((row) => row.holding).length,
    watching: rows.filter((row) => !row.holding).length,
    sources: (state.data?.sources?.active || []).length,
    due: events().filter(isDue).length,
    logs: state.logs.length,
  };
}

function pills(item) {
  const bits = [
    `<span class="pill ${esc(item.scope)}">${esc(SCOPE_LABEL[item.scope] || item.scope)}</span>`,
    `<span class="pill">${esc(TYPE_LABEL[item.event_type] || item.event_type)}</span>`,
  ];
  if (isUpcoming(item)) bits.unshift('<span class="pill ahead">预判</span>');
  if (item.severity === "high" || item.severity === "critical") {
    bits.push(`<span class="pill high">${esc(SEVERITY_LABEL[item.severity] || item.severity)}</span>`);
  }
  if (isExpired(item)) bits.push('<span class="pill high">已过期</span>');
  else if (isDue(item)) bits.push('<span class="pill due">待复核</span>');
  return bits.join("");
}

function renderNav() {
  const c = counts();
  const badge = { events: c.events, holdings: c.holdings, watching: c.watching, sources: c.sources, logs: c.logs };
  nav.innerHTML = VIEWS.map(([id, label, key]) => {
    const current = id === state.view ? ' aria-current="page"' : "";
    return `<button type="button" data-view="${id}"${current}><span>${label}</span><small>${badge[key] ?? ""}</small></button>`;
  }).join("");
}

const FEAR_ZONES = [
  [0, 25, "extreme"],
  [25, 45, "fear"],
  [45, 55, "neutral"],
  [55, 75, "greed"],
  [75, 100, "extreme-greed"],
];

function fearPoint(score, radius, cx, cy) {
  const theta = Math.PI * (1 - score / 100);
  return [cx + radius * Math.cos(theta), cy - radius * Math.sin(theta)];
}

const FEAR_NAMES = {
  extreme: "极度恐慌",
  fear: "恐慌",
  neutral: "中性",
  greed: "贪婪",
  "extreme-greed": "极度贪婪",
};
const DIAL = { cx: 110, cy: 104, outer: 96, inner: 60 };

function fearZone(score) {
  return FEAR_ZONES.find(([from, to]) => score >= from && score < (to === 100 ? 101 : to))?.[2] || "neutral";
}

function fearSector(from, to) {
  const { cx, cy, outer, inner } = DIAL;
  const [x1, y1] = fearPoint(from, outer, cx, cy);
  const [x2, y2] = fearPoint(to, outer, cx, cy);
  const [x3, y3] = fearPoint(to, inner, cx, cy);
  const [x4, y4] = fearPoint(from, inner, cx, cy);
  return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${outer} ${outer} 0 0 1 ${x2.toFixed(2)} ${y2.toFixed(2)} L ${x3.toFixed(2)} ${y3.toFixed(2)} A ${inner} ${inner} 0 0 0 ${x4.toFixed(2)} ${y4.toFixed(2)} Z`;
}

function fearSpin(score) {
  const theta = Math.PI * (1 - score / 100);
  let deg = (Math.atan2(Math.cos(theta), Math.sin(theta)) * 180) / Math.PI;
  if (deg > 90) deg -= 180;
  if (deg < -90) deg += 180;
  return deg;
}

function fearNeedle(score) {
  const { cx, cy } = DIAL;
  const theta = Math.PI * (1 - score / 100);
  const tip = 58;
  const base = 18;
  const half = 3.4;
  const px = Math.sin(theta);
  const py = Math.cos(theta);
  const tx = cx + tip * Math.cos(theta);
  const ty = cy - tip * Math.sin(theta);
  const bx = cx + base * Math.cos(theta);
  const by = cy - base * Math.sin(theta);
  return `${tx.toFixed(2)},${ty.toFixed(2)} ${(bx + half * px).toFixed(2)},${(by + half * py).toFixed(2)} ${(bx - half * px).toFixed(2)},${(by - half * py).toFixed(2)}`;
}

function renderFoot() {
  const fear = state.fear;
  const score = Number(fear?.score);
  const ready = fear && Number.isFinite(score);
  const zone = ready ? fear.zone || fearZone(score) : "";
  const { cx, cy, inner, outer } = DIAL;
  const wedges = FEAR_ZONES.map(([from, to, name]) => {
    const active = zone === name;
    const gap = 0.55;
    return `<path class="fear-wedge${active ? ` on ${name}` : ""}" d="${fearSector(from + gap, to - gap)}"/>`;
  }).join("");
  const labels = FEAR_ZONES.map(([from, to, name]) => {
    const mid = (from + to) / 2;
    const [x, y] = fearPoint(mid, (inner + outer) / 2, cx, cy);
    const active = zone === name ? " on" : "";
    const word = FEAR_NAMES[name];
    const long = word.length > 2 ? " long" : "";
    const spin = `translate(${x.toFixed(2)} ${y.toFixed(2)}) rotate(${fearSpin(mid).toFixed(2)})`;
    return `<text class="fear-name${active}${long}" x="0" y="0" transform="${spin}">${word}</text>`;
  }).join("");
  let dots = "";
  let scale = "";
  for (let mark = 0; mark <= 100; mark += 5) {
    const major = mark % 25 === 0;
    const [x, y] = fearPoint(mark, 48, cx, cy);
    dots += `<circle class="fear-dot${major ? " major" : ""}" cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="${major ? 1.8 : 1.15}"/>`;
    if (major) {
      const [nx, ny] = fearPoint(mark, 36, cx, cy);
      scale += `<text class="fear-scale" x="${nx.toFixed(2)}" y="${ny.toFixed(2)}">${mark}</text>`;
    }
  }
  const needle = ready ? `<polygon class="fear-needle" points="${fearNeedle(score)}"/>` : "";
  const shown = ready ? fear.display : "—";
  const when = fear?.source_label || (fear?.source_at ? fmtLogTime(fear.source_at) : "");
  const label = ready ? fear.label || FEAR_NAMES[zone] || "" : "读取中";
  railFoot.innerHTML = `<figure class="fear${zone ? ` zone-${zone}` : ""}">
    <figcaption class="fear-kicker"><span>CNN 恐慌贪婪</span></figcaption>
    <svg viewBox="0 0 220 118" role="img" aria-label="${esc(ready ? `CNN 美股恐慌贪婪 ${shown}，${label}，${when}` : "CNN 恐慌贪婪尚未取得")}">
      ${wedges}
      ${labels}
      ${dots}
      ${scale}
      ${needle}
      <text class="fear-num" x="${cx}" y="${cy + 1}">${esc(shown)}</text>
    </svg>
    <p class="fear-meta"><span class="fear-label">${esc(label)}</span>${when ? ` · ${esc(when)}` : ""}</p>
  </figure>`;
}

function renderContext() {
  const event = currentEvent();
  context.textContent = event ? `当前事件 · ${event.title}` : "未选择事件。可询问账面和信息源。";
}

function visibleEvents() {
  const q = state.query.trim().toLowerCase();
  return events().filter((item) => {
    if (state.filter === "upcoming" && !isUpcoming(item)) return false;
    if (state.filter === "past" && isUpcoming(item)) return false;
    if (state.filter === "due" && !isDue(item) && !isExpired(item)) return false;
    const scopeFilters = ["market", "industry", "company"];
    if (scopeFilters.includes(state.filter) && item.scope !== state.filter) return false;
    if (!q) return true;
    const hay = `${item.title} ${(item.tickers || []).join(" ")} ${item.event_type}`.toLowerCase();
    return hay.includes(q);
  });
}

function queueButton(item) {
  return `<button type="button" class="event-item" data-event="${esc(item.id)}" ${item.id === state.eventId ? 'aria-current="true"' : ""}>
      <span class="when">${esc(whenLabel(item))}</span>
      <span class="name" title="${esc(item.title)}">${esc(item.title)}</span>
      <span class="pills">${pills(item)}</span>
    </button>`;
}

function renderTimeline() {
  const list = visibleEvents();
  const event = currentEvent();
  const filters = [
    ["all", "全部"],
    ["upcoming", "即将发生"],
    ["past", "已发生"],
    ["market", "全局"],
    ["industry", "行业"],
    ["company", "公司"],
    ["due", "待处理"],
  ].map(([id, label]) => `<button type="button" data-filter="${id}" aria-pressed="${state.filter === id}">${label}</button>`).join("");

  const upcoming = list.filter(isUpcoming).sort((a, b) => a.date.localeCompare(b.date));
  const past = list.filter((item) => !isUpcoming(item)).sort((a, b) => b.date.localeCompare(a.date));
  const group = (title, rows, ahead) => {
    if (!rows.length && state.filter !== "all" && state.filter !== (ahead ? "upcoming" : "past")) return "";
    if (!rows.length && (state.filter === "upcoming" || state.filter === "past" || state.query)) return "";
    const empty = ahead ? "还没有排期。把笔记的 date 写在今天之后，就会出现在这里做预判。" : "没有已发生的事件。";
    return `<p class="queue-label ${ahead ? "ahead" : ""}"><span>${title}</span><span>${rows.length}</span></p>
      ${rows.length ? rows.map(queueButton).join("") : `<p class="hint">${empty}</p>`}`;
  };
  const queue = `${group("即将发生", upcoming, true)}${group("已发生", past, false)}` || '<p class="hint">没有符合条件的事件。</p>';

  let detail = '<div class="detail"><p class="hint">从左侧选择一条事件。</p></div>';
  if (event) {
    const branches = [...(event.scenarios || [])].sort((a, b) => b.confidence - a.confidence);
    const scenarios = branches.length
      ? `<div class="section-label"><h2>预测分支</h2><span>把握，互不归一</span></div>
         ${branches.map((branch) => {
           const opened = state.open.has(branch.id);
           const chips = (branch.tickers || []).map((ticker) => `<span class="chip">${esc(ticker)}</span>`).join("");
           return `<article class="scenario ${opened ? "open" : ""}">
             <button type="button" class="scenario-toggle" data-branch="${esc(branch.id)}" aria-expanded="${opened}">
               <span class="sid">${esc(branch.id)}</span>
               <span class="slabel" title="${esc(branch.label)}">${esc(branch.label)}</span>
               <span class="spct">${pct(branch.confidence)}</span>
             </button>
             <div class="bar" aria-hidden="true"><i style="width:${Math.max(2, Math.round(branch.confidence * 100))}%"></i></div>
             ${opened ? `<div class="sbody">${esc(branch.knock_on || "这一支还没有写下传导。")}${chips ? `<div class="chips">${chips}</div>` : ""}</div>` : ""}
           </article>`;
         }).join("")}`
      : `<div class="summary">${esc(event.summary || "这条事件还没有分支。")}</div>`;

    detail = `<div class="detail">
      <div class="detail-kicker">
        <span>${isUpcoming(event) ? whenLabel(event) : fmtDate(event.date)}</span>
        ${pills(event)}
        <span class="pill">${esc(STATUS_LABEL[event.status] || event.status)}</span>
      </div>
      <h1>${esc(event.title)}</h1>
      <div class="meta">
        <div><span>复核日</span><b>${fmtDate(event.review_on)}</b></div>
        <div><span>有效期至</span><b>${event.valid_until ? fmtDate(event.valid_until) : "不设"}</b></div>
        <div><span>严重度</span><b>${esc(SEVERITY_LABEL[event.severity] || event.severity || "—")}</b></div>
      </div>
      ${event.summary ? `<div class="summary">${esc(event.summary)}</div>` : ""}
      ${event.valid_basis ? `<p class="hint">${esc(event.valid_basis)}</p>` : ""}
      ${scenarios}
    </div>`;
  }

  stage.innerHTML = `<div class="work">
    <aside class="queue">
      <div class="queue-tools">
        <input id="q" type="search" placeholder="搜索标题或代码" value="${esc(state.query)}" />
        <div class="filters">${filters}</div>
      </div>
      ${queue}
    </aside>
    ${detail}
  </div>`;
}

function stat(value, label) {
  return `<div class="stat"><b>${value}</b><span>${label}</span></div>`;
}

function nameCell(row) {
  return `<div><span class="symbol">${esc(row.symbol)}</span><div class="hint sub">${esc(row.name || "")}</div></div>`;
}

function renderPosition() {
  const c = counts();
  const holdings = book().filter((row) => row.holding);
  const watching = book().filter((row) => !row.holding);
  const holdingTable = holdings.length
    ? table(holdings)
    : `<div class="empty"><strong>还没有持仓</strong>在观察列表里把 holding 改成 true 之后，这家公司的产业链来源才会打开。下面仍是正在观察的代码。</div>`;
  stage.innerHTML = `<div class="page">
    <div class="page-head">
      <div><h1>持仓</h1><p>只有持仓会把上下游披露算进信息源。</p></div>
      <div class="stats">${stat(c.holdings, "持仓")}${stat(c.watching, "观察")}${stat(c.due, "待复核")}</div>
    </div>
    ${holdingTable}
    <div class="block"><h2>观察中</h2>${table(watching)}</div>
  </div>`;
}

function table(rows) {
  if (!rows.length) return '<p class="hint">没有代码。</p>';
  const body = rows.map((row) => {
    const related = touches(row.symbol, row.sector);
    const themes = (row.themes || []).map((theme) => `<span class="chip">${esc(theme)}</span>`).join("");
    return `<tr>
      <td>${nameCell(row)}</td>
      <td>${esc(row.sector || "—")}</td>
      <td>${themes || "—"}</td>
      <td>${esc(row.line || row.notes || "—")}</td>
      <td>${related.length}</td>
    </tr>`;
  }).join("");
  return `<div class="table-wrap"><table>
    <thead><tr><th>代码</th><th>行业</th><th>主题</th><th>关注点</th><th>相关事件</th></tr></thead>
    <tbody>${body}</tbody>
  </table></div>`;
}

function renderWatchlist() {
  stage.innerHTML = `<div class="page">
    <div class="page-head">
      <div><h1>观察列表</h1><p>主题决定要不要打开 BIS、制裁或选举来源。</p></div>
      <div class="stats">${stat(book().length, "代码")}</div>
    </div>
    ${table(book())}
  </div>`;
}

function renderConfig() {
  const roles = (state.data.roles || []).map((role) => `
    <article class="card">
      <h3>${esc(role.title)}</h3>
      <p>${esc(role.provider)} · ${esc(role.model || "未设模型")}</p>
      <div class="rowline"><span>${esc(role.id)}</span>${role.ready ? '<span class="pill ok">密钥就绪</span>' : '<span class="pill due">缺密钥</span>'}</div>
    </article>`).join("");
  const sourceRow = (item, on) => `<tr>
    <td><span class="symbol">${esc(item.id)}</span><div>${esc(item.name)}</div></td>
    <td>${on ? `<span class="pill ${esc(item.scope)}">${esc(SCOPE_LABEL[item.scope] || item.scope || "—")}</span>` : '<span class="pill off">未打开</span>'}</td>
    <td>${esc(item.reason)}</td>
    <td>${(item.covered || []).map((code) => `<span class="chip">${esc(code)}</span>`).join(" ") || "—"}</td>
  </tr>`;
  const active = state.data.sources?.active || [];
  const inactive = state.data.sources?.inactive || [];
  stage.innerHTML = `<div class="page">
    <div class="page-head">
      <div><h1>配置</h1><p>角色和信息源由库里的配置与当前书单算出。密钥不在此显示。</p></div>
      <div class="stats">${stat(active.length, "在用来源")}${stat((state.data.roles || []).filter((role) => role.ready).length, "密钥就绪")}</div>
    </div>
    <div class="cards">${roles}</div>
    <div class="block"><h2>信息源</h2>
      <div class="table-wrap"><table>
        <thead><tr><th>来源</th><th>状态</th><th>原因</th><th>覆盖</th></tr></thead>
        <tbody>${active.map((item) => sourceRow(item, true)).join("")}${inactive.map((item) => sourceRow(item, false)).join("")}</tbody>
      </table></div>
    </div>
  </div>`;
}

const LEVEL_LABEL = { info: "信息", warn: "注意", error: "失败" };

function fmtLogTime(iso) {
  if (!iso) return "—";
  const match = String(iso).match(/(\d{2})-(\d{2})T(\d{2}:\d{2}:\d{2})/);
  return match ? `${match[1]}-${match[2]} ${match[3]}` : iso;
}

function renderRunlog() {
  const items = state.logs;
  const rows = items.length
    ? items.map((item) => `<div class="run-line ${esc(item.level)}">
        <time>${esc(fmtLogTime(item.at))}</time>
        <span class="pill ${item.level === "error" ? "high" : item.level === "warn" ? "due" : ""}">${esc(LEVEL_LABEL[item.level] || item.level)}</span>
        <span>${esc(item.message)}</span>
      </div>`).join("")
    : '<p class="hint">这次运行还没有日志。</p>';
  stage.innerHTML = `<div class="page">
    <div class="page-head">
      <div>
        <h1>日志</h1>
        <p>只留在这次进程的内存里。退出即清空，早于 30 天的也会丢掉。不写入库。</p>
      </div>
      <div class="stats">${stat(items.length, "条")}</div>
    </div>
    <div class="runlog">${rows}</div>
  </div>`;
}

function renderStage() {
  if (!state.data && state.view !== "runlog") return;
  if (state.view === "timeline") renderTimeline();
  else if (state.view === "position") renderPosition();
  else if (state.view === "watchlist") renderWatchlist();
  else if (state.view === "runlog") renderRunlog();
  else renderConfig();
  renderContext();
}

function renderLog() {
  const thread = state.data?.thread || [];
  prompts.hidden = thread.length > 0;
  if (!thread.length) {
    log.innerHTML = '<p class="hint">线程写在库的 System/grok-thread.json。提问会带上当前打开的事件。</p>';
    return;
  }
  log.innerHTML = thread.map((item) => {
    const kind = item.role === "user" ? "user" : (item.system ? "system" : "assistant");
    const who = item.role === "user" ? "你" : "Grok";
    return `<div class="msg ${kind}"><span class="who">${who}</span><p>${esc(item.content)}</p></div>`;
  }).join("");
  log.scrollTop = log.scrollHeight;
}

function render() {
  renderNav();
  renderFoot();
  renderStage();
  renderLog();
}

function selectEvent(id) {
  state.eventId = id;
  state.view = "timeline";
  state.open = new Set();
  const chosen = currentEvent();
  const top = [...(chosen?.scenarios || [])].sort((a, b) => b.confidence - a.confidence)[0];
  if (top) state.open.add(top.id);
  render();
}

let logTimer = 0;

async function refreshLogs() {
  try {
    const response = await fetch("/api/run-log");
    if (!response.ok) return;
    const payload = await response.json();
    state.logs = payload.items || [];
  } catch (error) {
    return;
  }
  renderNav();
  if (state.view === "runlog") renderRunlog();
}

function watchLogs() {
  window.clearInterval(logTimer);
  logTimer = 0;
  if (state.view !== "runlog") return;
  logTimer = window.setInterval(refreshLogs, 4000);
}

nav.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-view]");
  if (!button) return;
  state.view = button.dataset.view;
  render();
  watchLogs();
  if (state.view === "runlog") refreshLogs();
});

stage.addEventListener("click", (event) => {
  const filter = event.target.closest("button[data-filter]");
  if (filter) {
    state.filter = filter.dataset.filter;
    renderStage();
    return;
  }
  const item = event.target.closest("button[data-event]");
  if (item) {
    selectEvent(item.dataset.event);
    return;
  }
  const branch = event.target.closest("button[data-branch]");
  if (!branch) return;
  const id = branch.dataset.branch;
  if (state.open.has(id)) state.open.delete(id);
  else state.open.add(id);
  renderStage();
});

stage.addEventListener("input", (event) => {
  if (event.target.id !== "q") return;
  state.query = event.target.value;
  const caret = event.target.selectionStart;
  renderStage();
  const input = document.getElementById("q");
  if (input) {
    input.focus();
    input.setSelectionRange(caret, caret);
  }
});

prompts.innerHTML = PROMPTS.map((text) => `<button type="button" class="prompt" data-prompt="${esc(text)}">${esc(text)}</button>`).join("");
prompts.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-prompt]");
  if (!button) return;
  draft.value = button.dataset.prompt;
  draft.focus();
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const message = draft.value.trim();
  if (!message || state.sending) return;
  state.sending = true;
  form.querySelector("button").disabled = true;
  draft.value = "";
  state.data.thread.push({ role: "user", content: message });
  state.data.thread.push({ role: "assistant", content: "正在思考…", system: true });
  renderLog();
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, event: state.eventId || "" }),
    });
    const payload = await response.json();
    state.data.thread.pop();
    if (!response.ok) {
      state.data.thread.push({ role: "assistant", content: payload.error || "没有发出去。", system: true });
    } else {
      state.data.thread = payload.thread;
    }
  } catch (error) {
    state.data.thread.pop();
    state.data.thread.push({ role: "assistant", content: "界面连不上服务。", system: true });
  }
  state.sending = false;
  form.querySelector("button").disabled = false;
  renderLog();
  refreshLogs();
});

draft.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});

async function refreshFear() {
  try {
    const response = await fetch("/api/fear");
    if (!response.ok) return;
    state.fear = await response.json();
    renderFoot();
  } catch (error) {
    return;
  }
}

async function boot() {
  try {
    const response = await fetch("/api/bootstrap");
    if (!response.ok) throw new Error("bootstrap");
    state.data = await response.json();
  } catch (error) {
    stage.innerHTML = '<p class="loading">库没有读出来。确认容器在运行，然后刷新。</p>';
    return;
  }
  await refreshLogs();
  await refreshFear();
  window.setInterval(refreshFear, 60000);
  const upcoming = events().filter(isUpcoming).sort((a, b) => a.date.localeCompare(b.date));
  const first = upcoming[0] || events()[0];
  if (first) selectEvent(first.id);
  else render();
}

boot();
