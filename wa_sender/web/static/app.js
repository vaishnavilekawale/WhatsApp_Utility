"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

async function api(url, opts = {}) {
  if (opts.body && !(opts.body instanceof FormData)) {
    opts.headers = {"Content-Type": "application/json"};
    opts.body = JSON.stringify(opts.body);
  }
  const r = await fetch(url, opts);
  if (r.status === 401) { location.href = "/login"; throw new Error("Login required"); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}
function toast(msg, bad) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (bad ? " bad" : ""); t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => t.hidden = true, 4500);
}
const modeName = {personal: "Own number", cloud: "Company (API)", dry: "Dry run"};
const pill = (cls, txt) => `<span class="pill ${esc(cls)}">${esc(txt)}</span>`;

/* ---------------------------------------------------------------- routing */
let pollTimer = null, currentJob = null, jobFilter = "all", upload = null, status = null;

function route() {
  const hash = (location.hash || "#dashboard").slice(1);
  const [view, arg] = hash.split("/");
  clearInterval(pollTimer);
  $$(".view").forEach(v => v.hidden = true);
  $$("nav a").forEach(a => a.classList.toggle("active", a.dataset.view === (view === "job" ? "history" : view)));
  const el = $("#view-" + view) || $("#view-dashboard");
  el.hidden = false;
  if (view === "dashboard" || !$("#view-" + view)) loadDashboard(), pollTimer = setInterval(loadDashboard, 5000);
  else if (view === "new") refreshStatus();
  else if (view === "history") loadHistory();
  else if (view === "settings") loadSettings();
  else if (view === "job") { currentJob = +arg; loadJob(); pollTimer = setInterval(loadJob, 1500); }
}
window.addEventListener("hashchange", route);

/* ------------------------------------------------------------------ status */
async function refreshStatus() {
  status = await api("/api/status");
  const set = (id, s) => { const e = $(id); if (e) {
    e.className = "pill " + (s.ready ? "ok" : (s.available === false ? "bad" : "warn"));
    e.textContent = s.ready ? "Ready" : (s.available === false ? "Not available here" : "Setup needed"); } };
  set("#cPersonalPill", status.personal); set("#cCloudPill", status.cloud);
  set("#mPersonalPill", status.personal); set("#mCloudPill", status.cloud);
  $("#cPersonalMsg").textContent = status.personal.message;
  $("#cCloudMsg").textContent = status.cloud.message;
  const pr = $("input[name=mode][value=personal]");
  if (pr) { pr.disabled = status.personal.available === false; if (pr.disabled && pr.checked) { pr.checked = false; updateStart(); } }
  const pc = $("#personalCard"); if (pc) pc.classList.toggle("disabled", status.personal.available === false);
  const hn = $("#hostNote");
  if (hn) { hn.hidden = false; hn.innerHTML = `<b>Running on:</b> ${status.hosted ? "a hosted website" : "your own computer"} &nbsp;|&nbsp; <b>Database:</b> ${esc(status.database)}` +
      (status.hosted ? (status.linked_device
        ? "<br><span class='muted'>Settings and the WhatsApp login are stored in the database. Own number works by scanning a QR code (Settings).</span>"
        : "<br><span class='muted'>Settings are stored in the database. Only the Company number method works on a hosted site.</span>") : ""); }
  const lm = $("#linkMsg");
  if (lm && status.login.message) lm.textContent = status.login.message;
  const ub = $("#unlinkBtn"); if (ub) ub.hidden = !(status.linked_device && status.personal.ready);
  if (lm && status.linked_device && status.personal.ready && !qrTimer) lm.textContent = status.personal.message;
  return status;
}
setInterval(() => refreshStatus().catch(() => {}), 4000);

/* ---------------------------------------------------------------- dashboard */
async function loadDashboard() {
  const [s, jobs] = await Promise.all([api("/api/stats"), api("/api/jobs"), refreshStatus()]);
  $("#stCampaigns").textContent = s.campaigns;
  $("#stSent").textContent = s.sent;
  $("#stFailed").textContent = s.failed;
  $("#stRate").textContent = (s.sent + s.failed) ? Math.round(100 * s.sent / (s.sent + s.failed)) + "%" : "-";
  // last 7 days bars
  const days = [];
  for (let i = 6; i >= 0; i--) { const d = new Date(Date.now() - i * 864e5); days.push(d.toLocaleDateString("en-CA")); }
  const map = Object.fromEntries(s.daily.map(d => [d.d, d]));
  const max = Math.max(1, ...days.map(d => (map[d]?.s || 0) + (map[d]?.f || 0)));
  $("#chart").innerHTML = days.map(d => {
    const v = map[d] || {s: 0, f: 0}, h = x => (x / max * 130) + "px";
    return `<div class="col"><span>${v.s + v.f || ""}</span><div class="stack">
      <div class="s" style="height:${h(v.s)}" title="Sent ${v.s}"></div><div class="f" style="height:${h(v.f)}" title="Failed ${v.f}"></div></div>
      <span>${d.slice(5)}</span></div>`;
  }).join("");
  $("#recentTbl").innerHTML = jobsTable(jobs.slice(0, 5));
  bindRows($("#recentTbl"));
}

function jobsTable(jobs, withDelete) {
  if (!jobs.length) return `<tr><td class="muted full">No campaigns yet. Start one from "Send".</td></tr>`;
  return `<tr class="head"><th>#</th><th>Date</th><th>File</th><th>Method</th><th>Status</th><th>Sent</th><th>Failed</th><th>Total</th>${withDelete ? "<th></th>" : ""}</tr>` +
    jobs.map(j => `<tr class="link" data-id="${j.id}"><td data-label="Campaign">#${j.id}</td><td data-label="Status">${pill(j.status, j.status)}</td>
      <td data-label="File" class="full wrap">${esc(j.input_name)}</td><td data-label="Date">${esc(j.created_at)}</td>
      <td data-label="Method">${esc(modeName[j.mode] || j.mode)}</td><td data-label="Sent">${j.sent}</td><td data-label="Failed">${j.failed}</td>
      <td data-label="Total">${j.total}</td>${withDelete ? `<td class="full"><button class="chip" data-del="${j.id}">Delete</button></td>` : ""}</tr>`).join("");
}
function bindRows(tbl) {
  $$("tr.link", tbl).forEach(tr => tr.onclick = e => {
    if (e.target.dataset.del) return;
    location.hash = "#job/" + tr.dataset.id;
  });
  $$("[data-del]", tbl).forEach(b => b.onclick = async () => {
    if (!confirm("Delete this campaign from history?")) return;
    try { await api("/api/jobs/" + b.dataset.del, {method: "DELETE"}); loadHistory(); } catch (e) { toast(e.message, true); }
  });
}

/* ------------------------------------------------------------------ history */
async function loadHistory() {
  $("#histTbl").innerHTML = jobsTable(await api("/api/jobs"), true);
  bindRows($("#histTbl"));
}

/* -------------------------------------------------------------- new campaign */
const drop = $("#drop"), fileInput = $("#file");
fileInput.onchange = () => fileInput.files[0] && doPreview(fileInput.files[0]);
["dragover", "dragenter"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", e => e.dataTransfer.files[0] && doPreview(e.dataTransfer.files[0]));

async function doPreview(file) {
  const fd = new FormData(); fd.append("file", file);
  $("#dropText").textContent = "Reading " + file.name + "...";
  try {
    upload = await api("/api/preview", {method: "POST", body: fd});
  } catch (e) { upload = null; toast(e.message, true); $("#dropText").textContent = "Click to choose an .xlsx file or drag it here"; return; }
  $("#dropText").textContent = file.name + "  (click to choose another)";
  renderPreview();
}
function renderPreview() {
  $("#pvTotal").textContent = upload.total; $("#pvValid").textContent = upload.valid; $("#pvInvalid").textContent = upload.invalid;
  $("#pvTbl").innerHTML = `<tr class="head"><th>#</th><th>Mobile</th><th>Text</th><th>File</th><th>Check</th></tr>` +
    upload.rows.map(r => `<tr><td data-label="#">${esc(r.serial_no)}</td><td data-label="Mobile">${esc(r.mobile)}</td>
      <td data-label="Text" class="full wrap">${esc(r.text) || "<span class='muted'>(no text)</span>"}</td>
      ${r.file_path ? `<td data-label="File" class="full wrap">${esc(r.file_path)}</td>` : "<td class='wrap'></td>"}
      <td data-label="Check" class="full">${r.error ? pill("bad", r.error) : pill("ok", "OK")}</td></tr>`).join("");
  $("#previewBox").hidden = false; $("#methodCard").hidden = false;
  refreshStatus(); updateStart();
}
/* ------------------------------------------------------------- attachments */
const fmtSize = n => n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
async function loadAttachments() {
  try {
    const files = await api("/api/attachments");
    $("#attList").innerHTML = files.map(f => `<span class="file"><span>${esc(f.name)}</span> <small>${fmtSize(f.size)}</small>
      <button type="button" class="x" data-name="${esc(f.name)}" aria-label="Remove">&times;</button></span>`).join("");
    $$("#attList .x").forEach(b => b.onclick = async () => {
      await api("/api/attachments/" + encodeURIComponent(b.dataset.name), {method: "DELETE"}); loadAttachments(); recheck(); });
  } catch (e) { /* login redirect handled in api() */ }
}
async function recheck() {
  if (!upload) return;
  try { upload = await api(`/api/preview/${encodeURIComponent(upload.upload_id)}?name=${encodeURIComponent(upload.file_name)}`); renderPreview(); }
  catch (e) { toast(e.message, true); }
}
$("#attFiles").onchange = async e => {
  const fd = new FormData(); [...e.target.files].forEach(f => fd.append("files", f));
  $("#attMsg").textContent = "Uploading...";
  try { const r = await api("/api/attachments", {method: "POST", body: fd}); $("#attMsg").textContent = r.saved.length + " file(s) uploaded";
        loadAttachments(); recheck(); }
  catch (err) { $("#attMsg").textContent = ""; toast(err.message, true); }
  e.target.value = "";
};

function updateStart() {
  const mode = $("input[name=mode]:checked");
  $("#startBtn").disabled = !(upload && upload.valid > 0 && mode && $("#confirm").checked);
}
$$("input[name=mode]").forEach(r => r.onchange = updateStart);
$("#confirm").onchange = updateStart;
$("#startBtn").onclick = async () => {
  const mode = $("input[name=mode]:checked").value;
  if (mode !== "dry" && status && !status[mode].ready) return toast("This method is not set up yet - open Settings.", true);
  try {
    const r = await api("/api/jobs", {method: "POST", body: {mode, upload_id: upload.upload_id, file_name: upload.file_name}});
    upload = null; $("#previewBox").hidden = true; $("#methodCard").hidden = true; $("#confirm").checked = false;
    $("#dropText").textContent = "Click to choose an .xlsx file or drag it here"; fileInput.value = "";
    location.hash = "#job/" + r.job_id;
  } catch (e) { toast(e.message, true); }
};

/* ---------------------------------------------------------------- job detail */
$$(".filters .chip").forEach(c => c.onclick = () => {
  jobFilter = c.dataset.f; $$(".filters .chip").forEach(x => x.classList.toggle("active", x === c)); loadJob();
});
async function loadJob() {
  let j;
  try { j = await api("/api/jobs/" + currentJob); } catch (e) { return toast(e.message, true); }
  $("#jobTitle").textContent = `Campaign #${j.id} - ${j.input_name}`;
  $("#jobStatus").className = "pill " + j.status; $("#jobStatus").textContent = j.status;
  $("#jobMeta").textContent = `${modeName[j.mode] || j.mode} | started ${j.created_at}` + (j.finished_at ? ` | finished ${j.finished_at}` : "");
  const done = j.sent + j.failed;
  $("#jobBar").style.width = (j.total ? 100 * done / j.total : 0) + "%";
  $("#jobCounts").textContent = `${j.sent} sent, ${j.failed} failed, ${j.total - done} pending of ${j.total}`;
  const er = $("#jobError"); er.hidden = !j.error; er.textContent = j.error || "";
  const running = j.status === "running" || j.status === "queued";
  $("#cancelBtn").hidden = !running;
  $("#reportBtn").href = `/api/jobs/${j.id}/report`;
  const rows = j.messages.filter(m => jobFilter === "all" || m.status === jobFilter);
  $("#jobTbl").innerHTML = `<tr class="head"><th>#</th><th>Mobile</th><th>Text</th><th>Status</th><th>Details</th></tr>` +
    rows.map(m => `<tr><td data-label="#">${esc(m.serial_no)}</td>
      <td data-label="Mobile" class="full">${esc(m.mobile)}</td>
      <td data-label="Text" class="full wrap">${esc(m.text)}${m.file_path ? "<br><span class='muted'>&#128206; " + esc(m.file_path) + "</span>" : ""}</td>
      <td data-label="Status">${pill(m.status, m.status)}</td>
      <td data-label="Details" class="full wrap">${esc(m.details) || "-"}</td></tr>`).join("");
  if (!running) clearInterval(pollTimer);
}
$("#cancelBtn").onclick = async () => {
  if (!confirm("Stop this campaign? Unsent rows will be marked as cancelled.")) return;
  await api(`/api/jobs/${currentJob}/cancel`, {method: "POST"}); toast("Cancelling after the current message...");
};

/* ------------------------------------------------------------------ settings */
const form = $("#settingsForm");
function field(name) { return form.elements[name]; }
async function loadSettings() {
  const cfg = await api("/api/settings");
  $$("[name]", form).forEach(el => {
    const v = el.name.split(".").reduce((o, k) => o?.[k], cfg);
    if (el.type === "checkbox") el.checked = !!v; else el.value = v ?? "";
  });
  refreshStatus();
}
form.onsubmit = async e => {
  e.preventDefault();
  const body = {};
  $$("[name]", form).forEach(el => {
    const keys = el.name.split("."); let o = body;
    keys.slice(0, -1).forEach(k => o = o[k] = o[k] || {});
    o[keys.at(-1)] = el.type === "checkbox" ? el.checked : el.value;
  });
  try { await api("/api/settings", {method: "PUT", body}); toast("Settings saved."); loadSettings(); }
  catch (err) { toast(err.message, true); }
};
let qrTimer = null;
function stopQrPoll() { if (qrTimer) { clearInterval(qrTimer); qrTimer = null; } }
async function pollLinked() {
  const st = await api("/api/wa/status");
  const box = $("#qrBox"), msg = $("#linkMsg");
  $("#unlinkBtn").hidden = st.state !== "open";
  if (st.state === "open") {
    box.hidden = true; msg.textContent = "Linked as +" + (st.me || "?"); stopQrPoll(); refreshStatus(); return st;
  }
  if (st.state === "qr" && st.qr) { $("#qrImg").src = st.qr; box.hidden = false; msg.textContent = "Scan the QR code with your phone..."; }
  else if (st.state === "connecting") { msg.textContent = "Connecting..."; }
  else { box.hidden = true; msg.textContent = st.error || "Not linked"; if (st.state !== "connecting") stopQrPoll(); }
  return st;
}
$("#linkBtn").onclick = async () => {
  try {
    await api("/api/personal/login", {method: "POST"});
    if (status && status.linked_device) {
      $("#linkMsg").textContent = "Starting...";
      stopQrPoll(); qrTimer = setInterval(() => pollLinked().catch(() => {}), 2000);
      pollLinked().catch(() => {});
      return;
    }
    $("#linkMsg").textContent = "A browser window is opening - scan the QR code...";
    const t = setInterval(async () => {
      const s = await refreshStatus();
      if (s.login.state !== "running") { clearInterval(t); toast(s.login.message, s.login.state === "error"); }
    }, 2000);
  } catch (e) { toast(e.message, true); }
};
$("#unlinkBtn").onclick = async () => {
  if (!confirm("Unlink this WhatsApp number from the server?")) return;
  try { await api("/api/wa/logout", {method: "POST"}); toast("Unlinked."); $("#unlinkBtn").hidden = true;
        $("#linkMsg").textContent = "Not linked"; refreshStatus(); }
  catch (e) { toast(e.message, true); }
};
// when the Settings page opens on a hosted site, show the current link state
window.addEventListener("hashchange", () => {
  if (location.hash === "#settings" && status && status.linked_device) pollLinked().catch(() => {});
});
$("#cloudCheckBtn").onclick = async () => {
  $("#cloudMsg").textContent = "Checking...";
  try {
    const r = await api("/api/cloud/check", {method: "POST"});
    $("#cloudMsg").textContent = (r.ok ? "OK - " : "Failed - ") + r.message;
  } catch (e) { $("#cloudMsg").textContent = e.message; }
};

loadAttachments();
route();