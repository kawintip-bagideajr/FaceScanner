"use strict";
// FaceScanner portal: ไม่มี build step และไม่โหลดอะไรจากอินเทอร์เน็ต (ใช้ได้แม้เน็ตโรงเรียนล่ม)

const API = "/api/v1";
const TZ = "Asia/Bangkok";
let token = null;
let me = null;
let rules = null;
let refreshTimer = null;

try { token = sessionStorage.getItem("fs_token"); } catch { /* private mode */ }

const STATUS = { PRESENT: "มาเรียน", LATE: "สาย", ABSENT: "ขาด", LEAVE: "ลา", NOT_YET: "ยังไม่มา", NO_RECORD: "ไม่มีข้อมูล",
  PENDING: "รอพิจารณา", APPROVED: "อนุมัติแล้ว", REJECTED: "ไม่อนุมัติ" };
const DAY_STATUSES = ["PRESENT", "LATE", "ABSENT", "LEAVE", "NOT_YET"];
const METHOD = { FACE: "สแกนหน้า", QR: "QR", MANUAL: "ครูบันทึก", SYSTEM: "ระบบ" };
const ROLE = { ADMIN: "ผู้ดูแลระบบ", TEACHER: "ครูประจำชั้น", STUDENT: "นักเรียน" };
const GRADES = [1, 2, 3, 4, 5, 6];

const svg = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const I = {
  today: svg('<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M3 9h18M8 2v4M16 2v4"/><path d="m9 15 2 2 4-4"/>'),
  summary: svg('<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>'),
  leaves: svg('<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>'),
  students: svg('<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M18 14a6 6 0 0 1 3.5 6"/>'),
  promotion: svg('<path d="M12 20V5M6 11l6-6 6 6"/><path d="M5 20h14"/>'),
  cards: svg('<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3h-3zM20 14v.01M14 20h.01M17 20h4v-3"/>'),
  print: svg('<path d="M6 9V3h12v6M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="7"/>'),
  settings: svg('<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>'),
  me: svg('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),
  left: svg('<path d="m15 18-6-6 6-6"/>'),
  right: svg('<path d="m9 18 6-6-6-6"/>'),
  download: svg('<path d="M12 4v12M6 11l6 6 6-6M4 21h16"/>'),
  upload: svg('<path d="M12 20V8M6 13l6-6 6 6M4 3h16"/>'),
  plus: svg('<path d="M12 5v14M5 12h14"/>'),
  x: svg('<path d="M18 6 6 18M6 6l12 12"/>'),
  users: svg('<circle cx="8" cy="15" r="4"/><path d="m10.8 12.2 8.7-8.7M17 6l3 3M14.5 8.5l2 2"/>'),
  downloads: svg('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>'),
  check: svg('<path d="m5 12.5 4.5 4.5L19 7.5"/>'),
  copy: svg('<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>'),
};

// ---------------------------------------------------------------- helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const chip = (s, label) => `<span class="chip ${esc(s)}">${esc(label ?? STATUS[s] ?? s)}</span>`;
const fmtTime = (iso) => iso ? new Date(iso).toLocaleTimeString("th-TH", { timeZone: TZ, hour: "2-digit", minute: "2-digit" }) : "";
const fmtDate = (d, long = false) => new Date(d + "T00:00:00").toLocaleDateString("th-TH",
  long ? { weekday: "long", day: "numeric", month: "long", year: "numeric" } : { day: "numeric", month: "short", year: "2-digit" });
const fmtDateTime = (iso) => new Date(iso).toLocaleString("th-TH", { timeZone: TZ, day: "numeric", month: "short", year: "2-digit", hour: "2-digit", minute: "2-digit" });
const todayISO = () => new Date().toLocaleDateString("en-CA", { timeZone: TZ });
const addDays = (iso, n) => { const d = new Date(iso + "T00:00:00Z"); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
const dateRange = (a, b) => a === b ? fmtDate(a) : `${fmtDate(a)} ถึง ${fmtDate(b)}`;
const roomKey = (name) => (name ? (name.match(/\d+/g) || []).map(Number) : [999]);
const byRoom = (a, b) => { const x = roomKey(a), y = roomKey(b); for (let i = 0; i < Math.max(x.length, y.length); i++) { if ((x[i] ?? -1) !== (y[i] ?? -1)) return (x[i] ?? -1) - (y[i] ?? -1); } return 0; };
const fullName = (s) => `${s.first_name} ${s.last_name}`.trim();

function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (err ? " err" : "");
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), err ? 6000 : 2600);
}

async function request(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) };
  let r;
  try {
    r = await fetch(API + path, { ...opts, headers: { ...headers, ...(opts.headers || {}) } });
  } catch {
    throw new Error("ติดต่อเซิร์ฟเวอร์ไม่ได้ ตรวจว่าเครื่องเซิร์ฟเวอร์เปิดอยู่และต่อเครือข่ายเดียวกัน");
  }
  if (r.status === 401 && path !== "/auth/login") {
    let why = "หมดเวลาเข้าสู่ระบบ กรุณาเข้าสู่ระบบใหม่";
    try { const j = await r.json(); if (typeof j.detail === "string" && token) why = j.detail; } catch { /* not json */ }
    logout();
    $("#login-error").textContent = why;
    $("#login-error").hidden = false;
    throw new Error(why);
  }
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail : (j.detail || []).map((d) => d.msg).join(", ");
    } catch { /* not json */ }
    throw new Error(msg || "เกิดข้อผิดพลาด ลองอีกครั้ง");
  }
  return r;
}
async function api(path, opts) {
  const r = await request(path, opts);
  return r.status === 204 ? null : r.json();
}

// ไฟล์ข้อมูลนักเรียนสร้างที่เซิร์ฟเวอร์เท่านั้น เพื่อให้บันทึกได้ว่าใครโหลด จากเครื่องไหน
async function downloadFile(path) {
  const r = await request(path);
  const m = /filename\*=UTF-8''([^;]+)/.exec(r.headers.get("Content-Disposition") || "");
  saveBlob(await r.blob(), m ? decodeURIComponent(m[1]) : "download.csv");
  toast("ดาวน์โหลดแล้ว ระบบบันทึกประวัติการดาวน์โหลดไว้");
}
function saveBlob(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
const post = (p, body) => api(p, { method: "POST", body: JSON.stringify(body ?? {}) });
const put = (p, body) => api(p, { method: "PUT", body: JSON.stringify(body) });
const patch = (p, body) => api(p, { method: "PATCH", body: JSON.stringify(body) });

async function guarded(fn) {
  try { return await fn(); } catch (e) { toast(e.message, true); }
}

// Excel ภาษาไทยบันทึก CSV เป็น UTF-8 หรือ windows-874 (ANSI) แล้วแต่ตัวเลือก -> ลอง UTF-8 ก่อน
async function readTextFile(file) {
  const buf = await file.arrayBuffer();
  try { return new TextDecoder("utf-8", { fatal: true }).decode(buf); } catch { return new TextDecoder("windows-874").decode(buf); }
}

function genPassword() {
  const a = "abcdefghjkmnpqrstuvwxyz23456789";
  const b = crypto.getRandomValues(new Uint32Array(10));
  const s = [...b].map((x) => a[x % a.length]).join("");
  return s.slice(0, 5) + "-" + s.slice(5);
}

function copyText(text, msg = "คัดลอกแล้ว") {
  (navigator.clipboard?.writeText(text) ?? Promise.reject()).then(() => toast(msg), () => toast("คัดลอกไม่ได้ เลือกข้อความแล้วกด Ctrl+C", true));
}

// ตัวกรองชั้น/ห้องบนหน้าจอ -> พารามิเตอร์ของไฟล์ที่จะโหลด
function exportQuery(st, rooms, extra) {
  const q = new URLSearchParams(extra);
  const room = st.room && rooms.find((r) => r.name === st.room);
  if (room) q.set("classroom_id", room.id);
  else if (st.grade) q.set("grade", st.grade);
  return q;
}

function downloadCSV(name, rows) {
  const csv = "﻿" + rows.map((r) => r.map((v) => `"${String(v ?? "").replace(/"/g, '""')}"`).join(",")).join("\r\n");
  saveBlob(new Blob([csv], { type: "text/csv;charset=utf-8" }), name);
}

const empty = (title, hint = "") => `<div class="empty"><b>${esc(title)}</b>${esc(hint)}</div>`;

// แถบสัดส่วนสถานะ: ความยาวแต่ละสีเท่ากับจำนวนคน
function stackbar(counts, mini = false) {
  return `<div class="stackbar ${mini ? "mini" : ""}">${["PRESENT", "LATE", "LEAVE", "ABSENT"]
    .map((s) => `<span class="s-${s}" data-n="${counts[s] || 0}" style="flex-grow:${counts[s] || 0}"></span>`).join("")}
    <span class="s-NOT_YET" style="flex-grow:${counts.NOT_YET || 0}"></span></div>`;
}
function growBars(el) {
  // ครั้งแรกที่เปิดหน้า แถบค่อย ๆ ยืดจากศูนย์ ครั้งต่อไปเปลี่ยนแบบนิ่ง ๆ
  const spans = $$(".stackbar span[data-n]", el);
  spans.forEach((s) => { s.dataset.to = s.style.flexGrow; s.style.flexGrow = 0; });
  requestAnimationFrame(() => requestAnimationFrame(() => spans.forEach((s) => (s.style.flexGrow = s.dataset.to))));
}

function countStatus(rows) {
  const c = { PRESENT: 0, LATE: 0, ABSENT: 0, LEAVE: 0, NOT_YET: 0 };
  rows.forEach((r) => { if (r.status in c) c[r.status]++; });
  return c;
}
const rate = (pct) => `<div class="rate"><div class="track ${pct < 80 ? "low" : ""}"><span style="width:${pct}%"></span></div><span class="v">${pct}%</span></div>`;

function gradeSeg(current) {
  return `<div class="seg" role="tablist" aria-label="ระดับชั้น">${[["", "ทุกชั้น"], ...GRADES.map((g) => [String(g), "ม." + g])]
    .map(([v, l]) => `<button type="button" role="tab" aria-selected="${current === v}" class="${current === v ? "on" : ""}" data-grade="${v}">${l}</button>`).join("")}</div>`;
}
function roomOptions(rooms, grade, current, allLabel) {
  const opts = rooms.filter((r) => !grade || String(r.grade) === grade).sort((a, b) => byRoom(a.name, b.name));
  return `<option value="">${esc(allLabel ?? (grade ? `ทุกห้องของ ม.${grade}` : "ทุกห้อง"))}</option>` +
    opts.map((r) => `<option value="${esc(r.name)}" ${r.name === current ? "selected" : ""}>${esc(r.name)}</option>`).join("");
}

// ช่องห้องที่พิมพ์ห้องใหม่ได้ (เช่น ม.1/1) ห้องที่ยังไม่มีจะถูกสร้างตอนบันทึก
function roomInput(name, rooms, current, placeholder = "เช่น ม.1/1") {
  const id = "rooms-" + Math.random().toString(36).slice(2, 8);
  return `<input name="${name}" list="${id}" value="${esc(current ?? "")}" placeholder="${esc(placeholder)}" autocomplete="off">
    <datalist id="${id}">${rooms.slice().sort((a, b) => byRoom(a.name, b.name)).map((r) => `<option value="${esc(r.name)}">`).join("")}</datalist>`;
}

// ชื่อห้องที่พิมพ์ -> ห้อง (สร้างใหม่ถ้ายังไม่มี) คืน null ถ้าเว้นว่าง
async function resolveRoom(rooms, raw) {
  let name = String(raw ?? "").trim().replace(/\s+/g, "");
  if (!name) return null;
  if (/^[1-6]\/\d{1,2}$/.test(name)) name = "ม." + name;      // 1/1 -> ม.1/1
  name = name.replace(/^ม(?=\d)/, "ม.");                       // ม1/1 -> ม.1/1
  const found = rooms.find((r) => r.name === name);
  if (found) return found;
  const created = await post("/admin/classrooms", { name });
  rooms.push(created);
  toast(`สร้างห้อง ${name} แล้ว`);
  return created;
}

// ที่อยู่เว็บที่ครูพิมพ์จากเครื่องของตัวเอง
function addressBox(a) {
  const [main, ...rest] = a.urls;
  return `<div class="callout addr"><p><b>ครูเข้าเว็บจากคอมหรือมือถือของตัวเองได้ที่</b></p>
    <div class="addr-row"><code class="addr-url">${esc(main)}</code><button class="btn sm" type="button" data-copy="${esc(main)}">คัดลอก</button></div>
    ${rest.length ? `<p class="muted small" style="margin:6px 0 0">ถ้าเปิดไม่ขึ้น ลอง ${rest.map((u) => `<code>${esc(u)}</code>`).join(" หรือ ")}</p>` : ""}
    <p class="muted small" style="margin:6px 0 0">ต้องต่อ WiFi หรือสายแลนวงเดียวกับเครื่องนี้ ครั้งแรกให้ติดตั้งใบรับรองตามหน้า ตั้งค่า &gt; เครื่องสแกนและการสำรองข้อมูล</p></div>`;
}
function bindCopy(root) {
  root.querySelectorAll("[data-copy]").forEach((b) => { b.onclick = async () => {
    try { await navigator.clipboard.writeText(b.dataset.copy); toast("คัดลอกแล้ว ส่งให้ครูได้เลย"); } catch { toast("คัดลอกไม่ได้ เลือกข้อความแล้วกด Ctrl+C", true); }
  }; });
}

// ---------------------------------------------------------------- drawer / dialog
function closeOverlay() { $("#overlay").innerHTML = ""; document.removeEventListener("keydown", onEsc); }
function onEsc(e) { if (e.key === "Escape") closeOverlay(); }

function drawer(title, sub, body) {
  $("#overlay").innerHTML = `<div class="scrim" data-close></div>
    <aside class="drawer" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <header><div class="t"><h2>${esc(title)}</h2>${sub ? `<p>${esc(sub)}</p>` : ""}</div>
        <button class="btn quiet icon" data-close aria-label="ปิด">${I.x}</button></header>
      <div class="body">${body}</div></aside>`;
  $$("#overlay [data-close]").forEach((b) => (b.onclick = closeOverlay));
  document.addEventListener("keydown", onEsc);
  const d = $("#overlay .drawer");
  setTimeout(() => ($("input, select, textarea, button.status-pick-first", d) || d).focus(), 30);
  return d;
}

function ask({ title, body = "", ok = "ยืนยัน", danger = false }) {
  return new Promise((resolve) => {
    const host = document.createElement("div");
    host.innerHTML = `<div class="scrim"></div><div class="dialog" role="alertdialog" aria-modal="true">
      <h2>${esc(title)}</h2>${body ? `<p>${body}</p>` : ""}
      <div class="form-actions"><button class="btn" data-no>ยกเลิก</button><button class="btn ${danger ? "danger solid" : "primary"}" data-yes>${esc(ok)}</button></div></div>`;
    document.body.appendChild(host);
    const done = (v) => { host.remove(); document.removeEventListener("keydown", key); resolve(v); };
    const key = (e) => { if (e.key === "Escape") { e.stopPropagation(); done(false); } };
    document.addEventListener("keydown", key, true);
    $("[data-no]", host).onclick = () => done(false);
    $(".scrim", host).onclick = () => done(false);
    $("[data-yes]", host).onclick = () => done(true);
    $("[data-yes]", host).focus();
  });
}

// ---------------------------------------------------------------- auth
function logout() {
  token = null; me = null;
  clearInterval(refreshTimer);
  closeOverlay();
  try { sessionStorage.removeItem("fs_token"); } catch { /* ignore */ }
  $("#shell").hidden = true;
  $("#login").hidden = false;
}

$("#login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  const err = $("#login-error");
  const btn = $("button", ev.target);
  err.hidden = true;
  btn.disabled = true;
  try {
    const r = await post("/auth/login", { username: f.get("username"), password: f.get("password") });
    token = r.access_token;
    try { sessionStorage.setItem("fs_token", token); } catch { /* ignore */ }
    ev.target.reset();
    await start();
  } catch (e) { err.textContent = e.message; err.hidden = false; }
  btn.disabled = false;
});
$("#logout").addEventListener("click", logout);

// ระบบยังไม่มีผู้ใช้เลย -> หน้าสร้างบัญชีผู้ดูแลคนแรก (ทำได้จากเครื่องที่รันเซิร์ฟเวอร์เท่านั้น)
async function showEntry() {
  logout();
  let s = null;
  try { s = await (await fetch(API + "/setup/status")).json(); } catch { /* server ล่ม: แสดงหน้าเข้าสู่ระบบ */ }
  if (!s?.needs_admin) return;
  $("#login").hidden = true;
  $("#setup").hidden = false;
  $("#setup-form").hidden = !s.from_server_computer;
  $("#setup-remote").hidden = s.from_server_computer;
  if (s.from_server_computer) $("#setup-form").display_name.focus();
}

$("#setup-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  const err = $("#setup-error");
  const btn = $("button[type=submit]", ev.target);
  err.hidden = true;
  if (f.get("password") !== f.get("password2")) { err.textContent = "รหัสผ่านสองช่องไม่ตรงกัน"; err.hidden = false; return; }
  btn.disabled = true;
  try {
    const r = await post("/setup/admin", { display_name: f.get("display_name").trim(), username: f.get("username").trim(), password: f.get("password") });
    token = r.access_token;
    try { sessionStorage.setItem("fs_token", token); } catch { /* ignore */ }
    $("#setup").hidden = true;
    location.hash = "#/today";
    await start();
    toast("สร้างบัญชีผู้ดูแลแล้ว ทำตามขั้นตอนเตรียมระบบต่อได้เลย");
  } catch (e) { err.textContent = e.message; err.hidden = false; }
  btn.disabled = false;
});

// ---------------------------------------------------------------- routing
// group = หัวข้อในเมนู เรียงจากที่ใช้ทุกวันไปหาที่ใช้นาน ๆ ครั้ง
const ROUTES = {
  today:     { label: "เช็กชื่อวันนี้", roles: ["ADMIN", "TEACHER"], view: viewToday, group: "ทุกวัน" },
  leaves:    { label: "ใบลา", roles: ["ADMIN", "TEACHER", "STUDENT"], view: viewLeaves, group: "ทุกวัน" },
  summary:   { label: "สรุปภาคเรียน", roles: ["ADMIN", "TEACHER"], view: viewSummary, group: "ทุกวัน" },
  me:        { label: "การมาเรียนของฉัน", roles: ["STUDENT"], view: viewMe, group: "ทุกวัน" },
  students:  { label: "นักเรียน", roles: ["ADMIN"], view: viewStudents, group: "ข้อมูลนักเรียน" },
  cards:     { label: "บัตร QR", roles: ["ADMIN"], view: viewCards, group: "ข้อมูลนักเรียน" },
  promotion: { label: "เลื่อนชั้น", roles: ["ADMIN"], view: viewPromotion, group: "ข้อมูลนักเรียน" },
  users:     { label: "บัญชีผู้ใช้", roles: ["ADMIN"], view: viewUsers, group: "ระบบ" },
  settings:  { label: "ตั้งค่า", roles: ["ADMIN"], view: viewSettings, group: "ระบบ" },
  downloads: { label: "ประวัติดาวน์โหลด", roles: ["ADMIN"], view: viewDownloads, group: "ระบบ" },
};
let pendingLeaves = 0;

function allowed() { return Object.entries(ROUTES).filter(([, r]) => r.roles.includes(me.role)); }
const routeQuery = () => new URLSearchParams(location.hash.split("?")[1] || "");
function currentKey() {
  const key = location.hash.replace(/^#\//, "").split("?")[0];
  return ROUTES[key] && ROUTES[key].roles.includes(me.role) ? key : allowed()[0][0];
}
function renderNav() {
  const key = currentKey();
  const items = allowed();
  const many = new Set(items.map(([, r]) => r.group)).size > 1;
  $("#nav").innerHTML = items.map(([k, r], i) => `${many && (i === 0 || items[i - 1][1].group !== r.group) ? `<div class="nav-group">${r.group}</div>` : ""}<a href="#/${k}" class="${k === key ? "active" : ""}" ${k === key ? 'aria-current="page"' : ""}>
    ${I[k]}<span>${r.label}</span>${k === "leaves" && pendingLeaves && me.role !== "STUDENT" ? `<span class="count" title="ใบลารอพิจารณา">${pendingLeaves}</span>` : ""}</a>`).join("");
}
async function refreshBadge() {
  if (me.role === "STUDENT") return;
  const rows = await api("/leaves?status=PENDING").catch(() => []);
  pendingLeaves = rows.length;
  renderNav();
}

async function route() {
  clearInterval(refreshTimer);
  closeOverlay();
  const key = currentKey();
  renderNav();
  const view = $("#view");
  view.innerHTML = `<p class="loading">กำลังโหลด</p>`;
  document.title = `${ROUTES[key].label} | FaceScanner`;
  await guarded(() => ROUTES[key].view(view));
}
window.addEventListener("hashchange", () => me && route());

async function start() {
  [me, rules] = await Promise.all([api("/auth/me"), api("/attendance/rules")]);
  $("#who-name").textContent = me.display_name;
  $("#who-role").textContent = ROLE[me.role];
  $("#login").hidden = true;
  $("#shell").hidden = false;
  await route();
  refreshBadge();
}

// ---------------------------------------------------------------- ขั้นตอนเตรียมระบบ (แอดมิน)
async function setupSteps() {
  const [terms, cal, students, users, devices] = await Promise.all([api("/admin/terms"), api("/admin/calendar"),
    api("/admin/students"), api("/admin/users"), api("/admin/devices")]);
  const today = todayISO();
  return [
    { done: terms.some((t) => t.end_date >= today), title: "ตั้งภาคเรียน",
      hint: "ใส่วันเปิดและวันปิดภาค ระบบนับขาดเฉพาะวันจันทร์ถึงศุกร์ที่อยู่ในภาคเรียน", href: "#/settings?focus=term", go: "ตั้งภาคเรียน" },
    { done: cal.some((c) => c.day >= today), title: "ใส่วันหยุดของภาคเรียน",
      hint: "วันหยุดนักขัตฤกษ์และวันหยุดของโรงเรียน ถ้าไม่ใส่ วันนั้นนักเรียนทุกคนจะถูกนับขาด", href: "#/settings?focus=cal", go: "ใส่วันหยุด" },
    { done: students.length > 0, key: "students", title: "นำเข้ารายชื่อนักเรียน",
      hint: "ใช้ไฟล์จาก Excel ห้องเรียนที่ยังไม่มีระบบสร้างให้เอง", href: "#/students?import=1", go: "นำเข้ารายชื่อ" },
    { done: users.some((u) => u.role === "TEACHER" && u.active), title: "สร้างบัญชีครูประจำชั้น",
      hint: "ครูแต่ละคนเห็นเฉพาะนักเรียนในห้องของตัวเอง แก้สถานะและอนุมัติใบลาได้", href: "#/users?add=1", go: "เพิ่มบัญชีครู" },
    { done: devices.some((d) => d.active), title: "ลงทะเบียนเครื่องสแกน",
      hint: "สร้างรหัสเครื่อง แล้วใส่ใน scanner\\config.json ที่คอมพิวเตอร์หน้าประตู", href: "#/settings?focus=dev", go: "ลงทะเบียนเครื่อง" },
  ];
}

function stepsHTML(steps, compact = false) {
  const done = steps.filter((x) => x.done).length;
  return `<section class="setup${compact ? " compact" : ""}" aria-label="ขั้นตอนเตรียมระบบ">
    <div class="setup-head"><h2>เตรียมระบบก่อนเปิดใช้</h2><span class="muted">เสร็จแล้ว ${done} จาก ${steps.length} ขั้น</span></div>
    <ol class="setup-steps">${steps.map((x, i) => `<li class="${x.done ? "done" : ""}">
      <span class="mark" aria-hidden="true">${x.done ? I.check : i + 1}</span>
      <div class="what"><b>${esc(x.title)}</b>${x.done ? `<span class="sr">เสร็จแล้ว</span>` : `<p>${esc(x.hint)}</p>`}</div>
      ${x.done ? `<a class="btn sm quiet" href="${x.href}">แก้ไข</a>` : `<a class="btn sm ${steps.findIndex((y) => !y.done) === i ? "primary" : ""}" href="${x.href}">${esc(x.go)}</a>`}
    </li>`).join("")}</ol></section>`;
}

const noRoomHTML = () => `<div class="page-head"><div class="title"><h1>ยังไม่ได้กำหนดห้อง</h1></div></div>
  <div class="card">${empty("บัญชีนี้ยังไม่ได้ผูกกับห้องประจำชั้น", " แจ้งผู้ดูแลระบบให้เลือกห้องให้ที่เมนู บัญชีผู้ใช้ แล้วออกจากระบบและเข้าใหม่")}</div>`;

// ---------------------------------------------------------------- เช็กชื่อวันนี้
async function viewToday(el) {
  const admin = me.role === "ADMIN";
  if (me.role === "TEACHER" && !me.classroom_id) { el.innerHTML = noRoomHTML(); return; }
  let setupBox = "";
  if (admin) {
    const steps = await setupSteps();
    if (!steps.find((x) => x.key === "students").done) {
      el.innerHTML = `<div class="page-head"><div class="title"><h1>ยินดีต้อนรับ</h1>
        <p class="lede">ระบบยังว่างอยู่ ทำตามขั้นตอนด้านล่างทีละข้อ แล้วหน้านี้จะแสดงการเช็กชื่อของทั้งโรงเรียน</p></div></div>${stepsHTML(steps)}`;
      return;
    }
    if (steps.some((x) => !x.done)) setupBox = stepsHTML(steps, true);
  }
  const rooms = admin ? await api("/admin/classrooms") : [];
  const st = { day: todayISO(), grade: "", room: "", status: "", q: "" };
  let rows = [];
  let suspects = [];
  let first = true;

  el.innerHTML = `
    <div class="page-head">
      <div class="title"><h1>เช็กชื่อ</h1><p class="lede" id="t-sub"></p></div>
      <div class="toolbar" style="margin:0">
        <button class="btn icon" id="t-prev" aria-label="วันก่อนหน้า">${I.left}</button>
        <input type="date" id="t-day" aria-label="เลือกวันที่">
        <button class="btn icon" id="t-next" aria-label="วันถัดไป">${I.right}</button>
        <button class="btn" id="t-today">วันนี้</button>
      </div>
    </div>
    ${setupBox}
    <div id="t-callout"></div>
    ${admin ? `<div class="toolbar" id="t-grades"></div>` : ""}
    <section class="roll" id="t-roll" aria-live="polite"></section>
    <div id="t-rooms"></div>
    <h2 id="t-title"></h2>
    <div class="toolbar">
      <input type="search" id="t-q" placeholder="ค้นหาชื่อหรือรหัสนักเรียน" aria-label="ค้นหานักเรียน">
      ${admin ? `<select id="t-room" aria-label="เลือกห้อง"></select>` : ""}
      <span class="grow"></span>
      <button class="btn" id="t-csv">${I.download}ดาวน์โหลด CSV</button>
    </div>
    <div class="card"><div class="table-wrap" id="t-table"></div></div>
    <p class="note" id="t-note"></p>`;

  const scope = () => rows.filter((r) => (!st.grade || String(r.grade) === st.grade) && (!st.room || r.classroom === st.room));
  const shown = () => {
    const q = st.q.trim().toLowerCase();
    return scope().filter((r) => (!st.status || r.status === st.status) &&
      (!q || r.name.toLowerCase().includes(q) || r.student_code.toLowerCase().includes(q)));
  };

  async function load() {
    [rows, suspects] = await Promise.all([api("/attendance/daily?" + new URLSearchParams({ day: st.day })),
      admin ? api("/admin/recognition-events?" + new URLSearchParams({ day: st.day })).catch(() => []) : []]);
    render();
  }

  function render() {
    const isToday = st.day === todayISO();
    $("#t-day").value = st.day;
    $("#t-day").max = todayISO();
    $("#t-next").disabled = isToday;
    $("#t-sub").textContent = fmtDate(st.day, true) + (me.role === "TEACHER" && rows[0]?.classroom ? `  ห้อง ${rows[0].classroom}` : "");
    $("#t-callout").innerHTML = (isToday && rules && !rules.is_school_day
      ? `<div class="callout warn" style="margin-bottom:16px"><p>วันนี้ไม่ใช่วันเรียนตามปฏิทิน ระบบจะไม่นับขาด ถ้าวันนี้มีเรียนชดเชย เพิ่มได้ที่หน้าตั้งค่า</p></div>` : "") +
      (suspects.length ? `<div class="callout bad" style="margin-bottom:16px;display:flex;flex-wrap:wrap;gap:10px;align-items:center">
        <p style="flex:1 1 300px">มีคนสแกนด้วยสิ่งที่น่าจะเป็นรูปถ่ายหรือจอมือถือ ${suspects.length} ครั้ง ระบบไม่ได้เช็กชื่อให้</p>
        <button class="btn sm" id="t-suspects">ดูรายชื่อ</button></div>` : "");
    if (suspects.length) $("#t-suspects").onclick = showSuspects;

    if (admin) {
      $("#t-grades").innerHTML = gradeSeg(st.grade);
      $("#t-room").innerHTML = roomOptions(rooms, st.grade, st.room);
    }
    const sc = scope();
    const c = countStatus(sc);
    const here = c.PRESENT + c.LATE;
    const scopeName = st.room ? `ห้อง ${st.room}` : st.grade ? `ม.${st.grade}` : admin ? "ทั้งโรงเรียน" : "ในห้อง";
    $("#t-roll").innerHTML = `
      <div class="headline">
        <span class="big">${here}<small> / ${sc.length}</small></span>
        <span class="what">คน${isToday ? "มาแล้ว" : "มาเรียน"} ${esc(scopeName)}</span>
        ${rules ? `<span class="rule">มาถึงหลัง ${esc(rules.on_time_until)} น. นับว่าสาย</span>` : ""}
      </div>
      ${stackbar(c)}
      <div class="legend" role="group" aria-label="กรองตามสถานะ">
        ${DAY_STATUSES.map((s) => `<button type="button" class="${st.status === s ? "on" : ""}" data-status="${s}" aria-pressed="${st.status === s}">
          <span class="dot s-${s}"></span>${STATUS[s]} <b>${c[s]}</b></button>`).join("")}
      </div>`;
    if (first) { growBars($("#t-roll")); first = false; }

    // การ์ดห้อง (แอดมิน ยังไม่ได้เลือกห้อง)
    if (admin && !st.room) {
      const groups = {};
      sc.forEach((r) => (groups[r.classroom ?? "ไม่มีห้อง"] ||= []).push(r));
      const names = Object.keys(groups).sort(byRoom);
      $("#t-rooms").innerHTML = names.length ? `<h2>รายห้อง</h2><div class="rooms">${names.map((n) => {
        const g = groups[n], k = countStatus(g), miss = k.NOT_YET + k.ABSENT;
        return `<button type="button" class="room" data-room="${esc(n)}">
          <div class="top"><span class="name">${esc(n)}</span><span class="frac">${k.PRESENT + k.LATE}/${g.length}</span></div>
          ${stackbar(k, true)}
          <div class="missing">${miss ? `${isToday && k.NOT_YET ? "ยังไม่มา" : "ขาด"} <b>${miss}</b> คน` : "มาครบ"}${k.LATE ? `, สาย ${k.LATE}` : ""}</div></button>`;
      }).join("")}</div>` : "";
    } else {
      $("#t-rooms").innerHTML = "";
    }

    const list = shown();
    const showRoom = admin && !st.room;
    $("#t-title").textContent = (st.status ? `${STATUS[st.status]} ` : "รายชื่อ ") + scopeName + ` (${list.length} คน)`;
    $("#t-table").innerHTML = list.length ? `<table>
      <thead><tr>${showRoom ? "<th>ห้อง</th>" : ""}<th class="num">เลขที่</th><th>นักเรียน</th><th>สถานะ</th><th>เวลามาถึง</th><th>บันทึกโดย</th><th></th></tr></thead>
      <tbody>${list.map((r) => `<tr class="click" data-sid="${r.student_id}">
        ${showRoom ? `<td>${esc(r.classroom)}</td>` : ""}<td class="num">${esc(r.roll_no)}</td>
        <td><div class="person"><span>${esc(r.name)}</span><span class="code">${esc(r.student_code)}</span></div></td>
        <td>${chip(r.status)}</td><td class="num">${fmtTime(r.check_in_at)}</td><td class="muted">${esc(METHOD[r.method] ?? "")}</td>
        <td style="text-align:right"><button class="btn sm" data-sid="${r.student_id}">แก้สถานะ</button></td></tr>`).join("")}
      </tbody></table>` : st.status || st.q ? empty("ไม่มีนักเรียนตรงกับตัวกรอง", "") : empty("ยังไม่มีรายชื่อนักเรียน", admin ? " เพิ่มได้ที่หน้านักเรียน" : "");
    $("#t-note").textContent = isToday
      ? "หน้านี้อัปเดตเองทุก 15 วินาที คนที่ยังไม่มาจะถูกนับว่าขาดตอนปิดยอดวัน (เมื่อเปิดระบบวันถัดไป) ถ้ามีใบลาที่อนุมัติแล้วจะนับเป็นลา"
      : "";
  }

  function showSuspects() {
    drawer("สแกนที่น่าสงสัย", fmtDate(st.day, true), `
      <p class="note" style="margin:0">ชื่อในรายการคือคนที่หน้าตรงกับรูปที่ถูกสแกน ไม่ใช่คนที่ถือรูป ถ้าคนนั้นไม่ได้มาโรงเรียนจริง อาจมีคนพยายามเช็กชื่อแทน
        ถ้าเป็นนักเรียนตัวจริงที่ระบบตัดสินผิด แก้สถานะในรายชื่อได้ตามปกติ</p>
      <div class="list">${suspects.map((e) => `<div class="item"><div class="grow">
        <b>${esc(e.name ?? "ไม่ทราบชื่อ")}</b> <span class="muted small">${esc(e.classroom ?? "")}${e.student_code ? ` รหัส ${esc(e.student_code)}` : ""}</span>
        <div class="muted small">เวลา ${fmtTime(e.occurred_at)} น.${e.device ? ` เครื่อง ${esc(e.device)}` : ""}${e.liveness_score != null ? ` คะแนนหน้าจริง ${e.liveness_score.toFixed(2)}` : ""}</div></div>
        ${(() => { const r = rows.find((x) => x.student_id === e.student_id); return r ? chip(r.status) : ""; })()}</div>`).join("")}</div>`);
  }

  function edit(sid) {
    const r = rows.find((x) => x.student_id === sid);
    if (!r) return;
    let pick = r.status in { PRESENT: 1, LATE: 1, ABSENT: 1, LEAVE: 1 } ? r.status : "";
    const d = drawer(r.name, `${r.classroom ?? ""}${r.roll_no ? ` เลขที่ ${r.roll_no}` : ""}  ${fmtDate(st.day, true)}`, `
      <section><h3>สถานะ</h3>
        <div class="status-pick">${["PRESENT", "LATE", "ABSENT", "LEAVE"].map((s, i) =>
          `<button type="button" class="${s} ${pick === s ? "on" : ""} ${i === 0 ? "status-pick-first" : ""}" data-pick="${s}" aria-pressed="${pick === s}">${STATUS[s]}</button>`).join("")}</div>
        <p class="note">ตอนนี้: ${STATUS[r.status] ?? r.status}${r.check_in_at ? ` เวลา ${fmtTime(r.check_in_at)} น.` : ""}${r.method ? ` (${METHOD[r.method]})` : ""}</p>
      </section>
      <label class="field">หมายเหตุ (ไม่บังคับ)<input id="e-note" maxlength="255" placeholder="เช่น กล้องดับ ครูเห็นนักเรียนเอง"></label>
      <div class="form-actions"><button class="btn primary" id="e-save" ${pick ? "" : "disabled"}>บันทึกสถานะ</button><button class="btn" data-close>ยกเลิก</button></div>
      <p class="note">ระบบเก็บประวัติการแก้ไขทุกครั้งพร้อมชื่อผู้แก้</p>`);
    $$("[data-close]", d).forEach((b) => (b.onclick = closeOverlay));
    $(".status-pick", d).onclick = (e) => {
      const b = e.target.closest("[data-pick]");
      if (!b) return;
      pick = b.dataset.pick;
      $$("[data-pick]", d).forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b); });
      $("#e-save").disabled = false;
    };
    $("#e-save").onclick = () => guarded(async () => {
      await put(`/attendance/${sid}/${st.day}`, { status: pick, note: $("#e-note").value.trim() || null });
      closeOverlay();
      toast(`บันทึกแล้ว: ${r.name} ${STATUS[pick]}`);
      await load();
    });
  }

  const setDay = (d) => { st.day = d > todayISO() ? todayISO() : d; first = true; guarded(load); };
  $("#t-prev").onclick = () => setDay(addDays(st.day, -1));
  $("#t-next").onclick = () => setDay(addDays(st.day, 1));
  $("#t-today").onclick = () => setDay(todayISO());
  $("#t-day").onchange = (e) => setDay(e.target.value || todayISO());
  $("#t-q").oninput = (e) => { st.q = e.target.value; render(); };
  if (admin) {
    $("#t-grades").onclick = (e) => { const b = e.target.closest("[data-grade]"); if (b) { st.grade = b.dataset.grade; st.room = ""; render(); } };
    $("#t-room").onchange = (e) => { st.room = e.target.value; render(); };
    $("#t-rooms").onclick = (e) => { const b = e.target.closest("[data-room]"); if (b) { st.room = b.dataset.room; render(); $("#t-title").scrollIntoView({ behavior: "smooth", block: "start" }); } };
  }
  $("#t-roll").onclick = (e) => { const b = e.target.closest("[data-status]"); if (b) { st.status = st.status === b.dataset.status ? "" : b.dataset.status; render(); } };
  $("#t-table").onclick = (e) => { const t = e.target.closest("[data-sid]"); if (t) edit(+t.dataset.sid); };
  $("#t-csv").onclick = () => guarded(() => downloadFile("/exports/daily.csv?" + exportQuery(st, rooms, { day: st.day })));

  await load();
  refreshTimer = setInterval(() => {
    if (st.day === todayISO() && !$("#overlay").innerHTML && document.visibilityState === "visible") guarded(load);
  }, 15000);
}

// ---------------------------------------------------------------- สรุปภาคเรียน
async function viewSummary(el) {
  if (me.role === "TEACHER" && !me.classroom_id) { el.innerHTML = noRoomHTML(); return; }
  const admin = me.role === "ADMIN";
  const [terms, rooms] = admin ? await Promise.all([api("/admin/terms"), api("/admin/classrooms")]) : [[], []];
  const per = rules?.late_per_absence ?? 3;
  const st = { term: "", grade: "", room: "", sort: "room", q: "" };
  let rows = [];

  el.innerHTML = `
    <div class="page-head">
      <div class="title"><h1>สรุปภาคเรียน</h1><p class="lede">นับรวมทั้งภาคเรียน สาย ${per} ครั้งนับเป็นขาด 1 ครั้ง ตัวเลขเป็นจำนวนวัน</p></div>
      ${terms.length ? `<select id="s-term" aria-label="ภาคเรียน"><option value="">ภาคเรียนปัจจุบัน</option>${terms.map((t) => `<option value="${t.id}">ภาคเรียน ${esc(t.name)}</option>`).join("")}</select>` : ""}
    </div>
    ${admin ? `<div class="toolbar" id="s-grades"></div><div id="s-overview"></div>` : ""}
    <h2 id="s-title"></h2>
    <div class="toolbar">
      <input type="search" id="s-q" placeholder="ค้นหาชื่อหรือรหัสนักเรียน" aria-label="ค้นหานักเรียน">
      ${admin ? `<select id="s-room" aria-label="เลือกห้อง"></select>` : ""}
      <select id="s-sort" aria-label="เรียงลำดับ"><option value="room">เรียงตามห้องและเลขที่</option><option value="absent">ขาดมากที่สุดก่อน</option><option value="late">สายมากที่สุดก่อน</option></select>
      <span class="grow"></span>
      <button class="btn" id="s-csv">${I.download}ดาวน์โหลด CSV</button>
    </div>
    <div class="card"><div class="table-wrap" id="s-table"></div></div>
    <p class="note">ขาดทั้งหมด = ขาด + ขาดเพราะสาย (สาย ${per} ครั้งนับเป็นขาด 1) ส่วนมาเรียน % นับทั้งวันที่มาตรงเวลาและมาสาย</p>`;

  const scope = () => rows.filter((r) => (!st.grade || String(r.grade) === st.grade) && (!st.room || r.classroom === st.room));
  const pctOf = (rs) => {
    const days = rs.reduce((a, r) => a + r.present + r.late + r.absent + r.leave, 0);
    return days ? Math.round((rs.reduce((a, r) => a + r.present + r.late, 0) * 100) / days) : 0;
  };

  async function load() {
    const qs = new URLSearchParams();
    if (st.term) qs.set("term_id", st.term);
    rows = await api("/reports/term-summary?" + qs);
    render();
  }
  function render() {
    if (admin) {
      $("#s-grades").innerHTML = gradeSeg(st.grade);
      $("#s-room").innerHTML = roomOptions(rooms, st.grade, st.room);
      const groups = {};
      scope().forEach((r) => (groups[st.grade ? r.classroom ?? "ไม่มีห้อง" : r.grade ? "ม." + r.grade : "ไม่มีชั้น"] ||= []).push(r));
      const names = Object.keys(groups).sort(byRoom);
      $("#s-overview").innerHTML = !st.room && names.length ? `<div class="rooms" style="margin-bottom:4px">${names.map((n) => {
        const g = groups[n];
        const risk = g.filter((r) => r.total_absent >= 5).length;
        return `<button type="button" class="room" data-pick="${esc(n)}">
          <div class="top"><span class="name">${esc(n)}</span><span class="frac">${g.length} คน</span></div>
          <div class="rate-label">มาเรียน (รวมมาสาย)</div>${rate(pctOf(g))}
          <div class="missing">${risk ? `ขาดตั้งแต่ 5 ครั้ง <b>${risk}</b> คน` : "ยังไม่มีใครขาดถึง 5 ครั้ง"}</div></button>`;
      }).join("")}</div>` : "";
    }
    const q = st.q.trim().toLowerCase();
    const s = scope().filter((r) => !q || r.name.toLowerCase().includes(q) || r.student_code.toLowerCase().includes(q));
    if (st.sort === "absent") s.sort((a, b) => b.total_absent - a.total_absent || b.late - a.late);
    if (st.sort === "late") s.sort((a, b) => b.late - a.late);
    $("#s-title").textContent = `รายชื่อ${st.room ? " ห้อง " + st.room : st.grade ? " ม." + st.grade : ""} (${s.length} คน)`;
    const showRoom = admin && !st.room;
    $("#s-table").innerHTML = s.length ? `<table><thead><tr>
      ${showRoom ? "<th>ห้อง</th>" : ""}<th class="num">เลขที่</th><th>นักเรียน</th><th class="num">ตรงเวลา</th><th class="num">สาย</th><th class="num">ลา</th><th class="num">ขาด</th>
      <th class="num" title="สาย ${per} ครั้ง = ขาด 1 ครั้ง">ขาดเพราะสาย</th><th class="num" title="ขาด + ขาดเพราะสาย">ขาดทั้งหมด</th><th title="วันที่มา (ตรงเวลาหรือสาย) เทียบกับวันเรียนทั้งหมด">มาเรียน</th></tr></thead><tbody>
      ${s.map((r) => `<tr>${showRoom ? `<td>${esc(r.classroom)}</td>` : ""}<td class="num">${esc(r.roll_no)}</td>
        <td><div class="person"><span>${esc(r.name)}</span><span class="code">${esc(r.student_code)}${r.late % per === per - 1 && r.late ? ` <span class="warn-text">สายอีกครั้งจะนับเป็นขาด</span>` : ""}</span></div></td>
        <td class="num">${r.present}</td><td class="num">${r.late}</td><td class="num">${r.leave}</td><td class="num">${r.absent}</td>
        <td class="num">${r.late_as_absent}</td><td class="num"><b>${r.total_absent}</b></td><td>${rate(pctOf([r]))}</td></tr>`).join("")}
      </tbody></table>` : empty("ไม่มีข้อมูลในภาคเรียนนี้");
  }

  if ($("#s-term")) $("#s-term").onchange = (e) => { st.term = e.target.value; guarded(load); };
  if (admin) {
    $("#s-grades").onclick = (e) => { const b = e.target.closest("[data-grade]"); if (b) { st.grade = b.dataset.grade; st.room = ""; render(); } };
    $("#s-room").onchange = (e) => { st.room = e.target.value; render(); };
    $("#s-overview").onclick = (e) => {
      const b = e.target.closest("[data-pick]");
      if (!b) return;
      if (st.grade) st.room = b.dataset.pick; else st.grade = (b.dataset.pick.match(/\d/) || [""])[0];
      render();
    };
  }
  $("#s-q").oninput = (e) => { st.q = e.target.value; render(); };
  $("#s-sort").onchange = (e) => { st.sort = e.target.value; render(); };
  $("#s-csv").onclick = () => guarded(() => downloadFile("/exports/term-summary.csv?" + exportQuery(st, rooms, st.term ? { term_id: st.term } : {})));
  await load();
}

// ---------------------------------------------------------------- ใบลา
async function viewLeaves(el) {
  const staff = me.role !== "STUDENT";
  let students = [];
  if (me.role === "ADMIN") {
    const [ss, rooms] = await Promise.all([api("/admin/students"), api("/admin/classrooms")]);
    const rn = Object.fromEntries(rooms.map((r) => [r.id, r.name]));
    students = ss.map((s) => ({ id: s.id, code: s.student_code, name: fullName(s), room: rn[s.classroom_id] ?? "ไม่มีห้อง", roll: s.roll_no }));
  } else if (me.role === "TEACHER") {
    students = (await api("/attendance/daily")).map((r) => ({ id: r.student_id, code: r.student_code, name: r.name, room: r.classroom ?? "", roll: r.roll_no }));
  }
  const byId = Object.fromEntries(students.map((s) => [s.id, s]));
  const st = { status: staff ? "PENDING" : "" };
  const groups = {};
  students.forEach((s) => (groups[s.room] ||= []).push(s));

  el.innerHTML = `
    <div class="page-head"><div class="title"><h1>ใบลา</h1>
      <p class="lede">${staff ? "อนุมัติแล้ว วันที่ระบบบันทึกว่าขาดจะเปลี่ยนเป็นลาให้เอง อนุมัติย้อนหลังก็ได้" : "ยื่นใบลาแล้วรอครูอนุมัติ ถ้าอนุมัติ วันนั้นจะนับเป็นลา ไม่นับขาด"}</p></div></div>
    <div class="cols">
      <div>
        <div class="toolbar"><div class="seg" id="l-filter">${[["PENDING", "รอพิจารณา"], ["APPROVED", "อนุมัติแล้ว"], ["REJECTED", "ไม่อนุมัติ"], ["", "ทั้งหมด"]]
          .map(([v, l]) => `<button type="button" data-f="${v}" class="${st.status === v ? "on" : ""}">${l}</button>`).join("")}</div></div>
        <div class="card" id="l-list"></div>
      </div>
      <div class="panel"><h2>${staff ? "ยื่นใบลาแทนนักเรียน" : "ยื่นใบลา"}</h2>
        <form id="l-form" class="stack">
          ${staff ? `<label class="field">นักเรียน<select name="student_id" required><option value="">เลือกนักเรียน</option>
            ${Object.keys(groups).sort(byRoom).map((g) => `<optgroup label="${esc(g)}">${groups[g].map((s) => `<option value="${s.id}">${s.roll ? s.roll + ". " : ""}${esc(s.name)} (${esc(s.code)})</option>`).join("")}</optgroup>`).join("")}
            </select></label>` : ""}
          <div class="form-grid"><label class="field">ตั้งแต่วันที่<input type="date" name="start_date" required value="${todayISO()}"></label>
            <label class="field">ถึงวันที่<input type="date" name="end_date" required value="${todayISO()}"></label></div>
          <label class="field">เหตุผล<input name="reason" required maxlength="500" placeholder="เช่น ป่วย มีไข้ หรือ ไปธุระกับผู้ปกครอง"></label>
          <div class="form-actions"><button class="btn primary">ส่งใบลา</button></div>
        </form>
      </div>
    </div>`;

  async function load() {
    const rows = await api("/leaves" + (st.status ? "?status=" + st.status : ""));
    $("#l-list").innerHTML = rows.length ? rows.map((l) => {
      const s = byId[l.student_id];
      return `<div class="leave">
        ${staff ? `<div class="who">${esc(s ? s.name : "นักเรียน #" + l.student_id)} <span class="muted small">${esc(s ? `${s.room}${s.roll ? " เลขที่ " + s.roll : ""}` : "")}</span></div>` : ""}
        <div class="when">${dateRange(l.start_date, l.end_date)}</div>
        <div class="why">${esc(l.reason)}</div>
        <div class="act">${staff && l.status === "PENDING"
          ? `<button class="btn sm danger" data-reject="${l.id}">ไม่อนุมัติ</button><button class="btn sm primary" data-approve="${l.id}">อนุมัติ</button>`
          : chip(l.status)}</div></div>`;
    }).join("") : empty(st.status === "PENDING" ? "ไม่มีใบลารอพิจารณา" : "ไม่มีใบลา", "");
  }

  $("#l-filter").onclick = (e) => {
    const b = e.target.closest("[data-f]");
    if (!b) return;
    st.status = b.dataset.f;
    $$("#l-filter button").forEach((x) => x.classList.toggle("on", x === b));
    guarded(load);
  };
  $("#l-list").onclick = (e) => guarded(async () => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.approve) { await post(`/leaves/${b.dataset.approve}/approve`); toast("อนุมัติใบลาแล้ว"); }
    if (b.dataset.reject) {
      if (!(await ask({ title: "ไม่อนุมัติใบลานี้?", body: "วันที่ลาจะนับเป็นขาดตามปกติ", ok: "ไม่อนุมัติ", danger: true }))) return;
      await post(`/leaves/${b.dataset.reject}/reject`); toast("บันทึกว่าไม่อนุมัติแล้ว");
    }
    await load();
    refreshBadge();
  });
  $("#l-form").onsubmit = (e) => {
    e.preventDefault();
    guarded(async () => {
      const f = new FormData(e.target);
      const body = { start_date: f.get("start_date"), end_date: f.get("end_date"), reason: f.get("reason").trim() };
      if (staff) body.student_id = +f.get("student_id");
      await post("/leaves", body);
      e.target.reset();
      toast("ส่งใบลาแล้ว");
      await load();
      refreshBadge();
    });
  };
  await load();
}

// ---------------------------------------------------------------- นักเรียน (แอดมิน)
async function viewStudents(el) {
  const st = { grade: "", room: "", q: "", inactive: false, sel: new Set() };
  let rows = [], rooms = [];

  el.innerHTML = `
    <div class="page-head">
      <div class="title"><h1>นักเรียน</h1><p class="lede" id="st-sub"></p></div>
      <button class="btn" id="st-import">${I.upload}นำเข้าจาก CSV</button>
      <button class="btn primary" id="st-add">${I.plus}เพิ่มนักเรียน</button>
    </div>
    <div class="toolbar" id="st-grades"></div>
    <div class="toolbar">
      <input type="search" id="st-q" placeholder="ค้นหาชื่อ ชื่อเล่น หรือรหัส" aria-label="ค้นหานักเรียน">
      <select id="st-room" aria-label="เลือกห้อง"></select>
      <label class="switch"><input type="checkbox" id="st-inactive"> แสดงคนที่จบหรือออกแล้ว</label>
    </div>
    <div class="card"><div class="table-wrap" id="st-table"></div></div>
    <div class="callout warn" id="st-norooms" hidden><p><b>ยังไม่มีห้องเรียน</b> ติ๊กเลือกนักเรียน (หรือติ๊กช่องบนสุดเพื่อเลือกทั้งหมด) แล้วพิมพ์ห้อง เช่น ม.1/1 ในแถบด้านล่าง กด "ย้ายเข้าห้องนี้" ระบบจะสร้างห้องให้เอง</p></div>
    <div id="st-selbar"></div>`;

  async function load() {
    const [students, faces, cls] = await Promise.all([
      api("/admin/students" + (st.inactive ? "?include_inactive=true" : "")), api("/admin/face-enrollment"), api("/admin/classrooms")]);
    rooms = cls;
    const byId = Object.fromEntries(cls.map((c) => [c.id, c]));
    const f = Object.fromEntries(faces.map((x) => [x.student_id, x]));
    rows = students.map((s) => ({ ...s, classroom: byId[s.classroom_id]?.name ?? null, grade: byId[s.classroom_id]?.grade ?? null,
      consent: !!f[s.id]?.consent, templates: f[s.id]?.templates ?? 0 }));
    const ids = new Set(rows.map((r) => r.id));
    st.sel.forEach((id) => { if (!ids.has(id)) st.sel.delete(id); });
    render();
  }
  const scope = () => rows.filter((r) => (!st.grade || String(r.grade) === st.grade) && (!st.room || r.classroom === st.room));
  const faceChip = (r) => !r.active ? chip("OFF", "ปิดใช้งาน") : r.templates ? chip("ON", "ลงทะเบียนแล้ว")
    : r.consent ? chip("PENDING", "ยินยอมแล้ว รอสแกน") : `<span class="muted small">ยังไม่ยินยอม ใช้ QR</span>`;

  function render() {
    $("#st-grades").innerHTML = gradeSeg(st.grade);
    $("#st-room").innerHTML = roomOptions(rooms, st.grade, st.room);
    const sc = scope().filter((r) => r.active);
    $("#st-norooms").hidden = rooms.length > 0 || !rows.length;
    $("#st-sub").textContent = `${sc.length} คน ลงทะเบียนใบหน้าแล้ว ${sc.filter((r) => r.templates).length} คน ยังไม่ให้ความยินยอม ${sc.filter((r) => !r.consent).length} คน`;
    const q = st.q.trim().toLowerCase();
    const list = scope().filter((r) => !q || `${r.student_code} ${r.first_name} ${r.last_name} ${r.nickname ?? ""}`.toLowerCase().includes(q));
    const allOn = list.length && list.every((r) => !r.active || st.sel.has(r.id));
    $("#st-table").innerHTML = list.length ? `<table><thead><tr>
      <th style="width:44px"><input type="checkbox" id="st-all" aria-label="เลือกทั้งหมดที่แสดง" ${allOn ? "checked" : ""}></th>
      <th>ห้อง</th><th class="num">เลขที่</th><th>นักเรียน</th><th>ชื่อเล่น</th><th>ใบหน้า</th></tr></thead><tbody>
      ${list.map((r) => `<tr class="click ${st.sel.has(r.id) ? "sel" : ""} ${r.active ? "" : "inactive"}" data-id="${r.id}">
        <td>${r.active ? `<input type="checkbox" data-check="${r.id}" aria-label="เลือก ${esc(r.first_name)}" ${st.sel.has(r.id) ? "checked" : ""}>` : ""}</td>
        <td>${esc(r.classroom ?? "")}</td><td class="num">${esc(r.roll_no)}</td>
        <td><div class="person"><span>${esc(fullName(r))}</span><span class="code">${esc(r.student_code)}</span></div></td>
        <td>${esc(r.nickname)}</td><td>${faceChip(r)}</td></tr>`).join("")}</tbody></table>`
      : rows.length ? empty("ไม่มีนักเรียนตรงกับตัวกรอง") : `<div class="empty"><b>ยังไม่มีนักเรียน</b>
          นำเข้ารายชื่อทั้งโรงเรียนจากไฟล์ Excel ครั้งเดียว หรือเพิ่มทีละคน
          <div class="form-actions" style="justify-content:center;margin-top:14px">
            <button class="btn primary" type="button" data-act="import">${I.upload}นำเข้ารายชื่อ</button>
            <button class="btn" type="button" data-act="add">${I.plus}เพิ่มทีละคน</button></div></div>`;
    renderSelbar();
  }

  function renderSelbar() {
    $("#st-selbar").innerHTML = st.sel.size ? `<div class="selbar" role="region" aria-label="จัดการนักเรียนที่เลือก">
      <b>เลือก ${st.sel.size} คน</b>
      <span class="selbar-group"><span class="muted small">ใส่ห้อง</span>${roomInput("mv-room", rooms, "", "เช่น ม.1/1")}
        <button class="btn primary" id="mv-go">ย้ายเข้าห้องนี้</button></span>
      <span class="grow"></span>
      <button class="btn" id="mv-cards">${I.print}พิมพ์บัตร QR</button>
      <button class="btn danger" id="mv-off">ปิดใช้งาน</button>
      <button class="btn quiet" id="mv-clear">ล้างที่เลือก</button></div>` : "";
    if (!st.sel.size) return;
    $("#mv-clear").onclick = () => { st.sel.clear(); render(); };
    $("#mv-cards").onclick = () => { location.hash = `#/cards?student=${[...st.sel].join(",")}`; };
    $("#mv-off").onclick = () => guarded(async () => {
      const n = st.sel.size;
      if (!(await ask({ title: `ปิดใช้งานนักเรียน ${n} คน?`, danger: true, ok: `ปิดใช้งาน ${n} คน`,
        body: "ใช้เมื่อนักเรียนจบหรือออกแล้ว ชื่อจะหายจากรายชื่อเช็กชื่อและเครื่องสแกน ข้อมูลเดิมยังเก็บไว้ เปิดใช้งานกลับได้ทีละคน" }))) return;
      for (const id of st.sel) await patch(`/admin/students/${id}`, { active: false });
      st.sel.clear();
      toast(`ปิดใช้งานแล้ว ${n} คน`);
      await load();
    });
    $("#mv-go").onclick = () => guarded(async () => {
      const raw = $("#st-selbar input[name=mv-room]").value;
      if (!raw.trim()) { toast("พิมพ์หรือเลือกห้องก่อน เช่น ม.1/1", true); return; }
      const room = await resolveRoom(rooms, raw);
      const name = room.name;
      if (!(await ask({ title: `ย้าย ${st.sel.size} คนเข้าห้อง ${name}?`,
        body: "ใบหน้าที่ลงทะเบียนไว้ยังใช้ได้ ประวัติการมาเรียนเดิมไม่เปลี่ยน เลขที่จะคงเดิมถ้าห้องใหม่ไม่มีคนใช้เลขนั้น", ok: "ย้ายห้อง" }))) return;
      const r = await post("/admin/students/move", { student_ids: [...st.sel], to_classroom_id: room.id });
      st.sel.clear();
      toast(`ย้ายไป ${name} แล้ว ${r.moved} คน`);
      if (r.warnings.length) showWarnings("ย้ายห้องแล้ว แต่มีเลขที่ซ้ำ", r.warnings);
      await load();
    });
  }

  function showWarnings(title, list) {
    drawer(title, "เลขที่ของนักเรียนต่อไปนี้ถูกล้าง ใส่เลขที่ใหม่ได้จากหน้ารายละเอียดของแต่ละคน",
      `<div class="callout warn"><ul>${list.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></div>`);
  }

  async function openStudent(id) {
    const s = rows.find((r) => r.id === id);
    if (!s) return;
    const [moves, consent] = await Promise.all([api(`/admin/students/${id}/moves`), api(`/admin/students/${id}/consent`)]);
    const KIND = { PROMOTE: "เลื่อนชั้น", GRADUATE: "จบการศึกษา", TRANSFER: "ย้ายห้อง" };
    const d = drawer(fullName(s), `รหัส ${s.student_code}${s.classroom ? `  ห้อง ${s.classroom}` : ""}${s.roll_no ? ` เลขที่ ${s.roll_no}` : ""}`, `
      <form id="sd-form" class="stack">
        <h3>ข้อมูลนักเรียน</h3>
        <div class="form-grid">
          <label class="field">ชื่อ<input name="first_name" required value="${esc(s.first_name)}"></label>
          <label class="field">นามสกุล<input name="last_name" required value="${esc(s.last_name)}"></label>
        </div>
        <label class="field">ชื่อเล่น (แสดงบนจอหน้าประตูตอนสแกน)<input name="nickname" value="${esc(s.nickname ?? "")}"></label>
        <div class="form-grid">
          <label class="field">ห้อง${roomInput("classroom", rooms, s.classroom)}</label>
          <label class="field">เลขที่<input name="roll_no" type="number" min="1" max="99" value="${esc(s.roll_no ?? "")}"></label>
        </div>
        <p class="note" style="margin:0">เปลี่ยนห้องตรงนี้ได้เลย ใบหน้าที่ลงทะเบียนไว้ใช้ต่อได้โดยไม่ต้องสแกนใหม่</p>
        <div class="form-actions"><button class="btn primary">บันทึกข้อมูล</button></div>
      </form>
      <section><h3>ข้อมูลใบหน้า</h3>
        <dl class="kv"><dt>ความยินยอม</dt><dd>${consent.active ? `ยินยอมแล้ว (${consent.granted_by === "GUARDIAN" ? "ผู้ปกครอง" : "นักเรียน"})` : "ยังไม่มี นักเรียนคนนี้เช็กชื่อด้วย QR"}</dd>
          <dt>ภาพที่ลงทะเบียน</dt><dd>${consent.template_count ? `${consent.template_count} ภาพ` : "ยังไม่ได้ลงทะเบียน"}</dd></dl>
        <p class="note">ระบบเก็บเฉพาะค่าตัวเลขของใบหน้า ไม่เก็บรูปถ่าย ลงทะเบียนใบหน้าด้วยโปรแกรม enroll ที่เครื่องสแกน</p>
      </section>
      <section><h3>บัตร QR</h3>
        <p class="note" style="margin:0 0 10px">ใช้เช็กชื่อที่จุดสแกนบัตรข้างประตู ถ้าบัตรหายหรือเอาไปให้คนอื่นใช้ ให้ออกบัตรใหม่ บัตรใบเดิมจะสแกนไม่ผ่านทันที</p>
        <div class="form-actions">${s.active ? `<a class="btn" href="#/cards?student=${id}">${I.print}พิมพ์บัตร</a>
          <button class="btn danger" id="sd-reissue" type="button">ออกบัตรใหม่</button>` : `<span class="muted small">นักเรียนที่ปิดใช้งานแล้วใช้บัตรไม่ได้</span>`}</div>
      </section>
      <section><h3>ประวัติห้องเรียน</h3>
        ${moves.length ? `<div class="timeline">${moves.map((m) => `<div class="ev ${m.undone ? "undone" : ""}"><span class="d">${fmtDateTime(m.moved_at)}</span>
          <span>${KIND[m.kind] ?? m.kind}: ${esc(m.from_name ?? "ไม่มีห้อง")}${m.kind === "GRADUATE" ? "" : ` ไป ${esc(m.to_name ?? "ไม่มีห้อง")}`}${m.undone ? " (ยกเลิกแล้ว)" : ""}</span></div>`).join("")}</div>`
          : `<p class="muted small" style="margin:0">ยังไม่เคยย้ายห้อง</p>`}
      </section>
      <section><h3>สถานะ</h3>
        ${s.active ? `<p class="note" style="margin:0 0 10px">ปิดใช้งานเมื่อนักเรียนลาออกหรือย้ายโรงเรียน ชื่อจะหายจากรายชื่อเช็กชื่อและเครื่องสแกน ข้อมูลเดิมยังเก็บไว้</p>
          <button class="btn danger" id="sd-off">ปิดใช้งานนักเรียนคนนี้</button>`
          : `<p class="note" style="margin:0 0 10px">นักเรียนคนนี้ถูกปิดใช้งาน (จบการศึกษาหรือออกแล้ว)</p><button class="btn" id="sd-on">เปิดใช้งานอีกครั้ง</button>`}
      </section>`);
    $("#sd-form", d).onsubmit = (e) => {
      e.preventDefault();
      guarded(async () => {
        const f = new FormData(e.target);
        const room = await resolveRoom(rooms, f.get("classroom"));
        const body = { first_name: f.get("first_name").trim(), last_name: f.get("last_name").trim(), nickname: f.get("nickname").trim() || null,
          roll_no: f.get("roll_no") ? +f.get("roll_no") : null };
        if ((room?.id ?? null) !== s.classroom_id) body.classroom_id = room?.id ?? null;
        await patch(`/admin/students/${id}`, body);
        closeOverlay();
        toast(body.classroom_id !== undefined ? `ย้าย ${s.first_name} ไป ${room ? room.name : "ไม่มีห้อง"} แล้ว` : "บันทึกข้อมูลแล้ว");
        await load();
      });
    };
    const toggle = async (active) => {
      if (!active && !(await ask({ title: `ปิดใช้งาน ${fullName(s)}?`, body: "เปิดใช้งานกลับได้ภายหลังจากตัวเลือก แสดงคนที่จบหรือออกแล้ว", ok: "ปิดใช้งาน", danger: true }))) return;
      await patch(`/admin/students/${id}`, { active });
      closeOverlay();
      toast(active ? "เปิดใช้งานแล้ว" : "ปิดใช้งานแล้ว");
      await load();
    };
    if ($("#sd-reissue", d)) $("#sd-reissue", d).onclick = () => guarded(async () => {
      if (!(await ask({ title: `ออกบัตร QR ใบใหม่ให้ ${fullName(s)}?`, body: "บัตรใบเดิมจะสแกนไม่ผ่านตั้งแต่ตอนนี้ ต้องพิมพ์บัตรใหม่ให้นักเรียน", ok: "ออกบัตรใหม่", danger: true }))) return;
      const c = await post(`/admin/students/${id}/qr-card/reissue`);
      closeOverlay();
      toast(`ออกบัตรใบที่ ${c.version} แล้ว บัตรเดิมใช้ไม่ได้`);
      location.hash = `#/cards?student=${id}`;
    });
    if ($("#sd-off", d)) $("#sd-off", d).onclick = () => guarded(() => toggle(false));
    if ($("#sd-on", d)) $("#sd-on", d).onclick = () => guarded(() => toggle(true));
  }

  function openAdd() {
    const d = drawer("เพิ่มนักเรียน", "เพิ่มทีละคน ถ้ามีหลายคนใช้นำเข้าจาก CSV จะเร็วกว่า", `
      <form id="sa-form" class="stack">
        <label class="field">รหัสนักเรียน<input name="student_code" required maxlength="32"></label>
        <div class="form-grid">
          <label class="field">ชื่อ<input name="first_name" required></label>
          <label class="field">นามสกุล<input name="last_name" required></label>
        </div>
        <label class="field">ชื่อเล่น<input name="nickname"></label>
        <div class="form-grid">
          <label class="field">ห้อง${roomInput("classroom", rooms, st.room)}</label>
          <label class="field">เลขที่<input name="roll_no" type="number" min="1" max="99"></label>
        </div>
        <p class="note" style="margin:0">เลือกห้องที่มี หรือพิมพ์ห้องใหม่ เช่น ม.1/1 ระบบจะสร้างห้องให้เอง</p>
        <div class="form-actions"><button class="btn primary">เพิ่มนักเรียน</button></div>
      </form>`);
    $("#sa-form", d).onsubmit = (e) => {
      e.preventDefault();
      guarded(async () => {
        const f = new FormData(e.target);
        const room = await resolveRoom(rooms, f.get("classroom"));
        await post("/admin/students", { student_code: f.get("student_code").trim(), first_name: f.get("first_name").trim(),
          last_name: f.get("last_name").trim(), nickname: f.get("nickname").trim() || null, classroom_id: room?.id ?? null,
          roll_no: f.get("roll_no") ? +f.get("roll_no") : null });
        closeOverlay();
        toast("เพิ่มนักเรียนแล้ว");
        await load();
      });
    };
  }

  function openImport() {
    const d = drawer("นำเข้ารายชื่อนักเรียน", "รหัสนักเรียนที่มีอยู่แล้วจะอัปเดตข้อมูลคนนั้น ไม่เพิ่มซ้ำ", `
      <ol class="howto">
        <li><b>ดาวน์โหลดแม่แบบ</b> แล้วเปิดด้วย Excel
          <div style="margin-top:8px"><button class="btn sm" type="button" id="si-template">${I.download}แม่แบบรายชื่อ.csv</button></div></li>
        <li><b>กรอกรายชื่อ</b> หนึ่งแถวต่อหนึ่งคน ห้องเขียนแบบ <code>ม.1/1</code> ชื่อเล่นกับเลขที่เว้นว่างได้
          ใช้ไฟล์ของโรงเรียนที่มีอยู่แล้วก็ได้ ขอแค่แถวแรกมีหัวคอลัมน์ รหัสนักเรียน, ชื่อ, นามสกุล</li>
        <li><b>บันทึกเป็น CSV</b> ใน Excel เลือก บันทึกเป็น แล้วเลือกชนิดไฟล์ CSV UTF-8 (หรือ CSV ธรรมดาก็ได้)</li>
        <li><b>เลือกไฟล์</b> ระบบจะตรวจให้ก่อน ยังไม่บันทึกจนกว่าจะกดนำเข้า</li>
      </ol>
      <form id="si-form" class="stack">
        <label class="field">ไฟล์รายชื่อ<input type="file" id="si-file" accept=".csv,.txt,text/csv"></label>
        <details><summary class="muted small" style="cursor:pointer">หรือคัดลอกจาก Excel มาวาง</summary>
          <textarea name="csv" style="margin-top:8px" placeholder="เลือกตารางใน Excel ตั้งแต่แถวหัวคอลัมน์ กด Ctrl+C แล้ววางตรงนี้"></textarea>
          <div class="form-actions" style="margin-top:8px"><button class="btn sm" type="button" id="si-check">ตรวจข้อมูลที่วาง</button></div>
        </details>
        <div id="si-result" aria-live="polite"></div>
      </form>`);
    let text = "";
    $("#si-template", d).onclick = () => downloadCSV("แม่แบบรายชื่อนักเรียน.csv", [["รหัสนักเรียน", "ชื่อ", "นามสกุล", "ชื่อเล่น", "ห้อง", "เลขที่"]]);
    async function check(t) {
      text = t;
      const out = $("#si-result", d);
      out.innerHTML = `<p class="loading">กำลังตรวจไฟล์</p>`;
      let r;
      try { r = await post("/admin/students/import", { csv: text, dry_run: true }); }
      catch (e) { out.innerHTML = `<div class="callout bad"><p>${esc(e.message)}</p></div>`; return; }
      const total = r.created + r.updated;
      out.innerHTML = `<div class="callout ${r.errors.length ? "warn" : "ok"}">
          <p><b>${total ? `พร้อมนำเข้า ${total} คน` : "ไม่มีรายชื่อที่นำเข้าได้"}</b>${total ? ` (เพิ่มใหม่ ${r.created} อัปเดต ${r.updated})` : ""}</p>
          ${r.new_classrooms.length ? `<p>จะสร้างห้องใหม่ ${r.new_classrooms.length} ห้อง: ${r.new_classrooms.map(esc).join(", ")}</p>` : ""}
          ${r.errors.length ? `<p>มีปัญหา ${r.errors.length} จุด แถวเหล่านี้จะข้ามหรือไม่บันทึกเลขที่ แก้ในไฟล์แล้วเลือกใหม่ได้</p>
            <ul>${r.errors.slice(0, 30).map((x) => `<li>${esc(x)}</li>`).join("")}${r.errors.length > 30 ? `<li>และอีก ${r.errors.length - 30} จุด</li>` : ""}</ul>` : ""}
        </div>
        ${total ? `<div class="form-actions" style="margin-top:12px"><button class="btn primary" type="button" id="si-go">นำเข้า ${total} คน</button></div>` : ""}`;
      if (total) $("#si-go", d).onclick = () => guarded(async () => {
        $("#si-go", d).disabled = true;
        const res = await post("/admin/students/import", { csv: text });
        closeOverlay();
        toast(`นำเข้าแล้ว เพิ่มใหม่ ${res.created} คน อัปเดต ${res.updated} คน`);
        await load();
      });
    }
    $("#si-file", d).onchange = async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      if (/\.xlsx?$/i.test(file.name)) { $("#si-result", d).innerHTML = `<div class="callout bad"><p>นี่เป็นไฟล์ Excel ให้เปิดใน Excel แล้วบันทึกเป็น CSV ก่อน</p></div>`; return; }
      await check(await readTextFile(file));
    };
    $("#si-check", d).onclick = () => {
      const t = $("#si-form", d).csv.value;
      if (!t.trim()) { toast("วางข้อมูลก่อน", true); return; }
      check(t);
    };
  }

  $("#st-grades").onclick = (e) => { const b = e.target.closest("[data-grade]"); if (b) { st.grade = b.dataset.grade; st.room = ""; render(); } };
  $("#st-room").onchange = (e) => { st.room = e.target.value; render(); };
  $("#st-q").oninput = (e) => { st.q = e.target.value; render(); };
  $("#st-inactive").onchange = (e) => { st.inactive = e.target.checked; guarded(load); };
  $("#st-add").onclick = openAdd;
  $("#st-import").onclick = openImport;
  $("#st-table").onclick = (e) => {
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (act === "import") { openImport(); return; }
    if (act === "add") { openAdd(); return; }
    if (e.target.id === "st-all") {
      const q = st.q.trim().toLowerCase();
      scope().filter((r) => r.active && (!q || `${r.student_code} ${r.first_name} ${r.last_name} ${r.nickname ?? ""}`.toLowerCase().includes(q)))
        .forEach((r) => (e.target.checked ? st.sel.add(r.id) : st.sel.delete(r.id)));
      render();
      return;
    }
    const cb = e.target.closest("[data-check]");
    if (cb) { const id = +cb.dataset.check; cb.checked ? st.sel.add(id) : st.sel.delete(id); render(); return; }
    if (e.target.closest("td:first-child")) return;
    const tr = e.target.closest("tr[data-id]");
    if (tr) guarded(() => openStudent(+tr.dataset.id));
  };
  await load();
  if (routeQuery().get("import")) { history.replaceState(null, "", "#/students"); openImport(); }
}

// ---------------------------------------------------------------- บัตร QR (แอดมิน)
async function viewCards(el) {
  const rooms = await api("/admin/classrooms");
  const only = routeQuery().get("student");
  const st = { grade: "", room: "" };
  if (!only) {
    const first = rooms.slice().sort((a, b) => byRoom(a.name, b.name))[0];
    if (first) { st.grade = String(first.grade ?? ""); st.room = first.name; }
  }

  el.innerHTML = `
    <div class="page-head no-print">
      <div class="title"><h1>บัตร QR</h1>
        <p class="lede">พิมพ์แจกนักเรียน ใช้เช็กชื่อที่จุดสแกนบัตรข้างประตู สำหรับคนที่ไม่ได้ใช้ใบหน้าหรือสแกนหน้าไม่ผ่าน บัตรมีรหัสลับที่ปลอมไม่ได้</p></div>
      <button class="btn primary" id="c-print">${I.print}พิมพ์</button>
    </div>
    ${only ? `<div class="toolbar no-print"><a class="btn" href="#/cards">ดูบัตรทั้งห้อง</a></div>` : `
    <div class="toolbar no-print" id="c-grades"></div>
    <div class="toolbar no-print"><select id="c-room" aria-label="เลือกห้อง"></select><span class="muted small" id="c-count"></span></div>`}
    <p class="note no-print" style="margin:0 0 14px">พิมพ์บนกระดาษ A4 หน้าละ 10 ใบ ขนาดเท่าบัตรนักเรียน ตั้งค่าเครื่องพิมพ์เป็นขนาดจริง (100%) แล้วตัดตามเส้นประ แนะนำให้เคลือบบัตร</p>
    <div class="cards" id="c-cards"></div>`;

  async function load() {
    if (!only) {
      $("#c-grades").innerHTML = gradeSeg(st.grade);
      $("#c-room").innerHTML = roomOptions(rooms, st.grade, st.room, st.grade ? `ทุกห้องของ ม.${st.grade}` : "ทุกห้อง (ทั้งโรงเรียน)");
    }
    const room = rooms.find((r) => r.name === st.room);
    const qs = new URLSearchParams();
    const many = only && only.includes(",") ? new Set(only.split(",").map(Number)) : null;
    if (only && !many) qs.set("student_id", only);
    else if (room) qs.set("classroom_id", room.id);
    else if (st.grade) qs.set("grade", st.grade);
    $("#c-cards").innerHTML = `<p class="loading">กำลังสร้างบัตร</p>`;
    let cards = await api("/admin/qr-cards?" + qs);
    if (many) cards = cards.filter((c) => many.has(c.student_id));
    if (!only) $("#c-count").textContent = `${cards.length} ใบ`;
    $("#c-cards").innerHTML = cards.length ? cards.map((c) => `
      <article class="qrcard">
        <div class="qr">${c.svg}</div>
        <div class="info">
          <div class="kind">บัตรเช็กชื่อ FaceScanner</div>
          <div class="nm">${esc(c.full_name)}</div>
          <div class="rm">${esc(c.classroom ?? "")}${c.roll_no ? ` เลขที่ ${c.roll_no}` : ""}</div>
          <div class="cd">รหัส ${esc(c.student_code)}${c.version > 1 ? `  ใบที่ ${c.version}` : ""}</div>
          <div class="ft">ใช้ได้เฉพาะเจ้าของบัตร</div>
        </div></article>`).join("") : empty("ไม่มีนักเรียนในห้องนี้");
  }
  $("#c-print").onclick = () => window.print();
  if (!only) {
    $("#c-grades").onclick = (e) => { const b = e.target.closest("[data-grade]"); if (b) { st.grade = b.dataset.grade; st.room = ""; guarded(load); } };
    $("#c-room").onchange = (e) => { st.room = e.target.value; guarded(load); };
  }
  await load();
}

// ---------------------------------------------------------------- เลื่อนชั้น (แอดมิน)
async function viewPromotion(el) {
  let plan = [], rooms = [], checked = null;

  el.innerHTML = `
    <div class="page-head"><div class="title"><h1>เลื่อนชั้นขึ้นปีการศึกษาใหม่</h1>
      <p class="lede">ย้ายนักเรียนทุกห้องขึ้นชั้นถัดไปในครั้งเดียว ใบหน้าที่ลงทะเบียนไว้ใช้ต่อได้ทันที ไม่ต้องสแกนใหม่ และประวัติการมาเรียนเดิมยังอยู่ครบ</p></div></div>
    <div class="card"><div class="table-wrap" id="p-table"></div></div>
    <datalist id="p-rooms"></datalist>
    <div class="steps">
      <button class="btn" id="p-check">ตรวจสอบก่อนเลื่อนชั้น</button>
      <button class="btn primary" id="p-run" disabled>เลื่อนชั้น</button>
      <span class="muted small" id="p-hint">กดตรวจสอบก่อน ระบบจะแสดงผลที่จะเกิดขึ้นโดยยังไม่บันทึก</span>
    </div>
    <div id="p-result" style="margin-top:16px"></div>
    <p class="note">ครูประจำชั้นยังผูกกับชื่อห้องเดิม เช่น ครูของ ม.1/1 จะเห็นนักเรียนที่อยู่ ม.1/1 ในปีใหม่ ถ้าย้ายนักเรียนเป็นรายคนกลางปี ทำได้ที่หน้านักเรียน</p>
    <h2>ประวัติการเลื่อนชั้น</h2>
    <div class="card" id="p-history"></div>`;

  const ACTION = { MOVE: "เลื่อนไปห้อง", GRADUATE: "จบการศึกษา", STAY: "อยู่ห้องเดิม" };

  async function load() {
    [plan, rooms] = await Promise.all([api("/admin/promotion/plan"), api("/admin/classrooms")]);
    checked = null;
    renderPlan();
    await loadHistory();
  }

  function renderPlan() {
    const names = new Set(rooms.map((r) => r.name));
    $("#p-rooms").innerHTML = [...names].sort(byRoom).map((n) => `<option value="${esc(n)}">`).join("");
    $("#p-table").innerHTML = plan.length ? `<table class="promo"><thead><tr><th>ห้องเดิม</th><th class="num">นักเรียน</th><th>ทำอะไร</th><th>ห้องใหม่</th><th></th></tr></thead><tbody>
      ${plan.map((p, i) => `<tr class="${p.action === "STAY" ? "stay" : ""}">
        <td><b>${esc(p.from_name)}</b></td><td class="num">${p.students}</td>
        <td><select data-i="${i}" data-k="action" aria-label="ทำอะไรกับห้อง ${esc(p.from_name)}">${Object.entries(ACTION).map(([v, l]) => `<option value="${v}" ${p.action === v ? "selected" : ""}>${l}</option>`).join("")}</select></td>
        <td>${p.action === "MOVE" ? `<input data-i="${i}" data-k="to_name" list="p-rooms" value="${esc(p.to_name ?? "")}" aria-label="ห้องใหม่ของ ${esc(p.from_name)}">` : `<span class="muted">${p.action === "GRADUATE" ? "ปิดใช้งาน" : "ไม่ย้าย"}</span>`}</td>
        <td class="muted small">${p.action === "MOVE" && p.to_name && !names.has(p.to_name.trim()) ? "ห้องใหม่ ระบบจะสร้างให้" : ""}</td></tr>`).join("")}
      </tbody></table>` : empty("ยังไม่มีนักเรียนในห้องใด", " เพิ่มนักเรียนที่หน้านักเรียนก่อน");
    $("#p-check").disabled = !plan.length;
    $("#p-run").disabled = !checked;
    const n = plan.filter((p) => p.action !== "STAY").reduce((a, p) => a + p.students, 0);
    $("#p-run").textContent = n ? `เลื่อนชั้น ${n} คน` : "เลื่อนชั้น";
  }

  function body() {
    return { rows: plan.map((p) => ({ from_classroom_id: p.from_classroom_id, action: p.action, to_name: p.action === "MOVE" ? (p.to_name ?? "").trim() : null })) };
  }

  async function loadHistory() {
    const rows = await api("/admin/promotion/batches");
    $("#p-history").innerHTML = rows.length ? `<div class="list" style="padding:0 18px">${rows.map((b) => `<div class="item">
      <div class="grow"><div>${fmtDateTime(b.moved_at)}</div><div class="muted small">เลื่อนชั้น ${b.moved} คน${b.graduated ? `, จบการศึกษา ${b.graduated} คน` : ""}</div></div>
      ${b.undone ? chip("OFF", "ยกเลิกแล้ว") : `<button class="btn sm" data-undo="${esc(b.batch_id)}">ยกเลิกชุดนี้</button>`}</div>`).join("")}</div>`
      : empty("ยังไม่เคยเลื่อนชั้น");
  }

  function showResult(r, done) {
    $("#p-result").innerHTML = `<div class="callout ${r.warnings.length ? "warn" : done ? "ok" : ""}">
      <p><b>${done ? "เลื่อนชั้นเรียบร้อย" : "ผลที่จะเกิดขึ้น (ยังไม่ได้บันทึก)"}</b></p>
      <p>${done ? "เลื่อนชั้นแล้ว" : "จะเลื่อนชั้น"} ${r.moved} คน${r.graduated ? `, ${done ? "" : "จะ"}บันทึกว่าจบการศึกษา ${r.graduated} คน` : ""}${r.rooms_created.length ? `, สร้างห้องใหม่ ${r.rooms_created.map(esc).join(", ")}` : ""}</p>
      ${r.warnings.length ? `<p>เลขที่ซ้ำกับคนที่อยู่ในห้องปลายทาง ${r.warnings.length} คน ระบบจะล้างเลขที่ของคนเหล่านี้ไว้ให้ใส่ใหม่</p><ul>${r.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}
      ${done ? `<p style="margin-top:10px"><button class="btn sm" data-undo="${esc(r.batch_id)}">ยกเลิกการเลื่อนชั้นครั้งนี้</button></p>` : ""}</div>`;
  }

  $("#p-table").addEventListener("change", (e) => {
    const t = e.target.closest("[data-i]");
    if (!t) return;
    const p = plan[+t.dataset.i];
    p[t.dataset.k] = t.value;
    if (t.dataset.k === "action" && t.value === "MOVE" && !p.to_name) p.to_name = "";
    checked = null;
    $("#p-result").innerHTML = "";
    renderPlan();
  });
  $("#p-table").addEventListener("input", (e) => {
    if (e.target.dataset.k !== "to_name") return;
    plan[+e.target.dataset.i].to_name = e.target.value;
    if (checked) { checked = null; $("#p-run").disabled = true; $("#p-result").innerHTML = ""; }
  });
  $("#p-check").onclick = () => guarded(async () => {
    const r = await post("/admin/promotion", { ...body(), dry_run: true });
    checked = r;
    showResult(r, false);
    renderPlan();
  });
  $("#p-run").onclick = () => guarded(async () => {
    if (!checked) return;
    const n = checked.moved + checked.graduated;
    if (!(await ask({ title: `เลื่อนชั้นนักเรียน ${n} คน?`, body: "ถ้าผิดพลาด ยกเลิกทั้งชุดได้จากประวัติการเลื่อนชั้นด้านล่าง", ok: "เลื่อนชั้น" }))) return;
    const r = await post("/admin/promotion", body());
    toast(`เลื่อนชั้นแล้ว ${r.moved} คน`);
    await load();
    showResult(r, true);
  });
  el.addEventListener("click", (e) => {
    const b = e.target.closest("[data-undo]");
    if (!b) return;
    guarded(async () => {
      if (!(await ask({ title: "ยกเลิกการเลื่อนชั้นชุดนี้?", body: "นักเรียนจะกลับไปห้องและเลขที่เดิม คนที่ถูกแก้ไขหลังเลื่อนชั้นแล้วจะไม่ถูกย้ายกลับ", ok: "ยกเลิกการเลื่อนชั้น", danger: true }))) return;
      const r = await post(`/admin/promotion/batches/${b.dataset.undo}/undo`);
      toast(`ย้ายกลับห้องเดิมแล้ว ${r.restored} คน`);
      await load();
      $("#p-result").innerHTML = r.skipped.length ? `<div class="callout warn"><p>ไม่ได้ย้ายกลับ ${r.skipped.length} คน</p><ul>${r.skipped.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></div>` : "";
    });
  });
  await load();
}

// ---------------------------------------------------------------- ตั้งค่า (แอดมิน)
function backupPanel(b) {
  const bad = b.error || b.stale;
  const status = b.error ? `สำรองครั้งล่าสุดไม่สำเร็จ: ${esc(b.error)}`
    : !b.last_at ? "ยังไม่มีไฟล์สำรอง"
    : `${b.stale ? "ไม่ได้สำรองมานานเกินรอบ ล่าสุด" : "สำรองล่าสุด"} ${fmtDateTime(b.last_at)} (${Math.max(1, Math.round(b.last_size / 1024))} KB) มี ${b.count} ไฟล์`;
  const extra = !b.extra_folder
    ? `<div class="callout warn"><p>ยังไม่มีสำเนานอกเครื่อง ถ้าคอมพิวเตอร์เครื่องนี้เสีย ไฟล์สำรองจะหายไปด้วย ให้ผู้ดูแลเครื่องตั้งให้สำรองลง USB อีกที่</p>
        <details class="more"><summary>วิธีตั้ง (สำหรับผู้ดูแลเครื่อง)</summary><p>เสียบ USB แล้วสั่งบนเครื่องเซิร์ฟเวอร์ <code>python -m app.cli backup-to E:\\FaceScanner</code></p></details></div>`
    : b.extra_error ? `<div class="callout bad"><p>สำเนาที่สอง: ${esc(b.extra_error)}</p></div>`
    : `<div class="callout ok"><p>สำเนาที่สองที่ <code>${esc(b.extra_folder)}</code> ${b.extra_last_at ? "ล่าสุด " + fmtDateTime(b.extra_last_at) : "ยังไม่มีไฟล์"}</p></div>`;
  return `<div class="about"><h2>สำรองข้อมูล</h2><p>ทำเองทุก ${b.every_hours} ชั่วโมงขณะเซิร์ฟเวอร์เปิด เก็บย้อนหลัง ${b.keep_days} วัน</p></div>
    <div class="stack">
      <div class="callout ${bad ? "bad" : "ok"}"><p>${status}</p></div>
      ${extra}
      <details class="more"><summary>ไฟล์สำรองอยู่ที่ไหน</summary><p class="note" style="margin:0">ไฟล์อยู่ที่ <code>${esc(b.folder)}</code> มีข้อมูลนักเรียนทั้งโรงเรียนและไม่ได้เข้ารหัส กู้คืนได้จากเครื่องเซิร์ฟเวอร์เท่านั้น</p></details>
      <div class="form-actions"><button class="btn" type="button" id="bk-now">สำรองเดี๋ยวนี้</button></div>
    </div>`;
}

function calList(days, none) {
  if (!days.length) return none ? `<p class="muted" style="margin-top:0">${none}</p>` : "";
  return `<div class="list">${days.map((c) => `<div class="item"><div class="grow"><b>${fmtDate(c.day, true)}</b>
    <div class="muted small">${c.is_school_day ? "วันเรียนชดเชย" : "วันหยุด"}${c.note ? ` ${esc(c.note)}` : ""}</div></div>
    <button class="btn sm danger" data-del-day="${c.day}">ลบ</button></div>`).join("")}</div>`;
}

async function viewSettings(el) {
  const TAB_OF = { time: "school", term: "school", cal: "school", dev: "system", backup: "system", tls: "system" };
  let tab = TAB_OF[routeQuery().get("focus")] || "school";
  el.innerHTML = `<div class="page-head"><div class="title"><h1>ตั้งค่า</h1>
      <p class="lede">เรื่องของโรงเรียนตั้งครั้งเดียวต่อภาคเรียน เรื่องเครื่องให้ผู้ดูแลเครื่องดู</p></div></div>
    <div class="seg settings-tabs" id="set-tabs" role="tablist">
      <button type="button" data-tab="school">เวลาและวันเรียน</button><button type="button" data-tab="system">เครื่องสแกนและการสำรองข้อมูล</button></div>
    <div class="settings" id="set"></div>`;
  function showTab() {
    $("#set-tabs").querySelectorAll("button").forEach((b) => { b.classList.toggle("on", b.dataset.tab === tab); b.setAttribute("aria-selected", b.dataset.tab === tab); });
    $("#set").querySelectorAll("[data-tab]").forEach((p) => { p.hidden = p.dataset.tab !== tab; });
  }
  $("#set-tabs").onclick = (e) => { const b = e.target.closest("[data-tab]"); if (b) { tab = b.dataset.tab; showTab(); } };
  async function load() {
    const [cfg, terms, cal, devices, bk] = await Promise.all([api("/admin/config"), api("/admin/terms"), api("/admin/calendar"), api("/admin/devices"), api("/admin/backups")]);
    const today = todayISO();
    $("#set").innerHTML = `
      <section class="panel" id="sec-time" data-tab="school"><div class="about"><h2>เวลาเช็กชื่อ</h2><p>ใช้ตัดสินว่ามาทันหรือสาย</p></div>
        <form id="f-cfg" class="stack">
          <div class="form-grid">
            <label class="field">เริ่มรับเช็กชื่อ<input type="time" name="check_in_open" value="${cfg.check_in_open.slice(0, 5)}" required></label>
            <label class="field">มาทันถึงเวลา<input type="time" name="on_time_until" value="${cfg.on_time_until.slice(0, 5)}" required></label>
            <label class="field">สายกี่ครั้งนับเป็นขาด 1<input type="number" min="1" name="late_per_absence" value="${cfg.late_per_absence}" required></label>
          </div>
          <p class="note" style="margin:0">ถ้าตั้ง "มาทันถึงเวลา" เป็น 08:20 คนที่มา 08:20 ยังไม่สาย เริ่มสายตั้งแต่ 08:21 จนกว่าจะปิดคอมพิวเตอร์</p>
          <div class="form-actions"><button class="btn primary">บันทึกเวลา</button></div>
        </form></section>

      <section class="panel" id="sec-term" data-tab="school"><div class="about"><h2>ภาคเรียน</h2><p>ระบบนับวันเรียนเฉพาะวันจันทร์ถึงศุกร์ที่อยู่ในภาคเรียน</p></div>
        <div>
          ${terms.length ? `<div class="list">${terms.map((t) => `<div class="item"><div class="grow"><b>${esc(t.name)}</b>
            <div class="muted small">${dateRange(t.start_date, t.end_date)}</div></div>
            ${t.start_date <= today && today <= t.end_date ? chip("ON", "ภาคเรียนปัจจุบัน") : ""}</div>`).join("")}</div>` : `<p class="muted" style="margin-top:0">ยังไม่มีภาคเรียน เพิ่มก่อนเริ่มใช้งาน ไม่อย่างนั้นระบบจะไม่นับวันเรียน</p>`}
          <form id="f-term" class="form-grid" style="margin-top:14px">
            <label class="field">ชื่อภาคเรียน<input name="name" placeholder="2/2569" required></label>
            <label class="field">วันเปิดภาค<input type="date" name="start_date" required></label>
            <label class="field">วันปิดภาค<input type="date" name="end_date" required></label>
            <button class="btn">เพิ่มภาคเรียน</button>
          </form>
        </div></section>

      <section class="panel" id="sec-cal" data-tab="school"><div class="about"><h2>วันหยุดและวันเรียนชดเชย</h2><p>เพิ่มวันหยุดนักขัตฤกษ์ก่อนถึงวันนั้น ไม่อย่างนั้นนักเรียนทุกคนจะถูกนับขาด</p></div>
        <div>
          ${calList(cal.filter((c) => c.day >= today).slice(0, 5), "ยังไม่มีวันหยุดที่จะถึง")}
          ${cal.filter((c) => c.day >= today).length > 5 ? `<details class="more"><summary>ดูวันที่จะถึงอีก ${cal.filter((c) => c.day >= today).length - 5} วัน</summary>
            ${calList(cal.filter((c) => c.day >= today).slice(5), "")}</details>` : ""}
          ${cal.some((c) => c.day < today) ? `<details class="more"><summary>วันที่ผ่านไปแล้ว ${cal.filter((c) => c.day < today).length} วัน</summary>
            ${calList(cal.filter((c) => c.day < today).reverse(), "")}</details>` : ""}
          <form id="f-cal" class="form-grid" style="margin-top:14px">
            <label class="field">วันที่<input type="date" name="day" required></label>
            <label class="field">ประเภท<select name="is_school_day"><option value="false">วันหยุด</option><option value="true">วันเรียนชดเชย</option></select></label>
            <label class="field">ชื่อวัน<input name="note" placeholder="วันพ่อแห่งชาติ"></label>
            <button class="btn">เพิ่มวัน</button>
          </form>
        </div></section>

      <section class="panel" id="sec-dev" data-tab="system"><div class="about"><h2>เครื่องสแกน</h2><p>แต่ละเครื่องใช้รหัสลับของตัวเอง ปิดใช้งานได้ถ้าเครื่องหาย</p></div>
        <div>
          ${devices.length ? `<div class="list">${devices.map((d) => `<div class="item"><div class="grow"><b>${esc(d.name)}</b>
            <div class="muted small">${d.active ? (d.last_seen_at ? "ติดต่อล่าสุด " + fmtDateTime(d.last_seen_at) : "ยังไม่เคยติดต่อ") : "ปิดใช้งานแล้ว"}</div></div>
            ${d.active ? `<button class="btn sm danger" data-off-dev="${d.id}" data-name="${esc(d.name)}">ปิดใช้งาน</button>` : chip("OFF", "ปิดใช้งาน")}</div>`).join("")}</div>` : `<p class="muted" style="margin-top:0">ยังไม่มีเครื่องสแกน</p>`}
          <form id="f-dev" class="form-grid" style="margin-top:14px">
            <label class="field">ชื่อเครื่อง<input name="name" placeholder="ประตูหน้า" required></label>
            <button class="btn">สร้างรหัสเครื่อง</button>
          </form>
          <div id="dev-token"></div>
        </div></section>

      <section class="panel" id="sec-backup" data-tab="system">${backupPanel(bk)}</section>

      <section class="panel" id="sec-tls" data-tab="system"><div class="about"><h2>การเชื่อมต่อปลอดภัย</h2><p>https เข้ารหัสรหัสผ่านและข้อมูลนักเรียนระหว่างเครื่องครูกับเซิร์ฟเวอร์</p></div>
        <div>
          <div id="tls-addr"></div>
          ${location.protocol === "https:"
            ? `<div class="callout ok"><p>หน้านี้เชื่อมต่อแบบ https แล้ว</p></div>`
            : `<div class="callout bad"><p>หน้านี้ยังไม่เข้ารหัส รหัสผ่านอาจถูกดักอ่านได้ในเครือข่ายโรงเรียน ให้ผู้ดูแลเครื่องเปิด https</p>
                <details class="more"><summary>วิธีเปิด (สำหรับผู้ดูแลเครื่อง)</summary><p>บนเครื่องเซิร์ฟเวอร์สั่ง <code>python -m app.cli make-cert</code> แล้วเปิดเซิร์ฟเวอร์ด้วย <code>python -m app.serve</code></p></details></div>`}
          <details class="more"><summary>เครื่องครูขึ้นหน้าเตือนว่าไม่ปลอดภัย: ติดตั้งใบรับรอง (ครั้งเดียวต่อเครื่อง)</summary>
          <h3 style="margin-top:12px">คอม Windows</h3>
          <ol class="howto">
            <li>ดาวน์โหลดไฟล์ใบรับรองของโรงเรียน
              <div style="margin-top:8px"><a class="btn sm" href="/ca.crt" download>${I.download}FaceScanner-CA.crt</a></div></li>
            <li>ดับเบิลคลิกไฟล์ กด <b>Install Certificate</b> เลือก <b>Current User</b></li>
            <li>เลือก <b>Place all certificates in the following store</b> กด Browse แล้วเลือก <b>Trusted Root Certification Authorities</b></li>
            <li>กด Next และ Finish แล้วกด Yes ที่หน้าต่างเตือน ปิดเบราว์เซอร์แล้วเปิดใหม่</li>
          </ol>
          <h3>มือถือ Android</h3>
          <ol class="howto">
            <li>เปิดหน้านี้ในมือถือ กดปุ่มดาวน์โหลดด้านบน (ถ้าเปิดหน้านี้ไม่ได้ พิมพ์ที่อยู่เว็บตามด้วย <code>/ca.crt</code>)</li>
            <li>การตั้งค่า &gt; ความปลอดภัย &gt; การเข้ารหัสและข้อมูลเข้าสู่ระบบ &gt; ติดตั้งใบรับรอง &gt; <b>ใบรับรอง CA</b> แล้วเลือกไฟล์ที่ดาวน์โหลด (เมนูแต่ละยี่ห้อชื่อต่างกันเล็กน้อย ค้นในการตั้งค่าว่า "ใบรับรอง")</li>
          </ol>
          <h3>iPhone / iPad</h3>
          <ol class="howto">
            <li>เปิดที่อยู่เว็บตามด้วย <code>/ca.crt</code> ใน <b>Safari</b> กดอนุญาตให้ดาวน์โหลดโปรไฟล์</li>
            <li>การตั้งค่า &gt; ดาวน์โหลดโปรไฟล์แล้ว &gt; ติดตั้ง</li>
            <li>การตั้งค่า &gt; ทั่วไป &gt; เกี่ยวกับ &gt; การตั้งค่าความเชื่อถือใบรับรอง &gt; เปิดสวิตช์ <b>FaceScanner School CA</b></li>
          </ol>
          <p class="note" style="margin:0">ติดตั้งแล้วเปิดเว็บที่ <b>https://</b> ตามด้วยชื่อหรือ IP ของเซิร์ฟเวอร์ ถ้ายังขึ้นหน้าเตือนว่าไม่ปลอดภัย แปลว่ายังติดตั้งไม่ถูกขั้นตอน ห้ามกดข้ามหน้าเตือน</p></details>
        </div></section>`;
    showTab();
    bind();
    api("/admin/server-address").then((a) => { const box = $("#tls-addr"); if (box) { box.innerHTML = addressBox(a); bindCopy(box); } }).catch(() => {});
  }
  const form = (id, fn) => { $(id).onsubmit = (e) => { e.preventDefault(); guarded(() => fn(new FormData(e.target))); }; };
  function bind() {
    form("#f-cfg", async (f) => {
      await put("/admin/config", { check_in_open: f.get("check_in_open") + ":00", on_time_until: f.get("on_time_until") + ":00", late_per_absence: +f.get("late_per_absence") });
      rules = await api("/attendance/rules");
      toast("บันทึกเวลาแล้ว");
    });
    form("#f-term", async (f) => { await post("/admin/terms", Object.fromEntries(f)); toast("เพิ่มภาคเรียนแล้ว"); await load(); });
    form("#f-cal", async (f) => {
      await put(`/admin/calendar/${f.get("day")}`, { is_school_day: f.get("is_school_day") === "true", note: f.get("note") || null });
      toast("เพิ่มวันแล้ว"); await load();
    });
    form("#f-dev", async (f) => {
      const d = await post("/admin/devices", { name: f.get("name") });
      await load();
      $("#dev-token").innerHTML = `<div class="callout warn" style="margin-top:14px">
        <p>รหัสของเครื่อง <b>${esc(d.name)}</b> แสดงครั้งเดียว คัดลอกไปใส่ช่อง <code>device_token</code> ในไฟล์ <code>scanner\\config.json</code> ของคอมพิวเตอร์หน้าประตูตอนนี้ ถ้าปิดหน้านี้ไปแล้วต้องสร้างรหัสใหม่</p>
        <div class="token">${esc(d.token)}</div>
        <div class="form-actions" style="margin-top:10px"><button class="btn sm" type="button" id="dev-copy">${I.copy}คัดลอกรหัส</button></div></div>`;
      $("#dev-copy").onclick = () => copyText(d.token, "คัดลอกรหัสเครื่องแล้ว");
    });
    $("#set").onclick = (e) => guarded(async () => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b.id === "bk-now") {
        b.disabled = true;
        try { $("#sec-backup").innerHTML = backupPanel(await post("/admin/backups")); toast("สำรองข้อมูลแล้ว"); } finally { b.disabled = false; }
      }
      if (b.dataset.delDay) { await api(`/admin/calendar/${b.dataset.delDay}`, { method: "DELETE" }); toast("ลบวันแล้ว"); await load(); }
      if (b.dataset.offDev) {
        if (!(await ask({ title: `ปิดใช้งานเครื่อง ${b.dataset.name}?`, body: "เครื่องนี้จะส่งข้อมูลเช็กชื่อไม่ได้อีก ถ้าจะใช้ต่อต้องสร้างรหัสใหม่", ok: "ปิดใช้งาน", danger: true }))) return;
        await post(`/admin/devices/${b.dataset.offDev}/deactivate`); toast("ปิดใช้งานเครื่องแล้ว"); await load();
      }
    });
  }
  await load();
  const focus = routeQuery().get("focus");
  const sec = focus && $(`#sec-${focus}`);
  if (sec && !sec.hidden) { sec.scrollIntoView({ block: "start" }); sec.classList.add("flash"); $("input", sec)?.focus({ preventScroll: true }); }
}

// ---------------------------------------------------------------- บัญชีผู้ใช้ (แอดมิน)
async function viewUsers(el) {
  let users = [], rooms = [];
  el.innerHTML = `
    <div class="page-head">
      <div class="title"><h1>บัญชีผู้ใช้</h1>
        <p class="lede">ครูประจำชั้นเห็นเฉพาะนักเรียนในห้องของตัวเอง ผู้ดูแลระบบจัดการได้ทุกอย่าง</p></div>
      <button class="btn primary" id="u-add">${I.plus}เพิ่มบัญชีครู</button>
    </div>
    <div id="u-addr"></div>
    <div id="u-gap"></div>
    <div class="card"><div class="table-wrap" id="u-table"></div></div>`;
  api("/admin/server-address").then((a) => { $("#u-addr").innerHTML = addressBox(a); bindCopy($("#u-addr")); }).catch(() => {});

  async function load() {
    [users, rooms] = await Promise.all([api("/admin/users"), api("/admin/classrooms")]);
    render();
  }
  const roomName = (id) => rooms.find((r) => r.id === id)?.name ?? "";

  function render() {
    const staff = users.filter((u) => u.role !== "STUDENT")
      .sort((a, b) => (b.active - a.active) || a.role.localeCompare(b.role) || byRoom(roomName(a.classroom_id), roomName(b.classroom_id)));
    const covered = new Set(users.filter((u) => u.active && u.role === "TEACHER").map((u) => u.classroom_id));
    const gap = rooms.filter((r) => !covered.has(r.id)).sort((a, b) => byRoom(a.name, b.name));
    $("#u-gap").innerHTML = rooms.length && gap.length ? `<div class="callout" style="margin-bottom:16px">
      <p>ห้องที่ยังไม่มีครูประจำชั้นในระบบ ${gap.length} ห้อง: ${gap.map((r) => esc(r.name)).join(", ")}</p></div>` : "";
    $("#u-table").innerHTML = `<table><thead><tr><th>ชื่อ</th><th>ชื่อผู้ใช้</th><th>หน้าที่</th><th>ห้องที่ดูแล</th><th>สถานะ</th></tr></thead><tbody>
      ${staff.map((u) => `<tr class="click ${u.active ? "" : "inactive"}" data-id="${u.id}">
        <td><b>${esc(u.display_name)}</b>${u.id === me.id ? ` <span class="muted small">(คุณ)</span>` : ""}</td>
        <td>${esc(u.username)}</td><td>${ROLE[u.role]}</td>
        <td>${u.role === "TEACHER" ? (u.classroom_id ? esc(roomName(u.classroom_id)) : `<span class="warn-text">ยังไม่เลือกห้อง</span>`) : `<span class="muted">ทุกห้อง</span>`}</td>
        <td>${u.active ? chip("ON", "ใช้งาน") : chip("OFF", "ปิดแล้ว")}</td></tr>`).join("")}</tbody></table>`;
  }

  const roomSelect = (cur) => `<select name="classroom" required>${roomOptions(rooms, "", roomName(cur), "เลือกห้อง")}</select>`;
  const pwField = (label) => `<label class="field">${label}
      <span class="pw"><input name="password" type="text" minlength="10" maxlength="128" required autocomplete="new-password" spellcheck="false">
      <button class="btn" type="button" data-gen>สุ่มให้</button></span></label>
    <p class="note" style="margin:0">อย่างน้อย 10 ตัว ผสมตัวอักษรกับตัวเลขหรือสัญลักษณ์ ห้ามมีชื่อผู้ใช้ รหัสแสดงให้เห็นเพื่อจดส่งให้เจ้าของบัญชี แนะนำให้กดสุ่มให้</p>`;
  const bindGen = (d) => { $("[data-gen]", d).onclick = () => { $("input[name=password]", d).value = genPassword(); }; };

  function handover(title, username, password) {
    drawer(title, "ส่งข้อมูลนี้ให้เจ้าของบัญชี รหัสผ่านจะไม่แสดงอีก", `
      <div class="callout ok"><dl class="kv" style="margin:0">
        <dt>เว็บไซต์</dt><dd>${esc(location.origin)}</dd>
        <dt>ชื่อผู้ใช้</dt><dd><b>${esc(username)}</b></dd>
        <dt>รหัสผ่าน</dt><dd><b class="token" style="display:inline-block">${esc(password)}</b></dd></dl></div>
      <div class="form-actions"><button class="btn" type="button" id="ho-copy">${I.copy}คัดลอกทั้งหมด</button>
        <button class="btn primary" type="button" id="ho-done">เสร็จแล้ว</button></div>`);
    $("#ho-copy").onclick = () => copyText(`เข้าระบบเช็กชื่อ: ${location.origin}\nชื่อผู้ใช้: ${username}\nรหัสผ่าน: ${password}`);
    $("#ho-done").onclick = closeOverlay;
  }

  function openAdd() {
    if (!rooms.length) { toast("ยังไม่มีห้องเรียน นำเข้ารายชื่อนักเรียนก่อน ระบบจะสร้างห้องให้", true); return; }
    const d = drawer("เพิ่มบัญชี", "ครูหนึ่งคนดูแลได้หนึ่งห้อง", `
      <form id="ua-form" class="stack">
        <label class="field">หน้าที่<select name="role"><option value="TEACHER">ครูประจำชั้น</option><option value="ADMIN">ผู้ดูแลระบบ (เห็นทุกห้อง)</option></select></label>
        <label class="field">ชื่อที่แสดง<input name="display_name" required placeholder="ครูสมศรี ใจดี"></label>
        <label class="field" id="ua-room">ห้องที่ดูแล${roomSelect(null)}</label>
        <label class="field">ชื่อผู้ใช้ (ใช้ตอนเข้าระบบ ภาษาอังกฤษหรือตัวเลข)<input name="username" required minlength="3" pattern="[A-Za-z0-9._]+" title="ใช้ได้เฉพาะ a-z, 0-9, จุด และขีดล่าง" placeholder="somsri.j" autocomplete="off" spellcheck="false"></label>
        ${pwField("รหัสผ่านเริ่มต้น")}
        <div class="form-actions"><button class="btn primary">สร้างบัญชี</button></div>
      </form>`);
    bindGen(d);
    $("input[name=password]", d).value = genPassword();
    const f = $("#ua-form", d);
    f.role.onchange = () => { const t = f.role.value === "TEACHER"; $("#ua-room", d).hidden = !t; f.classroom.required = t; };
    f.onsubmit = (e) => {
      e.preventDefault();
      guarded(async () => {
        const fd = new FormData(f);
        const room = rooms.find((r) => r.name === fd.get("classroom"));
        const body = { role: fd.get("role"), display_name: fd.get("display_name").trim(), username: fd.get("username").trim(),
          password: fd.get("password"), classroom_id: fd.get("role") === "TEACHER" ? room?.id ?? null : null };
        await post("/admin/users", body);
        await load();
        handover("สร้างบัญชีแล้ว", body.username, body.password);
      });
    };
  }

  function openUser(id) {
    const u = users.find((x) => x.id === id);
    if (!u) return;
    const self = u.id === me.id;
    const d = drawer(u.display_name, `${ROLE[u.role]}  ชื่อผู้ใช้ ${u.username}`, `
      <form id="ue-form" class="stack">
        <h3>ข้อมูลบัญชี</h3>
        <label class="field">ชื่อที่แสดง<input name="display_name" required value="${esc(u.display_name)}"></label>
        ${u.role === "TEACHER" ? `<label class="field">ห้องที่ดูแล${roomSelect(u.classroom_id)}</label>
          <p class="note" style="margin:0">เปลี่ยนห้องได้ทุกเมื่อ เช่น ตอนขึ้นปีการศึกษาใหม่ ครูต้องออกจากระบบแล้วเข้าใหม่จึงจะเห็นห้องใหม่</p>` : ""}
        <div class="form-actions"><button class="btn primary">บันทึก</button></div>
      </form>
      <form id="up-form" class="stack">
        <h3>${self ? "เปลี่ยนรหัสผ่านของคุณ" : "ตั้งรหัสผ่านใหม่"}</h3>
        ${self ? "" : `<p class="note" style="margin:0">ใช้เมื่อเจ้าของบัญชีลืมรหัสผ่าน รหัสเดิมจะใช้ไม่ได้ทันที</p>`}
        ${pwField("รหัสผ่านใหม่")}
        <div class="form-actions"><button class="btn">ตั้งรหัสผ่านใหม่</button></div>
      </form>
      ${self ? "" : `<section><h3>${u.active ? "ปิดบัญชี" : "เปิดบัญชีอีกครั้ง"}</h3>
        <p class="note">${u.active ? "ใช้เมื่อครูย้ายโรงเรียนหรือเลิกใช้ระบบ เข้าระบบไม่ได้อีก แต่ประวัติที่เคยบันทึกยังอยู่" : "เจ้าของบัญชีจะเข้าระบบได้ด้วยรหัสผ่านเดิม"}</p>
        <div class="form-actions"><button class="btn ${u.active ? "danger" : ""}" type="button" id="ue-toggle">${u.active ? "ปิดบัญชีนี้" : "เปิดบัญชี"}</button></div></section>`}`);
    bindGen(d);
    $("#ue-form", d).onsubmit = (e) => {
      e.preventDefault();
      guarded(async () => {
        const fd = new FormData(e.target);
        const body = { display_name: fd.get("display_name").trim() };
        if (u.role === "TEACHER") { const room = rooms.find((r) => r.name === fd.get("classroom")); if (room) body.classroom_id = room.id; }
        await patch(`/admin/users/${u.id}`, body);
        if (self) { me.display_name = body.display_name; $("#who-name").textContent = me.display_name; }
        closeOverlay(); toast("บันทึกแล้ว"); await load();
      });
    };
    $("#up-form", d).onsubmit = (e) => {
      e.preventDefault();
      guarded(async () => {
        const pw = new FormData(e.target).get("password");
        const r = await post(`/admin/users/${u.id}/password`, { password: pw });
        if (self) {
          // token เดิมใช้ไม่ได้แล้ว (ทุกเครื่องที่เข้าค้างไว้หลุด) -> ใช้ token ใหม่ที่ได้กลับมา
          token = r.access_token;
          try { sessionStorage.setItem("fs_token", token); } catch { /* ignore */ }
          closeOverlay(); toast("เปลี่ยนรหัสผ่านแล้ว เครื่องอื่นที่เข้าบัญชีนี้ค้างไว้จะต้องเข้าสู่ระบบใหม่");
        } else handover("ตั้งรหัสผ่านใหม่แล้ว", u.username, pw);
      });
    };
    if ($("#ue-toggle", d)) $("#ue-toggle", d).onclick = () => guarded(async () => {
      if (u.active && !(await ask({ title: `ปิดบัญชี ${u.display_name}?`, body: "เข้าระบบไม่ได้อีกจนกว่าจะเปิดบัญชีใหม่", ok: "ปิดบัญชี", danger: true }))) return;
      await patch(`/admin/users/${u.id}`, { active: !u.active });
      closeOverlay(); toast(u.active ? "ปิดบัญชีแล้ว" : "เปิดบัญชีแล้ว"); await load();
    });
  }

  $("#u-add").onclick = openAdd;
  $("#u-table").onclick = (e) => { const tr = e.target.closest("tr[data-id]"); if (tr) openUser(+tr.dataset.id); };
  await load();
  if (routeQuery().get("add")) { history.replaceState(null, "", "#/users"); openAdd(); }
}

// ---------------------------------------------------------------- ประวัติดาวน์โหลด (แอดมิน)
async function viewDownloads(el) {
  const KIND = { DAILY: "เช็กชื่อรายวัน", TERM_SUMMARY: "สรุปภาคเรียน" };
  const PAGE = 100;
  const st = { from: "", to: "", user: "", offset: 0 };
  const users = await api("/admin/users");
  el.innerHTML = `
    <div class="page-head"><div class="title"><h1>ประวัติดาวน์โหลด</h1>
      <p class="lede">ไฟล์ข้อมูลนักเรียนที่มีคนโหลดออกไป แก้หรือลบประวัติจากหน้าเว็บไม่ได้</p></div></div>
    <div class="toolbar">
      <select id="d-user" aria-label="ผู้โหลด"><option value="">ทุกคน</option>
        ${users.filter((u) => u.role !== "STUDENT").map((u) => `<option value="${u.id}">${esc(u.display_name)} (${esc(u.username)})</option>`).join("")}</select>
      <input type="date" id="d-from" aria-label="ตั้งแต่วันที่"><span class="muted">ถึง</span><input type="date" id="d-to" aria-label="ถึงวันที่">
      <button class="btn quiet" id="d-clear" type="button">ล้างตัวกรอง</button>
    </div>
    <div class="card"><div class="table-wrap" id="d-table"></div></div>
    <div class="toolbar" id="d-pager" style="margin-top:12px"></div>
    <p class="note">ชื่อเครื่องหาจาก IP ในวง LAN บางเครื่องอาจไม่มีชื่อ และ IP ของเครื่องเดิมเปลี่ยนได้ถ้า router แจกใหม่ ให้ดูร่วมกับชื่อผู้ใช้และเวลา</p>`;

  async function load() {
    const qs = new URLSearchParams({ limit: PAGE, offset: st.offset });
    if (st.user) qs.set("user_id", st.user);
    if (st.from) qs.set("from_day", st.from);
    if (st.to) qs.set("to_day", st.to);
    const { total, rows } = await api("/admin/downloads?" + qs);
    $("#d-table").innerHTML = rows.length ? `<table><thead><tr><th>เมื่อไหร่</th><th>ใคร</th><th>ไฟล์</th><th class="num">จำนวนคน</th><th>จากเครื่อง</th></tr></thead><tbody>
      ${rows.map((r) => `<tr><td>${fmtDateTime(r.at)}</td>
        <td><div class="person"><span>${esc(r.display_name)}</span><span class="code">${esc(r.username)}  ${esc(ROLE[r.role] ?? r.role)}</span></div></td>
        <td class="wrap"><div class="person"><span>${esc(r.filename)}</span><span class="code">${esc(KIND[r.kind] ?? r.kind)}</span></div></td>
        <td class="num">${r.row_count}</td>
        <td><div class="person"><span>${esc(r.hostname ?? "ไม่ทราบชื่อเครื่อง")}</span><span class="code">${esc(r.ip)}  ${esc(r.browser)}</span></div></td></tr>`).join("")}</tbody></table>`
      : empty(st.user || st.from || st.to ? "ไม่มีรายการตรงกับตัวกรอง" : "ยังไม่มีใครดาวน์โหลดไฟล์");
    $("#d-pager").innerHTML = total > PAGE ? `<span class="muted small">รายการที่ ${st.offset + 1} ถึง ${st.offset + rows.length} จาก ${total}</span><span class="grow"></span>
      <button class="btn sm" data-go="-1" ${st.offset ? "" : "disabled"}>ใหม่กว่า</button>
      <button class="btn sm" data-go="1" ${st.offset + rows.length < total ? "" : "disabled"}>เก่ากว่า</button>` : total ? `<span class="muted small">${total} รายการ</span>` : "";
  }
  const bind = (id, key) => { $(id).onchange = (e) => { st[key] = e.target.value; st.offset = 0; guarded(load); }; };
  bind("#d-user", "user"); bind("#d-from", "from"); bind("#d-to", "to");
  $("#d-clear").onclick = () => { st.user = st.from = st.to = ""; st.offset = 0; $("#d-user").value = $("#d-from").value = $("#d-to").value = ""; guarded(load); };
  $("#d-pager").onclick = (e) => { const b = e.target.closest("[data-go]"); if (b) { st.offset = Math.max(0, st.offset + PAGE * +b.dataset.go); guarded(load); } };
  await load();
}

// ---------------------------------------------------------------- นักเรียน: ของฉัน
async function viewMe(el) {
  const d = await api("/me/attendance");
  const s = d.summary;
  const per = rules?.late_per_absence ?? 3;
  const c = { PRESENT: s.present, LATE: s.late, ABSENT: s.absent, LEAVE: s.leave, NOT_YET: 0 };
  el.innerHTML = `
    <div class="page-head"><div class="title"><h1>การมาเรียนของฉัน</h1><p class="lede">ภาคเรียน ${esc(d.term)}</p></div></div>
    <section class="roll">
      <div class="headline"><span class="big">${s.total_absent}<small> ครั้ง</small></span><span class="what">ขาดรวมภาคเรียนนี้ (สาย ${per} ครั้งนับเป็นขาด 1)</span></div>
      ${stackbar(c)}
      <div class="legend">${["PRESENT", "LATE", "ABSENT", "LEAVE"].map((k) => `<button type="button" tabindex="-1"><span class="dot s-${k}"></span>${STATUS[k]} <b>${c[k]}</b></button>`).join("")}</div>
      ${s.late && s.late % per === per - 1 ? `<p class="warn-text" style="margin:12px 0 0">สายอีก 1 ครั้งจะนับเป็นขาดเพิ่ม 1 ครั้ง</p>` : ""}
    </section>
    <h2>ประวัติรายวัน</h2>
    <div class="card"><div class="table-wrap">${d.records.length ? `<table><thead><tr><th>วันที่</th><th>สถานะ</th><th>เวลามาถึง</th><th>บันทึกโดย</th></tr></thead><tbody>
      ${d.records.map((r) => `<tr><td>${fmtDate(r.school_date, true)}</td><td>${chip(r.status)}</td><td class="num">${fmtTime(r.check_in_at)}</td><td class="muted">${esc(METHOD[r.method])}</td></tr>`).join("")}
      </tbody></table>` : empty("ยังไม่มีประวัติในภาคเรียนนี้")}</div></div>`;
  growBars(el);
}

// ---------------------------------------------------------------- boot
if (token) start().catch(showEntry); else showEntry();
