const params = new URLSearchParams(window.location.search);
const TOKEN = params.get("token") || "";

const VIEW_META = {
  overview: ["Overview", "Live Bazzite performance & health telemetry"],
  taskmanager: ["Task Manager", "See which apps are using CPU, RAM, GPU & VRAM right now"],
  boost: ["Boost & RAM", "Real Linux memory management, DNS cache & SSD TRIM"],
  cleanup: ["Temp Cleanup", "Remove safe user caches, stale downloads & unused runtimes"],
  storage: ["Storage Tools", "Analyze disk space, clean Downloads, duplicates & orphaned app leftovers"],
  apps: ["App Remove", "Uninstall Flatpak apps and Homebrew formulae safely"],
  updates: ["App Update", "Keep Flatpak, Homebrew and Bazzite OS up to date"],
  startup: ["Startup Apps", "Control which apps launch automatically when you log in"],
  tweaks: ["Tweaks & Health", "Bazzite power profiles, Secure Boot & system diagnostics"],
  settings: ["Settings", "Customize meters, updates, autostart, auto RAM trim & layout"],
};

const FAST_REFRESH_MS = 1000;

const DEFAULT_SETTINGS = {
  meterStyle: "line",
  theme: "cyber",
  compact: false,
  showQuick: true,
  showProcs: true,
};

function loadSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem("bonjohr_settings") || "{}");
    return { ...DEFAULT_SETTINGS, ...saved };
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

let settings = loadSettings();
let statsTimer = null;
let lastStats = null;

function saveSettings() {
  localStorage.setItem("bonjohr_settings", JSON.stringify(settings));
}

function buildCarGaugeSvg(idPrefix, colorHex) {
  // 240-degree sweep from -210 deg to +30 deg around (90, 92), radius 66
  const cx = 90, cy = 92, r = 66;
  const startDeg = 150, endDeg = 390; // 240 deg total
  const rad = (deg) => (deg * Math.PI) / 180;
  const pt = (deg, radius = r) => [cx + radius * Math.cos(rad(deg)), cy + radius * Math.sin(rad(deg))];
  const [sx, sy] = pt(startDeg);
  const [ex, ey] = pt(endDeg);
  const d = `M ${sx.toFixed(1)} ${sy.toFixed(1)} A ${r} ${r} 0 1 1 ${ex.toFixed(1)} ${ey.toFixed(1)}`;
  const arcLen = 2 * Math.PI * r * (240 / 360);

  let ticks = "";
  for (let i = 0; i <= 10; i++) {
    const deg = startDeg + (240 * i) / 10;
    const inner = i % 2 === 0 ? r - 12 : r - 8;
    const [x1, y1] = pt(deg, inner);
    const [x2, y2] = pt(deg, r - 2);
    const cls = i >= 8 ? "gauge-tick redline" : "gauge-tick";
    ticks += `<line class="${cls}" x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" />`;
  }

  return `<svg class="car-gauge" viewBox="0 0 180 138" aria-hidden="true">
    <path class="gauge-track" d="${d}" />
    <path class="gauge-arc" id="${idPrefix}Arc" d="${d}" stroke="${colorHex}" stroke-dasharray="${arcLen.toFixed(1)}" stroke-dashoffset="${arcLen.toFixed(1)}" data-len="${arcLen.toFixed(1)}" />
    ${ticks}
    <g class="gauge-needle" id="${idPrefix}Needle" style="transform:rotate(-120deg)">
      <polygon points="87.5,92 92.5,92 90,34" fill="#f8fafc" />
      <circle cx="90" cy="92" r="7" fill="#0d1424" stroke="${colorHex}" stroke-width="3" />
    </g>
    <text class="gauge-readout" id="${idPrefix}Val" x="90" y="128">—%</text>
  </svg>`;
}

function updateCarGauge(idPrefix, pct, labelText) {
  const clamped = Math.max(0, Math.min(100, Number.isFinite(pct) ? pct : 0));
  const arc = document.getElementById(`${idPrefix}Arc`);
  const needle = document.getElementById(`${idPrefix}Needle`);
  const val = document.getElementById(`${idPrefix}Val`);
  if (arc) {
    const len = parseFloat(arc.dataset.len || "276");
    arc.style.strokeDashoffset = (len * (1 - clamped / 100)).toFixed(1);
    arc.style.stroke = clamped >= 85 ? "#fb7185" : arc.dataset.baseColor || arc.getAttribute("stroke");
  }
  if (needle) {
    const deg = -120 + (240 * clamped) / 100;
    needle.style.transform = `rotate(${deg.toFixed(1)}deg)`;
  }
  if (val) val.textContent = labelText;
}

function initGauges() {
  const map = [
    ["gaugeCpu", "gCpu", "#22d3ee"],
    ["gaugeRam", "gRam", "#10b981"],
    ["gaugeGpu", "gGpu", "#f59e0b"],
    ["gaugeDisk", "gDisk", "#a78bfa"],
  ];
  for (const [hostId, prefix, color] of map) {
    const el = document.getElementById(hostId);
    if (el) {
      el.innerHTML = buildCarGaugeSvg(prefix, color);
      const arc = document.getElementById(`${prefix}Arc`);
      if (arc) arc.dataset.baseColor = color;
    }
  }
  const preview = document.getElementById("previewMeterGauge");
  if (preview) {
    preview.innerHTML = buildCarGaugeSvg("gPrev", "#22d3ee");
    const arc = document.getElementById("gPrevArc");
    if (arc) arc.dataset.baseColor = "#22d3ee";
    updateCarGauge("gPrev", 68, "68%");
  }
}

function fmtTemp(tempC) {
  return `${tempC}°C`;
}

function applySettings() {
  document.body.dataset.meter = settings.meterStyle;
  document.body.dataset.theme = settings.theme;
  document.body.classList.toggle("compact", Boolean(settings.compact));

  const quickCard = document.getElementById("quickActionsCard");
  if (quickCard) quickCard.classList.toggle("hidden", !settings.showQuick);
  const procsCard = document.getElementById("topProcsCard");
  if (procsCard) procsCard.classList.toggle("hidden", !settings.showProcs);

  // Sync Settings UI controls
  document.querySelectorAll("[data-set-meter]").forEach((b) =>
    b.classList.toggle("active", b.dataset.setMeter === settings.meterStyle)
  );
  document.querySelectorAll("[data-set-theme]").forEach((b) =>
    b.classList.toggle("active", b.dataset.setTheme === settings.theme)
  );
  const styleChip = document.getElementById("settingsStyleChip");
  if (styleChip) styleChip.textContent = settings.meterStyle === "gauge" ? "Meter" : "Progress Line";

  const cmpChk = document.getElementById("setCompact");
  if (cmpChk) cmpChk.checked = Boolean(settings.compact);
  const qkChk = document.getElementById("setShowQuick");
  if (qkChk) qkChk.checked = Boolean(settings.showQuick);
  const prChk = document.getElementById("setShowProcs");
  if (prChk) prChk.checked = Boolean(settings.showProcs);

  // Update theme colors on gauges
  const cs = getComputedStyle(document.body);
  const c1 = cs.getPropertyValue("--accent").trim() || "#22d3ee";
  const c2 = cs.getPropertyValue("--accent-2").trim() || "#10b981";
  const arcColors = { gCpu: c1, gRam: c2, gGpu: "#f59e0b", gDisk: "#a78bfa", gPrev: c1 };
  for (const [id, col] of Object.entries(arcColors)) {
    const arc = document.getElementById(`${id}Arc`);
    if (arc) {
      arc.dataset.baseColor = col;
      arc.setAttribute("stroke", col);
    }
  }
  updateCarGauge("gPrev", 68, "68%");

  if (lastStats) {
    renderStats(lastStats);
  }
}

function restartStatsTimer() {
  if (statsTimer) clearInterval(statsTimer);
  statsTimer = setInterval(() => {
    refreshStats();
    if (currentView === "taskmanager" && !tmPaused) {
      loadTaskManager();
    }
  }, FAST_REFRESH_MS);
}

let currentView = "overview";
let currentAppTab = "flatpak";
let installedApps = { flatpak: [], brew: [] };
let cleanupItems = [];
let startupItems = [];
let availableLaunchers = [];
let availableDisks = [];
let selectedDiskId = localStorage.getItem("bonjohr_selected_disk") || "";
let activeJobPolls = new Map();
let lastSeenAutoTrimJobId = null;
let pendingConfirm = null;
let overviewProcSort = "ram";
let tmData = { apps: [], processes: [], summary: {} };
let tmSortKey = "cpu_pct";
let tmSortDir = "desc";
let tmFilter = "apps";
let tmPaused = false;

function fmtBytes(bytes) {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return `${val.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-Bonjohr-Token": TOKEN,
      ...(options.headers || {}),
    },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function toast(msg, kind = "info") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  document.getElementById("toasts").appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

function openConfirm({ title, desc, cmd, note = "", confirmLabel = "Run Action", onConfirm }) {
  document.getElementById("modalTitle").textContent = title;
  document.getElementById("modalDesc").textContent = desc;
  document.getElementById("modalCmd").textContent = cmd;
  const noteEl = document.getElementById("modalNote");
  if (note) {
    noteEl.textContent = note;
    noteEl.classList.remove("hidden");
  } else {
    noteEl.classList.add("hidden");
  }
  document.getElementById("modalConfirm").textContent = confirmLabel;
  pendingConfirm = onConfirm;
  document.getElementById("confirmModal").classList.remove("hidden");
}

function closeConfirm() {
  document.getElementById("confirmModal").classList.add("hidden");
  pendingConfirm = null;
}

function updateConsole(title, status = "Running") {
  document.getElementById("consoleTitle").textContent = title;
  document.getElementById("consoleStatus").textContent = status;
}

function syncActivityDot() {
  const btn = document.getElementById("btnToggleConsole");
  if (btn) btn.classList.toggle("running", activeJobPolls.size > 0);
}

function pollJob(jobId, onDone) {
  if (activeJobPolls.has(jobId)) return;
  const body = document.getElementById("consoleBody");
  const statusEl = document.getElementById("consoleStatus");

  const tick = async () => {
    try {
      const job = await api(`/api/jobs/${jobId}`);
      updateConsole(job.title, job.status === "running" ? "Running…" : job.status === "done" ? "Done" : "Failed");
      statusEl.className = `chip ${job.status === "done" ? "emerald-chip" : ""}`;
      body.textContent = job.logs.join("\n");
      body.scrollTop = body.scrollHeight;
      if (job.status !== "running") {
        const timer = activeJobPolls.get(jobId);
        if (timer) clearInterval(timer);
        activeJobPolls.delete(jobId);
        syncActivityDot();
        if (job.status === "done") toast(`${job.title} completed.`, "ok");
        else toast(`${job.title} finished with errors.`, "err");
        if (onDone) onDone(job);
      }
    } catch (err) {
      const timer = activeJobPolls.get(jobId);
      if (timer) clearInterval(timer);
      activeJobPolls.delete(jobId);
      syncActivityDot();
      toast(err.message, "err");
    }
  };
  const timer = setInterval(tick, 600);
  activeJobPolls.set(jobId, timer);
  syncActivityDot();
  tick();
}

function switchView(view) {
  currentView = view;
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  document.querySelectorAll(".view").forEach((s) => s.classList.toggle("active", s.id === `view-${view}`));
  const [title, sub] = VIEW_META[view] || [view, ""];
  document.getElementById("viewTitle").textContent = title;
  document.getElementById("viewSubtitle").textContent = sub;
  api("/api/discord/activity", { method: "POST", body: JSON.stringify({ label: title }) }).catch(() => {});

  if (view === "cleanup" && cleanupItems.length === 0) loadCleanup();
  if (view === "storage") loadStorageAnalyze();
  if (view === "boost") {
    loadGameModeApps();
    loadDnsStatus();
  }
  if (view === "apps" && installedApps.flatpak.length === 0 && installedApps.brew.length === 0) loadApps();
  if (view === "taskmanager") loadTaskManager();
  if (view === "startup") loadStartupApps();
  if (view === "tweaks") {
    loadTweaks();
    loadHealth();
  }
  if (view === "settings") {
    loadAppSettings();
    loadDiscordStatus();
  }
}

function renderDiskCard(disks) {
  availableDisks = Array.isArray(disks) ? disks : [];
  if (!availableDisks.length) return;

  const sel = document.getElementById("diskSelect");
  const sig = availableDisks.map((d) => d.id).join("|");
  if (sel.dataset.sig !== sig) {
    sel.innerHTML = availableDisks
      .map((d) => `<option value="${escapeHtml(d.id)}">${escapeHtml(d.name)} · ${escapeHtml(d.kind)}</option>`)
      .join("");
    sel.dataset.sig = sig;
  }

  let active = availableDisks.find((d) => d.id === selectedDiskId) || availableDisks[0];
  selectedDiskId = active.id;
  if (sel.value !== active.id) sel.value = active.id;

  document.getElementById("diskLabel").textContent = `Storage (${active.kind})`;
  document.getElementById("statDisk").textContent = `${active.used_pct.toFixed(1)}%`;
  document.getElementById("barDisk").style.width = `${active.used_pct}%`;
  updateCarGauge("gDisk", active.used_pct, `${active.used_pct.toFixed(1)}%`);
  const modelText = active.model ? ` · ${active.model}` : "";
  document.getElementById("metaDisk").textContent = `${fmtBytes(active.free)} free of ${fmtBytes(active.total)}${modelText}`;
}

function renderOverviewProcs(s) {
  const tbody = document.getElementById("procBody");
  if (!tbody || !s) return;
  let rows = s.top_processes || [];
  if (overviewProcSort === "cpu") rows = s.top_cpu || rows;
  if (overviewProcSort === "gpu") rows = s.top_gpu || [];
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted">${overviewProcSort === "gpu" ? "No active GPU apps detected." : "No apps found."}</td></tr>`;
    return;
  }
  tbody.innerHTML = rows
    .map(
      (p) => `<tr>
        <td><strong>${escapeHtml(p.name)}</strong>${p.proc_count > 1 ? ` <span class="muted" style="font-size:11px">(${p.proc_count})</span>` : ""}</td>
        <td class="mono">${Number(p.cpu_pct || 0).toFixed(1)}%</td>
        <td class="mono">${p.gpu_pct > 0 ? `<span class="gpu-tag">${p.gpu_pct}%</span>` : "—"}</td>
        <td class="mono">${Number(p.rss_mb || 0).toFixed(1)} MB</td>
        <td class="mono">${p.vram_mb > 0 ? `${p.vram_mb} MB` : "—"}</td>
      </tr>`
    )
    .join("");
}

function renderStats(s) {
  lastStats = s;
  document.getElementById("statCpu").textContent = `${s.cpu_pct.toFixed(1)}%`;
  document.getElementById("barCpu").style.width = `${s.cpu_pct}%`;
  updateCarGauge("gCpu", s.cpu_pct, `${s.cpu_pct.toFixed(1)}%`);
  document.getElementById("metaCpu").textContent = `Load: ${s.load_avg.join(" · ")} (${s.cpu_cores} threads)`;

  const m = s.memory;
  document.getElementById("statRam").textContent = `${m.used_pct.toFixed(1)}%`;
  document.getElementById("barRam").style.width = `${m.used_pct}%`;
  updateCarGauge("gRam", m.used_pct, `${m.used_pct.toFixed(1)}%`);
  document.getElementById("metaRam").textContent = `${fmtBytes(m.used)} / ${fmtBytes(m.total)}`;

  // Boost view stack
  document.getElementById("ramTotalChip").textContent = `${fmtBytes(m.total)} Total`;
  const cacheTotal = m.cached + m.buffers;
  const usedOnlyPct = m.total ? (Math.max(0, m.used) / m.total) * 100 : 0;
  const cachePct = m.total ? Math.min(100 - usedOnlyPct, (cacheTotal / m.total) * 100) : 0;
  document.getElementById("segUsed").style.width = `${usedOnlyPct.toFixed(1)}%`;
  document.getElementById("segCache").style.width = `${cachePct.toFixed(1)}%`;
  document.getElementById("segFree").style.width = `${Math.max(0, 100 - usedOnlyPct - cachePct).toFixed(1)}%`;
  document.getElementById("memUsedLbl").textContent = fmtBytes(m.used);
  document.getElementById("memCacheLbl").textContent = fmtBytes(cacheTotal);
  document.getElementById("memAvailLbl").textContent = fmtBytes(m.available);
  document.getElementById("memSwapLbl").textContent = `${fmtBytes(m.swap_used)} / ${fmtBytes(m.swap_total)}`;

  if (s.gpu) {
    document.getElementById("statGpu").textContent = `${s.gpu.util_pct}%`;
    document.getElementById("barGpu").style.width = `${s.gpu.util_pct}%`;
    updateCarGauge("gGpu", s.gpu.util_pct, `${s.gpu.util_pct}%`);
    document.getElementById("metaGpu").textContent = `${fmtTemp(s.gpu.temp_c)} · ${s.gpu.vram_used_mb} / ${s.gpu.vram_total_mb} MB VRAM`;
    document.getElementById("gpuDriverChip").textContent = `Driver ${s.gpu.driver}`;
    document.getElementById("gpuName").textContent = s.gpu.name;
    document.getElementById("gpuTemp").textContent = fmtTemp(s.gpu.temp_c);
    document.getElementById("gpuVram").textContent = `${s.gpu.vram_used_mb} / ${s.gpu.vram_total_mb} MB (${s.gpu.vram_pct}%)`;
    document.getElementById("gpuPower").textContent = `${s.gpu.power_w}W / ${s.gpu.power_limit_w}W`;
  } else {
    document.getElementById("statGpu").textContent = "N/A";
    updateCarGauge("gGpu", 0, "N/A");
    document.getElementById("metaGpu").textContent = "No NVIDIA GPU detected";
  }

  renderDiskCard(s.disks || (s.disk ? [s.disk] : []));

  document.getElementById("sysUptime").textContent = s.uptime;
  document.getElementById("sysHost").textContent = s.system.hostname;

  const sbEl = document.getElementById("badgeSb");
  const sbEnabled = s.secure_boot.toLowerCase().includes("enabled");
  sbEl.textContent = sbEnabled ? "Secure Boot: ON" : "Secure Boot: OFF";
  sbEl.className = `badge ${sbEnabled ? "ok" : "warn"}`;

  renderOverviewProcs(s);

  if (lastSeenAutoTrimJobId === null) {
    lastSeenAutoTrimJobId = s.auto_trim_job_id || "";
  } else if (s.auto_trim_job_id && s.auto_trim_job_id !== lastSeenAutoTrimJobId) {
    lastSeenAutoTrimJobId = s.auto_trim_job_id;
    toast("Auto RAM Trim triggered — check Activity Log.", "info");
    pollJob(s.auto_trim_job_id, () => {
      refreshStats();
      if (currentView === "settings") loadAppSettings();
    });
  }
}

async function refreshStats() {
  try {
    const s = await api("/api/stats");
    renderStats(s);
  } catch (err) {
    // quiet retry on transient load
  }
}

async function loadCleanup() {
  const list = document.getElementById("cleanupList");
  list.innerHTML = `<div class="muted">Scanning safe cache locations…</div>`;
  try {
    const data = await api("/api/cleanup/scan");
    cleanupItems = data.items;
    list.innerHTML = cleanupItems
      .map(
        (item) => `<label class="cleanup-item">
          <input type="checkbox" data-cid="${item.id}" ${item.default ? "checked" : ""} />
          <div class="cleanup-body">
            <div class="cleanup-title">
              ${escapeHtml(item.name)}
              ${item.needs_admin ? `<span class="chip">Admin prompt</span>` : ""}
              ${!item.safe ? `<span class="chip" style="color:#fcd34d">Optional</span>` : ""}
            </div>
            <div class="cleanup-desc">${escapeHtml(item.desc)}</div>
          </div>
          <div class="cleanup-size">${escapeHtml(item.size_human)}</div>
        </label>`
      )
      .join("");
  } catch (err) {
    list.innerHTML = `<div class="muted">Failed to scan: ${escapeHtml(err.message)}</div>`;
  }
}

function runSelectedCleanup() {
  const selected = [...document.querySelectorAll("#cleanupList input:checked")].map((el) => el.dataset.cid);
  if (!selected.length) {
    toast("Select at least one cleanup item first.", "err");
    return;
  }
  const chosen = cleanupItems.filter((x) => selected.includes(x.id));
  const needsAdmin = chosen.some((x) => x.needs_admin);
  openConfirm({
    title: "Run Temp & Cache Cleanup",
    desc: `This will clean ${chosen.length} selected item(s): ${chosen.map((x) => x.name).join(", ")}.`,
    cmd: chosen.map((x) => `• ${x.name}`).join("\n"),
    note: needsAdmin ? "Includes systemd journal cleanup — PolicyKit will prompt for your admin password." : "",
    confirmLabel: "Clean Now",
    onConfirm: async () => {
      const res = await api("/api/cleanup/run", { method: "POST", body: JSON.stringify({ targets: selected }) });
      pollJob(res.job_id, () => loadCleanup());
    },
  });
}

async function loadApps() {
  const body = document.getElementById("appsBody");
  body.innerHTML = `<tr><td colspan="5" class="muted">Loading installed packages…</td></tr>`;
  try {
    installedApps = await api("/api/apps");
    document.getElementById("countFlatpak").textContent = installedApps.flatpak.length;
    document.getElementById("countBrew").textContent = installedApps.brew.length;
    renderApps();
  } catch (err) {
    body.innerHTML = `<tr><td colspan="5" class="muted">Error: ${escapeHtml(err.message)}</td></tr>`;
  }
}

function renderApps() {
  const q = document.getElementById("appSearch").value.trim().toLowerCase();
  const rows = (installedApps[currentAppTab] || []).filter(
    (a) => !q || a.name.toLowerCase().includes(q) || a.id.toLowerCase().includes(q)
  );
  const body = document.getElementById("appsBody");
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="5" class="muted">No matching packages found.</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map(
      (a) => `<tr>
        <td><strong>${escapeHtml(a.name)}</strong></td>
        <td class="mono">${escapeHtml(a.id)}</td>
        <td class="mono">${escapeHtml(a.version || "—")}</td>
        <td><span class="chip">${escapeHtml(a.origin || a.manager)}</span></td>
        <td style="text-align:right">
          <button class="btn-danger" data-rm-mgr="${a.manager}" data-rm-id="${escapeHtml(a.id)}" data-rm-name="${escapeHtml(a.name)}">Remove</button>
        </td>
      </tr>`
    )
    .join("");
}

async function checkUpdates() {
  document.getElementById("updFlatpakList").innerHTML = `<span class="muted">Checking…</span>`;
  document.getElementById("updBrewList").innerHTML = `<span class="muted">Checking…</span>`;
  document.getElementById("updOsList").innerHTML = `<span class="muted">Checking…</span>`;
  try {
    const data = await api("/api/updates/check");
    document.getElementById("updFlatpakCount").textContent = `${data.flatpak.length} updates`;
    document.getElementById("updFlatpakList").innerHTML = data.flatpak.length
      ? data.flatpak
          .map((u) => `<div class="update-row"><strong>${escapeHtml(u.name)}</strong><span class="mono">${escapeHtml(u.version)}</span></div>`)
          .join("")
      : `<span class="muted">${escapeHtml(data.flatpak_error || "All Flatpak apps are up to date.")}</span>`;

    document.getElementById("updBrewCount").textContent = `${data.brew.length} updates`;
    document.getElementById("updBrewList").innerHTML = data.brew.length
      ? data.brew
          .map((u) => `<div class="update-row"><strong>${escapeHtml(u.name)}</strong><span class="mono">${escapeHtml(u.current)} → ${escapeHtml(u.latest)}</span></div>`)
          .join("")
      : `<span class="muted">${escapeHtml(data.brew_error || "All Homebrew formulae are up to date.")}</span>`;

    document.getElementById("updOsBadge").textContent = data.system_has_update ? "1 update" : "0 updates";
    document.getElementById("updOsBadge").className = `chip ${data.system_has_update ? "emerald-chip" : ""}`;
    const osList = document.getElementById("updOsList");
    if (data.system_has_update) {
      const verMatch = (data.system_check || "").match(/Version:\s*([^\n]+)/i);
      const ver = verMatch ? verMatch[1].trim() : "New image";
      osList.innerHTML = `<div class="update-row"><strong>Bazzite OS</strong><span class="mono">${escapeHtml(ver)}</span></div>`;
    } else {
      osList.innerHTML = `<span class="muted">Bazzite OS is up to date.</span>`;
    }
  } catch (err) {
    toast(`Update check failed: ${err.message}`, "err");
  }
}

async function loadTweaks() {
  try {
    const t = await api("/api/tweaks");
    const activeMatch = (t.profiles || []).find((p) => p.id === t.active_profile);
    document.getElementById("tweaksActiveProfile").textContent = `Active: ${activeMatch ? activeMatch.name : t.active_profile}`;
    document.getElementById("profileGrid").innerHTML = t.profiles
      .map(
        (p) => `<button class="profile-card ${t.active_profile === p.id ? "active" : ""}" data-profile="${p.id}">
          <strong>${escapeHtml(p.name)}</strong>
          <span>${escapeHtml(p.desc)}</span>
        </button>`
      )
      .join("");
  } catch (err) {
    toast(`Failed to load profiles: ${err.message}`, "err");
  }
}

async function loadHealth() {
  try {
    const h = await api("/api/health");
    document.getElementById("hlSb").textContent = h.secure_boot;
    document.getElementById("hlMok").textContent = h.ublue_mok_enrolled ? "Enrolled ✓" : "Not Enrolled";
    document.getElementById("hlMok").style.color = h.ublue_mok_enrolled ? "#10b981" : "#fbbf24";
    document.getElementById("hlSwap").textContent = h.swappiness;
    document.getElementById("hlDirty").textContent = h.dirty_ratio;
    document.getElementById("hlVfs").textContent = h.vfs_cache_pressure;
    document.getElementById("hlShader").textContent = h.steam_shader_human;
    document.getElementById("hlFailed").textContent = h.failed_services;
    document.getElementById("hlOstree").textContent = h.rpm_ostree;
  } catch (err) {
    toast(`Health check failed: ${err.message}`, "err");
  }
}

// Wire events
document.querySelectorAll(".nav-item").forEach((btn) =>
  btn.addEventListener("click", () => switchView(btn.dataset.view))
);
document.querySelectorAll("[data-nav]").forEach((btn) =>
  btn.addEventListener("click", () => switchView(btn.dataset.nav))
);

document.getElementById("overviewSortTabs").addEventListener("click", (e) => {
  const tab = e.target.closest("[data-ov-sort]");
  if (!tab) return;
  overviewProcSort = tab.dataset.ovSort;
  document.querySelectorAll("#overviewSortTabs .tab").forEach((t) => t.classList.toggle("active", t === tab));
  if (lastStats) renderOverviewProcs(lastStats);
});

async function loadTaskManager() {
  try {
    tmData = await api("/api/processes");
    renderTaskManager();
  } catch (err) {
    const body = document.getElementById("tmBody");
    if (body) body.innerHTML = `<tr><td colspan="8" class="muted">Failed to load processes: ${escapeHtml(err.message)}</td></tr>`;
  }
}

function renderTaskManager() {
  const sum = tmData.summary || {};
  const isGrouped = tmFilter === "apps" || tmFilter === "gpu";
  const lbl = document.getElementById("tmTotalLabel");
  if (lbl) lbl.textContent = isGrouped ? "Running Apps" : "Total Processes";
  document.getElementById("tmTotalProcs").textContent = isGrouped ? (sum.total_apps ?? "—") : (sum.total_procs ?? "—");
  document.getElementById("tmGpuProcs").textContent = sum.gpu_apps ?? sum.gpu_procs ?? "—";
  document.getElementById("tmGpuUtil").textContent = `${sum.gpu_util_pct ?? 0}%`;
  document.getElementById("tmVram").textContent = `${sum.gpu_vram_used_mb ?? 0} / ${sum.gpu_vram_total_mb ?? 0} MB`;

  const colFirst = document.getElementById("tmColFirst");
  const colName = document.getElementById("tmColName");
  if (colFirst) {
    colFirst.style.display = isGrouped ? "none" : "";
    colFirst.textContent = "PID";
    colFirst.dataset.tmSort = "pid";
  }
  if (colName) colName.textContent = isGrouped ? "App" : "Process";

  const q = document.getElementById("tmSearch").value.trim().toLowerCase();
  let rows = (isGrouped ? (tmData.apps || []) : (tmData.processes || [])).slice();
  if (tmFilter === "gpu") {
    rows = rows.filter((p) => p.gpu_pct > 0 || p.vram_mb > 0);
  }
  if (q) {
    rows = rows.filter((p) => String(p.name).toLowerCase().includes(q) || (!isGrouped && String(p.pid).includes(q)));
  }

  const mult = tmSortDir === "asc" ? 1 : -1;
  rows.sort((a, b) => {
    const va = a[tmSortKey];
    const vb = b[tmSortKey];
    if (tmSortKey === "name") return String(va).localeCompare(String(vb)) * mult;
    return (Number(va || 0) - Number(vb || 0)) * mult;
  });

  document.querySelectorAll(".tm-table th.sortable").forEach((th) => {
    const active = th.dataset.tmSort === tmSortKey;
    th.classList.toggle("active-sort", active);
    th.classList.toggle("asc", active && tmSortDir === "asc");
    th.classList.toggle("desc", active && tmSortDir === "desc");
  });

  const body = document.getElementById("tmBody");
  const colCount = isGrouped ? 6 : 7;
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="${colCount}" class="muted">${isGrouped ? "No matching apps found." : "No matching processes found."}</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map((p) => {
      const cpuW = Math.min(100, Number(p.cpu_pct || 0));
      const gpuW = Math.min(100, Number(p.gpu_pct || 0));
      const pidsAttr = Array.isArray(p.pids) ? p.pids.join(",") : String(p.pid);
      const actionCell = p.can_stop
        ? `<button class="btn-danger btn-xs" data-kill-pids="${escapeHtml(pidsAttr)}" data-kill-pid="${p.pid}" data-kill-name="${escapeHtml(p.name)}" data-kill-grouped="${isGrouped ? "1" : "0"}">Force Stop</button>`
        : `<span class="muted" style="font-size:11px">—</span>`;
      const pidCell = isGrouped ? "" : `<td class="mono">${p.pid}</td>`;
      return `<tr>
        ${pidCell}
        <td><strong>${escapeHtml(p.name)}</strong></td>
        <td class="mono"><span class="cell-meter"><span class="cell-bar cpu"><i style="width:${cpuW.toFixed(0)}%"></i></span>${Number(p.cpu_pct || 0).toFixed(1)}%</span></td>
        <td class="mono">${p.gpu_pct > 0 ? `<span class="cell-meter"><span class="cell-bar gpu"><i style="width:${gpuW.toFixed(0)}%"></i></span>${p.gpu_pct}%</span>` : "—"}</td>
        <td class="mono">${Number(p.rss_mb || 0).toFixed(1)} MB</td>
        <td class="mono">${p.vram_mb > 0 ? `<span class="gpu-tag">${p.vram_mb} MB</span>` : "—"}</td>
        <td style="text-align:right">${actionCell}</td>
      </tr>`;
    })
    .join("");
}

document.getElementById("tmBody").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-kill-pid]");
  if (!btn) return;
  const name = btn.dataset.killName || `App`;
  const isGrouped = btn.dataset.killGrouped === "1";
  const pids = (btn.dataset.killPids || String(btn.dataset.killPid))
    .split(",")
    .map((x) => Number(x.trim()))
    .filter((n) => Number.isFinite(n) && n > 0);
  const isWin = window.__platformMeta?.platform === "windows";
  const cmd = isGrouped && pids.length > 1
    ? (isWin ? `taskkill /F (${pids.length} processes)` : `kill -9 ${pids.join(" ")}`)
    : (isWin ? `taskkill /PID ${pids[0]} /F` : `kill -9 ${pids[0]}`);
  openConfirm({
    title: `Force Stop ${name}?`,
    desc: isGrouped && pids.length > 1
      ? `Immediately closes all ${pids.length} processes belonging to ${name}. Unsaved work may be lost.`
      : `Immediately terminates ${name} (PID ${pids[0]}). Unsaved work may be lost.`,
    cmd,
    confirmLabel: "Force Stop",
    onConfirm: async () => {
      const payload = isGrouped ? { pids, label: name, force: true } : { pid: pids[0], force: true };
      const res = await api("/api/processes/kill", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      toast(res.message || `Stopped ${name}.`, "ok");
      loadTaskManager();
    },
  });
});

document.getElementById("tmFilterTabs").addEventListener("click", (e) => {
  const tab = e.target.closest("[data-tm-filter]");
  if (!tab) return;
  tmFilter = tab.dataset.tmFilter;
  document.querySelectorAll("#tmFilterTabs .tab").forEach((t) => t.classList.toggle("active", t === tab));
  renderTaskManager();
});
document.getElementById("tmSearch").addEventListener("input", renderTaskManager);
document.getElementById("btnTmRefresh").addEventListener("click", loadTaskManager);
document.getElementById("btnTmPause").addEventListener("click", (e) => {
  tmPaused = !tmPaused;
  e.target.textContent = tmPaused ? "Resume" : "Pause";
  toast(tmPaused ? "Task Manager paused." : "Task Manager resumed.", "info");
});
document.querySelectorAll(".tm-table th.sortable").forEach((th) => {
  th.addEventListener("click", () => {
    const key = th.dataset.tmSort;
    if (tmSortKey === key) {
      tmSortDir = tmSortDir === "desc" ? "asc" : "desc";
    } else {
      tmSortKey = key;
      tmSortDir = key === "name" || key === "pid" ? "asc" : "desc";
    }
    renderTaskManager();
  });
});

document.getElementById("modalCancel").addEventListener("click", closeConfirm);
document.getElementById("confirmModal").addEventListener("click", (e) => {
  if (e.target.id === "confirmModal") closeConfirm();
});
document.getElementById("modalConfirm").addEventListener("click", async () => {
  const fn = pendingConfirm;
  closeConfirm();
  if (fn) {
    try {
      await fn();
    } catch (err) {
      toast(err.message, "err");
    }
  }
});

document.getElementById("btnToggleConsole").addEventListener("click", () =>
  document.getElementById("consoleDrawer").classList.toggle("open")
);
document.getElementById("btnCloseConsole").addEventListener("click", () =>
  document.getElementById("consoleDrawer").classList.remove("open")
);
document.getElementById("btnClearConsole").addEventListener("click", () => {
  document.getElementById("consoleBody").textContent = "Ready.";
});

document.getElementById("diskSelect").addEventListener("change", (e) => {
  selectedDiskId = e.target.value;
  localStorage.setItem("bonjohr_selected_disk", selectedDiskId);
  renderDiskCard(availableDisks);
});

document.getElementById("btnScanCleanup").addEventListener("click", loadCleanup);
document.getElementById("btnRunCleanup").addEventListener("click", runSelectedCleanup);
document.getElementById("btnRefreshApps").addEventListener("click", loadApps);
document.getElementById("appSearch").addEventListener("input", renderApps);
document.getElementById("btnRefreshHealth").addEventListener("click", () => {
  loadTweaks();
  loadHealth();
});
document.getElementById("btnCheckUpdates").addEventListener("click", checkUpdates);

document.querySelectorAll(".tab").forEach((tab) =>
  tab.addEventListener("click", () => {
    currentAppTab = tab.dataset.appTab;
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
    renderApps();
  })
);

let drState = null;

function syncDrConfirmLabel() {
  const deep = document.getElementById("drDeepToggle").checked;
  const section = document.getElementById("drLeftoversSection");
  const btn = document.getElementById("drConfirm");
  const checked = [...document.querySelectorAll("#drList input[type=checkbox]:checked")].length;
  if (section) section.classList.toggle("hidden", !deep);
  if (btn) btn.textContent = deep && checked > 0 ? `Uninstall & Clean (${checked})` : (deep ? "Deep Uninstall" : "Uninstall Only");
  if (drState) {
    const isWin = window.__platformMeta?.platform === "windows";
    const base = isWin
      ? (drState.manager === "flatpak" ? `winget uninstall --id ${drState.id}` : `choco uninstall ${drState.id} -y`)
      : (drState.manager === "flatpak" ? `flatpak uninstall -y ${deep ? "--delete-data " : ""}${drState.id}` : `brew uninstall ${drState.id}`);
    document.getElementById("drCmd").textContent = deep && checked > 0 ? `${base}\n+ remove ${checked} leftover item(s)` : base;
  }
}

function closeDeepRemove() {
  document.getElementById("deepRemoveModal").classList.add("hidden");
  drState = null;
}

document.getElementById("drClose").addEventListener("click", closeDeepRemove);
document.getElementById("drCancel").addEventListener("click", closeDeepRemove);
document.getElementById("deepRemoveModal").addEventListener("click", (e) => {
  if (e.target.id === "deepRemoveModal") closeDeepRemove();
});
document.getElementById("drDeepToggle").addEventListener("change", syncDrConfirmLabel);
document.getElementById("drSelectAll").addEventListener("click", () => {
  document.querySelectorAll("#drList input[type=checkbox]").forEach((c) => { c.checked = true; });
  syncDrConfirmLabel();
});
document.getElementById("drSelectNone").addEventListener("click", () => {
  document.querySelectorAll("#drList input[type=checkbox]").forEach((c) => { c.checked = false; });
  syncDrConfirmLabel();
});
document.getElementById("drList").addEventListener("change", syncDrConfirmLabel);
document.getElementById("drConfirm").addEventListener("click", async () => {
  if (!drState) return;
  const { manager, id, name } = drState;
  const deep = document.getElementById("drDeepToggle").checked;
  const leftover_paths = deep
    ? [...document.querySelectorAll("#drList input[type=checkbox]:checked")].map((c) => c.dataset.lp)
    : [];
  closeDeepRemove();
  try {
    const res = await api("/api/apps/remove", {
      method: "POST",
      body: JSON.stringify({ manager, id, name, deep, leftover_paths }),
    });
    pollJob(res.job_id, () => loadApps());
  } catch (err) {
    toast(err.message, "err");
  }
});

document.getElementById("appsBody").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-rm-id]");
  if (!btn) return;
  const { rmMgr, rmId, rmName } = btn.dataset;
  drState = { manager: rmMgr, id: rmId, name: rmName, items: [] };
  document.getElementById("drTitle").textContent = `Deep Uninstall ${rmName}`;
  document.getElementById("drDesc").textContent = `Remove ${rmId} and scan leftover configs, caches, data & shortcuts.`;
  document.getElementById("drDeepToggle").checked = true;
  document.getElementById("drTotalChip").textContent = "Scanning leftovers…";
  document.getElementById("drList").innerHTML = `<div class="muted">Scanning for leftover files, configs &amp; caches…</div>`;
  document.getElementById("deepRemoveModal").classList.remove("hidden");
  syncDrConfirmLabel();

  try {
    const data = await api("/api/apps/leftovers", {
      method: "POST",
      body: JSON.stringify({ manager: rmMgr, id: rmId, name: rmName }),
    });
    if (!drState || drState.id !== rmId) return;
    drState.items = data.items || [];
    const chip = document.getElementById("drTotalChip");
    if (!drState.items.length) {
      chip.textContent = "No extra leftovers found";
      document.getElementById("drList").innerHTML = `<div class="muted">No extra leftover folders found (uninstall will still run cleanly).</div>`;
    } else {
      chip.textContent = `${drState.items.length} leftover(s) · ${data.total_human}`;
      document.getElementById("drList").innerHTML = drState.items
        .map(
          (item) => `<label class="dr-item">
            <input type="checkbox" data-lp="${escapeHtml(item.path)}" ${item.default ? "checked" : ""} />
            <div class="dr-item-body">
              <div class="dr-path" title="${escapeHtml(item.path)}"><span class="dr-kind">${escapeHtml(item.kind)}</span>${escapeHtml(item.path)}</div>
              ${item.warning ? `<div class="dr-warn">⚠ ${escapeHtml(item.warning)}</div>` : ""}
            </div>
            <span class="dr-size">${escapeHtml(item.size_human)}</span>
          </label>`
        )
        .join("");
    }
    syncDrConfirmLabel();
  } catch (err) {
    document.getElementById("drTotalChip").textContent = "Scan error";
    document.getElementById("drList").innerHTML = `<div class="muted">Leftover scan failed: ${escapeHtml(err.message)}</div>`;
  }
});

document.querySelectorAll("[data-boost]").forEach((btn) =>
  btn.addEventListener("click", () => {
    const action = btn.dataset.boost;
    const pm = window.__platformMeta;
    const isWin = pm && pm.platform === "windows";
    const cfg = {
      drop_caches: {
        title: isWin ? pm.trim_title : "Trim Page Cache",
        desc: isWin ? pm.trim_desc : "Drops reclaimable Linux disk caches and buffers so reported free memory increases.",
        cmd: isWin ? pm.trim_cmd : "pkexec sh -c 'sync && echo 3 > /proc/sys/vm/drop_caches'",
        note: isWin ? pm.trim_note : "PolicyKit will ask for your password. Apps stay open.",
      },
      flush_dns: {
        title: "Flush DNS Cache",
        desc: isWin ? "Clears the Windows DNS resolver cache." : "Clears cached DNS entries in systemd-resolved.",
        cmd: isWin ? pm.flush_cmd : "resolvectl flush-caches",
        note: isWin ? "Safe and instant." : "May prompt for admin permission if required by system policy.",
      },
      fstrim: {
        title: isWin ? "Run SSD ReTrim" : "Run SSD TRIM",
        desc: isWin ? "Runs Optimize-Volume -ReTrim on drive C:." : "Discards unused blocks on mounted SSD filesystems to maintain write speed.",
        cmd: isWin ? pm.fstrim_cmd : "pkexec fstrim -av",
        note: isWin ? "May require running as Administrator." : "PolicyKit will ask for your password. Safe to run periodically.",
      },
    }[action];
    openConfirm({
      ...cfg,
      onConfirm: async () => {
        const res = await api("/api/boost/action", { method: "POST", body: JSON.stringify({ action }) });
        pollJob(res.job_id, () => refreshStats());
      },
    });
  })
);

function runUpdateCard(target, btnId, badgeId, listId, label) {
  const btn = document.getElementById(btnId);
  const badge = document.getElementById(badgeId);
  const list = document.getElementById(listId);
  btn.disabled = true;
  badge.textContent = "Updating…";
  badge.className = "chip";
  list.innerHTML = `<span class="muted">Updating ${escapeHtml(label)} in the background… (check Activity Log for live progress)</span>`;
  api("/api/updates/run", { method: "POST", body: JSON.stringify({ target }) })
    .then((res) => {
      pollJob(res.job_id, (job) => {
        btn.disabled = false;
        if (job.status === "done") {
          if (target === "system") {
            const joined = (job.logs || []).join("\n").toLowerCase();
            const needsReboot = joined.includes("queued for next boot") || joined.includes("systemctl reboot");
            badge.textContent = needsReboot ? "Reboot ready" : "Up to date";
            badge.className = "chip emerald-chip";
            list.innerHTML = needsReboot
              ? `<div class="update-row"><strong>Bazzite OS</strong><span class="mono">Reboot to apply update</span></div>`
              : `<span class="muted">Bazzite OS is up to date.</span>`;
          } else {
            badge.textContent = "Up to date";
            badge.className = "chip emerald-chip";
            list.innerHTML = `<span class="muted">${escapeHtml(label)} updated successfully.</span>`;
            checkUpdates();
          }
        } else {
          badge.textContent = "Error";
          badge.className = "chip";
          list.innerHTML = `<span class="muted">Update failed. Check Activity Log for details.</span>`;
        }
      });
    })
    .catch((err) => {
      btn.disabled = false;
      badge.textContent = "Error";
      toast(err.message, "err");
    });
}

document.getElementById("btnUpdateFlatpak").addEventListener("click", () => {
  runUpdateCard("flatpak", "btnUpdateFlatpak", "updFlatpakCount", "updFlatpakList", "Flatpak Apps");
});

document.getElementById("btnUpdateBrew").addEventListener("click", () => {
  runUpdateCard("brew", "btnUpdateBrew", "updBrewCount", "updBrewList", "Homebrew");
});

document.getElementById("btnUpdateSystem").addEventListener("click", () => {
  runUpdateCard("system", "btnUpdateSystem", "updOsBadge", "updOsList", "Bazzite OS");
});

document.getElementById("profileGrid").addEventListener("click", (e) => {
  const card = e.target.closest("[data-profile]");
  if (!card) return;
  const profile = card.dataset.profile;
  openConfirm({
    title: "Switch Power Profile",
    desc: `Applies the Bazzite tuned profile "${profile}".`,
    cmd: `tuned-adm profile ${profile}`,
    note: "May prompt for your admin password if required by PolicyKit.",
    onConfirm: async () => {
      const res = await api("/api/tweaks/power-profile", { method: "POST", body: JSON.stringify({ profile }) });
      pollJob(res.job_id, () => {
        loadTweaks();
        refreshStats();
      });
    },
  });
});

// Custom frameless titlebar controls
document.getElementById("winMin").addEventListener("click", () => {
  api("/api/window/minimize", { method: "POST", body: "{}" }).catch((e) => toast(`Minimize failed: ${e.message}`, "err"));
});
document.getElementById("winMax").addEventListener("click", () => {
  api("/api/window/toggle-maximize", { method: "POST", body: "{}" }).catch((e) => toast(`Maximize failed: ${e.message}`, "err"));
});
document.getElementById("winClose").addEventListener("click", async () => {
  try {
    const res = await api("/api/window/close", { method: "POST", body: "{}" });
    if (res.mode === "tray") {
      toast("Running in system tray.", "info");
      return;
    }
  } catch {}
  window.close();
});

async function loadDiscordStatus() {
  try {
    const d = await api("/api/discord/status");
    document.getElementById("discordEnabled").checked = Boolean(d.enabled);
    document.getElementById("discordShowStats").checked = Boolean(d.show_stats);
    document.getElementById("discordClientId").value = d.client_id || "";
    document.getElementById("discordLargeImage").value = d.large_image || "";
    const chip = document.getElementById("discordStatusChip");
    chip.textContent = d.status || "Disabled";
    chip.className = `chip ${d.status === "Connected" ? "emerald-chip" : ""}`;
  } catch {}
}

document.getElementById("btnSaveDiscord").addEventListener("click", async () => {
  try {
    const payload = {
      enabled: document.getElementById("discordEnabled").checked,
      show_stats: document.getElementById("discordShowStats").checked,
      client_id: document.getElementById("discordClientId").value.trim(),
      large_image: document.getElementById("discordLargeImage").value.trim(),
    };
    const res = await api("/api/discord/config", { method: "POST", body: JSON.stringify(payload) });
    const chip = document.getElementById("discordStatusChip");
    chip.textContent = res.status;
    chip.className = `chip ${res.status === "Connected" ? "emerald-chip" : ""}`;
    if (res.enabled && res.status === "Connected") toast("Discord Rich Presence connected!", "ok");
    else if (res.enabled) toast(`Discord status: ${res.status}`, "info");
    else toast("Discord Rich Presence disabled.", "ok");
  } catch (err) {
    toast(`Discord error: ${err.message}`, "err");
  }
});

// Custom frameless titlebar drag — attach to whole titlebar except buttons
function attachWindowDrag(el, mode, ignoreSelector = "") {
  let dragging = false;
  let rafPending = false;

  const onMove = () => {
    if (!dragging || rafPending) return;
    rafPending = true;
    requestAnimationFrame(() => {
      rafPending = false;
      if (!dragging) return;
      api("/api/window/drag-step", { method: "POST", body: "{}" }).catch(() => {});
    });
  };

  const endDrag = () => {
    if (!dragging) return;
    dragging = false;
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", endDrag);
    window.removeEventListener("pointercancel", endDrag);
    api("/api/window/drag-end", { method: "POST", body: "{}" }).catch(() => {});
  };

  el.addEventListener("pointerdown", async (e) => {
    if (e.button !== 0 || e.detail > 1) return;
    if (ignoreSelector && e.target.closest(ignoreSelector)) return;
    e.preventDefault();
    dragging = true;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", endDrag);
    window.addEventListener("pointercancel", endDrag);
    try {
      await api("/api/window/drag-start", { method: "POST", body: JSON.stringify({ mode }) });
    } catch (err) {
      endDrag();
      toast(`Window ${mode === "move" ? "drag" : "resize"} failed: ${err.message}`, "err");
    }
  });
}

const titlebar = document.getElementById("titlebar");
attachWindowDrag(titlebar, "move", ".tb-controls, button");
document.getElementById("tbDrag").addEventListener("dblclick", () => {
  api("/api/window/toggle-maximize", { method: "POST", body: "{}" }).catch((e) => toast(`Maximize failed: ${e.message}`, "err"));
});

attachWindowDrag(document.getElementById("resizeGrip"), "resize_br");

// Settings controls
document.querySelectorAll("[data-set-meter]").forEach((btn) =>
  btn.addEventListener("click", () => {
    settings.meterStyle = btn.dataset.setMeter;
    saveSettings();
    applySettings();
  })
);
document.querySelectorAll("[data-set-theme]").forEach((btn) =>
  btn.addEventListener("click", () => {
    settings.theme = btn.dataset.setTheme;
    saveSettings();
    applySettings();
  })
);
document.getElementById("setCompact").addEventListener("change", (e) => {
  settings.compact = e.target.checked;
  saveSettings();
  applySettings();
});
document.getElementById("setShowQuick").addEventListener("change", (e) => {
  settings.showQuick = e.target.checked;
  saveSettings();
  applySettings();
});
document.getElementById("setShowProcs").addEventListener("change", (e) => {
  settings.showProcs = e.target.checked;
  saveSettings();
  applySettings();
});
document.getElementById("btnResetSettings").addEventListener("click", () => {
  settings = { ...DEFAULT_SETTINGS };
  saveSettings();
  applySettings();
  restartStatsTimer();
  toast("Settings reset to defaults.", "ok");
});

// Startup Apps
async function loadStartupApps() {
  const list = document.getElementById("startupList");
  if (!list) return;
  try {
    const data = await api("/api/startup");
    startupItems = data.items || [];
    const autostartChk = document.getElementById("setAutostart");
    if (autostartChk) autostartChk.checked = Boolean(data.self_enabled);
    document.getElementById("startupCount").textContent = `${startupItems.length} ${startupItems.length === 1 ? "app" : "apps"}`;
    if (!startupItems.length) {
      list.innerHTML = `<div class="muted">No startup apps found in ~/.config/autostart. Click "+ Add App" to add one.</div>`;
      return;
    }
    list.innerHTML = startupItems
      .map(
        (item) => `<div class="startup-item">
          <div class="startup-info">
            <div class="startup-title">
              ${escapeHtml(item.name)}
              ${item.is_self ? `<span class="chip emerald-chip">This app</span>` : ""}
              <span class="chip">${item.enabled ? "Enabled" : "Disabled"}</span>
            </div>
            ${item.comment ? `<div class="startup-desc">${escapeHtml(item.comment)}</div>` : ""}
            <div class="startup-exec">${escapeHtml(item.exec || item.file)}</div>
          </div>
          <div class="startup-actions">
            <label class="switch" title="${item.enabled ? "Disable" : "Enable"} ${escapeHtml(item.name)}">
              <input type="checkbox" data-startup-toggle="${escapeHtml(item.file)}" ${item.enabled ? "checked" : ""} />
              <span class="slider"></span>
            </label>
            <button class="btn-danger" data-startup-remove="${escapeHtml(item.file)}" data-startup-name="${escapeHtml(item.name)}">Remove</button>
          </div>
        </div>`
      )
      .join("");
  } catch (err) {
    list.innerHTML = `<div class="muted">Failed to load startup apps: ${escapeHtml(err.message)}</div>`;
  }
}

document.getElementById("btnRefreshStartup").addEventListener("click", loadStartupApps);

document.getElementById("startupList").addEventListener("change", async (e) => {
  const chk = e.target.closest("[data-startup-toggle]");
  if (!chk) return;
  const file = chk.dataset.startupToggle;
  const enabled = chk.checked;
  try {
    const res = await api("/api/startup/toggle", { method: "POST", body: JSON.stringify({ file, enabled }) });
    const autostartChk = document.getElementById("setAutostart");
    if (autostartChk) autostartChk.checked = Boolean(res.self_enabled);
    toast(`${enabled ? "Enabled" : "Disabled"} ${file}.`, "ok");
    loadStartupApps();
  } catch (err) {
    chk.checked = !enabled;
    toast(`Failed to update startup app: ${err.message}`, "err");
  }
});

document.getElementById("startupList").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-startup-remove]");
  if (!btn) return;
  const file = btn.dataset.startupRemove;
  const name = btn.dataset.startupName;
  openConfirm({
    title: `Remove ${name} from Startup?`,
    desc: `Removes ~/.config/autostart/${file}. The app itself will stay installed.`,
    cmd: `rm ~/.config/autostart/${file}`,
    confirmLabel: "Remove",
    onConfirm: async () => {
      const res = await api("/api/startup/remove", { method: "POST", body: JSON.stringify({ file }) });
      const autostartChk = document.getElementById("setAutostart");
      if (autostartChk) autostartChk.checked = Boolean(res.self_enabled);
      toast(`Removed ${name} from Startup.`, "ok");
      loadStartupApps();
    },
  });
});

function renderAvailableLaunchers() {
  const q = document.getElementById("startupPickerSearch").value.trim().toLowerCase();
  const list = document.getElementById("startupPickerList");
  const filtered = availableLaunchers.filter(
    (a) => !q || a.name.toLowerCase().includes(q) || a.file.toLowerCase().includes(q) || a.comment.toLowerCase().includes(q)
  );
  if (!filtered.length) {
    list.innerHTML = `<div class="muted">No matching apps available to add.</div>`;
    return;
  }
  list.innerHTML = filtered
    .slice(0, 80)
    .map(
      (a) => `<div class="picker-item">
        <div>
          <strong>${escapeHtml(a.name)}</strong>
          <span>${escapeHtml(a.comment || a.file)}</span>
        </div>
        <button class="btn-primary" data-startup-add="${escapeHtml(a.file)}">Add</button>
      </div>`
    )
    .join("");
}

document.getElementById("btnOpenAddStartup").addEventListener("click", async () => {
  document.getElementById("addStartupModal").classList.remove("hidden");
  document.getElementById("startupPickerSearch").value = "";
  document.getElementById("startupPickerList").innerHTML = `<div class="muted">Loading installed applications…</div>`;
  try {
    const data = await api("/api/startup/available");
    availableLaunchers = data.apps || [];
    renderAvailableLaunchers();
  } catch (err) {
    document.getElementById("startupPickerList").innerHTML = `<div class="muted">Error: ${escapeHtml(err.message)}</div>`;
  }
});

document.getElementById("addStartupClose").addEventListener("click", () =>
  document.getElementById("addStartupModal").classList.add("hidden")
);
document.getElementById("addStartupModal").addEventListener("click", (e) => {
  if (e.target.id === "addStartupModal") document.getElementById("addStartupModal").classList.add("hidden");
});
document.getElementById("startupPickerSearch").addEventListener("input", renderAvailableLaunchers);
document.getElementById("startupPickerList").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-startup-add]");
  if (!btn) return;
  const file = btn.dataset.startupAdd;
  btn.disabled = true;
  try {
    await api("/api/startup/add", { method: "POST", body: JSON.stringify({ file }) });
    document.getElementById("addStartupModal").classList.add("hidden");
    toast("Added app to Startup.", "ok");
    loadStartupApps();
  } catch (err) {
    btn.disabled = false;
    toast(`Failed to add app: ${err.message}`, "err");
  }
});

// App Settings: Start on Login, Auto RAM Trim, Program Updates
function updateAutoTrimUi(enabled, threshold, lastTs) {
  const chip = document.getElementById("autoTrimStatusChip");
  const val = document.getElementById("setAutoRamVal");
  const meta = document.getElementById("autoTrimMeta");
  if (val) val.textContent = `${threshold}%`;
  if (chip) {
    chip.textContent = enabled ? `Auto ≥ ${threshold}%` : "Off";
    chip.className = `chip ${enabled ? "emerald-chip" : ""}`;
  }
  if (meta) {
    const lastText = lastTs ? ` · Last run: ${new Date(lastTs * 1000).toLocaleTimeString()}` : "";
    meta.textContent = `Triggers at ${threshold}% RAM usage (5 min cooldown)${lastText}.`;
  }
}

function applyPlatformMeta(meta) {
  if (!meta || meta.platform !== "windows") return;
  window.__platformMeta = meta;
  const setText = (sel, txt) => {
    const el = document.querySelector(sel);
    if (el && txt) el.textContent = txt;
  };
  VIEW_META.overview[1] = meta.overview_sub || VIEW_META.overview[1];
  VIEW_META.boost[1] = meta.boost_sub || VIEW_META.boost[1];
  VIEW_META.tweaks[1] = meta.tweaks_sub || VIEW_META.tweaks[1];
  VIEW_META.startup[1] = meta.startup_sub || VIEW_META.startup[1];
  const sub = document.querySelector(".brand-sub");
  if (sub) {
    const ver = document.getElementById("brandVersion")?.textContent || "v1.2";
    sub.innerHTML = `${escapeHtml(meta.brand_sub || "Windows Optimizer")} · <span id="brandVersion">${escapeHtml(ver)}</span>`;
  }
  const autostartStrong = document.querySelector("#setAutostart")?.closest(".setting-row")?.querySelector("strong");
  const autostartSpan = document.querySelector("#setAutostart")?.closest(".setting-row")?.querySelector("span");
  if (autostartStrong && meta.autostart_label) autostartStrong.textContent = meta.autostart_label;
  if (autostartSpan && meta.autostart_desc) autostartSpan.textContent = meta.autostart_desc;

  // Update center labels
  setText("#btnUpdateFlatpak", meta.upd_btn_1);
  setText("#btnUpdateBrew", meta.upd_btn_2);
  setText("#btnUpdateSystem", meta.upd_btn_3);
  const updCards = document.querySelectorAll("#view-updates .action-card h3");
  if (updCards[0] && meta.upd_title_1) updCards[0].textContent = meta.upd_title_1;
  if (updCards[1] && meta.upd_title_2) updCards[1].textContent = meta.upd_title_2;
  if (updCards[2] && meta.upd_title_3) updCards[2].textContent = meta.upd_title_3;

  // Apps tabs
  const t1 = document.querySelector('[data-app-tab="flatpak"]');
  const t2 = document.querySelector('[data-app-tab="brew"]');
  if (t1 && meta.apps_tab_1) t1.innerHTML = `${escapeHtml(meta.apps_tab_1)} <span id="countFlatpak">0</span>`;
  if (t2 && meta.apps_tab_2) t2.innerHTML = `${escapeHtml(meta.apps_tab_2)} <span id="countBrew">0</span>`;

  // Boost card 1 title/desc
  const trimCard = document.querySelector('[data-boost="drop_caches"]')?.closest(".action-card");
  if (trimCard) {
    const h3 = trimCard.querySelector("h3");
    const p = trimCard.querySelector("p");
    const chip = trimCard.querySelector(".tag-row .chip");
    if (h3 && meta.trim_title) h3.textContent = meta.trim_title;
    if (p && meta.trim_desc) p.textContent = meta.trim_desc;
    if (chip) chip.textContent = "User-level";
  }

  // Hide Linux-only Add App modal button if Windows launcher picker isn't populated
  const addBtn = document.getElementById("btnOpenAddStartup");
  if (addBtn) addBtn.classList.add("hidden");
  const curSub = document.getElementById("viewSubtitle");
  if (curSub && VIEW_META[currentView]) curSub.textContent = VIEW_META[currentView][1];
}

async function loadAppSettings() {
  try {
    const s = await api("/api/settings/app");
    if (s.platform_meta) applyPlatformMeta(s.platform_meta);
    const verLabel = s.app_version_label || "v1.2";
    document.getElementById("brandVersion").textContent = verLabel;
    document.getElementById("appVersionBadge").textContent = verLabel;
    document.getElementById("appUpdateHeadline").textContent = `Bonjohr Optimizer ${verLabel}`;
    document.getElementById("setAutostart").checked = Boolean(s.autostart_enabled);
    const trayChk = document.getElementById("setCloseToTray");
    if (trayChk) trayChk.checked = Boolean(s.close_to_tray);
    document.getElementById("setAutoRamTrim").checked = Boolean(s.auto_ram_trim);
    document.getElementById("setAutoRamThreshold").value = String(s.auto_ram_threshold || 85);
    document.getElementById("setUpdateUrl").value = s.update_url || "";
    const ghChip = document.getElementById("githubStatusChip");
    if (ghChip) {
      if (s.github_repo) {
        ghChip.textContent = `GitHub: ${s.github_repo}`;
        ghChip.className = "chip emerald-chip";
      } else if (s.update_url && s.update_url.includes("api.github.com/repos/")) {
        const m = s.update_url.match(/api\.github\.com\/repos\/([^/]+\/[^/]+)/);
        ghChip.textContent = m ? `GitHub: ${m[1]}` : "GitHub: Linked";
        ghChip.className = "chip emerald-chip";
      } else {
        ghChip.textContent = "GitHub: Not linked";
        ghChip.className = "chip";
      }
    }
    updateAutoTrimUi(Boolean(s.auto_ram_trim), Number(s.auto_ram_threshold || 85), Number(s.last_auto_trim_ts || 0));

    const cl = document.getElementById("appChangelogList");
    if (cl && Array.isArray(s.changelog)) {
      cl.innerHTML = s.changelog.map((line) => `<li>${escapeHtml(line)}</li>`).join("");
    }
  } catch {}
}

document.getElementById("setAutostart").addEventListener("change", async (e) => {
  const enabled = e.target.checked;
  try {
    await api("/api/settings/autostart", { method: "POST", body: JSON.stringify({ enabled }) });
    toast(`Start on Login ${enabled ? "enabled" : "disabled"}.`, "ok");
    if (currentView === "startup") loadStartupApps();
  } catch (err) {
    e.target.checked = !enabled;
    toast(`Failed to update autostart: ${err.message}`, "err");
  }
});

let autoRamSaveTimer = null;
async function saveAutoRamSettings() {
  const enabled = document.getElementById("setAutoRamTrim").checked;
  const threshold = Number(document.getElementById("setAutoRamThreshold").value) || 85;
  try {
    const s = await api("/api/settings/app", {
      method: "POST",
      body: JSON.stringify({ auto_ram_trim: enabled, auto_ram_threshold: threshold }),
    });
    updateAutoTrimUi(Boolean(s.auto_ram_trim), Number(s.auto_ram_threshold), Number(s.last_auto_trim_ts || 0));
  } catch (err) {
    toast(`Failed to save Auto RAM Trim: ${err.message}`, "err");
  }
}

document.getElementById("setAutoRamTrim").addEventListener("change", () => {
  saveAutoRamSettings();
  const enabled = document.getElementById("setAutoRamTrim").checked;
  toast(`Auto RAM Trim ${enabled ? "enabled" : "disabled"}.`, "ok");
});

document.getElementById("setAutoRamThreshold").addEventListener("input", (e) => {
  const thr = Number(e.target.value) || 85;
  updateAutoTrimUi(document.getElementById("setAutoRamTrim").checked, thr, 0);
  if (autoRamSaveTimer) clearTimeout(autoRamSaveTimer);
  autoRamSaveTimer = setTimeout(saveAutoRamSettings, 250);
});

document.getElementById("setUpdateUrl").addEventListener("change", async (e) => {
  const url = e.target.value.trim();
  try {
    const res = await api("/api/settings/app", { method: "POST", body: JSON.stringify({ update_url: url }) });
    e.target.value = res.update_url || "";
    loadAppSettings();
    toast(url ? "Update URL saved." : "Update URL cleared.", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
});

document.getElementById("btnCheckProgramUpdate").addEventListener("click", async () => {
  const btn = document.getElementById("btnCheckProgramUpdate");
  const msg = document.getElementById("appUpdateMsg");
  const badge = document.getElementById("appVersionBadge");
  btn.disabled = true;
  msg.textContent = "Checking for updates…";
  try {
    // Save latest URL input first if changed
    const url = document.getElementById("setUpdateUrl").value.trim();
    await api("/api/settings/app", { method: "POST", body: JSON.stringify({ update_url: url }) });
    const res = await api("/api/app/update-check");
    msg.textContent = res.message || `Version ${res.current_label} installed.`;
    badge.textContent = res.update_available ? `${res.current_label} → ${res.latest_label}` : res.current_label;
    toast(res.update_available ? `New version ${res.latest_label} available!` : `Up to date (${res.current_label}).`, res.update_available ? "info" : "ok");
  } catch (err) {
    msg.textContent = `Update check failed: ${err.message}`;
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
});

// Close to System Tray & Self-Update
document.getElementById("setCloseToTray").addEventListener("change", async (e) => {
  const enabled = e.target.checked;
  try {
    await api("/api/settings/app", { method: "POST", body: JSON.stringify({ close_to_tray: enabled }) });
    toast(`Close to System Tray ${enabled ? "enabled" : "disabled"}.`, "ok");
  } catch (err) {
    e.target.checked = !enabled;
    toast(err.message, "err");
  }
});

document.getElementById("btnSelfUpdate").addEventListener("click", async () => {
  const btn = document.getElementById("btnSelfUpdate");
  btn.disabled = true;
  try {
    const res = await api("/api/app/self-update", { method: "POST", body: "{}" });
    pollJob(res.job_id, (job) => {
      btn.disabled = false;
      if (job.status === "done") {
        toast("Updated from GitHub! Reloading…", "ok");
      }
    });
  } catch (err) {
    btn.disabled = false;
    toast(err.message, "err");
  }
});

// Game Mode Boost
async function loadGameModeApps() {
  const host = document.getElementById("gmAppsList");
  if (!host) return;
  try {
    const data = await api("/api/processes");
    const apps = (data.apps || []).filter((a) => a.can_stop && a.rss_mb >= 50);
    if (!apps.length) {
      host.innerHTML = `<span class="muted" style="font-size:12px">No heavy background apps running.</span>`;
      return;
    }
    host.innerHTML = apps
      .map(
        (a) => `<label class="gm-check">
          <input type="checkbox" data-gm-pids="${escapeHtml((a.pids || [a.pid]).join(","))}" />
          <span>${escapeHtml(a.name)} <span class="muted">(${a.rss_mb.toFixed(0)} MB)</span></span>
        </label>`
      )
      .join("");
  } catch {}
}

document.getElementById("btnRunGameMode").addEventListener("click", async () => {
  const power_profile = document.getElementById("gmPower").checked;
  const trim_ram = document.getElementById("gmRam").checked;
  const flush_dns = document.getElementById("gmDns").checked;
  const close_pids = [];
  document.querySelectorAll("#gmAppsList input:checked").forEach((chk) => {
    (chk.dataset.gmPids || "").split(",").forEach((id) => {
      const n = Number(id.trim());
      if (Number.isFinite(n) && n > 0) close_pids.push(n);
    });
  });
  try {
    const res = await api("/api/gamemode/run", {
      method: "POST",
      body: JSON.stringify({ power_profile, trim_ram, flush_dns, close_pids }),
    });
    pollJob(res.job_id, () => {
      refreshStats();
      loadGameModeApps();
    });
  } catch (err) {
    toast(err.message, "err");
  }
});

// Optimize Internet & DNS Switcher
async function loadDnsStatus() {
  try {
    const d = await api("/api/network/dns-status");
    const chip = document.getElementById("dnsConnChip");
    if (chip) chip.textContent = d.dns_servers?.length ? `DNS: ${d.dns_servers.join(", ")}` : `DNS: Auto (${d.connection})`;
    const cf = document.getElementById("dnsCfPing");
    const gg = document.getElementById("dnsGgPing");
    if (cf) cf.textContent = d.cloudflare_ms !== null ? `Ping: ${d.cloudflare_ms} ms` : "Timeout";
    if (gg) gg.textContent = d.google_ms !== null ? `Ping: ${d.google_ms} ms` : "Timeout";
    document.querySelectorAll("[data-dns-preset]").forEach((b) =>
      b.classList.toggle("active", b.dataset.dnsPreset === d.preset)
    );
  } catch {}
}

document.getElementById("btnOptimizeInternet").addEventListener("click", async () => {
  try {
    const res = await api("/api/network/optimize", { method: "POST", body: "{}" });
    pollJob(res.job_id, () => loadDnsStatus());
  } catch (err) {
    toast(err.message, "err");
  }
});

document.querySelectorAll("[data-dns-preset]").forEach((btn) =>
  btn.addEventListener("click", async () => {
    const preset = btn.dataset.dnsPreset;
    try {
      const res = await api("/api/network/dns", { method: "POST", body: JSON.stringify({ preset }) });
      pollJob(res.job_id, () => loadDnsStatus());
    } catch (err) {
      toast(err.message, "err");
    }
  })
);

// Storage Tools
let stCurrentPath = "";
let stParentPath = "";

document.getElementById("storageTabs").addEventListener("click", (e) => {
  const tab = e.target.closest("[data-st-tab]");
  if (!tab) return;
  const target = tab.dataset.stTab;
  document.querySelectorAll("#storageTabs .tab").forEach((t) => t.classList.toggle("active", t === tab));
  document.querySelectorAll(".st-panel").forEach((p) => p.classList.toggle("active", p.id === `st-${target}`));
  if (target === "downloads" && document.getElementById("dlSummaryChip").textContent === "Not scanned yet") loadDownloadsScan();
  if (target === "orphans" && document.getElementById("orphanSummaryChip").textContent === "Not scanned yet") loadOrphans();
});

async function loadStorageAnalyze(path = stCurrentPath) {
  const fHost = document.getElementById("stFolders");
  const fiHost = document.getElementById("stFiles");
  fHost.innerHTML = `<div class="muted">Scanning folders…</div>`;
  fiHost.innerHTML = `<div class="muted">Scanning files…</div>`;
  try {
    const data = await api("/api/storage/analyze", { method: "POST", body: JSON.stringify({ path }) });
    stCurrentPath = data.path;
    stParentPath = data.parent || "";
    document.getElementById("stCurrentPath").textContent = data.path;
    document.getElementById("btnStUp").disabled = !stParentPath;

    const rootsHost = document.getElementById("storageRoots");
    rootsHost.innerHTML = (data.roots || [])
      .map((r) => `<button class="btn-ghost-sm" data-st-root="${escapeHtml(r.path)}">${escapeHtml(r.label)}</button>`)
      .join("");

    const renderList = (items, host, isFolder) => {
      if (!items.length) {
        host.innerHTML = `<div class="muted">Empty.</div>`;
        return;
      }
      host.innerHTML = items
        .map(
          (it) => `<div class="st-row">
            <div class="st-row-info" ${isFolder ? `data-st-enter="${escapeHtml(it.path)}"` : ""}>
              <strong title="${escapeHtml(it.path)}">${isFolder ? "📁 " : ""}${escapeHtml(it.name)}</strong>
              <span>${escapeHtml(it.size_human)}</span>
            </div>
            <div class="btn-row">
              <button class="btn-ghost-sm btn-xs" data-st-open="${escapeHtml(it.path)}">Open</button>
              ${it.safe_delete ? `<button class="btn-danger btn-xs" data-st-del="${escapeHtml(it.path)}" data-st-name="${escapeHtml(it.name)}">Trash</button>` : ""}
            </div>
          </div>`
        )
        .join("");
    };
    renderList(data.folders || [], fHost, true);
    renderList(data.files || [], fiHost, false);
  } catch (err) {
    fHost.innerHTML = `<div class="muted">Error: ${escapeHtml(err.message)}</div>`;
  }
}

document.getElementById("btnStUp").addEventListener("click", () => {
  if (stParentPath) loadStorageAnalyze(stParentPath);
});
document.getElementById("btnStRescan").addEventListener("click", () => loadStorageAnalyze(stCurrentPath));
document.getElementById("storageRoots").addEventListener("click", (e) => {
  const b = e.target.closest("[data-st-root]");
  if (b) loadStorageAnalyze(b.dataset.stRoot);
});
document.getElementById("st-analyzer").addEventListener("click", async (e) => {
  const enter = e.target.closest("[data-st-enter]");
  if (enter) {
    loadStorageAnalyze(enter.dataset.stEnter);
    return;
  }
  const open = e.target.closest("[data-st-open]");
  if (open) {
    api("/api/storage/open", { method: "POST", body: JSON.stringify({ path: open.dataset.stOpen }) }).catch((err) => toast(err.message, "err"));
    return;
  }
  const del = e.target.closest("[data-st-del]");
  if (del) {
    const p = del.dataset.stDel;
    const name = del.dataset.stName;
    openConfirm({
      title: `Move ${name} to Trash?`,
      desc: "Moves this item to your Trash (or deletes on Windows).",
      cmd: p,
      confirmLabel: "Move to Trash",
      onConfirm: async () => {
        const res = await api("/api/storage/delete", { method: "POST", body: JSON.stringify({ paths: [p] }) });
        toast(res.ok ? `Moved ${name} (${res.freed_human}).` : (res.errors || []).join(", "), res.ok ? "ok" : "err");
        loadStorageAnalyze(stCurrentPath);
      },
    });
  }
});

async function loadDownloadsScan() {
  document.getElementById("dlSummaryChip").textContent = "Scanning…";
  document.getElementById("dlInstallers").innerHTML = `<div class="muted">Scanning Downloads…</div>`;
  document.getElementById("dlDuplicates").innerHTML = `<div class="muted">Hashing duplicate candidates…</div>`;
  try {
    const d = await api("/api/storage/downloads-scan");
    document.getElementById("dlSummaryChip").textContent = `${d.installers.length} installers (${d.installer_total_human}) · ${d.duplicates.length} duplicate groups (${d.duplicate_total_human})`;
    document.getElementById("dlInstallers").innerHTML = d.installers.length
      ? d.installers
          .map(
            (it) => `<label class="dr-item">
              <input type="checkbox" data-dl-path="${escapeHtml(it.path)}" />
              <div class="dr-item-body"><div class="dr-path" title="${escapeHtml(it.path)}">${escapeHtml(it.name)}</div></div>
              <span class="dr-size">${escapeHtml(it.size_human)}</span>
            </label>`
          )
          .join("")
      : `<div class="muted">No installers or archives found in Downloads.</div>`;
    document.getElementById("dlDuplicates").innerHTML = d.duplicates.length
      ? d.duplicates
          .map(
            (g) => `<div class="dupe-group">
              <div class="dupe-head"><strong>SHA-256 ${escapeHtml(g.hash)}</strong><span>${escapeHtml(g.size_human)} each · save ${escapeHtml(g.reclaimable_human)}</span></div>
              ${g.files
                .map(
                  (f, idx) => `<label class="dr-item">
                    <input type="checkbox" data-dl-path="${escapeHtml(f.path)}" ${idx > 0 ? "checked" : ""} />
                    <div class="dr-item-body"><div class="dr-path">${escapeHtml(f.name)} ${idx === 0 ? `<span class="chip" style="margin-left:6px">Original</span>` : ""}</div></div>
                  </label>`
                )
                .join("")}
            </div>`
          )
          .join("")
      : `<div class="muted">No exact duplicate files found in Downloads.</div>`;
  } catch (err) {
    document.getElementById("dlSummaryChip").textContent = "Scan error";
    toast(err.message, "err");
  }
}

document.getElementById("btnScanDownloads").addEventListener("click", loadDownloadsScan);
document.getElementById("btnDeleteDlSelected").addEventListener("click", () => {
  const paths = [...document.querySelectorAll("#st-downloads input[data-dl-path]:checked")].map((c) => c.dataset.dlPath);
  if (!paths.length) {
    toast("Select at least one file first.", "err");
    return;
  }
  openConfirm({
    title: `Remove ${paths.length} selected file(s)?`,
    desc: "Moves the selected Downloads installers/duplicates to Trash.",
    cmd: paths.slice(0, 8).join("\n") + (paths.length > 8 ? `\n… +${paths.length - 8} more` : ""),
    confirmLabel: "Move to Trash",
    onConfirm: async () => {
      const res = await api("/api/storage/delete", { method: "POST", body: JSON.stringify({ paths }) });
      toast(`Removed ${res.removed} file(s) (${res.freed_human}).`, res.ok ? "ok" : "err");
      loadDownloadsScan();
    },
  });
});

async function loadOrphans() {
  document.getElementById("orphanSummaryChip").textContent = "Scanning…";
  document.getElementById("orphanList").innerHTML = `<div class="muted">Checking uninstalled app data…</div>`;
  try {
    const d = await api("/api/cleanup/orphans");
    document.getElementById("orphanSummaryChip").textContent = `${d.items.length} orphan(s) · ${d.total_human}`;
    document.getElementById("orphanList").innerHTML = d.items.length
      ? d.items
          .map(
            (it) => `<label class="dr-item">
              <input type="checkbox" data-orphan-path="${escapeHtml(it.path)}" />
              <div class="dr-item-body"><div class="dr-path" title="${escapeHtml(it.path)}"><span class="dr-kind">ORPHAN</span>${escapeHtml(it.id)} — ${escapeHtml(it.path)}</div></div>
              <span class="dr-size">${escapeHtml(it.size_human)}</span>
            </label>`
          )
          .join("")
      : `<div class="muted">No orphaned app folders found!</div>`;
  } catch (err) {
    document.getElementById("orphanSummaryChip").textContent = "Scan error";
    toast(err.message, "err");
  }
}

document.getElementById("btnScanOrphans").addEventListener("click", loadOrphans);
document.getElementById("btnDeleteOrphans").addEventListener("click", () => {
  const paths = [...document.querySelectorAll("#orphanList input[data-orphan-path]:checked")].map((c) => c.dataset.orphanPath);
  if (!paths.length) {
    toast("Select at least one orphan folder first.", "err");
    return;
  }
  openConfirm({
    title: `Delete ${paths.length} orphan folder(s)?`,
    desc: "Permanently deletes leftover data folders from uninstalled apps.",
    cmd: paths.join("\n"),
    confirmLabel: "Delete Selected",
    onConfirm: async () => {
      const res = await api("/api/cleanup/orphans-delete", { method: "POST", body: JSON.stringify({ paths }) });
      toast(`Deleted ${res.removed} orphan folder(s) (${res.freed_human}).`, "ok");
      loadOrphans();
    },
  });
});

// Boot
initGauges();
applySettings();
loadAppSettings();
loadDiscordStatus();
refreshStats();
restartStatsTimer();
