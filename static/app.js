"use strict";
const $ = (s, e = document) => e.querySelector(s);
const $$ = (s, e = document) => Array.from(e.querySelectorAll(s));
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = v => (v === null || v === undefined || v === "") ? "" : (typeof v === "number" ? v.toLocaleString("ko-KR", { maximumFractionDigits: 4 }) : esc(v));
const isNum = v => v !== null && v !== "" && v !== undefined && !isNaN(Number(String(v).replace(/,/g, "")));
let ME = null, INFO = { title: "재고관리", sound: true, digits: 13, modes: [] }, CUR = "scan", CLEAN = null;

// ------------------------------------------------------------------ basics
async function api(name, data) {
  let r, j;
  try { r = await fetch("/api/" + name, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data || {}) }); }
  catch (e) { toast("프로그램과 연결이 끊어졌습니다. 프로그램 창이 켜져 있는지 확인하세요.", true); throw e; }
  try { j = await r.json(); } catch (e) { j = { error: "서버 응답 오류" }; }
  if (r.status === 401 && j.login) { showLogin(); throw new Error("login"); }
  if (!r.ok) { toast(j.error || "오류가 발생했습니다.", true); throw new Error(j.error || "error"); }
  return j;
}
const run = fn => (...a) => Promise.resolve().then(() => fn(...a)).catch(e => { if (e && e.message && !["login", "error"].includes(e.message)) console.warn(e); });
function toast(msg, bad) {
  const d = document.createElement("div"); d.textContent = msg; if (bad) d.className = "bad";
  $("#toast").appendChild(d); setTimeout(() => d.remove(), bad ? 6000 : 3200);
}
let ac = null;
function beep(n = 3) {
  if (!INFO.sound) return;
  try {
    ac = ac || new (window.AudioContext || window.webkitAudioContext)();
    if (ac.state === "suspended") ac.resume();
    // 소리 3종: 1 = 정상(높고 짧은 '삑' 1번) / 2 = 자료 없음(중간 음 '삑삑' 2번) / 3 = 자리수 틀림(낮고 긴 '부~' 3번)
    const P = { 1: ["sine", 1900, 0.13, 0.16, 0.3], 2: ["square", 1000, 0.14, 0.22, 0.2], 3: ["sawtooth", 420, 0.30, 0.38, 0.25] }[n] || ["square", 1500, 0.17, 0.26, 0.22];
    for (let i = 0; i < n; i++) {
      const o = ac.createOscillator(), g = ac.createGain(); o.type = P[0]; o.frequency.value = P[1];
      o.connect(g); g.connect(ac.destination);
      const t = ac.currentTime + i * P[3]; g.gain.setValueAtTime(P[4], t); g.gain.setValueAtTime(0, t + P[2]); o.start(t); o.stop(t + P[2] + 0.03);
    }
  } catch (e) { }
}
window.__beeps = 0;
const _beep = beep; beep = function (n) { window.__beeps++; _beep(n); };

function dialog({ title = "", html = "", buttons = [{ t: "확인", v: true, cls: "pri" }], mount, wide }) {
  return new Promise(res => {
    const m = $("#modal"); m.classList.remove("hide");
    m.innerHTML = `<div class="box" ${wide ? 'style="width:min(900px,94vw)"' : ""}>${title ? `<h3>${esc(title)}</h3>` : ""}<div class="bd">${html}</div><div class="btns">${buttons.map((b, i) => `<button data-i="${i}" class="${b.cls || ""}">${esc(b.t)}</button>`).join("")}</div></div>`;
    const box = $(".box", m), close = v => { m.classList.add("hide"); m.innerHTML = ""; res(v); };
    if (mount) mount(box, close);
    $$("button[data-i]", box).forEach(bt => bt.onclick = () => {
      const b = buttons[+bt.dataset.i]; let v = b.v;
      if (typeof v === "function") { v = v(box); if (v === false) return; }
      close(v);
    });
    const f = $("input,select,textarea", box) || $("button.pri", box); if (f) f.focus();
    box.addEventListener("keydown", e => { if (e.key === "Enter" && e.target.tagName === "INPUT") { const p = $("button.pri", box); if (p) p.click(); } });
  });
}
const info = msg => dialog({ html: `<div class="msg">${esc(msg)}</div>` });
const ask = (msg, ok = "확인", danger) => dialog({ html: `<div class="msg">${esc(msg)}</div>`, buttons: [{ t: "취소", v: false }, { t: ok, v: true, cls: danger ? "danger" : "pri" }] });
const choose = (msg, labels) => dialog({ html: `<div class="msg">${esc(msg)}</div>`, buttons: labels.map((t, i) => ({ t, v: i, cls: i === 0 ? "pri" : "" })) }).then(v => v === undefined ? -1 : v);
function busy(msg) {
  const m = $("#modal"); m.classList.remove("hide"); m.innerHTML = `<div class="box"><div class="msg">⏳ ${esc(msg)}</div><small style="color:var(--mut)">큰 파일은 몇십 초 걸릴 수 있습니다. 창을 닫지 마세요.</small></div>`;
  return () => { m.classList.add("hide"); m.innerHTML = ""; };
}
const SKINS = ["기본", "숲", "자두", "노을", "야간"];
function applySkin(n) { if (!SKINS.includes(n)) n = "기본"; document.body.dataset.skin = n; }
function curSkin() { let n = ""; try { n = localStorage.getItem("skin") || ""; } catch (e) { } return SKINS.includes(n) ? n : (INFO && SKINS.includes(INFO.skin) ? INFO.skin : "기본"); }
const cellv = v => (v === null || v === undefined || v === "") ? "" : (typeof v === "number" ? num(v) : esc(v));
// 필드 고르기 목록 (체크 + ▲▼ 로 순서). items:[{k,t,grp}], sel:[k...] -> getSel()
function fieldList(box, items, sel, opt = {}) {
  let order = sel.filter(k => items.some(i => i.k === k)).concat(items.map(i => i.k).filter(k => !sel.includes(k)));
  const on = new Set(sel.filter(k => items.some(i => i.k === k)));
  const name = k => (items.find(i => i.k === k) || {}).t || k, grp = k => (items.find(i => i.k === k) || {}).grp || "";
  const draw = () => {
    box.innerHTML = `<div class="row" style="margin-bottom:6px"><button data-a="all">모두 선택</button><button data-a="none">모두 해제</button><span style="color:var(--mut)">체크한 순서대로(▲▼로 바꿈) 표시·저장됩니다</span></div>
    <div class="fl">${order.map((k, i) => `<div class="fli"><label><input type="checkbox" data-k="${esc(k)}" ${on.has(k) ? "checked" : ""} style="width:auto"> ${esc(name(k))}${grp(k) && opt.grp ? ` <small style="color:var(--mut)">${esc(grp(k))}</small>` : ""}</label><span><button data-u="${i}" ${i ? "" : "disabled"}>▲</button><button data-d="${i}" ${i < order.length - 1 ? "" : "disabled"}>▼</button></span></div>`).join("")}</div>`;
    box.querySelectorAll("[data-k]").forEach(c => c.onchange = () => { c.checked ? on.add(c.dataset.k) : on.delete(c.dataset.k); if (opt.onchange) opt.onchange(); });
    box.querySelectorAll("[data-u]").forEach(b => b.onclick = () => { const i = +b.dataset.u;[order[i - 1], order[i]] = [order[i], order[i - 1]]; draw(); if (opt.onchange) opt.onchange(); });
    box.querySelectorAll("[data-d]").forEach(b => b.onclick = () => { const i = +b.dataset.d;[order[i + 1], order[i]] = [order[i], order[i + 1]]; draw(); if (opt.onchange) opt.onchange(); });
    box.querySelectorAll("[data-a]").forEach(b => b.onclick = () => { if (b.dataset.a === "all") order.forEach(k => on.add(k)); else on.clear(); draw(); if (opt.onchange) opt.onchange(); });
  };
  draw();
  return () => order.filter(k => on.has(k));
}
// 스캔조회·집계결과에 보일 DB 필드 고르기
async function viewPick() {
  const S = await getSettings(); if (!S.db_cols.length) return info("DB가 비어 있습니다. 먼저 [DB] 메뉴에서 DB 파일을 불러오세요.");
  const items = S.db_cols.map(c => ({ k: c, t: c }));
  let get; const r = await dialog({ title: "화면에 보일 DB 필드 고르기", wide: true, html: `<div class="note">스캔입력·집계결과 표에 보여 줄 DB 필드를 고르세요. (이 PC·폰 모든 화면에 같이 적용됩니다)</div><div id="fl"></div>`, mount: b => { get = fieldList(b.querySelector("#fl"), items, S.view_cols); }, buttons: [{ t: "취소", v: null }, { t: "적용", v: () => get(), cls: "pri" }] });
  if (!r) return false; await api("view_set", { cols: r }); await getSettings(); return true;
}
// PC 에 내보내기 (집계결과): kind = result(머리말 포함) | pcdown
async function exportDialog(kind, title) {
  const ef = await api("export_fields"); let get;
  const r = await dialog({ title: title || "내보낼 필드 고르기", wide: true, html: `<div class="row" style="margin-bottom:8px"><div><label>파일 형식</label><select id="fm"><option value="xlsx">엑셀 (.xlsx)</option><option value="csv">CSV (.csv)</option></select></div></div><div id="fl"></div>`,
    mount: b => { get = fieldList(b.querySelector("#fl"), ef.fields, ef.default, { grp: true }); }, buttons: [{ t: "취소", v: null }, { t: "PC에 다운로드", v: b => { const f = get(); if (!f.length) { toast("필드를 하나 이상 고르세요.", true); return false; } return { f, fmt: b.querySelector("#fm").value }; }, cls: "pri" }] });
  if (!r) return; await api("export_set", { cols: r.f });
  download(`/download/${kind}?fmt=${r.fmt}&f=${encodeURIComponent(r.f.join("|"))}`);
}
async function dbExportDialog() {
  const S = await getSettings(); if (!S.db_cols.length) return info("DB가 비어 있습니다.");
  let get; const items = S.db_cols.map(c => ({ k: c, t: c }));
  const r = await dialog({ title: "DB 내보내기 — 필드 고르기", wide: true, html: `<div class="row" style="margin-bottom:8px"><div><label>파일 형식</label><select id="fm"><option value="xlsx">엑셀 (.xlsx)</option><option value="csv">CSV (.csv)</option></select></div></div><div id="fl"></div>`,
    mount: b => { get = fieldList(b.querySelector("#fl"), items, S.db_cols); }, buttons: [{ t: "취소", v: null }, { t: "PC에 다운로드", v: b => { const f = get(); if (!f.length) { toast("필드를 하나 이상 고르세요.", true); return false; } return { f, fmt: b.querySelector("#fm").value }; }, cls: "pri" }] });
  if (!r) return; download(`/download/db?fmt=${r.fmt}&f=${encodeURIComponent(r.f.join("|"))}`);
}
// DB 필드 관리 (추가·이름바꾸기·순서·삭제)
async function fieldManage() {
  let S = await getSettings(), box;
  const draw = () => {
    box.innerHTML = `<div class="note">DB 의 필드(열)를 추가하거나 이름·순서를 바꾸고 지울 수 있습니다. 바코드 필드는 지울 수 없습니다.</div>
    <div class="row" style="margin-bottom:8px"><input id="nf" placeholder="새 필드 이름 (예: 위치, 재고수량, 비고)" style="flex:1;min-width:200px"><input id="nd" placeholder="모든 줄에 넣을 기본값(선택)" style="width:210px"><button id="na" class="pri">➕ 필드 추가</button></div>
    <div class="fl">${S.db_cols.map((c, i) => `<div class="fli"><span>${i + 1}. <b>${esc(c)}</b>${c === S.map_bc ? ' <small style="color:#2f6fed">바코드</small>' : ""}</span><span><button data-u="${i}" ${i ? "" : "disabled"}>▲</button><button data-d="${i}" ${i < S.db_cols.length - 1 ? "" : "disabled"}>▼</button><button data-r="${i}">이름 변경</button><button class="danger" data-x="${i}" ${c === S.map_bc ? "disabled" : ""}>삭제</button></span></div>`).join("") || '<div class="note">필드가 없습니다. 먼저 DB 파일을 불러오세요.</div>'}</div>`;
    const act = fn => run(async () => { await fn(); S = await getSettings(); draw(); });
    box.querySelector("#na").onclick = act(async () => { await api("field_add", { name: box.querySelector("#nf").value, default: box.querySelector("#nd").value }); toast("필드를 추가했습니다."); });
    box.querySelectorAll("[data-u]").forEach(b => b.onclick = act(() => api("field_move", { name: S.db_cols[+b.dataset.u], delta: -1 })));
    box.querySelectorAll("[data-d]").forEach(b => b.onclick = act(() => api("field_move", { name: S.db_cols[+b.dataset.d], delta: 1 })));
    box.querySelectorAll("[data-r]").forEach(b => b.onclick = act(async () => { const old = S.db_cols[+b.dataset.r]; const n = prompt("새 이름", old); if (n && n !== old) await api("field_rename", { old, new: n }); }));
    box.querySelectorAll("[data-x]").forEach(b => b.onclick = act(async () => { const n = S.db_cols[+b.dataset.x]; if (confirm(`'${n}' 필드와 모든 줄의 그 칸 값을 지웁니다. 계속할까요?`)) await api("field_delete", { name: n }); }));
  };
  await dialog({ title: "DB 필드 관리", wide: true, html: '<div id="fm"></div>', mount: b => { box = b.querySelector("#fm"); draw(); }, buttons: [{ t: "닫기", v: true, cls: "pri" }] });
}
function pickFile(accept = ".xlsx,.xls,.csv,.txt,.tsv") {
  return new Promise(res => { const i = document.createElement("input"); i.type = "file"; i.accept = accept; i.onchange = () => res(i.files[0] || null); i.click(); });
}
async function download(url) {
  const done = busy("파일을 만드는 중…");
  try {
    const r = await fetch(url);
    if (!r.ok) { let m = "파일을 만들지 못했습니다."; try { m = (await r.json()).error || m; } catch (e) { } toast(m, true); return; }
    let name = "download.xlsx"; const mm = /filename\*=UTF-8''([^;]+)/i.exec(r.headers.get("content-disposition") || ""); if (mm) name = decodeURIComponent(mm[1]);
    const blob = await r.blob(), a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 20000);
  } finally { done(); }
}

// ------------------------------------------------------------------ login / session
function showLogin(msg) {
  ME = null; $("#app").classList.add("hide");
  const L = $("#login"); L.classList.remove("hide");
  L.innerHTML = `<div class="lb"><h1>${esc(INFO.title)}</h1><p>로그인하세요 <span style="float:right;font-size:12px">ver ${esc(INFO.version || "")}</span></p>
    <input id="lu" placeholder="아이디" autocomplete="username"><input id="lp" type="password" placeholder="비밀번호" autocomplete="current-password">
    <div id="le" class="note err hide"></div><button class="pri" id="lgo">로그인</button>
    <p style="margin-top:12px;font-size:12px">처음 설치 후 기본 관리자 계정: <b>admin</b> / 비밀번호 <b>admin</b> (첫 로그인 때 바꿉니다)</p></div>`;
  document.title = INFO.title;
  const go = async () => {
    try { const j = await api("login", { username: $("#lu").value, password: $("#lp").value }); ME = j.user; await start(); }
    catch (e) { const el = $("#le"); el.textContent = e && e.message && e.message.includes("너무 많이") ? e.message : "아이디 또는 비밀번호가 맞지 않습니다."; el.classList.remove("hide"); $("#lp").value = ""; $("#lp").focus(); }
  };
  $("#lgo").onclick = go; $("#lp").onkeydown = e => { if (e.key === "Enter") go(); }; $("#lu").onkeydown = e => { if (e.key === "Enter") $("#lp").focus(); };
  $("#lu").focus();
}
async function boot() {
  INFO = await api("info");
  ME = INFO.user;
  if (!ME) return showLogin();
  start();
}
async function start() {
  INFO = await api("info"); ME = INFO.user;
  $("#login").classList.add("hide"); $("#app").classList.remove("hide"); if (innerWidth <= 760) $("#side").classList.add("collapsed");
  $("#appTitle").textContent = INFO.title; document.title = INFO.title;
  $("#ver").textContent = "ver " + INFO.version;
  $("#titleEdit").classList.toggle("hide", ME.role !== "admin");
  if (!$("#bnav")) {
    const bn = document.createElement("nav"); bn.id = "bnav";
    bn.innerHTML = [["live", "📡", "실시간"], ["inv", "📋", "재고조사"], ["scan", "📷", "스캔입력"], ["result", "📊", "집계"], ["", "☰", "메뉴"]].map(([k, ic, t]) => `<a data-b="${k}"><span>${ic}</span>${t}</a>`).join("");
    document.body.appendChild(bn);
    bn.querySelectorAll("a").forEach(x => x.onclick = () => { if (x.dataset.b) { $("#side").classList.add("collapsed"); location.hash = x.dataset.b; } else $("#side").classList.toggle("collapsed"); });
  }
  $("#who").innerHTML = `${esc(ME.label)} <span class="role">${ME.role === "admin" ? "관리자" : "작업자"}</span>`;
  buildMenu();
  applySkin(curSkin());
  if (!$("#skinSel")) { const f = $("#sidefoot"); const sel = document.createElement("select"); sel.id = "skinSel"; sel.title = "화면 스킨 (이 기기에만 적용)"; sel.innerHTML = SKINS.map(k => `<option value="${k}">🎨 스킨: ${k}</option>`).join(""); sel.onchange = () => { try { localStorage.setItem("skin", sel.value); } catch (e) { } applySkin(sel.value); }; f.insertBefore(sel, f.firstChild); }
  $("#skinSel").value = curSkin();
  if (ME.must_change) await changePw(true);
  go((location.hash || "#scan").slice(1));
}
async function changePw(force) {
  for (; ;) {
    const r = await dialog({
      title: force ? "비밀번호를 새로 정해 주세요" : "비밀번호 변경",
      html: `${force ? '<div class="note">처음 로그인했거나 관리자가 비밀번호를 초기화했습니다. 새 비밀번호를 정해야 계속할 수 있습니다.</div>' : ""}
        <div class="cols2" style="grid-template-columns:1fr"><div><label>현재 비밀번호</label><input type="password" id="pw0"></div>
        <div><label>새 비밀번호 (4자 이상)</label><input type="password" id="pw1"></div><div><label>새 비밀번호 확인</label><input type="password" id="pw2"></div></div>`,
      buttons: (force ? [] : [{ t: "취소", v: null }]).concat([{ t: "변경", v: b => ({ o: $("#pw0", b).value, n: $("#pw1", b).value, c: $("#pw2", b).value }), cls: "pri" }])
    });
    if (!r) return;
    if (r.n !== r.c) { toast("새 비밀번호 확인이 다릅니다.", true); continue; }
    try { await api("password", { old: r.o, new: r.n }); toast("비밀번호를 바꿨습니다."); ME.must_change = false; return; } catch (e) { }
  }
}
$("#logoutBtn").onclick = run(async () => { await api("logout"); location.hash = ""; showLogin(); });
$("#pwBtn").onclick = run(() => changePw(false));
$("#titleEdit").onclick = run(async () => {
  const v = await dialog({ title: "프로그램 이름 바꾸기", html: `<div class="note">화면 맨 위와 로그인 화면에 표시됩니다.</div><input id="tt" style="width:100%" value="${esc(INFO.title)}">`, buttons: [{ t: "취소", v: null }, { t: "저장", v: b => $("#tt", b).value, cls: "pri" }] });
  if (v === null || v === undefined) return;
  await api("settings_save", { app_title: v }); INFO = await api("info");
  $("#appTitle").textContent = INFO.title; document.title = INFO.title; toast("프로그램 이름을 바꿨습니다.");
});
$("#quitBtn").onclick = run(async () => {
  if (!await ask("프로그램을 종료할까요?\n(종료하면 이 창은 사용할 수 없고, 다시 실행해야 합니다. 자료는 저장되어 있습니다.)", "종료", true)) return;
  try { await api("quit"); } catch (e) { return; }
  document.body.innerHTML = '<div style="padding:60px;text-align:center;font-size:20px;color:var(--navy)">프로그램이 종료되었습니다.<br><small style="color:var(--mut)">이 창을 닫아 주세요.</small></div>';
  setTimeout(() => { try { window.close(); } catch (e) { } }, 300);
});
$("#menuBtn").onclick = () => $("#side").classList.toggle("collapsed");

// ------------------------------------------------------------------ menu / router
const MENU = [
  ["작업", [["scan", "📷", "스캔입력"], ["live", "📡", "실시간 스캔"], ["inv", "📋", "재고조사"], ["receive", "📥", "입고검수"], ["reprice", "🏷", "가격변경"], ["result", "📊", "집계결과"], ["upload", "⬆", "PC 업로드"], ["vendor", "🔄", "업체파일 변환"]]],
  ["조회·수정", [["price", "💲", "가격조회"], ["edit", "✎", "상품 조회수정"], ["works", "🗂", "보관조회·작업목록"], ["cal", "📅", "작업 달력"], ["trace", "🔎", "작업검색"], ["find", "📦", "보관함검색"]]],
  ["자료", [["db", "🗃", "DB"], ["master", "💾", "DB_백업"], ["store", "🏬", "보관함"], ["log", "📜", "작업기록"]]],
  ["관리", [["users", "👥", "직원·계정", 1], ["settings", "⚙", "설정", 1], ["data", "🛠", "데이터 관리", 1], ["audit", "🧾", "접속·관리 기록", 1]]],
  ["도움말", [["help", "❓", "사용 안내"]]]
];
// 저장된 메뉴 순서(그룹 순서 + 그룹 안 항목 순서)를 기본 메뉴에 적용. 저장본에 없는 새 항목은 뒤에 붙는다
function orderedMenu() {
  const saved = (INFO && INFO.menu_order) || [], byG = new Map(MENU.map(([g, it]) => [g, it]));
  const all = new Map(); MENU.forEach(([g, it]) => it.forEach(i => all.set(i[0], i)));
  const used = new Set(), out = [];
  saved.forEach(([g, ids]) => { const items = []; (ids || []).forEach(k => { if (all.has(k) && !used.has(k)) { used.add(k); items.push(all.get(k)); } }); if (items.length) out.push([g, items]); });
  MENU.forEach(([g, it]) => { const rest = it.filter(i => !used.has(i[0])); if (!rest.length) return; const f = out.find(o => o[0] === g); if (f) f[1].push(...rest); else out.push([g, rest]); });
  return out;
}
async function menuOrderDialog() {
  let cur = orderedMenu().map(([g, it]) => [g, it.map(i => i[0])]), box;
  const nm = k => { for (const [, it] of MENU) for (const i of it) if (i[0] === k) return i[1] + " " + i[2]; return k; };
  const mv = (a, i, d) => { const j = i + d; if (j < 0 || j >= a.length) return; [a[i], a[j]] = [a[j], a[i]]; };
  const draw = () => {
    box.innerHTML = `<div class="note">그룹과 메뉴를 ▲▼로 옮기세요. 메뉴를 다른 그룹으로 보내려면 ◀▶(이전·다음 그룹)을 누르세요. [적용]하면 모든 사용자 화면에 반영됩니다.</div>` +
      cur.map(([g, ids], gi) => `<div class="card" style="margin-bottom:8px;padding:8px 10px"><div class="fli" style="border:0"><b>${esc(g)}</b><span><button data-gu="${gi}" ${gi ? "" : "disabled"}>▲ 그룹</button><button data-gd="${gi}" ${gi < cur.length - 1 ? "" : "disabled"}>▼ 그룹</button></span></div><div class="fl" style="max-height:none">${ids.map((k, i) => `<div class="fli"><span>${esc(nm(k))}</span><span><button data-u="${gi},${i}" ${i ? "" : "disabled"}>▲</button><button data-d="${gi},${i}" ${i < ids.length - 1 ? "" : "disabled"}>▼</button><button data-l="${gi},${i}" ${gi ? "" : "disabled"}>◀</button><button data-r="${gi},${i}" ${gi < cur.length - 1 ? "" : "disabled"}>▶</button></span></div>`).join("")}</div></div>`).join("");
    const on = (sel, f) => box.querySelectorAll(sel).forEach(b => b.onclick = () => { f(b.dataset[Object.keys(b.dataset)[0]].split(",").map(Number)); cur = cur.filter(c => c[1].length); draw(); });
    on("[data-gu]", ([g]) => mv(cur, g, -1)); on("[data-gd]", ([g]) => mv(cur, g, 1));
    on("[data-u]", ([g, i]) => mv(cur[g][1], i, -1)); on("[data-d]", ([g, i]) => mv(cur[g][1], i, 1));
    on("[data-l]", ([g, i]) => { const [k] = cur[g][1].splice(i, 1); cur[g - 1][1].push(k); });
    on("[data-r]", ([g, i]) => { const [k] = cur[g][1].splice(i, 1); cur[g + 1][1].unshift(k); });
  };
  const r = await dialog({ title: "왼쪽 메뉴 순서 설정", wide: true, html: '<div id="mo"></div>', mount: b => { box = b.querySelector("#mo"); draw(); }, buttons: [{ t: "취소", v: null }, { t: "기본 순서로", v: "reset" }, { t: "적용", v: "ok", cls: "pri" }] });
  if (!r) return;
  const order = r === "reset" ? [] : cur;
  await api("menu_set", { order }); INFO.menu_order = order; buildMenu(); $$("#menu a").forEach(a => a.classList.toggle("on", a.dataset.k === CUR)); toast("메뉴 순서를 적용했습니다.");
}
// 왼쪽 메뉴: "작업" 그룹은 항상 펼침, 나머지는 + / − 로 접고 펼치는 트리 (펼침 상태는 기억)
function menuOpenSet() { try { return new Set(JSON.parse(localStorage.getItem("menu_open") || "[]")); } catch (e) { return new Set(); } }
function buildMenu() {
  const open = menuOpenSet(), cur = (location.hash || "").slice(1);
  $("#menu").innerHTML = orderedMenu().map(([g, items]) => {
    const it = items.filter(i => !i[3] || ME.role === "admin");
    if (!it.length) return "";
    const fixed = g === "작업", on = fixed || open.has(g) || it.some(i => i[0] === cur);
    return `<div class="grp ${fixed ? "fixed" : ""}" data-g="${esc(g)}">${fixed ? "" : `<span class="pm">${on ? "−" : "+"}</span>`}${esc(g)}</div><div class="gi ${on ? "" : "hide"}">${it.map(([k, ic, t]) => `<a data-k="${k}"><span class="ic">${ic}</span>${t}</a>`).join("")}</div>`;
  }).join("");
  $$("#menu a").forEach(a => a.onclick = () => { location.hash = a.dataset.k; if (innerWidth <= 760) $("#side").classList.add("collapsed"); });
  $$("#menu .grp:not(.fixed)").forEach(g => g.onclick = () => {
    const box = g.nextElementSibling, o = box.classList.toggle("hide") === false; g.querySelector(".pm").textContent = o ? "−" : "+";
    const s = menuOpenSet(); o ? s.add(g.dataset.g) : s.delete(g.dataset.g); try { localStorage.setItem("menu_open", JSON.stringify([...s])); } catch (e) { }
  });
}
window.addEventListener("hashchange", () => { if (ME) go(location.hash.slice(1)); });
function go(k) {
  if (!PAGES[k]) k = "scan";
  { const a = document.querySelector(`#menu a[data-k="${k}"]`); if (a && a.parentElement.classList.contains("hide")) { a.parentElement.classList.remove("hide"); const pm = a.parentElement.previousElementSibling.querySelector(".pm"); if (pm) pm.textContent = "−"; } }
  if (CLEAN) { try { CLEAN(); } catch (e) { } CLEAN = null; }
  CUR = k;
  document.querySelectorAll("#bnav a").forEach(x => x.classList.toggle("on", x.dataset.b === k));
  $$("#menu a").forEach(a => a.classList.toggle("on", a.dataset.k === k));
  const main = $("#main"); main.innerHTML = ""; main.scrollTop = 0;
  const m = document.createElement("div"); main.appendChild(m);   // a fresh container per page: a slow page can never draw over the next one
  Promise.resolve(PAGES[k](m)).catch(e => { if (!["login", "error"].includes(e && e.message)) console.error(e); });
}

// ------------------------------------------------------------------ editable grid (spreadsheet-like)
class Grid {
  constructor(host, table, o = {}) {
    this.host = host; this.table = table; this.o = o; this.page = 1; this.q = ""; this.size = o.size || 100; this.sel = new Set(); this.cur = null; this.anchor = null; this.mode = "nav";
    this.sort = null; this.desc = false; this.composing = false;
    host.innerHTML = `<div class="pager noprint"><input class="gq" placeholder="${esc(o.searchHint || "검색 (바코드·상품명 …)")}" style="width:240px"><button class="gs">검색</button>
      <button class="gp">◀</button><span class="info"></span><button class="gn">▶</button>
      <select class="gz"><option>50</option><option selected>100</option><option>200</option><option>500</option></select><span class="info">줄씩</span>${o.toolbar || ""}</div>
      <div class="tw ${o.tall === false ? "" : "tall"}"><div class="tin" style="position:relative"></div></div>`;
    this.tw = $(".tw", host); this.tin = $(".tin", host);
    $(".gz", host).value = String(this.size);
    $(".gs", host).onclick = () => { this.q = $(".gq", host).value; this.page = 1; this.load(); };
    $(".gq", host).onkeydown = e => { if (e.key === "Enter") $(".gs", host).click(); };
    $(".gp", host).onclick = () => { if (this.page > 1) { this.page--; this.load(); } };
    $(".gn", host).onclick = () => { if (this.page * this.size < this.data.total) { this.page++; this.load(); } };
    $(".gz", host).onchange = e => { this.size = +e.target.value; this.page = 1; this.load(); };
    this.tw.addEventListener("mousedown", e => this.mouse(e));
    this.tw.addEventListener("dblclick", e => { const td = e.target.closest("td[data-c]"); if (td) this.beginEdit(+td.parentNode.dataset.r, +td.dataset.c, null); });
  }
  get editable() { return this.o.editable !== false; }
  ro(c) { return !this.editable || (this.o.readonlyCols || []).includes(c); }
  async load() {
    const j = await api("grid", { table: this.table, q: this.q, page: this.page, size: this.size, sort: this.sort, desc: this.desc });
    this.data = j; this.sel.clear(); this.cur = this.cur && this.cur[0] < j.rows.length ? this.cur : null; this.render();
    if (this.o.onload) this.o.onload(j);
  }
  render() {
    const j = this.data, pages = Math.max(1, Math.ceil(j.total / j.size));
    $(".pager .info", this.host).textContent = `${j.total.toLocaleString()}건 · ${j.page}/${pages} 쪽`;
    let h = `<table class="t"><thead><tr><th>#</th>${j.cols.map(c => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>`;
    j.rows.forEach((r, ri) => {
      h += `<tr data-r="${ri}"><td class="rn">${(j.page - 1) * j.size + ri + 1}</td>`;
      j.cols.forEach((c, ci) => { const v = r.v[ci]; h += `<td data-c="${ci}" class="${typeof v === "number" ? "n" : ""} ${this.ro(ci) ? "ro" : ""}">${esc(v)}</td>`; });
      h += "</tr>";
    });
    h += "</tbody></table>"; if (!j.rows.length) h += '<div class="note" style="margin:12px">표시할 줄이 없습니다.</div>';
    this.tin.innerHTML = h;
    // one persistent input element: it keeps the keyboard focus, so Korean IME typing starts a cell edit without losing the first letter
    const ed = this.ed = document.createElement("input");
    ed.className = "gedit"; ed.autocomplete = "off"; ed.spellcheck = false;
    ed.style.cssText = "position:absolute;z-index:3;opacity:0;pointer-events:none;border:0;padding:0 8px;margin:0;outline:none;background:var(--card)dee;font:inherit";
    this.tin.appendChild(ed); this.mode = "nav";
    ed.addEventListener("keydown", e => this.key(e));
    ed.addEventListener("compositionstart", () => { this.composing = true; this.startTyping(); });
    ed.addEventListener("compositionend", () => { this.composing = false; });
    ed.addEventListener("input", () => { if (this.mode === "nav" && ed.value !== "") this.startTyping(); });
    ed.addEventListener("paste", e => this.paste(e));
    ed.addEventListener("copy", e => this.copy(e));
    ed.addEventListener("blur", () => { setTimeout(() => { if (this.mode === "edit" && document.activeElement !== ed && !this.composing) this.commit(); }, 0); });
    this.paint();
  }
  cell(r, c) { return $(`tr[data-r="${r}"] td[data-c="${c}"]`, this.tin); }
  place(on) {
    const ed = this.ed; if (!ed) return;
    const td = this.cur ? this.cell(this.cur[0], this.cur[1]) : null;
    if (!td) { ed.style.opacity = 0; return; }
    ed.style.left = td.offsetLeft + "px"; ed.style.top = td.offsetTop + "px"; ed.style.width = Math.max(td.offsetWidth, 90) + "px"; ed.style.height = td.offsetHeight + "px";
    ed.style.opacity = on ? 1 : 0; ed.style.pointerEvents = on ? "auto" : "none"; ed.style.outline = on ? "2px solid #2f6fed" : "none";
  }
  paint() {
    $$("td.cur,td.rng", this.tin).forEach(t => t.classList.remove("cur", "rng"));
    $$("tr.sel", this.tin).forEach(t => t.classList.remove("sel"));
    this.sel.forEach(r => { const t = $(`tr[data-r="${r}"]`, this.tin); if (t) t.classList.add("sel"); });
    if (this.cur) {
      if (this.anchor && (this.anchor[0] !== this.cur[0] || this.anchor[1] !== this.cur[1])) {
        const [r1, r2] = [Math.min(this.anchor[0], this.cur[0]), Math.max(this.anchor[0], this.cur[0])], [c1, c2] = [Math.min(this.anchor[1], this.cur[1]), Math.max(this.anchor[1], this.cur[1])];
        for (let r = r1; r <= r2; r++)for (let c = c1; c <= c2; c++) { const t = this.cell(r, c); if (t) t.classList.add("rng"); }
      }
      const t = this.cell(this.cur[0], this.cur[1]); if (t) { t.classList.add("cur"); t.scrollIntoView({ block: "nearest", inline: "nearest" }); }
    }
    this.place(this.mode === "edit");
  }
  focus() { if (this.ed) this.ed.focus({ preventScroll: true }); }
  mouse(e) {
    if (e.target === this.ed) return;
    if (this.mode === "edit") this.commit();
    const rn = e.target.closest("td.rn");
    if (rn) {
      const r = +rn.parentNode.dataset.r;
      if (e.shiftKey && this.lastSel !== undefined) { const [a, b] = [Math.min(r, this.lastSel), Math.max(r, this.lastSel)]; for (let i = a; i <= b; i++)this.sel.add(i); }
      else if (this.sel.has(r)) this.sel.delete(r); else this.sel.add(r);
      this.lastSel = r; this.paint(); e.preventDefault(); this.focus(); return;
    }
    const td = e.target.closest("td[data-c]");
    if (td) {
      const pos = [+td.parentNode.dataset.r, +td.dataset.c];
      if (e.shiftKey && this.cur) { if (!this.anchor) this.anchor = this.cur; this.cur = pos; } else { this.cur = pos; this.anchor = null; }
      this.paint(); e.preventDefault(); this.focus();
    }
  }
  selectedIds() { return Array.from(this.sel).map(r => this.data.rows[r].id); }
  move(dr, dc, shift) {
    if (!this.cur) this.cur = [0, 0];
    if (shift && !this.anchor) this.anchor = this.cur; if (!shift) this.anchor = null;
    this.cur = [Math.max(0, Math.min(this.data.rows.length - 1, this.cur[0] + dr)), Math.max(0, Math.min(this.data.cols.length - 1, this.cur[1] + dc))]; this.paint();
  }
  key(e) {
    if (!this.data || !this.data.rows.length) return;
    const k = e.key;
    if (this.mode === "edit") {
      if (this.composing || e.isComposing || k === "Process") return;
      if (k === "Enter") { e.preventDefault(); this.commit(); this.move(e.shiftKey ? -1 : 1, 0); }
      else if (k === "Tab") { e.preventDefault(); this.commit(); this.move(0, e.shiftKey ? -1 : 1); }
      else if (k === "Escape") { e.preventDefault(); this.cancelEdit(); }
      else if (k === "ArrowDown") { e.preventDefault(); this.commit(); this.move(1, 0); }
      else if (k === "ArrowUp") { e.preventDefault(); this.commit(); this.move(-1, 0); }
      return;
    }
    if (k === "ArrowDown") { this.move(1, 0, e.shiftKey); e.preventDefault(); }
    else if (k === "ArrowUp") { this.move(-1, 0, e.shiftKey); e.preventDefault(); }
    else if (k === "ArrowLeft") { this.move(0, -1, e.shiftKey); e.preventDefault(); }
    else if (k === "ArrowRight") { this.move(0, 1, e.shiftKey); e.preventDefault(); }
    else if (k === "Tab") { this.move(0, e.shiftKey ? -1 : 1); e.preventDefault(); }
    else if (k === "PageDown") { this.move(10, 0); e.preventDefault(); }
    else if (k === "PageUp") { this.move(-10, 0); e.preventDefault(); }
    else if (k === "Enter" || k === "F2") { if (this.cur) this.beginEdit(this.cur[0], this.cur[1], null); e.preventDefault(); }
    else if (k === "Delete" || k === "Backspace") { if (this.cur && !this.ro(this.cur[1])) this.apply([{ r: this.cur[0], c: this.cur[1], v: "" }]); e.preventDefault(); }
    else if (k === "Escape") { this.anchor = null; this.paint(); }
  }
  startTyping() {   // first keystroke / IME composition on a selected cell: edit with what is being typed
    if (this.mode !== "nav") return;
    if (!this.cur || this.ro(this.cur[1])) { this.ed.value = ""; return; }
    this.editing = { r: this.cur[0], c: this.cur[1], old: this.data.rows[this.cur[0]].v[this.cur[1]] };
    this.mode = "edit"; this.place(true);
  }
  beginEdit(r, c, text) {
    if (this.ro(c)) return;
    this.cur = [r, c]; this.anchor = null;
    const old = this.data.rows[r].v[c];
    this.editing = { r, c, old }; this.mode = "edit";
    this.ed.value = text !== null ? text : (old ?? ""); this.paint(); this.ed.focus(); if (text === null) this.ed.select();
  }
  cancelEdit() { this.mode = "nav"; this.editing = null; this.ed.value = ""; this.place(false); this.focus(); }
  commit() {
    if (this.mode !== "edit" || !this.editing) return;
    const { r, c, old } = this.editing, val = this.ed.value; this.mode = "nav"; this.editing = null; this.ed.value = ""; this.place(false); this.focus();
    if (String(val) === String(old ?? "")) return;
    this.apply([{ r, c, v: val }]);
  }
  async apply(list, reload) {
    const ups = list.map(x => ({ id: this.data.rows[x.r].id, col: x.c, value: x.v }));
    try {
      await api("grid_update", { table: this.table, updates: ups });
      if (reload || this.o.reloadOnEdit) await this.load();
      else list.forEach(x => { this.data.rows[x.r].v[x.c] = x.v === "" ? null : (isNum(x.v) && this.o.numCols && this.o.numCols.includes(x.c) ? Number(String(x.v).replace(/,/g, "")) : x.v); const t = this.cell(x.r, x.c); if (t) t.textContent = x.v; });
    } catch (e) { await this.load(); }
    this.focus();
  }
  copy(e) {
    if (this.mode === "edit" || !this.cur) return;
    const a = this.anchor || this.cur, [r1, r2] = [Math.min(a[0], this.cur[0]), Math.max(a[0], this.cur[0])], [c1, c2] = [Math.min(a[1], this.cur[1]), Math.max(a[1], this.cur[1])];
    const out = []; for (let r = r1; r <= r2; r++) { const row = []; for (let c = c1; c <= c2; c++)row.push(this.data.rows[r].v[c] ?? ""); out.push(row.join("\t")); }
    e.clipboardData.setData("text/plain", out.join("\n")); e.preventDefault(); toast("복사했습니다.");
  }
  async paste(e) {
    if (this.mode === "edit" || !this.cur) return;
    e.preventDefault();
    if (!this.editable) { toast("이 표는 직접 고칠 수 없습니다.", true); return; }
    const txt = e.clipboardData.getData("text/plain"); if (!txt) return;
    const lines = txt.replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n").map(l => l.split("\t"));
    const list = []; let cut = false;
    lines.forEach((cols, i) => cols.forEach((v, j) => {
      const r = this.cur[0] + i, c = this.cur[1] + j;
      if (r >= this.data.rows.length) { cut = true; return; } if (c >= this.data.cols.length || this.ro(c)) return;
      list.push({ r, c, v });
    }));
    if (!list.length) return;
    await this.apply(list, true);
    toast(`${list.length}칸을 붙여넣었습니다.` + (cut ? "\n(현재 쪽의 마지막 줄까지만 반영됩니다. 많은 자료는 '붙여넣기 불러오기'를 쓰세요)" : ""));
  }
}

// ------------------------------------------------------------------ file import (button or drag & drop)
async function uploadFile(file, kind = "") {
  const done = busy("파일을 올리는 중…");
  try {
    const r = await fetch("/upload?name=" + encodeURIComponent(file.name) + "&kind=" + kind, { method: "POST", body: file });
    const j = await r.json(); if (!r.ok) { toast(j.error || "업로드 실패", true); throw new Error("error"); }
    return j;
  } finally { done(); }
}
async function importFlow(file, kind) {
  if (!file) return;
  if (kind === "data" ? !/\.xlsx$/i.test(file.name) : !/\.(xlsx|xls|csv|txt|tsv)$/i.test(file.name)) { toast(kind === "data" ? "백업 엑셀 파일(.xlsx)만 불러올 수 있습니다." : "엑셀(.xls · .xlsx) 또는 CSV 파일만 불러올 수 있습니다. (.xls 는 엑셀에서 .xlsx 로 저장해서 올려 주세요)", true); return; }
  const up = await uploadFile(file, kind);
  const pref = { db: "DB", master: "DB_백업", scan: "스캔", reprice: "" }[kind];
  const sheetSel = up.sheets.length > 1 ? `<div><label>불러올 시트</label><select id="shs">${up.sheets.map(s => `<option ${s === pref ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></div>` : "";
  let modes = "", def = "";
  if (kind === "db") modes = `<div><label>불러오는 방식</label><select id="md"><option value="add">기존 자료에 추가</option><option value="replace">기존 자료를 모두 지우고 새로 불러오기</option></select></div>`;
  if (kind === "master") modes = `<div><label>불러오는 방식</label><select id="md"><option value="merge">합침 (같은 바코드는 새 값으로 갱신, 없는 바코드는 추가)</option><option value="replace">모두 지우고 바꿈</option></select></div>`;
  if (kind === "scan") modes = `<div><label>스캔입력에 가져오는 방식</label><select id="md"><option value="replace">스캔입력 내용을 지우고 가져오기</option><option value="append">스캔입력 뒤에 이어 붙이기</option></select></div>`;
  if (kind === "reprice") modes = `<div><label>가져오는 방식</label><select id="md"><option value="append">지금 목록 뒤에 이어 붙이기 (같은 바코드는 수량을 더함)</option><option value="replace">지금 목록을 지우고 가져오기</option></select></div>`;
  if (kind === "data") modes = `<div class="note err">현재 DB·보관함·작업기록·작업목록이 이 파일의 내용으로 바뀝니다.</div>`;
  const label = { db: "DB", master: "DB_백업", scan: "스캔입력", reprice: "가격변경", data: "데이터 복원" }[kind];
  const o = await dialog({
    title: `'${up.name}' → ${label}`, html: `<div class="cols2" style="grid-template-columns:1fr">${sheetSel}${modes}</div>`,
    buttons: [{ t: "취소", v: null }, { t: "불러오기", v: b => ({ sheet: $("#shs", b) ? $("#shs", b).value : null, mode: $("#md", b) ? $("#md", b).value : undefined }), cls: kind === "data" ? "danger" : "pri" }]
  });
  if (!o) { return; }
  const done = busy("불러오는 중…");
  let r;
  try { r = await api("import", { id: up.id, kind, sheet: o.sheet, mode: o.mode, name: up.name || file.name }); } finally { done(); }
  let msg = "";
  if (kind === "db") msg = `DB에 ${r.added.toLocaleString()}줄을 불러왔습니다.` + (r.skipped ? `\n(바코드가 없어 건너뜀 ${r.skipped}줄)` : "") + (r.new_cols && r.new_cols.length ? `\n새로 추가된 열: ${r.new_cols.join(", ")}` : "");
  if (kind === "master") msg = `DB_백업: ${r.rows.toLocaleString()}줄 처리 (새 바코드 ${r.new.toLocaleString()}개, 전체 ${r.total.toLocaleString()}개)`;
  if (kind === "scan") msg = `스캔입력에 ${r.n.toLocaleString()}건을 가져왔습니다. (시트: ${r.sheet})` + (r.job ? `\n작업명: ${r.job}` : "");
  if (kind === "reprice") msg = `가격변경 목록에 ${r.n.toLocaleString()}건을 가져왔습니다.`;
  if (kind === "data") msg = "복원했습니다: " + Object.entries(r).map(([k, v]) => `${k} ${v}`).join(", ");
  toast(msg);
  if (kind === "scan" && CUR !== "scan") location.hash = "scan"; else if (kind === "reprice" && CUR !== "reprice") location.hash = "reprice"; else go(CUR);
}
function dropzone(el, kind, text) {
  el.classList.add("dz");
  el.innerHTML = `<div style="font-size:16px">${text || "📂 엑셀(xls·xlsx)·CSV 파일을 여기로 끌어다 놓거나, 클릭해서 파일 열기로 고르세요"}</div><small>${kind === "data" ? ".xlsx 파일" : ".xls · .xlsx · .csv 파일"}</small>`;
  el.onclick = run(async () => importFlow(await pickFile(kind === "data" ? ".xlsx" : undefined), kind));
  el.addEventListener("dragover", e => { e.preventDefault(); el.classList.add("over"); });
  el.addEventListener("dragleave", () => el.classList.remove("over"));
  el.addEventListener("drop", e => { el.classList.remove("over"); });
}
// global drag & drop on the whole window
(() => {
  let depth = 0;
  const target = () => ({ db: "db", master: "master", data: "data" }[CUR] || "scan");
  const hint = () => ({ db: "DB로 불러옵니다", master: "DB_백업으로 불러옵니다", data: "데이터 복원", scan: "스캔입력으로 가져옵니다" }[target()]);
  const ov = () => { let o = $("#dropov"); if (!o) { o = document.createElement("div"); o.id = "dropov"; o.style.cssText = "position:fixed;inset:0;background:rgba(47,111,237,.18);border:4px dashed #2f6fed;z-index:80;display:flex;align-items:center;justify-content:center;font-size:28px;color:var(--navy);font-weight:700;pointer-events:none"; document.body.appendChild(o); } return o; };
  window.addEventListener("dragenter", e => { if (!ME || !e.dataTransfer || !Array.from(e.dataTransfer.types).includes("Files")) return; depth++; const o = ov(); o.textContent = "📂 여기에 놓으면 " + hint(); o.classList.remove("hide"); });
  window.addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) { const o = $("#dropov"); if (o) o.remove(); } });
  window.addEventListener("dragover", e => { if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) e.preventDefault(); });
  window.addEventListener("drop", e => {
    const o = $("#dropov"); if (o) o.remove(); depth = 0;
    if (!ME || !e.dataTransfer || !e.dataTransfer.files.length) return; e.preventDefault();
    const f = e.dataTransfer.files[0];
    if (CUR === "vendor" && window.vendorDrop) { window.vendorDrop(f); return; }
    run(async () => {
      let k = target();
      if (!["db", "master", "data"].includes(CUR)) {
        if (!["scan", "result", "upload"].includes(CUR)) {
          const c = await choose(`'${f.name}' 파일을 어디로 불러올까요?`, ["스캔입력 (스캔한 바코드)", "DB", "DB_백업", "취소"]);
          if (c === 0) k = "scan"; else if (c === 1) k = "db"; else if (c === 2) k = "master"; else return;
        } else k = "scan";
      }
      await importFlow(f, k);
    })();
  });
})();

// ------------------------------------------------------------------ pages
const PAGES = {};
const cache = {};
async function getSettings() { cache.s = await api("settings"); return cache.s; }
function statusCls(s) { return s === "정상" ? "st-정상" : s === "자리수" ? "st-자리수" : "st-자료"; }
function digitCheck(bc) { return INFO.digits > 0 && bc.length !== INFO.digits; }

PAGES.scan = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));

  const S = await getSettings(), W = (await api("workers")).workers;
  el.innerHTML = `<h2>스캔입력</h2>
  <div class="card"><div class="row">
    <div><label>작업명</label><input id="jb" class="y" style="width:170px" placeholder="예: 입고체크"></div>
    <div><label>일자</label><input id="dt" type="date" class="y" disabled title="컴퓨터의 오늘 날짜로 자동 적용됩니다"></div>
    <div><label>작업자</label><select id="wk" class="y" style="min-width:170px"></select></div>
    <div><label>메모 · #해시태그 (무슨 작업인지)</label><input id="mm" class="y" style="width:250px" maxlength="200" placeholder="예: #입고체크 #3층 신규상품"></div>
    <div><label>조회 자료 ▶</label><select id="md" class="y">${INFO.modes.map(m => `<option>${esc(m)}</option>`).join("")}</select></div>
    <div><label>수량 (비우면 ${esc(S.defqty)})</label><input id="qty" class="y" style="width:90px" inputmode="numeric" autocomplete="off"></div>
    <label style="display:flex;align-items:center;gap:6px;margin-top:18px"><input type="checkbox" id="kb" style="width:auto"> 화면 키보드 사용</label>
    <span class="grow"></span>
    <button id="bView">🔍 보일 필드</button><button id="bSave" class="pri">보관함에 저장</button><button id="bNew" class="danger">새 작업</button>
  </div></div>
  <div class="stats" id="st"></div>
  <div class="scanbox noprint"><input id="bc" class="bc" placeholder="바코드를 스캔하세요 (스캔 후 자동 Enter)" autocomplete="off" autocapitalize="off" inputmode="none"><button id="bAdd" class="pri">추가</button>
    <button id="bLast" class="danger">↶ 마지막 줄 삭제</button><button id="bImp">파일에서 스캔 가져오기</button></div>
  <div id="big" class="noprint" style="margin:8px 0;padding:12px;border-radius:10px;white-space:pre-line;background:var(--soft);font-size:18px;font-weight:700;text-align:center;color:var(--mut)">스캔을 기다리는 중…</div>
  <div id="dzx" class="dz sm noprint"></div>
  <div class="tw"><div id="tb"></div></div>`;
  dropzone($("#dzx"), "scan");
  const wk = $("#wk"); wk.innerHTML = W.map(w => `<option>${esc(w)}</option>`).join("");
  let first = true;
  async function refresh() {
    const v = await api("scan_view"), m = v.meta;
    if (first) {
      if (!$("#jb").value) $("#jb").value = m.job; $("#mm").value = m.memo || ""; $("#dt").value = m.date; $("#md").value = m.mode;
      if (m.worker && !W.includes(m.worker)) wk.insertAdjacentHTML("afterbegin", `<option>${esc(m.worker)}</option>`);
      wk.value = m.worker; first = false;
    }
    $("#st").innerHTML = `<div class="stat"><b>${v.n.toLocaleString()}</b><span>스캔 건수</span></div><div class="stat"><b>${v.kinds.toLocaleString()}</b><span>상품 종류</span></div>
      <div class="stat"><b>${num(v.qty)}</b><span>총 수량</span></div><div class="stat ${v.n_missing ? "warn" : ""}"><b>${v.n_missing}</b><span>자료에 없음(건)</span></div><div class="stat"><b>${v.master_count.toLocaleString()}</b><span>DB_백업 상품수</span></div>
      <div class="stat ${v.n_digit ? "bad" : ""}"><b>${v.n_digit}</b><span>자리수 확인(건)</span></div><div class="stat"><b>${v.db_count.toLocaleString()}</b><span>DB 상품수</span></div>`;
    $("#tb").innerHTML = `<table class="t stab"><thead><tr><th>번호</th><th>바코드</th><th>수량</th><th>상품명</th>${v.vcols.map(c => `<th>${esc(c)}</th>`).join("")}<th>상태</th><th class="n">DB 수량</th><th class="n">누적수량</th><th class="n">차이</th><th class="n">판매가</th><th></th></tr></thead><tbody>` +
      v.rows.map(r => `<tr class="${r.status === "자리수" ? "badrow" : r.status === "자료 없음" ? "missrow" : ""}" data-id="${r.id}"><td class="rn" style="cursor:default">${r.no}</td><td data-f="bc">${esc(r.bc)}</td><td class="n" data-f="qty">${r.qty === null ? '<span style="color:#9aa">' + esc(S.defqty) + "</span>" : num(r.qty)}</td>
        <td>${esc(r.name)}</td>${r.x.map(x => `<td${typeof x === "number" ? ' class="n"' : ""}>${cellv(x)}</td>`).join("")}<td class="${statusCls(r.status)}">${esc(r.status)}</td><td class="n">${num(r.dbqty)}</td><td class="n">${num(r.total)}</td><td class="n">${r.diff === null ? "" : (r.diff > 0 ? "+" : "") + num(r.diff)}</td><td class="n">${num(r.price)}</td>
        <td><button class="danger" data-del="${r.id}" style="padding:2px 8px">✕</button></td></tr>`).join("") + "</tbody></table>";
    $$("#tb [data-del]").forEach(b => b.onclick = run(async () => { await api("scan_delete", { id: +b.dataset.del }); refresh(); }));
    $$("#tb td[data-f]").forEach(td => td.ondblclick = () => {
      const id = +td.parentNode.dataset.id, f = td.dataset.f, old = td.textContent.trim(); td.innerHTML = `<input value="${esc(f === "qty" && old === S.defqty ? "" : old)}" style="width:150px">`;
      const i = $("input", td); i.focus(); i.select(); let done = false;
      const fin = run(async (save) => { if (done) return; done = true; if (save) { await api("scan_update", { id, [f]: i.value.trim() }); } refresh(); });
      i.onkeydown = e => { if (e.key === "Enter") fin(true); if (e.key === "Escape") fin(false); }; i.onblur = () => fin(true);
    });
  }
  const saveMeta = run(async () => { await api("scan_meta", { job: $("#jb").value, memo: $("#mm").value, date: $("#dt").value, worker: wk.value, mode: $("#md").value }); refresh(); });
  ["jb", "mm", "dt", "wk", "md"].forEach(i => $("#" + i).onchange = saveMeta);
  const setBig = (t, bg, fg) => { const b = $("#big"); b.textContent = t; b.style.background = bg; b.style.color = fg; };
  const add = run(async () => {
    const bc = $("#bc").value.trim(); if (!bc) return; const q = $("#qty").value.trim();
    $("#bc").value = ""; $("#qty").value = "";
    try {
      const r = await api("scan_add", { bc, qty: q });
      const sum = `\n이 상품 합계 ${num(r.total)}개 (${r.count}번 스캔)`;
      if (r.digit_bad) { beep(3); setBig(`⚠ 자리수 확인: ${bc} (${bc.length}자리)${sum}`, "#fde8e8", "#c62828"); }
      else if (!r.found) { beep(2); setBig(`자료에 없음: ${bc}${q ? "  × " + q : ""}${sum}`, "#fff3e0", "#c76a00"); }
      else { beep(1); setBig(`${r.name}${q ? "  × " + q : ""}${sum}`, "#e3f6ea", "#1b8a4b"); }
    } catch (e) { setBig("전송 실패 — 연결을 확인하세요: " + bc, "#fde8e8", "#c62828"); }
    $("#bc").focus(); refresh();
  });
  $("#bc").onkeydown = e => { if (e.key === "Enter" || (e.key === "Tab" && !e.shiftKey && $("#bc").value.trim())) { e.preventDefault(); add(); } };  // 스캐너 건이 Enter 대신 Tab 을 보내도 바로 추가
  $("#qty").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); $("#bc").focus(); } };   // 수량을 넣고 Enter → 바코드 칸으로
  $("#bAdd").onclick = add;
  $("#kb").onchange = () => { $("#bc").setAttribute("inputmode", $("#kb").checked ? "text" : "none"); $("#bc").blur(); $("#bc").focus(); };
  $("#bLast").onclick = run(async () => {
    const v = await api("scan_recent", { n: 1 });
    if (!v.rows.length) { toast("지울 줄이 없습니다."); $("#bc").focus(); return; }
    const r = v.rows[0]; await api("scan_delete", { id: r.id });
    setBig(`삭제함: ${r.bc}${r.name ? "  " + r.name : ""}`, "var(--soft)", "var(--mut)"); $("#bc").focus(); refresh();
  });
  $("#bImp").onclick = run(async () => importFlow(await pickFile(), "scan"));
  $("#bView").onclick = run(async () => { if (await viewPick()) refresh(); });
  $("#bNew").onclick = run(async () => { if (!await ask("지금 스캔한 내용을 모두 지우고 새 작업을 시작할까요?\n(보관함에 저장하지 않은 내용은 사라집니다)", "지우기", true)) return; await api("scan_clear"); first = true; await refresh(); });
  $("#bSave").onclick = run(async () => {
    const v = await api("scan_view"); if (!v.n) return info("저장할 스캔 내용이 없습니다. 먼저 스캔해 주세요.");
    if (!v.meta.job) { $("#jb").focus(); return info("작업명을 먼저 입력하세요."); }
    const key = `${v.meta.date} | ${v.meta.job}`;
    if ($("#mm").value !== (v.meta.memo || "")) { await api("scan_meta", { memo: $("#mm").value }); v.meta.memo = $("#mm").value; }
    const c = await choose(`'${key}' 작업을 보관함에 저장합니다.\n${v.meta.memo ? "메모: " + v.meta.memo + "\n" : ""}스캔 ${v.n}건 · 총 수량 ${v.qty}\n수량 반영 방식: ${S.store_mode}\n\n저장한 뒤 스캔입력을 비울까요?`, ["저장하고 비우기", "저장만 하기", "취소"]);
    if (c === 2 || c < 0) return;
    const d = { clear: c === 0 };
    for (; ;) {
      const r = await api("save_work", d);
      if (r.need === "replace") { if (!await ask(r.message, "바꿔서 저장")) return; d.replace = true; continue; }
      if (r.need === "unreg") { if (!await ask(r.message, "그대로 저장")) return; d.ok_unreg = true; continue; }
      toast(`저장했습니다: ${r.key}\n${r.n}줄 · 보관함 상품 ${r.store_total.toLocaleString()}개`); if (c === 0) first = true; refresh(); return;
    }
  });
  await refresh(); $("#bc").focus();
  // 다른 기기(폰·스캐너 건)에서 올린 스캔을 2초마다 확인해서 자동으로 보여줌 (표 안에서 고치는 중이면 건너뜀)
  let lastV = null;
  const poll = async () => {
    if (document.hidden || CUR !== "scan" || $("#tb input")) return;
    try {
      const r = await fetch("/api/scan_ver", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      if (!r.ok) return; const j = await r.json();
      if (lastV !== null && j.v !== lastV) { await refresh(); }
      lastV = j.v;
    } catch (e) { }
  };
  const pt = setInterval(poll, 2000);
  const keep = setInterval(() => { const a = document.activeElement; if (CUR === "scan" && !document.hidden && (!a || a === document.body)) $("#bc").focus(); }, 800);
  CLEAN = () => { clearInterval(pt); clearInterval(keep); };
};

// ------------------------------------------------------------------ 실시간 스캔 (스캐너 건 · 폰/PC 공용)
PAGES.live = async function (el) {
  const $ = (s, e = el) => e.querySelector(s);
  const S = await getSettings();
  let net = null; try { net = await api("net_info"); } catch (e) { }
  const addr = net && net.ips.length ? net.ips.map(i => `http://${i}:${net.port}/`).join("  또는  ") : "";
  el.innerHTML = `<h2>실시간 스캔 <small>스캐너 건으로 스캔하면 바로 스캔입력에 올라갑니다</small></h2>
  <div class="card"><div class="row">
    <div><label>작업명</label><input id="jb" class="y" style="width:200px" placeholder="예: 입고체크"></div>
    <div><label>메모 · #해시태그</label><input id="mm" class="y" style="width:220px" maxlength="200" placeholder="예: #입고체크 #3층"></div>
    <div><label>수량 (비우면 ${esc(S.defqty)})</label><input id="qty" class="y" style="width:90px" inputmode="numeric" autocomplete="off"></div>
    <label style="display:flex;align-items:center;gap:6px;margin-top:18px"><input type="checkbox" id="kb" style="width:auto"> 화면 키보드 사용 (직접 입력할 때)</label>
  </div></div>
  <div class="stats" id="st"></div>
  <div class="scanbox"><input id="bc" class="bc" style="font-size:22px;height:54px" placeholder="여기에 커서를 두고 스캐너 건으로 스캔" autocomplete="off" autocapitalize="off" inputmode="none"><button id="bAdd" class="pri" style="height:54px">추가</button></div>
  <div class="row" style="margin:0 0 8px"><button id="bLast" class="danger">↶ 마지막 줄 삭제</button></div>
  <div id="big" style="margin:10px 0;padding:16px;border-radius:10px;white-space:pre-line;background:var(--soft);font-size:20px;font-weight:700;min-height:28px;text-align:center">스캔을 기다리는 중…</div>
  <div class="tw"><div id="tb"></div></div>
  <div class="note" style="margin-top:12px"><b>쓰는 방법</b><br>① 스캐너 건을 폰/PC 에 블루투스(키보드 모드) 또는 USB 로 연결합니다.<br>② 이 화면의 입력칸에 커서가 있는 상태에서 스캔하면 자동으로 서버에 올라가고, PC 의 [스캔입력] 화면에 2초 안에 나타납니다.<br>③ 같은 아이디로 로그인한 기기끼리 스캔 내용을 함께 씁니다.${addr ? `<br>④ 이 프로그램의 내부망 주소: <b>${esc(addr)}</b>` : ""}${net && !net.lan ? `<br><span style="color:#c62828">※ 지금은 이 PC 에서만 열려 있습니다. 폰에서 접속하려면 [설정] → [내부망 접속] 을 켜세요.</span>` : ""}</div>`;
  const bc = $("#bc"), big = $("#big");
  const setBig = (t, bg, fg) => { big.textContent = t; big.style.background = bg; big.style.color = fg; };
  async function refresh() {
    const v = await api("scan_recent", { n: 10 });
    if (!$("#jb").value && document.activeElement !== $("#jb")) $("#jb").value = v.meta.job;
    if (document.activeElement !== $("#mm")) $("#mm").value = v.meta.memo || "";
    $("#st").innerHTML = `<div class="stat"><b>${v.n.toLocaleString()}</b><span>스캔 건수</span></div><div class="stat"><b>${v.kinds.toLocaleString()}</b><span>상품 종류</span></div><div class="stat"><b>${num(v.qty)}</b><span>총 수량</span></div>`;
    $("#tb").innerHTML = `<table class="t"><thead><tr><th>번호</th><th>바코드</th><th>수량</th><th>상품명</th><th class="n">이 상품 합계</th><th>상태</th><th></th></tr></thead><tbody>` + v.rows.map(r => `<tr class="${r.status === "자리수" ? "badrow" : r.status === "자료 없음" ? "missrow" : ""}"><td class="rn" style="cursor:default">${r.no}</td><td>${esc(r.bc)}</td><td class="n">${r.qty === null ? '<span style="color:#9aa">' + esc(S.defqty) + "</span>" : num(r.qty)}</td><td>${esc(r.name)}</td><td class="n"><b>${num(r.total)}</b></td><td class="${statusCls(r.status)}">${esc(r.status)}</td><td><button class="danger" data-del="${r.id}" style="padding:2px 8px">✕</button></td></tr>`).join("") + "</tbody></table>";
    el.querySelectorAll("[data-del]").forEach(b => b.onclick = run(async () => { await api("scan_delete", { id: +b.dataset.del }); refresh(); }));
  }
  let busy = false;
  const add = run(async () => {
    const code = bc.value.trim(); if (!code || busy) return; const q = $("#qty").value.trim();
    bc.value = ""; $("#qty").value = ""; busy = true;
    try {
      const r = await api("scan_add", { bc: code, qty: q });
      const sum = `\n이 상품 합계 ${num(r.total)}개 (${r.count}번 스캔)`;
      if (r.digit_bad) { beep(3); setBig(`⚠ 자리수 확인: ${code} (${code.length}자리)${sum}`, "#fde8e8", "#c62828"); }
      else if (!r.found) { beep(2); setBig(`자료에 없음: ${code}${q ? "  × " + q : ""}${sum}`, "#fff3e0", "#c76a00"); }
      else { beep(1); setBig(`${r.name}${q ? "  × " + q : ""}${sum}`, "#e3f6ea", "#1b8a4b"); }
    } catch (e) { setBig("전송 실패 — 연결을 확인하세요: " + code, "#fde8e8", "#c62828"); bc.value = code; }
    busy = false; bc.focus(); refresh();
  });
  bc.onkeydown = e => { if (e.key === "Enter" || (e.key === "Tab" && !e.shiftKey && bc.value.trim())) { e.preventDefault(); add(); } };  // 스캐너 건이 Tab 을 보내도 바로 추가
  $("#bAdd").onclick = add;
  $("#bLast").onclick = run(async () => {
    const v = await api("scan_recent", { n: 1 });
    if (!v.rows.length) { toast("지울 줄이 없습니다."); bc.focus(); return; }
    const r = v.rows[0];
    await api("scan_delete", { id: r.id });
    setBig(`삭제함: ${r.bc}${r.name ? "  " + r.name : ""}`, "var(--soft)", "var(--mut)");
    bc.focus(); refresh();
  });
  $("#jb").onchange = run(async () => { await api("scan_meta", { job: $("#jb").value }); });
  $("#mm").onchange = run(async () => { await api("scan_meta", { memo: $("#mm").value }); });
  $("#qty").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); bc.focus(); } };
  $("#kb").onchange = () => { bc.setAttribute("inputmode", $("#kb").checked ? "text" : "none"); bc.blur(); bc.focus(); };
  // 스캐너 건 입력이 끊기지 않게 커서를 입력칸에 되돌림 (다른 입력칸을 쓰는 중이면 그대로 둠)
  const keep = setInterval(() => { const a = document.activeElement; if (CUR === "live" && !document.hidden && (!a || a === document.body)) bc.focus(); }, 800);
  const poll = setInterval(async () => { if (!document.hidden && CUR === "live") { try { await refresh(); } catch (e) { } } }, 3000);
  CLEAN = () => { clearInterval(keep); clearInterval(poll); };
  await refresh(); bc.focus();
};

// ------------------------------------------------------------------ 가격변경 (바코드 스캔·파일 → 기준가 × % → 단위 반올림/올림/버림 → 할인가·인상가)
PAGES.reprice = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));
  const S = await getSettings();
  let V = null;
  el.innerHTML = `<h2>가격변경 <small>스캔한 상품의 가격에 %를 적용해 할인가·인상가 만들기</small></h2>
  <div class="card noprint"><div class="row" style="align-items:flex-end">
    <div><label>작업명</label><input id="jb" style="width:180px" placeholder="예: 연말할인"></div>
    <div><label>기준 가격 열</label><select id="cl" style="min-width:150px"></select></div>
    <div><label>구분</label><select id="dr"><option>할인</option><option>인상</option></select></div>
    <div><label>퍼센트(%)</label><input id="pc" style="width:80px" inputmode="decimal" autocomplete="off"></div>
    <div><label>단위</label><select id="un"></select></div>
    <div><label>방식</label><select id="mt"></select></div>
  </div><div class="note" style="margin:8px 0 0" id="fm"></div></div>
  <div class="stats" id="st"></div>
  <div class="scanbox noprint"><input id="bc" class="bc" placeholder="바코드를 스캔하세요 (스캔 후 자동 Enter)" autocomplete="off" autocapitalize="off" inputmode="none"><input id="qty" class="qty" placeholder="수량 (1)" inputmode="numeric" autocomplete="off" style="max-width:110px"><button id="bAdd" class="pri">추가</button></div>
  <div class="row noprint" style="margin:6px 0"><button id="bLast" class="danger">↶ 마지막 줄 삭제</button><button id="bImp">📂 파일에서 바코드 가져오기</button><button id="bRef">DB 값 다시 읽기</button><span class="grow"></span>
    <button id="bSave" class="pri">💾 저장</button><button id="bOpen">📁 불러오기</button><button id="bP" class="pri">🖨 POP 인쇄</button><button id="bX" class="pri">엑셀로 내보내기</button><button id="bC">CSV</button><button id="bNew" class="danger">새 작업</button></div>
  <div id="big" class="noprint" style="margin:8px 0;padding:10px;border-radius:10px;white-space:pre-line;background:var(--soft);font-size:17px;font-weight:700;text-align:center;color:var(--mut)">스캔하거나 파일에서 가져오면 기준가와 변경가가 계산됩니다.</div>
  <div class="tw tall"><div id="tb"></div></div>
  <div class="note" style="margin-top:10px"><b>쓰는 방법</b><br>① 기준 가격 열(매입가·실원가·판매가1~10 등)과 %·단위·방식을 정합니다. ② 바코드를 스캔하거나 파일(엑셀·CSV)로 가져옵니다. ③ 기준가가 비어 있는 상품(주황색 줄)은 <b>기준가 칸을 눌러 직접 입력</b>하면 같은 방식으로 계산됩니다. ④ 변경가 칸을 눌러 직접 고치면(파란색) 그 값이 우선합니다. 비우면 자동 계산으로 돌아갑니다. ⑤ [엑셀로 내보내기]는 <b>작업명_날짜.xlsx</b> 로 받아집니다. [저장]해 두면 나중에 [불러오기]로 다시 열 수 있습니다.</div>`;
  const setBig = (t, bg, fg) => { const b = $("#big"); b.textContent = t; b.style.background = bg; b.style.color = fg; };
  const label = () => V && V.meta.dir === "인상" ? "인상가" : "할인가";
  function draw(focusBc) {
    const m = V.meta;
    if (document.activeElement !== $("#jb")) $("#jb").value = m.job;
    if (document.activeElement !== $("#pc")) $("#pc").value = m.pct || "";
    $("#cl").innerHTML = `<option value="">(열을 고르세요)</option>` + (V.cols.db.length ? `<optgroup label="DB 의 열">${V.cols.db.map(c => `<option ${c === m.col ? "selected" : ""}>${esc(c)}</option>`).join("")}</optgroup>` : "") + `<optgroup label="DB_백업 항목">${V.cols.extra.map(c => `<option ${c === m.col ? "selected" : ""}>${esc(c)}</option>`).join("")}</optgroup>`;
    $("#dr").value = m.dir;
    $("#un").innerHTML = V.units.map(u => `<option value="${u}" ${u === m.unit ? "selected" : ""}>${u}원 단위</option>`).join("");
    $("#mt").innerHTML = V.methods.map(x => `<option value="${x}" ${x === m.method ? "selected" : ""}>${x === "올림" ? "올림 (무조건 올림)" : x === "반올림" ? "반올림 (절반 기준)" : "버림 (무조건 내림)"}</option>`).join("");
    $("#fm").textContent = `계산식: ${m.col || "기준가"} × (1 ${m.dir === "할인" ? "−" : "+"} ${m.pct || 0}%) → ${m.unit}원 단위 ${m.method}`;
    $("#st").innerHTML = `<div class="stat"><b>${V.n.toLocaleString()}</b><span>상품 종류</span></div><div class="stat"><b>${num(V.qty)}</b><span>총 수량</span></div><div class="stat"><b style="${V.missing ? "color:#c76a00" : ""}">${V.missing}</b><span>가격 없음(입력 필요)</span></div><div class="stat"><b>${num(V.amount)}</b><span>${label()} × 수량 합계</span></div>`;
    $("#tb").innerHTML = `<table class="t"><thead><tr><th>번호</th><th>바코드</th><th>상품명</th><th>규격</th><th class="n">기준가</th><th class="n">${label()}</th><th class="n">수량</th><th></th></tr></thead><tbody>` + V.rows.slice().reverse().map(r => {
      const noBase = r.base === null, man = r.manual !== null;
      return `<tr style="${r.price === null ? "background:#fff3e0;color:#7a4a00" : ""}"><td class="rn" style="cursor:default">${r.no}</td><td>${esc(r.bc)}</td><td>${esc(r.name || "(자료 없음)")}</td><td>${esc(r.spec || "")}</td>
        <td class="n ed" data-id="${r.id}" data-f="base" title="눌러서 직접 입력 (비우면 DB 값)" style="cursor:pointer">${noBase ? '<span style="color:#c76a00">입력 ✎</span>' : num(r.base)}${r.base_src === "수기" ? ' <small style="color:var(--navy)">수기</small>' : ""}</td>
        <td class="n ed" data-id="${r.id}" data-f="price" title="눌러서 직접 고치기 (비우면 자동 계산)" style="cursor:pointer;font-weight:700;${man ? "color:#1565c0" : ""}">${r.price === null ? "-" : num(r.price)}${man ? ' <small>수정</small>' : ""}</td>
        <td class="n ed" data-id="${r.id}" data-f="qty" style="cursor:pointer">${num(r.qty)}</td><td><button class="danger" data-del="${r.id}" style="padding:2px 8px">✕</button></td></tr>`;
    }).join("") + "</tbody></table>";
    $$("#tb .ed").forEach(td => td.onclick = () => {
      if (td.querySelector("input")) return;
      const f = td.dataset.f, id = +td.dataset.id, row = V.rows.find(x => x.id === id);
      const cur = f === "base" ? row.base : f === "price" ? row.manual : row.qty;
      td.innerHTML = `<input value="${cur === null ? "" : cur}" style="width:90px;text-align:right" inputmode="decimal">`;
      const i = td.querySelector("input"); i.focus(); i.select(); let done = false;
      const fin = run(async save => { if (done) return; done = true; if (save) await api("rp_update", { id, field: f, value: i.value }); await load(); });
      i.onkeydown = e => { if (e.key === "Enter") fin(true); if (e.key === "Escape") fin(false); }; i.onblur = () => fin(true);
    });
    $$("#tb [data-del]").forEach(b => b.onclick = run(async () => { await api("rp_delete", { id: +b.dataset.del }); await load(); }));
    if (focusBc) $("#bc").focus();
  }
  async function load(f) { V = await api("rp_view"); draw(f); }
  const saveMeta = run(async () => { await api("rp_meta", { job: $("#jb").value, col: $("#cl").value, dir: $("#dr").value, pct: $("#pc").value, unit: +$("#un").value, method: $("#mt").value }); await load(); });
  ["jb", "cl", "dr", "pc", "un", "mt"].forEach(i => $("#" + i).onchange = saveMeta);
  $("#pc").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); saveMeta(); $("#bc").focus(); } };
  const add = run(async () => {
    const code = $("#bc").value.trim(); if (!code) return; const q = $("#qty").value.trim();
    if (!V.meta.col) { toast("먼저 기준 가격 열을 고르세요.", true); $("#cl").focus(); return; }
    $("#bc").value = ""; $("#qty").value = "";
    try {
      const r = await api("rp_add", { bc: code, qty: q });
      if (r.digit_bad) { beep(3); setBig(`⚠ 자리수 확인: ${code} (${code.length}자리)`, "#fde8e8", "#c62828"); }
      else if (!r.found) { beep(2); setBig(`자료에 없음: ${code}  (기준가를 직접 입력하세요)`, "#fff3e0", "#c76a00"); }
      else if (r.base === null) { beep(2); setBig(`${r.name}\n'${V.meta.col}' 값이 없습니다. 기준가를 직접 입력하세요.`, "#fff3e0", "#c76a00"); }
      else { beep(1); setBig(`${r.name}${r.again ? "  (이미 있어 수량 더함)" : ""}`, "#e3f6ea", "#1b8a4b"); }
    } catch (e) { beep(3); setBig(e.message || String(e), "#fde8e8", "#c62828"); }
    await load(true);
  });
  $("#bc").onkeydown = e => { if (e.key === "Enter" || (e.key === "Tab" && !e.shiftKey && $("#bc").value.trim())) { e.preventDefault(); add(); } };
  $("#qty").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); $("#bc").focus(); } };
  $("#bAdd").onclick = add;
  $("#bLast").onclick = run(async () => { const r = await api("rp_delete_last"); if (!r.found) toast("지울 줄이 없습니다."); else setBig(`삭제함: ${r.bc}${r.name ? "  " + r.name : ""}`, "var(--soft)", "var(--mut)"); await load(true); });
  $("#bImp").onclick = run(async () => importFlow(await pickFile(), "reprice"));
  $("#bRef").onclick = run(async () => { if (!await ask("기준 열의 값을 DB 에서 다시 읽습니다.\n(직접 입력한 기준가는 그대로 둡니다)", "다시 읽기")) return; await api("rp_refresh"); await load(); toast("DB 값을 다시 읽었습니다."); });
  $("#bNew").onclick = run(async () => { if (!await ask("지금 목록을 모두 지우고 새 작업을 시작할까요?\n(저장하지 않은 내용은 사라집니다)", "지우기", true)) return; await api("rp_clear"); await load(true); });
  const exp = fmt => run(async () => {
    if (!V.n) return info("내보낼 상품이 없습니다. 먼저 바코드를 스캔해 주세요.");
    if (!V.meta.job) { $("#jb").focus(); return info("작업명을 먼저 입력하세요. (파일 이름이 '작업명_날짜' 로 만들어집니다)"); }
    if (V.missing && !await ask(`가격이 없는 상품이 ${V.missing}개 있습니다. 그대로 내보낼까요?\n(해당 칸은 비어서 나갑니다)`, "내보내기")) return;
    download(`/download/reprice?fmt=${fmt}`);
  });
  $("#bP").onclick = () => { if (!V.n) return info("인쇄할 상품이 없습니다. 먼저 바코드를 스캔해 주세요."); popPrint(V); };
  $("#bX").onclick = exp("xlsx"); $("#bC").onclick = exp("csv");
  $("#bSave").onclick = run(async () => {
    if (!V.meta.job) { $("#jb").focus(); return info("작업명을 먼저 입력하세요."); }
    await saveMeta();
    const r = await api("rp_save"); toast(`저장했습니다. (${r.n}건${r.replaced ? " · 같은 작업명·날짜를 덮어씀" : ""})`);
  });
  $("#bOpen").onclick = run(async () => {
    let kw = "";
    for (;;) {
      const res = await dialog({ title: "저장된 가격변경 작업", wide: true, html: `<div class="row" style="margin-bottom:8px"><input id="jk" placeholder="작업명·메모 검색" style="width:240px" value="${esc(kw)}"><button id="jg">찾기</button></div><div id="jl">불러오는 중…</div>`,
        mount: async (b, close) => {
          const draw2 = async () => {
            const r = await api("rp_jobs", { kw });
            b.querySelector("#jl").innerHTML = r.jobs.length ? `<table class="t"><thead><tr><th>작업명</th><th>날짜</th><th>기준 열</th><th>계산</th><th class="n">건수</th><th>저장한 사람</th><th></th></tr></thead><tbody>` + r.jobs.map(j => `<tr><td>${esc(j.job)}</td><td>${esc(j.date)}</td><td>${esc(j.col)}</td><td>${j.dir} ${j.pct}% · ${j.unit}원 ${esc(j.method)}</td><td class="n">${j.n}</td><td>${esc((j.owner_label || "").split(" (")[0])}</td><td style="white-space:nowrap"><button data-o="${j.id}" class="pri">불러오기</button> <button data-d="${j.id}" class="danger">삭제</button></td></tr>`).join("") + "</tbody></table>" : '<div class="note">저장된 작업이 없습니다.</div>';
            b.querySelectorAll("[data-o]").forEach(x => x.onclick = () => close({ act: "open", id: +x.dataset.o }));
            b.querySelectorAll("[data-d]").forEach(x => x.onclick = () => close({ act: "del", id: +x.dataset.d, kw }));
          };
          b.querySelector("#jg").onclick = () => { kw = b.querySelector("#jk").value; draw2(); };
          b.querySelector("#jk").onkeydown = e => { if (e.key === "Enter") { e.stopPropagation(); kw = e.target.value; draw2(); } };
          draw2();
        }, buttons: [{ t: "닫기", v: null }] });
      if (!res) return;
      if (res.act === "open") {
        if (V.n && !await ask("지금 목록이 저장된 작업 내용으로 바뀝니다.\n(저장하지 않은 내용은 사라집니다)", "불러오기")) continue;
        await api("rp_load", { id: res.id }); await load(true); toast("불러왔습니다."); return;
      }
      if (res.act === "del") { if (await ask("이 저장 작업을 지웁니다.", "지우기", true)) await api("rp_job_delete", { id: res.id }); }
    }
  });
  const keep = setInterval(() => { const a = document.activeElement; if (CUR === "reprice" && !document.hidden && (!a || a === document.body)) $("#bc").focus(); }, 1000);
  CLEAN = () => clearInterval(keep);
  await load(true);
};

// ------------------------------------------------------------------ POP 라벨 인쇄 (A4 라벨지, 가격변경 결과 → 상품명·바코드·판매가→할인가)
function popPrint(V) {
  const KEY = "popcfg2";
  const DEF = { w: 56, h: 32, gx: 0, gy: 0, cols: 0, rows: 0, offx: 0, offy: 0, pad: 1.5, layout: "A", bg: "#ffffff", fg: "#000000", sale: "#d32f2f",
    sn: true, sb: true, so: true, ss: true, sp: false, arrow: "➜", won: true, tag: "", nameMax: 3.6, saleMax: 7, orig: 55,
    cut: "mark", ext: 4, cutc: "#555555", cutw: 0.2, start: 1, copies: "one", bar: 46 };
  let C = Object.assign({}, DEF);
  try { Object.assign(C, JSON.parse(localStorage.getItem(KEY) || "{}")); } catch (e) {}
  const items = V.rows.map(r => ({ on: true, name: r.name || "", spec: r.spec || "", bc: r.bc, orig: r.base, sale: r.price, n: r.qty > 0 ? Math.round(r.qty) : 1 }));
  const ov = document.createElement("div"); ov.id = "popov";
  const A4W = 210, A4H = 297;
  ov.innerHTML = `<div class="pop-bar pop-noprint"><b style="font-size:16px">🖨 POP 라벨 인쇄 (A4)</b><span class="grow"></span><span id="pInfo" style="color:#fff"></span><button id="pPrint" class="pri">인쇄</button><button id="pReset">기본값으로</button><button id="pClose">닫기</button></div>
  <div class="pop-body"><div class="pop-side pop-noprint">
    <div class="card"><h3 style="margin:0 0 6px">① 라벨 크기·용지</h3>
      <div class="pg"><label>가로 mm<input id="w" type="number" step="0.5"></label><label>세로 mm<input id="h" type="number" step="0.5"></label>
      <label>칸 사이 가로<input id="gx" type="number" step="0.5"></label><label>칸 사이 세로<input id="gy" type="number" step="0.5"></label>
      <label>가로 칸수(0=자동)<input id="cols" type="number" min="0"></label><label>세로 칸수(0=자동)<input id="rows" type="number" min="0"></label>
      <label>위치 보정 좌우 mm<input id="offx" type="number" step="0.1"></label><label>위치 보정 상하 mm<input id="offy" type="number" step="0.1"></label>
      <label>시작 칸 번호<input id="start" type="number" min="1"></label><label>안쪽 여백 mm<input id="pad" type="number" step="0.1" min="0"></label></div>
      <div class="note" style="margin:6px 0 0;font-size:12px">라벨지는 A4 한 장에 배열 전체를 가운데 맞춤으로 놓습니다. 인쇄가 조금 어긋나면 '위치 보정'으로 맞추세요. 이미 쓴 칸이 있으면 '시작 칸 번호'를 올리세요.</div></div>
    <div class="card"><h3 style="margin:0 0 6px">② 라벨에 넣을 내용·배치</h3>
      <div class="pc"><label><input type="checkbox" id="sn"> 상품명</label><label><input type="checkbox" id="sb"> 바코드(숫자 포함)</label><label><input type="checkbox" id="so"> 판매가(가운데 줄)</label><label><input type="checkbox" id="ss"> 할인가</label><label><input type="checkbox" id="sp"> 규격</label><label><input type="checkbox" id="won"> '원' 붙이기</label></div>
      <div class="pg"><label>배치<select id="layout"><option value="A">상품명 / 가격 / 바코드</option><option value="B">상품명 / 바코드 / 가격</option><option value="C">상품명 / 바코드(왼쪽)+가격(오른쪽)</option></select></label>
      <label>화살표<select id="arrow"><option>➜</option><option>→</option><option>⇒</option><option>▶</option><option>»</option><option>⟶</option></select></label>
      <label>문구(예: 특가, SALE)<input id="tag"></label><label>바코드 높이 %<input id="bar" type="number" min="20" max="70"></label>
      <label>상품명 글자 최대 mm<input id="nameMax" type="number" step="0.2"></label><label>할인가 글자 최대 mm<input id="saleMax" type="number" step="0.2"></label>
      <label>판매가 크기 %(할인가 대비)<input id="orig" type="number" min="25" max="100"></label></div>
      <div class="note" style="margin:6px 0 0;font-size:12px">글자는 칸 크기에 맞게 자동으로 줄어듭니다. 배경색이 어두우면 글자색을 밝게 하세요.</div></div>
    <div class="card"><h3 style="margin:0 0 6px">③ 색상·칼선</h3>
      <div class="pg"><label>배경색<input id="bg" type="color"></label><label>글자색<input id="fg" type="color"></label><label>할인가 색<input id="sale" type="color"></label>
      <label>칼선<select id="cut"><option value="none">없음</option><option value="mark">바깥 표시선(길게)</option><option value="full">전체 선(길게)</option></select></label>
      <label>칼선 바깥으로 mm<input id="ext" type="number" step="0.5" min="0"></label><label>칼선 굵기 mm<input id="cutw" type="number" step="0.05" min="0.05"></label><label>칼선 색<input id="cutc" type="color"></label></div>
      <div class="note" style="margin:6px 0 0;font-size:12px">바깥 표시선: 라벨 배열 바깥쪽에 칸 경계마다 짧은 선을 그립니다(라벨 안쪽은 안 지나감). 전체 선: 모든 경계에 긴 선을 그립니다.</div></div>
    <div class="card"><h3 style="margin:0 0 6px">④ 라벨 내용 고치기 <small style="font-weight:400">(이 화면에서만 바뀌고 DB는 그대로)</small></h3>
      <div class="row" style="margin-bottom:6px"><label style="display:flex;gap:6px;align-items:center">장수<select id="copies"><option value="one">상품마다 1장씩</option><option value="qty">수량만큼 여러 장</option></select></label><button id="pAll">전체 선택</button><button id="pNone">전체 해제</button></div>
      <div class="tw" style="max-height:340px"><table class="t" id="pT"></table></div></div>
  </div><div class="pop-prev" id="pPrev"></div></div>`;
  document.body.appendChild(ov); document.body.classList.add("poping");
  const pst = document.createElement("style"); pst.id = "popPage"; pst.textContent = "@media print{@page{size:A4 portrait;margin:0}}"; document.head.appendChild(pst);
  const q = s => ov.querySelector(s);
  const ids = ["w", "h", "gx", "gy", "cols", "rows", "offx", "offy", "start", "pad", "layout", "arrow", "tag", "bar", "nameMax", "saleMax", "orig", "bg", "fg", "sale", "cut", "ext", "cutw", "cutc", "copies"];
  const bools = ["sn", "sb", "so", "ss", "sp", "won"];
  const fill = () => { ids.forEach(i => q("#" + i).value = C[i]); bools.forEach(i => q("#" + i).checked = !!C[i]); };
  const read = () => {
    ids.forEach(i => { const e = q("#" + i); C[i] = (e.type === "number") ? (e.value === "" ? DEF[i] : +e.value) : e.value; });
    bools.forEach(i => C[i] = q("#" + i).checked);
    try { localStorage.setItem(KEY, JSON.stringify(C)); } catch (e) {}
  };
  const fmt = v => (v === null || v === undefined || v === "" || isNaN(Number(v))) ? (v ?? "") : Number(v).toLocaleString("ko-KR") + (C.won ? "원" : "");
  const label = it => {
    const nm = C.sn ? `<div class="pn" data-fit="n" style="font-size:${C.nameMax}mm"><span>${esc(it.name)}${C.sp && it.spec ? " " + esc(it.spec) : ""}</span></div>` : (C.sp && it.spec ? `<div class="pn" data-fit="n" style="font-size:${C.nameMax}mm"><span>${esc(it.spec)}</span></div>` : "");
    const hasO = C.so && it.orig !== null && it.orig !== "" && it.orig !== undefined, hasS = C.ss;
    const pr = (hasO || hasS) ? `<div class="pp" data-fit="p" style="font-size:${C.saleMax}mm">${hasO ? `<span class="po" style="font-size:${C.orig / 100}em">${esc(fmt(it.orig))}</span>` : ""}${hasO && hasS ? `<span class="pa" style="font-size:${Math.max(C.orig * .9, 40) / 100}em">${esc(C.arrow)}</span>` : ""}${hasS ? `<span class="ps">${esc(fmt(it.sale))}</span>` : ""}</div>` : "";
    const code = String(it.bc || "");
    const bar = C.sb ? `<div class="pb"><div class="pbs">${BC.svg(code, 40).replace(/\sheight="\d+"\swidth="\d+"/, "").replace('fill="#000"', "")}</div><div class="pbt">${esc(code)}</div></div>` : "";
    const tag = C.tag ? `<div class="ptag">${esc(C.tag)}</div>` : "";
    const hb = C.bar;
    let body;
    if (C.layout === "A") body = `${nm}<div class="pm" style="flex:${100 - hb - 20}">${pr}</div><div class="pz" style="flex:${hb}">${bar}</div>`;
    else if (C.layout === "B") body = `${nm}<div class="pz" style="flex:${hb}">${bar}</div><div class="pm" style="flex:${100 - hb - 20}">${pr}</div>`;
    else body = `${nm}<div class="pr2" style="flex:${100 - 20}"><div class="pz" style="flex:1">${bar}</div><div class="pm v" style="flex:1">${pr}</div></div>`;
    return `<div class="poplb" style="padding:${C.pad}mm;background:${C.bg};color:${C.fg};--sale:${C.sale}">${tag}${body}</div>`;
  };
  function grid() {
    const w = C.w, h = C.h, gx = C.gx, gy = C.gy, m = C.cut === "none" ? 3 : Math.max(C.ext, 2);
    const cols = C.cols > 0 ? C.cols : Math.max(1, Math.floor((A4W - 2 * m + gx) / (w + gx)));
    const rows = C.rows > 0 ? C.rows : Math.max(1, Math.floor((A4H - 2 * m + gy) / (h + gy)));
    const gw = cols * w + (cols - 1) * gx, gh = rows * h + (rows - 1) * gy;
    return { cols, rows, gw, gh, x0: (A4W - gw) / 2 + C.offx, y0: (A4H - gh) / 2 + C.offy };
  }
  function cutSvg(g) {
    if (C.cut === "none") return "";
    const xs = [], ys = [];
    for (let c = 0; c < g.cols; c++) { xs.push(g.x0 + c * (C.w + C.gx), g.x0 + c * (C.w + C.gx) + C.w); }
    for (let r = 0; r < g.rows; r++) { ys.push(g.y0 + r * (C.h + C.gy), g.y0 + r * (C.h + C.gy) + C.h); }
    const ux = [...new Set(xs.map(v => +v.toFixed(3)))], uy = [...new Set(ys.map(v => +v.toFixed(3)))];
    const e = C.ext, top = g.y0, bot = g.y0 + g.gh, lf = g.x0, rt = g.x0 + g.gw; let o = "";
    const L = (x1, y1, x2, y2) => `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"/>`;
    if (C.cut === "full") { ux.forEach(x => o += L(x, top - e, x, bot + e)); uy.forEach(y => o += L(lf - e, y, rt + e, y)); }
    else { ux.forEach(x => { o += L(x, top - e, x, top) + L(x, bot, x, bot + e); }); uy.forEach(y => { o += L(lf - e, y, lf, y) + L(rt, y, rt + e, y); }); }
    return `<svg class="pcut" viewBox="0 0 ${A4W} ${A4H}" width="${A4W}mm" height="${A4H}mm" stroke="${C.cutc}" stroke-width="${C.cutw}" fill="none">${o}</svg>`;
  }
  function fit() {
    ov.querySelectorAll("[data-fit]").forEach(el => {
      let fs = parseFloat(el.style.fontSize), n = 0;
      const bad = () => el.scrollWidth > el.clientWidth + 0.5 || el.scrollHeight > el.clientHeight + 0.5;
      const un = "mm";
      while (bad() && fs > 1.2 && n++ < 80) { fs -= 0.15; el.style.fontSize = fs + un; }
    });
  }
  let tmr = null;
  function render() {
    const g = grid(), per = g.cols * g.rows;
    const list = [];
    items.forEach(it => { if (!it.on) return; const k = C.copies === "qty" ? Math.max(1, it.n | 0) : 1; for (let i = 0; i < k; i++) list.push(it); });
    const st = Math.max(1, C.start | 0) - 1, total = list.length + st, pages = Math.max(1, Math.ceil(total / per));
    q("#pInfo").textContent = `라벨 ${list.length}장 · 한 장에 ${g.cols}×${g.rows}=${per}칸 · A4 ${pages}페이지`;
    let html = "";
    for (let p = 0; p < pages; p++) {
      let cells = "";
      for (let k = 0; k < per; k++) {
        const idx = p * per + k - st; if (idx < 0 || idx >= list.length) continue;
        const c = k % g.cols, r = Math.floor(k / g.cols);
        cells += `<div class="lc" style="left:${g.x0 + c * (C.w + C.gx)}mm;top:${g.y0 + r * (C.h + C.gy)}mm;width:${C.w}mm;height:${C.h}mm">${label(list[idx])}</div>`;
      }
      html += `<div class="pop-page">${cells}${cutSvg(g)}</div>`;
    }
    const pv = q("#pPrev"); pv.innerHTML = `<div class="pop-zoom" id="pZ">${html}</div>`;
    const z = Math.min(1.2, Math.max(0.3, (pv.clientWidth - 24) / (A4W * 3.7795))); q("#pZ").style.zoom = z;
    fit();
  }
  const later = () => { read(); clearTimeout(tmr); tmr = setTimeout(render, 150); };
  ov.querySelectorAll(".pop-side input,.pop-side select").forEach(e => { if (!e.closest("#pT")) e.addEventListener("input", later); e.addEventListener("change", later); });
  function table() {
    q("#pT").innerHTML = `<thead><tr><th></th><th>상품명</th><th>바코드</th><th>판매가</th><th>할인가</th><th>장수</th></tr></thead><tbody>` + items.map((it, i) =>
      `<tr><td><input type="checkbox" data-i="${i}" data-k="on" ${it.on ? "checked" : ""}></td><td><input data-i="${i}" data-k="name" value="${esc(it.name)}" style="width:150px"></td><td><input data-i="${i}" data-k="bc" value="${esc(it.bc)}" style="width:110px"></td><td><input data-i="${i}" data-k="orig" value="${it.orig ?? ""}" style="width:70px;text-align:right"></td><td><input data-i="${i}" data-k="sale" value="${it.sale ?? ""}" style="width:70px;text-align:right"></td><td><input data-i="${i}" data-k="n" value="${it.n}" style="width:45px;text-align:right"></td></tr>`).join("") + "</tbody>";
    q("#pT").querySelectorAll("input").forEach(e => { const f = () => { const it = items[+e.dataset.i], k = e.dataset.k; if (k === "on") it.on = e.checked; else if (k === "orig" || k === "sale") it[k] = e.value.trim() === "" ? null : Number(e.value.replace(/,/g, "")); else if (k === "n") it.n = Math.max(1, parseInt(e.value) || 1); else it[k] = e.value; clearTimeout(tmr); tmr = setTimeout(render, 200); }; e.oninput = f; e.onchange = f; });
  }
  q("#pAll").onclick = () => { items.forEach(i => i.on = true); table(); render(); };
  q("#pNone").onclick = () => { items.forEach(i => i.on = false); table(); render(); };
  q("#pReset").onclick = () => { C = Object.assign({}, DEF); fill(); read(); render(); };
  const close = () => { document.body.classList.remove("poping"); ov.remove(); pst.remove(); window.removeEventListener("resize", later); };
  q("#pClose").onclick = close;
  q("#pPrint").onclick = () => { if (!items.some(i => i.on)) return toast("인쇄할 라벨이 없습니다.", true); render(); setTimeout(() => window.print(), 100); };
  window.addEventListener("resize", later);
  fill(); table(); render();
}

// ------------------------------------------------------------------ 재고조사 (여러 사람이 각자 스캔 -> 실시간으로 하나로 합산)
PAGES.inv = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));
  const S = await getSettings(), admin = ME.role === "admin";
  let sid = 0; try { sid = +localStorage.getItem("inv_sid") || 0; } catch (e) { }
  let ver = "", sess = null;
  el.innerHTML = `<h2>재고조사 <small>여러 사람이 각자 다른 곳에서 스캔 → 실시간으로 하나로 합산</small></h2>
  <div class="card noprint"><div class="row">
    <div><label>재고조사 선택</label><select id="ss" style="min-width:240px"></select></div>
    <div><label>내 구역(위치)</label><input id="zn" class="y" style="width:150px" placeholder="예: A창고 2열"></div>
    <div><label>수량 (비우면 ${esc(S.defqty)})</label><input id="qty" class="y" style="width:90px" inputmode="numeric" autocomplete="off"></div>
    <label style="display:flex;align-items:center;gap:6px;margin-top:18px"><input type="checkbox" id="kb" style="width:auto"> 화면 키보드 사용</label>
    <span class="grow"></span>
    ${admin ? '<button id="bNew" class="pri">➕ 새 재고조사 시작</button><button id="bSt">마감</button><button id="bDel" class="danger">삭제</button>' : ""}
  </div><div id="sinfo" class="note" style="margin:8px 0 0"></div></div>
  <div class="stats" id="st"></div>
  <div class="scanbox noprint"><input id="bc" class="bc" placeholder="바코드를 스캔하세요 (스캔 후 자동 Enter)" autocomplete="off" autocapitalize="off" inputmode="none"><button id="bAdd" class="pri">추가</button><button id="bLast" class="danger">↶ 내 마지막 줄 삭제</button></div>
  <div id="big" class="noprint" style="margin:8px 0;padding:12px;border-radius:10px;white-space:pre-line;background:var(--soft);font-size:18px;font-weight:700;text-align:center;color:var(--mut)">스캔을 기다리는 중…</div>
  <div class="row noprint" style="margin-bottom:8px"><button id="bView">🔍 보일 필드 선택</button><button id="bX" class="pri">엑셀·CSV 저장 (필드 선택)</button><button id="bXd">스캔 상세내역 저장</button><button id="bP">인쇄</button></div>
  <div class="cols2" style="grid-template-columns:minmax(0,2fr) minmax(280px,1fr);align-items:start">
    <div class="tw tall" id="tot"></div>
    <div><div class="card" style="padding:8px"><h3 style="margin:0 0 6px">참여자 현황</h3><div id="wk"></div></div>
    <div class="card" style="padding:8px;margin-top:10px"><h3 style="margin:0 0 6px">최근 스캔</h3><div id="rc"></div></div></div>
  </div>`;
  try { $("#zn").value = localStorage.getItem("inv_zone") || ""; } catch (e) { }
  $("#zn").onchange = () => { try { localStorage.setItem("inv_zone", $("#zn").value); } catch (e) { } };
  const open = () => sess && sess.status === "open";
  async function loadList(pick) {
    const L = (await api("inv_list")).sessions;
    if (pick) sid = pick;
    if (!L.some(x => x.id === sid)) sid = (L.find(x => x.status === "open") || L[0] || {}).id || 0;
    $("#ss").innerHTML = L.length ? L.map(x => `<option value="${x.id}" ${x.id === sid ? "selected" : ""}>${x.status === "open" ? "🟢" : "🔒"} ${esc(x.name)} (${x.n}건)</option>`).join("") : "<option value=''>진행 중인 재고조사가 없습니다</option>";
    try { localStorage.setItem("inv_sid", sid); } catch (e) { }
    ver = ""; await refresh();
  }
  async function refresh(force) {
    if (!sid) { sess = null; $("#sinfo").textContent = admin ? "[➕ 새 재고조사 시작]을 눌러 재고조사를 만드세요. 직원들이 이 메뉴에서 같은 재고조사를 선택하면 하나로 합산됩니다." : "관리자가 재고조사를 시작하면 여기에서 선택할 수 있습니다."; $("#st").innerHTML = ""; $("#tot").innerHTML = $("#wk").innerHTML = $("#rc").innerHTML = ""; return; }
    const v = (await api("inv_ver", { sid })).ver; if (v === ver && !force) return; ver = v;
    const r = await api("inv_view", { sid }); sess = r.sess;
    $("#sinfo").innerHTML = `${sess.status === "open" ? "🟢 <b>진행 중</b> — 모든 참여자의 스캔이 실시간으로 합산됩니다." : "🔒 <b>마감됨</b> — 더 이상 스캔할 수 없습니다."} (시작 ${esc(sess.created)})` + (admin ? ' · 관리자는 아래 [최근 스캔]에서 잘못 올라온 스캔을 지울 수 있습니다.' : "");
    if (admin) $("#bSt").textContent = sess.status === "open" ? "마감" : "다시 열기";
    $("#st").innerHTML = `<div class="stat"><b>${r.n.toLocaleString()}</b><span>전체 스캔 건수</span></div><div class="stat"><b>${r.kinds.toLocaleString()}</b><span>상품 종류</span></div><div class="stat"><b>${num(r.qty)}</b><span>실사 총 수량</span></div><div class="stat"><b>${r.workers.length}</b><span>참여자</span></div><div class="stat"><b>${num(r.mine_qty)}</b><span>내 스캔 수량 (${r.mine_n}건)</span></div><div class="stat ${r.n_missing ? "warn" : ""}"><b>${r.n_missing}</b><span>자료에 없음(종류)</span></div>`;
    const dq = r.has_dbqty;
    $("#tot").innerHTML = `<table class="t"><thead><tr><th>바코드</th><th>상품명</th>${r.vcols.map(c => `<th>${esc(c)}</th>`).join("")}<th class="n">실사 합계</th>${dq ? '<th class="n">전산(DB)</th><th class="n">차이</th>' : ""}<th>구역별</th><th>작업자별</th></tr></thead><tbody>${r.rows.map(x => `<tr class="${x.status === "자료없음" ? "missrow" : ""}"><td>${esc(x.bc)}</td><td>${esc(x.name)}</td>${x.x.map(v => `<td${typeof v === "number" ? ' class="n"' : ""}>${cellv(v)}</td>`).join("")}<td class="n"><b>${num(x.qty)}</b></td>${dq ? `<td class="n">${num(x.dbqty)}</td><td class="n" style="${x.diff ? "color:#c62828;font-weight:700" : ""}">${x.diff === null ? "" : num(x.diff)}</td>` : ""}<td style="font-size:12px">${esc(x.zones)}</td><td style="font-size:12px">${esc(x.workers)}</td></tr>`).join("") || `<tr><td colspan="9" style="text-align:center;color:var(--mut);padding:24px">아직 스캔한 내용이 없습니다.</td></tr>`}</tbody></table>${r.more ? `<div class="note">화면에는 최근 ${r.rows.length}종류만 보입니다. (저장하는 파일에는 전부 들어갑니다) 나머지 ${r.more}종류</div>` : ""}`;
    $("#wk").innerHTML = `<table class="t"><thead><tr><th>작업자</th><th class="n">건수</th><th class="n">수량</th><th>구역</th></tr></thead><tbody>${r.workers.map(w => `<tr><td>${esc(w.who)}<br><small style="color:var(--mut)">${esc(w.last)}</small></td><td class="n">${w.n}</td><td class="n">${num(w.qty)}</td><td style="font-size:12px">${esc(w.zones)}</td></tr>`).join("") || '<tr><td colspan="4" style="color:var(--mut)">없음</td></tr>'}</tbody></table>`;
    $("#rc").innerHTML = `<table class="t"><tbody>${r.recent.map(x => `<tr><td style="font-size:12px;white-space:nowrap">${esc(x.ts)}</td><td style="font-size:12px">${esc(x.who.split(" (")[0])}${x.zone ? `<br><small style="color:var(--mut)">${esc(x.zone)}</small>` : ""}</td><td style="font-size:12px">${esc(x.name || x.bc)}</td><td class="n">${num(x.qty)}</td><td>${x.mine || admin ? `<button data-del="${x.id}" style="padding:1px 6px" title="이 스캔 지우기">✕</button>` : ""}</td></tr>`).join("")}</tbody></table>`;
    $$("[data-del]").forEach(b => b.onclick = run(async () => { await api("inv_scan_delete", { id: +b.dataset.del }); await refresh(true); }));
  }
  const bc = $("#bc");
  const setBig = (t, bg, fg) => { const b = $("#big"); b.textContent = t; b.style.background = bg; b.style.color = fg; };
  const add = run(async () => {
    const code = bc.value.trim(); if (!code) return;
    if (!sid) return info("먼저 재고조사를 선택하세요.");
    if (!open()) return info("마감된 재고조사입니다.");
    const q = $("#qty").value.trim();
    bc.value = ""; $("#qty").value = "";
    try {
      const r = await api("inv_scan", { sid, zone: $("#zn").value, bc: code, qty: q });
      const sum = `\n내 합계 ${num(r.my_total)}개 (${r.my_count}번) · 전체 참여자 합계 ${num(r.all_total)}개 (${r.all_count}번)`;
      if (r.digit_bad) { beep(3); setBig(`⚠ 자리수 확인: ${code} (${code.length}자리)${sum}`, "#fde8e8", "#c62828"); }
      else if (!r.found) { beep(2); setBig(`자료에 없음: ${code}${q ? "  × " + q : ""}${sum}`, "#fff3e0", "#c76a00"); }
      else { beep(1); setBig(`${r.name}${q ? "  × " + q : ""}${sum}`, "#e3f6ea", "#1b8a4b"); }
    } catch (e) { beep(3); setBig(e.message || String(e), "#fde8e8", "#c62828"); }
    bc.focus(); refresh(true);
  });
  bc.onkeydown = e => { if (e.key === "Enter" || (e.key === "Tab" && !e.shiftKey && bc.value.trim())) { e.preventDefault(); add(); } };
  $("#qty").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); bc.focus(); } };   // 수량 입력 후 Enter → 바코드 칸
  $("#bAdd").onclick = add;
  $("#kb").onchange = () => { bc.setAttribute("inputmode", $("#kb").checked ? "text" : "none"); bc.blur(); bc.focus(); };
  $("#bLast").onclick = run(async () => {
    if (!sid) return info("먼저 재고조사를 선택하세요.");
    const r = await api("inv_delete_last", { sid });
    if (!r.found) { toast("지울 내 스캔이 없습니다."); bc.focus(); return; }
    setBig(`삭제함: ${r.bc}${r.name ? "  " + r.name : ""}  × ${num(r.qty)}`, "var(--soft)", "var(--mut)"); bc.focus(); refresh(true);
  });
  $("#ss").onchange = () => { sid = +$("#ss").value; try { localStorage.setItem("inv_sid", sid); } catch (e) { } ver = ""; run(refresh)(); };
  $("#bView").onclick = run(async () => { if (await viewPick()) refresh(true); });
  $("#bP").onclick = () => print();
  $("#bXd").onclick = () => sid && download(`/download/inv?sid=${sid}&detail=1&fmt=xlsx`);
  $("#bX").onclick = run(async () => {
    if (!sid) return info("재고조사를 선택하세요.");
    const ef = await api("inv_fields"); let get;
    const r = await dialog({ title: "재고조사 저장 — 필드 고르기", wide: true, html: `<div class="row" style="margin-bottom:8px"><div><label>파일 형식</label><select id="fm"><option value="xlsx">엑셀 (.xlsx)</option><option value="csv">CSV (.csv)</option></select></div></div><div id="fl"></div>`,
      mount: b => { get = fieldList(b.querySelector("#fl"), ef.fields, ef.default, { grp: true }); }, buttons: [{ t: "취소", v: null }, { t: "PC에 다운로드", v: b => { const f = get(); if (!f.length) { toast("필드를 하나 이상 고르세요.", true); return false; } return { f, fmt: b.querySelector("#fm").value }; }, cls: "pri" }] });
    if (!r) return; await api("inv_export_set", { cols: r.f });
    download(`/download/inv?sid=${sid}&fmt=${r.fmt}&f=${encodeURIComponent(r.f.join("|"))}`);
  });
  if (admin) {
    $("#bNew").onclick = run(async () => { const n = prompt("재고조사 이름", new Date().toISOString().slice(0, 7) + " 재고조사"); if (!n) return; const r = await api("inv_create", { name: n }); await loadList(r.id); });
    $("#bSt").onclick = run(async () => { if (!sid) return; const to = sess.status === "open" ? "closed" : "open"; if (to === "closed" && !confirm("마감하면 직원들이 더 스캔할 수 없습니다. 마감할까요?")) return; await api("inv_status", { id: sid, status: to }); await loadList(); });
    $("#bDel").onclick = run(async () => { if (!sid || !confirm("이 재고조사와 모든 스캔 내용을 지웁니다. 계속할까요?")) return; await api("inv_delete", { id: sid }); sid = 0; await loadList(); });
  }
  const keep = setInterval(() => { const a = document.activeElement; if (CUR === "inv" && !document.hidden && (!a || a === document.body)) bc.focus(); }, 800);
  const poll = setInterval(async () => { if (!document.hidden && CUR === "inv") { try { await refresh(); } catch (e) { } } }, 2000);
  CLEAN = () => { clearInterval(keep); clearInterval(poll); };
  await loadList(); bc.focus();
};

// ------------------------------------------------------------------ 입고검수 (업체가 준 입고수량 엑셀 ↔ 실제 스캔수량 검산, 여러 사람 실시간 합산)
PAGES.receive = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));
  const S = await getSettings();
  let sid = 0; try { sid = +localStorage.getItem("rcv_sid") || 0; } catch (e) { }
  let ver = "", sess = null, R = null, flt = "all", kw = "", ord = "last";
  const COL = { "일치": ["#e3f6ea", "#1b8a4b"], "부족": ["#fff8e1", "#8a6d00"], "초과": ["#fde8e8", "#c62828"], "미스캔": ["transparent", "var(--mut)"], "예정없음": ["#fde8e8", "#c62828"] };
  el.innerHTML = `<h2>입고검수 <small>업체가 보내준 입고수량(엑셀) ↔ 실제 스캔수량 검산 · 여러 사람 실시간 합산</small></h2>
  <div class="card noprint"><div class="row">
    <div><label>입고검수 선택</label><select id="ss" style="min-width:260px"></select></div>
    <div><label>수량 (비우면 ${esc(S.defqty)})</label><input id="qty" class="y" style="width:90px" inputmode="numeric" autocomplete="off"></div>
    <label style="display:flex;align-items:center;gap:6px;margin-top:18px"><input type="checkbox" id="kb" style="width:auto"> 화면 키보드 사용</label>
    <span class="grow"></span><button id="bNew" class="pri">➕ 새 입고검수 (업체 엑셀 올리기)</button><button id="bSt">마감</button><button id="bDel" class="danger">삭제</button>
  </div><div id="sinfo" class="note" style="margin:8px 0 0"></div></div>
  <div class="stats" id="st"></div>
  <div class="scanbox noprint"><input id="bc" class="bc" placeholder="바코드를 스캔하세요 (스캔 후 자동 Enter)" autocomplete="off" autocapitalize="off" inputmode="none"><button id="bAdd" class="pri">추가</button><button id="bLast" class="danger">↶ 내 마지막 줄 삭제</button></div>
  <div id="big" class="noprint" style="margin:8px 0;padding:14px;border-radius:10px;white-space:pre-line;background:var(--soft);font-size:19px;font-weight:700;text-align:center;color:var(--mut)">스캔을 기다리는 중…</div>
  <div class="row noprint" style="margin-bottom:8px"><div><label>보기</label><select id="fl"><option value="all">전체</option><option value="todo">확인 필요 (부족·초과·예정없음)</option><option value="부족">부족</option><option value="미스캔">아직 안 들어옴</option><option value="일치">일치</option><option value="초과">초과</option><option value="예정없음">예정에 없는 상품</option></select></div>
    <div><label>정렬</label><select id="od"><option value="last">마지막 스캔 순</option><option value="file">업체 파일 순서</option></select></div>
    <div><label>찾기 (바코드·상품명)</label><input id="sk" style="width:200px"></div><span class="grow"></span><button id="bX" class="pri">엑셀로 저장</button><button id="bC">CSV</button><button id="bP">인쇄</button></div>
  <div class="cols2" style="grid-template-columns:minmax(0,2fr) minmax(260px,1fr);align-items:start">
    <div class="tw tall" id="tot"></div>
    <div><div class="card" style="padding:8px"><h3 style="margin:0 0 6px">참여자 현황</h3><div id="wk"></div></div>
    <div class="card" style="padding:8px;margin-top:10px"><h3 style="margin:0 0 6px">최근 스캔</h3><div id="rc"></div></div></div>
  </div>`;
  const open = () => sess && sess.status === "open";
  async function loadList(pick) {
    const L = (await api("rcv_list")).sessions;
    if (pick) sid = pick;
    if (!L.some(x => x.id === sid)) sid = (L.find(x => x.status === "open") || L[0] || {}).id || 0;
    $("#ss").innerHTML = L.length ? L.map(x => `<option value="${x.id}" ${x.id === sid ? "selected" : ""}>${x.status === "open" ? "🟢" : "🔒"} ${esc(x.name)} (${num(x.scn_qty)}/${num(x.exp_qty)})</option>`).join("") : "<option value=''>(입고검수가 없습니다)</option>";
    try { localStorage.setItem("rcv_sid", sid); } catch (e) { }
    ver = ""; await refresh();
  }
  const cellq = (r, f, v, shown) => r.id && !r.dup ? `<td class="n ed" data-id="${r.id}" data-f="${f}" style="cursor:pointer" title="눌러서 고치기 (업체 자료가 틀렸을 때)">${shown}</td>` : `<td class="n">${shown}</td>`;
  function drawTable() {
    if (!R) return;
    let rows = R.rows.filter(r => !r.dup);
    if (flt === "todo") rows = rows.filter(r => ["부족", "초과", "예정없음"].includes(r.status)); else if (flt !== "all") rows = rows.filter(r => r.status === flt);
    const k = kw.trim().toLowerCase(); if (k) rows = rows.filter(r => (r.bc + " " + r.name).toLowerCase().includes(k));
    if (ord === "last") rows = rows.map((r, i) => [r, i]).sort((a, b) => (b[0].last - a[0].last) || (a[1] - b[1])).map(x => x[0]);
    $("#tot").innerHTML = `<table class="t"><thead><tr><th>바코드</th><th>상품명</th><th class="n">단가</th><th class="n">입고수량(업체)</th><th class="n">스캔수량</th><th class="n">차이</th><th>상태</th></tr></thead><tbody>` + rows.slice(0, 1500).map(r => {
      const c = COL[r.status] || ["transparent", "inherit"], d = r.diff;
      return `<tr style="background:${c[0]}"><td>${esc(r.bc)}</td><td>${esc(r.name || "(이름 없음)")}</td>${cellq(r, "cost", r.cost, num(r.cost))}${cellq(r, "qty", r.exp, r.exp === null ? "-" : num(r.exp))}<td class="n" style="font-weight:700">${num(r.scn)}</td><td class="n" style="font-weight:700;color:${c[1]}">${d === null ? "" : (d > 0 ? "+" : "") + num(d)}</td><td style="color:${c[1]};font-weight:700">${esc(r.status)}</td></tr>`;
    }).join("") + "</tbody></table>" + (rows.length > 1500 ? `<div class="note">${rows.length - 1500}줄 더 있음 (보기·찾기로 좁히세요)</div>` : "") + (rows.length ? "" : '<div class="note">표시할 줄이 없습니다.</div>');
    $$("#tot .ed").forEach(td => td.onclick = () => {
      if (td.querySelector("input") || !open()) return;
      const id = +td.dataset.id, f = td.dataset.f, row = R.rows.find(x => x.id === id), cur = f === "qty" ? row.exp : row.cost;
      td.innerHTML = `<input value="${cur ?? ""}" style="width:80px;text-align:right" inputmode="decimal">`; const i = td.querySelector("input"); i.focus(); i.select(); let done = false;
      const fin = run(async save => { if (done) return; done = true; if (save) await api("rcv_exp_update", { id, field: f, value: i.value }); await refresh(true); });
      i.onkeydown = e => { if (e.key === "Enter") fin(true); if (e.key === "Escape") fin(false); }; i.onblur = () => fin(true);
    });
  }
  async function refresh(force) {
    if (!sid) { sess = null; R = null; $("#sinfo").textContent = "[➕ 새 입고검수]를 눌러 업체가 보내준 엑셀(바코드·상품명·단가·입고수량)을 올리세요. 같은 입고검수를 여러 사람이 열어 스캔하면 실시간으로 합산됩니다."; $("#st").innerHTML = ""; $("#tot").innerHTML = ""; $("#wk").innerHTML = ""; $("#rc").innerHTML = ""; $("#bSt").style.display = $("#bDel").style.display = "none"; return; }
    const v = (await api("rcv_ver", { sid })).ver; if (v === ver && !force) return; ver = v;
    R = await api("rcv_view", { sid }); sess = R.sess;
    $("#bSt").style.display = $("#bDel").style.display = "";
    $("#sinfo").innerHTML = `${sess.status === "open" ? "🟢 <b>진행 중</b> — 모든 참여자의 스캔이 실시간으로 합산됩니다." : "🔒 <b>마감됨</b> — 더 이상 스캔할 수 없습니다."} (만든 사람 ${esc((sess.creator || "").split(" (")[0])} · ${esc(sess.created)}${sess.src ? " · 파일 " + esc(sess.src) : ""})`;
    $("#bSt").textContent = sess.status === "open" ? "마감" : "다시 열기";
    const c = R.cnt, pct = R.exp_qty ? Math.min(100, Math.round(R.scn_qty * 100 / R.exp_qty)) : 0;
    $("#st").innerHTML = `<div class="stat"><b>${num(R.exp_qty)}</b><span>입고수량 합계 (${R.kinds}종)</span></div><div class="stat"><b>${num(R.scn_qty)}</b><span>스캔수량 합계 (${pct}%)</span></div><div class="stat"><b style="color:#1b8a4b">${c["일치"]}</b><span>일치</span></div><div class="stat"><b style="color:#8a6d00">${c["부족"]}</b><span>부족(진행중)</span></div><div class="stat"><b>${c["미스캔"]}</b><span>아직 안 들어옴</span></div><div class="stat ${c["초과"] ? "bad" : ""}"><b>${c["초과"]}</b><span>초과</span></div><div class="stat ${c["예정없음"] ? "bad" : ""}"><b>${c["예정없음"]}</b><span>예정에 없는 상품</span></div><div class="stat"><b>${num(R.exp_amt)}</b><span>입고금액 (단가×입고수량)</span></div>`;
    drawTable();
    $("#wk").innerHTML = `<table class="t"><thead><tr><th>작업자</th><th class="n">건수</th><th class="n">수량</th></tr></thead><tbody>${R.workers.map(w => `<tr><td>${esc(w.who)}</td><td class="n">${w.n}</td><td class="n">${num(w.qty)}</td></tr>`).join("") || '<tr><td colspan="3" style="color:var(--mut)">아직 스캔 없음</td></tr>'}</tbody></table>`;
    $("#rc").innerHTML = `<table class="t"><tbody>${R.recent.map(x => `<tr><td style="font-size:12px;white-space:nowrap">${esc(x.ts)}</td><td style="font-size:12px">${esc(x.who.split(" (")[0])}</td><td style="font-size:12px">${esc(x.bc)}</td><td class="n" style="font-size:12px">${num(x.qty)}</td><td>${x.mine || ME.role === "admin" ? `<button class="danger" data-del="${x.id}" style="padding:1px 6px">✕</button>` : ""}</td></tr>`).join("")}</tbody></table>`;
    $$("#rc [data-del]").forEach(b => b.onclick = run(async () => { await api("rcv_scan_delete", { id: +b.dataset.del }); await refresh(true); }));
  }
  const bc = $("#bc");
  const setBig = (t, bg, fg) => { const b = $("#big"); b.textContent = t; b.style.background = bg; b.style.color = fg; };
  const add = run(async () => {
    const code = bc.value.trim(); if (!code) return;
    if (!sid) return info("먼저 입고검수를 선택하거나 새로 만드세요.");
    if (!open()) return info("마감된 입고검수입니다.");
    const q = $("#qty").value.trim(); bc.value = ""; $("#qty").value = "";
    try {
      const r = await api("rcv_scan", { sid, bc: code, qty: q });
      const nm = r.name || "(이름 없음)";
      if (r.status === "예정없음") { beep(2); setBig(`⚠ 입고 예정에 없는 상품\n${nm}  (${code})\n스캔 합계 ${num(r.scn)}개`, "#fde8e8", "#c62828"); }
      else if (r.status === "일치") { beep(1); setBig(`✔ 일치  ${nm}\n입고 ${num(r.exp)} = 스캔 ${num(r.scn)}`, "#e3f6ea", "#1b8a4b"); }
      else if (r.status === "초과") { beep(2); setBig(`⚠ 초과 +${num(r.diff)}  ${nm}\n입고 ${num(r.exp)} · 스캔 ${num(r.scn)}`, "#fde8e8", "#c62828"); }
      else { beep(1); setBig(`${nm}\n입고 ${num(r.exp)} · 스캔 ${num(r.scn)} · 남은 ${num(-r.diff)}`, "#fff8e1", "#8a6d00"); }
      if (r.digit_bad) { beep(3); }
    } catch (e) { beep(3); setBig(e.message || String(e), "#fde8e8", "#c62828"); }
    bc.focus(); refresh(true);
  });
  bc.onkeydown = e => { if (e.key === "Enter" || (e.key === "Tab" && !e.shiftKey && bc.value.trim())) { e.preventDefault(); add(); } };
  $("#qty").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); bc.focus(); } };
  $("#bAdd").onclick = add;
  $("#kb").onchange = () => { bc.setAttribute("inputmode", $("#kb").checked ? "text" : "none"); bc.blur(); bc.focus(); };
  $("#bLast").onclick = run(async () => {
    if (!sid) return info("먼저 입고검수를 선택하세요.");
    const r = await api("rcv_delete_last", { sid });
    if (!r.found) { toast("지울 내 스캔이 없습니다."); bc.focus(); return; }
    setBig(`삭제함: ${r.bc}${r.name ? "  " + r.name : ""}  × ${num(r.qty)}`, "var(--soft)", "var(--mut)"); bc.focus(); refresh(true);
  });
  $("#ss").onchange = () => { sid = +$("#ss").value; try { localStorage.setItem("rcv_sid", sid); } catch (e) { } ver = ""; run(refresh)(); };
  $("#fl").onchange = () => { flt = $("#fl").value; drawTable(); };
  $("#od").onchange = () => { ord = $("#od").value; drawTable(); };
  $("#sk").oninput = () => { kw = $("#sk").value; drawTable(); };
  $("#bP").onclick = () => print();
  $("#bX").onclick = () => sid ? download(`/download/receive?sid=${sid}&fmt=xlsx`) : info("입고검수를 선택하세요.");
  $("#bC").onclick = () => sid ? download(`/download/receive?sid=${sid}&fmt=csv`) : info("입고검수를 선택하세요.");
  $("#bSt").onclick = run(async () => { if (!sid) return; const to = sess.status === "open" ? "closed" : "open"; if (to === "closed" && !await ask("마감하면 더 이상 스캔할 수 없습니다. 마감할까요?", "마감")) return; await api("rcv_status", { id: sid, status: to }); await loadList(); });
  $("#bDel").onclick = run(async () => { if (!sid || !await ask("이 입고검수와 모든 스캔 내용을 지웁니다. 계속할까요?", "삭제", true)) return; await api("rcv_delete", { id: sid }); sid = 0; await loadList(); });
  $("#bNew").onclick = run(async () => {
    const file = await pickFile(); if (!file) return;
    if (!/\.(xlsx|xls|csv|txt|tsv)$/i.test(file.name)) return toast("엑셀(.xls · .xlsx) 또는 CSV 파일만 올릴 수 있습니다.", true);
    const up = await uploadFile(file, "vendor");
    let st = { sheet: up.sheets[0], hrow: null, cols: null, name: file.name.replace(/\.[^.]+$/, "") };
    const KN = [["bc", "바코드"], ["name", "상품명"], ["cost", "단가"], ["qty", "입고수량"]];
    const res = await dialog({
      title: `'${file.name}' → 새 입고검수`, wide: true, html: `<div class="row"><div><label>입고검수 이름 (업체명·입고일 등)</label><input id="rn" style="width:280px" value="${esc(st.name)}"></div>${up.sheets.length > 1 ? `<div><label>시트</label><select id="rs">${up.sheets.map(s => `<option>${esc(s)}</option>`).join("")}</select></div>` : ""}</div><div id="rm" style="margin-top:8px">읽는 중…</div>`,
      buttons: [{ t: "취소", v: null }, { t: "입고검수 만들기", cls: "pri", v: b => { if (!st.ok) { toast("열 설정을 확인하세요: " + (st.problem || ""), true); return false; } const n = $("#rn", b).value.trim(); if (!n) { toast("이름을 입력하세요.", true); return false; } return { name: n, sheet: st.sheet, hrow: st.hrow, cols: st.cols }; } }],
      mount: b => {
        const load = async () => {
          const m = await api("vendor_map", { sheet: st.sheet, hrow: st.hrow, cols: st.cols, merge: true });
          st.hrow = m.hrow; st.cols = m.cols; st.ok = !m.problem; st.problem = m.problem;
          const opt = ci => `<option value="-1" ${ci < 0 ? "selected" : ""}>(없음)</option>` + m.headers.map((h, i) => `<option value="${i}" ${i === ci ? "selected" : ""}>${esc(h)}</option>`).join("");
          b.querySelector("#rm").innerHTML = `<div class="row">${KN.map(([k, t]) => `<div><label>${t} 열</label><select data-c="${k}" style="max-width:190px">${opt(m.cols[k])}</select></div>`).join("")}<div><label>제목 줄 번호</label><input id="rh" type="number" min="0" style="width:80px" value="${m.hrow}"></div></div>` +
            (m.problem ? `<div class="note err">${esc(m.problem)}</div>` : `<div class="note">읽은 상품 <b>${num(m.n_items)}</b>종 · 입고수량 합계 <b>${num(m.sum_qty)}</b>${m.n_dup ? ` · 같은 바코드 ${m.n_dup}줄은 합쳤습니다` : ""}${m.n_warn ? ` · 확인 필요 ${m.n_warn}줄` : ""}${m.n_skipped ? ` · 건너뜀 ${m.n_skipped}줄` : ""}</div>`) +
            `<div class="tw" style="max-height:260px"><table class="t"><thead><tr><th>바코드</th><th>상품명</th><th class="n">단가</th><th class="n">입고수량</th></tr></thead><tbody>${m.items.slice(0, 12).map(i => `<tr><td>${esc(i.bc)}</td><td>${esc(i.name)}</td><td class="n">${num(i.cost)}</td><td class="n">${num(i.qty)}</td></tr>`).join("")}</tbody></table></div>`;
          b.querySelectorAll("[data-c]").forEach(s => s.onchange = () => { st.cols = Object.assign({}, st.cols, { [s.dataset.c]: +s.value }); load(); });
          b.querySelector("#rh").onchange = e => { st.hrow = +e.target.value || 0; load(); };
        };
        const sh = b.querySelector("#rs"); if (sh) sh.onchange = () => { st.sheet = sh.value; st.hrow = null; st.cols = null; load(); };
        load();
      }
    });
    if (!res) return;
    const r = await api("rcv_create", { name: res.name, sheet: res.sheet, hrow: res.hrow, cols: res.cols });
    toast(`입고검수를 만들었습니다. (${r.n}종)`); await loadList(r.id);
  });
  const keep = setInterval(() => { const a = document.activeElement; if (CUR === "receive" && !document.hidden && (!a || a === document.body)) bc.focus(); }, 800);
  const poll = setInterval(async () => { if (!document.hidden && CUR === "receive") { try { await refresh(); } catch (e) { } } }, 2000);
  CLEAN = () => { clearInterval(keep); clearInterval(poll); };
  await loadList(); bc.focus();
};

// ---- barcode drawing (EAN-13 / Code128) -> SVG string
const BC = (() => {
  const L = ["0001101","0011001","0010011","0111101","0100011","0110001","0101111","0111011","0110111","0001011"];
  const G = ["0100111","0110011","0011011","0100001","0011101","0111001","0000101","0010001","0001001","0010111"];
  const R = ["1110010","1100110","1101100","1000010","1011100","1001110","1010000","1000100","1001000","1110100"];
  const PAR = ["LLLLLL","LLGLGG","LLGGLG","LLGGGL","LGLLGG","LGGLLG","LGGGLL","LGLGLG","LGLGGL","LGGLGL"];
  const C128 = ["212222","222122","222221","121223","121322","131222","122213","122312","132212","221213","221312","231212","112232","122132","122231","113222","123122","123221","223211","221132","221231","213212","223112","312131","311222","321122","321221","312212","322112","322211","212123","212321","232121","111323","131123","131321","112313","132113","132311","211313","231113","231311","112133","112331","132131","113123","113321","133121","313121","211331","231131","213113","213311","213131","311123","311321","331121","312113","312311","332111","314111","221411","431111","111224","111422","121124","121421","141122","141221","112214","112412","122114","122411","142112","142211","241211","221114","413111","241112","134111","111242","121142","121241","114212","124112","124211","411212","421112","421211","212141","214121","412121","111143","111341","131141","114113","114311","411113","411311","113141","114131","311141","411131","211412","211214","211232","2331112"];
  const bars = pat => { let o = "", x = 0; for (let i = 0; i < pat.length; i++) { const w = +pat[i]; if (i % 2 === 0) o += `<rect x="${x}" y="0" width="${w}" height="H"/>`; x += w; } return [o, x]; };
  function ean13(d) {
    let m = "101"; const p = PAR[+d[0]];
    for (let i = 1; i <= 6; i++) m += (p[i - 1] === "L" ? L : G)[+d[i]];
    m += "01010"; for (let i = 7; i <= 12; i++) m += R[+d[i]]; m += "101";
    return m;
  }
  function svg(code, h) {
    code = String(code || ""); h = h || 44;
    let body = "", w = 0, label = code;
    if (/^\d{13}$/.test(code)) {
      const m = ean13(code); w = m.length + 18;
      for (let i = 0; i < m.length; i++) if (m[i] === "1") body += `<rect x="${i + 9}" y="0" width="1" height="${h}"/>`;
    } else if (/^[\x20-\x7e]+$/.test(code)) {
      const vals = [104]; let sum = 104;
      for (let i = 0; i < code.length; i++) { const v = code.charCodeAt(i) - 32; vals.push(v); sum += v * (i + 1); }
      vals.push(sum % 103); vals.push(106);
      let x = 10;
      vals.forEach(v => { const pat = C128[v]; for (let i = 0; i < pat.length; i++) { const wd = +pat[i]; if (i % 2 === 0) body += `<rect x="${x}" y="0" width="${wd}" height="${h}"/>`; x += wd; } });
      w = x + 10;
    } else return "";
    return `<svg xmlns="http://www.w3.org/2000/svg" class="bcsvg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" height="${h}" width="${Math.round(w * 1.6)}" fill="#000">${body}</svg>`;
  }
  return { svg };
})();

PAGES.result = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));

  const r = await api("result"), m = r.meta;
  el.innerHTML = `<h2>집계결과 <small>상품별 합계</small></h2>
  <div class="note"><b>${esc(m.job || "(작업명 없음)")}</b> · ${esc(m.date)} · 작업자 ${esc(m.worker || "-")}</div>
  <div class="stats"><div class="stat"><b>${r.kinds.toLocaleString()}</b><span>상품 종류</span></div><div class="stat"><b>${num(r.qty)}</b><span>총 수량</span></div>
  <div class="stat ${r.n_missing ? "warn" : ""}"><b>${r.n_missing}</b><span>자료 없음</span></div><div class="stat ${r.n_digit ? "bad" : ""}"><b>${r.n_digit}</b><span>자리수 확인</span></div><div class="stat"><b>${num(r.amount)}</b><span>입고금액 합계</span></div></div>
  <div class="row noprint" style="margin-bottom:10px"><button id="x1" class="pri">엑셀·CSV 저장 (필드 선택)</button><button id="x2">인쇄</button><button id="x4">🔍 보일 필드 선택</button><button id="x3">PC 업로드 →</button><label style="display:flex;align-items:center;gap:6px;margin-left:10px;color:var(--txt);font-size:14px"><input type="checkbox" id="bcShow" style="width:auto"> 바코드 그림 보기</label></div>
  <div class="tw tall"><table class="t rtab"><thead><tr><th>순번</th><th>바코드</th><th class="bcc">바코드 그림</th><th>상품명</th><th>규격</th>${r.vcols.map(c => `<th>${esc(c)}</th>`).join("")}<th class="n">수량 합계</th><th class="n">입고단가</th><th class="n">판매가</th><th class="n">입고금액</th><th>상태</th></tr></thead><tbody>` +
    r.rows.map(x => `<tr class="${x.status === "자리수" ? "badrow" : x.status === "자료 없음" ? "missrow" : ""}"><td class="rn" style="cursor:default">${x.no}</td><td>${esc(x.bc)}</td><td class="bcc" style="background:var(--card);padding:3px 8px">${BC.svg(x.bc, 44)}</td><td>${esc(x.name)}</td><td>${esc(x.spec)}</td>${x.x.map(v => `<td${typeof v === "number" ? ' class="n"' : ""}>${cellv(v)}</td>`).join("")}<td class="n">${num(x.qty)}</td><td class="n">${num(x.cost)}</td><td class="n">${num(x.price)}</td><td class="n">${num(x.amount)}</td><td class="${statusCls(x.status)}">${esc(x.status)}</td></tr>`).join("") + "</tbody></table></div>";
  $("#x1").onclick = () => { if (!r.rows.length) return info("집계할 스캔 내용이 없습니다."); exportDialog("result", "집계결과 저장 — 필드 고르기"); };
  $("#x4").onclick = run(async () => { if (await viewPick()) go(CUR); });
  $("#x2").onclick = () => window.print(); $("#x3").onclick = () => { location.hash = "upload"; };
  const bs = $("#bcShow"); let on = false; try { on = localStorage.getItem("bcShow") === "1"; } catch (e) {}
  const apply = () => { $$(".bcc").forEach(c => c.style.display = bs.checked ? "" : "none"); };
  bs.checked = on; apply();
  bs.onchange = () => { try { localStorage.setItem("bcShow", bs.checked ? "1" : "0"); } catch (e) {} apply(); };
};

PAGES.upload = async function (el) {
  const $ = (s, e = el) => e.querySelector(s);
  const ef = await api("export_fields");
  el.innerHTML = `<h2>PC 업로드 <small>스캔 결과를 PC 파일로 내려받기</small></h2>
  <div class="note">스캔 결과에서 <b>내보낼 필드를 골라</b> 엑셀·CSV로 <b>PC에 다운로드</b>합니다. (고른 필드는 기억됨)</div>
  <div class="cols2" style="grid-template-columns:minmax(260px,340px) 1fr;align-items:start">
    <div class="card"><h3 style="margin-top:0">내보낼 필드</h3><div id="fl"></div></div>
    <div><div class="row noprint" style="margin-bottom:10px"><button id="u1" class="pri">PC에 다운로드 (.xlsx)</button><button id="u2">PC에 다운로드 (.csv)</button><span id="un" style="color:var(--mut)"></span></div>
    <div class="tw tall" id="pv"></div></div></div>`;
  let get, t = null;
  const prev = async () => {
    const f = get(); if (!f.length) { $("#pv").innerHTML = '<div class="note err">필드를 하나 이상 고르세요.</div>'; return; }
    const p = await api("export_preview", { f });
    $("#un").textContent = `${p.n.toLocaleString()}줄` + (p.n > 200 ? " (미리보기는 200줄까지)" : "");
    $("#pv").innerHTML = `<table class="t"><thead><tr>${p.hdr.map(h => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${p.rows.map(r => `<tr>${r.map(v => `<td${typeof v === "number" ? ' class="n"' : ""}>${cellv(v)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  };
  get = fieldList($("#fl"), ef.fields, ef.default, { grp: true, onchange: () => { clearTimeout(t); t = setTimeout(run(prev), 150); } });
  const dl = fmt => run(async () => { const f = get(); if (!f.length) return info("내보낼 필드를 하나 이상 고르세요."); const p = await api("export_preview", { f }); if (!p.n) return info("내보낼 내용이 없습니다. 먼저 스캔해 주세요."); await api("export_set", { cols: f }); download(`/download/pcdown?fmt=${fmt}&f=${encodeURIComponent(f.join("|"))}`); });
  $("#u1").onclick = dl("xlsx"); $("#u2").onclick = dl("csv");
  await prev();
};


// ------------------------------------------------------------------ 업체파일 변환 (바코드·상품명·단가·수량 뽑기 -> PC 업로드 파일)
PAGES.vendor = async function (el) {
  const $ = (s, e = el) => e.querySelector(s);
  el.innerHTML = `<h2>업체파일 변환</h2><div class="note">업체 파일에서 <b>바코드·상품명·단가·수량</b>을 뽑아 PC 업로드 파일로 바꿉니다. (열은 자동 인식, 틀리면 아래에서 직접 선택)</div>
  <div id="vdz" class="dz"><div style="font-size:16px">📂 업체 엑셀·CSV 파일을 여기로 끌어다 놓거나 클릭해서 고르세요</div><small>.xls · .xlsx · .csv 파일</small></div><div id="vbody"></div>`;
  let ST = { sheet: null, hrow: null, cols: null, merge: true, excl: [] }, LAST = null;
  const OK = /\.(xls|xlsx|csv|txt|tsv)$/i;
  const send = async file => {
    if (!file) return;
    if (!OK.test(file.name)) { toast("엑셀(.xls .xlsx) 또는 CSV 파일만 올릴 수 있습니다.", true); return; }
    await uploadFile(file, "vendor");
    VENDOR_LOADED = true;
    ST = { sheet: null, hrow: null, cols: null, merge: ST.merge, excl: [] };
    await load();
  };
  window.vendorDrop = f => run(() => send(f))();
  const dz = $("#vdz");
  dz.onclick = run(async () => send(await pickFile(".xls,.xlsx,.csv,.txt,.tsv")));
  dz.addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("over"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("over"));
  dz.addEventListener("drop", () => dz.classList.remove("over"));
  const query = fmt => { const r = LAST, p = new URLSearchParams({ fmt, sheet: r.sheet, hrow: r.hrow, merge: ST.merge ? 1 : 0, excl: ST.excl.join(",") }); ["bc", "name", "cost", "qty"].forEach(k => p.set(k, r.cols[k] >= 0 ? r.cols[k] : "")); return "/download/vendor?" + p.toString(); };
  async function load() {
    const done = busy("읽는 중…");
    let r; try { r = await api("vendor_map", { sheet: ST.sheet, hrow: ST.hrow, cols: ST.cols, merge: ST.merge, excl: ST.excl }); } finally { done(); }
    LAST = r; ST.sheet = r.sheet; ST.hrow = r.hrow; ST.cols = r.cols;
    draw(r);
  }
  function draw(r) {
    const sel = (k, label, must) => `<div><label>${label}${must ? " *" : ""}${r.cols[k] >= 0 && r.cols[k] === r.auto[k] ? ' <small style="color:#2e7d32">자동 인식</small>' : ""}</label><select data-k="${k}" class="vc"><option value="-1">${must ? "(고르세요)" : "(사용 안 함)"}</option>${r.headers.map((h, i) => `<option value="${i}" ${r.cols[k] === i ? "selected" : ""}>${esc(h)}</option>`).join("")}</select></div>`;
    const warnRows = r.items.filter(i => i.warn.length).length;
    $("#vbody").innerHTML = `<div class="card"><div class="row"><div><b>${esc(r.name)}</b> <small style="color:var(--mut)">(${num(r.n_rows)}줄)</small></div><div style="margin-left:auto"><button id="vnew" class="danger">새 작업</button></div>
      ${r.sheets.length > 1 ? `<div><label>시트</label><select id="vsh">${r.sheets.map(s => `<option ${s === r.sheet ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></div>` : ""}</div>
      <div class="row" style="margin-top:8px;align-items:flex-end"><div><label>제목(헤더) 줄 번호 <small style="color:var(--mut)">0 = 제목 없음 · 자동 ${r.auto_hrow}</small></label><input id="vh" type="number" min="0" value="${r.hrow}" style="width:90px"></div>
      ${sel("bc", "바코드 열", 1)}${sel("name", "상품명 열")}${sel("cost", "단가 열")}${sel("qty", "수량 열", 1)}</div>
      <label class="xck" style="display:flex;gap:6px;align-items:center;margin-top:8px"><input id="vm" type="checkbox" style="width:auto" ${ST.merge ? "checked" : ""}> 같은 바코드는 한 줄로 합치고 수량을 더함</label>
      <details style="margin-top:8px"><summary style="cursor:pointer;color:#3a5aa8">파일 위쪽 내용 보기 (제목 줄 번호 찾기)</summary><div class="tw" style="max-height:220px"><table class="t"><tbody>${r.head_rows.map(h => `<tr><td class="rn">${h[0]}</td>${h.slice(1).map(c => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div></details></div>
    ${r.problem ? `<div class="note err">${esc(r.problem)}</div>` : ""}
    <div class="card"><div style="font-size:15px">읽은 줄 <b>${num(r.n_lines)}</b>${r.n_dup ? ` → 같은 바코드 ${num(r.n_dup)}줄 합침` : ""} → 변환 <b style="color:var(--navy);font-size:18px">${num(r.n_items)}</b>건 · 수량 합계 <b>${num(r.sum_qty)}</b>${r.n_skipped ? ` · <span style="color:#c76a00">제외 ${num(r.n_skipped)}줄</span>` : ""}${r.n_warn ? ` · <span style="color:#c62828">확인 필요 ${num(r.n_warn)}건</span>` : ""}</div>
      <div class="row noprint" style="margin-top:10px"><button id="d1" class="pri" ${r.n_items ? "" : "disabled"}>PC 업로드 파일 (바코드·수량)</button><button id="d2" ${r.n_items ? "" : "disabled"}>매입가 포함 (바코드·수량·매입가)</button><button id="d3" ${r.n_items ? "" : "disabled"}>추출 결과 (바코드·상품명·단가·수량)</button></div></div>
    ${r.n_items || r.n_deleted ? `<div class="row noprint" style="margin:8px 0;align-items:center"><button id="vdel" class="danger" disabled>선택한 줄 삭제</button><span id="vsel" style="color:var(--mut)"></span>${r.n_deleted ? `<span style="color:#c62828">삭제한 줄 ${num(r.n_deleted)}건</span> <button id="vundo">모두 되돌리기</button>` : ""}</div>` : ""}
    ${r.n_items ? `<div class="tw tall"><table class="t"><thead><tr><th style="width:28px"><input type="checkbox" id="vall" style="width:auto" title="전체 선택"></th><th>줄</th><th>바코드</th><th>상품명</th><th class="n">단가</th><th class="n">수량</th><th>확인</th><th></th></tr></thead><tbody>${r.items.map(i => `<tr class="${i.warn.length ? "missrow" : ""}"><td><input type="checkbox" class="vck" data-rn="${i.rn}" style="width:auto"></td><td class="rn">${i.rn}${i.lines > 1 ? ` <small>+${i.lines - 1}</small>` : ""}</td><td>${esc(i.bc)}</td><td>${esc(i.name)}</td><td class="n">${num(i.cost)}</td><td class="n">${num(i.qty)}</td><td style="color:#c62828">${esc(i.warn.join(" / "))}</td><td style="text-align:center"><a data-x="${i.rn}" style="cursor:pointer;color:#c62828" title="이 줄 삭제">✕</a></td></tr>`).join("")}</tbody></table></div>${r.n_items > r.items.length ? `<div class="note">미리보기는 앞의 ${r.items.length}건만 보여줍니다. 내려받는 파일에는 ${num(r.n_items)}건이 모두 들어 있습니다.</div>` : ""}` : ""}
    ${r.n_skipped ? `<details style="margin-top:8px"><summary style="cursor:pointer;color:#c76a00">제외된 줄 보기 (${num(r.n_skipped)}줄)</summary><div class="tw" style="max-height:220px"><table class="t"><thead><tr><th>줄</th><th>바코드</th><th>상품명</th><th>제외 이유</th></tr></thead><tbody>${r.skipped.map(s => `<tr><td class="rn">${s.rn}</td><td>${esc(s.bc)}</td><td>${esc(s.name)}</td><td>${esc(s.why)}</td></tr>`).join("")}</tbody></table></div></details>` : ""}`;
    const body = $("#vbody");
    const sh = body.querySelector("#vsh"); if (sh) sh.onchange = run(async () => { ST.sheet = sh.value; ST.hrow = null; ST.cols = null; ST.excl = []; await load(); });
    body.querySelector("#vh").onchange = run(async () => { ST.hrow = Math.max(0, Number(body.querySelector("#vh").value) || 0); ST.excl = []; await load(); });
    body.querySelectorAll(".vc").forEach(s => s.onchange = run(async () => { ST.cols = Object.assign({}, ST.cols, { [s.dataset.k]: Number(s.value) }); ST.excl = []; await load(); }));
    body.querySelector("#vm").onchange = run(async () => { ST.merge = body.querySelector("#vm").checked; ST.excl = []; await load(); });
    const delRows = rns => { ST.excl = Array.from(new Set(ST.excl.concat(rns))); return load(); };
    const cks = () => Array.from(body.querySelectorAll(".vck"));
    const upd = () => { const n = cks().filter(c => c.checked).length, b = body.querySelector("#vdel"); if (b) { b.disabled = !n; } const sp = body.querySelector("#vsel"); if (sp) sp.textContent = n ? n + "줄 선택됨" : "삭제할 줄을 체크하거나 오른쪽 ✕를 누르세요"; };
    cks().forEach(c => c.onchange = upd); upd();
    const all = body.querySelector("#vall"); if (all) all.onchange = () => { cks().forEach(c => c.checked = all.checked); upd(); };
    body.querySelectorAll("[data-x]").forEach(x => x.onclick = run(async () => { await delRows([Number(x.dataset.x)]); }));
    const vdel = body.querySelector("#vdel"); if (vdel) vdel.onclick = run(async () => { const rs = cks().filter(c => c.checked).map(c => Number(c.dataset.rn)); if (!rs.length) return; if (!await ask(rs.length + "줄을 삭제할까요? (변환 파일에서 빠집니다. 원본 파일은 그대로입니다)", "삭제", true)) return; await delRows(rs); });
    const vundo = body.querySelector("#vundo"); if (vundo) vundo.onclick = run(async () => { ST.excl = []; await load(); });
    body.querySelector("#vnew").onclick = run(async () => { if (!await ask("불러온 업체 파일과 삭제한 내용을 모두 지우고 새로 시작할까요?", "새 작업", true)) return; await api("vendor_reset", {}); VENDOR_LOADED = false; LAST = null; ST = { sheet: null, hrow: null, cols: null, merge: true, excl: [] }; body.innerHTML = ""; });
    [["d1", "sym"], ["d2", "cost"], ["d3", "full"]].forEach(([id, f]) => { const b = body.querySelector("#" + id); if (b) b.onclick = () => download(query(f)); });
  }
  if (VENDOR_LOADED) { try { await load(); } catch (e) { } }
};
let VENDOR_LOADED = false;

let PRICE_LIST = [];
PAGES.price = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));
  const S = await getSettings(); const kind = S.db_cols.includes(S.price_kind) ? S.price_kind : (S.map_price || "판매가");
  el.innerHTML = `<h2>가격조회 <small style="color:var(--mut);font-weight:400">표시 가격: <b style="color:var(--navy)">${esc(kind)}</b> ${ME.role === "admin" ? "(설정에서 바꿈)" : ""}</small></h2>
  <div class="scanbox"><input id="bc" class="bc" placeholder="바코드를 스캔하세요" autocomplete="off"><button id="go" class="pri">조회</button><button id="clr" class="danger">목록 지우기</button></div>
  <div id="out" class="card" style="min-height:150px"><span style="color:var(--mut)">바코드를 스캔하면 상품명과 가격이 크게 표시되고, 아래 목록에 쌓입니다.</span></div>
  <div class="tw" style="max-height:calc(100vh - 480px);min-height:140px"><table class="t"><thead><tr><th>번호</th><th>바코드</th><th>상품명</th><th class="n">${esc(kind)}</th><th></th></tr></thead><tbody id="pl"></tbody></table></div>
  <div id="ptot" class="card" style="margin-top:10px;display:flex;gap:30px;align-items:baseline;flex-wrap:wrap;font-size:20px;position:sticky;bottom:0"></div>`;
  const draw = () => {
    const L = PRICE_LIST; let sum = 0, n = 0, miss = 0;
    L.forEach(x => { if (x.found) { n++; sum += Number(x.price) || 0; } else miss++; });
    $("#pl").innerHTML = L.slice().reverse().map((x, ri) => { const i = L.length - 1 - ri; return `<tr class="${x.found ? "" : "missrow"}"><td class="rn" style="cursor:default">${i + 1}</td><td>${esc(x.bc)}</td><td>${x.found ? esc(x.name) : '<span class="st-자료">자료 없음</span>'}</td><td class="n">${x.found ? (x.price === null || x.price === "" ? '<span style="color:#c76a00">가격 없음</span>' : num(x.price)) : ""}</td><td style="text-align:center"><a data-d="${i}" style="cursor:pointer;color:#c62828">✕</a></td></tr>`; }).join("") || '<tr><td colspan="5" style="color:var(--mut);text-align:center;padding:18px">조회한 상품이 없습니다.</td></tr>';
    $("#ptot").innerHTML = `<span>제품수 <b style="font-size:26px;color:var(--navy)">${n.toLocaleString()}</b> 개</span><span>가격 합계 <b style="font-size:26px;color:var(--navy)">${num(sum)}</b> 원</span>${miss ? `<span style="font-size:15px;color:#c76a00">자료 없음 ${miss}건 (합계에서 제외)</span>` : ""}`;
    $$("#pl [data-d]").forEach(a => a.onclick = () => { PRICE_LIST.splice(+a.dataset.d, 1); draw(); $("#bc").focus(); });
  };
  const q = run(async () => {
    const bc = $("#bc").value.trim(); if (!bc) return; $("#bc").value = "";
    const r = await api("price_lookup", { bc, kind });
    if (r.digit_bad) beep(3);
    PRICE_LIST.push({ bc, found: r.found, name: r.name, price: r.price });
    $("#out").innerHTML = r.found ? `<div class="bigname">${esc(r.name)}</div><div style="color:var(--mut)">${esc(bc)} · ${esc(r.src)}${r.dups > 1 ? ` · <b style="color:#c76a00">같은 바코드 ${r.dups}건 중 ${r.dup_val ? "‘" + esc(r.dup_val) + "’ " : ""}기준</b>` : ""}</div>${(r.extra || []).length ? `<div style="margin:6px 0;color:var(--txt)">${r.extra.map(e => `<span style="margin-right:16px"><small style="color:var(--mut)">${esc(e.t)}</small> <b>${cellv(e.v)}</b></span>`).join("")}</div>` : ""}<div class="bigprice">${r.price === null || r.price === "" ? '<span style="font-size:32px;color:#c76a00">' + esc(r.kind) + " 없음</span>" : num(r.price) + "<small style='font-size:28px'> 원</small>"}</div>`
      : `<div class="bigname" style="color:#c76a00">자료에 없는 바코드입니다</div><div>${esc(bc)}${r.digit_bad ? ` · <b style="color:#c62828">자리수 ${bc.length} (기준 ${INFO.digits})</b>` : ""}</div>`;
    draw(); $("#bc").focus();
  });
  $("#clr").onclick = run(async () => { if (PRICE_LIST.length && !await ask("조회한 목록을 모두 지울까요?", "지우기", true)) return; PRICE_LIST = []; $("#out").innerHTML = ""; draw(); $("#bc").focus(); });
  $("#bc").onkeydown = e => { if (e.key === "Enter") q(); }; $("#go").onclick = q; draw(); $("#bc").focus();
};

PAGES.edit = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));
  const MF = [["name", "상품명"], ["spec", "규격"], ["cost", "입고단가"], ["price", "판매가"], ["cons", "소비자가"]].concat([1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(i => ["p" + i, "판매가" + i]));
  const admin = ME.role === "admin";
  el.innerHTML = `<h2>상품 조회수정 <small>바코드로 DB 와 DB_백업을 함께 조회하고, 각각 고치거나 새로 등록</small></h2>
  <div class="scanbox"><input id="bc" class="bc" placeholder="바코드를 스캔하세요" autocomplete="off"><button id="go" class="pri">불러오기</button></div><div id="out"></div>`;
  const load = run(async () => {
    const bc = $("#bc").value.trim(); if (!bc) return;
    const r = await api("edit_lookup", { bc }); if (r.digit_bad) beep(3);
    let cur = r.items[0] || null;
    const mr = r.mraw, R = r.roles;
    const dbVal = i => { const v = cur && i >= 0 ? cur.v[i] : null; return v == null ? "" : v; };
    // DB 한 줄 -> DB_백업 항목 (DB 에만 있을 때 백업 칸을 미리 채움)
    const fromDb = k => {
      if (!cur) return "";
      const map = { name: R.name, spec: R.spec, cost: R.cost, price: R.price };
      if (k in map) return dbVal(map[k]);
      const nm = k === "cons" ? "소비자가" : "판매가" + k.slice(1); const j = r.cols.findIndex(c => c.replace(/\s+/g, "") === nm); return j >= 0 ? dbVal(j) : "";
    };
    const draw = () => {
      const it = cur ? cur.v : (r.master ? r.master.v.map(x => x ?? "") : r.cols.map(() => ""));
      let h = "";
      if (!r.cols.length) h += `<div class="card"><div class="note err">DB 에 필드가 없습니다. 먼저 [DB] 메뉴에서 DB 파일을 불러오세요. (DB_백업은 아래에서 고칠 수 있습니다)</div></div>`;
      else h += `<div class="card"><h3 style="margin-top:0">🗃 DB <small>${cur ? "DB에 있는 상품 — 고친 뒤 [저장]" : (r.master ? "DB에는 없습니다. DB_백업 값이 채워져 있으니 [DB에 등록]하면 DB에 추가됩니다." : "DB에 없는 바코드입니다. 저장하면 새 줄로 등록됩니다.")}</small></h3>
        ${r.items.length > 1 ? `<div style="margin-bottom:8px"><label>고칠 줄 (같은 바코드 ${r.items.length}줄)</label><select id="rs">${r.items.map((x, i) => `<option value="${i}" ${x === cur ? "selected" : ""}>${i + 1}번째 줄 (${esc(x.v.filter((_, j) => j !== r.bc_idx).slice(0, 3).join(" / "))})</option>`).join("")}</select></div>` : ""}
        <div class="cols2"><div><label>바코드 (수정 불가)</label><input value="${esc(bc)}" disabled></div>${r.cols.map((c, i) => i === r.bc_idx ? "" : `<div><label>${esc(c)}</label><input data-k="${esc(c)}" value="${esc(it[i] ?? "")}"></div>`).join("")}</div>
        <div class="row" style="margin-top:12px"><button id="sv" class="pri">${cur ? "DB 저장" : "DB에 등록"}</button>${cur ? '<button id="nw">DB에 새 줄로 따로 등록</button>' : ""}</div></div>`;
      h += `<div class="card"><h3 style="margin-top:0">💾 DB_백업 <small>${mr ? "DB_백업에 있는 상품" + (mr.last_updated ? " (갱신 " + esc(mr.last_updated) + ")" : "") : "DB_백업에 없는 바코드입니다. 등록하면 DB_백업에 추가됩니다."}${admin ? "" : " · 관리자만 고칠 수 있습니다"}</small></h3>
        <div class="cols2"><div><label>바코드 (수정 불가)</label><input value="${esc(bc)}" disabled></div>${MF.map(([k, t]) => `<div><label>${t}</label><input data-m="${k}" value="${esc(mr ? (mr[k] ?? "") : fromDb(k))}" ${admin ? "" : "disabled"}></div>`).join("")}</div>
        ${admin ? `<div class="row" style="margin-top:12px"><button id="msv" class="pri">${mr ? "DB_백업 저장" : "DB_백업에 등록"}</button>${cur && mr ? '<button id="m2d">DB 값으로 백업 채우기</button>' : ""}${r.master && cur ? '<button id="d2m">백업 값으로 DB 채우기</button>' : ""}</div>` : ""}</div>`;
      $("#out").innerHTML = h;
      if ($("#rs")) $("#rs").onchange = () => { cur = r.items[+$("#rs").value]; draw(); };
      const done = () => { $("#out").innerHTML = ""; $("#bc").value = ""; $("#bc").focus(); };
      const save = id => run(async () => { const v = {}; $$("#out [data-k]").forEach(i => v[i.dataset.k] = i.value.trim()); const s2 = await api("edit_save", { bc, id, values: v }); toast(s2.created ? "DB에 새 줄로 등록했습니다." : "DB에 저장했습니다."); done(); });
      if ($("#sv")) $("#sv").onclick = save(cur ? cur.id : null); if ($("#nw")) $("#nw").onclick = save(null);
      if ($("#msv")) $("#msv").onclick = run(async () => { const v = {}; $$("#out [data-m]").forEach(i => v[i.dataset.m] = i.value.trim()); const s2 = await api("master_edit_save", { bc, values: v }); toast(s2.created ? "DB_백업에 새로 등록했습니다." : "DB_백업에 저장했습니다."); done(); });
      if ($("#m2d")) $("#m2d").onclick = () => { $$("#out [data-m]").forEach(i => { const v = fromDb(i.dataset.m); if (v !== "") i.value = v; }); toast("DB 값을 채웠습니다. [DB_백업 저장]을 누르세요."); };
      if ($("#d2m")) $("#d2m").onclick = () => { r.cols.forEach((c, i) => { const inp = $$("#out [data-k]").find(x => x.dataset.k === c); const v = r.master.v[i]; if (inp && v != null && v !== "") inp.value = v; }); toast("백업 값을 채웠습니다. [DB 저장]을 누르세요."); };
      const f = $("#out [data-k]") || $("#out [data-m]"); if (f) f.focus();
    };
    draw();
  });
  $("#bc").onkeydown = e => { if (e.key === "Enter") load(); }; $("#go").onclick = load; $("#bc").focus();
};

PAGES.works = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));

  const W = (await api("workers")).workers;
  el.innerHTML = `<h2>보관조회 · 작업목록 <small>작업명·메모·#해시태그로 찾기</small></h2><div class="row noprint"><div><label>작업자</label><select id="wf"><option value="">(전체)</option>${W.map(w => `<option>${esc(w)}</option>`).join("")}</select></div>
  <div><label>검색 (작업명·메모·#태그)</label><input id="wq" style="width:240px" placeholder="예: #입고체크"></div><div><label>&nbsp;</label><button id="wg" class="pri">찾기</button></div></div><div id="tg" class="noprint" style="margin-top:8px"></div>
  <div class="tw" style="max-height:300px;margin-top:10px"><div id="wl"></div></div><h3 id="vt">작업을 고르면 내용이 아래에 나옵니다</h3><div class="tw"><div id="wv"></div></div>`;
  async function list() {
    const r = await api("work_list", { worker: $("#wf").value, kw: $("#wq").value });
    $("#tg").innerHTML = r.tags.length ? "자주 쓴 태그: " + r.tags.map(t => `<button class="tg" data-t="${esc(t.tag)}" style="padding:2px 10px;margin:2px;border-radius:12px">${esc(t.tag)} <small>${t.n}</small></button>`).join("") : "";
    $$("#tg .tg").forEach(b => b.onclick = () => { $("#wq").value = b.dataset.t; list(); });
    $("#wl").innerHTML = `<table class="t"><thead><tr><th>작업 (일자 | 작업명)</th><th class="n">상품 종류</th><th class="n">총 수량</th><th class="n">입고금액</th><th>메모 · 태그</th><th>작업자</th><th>저장시각</th><th></th></tr></thead><tbody>` +
      r.rows.map(w => `<tr><td>${esc(w.wkey)}</td><td class="n">${num(w.kinds)}</td><td class="n">${num(w.total_qty)}</td><td class="n">${num(w.total_amt)}</td><td>${esc(w.memo || "")}</td><td>${esc(w.worker)}</td><td>${esc(w.saved_at)}</td>
      <td><button data-v="${esc(w.wkey)}">보기</button> <button data-m="${esc(w.wkey)}" data-mm="${esc(w.memo || "")}">메모</button> <button data-l="${esc(w.wkey)}">스캔입력으로 불러오기</button> <button class="danger" data-d="${esc(w.wkey)}">삭제</button></td></tr>`).join("") + "</tbody></table>" + (r.rows.length ? "" : '<div class="note" style="margin:10px">저장된 작업이 없습니다.</div>');
    $$("#wl [data-v]").forEach(b => b.onclick = run(async () => {
      const v = await api("work_view", { key: b.dataset.v }); $("#vt").textContent = `${v.work.wkey} · ${v.work.worker || "-"} · ${v.rows.length}줄`;
      $("#wv").innerHTML = `<table class="t"><thead><tr><th>번호</th><th>바코드</th><th>상품명</th><th>규격</th><th class="n">수량</th><th class="n">입고단가</th><th class="n">판매가</th><th class="n">입고금액</th></tr></thead><tbody>` +
        v.rows.map((x, i) => `<tr><td class="rn" style="cursor:default">${i + 1}</td><td>${esc(x.bc)}</td><td>${esc(x.name)}</td><td>${esc(x.spec)}</td><td class="n">${num(x.qty)}</td><td class="n">${num(x.cost)}</td><td class="n">${num(x.price)}</td><td class="n">${num(x.amount)}</td></tr>`).join("") + "</tbody></table>";
    }));
    $$("#wl [data-m]").forEach(b => b.onclick = run(async () => {
      const v = await dialog({ title: "메모 · 해시태그 수정", html: `<div class="note">${esc(b.dataset.m)}\n무슨 작업이었는지 적고, #입고체크 처럼 # 를 붙이면 태그로 모아서 찾을 수 있습니다.</div><input id="mmx" style="width:100%" maxlength="200" value="${esc(b.dataset.mm)}">`, mount: bd => { bd.querySelector("#mmx").focus(); }, buttons: [{ t: "취소", v: null }, { t: "저장", v: bd => bd.querySelector("#mmx").value, cls: "pri" }] });
      if (v === null) return; await api("work_memo_set", { key: b.dataset.m, memo: v }); toast("메모를 저장했습니다."); list();
    }));
    $$("#wl [data-l]").forEach(b => b.onclick = run(async () => {
      let d = { key: b.dataset.l }; let r = await api("work_load", d);
      if (r.need) { if (!await ask(r.message, "불러오기")) return; r = await api("work_load", { key: d.key, replace: true }); }
      toast(`스캔입력으로 ${r.n}줄을 불러왔습니다.`); location.hash = "scan";
    }));
    $$("#wl [data-d]").forEach(b => b.onclick = run(async () => {
      if (!await ask(`'${b.dataset.d}' 작업을 삭제합니다.\n보관함 수량에서도 이 작업의 수량이 빠집니다. 계속할까요?`, "삭제", true)) return;
      await api("work_delete", { key: b.dataset.d }); toast("삭제했습니다."); list(); $("#wv").innerHTML = "";
    }));
  }
  $("#wf").onchange = run(list); $("#wg").onclick = run(list); $("#wq").onkeydown = e => { if (e.key === "Enter") list(); }; await list();
  let pk = null; try { pk = sessionStorage.getItem("openWork"); sessionStorage.removeItem("openWork"); } catch (e) {}
  if (pk) { const b = $$("#wl [data-v]").find(x => x.dataset.v === pk); if (b) { b.click(); const tr = b.closest("tr"); if (tr) { tr.style.outline = "2px solid #2f6fed"; tr.scrollIntoView({ block: "center" }); } } else toast("작업 목록에서 해당 작업을 찾지 못했습니다.", true); }
};

// ------------------------------------------------------------------ 작업 달력 (날짜별 저장된 작업, 작업자별/전체)
PAGES.cal = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));
  const W = (await api("workers")).workers;
  const pad = n => String(n).padStart(2, "0");
  let ym = new Date(); let Y = ym.getFullYear(), M = ym.getMonth() + 1, DATA = [];
  const hue = w => { let h = 0; for (const ch of String(w || "")) h = (h * 31 + ch.charCodeAt(0)) % 360; return h; };
  el.innerHTML = `<h2>작업 달력 <small>날짜별로 저장된 작업 · 마우스를 올리면 내용, 누르면 보관조회</small></h2>
  <div class="row noprint" style="align-items:flex-end"><button id="cp">◀</button><input id="cm" type="month" style="width:150px"><button id="cn">▶</button><button id="ct">이번 달</button>
  <div style="margin-left:12px"><label>작업자</label><select id="cw"><option value="">(전체)</option>${W.map(w => `<option>${esc(w)}</option>`).join("")}</select></div><span id="cs" style="color:var(--mut);margin-left:10px"></span></div>
  <div id="cg" style="margin-top:10px"></div><div id="cl" class="noprint" style="margin-top:8px;display:flex;flex-wrap:wrap;gap:6px"></div>
  <div id="ctip" class="noprint" style="position:fixed;z-index:80;display:none;max-width:340px;background:#222;color:#fff;padding:8px 10px;border-radius:8px;font-size:13px;line-height:1.5;box-shadow:0 4px 16px rgba(0,0,0,.4);pointer-events:none;white-space:pre-line"></div>`;
  const tip = $("#ctip");
  const tipText = w => `${w.job || "(작업명 없음)"}\n${w.date} · 작업자 ${w.worker || "-"}\n상품 ${num(w.kinds)}종 · 수량 ${num(w.total_qty)}${w.total_amt ? " · 금액 " + num(w.total_amt) : ""}${w.memo ? "\n메모: " + w.memo : ""}\n(눌러서 보관조회에서 보기)`;
  const showTip = (e, t) => { tip.textContent = t; tip.style.display = "block"; const x = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8), y = Math.min(e.clientY + 14, innerHeight - tip.offsetHeight - 8); tip.style.left = Math.max(4, x) + "px"; tip.style.top = Math.max(4, y) + "px"; };
  CLEAN = () => { const t = document.getElementById("ctip"); if (t) t.style.display = "none"; };
  const open = k => { try { sessionStorage.setItem("openWork", k); } catch (e) {} location.hash = "works"; };
  async function load() {
    $("#cm").value = `${Y}-${pad(M)}`;
    const r = await api("work_cal", { month: `${Y}-${pad(M)}`, worker: $("#cw").value });
    DATA = r.rows; const by = {}; DATA.forEach(w => (by[w.date] = by[w.date] || []).push(w));
    const first = new Date(Y, M - 1, 1).getDay(), days = new Date(Y, M, 0).getDate(), today = new Date(), ts = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;
    const dn = ["일", "월", "화", "수", "목", "금", "토"];
    let h = `<div class="calg">` + dn.map((d, i) => `<div class="calh" style="${i === 0 ? "color:#d32f2f" : i === 6 ? "color:#1565c0" : ""}">${d}</div>`).join("");
    for (let i = 0; i < first; i++) h += `<div class="calc off"></div>`;
    for (let d = 1; d <= days; d++) {
      const ds = `${Y}-${pad(M)}-${pad(d)}`, L = by[ds] || [], dow = (first + d - 1) % 7;
      h += `<div class="calc${ds === ts ? " today" : ""}"><div class="cald" style="${dow === 0 ? "color:#d32f2f" : dow === 6 ? "color:#1565c0" : ""}">${d}${L.length ? ` <small data-day="${ds}" style="cursor:pointer;color:var(--mut)">${L.length}건</small>` : ""}</div>` +
        L.slice(0, 3).map(w => `<div class="calw" data-k="${esc(w.wkey)}" style="--h:${hue(w.worker)}">${esc(w.job || "(작업명 없음)")}${$("#cw").value ? "" : ` <small>${esc((w.worker || "").split(" (")[0])}</small>`}</div>`).join("") +
        (L.length > 3 ? `<div class="calm" data-day="${ds}">+${L.length - 3}건 더 보기</div>` : "") + `</div>`;
    }
    $("#cg").innerHTML = h + "</div>";
    $("#cs").textContent = `${Y}년 ${M}월 · 작업 ${DATA.length}건`;
    const ws = [...new Set(DATA.map(w => w.worker || ""))];
    $("#cl").innerHTML = ws.map(w => `<span class="calw" style="--h:${hue(w)};padding:2px 10px">${esc((w || "(작업자 없음)").split(" (")[0])}</span>`).join("");
    const byk = Object.fromEntries(DATA.map(w => [w.wkey, w]));
    $$("#cg .calw").forEach(c => {
      const w = byk[c.dataset.k]; c.onmousemove = e => showTip(e, tipText(w)); c.onmouseleave = () => { tip.style.display = "none"; };
      c.onclick = () => { tip.style.display = "none"; open(w.wkey); };
    });
    $$("#cg [data-day]").forEach(c => c.onclick = run(async () => {
      tip.style.display = "none"; const ds = c.dataset.day, L = by[ds] || [];
      const k = await dialog({ title: `${ds} 작업 ${L.length}건`, wide: true, buttons: [{ t: "닫기", v: null }], html: `<table class="t"><thead><tr><th>작업명</th><th>작업자</th><th class="n">상품</th><th class="n">수량</th><th>메모</th><th></th></tr></thead><tbody>` + L.map(w => `<tr><td>${esc(w.job)}</td><td>${esc((w.worker || "").split(" (")[0])}</td><td class="n">${num(w.kinds)}</td><td class="n">${num(w.total_qty)}</td><td>${esc(w.memo || "")}</td><td><button class="pri" data-k="${esc(w.wkey)}">보관조회에서 보기</button></td></tr>`).join("") + "</tbody></table>",
        mount: (b, close) => b.querySelectorAll("[data-k]").forEach(x => x.onclick = () => close(x.dataset.k)) });
      if (k) open(k);
    }));
  }
  const L2 = run(load);
  $("#cp").onclick = () => { M--; if (M < 1) { M = 12; Y--; } L2(); };
  $("#cn").onclick = () => { M++; if (M > 12) { M = 1; Y++; } L2(); };
  $("#ct").onclick = () => { const t = new Date(); Y = t.getFullYear(); M = t.getMonth() + 1; L2(); };
  $("#cm").onchange = () => { const v = $("#cm").value; if (/^\d{4}-\d{2}$/.test(v)) { Y = +v.slice(0, 4); M = +v.slice(5); L2(); } };
  $("#cw").onchange = L2; await load();
};

PAGES.trace = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));

  const W = (await api("workers")).workers;
  el.innerHTML = `<h2>작업검색 <small>작업기록에서 찾기 (최근 1000건)</small></h2><div class="card"><div class="row">
  <div><label>검색어 (바코드·상품명·작업명·메모/#태그)</label><input id="kw" style="width:240px"></div><div><label>시작일</label><input id="d1" type="date"></div><div><label>종료일</label><input id="d2" type="date"></div>
  <div><label>작업자</label><select id="wk"><option value="">(전체)</option>${W.map(w => `<option>${esc(w)}</option>`).join("")}</select></div><button id="go" class="pri">검색</button></div></div><div id="rs"></div>`;
  const go_ = run(async () => {
    const r = await api("search_log", { kw: $("#kw").value, d1: $("#d1").value, d2: $("#d2").value, worker: $("#wk").value });
    $("#rs").innerHTML = `<div class="note">검색 결과 ${r.count.toLocaleString()}건 · 수량 합계 ${num(r.qty)}${r.count > r.rows.length ? " (최근 1000건만 표시)" : ""}</div><div class="tw tall"><table class="t"><thead><tr><th>저장일자</th><th>작업명</th><th>메모·태그</th><th>바코드</th><th>상품명</th><th>규격</th><th class="n">수량</th><th class="n">입고단가</th><th class="n">판매가</th><th class="n">입고금액</th><th>작업자</th></tr></thead><tbody>` +
      r.rows.map(x => `<tr><td>${esc(x.date)}</td><td>${esc(x.job)}</td><td>${esc(x.memo || "")}</td><td>${esc(x.bc)}</td><td>${esc(x.name)}</td><td>${esc(x.spec)}</td><td class="n">${num(x.qty)}</td><td class="n">${num(x.cost)}</td><td class="n">${num(x.price)}</td><td class="n">${num(x.amount)}</td><td>${esc(x.worker)}</td></tr>`).join("") + "</tbody></table></div>";
  });
  $("#go").onclick = go_; $("#kw").onkeydown = e => { if (e.key === "Enter") go_(); }; $("#kw").focus();
};

PAGES.find = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));

  el.innerHTML = `<h2>보관함검색</h2><div class="card"><div class="row"><div><label>바코드나 상품명 일부</label><input id="kw" style="width:300px"></div><button id="go" class="pri">검색</button></div></div><div id="rs"></div>`;
  const go_ = run(async () => {
    const r = await api("search_store", { kw: $("#kw").value });
    $("#rs").innerHTML = `<div class="note">검색 결과 ${r.count.toLocaleString()}건 · 누적수량 합계 ${num(r.qty)}${r.count > r.rows.length ? " (처음 300건만 표시)" : ""}</div><div class="tw tall"><table class="t"><thead><tr><th>바코드</th><th>상품명</th><th>규격</th><th class="n">입고단가</th><th class="n">판매가</th><th class="n">누적수량</th><th class="n">최근수량</th><th>최근일자</th><th>최근작업</th><th class="n">입고횟수</th><th>최초일자</th></tr></thead><tbody>` +
      r.rows.map(x => `<tr><td>${esc(x.bc)}</td><td>${esc(x.name)}</td><td>${esc(x.spec)}</td><td class="n">${num(x.cost)}</td><td class="n">${num(x.price)}</td><td class="n">${num(x.total_qty)}</td><td class="n">${num(x.last_qty)}</td><td>${esc(x.last_date)}</td><td>${esc(x.last_job)}</td><td class="n">${num(x.cnt)}</td><td>${esc(x.first_date)}</td></tr>`).join("") + "</tbody></table></div>";
  });
  $("#go").onclick = go_; $("#kw").onkeydown = e => { if (e.key === "Enter") go_(); }; $("#kw").focus();
};

PAGES.db = async function (el) {
  const _S = await getSettings();
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));

  el.innerHTML = `<h2>DB <small>어떤 DB든 불러와 고치고, 필드를 추가해 내 DB로 만듭니다</small></h2>
  <div class="row noprint" style="margin-bottom:8px"><button id="b1" class="pri">📂 파일 열기</button><button id="b2">붙여넣기</button><button id="b3">DB_백업에 저장</button><button id="bF">➕ 필드 관리</button><button id="b4">PC에 다운로드</button>
  <button id="b5">줄 추가</button><button id="b6" class="danger">선택한 줄 삭제</button>${ME.role === "admin" ? '<button id="b7" class="danger">DB 비우기</button>' : ""}</div>
  <div class="note noprint">칸을 두 번 눌러 고치기 · 엑셀 복사 후 <b>Ctrl+V</b> 붙여넣기 · 맨 왼쪽 줄 번호로 줄 선택</div><div id="dzx" class="dz sm noprint"></div><div id="g"></div>`;
  dropzone($("#dzx"), "db");
  const g = new Grid($("#g"), "db", { numCols: [], searchHint: "DB에서 검색 (바코드·상품명 …)" }); await g.load();
  $("#b1").onclick = run(async () => importFlow(await pickFile(), "db"));
  $("#b2").onclick = run(async () => {
    const r = await dialog({
      title: "붙여넣기 불러오기", wide: true, html: `<div class="note">엑셀에서 <b>제목줄을 포함해서</b> 복사한 뒤 아래 칸에 붙여넣으세요. (Ctrl+V)</div><textarea id="pt" style="width:100%;height:240px" placeholder="바코드&#9;상품명&#9;규격&#9;입고단가 …"></textarea>
      <div class="row" style="margin-top:8px"><div><label>방식</label><select id="pm"><option value="add">기존 자료에 추가</option><option value="replace">모두 지우고 새로</option></select></div></div>`,
      buttons: [{ t: "취소", v: null }, { t: "불러오기", v: b => ({ text: $("#pt", b).value, mode: $("#pm", b).value }), cls: "pri" }]
    });
    if (!r) return; const done = busy("불러오는 중…"); let j; try { j = await api("db_paste", r); } finally { done(); }
    toast(`DB에 ${j.added.toLocaleString()}줄을 불러왔습니다.` + (j.new_cols.length ? "\n새로 추가된 열: " + j.new_cols.join(", ") : "")); g.load();
  });
  $("#b3").onclick = run(async () => { if (!await ask("DB의 상품(바코드·상품명·규격·입고단가·판매가·소비자가·판매가1~10)을 DB_백업에 저장합니다.\n같은 바코드는 갱신하고 새 바코드는 추가합니다.", "저장")) return; const done = busy("DB_백업에 저장하는 중…"); let r; try { r = await api("db_to_master"); } finally { done(); } toast(`DB_백업에 저장했습니다. (새 ${r.new.toLocaleString()} · 갱신 ${r.updated.toLocaleString()} · 전체 ${r.total.toLocaleString()})`); });
  $("#bF").onclick = run(async () => { await fieldManage(); go("db"); });
  $("#b4").onclick = run(dbExportDialog);
  $("#b5").onclick = run(async () => { await api("grid_add", { table: "db" }); g.page = Math.max(1, Math.ceil((g.data.total + 1) / g.size)); await g.load(); toast("맨 아래에 빈 줄을 추가했습니다. 바코드부터 입력하세요."); });
  $("#b6").onclick = run(async () => { const ids = g.selectedIds(); if (!ids.length) return info("줄 번호(맨 왼쪽)를 눌러 지울 줄을 먼저 선택하세요."); if (!await ask(`선택한 ${ids.length}줄을 삭제할까요?`, "삭제", true)) return; await api("grid_delete", { table: "db", ids }); g.load(); });
  if ($("#b7")) $("#b7").onclick = run(async () => { if (!await ask("DB의 모든 자료를 지웁니다. 계속할까요?", "모두 지우기", true)) return; await api("db_clear"); g.load(); toast("DB를 비웠습니다."); });
};

PAGES.master = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));

  el.innerHTML = `<h2>DB_백업 <small>누적 상품 자료 · 바코드 1개당 1줄</small></h2>
  <div class="row noprint" style="margin-bottom:8px"><button id="b1" class="pri">파일 불러오기</button><button id="b4">파일로 저장</button><button id="b5">줄 추가</button><button id="b6" class="danger">선택한 줄 삭제</button><button id="b8">바코드순 정렬</button>${ME.role === "admin" ? '<button id="b7" class="danger">DB_백업 비우기</button>' : ""}</div>
  <div class="note noprint">[DB_백업에 저장]·파일 불러오기로 쌓입니다. 최초저장일/최종갱신일은 자동입니다.</div><div id="dzx" class="dz sm noprint"></div><div id="g"></div>`;
  dropzone($("#dzx"), "master");
  const g = new Grid($("#g"), "master", { readonlyCols: [5, 6], numCols: [3, 4, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17], searchHint: "DB_백업에서 검색 (바코드·상품명)" }); await g.load();
  $("#b1").onclick = run(async () => importFlow(await pickFile(), "master"));
  $("#b4").onclick = () => download("/download/master");
  $("#b5").onclick = run(async () => { await api("grid_add", { table: "master" }); g.page = Math.max(1, Math.ceil((g.data.total + 1) / g.size)); await g.load(); toast("맨 아래에 빈 줄을 추가했습니다. 바코드 칸부터 고쳐 쓰세요."); });
  $("#b6").onclick = run(async () => { const ids = g.selectedIds(); if (!ids.length) return info("줄 번호(맨 왼쪽)를 눌러 지울 줄을 먼저 선택하세요."); if (!await ask(`선택한 ${ids.length}줄을 삭제할까요?`, "삭제", true)) return; await api("grid_delete", { table: "master", ids }); g.load(); });
  $("#b8").onclick = run(async () => { if (!await ask("바코드 순서로 다시 정렬합니다.", "정렬")) return; await api("master_sort", { key: "bc" }); g.load(); toast("정렬했습니다."); });
  if ($("#b7")) $("#b7").onclick = run(async () => { if (!await ask("DB_백업의 모든 자료를 지웁니다. 계속할까요?", "모두 지우기", true)) return; await api("master_clear"); g.load(); toast("DB_백업을 비웠습니다."); });
};

function simpleGrid(title, table, desc, opts) {
  return async function (el) {
    const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));
    const admin = ME.role === "admin";
    el.innerHTML = `<h2>${title} <small>${desc}</small></h2>${opts && opts.note ? `<div class="note noprint">${opts.note}</div>` : ""}<div id="g"></div>`;
    const g = new Grid($("#g"), table, Object.assign({ editable: admin && !(opts && opts.ro) }, opts || {})); await g.load();
  };
}
PAGES.store = simpleGrid("보관함", "store", "바코드별 누적 입고 내용 (관리자만 고칠 수 있음)", { numCols: [3, 4, 5, 6, 9], note: "스캔입력의 [보관함에 저장]으로 쌓입니다." });
PAGES.log = simpleGrid("작업기록", "log", "저장한 작업의 모든 줄 (관리자만 고칠 수 있음)", { numCols: [6, 7, 8, 9] });

PAGES.users = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));

  const r = await api("users");
  el.innerHTML = `<h2>직원 · 계정 <small>관리자만 사용</small></h2><div class="note">계정의 이름·소속·직위가 '작업자'로 쓰입니다. 새 계정은 첫 로그인 때 비밀번호를 새로 정합니다.</div>
  <div class="row noprint" style="margin-bottom:8px"><button id="nw" class="pri">＋ 계정 추가</button></div>
  <div class="tw"><table class="t"><thead><tr><th>아이디</th><th>이름</th><th>소속</th><th>직위</th><th>권한</th><th></th></tr></thead><tbody>${r.users.map(u => `<tr><td>${esc(u.username)}</td><td>${esc(u.name)}</td><td>${esc(u.team)}</td><td>${esc(u.pos)}</td><td>${u.role === "admin" ? '<span class="badge" style="background:#ffe9a8">관리자</span>' : "작업자"}</td><td><button data-e="${u.id}">수정</button> ${u.id === ME.id ? "" : `<button class="danger" data-d="${u.id}">삭제</button>`}</td></tr>`).join("")}</tbody></table></div>`;
  const form = async u => {
    u = u || { role: "user" };
    const d = await dialog({
      title: u.id ? "계정 수정" : "계정 추가", html: `<div class="cols2" style="grid-template-columns:1fr 1fr"><div><label>아이디 (영문·숫자)</label><input id="f1" value="${esc(u.username || "")}"></div><div><label>이름</label><input id="f2" value="${esc(u.name || "")}"></div>
      <div><label>소속</label><input id="f3" value="${esc(u.team || "")}"></div><div><label>직위</label><input id="f4" value="${esc(u.pos || "")}"></div>
      <div><label>권한</label><select id="f5"><option value="user" ${u.role !== "admin" ? "selected" : ""}>작업자</option><option value="admin" ${u.role === "admin" ? "selected" : ""}>관리자</option></select></div>
      <div><label>${u.id ? "새 비밀번호 (바꿀 때만)" : "비밀번호 (4자 이상)"}</label><input id="f6" type="password"></div></div>`,
      buttons: [{ t: "취소", v: null }, { t: "저장", v: b => ({ id: u.id, username: $("#f1", b).value, name: $("#f2", b).value, team: $("#f3", b).value, pos: $("#f4", b).value, role: $("#f5", b).value, password: $("#f6", b).value }), cls: "pri" }]
    });
    if (!d) return; await api("user_save", d); toast("저장했습니다."); go("users");
  };
  $("#nw").onclick = run(() => form());
  $$("[data-e]").forEach(b => b.onclick = run(() => form(r.users.find(u => u.id === +b.dataset.e))));
  $$("[data-d]").forEach(b => b.onclick = run(async () => { if (!await ask("이 계정을 삭제할까요?", "삭제", true)) return; await api("user_delete", { id: +b.dataset.d }); go("users"); }));
};

PAGES.settings = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));

  const S = await getSettings(), cols = S.db_cols;
  const sel = (id, v) => `<select id="${id}">${(cols.includes(v) || !v ? cols : [v].concat(cols)).map(c => `<option ${c === v ? "selected" : ""}>${esc(c)}</option>`).join("")}</select>`;
  el.innerHTML = `<h2>설정 <small>관리자만 사용</small></h2>
  <div class="card"><h3 style="margin-top:0">프로그램 <small>이름·자리수·조회·스킨·메뉴</small></h3><div class="cols2"><div><label>프로그램 이름</label><input id="s_title" value="${esc(S.app_title)}"></div>
  <div><label>기준 자리수 (0 = 검사 안 함)</label><input id="s_digits" value="${esc(S.digits)}"></div><div><label>기본 수량</label><input id="s_defqty" value="${esc(S.defqty)}"></div>
  <div><label>자리수 오류 소리 알림</label><select id="s_sound"><option value="1" ${S.sound === "1" ? "selected" : ""}>사용</option><option value="0" ${S.sound !== "1" ? "selected" : ""}>안 함</option></select></div>
  <div><label>보관함 수량 반영 방식</label><select id="s_store"><option ${S.store_mode === "누적" ? "selected" : ""}>누적</option><option ${S.store_mode === "덮어쓰기" ? "selected" : ""}>덮어쓰기</option></select></div>
  <div><label>조회 자료 기본값</label><select id="s_lm">${INFO.modes.map(m => `<option ${m === S.lookup_mode ? "selected" : ""}>${esc(m)}</option>`).join("")}</select></div>
  <div><label>가격조회에 표시할 필드</label><select id="s_pk">${S.db_cols.map(k => `<option ${k === S.price_kind ? "selected" : ""}>${esc(k)}</option>`).join("")}</select></div>
  <div><label>화면 스킨 (기본값)</label><select id="s_skin">${SKINS.map(k => `<option ${k === S.skin ? "selected" : ""}>${k}</option>`).join("")}</select></div>
  <div><label>왼쪽 메뉴 순서</label><button type="button" onclick="menuOrderDialog()">메뉴 순서 설정…</button></div></div></div>
  <div class="card"><h3 style="margin-top:0">DB 열 지정 <small>DB 제목 중에서 선택</small></h3>${cols.length ? `<div class="cols2"><div><label>바코드</label>${sel("m_bc", S.map_bc)}</div><div><label>상품명</label>${sel("m_name", S.map_name)}</div><div><label>규격</label>${sel("m_spec", S.map_spec)}</div><div><label>입고단가</label>${sel("m_cost", S.map_cost)}</div><div><label>판매가</label>${sel("m_price", S.map_price)}</div><div><label>입고수량</label>${sel("m_qty", S.map_qty)}</div></div>` : '<div class="note">DB에 자료를 불러오면 열을 고를 수 있습니다. (제목이 바코드·상품명·규격·입고단가·판매가·입고수량이면 자동으로 맞습니다)</div>'}</div>
  <div class="card"><h3 style="margin-top:0">중복 바코드 우선순위 <small>같은 바코드가 여러 줄일 때 쓸 줄</small></h3>
    ${cols.length ? `<div class="cols2"><div><label>기준 열 (예: 단위)</label><select id="d_col"><option value="">(사용 안 함)</option>${cols.map(c => `<option ${c === S.dup_col ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></div>
    <div style="grid-column:span 2"><label>우선순위 (쉼표로 구분)</label><input id="d_order" value="${esc(S.dup_order)}" placeholder="낱개, 묶음, 박스"></div>
    <div><label>같은 순위일 때</label><select id="d_tie"><option ${S.dup_tie !== "마지막 행" ? "selected" : ""}>첫 행</option><option ${S.dup_tie === "마지막 행" ? "selected" : ""}>마지막 행</option></select></div></div>` : '<div class="note">DB를 먼저 불러오면 기준 열을 고를 수 있습니다.</div>'}
    <div class="row" style="margin-top:8px"><span id="d_stat" style="color:var(--mut)"></span><button id="d_view">중복 바코드 보기</button></div>
    <div class="note" style="margin-top:8px">적용 위치: 스캔 조회·집계결과·가격조회. DB 표의 원본 줄은 그대로 남습니다.</div></div>
  <div class="card"><h3 style="margin-top:0">자료 저장 폴더 <small>DB·계정·보관함 저장 위치</small></h3>
    <div class="row"><div style="flex:1;min-width:260px"><label>현재 폴더</label><input id="dd_now" readonly></div><div><label>&nbsp;</label><button id="dd_btn">폴더 바꾸기 / 새로 만들기…</button></div></div>
    <div id="dd_note" class="note" style="margin-top:10px"></div></div>
  <div class="card"><h3 style="margin-top:0">윈도우 자동 실행 <small>PC를 켜면 프로그램 자동 시작</small></h3>
    <div class="row" style="align-items:center"><label style="display:flex;gap:8px;align-items:center;color:var(--txt);font-size:15px"><input type="checkbox" id="as_on" style="width:auto"> 윈도우 시작 시 자동 실행</label><span id="as_st" style="color:var(--mut)"></span></div></div>
  <div class="card"><h3 style="margin-top:0">프로그램 로그 <small>오류가 났을 때 내용 확인</small></h3><div class="row"><button id="lg_v">로그 보기</button><button id="lg_c" class="danger">로그 지우기</button></div></div>
  <div class="card"><h3 style="margin-top:0">내부망 접속 <small>폰·다른 PC에서 브라우저로 접속</small></h3>
    <div class="row" style="align-items:center"><label style="display:flex;gap:8px;align-items:center;color:var(--txt);font-size:15px"><input type="checkbox" id="lan_on" style="width:auto"> 내부망 접속 허용</label><span id="lan_st" style="color:var(--mut)"></span></div>
    <div class="row" style="align-items:flex-end;margin-top:10px"><div><label>접속 포트</label><input id="pt" type="number" min="1024" max="65535" style="width:120px"></div><button id="pt_btn">포트 변경</button></div>
    <div id="lan_note" class="note" style="margin-top:10px"></div></div>
  <button id="sv" class="pri">저장</button>`;
  // 세부 설정을 + / − 로 접고 펼치기 (첫 칸만 펼쳐 둠, 상태 기억)
  { let st = []; try { st = JSON.parse(localStorage.getItem("set_open") || "[0]"); } catch (e) { }
    $$(".card", el).forEach((cd, i) => { const h = cd.querySelector("h3"); if (!h) return; const body = document.createElement("div"); body.className = "abody"; while (h.nextSibling) body.appendChild(h.nextSibling); cd.appendChild(body); h.classList.add("acc");
      const set = o => { body.classList.toggle("hide", !o); h.dataset.o = o ? "1" : "0"; }; set(st.includes(i));
      h.onclick = () => { set(body.classList.contains("hide")); const o = []; $$(".card", el).forEach((c2, k) => { const b2 = c2.querySelector(".abody"); if (b2 && !b2.classList.contains("hide")) o.push(k); }); try { localStorage.setItem("set_open", JSON.stringify(o)); } catch (e) { } }; }); }
  const lanDraw = async () => { const n = await api("net_info"); $("#pt").value = n.port; $("#lan_on").checked = n.lan; $("#lan_st").textContent = n.lan ? "켜짐" : "꺼짐 (이 PC 에서만 접속)"; $("#lan_note").innerHTML = n.lan ? "폰·다른 PC 브라우저에서 아래 주소로 접속하세요 (같은 아이디로 로그인).<br><b>" + (n.ips.length ? n.ips.map(i => `http://${i}:${n.port}/`).map(esc).join("<br>") : "주소를 찾지 못했습니다") + "</b><br>접속이 안 되면 Windows 방화벽에서 이 프로그램(Python/StockManager)을 '개인 네트워크'에 허용하세요. 처음 켤 때 방화벽 창이 뜨면 [허용]을 누르세요." : "켜면 같은 공유기/네트워크의 기기가 이 PC 의 주소로 접속할 수 있습니다. 외부 인터넷에는 공개하지 마세요 (VPN 사용 권장). 설정은 저장되어 다음 실행에도 유지됩니다."; };
  lanDraw();
  $("#lg_v").onclick = run(async () => { const r = await api("syslog_get"); await dialog({ title: "프로그램 로그", wide: true, html: `<div class="note">파일: ${esc(r.path)}<br>맨 아래가 가장 최근 내용입니다. 오류가 나면 이 내용을 보내 주세요.</div><pre style="max-height:60vh;overflow:auto;white-space:pre-wrap;font-size:12px;background:var(--pane);padding:8px;color:var(--txt)">${esc(r.text || "(기록된 오류가 없습니다)")}</pre>`, mount: b => { const p = b.querySelector("pre"); p.scrollTop = p.scrollHeight; }, buttons: [{ t: "닫기", v: true, cls: "pri" }] }); });
  $("#lg_c").onclick = run(async () => { if (!await ask("프로그램 로그를 모두 지웁니다.", "지우기")) return; await api("syslog_clear"); toast("로그를 지웠습니다."); });
  const asDraw = async () => { const a = await api("autostart_get"); $("#as_on").disabled = !a.supported; $("#as_on").checked = a.enabled; $("#as_st").textContent = !a.supported ? "윈도우에서만 쓸 수 있습니다" : a.enabled ? "켜짐 (검은 창 없이 백그라운드 실행)" : "꺼짐"; };
  asDraw(); $("#as_on").onchange = run(async () => { const on = $("#as_on").checked; await api("autostart_set", { on }); await asDraw(); toast(on ? "윈도우 시작 시 자동 실행하도록 설정했습니다." : "자동 실행을 해제했습니다."); });
  $("#pt_btn").onclick = run(async () => {
    const p = +$("#pt").value; if (!p) return info("포트 번호를 입력하세요.");
    if (!await ask(`접속 포트를 ${p} 번으로 바꿉니다. 서버가 잠시 다시 열리고, 폰 등 다른 기기는 새 주소(포트 ${p})로 다시 접속해야 합니다.`, "변경")) return;
    const r = await api("port_set", { port: p }); if (!r.changed) return toast("이미 이 포트를 사용 중입니다.");
    toast("적용 중…"); await new Promise(x => setTimeout(x, 2200)); location.href = `${location.protocol}//${location.hostname}:${r.port}/#settings`;
  });
  $("#lan_on").onchange = run(async () => { const on = $("#lan_on").checked; if (!await ask(on ? "내부망 접속을 켭니다. 잠시 서버가 다시 열립니다." : "내부망 접속을 끕니다. 폰 등 다른 기기의 접속이 끊깁니다.", on ? "켜기" : "끄기")) { $("#lan_on").checked = !on; return; } await api("lan_set", { on }); toast("적용 중…"); await new Promise(r => setTimeout(r, 1800)); await lanDraw(); });
  api("datadir_info").then(di => { $("#dd_now").value = di.path; $("#dd_note").textContent = "기본 폴더: " + di.default + "\n폴더를 바꾸면 지금 자료를 새 폴더로 복사해서 옮길 수 있습니다. 이미 자료(stock.db)가 있는 폴더를 고르면 그 자료를 그대로 사용합니다.\n네트워크 폴더는 \\\\서버\\공유폴더 형식으로 직접 입력할 수 있습니다. 네트워크 폴더의 자료는 한 번에 프로그램 1대(서버 PC)만 열어서 쓰세요. 다른 PC·폰은 그 프로그램에 브라우저로 접속합니다." + (di.network ? "\n※ 지금 폴더는 네트워크 위치입니다 (안전 저장 방식 사용 중)." : ""); });
  $("#dd_btn").onclick = run(() => pickDataDir($("#dd_now").value));
  const dupStat = async () => { const di = await api("dup_info"); $("#d_stat").textContent = di.groups ? `현재 DB에 중복 바코드 ${di.groups.toLocaleString()}개 (여분 ${di.extra.toLocaleString()}줄)` : "현재 DB에 중복 바코드가 없습니다."; return di; };
  dupStat();
  $("#d_view").onclick = run(async () => {
    const di = await dupStat();
    if (!di.groups) { toast("중복 바코드가 없습니다."); return; }
    const hd = di.col || "단위";
    const rows = di.examples.map(g => g.items.map((x, k) => `<tr class="${x.used ? "" : "missrow"}">${k === 0 ? `<td rowspan="${g.items.length}" style="vertical-align:top">${esc(g.bc)}</td>` : ""}<td>${esc(x.unit)}</td><td>${esc(x.name)}</td><td>${esc(x.spec)}</td><td class="n">${num(x.price)}</td><td class="n">${num(x.qty)}</td><td>${x.used ? "<b style='color:#1b8a4b'>✔ 사용</b>" : "—"}</td></tr>`).join("")).join("");
    await dialog({ title: `중복 바코드 (${di.groups.toLocaleString()}개 중 ${di.examples.length}개 표시)`, wide: true, html: `<div class="tw" style="max-height:60vh"><table class="t"><thead><tr><th>바코드</th><th>${esc(hd)}</th><th>상품명</th><th>규격</th><th>판매가</th><th>입고수량</th><th>조회에 사용</th></tr></thead><tbody>${rows}</tbody></table></div>` });
  });
  $("#sv").onclick = run(async () => {
    const d = { app_title: $("#s_title").value, digits: $("#s_digits").value, defqty: $("#s_defqty").value, sound: $("#s_sound").value, store_mode: $("#s_store").value, price_kind: $("#s_pk") ? $("#s_pk").value : "", skin: $("#s_skin").value, lookup_mode: $("#s_lm").value };
    if (cols.length) Object.assign(d, { dup_col: $("#d_col").value, dup_order: $("#d_order").value, dup_tie: $("#d_tie").value });
    if (cols.length) Object.assign(d, { map_bc: $("#m_bc").value, map_name: $("#m_name").value, map_spec: $("#m_spec").value, map_cost: $("#m_cost").value, map_price: $("#m_price").value, map_qty: $("#m_qty").value });
    await api("settings_save", d); INFO = await api("info"); document.getElementById("appTitle").textContent = INFO.title; document.title = INFO.title; toast("저장했습니다.");
  });
};

async function pickDataDir(cur, auto, title) {
  let st = await api("fs_list", { path: cur });
  const box = document.createElement("div");
  const draw = () => {
    box.innerHTML = `<div class="note">원하는 위치로 들어가서 <b>새 폴더 만들기</b>로 이름을 정하거나, 있는 폴더를 골라 <b>이 폴더 사용</b>을 누르세요.</div>
      <label>선택한 위치</label><input id="fp" style="width:100%;margin-bottom:6px" value="${esc(st.path)}">
      <div class="row" style="margin-bottom:6px"><button id="fup" ${st.parent ? "" : "disabled"}>⬆ 상위 폴더</button><button id="fgo">이동</button>${st.home ? '<button id="fhome">내 폴더</button>' : ""}${st.drives.map(dv => `<button data-dr="${esc(dv)}">${esc(dv)}</button>`).join("")}</div>
      <div style="border:1px solid var(--line);border-radius:8px;max-height:230px;overflow:auto;background:var(--card)">${st.dirs.length ? st.dirs.map(n => `<div class="fdir" data-n="${esc(n)}" style="padding:6px 10px;cursor:pointer;border-bottom:1px solid #eef1f7">📁 ${esc(n)}</div>`).join("") : '<div style="padding:10px;color:var(--mut)">하위 폴더가 없습니다.</div>'}</div>
      <div class="row" style="margin-top:10px"><div style="flex:1"><label>새 폴더 이름 (선택한 위치 안에 만듭니다)</label><input id="fnew" style="width:100%" placeholder="예: 재고관리자료"></div><div><label>&nbsp;</label><button id="fmk">새 폴더 만들기</button></div></div>
      <div id="fnote" class="note" style="margin-top:10px">${st.network ? '<div style="color:#c76a00;margin-bottom:6px">네트워크 위치입니다. 이 자료는 한 번에 프로그램 1대만 열어서 쓰세요.</div>' : ""}${auto ? "" : st.has_db ? "이 폴더에는 이미 자료(stock.db)가 있습니다. 선택하면 그 자료를 사용합니다." : '<label style="color:var(--txt);display:flex;gap:6px;align-items:center"><input type="checkbox" id="fcopy" checked style="width:auto"> 지금 자료를 이 폴더로 복사해서 옮기기</label>'}</div>`;
    const go = async p => { st = await api("fs_list", { path: p }); draw(); };
    box.querySelectorAll(".fdir").forEach(e => { e.onclick = () => go(st.path.replace(/[\\/]$/, "") + (st.path.includes("\\") ? "\\" : "/") + e.dataset.n); });
    box.querySelector("#fup").onclick = () => go(st.parent);
    box.querySelector("#fgo").onclick = () => go(box.querySelector("#fp").value);
    const hm = box.querySelector("#fhome"); if (hm) hm.onclick = () => go(st.home);
    box.querySelectorAll("[data-dr]").forEach(b => b.onclick = () => go(b.dataset.dr));
    box.querySelector("#fp").onkeydown = e => { if (e.key === "Enter") { e.stopPropagation(); go(e.target.value); } };
    box.querySelector("#fnew").onkeydown = e => { if (e.key === "Enter") { e.stopPropagation(); box.querySelector("#fmk").click(); } };
    box.querySelector("#fmk").onclick = async () => {
      try { const m = await api("fs_mkdir", { parent: st.path, name: box.querySelector("#fnew").value }); await go(m.path); toast("폴더를 만들었습니다."); } catch (e) { }
    };
  };
  draw();
  const r = await dialog({ title: title || (auto ? "자동 저장 폴더 선택" : "자료 저장 폴더 선택"), wide: true, mount: b => { b.querySelector(".bd").appendChild(box); }, html: "",
    buttons: [{ t: "취소", v: null }, { t: "이 폴더 사용", v: () => ({ path: st.path, copy: box.querySelector("#fcopy") ? box.querySelector("#fcopy").checked : false }), cls: "pri" }] });
  if (!r) return;
  if (auto) return r.path;
  if (!await ask(`자료 저장 폴더를 아래로 바꿉니다.\n${r.path}\n\n바꾼 뒤 모두 다시 로그인해야 합니다.`, "바꾸기")) return;
  const res = await api("datadir_set", r);
  await info(res.result === "existing" ? "그 폴더의 기존 자료를 사용합니다. 다시 로그인하세요." : res.result === "copied" ? "자료를 새 폴더로 복사했습니다. 다시 로그인하세요." : "새 폴더로 바꿨습니다 (비어 있는 새 자료). 다시 로그인하세요.");
  location.hash = ""; location.reload();
}

PAGES.data = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));

  const c = await api("counts");
  el.innerHTML = `<h2>데이터 관리 <small>관리자만 사용</small></h2>
  <div class="stats"><div class="stat"><b>${c.db_rows.toLocaleString()}</b><span>DB</span></div><div class="stat"><b>${c.master.toLocaleString()}</b><span>DB_백업</span></div><div class="stat"><b>${c.store.toLocaleString()}</b><span>보관함</span></div><div class="stat"><b>${c.worklog.toLocaleString()}</b><span>작업기록</span></div><div class="stat"><b>${c.worklist.toLocaleString()}</b><span>작업목록</span></div></div>
  <div class="card"><h3 style="margin-top:0">백업</h3><div class="row"><button id="e1" class="pri">전체 자료를 엑셀로 백업</button><button id="e2">프로그램 자료 파일(.db) 받기</button></div><div class="note" style="margin-top:8px">엑셀 백업에는 DB·보관함·작업기록·작업목록·DB_백업 시트가 들어 있습니다. .db 파일은 완전한 사본(계정 포함)입니다.</div></div>
  <div class="card"><h3 style="margin-top:0">자동 백업 <small>매일 정해진 시각에 자료 파일을 지정 폴더(NAS·USB 등)에 저장</small></h3>
    <div class="note">프로그램이 켜져 있을 때만 동작합니다. 쓰는 중에도 온전한 상태로 복사하고, 저장 직후 검사해서 문제가 있으면 저장하지 않습니다. 이 PC 의 자료 폴더 자체는 고를 수 없습니다. (계정·설정·보관함·작업기록 포함 전체 사본)</div>
    <div class="row" style="align-items:flex-end;margin:8px 0"><label style="display:flex;gap:6px;align-items:center;color:var(--txt)"><input type="checkbox" id="bk_on" style="width:auto"> 자동 백업 사용</label>
      <div><label>시각</label><input id="bk_t" style="width:90px" placeholder="18:30"></div><div><label>보관 개수 (0=안 지움)</label><input id="bk_k" style="width:110px"></div></div>
    <div class="row" style="align-items:flex-end"><div style="flex:1"><label>백업 폴더</label><input id="bk_d" style="width:100%"></div><div><button id="bk_pick">📁 폴더 선택</button></div></div>
    <div class="row" style="margin-top:10px"><button id="bk_sv" class="pri">저장</button><button id="bk_now">지금 백업</button></div><div id="bk_m" class="note" style="margin-top:8px"></div></div>
  <div class="card"><h3 style="margin-top:0">DB · DB_백업 이동 <small>다른 PC 로 복사해서 쓰기</small></h3>
    <div class="note">DB 와 DB_백업만 한 개의 파일(.stockdb)로 만듭니다. (DB 필드 구성·열 지정 포함, 작업기록·보관함·계정은 들어가지 않습니다) 이 파일을 다른 PC 의 프로그램에서 [이동 파일 불러오기]로 열면 됩니다.</div>
    <div class="row" style="margin:8px 0;align-items:center"><label style="display:flex;gap:6px;align-items:center;color:var(--txt)"><input type="checkbox" id="bn_db" checked style="width:auto"> DB (${c.db_rows.toLocaleString()}건)</label><label style="display:flex;gap:6px;align-items:center;color:var(--txt)"><input type="checkbox" id="bn_ms" checked style="width:auto"> DB_백업 (${c.master.toLocaleString()}건)</label></div>
    <div class="row"><button id="bn_folder" class="pri">📁 폴더를 골라 저장</button><button id="bn_dl">⬇ 이 브라우저로 받기</button><button id="bn_in">📂 이동 파일 불러오기</button></div></div>
  <div class="card"><h3 style="margin-top:0">직전 자동 백업 <small>지우기·초기화·덮어쓰기 직전에 자동 저장 (최근 10개)</small></h3><div id="sf" class="note">불러오는 중…</div></div>
  <div class="card"><h3 style="margin-top:0">복원 (엑셀 백업 파일)</h3><div id="dz"></div></div>
  <div class="card"><h3 style="margin-top:0">전체 초기화</h3><div class="note err">보관함·작업기록·작업목록·스캔입력을 모두 지웁니다. 계정과 설정은 그대로 둡니다.</div>
  <label><input type="checkbox" id="rdb"> DB도 함께 지우기</label><div class="row" style="margin-top:10px"><button id="rs" class="danger">초기화</button></div></div>`;
  $("#e1").onclick = () => download("/download/data"); $("#e2").onclick = () => download("/download/dbfile");
  api("safety_list").then(r => { $("#sf").textContent = r.files.length ? `폴더: ${r.dir}\n` + r.files.map(f => `${f.name} (${(f.size / 1048576).toFixed(1)}MB)`).join("\n") + "\n\n되돌리려면 프로그램을 끈 뒤, 자료 폴더의 stock.db 를 이 파일로 바꿔 넣고(이름을 stock.db 로) 다시 실행하세요." : `아직 없습니다. (폴더: ${r.dir})`; });
  const bkDraw = b => { $("#bk_on").checked = b.bk_on === "1"; $("#bk_t").value = b.bk_time; $("#bk_k").value = b.bk_keep; $("#bk_d").value = b.bk_dir; $("#bk_m").textContent = b.bk_msg || "아직 백업한 기록이 없습니다."; };
  api("bk_get").then(bkDraw);
  $("#bk_pick").onclick = run(async () => { const f = await pickDataDir($("#bk_d").value || "", true, "자동 백업을 저장할 폴더 선택"); if (f) $("#bk_d").value = f; });
  const bkData = () => ({ bk_on: $("#bk_on").checked ? "1" : "0", bk_time: $("#bk_t").value, bk_keep: $("#bk_k").value, bk_dir: $("#bk_d").value });
  $("#bk_sv").onclick = run(async () => { bkDraw(await api("bk_save", bkData())); toast("자동 백업 설정을 저장했습니다."); });
  $("#bk_now").onclick = run(async () => { await api("bk_save", Object.assign(bkData(), { bk_on: $("#bk_on").checked ? "1" : "0" })); const done = busy("백업 중…"); let r; try { r = await api("bk_run"); } finally { done(); } bkDraw(r); toast(r.ok ? "백업했습니다." : "백업에 실패했습니다.", !r.ok); });
  const bnSel = () => { const d = $("#bn_db").checked, m = $("#bn_ms").checked; if (!d && !m) { toast("DB 또는 DB_백업을 골라 주세요.", true); return null; } return { db: d, master: m }; };
  $("#bn_dl").onclick = () => { const s = bnSel(); if (s) download(`/download/bundle?db=${s.db ? 1 : 0}&master=${s.master ? 1 : 0}`); };
  $("#bn_folder").onclick = run(async () => {
    const s = bnSel(); if (!s) return;
    const f = await pickDataDir(localStorage.getItem("bn_dir") || "", true, "이동 파일을 저장할 폴더 선택"); if (!f) return;
    localStorage.setItem("bn_dir", f);
    const r = await api("bundle_save", { folder: f, db: s.db, master: s.master });
    await info(`저장했습니다.\n${r.path}\nDB ${r.db.toLocaleString()}건 · DB_백업 ${r.master.toLocaleString()}건\n\n이 파일을 다른 PC 로 옮겨서 [이동 파일 불러오기]로 여세요.`);
  });
  $("#bn_in").onclick = run(async () => {
    const file = await pickFile(".stockdb"); if (!file) return;
    const done = busy("파일을 읽는 중…"); let b;
    try { const r = await fetch("/upload?name=" + encodeURIComponent(file.name) + "&kind=bundle", { method: "POST", body: file }); b = await r.json(); if (!r.ok) { toast(b.error || "읽을 수 없는 파일입니다.", true); return; } } finally { done(); }
    const v = await dialog({ title: "이동 파일 불러오기", html: `<div class="note">저장한 시각: ${esc(b.saved || "")}\nDB ${b.has_db ? Number(b.n_db).toLocaleString() + "건" : "없음"} · DB_백업 ${b.has_master ? Number(b.n_master).toLocaleString() + "건" : "없음"}</div>
      ${b.has_db ? `<label style="display:flex;gap:6px;align-items:center;color:var(--txt);margin:8px 0"><input type="checkbox" id="im_db" checked style="width:auto"> DB 불러오기 <span style="color:#c62828">(지금 DB 를 모두 지우고 바꿉니다)</span></label>` : ""}
      ${b.has_master ? `<div><label>DB_백업</label><select id="im_ms"><option value="merge">합치기 (새 바코드는 추가, 같은 바코드는 갱신)</option><option value="replace">덮어쓰기 (지금 DB_백업을 지우고 바꿈)</option><option value="">불러오지 않음</option></select></div>` : ""}`,
      buttons: [{ t: "취소", v: null }, { t: "불러오기", v: bb => ({ db: !!bb.querySelector("#im_db") && bb.querySelector("#im_db").checked, master_mode: bb.querySelector("#im_ms") ? bb.querySelector("#im_ms").value : "" }), cls: "pri" }] });
    if (!v) { return; }
    if (!v.db && !v.master_mode) return toast("불러올 항목이 없습니다.", true);
    const d2 = busy("불러오는 중…"); let r; try { r = await api("bundle_import", { id: b.id, db: v.db, master_mode: v.master_mode }); } finally { d2(); }
    INFO = await api("info"); await info(`불러왔습니다.${r.db !== undefined ? "\nDB " + r.db.toLocaleString() + "건" : ""}${r.master !== undefined ? "\nDB_백업 " + r.master.toLocaleString() + "건 (전체)" : ""}`); go("data");
  });
  dropzone($("#dz"), "data", "📂 백업 엑셀 파일을 끌어다 놓거나 클릭");
  $("#rs").onclick = run(async () => {
    const t = await dialog({ title: "전체 초기화", html: `<div class="msg">되돌릴 수 없습니다. 계속하려면 아래 칸에 <b>초기화</b> 라고 입력하세요.</div><input id="cf" style="width:100%">`, buttons: [{ t: "취소", v: null }, { t: "초기화", v: b => $("#cf", b).value, cls: "danger" }] });
    if (t !== "초기화") { if (t !== null) toast("'초기화'를 정확히 입력해야 합니다.", true); return; }
    await api("reset_all", { db: $("#rdb").checked }); toast("초기화했습니다."); go("data");
  });
};

PAGES.audit = async function (el) {
  const $ = (s, e = el) => e.querySelector(s);
  const KINDS = ["로그인", "계정", "설정", "자료", "작업", "삭제·초기화"];
  const td = new Date(), ymd = d => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  el.innerHTML = `<h2>접속·관리 기록 <small>누가 언제 로그인하고 무엇을 바꾸거나 지웠는지 (관리자만)</small></h2>
  <div class="row noprint"><div><label>구분</label><select id="ak"><option value="">(전체)</option>${KINDS.map(k => `<option>${k}</option>`).join("")}</select></div>
  <div><label>검색 (사용자·내용·IP)</label><input id="aw" style="width:200px"></div><div><label>시작일</label><input id="a1" type="date"></div><div><label>종료일</label><input id="a2" type="date"></div>
  <div><label>&nbsp;</label><button id="ag" class="pri">조회</button></div><div><label>&nbsp;</label><button id="at">오늘</button></div></div>
  <div id="ac" class="note" style="margin-top:8px"></div><div class="tw tall"><div id="ab"></div></div>`;
  const load = run(async () => {
    const r = await api("audit_list", { kind: $("#ak").value, kw: $("#aw").value, d1: $("#a1").value, d2: $("#a2").value, limit: 500 });
    $("#ac").textContent = `검색 결과 ${r.total.toLocaleString()}건${r.total > r.rows.length ? " (최근 " + r.rows.length + "건만 표시)" : ""}`;
    const col = k => k === "삭제·초기화" ? "color:var(--bad);font-weight:700" : k === "로그인" ? "" : "color:var(--navy)";
    $("#ab").innerHTML = `<table class="t"><thead><tr><th>시각</th><th>구분</th><th>사용자</th><th>접속 IP</th><th>내용</th><th>자세히</th></tr></thead><tbody>` +
      (r.rows.map(x => `<tr><td style="white-space:nowrap">${esc(x.ts)}</td><td style="${col(x.kind)}">${esc(x.kind)}</td><td>${esc(x.label || x.username || "-")}${x.label && x.username ? ` <small style="color:var(--mut)">(${esc(x.username)})</small>` : ""}</td><td>${esc(x.ip)}</td><td style="${x.action === "로그인 실패" ? "color:var(--bad);font-weight:700" : ""}">${esc(x.action)}</td><td>${esc(x.detail)}</td></tr>`).join("") || '<tr><td colspan="6" style="text-align:center;color:var(--mut);padding:18px">기록이 없습니다.</td></tr>') + "</tbody></table>";
  });
  $("#ag").onclick = load; $("#at").onclick = () => { $("#a1").value = $("#a2").value = ymd(td); load(); };
  $("#aw").onkeydown = e => { if (e.key === "Enter") load(); }; $("#ak").onchange = load;
  load();
};

PAGES.help = async function (el) {
  const $ = (s, e = el) => e.querySelector(s), $$ = (s, e = el) => Array.from(e.querySelectorAll(s));
  const html = await (await fetch("/static/help/manual.html")).text();
  const secs = Array.from(new DOMParser().parseFromString(html, "text/html").querySelectorAll("section")).map(s => [s.id, s.querySelector("h2").textContent]);
  el.innerHTML = `<div class="help"><h2>사용 안내 <small>ver ${esc(INFO.version)} · 그림 포함 상세 설명서</small></h2>
  <div class="row noprint" style="margin-bottom:10px"><a class="btn pri" href="/static/help/manual.pdf" download="재고관리_범용판_사용설명서_v${esc(INFO.version)}.pdf">⬇ 도움말 다운로드 (PDF · 그림 포함)</a><button id="hp">인쇄</button></div>
  <div class="card noprint toc"><b>목차</b> ${secs.map(([id, t]) => `<a data-s="${id}">${esc(t)}</a>`).join("")}</div>
  <div id="mnbox">${html}</div></div>`;
  $$("[data-s]", el).forEach(a => a.onclick = () => { const t = el.querySelector("#" + a.dataset.s); if (t) t.scrollIntoView({ behavior: "smooth", block: "start" }); });
  $("#hp").onclick = () => print();
};


boot();
