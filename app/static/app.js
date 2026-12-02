const VIEWS = [
  ["brief", "综合", "brief"],
  ["events", "事件", "events"],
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
const EVENT_MARK = {
  earnings: "📊", product: "📦", legal: "⚖️", mna: "🤝",
  policy: "🏛️", election: "🗳️", conflict: "⚔️", geopol: "🌍",
  management: "👤", other: "📌",
};
const STANCE_MARK = { "加仓": "📈", "减仓": "📉", "持有": "➖" };

function eventMark(item) {
  const title = item?.title || "";
  if (/议息|FOMC|fomc/.test(title)) return "🏦";
  if (/选举/.test(title) || item?.event_type === "election") return "🗳️";
  if (/算力|芯片|出口管制/.test(title)) return "🖥️";
  if (/财报|业绩/.test(title)) return "📊";
  if (/诉讼|处罚/.test(title)) return "⚖️";
  if (/并购|收购|合并/.test(title)) return "🤝";
  if (/战争|冲突|停火/.test(title)) return "⚔️";
  return EVENT_MARK[item?.event_type] || "📌";
}
const SCOPE_LABEL = { market: "全局", industry: "行业", company: "公司" };
const SEVERITY_LABEL = { low: "低", medium: "中", high: "高", critical: "严重" };
const STATUS_LABEL = { open: "跟踪中", watching: "观察", closed: "已结束" };

const state = {
  view: "brief",
  eventId: null,
  started: "",
  data: null,
  open: new Set(),
  impactId: "",
  filter: "all",
  scope: "all",
  query: "",
  rosterId: "",
  rosterQuery: "",
  rosterFilter: "all",
  sending: false,
  logs: [],
  briefing: false,
  reasoning: "",
  reasonFor: "",
  reasonNote: "",
  fear: null,
  status: null,
  eventsRev: "",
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
  if (item.hypothetical || item.status === "closed") return false;
  if (item.impact_phase === "faded" || item.impact_phase === "priced_in") return false;
  if (item.date && item.date >= todayISO()) return true;
  return Boolean(item.pending);
}

function daysUntil(iso) {
  const start = new Date(`${todayISO()}T00:00:00`);
  const end = new Date(`${iso}T00:00:00`);
  return Math.round((end - start) / 86400000);
}

function whenLabel(item) {
  if (item.pending && (!item.date || item.date < todayISO())) {
    return item.review_on ? `尚未落地 · 复核 ${fmtDate(item.review_on)}` : "尚未落地";
  }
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

const CLEANUP_DAYS = 14;

function plusDays(iso, days) {
  const value = new Date(`${iso}T00:00:00`);
  value.setDate(value.getDate() + days);
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${value.getFullYear()}-${month}-${day}`;
}

function phaseOf(item) {
  if (isUpcoming(item)) return "ahead";
  if (item.impact_phase === "faded" || item.impact_phase === "priced_in") return item.impact_phase;
  const checked = item.phase_checked || "";
  if (isDue(item) && (!checked || checked < item.review_on)) return "review";
  return "live";
}

function cleanupOn(item) {
  if (item.impact_phase !== "faded" && item.impact_phase !== "priced_in") return "";
  if (!item.phase_checked) return "";
  const anchor = item.valid_until && item.valid_until > item.phase_checked ? item.valid_until : item.phase_checked;
  return plusDays(anchor, CLEANUP_DAYS);
}

function lifecycleLine(item) {
  if (item.hypothetical) return `<p class="hint">模板示例。不进入持仓判断，也不当作还在生效的研究。</p>`;
  const phase = phaseOf(item);
  const fallback = {
    ahead: "还没发生。发生之后，到复核日再判断影响还在不在。",
    review: "到了复核日。要判断影响还在、已经消退，还是已经计入价格。",
    live: "影响还在。复核日到了会再判一次。还在生效的笔记不会因为日子久了被删掉。",
    faded: "影响已经消退。",
    priced_in: "这件事已经反映在价格里，不再改下一步仓位。",
  };
  const cleanup = cleanupOn(item);
  const tail = cleanup ? ` ${fmtDate(cleanup)} 从库里删除。` : "";
  return `<p class="hint">${esc(item.phase_note || fallback[phase] || "")}${tail}</p>`;
}

function touches(symbol, sector) {
  return events().filter((item) =>
    !item.hypothetical && (
      item.scope === "market"
      || (item.tickers || []).includes(symbol)
      || (item.chains || []).includes(symbol)
      || (item.scope === "industry" && sector && (item.industries || []).includes(sector))
    )
  );
}

function counts() {
  const rows = book();
  return {
    events: events().length,
    holdings: rows.filter((row) => row.holding).length,
    watching: rows.filter((row) => !row.holding).length,
    sources: (state.data?.sources?.active || []).length,
    due: events().filter(isDue).length,
    logs: state.logs.length,
    brief: state.data?.brief?.stale ? "新" : "",
  };
}

function shortWhen(item) {
  if (item.pending && (!item.date || item.date < todayISO())) return "尚未落地";
  if (!item.date) return "日期未定";
  if (!isUpcoming(item)) return fmtDate(item.date);
  const days = daysUntil(item.date);
  if (days === 0) return "今天";
  if (days === 1) return "明天";
  return `${days} 天后`;
}

function pills(item, queue) {
  const bits = [
    `<span class="pill ${esc(item.scope)}">${esc(SCOPE_LABEL[item.scope] || item.scope)}</span>`,
    `<span class="pill"><span aria-hidden="true">${eventMark(item)}</span> ${esc(TYPE_LABEL[item.event_type] || item.event_type)}</span>`,
  ];
  if (item.hypothetical) bits.unshift('<span class="pill sample">模板</span>');
  else if (!queue && isUpcoming(item)) bits.unshift('<span class="pill ahead">预判</span>');
  if (item.severity === "high" || item.severity === "critical") {
    bits.push(`<span class="pill high">${esc(SEVERITY_LABEL[item.severity] || item.severity)}</span>`);
  }
  const phase = phaseOf(item);
  if (!item.hypothetical && phase === "review") bits.push('<span class="pill due">🔍 待判断</span>');
  else if (!item.hypothetical && phase === "live") bits.push('<span class="pill ink">🔄 影响还在</span>');
  else if (!item.hypothetical && phase === "faded") bits.push('<span class="pill ink">🌫️ 影响消退</span>');
  else if (!item.hypothetical && phase === "priced_in") bits.push('<span class="pill ink">✅ 已计入价格</span>');
  if (isExpired(item) && phase !== "faded" && phase !== "priced_in") bits.push('<span class="pill high">已过期</span>');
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

const LAMP_FALLBACK = [
  { id: "fetcher", label: "抓取", state: "wait", detail: "正在确认" },
  { id: "editor", label: "编辑", state: "wait", detail: "正在确认" },
  { id: "grok", label: "对话", state: "wait", detail: "正在确认" },
  { id: "news", label: "新闻", state: "wait", detail: "正在确认" },
];

function renderLamps() {
  const items = state.status?.items?.length ? state.status.items : LAMP_FALLBACK;
  const rows = items.map((item) => {
    const tone = ["off", "warn", "ok", "wait"].includes(item.state) ? item.state : "wait";
    const detail = item.detail || "正在确认";
    return `<li class="lamp ${tone}" title="${esc(detail)}" aria-label="${esc(item.label)}，${esc(detail)}"><i aria-hidden="true"></i><span>${esc(item.label)}</span></li>`;
  }).join("");
  return `<ul class="lamps">${rows}</ul>`;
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
  railFoot.innerHTML = `${renderLamps()}<figure class="fear${zone ? ` zone-${zone}` : ""}">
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
    if (state.scope !== "all" && item.scope !== state.scope) return false;
    if (!q) return true;
    const hay = `${item.title} ${(item.tickers || []).join(" ")} ${item.event_type}`.toLowerCase();
    return hay.includes(q);
  });
}

function bookRole(symbol) {
  const row = book().find((item) => item.symbol === symbol);
  if (!row) return "";
  return row.holding ? "持仓" : "观察";
}

function branchKey(event, branch) {
  return `${event?.id || ""}||${branch?.fork || ""}||${branch?.id || ""}`;
}

function sideNames(rows) {
  const items = rows || [];
  const stocks = items.filter((item) => item.kind !== "sector").map((item) => item.name);
  const sectors = items.filter((item) => item.kind === "sector").map((item) => item.name);
  return (stocks.length ? stocks : sectors).slice(0, 3);
}

function nodeTone(branch) {
  const bull = sideNames(branch.bullish).length;
  const bear = sideNames(branch.bearish).length;
  if (bull && !bear) return "good";
  if (bear && !bull) return "bad";
  if (bull && bear) return "mixed";
  return "ink";
}

function scenarioForks(event) {
  const forks = [];
  for (const branch of event.scenarios || []) {
    const name = branch.fork || "结果尚未发生时的预测";
    let fork = forks.find((item) => item.name === name);
    if (!fork) {
      fork = { name, parent: branch.parent || "", rows: [] };
      forks.push(fork);
    }
    fork.rows.push(branch);
  }
  return forks;
}

function tickerChips(rows, tone) {
  const names = sideNames(rows);
  if (!names.length) return "";
  const mark = tone === "good" ? "📈" : "📉";
  return `<span class="tags ${tone}">${names.map((name) => `<span>${mark} ${esc(name)}</span>`).join("")}</span>`;
}

function renderTreeNode(branch, pending) {
  const current = state.impactId === branch.id;
  const share = pending ? 0 : Math.max(0, Math.min(100, Math.round(Number(branch.confidence || 0) * 100)));
  const shown = pending ? "—" : pct(branch.confidence);
  return `<button type="button" class="tree-node ${nodeTone(branch)}${current ? " current" : ""}" data-branch="${esc(branch.id)}" aria-pressed="${current}">
    <span class="pct"><b>${shown}</b><span class="meter" aria-hidden="true"><i style="width:${share}%"></i></span></span>
    <span class="label">${esc(branch.label)}</span>
    ${tickerChips(branch.bullish, "good")}
    ${tickerChips(branch.bearish, "bad")}
  </button>`;
}

function renderTreeFork(fork, forks, pending) {
  const rows = [...fork.rows].sort((a, b) => b.confidence - a.confidence);
  const sum = rows.reduce((total, branch) => total + Number(branch.confidence || 0), 0);
  const mark = pending ? "待预测" : (Math.abs(sum - 1) <= 0.08 ? "预测概率" : "情景把握");
  const arms = rows.map((branch) => {
    const kids = forks.filter((item) => item.parent === branch.id);
    const nest = kids.length ? `<div class="tree-nest">${kids.map((item) => renderTreeFork(item, forks, pending)).join("")}</div>` : "";
    return `<div class="tree-arm">${renderTreeNode(branch, pending)}${nest}</div>`;
  }).join("");
  return `<section class="tree-fork"><p class="tree-q">${esc(fork.name)} <em>${mark}</em></p><div class="tree-row"><div class="tree-stack">${arms}</div></div></section>`;
}

function renderDiagram(event) {
  const forks = scenarioForks(event);
  const roots = forks.filter((fork) => !fork.parent);
  if (!roots.length) return event.summary ? "" : `<div class="summary">这条事件还没有预测。</div>`;
  const pending = Boolean(event?.forecast_pending);
  return `<div class="diagram">
    <div class="tree-anchor"><div class="tree-root"><small>事件</small>${esc(event.title)}</div></div>
    <div class="tree-col">${roots.map((fork) => renderTreeFork(fork, forks, pending)).join("")}</div>
  </div>`;
}

function leadBranch(event) {
  const rows = event?.scenarios || [];
  const roots = rows.filter((item) => !item.parent);
  const pool = roots.length ? roots : rows;
  return [...pool].sort((a, b) => b.confidence - a.confidence)[0] || null;
}

function focusedBranch(event) {
  const rows = event?.scenarios || [];
  const chosen = rows.find((item) => item.id === state.impactId);
  return chosen || leadBranch(event);
}

function impactItems(rows, emptyText) {
  if (!rows?.length) return `<p class="hint">${emptyText}</p>`;
  return `<ul>${rows.map((item) => {
    const tag = item.kind === "sector" ? "板块" : (bookRole(item.name) || "名单外");
    return `<li><div class="who"><b>${esc(item.name)}</b><span>${tag}</span></div>${item.note ? `<p>${esc(item.note)}</p>` : ""}</li>`;
  }).join("")}</ul>`;
}

function impactPanel(branch) {
  if (!branch) return "";
  const bull = branch.bullish || [];
  const bear = branch.bearish || [];
  const empty = !bull.length && !bear.length;
  const body = empty
    ? `<p class="flat">➖ 这一支不给持仓和观察新的方向。</p>`
    : `<div class="impact-grid">
        <div class="impact-col good"><h3><span aria-hidden="true">📈</span> 利好</h3>${impactItems(bull, "这一支没有新的利好。")}</div>
        <div class="impact-col bad"><h3><span aria-hidden="true">📉</span> 利空</h3>${impactItems(bear, "这一支没有新的利空。")}</div>
      </div>`;
  return `<section class="impact">
    <div class="section-label"><h2>利好与利空</h2><span>${esc(branch.id)} · ${esc(branch.label)}</span></div>
    <p class="hint">按这一支列出。持仓和观察里没出现的名字，这一支不动。</p>
    ${body}
  </section>`;
}

function impactLine(rows, tone) {
  if (!rows?.length) return "";
  const title = tone === "good" ? "📈 利好" : "📉 利空";
  return `<p class="hit ${tone}"><b>${title}</b> ${esc(rows.map((item) => item.name).join("、"))}</p>`;
}

function queueButton(item) {
  const codes = (item.tickers || []).slice(0, 3).join(" ");
  return `<button type="button" class="event-item" data-event="${esc(item.id)}" ${item.id === state.eventId ? 'aria-current="true"' : ""}>
      <span class="when${isUpcoming(item) ? " ahead" : ""}"><b>${esc(shortWhen(item))}</b>${codes ? `<span>${esc(codes)}</span>` : ""}</span>
      <span class="name" title="${esc(item.title)}"><span class="emo" aria-hidden="true">${eventMark(item)}</span>${esc(item.title)}</span>
      <span class="pills">${pills(item, true)}</span>
    </button>`;
}

function renderEvents() {
  const list = visibleEvents();
  const event = currentEvent();
  const filters = [
    ["all", "全部"],
    ["upcoming", "即将"],
    ["past", "已发生"],
    ["due", "待处理"],
  ].map(([id, label]) => `<button type="button" data-filter="${id}" aria-pressed="${state.filter === id}">${label}</button>`).join("");
  const scopes = [["all", "全部影响面"], ["market", "全局"], ["industry", "行业"], ["company", "公司"]]
    .map(([id, label]) => `<option value="${id}"${state.scope === id ? " selected" : ""}>${label}</option>`).join("");

  const byDate = (rows) => [...rows].sort((a, b) => b.date.localeCompare(a.date));
  const upcomingKey = (item) => (item.date && item.date >= todayISO() ? item.date : item.review_on || "9999-12-31");
  const upcoming = list.filter((item) => isUpcoming(item) && !item.hypothetical).sort((a, b) => upcomingKey(a).localeCompare(upcomingKey(b)));
  const reviewing = byDate(list.filter((item) => !item.hypothetical && phaseOf(item) === "review"));
  const living = byDate(list.filter((item) => !item.hypothetical && phaseOf(item) === "live"));
  const finished = byDate(list.filter((item) => !item.hypothetical && (item.impact_phase === "faded" || item.impact_phase === "priced_in")));
  const samples = byDate(list.filter((item) => item.hypothetical));
  const group = (title, rows, ahead) => {
    if (!rows.length) return "";
    return `<p class="queue-label ${ahead ? "ahead" : ""}"><span>${title}</span><span>${rows.length}</span></p>
      ${rows.map(queueButton).join("")}`;
  };
  const queue = list.length
    ? `${group("即将发生", upcoming, true)}${group("待判断", reviewing, false)}${group("影响还在", living, false)}${group("影响已过", finished, false)}${group("模板", samples, false)}`
    : '<p class="hint">没有符合条件的事件。</p>';

  let detail = '<div class="detail"><p class="hint">从左侧选择一条事件。</p></div>';
  if (event) {
    const scenarios = renderDiagram(event);

    detail = `<div class="detail">
      <div class="detail-kicker">
        <span>${isUpcoming(event) ? whenLabel(event) : fmtDate(event.date)}</span>
        ${pills(event)}
        <span class="pill">${esc(STATUS_LABEL[event.status] || event.status)}</span>
      </div>
      <h1><span class="emo" aria-hidden="true">${eventMark(event)}</span>${esc(event.title)}</h1>
      ${event.hypothetical ? `<p class="banner">模板示例，情节为假想。不据此改仓位。</p>` : ""}
      ${earningsBanner(event)}
      <div class="meta">
        <div><span>复核日</span><b>${fmtDate(event.review_on)}</b></div>
        <div><span>有效期至</span><b>${event.valid_until ? fmtDate(event.valid_until) : "不设"}</b></div>
        <div><span>严重度</span><b class="${event.severity === "high" || event.severity === "critical" ? "bad" : ""}">${esc(SEVERITY_LABEL[event.severity] || event.severity || "—")}</b></div>
        ${cleanupOn(event) ? `<div><span>清理日</span><b>${fmtDate(cleanupOn(event))}</b></div>` : ""}
        <div><span>推理更新</span><b>${esc(reasonedWhen(event))}</b></div>
      </div>
      <p class="reason-row"><button type="button" class="brief-refresh" data-reason="${esc(event.id)}" ${state.reasoning === event.id ? "disabled" : ""}>${state.reasoning === event.id ? "正在推理" : "重新推理"}</button></p>
      ${event.reasoning_behind ? `<p class="hint">笔记里有新进展，这一轮推理还没写上。</p>` : ""}
      ${state.reasonNote && state.reasonFor === event.id ? `<p class="hint">${esc(state.reasonNote)}</p>` : ""}
      ${lifecycleLine(event)}
      ${event.summary ? `<div class="summary">${esc(event.summary)}</div>` : ""}
      ${event.valid_basis ? `<p class="hint">${esc(event.valid_basis)}</p>` : ""}
      <p class="hint">从左往右是后一步。同一条竖线里的几支互斥，概率写在格子上。点一格看这一支的利好和利空。</p>
      ${scenarios}
      ${impactPanel(focusedBranch(event))}
    </div>`;
  }

  stage.innerHTML = `<div class="work">
    <aside class="queue">
      <div class="queue-tools">
        <input id="q" type="search" placeholder="搜索标题或代码" value="${esc(state.query)}" />
        <div class="filters">${filters}</div>
        <select id="scope" aria-label="影响面">${scopes}</select>
      </div>
      ${queue}
    </aside>
    ${detail}
  </div>`;
}

function reasonedWhen(event) {
  const raw = String(event.reasoned_at || event.analyzed || "");
  if (!raw) return "还没有";
  return raw.slice(0, 16).replace("T", " ");
}

function stat(value, label) {
  return `<div class="stat"><b>${value}</b><span>${label}</span></div>`;
}

function rankedHits(row) {
  const named = (item) => (item.tickers || []).includes(row.symbol) || (item.chains || []).includes(row.symbol);
  const rank = (item) => {
    if (isDue(item) || isExpired(item)) return 0;
    if (named(item)) return isUpcoming(item) ? 1 : 2;
    return isUpcoming(item) ? 3 : 4;
  };
  return touches(row.symbol, row.sector).slice().sort((a, b) => {
    const order = rank(a) - rank(b);
    if (order) return order;
    return isUpcoming(a) ? a.date.localeCompare(b.date) : b.date.localeCompare(a.date);
  });
}

function hitKind(row, item) {
  const named = (item.tickers || []).includes(row.symbol) || (item.chains || []).includes(row.symbol);
  if (named) return "点名";
  if (item.scope === "industry") return "行业";
  return "全局";
}

function positionCard(row) {
  const hits = rankedHits(row);
  const shown = hits.slice(0, 3);
  const themes = (row.themes || []).map((theme) => `<span class="chip">${esc(THEME_LABEL[theme] || theme)}</span>`).join("");
  const chain = row.chain
    ? `<p class="hint">${row.holding ? "产业链来源已打开。" : "产业链笔记已有。标成持仓后，上下游来源才会打开。"}</p>`
    : "";
  const list = shown.map((item) => `<button type="button" class="hit${isUpcoming(item) ? " ahead" : ""}" data-event="${esc(item.id)}">
      <b>${esc(shortWhen(item))}</b>
      <span>${esc(item.title)}</span>
      <em>${hitKind(row, item)}</em>
    </button>`).join("");
  const more = hits.length > shown.length ? `<p class="hint">还有 ${hits.length - shown.length} 条</p>` : "";
  const events = hits.length
    ? `<div class="hits">${list}${more}</div>`
    : `<p class="hint">还没有打到这只代码的事件。</p>`;
  return `<article class="card position">
    <div class="position-top">
      <div>
        <div class="symbol">${esc(row.symbol)}</div>
        <h3>${esc(row.name || row.symbol)}</h3>
      </div>
      <button type="button" class="quiet holding-toggle" data-holding="${esc(row.symbol)}" data-next="${row.holding ? "0" : "1"}">${row.holding ? "改回观察" : "标成持仓"}</button>
    </div>
    <p>${esc(row.line || row.notes || "还没有一句话。")}</p>
    ${themes ? `<div class="chips">${themes}</div>` : ""}
    ${chain}
    ${events}
  </article>`;
}

function positionSection(title, rows) {
  if (!rows.length) return "";
  return `<div class="block"><h2>${title}</h2><div class="position-grid">${rows.map(positionCard).join("")}</div></div>`;
}

function renderPosition() {
  const holdings = book().filter((row) => row.holding);
  const watching = book().filter((row) => !row.holding);
  const held = holdings.length
    ? positionSection("持仓", holdings)
    : `<div class="empty"><strong>还没有持仓</strong>在卡片上点「标成持仓」。观察列表、持仓映射和公司页会一起更新。</div>`;
  stage.innerHTML = `<div class="page">
    <div class="page-head">
      <div><h1>持仓</h1><p>持仓才打开产业链来源。点卡片上的按钮即可改，不必打开 Obsidian。</p></div>
      <div class="stats">${stat(holdings.length, "持仓")}${stat(watching.length, "尚未持仓")}${stat(counts().due, "待复核")}</div>
    </div>
    ${state.bookError ? `<p class="hint">${esc(state.bookError)}</p>` : ""}
    ${held}
    ${positionSection("尚未持仓", watching)}
  </div>`;
}

const THEME_LABEL = {
  "export-control": "出口管制",
  sanctions: "制裁",
  election: "选举",
};

function rosterRows() {
  const q = state.rosterQuery.trim().toLowerCase();
  return book().filter((row) => {
    if (state.rosterFilter === "holding" && !row.holding) return false;
    if (state.rosterFilter === "watch" && row.holding) return false;
    if (!q) return true;
    const hay = `${row.symbol} ${row.name} ${row.roster_name || ""} ${(row.aliases || []).join(" ")} ${row.notes || ""}`.toLowerCase();
    return hay.includes(q);
  });
}

function rosterForm(row) {
  const creating = !row;
  const themes = new Set(row?.themes || []);
  const checks = Object.entries(THEME_LABEL).map(([id, label]) =>
    `<label class="check"><input type="checkbox" name="theme" value="${id}"${themes.has(id) ? " checked" : ""}> ${label}</label>`
  ).join("");
  const opens = (row?.opens || []).join("、") || "还不会单为它打开来源";
  const nameHint = row?.company
    ? `界面显示公司页里的名称。这里的名单名称只在没有 Companies/${esc(row.symbol)}.md 时使用。`
    : "还没有公司页，界面就用这个名称。";
  return `<form class="card roster-form" data-book="${creating ? "new" : esc(row.symbol)}">
    <div class="config-head">
      <div><h3>${creating ? "加入代码" : esc(row.symbol)}</h3><p>${creating ? "代码进这一份名单。持仓只是名单上的一个开关。" : nameHint}</p></div>
      ${row ? `<span class="pill ${row.holding ? "ok" : "off"}">${row.holding ? "持仓" : "观察"}</span>` : ""}
    </div>
    ${creating ? `<label class="field"><span>代码</span><input name="symbol" required maxlength="15" placeholder="例如 AMAT" autocapitalize="characters"></label>` : `<input type="hidden" name="symbol" value="${esc(row.symbol)}">`}
    <label class="field"><span>名单名称</span><input name="name" maxlength="80" value="${esc(row?.roster_name || "")}"></label>
    <label class="field"><span>备注</span><input name="notes" maxlength="160" value="${esc(row?.notes || "")}"></label>
    <label class="check"><input type="checkbox" name="holding"${row?.holding ? " checked" : ""}> 标成持仓</label>
    <div class="theme-checks">${checks}</div>
    <label class="field"><span>别名</span><input name="aliases" value="${esc((row?.aliases || []).join("、"))}" placeholder="用顿号或逗号分开"></label>
    <p class="hint">因此打开：${esc(opens)}。${row?.chain && !row.holding ? "产业链笔记已有，标成持仓后才打开上下游。" : ""}保存后同步笔记，公司页正文不动。</p>
    <div class="config-actions">
      <button type="submit" class="primary">保存</button>
      ${creating ? "" : `<button type="button" class="quiet" data-remove="${esc(row.symbol)}">移出名单</button>`}
      <span class="hint" data-status></span>
    </div>
  </form>`;
}

function renderWatchlist() {
  const rows = rosterRows();
  const selected = book().find((row) => row.symbol === state.rosterId) || null;
  const creating = state.rosterId === "+";
  const filters = [["all", "全部"], ["holding", "持仓"], ["watch", "仅观察"]]
    .map(([id, label]) => `<button type="button" data-roster-filter="${id}" aria-pressed="${state.rosterFilter === id}">${label}</button>`).join("");
  const body = rows.length
    ? rows.map((row) => {
        const current = row.symbol === state.rosterId ? ' aria-current="true"' : "";
        const aliases = (row.aliases || []).join("、");
        const themes = (row.themes || []).map((theme) => `<span class="chip">${esc(THEME_LABEL[theme] || theme)}</span>`).join(" ") || "—";
        return `<tr${current}>
          <td><button type="button" class="symbol-btn" data-symbol="${esc(row.symbol)}">${esc(row.symbol)}</button>${aliases ? `<div class="hint sub">${esc(aliases)}</div>` : ""}</td>
          <td>${esc(row.name || "—")}</td>
          <td><span class="pill ${row.holding ? "ok" : "off"}">${row.holding ? "持仓" : "观察"}</span></td>
          <td>${themes}</td>
          <td>${esc((row.opens || []).join("、") || "—")}</td>
          <td>${touches(row.symbol, row.sector).length}</td>
        </tr>`;
      }).join("")
    : `<tr><td colspan="6">没有符合条件的代码。</td></tr>`;
  const editor = creating || selected
    ? rosterForm(creating ? null : selected)
    : `<div class="empty"><strong>选择一个代码</strong>右侧可以改名称、别名、主题和持仓。加入新代码用上面的按钮。</div>`;
  stage.innerHTML = `<div class="page">
    <div class="page-head">
      <div><h1>观察</h1><p>名单只有这一份。保存后会写回观察列表、持仓映射和公司页的名称与持仓，不必手改 Obsidian。</p></div>
      <div class="stats">${stat(book().length, "代码")}${stat(book().filter((row) => row.holding).length, "持仓")}</div>
    </div>
    <div class="roster-tools">
      <input id="roster-q" type="search" placeholder="搜索代码、名称或别名" value="${esc(state.rosterQuery)}" />
      <div class="filters">${filters}</div>
      <button type="button" class="primary" data-roster-new>加入代码</button>
    </div>
    <div class="roster">
      <div class="table-wrap"><table>
        <thead><tr><th>代码</th><th>名称</th><th>状态</th><th>主题</th><th>因此打开</th><th>事件</th></tr></thead>
        <tbody>${body}</tbody>
      </table></div>
      ${editor}
    </div>
  </div>`;
}

async function setHolding(symbol, holding) {
  try {
    const response = await fetch("/api/book", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "holding", symbol, holding }),
    });
    const payload = await response.json();
    if (!response.ok) {
      state.bookError = payload.error || "没有保存。";
      renderStage();
      return;
    }
    state.bookError = "";
    state.data.book = payload.book || state.data.book;
    render();
  } catch (error) {
    state.bookError = "界面连不上服务。";
    renderStage();
  }
}

async function saveBook(form, action) {
  const status = form.querySelector("[data-status]");
  const symbol = form.querySelector("[name=symbol]").value.trim().toUpperCase();
  const themes = [...form.querySelectorAll("[name=theme]:checked")].map((box) => box.value);
  const aliases = (form.querySelector("[name=aliases]").value || "").split(/[、,，]/).map((item) => item.trim()).filter(Boolean);
  form.querySelectorAll("button").forEach((button) => { button.disabled = true; });
  if (status) status.textContent = "正在保存…";
  try {
    const response = await fetch("/api/book", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action,
        symbol,
        name: form.querySelector("[name=name]").value,
        notes: form.querySelector("[name=notes]").value,
        holding: form.querySelector("[name=holding]").checked,
        themes,
        aliases,
      }),
    });
    const payload = await response.json();
    if (!response.ok) {
      if (status) status.textContent = payload.error || "没有保存。";
      return;
    }
    state.data.book = payload.book || state.data.book;
    state.rosterId = action === "remove" ? "" : payload.symbol;
    render();
  } catch (error) {
    if (status) status.textContent = "界面连不上服务。";
  } finally {
    form.querySelectorAll("button").forEach((button) => { button.disabled = false; });
  }
}

function earningsBanner(event) {
  if (!event || event.hypothetical || event.event_type !== "earnings" || !event.date || event.results === "filed") return "";
  if (event.date > todayISO()) return "";
  if (event.date === todayISO()) return `<p class="banner">今天公布。下面仍是公布前的预测，数字出来之前不改仓位。</p>`;
  return `<p class="banner">业绩日已过。下面仍是公布前的预测，实际数字还没写进笔记，不据此改仓位。</p>`;
}

function renderConfig() {
  const roles = state.data.roles || [];
  const configurable = roles.filter((role) => role.configurable);
  const cards = roles.map((role) => role.configurable ? configForm(role) : configDesk(role)).join("");
  const sourceRow = (item, on) => `<tr>
    <td><span class="symbol">${esc(item.id)}</span><div>${esc(item.name)}</div></td>
    <td>${on ? `<span class="pill ${esc(item.scope)}">${esc(SCOPE_LABEL[item.scope] || item.scope || "—")}</span>` : '<span class="pill off">未打开</span>'}</td>
    <td>${esc(item.reason)}</td>
    <td>${(item.covered || []).map((code) => `<span class="chip">${esc(code)}</span>`).join(" ") || "—"}</td>
  </tr>`;
  const active = state.data.sources?.active || [];
  const inactive = state.data.sources?.inactive || [];
  const ready = configurable.filter((role) => role.ready).length;
  stage.innerHTML = `<div class="page">
    <div class="page-head">
      <div><h1>配置</h1><p>订阅由程序拉取。上面的模型只负责收新闻，以及把原文归档成标题、日期和事实。概率、传导和仓位由 Grok 写。</p></div>
      <div class="stats">${stat(active.length, "在用来源")}${stat(ready, "密钥就绪")}</div>
    </div>
    <div class="config-stack">${cards}</div>
    <div class="block"><h2>最近一轮抓取</h2><p>${esc(fetchLine())}</p></div>
    <div class="block"><h2>信息源</h2>
      <div class="table-wrap"><table>
        <thead><tr><th>来源</th><th>状态</th><th>原因</th><th>覆盖</th></tr></thead>
        <tbody>${active.map((item) => sourceRow(item, true)).join("")}${inactive.map((item) => sourceRow(item, false)).join("")}</tbody>
      </table></div>
    </div>
  </div>`;
}

function fetchLine() {
  const fetch = state.data?.sources?.fetch || {};
  if (fetch.error) return `上一轮 ${fetch.last_run || "时间不明"} 没有拉完：${fetch.error}`;
  if (fetch.last_success) return `上一轮成功 ${fetch.last_success}，拉到 ${fetch.pulled ?? 0} 条。`;
  if (fetch.last_run) return `上一轮 ${fetch.last_run}，还没有成功记录。`;
  return "还没有抓取记录。";
}

function configForm(role) {
  const providers = role.providers || [];
  const current = providers.find((item) => item.id === role.provider) || providers[0] || {};
  const options = providers.map((item) => {
    const selected = item.id === role.provider ? " selected" : "";
    const models = esc(JSON.stringify(item.models || []));
    return `<option value="${esc(item.id)}" data-key="${esc(item.key_name)}" data-ready="${item.ready ? "true" : "false"}" data-models="${models}"${selected}>${esc(item.label)}</option>`;
  }).join("");
  const note = state.configNote && state.configNote.id === role.id ? state.configNote.text : "";
  return `<form class="card config-card" data-role="${esc(role.id)}">
    <div class="config-head">
      <div><h3>${esc(role.title)}</h3><p>${esc(role.note)}</p></div>
      ${role.ready ? '<span class="pill ok">密钥就绪</span>' : '<span class="pill due">缺密钥</span>'}
    </div>
    <label class="check"><input type="checkbox" name="enabled"${role.enabled ? " checked" : ""}> 启用</label>
    <label class="field"><span>提供方</span><select name="provider">${options}</select></label>
    <label class="field"><span>模型</span><select name="model">${modelOptions(current.models || [], role.model || "")}</select></label>
    <p class="hint">免费模型，已排除中国厂商。不在名单里的当前模型会单独保留。</p>
    <label class="field"><span>密钥</span><input name="api_key" type="password" autocomplete="off" placeholder="${current.ready ? "已设置，留空则不修改" : "尚未设置"}"></label>
    <p class="hint" data-key-hint>密钥写入 ${esc(current.key_name || "")}。留空则不修改。不进笔记库，页面不回显。</p>
    <div class="config-actions">
      <button type="submit" class="primary">保存</button>
      <button type="button" class="quiet" data-test="${esc(role.id)}">测试连接</button>
      <span class="hint" data-status>${esc(note)}</span>
    </div>
  </form>`;
}

function configDesk(role) {
  return `<article class="card config-card">
    <div class="config-head">
      <div><h3>${esc(role.title)}</h3><p>${esc(role.note)}</p></div>
      ${role.ready ? '<span class="pill ok">对话框已接上</span>' : '<span class="pill due">对话框未接上</span>'}
    </div>
  </article>`;
}

function modelOptions(models, current) {
  const ranked = models.filter((item) => !/gpt-4o/i.test(item.id));
  const known = new Set(ranked.map((item) => item.id));
  const options = ranked.map((item) => {
    const selected = item.id === current ? " selected" : "";
    return `<option value="${esc(item.id)}" title="${esc(item.id)}"${selected}>${esc(item.label)}</option>`;
  }).join("");
  const extra = current && !known.has(current) && !/gpt-4o/i.test(current)
    ? `<option value="${esc(current)}" selected>当前 · ${esc(current)}</option>`
    : "";
  return options + extra;
}

function configStatus(form, text) {
  const status = form.querySelector("[data-status]");
  if (status) status.textContent = text;
}

async function saveRole(form) {
  const role = form.dataset.role;
  configStatus(form, "正在保存…");
  form.querySelectorAll("button").forEach((button) => { button.disabled = true; });
  const provider = form.querySelector("[name=provider]").value;
  const model = form.querySelector("[name=model]").value.trim();
  const enabled = form.querySelector("[name=enabled]").checked;
  const apiKey = form.querySelector("[name=api_key]").value;
  try {
    const response = await fetch("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role, provider, model, enabled, api_key: apiKey }),
    });
    const payload = await response.json();
    if (!response.ok) {
      configStatus(form, payload.error || "没有保存。");
      return;
    }
    state.data.roles = payload.roles || state.data.roles;
    state.configNote = { id: role, text: "已保存" };
    renderStage();
    refreshStatus();
  } catch (error) {
    configStatus(form, "界面连不上服务。");
  } finally {
    form.querySelectorAll("button").forEach((button) => { button.disabled = false; });
  }
}

async function testRole(button) {
  const form = button.closest("form");
  configStatus(form, "正在测试已保存的配置…");
  button.disabled = true;
  try {
    const response = await fetch("/api/config/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role: button.dataset.test }),
    });
    const payload = await response.json();
    configStatus(form, response.ok ? `已连通 · ${payload.model || ""}` : (payload.error || "测试没有通过。"));
    refreshStatus();
  } catch (error) {
    configStatus(form, "界面连不上服务。");
  } finally {
    button.disabled = false;
  }
}

const LEVEL_LABEL = { info: "信息", warn: "注意", error: "失败" };

function fmtLogTime(iso) {
  if (!iso) return "—";
  const match = String(iso).match(/(\d{2})-(\d{2})T(\d{2}:\d{2}:\d{2})/);
  return match ? `${match[1]}-${match[2]} ${match[3]}` : iso;
}

function renderRunlog() {
  const items = state.logs;
  const newest = items.slice().reverse();
  const rows = newest.length
    ? newest.map((item) => `<div class="run-line ${esc(item.level)}">
        <time>${esc(fmtLogTime(item.at))}</time>
        <span class="pill ${item.level === "error" ? "high" : item.level === "warn" ? "due" : ""}">${esc(LEVEL_LABEL[item.level] || item.level)}</span>
        <span>${esc(item.message)}</span>
      </div>`).join("")
    : '<p class="hint">30 天内还没有日志。</p>';
  const failures = items.filter((item) => item.level === "error").length;
  stage.innerHTML = `<div class="page">
    <div class="page-head">
      <div>
        <h1>日志</h1>
        <p>写在项目的 logs/run-log.jsonl，只保留 30 天。重启后还在。密钥不会写进去。</p>
      </div>
      <div class="stats">${stat(items.length, "条")}${stat(failures, "失败")}</div>
    </div>
    <div class="runlog">${rows}</div>
  </div>`;
}

const STANCE_CLASS = { "加仓": "add", "减仓": "trim", "持有": "hold" };
const BOOK_THEMES = [
  ["估值", /估值|折现|倍数|长久期/],
  ["出口许可", /出口|管制|许可|口径|对华|突然收紧/],
  ["资本开支", /资本开支|光纤|缓建|投片/],
  ["订单与指引", /指引|订单|代工|ASIC/],
  ["交易结构", /合并|报价/],
];

function researchEvents() {
  return events().filter((item) => !item.hypothetical && item.status !== "closed" && item.impact_phase !== "faded" && item.impact_phase !== "priced_in");
}

function uniqueNotes(notes) {
  const seen = new Set();
  const out = [];
  for (const note of notes) {
    const text = String(note || "").trim();
    if (!text || seen.has(text)) continue;
    seen.add(text);
    out.push(text);
  }
  return out;
}

function clipNote(note) {
  const text = String(note || "").split("。")[0].trim();
  return text.length > 42 ? `${text.slice(0, 42)}…` : text;
}

const GROUP_ORDER = ["半导体", "网络与光连接", "航天", "消费电子", "云与软件", "其他"];
const READ_ORDER = ["NVDA", "AVGO", "TSM", "ANET", "GLW", "SPCX", "AAPL"];
const STACK_GROUPS = new Set(["半导体", "网络与光连接"]);
const GROUP_GROWTH = {
  NVDA: "加速器",
  AVGO: "定制芯片",
  TSM: "先进制程",
  ANET: "集群网络",
  GLW: "数据中心光纤",
  SPCX: "星链",
};
const GROUP_MOAT = {
  NVDA: "CUDA 生态",
  AVGO: "定制 ASIC 与交换芯片",
  TSM: "先进制程与先进封装",
  ANET: "集群以太网",
  GLW: "数据中心光纤",
  SPCX: "发射与星链",
  AAPL: "消费电子与自研芯片",
};

function bookGroup(sector) {
  const text = String(sector || "").toLowerCase();
  if (text.includes("semiconductor")) return "半导体";
  if (text.includes("network") || text.includes("optical")) return "网络与光连接";
  if (text.includes("aero")) return "航天";
  if (text.includes("consumer")) return "消费电子";
  if (text.includes("cloud") || text.includes("software") || text.includes("internet")) return "云与软件";
  return "其他";
}

function roleLine(line) {
  let text = String(line || "").trim();
  text = text.replace(/^(苹果|博通|康宁|SpaceX|Arista)。/, "");
  text = text.replace(/^这是持仓。/, "").replace(/^这只持仓看/, "看");
  const sentence = text.split(/[。；]/)[0].trim();
  return sentence.length > 34 ? `${sentence.slice(0, 34)}…` : sentence;
}

function profileHoldings(holdings) {
  const known = new Map(book().map((row) => [row.symbol, row]));
  return holdings.map((row) => {
    const extra = known.get(row.symbol) || {};
    const stance = row.stance || "持有";
    return {
      ...row,
      stance,
      name: row.name || extra.name || row.symbol,
      sector: extra.sector || "",
      line: extra.line || "",
      group: bookGroup(extra.sector || ""),
      role: roleLine(extra.line || ""),
      good: sideNotes(row.symbol, "bullish"),
      bad: sideNotes(row.symbol, "bearish"),
    };
  });
}

function sortHoldings(rows) {
  const stanceRank = { "减仓": 0, "加仓": 1, "持有": 2 };
  return [...rows].sort((a, b) => {
    const stance = (stanceRank[a.stance] ?? 9) - (stanceRank[b.stance] ?? 9);
    if (stance) return stance;
    const group = GROUP_ORDER.indexOf(a.group) - GROUP_ORDER.indexOf(b.group);
    if (group) return group;
    return a.symbol.localeCompare(b.symbol);
  });
}

function themeOf(note) {
  for (const [name, pattern] of BOOK_THEMES) {
    if (pattern.test(note)) return name;
  }
  return "其他";
}

function sideNotes(symbol, key) {
  const notes = [];
  for (const event of researchEvents()) {
    for (const branch of event.scenarios || []) {
      for (const side of branch[key] || []) {
        if (String(side.kind || "stock") !== "stock") continue;
        if (String(side.name || "").toUpperCase() !== symbol || !side.note) continue;
        notes.push(String(side.note).trim());
      }
    }
  }
  return uniqueNotes(notes);
}

function themeBuckets(holdings, key) {
  const symbols = new Set(holdings.map((row) => row.symbol));
  const buckets = new Map();
  for (const event of researchEvents()) {
    for (const branch of event.scenarios || []) {
      for (const side of branch[key] || []) {
        const name = String(side.name || "").toUpperCase();
        if (!symbols.has(name) || !side.note) continue;
        const theme = themeOf(side.note);
        if (!buckets.has(theme)) buckets.set(theme, { symbols: [], notes: [] });
        const bucket = buckets.get(theme);
        if (!bucket.symbols.includes(name)) bucket.symbols.push(name);
        const clip = clipNote(side.note);
        if (clip && !bucket.notes.includes(clip)) bucket.notes.push(clip);
      }
    }
  }
  const order = BOOK_THEMES.map(([name]) => name).concat(["其他"]);
  return [...buckets.entries()]
    .map(([theme, bucket]) => ({ theme, symbols: bucket.symbols, notes: bucket.notes.slice(0, 2) }))
    .sort((a, b) => order.indexOf(a.theme) - order.indexOf(b.theme));
}

function adviceLead(rows) {
  const counts = { "加仓": 0, "减仓": 0, "持有": 0 };
  for (const row of rows) counts[row.stance] = (counts[row.stance] || 0) + 1;
  if (!rows.length) return { title: "还没有持仓", copy: "持仓写进名单之后，建议会出现在这里。", tone: "hold" };
  if (counts["持有"] === rows.length) {
    return {
      title: "维持持有",
      copy: `${rows.length} 只都还没落到要改仓的一支。分支落地之前，不加不减。`,
      tone: "hold",
    };
  }
  const parts = ["减仓", "加仓", "持有"].filter((label) => counts[label]).map((label) => {
    const names = rows.filter((row) => row.stance === label).map((row) => row.symbol).join("、");
    return `${label} ${names}`;
  });
  return {
    title: counts["减仓"] ? "先减仓" : "有可以加的",
    copy: `${parts.join("。")}。`,
    tone: counts["减仓"] ? "trim" : "add",
  };
}

function portfolioReading(rows) {
  const stack = rows.filter((row) => STACK_GROUPS.has(row.group));
  const held = new Set(rows.map((row) => row.symbol));
  const growth = READ_ORDER.filter((symbol) => held.has(symbol) && GROUP_GROWTH[symbol]).map((symbol) => GROUP_GROWTH[symbol]);
  const moat = READ_ORDER.filter((symbol) => held.has(symbol) && GROUP_MOAT[symbol]).map((symbol) => GROUP_MOAT[symbol]);
  const quiet = rows.filter((row) => !row.good.length && !row.bad.length);
  const groups = [];
  for (const name of GROUP_ORDER) {
    const members = rows.filter((row) => row.group === name);
    if (members.length) groups.push({ name, symbols: members.map((row) => row.symbol) });
  }
  const concentration = stack.length / Math.max(rows.length, 1) >= 0.6 ? "集中在数据中心建设" : "行业还分开";
  let concentrationBody = rows.length
    ? `${rows.length} 只里有 ${stack.length} 只落在半导体、网络和光纤：${stack.map((row) => row.symbol).join("、") || "没有"}。它们吃的是同一轮数据中心建设。`
    : "还没有持仓。";
  if (rows.some((row) => row.symbol === "SPCX")) {
    concentrationBody += " SPCX 记在航天，发射和星链不跟芯片周期走；笔记里的算力一段仍会从需求侧碰到这条建设。";
  }
  if (rows.some((row) => row.symbol === "AAPL")) {
    concentrationBody += " AAPL 在消费电子，是这条建设外面的一只。";
  }
  let riskBody = "同一条建设被估值、资本开支和出口许可一起牵动。一条收紧，这条上的名字会在同一支里同时承压。";
  if (rows.some((row) => row.symbol === "SPCX")) riskBody += " SPCX 的合并条款另计，还没落地。";
  if (quiet.length) riskBody += ` ${quiet.map((row) => row.symbol).join("、")} 没有被写进这些分支。`;
  return {
    groups,
    cards: [
      { key: "mix", title: concentration, body: concentrationBody },
      { key: "growth", title: "优势是增长还在往前", body: growth.length ? `${growth.join("、")}，笔记写的是需求还在加。优势在增长还没走完。${rows.some((row) => row.symbol === "AAPL") ? "AAPL 看的是消费电子出货，不把这条增速算到它头上。" : ""}` : "现有持仓的笔记里还没有写成这条建设。" },
      { key: "risk", title: "劣势是风险绑在一起", body: riskBody },
      { key: "moat", title: moat.length === rows.length && rows.length ? "护城河较深" : "护城河看位置", body: moat.length ? `${moat.join("、")}。这些位置都写在公司笔记里，难被另一只随手换掉。深浅就按这些位置来读。` : "公司笔记里还没有写下这些位置。" },
    ],
  };
}

function exposureRows(good, bad) {
  const order = BOOK_THEMES.map(([name]) => name).concat(["其他"]);
  const themes = new Set([...good.map((item) => item.theme), ...bad.map((item) => item.theme)]);
  return [...themes].sort((a, b) => order.indexOf(a) - order.indexOf(b)).map((theme) => {
    const up = good.find((item) => item.theme === theme)?.symbols || [];
    const down = bad.find((item) => item.theme === theme)?.symbols || [];
    const symbols = [...up, ...down.filter((symbol) => !up.includes(symbol))];
    const side = up.length && down.length ? "两侧都写着" : up.length ? "只写着利好" : "只写着利空";
    return { theme, symbols, side };
  });
}

function renderBrief() {
  const brief = state.data?.brief || {};
  const holdings = brief.holdings || [];
  const waiting = state.briefing || brief.refreshing;
  const rows = sortHoldings(profileHoldings(holdings));
  const lead = adviceLead(rows);
  const reading = portfolioReading(rows);
  const exposed = exposureRows(themeBuckets(holdings, "bullish"), themeBuckets(holdings, "bearish"));
  const tally = ["加仓", "减仓", "持有"].map((label) => {
    const tone = label === "加仓" ? "good" : label === "减仓" ? "bad" : "ink";
    const count = rows.filter((row) => row.stance === label).length;
    return `<div class="stat ${tone}"><b>${count}</b><span>${STANCE_MARK[label]} ${label}</span></div>`;
  }).join("");
  const total = Math.max(rows.length, 1);
  const mix = reading.groups.map((group) => `<i data-group="${esc(group.name)}" style="width:${(group.symbols.length / total) * 100}%"></i>`).join("");
  const legend = reading.groups.map((group) => `<li><i data-group="${esc(group.name)}"></i>${esc(group.name)}<b>${group.symbols.length}</b></li>`).join("");
  const table = rows.map((row) => `<tr>
      <td class="stance-cell ${STANCE_CLASS[row.stance] || "hold"}">${esc(row.stance)}</td>
      <td><b class="symbol">${esc(row.symbol)}</b><span>${esc(row.role || row.name || "")}</span></td>
      <td>${esc(row.group)}</td>
    </tr>`).join("");
  const cards = reading.cards.map((card) => `<article class="read-card ${card.key}"><p class="tag">${esc(card.key === "mix" ? "集中度" : card.key === "growth" ? "增长" : card.key === "risk" ? "风险" : "护城河")}</p><h3>${esc(card.title)}</h3><p>${esc(card.body)}</p></article>`).join("");
  const exposure = exposed.length ? `<table class="exposure"><thead><tr><th>共同暴露</th><th>会一起动</th><th>读法</th></tr></thead><tbody>${exposed.map((item) => `<tr><td>${esc(item.theme)}</td><td class="symbol">${item.symbols.map(esc).join(" · ")}</td><td>${esc(item.side)}</td></tr>`).join("")}</tbody></table>` : "";
  const updated = brief.updated ? `更新于 ${brief.updated.slice(0, 16).replace("T", " ")}` : "";
  const reason = brief.stale ? "事件或持仓有变动，正在排队重写" : brief.due === "daily" ? "今日 8 点的固定更新即将重写" : brief.reason || "";
  stage.innerHTML = `<div class="page brief-page">
    ${brief.error ? `<p class="hint">${esc(brief.error)}</p>` : ""}
    ${rows.length ? `<div class="brief-board">
    <header class="brief-intro"><h1>综合</h1><div class="stats">${tally}</div></header>
    <section class="advice">
      <div class="advice-lead">
        <div>
          <p class="tag">建议</p>
          <h2 class="${lead.tone}">${esc(lead.title)}</h2>
          <p>${esc(lead.copy)}</p>
        </div>
        <button type="button" class="quiet brief-refresh" data-brief-refresh ${waiting ? "disabled" : ""}>${waiting ? "正在写" : "重新分析"}</button>
      </div>
      <table>
        <thead><tr><th>建议</th><th>持仓</th><th>归在</th></tr></thead>
        <tbody>${table}</tbody>
      </table>
    </section>
    <section class="reading">
      <div class="reading-top">
        <div class="reading-head"><h2>综合测评</h2></div>
        <div class="mix-bar" aria-hidden="true">${mix}</div>
        <ul class="mix-legend">${legend}</ul>
      </div>
      <div class="reading-body">
        <div class="reading-grid">${cards}</div>
        ${exposure}
      </div>
    </section></div>` : `<div class="empty"><strong>${waiting ? "正在写仓位" : "还没有仓位建议"}</strong>${brief.stale ? "材料已经变了，写完后会出现在这里。" : ""}</div>`}
    ${brief.headline || updated ? `<p class="brief-foot">${brief.headline ? esc(brief.headline) : ""}${updated ? `<span>${esc([updated, reason].filter(Boolean).join(" · "))}</span>` : ""}</p>` : ""}
  </div>`;
}

function layoutTree() {
  const gap = 12;
  const stacks = [...document.querySelectorAll(".tree-stack")];
  const depth = (el) => {
    let count = 0;
    let node = el;
    while (node) {
      count += 1;
      node = node.parentElement;
    }
    return count;
  };
  stacks.sort((a, b) => depth(b) - depth(a));
  for (const stack of stacks) {
    const arms = [...stack.children].filter((el) => el.classList.contains("tree-arm"));
    const rows = arms.map((arm) => {
      const card = arm.querySelector(":scope > .tree-node");
      const nest = arm.querySelector(":scope > .tree-nest");
      if (card) card.style.removeProperty("--link");
      arm.style.marginBottom = "";
      return {
        arm,
        card,
        nest,
        cardH: card ? card.offsetHeight : 0,
        nestH: nest ? nest.offsetHeight : 0,
      };
    });
    stack.style.minHeight = "";
    let nextCardY = 0;
    let nextNestY = 0;
    const targetY = rows.map((row) => {
      const y = row.nestH > 0 ? Math.max(nextCardY, nextNestY) : nextCardY;
      nextCardY = y + row.cardH + gap;
      if (row.nestH > 0) nextNestY = y + row.nestH + gap;
      return y;
    });
    rows.forEach((row, index) => {
      if (!index) return;
      const prev = rows[index - 1];
      const naturalNext = targetY[index - 1] + Math.max(prev.cardH, prev.nestH) + gap;
      const shift = targetY[index] - naturalNext;
      prev.arm.style.marginBottom = shift ? `${Math.round(shift)}px` : "";
    });
    const top = stack.getBoundingClientRect().top;
    let bottom = 0;
    rows.forEach((row) => {
      for (const el of [row.card, row.nest]) {
        if (!el) continue;
        bottom = Math.max(bottom, el.getBoundingClientRect().bottom - top);
      }
    });
    if (bottom) stack.style.minHeight = `${Math.ceil(bottom)}px`;
  }
  drawWires();
}

function wirePoint(value) {
  return (Math.round(value * 2) / 2).toFixed(1);
}

function busCards(container) {
  const forks = [...container.children].filter((el) => el.classList.contains("tree-fork"));
  const cards = [];
  for (const fork of forks) {
    const stack = fork.querySelector(":scope > .tree-row > .tree-stack");
    if (!stack) continue;
    for (const arm of stack.children) {
      if (!arm.classList.contains("tree-arm")) continue;
      const card = arm.querySelector(":scope > .tree-node");
      if (card) cards.push(card);
    }
  }
  return cards;
}

function drawWires() {
  const diagram = document.querySelector(".diagram");
  if (!diagram) return;
  let svg = diagram.querySelector(":scope > .tree-wires");
  if (!svg) {
    svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "tree-wires");
    svg.setAttribute("aria-hidden", "true");
    diagram.appendChild(svg);
  }
  const box = diagram.getBoundingClientRect();
  const style = getComputedStyle(diagram);
  const padL = parseFloat(style.paddingLeft) || 0;
  const padT = parseFloat(style.paddingTop) || 0;
  const toX = (clientX) => clientX - box.left - padL + diagram.scrollLeft;
  const toY = (clientY) => clientY - box.top - padT + diagram.scrollTop;
  const port = (card) => {
    const row = card.querySelector(".pct") || card;
    const rect = row.getBoundingClientRect();
    return toY(rect.top + rect.height / 2);
  };
  const paths = [];
  const link = (parent, container, fromCenter) => {
    const cards = busCards(container);
    if (!parent || !cards.length) return;
    const ports = cards.map((card) => ({
      x: toX(card.getBoundingClientRect().left),
      y: port(card),
    }));
    const parentRect = parent.getBoundingClientRect();
    const parentX = toX(parentRect.right);
    let parentY = fromCenter ? toY(parentRect.top + parentRect.height / 2) : port(parent);
    if (fromCenter && Math.abs(parentY - ports[0].y) <= 28) parentY = ports[0].y;
    const railX = Math.min(...ports.map((item) => item.x)) - 16;
    const top = Math.min(parentY, ...ports.map((item) => item.y));
    const bottom = Math.max(parentY, ...ports.map((item) => item.y));
    paths.push(`M ${wirePoint(railX)} ${wirePoint(top)} V ${wirePoint(bottom)}`);
    paths.push(`M ${wirePoint(parentX)} ${wirePoint(parentY)} H ${wirePoint(railX)}`);
    for (const item of ports) paths.push(`M ${wirePoint(railX)} ${wirePoint(item.y)} H ${wirePoint(item.x)}`);
  };
  const root = diagram.querySelector(".tree-root");
  const column = diagram.querySelector(".tree-col");
  if (root && column) link(root, column, true);
  for (const nest of diagram.querySelectorAll(".tree-nest")) {
    link(nest.parentElement?.querySelector(":scope > .tree-node"), nest, false);
  }
  svg.replaceChildren();
  for (const d of paths) {
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", d);
    svg.appendChild(path);
  }
  let right = 0;
  let bottom = 0;
  diagram.querySelectorAll(".tree-root, .tree-node, .tree-nest").forEach((el) => {
    const rect = el.getBoundingClientRect();
    right = Math.max(right, toX(rect.right) + 12);
    bottom = Math.max(bottom, toY(rect.bottom) + 12);
  });
  svg.setAttribute("width", String(Math.ceil(right)));
  svg.setAttribute("height", String(Math.ceil(bottom)));
}

function renderStage() {
  if (!state.data && state.view !== "runlog") return;
  if (state.view === "brief") renderBrief();
  else if (state.view === "events") renderEvents();
  else if (state.view === "position") renderPosition();
  else if (state.view === "watchlist") renderWatchlist();
  else if (state.view === "runlog") renderRunlog();
  else renderConfig();
  renderContext();
  if (state.view === "events") layoutTree();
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
  if (state.view === "events") placeSelectedEvent(false);
}

let placeEventFrame = 0;

function placeSelectedEvent(force) {
  const frame = ++placeEventFrame;
  requestAnimationFrame(() => {
    if (frame !== placeEventFrame) return;
    const queue = stage.querySelector(".queue");
    const current = queue && queue.querySelector('.event-item[aria-current="true"]');
    if (!queue || !current) return;
    const queueBox = queue.getBoundingClientRect();
    const itemBox = current.getBoundingClientRect();
    const pad = 12;
    const visibleTop = queueBox.top + pad;
    const visibleBottom = queueBox.bottom - pad;
    const fullyVisible = itemBox.top >= visibleTop && itemBox.bottom <= visibleBottom;
    if (fullyVisible && !force) return;
    const room = Math.max(pad, (visibleBottom - visibleTop - itemBox.height) * 0.22);
    const delta = itemBox.top - (visibleTop + room);
    const max = Math.max(0, queue.scrollHeight - queue.clientHeight);
    queue.scrollTop = Math.min(max, Math.max(0, queue.scrollTop + delta));
  });
}

function latestEvent() {
  const list = events();
  const upcomingKey = (item) => (item.date && item.date >= todayISO() ? item.date : item.review_on || "9999-12-31");
  const upcoming = list.filter((item) => isUpcoming(item) && !item.hypothetical)
    .sort((a, b) => upcomingKey(a).localeCompare(upcomingKey(b)));
  if (upcoming.length) return upcoming[0];
  return [...list].sort((a, b) => (b.date || "").localeCompare(a.date || ""))[0] || null;
}

function rememberedEvent() {
  if (!state.started) return "";
  try {
    const saved = JSON.parse(localStorage.getItem("knock-event") || "");
    if (!saved || saved.started !== state.started) return "";
    return String(saved.id || "");
  } catch (error) {
    return "";
  }
}

function rememberEvent(id) {
  if (!id || !state.started) return;
  localStorage.setItem("knock-event", JSON.stringify({ started: state.started, id }));
}

function pinEvent(id) {
  state.eventId = id;
  const chosen = currentEvent();
  state.open = new Set((chosen?.scenarios || []).map((branch) => branchKey(chosen, branch)));
  state.impactId = leadBranch(chosen)?.id || "";
  rememberEvent(id);
}

function selectEvent(id) {
  pinEvent(id);
  state.view = "events";
  render();
  placeSelectedEvent(true);
}

let logTimer = 0;

async function refreshLogs() {
  try {
    const response = await fetch("/api/run-log");
    if (!response.ok) return;
    const payload = await response.json();
    state.logs = payload.items || [];
    if (payload.started) state.started = payload.started;
  } catch (error) {
    return;
  }
  renderNav();
  if (state.view === "runlog") renderRunlog();
}

let briefTimer = 0;

async function refreshBrief() {
  try {
    const response = await fetch("/api/brief");
    if (!response.ok || !state.data) return;
    state.data.brief = await response.json();
  } catch (error) {
    return;
  }
  renderNav();
  if (state.view === "brief") renderBrief();
}

function watchBrief() {
  window.clearInterval(briefTimer);
  briefTimer = 0;
  if (state.view !== "brief") return;
  refreshBrief();
  briefTimer = window.setInterval(refreshBrief, 60000);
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
  watchBrief();
  if (state.view === "runlog") refreshLogs();
});

stage.addEventListener("click", (event) => {
  const reason = event.target.closest("[data-reason]");
  if (reason) {
    if (state.reasoning) return;
    const id = reason.dataset.reason;
    state.reasoning = id;
    state.reasonFor = id;
    state.reasonNote = "";
    renderEvents();
    fetch("/api/reason", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ id }),
    })
      .then(async (response) => {
        const payload = await response.json();
        state.reasoning = "";
        if (!response.ok) {
          state.reasonNote = payload.error || "这一轮没有写成。";
        } else {
          const fresh = payload.event;
          if (fresh && state.data?.events) {
            state.data.events = state.data.events.map((item) => item.id === fresh.id ? fresh : item);
          }
          state.reasonNote = payload.document && payload.document !== "editor" ? payload.document : "";
        }
        render();
      })
      .catch(() => {
        state.reasoning = "";
        state.reasonNote = "界面连不上服务。";
        renderEvents();
      });
    return;
  }
  const redo = event.target.closest("[data-brief-refresh]");
  if (redo) {
    if (state.briefing) return;
    state.briefing = true;
    renderBrief();
    fetch("/api/brief", { method: "POST" })
      .then(async (response) => {
        const payload = await response.json();
        state.briefing = false;
        if (payload.holdings || payload.headline) state.data.brief = payload;
        else if (payload.brief) state.data.brief = { ...payload.brief, error: payload.error || payload.brief.error || "" };
        render();
      })
      .catch(() => {
        state.briefing = false;
        if (state.data?.brief) state.data.brief.error = "界面连不上服务。";
        renderBrief();
      });
    return;
  }
  const hold = event.target.closest("button[data-holding]");
  if (hold) {
    const turningOff = hold.dataset.next === "0";
    if (turningOff && hold.dataset.confirm !== "yes") {
      hold.dataset.confirm = "yes";
      hold.textContent = "确认改回观察";
      return;
    }
    setHolding(hold.dataset.holding, !turningOff);
    return;
  }
  const remove = event.target.closest("button[data-remove]");
  if (remove) {
    if (remove.dataset.confirm !== "yes") {
      remove.dataset.confirm = "yes";
      remove.textContent = "确认移出";
      return;
    }
    saveBook(remove.closest("form"), "remove");
    return;
  }
  const newer = event.target.closest("[data-roster-new]");
  if (newer) {
    state.rosterId = "+";
    renderStage();
    return;
  }
  const rosterFilter = event.target.closest("button[data-roster-filter]");
  if (rosterFilter) {
    state.rosterFilter = rosterFilter.dataset.rosterFilter;
    renderStage();
    return;
  }
  const symbol = event.target.closest("button[data-symbol]");
  if (symbol) {
    state.rosterId = symbol.dataset.symbol;
    renderStage();
    return;
  }
  const test = event.target.closest("button[data-test]");
  if (test) {
    testRole(test);
    return;
  }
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
  const diagram = stage.querySelector(".diagram");
  const detail = stage.querySelector(".detail");
  const scrollLeft = diagram ? diagram.scrollLeft : 0;
  const scrollTop = detail ? detail.scrollTop : 0;
  state.impactId = branch.dataset.branch;
  renderStage();
  const nextDiagram = stage.querySelector(".diagram");
  const nextDetail = stage.querySelector(".detail");
  if (nextDiagram) nextDiagram.scrollLeft = scrollLeft;
  if (nextDetail) nextDetail.scrollTop = scrollTop;
});

stage.addEventListener("submit", (event) => {
  const bookForm = event.target.closest("form[data-book]");
  if (bookForm) {
    event.preventDefault();
    saveBook(bookForm, "save");
    return;
  }
  const form = event.target.closest("form[data-role]");
  if (!form) return;
  event.preventDefault();
  saveRole(form);
});

stage.addEventListener("change", (event) => {
  if (event.target.id === "scope") {
    state.scope = event.target.value;
    renderStage();
    return;
  }
  const select = event.target.closest("select[name=provider]");
  if (!select) return;
  const form = select.closest("form");
  const option = select.selectedOptions[0];
  const hint = form.querySelector("[data-key-hint]");
  const input = form.querySelector("input[name=api_key]");
  const model = form.querySelector("select[name=model]");
  if (hint) hint.textContent = `密钥写入 ${option.dataset.key}。留空则不修改。不进笔记库，页面不回显。`;
  if (input) input.placeholder = option.dataset.ready === "true" ? "已设置，留空则不修改" : "尚未设置";
  if (model) {
    let models = [];
    try {
      models = JSON.parse(option.dataset.models || "[]");
    } catch (error) {
      models = [];
    }
    model.innerHTML = modelOptions(models, model.value);
  }
});

stage.addEventListener("input", (event) => {
  if (event.target.id === "roster-q") {
    state.rosterQuery = event.target.value;
    const caret = event.target.selectionStart;
    renderStage();
    const input = document.getElementById("roster-q");
    if (input) {
      input.focus();
      input.setSelectionRange(caret, caret);
    }
    return;
  }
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

const dockToggle = document.getElementById("dock-toggle");
const dockClose = document.getElementById("dock-close");

function setTalk(open) {
  document.querySelector(".app").classList.toggle("talk", open);
  dockToggle.setAttribute("aria-expanded", open ? "true" : "false");
  try { sessionStorage.setItem("knock-talk", open ? "1" : "0"); } catch (error) { /* 记住与否不影响阅读 */ }
}

dockToggle.addEventListener("click", () => setTalk(true));
dockClose.addEventListener("click", () => setTalk(false));
try { if (sessionStorage.getItem("knock-talk") === "1") setTalk(true); } catch (error) { /* 默认收起 */ }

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
      if (payload.book) {
        state.data.book = payload.book;
        renderNav();
        if (state.view === "position" || state.view === "watchlist") renderStage();
      }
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

async function refreshStatus() {
  try {
    const response = await fetch("/api/status");
    if (!response.ok) return;
    state.status = await response.json();
    renderFoot();
  } catch (error) {
    return;
  }
}

function stageBusy() {
  const active = document.activeElement;
  if (active && stage.contains(active) && active.matches("input, textarea, select")) return true;
  if (stage.querySelector("[data-confirm='yes']")) return true;
  if (state.view === "watchlist" && state.rosterId) return true;
  if (state.view === "config" || state.view === "runlog") return true;
  return false;
}

let eventsPull = false;
let eventsPaint = false;

function paintEvents() {
  if (!state.data) return;
  if (stageBusy()) {
    eventsPaint = true;
    return;
  }
  eventsPaint = false;
  const onEvents = state.view === "events";
  const diagram = onEvents ? stage.querySelector(".diagram") : null;
  const detail = onEvents ? stage.querySelector(".detail") : null;
  const queue = onEvents ? stage.querySelector(".queue") : null;
  const scrollLeft = diagram ? diagram.scrollLeft : 0;
  const scrollTop = detail ? detail.scrollTop : 0;
  const queueTop = queue ? queue.scrollTop : 0;
  if (state.view === "events" || state.view === "position" || state.view === "brief" || state.view === "watchlist") {
    renderStage();
  }
  const nextDiagram = stage.querySelector(".diagram");
  const nextDetail = stage.querySelector(".detail");
  const nextQueue = stage.querySelector(".queue");
  if (nextDiagram) nextDiagram.scrollLeft = scrollLeft;
  if (nextDetail) nextDetail.scrollTop = scrollTop;
  if (nextQueue) nextQueue.scrollTop = queueTop;
  if (onEvents) placeSelectedEvent(false);
}

function applyEvents(next, rev) {
  const previousId = state.eventId;
  const previousImpact = state.impactId;
  state.eventsRev = rev;
  state.data.events = next;
  const chosen = next.find((item) => item.id === previousId);
  if (chosen) {
    const still = (chosen.scenarios || []).some((branch) => branch.id === previousImpact);
    if (!still) state.impactId = leadBranch(chosen)?.id || "";
  } else if (next.length) {
    const upcoming = next.filter(isUpcoming).sort((a, b) => a.date.localeCompare(b.date));
    const first = upcoming[0] || next[0];
    pinEvent(first.id);
  } else {
    state.eventId = null;
    state.impactId = "";
  }
  renderNav();
  paintEvents();
}

async function refreshEvents() {
  if (!state.data || document.hidden || eventsPull) return;
  eventsPull = true;
  try {
    const response = await fetch("/api/events", {
      headers: state.eventsRev ? { "X-Knock-Rev": state.eventsRev } : {},
    });
    if (response.status === 204 || !response.ok) return;
    const payload = await response.json();
    if (!payload.rev || payload.rev === state.eventsRev) return;
    applyEvents(payload.events || [], payload.rev);
  } catch (error) {
    return;
  } finally {
    eventsPull = false;
  }
}

function watchEvents() {
  window.setInterval(refreshEvents, 10000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refreshEvents();
  });
  stage.addEventListener("focusout", () => {
    if (eventsPaint) paintEvents();
  });
}

async function boot() {
  try {
    const response = await fetch("/api/bootstrap");
    if (!response.ok) throw new Error("bootstrap");
    state.data = await response.json();
    state.eventsRev = state.data.events_rev || "";
  } catch (error) {
    stage.innerHTML = '<p class="loading">库没有读出来。确认容器在运行，然后刷新。</p>';
    return;
  }
  await refreshLogs();
  await Promise.all([refreshFear(), refreshStatus()]);
  window.setInterval(refreshFear, 60000);
  window.setInterval(refreshStatus, 60000);
  watchEvents();
  const saved = events().find((item) => item.id === rememberedEvent());
  const chosen = saved || latestEvent();
  if (chosen) pinEvent(chosen.id);
  state.view = "brief";
  render();
  watchBrief();
}

boot();
