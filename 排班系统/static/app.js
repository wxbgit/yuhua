/* 雨花药房自动排班系统 · 单机版 前端 */
const S = {
  boot: null, sim: null, simMeta: null, staffDraft: null, simDateInited: false,
  leaves: [],            // 请假登记缓存（/api/leaves 生效记录）
  useLeaves: true,       // 本次试算是否纳入请假（不在岗）
  leaveEditId: 0         // 请假登记表当前编辑行，0 表示新增
};

/* ---------------- 基础工具 ---------------- */
async function api(path, opts) {
  const res = await fetch(path, Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {}));
  let data = null;
  try { data = await res.json(); } catch (e) { data = { ok: false, error: "返回解析失败" }; }
  if (!res.ok || data.ok === false) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}
const $ = (id) => document.getElementById(id);
function esc(s) {
  return String(s === null || s === undefined ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
function toast(msg, type) {
  const el = document.createElement("div");
  el.className = "toast " + (type || "");
  el.textContent = msg;
  $("toastWrap").appendChild(el);
  setTimeout(() => el.remove(), type === "bad" ? 5200 : 3200);
}
function confirmDlg(title, html, danger) {
  return new Promise((resolve) => {
    $("modalTitle").textContent = title;
    $("modalBody").innerHTML = html;
    $("modalOk").textContent = danger ? "确认执行" : "确定";
    $("modalOk").className = "btn " + (danger ? "danger" : "primary");
    $("modalMask").classList.remove("hidden");
    const done = (v) => { $("modalMask").classList.add("hidden"); cleanup(); resolve(v); };
    const ok = () => done(true), no = () => done(false);
    function cleanup() {
      $("modalOk").removeEventListener("click", ok);
      $("modalCancel").removeEventListener("click", no);
    }
    $("modalOk").addEventListener("click", ok);
    $("modalCancel").addEventListener("click", no);
  });
}
function infoDlg(title, html) {
  $("modalTitle").textContent = title;
  $("modalBody").innerHTML = html;
  $("modalOk").textContent = "关闭";
  $("modalOk").className = "btn primary";
  $("modalCancel").classList.add("hidden");
  $("modalMask").classList.remove("hidden");
  const close = () => { $("modalMask").classList.add("hidden"); $("modalCancel").classList.remove("hidden"); $("modalOk").removeEventListener("click", close); };
  $("modalOk").addEventListener("click", close);
}
/* ---------------- 工作时间规则（星期 / 节假日） ---------------- */
const WD_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
function wdOf(v) {
  const s = (v === null || v === undefined) ? "" : String(v);
  return /^[01]{7}$/.test(s) ? s : "";
}
function wdText(v) {
  const s = wdOf(v);
  if (!s || s === "1111111") return "全周";
  if (s.indexOf("1") < 0) return "不排班";
  if (s === "1111100") return "周一至周五";
  if (s === "1111110") return "周一至周六";
  if (s === "0000001") return "仅周日";
  const names = [];
  for (let i = 0; i < 7; i++) if (s[i] === "1") names.push(WD_NAMES[i]);
  return names.join("、");
}
function wdLabel(wd, holidayOff) {
  return wdText(wd) + (holidayOff ? " · 节假日休" : "");
}
function dayRuleDlg(title, wd, holidayOff, holidayLabel) {
  return new Promise((resolve) => {
    const s = wdOf(wd);
    const boxes = WD_NAMES.map((n, i) =>
      `<label><input type="checkbox" class="dr-day" value="${i}"${(!s || s[i] === "1") ? " checked" : ""}>${n}</label>`
    ).join("");
    $("modalTitle").textContent = title;
    $("modalBody").innerHTML =
      `<div class="muted small">勾选允许排班的星期；留空默认全周不限。</div>
       <div class="mod-cbs">${boxes}</div>
       <label style="display:flex;align-items:center;gap:6px;margin-top:10px">
         <input type="checkbox" id="drHol"${holidayOff ? " checked" : ""}>${esc(holidayLabel)}
       </label>
       <div class="muted small" style="margin-top:8px">法定节假日：勾选后当日不排。周末调班的「调休上班日」按工作日处理，不受此处星期限制。</div>`;
    $("modalOk").textContent = "确定";
    $("modalOk").className = "btn primary";
    $("modalCancel").classList.remove("hidden");
    $("modalMask").classList.remove("hidden");
    const done = (v) => {
      $("modalMask").classList.add("hidden");
      $("modalOk").removeEventListener("click", ok);
      $("modalCancel").removeEventListener("click", no);
      resolve(v);
    };
    const ok = () => {
      const arr = ["0", "0", "0", "0", "0", "0", "0"];
      $("modalBody").querySelectorAll(".dr-day").forEach(c => { if (c.checked) arr[+c.value] = "1"; });
      const v = arr.join("");
      if (v.indexOf("1") < 0) { toast("请至少勾选 1 个可排班星期", "bad"); return; }
      done({ wd: v, holidayOff: $("drHol").checked ? 1 : 0 });
    };
    const no = () => done(null);
    $("modalOk").addEventListener("click", ok);
    $("modalCancel").addEventListener("click", no);
  });
}
function table(el, headers, rows, rowClass) {
  const thead = "<thead><tr>" + headers.map(h => `<th>${h}</th>`).join("") + "</tr></thead>";
  const tb = rows.length
    ? rows.map((r, i) => `<tr class="${rowClass ? rowClass(r) : ""}">` + r.map(c => `<td>${c}</td>`).join("") + "</tr>").join("")
    : `<tr><td colspan="${headers.length}"><div class="empty">暂无数据</div></td></tr>`;
  el.innerHTML = thead + "<tbody>" + tb + "</tbody>";
}
const pct = (a, b) => (b ? (a / b * 100).toFixed(2) : "0.00") + "%";
const shiftName = { day: "白班", mid: "中班", evening: "小夜", night: "大夜" };
const typeName = { workday: "工作日", weekend: "周末", holiday: "法定节假日", adjusted: "调休上班" };
const modName = { MZ: "门诊药房", ZY: "住院药房", JZ: "急诊药房", SZ: "生殖药房", KF: "库房" };

/* ---------------- 导航 ---------------- */
const VIEW_TITLE = {
  dashboard: ["工作台", "雨花院区药房 · 门诊 / 住院分批上线"],
  sim: ["模拟排班", "试算覆盖与缺口，不写入正式排班"],
  modules: ["药房岗位信息", "各药房岗位启停与岗位维护"],
  params: ["参数配置", "规则参数可调，变更全程留痕"],
  staff: ["人员信息", "员工信息可增删改查，保存即写入数据库"],
  leaves: ["请假登记", "登记请假区间与类型，模拟与正式排班统一按「不在岗」生效"],
  calendar: ["排班日历", "年度节假日导入与节假日岗位规则"],
  runs: ["正式排班", "模拟确认后发布，形成正式版本"],
  audit: ["操作留痕", "所有变更可追溯"]
};
function switchView(view) {
  document.querySelectorAll(".nav-item").forEach(b => b.classList.toggle("active", b.dataset.view === view));
  document.querySelectorAll(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + view));
  const t = VIEW_TITLE[view] || ["", ""];
  $("pageTitle").textContent = t[0];
  $("pageSub").textContent = t[1];
  if (view === "runs") loadRuns();
  if (view === "sim") { applyHeadcountDefault(false); applyParamActuals(); applySimLeaveHint(); }
  if (view === "leaves") loadLeaves();
  if (view === "audit") loadAudit();
  if (view === "params") loadParamVersions();
  if (view === "calendar") loadCalendar();
  if (view === "staff") requestAnimationFrame(syncStaffStickyWidths);
}

/* ---------------- 启动 ---------------- */
async function boot() {
  try {
    await api("/api/health");
    $("healthPill").textContent = "服务正常";
    $("healthPill").classList.remove("bad");
  } catch (e) {
    $("healthPill").textContent = "服务异常";
    $("healthPill").classList.add("bad");
  }
  $("datePill").textContent = new Date().toLocaleDateString("zh-CN", { year: "numeric", month: "long", day: "numeric" });
  S.boot = await api("/api/bootstrap");
  $("verText").textContent = "v" + S.boot.version;
  renderDashboard();
  renderModules();
  renderParams();
  renderStaff();
  buildSimForm();
  initLeaveUI();
}

/* ---------------- 工作台 ---------------- */
function renderDashboard() {
  const c = S.boot.counts;
  const enabled = S.boot.modules.filter(m => m.enabled).map(m => modName[m.code] || m.code);
  $("kpiRow").innerHTML = `
    <div class="kpi"><div class="k-label">在岗人员</div><div class="k-val">${c.staff_active}</div>
      <div class="k-hint">模拟数据 · 需求文档口径</div></div>
    <div class="kpi"><div class="k-label">参与门诊/住院滚班</div><div class="k-val">${c.rolling}</div>
      <div class="k-hint">其余人员归属急诊/生殖/库房</div></div>
    <div class="kpi ${c.modules_enabled ? "ok" : "warn"}"><div class="k-label">已启用模块</div>
      <div class="k-val">${c.modules_enabled}</div>
      <div class="k-hint">${enabled.length ? enabled.join("、") : "尚未启用任何模块"}</div></div>
    <div class="kpi"><div class="k-label">年度最少休息</div>
      <div class="k-val">${(S.boot.params.find(p => p.key === "min_rest_days_per_year") || {}).value}</div>
      <div class="k-hint">天 / 人 / 年（含年假、补休）</div></div>`;

  $("dashModules").innerHTML = S.boot.modules.map(m => `
    <div class="mod-line">
      <div><b>${modName[m.code] || m.name}</b> <span class="muted small">${m.open_rule || ""}</span></div>
      <span class="tag ${m.enabled ? "ok" : "gray"}">${m.enabled ? "参与排班" : "未启用"}</span>
    </div>`).join("");

  const rules = [
    ["每人在岗", "每日最多 1 个岗位，禁止一日多岗"],
    ["连休优先", "优先把休息日排成连续区间，最大化连休"],
    ["夜班衔接", "小夜后连休 2 天；大夜次日白天强制休息；夜班当天不排其他班"],
    ["住院周末", "周末按住院人数半数排班（可配置比例）"],
    ["节假日", "法定节假日 13 天，调休上班日按工作日计算"],
    ["门诊开放", "周一至周六开放，周日休息"],
    ["分批上线", "先门诊 + 住院药房，其余模块预留可扩展"]
  ];
  $("ruleList").innerHTML = rules.map(r => `<li><b>${r[0]}</b>：${r[1]}</li>`).join("");
  loadDashAudit();
}

async function loadDashAudit() {
  const d = await api("/api/audit");
  table($("dashAudit"), ["时间", "操作", "对象", "说明"],
    d.items.slice(0, 8).map(a => [esc(a.created_at), esc(a.action), esc(a.target),
      `<span class="muted">${esc(a.detail)}</span>`]));
}

/* ---------------- 模块 ---------------- */
function renderModules() {
  $("modGrid").innerHTML = S.boot.modules.map(m => `
    <div class="mod-card ${m.enabled ? "on" : ""}">
      <div class="mod-title">
        <span class="mod-name">${modName[m.code] || m.name}</span>
        <span class="tag ${m.enabled ? "ok" : "gray"}">${m.enabled ? "已启用" : "未启用"}</span>
      </div>
      <div class="mod-meta">开放规则：${esc(m.open_rule || "-")}<br>上线批次：${esc(m.batch || "-")}</div>
      <div class="mod-posts muted small">岗位：${((S.boot.posts || {})[m.code] || []).length} 个</div>
      <div class="mod-foot">
        <span class="muted small">编码 ${m.code}</span>
        <span class="mod-btns">
          <button class="btn sm ghost" data-post="${m.code}">岗位维护</button>
          <button class="btn sm ${m.enabled ? "" : "primary"}" data-mod="${m.code}" data-on="${m.enabled ? 0 : 1}">
            ${m.enabled ? "停用" : "启用"}
          </button>
        </span>
      </div>
    </div>`).join("");
  $("modGrid").querySelectorAll("button[data-mod]").forEach(b => {
    b.onclick = () => toggleModule(b.dataset.mod, b.dataset.on === "1");
  });
  $("modGrid").querySelectorAll("button[data-post]").forEach(b => {
    b.onclick = () => openPostEditor(b.dataset.post);
  });
}

async function toggleModule(code, enabled) {
  const name = modName[code] || code;
  const ok = await confirmDlg(enabled ? "启用模块" : "停用模块",
    `模块：<b>${name}</b>（${code}）<br>变更：${enabled ? "未启用 → 启用" : "已启用 → 停用"}<br>
     <div class="warnline">影响：该模块将${enabled ? "参与" : "不再参与"}后续排班试算与正式排班，历史正式版本不受影响。</div>`,
    true);
  if (!ok) return;
  await api("/api/modules/" + code, { method: "POST", body: JSON.stringify({ enabled, confirm: true }) });
  toast(name + (enabled ? " 已启用" : " 已停用"), "ok");
  S.boot = await api("/api/bootstrap");
  renderDashboard(); renderModules(); buildSimForm();
}

/* ---------------- 参数 ---------------- */
/* 分组顺序必须与 params.grp 的实际取值一致（见 app/model.py DEFAULT_PARAMS 与 data/yuhua.db） */
const GROUP_ORDER = ["休息约束", "夜班休息链", "节假日", "年假",
  "一人一岗", "门诊药房", "住院药房", "公平性", "其他"];
const ENUM_LABELS = { ceil: "向上取整", floor: "向下取整", round: "四舍五入" };
function enumLabel(v) {
  const t = ENUM_LABELS[String(v)];
  return t ? `${v}（${t}）` : String(v);
}
function renderParams() {
  const groups = {};
  S.boot.params.forEach(p => {
    /* 轮转相关参数由页面底部「轮转方向配置」区块专属维护，禁止在常规参数行重复渲染 */
    if (ROT_KEYS.includes(p.key)) return;
    const g = p.group || "其他";
    (groups[g] = groups[g] || []).push(p);
  });
  const keys = Object.keys(groups).sort((a, b) => {
    const ia = GROUP_ORDER.indexOf(a), ib = GROUP_ORDER.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
  });
  $("paramGroups").innerHTML = keys.map(g => `
    <div class="pgroup">
      <div class="pgroup-head">${esc(g)}</div>
      ${groups[g].map(p => renderParamRow(p)).join("")}
    </div>`).join("");
  $("paramGroups").querySelectorAll("button[data-pkey]").forEach(b => {
    b.onclick = () => saveParam(b.dataset.pkey);
  });
  renderRotation();
}
function renderParamRow(p) {
  const key = esc(p.key);
  let ctl;
  if (!p.editable) {
    const shown = p.type === "bool" ? (boolVal(p.value) ? "是" : "否") : String(p.value);
    ctl = `<span class="tag gray">${esc(shown)}</span><span class="muted small">硬性规则·只读</span>`;
  } else if (p.type === "bool") {
    /* 布尔参数只渲染一个下拉；id 唯一（每行 pv_<key>），选中态按解码后的布尔值判定 */
    const on = boolVal(p.value);
    ctl = `<select id="pv_${key}" data-pkey="${key}" data-type="bool">
      <option value="1"${on ? " selected" : ""}>是</option>
      <option value="0"${on ? "" : " selected"}>否</option></select>
      <button class="btn sm primary" data-pkey="${key}">保存</button>`;
  } else if (p.type === "text") {
    /* 自由文本走输入框，避免无选项时渲染成空下拉 */
    ctl = `<input type="text" id="pv_${key}" data-pkey="${key}" data-type="text" value="${esc(p.value)}">
      <button class="btn sm primary" data-pkey="${key}">保存</button>`;
  } else if (p.type === "enum") {
    /* enum 走下拦；追加中文释义，保存与回显按字符串严格比较 */
    const opts = (p.options || []).map(o => {
      const sel = String(o) === String(p.value) ? " selected" : "";
      return `<option value="${esc(o)}"${sel}>${esc(enumLabel(o))}</option>`;
    }).join("");
    const empty = (p.options || []).length ? "" : `<option value="">（无可选项）</option>`;
    ctl = `<select id="pv_${key}" data-pkey="${key}" data-type="${esc(p.type)}">${opts}${empty}</select>
      <button class="btn sm primary" data-pkey="${key}">保存</button>`;
  } else {
    const step = p.type === "float" ? "0.05" : "1";
    ctl = `<input type="number" step="${step}" id="pv_${key}" data-pkey="${key}" data-type="${esc(p.type)}" value="${esc(p.value)}">
      <span class="muted small">${esc(p.unit || "")}</span>
      <button class="btn sm primary" data-pkey="${key}">保存</button>`;
  }
  return `<div class="param ${p.editable ? "" : "locked"}">
    <div><div class="param-name">${esc(p.name)}</div>
      <div class="param-note">${esc(p.note || "")}</div></div>
    <div class="param-ctl">${ctl}</div></div>`;
}
function boolVal(v) {
  return v === true || v === 1 || String(v) === "true" || String(v) === "1";
}
async function saveParam(key) {
  const p = S.boot.params.find(x => x.key === key);
  const el = $("pv_" + key);
  if (!p) return toast("参数不存在，请刷新页面", "bad");
  if (!el) return toast("未找到参数输入控件，请刷新页面", "bad");
  let val = el.value;
  if (p.type === "bool") val = el.value === "1";
  else if (p.type === "int") val = parseInt(el.value, 10);
  else if (p.type === "float") val = parseFloat(el.value);
  else if (p.type === "enum") {
    val = String(el.value);
    if (!(p.options || []).map(String).includes(val))
      return toast("请选择合法的枚举值", "bad");
  } else val = String(el.value);
  const numeric = p.type === "int" || p.type === "float";
  if (numeric && (val !== val || val === null)) return toast("请输入有效数值", "bad");
  if (val === p.value) return toast("数值未变化", "warn");
  const shown = typeof val === "boolean" ? (val ? "是" : "否")
    : (p.type === "enum" ? enumLabel(val) : val);
  const ok = await confirmDlg("修改参数",
    `参数：<b>${esc(p.name)}</b><br>当前值 → 新值：
     <div class="chg">${esc(String(p.value))} → ${esc(String(shown))}${p.unit ? " " + p.unit : ""}</div>
     <div class="warnline">影响：将改变后续排班试算与正式排班的规则口径，历史版本不受影响。</div>`,
    true);
  if (!ok) return;
  try {
    await api("/api/params/" + key, {
      method: "POST",
      body: JSON.stringify({ value: val, confirm: true, reason: "界面调整" })
    });
    toast("参数已更新并留痕", "ok");
    S.boot = await api("/api/bootstrap");
    renderParams(); renderDashboard(); loadParamVersions(); applyParamActuals();
  } catch (e) { toast(e.message, "bad"); }
}
async function loadParamVersions() {
  const d = await api("/api/params/versions");
  table($("paramVersions"), ["时间", "参数", "原值", "新值", "操作人"],
    d.items.map(v => [esc(v.created_at), esc(v.name), `<span class="muted">${esc(v.old_value)}</span>`,
      `<b>${esc(v.new_value)}</b>`, esc(v.operator)]));
}

/* ---------------- 轮转方向配置（参数页底部专属区块） ---------------- */
const ROT_KEYS = ["rotation_enabled", "rotation_chain", "rotation_hard_mode"];
const ROT = { inited: false, enabled: false, hard: false, order: [], shifts: {}, open: null,
  hints: [], dirty: false };

function rotParamVal(key) {
  const p = (S.boot.params || []).find(x => x.key === key);
  return p ? p.value : undefined;
}
function rotModList() { return Array.isArray(S.boot.modules) ? S.boot.modules : []; }
function rotMod(code) { return rotModList().find(m => m.code === code) || null; }
function rotModName(code) { const m = rotMod(code); return m ? (m.name || code) : code; }
function rotModOn(code) { const m = rotMod(code); return !!(m && boolVal(m.enabled)); }
function rotPosts(code) {
  const pm = S.boot.posts || {};
  const arr = Array.isArray(pm[code]) ? pm[code] : [];
  return arr.slice().sort((a, b) => (a.priority || 0) - (b.priority || 0) || (a.sort_order || 0) - (b.sort_order || 0));
}
function rotPostName(mod, code) {
  const p = rotPosts(mod).find(x => x.code === code);
  return p ? (p.name || code) : code;
}
/* 部门/岗位变化自动对齐：不静默删配置、不写脏值，差异以提示形式呈现给用户 */
function rotAlign(raw) {
  const hints = [], order = [], shifts = {};
  const src = raw && typeof raw === "object" ? raw : {};
  (Array.isArray(src.order) ? src.order : []).forEach(c => {
    if (typeof c !== "string" || !c.trim() || order.includes(c)) return;
    order.push(c);
    if (!rotMod(c)) hints.push(`部门「${c}」在系统中已不存在，建议点胶囊右侧 × 移除`);
    else if (!rotModOn(c)) hints.push(`部门「${rotModName(c)}」已停用，请移除`);
  });
  const rawShifts = (src.shifts && typeof src.shifts === "object") ? src.shifts : {};
  order.forEach(code => {
    const have = rotPosts(code).map(p => p.code);
    const name = rotModName(code);
    const cfg = Array.isArray(rawShifts[code]) ? rawShifts[code] : null;
    if (!cfg) { shifts[code] = have.slice(); return; }        /* 首次加入部门：按岗位优先级初始化 */
    const keep = [];
    cfg.forEach(c => {
      if (typeof c !== "string") return;
      if (have.includes(c)) { if (!keep.includes(c)) keep.push(c); }
      else hints.push(`部门「${name}」的岗位「${c}」已删除，已从班次顺序中移除`);
    });
    have.filter(c => !keep.includes(c)).forEach(c => {
      keep.push(c);
      hints.push(`部门「${name}」新增岗位「${rotPostName(code, c)}」，已自动追加到班次末尾并设为末班`);
    });
    shifts[code] = keep;
  });
  return { order, shifts, hints };
}
function rotInit() {
  let cfg = {};
  try {
    const raw = rotParamVal("rotation_chain");
    cfg = raw ? (typeof raw === "string" ? JSON.parse(raw) : raw) : {};
  } catch (e) { cfg = {}; }
  const a = rotAlign(cfg);
  ROT.order = a.order; ROT.shifts = a.shifts; ROT.hints = a.hints;
  ROT.enabled = boolVal(rotParamVal("rotation_enabled"));
  ROT.hard = boolVal(rotParamVal("rotation_hard_mode"));
  ROT.open = ROT.order.includes(ROT.open) ? ROT.open : (ROT.order[0] || null);
  ROT.dirty = false;
  ROT.inited = true;
}
function rotBindDrag(container, sel, onDrop) {
  if (!container) return;
  const items = Array.from(container.querySelectorAll(sel));
  items.forEach((el, i) => {
    el.draggable = true;
    el.addEventListener("dragstart", e => {
      el.classList.add("rot-dragging");
      if (e.dataTransfer) { e.dataTransfer.effectAllowed = "move"; try { e.dataTransfer.setData("text/plain", String(i)); } catch (x) {} }
    });
    el.addEventListener("dragend", () => {
      el.classList.remove("rot-dragging");
      container.querySelectorAll(".rot-over").forEach(x => x.classList.remove("rot-over"));
    });
    el.addEventListener("dragover", e => { e.preventDefault(); el.classList.add("rot-over"); });
    el.addEventListener("dragleave", () => el.classList.remove("rot-over"));
    el.addEventListener("drop", e => {
      e.preventDefault(); e.stopPropagation();
      el.classList.remove("rot-over");
      let from = i;
      if (e.dataTransfer) {
        const d = e.dataTransfer.getData("text/plain");
        if (d !== "" && !isNaN(parseInt(d, 10))) from = parseInt(d, 10);
      }
      if (from !== i) onDrop(from, i);
    });
  });
}
function renderRotation() {
  if (!$("rotationCard")) return;
  rotBindStatic();
  if (!ROT.inited) rotInit();
  $("rotEnabled").checked = ROT.enabled;
  $("rotHard").checked = ROT.hard;
  $("rotHard").disabled = !ROT.enabled;

  const chain = $("rotChain");
  if (!ROT.order.length) {
    chain.innerHTML = `<span class="rot-empty">还未配置部门链：点「+ 加部门」从当前启用部门中添加</span>`;
  } else {
    chain.innerHTML = ROT.order.map((code, i) => {
      const off = !rotMod(code) || !rotModOn(code);
      const cls = "rot-cap" + (off ? " rot-cap-off" : "") + (ROT.open === code ? " rot-cap-on" : "");
      const tip = off ? `<span class="rot-off-tip">已停用，请移除</span>` : "";
      return `${i ? `<span class="rot-arrow">→</span>` : ""}<span class="${cls}" data-dept="${esc(code)}" title="${esc(off ? "该部门已停用，请移除" : "按住拖动可调整部门顺序；点击查看该部门班次顺序")}"><span class="rot-cap-name">${esc(rotModName(code))}</span>${tip}<span class="rot-x" data-remove="${esc(code)}" title="从部门链移除">×</span></span>`;
    }).join("");
    rotBindDrag(chain, ".rot-cap", (from, to) => {
      const a = ROT.order.slice();
      const [x] = a.splice(from, 1);
      a.splice(to, 0, x);
      ROT.order = a; ROT.dirty = true; renderRotation();
    });
  }

  const sec = $("rotShiftSection");
  if (!ROT.open || !ROT.order.includes(ROT.open)) {
    sec.hidden = true;
  } else {
    sec.hidden = false;
    $("rotShiftTitle").textContent = "班次顺序 · " + rotModName(ROT.open);
    const arr = ROT.shifts[ROT.open] || [];
    const box = $("rotShifts");
    box.innerHTML = arr.length ? arr.map((c, i) => {
      const badge = arr.length === 1 ? "首末" : (i === 0 ? "首" : (i === arr.length - 1 ? "末" : ""));
      const b = badge ? `<span class="rot-badge${badge === "末" ? " rot-badge-tail" : ""}">${badge}</span>` : "";
      return `<span class="rot-shift-cap" data-post="${esc(c)}" title="按住拖动可调整班次先后（仅排序，不增删岗位）">${b}<span class="rot-shift-name">${esc(rotPostName(ROT.open, c))}</span><span class="rot-shift-code">${esc(c)}</span></span>`;
    }).join(`<span class="rot-arrow">→</span>`) : `<span class="rot-empty">该部门暂无岗位，无法配置班次顺序</span>`;
    rotBindDrag(box, ".rot-shift-cap", (from, to) => {
      const a = (ROT.shifts[ROT.open] || []).slice();
      const [x] = a.splice(from, 1);
      a.splice(to, 0, x);
      ROT.shifts[ROT.open] = a; ROT.dirty = true; renderRotation();
    });
  }

  const msg = $("rotMsg");
  const lines = ROT.hints.slice();
  if (ROT.enabled && !ROT.order.length) lines.push("已启用轮转但部门链为空，排班时将按原有规则执行");
  msg.hidden = !lines.length;
  msg.className = "rot-msg" + (ROT.hints.length ? " rot-msg-warn" : "");
  msg.innerHTML = lines.map(t => `<div class="rot-msg-line">· ${esc(t)}</div>`).join("");
  $("rotDirty").textContent = ROT.dirty ? "有未保存的调整，点右侧按钮写入参数并留痕" : "修改后需点保存才会写入参数并留痕";
}
function rotAddPanel() {
  const panel = $("rotAddPanel");
  const rest = rotModList().filter(m => boolVal(m.enabled) && !ROT.order.includes(m.code));
  if (!rest.length) { panel.hidden = false; panel.innerHTML = `<span class="muted small">当前没有可添加的启用部门</span>`; return; }
  panel.hidden = false;
  panel.innerHTML = `<span class="muted small">选择要加入部门链的启用部门：</span>` +
    rest.map(m => `<button class="btn sm ghost rot-add-item" data-add="${esc(m.code)}" type="button">${esc(m.name || m.code)}</button>`).join("");
}
function rotBindStatic() {
  const card = $("rotationCard");
  if (!card || card.dataset.bound) return;
  card.dataset.bound = "1";
  $("rotEnabled").onchange = e => {
    ROT.enabled = e.target.checked;
    if (!ROT.enabled) ROT.hard = false;
    ROT.dirty = true; renderRotation();
  };
  $("rotHard").onchange = e => { ROT.hard = e.target.checked; ROT.dirty = true; renderRotation(); };
  $("rotReverseBtn").onclick = () => {
    if (ROT.order.length < 2) return toast("部门链不足以反向", "warn");
    ROT.order = ROT.order.slice().reverse();
    ROT.dirty = true; renderRotation(); toast("已反向，点保存生效", "warn");
  };
  $("rotAddBtn").onclick = () => { const p = $("rotAddPanel"); if (p.hidden) rotAddPanel(); else p.hidden = true; };
  $("rotSaveBtn").onclick = () => rotSave();
  card.addEventListener("click", e => {
    const rm = e.target.closest("[data-remove]");
    if (rm) {
      e.stopPropagation();
      const code = rm.dataset.remove;
      ROT.order = ROT.order.filter(x => x !== code);
      delete ROT.shifts[code];
      if (ROT.open === code) ROT.open = ROT.order[0] || null;
      ROT.dirty = true; renderRotation(); return;
    }
    const add = e.target.closest("[data-add]");
    if (add) {
      const code = add.dataset.add;
      if (!ROT.order.includes(code)) {
        ROT.order.push(code);
        ROT.shifts[code] = rotPosts(code).map(p => p.code);   /* 新加入部门按岗位优先级初始化班次顺序 */
        ROT.open = code;
      }
      $("rotAddPanel").hidden = true;
      ROT.dirty = true; renderRotation(); return;
    }
    const cap = e.target.closest(".rot-cap");
    if (cap) {
      const code = cap.dataset.dept;
      ROT.open = ROT.open === code ? null : code;
      renderRotation();
    }
  });
}
async function rotSave() {
  const chainStr = JSON.stringify({ order: ROT.order, shifts: ROT.shifts });
  const curChain = String(rotParamVal("rotation_chain") || "");
  const curEnabled = boolVal(rotParamVal("rotation_enabled"));
  const curHard = boolVal(rotParamVal("rotation_hard_mode"));
  if (ROT.enabled && !ROT.order.length) return toast("启用轮转前请先配置部门链", "warn");
  const changes = [];
  if (curChain !== chainStr) changes.push(["rotation_chain", chainStr, "部门链与班次顺序"]);
  if (curEnabled !== !!ROT.enabled) changes.push(["rotation_enabled", !!ROT.enabled, "启用轮转方向"]);
  if (curHard !== !!ROT.hard) changes.push(["rotation_hard_mode", !!ROT.hard, "轮转硬排顺序"]);
  if (!changes.length) return toast("轮转配置未变化", "warn");
  const warn = ROT.hard
    ? `<div class="warnline">硬排顺序会强制按部门链推进，人力不足处将留空并告警；如实测异常，关闭该开关即回到软偏好。</div>` : "";
  const ok = await confirmDlg("保存轮转方向",
    `将修改：<b>${changes.map(c => c[2]).join("、")}</b><br>
     <div class="muted small">该改动写入参数表并生成变更留痕，仅影响后续排班。</div>${warn}`, true);
  if (!ok) return;
  const btn = $("rotSaveBtn");
  btn.disabled = true;
  try {
    for (const [k, v] of changes) {
      await api("/api/params/" + k, {
        method: "POST",
        body: JSON.stringify({ value: v, confirm: true, reason: "轮转方向配置调整" })
      });
    }
    toast("轮转方向已保存并留痕", "ok");
    S.boot = await api("/api/bootstrap");
    ROT.inited = false;
    renderParams(); renderDashboard(); loadParamVersions(); applyParamActuals();
  } catch (e) { toast(e.message, "bad"); }
  finally { btn.disabled = false; }
}

/* ---------------- 人员信息 ---------------- */
function staffSourceSel(v) {
  return `<select class="cell-inp" data-f="is_third_party">
    <option value="0"${v ? "" : " selected"}>本院</option>
    <option value="1"${v ? " selected" : ""}>第三方</option></select>`;
}
function staffActiveSel(v) {
  return `<select class="cell-inp" data-f="active">
    <option value="1"${v ? " selected" : ""}>在岗</option>
    <option value="0"${v ? "" : " selected"}>停用</option></select>`;
}
function staffModCbs(mods) {
  const list = mods || [];
  return `<div class="mod-cbs">${(S.boot.modules || []).map(m =>
    `<label><input type="checkbox" class="st-mod" value="${m.code}"${list.indexOf(m.code) >= 0 ? " checked" : ""}>${esc(modName[m.code] || m.name)}</label>`
  ).join("")}</div>`;
}
function staffAnnualCell(s, isNew) {
  if (isNew) return '<span class="muted small">保存后跟随正式排班</span>';
  const total = Number(s.annual_leave_days === undefined || s.annual_leave_days === null ? 5 : s.annual_leave_days);
  const used = Number(s.annual_leave_used || 0);
  const over = Number(s.annual_leave_over || 0);
  const left = (s.annual_leave_remaining === undefined || s.annual_leave_remaining === null)
    ? total : Number(s.annual_leave_remaining);
  const b = S.boot.annual_leave_basis || {};
  const basisText = b.source_text || "暂无已发布正式排班，剩余年假＝年假天数";
  const tip = used
    ? `${basisText}；该人已休年假 ${used} 天`
      + `${over ? "，超出年假天数 " + over + " 天" : ""}；剩余年假 = 年假天数 ${total} 天 − 已用 ${used} 天`
    : `${basisText}；该人未休年假；剩余年假 = 年假天数 ${total} 天`;
  return `<span class="nowrap" title="${esc(tip)}">${used
    ? `<b>${left}</b><span class="muted small">（已扣${used}${over ? "｜超" + over : ""}）</span>`
    : `${left}<span class="muted small">（未扣）</span>`}</span>`;
}
function staffRowHTML(s, key) {
  const isNew = key === "new";
  const posts = (s.posts || []).slice();
  const wd = wdOf(s.work_weekdays);
  const hoff = s.holiday_off ? 1 : 0;
  return `<tr data-row="${key}" data-wd="${wd}" data-hoff="${hoff}">
    <td><input class="cell-inp" data-f="code" value="${esc(s.code || "")}" placeholder="自动生成"></td>
    <td><input class="cell-inp" data-f="name" value="${esc(s.name || "")}" placeholder="姓名"></td>
    <td><input class="cell-inp" data-f="title" value="${esc(s.title || "")}" placeholder="资质"></td>
    <td>${staffSourceSel(!!s.is_third_party)}</td>
    <td><input class="cell-inp w-num" type="number" min="0" max="30" data-f="annual_leave_days" value="${s.annual_leave_days === undefined || s.annual_leave_days === null ? 5 : s.annual_leave_days}"></td>
    <td>${staffAnnualCell(s, isNew)}</td>
    <td><input class="cell-inp w-date" type="date" data-f="hire_date" value="${esc(s.hire_date || "")}"></td>
    <td><button class="btn sm ghost" data-wdrow="${key}" title="维护可上班星期与节假日">${esc(wdLabel(wd, hoff))}</button></td>
    <td>${staffModCbs(s.modules)}</td>
    <td>${isNew ? '<span class="muted small">保存后维护</span>'
      : `<button class="btn sm ghost" data-posts="${s.id}" title="${esc(posts.join("、"))}">${posts.length} 个岗位 ▸</button>`}</td>
    <td>${staffActiveSel(s.active !== 0 && s.active !== false)}</td>
    <td class="nowrap">
      <button class="btn sm primary" data-save="${key}">保存信息</button>
      ${isNew ? '<button class="btn sm ghost" data-cancel-new="1">取消</button>'
        : `<button class="btn sm danger" data-del="${s.id}">删除</button>`}
    </td>
  </tr>`;
}
function renderStaff() {
  const el = $("staffTable");
  const head = ["工号", "姓名", "资质", "来源", "年假天数", "剩余年假", "入职", "可上班星期", "归属模块", "胜任岗位", "状态", "操作"];
  const staff = S.boot.staff || [];
  let html = "<thead><tr>" + head.map(h => `<th>${h}</th>`).join("") + "</tr></thead><tbody>";
  staff.forEach(s => { html += staffRowHTML(s, String(s.id)); });
  if (S.staffDraft) html += staffRowHTML(S.staffDraft, "new");
  html += "</tbody>";
  el.innerHTML = html;

  el.querySelectorAll("button[data-save]").forEach(b => { b.onclick = () => saveStaffRow(b.dataset.save); });
  el.querySelectorAll("button[data-del]").forEach(b => { b.onclick = () => deleteStaff(b.dataset.del); });
  el.querySelectorAll("button[data-cancel-new]").forEach(b => {
    b.onclick = () => { S.staffDraft = null; renderStaff(); };
  });
  el.querySelectorAll("button[data-posts]").forEach(b => {
    b.onclick = () => openStaffPosts(b.dataset.posts);
  });
  el.querySelectorAll("button[data-wdrow]").forEach(b => {
    b.onclick = async () => {
      const tr = b.closest("tr");
      const r = await dayRuleDlg("可上班星期 / 节假日休息",
        tr.dataset.wd, tr.dataset.hoff === "1", "法定节假日休息（当日不排班）");
      if (!r) return;
      tr.dataset.wd = r.wd;
      tr.dataset.hoff = String(r.holidayOff);
      b.textContent = wdLabel(r.wd, r.holidayOff);
    };
  });
  if ($("staffHint")) {
    const b = S.boot.annual_leave_basis || {};
    const basisText = b.run_id
      ? `剩余年假：${b.source_text || "跟随已发布正式排班"}；已扣 ${b.used_total || 0} 天 / 剩 ${b.remaining_total || 0} 天`
      : "暂无已发布正式排班，剩余年假＝年假天数";
    $("staffHint").textContent = `共 ${staff.length} 人` +
      (S.staffDraft ? "｜有 1 行未保存的新增" : "") + `｜${basisText}｜修改后点「保存信息」即写入数据库`;
  }
  syncStaffStickyWidths();
}
/* 冻结列偏移：第 2 列(姓名) 的 left 值 = 第 1 列(工号) 实测宽度；
   视图不可见(width=0) 时保留 CSS 兜底值，切到人员信息页/窗口缩放后重新测量。 */
function syncStaffStickyWidths() {
  const t = $("staffTable");
  if (!t) return;
  const h1 = t.querySelector("thead tr th:nth-child(1)");
  if (!h1) return;
  const w1 = Math.round(h1.getBoundingClientRect().width);
  if (w1 > 0) t.style.setProperty("--st-c1w", w1 + "px");
}
let staffStickyTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(staffStickyTimer);
  staffStickyTimer = setTimeout(syncStaffStickyWidths, 120);
});
function collectStaffRow(key) {
  const tr = $("staffTable").querySelector(`tr[data-row="${key}"]`);
  if (!tr) return null;
  const g = f => { const e = tr.querySelector(`[data-f="${f}"]`); return e ? e.value : ""; };
  const data = {
    code: g("code").trim(),
    name: g("name").trim(),
    title: g("title").trim(),
    is_third_party: g("is_third_party") === "1" ? 1 : 0,
    annual_leave_days: parseInt(g("annual_leave_days"), 10),
    hire_date: g("hire_date") || null,
    work_weekdays: tr.dataset.wd || "",
    holiday_off: tr.dataset.hoff === "1" ? 1 : 0,
    active: g("active") === "1" ? 1 : 0,
    modules: Array.from(tr.querySelectorAll(".st-mod")).filter(c => c.checked).map(c => c.value)
  };
  return { data };
}
async function saveStaffRow(key) {
  const got = collectStaffRow(key);
  if (!got) return;
  const data = got.data;
  const isNew = key === "new";
  if (!data.name) return toast("请填写姓名", "bad");
  if (isNaN(data.annual_leave_days) || data.annual_leave_days < 0 || data.annual_leave_days > 30)
    return toast("年假天数须在 0—30 之间", "bad");
  if (!data.modules.length) return toast("请至少勾选 1 个归属模块", "bad");
  const cur = isNew ? null : (S.boot.staff || []).find(s => String(s.id) === key);

  let posts = cur ? (cur.posts || []).slice() : [];
  let dropped = [];
  if (cur) {
    dropped = posts.filter(c => data.modules.indexOf(postModuleOf(c)) < 0);
    if (dropped.length) posts = posts.filter(c => data.modules.indexOf(postModuleOf(c)) >= 0);
  }
  const diff = [];
  if (cur) {
    if (cur.code !== data.code) diff.push(`工号 ${cur.code} → ${data.code || "自动生成"}`);
    if (cur.name !== data.name) diff.push(`姓名 ${cur.name} → ${data.name}`);
    if ((cur.title || "") !== data.title) diff.push(`资质 ${cur.title || "-"} → ${data.title || "-"}`);
    if (!!cur.is_third_party !== !!data.is_third_party) diff.push(`来源 ${cur.is_third_party ? "第三方" : "本院"} → ${data.is_third_party ? "第三方" : "本院"}`);
    if (cur.annual_leave_days !== data.annual_leave_days) diff.push(`年假 ${cur.annual_leave_days} 天 → ${data.annual_leave_days} 天`);
    if ((cur.hire_date || "") !== (data.hire_date || "")) diff.push(`入职 ${cur.hire_date || "-"} → ${data.hire_date || "-"}`);
    if (wdOf(cur.work_weekdays) !== wdOf(data.work_weekdays)) diff.push(`可上班星期 ${wdText(cur.work_weekdays)} → ${wdText(data.work_weekdays)}`);
    if (!!cur.holiday_off !== !!data.holiday_off) diff.push(`法定节假日 ${cur.holiday_off ? "休息" : "可排"} → ${data.holiday_off ? "休息" : "可排"}`);
    const m0 = (cur.modules || []).slice().sort().join(","), m1 = data.modules.slice().sort().join(",");
    if (m0 !== m1) diff.push(`归属模块 ${m0 || "-"} → ${m1}`);
    if (!!cur.active !== !!data.active) diff.push(`状态 ${cur.active ? "在岗" : "停用"} → ${data.active ? "在岗" : "停用"}`);
    if (!diff.length && !dropped.length) return toast("人员信息未变化", "warn");
  }
  const html = `人员：<b>${esc(data.name)}</b>（${esc(data.code || "工号自动生成")}）` +
    (isNew ? `<div class="chg">新增员工并写入数据库</div>` :
      `<div class="chg">${diff.map(esc).join("<br>") || "随归属模块调整岗位"}</div>`) +
    (dropped.length ? `<div class="warnline">以下岗位所属药房已不在归属模块内，将一并移除：${esc(dropped.join("、"))}</div>` : "") +
    `<div class="muted small">保存后立即写入数据库并留痕，排班试算需重新运行。</div>`;
  const ok = await confirmDlg(isNew ? "新增员工" : "保存人员信息", html, isNew);
  if (!ok) return;
  try {
    if (isNew) {
      const r = await api("/api/staff", { method: "POST", body: JSON.stringify(data) });
      S.staffDraft = null;
      toast(r.msg || "员工已新增", "ok");
    } else {
      await api("/api/staff/" + key, { method: "POST", body: JSON.stringify(Object.assign({}, data, { posts })) });
      toast("人员信息已更新", "ok");
    }
    S.boot = await api("/api/bootstrap");
    renderStaff(); renderDashboard();
  } catch (e) { toast(e.message, "bad"); }
}
async function deleteStaff(sid) {
  const st = (S.boot.staff || []).find(s => String(s.id) === String(sid));
  if (!st) return;
  const ok = await confirmDlg("删除员工",
    `人员：<b>${esc(st.name)}</b>（${esc(st.code)}）<br>
     <div class="chg">将从人员信息库中删除该条记录（含 ${(st.posts || []).length} 个胜任岗位配置）</div>
     <div class="warnline">删除后该人员不再参与排班试算；已发布的正式排班版本不受影响。</div>`, true);
  if (!ok) return;
  try {
    const r = await api("/api/staff/" + st.id + "/delete",
      { method: "POST", body: JSON.stringify({ confirm: true }) });
    toast(r.msg || "员工已删除", "ok");
    S.boot = await api("/api/bootstrap");
    renderStaff(); renderDashboard();
  } catch (e) { toast(e.message, "bad"); }
}
if ($("btnAddStaff")) {
  $("btnAddStaff").onclick = () => {
    if (S.staffDraft) return toast("请先保存或取消当前新增行", "warn");
    S.staffDraft = {
      code: "", name: "", title: "", is_third_party: 0, annual_leave_days: 5,
      hire_date: "", leave_date: "", modules: [], posts: [], active: 1,
      work_weekdays: "", holiday_off: 0
    };
    renderStaff();
    const tr = $("staffTable").querySelector('tr[data-row="new"]');
    if (tr) { const i = tr.querySelector('input[data-f="name"]'); if (i) i.focus(); }
  };
}

/* ---------------- 胜任岗位树 ---------------- */
function postModuleOf(code) {
  const pm = S.boot.posts || {};
  for (const k of Object.keys(pm)) {
    if ((pm[k] || []).some(p => p.code === code)) return k;
  }
  return (code || "").split("-")[0];
}

function postTreeHTML(st) {
  const pm = S.boot.posts || {};
  const sel = new Set(st.posts || []);
  const mods = (S.boot.modules || []).filter(m => (pm[m.code] || []).length);
  const parts = mods.map(m => {
    const list = pm[m.code] || [];
    const n = list.filter(p => sel.has(p.code)).length;
    return `<div class="tree-mod" data-mod="${m.code}">
      <div class="tree-row lv0">
        <input type="checkbox" class="tree-mod-cb" ${n === list.length ? "checked" : ""}>
        <span class="tree-name">${esc(modName[m.code] || m.name)}</span>
        <span class="muted small tree-count">已选 ${n}/${list.length}</span>
        <span class="tree-toggle">▾</span>
      </div>
      <div class="tree-children">${list.map(p => `
        <label class="tree-row lv1">
          <input type="checkbox" class="tree-post-cb" value="${p.code}" ${sel.has(p.code) ? "checked" : ""}>
          <span class="tree-item"><b>${esc(p.name)}</b>
            <span class="muted small">${esc(p.time || "")}</span>
            ${p.work_content ? `<span class="tree-work">${esc(p.work_content)}</span>` : ""}</span>
        </label>`).join("")}
      </div>
    </div>`;
  }).join("");
  return `<div class="tree">${parts}</div>`;
}

function bindPostTree(root, st) {
  const mods = Array.from(root.querySelectorAll(".tree-mod"));
  const refreshMod = (box) => {
    const cbs = Array.from(box.querySelectorAll(".tree-post-cb"));
    const on = cbs.filter(c => c.checked).length;
    const cb = box.querySelector(".tree-mod-cb");
    cb.checked = on === cbs.length && on > 0;
    cb.indeterminate = on > 0 && on < cbs.length;
    box.querySelector(".tree-count").textContent = "已选 " + on + "/" + cbs.length;
  };
  mods.forEach(box => {
    refreshMod(box);
    const cb = box.querySelector(".tree-mod-cb");
    cb.onchange = () => {
      box.querySelectorAll(".tree-post-cb").forEach(c => { c.checked = cb.checked; });
      refreshMod(box);
      updateSum();
    };
    box.querySelectorAll(".tree-post-cb").forEach(c => {
      c.onchange = () => { refreshMod(box); updateSum(); };
    });
    const toggle = box.querySelector(".tree-toggle");
    const head = box.querySelector(".tree-row.lv0");
    const flip = () => {
      const col = box.classList.toggle("collapsed");
      toggle.textContent = col ? "▸" : "▾";
    };
    toggle.onclick = (e) => { e.preventDefault(); e.stopPropagation(); flip(); };
    head.querySelector(".tree-name").onclick = (e) => { e.preventDefault(); flip(); };
  });
  function updateSum() {
    const total = Array.from(root.querySelectorAll(".tree-post-cb")).filter(c => c.checked).length;
    const sum = $("postSum");
    if (sum) {
      const names = Array.from(root.querySelectorAll(".tree-post-cb")).filter(c => c.checked)
        .map(c => c.closest(".tree-row").querySelector("b").textContent);
      sum.innerHTML = `已选 <b>${total}</b> 个岗位` + (names.length ? `：<span class="muted">${esc(names.join("、"))}</span>` : "");
    }
  }
  updateSum();
  return () => Array.from(root.querySelectorAll(".tree-post-cb")).filter(c => c.checked).map(c => c.value);
}

async function openStaffPosts(sid) {
  const st = S.boot.staff.find(s => String(s.id) === String(sid));
  if (!st) return;
  const before = (st.posts || []).slice();
  // 该行可能还有未点「保存信息」的行内修改：先收集，点「保存并生效」时一并提交，
  // 否则保存后重拉 bootstrap 会用数据库旧值把工号、姓名等编辑覆盖掉（回退 bug）。
  const rowGot = collectStaffRow(String(st.id));
  const rd = rowGot ? rowGot.data : null;
  const extra = {};
  const rowDiff = [];
  let rowMods = null;
  if (rd) {
    const stCode = st.code || "", stName = st.name || "", stTitle = st.title || "";
    if (rd.code && rd.code !== stCode) { extra.code = rd.code; rowDiff.push("工号 " + (stCode || "-") + "→" + rd.code); }
    if (rd.name && rd.name !== stName) { extra.name = rd.name; rowDiff.push("姓名 " + (stName || "-") + "→" + rd.name); }
    if ((rd.title || "") !== stTitle) { extra.title = rd.title || ""; rowDiff.push("资质 " + (stTitle || "-") + "→" + (rd.title || "-")); }
    if ((rd.is_third_party ? 1 : 0) !== (st.is_third_party ? 1 : 0)) { extra.is_third_party = rd.is_third_party ? 1 : 0; rowDiff.push("来源已改"); }
    if (!isNaN(rd.annual_leave_days) && rd.annual_leave_days >= 0 && rd.annual_leave_days <= 30
      && rd.annual_leave_days !== Number(st.annual_leave_days)) {
      extra.annual_leave_days = rd.annual_leave_days;
      rowDiff.push("年假 " + st.annual_leave_days + "→" + rd.annual_leave_days + "天");
    }
    if ((rd.hire_date || "") !== (st.hire_date || "")) { extra.hire_date = rd.hire_date; rowDiff.push("入职 " + (st.hire_date || "-") + "→" + (rd.hire_date || "-")); }
    if ((rd.active ? 1 : 0) !== (st.active ? 1 : 0)) { extra.active = rd.active ? 1 : 0; rowDiff.push("状态已改"); }
    if ((rd.modules || []).slice().sort().join(",") !== (st.modules || []).slice().sort().join(",")) {
      rowMods = (rd.modules || []).slice();
      rowDiff.push("归属模块已改");
    }
  }
  const html = `<p class="muted small">勾选药房复选框可整包选中该药房全部岗位；点药房名或 ▸ 可展开逐个勾选岗位。</p>`
    + (rowDiff.length
      ? `<p class="small" style="color:#b45309;background:#fff7e6;border:1px solid #f5d6a8;border-radius:6px;padding:6px 8px">本行还有 ${rowDiff.length} 项未点「保存信息」的改动：${rowDiff.join("；")}。点「保存并生效」会一并写入数据库。</p>`
      : "")
    + postTreeHTML(st)
    + `<p class="muted small" id="postSum" style="margin-top:8px"></p>`;
  const p = confirmDlg("维护胜任岗位 · " + ((rd && rd.name) || st.name), html, false);
  const body = $("modalBody");
  body.style.maxHeight = "56vh";
  body.style.overflowY = "auto";
  $("modalOk").textContent = "保存并生效";
  const getSel = bindPostTree(body, st);
  const ok = await p;
  body.style.maxHeight = "";
  body.style.overflowY = "";
  if (!ok) return;

  const sel = getSel();
  if (!sel.length) {
    // 岗位被全部取消但人员信息有改动：本次只写人员信息，不清空胜任岗位
    if (!rowDiff.length) return toast("至少为 " + ((rd && rd.name) || st.name) + " 勾选 1 个可胜任岗位", "bad");
    try {
      await api("/api/staff/" + st.id, { method: "POST", body: JSON.stringify(extra) });
      S.boot = await api("/api/bootstrap");
      renderStaff();
      if (typeof renderDashboard === "function") renderDashboard();
      return toast("本行 " + rowDiff.length + " 项人员信息已保存；胜任岗位未改动", "ok");
    } catch (e) {
      return toast("保存失败：" + e.message, "bad");
    }
  }
  // 归属模块只做“并集”补齐：勾选岗位所属药房自动纳入，原有手选的模块一律保留，不静默删改
  const baseMods = rowMods || (st.modules || []).slice();
  const selMods = Array.from(new Set(sel.map(postModuleOf))).sort();
  const mods = Array.from(new Set(baseMods.concat(selMods))).sort();
  const addedMods = selMods.filter(m => baseMods.indexOf(m) < 0);
  const added = sel.filter(c => before.indexOf(c) < 0);
  const removed = before.filter(c => sel.indexOf(c) < 0);
  if (!added.length && !removed.length && !rowDiff.length) {
    return toast("胜任岗位与人员信息都没有变化（当前仍是 " + before.length + " 个岗位），本次未写入数据库", "warn");
  }
  try {
    const r = await api("/api/staff/" + st.id, {
      method: "POST",
      body: JSON.stringify(Object.assign({ posts: sel, modules: mods }, extra)),
    });
    if (r && r.updated === false) {
      S.boot = await api("/api/bootstrap");
      renderStaff();
      return toast("后端判定本次无字段变化，未写入数据库", "warn");
    }
    const notes = [];
    if (added.length || removed.length) notes.push("胜任岗位已保存（" + sel.length + " 个）");
    if (addedMods.length) notes.push("归属模块同时加入 " + addedMods.map(m => modName[m] || m).join("、"));
    if (rowDiff.length) notes.push("本行 " + rowDiff.length + " 项人员信息一并写入");
    toast(notes.join("，") || "已保存", "ok");
    S.boot = await api("/api/bootstrap");
    renderStaff();
    if (typeof renderDashboard === "function") renderDashboard();
  } catch (e) {
    toast("保存失败：" + e.message, "bad");
  }
}

/* ---------------- 模拟排班 ---------------- */
/* 试算区间默认值：按当前日期动态取下月第一天 ~ 下月最后一天（不硬编码） */
function nextMonthRange() {
  const now = new Date();
  const y = now.getFullYear(), m = now.getMonth();
  const fmt = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  return {
    start: fmt(new Date(y, m + 1, 1)),        // 下月第一天（跨年由 Date 自动进位）
    end: fmt(new Date(y, m + 2, 0)),          // 下月最后一天
  };
}
function applySimDateDefaults() {
  const st = $("simStart"), en = $("simEnd");
  if (!st || !en || S.simDateInited) return;
  const r = nextMonthRange();
  st.value = r.start;
  en.value = r.end;
  S.simDateInited = true;
}

/* 参与滚班人数默认值 = 人员信息中在岗状态（active=1）的人数，唯一口径来自 /api/bootstrap 的 counts.staff_active */
function activeStaffCount() {
  const c = S.boot && S.boot.counts;
  if (c && typeof c.staff_active === "number") return c.staff_active;
  const list = (S.boot && S.boot.staff) || [];
  return list.filter(s => s && s.active).length;
}
function applyHeadcountDefault(force) {
  const el = $("simHeadcount");
  if (!el) return;
  const n = activeStaffCount();
  if (n <= 0) return;
  // 仅在“空值 / 仍是上次自动填入的值”时同步，避免覆盖用户手工输入
  if (force || !el.value || el.value === el.dataset.auto) {
    el.value = String(n);
    el.dataset.auto = String(n);
  }
}
function buildSimForm() {
  applySimDateDefaults();
  applyHeadcountDefault(true);
  const mods = S.boot.modules;
  $("simModules").innerHTML = mods.map(m => `
    <span class="chip ${m.enabled ? "on" : ""}" data-mc="${m.code}">${modName[m.code] || m.name}</span>`).join("");
  $("simModules").querySelectorAll("[data-mc]").forEach(c => {
    c.onclick = () => {
      const m = S.boot.modules.find(x => x.code === c.dataset.mc);
      if (!m.enabled) return toast("该药房尚未启用，请先在「药房岗位信息」页启用", "warn");
      c.classList.toggle("on");
    };
  });
  // 方案一：覆盖参数框的灰色提示 = 库内当前实际生效值（留空即按此值计算）
  applyParamActuals();
  // 方案三：请假条件开关与提示
  applySimLeaveHint();
}
$("btnSim").onclick = runSim;
async function runSim() {
  const dept = Array.from($("simModules").querySelectorAll(".chip.on")).map(c => c.dataset.mc);
  if (!dept.length) return toast("请至少选择一个已启用模块", "bad");
  const overrides = {};
  const map = { ovRest: "min_rest_days_per_year", ovHoliday: "legal_holiday_days", ovRatio: "weekend_inpatient_ratio", ovConsec: "max_consecutive_work_days" };
  Object.entries(map).forEach(([id, key]) => {
    const v = $(id).value.trim();
    if (v !== "") overrides[key] = $(id).type === "number" && key === "weekend_inpatient_ratio" ? parseFloat(v) : parseInt(v, 10);
  });
  const btn = $("btnSim");
  btn.disabled = true; btn.textContent = "计算中…";
  try {
    // 方案三：请假条件 —— 显式传入本次试算采用的请假区间（[] 表示本次不纳入请假）
    const leaves = await collectSimLeaves($("simStart").value, $("simEnd").value);
    const d = await api("/api/simulate", {
      method: "POST",
      body: JSON.stringify({
        start: $("simStart").value, end: $("simEnd").value,
        dept_codes: dept, headcount: parseInt($("simHeadcount").value, 10) || activeStaffCount() || 1,
        param_overrides: overrides,
        leaves: leaves
      })
    });
    S.sim = d.result;
    // 请假条件随结果快照保存，人工补位重算 / 发布 / 导出沿用同一口径
    S.simMeta = { id: d.sim_id, leaves: leaves, useLeaves: S.useLeaves };
    renderSim();
    toast("模拟完成，共 " + S.sim.summary.covered + " 个班次已覆盖", "ok");
  } catch (e) {
    toast(e.message, "bad");
  } finally {
    btn.disabled = false; btn.textContent = "运行模拟排班";
  }
}
/* 人员休息达标 · 排班考勤矩阵（版式对齐导出「排班表」：人员 / 应休天数 / 实休天数 + 日号列） */
function renderRestMatrix(r) { renderMatrix($("simRestMatrix"), r); }

/* 排班矩阵通用渲染：模拟排班 / 正式排班「版本明细」共用同一套版式与尾三列口径（版式同导出排班考勤表） */
function renderMatrix(tbl, r) {
  if (!tbl) return;
  const days = (r && r.daily) || [];
  const stats = (r && r.staff_stats) || [];
  if (!days.length) {
    tbl.innerHTML = `<thead><tr><th>人员</th><th>应休天数</th><th>实休天数</th>`
      + `<th>年假天数</th><th>剩余年假</th><th>本月多休天</th></tr></thead>`
      + `<tbody><tr><td colspan="6"><div class="empty">暂无数据</div></td></tr></tbody>`;
    return;
  }
  const multiMonth = new Set(days.map(d => String(d.day || "").slice(0, 7))).size > 1;
  const dayLabel = d => {
    const s = String(d.day || "");
    return multiMonth
      ? `${parseInt(s.slice(5, 7), 10)}/${parseInt(s.slice(8, 10), 10)}`
      : String(parseInt(s.slice(8, 10), 10));
  };
  const wdChar = w => {
    const s = String(w || "");
    return s.indexOf("周") === 0 ? s.slice(1, 2) : (s ? s.slice(0, 1) : "-");
  };
  const TYPE_CLS = { weekend: "mc-t-weekend", holiday: "mc-t-holiday", adjusted: "mc-t-adjusted" };
  const grid = new Map();
  ((r && r.assignments) || []).forEach(a => {
    const k = `${a.staff_code}|${a.day}`;
    const v = a.post_name || "";
    grid.set(k, grid.has(k) ? `${grid.get(k)}、${v}` : v);
  });
  const lastIdx = days.length - 1;
  // 请假（不在岗）：按人按日展开，格内写「年假/病假/事假」；同一人同日多段请假合并展示
  const LEAVE_NAME = { annual: "年假", sick: "病假", personal: "事假" };
  const leaveGrid = new Map();
  ((r && r.meta && r.meta.leaves) || []).forEach(x => {
    const code = String(x.staff_code || "");
    const s = String(x.start_date || ""), e = String(x.end_date || "");
    if (!code || !s || !e) return;
    const nm = x.leave_type_name || LEAVE_NAME[x.leave_type] || "请假";
    days.forEach(d => {
      const day = String(d.day || "");
      if (day < s || day > e) return;
      const k = `${code}|${day}`;
      const prev = leaveGrid.get(k);
      leaveGrid.set(k, prev ? (prev.indexOf(nm) >= 0 ? prev : `${prev}、${nm}`) : nm);
    });
  });
  const head1 = ['<th class="mc-freeze mc-c1" rowspan="2">人员</th>',
    '<th class="mc-freeze mc-c2" rowspan="2">应休天数</th>',
    '<th class="mc-freeze mc-c3" rowspan="2">实休天数</th>'];
  const head2 = [];
  days.forEach((d, i) => {
    const cls = `${TYPE_CLS[d.type] || ""}${i === lastIdx ? " mc-col-last" : ""}`;
    head1.push(`<th class="mc-day ${cls}">${esc(dayLabel(d))}</th>`);
    head2.push(`<th class="mc-day ${cls}">${esc(wdChar(d.weekday))}</th>`);
  });
  // 尾部三列：年假天数（额度）/ 剩余年假 / 本月多休天（原表头「本月休天数」）
  // 「请假天数」「结余天数」两列已按需求移除，不再渲染；导出排班表同步不出现这两列
  // 数值统一取后端 staff_stats 的同一套口径字段，导出与正式排班复用同源，前端不另算一遍
  head1.push('<th class="mc-tail mc-tail-c1" rowspan="2">年假天数</th>');
  head1.push('<th class="mc-tail mc-tail-c2" rowspan="2">剩余年假</th>');
  head1.push('<th class="mc-tail mc-tail-c3" rowspan="2">本月多休天</th>');
  const numCell = (cls, v, tip) =>
    `<td class="mc-tail ${cls}${Number(v) < 0 ? " neg" : ""}" title="${esc(tip)}"><span class="num">${Number.isFinite(Number(v)) ? Number(v) : 0}</span></td>`;
  const body = stats.map(s => {
    const tds = days.map((d, i) => {
      const v = grid.get(`${s.code}|${d.day}`);
      const lv = leaveGrid.get(`${s.code}|${d.day}`);
      const cls = `mc-cell${v ? "" : " mc-rest"}${lv ? " mc-leave" : ""} ${TYPE_CLS[d.type] || ""}${i === lastIdx ? " mc-col-last" : ""}`;
      const tip = `${s.name || s.code}｜${d.day}｜${lv ? "请假（不在岗）：" + lv : (v || "休")}`;
      const txt = lv || v || "休";
      return `<td class="${cls}" title="${esc(tip)}">${esc(txt)}</td>`;
    }).join("");
    const monthRest = Number.isFinite(Number(s.month_rest_days))
      ? Number(s.month_rest_days) : (Number(s.rest_days) - Number(s.required_rest));
    const annualRemain = Number.isFinite(Number(s.annual_leave_remaining))
      ? Number(s.annual_leave_remaining) : Number(s.annual_leave || 0);
    // 数据仍由后端 staff_stats 计算，只是不再渲染「请假天数」「结余天数」两列
    const tail = numCell("mc-tail-c1", s.annual_leave || 0, `${s.name || s.code}｜年假额度（人员档案）`)
      + numCell("mc-tail-c2", annualRemain,
        `${s.name || s.code}｜剩余年假 = 额度 ${s.annual_leave || 0} - 年假请假 ${s.leave_annual || 0}${Number(s.annual_leave_over || 0) > 0 ? "（已超额 " + s.annual_leave_over + " 天）" : ""}`)
      + numCell("mc-tail-c3", monthRest, `${s.name || s.code}｜本月多休天 = 实休 ${s.rest_days} - 应休 ${s.required_rest}（含请假）`);
    return `<tr><td class="mc-freeze mc-c1" title="${esc(s.code)}">${esc(s.name || s.code)}</td>`
      + `<td class="mc-freeze mc-c2"><span class="num">${s.required_rest}</span></td>`
      + `<td class="mc-freeze mc-c3"><span class="num">${s.rest_days}</span></td>${tds}${tail}</tr>`;
  }).join("");
  tbl.innerHTML = `<thead><tr>${head1.join("")}</tr><tr>${head2.join("")}</tr></thead><tbody>${body}</tbody>`;
  fitMatrixText(tbl);
}

/* 排班矩阵「缩小字体自动填充」：不换行、不省略号，字号自适应收缩到文字刚好完整显示 */
const MC_FIT_MIN = 6;      // 最小字号（px）
const MC_FIT_STEP = 0.5;   // 每次收缩步长（px）
const MC_FIT_GROUPS = [[".mc-c1", 11], ["td.mc-c2", 10], ["td.mc-c3", 10], ["td.mc-tail", 10], ["td.mc-cell", 10]];
function fitMatrixText(tbl) {
  const root = tbl || $("simRestMatrix");
  if (!root || !root.querySelectorAll) return;
  if (root.getBoundingClientRect().width < 10) return;  // 容器未显示时跳过，避免误判为全部溢出
  const pool = [];
  MC_FIT_GROUPS.forEach(([sel, base]) => {
    root.querySelectorAll(sel).forEach(el => {
      el.style.fontSize = base + "px";
      pool.push(el);
    });
  });
  let pending = pool;
  for (let pass = 0; pass < 14 && pending.length; pass++) {
    const need = pending.filter(el => el.scrollWidth > el.clientWidth + 0.5);
    if (!need.length) break;
    need.forEach(el => {
      const f = parseFloat(el.style.fontSize) || 10;
      el.style.fontSize = Math.max(MC_FIT_MIN, f - MC_FIT_STEP) + "px";
    });
    pending = need.filter(el => (parseFloat(el.style.fontSize) || 10) > MC_FIT_MIN);
  }
  // 已达最小字号仍放不下（如 5 个汉字的岗位名）：再逐级收紧字距，最多 -0.6px
  for (let ls = -0.1; ls >= -0.6; ls -= 0.1) {
    const need = pool.filter(el => el.scrollWidth > el.clientWidth + 0.5);
    if (!need.length) break;
    need.forEach(el => { el.style.letterSpacing = ls.toFixed(1) + "px"; });
  }
}
let _mcFitTimer = null;
window.addEventListener("resize", () => {
  if (_mcFitTimer) clearTimeout(_mcFitTimer);
  _mcFitTimer = setTimeout(() => fitMatrixText(), 120);
});
// 矩阵容器从隐藏切到可见（如切换标签页）时尺寸变化，重新适配字号
let _mcRO = null;
function bindMatrixFitObserver() {
  const wrap = document.querySelector(".mc-wrap");
  if (!wrap || _mcRO || typeof ResizeObserver === "undefined") return;
  _mcRO = new ResizeObserver(() => {
    if (_mcFitTimer) clearTimeout(_mcFitTimer);
    _mcFitTimer = setTimeout(() => fitMatrixText(), 120);
  });
  _mcRO.observe(wrap);
}

function renderSim() {
  const r = S.sim, s = r.summary;
  $("simResult").classList.remove("hidden");
  // 请假 KPI 与「真超休可释放」联动展示：请假不计入可释放，故口径同步在提示里说明
  const lvPeople = Number(s.leave_people || 0), lvDays = Number(s.leave_days_total || 0);
  $("simKpi").classList.toggle("leaves-on", true);
  $("simKpi").innerHTML = `
    <div class="kpi"><div class="k-label">需求班次</div><div class="k-val">${s.demand}</div>
      <div class="k-hint">${s.days} 天 · ${s.staff_count} 人滚班</div></div>
    <div class="kpi ok"><div class="k-label">已覆盖</div><div class="k-val">${s.covered}</div>
      <div class="k-hint">自动排班成功</div></div>
    <div class="kpi ${s.shortage ? "danger" : "ok"}"><div class="k-label">岗位缺口</div><div class="k-val">${s.shortage}</div>
      <div class="k-hint">需人工调剂或增编</div></div>
    <div class="kpi ${s.coverage_rate >= 95 ? "ok" : "warn"}"><div class="k-label">覆盖率</div>
      <div class="k-val">${s.coverage_rate}%</div>
      <div class="k-hint">已覆盖 / 需求</div></div>
    <div class="kpi ${s.rest_fail ? "danger" : "ok"}"><div class="k-label">休息达标</div>
      <div class="k-val">${s.rest_ok}/${s.rest_ok + s.rest_fail}</div>
      <div class="k-hint">年度最少休息 ${r.meta.params.min_rest_days_per_year} 天</div></div>
    <div class="kpi ${(s.true_over_rest_people || 0) ? "warn" : "ok"}"><div class="k-label">真超休可释放</div>
      <div class="k-val">${s.true_over_rest_total || 0}</div>
      <div class="k-hint">${s.true_over_rest_people || 0} 人可释放天 · 含口径超休 ${s.rest_over_people || 0} 人</div></div>
    <div class="kpi ${lvDays ? "leaves" : ""}"><div class="k-label">请假（不在岗）</div>
      <div class="k-val">${lvPeople} 人 / ${lvDays} 天</div>
      <div class="k-hint">年假 ${s.leave_annual_total || 0} · 病假 ${s.leave_sick_total || 0} · 事假 ${s.leave_personal_total || 0} 天；不排班、不计可释放</div></div>
    <div class="kpi ${s.violations ? "danger" : "ok"}"><div class="k-label">硬规则违规</div>
      <div class="k-val">${s.violations}</div><div class="k-hint">一人多岗 / 连上超限 / 夜班衔接</div></div>
    <div class="kpi warn"><div class="k-label">建议增编</div><div class="k-val">${s.suggest_add_staff}</div>
      <div class="k-hint">按人均可工作 ${s.avg_work_days} 天测算</div></div>`;

  const maxD = Math.max(...Object.values(r.by_module).map(v => v.demand), 1);
  $("simModulesCover").innerHTML = Object.entries(r.by_module).map(([m, v]) => `
    <div class="bar-item">
      <div class="bar-top"><span>${modName[m] || m}（${m}）</span>
        <span class="num">${v.covered}/${v.demand} · ${pct(v.covered, v.demand)}</span></div>
      <div class="bar-track"><div class="bar-fill ${v.gap ? "warn" : ""}" style="width:${(v.demand / maxD * 100).toFixed(1)}%"></div></div>
    </div>`).join("") || '<div class="empty">无数据</div>';

  // 缺口原因按“涉及人数”聚合：同一原因卡住多少人（按工号去重） + 命中多少条岗位缺口
  const rAgg = new Map();
  const rKey = t => String(t || "").split("（")[0];
  const rGet = t => {
    const k = rKey(t);
    let a = rAgg.get(k);
    if (!a) { a = { key: k, full: t, people: new Set(), personHits: 0, personTimes: 0, gaps: 0 }; rAgg.set(k, a); }
    return a;
  };
  r.shortages.forEach(x => {
    const bl = x.blockers && typeof x.blockers === "object" ? x.blockers : null;
    const hitKeys = new Set();
    (x.reason || "").split("；").forEach(t => { if (t.trim()) hitKeys.add(rKey(t)); });
    if (bl) Object.keys(bl).forEach(k => hitKeys.add(rKey(k)));
    hitKeys.forEach(k => { rGet(k).gaps += 1; });
    if (bl) {
      Object.entries(bl).forEach(([k, codes]) => {
        const a = rGet(k);
        if (!a.full || a.full.length < k.length) a.full = k;
        const list = Array.isArray(codes) ? codes : [];
        a.personTimes += list.length;
        list.forEach(c => a.people.add(String(c)));
      });
    } else {
      (x.reason || "").split("；").forEach(t => {
        const m = t.match(/（(\d+)人）/);
        if (m) rGet(t).personHits += Number(m[1]);
      });
    }
  });
  const fmtNum = v => (Math.abs(v - Math.round(v)) < 0.05 ? Math.round(v) : v.toFixed(1));
  const rList = [...rAgg.values()].map(a => ({
    ...a,
    peopleCnt: a.people.size,
    avg: a.gaps ? (a.personTimes || a.personHits) / a.gaps : 0,
  }));
  const rmax = Math.max(...rList.map(a => a.gaps), 1);
  $("simReasons").innerHTML = rList.sort((a, b) => b.gaps - a.gaps || b.peopleCnt - a.peopleCnt).map(a => `
    <div class="bar-item" title="${esc(a.full)}｜涉及 ${a.peopleCnt} 人（去重）">
      <div class="bar-top"><span>${esc(a.key)}</span><span class="num">${fmtNum(a.avg)} 人/次 · ${a.gaps} 条</span></div>
      <div class="bar-track"><div class="bar-fill ${a.key.includes("额度") || a.key.includes("已全部排满") ? "bad" : "warn"}"
        style="width:${(a.gaps / rmax * 100).toFixed(1)}%"></div></div>
    </div>`).join("") || '<div class="empty">无缺口</div>';

  renderRestMatrix(r);

  table($("simMonth"), ["月份", "需求", "已覆盖", "缺口", "覆盖率"],
    Object.entries(r.by_month).map(([m, v]) => [m, `<span class="num">${v.demand}</span>`,
      `<span class="num">${v.covered}</span>`,
      v.gap ? `<span class="tag bad num">${v.gap}</span>` : '<span class="tag ok">0</span>',
      pct(v.covered, v.demand)]));

  table($("simStaff"), ["姓名", "资质", "年假", "在岗天数", "应休", "工作", "休息", "真超休", "区间外", "人工补位", "核验", "周末班", "节假日班", "中班", "小夜", "大夜"],
    r.staff_stats.map(x => [esc(x.name || x.code), esc(x.title || "-"), `<span class="num">${x.annual_leave}</span>`,
      `<span class="num">${x.on_days}</span>`, `<span class="num">${x.required_rest}</span>`,
      `<span class="num">${x.work_days}</span>`, `<span class="num">${x.rest_days}</span>`,
      (x.true_over_rest > 0
        ? `<span class="tag warn num" title="超休 ${x.rest_over} 天，其中 ${x.out_scope_days} 天为区间外不在岗">${x.true_over_rest}</span>`
        : '<span class="muted num">0</span>'),
      `<span class="num muted" title="区间外不在岗天数，不算可释放">${x.out_scope_days || 0}</span>`,
      (x.manual_days ? `<span class="tag ok num">${x.manual_days}</span>` : '<span class="muted num">0</span>'),
      x.ok ? '<span class="tag ok">达标</span>' : '<span class="tag bad">未达标</span>',
      `<span class="num">${x.weekend_work}</span>`, `<span class="num">${x.holiday_work}</span>`,
      `<span class="num">${x.mid_work || 0}</span>`, `<span class="num">${x.evening_work}</span>`,
      `<span class="num">${x.night_work}</span>`]));

  table($("simAlerts"), ["工号", "年假天数", "测算可休", "应休", "缺口", "建议处理"],
    r.alerts.map(a => [esc(a.name), `<span class="num">${a.annual_leave}</span>`,
      `<span class="num">${a.expected_rest}</span>`, `<span class="num">${a.required_rest}</span>`,
      `<span class="tag bad num">${a.gap}</span>`, `<span class="muted">${esc(a.suggest)}</span>`]));

  const gaps = r.shortages;
  $("gapCount").textContent = `共 ${gaps.length} 条，显示前 250 条`;
  const fillCell = x => {
    const cs = x.fill_candidates || [];
    if (!cs.length) return '<span class="muted small">无可补位人员</span>';
    return cs.map(c => `<span class="tag ${c.mode === "release" ? "ok" : "warn"}" title="${esc((c.soft || []).join("；"))}">${esc(c.name)}${c.mode === "release" ? "｜剩余可排" + c.spare_days + "天" : "｜挤占应休"}</span>`).join(" ");
  };
  table($("simGap"), ["日期", "星期", "类型", "模块", "岗位", "班次", "缺口原因", "建议", "可补位人员", "操作"],
    gaps.slice(0, 250).map((x, i) => [esc(x.day), esc(x.weekday),
      `<span class="tag ${x.day_type_name === "法定节假日" ? "warn" : "gray"}">${esc(x.day_type_name)}</span>`,
      modName[x.module] || x.module,
      esc(x.post_name) + (x.from_rule ? ' <span class="tag warn">节假日规则</span>' : "")
        + (x.rotation_blocked ? ' <span class="tag bad">轮转拦截</span>' : ""),
      `<span class="muted small">${esc(x.time)}</span>`,
      `<span class="muted fold1" title="${esc(x.reason)}">${esc(x.reason)}</span>`, `<span class="muted small fold1" title="${esc(x.suggest)}">${esc(x.suggest)}</span>`,
      fillCell(x),
      ((x.fill_candidates || []).length
        ? `<button class="btn sm" data-fill="${i}">补位</button>`
        : '<span class="muted small">—</span>')]),
    () => "gap-row");
  $("simGap").querySelectorAll("button[data-fill]").forEach(b => {
    b.onclick = () => openFillDialog(gaps[Number(b.dataset.fill)]);
  });

  const daily = r.daily;
  table($("simDaily"), ["日期", "星期", "类型", "需求", "已覆盖", "缺口", "在岗人数", "操作"],
    daily.slice(0, 366).map(x => [esc(x.day), esc(x.weekday),
      `<span class="tag ${x.type === "holiday" ? "warn" : x.type === "weekend" ? "gray" : ""}">${esc(x.day_type_name)}</span>` +
        (x.holiday_seq ? ` <span class="muted small">第${x.holiday_seq}/${x.holiday_total}天</span>` : ""),
      `<span class="num">${x.demand}</span>`, `<span class="num">${x.covered}</span>`,
      x.gap ? `<span class="tag bad num">${x.gap}</span>` : '<span class="tag ok">0</span>',
      `<span class="num">${x.on_duty}</span>`,
      `<button class="btn sm" data-day="${x.day}">查看</button>`]),
    x => x.gap ? "gap-row" : "");
  $("simDaily").querySelectorAll("button[data-day]").forEach(b => { b.onclick = () => showDay(b.dataset.day); });

  $("simStamp").textContent = `试算编号 ${S.simMeta.id} · 生成时间 ${r.meta.generated_at}`;
  renderRotationSummary(r);
}
function renderRotationSummary(r) {
  const card = $("rotSummaryCard");
  const rot = r && r.rotation;
  if (!rot) { card.classList.add("hidden"); return; }
  card.classList.remove("hidden");
  const fl = rot.first_last || {};
  $("rotSumBadges").innerHTML =
    `<span class="tag ${rot.hard ? "bad" : "warn"}">${rot.hard ? "硬排顺序（强制推进）" : "软偏好（推荐顺序）"}</span>`
    + `<span class="tag gray">部门链：${(rot.chain || []).map(c => esc(c.name)).join(" → ") || "未配置"}</span>`;
  $("rotSumKpi").innerHTML = `
    <div class="kpi ${rot.violations ? "warn" : "ok"}"><div class="k-label">顺序违规次数</div>
      <div class="k-val">${rot.violations}</div><div class="k-hint">回退/越级累计（软偏好仅参考）</div></div>
    <div class="kpi ${rot.hard && rot.hard_blocked ? "danger" : ""}"><div class="k-label">硬排拦截</div>
      <div class="k-val">${rot.hard_blocked || 0}</div><div class="k-hint">被顺序挡住的候选人次</div></div>
    <div class="kpi"><div class="k-label">首班命中率</div><div class="k-val">${fl.first_rate || 0}%</div>
      <div class="k-hint">入部门首班命中 / 涉链 ${fl.people || 0} 人次</div></div>
    <div class="kpi"><div class="k-label">末班命中率</div><div class="k-val">${fl.last_rate || 0}%</div>
      <div class="k-hint">出部门末班命中</div></div>`;
  table($("rotSumDept"), ["部门", "链序", "班次数", "涉及人数", "首班", "末班", "首班命中", "末班命中"],
    (rot.dept_stats || []).map((d, i) => [esc(d.name), `<span class="num">${i + 1}</span>`,
      `<span class="num">${d.assignments}</span>`, `<span class="num">${d.staff_count}</span>`,
      esc(d.first_post_name || d.first_post || "—"), esc(d.last_post_name || d.last_post || "—"),
      `<span class="num">${d.first_hit}</span>`, `<span class="num">${d.last_hit}</span>`]));
  table($("rotSumStaff"), ["工号", "姓名", "当前所在部门", "链序位置"],
    (rot.staff || []).map(x => [esc(x.code), esc(x.name), esc(x.dept_name || "—"),
      `<span class="num">${x.dept_index >= 0 ? x.dept_index + 1 : "—"}</span>`]));
}
async function openFillDialog(x) {
  const cs = x.fill_candidates || [];
  if (!cs.length) { toast("该缺口没有可补位人员：需调整可上班星期/资质规则或增配人员", "bad"); return; }
  if (!S.simMeta || !S.simMeta.id) { toast("请先运行模拟排班", "bad"); return; }
  $("modalCancel").classList.remove("hidden");
  const opts = cs.map(c => `<option value="${esc(c.code)}">${esc(c.name)}（${esc(c.title || "无资质")}）· `
    + `${c.mode === "release" ? "剩余可排 " + c.spare_days + " 天，补位不违反应休" : "已无余量，补位将挤占应休"}`
    + `${(c.soft || []).length ? " · " + esc(c.soft.join("；")) : ""}</option>`).join("");
  const html = `<div class="muted small">缺口：${esc(x.day)} ${esc(x.weekday)} · ${esc(x.post_name)}（${esc(x.time)}）· ${modName[x.module] || x.module}</div>`
    + `<div style="margin:10px 0 6px"><span class="muted small">补位人员</span></div>`
    + `<select id="fillSel" class="input">${opts}</select>`
    + `<div class="muted small" style="margin-top:10px">补位后会重算整段排班，并核验一人多岗 / 连续上班上限 / 夜班强制休息等硬约束；`
    + `仅年度额度、进度控制、月度休息下限这类额度型限制可被突破，突破时会给出提示。</div>`;
  let picked = cs[0].code;
  const p = confirmDlg("人工补位", html);
  const sel = $("fillSel");
  if (sel) sel.onchange = () => { picked = sel.value; };
  const ok = await p;
  if (!ok) return;
  try {
    const d = await api(`/api/simulate/${S.simMeta.id}/assign`, {
      method: "POST",
      body: JSON.stringify({ day: x.day, post_code: x.post_code, staff_code: picked, confirm: true })
    });
    S.sim = d.result; S.simMeta = { id: d.sim_id };
    renderSim();
    const man = d.result.manual || {};
    const rej = (man.rejects || []).find(z => z.day === x.day && z.post_code === x.post_code);
    if (rej) { toast("补位未生效：" + rej.reason, "bad"); return; }
    const done = (man.fills || []).find(z => z.day === x.day && z.post_code === x.post_code);
    const warn = done && (done.warnings || []).length ? "（" + done.warnings.join("；") + "）" : "";
    toast("已补位：" + x.day + " " + x.post_name + " → " + (done ? done.staff_name : picked) + warn, "ok");
  } catch (e) {
    toast(e.message, "bad");
  }
}

function showDay(day) {
  const list = S.sim.assignments.filter(a => a.day === day);
  if (!list.length) return infoDlg(day + " 当日无排班", '<div class="empty">该日无岗位需求</div>');
  const rows = list.map(a => `<tr><td>${modName[a.module] || a.module}</td><td>${esc(a.post_name)}</td>
    <td class="muted small">${esc(a.time)}</td><td>${shiftName[a.shift_kind] || a.shift_kind}</td>
    <td><b>${esc(a.staff_name)}</b></td></tr>`).join("");
  infoDlg(day + " 岗位分配（" + list.length + " 岗）",
    `<div class="table-wrap"><table><thead><tr><th>模块</th><th>岗位</th><th>班次时间</th><th>班型</th><th>人员</th></tr></thead>
     <tbody>${rows}</tbody></table></div>`);
}
$("btnExport").onclick = async () => {
  if (!S.sim) return;
  try {
    const d = await api("/api/export", { method: "POST", body: JSON.stringify({ sim_id: S.simMeta.id, type: "result" }) });
    toast("已导出：" + d.path, "ok");
    window.open(d.url, "_blank");
  } catch (e) { toast(e.message, "bad"); }
};
$("btnPublish").onclick = async () => {
  if (!S.sim) return;
  const s = S.sim.summary;
  const ok = await confirmDlg("转为正式排班",
    `试算编号：<b>${S.simMeta.id}</b><br>区间：${S.sim.meta.start} ~ ${S.sim.meta.end}<br>
     覆盖：${s.covered} / ${s.demand}（缺口 ${s.shortage}）<br>
     <div class="warnline">转为正式排班后将生成正式版本并写入班次记录，请确认缺口已人工调剂或已知情。</div>`, true);
  if (!ok) return;
  try {
    const d = await api("/api/publish", { method: "POST", body: JSON.stringify({ sim_id: S.simMeta.id, confirm: true }) });
    toast("已生成正式排班版本 #" + d.run_id, "ok");
    switchView("runs");
  } catch (e) { toast(e.message, "bad"); }
};

/* ---------------- 正式排班 ---------------- */
async function loadRuns() {
  const d = await api("/api/runs");
  if (!d.items.length) {
    $("runsTable").innerHTML = '<tbody><tr><td><div class="empty">暂无正式排班版本，请先在「模拟排班」试算并发布</div></td></tr></tbody>';
    $("runDetailCard").classList.add("hidden");
    return;
  }
  const stTag = (s) => s === "published" ? '<span class="tag ok">已发布</span>'
    : s === "void" ? '<span class="tag gray">已作废</span>' : `<span class="tag">${esc(s)}</span>`;
  table($("runsTable"), ["版本", "标题", "区间", "模块", "人数", "状态", "发布时间", "操作"],
    d.items.map(r => ["#" + r.id, esc(r.title), `${r.start} ~ ${r.end}`,
      JSON.parse(r.dept_codes || "[]").map(m => modName[m] || m).join("、"),
      `<span class="num">${r.staff_count}</span>`,
      stTag(r.status), esc(r.published_at),
      `<button class="btn sm" data-run="${r.id}">查看明细</button>` +
      (r.status === "published" ? ` <button class="btn sm danger" data-void="${r.id}">作废</button>` : "")]));
  $("runsTable").querySelectorAll("button[data-run]").forEach(b => { b.onclick = () => loadRunDetail(b.dataset.run); });
  $("runsTable").querySelectorAll("button[data-void]").forEach(b => { b.onclick = () => voidRun(b.dataset.void); });
}
async function voidRun(rid) {
  const ok = await confirmDlg("作废正式排班版本",
    `版本：<b>#${rid}</b><br>变更：已发布 → 已作废<br>
     <div class="warnline">影响：作废仅改变版本状态，<b>不删除</b>已生成的班次数据；历史班次与操作留痕全部保留，可随时追溯。</div>`,
    true);
  if (!ok) return;
  try {
    await api("/api/runs/" + rid + "/void",
      { method: "POST", body: JSON.stringify({ confirm: true, reason: "界面操作作废" }) });
    toast("版本 #" + rid + " 已作废", "ok");
    loadRuns();
    if (typeof loadAudit === "function") loadAudit();
  } catch (e) { toast(e.message, "bad"); }
}
async function loadRunDetail(rid) {
  const d = await api("/api/runs/" + rid);
  $("runDetailCard").classList.remove("hidden");
  const run = d.run || {};
  const stats = d.staff_stats || [];
  const days = d.daily || [];
  $("runDetailTitle").textContent =
    `版本 #${rid} · ${run.title || ""} · ${stats.length} 人 · ${(d.items || []).length} 条班次`
    + (d.stats_calculated ? " · 历史版本，统计按当前人员档案补算" : "")
    + (d.leaves_from === "current" ? " · 请假按当前请假登记补算" : "");
  // 版式与模拟排班矩阵同一套实现（人员 × 日期 + 尾三列），数据取版本发布时落库的统计快照；
  // 请假（不在岗）格内文字同模拟排班口径：年假 / 病假 / 事假，取版本快照的 meta.leaves
  renderMatrix($("runDetailTable"), { daily: days, staff_stats: stats,
    assignments: d.items || [], meta: { leaves: d.leaves || [] } });
}

/* ---------------- 留痕 ---------------- */
async function loadAudit() {
  const d = await api("/api/audit");
  table($("auditTable"), ["时间", "操作", "对象", "说明", "操作人"],
    d.items.map(a => [esc(a.created_at), `<span class="tag">${esc(a.action)}</span>`, esc(a.target),
      `<span class="muted">${esc(a.detail)}</span>`, esc(a.operator)]));
}

/* ---------------- 导出 ---------------- */
$("btnStaffExport").onclick = async () => {
  try {
    const d = await api("/api/export", { method: "POST", body: JSON.stringify({ type: "staff" }) });
    toast("已导出人员年假调整表", "ok");
    window.open(d.url, "_blank");
  } catch (e) { toast(e.message, "bad"); }
};

/* ---------------- 绑定 ---------------- */
document.querySelectorAll(".nav-item").forEach(b => { b.onclick = () => switchView(b.dataset.view); });
boot().catch(e => toast("初始化失败：" + e.message, "bad"));

/* ---------------- 药房岗位维护 ---------------- */
const POST_KINDS = [["day", "白班"], ["mid", "中班"], ["evening", "小夜"], ["night", "大夜"]];
const POST_CTX = { module: null, rows: [] };
let POST_SEQ = 0;

function postModuleName(code) {
  const m = ((S.boot && S.boot.modules) || []).find(x => x.code === code);
  if (!m) return code;
  return (typeof modName !== "undefined" && modName[code]) || m.name || code;
}

async function openPostEditor(code) {
  try {
    const d = await api("/api/modules/" + code + "/posts");
    POST_CTX.module = code;
    POST_CTX.rows = (d.posts || []).map(p => Object.assign({}, p, { _key: "p" + (++POST_SEQ) }));
    $("postTitle").textContent = postModuleName(code) + " · 岗位维护";
    $("postHint").textContent = "共 " + POST_CTX.rows.length + " 个岗位";
    renderPostTable();
    $("postCard").classList.remove("hidden");
    $("postCard").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (e) {
    toast("读取岗位失败：" + e.message, "bad");
  }
}

function renderPostTable() {
  const head = '<thead><tr><th style="width:60px">序号</th><th style="width:150px">岗位名称</th>'
    + '<th style="width:200px">工作时间</th><th style="width:130px">可排班星期</th><th style="width:110px">班次类型</th>'
    + '<th>岗位工作内容</th><th style="width:170px">任职资质</th><th style="width:72px">操作</th></tr></thead>';
  const body = POST_CTX.rows.map((r, i) => `
    <tr data-idx="${i}">
      <td class="muted">${i + 1}<div class="muted small">${esc(r.code || "新岗位")}</div></td>
      <td><input class="cell-input" data-f="name" value="${esc(r.name)}" placeholder="如 门诊核对1"></td>
      <td><input class="cell-input" data-f="time" value="${esc(r.time)}" placeholder="如 8:00-12:00,14:00-17:00"></td>
      <td><button class="btn sm ghost" data-wd="${i}" title="维护可排班星期与节假日">${esc(wdLabel(r.work_weekdays, r.holiday_off))}</button></td>
      <td><select class="cell-input" data-f="shift_kind">${POST_KINDS.map(([v, t]) =>
        `<option value="${v}" ${r.shift_kind === v ? "selected" : ""}>${t}</option>`).join("")}</select></td>
      <td><textarea class="cell-input" data-f="work_content" rows="2" placeholder="填写本岗位工作内容">${esc(r.work_content)}</textarea></td>
      <td><input class="cell-input" data-f="allowed_titles" value="${esc(r.allowed_titles || "")}" placeholder="不填=不限，如 副主任药师,主管药师"></td>
      <td><button class="btn sm danger" data-del="${i}">删除</button></td>
    </tr>`).join("");
  $("postTable").innerHTML = head + "<tbody>" + body + "</tbody>";
  $("postTable").querySelectorAll("[data-f]").forEach(el => {
    el.oninput = el.onchange = () => {
      const idx = parseInt(el.closest("tr").dataset.idx, 10);
      POST_CTX.rows[idx][el.dataset.f] = el.value;
    };
  });
  $("postTable").querySelectorAll("button[data-wd]").forEach(b => {
    b.onclick = async () => {
      const idx = parseInt(b.dataset.wd, 10);
      const r = POST_CTX.rows[idx];
      const got = await dayRuleDlg("岗位可排班星期 / 节假日",
        r.work_weekdays, r.holiday_off, "法定节假日不设岗（当日无需求）");
      if (!got) return;
      POST_CTX.rows[idx].work_weekdays = got.wd;
      POST_CTX.rows[idx].holiday_off = got.holidayOff;
      b.textContent = wdLabel(got.wd, got.holidayOff);
    };
  });
  $("postTable").querySelectorAll("button[data-del]").forEach(b => {
    b.onclick = () => {
      const idx = parseInt(b.dataset.del, 10);
      const nm = POST_CTX.rows[idx].name || ("第 " + (idx + 1) + " 行岗位");
      POST_CTX.rows.splice(idx, 1);
      renderPostTable();
      $("postHint").textContent = "已移除「" + nm + "」，共 " + POST_CTX.rows.length + " 个岗位（保存后生效）";
    };
  });
}

function addPostRow() {
  POST_CTX.rows.push({ code: "", name: "", time: "", shift_kind: "day", work_content: "", work_weekdays: "", holiday_off: 0, allowed_titles: "", _key: "n" + (++POST_SEQ) });
  renderPostTable();
  const trs = $("postTable").querySelectorAll("tbody tr");
  const last = trs[trs.length - 1];
  if (last) {
    const inp = last.querySelector('input[data-f="name"]');
    if (inp) inp.focus();
  }
  $("postHint").textContent = "已新增 1 行，共 " + POST_CTX.rows.length + " 个岗位（保存后生效）";
}

async function savePosts() {
  const code = POST_CTX.module;
  if (!code) return;
  const rows = POST_CTX.rows.map(r => ({
    code: r.code || "",
    name: (r.name || "").trim(),
    time: (r.time || "").trim(),
    shift_kind: r.shift_kind || "day",
    work_content: (r.work_content || "").trim(),
    work_weekdays: wdOf(r.work_weekdays),
    holiday_off: r.holiday_off ? 1 : 0,
    allowed_titles: (r.allowed_titles || "").trim(),
  }));
  if (!rows.length) { toast("每个药房至少保留 1 个岗位", "bad"); return; }
  const emptyIdx = rows.findIndex(r => !r.name);
  if (emptyIdx >= 0) { toast("第 " + (emptyIdx + 1) + " 行岗位名称不能为空", "bad"); return; }

  const oldRows = ((S.boot.posts || {})[code] || []);
  const newCodes = new Set(rows.map(r => r.code).filter(Boolean));
  const added = rows.filter(r => !r.code).length;
  const removed = oldRows.filter(p => !newCodes.has(p.code)).map(p => p.name);
  const changed = rows.filter(r => {
    const o = oldRows.find(x => x.code === r.code);
    if (!o) return false;
    return (o.name || "") !== r.name || (o.time || "") !== r.time
      || (o.shift_kind || "day") !== r.shift_kind || (o.work_content || "") !== r.work_content
      || wdOf(o.work_weekdays) !== wdOf(r.work_weekdays) || (!!o.holiday_off) !== (!!r.holiday_off)
      || (o.allowed_titles || "").trim() !== r.allowed_titles;
  }).length;
  const wdChanged = rows.reduce((acc, r) => {
    const o = oldRows.find(x => x.code === r.code);
    if (!o) return acc;
    const before = wdLabel(o.work_weekdays, o.holiday_off);
    const after = wdLabel(r.work_weekdays, r.holiday_off);
    if (before !== after) acc.push(r.name + "：" + before + " → " + after);
    return acc;
  }, []);
  const html = "<p>药房：<b>" + esc(postModuleName(code)) + "</b></p>"
    + "<p>岗位数量：" + oldRows.length + " 个 → <b>" + rows.length + " 个</b>（每岗每日需 1 人）</p>"
    + "<p>新增 " + added + " 个，修改 " + changed + " 个，删除 "
    + (removed.length ? removed.length + " 个（" + esc(removed.join("、")) + "）" : "0 个") + "</p>"
    + (wdChanged.length ? "<p>可排班星期变更：" + wdChanged.map(esc).join("；") + "</p>" : "")
    + '<p class="muted small">保存后立即生效，并按当前试算条件重新计算模拟排班数据。</p>';
  if (!(await confirmDlg("确认保存岗位配置", html, false))) return;

  try {
    const d = await api("/api/modules/" + code + "/posts", {
      method: "POST",
      body: JSON.stringify({ posts: rows, reason: "药房岗位维护" }),
    });
    S.boot.posts = S.boot.posts || {};
    S.boot.posts[code] = d.posts || [];
    S.boot.post_count = Object.keys(S.boot.posts).reduce((a, k) => a + (S.boot.posts[k] || []).length, 0);
    POST_CTX.rows = (d.posts || []).map(p => Object.assign({}, p, { _key: "p" + (++POST_SEQ) }));
    renderPostTable();
    $("postHint").textContent = "已保存，共 " + POST_CTX.rows.length + " 个岗位";
    renderModules();
    if (typeof renderDashboard === "function") renderDashboard();
    toast("岗位配置已保存", "ok");
    await recomputeSim();
  } catch (e) {
    toast("保存失败：" + e.message, "bad");
  }
}

async function recomputeSim() {
  const box = $("simModules");
  const depts = box ? Array.from(box.querySelectorAll(".chip.on")).map(c => c.dataset.mc) : [];
  if (!depts.length) {
    toast("岗位已保存。请在模拟排班中选定参与模块后再试算", "");
    return;
  }
  try {
    const leaves = (S.simMeta && S.simMeta.leaves) || [];
    const d = await api("/api/simulate", {
      method: "POST",
      body: JSON.stringify({
        start: $("simStart").value,
        end: $("simEnd").value,
        dept_codes: depts,
        headcount: parseInt($("simHeadcount").value, 10) || activeStaffCount() || 1,
        param_overrides: {},
        leaves: leaves,
      }),
    });
    S.sim = d.result;
    S.simMeta = { id: d.sim_id, leaves: leaves, useLeaves: !!(S.simMeta && S.simMeta.useLeaves) };
    switchView("sim");
    renderSim();
    toast("模拟排班已按最新岗位重新计算", "ok");
  } catch (e) {
    toast("岗位已保存，但重新试算失败：" + e.message, "bad");
  }
}

if ($("btnAddPost")) $("btnAddPost").onclick = addPostRow;
if ($("btnSavePosts")) $("btnSavePosts").onclick = savePosts;
if ($("btnCancelPosts")) $("btnCancelPosts").onclick = () => {
  $("postCard").classList.add("hidden");
  POST_CTX.module = null;
  POST_CTX.rows = [];
};
/* ---------------- 排班日历与节假日岗位规则 ---------------- */
const CAL = { year: null, items: [], rules: [], preview: [], years: [] };
const CAL_TYPE_NAME = { holiday: "节假日", adjusted: "调休上班日", weekend: "周末", workday: "工作日" };

function calYearFill(years, cur) {
  const set = new Set((years || []).concat(cur ? [cur] : []));
  if (!set.size) set.add(2027);
  const arr = Array.from(set).sort((a, b) => a - b);
  $("calYear").innerHTML = arr
    .map(y => '<option value="' + y + '"' + (y === cur ? " selected" : "") + ">" + y + " 年</option>")
    .join("");
}

async function loadCalendar(year) {
  const y = year || CAL.year || (($("calYear") && $("calYear").value) ? parseInt($("calYear").value, 10) : 0);
  try {
    const d = await api("/api/calendar" + (y ? "?year=" + y : ""));
    CAL.year = d.year;
    CAL.items = d.items || [];
    CAL.rules = d.rules || [];
    CAL.years = d.years || [];
    calYearFill(d.years, d.year);
    renderCalendarHead(d);
    renderCalendarTable();
    renderRuleTable();
  } catch (e) {
    toast("日历加载失败：" + e.message, "bad");
  }
}

function renderCalendarHead(d) {
  const hol = CAL.items.filter(x => x.type === "holiday").length;
  const adj = CAL.items.filter(x => x.type === "adjusted").length;
  const st = $("calStatus");
  st.className = "pill" + (d.has_calendar ? "" : " bad");
  st.textContent = d.has_calendar
    ? d.year + " 年已导入：节假日 " + hol + " 天 · 调休上班 " + adj + " 天"
    : d.year + " 年尚未导入日历";
  $("calCount").textContent = "全年 " + CAL.items.length + " 天，其中法定节假日 " + hol + " 天、调休上班 " + adj + " 天";
}

function renderCalendarTable() {
  const rows = CAL.items.map(x => [
    esc(x.day),
    esc(x.weekday || ""),
    esc(CAL_TYPE_NAME[x.type] || x.type),
    esc(x.note || ""),
    esc(x.holiday_key || "—"),
    x.holiday_key ? ("第 " + x.holiday_seq + " / " + x.holiday_total + " 天") : "—",
  ]);
  table($("calTable"), ["日期", "星期", "类型", "名称", "节日归组", "节日序位"], rows,
    r => (r[2] === "节假日" ? "row-holiday" : ""));
}

function renderRuleTable() {
  const rows = (CAL.rules || []).map(r => [
    esc(r.holiday_key || "全部节日"),
    esc(modName[r.module] || r.module),
    esc(r.post_name || r.post_code),
    esc(r.day_scope_text || r.day_scope),
    esc(r.staff_count),
    esc(r.note || ""),
    '<button class="btn mini" data-rule-edit="' + r.id + '">编辑</button>' +
    '<button class="btn mini danger" data-rule-del="' + r.id + '">删除</button>',
  ]);
  table($("ruleTable"), ["节日", "模块", "岗位", "规则范围", "人数", "备注", "操作"], rows);
  $("ruleTable").querySelectorAll("[data-rule-edit]").forEach(b => {
    b.onclick = () => {
      const r = (CAL.rules || []).find(x => String(x.id) === b.dataset.ruleEdit);
      if (r) ruleDlg(r);
    };
  });
  $("ruleTable").querySelectorAll("[data-rule-del]").forEach(b => {
    b.onclick = () => delRule(b.dataset.ruleDel);
  });
  $("ruleHint").textContent = "当前年度共 " + (CAL.rules || []).length + " 条规则，仅对所选年度法定节假日生效";
}

function rulePostOptions(mod, code) {
  const posts = ((S.boot && S.boot.posts) || {})[mod] || [];
  return posts.map(p => '<option value="' + esc(p.code) + '"' + (p.code === code ? " selected" : "") + ">" +
    esc(p.name) + "（" + esc(p.code) + "）</option>").join("");
}

function ruleDlg(rule) {
  const cur = rule || {};
  const keys = [];
  CAL.items.forEach(x => { if (x.holiday_key && keys.indexOf(x.holiday_key) < 0) keys.push(x.holiday_key); });
  const mods = ((S.boot && S.boot.modules) || []).map(m => m.code);
  if (!mods.length) { toast("尚未加载药房模块，请稍后再试", "bad"); return; }
  const curMod = cur.module || mods[0];
  const scope = String(cur.day_scope || "seq:1");
  const kind = scope.indexOf("date") === 0 ? "date" : "seq";
  let seqA = "1", seqB = "1", dateA = CAL.year + "-10-01", dateB = CAL.year + "-10-01";
  const body = scope.slice(scope.indexOf(":") + 1);
  if (kind === "date") {
    const p = body.split("~");
    dateA = p[0] || dateA;
    dateB = p[1] || dateA;
  } else {
    const p = body.split("-");
    seqA = p[0] || "1";
    seqB = p[1] || seqA;
  }
  const keyOpts = ['<option value="">全部节日（按规则范围匹配）</option>'].concat(
    keys.map(k => '<option value="' + esc(k) + '"' + (k === cur.holiday_key ? " selected" : "") + ">" + esc(k) + "</option>")
  ).join("");
  const modOpts = mods.map(m => '<option value="' + esc(m) + '"' + (m === curMod ? " selected" : "") + ">" +
    esc(modName[m] || m) + "</option>").join("");

  const html =
    '<div class="rule-form">' +
      '<label>节日<select id="ruleKey">' + keyOpts + "</select></label>" +
      '<label>模块<select id="ruleMod">' + modOpts + "</select></label>" +
      '<label>岗位<select id="rulePost">' + rulePostOptions(curMod, cur.post_code) + "</select></label>" +
      '<label>规则范围<select id="ruleKind">' +
        '<option value="seq"' + (kind === "seq" ? " selected" : "") + ">节日第 N 天</option>" +
        '<option value="date"' + (kind === "date" ? " selected" : "") + ">具体日期</option>" +
      "</select></label>" +
      '<div id="ruleSeqBox" class="rule-row' + (kind === "seq" ? "" : " hidden") + '">' +
        '<label>起始第几天<input type="number" id="ruleSeqA" min="1" max="40" value="' + esc(seqA) + '"></label>' +
        '<label>结束第几天<input type="number" id="ruleSeqB" min="1" max="40" value="' + esc(seqB) + '"></label>' +
      "</div>" +
      '<div id="ruleDateBox" class="rule-row' + (kind === "date" ? "" : " hidden") + '">' +
        '<label>起始日期<input type="date" id="ruleDateA" value="' + esc(dateA) + '"></label>' +
        '<label>结束日期<input type="date" id="ruleDateB" value="' + esc(dateB) + '"></label>' +
      "</div>" +
      '<label>每岗每日人数<input type="number" id="ruleCount" min="1" max="50" value="' + esc(cur.staff_count || 1) + '"></label>' +
      '<label>备注<input type="text" id="ruleNote" value="' + esc(cur.note || "") + '" placeholder="如：长假后半段门诊加班岗"></label>' +
    "</div>" +
    '<div class="muted small" style="margin-top:10px">示例：春节第 4—7 天门诊开放 1 个岗位，即选「节日第 N 天」并填 4 至 7。命中规则的岗位不受门诊「节假日不开放」限制，也不受岗位节假日休息开关限制。</div>';

  confirmDlg(rule ? "编辑节假日岗位规则" : "新增节假日岗位规则", html, false).then(async (ok) => {
    if (!ok) return;
    const useKind = $("ruleKind").value;
    const payload = {
      year: CAL.year,
      holiday_key: $("ruleKey").value,
      module: $("ruleMod").value,
      post_code: $("rulePost").value,
      scope_kind: useKind,
      staff_count: parseInt($("ruleCount").value, 10) || 1,
      note: $("ruleNote").value.trim(),
      open: 1,
    };
    if (rule && rule.id) payload.id = rule.id;
    if (useKind === "seq") {
      payload.scope_start = $("ruleSeqA").value;
      payload.scope_end = $("ruleSeqB").value || $("ruleSeqA").value;
    } else {
      payload.scope_start = $("ruleDateA").value;
      payload.scope_end = $("ruleDateB").value || $("ruleDateA").value;
    }
    if (!payload.post_code) { toast("请选择岗位", "bad"); return; }
    if (!payload.scope_start) { toast("请填写规则范围", "bad"); return; }
    try {
      await api("/api/holiday-rules", { method: "POST", body: JSON.stringify(payload) });
      toast("规则已保存，请重新模拟排班", "ok");
      loadCalendar(CAL.year);
    } catch (e) {
      toast("规则保存失败：" + e.message, "bad");
    }
  });

  const modSel = $("ruleMod");
  if (modSel) {
    modSel.onchange = () => {
      $("rulePost").innerHTML = rulePostOptions(modSel.value, "");
    };
  }
  const kindSel = $("ruleKind");
  if (kindSel) {
    kindSel.onchange = () => {
      const isSeq = kindSel.value === "seq";
      $("ruleSeqBox").classList.toggle("hidden", !isSeq);
      $("ruleDateBox").classList.toggle("hidden", isSeq);
    };
  }
}

async function delRule(id) {
  const ok = await confirmDlg("删除节假日岗位规则", "删除后该岗位将恢复按原有节假日逻辑判断，需重新模拟排班。是否继续？", true);
  if (!ok) return;
  try {
    await api("/api/holiday-rules/" + id + "/delete", { method: "POST", body: JSON.stringify({}) });
    toast("规则已删除", "ok");
    loadCalendar(CAL.year);
  } catch (e) {
    toast("删除失败：" + e.message, "bad");
  }
}

function calShowPreview(entries, errors) {
  CAL.preview = entries || [];
  $("calPreviewWrap").classList.remove("hidden");
  table($("calPreview"), ["日期", "名称", "类型"],
    CAL.preview.map(e => [esc(e.day), esc(e.name), esc(CAL_TYPE_NAME[e.kind] || e.kind)]));
  const errs = errors || [];
  $("calErrors").innerHTML = errs.length
    ? '<div class="err-list">' + errs.map(x => esc(x)).join("<br>") + "</div>"
    : '<span class="ok-text">校验通过，共 ' + CAL.preview.length + " 条，确认后可整年替换写入。</span>";
  $("calPasteHint").textContent = "解析到 " + CAL.preview.length + " 条，错误 " + errs.length + " 条";
}

async function calParse() {
  const text = ($("calPaste").value || "").trim();
  if (!text) { toast("请先粘贴日历数据", "bad"); return; }
  $("calPasteHint").textContent = "正在解析…";
  try {
    const d = await api("/api/calendar/parse", { method: "POST", body: JSON.stringify({ year: CAL.year, text }) });
    calShowPreview(d.entries, d.errors);
  } catch (e) {
    $("calPasteHint").textContent = "解析失败";
    toast("解析失败：" + e.message, "bad");
  }
}

async function calReplace() {
  if (!CAL.preview.length) { toast("请先粘贴或上传并解析预览，确认无误后再替换", "bad"); return; }
  const exist = CAL.items.filter(x => x.type === "holiday" || x.type === "adjusted").length;
  const ok = await confirmDlg("整年替换 " + CAL.year + " 年日历",
    "将清空该年度原有日历记录（" + exist + " 条），并写入新的 " + CAL.preview.length +
    " 条记录。该操作会记入操作留痕。是否继续？", true);
  if (!ok) return;
  try {
    const d = await api("/api/calendar/replace", {
      method: "POST",
      body: JSON.stringify({ year: CAL.year, entries: CAL.preview, confirm: true, reason: "排班日历导入" }),
    });
    toast(d.msg || "日历已导入", "ok");
    $("calPaste").value = "";
    $("calPreviewWrap").classList.add("hidden");
    CAL.preview = [];
    loadCalendar(CAL.year);
  } catch (e) {
    toast("导入失败：" + e.message, "bad");
  }
}

async function calUpload(file) {
  const fd = new FormData();
  fd.append("year", String(CAL.year));
  fd.append("file", file, file.name);
  $("calPasteHint").textContent = "正在上传解析 " + file.name + "…";
  try {
    const res = await fetch("/api/calendar/upload", { method: "POST", body: fd });
    let d = null;
    try { d = await res.json(); } catch (e) { d = { ok: false, error: "返回解析失败" }; }
    if (!res.ok || d.ok === false) throw new Error(d.error || ("HTTP " + res.status));
    calShowPreview(d.entries, d.errors);
    toast("已解析 " + file.name + "，共 " + (d.count || 0) + " 条，请核对后整年替换", "ok");
  } catch (e) {
    $("calPasteHint").textContent = "上传解析失败";
    toast("上传解析失败：" + e.message, "bad");
  }
}

async function calTemplate(fmt) {
  try {
    const d = await api("/api/calendar/template?year=" + CAL.year + "&fmt=" + fmt);
    window.open(d.url, "_blank");
    toast("模板已生成：" + d.url.split("/").pop(), "ok");
  } catch (e) {
    toast("模板生成失败：" + e.message, "bad");
  }
}

if ($("calYear")) {
  $("calYear").onchange = () => loadCalendar(parseInt($("calYear").value, 10));
  $("btnCalReload").onclick = () => loadCalendar(CAL.year);
  $("btnCalTplXlsx").onclick = () => calTemplate("xlsx");
  $("btnCalTplCsv").onclick = () => calTemplate("csv");
  $("calFile").onchange = () => {
    const f = $("calFile").files && $("calFile").files[0];
    $("calFile").value = "";
    if (f) calUpload(f);
  };
  $("btnCalParse").onclick = calParse;
  $("btnCalReplace").onclick = calReplace;
  $("btnAddRule").onclick = () => ruleDlg(null);
}

bindMatrixFitObserver();

/* ============================================================================
   休假 / 请假改造（方案一 · 方案三 · 方案四）
   口径由 app/leaves.py 唯一定义：请假日一律「不在岗」；年假请假扣年假额度，
   病假 / 事假不扣年假额度但计入实休天数；模拟、正式、KPI、导出同口径。
   ============================================================================ */
const LEAVE_NAME = { annual: "年假", sick: "病假", personal: "事假" };
/* 方案一：试算条件卡片里这些灰色输入框的 placeholder 要显示库内真实生效值 */
const OV_PARAM_MAP = {
  ovRest: "min_rest_days_per_year",
  ovHoliday: "legal_holiday_days",
  ovRatio: "weekend_inpatient_ratio",
  ovConsec: "max_consecutive_work_days"
};
function paramRow(key) {
  return (((S.boot && S.boot.params) || []).find(p => p.key === key)) || null;
}
/* 四个试算参数：库内生效值 vs 本次试算实际采用值（留空取库内，填值仅本次覆盖） */
function ovEffectiveRows() {
  const rows = [];
  Object.keys(OV_PARAM_MAP).forEach(id => {
    const key = OV_PARAM_MAP[id], el = $(id), p = paramRow(key);
    const db = (p && p.value !== null && p.value !== undefined) ? String(p.value) : "";
    const inp = el ? String(el.value).trim() : "";
    rows.push({
      id: id, key: key, unit: (p && p.unit) || "",
      short: String((p && p.name) || key).split("（")[0],
      db: db, input: inp, overridden: inp !== "",
      eff: inp !== "" ? inp : db
    });
  });
  return rows;
}
function applyParamActuals() {
  bindParamActualInputs();
  const rows = ovEffectiveRows();
  rows.forEach(r => {
    const el = $(r.id);
    if (el) el.placeholder = (r.db === "") ? "库内无此项" : ("库内 " + r.db);
  });
  const hint = $("ovActualHint");
  if (!hint) return;
  const dbLine = rows.map(r => `${r.short} <b>${r.db === "" ? "-" : r.db}</b>${r.unit ? " " + r.unit : ""}`).join("｜");
  const effLine = rows.map(r => r.overridden
    ? `${r.short} <b>${r.eff}</b><span style="color:#c0392b">（本次覆盖）</span>`
    : `${r.short} <b>${r.eff === "" ? "-" : r.eff}</b><span class="muted">（库内）</span>`).join("｜");
  hint.innerHTML = `库内当前实际生效值（params 表）：${dbLine}<br>本次试算实际采用：${effLine}`;
}
function bindParamActualInputs() {
  Object.keys(OV_PARAM_MAP).forEach(id => {
    const el = $(id);
    if (!el || el.dataset.ovBound === "1") return;
    el.dataset.ovBound = "1";
    el.addEventListener("input", applyParamActuals);
    el.addEventListener("change", applyParamActuals);
  });
}
function leaveTypeName(code) { return LEAVE_NAME[code] || code || "-"; }

/* 方案一 + 方案三：试算区间内的请假统计（库内登记 + 本次临时） */
async function applySimLeaveHint() {
  const el = $("simLeaveHint");
  if (!el) return;
  const startVal = $("simStart") ? $("simStart").value : "";
  const endVal = $("simEnd") ? $("simEnd").value : "";
  if (!startVal || !endVal) { el.textContent = "请先选择试算起止日期"; return; }
  el.textContent = "正在读取请假登记…";
  try {
    const d = await api("/api/leaves?status=active&start=" + encodeURIComponent(startVal) +
      "&end=" + encodeURIComponent(endVal));
    S.leaveDb = d.items || [];
    S.leaveDbRange = startVal + "~" + endVal;
    const sum = { annual: 0, sick: 0, personal: 0 };
    let total = 0;
    S.leaveDb.forEach(r => {
      const n = Number(r.days || 0);
      total += n;
      sum[r.leave_type] = (sum[r.leave_type] || 0) + n;
    });
    const people = new Set(S.leaveDb.map(r => r.staff_code)).size;
    const quota = ((S.boot && S.boot.staff) || []).reduce((a, s) => a + Number(s.annual_leave_days || 0), 0);
    const tempN = simLeaveRows().length;
    el.innerHTML = "库内请假登记：<b>" + S.leaveDb.length + "</b> 条 / <b>" + people + "</b> 人 / 合计 <b>" +
      total + "</b> 天（年假 " + sum.annual + "｜病假 " + sum.sick + "｜事假 " + sum.personal + "）" +
      "｜在岗人员年假额度合计 " + quota + " 天｜临时请假 " + tempN + " 条｜" +
      (S.useLeaves ? "<b>本次试算按「不在岗」纳入请假登记</b>" : "<b>本次试算不纳入请假登记</b>");
  } catch (e) {
    el.textContent = "请假登记读取失败：" + e.message;
  }
}
function setUseLeaves(on) {
  S.useLeaves = !!on;
  const chip = $("simUseLeaves");
  if (chip) {
    chip.classList.toggle("on", S.useLeaves);
    chip.dataset.on = S.useLeaves ? "1" : "0";
  }
  applySimLeaveHint();
}

/* ---------------- 方案三：模拟试算卡片内的临时请假（仅本次试算生效） ---------------- */
function simLeaveRows() {
  const tbl = $("simLeaveTable");
  return tbl ? Array.from(tbl.querySelectorAll("tbody tr[data-sl]")) : [];
}
function simLeaveStaffOptions(sel) {
  return ((S.boot && S.boot.staff) || []).filter(s => s.active).map(s =>
    `<option value="${esc(s.code)}"${String(s.code) === String(sel) ? " selected" : ""}>${esc(s.name)}（${esc(s.code)}）</option>`
  ).join("");
}
function simLeaveTypeOptions(sel) {
  const types = ((S.boot && S.boot.leave_types) || []).length ? S.boot.leave_types
    : Object.keys(LEAVE_NAME).map(c => ({ code: c, name: LEAVE_NAME[c] }));
  return types.map(t =>
    `<option value="${esc(t.code)}"${t.code === sel ? " selected" : ""}>${esc(t.name)}</option>`).join("");
}
function renderSimLeaveTable() {
  const tbl = $("simLeaveTable");
  if (!tbl) return;
  const rows = simLeaveRows();
  const head = ["人员", "类型", "开始日期", "结束日期", "操作"];
  let html = "<thead><tr>" + head.map(h => `<th>${h}</th>`).join("") + "</tr></thead><tbody>";
  if (!rows.length) {
    html += '<tr data-empty="1"><td colspan="5" class="muted small">暂无临时请假；点「＋ 添加临时请假」可按人指定区间，仅本次试算生效</td></tr>';
  }
  html += "</tbody>";
  tbl.innerHTML = html;
  rows.forEach(tr => tbl.querySelector("tbody").appendChild(tr));
  bindSimLeaveRowEvents();
  const cnt = $("simLeaveCount");
  if (cnt) cnt.textContent = rows.length ? ("本次临时请假 " + rows.length + " 条（不写入数据库）") : "本次无临时请假";
}
function bindSimLeaveRowEvents() {
  simLeaveRows().forEach(tr => {
    const del = tr.querySelector("button[data-sl-del]");
    if (del) del.onclick = () => { tr.remove(); renderSimLeaveTable(); applySimLeaveHint(); };
    tr.querySelectorAll("select, input").forEach(el => {
      el.onchange = () => applySimLeaveHint();
    });
  });
}
function addSimLeaveRow(rec) {
  const tbl = $("simLeaveTable");
  if (!tbl) return;
  const tbody = tbl.querySelector("tbody") || tbl;
  const empty = tbody.querySelector('tr[data-empty="1"]');
  if (empty) empty.remove();
  rec = rec || {};
  const s0 = rec.start_date || ($("simStart") ? $("simStart").value : "");
  const e0 = rec.end_date || ($("simEnd") ? $("simEnd").value : "");
  const tr = document.createElement("tr");
  tr.dataset.sl = "1";
  tr.innerHTML =
    `<td><select class="cell-inp">${simLeaveStaffOptions(rec.staff_code)}</select></td>` +
    `<td><select class="cell-inp">${simLeaveTypeOptions(rec.leave_type || "annual")}</select></td>` +
    `<td><input class="cell-inp w-date" type="date" value="${esc(s0)}"></td>` +
    `<td><input class="cell-inp w-date" type="date" value="${esc(e0)}"></td>` +
    `<td class="nowrap"><button class="btn sm ghost" type="button" data-sl-del="1">删除</button></td>`;
  tbody.appendChild(tr);
  renderSimLeaveTable();
  applySimLeaveHint();
}
function clearSimLeaves() {
  simLeaveRows().forEach(tr => tr.remove());
  renderSimLeaveTable();
  applySimLeaveHint();
}
/* 收集本次试算请假：库内登记（开关开时）+ 临时行（始终） */
async function collectSimLeaves(startVal, endVal) {
  const out = [];
  if (S.useLeaves) {
    if (!S.leaveDb || S.leaveDbRange !== startVal + "~" + endVal) await applySimLeaveHint();
    (S.leaveDb || []).forEach(r => {
      const s = r.start_date || "", e = r.end_date || "";
      if (!s || !e || e < startVal || s > endVal) return;
      out.push({
        staff_code: r.staff_code, staff_name: r.staff_name || "",
        leave_type: r.leave_type || "annual",
        start_date: s < startVal ? startVal : s,
        end_date: e > endVal ? endVal : e
      });
    });
  }
  simLeaveRows().forEach(tr => {
    const code = tr.querySelectorAll("select")[0].value;
    const typ = tr.querySelectorAll("select")[1].value;
    const inp = tr.querySelectorAll("input");
    const s = inp[0].value, e = inp[1].value;
    if (!code) throw new Error("临时请假需选择人员");
    if (!s || !e) throw new Error("临时请假需填写开始与结束日期");
    if (e < s) throw new Error("临时请假结束日期不能早于开始日期");
    if (e < startVal || s > endVal) return;
    out.push({
      staff_code: code, staff_name: "",
      leave_type: typ,
      start_date: s < startVal ? startVal : s,
      end_date: e > endVal ? endVal : e
    });
  });
  return out;
}

/* ---------------- 方案四：请假登记页（增删改 + 导入导出） ---------------- */
function leaveYears() {
  const ys = new Set([String(new Date().getFullYear())]);
  (((S.boot && S.boot.leaves) || [])).forEach(r => {
    [r.start_date, r.end_date].forEach(d => { if (d && String(d).length >= 4) ys.add(String(d).slice(0, 4)); });
  });
  if ($("simStart") && $("simStart").value) ys.add($("simStart").value.slice(0, 4));
  return Array.from(ys).sort();
}
function leaveStaffOptions(sel, withAll) {
  let html = withAll ? '<option value="">全部人员</option>' : '<option value="">请选择人员</option>';
  ((S.boot && S.boot.staff) || []).forEach(s => {
    html += `<option value="${esc(s.code)}"${String(s.code) === String(sel) ? " selected" : ""}>${esc(s.name)}（${esc(s.code)}）${s.active ? "" : " · 离岗"}</option>`;
  });
  return html;
}
function leaveTypeOptions(sel) {
  const types = ((S.boot && S.boot.leave_types) || []).length ? S.boot.leave_types
    : Object.keys(LEAVE_NAME).map(c => ({ code: c, name: LEAVE_NAME[c] }));
  return types.map(t => `<option value="${esc(t.code)}"${t.code === sel ? " selected" : ""}>${esc(t.name)}</option>`).join("");
}
function initLeaveUI() {
  const ys = leaveYears();
  if ($("leaveYear")) {
    $("leaveYear").innerHTML = '<option value="">全部年度</option>' +
      ys.map(y => `<option value="${y}"${y === (($("simStart") && $("simStart").value.slice(0, 4)) || "") ? " selected" : ""}>${y} 年</option>`).join("");
    $("leaveYear").onchange = () => loadLeaves();
  }
  if ($("leaveStaff")) $("leaveStaff").innerHTML = leaveStaffOptions($("leaveStaff").value, false);
  if ($("leaveType")) $("leaveType").innerHTML = leaveTypeOptions($("leaveType").value || "annual");
  if ($("leaveFilterStaff")) {
    $("leaveFilterStaff").innerHTML = leaveStaffOptions($("leaveFilterStaff").value, true);
    $("leaveFilterStaff").onchange = () => loadLeaves();
  }
  if ($("leaveStatus")) $("leaveStatus").onchange = () => loadLeaves();
  if ($("btnLeaveReload")) $("btnLeaveReload").onclick = () => loadLeaves();
  if ($("btnLeaveSave")) $("btnLeaveSave").onclick = saveLeave;
  if ($("btnLeaveReset")) $("btnLeaveReset").onclick = resetLeaveForm;
  if ($("btnLeaveExport")) $("btnLeaveExport").onclick = async () => {
    try { const d = await api("/api/leaves/export"); toast("已导出：" + d.path, "ok"); window.open(d.url, "_blank"); }
    catch (e) { toast("导出失败：" + e.message, "bad"); }
  };
  if ($("btnLeaveTpl")) $("btnLeaveTpl").onclick = async () => {
    try { const d = await api("/api/leaves/template"); toast("模板已生成", "ok"); window.open(d.url, "_blank"); }
    catch (e) { toast("模板生成失败：" + e.message, "bad"); }
  };
  if ($("leaveFile")) $("leaveFile").onchange = () => {
    const f = $("leaveFile").files && $("leaveFile").files[0];
    $("leaveFile").value = "";
    if (f) importLeaveFile(f);
  };
  /* 模拟页请假条件联动 */
  const chip = $("simUseLeaves");
  if (chip) chip.onclick = () => setUseLeaves(!S.useLeaves);
  if ($("btnGoLeaves")) $("btnGoLeaves").onclick = () => switchView("leaves");
  if ($("btnAddSimLeave")) $("btnAddSimLeave").onclick = () => addSimLeaveRow(null);
  if ($("btnClearSimLeave")) $("btnClearSimLeave").onclick = clearSimLeaves;
  if ($("btnLoadDbLeaves")) $("btnLoadDbLeaves").onclick = async () => {
    const st = $("simStart") ? $("simStart").value : "", en = $("simEnd") ? $("simEnd").value : "";
    if (!st || !en) return toast("请先选择试算起止日期", "bad");
    await applySimLeaveHint();
    const list = (S.leaveDb || []).filter(r => (r.end_date || "") >= st && (r.start_date || "") <= en);
    if (!list.length) return toast("试算区间内没有库内请假记录", "bad");
    setUseLeaves(false);           // 改为临时行承载，避免与库内记录重复计数
    list.forEach(r => addSimLeaveRow({
      staff_code: r.staff_code, leave_type: r.leave_type,
      start_date: (r.start_date < st ? st : r.start_date), end_date: (r.end_date > en ? en : r.end_date)
    }));
    toast("已载入 " + list.length + " 条库内请假为临时条件（仅本次试算）", "ok");
  };
  resetLeaveForm();
  renderSimLeaveTable();
  applyParamActuals();
  applySimLeaveHint();
  loadLeaves();
}
function resetLeaveForm() {
  S.leaveEditId = 0;
  if ($("leaveStaff")) $("leaveStaff").value = "";
  if ($("leaveType")) $("leaveType").value = "annual";
  const s0 = ($("simStart") && $("simStart").value) || new Date().toISOString().slice(0, 10);
  const e0 = ($("simEnd") && $("simEnd").value) || s0;
  if ($("leaveStart")) $("leaveStart").value = s0;
  if ($("leaveEnd")) $("leaveEnd").value = e0;
  if ($("leaveNote")) $("leaveNote").value = "";
  if ($("leaveEditHint")) $("leaveEditHint").textContent = "新增登记";
  if ($("btnLeaveSave")) $("btnLeaveSave").textContent = "保存登记";
}
async function saveLeave() {
  const payload = {
    staff_code: $("leaveStaff").value,
    leave_type: $("leaveType").value,
    start_date: $("leaveStart").value,
    end_date: $("leaveEnd").value,
    note: ($("leaveNote").value || "").trim()
  };
  if (!payload.staff_code) return toast("请选择人员", "bad");
  if (!payload.start_date || !payload.end_date) return toast("请填写开始与结束日期", "bad");
  if (payload.end_date < payload.start_date) return toast("结束日期不能早于开始日期", "bad");
  try {
    let d;
    if (S.leaveEditId) {
      payload.id = S.leaveEditId;
      d = await api("/api/leaves/update", { method: "POST", body: JSON.stringify(payload) });
    } else {
      d = await api("/api/leaves", { method: "POST", body: JSON.stringify(payload) });
    }
    toast(d.msg || "已保存", "ok");
    resetLeaveForm();
    S.boot.leaves = null;
    S.leaveDb = null;
    await loadLeaves();
    applySimLeaveHint();
  } catch (e) {
    toast("保存失败：" + e.message, "bad");
  }
}
async function loadLeaves() {
  const el = $("leaveTable");
  if (!el) return;
  const qs = new URLSearchParams();
  qs.set("status", $("leaveStatus") ? $("leaveStatus").value : "active");
  if ($("leaveYear") && $("leaveYear").value) qs.set("year", $("leaveYear").value);
  if ($("leaveFilterStaff") && $("leaveFilterStaff").value) qs.set("staff_code", $("leaveFilterStaff").value);
  let d;
  try {
    d = await api("/api/leaves?" + qs.toString());
  } catch (e) {
    el.innerHTML = '<tbody><tr><td class="empty">请假记录读取失败：' + esc(e.message) + "</td></tr></tbody>";
    return;
  }
  const rows = d.items || [];
  S.leaves = rows;
  const head = ["工号", "姓名", "类型", "开始日期", "结束日期", "天数", "状态", "备注", "操作"];
  let html = "<thead><tr>" + head.map(h => `<th>${h}</th>`).join("") + "</tr></thead><tbody>";
  if (!rows.length) {
    html += '<tr><td colspan="9" class="empty">当前筛选条件下没有请假记录</td></tr>';
  } else {
    rows.forEach(r => {
      const st = (r.status || "active") === "active";
      html += `<tr data-lid="${r.id}">
        <td>${esc(r.staff_code)}</td><td>${esc(r.staff_name || "")}</td>
        <td><span class="tag ${r.leave_type === "annual" ? "ok" : (r.leave_type === "sick" ? "warn" : "gray")}">${esc(leaveTypeName(r.leave_type))}</span></td>
        <td class="nowrap">${esc(r.start_date || "")}</td><td class="nowrap">${esc(r.end_date || "")}</td>
        <td>${esc(r.days || "")}</td>
        <td><span class="tag ${st ? "ok" : "gray"}">${st ? "生效中" : "已作废"}</span></td>
        <td class="muted small">${esc(r.note || "")}</td>
        <td class="nowrap">
          <button class="btn sm ghost" data-leave-edit="${r.id}">编辑</button>
          <button class="btn sm ${st ? "danger" : "ghost"}" data-leave-toggle="${r.id}" data-to="${st ? "void" : "active"}">${st ? "作废" : "恢复"}</button>
        </td></tr>`;
    });
  }
  html += "</tbody>";
  el.innerHTML = html;
  el.querySelectorAll("button[data-leave-edit]").forEach(b => {
    b.onclick = () => editLeave(parseInt(b.dataset.leaveEdit, 10));
  });
  el.querySelectorAll("button[data-leave-toggle]").forEach(b => {
    b.onclick = () => toggleLeave(parseInt(b.dataset.leaveToggle, 10), b.dataset.to);
  });
  const cnt = $("leaveCount");
  if (cnt) {
    const totalDays = rows.reduce((a, r) => a + Number(r.days || 0), 0);
    const people = new Set(rows.map(r => r.staff_code)).size;
    cnt.textContent = "共 " + rows.length + " 条 / " + people + " 人 / 合计 " + totalDays + " 天" +
      (($("leaveStatus") && $("leaveStatus").value === "active") ? "（仅生效记录，模拟与正式排班按「不在岗」计入）" : "");
  }
}
function editLeave(id) {
  const r = (S.leaves || []).find(x => Number(x.id) === id);
  if (!r) return;
  S.leaveEditId = id;
  if ($("leaveStaff")) $("leaveStaff").value = r.staff_code;
  if ($("leaveType")) $("leaveType").value = r.leave_type || "annual";
  if ($("leaveStart")) $("leaveStart").value = r.start_date || "";
  if ($("leaveEnd")) $("leaveEnd").value = r.end_date || "";
  if ($("leaveNote")) $("leaveNote").value = r.note || "";
  if ($("leaveEditHint")) $("leaveEditHint").textContent = "正在编辑 #" + id + "（保存后覆盖原记录）";
  if ($("btnLeaveSave")) $("btnLeaveSave").textContent = "保存修改";
  window.scrollTo(0, 0);
}
async function toggleLeave(id, to) {
  const r = (S.leaves || []).find(x => Number(x.id) === id) || {};
  const ok = await confirmDlg(to === "void" ? "作废请假记录" : "恢复请假记录",
    `记录 #${id}：${esc(r.staff_name || r.staff_code || "")} ${esc(leaveTypeName(r.leave_type))} ` +
    `${esc(r.start_date || "")} ~ ${esc(r.end_date || "")}（${esc(r.days || "")} 天）<br>` +
    (to === "void" ? "作废后该区间人员恢复可排班，模拟与正式排班同时生效。" : "恢复后该区间人员重新按「不在岗」处理。"),
    to === "void");
  if (!ok) return;
  try {
    const d = await api("/api/leaves/void", { method: "POST", body: JSON.stringify({ id: id, status: to }) });
    toast(d.msg || "状态已更新", "ok");
    S.leaveDb = null;
    await loadLeaves();
    applySimLeaveHint();
  } catch (e) {
    toast("操作失败：" + e.message, "bad");
  }
}
async function importLeaveFile(file) {
  const fd = new FormData();
  fd.append("file", file, file.name);
  fd.append("mode", "append");
  const hint = $("leaveFormHint");
  if (hint) hint.textContent = "正在导入 " + file.name + "…";
  try {
    const res = await fetch("/api/leaves/import", { method: "POST", body: fd });
    let d = null;
    try { d = await res.json(); } catch (e) { d = { ok: false, error: "返回解析失败" }; }
    if (!res.ok || d.ok === false) throw new Error((d.errors && d.errors.join("；")) || d.error || ("HTTP " + res.status));
    toast(d.msg || ("导入完成：" + (d.saved || 0) + " 条"), "ok");
    if (hint) hint.textContent = "导入完成：" + (d.saved || 0) + " 条，跳过 " + (d.skipped || 0) + " 条" +
      ((d.errors && d.errors.length) ? "；异常 " + d.errors.length + " 条" : "");
    S.leaveDb = null;
    await loadLeaves();
    applySimLeaveHint();
  } catch (e) {
    if (hint) hint.textContent = "导入失败：" + e.message;
    toast("导入失败：" + e.message, "bad");
  }
}
