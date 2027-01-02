const params = new URLSearchParams(window.location.search);
const TOKEN = params.get("token") || "";

const VIEW_META = {
  overview: ["Overview", "Live Bazzite performance & health telemetry"],
  taskmanager: ["Task Manager", "See which apps are using CPU, RAM, GPU & VRAM right now"],
  boost: ["Boost & RAM", "Game Mode boost, live memory breakdown, cache trim & SSD TRIM"],
  network: ["Network & VPN", "DNS switcher, network repair, free VPNGate servers & VPN profiles"],
  protection: ["Protection", "System Health Score, antivirus / OS security status & camera/mic privacy"],
  storage: ["Storage & Tools", "Temp cleanup, Downloads, duplicates & orphaned app leftovers"],
  apps: ["App Manager", "Uninstall apps, update packages, install essentials & manage startup apps"],
  updates: ["App Manager", "Uninstall apps, update packages, install essentials & manage startup apps"],
  startup: ["App Manager", "Uninstall apps, update packages, install essentials & manage startup apps"],
  tweaks: ["Tweaks & Health", "Bazzite power profiles, Secure Boot & system diagnostics"],
  settings: ["Settings", "Customize meters, updates, autostart, auto RAM trim & layout"],
};

const FAST_REFRESH_MS = 3000;
const LIVE_STATS_VIEWS = new Set(["overview", "taskmanager"]);

const DEFAULT_SETTINGS = {
  meterStyle: "line",
  theme: "cyber",
  compact: false,
  showQuick: true,
  showProcs: true,
  snow: false,
  winStyle: "default",
  glassOpacity: 85,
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

let _uiSaveTimer = null;
function saveSettings() {
  localStorage.setItem("bonjohr_settings", JSON.stringify(settings));
  if (_uiSaveTimer) clearTimeout(_uiSaveTimer);
  _uiSaveTimer = setTimeout(() => {
    api("/api/settings/app", {
      method: "POST",
      body: JSON.stringify({ ui_settings: settings }),
    }).catch(() => {});
  }, 150);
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
      <polygon points="87.5,92 92.5,92 90,30.5" fill="#f8fafc" />
      <circle cx="90" cy="92" r="7" fill="#0d1424" stroke="${colorHex}" stroke-width="3" />
    </g>
    <text class="gauge-readout" id="${idPrefix}Val" x="92.5" y="128">—%</text>
  </svg>`;
}

function updateCarGauge(idPrefix, pct, labelText) {
  const clamped = Math.max(0, Math.min(100, Number.isFinite(pct) ? pct : 0));
  const arc = document.getElementById(`${idPrefix}Arc`);
  const needle = document.getElementById(`${idPrefix}Needle`);
  const val = document.getElementById(`${idPrefix}Val`);
  if (arc) {
    const len = parseFloat(arc.dataset.len || "276");
    // Compensate 5px round stroke-linecap overhang so the leading edge aligns flush with the needle
    const rawFill = len * (clamped / 100);
    const fill = clamped <= 0 ? 0 : Math.max(0.5, rawFill - 5);
    arc.style.strokeDashoffset = (len - fill).toFixed(1);
    const col = arc.dataset.baseColor || arc.getAttribute("stroke");
    if (col) {
      arc.style.stroke = col;
      const ring = needle ? needle.querySelector("circle") : null;
      if (ring) ring.setAttribute("stroke", col);
    }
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
  document.body.dataset.winStyle = settings.winStyle || "default";
  document.body.classList.toggle("compact", Boolean(settings.compact));

  const cpuCard = document.getElementById("cpuTelemetryCard");
  if (cpuCard) cpuCard.classList.toggle("hidden", !settings.showQuick);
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
  const snowChk = document.getElementById("setSnow");
  if (snowChk) snowChk.checked = Boolean(settings.snow);
  const winStyleSel = document.getElementById("setWinStyle");
  if (winStyleSel) winStyleSel.value = settings.winStyle || "default";
  const glass = Math.max(55, Math.min(100, Number(settings.glassOpacity ?? 85)));
  document.documentElement.style.setProperty("--card-alpha", (glass / 100).toFixed(2));
  const glassInput = document.getElementById("setGlassOpacity");
  if (glassInput) glassInput.value = String(glass);
  const glassVal = document.getElementById("setGlassOpacityVal");
  if (glassVal) glassVal.textContent = `${glass}%`;
  updateSnowEffect(Boolean(settings.snow));

  // Update theme colors on gauge arcs AND center hub rings
  const cs = getComputedStyle(document.body);
  const c1 = cs.getPropertyValue("--accent").trim() || "#22d3ee";
  const c2 = cs.getPropertyValue("--accent-2").trim() || "#10b981";
  const c3 = cs.getPropertyValue("--amber").trim() || "#f59e0b";
  const c4 = cs.getPropertyValue("--violet").trim() || "#a78bfa";
  const arcColors = { gCpu: c1, gRam: c2, gGpu: c3, gDisk: c4, gPrev: c1 };
  for (const [id, col] of Object.entries(arcColors)) {
    const arc = document.getElementById(`${id}Arc`);
    if (arc) {
      arc.dataset.baseColor = col;
      arc.setAttribute("stroke", col);
    }
    const ring = document.querySelector(`#${id}Needle circle`);
    if (ring) {
      ring.setAttribute("stroke", col);
    }
  }
  updateCarGauge("gPrev", 68, "68%");

  if (lastStats) {
    renderStats(lastStats);
  }
}

function syncStatsBadge(active) {
  const badge = document.querySelector(".topbar-badges .live-dot");
  if (!badge) return;
  badge.style.opacity = active ? "" : "0.55";
  const dot = badge.querySelector("i");
  if (dot) dot.style.background = active ? "var(--emerald)" : "#64748b";
  if (dot) dot.style.boxShadow = active ? "0 0 8px var(--emerald)" : "none";
  // Update label text node without removing the <i> dot
  const nodes = Array.from(badge.childNodes);
  const textNode = nodes.find((n) => n.nodeType === Node.TEXT_NODE);
  if (textNode) textNode.textContent = active ? "Live" : "Paused";
}

function restartStatsTimer() {
  if (statsTimer) {
    clearInterval(statsTimer);
    statsTimer = null;
  }
  const active = !document.hidden && LIVE_STATS_VIEWS.has(currentView);
  syncStatsBadge(active);
  if (!active) return;
  statsTimer = setInterval(() => {
    if (document.hidden || !LIVE_STATS_VIEWS.has(currentView)) {
      restartStatsTimer();
      return;
    }
    refreshStats();
    if (currentView === "taskmanager" && !tmPaused) {
      loadTaskManager();
    }
  }, FAST_REFRESH_MS);
}

document.addEventListener("visibilitychange", () => {
  restartStatsTimer();
  if (!document.hidden && LIVE_STATS_VIEWS.has(currentView)) {
    refreshStats();
    if (currentView === "taskmanager" && !tmPaused) loadTaskManager();
  }
});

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
let overviewProcSort = "ram";
const _sparkData = { cpu: [], ram: [], gpu: [] };

function pushSpark(id, key, pct) {
  const arr = _sparkData[key];
  if (!arr) return;
  const val = Math.max(0, Math.min(100, Number.isFinite(pct) ? pct : 0));
  arr.push(val);
  if (arr.length > 40) arr.shift();
  const poly = document.querySelector(`#${id} polyline`);
  if (!poly || arr.length < 2) return;
  const step = 120 / Math.max(1, arr.length - 1);
  const pts = arr.map((v, i) => `${(i * step).toFixed(1)},${(22 - (v / 100) * 20).toFixed(1)}`).join(" ");
  poly.setAttribute("points", pts);
}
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

function toast(msg, kind = "info", isHtml = false) {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  if (isHtml) el.innerHTML = msg;
  else el.textContent = msg;
  document.getElementById("toasts").appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

function openConfirm({ onConfirm }) {
  if (typeof onConfirm !== "function") return;
  Promise.resolve()
    .then(() => onConfirm())
    .catch((err) => toast(err?.message || String(err), "err"));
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
      if (onDone) onDone({ status: "error", error: err.message, logs: [] });
    }
  };
  const timer = setInterval(tick, 600);
  activeJobPolls.set(jobId, timer);
  syncActivityDot();
  tick();
}

function switchAppSection(section) {
  const sec = section === "update"
    ? "update"
    : section === "essentials"
      ? "essentials"
      : section === "startup"
        ? "startup"
        : "remove";
  document.querySelectorAll("#appSectionTabs [data-app-section]").forEach((b) =>
    b.classList.toggle("active", b.dataset.appSection === sec)
  );
  document.getElementById("appSec-remove")?.classList.toggle("active", sec === "remove");
  document.getElementById("appSec-update")?.classList.toggle("active", sec === "update");
  document.getElementById("appSec-essentials")?.classList.toggle("active", sec === "essentials");
  document.getElementById("appSec-startup")?.classList.toggle("active", sec === "startup");
  if (sec === "remove") {
    if (installedApps.flatpak.length === 0 && installedApps.brew.length === 0) loadApps();
    if (window.__platformMeta?.platform === "windows") loadWinBloat();
  } else if (sec === "update" && window.__platformMeta?.platform === "windows") {
    loadRuntimes();
  } else if (sec === "essentials") {
    loadEssentials();
  } else if (sec === "startup") {
    loadStartupApps();
  }
}

function switchView(view) {
  if (view === "updates") {
    switchView("apps");
    switchAppSection("update");
    return;
  }
  if (view === "startup") {
    switchView("apps");
    switchAppSection("startup");
    return;
  }
  currentView = view;
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  document.querySelectorAll(".view").forEach((s) => s.classList.toggle("active", s.id === `view-${view}`));
  const [title, sub] = VIEW_META[view] || [view, ""];
  document.getElementById("viewTitle").textContent = title;
  document.getElementById("viewSubtitle").textContent = sub;
  api("/api/discord/activity", { method: "POST", body: JSON.stringify({ label: title }) }).catch(() => {});

  if (view === "storage") {
    const activeTab = document.querySelector("#storageTabs .tab.active")?.dataset.stTab || "cleanup";
    if (activeTab === "cleanup" && cleanupItems.length === 0) loadCleanup();
    if (activeTab === "orphans") {
      if (document.getElementById("orphanSummaryChip").textContent === "Not scanned yet") loadOrphans();
      if (document.getElementById("dlSummaryChip").textContent === "Not scanned yet") loadDownloadsScan();
    }
  }
  if (view === "boost") {
    loadGameModeApps();
  }
  if (view === "network") {
    loadDnsStatus();
    loadVpnStatus();
    if (!_vpnGateLoaded) loadVpnGateServers(false);
  }
  if (view === "protection") {
    loadProtection();
    if (window.__platformMeta?.platform === "windows") loadAntivirusStatus();
  }
  if (view === "apps") {
    const activeSec = document.querySelector("#appSectionTabs .tab.active")?.dataset.appSection || "remove";
    switchAppSection(activeSec);
  }
  if (view === "taskmanager") loadTaskManager();
  if (view === "overview") refreshStats();
  restartStatsTimer();
  if (view === "tweaks") {
    loadTweaks();
    loadHealth();
    loadHardwareSpecs();
    if (window.__platformMeta?.platform === "windows") {
      loadWinutilTweaks();
    }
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
  const gmBadge = document.getElementById("badgeGameMode");
  if (gmBadge) {
    const active = Boolean(s.auto_game_mode_active);
    gmBadge.classList.toggle("hidden", !active);
    if (active) {
      gmBadge.textContent = s.auto_game_mode_app ? `Game Mode: ${s.auto_game_mode_app}` : "Game Mode: Active";
    }
  }
  document.getElementById("statCpu").textContent = `${s.cpu_pct.toFixed(1)}%`;
  document.getElementById("barCpu").style.width = `${s.cpu_pct}%`;
  updateCarGauge("gCpu", s.cpu_pct, `${s.cpu_pct.toFixed(1)}%`);
  pushSpark("sparkCpu", "cpu", s.cpu_pct);
  document.getElementById("metaCpu").textContent = `Load: ${s.load_avg.join(" · ")} (${s.cpu_cores} threads)`;

  const m = s.memory;
  document.getElementById("statRam").textContent = `${m.used_pct.toFixed(1)}%`;
  document.getElementById("barRam").style.width = `${m.used_pct}%`;
  updateCarGauge("gRam", m.used_pct, `${m.used_pct.toFixed(1)}%`);
  pushSpark("sparkRam", "ram", m.used_pct);
  document.getElementById("metaRam").textContent = `${fmtBytes(m.used)} / ${fmtBytes(m.total)}`;

  // Boost view stack: used + cacheTotal + freeBytes === total, and cacheTotal + freeBytes === avail
  const total = Math.max(0, m.total || 0);
  const used = Math.max(0, Math.min(total, m.used || 0));
  const avail = Math.max(0, Math.min(total - used, m.available || 0));
  const cacheTotal = Math.max(0, Math.min(avail, (m.cached || 0) + (m.buffers || 0)));
  const freeBytes = Math.max(0, total - used - cacheTotal);
  const usedOnlyPct = total ? (used / total) * 100 : 0;
  const cachePct = total ? (cacheTotal / total) * 100 : 0;
  const freePct = Math.max(0, 100 - usedOnlyPct - cachePct);
  document.getElementById("ramTotalChip").textContent = `${fmtBytes(avail)} Available · ${fmtBytes(total)} Total`;
  document.getElementById("segUsed").style.width = `${usedOnlyPct.toFixed(1)}%`;
  document.getElementById("segCache").style.width = `${cachePct.toFixed(1)}%`;
  document.getElementById("segFree").style.width = `${freePct.toFixed(1)}%`;
  document.getElementById("memUsedLbl").textContent = fmtBytes(used);
  document.getElementById("memCacheLbl").textContent = fmtBytes(cacheTotal);
  document.getElementById("memFreeLbl").textContent = fmtBytes(freeBytes);
  document.getElementById("memSwapLbl").textContent = `${fmtBytes(m.swap_used)} / ${fmtBytes(m.swap_total)}`;

  if (s.cpu) {
    const c = s.cpu;
    const chip = document.getElementById("cpuCoresChip");
    if (chip) chip.textContent = `${c.cores || s.cpu_cores || "?"}C / ${c.threads || s.cpu_cores || "?"}T`;
    const mEl = document.getElementById("cpuModel");
    if (mEl) mEl.textContent = c.name || "—";
    const tEl = document.getElementById("cpuTemp");
    if (tEl) tEl.textContent = typeof c.temp_c === "number" ? fmtTemp(c.temp_c) : "—";
    const clEl = document.getElementById("cpuClock");
    if (clEl) clEl.textContent = typeof c.cur_ghz === "number" ? `${c.cur_ghz.toFixed(2)} GHz` : "—";
    const mxEl = document.getElementById("cpuMaxClock");
    if (mxEl) mxEl.textContent = typeof c.max_ghz === "number" ? `${c.max_ghz.toFixed(2)} GHz` : "—";
  }

  if (s.gpu) {
    document.getElementById("statGpu").textContent = `${s.gpu.util_pct}%`;
    document.getElementById("barGpu").style.width = `${s.gpu.util_pct}%`;
    updateCarGauge("gGpu", s.gpu.util_pct, `${s.gpu.util_pct}%`);
    pushSpark("sparkGpu", "gpu", s.gpu.util_pct);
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

  const upEl = document.getElementById("badgeUptime");
  if (upEl) upEl.textContent = `Uptime: ${s.uptime}`;

  const sbEl = document.getElementById("badgeSb");
  const sbEnabled = s.secure_boot.toLowerCase().includes("enabled");
  sbEl.textContent = sbEnabled ? "Secure Boot: ON" : "Secure Boot: OFF";
  sbEl.className = `badge ${sbEnabled ? "ok" : "warn"}`;

  renderOverviewProcs(s);
  renderHealthScore(s);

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

let _statsInFlight = false;
async function refreshStats() {
  if (_statsInFlight) return;
  _statsInFlight = true;
  try {
    const s = await api("/api/stats");
    renderStats(s);
  } catch (err) {
    // quiet retry on transient load
  } finally {
    _statsInFlight = false;
  }
}

async function loadCleanup() {
  const list = document.getElementById("cleanupList");
  list.innerHTML = `<div class="muted">Scanning safe cache locations…</div>`;
  try {
    const data = await api("/api/cleanup/scan");
    cleanupItems = data.items;
    updateHsFromCleanup(cleanupItems);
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
    note: needsAdmin
      ? (window.__platformMeta?.platform === "windows"
        ? "May require running Bonjohr Optimizer as Administrator."
        : "Includes systemd journal cleanup — PolicyKit will prompt for your admin password.")
      : "",
    confirmLabel: "Clean Now",
    onConfirm: async () => {
      const res = await api("/api/cleanup/run", { method: "POST", body: JSON.stringify({ targets: selected }) });
      pollJob(res.job_id, (job) => {
        if (job && job.status === "done" && job.result && job.result.freed_human) {
          toast(`Cleaned ${job.result.freed_human}!`, "ok");
          showBeforeAfter("Temp Cleanup Complete", [{ label: "Cache Freed", value: job.result.freed_human }]);
        }
        loadCleanup();
      });
    },
  });
}

async function loadApps() {
  const body = document.getElementById("appsBody");
  body.innerHTML = `<tr><td colspan="4" class="muted">Loading installed packages…</td></tr>`;
  try {
    installedApps = await api("/api/apps");
    document.getElementById("countFlatpak").textContent = installedApps.flatpak.length;
    document.getElementById("countBrew").textContent = installedApps.brew.length;
    if (window.__platformMeta?.platform === "windows") {
      const t2 = document.querySelector('[data-app-tab="brew"]');
      if (t2) t2.classList.toggle("hidden", installedApps.brew.length === 0);
      if (installedApps.brew.length === 0 && currentAppTab === "brew") {
        currentAppTab = "flatpak";
        document.querySelector('[data-app-tab="flatpak"]')?.classList.add("active");
        t2?.classList.remove("active");
      }
    }
    renderApps();
  } catch (err) {
    body.innerHTML = `<tr><td colspan="4" class="muted">Error: ${escapeHtml(err.message)}</td></tr>`;
  }
}

function renderApps() {
  const q = document.getElementById("appSearch").value.trim().toLowerCase();
  const rows = (installedApps[currentAppTab] || []).filter(
    (a) => !q || a.name.toLowerCase().includes(q) || a.id.toLowerCase().includes(q)
  );
  const body = document.getElementById("appsBody");
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="4" class="muted">No matching packages found.</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map(
      (a) => `<tr>
        <td title="${escapeHtml(a.name)}"><strong>${escapeHtml(a.name)}</strong></td>
        <td class="mono" title="${escapeHtml(a.id)}">${escapeHtml(a.id)}</td>
        <td class="mono" title="${escapeHtml(a.version || "—")}">${escapeHtml(a.version || "—")}</td>
        <td style="text-align:right">
          <button class="btn-danger" data-rm-mgr="${a.manager}" data-rm-id="${escapeHtml(a.id)}" data-rm-name="${escapeHtml(a.name)}">Remove</button>
        </td>
      </tr>`
    )
    .join("");
}

let availableUpdates = [];
let updatingAppIds = new Set();
let showIgnoredUpdates = false;

function loadIgnoredUpdates() {
  try {
    const arr = JSON.parse(localStorage.getItem("bonjohr_ignored_updates") || "[]");
    return new Set(Array.isArray(arr) ? arr : []);
  } catch {
    return new Set();
  }
}

let ignoredUpdateIds = loadIgnoredUpdates();

function saveIgnoredUpdates() {
  const arr = [...ignoredUpdateIds];
  localStorage.setItem("bonjohr_ignored_updates", JSON.stringify(arr));
  api("/api/settings/app", {
    method: "POST",
    body: JSON.stringify({ ignored_updates: arr }),
  }).catch(() => {});
}

function getVisibleUpdates() {
  return availableUpdates.filter((u) => !ignoredUpdateIds.has(u.id));
}

function syncUpdatesCounters() {
  const activeCount = getVisibleUpdates().length;
  const ignoredCount = availableUpdates.filter((u) => ignoredUpdateIds.has(u.id)).length;
  const chip = document.getElementById("updTotalChip");
  if (chip) {
    chip.textContent = `${activeCount} update${activeCount === 1 ? "" : "s"}`;
    chip.className = `chip ${activeCount ? "emerald-chip" : ""}`;
  }
  const ignBtn = document.getElementById("btnToggleIgnoredUpdates");
  if (ignBtn) {
    const totalSaved = Math.max(ignoredCount, ignoredUpdateIds.size);
    ignBtn.classList.toggle("hidden", totalSaved === 0);
    ignBtn.textContent = showIgnoredUpdates ? `Back to Updates (${activeCount})` : `Ignored (${ignoredCount || totalSaved})`;
  }
  const allBtn = document.getElementById("btnUpdateAll");
  if (allBtn && !_updateAllRunning) {
    const appUpdCount = getVisibleUpdates().filter((u) => u.manager !== "system").length;
    allBtn.disabled = appUpdCount === 0;
    allBtn.textContent = appUpdCount > 0 ? `Update All (${appUpdCount})` : "Update All";
  }
  const appOnlyCount = getVisibleUpdates().filter((u) => u.manager !== "system").length;
  syncNavUpdateBadge(activeCount, appOnlyCount);
}

let _updateAllRunning = false;
async function runUpdateAll() {
  const queue = getVisibleUpdates().filter((u) => u.manager !== "system");
  if (!queue.length || _updateAllRunning) return;
  const btn = document.getElementById("btnUpdateAll");
  _updateAllRunning = true;
  if (btn) btn.disabled = true;
  let updated = 0;
  let failed = 0;
  try {
    for (let i = 0; i < queue.length; i++) {
      const u = queue[i];
      if (btn) btn.textContent = `Updating ${i + 1}/${queue.length}…`;
      try {
        const res = await api("/api/updates/single", {
          method: "POST",
          body: JSON.stringify({ manager: u.manager, id: u.id, name: u.name }),
        });
        const job = await new Promise((resolve) => pollJob(res.job_id, resolve));
        if (job && job.status === "done") {
          updated++;
          availableUpdates = availableUpdates.filter((x) => x.id !== u.id);
          renderUpdatesTable();
        } else {
          failed++;
        }
      } catch {
        failed++;
      }
    }
    showBeforeAfter("Update All Complete", [
      { label: "Updated", value: `${updated} app${updated === 1 ? "" : "s"}` },
      { label: "Failed", value: String(failed) },
    ]);
    toast(failed ? `Updated ${updated}, ${failed} failed.` : `All ${updated} app(s) updated!`, failed ? "err" : "ok");
  } finally {
    _updateAllRunning = false;
    syncUpdatesCounters();
    renderUpdatesTable();
  }
}

async function checkUpdates() {
  const body = document.getElementById("updTableBody");
  const chip = document.getElementById("updTotalChip");
  if (!body || !chip) return;
  chip.textContent = "Checking…";
  chip.className = "chip";
  body.innerHTML = `<tr><td colspan="5" class="muted">Checking for app updates…</td></tr>`;
  try {
    const data = await api("/api/updates/check");
    const list = [
      ...(data.flatpak || []).map((u) => ({
        manager: u.manager || "flatpak",
        name: u.name,
        id: u.id,
        current: u.current || "—",
        version: u.version || "—",
        source: u.source || u.origin || "flatpak",
      })),
      ...(data.brew || []).map((u) => ({
        manager: u.manager || "brew",
        name: u.name,
        id: u.id || u.name,
        current: u.current || "—",
        version: u.version || u.latest || "—",
        source: u.source || "homebrew",
      })),
    ];
    const isWinUpd = window.__platformMeta?.platform === "windows";
    _hsOsHasUpdate = data.system_update_checked === false ? null : Boolean(data.system_has_update);
    if (data.system_has_update) {
      const verMatch = (data.system_check || "").match(/Version:\s*([^\n]+)/i);
      list.push({
        manager: "system",
        name: isWinUpd ? "Windows Update" : "Bazzite OS",
        id: isWinUpd ? "windows-os" : "bazzite-os",
        current: "Installed",
        version: isWinUpd ? "Pending update" : (verMatch ? verMatch[1].trim() : "New image"),
        source: isWinUpd ? "windows-update" : "rpm-ostree",
      });
    }
    availableUpdates = list;
    syncUpdatesCounters();
    renderUpdatesTable();
  } catch (err) {
    chip.textContent = "Error";
    body.innerHTML = `<tr><td colspan="5" class="muted">Failed to check updates: ${escapeHtml(err.message)}</td></tr>`;
    toast(`Update check failed: ${err.message}`, "err");
  }
}

function renderUpdatesTable() {
  const body = document.getElementById("updTableBody");
  if (!body) return;
  const q = (document.getElementById("updSearch")?.value || "").trim().toLowerCase();
  const baseRows = showIgnoredUpdates
    ? availableUpdates.filter((u) => ignoredUpdateIds.has(u.id))
    : getVisibleUpdates();
  const rows = baseRows.filter(
    (u) => !q || u.name.toLowerCase().includes(q) || u.id.toLowerCase().includes(q)
  );
  if (!rows.length) {
    if (showIgnoredUpdates) {
      const savedOnly = [...ignoredUpdateIds].filter((id) => !availableUpdates.some((u) => u.id === id));
      if (savedOnly.length && !q) {
        body.innerHTML = savedOnly
          .map(
            (id) => `<tr>
              <td class="muted">${escapeHtml(id)}</td>
              <td class="mono">${escapeHtml(id)}</td>
              <td class="muted">—</td>
              <td class="muted">Up to date</td>
              <td style="text-align:right">
                <button class="btn-ghost-sm" style="padding:5px 10px;font-size:12px" data-upd-unignore="${escapeHtml(id)}">Restore</button>
              </td>
            </tr>`
          )
          .join("");
        return;
      }
      body.innerHTML = `<tr><td colspan="5" class="muted">No ignored updates.</td></tr>`;
    } else {
      body.innerHTML = `<tr><td colspan="5" class="muted">${baseRows.length ? "No matching updates." : "All apps are up to date!"}</td></tr>`;
    }
    return;
  }
  body.innerHTML = rows
    .map((u) => {
      const busy = updatingAppIds.has(u.id);
      if (showIgnoredUpdates) {
        return `<tr>
          <td title="${escapeHtml(u.name)}"><strong>${escapeHtml(u.name)}</strong></td>
          <td class="mono" title="${escapeHtml(u.id)}">${escapeHtml(u.id)}</td>
          <td class="mono" title="${escapeHtml(u.current)}">${escapeHtml(u.current)}</td>
          <td class="mono" title="${escapeHtml(u.version)}">${escapeHtml(u.version)}</td>
          <td style="text-align:right">
            <button class="btn-ghost-sm" style="padding:5px 10px;font-size:12px" data-upd-unignore="${escapeHtml(u.id)}" data-upd-name="${escapeHtml(u.name)}">Restore</button>
          </td>
        </tr>`;
      }
      return `<tr>
        <td title="${escapeHtml(u.name)}"><strong>${escapeHtml(u.name)}</strong></td>
        <td class="mono" title="${escapeHtml(u.id)}">${escapeHtml(u.id)}</td>
        <td class="mono" title="${escapeHtml(u.current)}">${escapeHtml(u.current)}</td>
        <td class="mono" title="${escapeHtml(u.version)}" style="color:#10b981">${escapeHtml(u.version)}</td>
        <td style="text-align:right;white-space:nowrap">
          <button class="btn-ghost-sm" style="padding:5px 9px;font-size:12px;margin-right:4px" data-upd-ignore="${escapeHtml(u.id)}" data-upd-name="${escapeHtml(u.name)}" ${busy ? "disabled" : ""}>Ignore</button>
          <button class="btn-primary" style="padding:6px 11px;font-size:12px" data-upd-mgr="${escapeHtml(u.manager)}" data-upd-id="${escapeHtml(u.id)}" data-upd-name="${escapeHtml(u.name)}" ${busy ? "disabled" : ""}>${busy ? "Updating…" : "Update"}</button>
        </td>
      </tr>`;
    })
    .join("");
}

let installingRuntimeIds = new Set();

async function loadRuntimes() {
  const host = document.getElementById("runtimesGrid");
  if (!host || window.__platformMeta?.platform !== "windows") return;
  try {
    const data = await api("/api/runtimes/status");
    const items = data.items || [];
    host.innerHTML = items
      .map((rt) => {
        const busy = installingRuntimeIds.has(rt.id);
        return `<div class="action-card" style="background:rgba(9,14,26,0.58);border:1px solid var(--border);border-radius:12px;padding:15px;display:flex;flex-direction:column;gap:8px">
          <h3 style="margin:0;font-size:15px">${escapeHtml(rt.name)}</h3>
          <div>
            ${rt.installed
              ? `<span class="chip emerald-chip">✓ Installed</span>`
              : `<span class="chip">Not installed</span>`}
          </div>
          <p style="margin:0;font-size:12px;color:var(--muted);flex:1">${escapeHtml(rt.desc)}</p>
          <button class="${rt.installed ? "btn-secondary" : "btn-primary"}" style="padding:7px 12px;font-size:12.5px;width:fit-content" data-rt-install="${escapeHtml(rt.id)}" data-rt-name="${escapeHtml(rt.name)}" ${busy ? "disabled" : ""}>${busy ? "Installing…" : (rt.installed ? "Install / Repair" : "Install")}</button>
        </div>`;
      })
      .join("");
  } catch (err) {
    host.innerHTML = `<div class="muted">Failed to check runtimes: ${escapeHtml(err.message)}</div>`;
  }
}

document.getElementById("btnRefreshRuntimes")?.addEventListener("click", loadRuntimes);

// Windows-only Bloatware Remover inside App Remove
let winBloatItems = [];
const removingBloatIds = new Set();

function renderWinBloat() {
  const host = document.getElementById("winBloatList");
  const chip = document.getElementById("winBloatChip");
  if (!host) return;
  const installedCount = winBloatItems.filter((x) => x.installed).length;
  const cntBadge = document.getElementById("countBloat");
  if (cntBadge) cntBadge.textContent = String(installedCount);
  if (chip) chip.textContent = `${installedCount} installed · ${winBloatItems.length - installedCount} removed`;
  if (!winBloatItems.length) {
    host.innerHTML = `<div class="muted">No optional Windows apps found.</div>`;
    return;
  }
  const sorted = [...winBloatItems].sort((a, b) => Number(Boolean(b.installed)) - Number(Boolean(a.installed)));
  host.innerHTML = sorted
    .map((it) => {
      const busy = removingBloatIds.has(it.id);
      return `<label class="dr-item" style="align-items:center">
        <input type="checkbox" data-bloat-id="${escapeHtml(it.id)}" ${it.installed && !busy ? "" : "disabled"} />
        <div class="dr-item-body">
          <div class="dr-path"><strong>${escapeHtml(it.name)}</strong> <span class="muted" style="font-size:11.5px;margin-left:6px">${escapeHtml(it.desc)}</span></div>
        </div>
        <span class="chip ${it.installed ? "" : "emerald-chip"}" style="margin-right:8px">${it.installed ? "Installed" : "Removed ✓"}</span>
        <button type="button" class="${it.installed ? "btn-danger btn-xs" : "btn-primary btn-xs"}" data-bloat-remove="${escapeHtml(it.id)}" data-bloat-name="${escapeHtml(it.name)}" ${!it.installed || busy ? "disabled" : ""}>${busy ? "Removing…" : (it.installed ? "Remove" : "Removed")}</button>
      </label>`;
    })
    .join("");
  syncSelectAllBtn("btnSelectAllBloat", '#winBloatList input[data-bloat-id]:not(:disabled)');
}

async function loadWinBloat() {
  const host = document.getElementById("winBloatList");
  if (!host || window.__platformMeta?.platform !== "windows") return;
  host.innerHTML = `<div class="muted">Scanning installed Windows built-in apps…</div>`;
  try {
    const data = await api("/api/win/bloat/status");
    winBloatItems = data.items || [];
    renderWinBloat();
  } catch (err) {
    host.innerHTML = `<div class="muted">Failed to scan Windows apps: ${escapeHtml(err.message)}</div>`;
  }
}

async function removeWinBloat(ids, label) {
  if (!ids.length) return;
  ids.forEach((id) => removingBloatIds.add(id));
  renderWinBloat();
  try {
    const res = await api("/api/win/bloat/remove", {
      method: "POST",
      body: JSON.stringify({ ids }),
    });
    pollJob(res.job_id, (job) => {
      ids.forEach((id) => removingBloatIds.delete(id));
      toast(job.status === "done" ? `Finished removing ${label}!` : `Failed removing ${label} — check Activity Log.`, job.status === "done" ? "ok" : "err");
      loadWinBloat();
    });
  } catch (err) {
    ids.forEach((id) => removingBloatIds.delete(id));
    toast(err.message, "err");
    renderWinBloat();
  }
}

document.getElementById("btnRefreshBloat")?.addEventListener("click", loadWinBloat);
document.getElementById("btnSelectAllBloat")?.addEventListener("click", () => {
  const boxes = [...document.querySelectorAll("#winBloatList input[data-bloat-id]:not(:disabled)")];
  if (!boxes.length) return;
  const shouldCheck = !boxes.every((c) => c.checked);
  boxes.forEach((c) => { c.checked = shouldCheck; });
  syncSelectAllBtn("btnSelectAllBloat", "#winBloatList input[data-bloat-id]:not(:disabled)");
});
document.getElementById("winBloatList")?.addEventListener("change", (e) => {
  if (e.target.matches("input[data-bloat-id]")) {
    syncSelectAllBtn("btnSelectAllBloat", "#winBloatList input[data-bloat-id]:not(:disabled)");
  }
});
document.getElementById("winBloatList")?.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-bloat-remove]");
  if (!btn || btn.disabled) return;
  e.preventDefault();
  removeWinBloat([btn.dataset.bloatRemove], btn.dataset.bloatName || btn.dataset.bloatRemove);
});
document.getElementById("btnRemoveSelectedBloat")?.addEventListener("click", () => {
  const ids = [...document.querySelectorAll("#winBloatList input[data-bloat-id]:checked")].map((c) => c.dataset.bloatId);
  if (!ids.length) {
    toast("Select at least one installed Windows app first.", "err");
    return;
  }
  removeWinBloat(ids, `${ids.length} Windows app(s)`);
});
document.getElementById("runtimesGrid")?.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-rt-install]");
  if (!btn) return;
  const { rtInstall, rtName } = btn.dataset;
  installingRuntimeIds.add(rtInstall);
  btn.disabled = true;
  btn.textContent = "Installing…";
  try {
    const res = await api("/api/runtimes/install", {
      method: "POST",
      body: JSON.stringify({ id: rtInstall }),
    });
    pollJob(res.job_id, (job) => {
      installingRuntimeIds.delete(rtInstall);
      toast(job.status === "done" ? `${rtName} finished!` : `${rtName} failed — check Activity Log.`, job.status === "done" ? "ok" : "err");
      loadRuntimes();
    });
  } catch (err) {
    installingRuntimeIds.delete(rtInstall);
    toast(err.message, "err");
    loadRuntimes();
  }
});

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

function syncNavUpdateBadge(count, appOnlyCount = null) {
  _hsUpdateCount = appOnlyCount !== null ? appOnlyCount : count;
  const b = document.getElementById("navUpdateBadge");
  if (b) {
    if (count > 0) {
      b.textContent = String(count);
      b.classList.remove("hidden");
    } else {
      b.classList.add("hidden");
    }
  }
  const t = document.getElementById("tabUpdateCount");
  if (t) {
    if (count > 0) {
      t.textContent = String(count);
      t.classList.remove("hidden");
    } else {
      t.classList.add("hidden");
    }
  }
  if (lastStats) renderHealthScore(lastStats);
}

async function loadHealth() {
  try {
    const h = await api("/api/health");
    const isWin = window.__platformMeta?.platform === "windows";
    document.getElementById("hlSb").textContent = h.secure_boot;
    if (isWin) {
      document.getElementById("hlMok").textContent = h.is_admin ? "Admin ✓" : "Standard User";
      document.getElementById("hlMok").style.color = h.is_admin ? "#10b981" : "#94a3b8";
      const adminBtn = document.getElementById("btnRelaunchAdmin");
      if (adminBtn) adminBtn.classList.toggle("hidden", Boolean(h.is_admin));
    } else {
      document.getElementById("hlMok").textContent = h.ublue_mok_enrolled ? "Enrolled ✓" : "Not Enrolled";
      document.getElementById("hlMok").style.color = h.ublue_mok_enrolled ? "#10b981" : "#fbbf24";
    }
    document.getElementById("hlSwap").textContent = h.swappiness;
    document.getElementById("hlDirty").textContent = h.dirty_ratio;
    document.getElementById("hlVfs").textContent = h.vfs_cache_pressure;
    document.getElementById("hlShader").textContent = h.steam_shader_human;
    document.getElementById("hlFailed").textContent = h.failed_services;
    document.getElementById("hlOstree").textContent = h.rpm_ostree;
    updateHsFromHealth(h);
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

let _lastBaText = "";
let _baHideTimer = null;
function showBeforeAfter(title, rows) {
  const card = document.getElementById("baCard");
  const titleEl = document.getElementById("baTitle");
  const rowsEl = document.getElementById("baRows");
  if (!card || !titleEl || !rowsEl) return;
  titleEl.textContent = title;
  rowsEl.innerHTML = rows
    .map((r) => `<div class="ba-row"><span>${escapeHtml(r.label)}</span><strong>${escapeHtml(r.value)}</strong></div>`)
    .join("");
  _lastBaText = `Bonjohr Optimizer — ${title}\n` + rows.map((r) => `• ${r.label}: ${r.value}`).join("\n");
  card.classList.remove("hidden");
  if (_baHideTimer) clearTimeout(_baHideTimer);
  _baHideTimer = setTimeout(() => {
    card.classList.add("hidden");
    _baHideTimer = null;
  }, 5000);
}

document.getElementById("baClose")?.addEventListener("click", () => {
  if (_baHideTimer) {
    clearTimeout(_baHideTimer);
    _baHideTimer = null;
  }
  document.getElementById("baCard")?.classList.add("hidden");
});
document.getElementById("baCopy")?.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(_lastBaText);
    toast("Optimization summary copied!", "ok");
  } catch {
    toast("Could not copy to clipboard.", "err");
  }
});

let _hsUpdateCount = 0;
let _hsOsHasUpdate = null; // null = unchecked, true = update available, false = up to date
let _hsJunkBytes = null;
let _hsOsHealth = null; // { ok: boolean, label: string }
let _hsAntivirus = null; // Windows Defender status payload
let _lastHealthScore = null;
let _fixAllRunning = false;

function updateHsFromHealth(h) {
  if (!h) return;
  const isWin = window.__platformMeta?.platform === "windows";
  if (isWin) {
    const def = String(h.swappiness || "").toLowerCase();
    if (def === "enabled") _hsOsHealth = { ok: true, label: "Defender On ✓" };
    else if (def === "disabled") _hsOsHealth = { ok: false, label: "Defender Off" };
    else _hsOsHealth = null;
  } else {
    const raw = String(h.failed_services || "");
    const m = raw.match(/(\d+)\s+loaded units listed/i);
    if (m) {
      const count = Number(m[1]);
      _hsOsHealth = count === 0
        ? { ok: true, label: "Services OK ✓" }
        : { ok: false, label: `${count} Failed Service${count === 1 ? "" : "s"}` };
    } else if (/no failed units/i.test(raw)) {
      _hsOsHealth = { ok: true, label: "Services OK ✓" };
    } else {
      _hsOsHealth = null;
    }
  }
  if (lastStats) renderHealthScore(lastStats);
}

function updateHsFromCleanup(items) {
  if (!Array.isArray(items)) return;
  const isWin = window.__platformMeta?.platform === "windows";
  const targets = isWin ? new Set(["win_temp"]) : new Set(["thumbnails", "pip_cache", "font_cache"]);
  let total = 0;
  for (const item of items) {
    if (targets.has(item.id)) total += Number(item.size_bytes || 0);
  }
  _hsJunkBytes = total;
  if (lastStats) renderHealthScore(lastStats);
}

function refreshHsBackground() {
  api("/api/health").then(updateHsFromHealth).catch(() => {});
  api("/api/cleanup/scan").then((d) => updateHsFromCleanup(d.items)).catch(() => {});
  if (window.__platformMeta?.platform === "windows") {
    api("/api/antivirus/status").then((av) => {
      _hsAntivirus = av;
      if (lastStats) renderHealthScore(lastStats);
    }).catch(() => {});
  }
}

function renderHealthScore(s) {
  const arc = document.getElementById("hsArc");
  const num = document.getElementById("hsNum");
  const lbl = document.getElementById("hsLabel");
  const chipsHost = document.getElementById("hsChips");
  if (!arc || !num || !lbl || !chipsHost || !s) return;

  let score = 100;
  const chips = [];

  // 1. Power Plan (-15)
  const pp = String(s.power_profile || "").toLowerCase();
  const isPerf = pp.includes("e9a42b02") || pp.includes("8c5e7fda") || pp.includes("throughput") || pp.includes("latency");
  const isSaver = pp.includes("a1841308") || pp.includes("powersave") || pp.includes("power-saver");
  if (isPerf) chips.push({ t: "Perf Plan ✓", c: "emerald-chip", nav: "tweaks" });
  else if (isSaver) { score -= 15; chips.push({ t: "Power Saver", c: "", nav: "tweaks" }); }
  else if (!pp || pp === "unknown") { score -= 15; chips.push({ t: "Power Plan ?", c: "", nav: "tweaks" }); }
  else { score -= 15; chips.push({ t: "Balanced Plan", c: "", nav: "tweaks" }); }

  const isWinHs = window.__platformMeta?.platform === "windows";

  // 2. OS Update (-10)
  if (_hsOsHasUpdate === true) {
    score -= 10;
    chips.push({ t: isWinHs ? "Windows Update Available" : "Bazzite Update Available", c: "", nav: "updates" });
  } else if (_hsOsHasUpdate === false) {
    chips.push({ t: isWinHs ? "Windows Up to Date ✓" : "Bazzite Up to Date ✓", c: "emerald-chip", nav: "updates" });
  }

  // 3. Temp / Junk Cache (-10 if >1 GB, -5 if >500 MB)
  if (_hsJunkBytes !== null) {
    const mb = _hsJunkBytes / (1024 * 1024);
    if (mb > 1024) {
      score -= 10;
      chips.push({ t: `Junk ${fmtBytes(_hsJunkBytes)}`, c: "", nav: "storage" });
    } else if (mb > 500) {
      score -= 5;
      chips.push({ t: `Junk ${fmtBytes(_hsJunkBytes)}`, c: "", nav: "storage" });
    } else {
      chips.push({ t: "Temp Clean ✓", c: "emerald-chip", nav: "storage" });
    }
  }

  // 4. Antivirus (Windows only; Disk, GPU Temp, and Bazzite Services checks hidden)
  if (isWinHs) {
    if (_hsAntivirus && _hsAntivirus.available) {
      const activeThreats = Number(_hsAntivirus.active_threats || 0);
      const sigAge = typeof _hsAntivirus.sig_age_days === "number" ? _hsAntivirus.sig_age_days : null;
      if (activeThreats > 0) {
        score -= 20;
        chips.push({ t: `${activeThreats} Threat${activeThreats === 1 ? "" : "s"} Found`, c: "", nav: "protection", focus: "winAntivirusCard" });
      } else if (_hsAntivirus.realtime_enabled === false) {
        score -= 15;
        chips.push({ t: "Defender Off", c: "", nav: "protection", focus: "winAntivirusCard" });
      } else if (sigAge !== null && sigAge > 7) {
        score -= 10;
        chips.push({ t: `AV Defs Outdated (${sigAge}d)`, c: "", nav: "protection", focus: "winAntivirusCard" });
      } else if (_hsAntivirus.realtime_enabled === true) {
        chips.push({ t: "Defender Protected ✓", c: "emerald-chip", nav: "protection", focus: "winAntivirusCard" });
      }
    } else if (_hsOsHealth) {
      if (_hsOsHealth.ok) {
        chips.push({ t: _hsOsHealth.label, c: "emerald-chip", nav: "tweaks" });
      } else {
        score -= 15;
        chips.push({ t: _hsOsHealth.label, c: "", nav: "tweaks" });
      }
    }
  }

  // 5. Pending App Updates (-3 each, max -15)
  if (_hsUpdateCount > 0) {
    score -= Math.min(15, _hsUpdateCount * 3);
    chips.push({ t: `${_hsUpdateCount} update${_hsUpdateCount === 1 ? "" : "s"}`, c: "", nav: "updates" });
  }

  score = Math.max(0, Math.min(100, Math.round(score)));
  const circ = 219.9;
  arc.style.strokeDashoffset = (circ * (1 - score / 100)).toFixed(1);
  const color = score >= 80 ? "#10b981" : score >= 55 ? "#f59e0b" : "#fb7185";
  arc.style.stroke = color;
  num.textContent = String(score);
  lbl.textContent = score >= 80 ? "Optimal" : score >= 55 ? "Good" : "Needs Attention";
  lbl.className = `chip ${score >= 80 ? "emerald-chip" : ""}`;
  chipsHost.innerHTML = chips
    .map((ch) => `<span class="chip ${ch.c}" data-hs-nav="${ch.nav}"${ch.focus ? ` data-hs-focus="${ch.focus}"` : ""} title="Open ${escapeHtml(ch.nav)}">${escapeHtml(ch.t)}</span>`)
    .join("");

  _lastHealthScore = score;
  const protScoreChip = document.getElementById("protScoreChip");
  if (protScoreChip) {
    protScoreChip.textContent = `Health Score: ${score}%`;
    protScoreChip.style.color = color;
    protScoreChip.style.borderColor = `${color}55`;
  }
  const fixBtn = document.getElementById("btnFixAll");
  if (fixBtn && !_fixAllRunning) {
    const isMax = score >= 100;
    fixBtn.disabled = isMax;
    fixBtn.title = isMax ? "System Health Score is already 100%." : "";
  }
}

document.getElementById("hsChips")?.addEventListener("click", (e) => {
  const chip = e.target.closest("[data-hs-nav]");
  if (chip?.dataset.hsNav) {
    switchView(chip.dataset.hsNav);
    if (chip.dataset.hsFocus) {
      setTimeout(() => {
        document.getElementById(chip.dataset.hsFocus)?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 120);
    }
  }
});

document.getElementById("btnFixAll")?.addEventListener("click", async () => {
  const btn = document.getElementById("btnFixAll");
  if (_fixAllRunning || (_lastHealthScore !== null && _lastHealthScore >= 100)) return;
  const beforeRam = lastStats?.memory?.used_pct ?? 0;
  _fixAllRunning = true;
  btn.disabled = true;
  btn.textContent = "Optimizing…";
  try {
    const gmRes = await api("/api/gamemode/run", {
      method: "POST",
      body: JSON.stringify({ power_profile: true, trim_ram: true, flush_dns: true, close_pids: [] }),
    });
    const isWin = window.__platformMeta?.platform === "windows";
    const clTargets = isWin ? ["win_temp"] : ["thumbnails", "pip_cache", "font_cache"];
    const clRes = await api("/api/cleanup/run", {
      method: "POST",
      body: JSON.stringify({ targets: clTargets }),
    });
    let freedHuman = "0 B";
    await new Promise((resolve) => pollJob(clRes.job_id, (job) => { freedHuman = job?.result?.freed_human || freedHuman; resolve(); }));
    await new Promise((resolve) => pollJob(gmRes.job_id, () => resolve()));
    let avUpdatedLabel = null;
    if (isWin && _hsAntivirus && _hsAntivirus.available && typeof _hsAntivirus.sig_age_days === "number" && _hsAntivirus.sig_age_days > 7) {
      try {
        const avRes = await api("/api/antivirus/update", { method: "POST", body: "{}" });
        await new Promise((resolve) => pollJob(avRes.job_id, (job) => {
          avUpdatedLabel = job?.status === "done" ? "Updated ✓" : "Update failed";
          resolve();
        }));
      } catch {
        avUpdatedLabel = "Update failed";
      }
    }
    refreshHsBackground();
    await refreshStats();
    const afterRam = lastStats?.memory?.used_pct ?? beforeRam;
    const summaryRows = [
      { label: "RAM Usage", value: `${beforeRam.toFixed(1)}% → ${afterRam.toFixed(1)}%` },
      { label: "Temp Freed", value: freedHuman },
      { label: "Power Plan", value: isWin ? "Ultimate Performance" : "Gaming Performance" },
      { label: "DNS Cache", value: "Flushed ✓" },
    ];
    if (avUpdatedLabel) summaryRows.push({ label: "AV Definitions", value: avUpdatedLabel });
    showBeforeAfter("Fix All Optimization Complete", summaryRows);
    toast("Fix All finished!", "ok");
  } catch (err) {
    toast(`Fix All error: ${err.message}`, "err");
  } finally {
    _fixAllRunning = false;
    btn.textContent = "Fix All";
    const isMax = _lastHealthScore !== null && _lastHealthScore >= 100;
    btn.disabled = isMax;
    btn.title = isMax ? "System Health Score is already 100%." : "";
  }
});

// Active Ports tab inside Task Manager
let activePorts = [];
async function loadPorts() {
  const body = document.getElementById("portsBody");
  if (!body) return;
  try {
    const data = await api("/api/network/ports");
    activePorts = data.items || [];
    renderPorts();
  } catch (err) {
    if (!activePorts.length) {
      body.innerHTML = `<tr><td colspan="6" class="muted">Failed to load ports: ${escapeHtml(err.message)}</td></tr>`;
    }
  }
}

function renderPorts() {
  const body = document.getElementById("portsBody");
  if (!body) return;
  const q = (document.getElementById("tmSearch")?.value || "").trim().toLowerCase();
  const rows = activePorts.filter(
    (p) => !q || String(p.port).includes(q) || String(p.name).toLowerCase().includes(q) || String(p.pid).includes(q)
  );
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="6" class="muted">No matching listening ports.</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map(
      (p) => `<tr>
        <td class="mono" style="color:var(--accent);font-weight:700">${p.port}</td>
        <td><span class="chip">${escapeHtml(p.proto)}</span></td>
        <td class="mono" title="${escapeHtml(p.address)}">${escapeHtml(p.address)}</td>
        <td title="${escapeHtml(p.name)}"><strong>${escapeHtml(p.name)}</strong></td>
        <td class="mono">${p.pid || "—"}</td>
        <td style="text-align:right">${p.can_stop ? `<button class="btn-danger btn-xs" data-port-kill="${p.pid}" data-port-num="${p.port}" data-port-name="${escapeHtml(p.name)}">Kill</button>` : `<span class="muted" style="font-size:11px">Protected</span>`}</td>
      </tr>`
    )
    .join("");
}

document.getElementById("portsBody")?.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-port-kill]");
  if (!btn) return;
  const pid = Number(btn.dataset.portKill);
  const port = btn.dataset.portNum;
  const name = btn.dataset.portName;
  btn.disabled = true;
  try {
    await api("/api/processes/kill", { method: "POST", body: JSON.stringify({ pid, force: true }) });
    toast(`Closed ${name} (port ${port}).`, "ok");
    loadPorts();
  } catch (err) {
    btn.disabled = false;
    toast(err.message, "err");
  }
});

// Cross-platform Settings Profile Export / Import (Windows <-> Bazzite)
document.getElementById("btnExportProfile")?.addEventListener("click", async () => {
  try {
    const s = await api("/api/settings/app");
    const profile = {
      format: "bonjohr-profile-v1",
      ui_settings: settings,
      ignored_updates: [...ignoredUpdateIds],
      auto_ram_trim: Boolean(s.auto_ram_trim),
      auto_ram_threshold: Number(s.auto_ram_threshold || 85),
      auto_clean_enabled: Boolean(s.auto_clean_enabled),
      auto_clean_interval_hours: Number(s.auto_clean_interval_hours || 168),
      close_to_tray: Boolean(s.close_to_tray),
      auto_game_mode: Boolean(s.auto_game_mode),
    };
    const blob = new Blob([JSON.stringify(profile, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "bonjohr-profile.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast("Profile exported (bonjohr-profile.json)!", "ok");
  } catch (err) {
    toast(`Export failed: ${err.message}`, "err");
  }
});

document.getElementById("btnImportProfile")?.addEventListener("click", () => {
  document.getElementById("importProfileInput")?.click();
});

document.getElementById("importProfileInput")?.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  e.target.value = "";
  if (!file) return;
  try {
    const parsed = JSON.parse(await file.text());
    if (!parsed || typeof parsed !== "object" || !parsed.ui_settings) {
      throw new Error("Invalid bonjohr-profile.json file.");
    }
    settings = { ...DEFAULT_SETTINGS, ...parsed.ui_settings };
    if (Array.isArray(parsed.ignored_updates)) {
      ignoredUpdateIds = new Set(parsed.ignored_updates.map(String));
    }
    localStorage.setItem("bonjohr_settings", JSON.stringify(settings));
    localStorage.setItem("bonjohr_ignored_updates", JSON.stringify([...ignoredUpdateIds]));
    await api("/api/settings/app", {
      method: "POST",
      body: JSON.stringify({
        ui_settings: settings,
        ignored_updates: [...ignoredUpdateIds],
        auto_ram_trim: Boolean(parsed.auto_ram_trim),
        auto_ram_threshold: Number(parsed.auto_ram_threshold || 85),
        auto_clean_enabled: Boolean(parsed.auto_clean_enabled),
        auto_clean_interval_hours: Number(parsed.auto_clean_interval_hours || 168),
        close_to_tray: Boolean(parsed.close_to_tray),
        auto_game_mode: Boolean(parsed.auto_game_mode),
      }),
    });
    applySettings();
    loadAppSettings();
    toast("Profile imported & applied!", "ok");
  } catch (err) {
    toast(`Import failed: ${err.message}`, "err");
  }
});

let _tmInFlight = false;
async function loadTaskManager() {
  if (_tmInFlight) return;
  _tmInFlight = true;
  try {
    tmData = await api("/api/processes");
    renderTaskManager();
  } catch (err) {
    // Keep last good snapshot on transient poll errors instead of flashing an empty error row
    const hasRows = (tmData.apps && tmData.apps.length > 0) || (tmData.processes && tmData.processes.length > 0);
    if (!hasRows) {
      const body = document.getElementById("tmBody");
      if (body) body.innerHTML = `<tr><td colspan="8" class="muted">Failed to load processes: ${escapeHtml(err.message)}</td></tr>`;
    }
  } finally {
    _tmInFlight = false;
  }
}

function renderTaskManager() {
  const sum = tmData.summary || {};
  const isGrouped = tmFilter === "apps";
  const lbl = document.getElementById("tmTotalLabel");
  if (lbl) lbl.textContent = isGrouped ? "Running Apps" : "Total Processes";
  document.getElementById("tmTotalProcs").textContent = isGrouped ? (sum.total_apps ?? "—") : (sum.total_procs ?? "—");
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
  const existing = new Map();
  for (const tr of body.querySelectorAll("tr[data-row-key]")) {
    existing.set(tr.dataset.rowKey, tr);
  }
  for (const tr of Array.from(body.children)) {
    if (!tr.dataset || !tr.dataset.rowKey) tr.remove();
  }
  const desired = [];
  const keepKeys = new Set();
  for (const p of rows) {
    const key = isGrouped ? `app:${p.name}` : `pid:${p.pid}`;
    keepKeys.add(key);
    const cpuW = Math.min(100, Number(p.cpu_pct || 0));
    const gpuW = Math.min(100, Number(p.gpu_pct || 0));
    const pidsAttr = Array.isArray(p.pids) ? p.pids.join(",") : String(p.pid);
    const actionHtml = p.can_stop
      ? `<button class="btn-danger btn-xs" data-kill-pids="${escapeHtml(pidsAttr)}" data-kill-pid="${p.pid}" data-kill-name="${escapeHtml(p.name)}" data-kill-grouped="${isGrouped ? "1" : "0"}">Force Stop</button>`
      : `<span class="muted" style="font-size:11px">—</span>`;
    const pidCell = isGrouped ? "" : `<td class="mono">${p.pid}</td>`;
    const nextHtml = `${pidCell}<td><strong>${escapeHtml(p.name)}</strong></td><td class="mono"><span class="cell-meter"><span class="cell-bar cpu"><i style="width:${cpuW.toFixed(0)}%"></i></span>${Number(p.cpu_pct || 0).toFixed(1)}%</span></td><td class="mono">${p.gpu_pct > 0 ? `<span class="cell-meter"><span class="cell-bar gpu"><i style="width:${gpuW.toFixed(0)}%"></i></span>${p.gpu_pct}%</span>` : "—"}</td><td class="mono">${Number(p.rss_mb || 0).toFixed(1)} MB</td><td class="mono">${p.vram_mb > 0 ? `<span class="gpu-tag">${p.vram_mb} MB</span>` : "—"}</td><td style="text-align:right">${actionHtml}</td>`;
    let tr = existing.get(key);
    if (!tr) {
      tr = document.createElement("tr");
      tr.dataset.rowKey = key;
      tr.innerHTML = nextHtml;
      tr.dataset.sig = nextHtml;
    } else if (tr.dataset.sig !== nextHtml) {
      tr.innerHTML = nextHtml;
      tr.dataset.sig = nextHtml;
    }
    desired.push(tr);
  }
  for (const [k, tr] of existing.entries()) {
    if (!keepKeys.has(k)) tr.remove();
  }
  let cursor = body.firstChild;
  for (const tr of desired) {
    if (tr !== cursor) body.insertBefore(tr, cursor);
    else cursor = cursor.nextSibling;
  }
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
  const isPorts = tmFilter === "ports";
  document.getElementById("tmTableWrap")?.classList.toggle("hidden", isPorts);
  document.getElementById("portsTableWrap")?.classList.toggle("hidden", !isPorts);
  if (isPorts) loadPorts();
  else renderTaskManager();
});
document.getElementById("tmSearch").addEventListener("input", () => {
  if (tmFilter === "ports") renderPorts();
  else renderTaskManager();
});
document.getElementById("btnTmRefresh").addEventListener("click", () => {
  if (tmFilter === "ports") loadPorts();
  else loadTaskManager();
});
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

document.getElementById("btnRelaunchAdmin")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/app/relaunch-admin", { method: "POST", body: "{}" });
    if (res.ok) {
      toast("Restarting as Administrator…", "info");
      setTimeout(() => window.close(), 200);
    }
  } catch (err) {
    toast(err.message, "err");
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
let _lastSpecs = null;
async function loadHardwareSpecs() {
  try {
    const sp = await api("/api/hardware/specs");
    _lastSpecs = sp;
    const set = (id, v) => {
      const el = document.getElementById(id);
      if (el) el.textContent = v || "—";
    };
    set("specCpu", sp.cpu);
    set("specGpu", sp.gpu);
    set("specRam", sp.ram);
    set("specBoard", sp.motherboard);
    set("specStorage", sp.storage);
    set("specOs", sp.os);
  } catch {}
}

document.getElementById("btnCopySpecs")?.addEventListener("click", async () => {
  if (!_lastSpecs) await loadHardwareSpecs();
  if (!_lastSpecs) return;
  const txt = [
    "PC Specs (Bonjohr Optimizer)",
    `• CPU: ${_lastSpecs.cpu || "—"}`,
    `• GPU: ${_lastSpecs.gpu || "—"}`,
    `• RAM: ${_lastSpecs.ram || "—"}`,
    `• Motherboard: ${_lastSpecs.motherboard || "—"}`,
    `• Storage: ${_lastSpecs.storage || "—"}`,
    `• OS: ${_lastSpecs.os || "—"}`,
  ].join("\n");
  try {
    await navigator.clipboard.writeText(txt);
    toast("Hardware specs copied!", "ok");
  } catch {
    toast("Could not copy specs.", "err");
  }
});

document.getElementById("btnGpuDriverCheck")?.addEventListener("click", () => {
  window.open("https://www.nvidia.com/Download/index.aspx", "_blank");
});

async function loadWinutilTweaks() {
  const host = document.getElementById("winutilList");
  if (!host || window.__platformMeta?.platform !== "windows") return;
  try {
    const data = await api("/api/tweaks/winutil");
    const items = data.items || [];
    host.innerHTML = items
      .map(
        (tw) => `<div class="setting-row toggle-row">
          <div>
            <strong style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">${escapeHtml(tw.name)}${tw.needs_admin ? `<span class="chip" style="font-size:10px;padding:1px 7px">Admin</span>` : ""}</strong>
            <span>${escapeHtml(tw.desc)}</span>
          </div>
          <label class="switch" aria-label="Toggle ${escapeHtml(tw.name)}">
            <input type="checkbox" data-winutil-id="${escapeHtml(tw.id)}" ${tw.enabled ? "checked" : ""} />
            <span class="slider"></span>
          </label>
        </div>`
      )
      .join("");
  } catch (err) {
    host.innerHTML = `<div class="muted">Failed to load tweaks: ${escapeHtml(err.message)}</div>`;
  }
}

document.getElementById("btnRefreshWinutil")?.addEventListener("click", loadWinutilTweaks);
document.getElementById("winutilList")?.addEventListener("change", async (e) => {
  const chk = e.target.closest("[data-winutil-id]");
  if (!chk) return;
  const id = chk.dataset.winutilId;
  const enabled = chk.checked;
  chk.disabled = true;
  try {
    const res = await api("/api/tweaks/winutil", {
      method: "POST",
      body: JSON.stringify({ id, enabled }),
    });
    toast(res.message || "Tweak updated!", "ok");
    if (Array.isArray(res.items)) loadWinutilTweaks();
  } catch (err) {
    chk.checked = !enabled;
    toast(err.message, "err");
  } finally {
    chk.disabled = false;
  }
});

document.getElementById("btnRefreshHealth").addEventListener("click", () => {
  loadTweaks();
  loadHealth();
  loadHardwareSpecs();
  if (window.__platformMeta?.platform === "windows") loadAntivirusStatus(true);
});

let _avBusy = false;
function setAvButtonsDisabled(disabled) {
  ["btnAvQuickScan", "btnAvFullScan", "btnAvUpdateDefs", "btnAvCustomScan", "btnAvEnableRtp"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.disabled = disabled;
  });
}

async function loadAntivirusStatus(force = false) {
  if (window.__platformMeta?.platform !== "windows") return;
  const chip = document.getElementById("avStatusChip");
  const rtpEl = document.getElementById("avRtp");
  const sigEl = document.getElementById("avSigUpdated");
  const thrEl = document.getElementById("avActiveThreats");
  const qEl = document.getElementById("avLastQuick");
  const listEl = document.getElementById("avThreatsList");
  const enableBtn = document.getElementById("btnAvEnableRtp");
  if (!chip || !rtpEl || !sigEl || !thrEl || !qEl || !listEl) return;
  try {
    const d = await api(`/api/antivirus/status${force ? "?refresh=1" : ""}`);
    _hsAntivirus = d;
    if (lastStats) renderHealthScore(lastStats);
    const protSecVal = document.getElementById("protSecVal");
    if (protSecVal && window.__platformMeta?.platform === "windows") {
      if (!d.available) protSecVal.textContent = "Unavailable";
      else if (Number(d.active_threats || 0) > 0) protSecVal.textContent = `${d.active_threats} Threat(s)`;
      else protSecVal.textContent = d.realtime_enabled ? "Protected" : "Off";
    }
    if (!d.available) {
      chip.textContent = "Unavailable";
      chip.className = "chip";
      rtpEl.textContent = "N/A";
      sigEl.textContent = "—";
      thrEl.textContent = "—";
      qEl.textContent = "—";
      if (enableBtn) enableBtn.classList.add("hidden");
      listEl.innerHTML = `<div class="muted" style="font-size:12.5px">${escapeHtml(d.error || "Microsoft Defender is unavailable on this system.")}</div>`;
      return;
    }
    const active = Number(d.active_threats || 0);
    const sigAge = typeof d.sig_age_days === "number" ? d.sig_age_days : null;
    const isProtected = d.realtime_enabled === true && active === 0 && (sigAge === null || sigAge <= 7);
    chip.textContent = active > 0
      ? `${active} Threat${active === 1 ? "" : "s"}`
      : (d.realtime_enabled === false ? "Protection Off" : (sigAge !== null && sigAge > 7 ? "Defs Outdated" : "Protected"));
    chip.className = `chip ${isProtected ? "emerald-chip" : ""}`;
    rtpEl.textContent = d.realtime_enabled === true ? "On" : (d.realtime_enabled === false ? "Off" : "Unknown");
    rtpEl.style.color = d.realtime_enabled === true ? "#10b981" : "#fb7185";
    sigEl.textContent = d.sig_updated
      ? `${d.sig_updated}${sigAge !== null ? ` (${sigAge}d ago)` : ""}`
      : (d.sig_version ? `v${d.sig_version}` : "—");
    sigEl.style.color = sigAge !== null && sigAge > 7 ? "#f59e0b" : "";
    thrEl.textContent = String(active);
    thrEl.style.color = active > 0 ? "#fb7185" : "#10b981";
    qEl.textContent = d.last_quick_scan || "Never";
    if (enableBtn) enableBtn.classList.toggle("hidden", d.realtime_enabled !== false);
    const threats = Array.isArray(d.threats) ? d.threats : [];
    if (!threats.length) {
      listEl.innerHTML = `<div class="muted" style="font-size:12.5px">No recent threats detected.</div>`;
    } else {
      listEl.innerHTML = threats.map((t) => {
        const badgeColor = t.active ? "#fb7185" : "#10b981";
        return `<div class="setting-row" style="align-items:flex-start;gap:12px">
          <div style="min-width:0;flex:1">
            <strong style="display:block;font-size:13px">${escapeHtml(t.name || "Unknown threat")}</strong>
            <span class="muted" style="font-size:11.5px;display:block;word-break:break-all">${escapeHtml([t.severity, t.time, t.path].filter(Boolean).join(" · "))}</span>
          </div>
          <span class="chip" style="color:${badgeColor};border-color:${badgeColor}55;background:${badgeColor}18;flex-shrink:0">${escapeHtml(t.active ? "Active" : (t.action || "Mitigated"))}</span>
        </div>`;
      }).join("");
    }
  } catch (err) {
    chip.textContent = "Error";
    chip.className = "chip";
    listEl.innerHTML = `<div class="muted" style="font-size:12.5px">Failed to load Defender status: ${escapeHtml(err.message)}</div>`;
  }
}

async function runAvJob(endpoint, payload, startMsg) {
  if (_avBusy) return;
  _avBusy = true;
  setAvButtonsDisabled(true);
  toast(startMsg, "info");
  try {
    const res = await api(endpoint, { method: "POST", body: JSON.stringify(payload || {}) });
    await new Promise((resolve) => pollJob(res.job_id, (job) => {
      if (job?.status === "done") toast(`${job.title} completed!`, "ok");
      else toast(`${job?.title || "Operation"} finished with errors.`, "err");
      resolve();
    }));
    await loadAntivirusStatus(true);
  } catch (err) {
    toast(`Antivirus error: ${err.message}`, "err");
  } finally {
    _avBusy = false;
    setAvButtonsDisabled(false);
  }
}

document.getElementById("btnWinRepair")?.addEventListener("click", async () => {
  const btn = document.getElementById("btnWinRepair");
  if (!btn || btn.disabled) return;
  btn.disabled = true;
  btn.textContent = "Repairing…";
  toast("Starting DISM + SFC repair (this can take several minutes)…", "info");
  try {
    const res = await api("/api/win/repair", { method: "POST", body: "{}" });
    await new Promise((resolve) => pollJob(res.job_id, (job) => {
      if (job?.status === "done") toast("Windows repair complete!", "ok");
      else toast("Repair finished with errors — check Activity Log.", "err");
      resolve();
    }));
  } catch (err) {
    toast(`Repair error: ${err.message}`, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Repair Windows";
  }
});

let _essentialsItems = [];
const _essentialsSelected = new Set();

function syncEssentialsBtn() {
  const btn = document.getElementById("btnInstallEssentials");
  if (!btn) return;
  const n = _essentialsSelected.size;
  btn.disabled = n === 0;
  btn.textContent = `Install Selected (${n})`;
}

function renderEssentials() {
  const grid = document.getElementById("essentialsGrid");
  if (!grid) return;
  if (!_essentialsItems.length) {
    grid.innerHTML = `<div class="muted">No essential apps listed.</div>`;
    return;
  }
  grid.innerHTML = _essentialsItems.map((it) => {
    const checked = _essentialsSelected.has(it.id);
    return `<label class="choice-card${checked ? " active" : ""}" style="flex-direction:row;align-items:flex-start;gap:10px;cursor:${it.installed ? "default" : "pointer"};opacity:${it.installed ? "0.72" : "1"}">
      <input type="checkbox" class="ess-chk" data-ess-id="${escapeHtml(it.id)}" ${checked ? "checked" : ""} ${it.installed ? "disabled" : ""} style="margin-top:3px" />
      <div style="min-width:0;flex:1">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
          <strong style="font-size:13.5px">${escapeHtml(it.name)}</strong>
          <span class="chip ${it.installed ? "emerald-chip" : ""}" style="font-size:10.5px;padding:2px 7px">${it.installed ? "Installed ✓" : escapeHtml(it.category || it.manager)}</span>
        </div>
        <span class="muted" style="font-size:11.5px;display:block;margin-top:3px">${escapeHtml(it.desc || "")}</span>
      </div>
    </label>`;
  }).join("");
  syncEssentialsBtn();
}

async function loadEssentials() {
  const grid = document.getElementById("essentialsGrid");
  const hint = document.getElementById("essentialsHint");
  if (!grid) return;
  const isWin = window.__platformMeta?.platform === "windows";
  if (hint) {
    hint.textContent = isWin
      ? "Pick popular apps (including TickTick & Notion) and install them in one click via Winget."
      : "Pick popular apps (including TickTick & Notion via Cohesion) and install them via Flathub / Homebrew.";
  }
  grid.innerHTML = `<div class="muted">Checking installed apps…</div>`;
  try {
    const data = await api("/api/apps/essentials");
    _essentialsItems = data.items || [];
    for (const id of Array.from(_essentialsSelected)) {
      const match = _essentialsItems.find((x) => x.id === id);
      if (!match || match.installed) _essentialsSelected.delete(id);
    }
    renderEssentials();
  } catch (err) {
    grid.innerHTML = `<div class="muted">Failed to load essentials: ${escapeHtml(err.message)}</div>`;
  }
}

document.getElementById("essentialsGrid")?.addEventListener("change", (e) => {
  const chk = e.target.closest(".ess-chk");
  if (!chk) return;
  const id = chk.dataset.essId;
  if (chk.checked) _essentialsSelected.add(id);
  else _essentialsSelected.delete(id);
  chk.closest(".choice-card")?.classList.toggle("active", chk.checked);
  syncEssentialsBtn();
});

document.getElementById("btnRefreshEssentials")?.addEventListener("click", loadEssentials);
document.getElementById("btnEssentialsSelectMissing")?.addEventListener("click", () => {
  const missing = _essentialsItems.filter((x) => !x.installed);
  if (!missing.length) {
    toast("All essential apps are already installed!", "ok");
    return;
  }
  const allPicked = missing.every((x) => _essentialsSelected.has(x.id));
  _essentialsSelected.clear();
  if (!allPicked) missing.forEach((x) => _essentialsSelected.add(x.id));
  renderEssentials();
});

document.getElementById("btnInstallEssentials")?.addEventListener("click", async () => {
  const ids = Array.from(_essentialsSelected);
  if (!ids.length) return;
  const btn = document.getElementById("btnInstallEssentials");
  btn.disabled = true;
  btn.textContent = "Installing…";
  toast(`Installing ${ids.length} essential app(s)…`, "info");
  try {
    const res = await api("/api/apps/essentials/install", { method: "POST", body: JSON.stringify({ ids }) });
    await new Promise((resolve) => pollJob(res.job_id, (job) => {
      if (job?.status === "done") toast("Essential apps installed!", "ok");
      else toast("Some installs failed — check Activity Log.", "err");
      resolve();
    }));
    _essentialsSelected.clear();
    await loadEssentials();
  } catch (err) {
    toast(`Install error: ${err.message}`, "err");
    syncEssentialsBtn();
  }
});

document.getElementById("btnAvRefresh")?.addEventListener("click", () => loadAntivirusStatus(true));
document.getElementById("btnAvQuickScan")?.addEventListener("click", () => runAvJob("/api/antivirus/scan", { type: "quick" }, "Starting Defender Quick Scan…"));
document.getElementById("btnAvFullScan")?.addEventListener("click", () => runAvJob("/api/antivirus/scan", { type: "full" }, "Starting Defender Full Scan…"));
document.getElementById("btnAvUpdateDefs")?.addEventListener("click", () => runAvJob("/api/antivirus/update", {}, "Updating Defender definitions…"));
document.getElementById("btnAvEnableRtp")?.addEventListener("click", () => runAvJob("/api/antivirus/enable-realtime", {}, "Enabling Real-Time Protection…"));
document.getElementById("btnAvCustomScan")?.addEventListener("click", () => {
  const path = (document.getElementById("avCustomPath")?.value || "").trim();
  if (!path) {
    toast("Enter a folder or file path to scan.", "warn");
    return;
  }
  runAvJob("/api/antivirus/scan", { type: "custom", path }, `Scanning ${path}…`);
});

document.getElementById("appSectionTabs")?.addEventListener("click", (e) => {
  const tab = e.target.closest("[data-app-section]");
  if (!tab) return;
  switchAppSection(tab.dataset.appSection);
});

document.querySelectorAll("#view-apps [data-app-tab]").forEach((tab) =>
  tab.addEventListener("click", () => {
    currentAppTab = tab.dataset.appTab;
    document.querySelectorAll("#view-apps [data-app-tab]").forEach((t) => t.classList.toggle("active", t === tab));
    const isBloat = currentAppTab === "bloat";
    document.getElementById("appsTableWrap")?.classList.toggle("hidden", isBloat);
    document.getElementById("appsSearchControls")?.classList.toggle("hidden", isBloat);
    document.getElementById("winBloatPane")?.classList.toggle("hidden", !isBloat);
    if (isBloat) {
      if (!winBloatItems.length) loadWinBloat();
    } else {
      renderApps();
    }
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
      ? (drState.manager === "flatpak" ? `winget uninstall --id ${drState.id} --exact` : `choco uninstall ${drState.id} -y`)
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
        const beforeRam = lastStats?.memory?.used_pct ?? null;
        const res = await api("/api/boost/action", { method: "POST", body: JSON.stringify({ action }) });
        pollJob(res.job_id, async (job) => {
          await refreshStats();
          if (action === "drop_caches" && job && job.status === "done") {
            const r = job.result || {};
            const trimmed = r.reclaimed_human || "0 B";
            const bRam = r.before_ram_pct ?? beforeRam;
            const aRam = r.after_ram_pct ?? lastStats?.memory?.used_pct ?? null;
            const rows = [
              { label: isWin ? "RAM Trimmed" : "Page Cache Trimmed", value: trimmed },
            ];
            if (bRam !== null && aRam !== null) {
              rows.push({ label: "RAM Usage", value: `${Number(bRam).toFixed(1)}% → ${Number(aRam).toFixed(1)}%` });
            }
            if (r.trimmed_count !== undefined) {
              rows.push({ label: "Processes Trimmed", value: String(r.trimmed_count) });
            }
            toast(`Trimmed ${trimmed}!`, "ok");
            showBeforeAfter(isWin ? "RAM Trim Complete" : "Page Cache Trimmed", rows);
          }
        });
      },
    });
  })
);

document.getElementById("btnCheckUpdates").addEventListener("click", checkUpdates);
document.getElementById("btnUpdateAll")?.addEventListener("click", runUpdateAll);
document.getElementById("updSearch").addEventListener("input", renderUpdatesTable);
document.getElementById("btnToggleIgnoredUpdates")?.addEventListener("click", () => {
  showIgnoredUpdates = !showIgnoredUpdates;
  syncUpdatesCounters();
  renderUpdatesTable();
});

document.getElementById("updTableBody").addEventListener("click", async (e) => {
  const ignBtn = e.target.closest("[data-upd-ignore]");
  if (ignBtn) {
    const id = ignBtn.dataset.updIgnore;
    const name = ignBtn.dataset.updName || id;
    ignoredUpdateIds.add(id);
    saveIgnoredUpdates();
    syncUpdatesCounters();
    renderUpdatesTable();
    toast(`Ignored ${name}.`, "info");
    return;
  }
  const unignBtn = e.target.closest("[data-upd-unignore]");
  if (unignBtn) {
    const id = unignBtn.dataset.updUnignore;
    const name = unignBtn.dataset.updName || id;
    ignoredUpdateIds.delete(id);
    saveIgnoredUpdates();
    if (!ignoredUpdateIds.size) showIgnoredUpdates = false;
    syncUpdatesCounters();
    renderUpdatesTable();
    toast(`Restored ${name}.`, "ok");
    return;
  }
  const btn = e.target.closest("[data-upd-id]");
  if (!btn) return;
  const { updMgr, updId, updName } = btn.dataset;
  updatingAppIds.add(updId);
  btn.disabled = true;
  btn.textContent = "Updating…";
  try {
    const res = await api("/api/updates/single", {
      method: "POST",
      body: JSON.stringify({ manager: updMgr, id: updId, name: updName }),
    });
    pollJob(res.job_id, (job) => {
      updatingAppIds.delete(updId);
      if (job.status === "done") {
        availableUpdates = availableUpdates.filter((u) => u.id !== updId);
        syncUpdatesCounters();
        renderUpdatesTable();
        toast(`Updated ${updName}!`, "ok");
      } else {
        renderUpdatesTable();
        toast(`Failed to update ${updName}. Check Activity Log.`, "err");
      }
    });
  } catch (err) {
    updatingAppIds.delete(updId);
    renderUpdatesTable();
    toast(err.message, "err");
  }
});

document.getElementById("profileGrid").addEventListener("click", (e) => {
  const card = e.target.closest("[data-profile]");
  if (!card) return;
  const profile = card.dataset.profile;
  const isWin = window.__platformMeta?.platform === "windows";
  openConfirm({
    title: isWin ? "Switch Power Plan" : "Switch Power Profile",
    desc: isWin
      ? `Applies the Windows power plan "${card.querySelector("strong")?.textContent || profile}".`
      : `Applies the Bazzite tuned profile "${profile}".`,
    cmd: isWin ? `powercfg /setactive ${profile}` : `tuned-adm profile ${profile}`,
    note: isWin ? "Safe official Windows power plan switch." : "May prompt for your admin password if required by PolicyKit.",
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
document.getElementById("winMin").addEventListener("click", async () => {
  try {
    const res = await api("/api/window/minimize", { method: "POST", body: "{}" });
    if (res && res.mode === "tray") {
      if (window.chrome && window.chrome.webview) {
        window.chrome.webview.postMessage("tray");
      } else {
        toast("Minimized to system tray (RAM freed).", "info");
      }
    }
  } catch (e) {
    toast(`Minimize failed: ${e.message}`, "err");
  }
});
document.getElementById("winMax").addEventListener("click", () => {
  api("/api/window/toggle-maximize", { method: "POST", body: "{}" }).catch((e) => toast(`Maximize failed: ${e.message}`, "err"));
});
document.getElementById("winClose").addEventListener("click", async () => {
  try {
    const res = await api("/api/window/close", { method: "POST", body: "{}" });
    if (res.mode === "tray") {
      if (window.chrome && window.chrome.webview) {
        window.chrome.webview.postMessage("tray");
      } else {
        toast("Running in system tray.", "info");
      }
      return;
    }
  } catch {}
  window.close();
});

// F6 shortcut to restart Bonjohr Optimizer (Windows WebView2 & Bazzite/Linux)
let _restartingApp = false;
window.addEventListener("keydown", (e) => {
  const key = e.key || "";
  const low = key.toLowerCase();
  const hasMod = e.ctrlKey || e.metaKey;
  const target = e.target;
  const isEditable =
    target instanceof HTMLElement &&
    (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable);

  // Allowed app hotkeys: F5 (reload), F6 (restart Bonjohr Optimizer)
  if (key === "F5" && !e.ctrlKey && !e.altKey && !e.shiftKey) {
    return;
  }
  if (key === "F6" && !e.ctrlKey && !e.altKey && !e.shiftKey) {
    e.preventDefault();
    if (_restartingApp) return;
    _restartingApp = true;
    toast("Restarting Bonjohr Optimizer…", "info");
    if (window.chrome && window.chrome.webview) {
      window.chrome.webview.postMessage("restart");
    } else {
      api("/api/app/restart", { method: "POST", body: "{}" }).catch((err) => {
        _restartingApp = false;
        toast(`Failed to restart: ${err?.message || "unknown error"}`, "err");
      });
    }
    return;
  }

  // Block other browser function keys (F1-F4, F7-F12)
  if (/^F([1-4]|7|8|9|10|11|12)$/.test(key)) {
    e.preventDefault();
    e.stopPropagation();
    return;
  }

  // Block browser Alt navigation/menu keys (keep Alt+F4 / OS shortcuts)
  if (e.altKey && !hasMod && ["arrowleft", "arrowright", "home", "d", "e", "f"].includes(low)) {
    e.preventDefault();
    e.stopPropagation();
    return;
  }

  // Block Chrome Ctrl/Cmd shortcuts except standard editing inside inputs (and Ctrl+C for copying text)
  if (hasMod) {
    const isEditCombo = isEditable && ["a", "c", "v", "x", "z", "y", "backspace", "delete", "arrowleft", "arrowright", "home", "end"].includes(low);
    const isCopy = low === "c" && !e.shiftKey && !e.altKey;
    if (!isEditCombo && !isCopy) {
      e.preventDefault();
      e.stopPropagation();
    }
  }
}, true);

let _discordClientId = "";
let _discordLargeImage = "";
async function loadDiscordStatus() {
  try {
    const d = await api("/api/discord/status");
    document.getElementById("discordEnabled").checked = Boolean(d.enabled);
    document.getElementById("discordShowStats").checked = Boolean(d.show_stats);
    _discordClientId = d.client_id || "";
    _discordLargeImage = d.large_image || "";
    const cidEl = document.getElementById("discordClientId");
    if (cidEl) cidEl.value = _discordClientId;
    const chip = document.getElementById("discordStatusChip");
    chip.textContent = d.status || "Disabled";
    chip.className = `chip ${d.status === "Connected" ? "emerald-chip" : ""}`;
  } catch {}
}

document.getElementById("btnSaveDiscord").addEventListener("click", async () => {
  try {
    const cidEl = document.getElementById("discordClientId");
    const payload = {
      enabled: document.getElementById("discordEnabled").checked,
      show_stats: document.getElementById("discordShowStats").checked,
      client_id: (cidEl ? cidEl.value.trim() : "") || _discordClientId,
      large_image: _discordLargeImage,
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
    const nextTheme = btn.dataset.setTheme;
    settings.theme = nextTheme;
    if (nextTheme === "christmas") {
      settings.snow = true;
    }
    saveSettings();
    applySettings();
  })
);
document.getElementById("setSnow").addEventListener("change", (e) => {
  settings.snow = e.target.checked;
  saveSettings();
  applySettings();
});
document.getElementById("setWinStyle")?.addEventListener("change", (e) => {
  settings.winStyle = e.target.value;
  saveSettings();
  applySettings();
});
document.getElementById("setGlassOpacity")?.addEventListener("input", (e) => {
  settings.glassOpacity = Number(e.target.value) || 85;
  saveSettings();
  applySettings();
});

// Lightweight optional snowfall effect (zero CPU when disabled or hidden)
let _snowRaf = 0;
let _snowFlakes = [];
let _snowResizeBound = false;

function _resizeSnowCanvas(canvas) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.floor(window.innerWidth * dpr);
  canvas.height = Math.floor(window.innerHeight * dpr);
  const ctx = canvas.getContext("2d");
  if (ctx) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

function updateSnowEffect(enabled) {
  const canvas = document.getElementById("snowCanvas");
  if (!canvas) return;
  if (!enabled) {
    if (_snowRaf) {
      cancelAnimationFrame(_snowRaf);
      _snowRaf = 0;
    }
    canvas.classList.add("hidden");
    const ctx = canvas.getContext("2d");
    if (ctx) ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);
    return;
  }
  canvas.classList.remove("hidden");
  _resizeSnowCanvas(canvas);
  if (!_snowResizeBound) {
    _snowResizeBound = true;
    window.addEventListener("resize", () => {
      if (settings.snow) _resizeSnowCanvas(canvas);
    });
  }
  if (!_snowFlakes.length) {
    const count = 42;
    for (let i = 0; i < count; i++) {
      _snowFlakes.push({
        x: Math.random() * window.innerWidth,
        y: Math.random() * window.innerHeight,
        r: 1.2 + Math.random() * 2.4,
        vy: 0.45 + Math.random() * 0.85,
        phase: Math.random() * Math.PI * 2,
        drift: 0.25 + Math.random() * 0.45,
        alpha: 0.25 + Math.random() * 0.45,
      });
    }
  }
  if (_snowRaf) return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  let lastDraw = 0;
  const tick = (now) => {
    if (!settings.snow) {
      _snowRaf = 0;
      return;
    }
    _snowRaf = requestAnimationFrame(tick);
    if (document.hidden || !document.hasFocus()) return;
    if (now - lastDraw < 33) return; // cap at ~30 fps to cut GPU/CPU usage
    lastDraw = now;
    const w = window.innerWidth;
    const h = window.innerHeight;
    ctx.clearRect(0, 0, w, h);
    for (const f of _snowFlakes) {
      f.phase += 0.025;
      f.y += f.vy * 1.6;
      f.x += Math.sin(f.phase) * f.drift * 1.3;
      if (f.y > h + 6) {
        f.y = -6;
        f.x = Math.random() * w;
      }
      if (f.x < -6) f.x = w + 6;
      if (f.x > w + 6) f.x = -6;
      ctx.beginPath();
      ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(241, 245, 249, ${f.alpha.toFixed(2)})`;
      ctx.fill();
    }
  };
  _snowRaf = requestAnimationFrame(tick);
}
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

// Startup Apps & Boot Time
async function loadBootTime() {
  const sumEl = document.getElementById("bootSummary");
  const totalEl = document.getElementById("bootTotalChip");
  const bdEl = document.getElementById("bootBreakdown");
  const slowEl = document.getElementById("bootSlowList");
  if (!sumEl || !totalEl) return;
  try {
    const d = await api("/api/startup/boot-time");
    totalEl.textContent = d.total_human && d.total_human !== "—" ? `Boot: ${d.total_human}` : "—";
    sumEl.textContent = d.summary || "Boot time unavailable.";
    if (bdEl) {
      bdEl.innerHTML = (d.breakdown || [])
        .map((b) => `<span class="chip">${escapeHtml(b.label)}: ${escapeHtml(b.human)}</span>`)
        .join("");
    }
    if (slowEl) {
      const rows = d.slow_services || [];
      slowEl.innerHTML = rows.length
        ? rows
            .map(
              (r) => `<div class="boot-slow-row">
                <span class="mono">${escapeHtml(r.name)}</span>
                <div style="display:flex;align-items:center;gap:8px">
                  <span class="chip impact-chip ${escapeHtml(r.impact)}">${escapeHtml(r.impact)}</span>
                  <strong class="mono">${escapeHtml(r.duration_human)}</strong>
                </div>
              </div>`
            )
            .join("")
        : "";
    }
  } catch {
    sumEl.textContent = "Could not load boot time metrics.";
  }
}

document.getElementById("btnRefreshBootTime")?.addEventListener("click", loadBootTime);

async function loadStartupApps() {
  loadBootTime();
  const list = document.getElementById("startupList");
  if (!list) return;
  try {
    const data = await api("/api/startup");
    startupItems = data.items || [];
    const autostartChk = document.getElementById("setAutostart");
    if (autostartChk) autostartChk.checked = Boolean(data.self_enabled);
    document.getElementById("startupCount").textContent = `${startupItems.length} ${startupItems.length === 1 ? "app" : "apps"}`;
    const impChip = document.getElementById("startupImpactChip");
    if (impChip) {
      const hi = startupItems.filter((x) => x.enabled && String(x.impact || "").toLowerCase() === "high").length;
      const med = startupItems.filter((x) => x.enabled && String(x.impact || "").toLowerCase() === "medium").length;
      const parts = [];
      if (hi) parts.push(`${hi} high`);
      if (med) parts.push(`${med} med`);
      impChip.textContent = parts.length ? parts.join(" · ") : "Low impact";
      impChip.className = `chip ${hi ? "" : "emerald-chip"}`;
    }
    if (!startupItems.length) {
      list.innerHTML = window.__platformMeta?.platform === "windows"
        ? `<div class="muted">No startup apps found in Registry Run key or Startup folder.</div>`
        : `<div class="muted">No startup apps found in ~/.config/autostart. Click "+ Add App" to add one.</div>`;
      return;
    }
    list.innerHTML = startupItems
      .map(
        (item) => `<div class="startup-item">
          <div class="startup-info">
            <div class="startup-title">
              ${escapeHtml(item.name)}
              ${item.is_self ? `<span class="chip emerald-chip">This app</span>` : ""}
              ${item.impact ? `<span class="chip impact-chip ${item.impact.toLowerCase()}">${escapeHtml(item.impact)} impact</span>` : ""}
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
  const isWin = window.__platformMeta?.platform === "windows";
  openConfirm({
    title: `Remove ${name} from Startup?`,
    desc: isWin
      ? `Removes startup entry "${name}". The app itself will stay installed.`
      : `Removes ~/.config/autostart/${file}. The app itself will stay installed.`,
    cmd: isWin ? `remove startup entry: ${file}` : `rm ~/.config/autostart/${file}`,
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
  VIEW_META.apps[1] = "Uninstall apps, remove bloatware, update packages & install runtimes";
  VIEW_META.tweaks[1] = meta.tweaks_sub || VIEW_META.tweaks[1];
  VIEW_META.startup[1] = meta.startup_sub || VIEW_META.startup[1];
  const sub = document.querySelector(".brand-sub");
  if (sub) {
    const ver = document.getElementById("brandVersion")?.textContent || "1.9.0";
    sub.innerHTML = `${escapeHtml(meta.brand_sub || "Windows Optimizer")} · <span id="brandVersion">${escapeHtml(ver)}</span>`;
  }
  const autostartStrong = document.querySelector("#setAutostart")?.closest(".setting-row")?.querySelector("strong");
  const autostartSpan = document.querySelector("#setAutostart")?.closest(".setting-row")?.querySelector("span");
  if (autostartStrong && meta.autostart_label) autostartStrong.textContent = meta.autostart_label;
  if (autostartSpan && meta.autostart_desc) autostartSpan.textContent = meta.autostart_desc;

  // Overview quick actions replaced with CPU Telemetry

  // Boost & RAM
  const boostHint = document.querySelector("#view-boost .card .hint");
  if (boostHint && meta.boost_hint) boostHint.textContent = meta.boost_hint;
  const swapLbl = document.getElementById("memSwapLbl")?.parentElement;
  if (swapLbl) swapLbl.innerHTML = `<i class="dot amber-dot"></i> Pagefile Used: <strong id="memSwapLbl">${escapeHtml(document.getElementById("memSwapLbl").textContent)}</strong>`;
  const trimCard = document.querySelector('[data-boost="drop_caches"]')?.closest(".action-card");
  if (trimCard) {
    const h3 = trimCard.querySelector("h3");
    const p = trimCard.querySelector("p");
    const chip = trimCard.querySelector(".tag-row .chip");
    if (h3 && meta.trim_title) h3.textContent = meta.trim_title;
    if (p && meta.trim_desc) p.textContent = meta.trim_desc;
    if (chip) chip.textContent = "User-level";
  }
  const dnsCardP = document.querySelector('[data-boost="flush_dns"]')?.closest(".action-card")?.querySelector("p");
  if (dnsCardP) dnsCardP.textContent = "Clears the Windows DNS resolver cache to fix stale routes or slow lookups.";
  const fstrimCard = document.querySelector('[data-boost="fstrim"]')?.closest(".action-card");
  if (fstrimCard) {
    const h3 = fstrimCard.querySelector("h3");
    const p = fstrimCard.querySelector("p");
    const chip = fstrimCard.querySelector(".tag-row .chip");
    const btn = fstrimCard.querySelector('[data-boost="fstrim"]');
    if (h3 && meta.fstrim_title) h3.textContent = meta.fstrim_title;
    if (p && meta.fstrim_desc) p.textContent = meta.fstrim_desc;
    if (chip && meta.fstrim_tag) chip.textContent = meta.fstrim_tag;
    if (btn && meta.fstrim_btn) btn.textContent = meta.fstrim_btn;
  }

  // Cleanup & Storage Tools
  setText("#cleanupHint", meta.cleanup_sub);
  setText("#btnDeleteDlSelected", "Delete Selected");

  // Apps tabs (preserve live counts)
  const c1 = document.getElementById("countFlatpak")?.textContent || "0";
  const c2 = document.getElementById("countBrew")?.textContent || "0";
  const t1 = document.querySelector('[data-app-tab="flatpak"]');
  const t2 = document.querySelector('[data-app-tab="brew"]');
  if (t1 && meta.apps_tab_1) t1.innerHTML = `${escapeHtml(meta.apps_tab_1)} <span id="countFlatpak">${escapeHtml(c1)}</span>`;
  if (t2 && meta.apps_tab_2) {
    t2.innerHTML = `${escapeHtml(meta.apps_tab_2)} <span id="countBrew">${escapeHtml(c2)}</span>`;
    t2.classList.toggle("hidden", Number(c2) === 0);
  }

  // Windows-only Essential Runtimes section inside App Update
  const rtCard = document.getElementById("runtimesCard");
  if (rtCard) rtCard.classList.remove("hidden");

  // Windows-only WinUtil Privacy & Gaming Tweaks section inside Tweaks & Health
  const wuCard = document.getElementById("winutilCard");
  if (wuCard) wuCard.classList.remove("hidden");

  const avCard = document.getElementById("winAntivirusCard");
  if (avCard) avCard.classList.remove("hidden");
  const lxCard = document.getElementById("linuxSecurityCard");
  if (lxCard) lxCard.classList.add("hidden");

  const repCard = document.getElementById("winRepairCard");
  if (repCard) repCard.classList.remove("hidden");

  // Windows-only Bloatware Remover tab inside App Remove (right next to Apps)
  const bloatTab = document.querySelector('[data-app-tab="bloat"]');
  if (bloatTab) bloatTab.classList.remove("hidden");

  // Startup Apps (Add App now supported on both Windows and Linux!)
  setText("#startupAppsCard .card-head .hint", meta.startup_sub);

  // Tweaks & Health
  setText("#view-tweaks > .card:first-child h2", meta.tweaks_plan_title);
  setText("#view-tweaks > .card:first-child .hint", meta.tweaks_plan_desc);
  const hlCard = document.getElementById("hlHealthCard");
  if (hlCard) {
    const h2 = hlCard.querySelector("h2");
    const hint = hlCard.querySelector(".hint");
    if (h2 && meta.health_title) h2.textContent = meta.health_title;
    if (hint && meta.health_hint) hint.textContent = meta.health_hint;
  }
  const setKvLabel = (id, label) => {
    const lbl = document.getElementById(id)?.parentElement?.querySelector("span");
    if (lbl) lbl.textContent = label;
  };
  setKvLabel("hlMok", "Admin Elevation");
  setKvLabel("hlSwap", "Defender Protection");
  setKvLabel("hlDirty", "Game Mode");
  setKvLabel("hlVfs", "GPU Scheduling (HAGS)");
  setKvLabel("hlShader", "Shader Cache (Steam + DX)");
  const failedCard = document.getElementById("hlFailedCard");
  if (failedCard) {
    const h2 = failedCard.querySelector("h2");
    const chip = failedCard.querySelector(".chip");
    if (h2 && meta.health_card2_title) h2.textContent = meta.health_card2_title;
    if (chip && meta.health_card2_chip) chip.textContent = meta.health_card2_chip;
  }
  const ostreeCard = document.getElementById("hlOstreeCard");
  if (ostreeCard) {
    const h2 = ostreeCard.querySelector("h2");
    const chip = ostreeCard.querySelector(".chip");
    if (h2 && meta.health_card3_title) h2.textContent = meta.health_card3_title;
    if (chip && meta.health_card3_chip) chip.textContent = meta.health_card3_chip;
  }

  // Settings Auto RAM hint
  const autoTrimCardHint = document.getElementById("setAutoRamTrim")?.closest(".card")?.querySelector(":scope > .hint");
  if (autoTrimCardHint && meta.settings_auto_hint) autoTrimCardHint.textContent = meta.settings_auto_hint;

  const curSub = document.getElementById("viewSubtitle");
  if (curSub && VIEW_META[currentView]) curSub.textContent = VIEW_META[currentView][1];
}

function formatRepoInputValue(rawUrl, fallbackRepo = "") {
  const url = String(rawUrl || "").trim();
  if (!url) return fallbackRepo || "";
  const m = url.match(/^https:\/\/api\.github\.com\/repos\/([^/]+\/[^/]+)\/releases\/latest\/?$/);
  return m ? m[1] : url;
}

function triggerSelfUpdateClose() {
  setTimeout(() => {
    if (window.chrome && window.chrome.webview) {
      window.close();
    } else {
      api("/api/shutdown", { method: "POST", body: "{}" }).catch(() => {});
    }
  }, 500);
}

async function loadAppSettings() {
  try {
    const s = await api("/api/settings/app");
    if (s.platform_meta) applyPlatformMeta(s.platform_meta);
    if (s.ui_settings && typeof s.ui_settings === "object" && Object.keys(s.ui_settings).length) {
      settings = { ...DEFAULT_SETTINGS, ...s.ui_settings };
      localStorage.setItem("bonjohr_settings", JSON.stringify(settings));
      applySettings();
    }
    if (Array.isArray(s.ignored_updates)) {
      ignoredUpdateIds = new Set(s.ignored_updates.map(String));
      localStorage.setItem("bonjohr_ignored_updates", JSON.stringify([...ignoredUpdateIds]));
      if (availableUpdates.length > 0) {
        syncUpdatesCounters();
      } else {
        const ignBtn = document.getElementById("btnToggleIgnoredUpdates");
        if (ignBtn) {
          ignBtn.classList.toggle("hidden", ignoredUpdateIds.size === 0);
          ignBtn.textContent = `Ignored (${ignoredUpdateIds.size})`;
        }
      }
    }
    const verLabel = s.app_version_label || "1.9.0";
    const withV = (v) => (v && !/^[vV]/.test(v) ? `V${v}` : v);
    document.getElementById("brandVersion").textContent = verLabel;
    document.getElementById("appVersionBadge").textContent = withV(verLabel);
    document.getElementById("appUpdateHeadline").textContent = `Bonjohr Optimizer ${verLabel}`;
    document.getElementById("setAutostart").checked = Boolean(s.autostart_enabled);
    const trayChk = document.getElementById("setCloseToTray");
    if (trayChk) trayChk.checked = Boolean(s.close_to_tray);
    const agmChk = document.getElementById("setAutoGameMode");
    if (agmChk) agmChk.checked = Boolean(s.auto_game_mode);
    const agmWp = document.getElementById("setAutoGamePauseWp");
    if (agmWp) agmWp.checked = Boolean(s.auto_game_pause_wallpaper);
    const agmSkip = document.getElementById("setAutoGameSkip");
    if (agmSkip && Array.isArray(s.auto_game_skip_apps)) agmSkip.value = s.auto_game_skip_apps.join(", ");
    const agmExtra = document.getElementById("setAutoGameExtra");
    if (agmExtra && Array.isArray(s.auto_game_extra_apps)) agmExtra.value = s.auto_game_extra_apps.join(", ");
    document.getElementById("setAutoRamTrim").checked = Boolean(s.auto_ram_trim);
    document.getElementById("setAutoRamThreshold").value = String(s.auto_ram_threshold || 85);
    const acChk = document.getElementById("setAutoClean");
    if (acChk) acChk.checked = Boolean(s.auto_clean_enabled);
    const acInt = document.getElementById("setAutoCleanInterval");
    if (acInt) acInt.value = String(s.auto_clean_interval_hours || 168);
    document.getElementById("setUpdateUrl").value = formatRepoInputValue(s.update_url, s.default_github_repo || s.github_repo);
    const ghChip = document.getElementById("githubStatusChip");
    if (ghChip) {
      if (s.update_url && s.update_url.includes("api.github.com/repos/")) {
        const m = s.update_url.match(/api\.github\.com\/repos\/([^/]+\/[^/]+)/);
        ghChip.textContent = m ? `GitHub: ${m[1]}` : "GitHub: Linked";
        ghChip.className = "chip emerald-chip";
      } else if (s.github_repo) {
        ghChip.textContent = `GitHub: ${s.github_repo}`;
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
    if (currentView === "apps") loadStartupApps();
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

async function saveAutoCleanSettings() {
  const enabled = Boolean(document.getElementById("setAutoClean")?.checked);
  const hours = Number(document.getElementById("setAutoCleanInterval")?.value) || 168;
  try {
    await api("/api/settings/app", {
      method: "POST",
      body: JSON.stringify({ auto_clean_enabled: enabled, auto_clean_interval_hours: hours }),
    });
    toast(enabled ? `Scheduled Auto-Clean (${hours === 24 ? "Daily" : "Weekly"}) enabled.` : "Scheduled Auto-Clean disabled.", "ok");
  } catch (err) {
    toast(`Failed to save Auto-Clean: ${err.message}`, "err");
  }
}

document.getElementById("setAutoClean")?.addEventListener("change", saveAutoCleanSettings);
document.getElementById("setAutoCleanInterval")?.addEventListener("change", saveAutoCleanSettings);

document.getElementById("btnExportSnapshot")?.addEventListener("click", async () => {
  try {
    const snap = await api("/api/health/export");
    const blob = new Blob([JSON.stringify(snap, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    const day = new Date().toISOString().slice(0, 10);
    a.href = url;
    a.download = `bonjohr-snapshot-${day}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast("Health & apps snapshot exported!", "ok");
  } catch (err) {
    toast(`Export failed: ${err.message}`, "err");
  }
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
    e.target.value = formatRepoInputValue(res.update_url, res.default_github_repo || res.github_repo);
    loadAppSettings();
    toast(url ? "Update URL saved." : "Reset to default GitHub repo.", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
});

let _selfUpdateAvailable = false; // only enabled when update is ready to install
let _programUpdateCheckSeq = 0;
function syncNavSettingsBadge(hasUpdate, latestLabel = "") {
  const b = document.getElementById("navSettingsBadge");
  if (!b) return;
  if (hasUpdate) {
    b.textContent = "1";
    b.title = latestLabel ? `Program update ${latestLabel} available` : "Program update available";
    b.classList.remove("hidden");
  } else {
    b.textContent = "";
    b.title = "";
    b.classList.add("hidden");
  }
}
function setUpdateMsg(text, tone = "") {
  const msg = document.getElementById("appUpdateMsg");
  if (!msg) return;
  msg.textContent = text;
  if (tone === "ok") {
    msg.style.color = "#34d399";
    msg.style.fontWeight = "600";
  } else if (tone === "info") {
    msg.style.color = "#38bdf8";
    msg.style.fontWeight = "500";
  } else if (tone === "err") {
    msg.style.color = "#fb7185";
    msg.style.fontWeight = "500";
  } else {
    msg.style.color = "";
    msg.style.fontWeight = "";
  }
}
function syncSelfUpdateButton(customTitle = "") {
  const selfBtn = document.getElementById("btnSelfUpdate");
  if (!selfBtn) return;
  const enabled = Boolean(_selfUpdateAvailable);
  selfBtn.disabled = !enabled;
  selfBtn.title = customTitle || (enabled ? "Update is ready — click to install and restart." : "No ready update yet — click Check Updates first.");
}
syncSelfUpdateButton();

document.getElementById("setUpdateUrl")?.addEventListener("input", () => {
  if (_selfUpdateAvailable) {
    _selfUpdateAvailable = false;
    syncNavSettingsBadge(false);
    syncSelfUpdateButton("URL changed — click Check Updates first.");
  }
});

function renderReleaseNotes(res) {
  const box = document.getElementById("appReleaseNotesBox");
  const txt = document.getElementById("appReleaseNotesText");
  const lnk = document.getElementById("appReleaseNotesLink");
  if (!box || !txt || !lnk) return;
  const notes = String(res?.notes || "").trim();
  const url = String(res?.download_url || "").trim();
  if (res?.update_available && (notes || url)) {
    txt.textContent = notes || "See full release notes on GitHub.";
    if (url) {
      lnk.href = url;
      lnk.classList.remove("hidden");
    } else {
      lnk.classList.add("hidden");
    }
    box.classList.remove("hidden");
  } else {
    box.classList.add("hidden");
    box.open = false;
  }
}

async function checkProgramUpdates({ auto = false } = {}) {
  const seq = ++_programUpdateCheckSeq;
  const btn = document.getElementById("btnCheckProgramUpdate");
  const badge = document.getElementById("appVersionBadge");
  const isWin = window.__platformMeta?.platform === "windows";
  const withV = (v) => (v && !/^[vV]/.test(v) ? `V${v}` : v);
  if (!auto) {
    if (btn) btn.disabled = true;
    _selfUpdateAvailable = false;
    syncNavSettingsBadge(false);
    syncSelfUpdateButton("Checking for updates…");
    setUpdateMsg("Checking for updates…");
  }
  try {
    const res = await api("/api/app/update-check");
    if (seq !== _programUpdateCheckSeq) return;
    if (badge) {
      badge.textContent = res.update_available
        ? `${withV(res.current_label)} → ${withV(res.latest_label)}`
        : withV(res.current_label);
    }
    if (!res.update_available) {
      _selfUpdateAvailable = false;
      syncNavSettingsBadge(false);
      renderReleaseNotes(res);
      syncSelfUpdateButton("You are already on the latest version.");
      setUpdateMsg(res.message || `Version ${res.current_label} installed.`);
      if (!auto) {
        toast(`Up to date — ${res.current_label}.`, "ok");
        if (btn) btn.disabled = false;
      }
      return;
    }

    syncNavSettingsBadge(true, withV(res.latest_label));
    renderReleaseNotes(res);

    // Auto-check on startup only notifies and enables "Update Now" — never downloads or installs automatically.
    if (auto || !isWin) {
      _selfUpdateAvailable = true;
      syncSelfUpdateButton(`Update to ${res.latest_label}`);
      setUpdateMsg(`✓ Update ${res.latest_label} available! Click "Update Now" when you're ready.`, "ok");
      toast(
        auto
          ? `Bonjohr Optimizer ${withV(res.latest_label)} is available! Open Settings to update.`
          : `New version ${res.latest_label} available!`,
        "info"
      );
      if (!auto && btn) btn.disabled = false;
      return;
    }

    // Windows manual check: download & stage automatically; enable Update Now once ready
    setUpdateMsg(`Found ${res.latest_label}! Downloading update now…`, "info");
    syncSelfUpdateButton(`Downloading ${res.latest_label}…`);
    toast(`New version ${res.latest_label} found — downloading automatically…`, "info");
    const stageRes = await api("/api/app/update-stage", { method: "POST", body: "{}" });
    pollJob(stageRes.job_id, (job) => {
      if (btn) btn.disabled = false;
      if (job.status === "done") {
        if (job.result?.up_to_date) {
          _selfUpdateAvailable = false;
          syncNavSettingsBadge(false);
          syncSelfUpdateButton("You are already on the latest version.");
          setUpdateMsg(`You are on the latest version — ${res.current_label}.`);
        } else {
          const ver = job.result?.version || res.latest_label;
          _selfUpdateAvailable = true;
          syncNavSettingsBadge(true, withV(ver));
          syncSelfUpdateButton(`Install ${ver} and restart`);
          setUpdateMsg(`✓ Update ${ver} downloaded and ready to install! Click "Update Now".`, "ok");
          toast(`Update ${ver} ready to install! Click Update Now.`, "ok");
        }
      } else {
        _selfUpdateAvailable = false;
        syncSelfUpdateButton("Download failed — try Check Updates again.");
        setUpdateMsg("Failed to download update — check Activity Log.", "err");
        toast("Failed to download update.", "err");
      }
    });
  } catch (err) {
    if (seq !== _programUpdateCheckSeq) return;
    if (!auto) {
      _selfUpdateAvailable = false;
      syncSelfUpdateButton("Update check failed — try again.");
      setUpdateMsg(`Update check failed: ${err.message}`, "err");
      toast(err.message, "err");
      if (btn) btn.disabled = false;
    }
  }
}

document.getElementById("btnCheckProgramUpdate").addEventListener("click", () => checkProgramUpdates({ auto: false }));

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
document.getElementById("setAutoGameMode")?.addEventListener("change", async (e) => {
  const enabled = e.target.checked;
  try {
    await api("/api/settings/app", { method: "POST", body: JSON.stringify({ auto_game_mode: enabled }) });
    toast(`Auto Game Mode ${enabled ? "enabled (keeps Ultimate / Performance plans)." : "disabled."}`, "ok");
  } catch (err) {
    e.target.checked = !enabled;
    toast(err.message, "err");
  }
});

document.getElementById("setAutoGamePauseWp")?.addEventListener("change", async (e) => {
  const enabled = e.target.checked;
  try {
    await api("/api/settings/app", { method: "POST", body: JSON.stringify({ auto_game_pause_wallpaper: enabled }) });
    toast(`Pause Wallpaper Engine while gaming ${enabled ? "enabled" : "disabled"}.`, "ok");
  } catch (err) {
    e.target.checked = !enabled;
    toast(err.message, "err");
  }
});

document.getElementById("btnSaveAutoGameLists")?.addEventListener("click", async () => {
  const parseCsv = (id) =>
    (document.getElementById(id)?.value || "")
      .split(",")
      .map((x) => x.trim().toLowerCase())
      .filter(Boolean);
  try {
    await api("/api/settings/app", {
      method: "POST",
      body: JSON.stringify({
        auto_game_skip_apps: parseCsv("setAutoGameSkip"),
        auto_game_extra_apps: parseCsv("setAutoGameExtra"),
      }),
    });
    toast("Auto Game Mode lists saved.", "ok");
  } catch (err) {
    toast(`Failed: ${err.message}`, "err");
  }
});

document.getElementById("btnRunBenchmark")?.addEventListener("click", async () => {
  const out = document.getElementById("benchmarkOut");
  if (out) out.textContent = "Capturing snapshot…";
  try {
    const snap = await api("/api/benchmark/snapshot?save=1");
    if (out) {
      out.textContent = `CPU ${snap.cpu_pct}% · RAM ${snap.ram_used_pct}% (${snap.ram_used_mb} MB) · GPU ${snap.gpu_temp_c ?? "—"}°C / ${snap.gpu_vram_used_mb ?? "—"} MB · Ping ${snap.ping_ms ?? "—"} ms · Plan: ${snap.power_profile}`;
    }
    toast("Benchmark snapshot saved to boost log.", "ok");
  } catch (err) {
    if (out) out.textContent = `Snapshot failed: ${err.message}`;
  }
});

async function refreshHealthAlerts() {
  const card = document.getElementById("healthAlertsCard");
  const list = document.getElementById("healthAlertsList");
  if (!card || !list) return;
  try {
    const data = await api("/api/health/alerts");
    const alerts = Array.isArray(data?.alerts) ? data.alerts : [];
    card.classList.toggle("hidden", alerts.length === 0);
    if (!alerts.length) {
      list.innerHTML = "";
      return;
    }
    list.innerHTML = alerts
      .map(
        (a) => `<div style="display:flex;align-items:center;gap:8px;font-size:12.5px">
          <span class="chip" style="color:${a.level === "err" ? "#fca5a5" : "#fcd34d"}">${a.level === "err" ? "Alert" : "Warning"}</span>
          <strong>${escapeHtml(a.title)}</strong>
          <span class="muted">${escapeHtml(a.detail || "")}</span>
        </div>`
      )
      .join("");
  } catch {}
}
setTimeout(refreshHealthAlerts, 1500);
setInterval(() => {
  if (!document.hidden && currentView === "overview") refreshHealthAlerts();
}, 30000);

document.getElementById("btnSyncGitHub")?.addEventListener("click", async () => {
  const btn = document.getElementById("btnSyncGitHub");
  const msg = document.getElementById("appUpdateMsg");
  btn.disabled = true;
  btn.textContent = "Syncing…";
  if (msg) msg.textContent = "Syncing latest changes from GitHub (git pull --ff-only)…";
  try {
    const res = await api("/api/app/self-update", { method: "POST", body: "{}" });
    pollJob(res.job_id, (job) => {
      btn.disabled = false;
      btn.textContent = "Sync";
      const isWin = window.__platformMeta?.platform === "windows";
      if (job.status === "done") {
        const logText = Array.isArray(job.logs) ? job.logs.join("\n") : String(job.logs || "");
        const upToDate = /already up to date/i.test(logText) || Boolean(job.result?.up_to_date);
        if (upToDate) {
          if (msg) msg.textContent = "Already up to date with GitHub.";
          toast("Already up to date with GitHub.", "ok");
        } else if (job.result?.self_updating) {
          if (msg) msg.textContent = "Update downloaded! Closing to apply & restart…";
          toast("Update downloaded! Restarting…", "ok");
          triggerSelfUpdateClose();
        } else if (isWin && job.result?.restarting) {
          if (msg) msg.textContent = "Synced from GitHub! Restarting…";
          toast("Synced from GitHub! Restarting…", "ok");
          if (window.chrome && window.chrome.webview) {
            setTimeout(() => window.chrome.webview.postMessage("restart"), 200);
          }
        } else {
          if (msg) msg.textContent = isWin
            ? "Synced from GitHub! Close and reopen Bonjohr Optimizer.exe to reload."
            : "Synced from GitHub! Relaunching…";
          toast(isWin ? "Synced! Reopen Bonjohr Optimizer.exe to reload." : "Synced from GitHub! Relaunching…", "ok");
        }
      } else {
        if (msg) msg.textContent = "Sync failed — check Activity Log.";
        toast("Sync failed — check Activity Log.", "err");
      }
    });
  } catch (err) {
    btn.disabled = false;
    btn.textContent = "Sync";
    if (msg) msg.textContent = `Sync failed: ${err.message}`;
    toast(err.message, "err");
  }
});

document.getElementById("btnSelfUpdate").addEventListener("click", async () => {
  const btn = document.getElementById("btnSelfUpdate");
  if (!_selfUpdateAvailable) return;
  btn.disabled = true;
  setUpdateMsg("Installing update and restarting…", "info");
  try {
    const res = await api("/api/app/self-update", { method: "POST", body: "{}" });
    pollJob(res.job_id, (job) => {
      if (job.status === "done") {
        _selfUpdateAvailable = false;
        syncNavSettingsBadge(false);
        syncSelfUpdateButton("You are already on the latest version.");
        if (job.result?.self_updating) {
          setUpdateMsg("✓ Applying update and restarting…", "ok");
          toast("Applying update and restarting…", "ok");
          triggerSelfUpdateClose();
        } else if (job.result?.up_to_date) {
          setUpdateMsg("Already up to date with GitHub.");
          toast("Already up to date with GitHub.", "ok");
        } else {
          setUpdateMsg("✓ Updated from GitHub! Restarting…", "ok");
          toast("Updated from GitHub! Restarting…", "ok");
          if (window.chrome && window.chrome.webview) {
            setTimeout(() => window.chrome.webview.postMessage("restart"), 200);
          }
        }
      } else {
        setUpdateMsg("Update failed — check Activity Log.", "err");
        syncSelfUpdateButton();
      }
    });
  } catch (err) {
    setUpdateMsg(`Update failed: ${err.message}`, "err");
    syncSelfUpdateButton();
    toast(err.message, "err");
  }
});

// Game Mode Boost
async function loadGameModeApps() {
  const host = document.getElementById("gmAppsList");
  if (!host) return;
  try {
    const data = await api("/api/processes");
    const apps = (data.apps || []).filter((a) => a.can_stop && !a.is_game && a.rss_mb >= 50);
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
    const beforeRam = lastStats?.memory?.used_pct ?? null;
    const isWin = window.__platformMeta?.platform === "windows";
    const res = await api("/api/gamemode/run", {
      method: "POST",
      body: JSON.stringify({ power_profile, trim_ram, flush_dns, close_pids }),
    });
    pollJob(res.job_id, async () => {
      await refreshStats();
      loadGameModeApps();
      const afterRam = lastStats?.memory?.used_pct ?? beforeRam;
      const rows = [];
      if (beforeRam !== null && afterRam !== null) {
        rows.push({ label: "RAM Usage", value: `${beforeRam.toFixed(1)}% → ${afterRam.toFixed(1)}%` });
      }
      if (power_profile) rows.push({ label: "Power Plan", value: isWin ? "Ultimate Performance" : "Gaming Performance" });
      if (flush_dns) rows.push({ label: "DNS Cache", value: "Flushed ✓" });
      if (close_pids.length) rows.push({ label: "Closed Apps", value: `${close_pids.length} proc(s)` });
      showBeforeAfter("Game Mode Boost Complete", rows);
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
    const q9 = document.getElementById("dnsQ9Ping");
    const od = document.getElementById("dnsOdPing");
    const fmt = (ms) => (ms !== null && ms !== undefined ? `Ping: ${ms} ms` : "Timeout");
    if (cf) cf.textContent = fmt(d.cloudflare_ms);
    if (gg) gg.textContent = fmt(d.google_ms);
    if (q9) q9.textContent = fmt(d.quad9_ms);
    if (od) od.textContent = fmt(d.opendns_ms);
    document.querySelectorAll("[data-dns-preset]").forEach((b) =>
      b.classList.toggle("active", b.dataset.dnsPreset === d.preset)
    );
  } catch {
    const chip = document.getElementById("dnsConnChip");
    if (chip) chip.textContent = "DNS: Unavailable";
  }
}

// VPN & Country Switcher
let _vpnGateServers = [];
let _vpnGateLoaded = false;
let _vpnOvpnAvailable = true;

async function loadVpnStatus() {
  const chip = document.getElementById("vpnStatusChip");
  const btnDis = document.getElementById("btnVpnDisconnect");
  try {
    const s = await api("/api/vpn/status");
    _vpnOvpnAvailable = s.ovpn_available !== false;
    const ovpnBanner = document.getElementById("vpnOvpnBanner");
    if (ovpnBanner) {
      const needBanner = window.__platformMeta?.platform === "windows" && !_vpnOvpnAvailable;
      ovpnBanner.classList.toggle("hidden", !needBanner);
      ovpnBanner.style.display = needBanner ? "flex" : "none";
    }
    const ipPart = s.public_ip ? `${s.public_ip}${s.country_code ? ` · ${s.country_code}` : ""}` : "";
    if (chip) {
      if (s.connected) {
        chip.textContent = `VPN On: ${s.active_name}${ipPart ? ` (${ipPart})` : ""}`;
        chip.classList.add("vpn-on");
      } else {
        chip.textContent = `VPN Off${ipPart ? ` · ${ipPart}` : ""}`;
        chip.classList.remove("vpn-on");
      }
    }
    if (btnDis) btnDis.classList.toggle("hidden", !s.connected);
    renderVpnProfiles(s.profiles || []);
    renderVpnClis(s.clis || []);
  } catch {
    if (chip) {
      chip.textContent = "VPN: Unavailable";
      chip.classList.remove("vpn-on");
    }
  }
}

function renderVpnProfiles(profiles) {
  const body = document.getElementById("vpnProfilesBody");
  if (!body) return;
  if (!profiles.length) {
    body.innerHTML = `<tr><td colspan="4" class="muted">No saved VPN profiles yet. Import a .ovpn or WireGuard .conf file (e.g. from Proton VPN Free, NordVPN, or Mullvad).</td></tr>`;
    return;
  }
  body.innerHTML = profiles
    .map((p) => {
      const badge = p.active
        ? `<span class="chip" style="color:#34d399;border-color:rgba(16,185,129,.4)">Connected</span>`
        : (p.has_saved_creds ? `<span class="chip emerald-chip">Login Saved</span>` : `<span class="muted">Off</span>`);
      const needsPrompt = p.needs_auth && !p.has_saved_creds;
      const forgetBtn = p.has_saved_creds
        ? ` <button class="btn-ghost-sm" data-vpn-nm-forget="${escapeHtml(p.uuid)}" data-vpn-nm-name="${escapeHtml(p.name)}">Forget Login</button>`
        : "";
      const action = p.active
        ? `<button class="btn-danger btn-xs" data-vpn-disconnect-cli="">Disconnect</button>`
        : `<button class="btn-primary btn-xs" data-vpn-nm-connect="${escapeHtml(p.uuid)}" data-vpn-nm-name="${escapeHtml(p.name)}" data-vpn-nm-auth="${needsPrompt ? "1" : "0"}">Connect</button>${forgetBtn} <button class="btn-ghost-sm" data-vpn-nm-delete="${escapeHtml(p.uuid)}" data-vpn-nm-name="${escapeHtml(p.name)}">Delete</button>`;
      return `<tr>
        <td><strong>${escapeHtml(p.name)}</strong></td>
        <td class="mono">${escapeHtml(p.type)}</td>
        <td>${badge}</td>
        <td style="text-align:right">${action}</td>
      </tr>`;
    })
    .join("");
}

function renderVpnClis(clis) {
  const wrap = document.getElementById("vpnCliList");
  if (!wrap) return;
  if (!clis.length) {
    wrap.innerHTML = `<div class="muted">No VPN apps detected (checked: NordVPN, Cloudflare WARP, Tailscale, Mullvad). You can still use Free Servers or import a .ovpn/.conf file.</div>`;
    return;
  }
  wrap.innerHTML = clis
    .map((c) => {
      const countryInput = c.supports_country && !c.connected
        ? `<input type="text" class="search-input" data-vpn-cli-country="${escapeHtml(c.id)}" placeholder="Country (optional, e.g. Germany)" />`
        : "";
      const btn = c.connected
        ? `<button class="btn-danger btn-xs" data-vpn-disconnect-cli="${escapeHtml(c.id)}">Disconnect</button>`
        : `<button class="btn-primary btn-xs" data-vpn-cli-connect="${escapeHtml(c.id)}">Connect</button>`;
      return `<div class="vpn-cli-card">
        <div class="card-head compact" style="margin:0">
          <strong>${escapeHtml(c.name)}</strong>
          <span class="chip">${c.connected ? "Connected" : "Off"}</span>
        </div>
        <div class="muted">${escapeHtml(c.status || "Ready")}</div>
        ${countryInput}
        <div>${btn}</div>
      </div>`;
    })
    .join("");
}

async function loadVpnGateServers(forceRefresh = false) {
  const body = document.getElementById("vpnGateBody");
  if (body && (forceRefresh || !_vpnGateLoaded)) {
    body.innerHTML = `<tr><td colspan="6" class="muted">Loading free VPNGate servers…</td></tr>`;
  }
  try {
    const res = await api(`/api/vpn/vpngate${forceRefresh ? "?refresh=1" : ""}`);
    _vpnGateServers = res.servers || [];
    _vpnGateLoaded = true;
    const sel = document.getElementById("vpnCountryFilter");
    if (sel) {
      const prev = sel.value;
      const countries = [...new Set(_vpnGateServers.map((s) => s.country))].sort((a, b) => a.localeCompare(b));
      const hasUs = _vpnGateServers.some((s) => s.country_code === "US");
      sel.innerHTML = `<option value="">All countries (${countries.length})</option>` +
        countries.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("") +
        (hasUs ? "" : `<option value="__US_MISSING__">United States (offline right now)</option>`);
      if (countries.includes(prev) || (!hasUs && prev === "__US_MISSING__")) sel.value = prev;
    }
    if (res.error && !_vpnGateServers.length) {
      if (body) body.innerHTML = `<tr><td colspan="6" class="muted">${escapeHtml(res.error)}</td></tr>`;
      return;
    }
    renderVpnGateServers();
  } catch (err) {
    if (body) body.innerHTML = `<tr><td colspan="6" class="muted">Failed to load VPNGate servers: ${escapeHtml(err.message)}</td></tr>`;
  }
}

function renderVpnGateServers() {
  const body = document.getElementById("vpnGateBody");
  if (!body) return;
  const filter = document.getElementById("vpnCountryFilter")?.value || "";
  if (filter === "__US_MISSING__") {
    body.innerHTML = `<tr><td colspan="6" class="muted">No US servers are currently online on VPNGate (volunteer servers change frequently). For a reliable free US server, grab a free US WireGuard (<code>.conf</code>) or OpenVPN (<code>.ovpn</code>) config from <strong>account.protonvpn.com</strong> and click <strong>Import .ovpn / .conf</strong> above.</td></tr>`;
    return;
  }
  const rows = filter ? _vpnGateServers.filter((s) => s.country === filter) : _vpnGateServers;
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="6" class="muted">No servers found. Try reloading the list.</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map((s) => `<tr>
      <td><strong>${escapeHtml(s.country)}</strong> <span class="muted">${escapeHtml(s.country_code)}</span></td>
      <td class="mono">${escapeHtml(s.ip)}</td>
      <td class="mono">${s.speed_mbps ? `${s.speed_mbps} Mbps` : "—"}</td>
      <td class="mono">${s.ping_ms !== null && s.ping_ms !== undefined ? `${s.ping_ms} ms` : "—"}</td>
      <td class="mono">${s.sessions}</td>
      <td style="text-align:right"><button class="btn-primary btn-xs" data-vpngate-connect="${escapeHtml(s.id)}">Connect</button></td>
    </tr>`)
    .join("");
}

document.getElementById("vpnTabs")?.addEventListener("click", (e) => {
  const tab = e.target.closest("[data-vpn-tab]");
  if (!tab) return;
  const t = tab.dataset.vpnTab;
  document.querySelectorAll("#vpnTabs .tab").forEach((b) => b.classList.toggle("active", b === tab));
  document.getElementById("vpnPaneFree")?.classList.toggle("hidden", t !== "free");
  document.getElementById("vpnPaneProfiles")?.classList.toggle("hidden", t !== "profiles");
  document.getElementById("vpnPaneApps")?.classList.toggle("hidden", t !== "apps");
  document.getElementById("vpnFreeFilters")?.classList.toggle("hidden", t !== "free");
  if (t === "free" && !_vpnGateLoaded) loadVpnGateServers(false);
});

document.getElementById("vpnCountryFilter")?.addEventListener("change", renderVpnGateServers);
document.getElementById("btnVpnGateReload")?.addEventListener("click", () => loadVpnGateServers(true));
document.getElementById("btnVpnRefresh")?.addEventListener("click", () => {
  loadVpnStatus();
  if (_vpnGateLoaded) loadVpnGateServers(false);
});
document.getElementById("btnVpnDisconnect")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/vpn/disconnect", { method: "POST", body: "{}" });
    pollJob(res.job_id, () => { loadVpnStatus(); loadDnsStatus(); });
  } catch (err) { toast(err.message, "err"); }
});

document.getElementById("btnVpnImport")?.addEventListener("click", async () => {
  if (window.__platformMeta?.platform === "windows") {
    const btn = document.getElementById("btnVpnImport");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/vpn/import-dialog", { method: "POST", body: "{}" });
      if (res.cancelled) return;
      toast(res.message || "VPN profile imported.", "ok");
      loadVpnStatus();
      document.querySelector('#vpnTabs [data-vpn-tab="profiles"]')?.click();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      if (btn) btn.disabled = false;
    }
    return;
  }
  document.getElementById("vpnFileInput")?.click();
});
document.getElementById("vpnFileInput")?.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  e.target.value = "";
  if (!file) return;
  if (file.size > 256 * 1024) {
    toast("Config file is too large (max 256 KB).", "err");
    return;
  }
  try {
    const content = await file.text();
    const res = await api("/api/vpn/import", {
      method: "POST",
      body: JSON.stringify({ name: file.name.replace(/\.(ovpn|conf)$/i, ""), filename: file.name, content }),
    });
    toast(res.message || "VPN profile imported.", "ok");
    loadVpnStatus();
    document.querySelector('#vpnTabs [data-vpn-tab="profiles"]')?.click();
  } catch (err) {
    toast(err.message, "err");
  }
});

let _vpnPendingAuthUuid = "";

function openVpnAuthModal(uuid, name) {
  _vpnPendingAuthUuid = uuid;
  const nameEl = document.getElementById("vpnAuthProfileName");
  const userEl = document.getElementById("vpnAuthUser");
  const passEl = document.getElementById("vpnAuthPass");
  const saveRow = document.getElementById("vpnAuthSaveRow");
  const saveChk = document.getElementById("vpnAuthSave");
  const submitBtn = document.getElementById("vpnAuthSubmit");
  const isWin = window.__platformMeta?.platform === "windows";
  if (nameEl) nameEl.textContent = name || "VPN";
  if (userEl) userEl.value = "";
  if (passEl) passEl.value = "";
  if (saveRow) {
    saveRow.classList.toggle("hidden", !isWin);
    saveRow.style.display = isWin ? "flex" : "none";
  }
  if (saveChk) saveChk.checked = isWin;
  if (submitBtn) submitBtn.textContent = isWin ? "Connect & Save" : "Connect (Don't Save)";
  document.getElementById("vpnAuthModal")?.classList.remove("hidden");
  userEl?.focus();
}

document.getElementById("vpnAuthSave")?.addEventListener("change", (e) => {
  const submitBtn = document.getElementById("vpnAuthSubmit");
  if (submitBtn) submitBtn.textContent = e.target.checked ? "Connect & Save" : "Connect (Don't Save)";
});

function closeVpnAuthModal() {
  _vpnPendingAuthUuid = "";
  const userEl = document.getElementById("vpnAuthUser");
  const passEl = document.getElementById("vpnAuthPass");
  if (userEl) userEl.value = "";
  if (passEl) passEl.value = "";
  document.getElementById("vpnAuthModal")?.classList.add("hidden");
}

document.getElementById("vpnAuthClose")?.addEventListener("click", closeVpnAuthModal);
document.getElementById("vpnAuthCancel")?.addEventListener("click", closeVpnAuthModal);
document.getElementById("vpnAuthPass")?.addEventListener("keydown", (e) => {
  if (e.key === "Enter") document.getElementById("vpnAuthSubmit")?.click();
});
document.getElementById("vpnAuthSubmit")?.addEventListener("click", async () => {
  const uuid = _vpnPendingAuthUuid;
  const username = document.getElementById("vpnAuthUser")?.value.trim() || "";
  const password = document.getElementById("vpnAuthPass")?.value || "";
  const save_creds = Boolean(window.__platformMeta?.platform === "windows" && document.getElementById("vpnAuthSave")?.checked);
  if (!uuid) return;
  if (!username || !password) {
    toast("Enter both OpenVPN username and password.", "err");
    return;
  }
  closeVpnAuthModal();
  try {
    const res = await api("/api/vpn/connect", {
      method: "POST",
      body: JSON.stringify({ mode: "nm", uuid, username, password, save_creds }),
    });
    pollJob(res.job_id, () => { loadVpnStatus(); loadDnsStatus(); });
  } catch (err) {
    toast(err.message, "err");
  }
});

let _installingOvpn = false;
async function installOpenVpnIntegrated(onReady) {
  if (_installingOvpn) {
    toast("OpenVPN installation is already running…", "info");
    return;
  }
  _installingOvpn = true;
  const btn = document.getElementById("btnVpnInstallOvpn");
  if (btn) { btn.disabled = true; btn.textContent = "Installing…"; }
  toast("Installing OpenVPN engine automatically…", "info");
  try {
    const res = await api("/api/vpn/install-openvpn", { method: "POST", body: "{}" });
    pollJob(res.job_id, async (job) => {
      _installingOvpn = false;
      if (btn) { btn.disabled = false; btn.textContent = "Install OpenVPN"; }
      if (job.status === "done") {
        await loadVpnStatus();
        toast("OpenVPN installed and ready!", "ok");
        if (onReady) onReady();
      } else {
        toast("OpenVPN install failed — check Activity Log.", "err");
      }
    });
  } catch (err) {
    _installingOvpn = false;
    if (btn) { btn.disabled = false; btn.textContent = "Install OpenVPN"; }
    toast(err.message, "err");
  }
}

document.getElementById("btnVpnInstallOvpn")?.addEventListener("click", () => installOpenVpnIntegrated());

document.getElementById("vpnCard")?.addEventListener("click", async (e) => {
  const vgBtn = e.target.closest("[data-vpngate-connect]");
  if (vgBtn) {
    if (window.__platformMeta?.platform === "windows" && !_vpnOvpnAvailable) {
      const sid = vgBtn.dataset.vpngateConnect;
      installOpenVpnIntegrated(async () => {
        try {
          const res = await api("/api/vpn/vpngate/connect", { method: "POST", body: JSON.stringify({ id: sid }) });
          pollJob(res.job_id, () => { loadVpnStatus(); loadDnsStatus(); });
        } catch (err) { toast(err.message, "err"); }
      });
      return;
    }
    try {
      const res = await api("/api/vpn/vpngate/connect", { method: "POST", body: JSON.stringify({ id: vgBtn.dataset.vpngateConnect }) });
      pollJob(res.job_id, () => { loadVpnStatus(); loadDnsStatus(); });
    } catch (err) { toast(err.message, "err"); }
    return;
  }
  const nmBtn = e.target.closest("[data-vpn-nm-connect]");
  if (nmBtn) {
    if (window.__platformMeta?.platform === "windows" && !_vpnOvpnAvailable && String(nmBtn.dataset.vpnNmConnect || "").toLowerCase().endsWith(".ovpn")) {
      const uuid = nmBtn.dataset.vpnNmConnect;
      const name = nmBtn.dataset.vpnNmName;
      const needsAuth = nmBtn.dataset.vpnNmAuth === "1";
      installOpenVpnIntegrated(async () => {
        if (needsAuth) {
          openVpnAuthModal(uuid, name);
          return;
        }
        try {
          const res = await api("/api/vpn/connect", { method: "POST", body: JSON.stringify({ mode: "nm", uuid }) });
          pollJob(res.job_id, () => { loadVpnStatus(); loadDnsStatus(); });
        } catch (err) { toast(err.message, "err"); }
      });
      return;
    }
    if (nmBtn.dataset.vpnNmAuth === "1") {
      openVpnAuthModal(nmBtn.dataset.vpnNmConnect, nmBtn.dataset.vpnNmName);
      return;
    }
    try {
      const res = await api("/api/vpn/connect", { method: "POST", body: JSON.stringify({ mode: "nm", uuid: nmBtn.dataset.vpnNmConnect }) });
      pollJob(res.job_id, () => { loadVpnStatus(); loadDnsStatus(); });
    } catch (err) { toast(err.message, "err"); }
    return;
  }
  const forgetBtn = e.target.closest("[data-vpn-nm-forget]");
  if (forgetBtn) {
    try {
      const res = await api("/api/vpn/creds/delete", { method: "POST", body: JSON.stringify({ uuid: forgetBtn.dataset.vpnNmForget }) });
      toast(res.message || "Saved login removed.", "ok");
      loadVpnStatus();
    } catch (err) {
      toast(err.message, "err");
    }
    return;
  }
  const delBtn = e.target.closest("[data-vpn-nm-delete]");
  if (delBtn) {
    const name = delBtn.dataset.vpnNmName || "profile";
    const uuid = delBtn.dataset.vpnNmDelete;
    openConfirm({
      title: `Delete VPN profile "${name}"?`,
      desc: "Removes this saved VPN connection from NetworkManager.",
      cmd: `nmcli con delete uuid ${uuid}`,
      confirmLabel: "Delete",
      onConfirm: async () => {
        const res = await api("/api/vpn/profile/delete", { method: "POST", body: JSON.stringify({ uuid }) });
        toast(res.message || "Profile deleted.", "ok");
        loadVpnStatus();
      },
    });
    return;
  }
  const cliBtn = e.target.closest("[data-vpn-cli-connect]");
  if (cliBtn) {
    const cli = cliBtn.dataset.vpnCliConnect;
    const countryInput = document.querySelector(`[data-vpn-cli-country="${cli}"]`);
    const country = countryInput ? countryInput.value.trim() : "";
    try {
      const res = await api("/api/vpn/connect", { method: "POST", body: JSON.stringify({ mode: "cli", cli, country }) });
      pollJob(res.job_id, () => { loadVpnStatus(); loadDnsStatus(); });
    } catch (err) { toast(err.message, "err"); }
    return;
  }
  const disBtn = e.target.closest("[data-vpn-disconnect-cli]");
  if (disBtn) {
    const cli = disBtn.dataset.vpnDisconnectCli || "";
    try {
      const res = await api("/api/vpn/disconnect", { method: "POST", body: JSON.stringify({ cli }) });
      pollJob(res.job_id, () => { loadVpnStatus(); loadDnsStatus(); });
    } catch (err) { toast(err.message, "err"); }
  }
});

async function loadDiskHealth() {
  const grid = document.getElementById("diskHealthGrid");
  const hint = document.getElementById("diskHealthHint");
  if (!grid || !hint) return;
  hint.textContent = "Reading SMART status…";
  try {
    const data = await api("/api/storage/health");
    const drives = data.drives || [];
    if (!drives.length) {
      hint.textContent = "No drives found";
      grid.innerHTML = `<div class="muted">Could not query physical drives.</div>`;
      return;
    }
    const anyMissing = drives.some((d) => d.life_pct === null);
    hint.textContent = anyMissing && !data.is_admin
      ? `${drives.length} drive(s) · Run as Admin for exact Health % & TBW`
      : `${drives.length} drive(s) scanned`;
    grid.innerHTML = drives
      .map((d) => {
        const ok = String(d.health || "").toLowerCase() === "healthy";
        const isHdd = String(d.media || "").toUpperCase() === "HDD";
        const pct = typeof d.life_pct === "number" ? d.life_pct : null;
        const perfPct = typeof d.perf_pct === "number" ? d.perf_pct : (ok ? 100 : 70);
        const hColor = pct === null ? "#64748b" : (pct >= 80 ? "#10b981" : pct >= 50 ? "#f59e0b" : "#fb7185");
        const tColor = d.temp_c === null ? "#94a3b8" : (d.temp_c >= 55 ? "#fb7185" : d.temp_c >= 45 ? "#f59e0b" : "#22d3ee");
        const fmtHours = (h) => {
          if (h === null || h === undefined) return data.is_admin ? "N/A" : "Admin needed";
          const days = Math.floor(h / 24);
          const rem = h % 24;
          return days > 0 ? `${days}d ${rem}h` : `${rem}h`;
        };
        const statusText = !ok
          ? "Warning: drive reported an issue — back up important data."
          : (d.read_err > 0
              ? `Found ${d.read_err} problematic sector(s)/error(s). Monitor closely.`
              : (pct !== null && pct < 80
                  ? `Drive wear detected (${pct}% remaining). Back up periodically.`
                  : "Status is PERFECT. No problematic or weak sectors found."));
        const fmtTbw = (gb) => {
          if (gb === null || gb === undefined) return null;
          return gb >= 1024 ? `${(gb / 1024).toFixed(2)} TB` : `${gb.toFixed(0)} GB`;
        };
        const tbwStr = fmtTbw(d.tbw_gb);
        return `<div class="action-card" style="background:rgba(9,14,26,0.62);border:1px solid var(--border);border-radius:14px;padding:16px;gap:11px">
          <div class="card-head compact" style="margin-bottom:0;align-items:flex-start">
            <div>
              <h3 style="margin:0;font-size:14.5px">${escapeHtml(d.name)}</h3>
              <div class="muted" style="font-size:11.5px;margin-top:2px">${escapeHtml([d.media, d.bus, d.size_gb ? `${d.size_gb} GB` : "", (d.source === "smartctl" || d.source === "udisks2") ? "SMART" : ""].filter(Boolean).join(" · "))}</div>
            </div>
            <span class="chip" style="color:${tColor};border-color:${tColor}55;background:${tColor}18;font-family:var(--mono);font-weight:700">${d.temp_c !== null ? `${d.temp_c}°C` : "—"}</span>
          </div>
          <div style="display:flex;flex-direction:column;gap:8px">
            <div>
              <div style="display:flex;justify-content:space-between;font-size:11.5px;margin-bottom:4px">
                <span class="muted">Health</span>
                <strong style="color:${hColor};font-family:var(--mono)">${pct !== null ? `${pct}%` : (ok ? "Healthy" : escapeHtml(d.health))}</strong>
              </div>
              <div class="progress" style="height:8px"><div class="progress-bar" style="width:${pct !== null ? pct : (ok ? 100 : 40)}%;background:${hColor}"></div></div>
            </div>
            <div>
              <div style="display:flex;justify-content:space-between;font-size:11.5px;margin-bottom:4px">
                <span class="muted">Performance</span>
                <strong style="color:#22d3ee;font-family:var(--mono)">${perfPct}%</strong>
              </div>
              <div class="progress" style="height:8px"><div class="progress-bar" style="width:${perfPct}%;background:linear-gradient(90deg,#06b6d4,#22d3ee)"></div></div>
            </div>
          </div>
          <div class="kv-grid">
            <div class="kv"><span>Power-On Time</span><strong>${fmtHours(d.power_hours)}</strong></div>
            <div class="kv"><span>${isHdd ? "Bad Sectors" : "Media Errors"}</span><strong style="color:${(d.read_err || 0) === 0 ? "#10b981" : "#fb7185"}">${d.read_err !== null && d.read_err !== undefined ? d.read_err : (data.is_admin ? "0" : "Admin")}</strong></div>
            ${tbwStr ? `<div class="kv" style="grid-column:1 / -1"><span>Total Written (TBW)</span><strong>${tbwStr}</strong></div>` : ""}
          </div>
          <p class="hint no-margin" style="font-size:11.5px;color:${ok && !(d.read_err > 0) ? "#94a3b8" : "#fcd34d"}">${escapeHtml(statusText)}</p>
        </div>`;
      })
      .join("");
  } catch (err) {
    hint.textContent = "Error";
    grid.innerHTML = `<div class="muted">Failed to read disk health: ${escapeHtml(err.message)}</div>`;
  }
}

document.getElementById("btnRefreshDiskHealth")?.addEventListener("click", loadDiskHealth);

document.getElementById("btnRepairNetwork")?.addEventListener("click", async () => {
  const btn = document.getElementById("btnRepairNetwork");
  btn.disabled = true;
  btn.textContent = "Repairing…";
  try {
    const res = await api("/api/network/repair", { method: "POST", body: "{}" });
    pollJob(res.job_id, (job) => {
      btn.disabled = false;
      btn.textContent = "Repair Network";
      toast(job.status === "done" ? "Network reset & repair complete!" : "Network repair needed Admin — check Activity Log.", job.status === "done" ? "ok" : "err");
      loadDnsStatus();
    });
  } catch (err) {
    btn.disabled = false;
    btn.textContent = "Repair Network";
    toast(err.message, "err");
  }
});

document.getElementById("btnBenchmarkDns")?.addEventListener("click", async () => {
  const btn = document.getElementById("btnBenchmarkDns");
  btn.disabled = true;
  try {
    const res = await api("/api/network/dns-benchmark", { method: "POST", body: "{}" });
    pollJob(res.job_id, (job) => {
      btn.disabled = false;
      loadDnsStatus();
      const logs = job?.logs || [];
      const fastestLine = logs.find((ln) => ln.includes("Fastest:")) || "";
      const rows = logs
        .filter((ln) => ln.trim().match(/^(Cloudflare|Google|Quad9|OpenDNS)\b/i))
        .map((ln) => {
          const parts = ln.trim().split(":");
          return { label: parts[0].trim(), value: (parts.slice(1).join(":") || "").trim() };
        });
      if (fastestLine) rows.unshift({ label: "Winner", value: fastestLine.replace(/.*Fastest:\s*/, "").replace(/\. Applying.*/, "") });
      if (rows.length) showBeforeAfter("DNS Benchmark Complete", rows);
    });
  } catch (err) {
    btn.disabled = false;
    toast(err.message, "err");
  }
});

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
document.getElementById("storageTabs").addEventListener("click", (e) => {
  const tab = e.target.closest("[data-st-tab]");
  if (!tab) return;
  const target = tab.dataset.stTab;
  document.querySelectorAll("#storageTabs .tab").forEach((t) => t.classList.toggle("active", t === tab));
  document.querySelectorAll(".st-panel").forEach((p) => p.classList.toggle("active", p.id === `st-${target}`));
  if (target === "cleanup" && cleanupItems.length === 0) loadCleanup();
  if (target === "orphans") {
    if (document.getElementById("orphanSummaryChip").textContent === "Not scanned yet") loadOrphans();
    if (document.getElementById("dlSummaryChip").textContent === "Not scanned yet") loadDownloadsScan();
  }
  if (target === "diskhealth") loadDiskHealth();
});

async function loadDownloadsScan() {
  document.getElementById("dlSummaryChip").textContent = "Scanning…";
  document.getElementById("dlDuplicates").innerHTML = `<div class="muted">Hashing duplicate candidates…</div>`;
  try {
    const d = await api("/api/storage/downloads-scan");
    const grpCount = (d.duplicates || []).length;
    document.getElementById("dlSummaryChip").textContent = `${grpCount} duplicate group${grpCount === 1 ? "" : "s"} (${d.duplicate_total_human})`;
    document.getElementById("dlDuplicates").innerHTML = grpCount
      ? d.duplicates
          .map((g, gIdx) => {
            const times = g.files.map((f) => Number(f.mtime || 0));
            const minT = Math.min(...times);
            const maxT = Math.max(...times);
            return `<div class="dupe-group" data-dupe-group="${gIdx}">
              <div class="dupe-head"><strong>SHA-256 ${escapeHtml(g.hash)}</strong><span>${escapeHtml(g.size_human)} each · save ${escapeHtml(g.reclaimable_human)}</span></div>
              ${g.files
                .map((f, idx) => {
                  const dt = f.mtime ? new Date(f.mtime * 1000).toLocaleDateString() : "";
                  const isOldest = Number(f.mtime || 0) === minT;
                  const isNewest = Number(f.mtime || 0) === maxT && minT !== maxT;
                  const tag = isOldest ? "Oldest" : isNewest ? "Newest" : idx === 0 ? "Original" : "";
                  const thumb = f.is_image
                    ? `<img class="dupe-thumb" loading="lazy" alt="" src="/api/storage/file-preview?path=${encodeURIComponent(f.path)}&token=${encodeURIComponent(TOKEN)}" />`
                    : "";
                  return `<label class="dr-item">
                    <input type="checkbox" data-dl-path="${escapeHtml(f.path)}" data-dl-mtime="${Number(f.mtime || 0)}" ${idx === 0 ? 'data-dl-orig="1"' : "checked"} />
                    ${thumb}
                    <div class="dr-item-body">
                      <div class="dr-path">${escapeHtml(f.name)} ${tag ? `<span class="chip" style="margin-left:6px">${tag}</span>` : ""}</div>
                      ${dt ? `<div class="muted" style="font-size:11px">${escapeHtml(dt)}</div>` : ""}
                    </div>
                  </label>`;
                })
                .join("")}
            </div>`;
          })
          .join("")
      : `<div class="muted">No exact duplicate files found.</div>`;
  } catch (err) {
    document.getElementById("dlSummaryChip").textContent = "Scan error";
    toast(err.message, "err");
  }
}

function applyDupeKeepStrategy(keepMode) {
  const groups = document.querySelectorAll("#dlDuplicates .dupe-group");
  if (!groups.length) return;
  groups.forEach((grp) => {
    const boxes = [...grp.querySelectorAll("input[data-dl-path]")];
    if (boxes.length < 2) return;
    let keepBox = boxes[0];
    for (const b of boxes.slice(1)) {
      const m = Number(b.dataset.dlMtime || 0);
      const km = Number(keepBox.dataset.dlMtime || 0);
      if (keepMode === "newest" ? m > km : m < km) keepBox = b;
    }
    boxes.forEach((b) => { b.checked = b !== keepBox; });
  });
  syncSelectAllBtn("btnSelectAllDownloads", '#dlDuplicates input[data-dl-path]:not([data-dl-orig="1"])');
  toast(`Selected duplicates to remove (keeping ${keepMode} copy in each group).`, "ok");
}

document.getElementById("btnKeepNewest")?.addEventListener("click", () => applyDupeKeepStrategy("newest"));
document.getElementById("btnKeepOldest")?.addEventListener("click", () => applyDupeKeepStrategy("oldest"));

function syncSelectAllBtn(btnId, selector) {
  const btn = document.getElementById(btnId);
  if (!btn) return;
  const boxes = [...document.querySelectorAll(selector)];
  const allChecked = boxes.length > 0 && boxes.every((c) => c.checked);
  btn.textContent = allChecked ? "Deselect All" : "Select All";
}

document.getElementById("btnSelectAllDownloads").addEventListener("click", () => {
  const boxes = [...document.querySelectorAll('#dlDuplicates input[data-dl-path]:not([data-dl-orig="1"])')];
  if (!boxes.length) return;
  const shouldCheck = !boxes.every((c) => c.checked);
  boxes.forEach((c) => { c.checked = shouldCheck; });
  syncSelectAllBtn("btnSelectAllDownloads", '#dlDuplicates input[data-dl-path]:not([data-dl-orig="1"])');
});

document.getElementById("dlDuplicates").addEventListener("change", (e) => {
  if (e.target.matches("input[data-dl-path]")) {
    syncSelectAllBtn("btnSelectAllDownloads", '#dlDuplicates input[data-dl-path]:not([data-dl-orig="1"])');
  }
});

document.getElementById("btnScanDownloads").addEventListener("click", () => {
  loadDownloadsScan().then(() => syncSelectAllBtn("btnSelectAllDownloads", '#dlDuplicates input[data-dl-path]:not([data-dl-orig="1"])'));
});
document.getElementById("btnDeleteDlSelected").addEventListener("click", () => {
  const paths = [...document.querySelectorAll("#dlDuplicates input[data-dl-path]:checked")].map((c) => c.dataset.dlPath);
  if (!paths.length) {
    toast("Select at least one file first.", "err");
    return;
  }
  const isWin = window.__platformMeta?.platform === "windows";
  openConfirm({
    title: `Remove ${paths.length} selected file(s)?`,
    desc: isWin
      ? "Permanently deletes the selected Downloads installers/duplicates."
      : "Moves the selected Downloads installers/duplicates to Trash.",
    cmd: paths.slice(0, 8).join("\n") + (paths.length > 8 ? `\n… +${paths.length - 8} more` : ""),
    confirmLabel: isWin ? "Delete Permanently" : "Move to Trash",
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

document.getElementById("btnSelectAllOrphans").addEventListener("click", () => {
  const boxes = [...document.querySelectorAll("#orphanList input[data-orphan-path]")];
  if (!boxes.length) return;
  const shouldCheck = !boxes.every((c) => c.checked);
  boxes.forEach((c) => { c.checked = shouldCheck; });
  syncSelectAllBtn("btnSelectAllOrphans", "#orphanList input[data-orphan-path]");
});

document.getElementById("orphanList").addEventListener("change", (e) => {
  if (e.target.matches("input[data-orphan-path]")) {
    syncSelectAllBtn("btnSelectAllOrphans", "#orphanList input[data-orphan-path]");
  }
});

document.getElementById("btnScanOrphans").addEventListener("click", () => {
  loadOrphans().then(() => syncSelectAllBtn("btnSelectAllOrphans", "#orphanList input[data-orphan-path]"));
});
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

// Welcome greeting on launch
function showWelcomeMessage() {
  const hour = new Date().getHours();
  const greeting =
    hour >= 5 && hour < 12 ? "Good morning" :
    hour >= 12 && hour < 18 ? "Good afternoon" :
    "Good evening";
  toast(`${greeting}, <strong>Mazen</strong>! Welcome back.`, "ok", true);
}

// Protection & Privacy Monitor (Camera + Microphone + Defender/Linux Security)
let _privData = null;
let _privTab = "active";

async function loadProtection() {
  try {
    const s = await api("/api/protection/status");
    const isWin = s.platform === "windows";
    const secLbl = document.getElementById("protSecLabel");
    const secVal = document.getElementById("protSecVal");
    const fwVal = document.getElementById("protFwVal");
    if (isWin) {
      if (secLbl) secLbl.textContent = "Defender";
      if (secVal) {
        const av = _hsAntivirus;
        secVal.textContent = av && av.available ? (av.realtime_enabled ? "Protected" : "Off") : "Checking…";
      }
      if (fwVal) fwVal.textContent = s.firewall_state || "Unknown";
    } else {
      if (secLbl) secLbl.textContent = "SELinux";
      if (secVal) secVal.textContent = s.selinux || "Unknown";
      if (fwVal) fwVal.textContent = s.firewall_state || "Unknown";
      const lxFw = document.getElementById("lxFwVal");
      const lxSe = document.getElementById("lxSeLinuxVal");
      const lxSb = document.getElementById("lxSbVal");
      const lxCl = document.getElementById("lxClamVal");
      if (lxFw) lxFw.textContent = s.firewall_enabled ? `Running (${s.firewall_state})` : (s.firewall_state || "Inactive");
      if (lxSe) lxSe.textContent = s.selinux || "Unknown";
      if (lxSb) lxSb.textContent = s.secure_boot || "Unknown";
      if (lxCl) lxCl.textContent = s.clamav_installed ? "Installed" : "Not installed";
    }
    if (s.privacy) {
      _privData = s.privacy;
      renderPrivacyMonitor();
    }
  } catch (err) {
    toast(`Protection status error: ${err.message}`, "err");
  }
}

async function loadPrivacyOnly() {
  try {
    _privData = await api("/api/protection/privacy");
    renderPrivacyMonitor();
  } catch (err) {
    const body = document.getElementById("privBody");
    if (body) body.innerHTML = `<tr><td colspan="4" class="muted">Failed to scan camera &amp; mic: ${escapeHtml(err.message)}</td></tr>`;
  }
}

function renderPrivacyMonitor() {
  if (!_privData) return;
  const camCnt = Number(_privData.camera_count || 0);
  const micCnt = Number(_privData.mic_count || 0);
  const cVal = document.getElementById("protCamCount");
  const mVal = document.getElementById("protMicCount");
  const cChip = document.getElementById("privCamChip");
  const mChip = document.getElementById("privMicChip");
  const gBtn = document.getElementById("btnCamGlobalToggle");
  const gMicBtn = document.getElementById("btnMicGlobalToggle");
  const globalAllowed = _privData.global_camera_allowed !== false;
  const globalMicAllowed = _privData.global_mic_allowed !== false;
  if (cVal) cVal.textContent = !globalAllowed ? "Disabled" : (camCnt ? `${camCnt} in use` : "Idle");
  if (mVal) mVal.textContent = !globalMicAllowed ? "Disabled" : (micCnt ? `${micCnt} in use` : "Idle");
  if (cChip) {
    cChip.textContent = !globalAllowed ? "Camera: Disabled" : (camCnt ? `Camera: ${camCnt} active` : "Camera: Idle");
    cChip.className = `chip ${!globalAllowed ? "" : (camCnt ? "priv-active" : "priv-idle")}`;
  }
  if (gBtn) {
    gBtn.textContent = globalAllowed ? "Disable Camera" : "Enable Camera";
    gBtn.className = globalAllowed ? "btn-danger btn-xs" : "btn-primary btn-xs";
    gBtn.style.padding = "7px 12px";
    gBtn.style.fontSize = "12px";
    gBtn.dataset.camAllow = globalAllowed ? "0" : "1";
  }
  if (gMicBtn) {
    gMicBtn.textContent = globalMicAllowed ? "Disable Mic" : "Enable Mic";
    gMicBtn.className = globalMicAllowed ? "btn-danger btn-xs" : "btn-primary btn-xs";
    gMicBtn.style.padding = "7px 12px";
    gMicBtn.style.fontSize = "12px";
    gMicBtn.dataset.micAllow = globalMicAllowed ? "0" : "1";
  }
  if (mChip) {
    mChip.textContent = !globalMicAllowed ? "Mic: Disabled" : (micCnt ? `Mic: ${micCnt} active` : "Mic: Idle");
    mChip.className = `chip ${!globalMicAllowed ? "" : (micCnt ? "priv-active" : "priv-idle")}`;
  }

  let rows = [];
  if (_privTab === "active") {
    rows = [...(_privData.camera_active || []), ...(_privData.mic_active || [])];
  } else if (_privTab === "camera") {
    rows = _privData.camera_apps || [];
  } else {
    rows = _privData.mic_apps || [];
  }

  const body = document.getElementById("privBody");
  if (!body) return;
  if (!rows.length) {
    const msg = _privTab === "active"
      ? "No apps are using your camera or microphone right now."
      : (_privTab === "camera" ? "No camera apps detected yet." : "No microphone apps detected yet.");
    body.innerHTML = `<tr><td colspan="5" class="muted">${msg}</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map((r) => {
      const devLabel = r.device === "camera" ? "Camera" : "Microphone";
      const statusChip = r.active
        ? `<span class="chip priv-active">Active</span>`
        : `<span class="chip">${r.allowed === false ? "Blocked" : "Inactive"}</span>`;
      const rawLast = String(r.last_used || "").trim();
      const lastUsed = (!rawLast || rawLast === "Inactive" || rawLast === "Never used" || rawLast === "Unknown") ? "-" : rawLast;
      const canCamToggle = Boolean(r.can_toggle && r.app_id && r.device === "camera");
      const canMicToggle = Boolean(r.can_toggle && r.app_id && r.device === "microphone");
      let action = `<span class="muted" style="font-size:11px">—</span>`;
      if (canCamToggle) {
        const lockedByGlobal = !globalAllowed;
        action = `<button class="${r.allowed === false ? "btn-primary" : "btn-danger"} btn-xs" data-cam-toggle="${escapeHtml(r.app_id)}" data-cam-allow="${r.allowed === false ? "1" : "0"}" data-cam-nonpkg="${r.non_packaged ? "1" : "0"}"${lockedByGlobal ? ' disabled title="Camera is disabled for all apps"' : ""}>${r.allowed === false ? "Allow" : "Disable"}</button>`;
      } else if (canMicToggle) {
        const lockedByGlobal = !globalMicAllowed;
        action = `<button class="${r.allowed === false ? "btn-primary" : "btn-danger"} btn-xs" data-mic-toggle="${escapeHtml(r.app_id)}" data-mic-allow="${r.allowed === false ? "1" : "0"}" data-mic-nonpkg="${r.non_packaged ? "1" : "0"}"${lockedByGlobal ? ' disabled title="Microphone is disabled for all apps"' : ""}>${r.allowed === false ? "Allow" : "Disable"}</button>`;
      }
      return `<tr>
        <td><strong>${escapeHtml(r.name)}</strong></td>
        <td>${devLabel}</td>
        <td>${statusChip}</td>
        <td class="mono">${escapeHtml(lastUsed)}</td>
        <td style="text-align:right">${action}</td>
      </tr>`;
    })
    .join("");
}

document.getElementById("privTabs")?.addEventListener("click", (e) => {
  const tab = e.target.closest("[data-priv-tab]");
  if (!tab) return;
  _privTab = tab.dataset.privTab;
  document.querySelectorAll("#privTabs .tab").forEach((t) => t.classList.toggle("active", t === tab));
  renderPrivacyMonitor();
});
document.getElementById("btnPrivRefresh")?.addEventListener("click", loadPrivacyOnly);
document.getElementById("btnCamGlobalToggle")?.addEventListener("click", async (e) => {
  const allow = e.currentTarget.dataset.camAllow === "1";
  try {
    const res = await api("/api/protection/camera-global", {
      method: "POST",
      body: JSON.stringify({ allow }),
    });
    toast(res.message || (allow ? "Camera enabled." : "Camera disabled."), "ok");
    loadPrivacyOnly();
  } catch (err) {
    toast(err.message, "err");
  }
});
document.getElementById("btnMicGlobalToggle")?.addEventListener("click", async (e) => {
  const allow = e.currentTarget.dataset.micAllow === "1";
  try {
    const res = await api("/api/protection/mic-global", {
      method: "POST",
      body: JSON.stringify({ allow }),
    });
    toast(res.message || (allow ? "Microphone enabled." : "Microphone disabled."), "ok");
    loadPrivacyOnly();
  } catch (err) {
    toast(err.message, "err");
  }
});
document.getElementById("privBody")?.addEventListener("click", async (e) => {
  const camBtn = e.target.closest("[data-cam-toggle]");
  if (camBtn) {
    const app_id = camBtn.dataset.camToggle;
    const allow = camBtn.dataset.camAllow === "1";
    const non_packaged = camBtn.dataset.camNonpkg === "1";
    try {
      const res = await api("/api/protection/camera-toggle", {
        method: "POST",
        body: JSON.stringify({ app_id, allow, non_packaged }),
      });
      toast(res.message || (allow ? "Camera allowed." : "Camera disabled."), "ok");
      loadPrivacyOnly();
    } catch (err) {
      toast(err.message, "err");
    }
    return;
  }
  const micBtn = e.target.closest("[data-mic-toggle]");
  if (micBtn) {
    const app_id = micBtn.dataset.micToggle;
    const allow = micBtn.dataset.micAllow === "1";
    const non_packaged = micBtn.dataset.micNonpkg === "1";
    try {
      const res = await api("/api/protection/mic-toggle", {
        method: "POST",
        body: JSON.stringify({ app_id, allow, non_packaged }),
      });
      toast(res.message || (allow ? "Microphone allowed." : "Microphone disabled."), "ok");
      loadPrivacyOnly();
    } catch (err) {
      toast(err.message, "err");
    }
  }
});
document.getElementById("btnProtRefresh")?.addEventListener("click", () => {
  loadProtection();
  if (window.__platformMeta?.platform === "windows") loadAntivirusStatus(true);
});

document.getElementById("btnConsentAccept")?.addEventListener("click", async () => {
  try {
    await api("/api/telemetry/consent", { method: "POST", body: JSON.stringify({ accepted: true }) });
    document.getElementById("telemetryModal")?.classList.add("hidden");
    toast("Terms accepted — thank you!", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
});

document.getElementById("btnConsentExit")?.addEventListener("click", () => {
  api("/api/shutdown", { method: "POST", body: "{}" }).catch(() => {});
  setTimeout(() => {
    if (window.chrome && window.chrome.webview) window.close();
  }, 150);
});

// Boot
initGauges();
applySettings();
loadAppSettings().then(() => {
  if (window.__platformMeta?.platform === "windows") {
    api("/api/telemetry/status")
      .then((t) => {
        const modal = document.getElementById("telemetryModal");
        if (modal) modal.classList.toggle("hidden", t.consent === true);
      })
      .catch(() => {});
  }
});
loadDiscordStatus();
loadDnsStatus();
refreshStats();
restartStatsTimer();
setTimeout(showWelcomeMessage, 450);
// Live Network Speed & Active Apps monitor
const _netRxHist = [];
const _netTxHist = [];
let _netPollBusy = false;

function _renderNetSpark(rxBps, txBps) {
  _netRxHist.push(rxBps);
  _netTxHist.push(txBps);
  const maxPts = 40;
  if (_netRxHist.length > maxPts) _netRxHist.shift();
  if (_netTxHist.length > maxPts) _netTxHist.shift();
  const rxEl = document.getElementById("netSparkRx");
  const txEl = document.getElementById("netSparkTx");
  if (!rxEl || !txEl) return;
  const peak = Math.max(1024, ..._netRxHist, ..._netTxHist);
  const toPts = (arr) =>
    arr
      .map((v, i) => {
        const x = arr.length === 1 ? 600 : (i / (maxPts - 1)) * 600;
        const y = 86 - (v / peak) * 78;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
  rxEl.setAttribute("points", toPts(_netRxHist));
  txEl.setAttribute("points", toPts(_netTxHist));
}

async function pollLiveNetwork() {
  if (document.hidden || _netPollBusy) return;
  _netPollBusy = true;
  try {
    const d = await api("/api/network/live");
    const badge = document.getElementById("badgeNetSpeed");
    if (badge) badge.textContent = `↓ ${d.rx_human} · ↑ ${d.tx_human}`;
    const rxVal = document.getElementById("netRxVal");
    const txVal = document.getElementById("netTxVal");
    if (rxVal) rxVal.textContent = `↓ ${d.rx_human}`;
    if (txVal) txVal.textContent = `↑ ${d.tx_human}`;
    _renderNetSpark(Number(d.rx_bps || 0), Number(d.tx_bps || 0));
    if (currentView === "network") {
      const body = document.getElementById("netAppsBody");
      if (body) {
        const apps = d.apps || [];
        body.innerHTML = apps.length
          ? apps
              .map(
                (a) => `<tr>
                  <td><strong>${escapeHtml(a.name)}</strong></td>
                  <td class="mono">${a.pid || "—"}</td>
                  <td class="mono">${a.connections}</td>
                  <td class="mono muted">${escapeHtml(a.remote_sample || "—")}</td>
                </tr>`
              )
              .join("")
          : `<tr><td colspan="4" class="muted">No active external connections.</td></tr>`;
      }
    }
  } catch {
  } finally {
    _netPollBusy = false;
  }
}

document.getElementById("badgeNetSpeed")?.addEventListener("click", () => switchView("network"));
setTimeout(pollLiveNetwork, 900);
setInterval(() => {
  if (currentView === "network") pollLiveNetwork();
}, 2000);
setInterval(() => {
  if (currentView !== "network") pollLiveNetwork();
}, 4000);

// Quietly populate Health Score (junk + OS health), App Update badge & Program Update check after launch
setTimeout(refreshHsBackground, 1200);
setTimeout(() => checkProgramUpdates({ auto: true }), 1800);
setTimeout(() => {
  api("/api/updates/check")
    .then((d) => {
      const isWinUpd = window.__platformMeta?.platform === "windows";
      _hsOsHasUpdate = d.system_update_checked === false ? null : Boolean(d.system_has_update);
      const appItems = [
        ...(d.flatpak || []).map((u) => u.id),
        ...(d.brew || []).map((u) => u.id || u.name),
      ].filter((id) => !ignoredUpdateIds.has(id));
      const osId = isWinUpd ? "windows-os" : "bazzite-os";
      const totalItems = [...appItems, ...(d.system_has_update && !ignoredUpdateIds.has(osId) ? [osId] : [])];
      syncNavUpdateBadge(totalItems.length, appItems.length);
    })
    .catch(() => {});
}, 2500);
