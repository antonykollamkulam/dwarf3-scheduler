/* DWARF 3 Smart Scheduler — Frontend Controller */

const state = {
  settings: null,
  night: null,
  weather: null,
  device: null,
  queue: [],
  options: { shutters: ["15", "30", "60"], gains: ["60", "80"], filters: [] },
  tasks: [],
  mountMode: "alt_az",
  editingTaskIdx: null,
};

const $ = (id) => document.getElementById(id);

function showToast(msg, duration = 3800) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), duration);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || data.error || `Request failed (${res.status})`);
  }
  return data;
}

function fmtEpochTime(ep) {
  if (!ep) return "--:--";
  const d = new Date(ep * 1000);
  const tz = state.settings?.timezone;
  try {
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false, ...(tz ? { timeZone: tz } : {}) });
  } catch {
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  }
}

function fmtEpochShort(ep) {
  if (!ep) return "--";
  const d = new Date(ep * 1000);
  const tz = state.settings?.timezone;
  try {
    return d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false, ...(tz ? { timeZone: tz } : {}) });
  } catch {
    return d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
  }
}

function estimateFramesLocal(durMin, shutterStr) {
  let sec = 15;
  if (String(shutterStr).includes("/")) {
    const [a, b] = String(shutterStr).split("/").map(Number);
    if (a && b) sec = a / b;
  } else {
    sec = parseFloat(shutterStr) || 15;
  }
  const raw = Math.round((durMin * 60) / (sec + 2.1));
  return raw >= 20 ? Math.max(5, Math.round(raw / 5) * 5) : Math.max(1, raw);
}

/* ------------------------------------------------------------------
   Bootstrap, Sky Bar & Geolocation
------------------------------------------------------------------ */

async function bootstrap(refreshWeather = false) {
  try {
    const data = await api(`/api/bootstrap?refresh_weather=${refreshWeather}`);
    state.settings = data.settings;
    state.night = data.night;
    state.weather = data.weather;
    state.device = data.device;
    state.queue = data.queue || [];
    state.options = data.options || state.options;
    state.mountMode = data.settings.mount_mode || "alt_az";

    applySettingsToUI();
    renderSkyBar();
    renderDevicePill();
    renderQueue();
    updateMountModeUI();

    if (!$("input-night-date").value && data.night?.night_date) {
      $("input-night-date").value = data.night.night_date;
    }
    if (data.night?.dusk && !$("input-win-start").dataset.userEdited) {
      $("input-win-start").value = data.night.dusk;
    }
    if (data.night?.dawn && !$("input-win-end").dataset.userEdited) {
      $("input-win-end").value = data.night.dawn;
    }
  } catch (err) {
    showToast(`Failed to load app state: ${err.message}`);
  }
}

function applySettingsToUI() {
  const s = state.settings;
  if (!s) return;
  $("set-ip").value = s.dwarf_ip || "192.168.88.1";
  $("set-ws-port").value = s.ws_port || 9900;
  $("set-http-port").value = s.http_port || 8082;
  $("set-simulator").checked = Boolean(s.simulator_mode);
  $("set-city").value = s.city_name || "";
  $("set-lat").value = s.latitude ?? "";
  $("set-lon").value = s.longitude ?? "";
  $("set-tz").value = s.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  $("set-min-alt").value = s.min_alt_deg ?? 25;
  document.body.classList.toggle("night-vision", Boolean(s.night_vision));
}

function renderSkyBar() {
  const s = state.settings || {};
  const n = state.night || {};
  const w = state.weather || {};
  const tonight = w.tonight || {};

  $("sky-city").textContent = s.city_name || `${Number(s.latitude).toFixed(2)}, ${Number(s.longitude).toFixed(2)}`;
  $("sky-dark").textContent = `${n.dusk || "--:--"} – ${n.dawn || "--:--"}`;
  $("sky-moon").textContent = n.moon_illum_pct != null ? `${Math.round(n.moon_illum_pct)}%` : "--%";

  const ratingEl = $("sky-rating");
  if (w.available && tonight.rating) {
    ratingEl.textContent = `${tonight.rating} (${Math.round(tonight.avg_cloud_pct ?? 0)}% clouds)`;
    ratingEl.style.color =
      tonight.avg_cloud_pct <= 25 ? "var(--ok)" :
      tonight.avg_cloud_pct <= 55 ? "var(--warn)" : "var(--bad)";
  } else {
    ratingEl.textContent = "Offline forecast";
    ratingEl.style.color = "var(--text-muted)";
  }

  $("sky-summary-text").textContent = tonight.summary || "";

  const strip = $("sky-hourly-strip");
  strip.innerHTML = "";
  const nightHours = tonight.night_hours || [];
  nightHours.forEach((h) => {
    const color = h.cloud_pct <= 25 ? "var(--ok)" : h.cloud_pct <= 55 ? "var(--warn)" : "var(--bad)";
    const cell = document.createElement("div");
    cell.className = "hour-cell";
    cell.innerHTML = `
      <div class="hour-time">${h.local_label}</div>
      <div class="hour-cloud" style="color:${color}">${Math.round(h.cloud_pct)}%</div>
      <div class="hour-bar"><div class="hour-bar-fill" style="width:${Math.max(8, h.cloud_pct)}%;background:${color}"></div></div>
    `;
    strip.appendChild(cell);
  });
}

function renderDevicePill() {
  const pill = $("btn-device-pill");
  const label = $("device-pill-label");
  const d = state.device || {};
  pill.classList.remove("status-online", "status-sim", "status-offline");
  if (d.simulator) {
    pill.classList.add("status-sim");
    label.textContent = "Simulator Mode";
  } else if (d.connected) {
    pill.classList.add("status-online");
    label.textContent = d.deviceName || `DWARF 3 (${d.ip})`;
  } else {
    pill.classList.add("status-offline");
    label.textContent = "DWARF 3 Offline";
  }
}

async function detectBrowserGPS() {
  if (!navigator.geolocation) {
    showToast("Browser GPS unavailable — search your city in Device & Setup.");
    return;
  }
  showToast("Detecting your current location…");
  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      const lat = Number(pos.coords.latitude.toFixed(4));
      const lon = Number(pos.coords.longitude.toFixed(4));
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
      await api("/api/settings", {
        method: "POST",
        body: JSON.stringify({
          latitude: lat,
          longitude: lon,
          timezone: tz,
          city_name: `${lat.toFixed(2)}°, ${lon.toFixed(2)}°`,
        }),
      });
      await bootstrap(true);
      showToast("Location & tonight's clear-sky forecast updated!");
    },
    () => showToast("Location permission denied — set your city in Device & Setup."),
    { timeout: 8000 }
  );
}

/* ------------------------------------------------------------------
   Mount Mode Toggle (Normal Alt-Az vs EQ Mode)
------------------------------------------------------------------ */

function updateMountModeUI() {
  const isEq = state.mountMode === "eq";
  $("mode-altaz").classList.toggle("active", !isEq);
  $("mode-eq").classList.toggle("active", isEq);
  $("recalc-mode-label").textContent = isEq ? "EQ Mode" : "Normal (Alt-Az)";
}

async function setMountMode(mode) {
  state.mountMode = mode;
  updateMountModeUI();
  await api("/api/settings", { method: "POST", body: JSON.stringify({ mount_mode: mode }) });
  if (state.tasks.length > 0) {
    showToast(`Switched to ${mode === "eq" ? "EQ Mode (30–60s subs)" : "Normal Alt-Az (15s subs)"} — tap "Optimize" to update existing rows.`);
  }
}

async function reoptimizeTasksForMountMode() {
  if (!state.tasks.length) return;
  showToast(`Optimizing settings for ${state.mountMode === "eq" ? "EQ Mode" : "Normal (Alt-Az)"}…`);
  const updated = [];
  for (const tk of state.tasks) {
    const ev = await api("/api/evaluate-task", {
      method: "POST",
      body: JSON.stringify({
        name: tk.name,
        designation: tk.designation || "",
        ra_hours: tk.ra_hours,
        dec_deg: tk.dec_deg,
        date: tk.date,
        start_time: tk.start_time,
        end_time: tk.end_time,
        mosaic: tk.mosaic,
        horizontal_scale: tk.horizontal_scale,
        vertical_scale: tk.vertical_scale,
        auto_recommend: true,
        mount_mode: state.mountMode,
      }),
    });
    updated.push(ev);
  }
  state.tasks = updated;
  renderPlan();
  showToast(`Updated all ${updated.length} target(s) for ${state.mountMode === "eq" ? "EQ Mode" : "Normal (Alt-Az)"}!`);
}

/* ------------------------------------------------------------------
   Parsing & Auto-Planning
------------------------------------------------------------------ */

async function runParse() {
  const text = $("input-text").value.trim();
  if (!text) {
    showToast("Type what you want to shoot or paste a schedule table first.");
    return;
  }
  const btn = $("btn-parse");
  btn.disabled = true;
  btn.textContent = "Planning…";
  try {
    const res = await api("/api/parse", {
      method: "POST",
      body: JSON.stringify({
        text,
        night_date: $("input-night-date").value || null,
        start_time: $("input-win-start").value || null,
        end_time: $("input-win-end").value || null,
        mount_mode: state.mountMode,
      }),
    });
    handlePlanResponse(res);
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Build Plan";
  }
}

async function runAutoPlan() {
  const btn = $("btn-auto-plan");
  btn.disabled = true;
  btn.textContent = "Building…";
  try {
    const res = await api("/api/auto-plan", {
      method: "POST",
      body: JSON.stringify({
        night_date: $("input-night-date").value || null,
        start_time: $("input-win-start").value || "19:30",
        end_time: $("input-win-end").value || "03:30",
        max_targets: 4,
        mount_mode: state.mountMode,
      }),
    });
    handlePlanResponse(res);
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Auto-Plan Tonight";
  }
}

function handlePlanResponse(res) {
  // Analysis banner
  const banner = $("analysis-banner");
  const badge = $("analysis-badge");
  const summary = $("analysis-summary");
  const reportsWrap = $("requested-reports");
  const recsWrap = $("recommendations-wrap");
  const recsGrid = $("recommendations-grid");

  banner.classList.remove("hidden");
  summary.textContent = res.summary || "";

  const hasUnviable = (res.requested_reports || []).some((r) => !r.viable) || res.mode === "unrecognized";
  badge.className = `verdict-pill ${hasUnviable ? "verdict-bad" : res.tasks?.length ? "verdict-great" : "verdict-fair"}`;
  badge.textContent = hasUnviable ? "Check Sky" : res.mode === "table_schedule" ? "Parsed" : state.mountMode === "eq" ? "EQ Plan" : "Alt-Az Plan";

  reportsWrap.innerHTML = "";
  (res.requested_reports || []).forEach((r) => {
    const pillCls = r.verdict === "great" ? "verdict-great" : r.verdict === "fair" ? "verdict-fair" : "verdict-bad";
    const pillTxt = r.verdict === "great" ? "Great Tonight" : r.verdict === "fair" ? "Fair Tonight" : "Not Ideal Tonight";
    const div = document.createElement("div");
    div.className = "report-item";
    div.innerHTML = `
      <div class="report-item-top">
        <strong>${r.name}</strong>
        <span class="verdict-pill ${pillCls}">${pillTxt} · Peak ${r.max_alt_deg}°${r.avg_cloud_pct != null ? ` · ${Math.round(r.avg_cloud_pct)}% clouds` : ""}</span>
      </div>
      <p class="report-reason">${[...(r.highlights || []), ...(r.issues || []), r.recommended_settings?.reasoning || ""].filter(Boolean).join(" ")}</p>
    `;
    reportsWrap.appendChild(div);
  });

  // Alternative / extra recommendations
  const recs = res.recommendations || [];
  recsGrid.innerHTML = "";
  if (recs.length) {
    recsWrap.classList.remove("hidden");
    recs.forEach((rec) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "rec-card";
      btn.innerHTML = `
        <strong>+ ${rec.name}</strong>
        <div class="rec-meta">${rec.best_window} · Peak ${rec.max_alt_deg}° · ${rec.filter.replace(" Filter", "")} ${rec.shutter}s G${rec.gain}</div>
      `;
      btn.onclick = () => addRecommendedTarget(rec);
      recsGrid.appendChild(btn);
    });
  } else {
    recsWrap.classList.add("hidden");
  }

  state.tasks = res.tasks || [];
  const dateLabel = $("input-night-date").value || (state.night?.night_date || "Tonight");
  $("input-schedule-name").value = `${dateLabel} ${state.mountMode === "eq" ? "EQ" : "Alt-Az"} Session`;
  renderPlan();
}

async function addRecommendedTarget(rec) {
  const [start_time, end_time] = (rec.best_window || "21:00–22:30").split("–");
  // Place after last existing task (+5 min gap) if tasks already exist
  let sTime = start_time || "21:00";
  let eTime = end_time || "22:30";
  let dateStr = $("input-night-date").value || state.night?.night_date;

  if (state.tasks.length) {
    const last = state.tasks[state.tasks.length - 1];
    const nextStart = new Date((last.end_epoch + 5 * 60) * 1000);
    const nextEnd = new Date((last.end_epoch + 95 * 60) * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    dateStr = `${nextStart.getFullYear()}-${pad(nextStart.getMonth() + 1)}-${pad(nextStart.getDate())}`;
    sTime = `${pad(nextStart.getHours())}:${pad(nextStart.getMinutes())}`;
    eTime = `${pad(nextEnd.getHours())}:${pad(nextEnd.getMinutes())}`;
  }

  try {
    const tk = await api("/api/evaluate-task", {
      method: "POST",
      body: JSON.stringify({
        name: rec.name,
        designation: rec.designation,
        date: dateStr,
        start_time: sTime,
        end_time: eTime,
        auto_recommend: true,
        mount_mode: state.mountMode,
      }),
    });
    state.tasks.push(tk);
    renderPlan();
    showToast(`Added ${tk.name} to your plan.`);
  } catch (err) {
    showToast(err.message);
  }
}

/* ------------------------------------------------------------------
   Render Editable Plan & Visual Night Timeline
------------------------------------------------------------------ */

function computeGapWarnings() {
  const warns = [];
  const sorted = [...state.tasks].sort((a, b) => a.start_epoch - b.start_epoch);
  for (let i = 1; i < sorted.length; i++) {
    const gapMin = Math.round((sorted[i].start_epoch - sorted[i - 1].end_epoch) / 60);
    if (gapMin < 0) {
      warns.push(`Overlap: "${sorted[i - 1].name}" and "${sorted[i].name}" overlap by ${-gapMin} min.`);
    } else if (gapMin < 5) {
      warns.push(`Tight gap (${gapMin} min) between "${sorted[i - 1].name}" and "${sorted[i].name}" — DWARF 3 needs ≥ 5 min to slew & calibrate.`);
    }
  }
  sorted.forEach((tk) => {
    if (tk.ra_hours == null || tk.dec_deg == null) {
      warns.push(`"${tk.name}" has no RA/Dec coordinates yet — pick it from the catalog.`);
    }
  });
  return warns;
}

function renderTimeline() {
  const wrap = $("timeline-wrap");
  if (!state.tasks.length) {
    wrap.innerHTML = "";
    return;
  }
  const sorted = [...state.tasks].sort((a, b) => a.start_epoch - b.start_epoch);
  const minEp = Math.min(...sorted.map((t) => t.start_epoch)) - 900;
  const maxEp = Math.max(...sorted.map((t) => t.end_epoch)) + 900;
  const span = Math.max(3600, maxEp - minEp);

  const W = 820;
  const H = 68;
  const padX = 16;
  const innerW = W - padX * 2;
  const xFor = (ep) => padX + ((ep - minEp) / span) * innerW;

  let bars = "";
  sorted.forEach((tk, i) => {
    const x1 = xFor(tk.start_epoch);
    const x2 = xFor(tk.end_epoch);
    const bw = Math.max(18, x2 - x1);
    const fill = tk.filter?.includes("Duo") ? "#d97b43" : "#4b96d4";
    const fullLbl = `${i + 1}. ${tk.name}`;
    const maxChars = Math.max(3, Math.floor((bw - 12) / 6.8));
    const shortLbl = fullLbl.length > maxChars ? fullLbl.slice(0, Math.max(1, maxChars - 1)) + "…" : fullLbl;
    bars += `
      <rect x="${x1.toFixed(1)}" y="14" width="${bw.toFixed(1)}" height="28" rx="6" fill="${fill}" fill-opacity="0.85"></rect>
      <text x="${(x1 + 6).toFixed(1)}" y="32" fill="#0c1015" font-size="11" font-weight="600" font-family="Inter,sans-serif">${shortLbl}</text>
      <text x="${x1.toFixed(1)}" y="57" fill="#8f9db2" font-size="10" font-family="JetBrains Mono,monospace">${tk.start_time}</text>
    `;
  });
  const last = sorted[sorted.length - 1];
  bars += `<text x="${Math.min(W - 42, xFor(last.end_epoch) - 24).toFixed(1)}" y="57" fill="#8f9db2" font-size="10" font-family="JetBrains Mono,monospace">${last.end_time}</text>`;

  wrap.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="68" role="img" aria-label="Night schedule timeline">
      <line x1="${padX}" y1="44" x2="${W - padX}" y2="44" stroke="rgba(255,255,255,0.12)" stroke-width="1"/>
      ${bars}
    </svg>
  `;
}

function renderPlan() {
  const sec = $("plan-section");
  const container = $("tasks-container");
  if (!state.tasks.length) {
    sec.classList.add("hidden");
    return;
  }
  sec.classList.remove("hidden");

  const totalMin = state.tasks.reduce((acc, t) => acc + (t.duration_min || 0), 0);
  const totalFrames = state.tasks.reduce((acc, t) => acc + (t.frames || 0), 0);
  $("plan-meta").textContent = `${state.tasks.length} target(s) · ${(totalMin / 60).toFixed(1)} hrs total · ~${totalFrames} frames · ${state.mountMode === "eq" ? "EQ Mode" : "Normal (Alt-Az)"}`;

  renderTimeline();

  const warns = computeGapWarnings();
  const warnBox = $("plan-warnings");
  if (warns.length) {
    warnBox.classList.remove("hidden");
    warnBox.innerHTML = warns.map((w) => `<div>⚠ ${w}</div>`).join("");
  } else {
    warnBox.classList.add("hidden");
    warnBox.innerHTML = "";
  }

  container.innerHTML = "";
  const filters = state.options.filters?.length
    ? state.options.filters.map((f) => f.name)
    : ["Astro Filter", "Duo-Band Filter", "VIS Filter"];
  const shutters = state.options.shutters || ["10", "15", "30", "45", "60", "90", "120"];
  const gains = state.options.gains || ["0", "20", "40", "60", "80", "100", "120"];

  state.tasks.forEach((tk, idx) => {
    const row = document.createElement("div");
    row.className = "task-row";

    const verdictCls = tk.push_blocked ? "verdict-bad" : (tk.verdict === "great" ? "verdict-great" : tk.verdict === "fair" ? "verdict-fair" : "verdict-bad");
    const altTxt = tk.push_blocked ? "Fix time" : (tk.max_alt_deg != null ? `Peak ${tk.max_alt_deg}°` : "No coords");
    const cloudTxt = (!tk.push_blocked && tk.avg_cloud_pct != null) ? ` · ${Math.round(tk.avg_cloud_pct)}% clouds` : "";
    const startVal = /^\d{2}:\d{2}$/.test(tk.start_time || "") ? tk.start_time : "";
    const endVal = /^\d{2}:\d{2}$/.test(tk.end_time || "") ? tk.end_time : "";

    row.innerHTML = `
      <div class="task-row-top">
        <div class="task-title-group">
          <span class="task-index">${idx + 1}</span>
          <input class="task-name-input" data-field="name" data-idx="${idx}" value="${tk.name.replace(/"/g, "&quot;")}" />
          <span class="task-coords">${tk.ra_hms ? `RA ${tk.ra_hms} · Dec ${tk.dec_dms}` : "Pick target →"}</span>
          <span class="verdict-pill ${verdictCls}">${altTxt}${cloudTxt}</span>
        </div>
        <div style="display:flex;gap:6px;">
          <button type="button" class="btn btn-ghost btn-sm" data-action="pick" data-idx="${idx}">Catalog</button>
          <button type="button" class="btn btn-danger btn-sm" data-action="remove" data-idx="${idx}">Remove</button>
        </div>
      </div>

      <div class="task-fields">
        <div>
          <span class="mini-label">Start</span>
          <input type="time" class="input mono" data-field="start_time" data-idx="${idx}" value="${startVal}" />
        </div>
        <div>
          <span class="mini-label">End</span>
          <input type="time" class="input mono" data-field="end_time" data-idx="${idx}" value="${endVal}" />
        </div>
        <div>
          <span class="mini-label">Filter</span>
          <select class="select" data-field="filter" data-idx="${idx}">
            ${filters.map((f) => `<option value="${f}" ${tk.filter === f ? "selected" : ""}>${f.replace(" Filter", "")}</option>`).join("")}
          </select>
        </div>
        <div>
          <span class="mini-label">Shutter (s)</span>
          <select class="select mono" data-field="shutter" data-idx="${idx}">
            ${shutters.map((s) => `<option value="${s}" ${String(tk.shutter) === String(s) ? "selected" : ""}>${s}s</option>`).join("")}
          </select>
        </div>
        <div>
          <span class="mini-label">Gain</span>
          <select class="select mono" data-field="gain" data-idx="${idx}">
            ${gains.map((g) => `<option value="${g}" ${String(tk.gain) === String(g) ? "selected" : ""}>${g}</option>`).join("")}
          </select>
        </div>
        <div>
          <span class="mini-label">Frames</span>
          <input type="number" min="0" max="9999" class="input mono" data-field="frames" data-idx="${idx}" value="${tk.frames || 0}" />
        </div>
      </div>

      <div class="mosaic-inline">
        <label style="display:inline-flex;align-items:center;gap:5px;cursor:pointer;">
          <input type="checkbox" data-field="mosaic" data-idx="${idx}" ${tk.mosaic ? "checked" : ""} />
          Mosaic framing
        </label>
        ${tk.mosaic ? `
          <span>H%:</span><input type="number" min="100" max="180" step="10" class="input mono" data-field="horizontal_scale" data-idx="${idx}" value="${tk.horizontal_scale || 130}" />
          <span>V%:</span><input type="number" min="100" max="180" step="10" class="input mono" data-field="vertical_scale" data-idx="${idx}" value="${tk.vertical_scale || 130}" />
        ` : ""}
        <span style="margin-left:auto;font-family:var(--font-mono);">${tk.duration_min} min</span>
      </div>

      ${tk.reasoning ? `<div class="task-note"><span>${tk.reasoning}</span></div>` : ""}
      ${(tk.warnings || []).length ? `<div class="task-warn">⚠ ${tk.warnings.join(" ")}</div>` : ""}
    `;
    container.appendChild(row);
  });

  // Wire field edits
  container.querySelectorAll("[data-field]").forEach((el) => {
    el.addEventListener("change", async (e) => {
      const i = Number(e.target.dataset.idx);
      const field = e.target.dataset.field;
      const tk = state.tasks[i];
      if (!tk) return;

      if (field === "mosaic") {
        tk.mosaic = e.target.checked;
        if (tk.mosaic && tk.horizontal_scale === 100) {
          tk.horizontal_scale = 130;
          tk.vertical_scale = 130;
        }
        renderPlan();
        return;
      }
      if (field === "horizontal_scale" || field === "vertical_scale" || field === "frames") {
        tk[field] = Number(e.target.value) || 0;
        renderPlan();
        return;
      }
      tk[field] = e.target.value;

      if (field === "shutter") {
        tk.frames = estimateFramesLocal(tk.duration_min, tk.shutter);
        renderPlan();
        return;
      }

      if (field === "start_time" || field === "end_time" || field === "name") {
        try {
          const updated = await api("/api/evaluate-task", {
            method: "POST",
            body: JSON.stringify({
              name: tk.name,
              designation: field === "name" ? "" : tk.designation || "",
              ra_hours: field === "name" ? null : tk.ra_hours,
              dec_deg: field === "name" ? null : tk.dec_deg,
              date: tk.date,
              start_time: tk.start_time,
              end_time: tk.end_time,
              filter: tk.filter,
              shutter: tk.shutter,
              gain: tk.gain,
              frames: null,
              mosaic: tk.mosaic,
              horizontal_scale: tk.horizontal_scale,
              vertical_scale: tk.vertical_scale,
              mount_mode: state.mountMode,
            }),
          });
          state.tasks[i] = updated;
          renderPlan();
        } catch (err) {
          showToast(err.message);
        }
      }
    });
  });

  container.querySelectorAll("[data-action]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      const i = Number(e.currentTarget.dataset.idx);
      const act = e.currentTarget.dataset.action;
      if (act === "remove") {
        state.tasks.splice(i, 1);
        renderPlan();
      } else if (act === "pick") {
        openCatalogModal(i);
      }
    });
  });
}

/* ------------------------------------------------------------------
   Confirmation Modal & Native DWARF 3 Sync
------------------------------------------------------------------ */

function openConfirmModal() {
  const warns = computeGapWarnings();
  const blockedTask = state.tasks.find((t) => t.push_blocked);
  if (blockedTask) {
    showToast(`"${blockedTask.name}" has a time problem — edit that row before syncing.`);
    return;
  }
  if (warns.some((w) => w.startsWith("Overlap:") || w.includes("no RA/Dec"))) {
    showToast("Fix overlapping times or missing coordinates before syncing.");
    return;
  }

  const schedName = $("input-schedule-name").value.trim() || "Tonight's Plan";
  const sorted = [...state.tasks].sort((a, b) => a.start_epoch - b.start_epoch);
  const modeLabel = state.mountMode === "eq" ? "EQ Mode" : "Normal (Alt-Az) Mode";
  const targetDev = state.device?.simulator
    ? "DWARF 3 Simulator"
    : state.device?.connected
      ? `${state.device.deviceName || "DWARF 3"} (${state.device.ip})`
      : `DWARF 3 at ${state.settings?.dwarf_ip} (offline → will save to Pending Queue)`;

  $("confirm-body").innerHTML = `
    <p style="margin-top:0;">Ready to sync <strong>${schedName}</strong> (${modeLabel}) to <strong>${targetDev}</strong>?</p>
    <table class="confirm-table">
      <thead>
        <tr><th>Time</th><th>Target</th><th>Filter</th><th>Exp / Gain</th><th>Frames</th></tr>
      </thead>
      <tbody>
        ${sorted.map((t) => `
          <tr>
            <td class="mono">${t.start_time}–${t.end_time}</td>
            <td>${t.name}${t.mosaic ? ` (${t.horizontal_scale}%×${t.vertical_scale}%)` : ""}</td>
            <td>${t.filter.replace(" Filter", "")}</td>
            <td class="mono">${t.shutter}s · G${t.gain}</td>
            <td class="mono">${t.frames}</td>
          </tr>
        `).join("")}
      </tbody>
    </table>
    <p class="section-hint">Once synced, this schedule lives on your DWARF 3 and appears in the official DWARFLAB app's Schedule Shooting view.</p>
  `;
  $("confirm-modal").classList.remove("hidden");
}

async function executeSync({ forceQueue = false, replace = false } = {}) {
  const btn = $("btn-confirm-sync");
  btn.disabled = true;
  btn.textContent = forceQueue ? "Saving…" : "Syncing…";
  try {
    const payload = {
      schedule_name: $("input-schedule-name").value.trim() || "Tonight's Plan",
      tasks: state.tasks.map((t) => ({
        name: t.name,
        designation: t.designation || "",
        ra_hours: t.ra_hours,
        dec_deg: t.dec_deg,
        start_epoch: t.start_epoch,
        end_epoch: t.end_epoch,
        filter: t.filter,
        shutter: String(t.shutter),
        gain: String(t.gain),
        frames: Number(t.frames) || 0,
        mosaic: Boolean(t.mosaic),
        horizontal_scale: Number(t.horizontal_scale) || 100,
        vertical_scale: Number(t.vertical_scale) || 100,
        push_blocked: Boolean(t.push_blocked),
      })),
      replace,
      queue_if_offline: true,
      force_queue: forceQueue,
    };

    const res = await api("/api/sync", { method: "POST", body: JSON.stringify(payload) });
    $("confirm-modal").classList.add("hidden");

    if (res.ok && res.queued) {
      showToast(res.message || "Saved to Pending Sync Queue!", 5000);
      await refreshQueue();
      switchTab("device");
      return;
    }

    if (res.ok) {
      showToast(res.message || "Synced to DWARF 3!", 5000);
      if (res.clock_warning) showToast(res.clock_warning, 6500);
      await refreshDeviceSchedules();
      switchTab("device");
      return;
    }

    if (res.code === -16302 && res.can_replace) {
      if (confirm("Time conflict with an existing schedule on DWARF 3. Replace the conflicting schedule?")) {
        await executeSync({ forceQueue: false, replace: true });
      }
      return;
    }

    showToast(res.error || "Sync failed.", 5000);
  } catch (err) {
    showToast(err.message, 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = "Push to DWARF 3";
  }
}

/* ------------------------------------------------------------------
   Device Schedules & Offline Queue Tab
------------------------------------------------------------------ */

async function refreshQueue() {
  const data = await api("/api/queue");
  state.queue = data.queue || [];
  renderQueue();
}

function renderQueue() {
  const badge = $("badge-queue");
  const list = $("queue-list");
  if (state.queue.length) {
    badge.textContent = String(state.queue.length);
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }

  if (!state.queue.length) {
    list.innerHTML = `<p class="empty-state">No schedules waiting in the queue.</p>`;
    return;
  }

  list.innerHTML = "";
  state.queue.forEach((item) => {
    const el = document.createElement("div");
    el.className = "device-item";
    el.innerHTML = `
      <div class="device-item-head">
        <div>
          <strong>${item.schedule_name}</strong>
          <div class="task-coords">${fmtEpochShort(item.start_epoch)} – ${fmtEpochTime(item.end_epoch)}</div>
        </div>
        <div style="display:flex;gap:6px;">
          <button class="btn btn-primary btn-sm" data-q-sync="${item.queue_id}">Sync Now</button>
          <button class="btn btn-danger btn-sm" data-q-del="${item.queue_id}">Discard</button>
        </div>
      </div>
      <p class="report-reason">${item.reason}${item.last_error ? ` · Last error: ${item.last_error}` : ""}</p>
      <ul class="device-item-tasks">
        ${(item.tasks || []).map((t) => `<li>${fmtEpochTime(t.start_epoch)}–${fmtEpochTime(t.end_epoch)} · <strong>${t.name}</strong> · ${t.filter} · ${t.shutter}s · G${t.gain} · ${t.frames}f</li>`).join("")}
      </ul>
    `;
    list.appendChild(el);
  });

  list.querySelectorAll("[data-q-sync]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      try {
        const res = await api(`/api/queue/${b.dataset.qSync}/retry`, { method: "POST" });
        if (res.ok) {
          showToast("Queued schedule synced to DWARF 3!");
          await refreshQueue();
          await refreshDeviceSchedules();
        } else {
          showToast(res.error || "Could not sync yet.");
          await refreshQueue();
        }
      } catch (err) {
        showToast(err.message);
      } finally {
        b.disabled = false;
      }
    };
  });

  list.querySelectorAll("[data-q-del]").forEach((b) => {
    b.onclick = async () => {
      await api(`/api/queue/${b.dataset.qDel}`, { method: "DELETE" });
      await refreshQueue();
      showToast("Removed from queue.");
    };
  });
}

async function refreshDeviceSchedules() {
  const list = $("device-schedules-list");
  list.innerHTML = `<p class="empty-state">Reading schedules from DWARF 3…</p>`;
  try {
    const res = await api("/api/device/schedules");
    if (!res.ok) {
      list.innerHTML = `<p class="empty-state">Could not connect to DWARF 3: ${res.error || "Offline"}. Check IP or enable Simulator Mode in Device &amp; Setup.</p>`;
      return;
    }
    const schedules = res.schedules || [];
    if (!schedules.length) {
      list.innerHTML = `<p class="empty-state">No shooting schedules stored on your DWARF 3 right now.</p>`;
      return;
    }
    list.innerHTML = "";
    schedules.forEach((s) => {
      const el = document.createElement("div");
      el.className = "device-item";
      const tasksHtml = (s.shooting_tasks || []).map((tk) => {
        const p = typeof tk.params === "string" ? JSON.parse(tk.params || "{}") : (tk.params || {});
        return `<li>${fmtEpochTime(p.startTime)}–${fmtEpochTime(p.endTime)} · <strong>${p.name || "Target"}</strong> · ${p.filterModeName || ""} · ${p.shutterName || ""}s · G${p.gainName || ""} · ${p.count || 0}f</li>`;
      }).join("");

      el.innerHTML = `
        <div class="device-item-head">
          <div>
            <strong>${s.schedule_name || "Schedule"}</strong>
            <span class="verdict-pill verdict-great" style="margin-left:6px;">${s.state_label || "Planned"}</span>
            <div class="task-coords">${fmtEpochShort(s.start_time)} – ${fmtEpochTime(s.end_time)}</div>
          </div>
          <button class="btn btn-ghost btn-sm" data-dev-cancel="${s.schedule_id}">Cancel / Stop</button>
          <button class="btn btn-danger btn-sm" data-dev-del="${s.schedule_id}">Delete</button>
        </div>
        <ul class="device-item-tasks">${tasksHtml}</ul>
      `;
      list.appendChild(el);
    });

    list.querySelectorAll("[data-dev-cancel]").forEach((b) => {
      b.onclick = async () => {
        if (!confirm("Cancel this schedule on your DWARF 3? If it is shooting now, check the telescope afterwards.")) return;
        const r = await api(`/api/device/schedules/${encodeURIComponent(b.dataset.devCancel)}/cancel`, { method: "POST" });
        if (r.ok) {
          showToast("Cancel sent to DWARF 3.");
        } else {
          showToast(r.error || "Cancel failed.");
        }
        await refreshDeviceSchedules();
      };
    });

    list.querySelectorAll("[data-dev-del]").forEach((b) => {
      b.onclick = async () => {
        if (!confirm("Delete this schedule from your DWARF 3?")) return;
        const r = await api(`/api/device/schedules/${encodeURIComponent(b.dataset.devDel)}`, { method: "DELETE" });
        if (r.ok) {
          showToast("Deleted schedule from DWARF 3.");
          await refreshDeviceSchedules();
        } else {
          showToast(r.error || "Delete failed.");
        }
      };
    });
  } catch (err) {
    list.innerHTML = `<p class="empty-state">${err.message}</p>`;
  }
}

/* ------------------------------------------------------------------
   Catalog Picker Modal
------------------------------------------------------------------ */

async function openCatalogModal(editingIdx = null) {
  state.editingTaskIdx = editingIdx;
  $("catalog-modal").classList.remove("hidden");
  $("catalog-search-input").value = "";
  $("catalog-search-input").focus();
  await searchCatalog("");
}

async function searchCatalog(q) {
  const data = await api(`/api/catalog/search?q=${encodeURIComponent(q)}&limit=20`);
  const wrap = $("catalog-results");
  wrap.innerHTML = "";
  (data.results || []).forEach((dso) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "catalog-row";
    btn.innerHTML = `
      <strong>${dso.friendlyName}</strong>
      <small>${dso.type || "DSO"} · ${dso.constellation || ""} · RA ${dso.ra_hms} · Dec ${dso.dec_dms}</small>
    `;
    btn.onclick = () => pickCatalogTarget(dso);
    wrap.appendChild(btn);
  });
}

async function pickCatalogTarget(dso) {
  $("catalog-modal").classList.add("hidden");
  const idx = state.editingTaskIdx;
  let dateStr = $("input-night-date").value || state.night?.night_date;
  let sTime = $("input-win-start").value || "21:00";
  let eTime = "22:30";

  if (idx !== null && state.tasks[idx]) {
    dateStr = state.tasks[idx].date;
    sTime = state.tasks[idx].start_time;
    eTime = state.tasks[idx].end_time;
  } else if (state.tasks.length) {
    const last = state.tasks[state.tasks.length - 1];
    const ns = new Date((last.end_epoch + 5 * 60) * 1000);
    const ne = new Date((last.end_epoch + 95 * 60) * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    dateStr = `${ns.getFullYear()}-${pad(ns.getMonth() + 1)}-${pad(ns.getDate())}`;
    sTime = `${pad(ns.getHours())}:${pad(ns.getMinutes())}`;
    eTime = `${pad(ne.getHours())}:${pad(ne.getMinutes())}`;
  }

  const tk = await api("/api/evaluate-task", {
    method: "POST",
    body: JSON.stringify({
      name: dso.friendlyName,
      designation: dso.designation,
      ra_hours: dso.ra_hours,
      dec_deg: dso.dec_deg,
      date: dateStr,
      start_time: sTime,
      end_time: eTime,
      auto_recommend: true,
      mount_mode: state.mountMode,
    }),
  });

  if (idx !== null && state.tasks[idx]) {
    state.tasks[idx] = tk;
  } else {
    state.tasks.push(tk);
  }
  renderPlan();
}

/* ------------------------------------------------------------------
   Tabs & Event Wiring
------------------------------------------------------------------ */

function switchTab(tabName) {
  document.querySelectorAll(".tab").forEach((t) => {
    const active = t.dataset.tab === tabName;
    t.classList.toggle("active", active);
    t.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `panel-${tabName}`);
  });
  if (tabName === "device") {
    refreshQueue();
    refreshDeviceSchedules();
  }
}

document.addEventListener("DOMContentLoaded", () => {
  // Tabs
  document.querySelectorAll(".tab").forEach((t) => {
    t.addEventListener("click", () => switchTab(t.dataset.tab));
  });
  $("btn-device-pill").addEventListener("click", () => switchTab("settings"));

  // Night vision red mode
  $("btn-night-vision").addEventListener("click", async () => {
    const active = document.body.classList.toggle("night-vision");
    await api("/api/settings", { method: "POST", body: JSON.stringify({ night_vision: active }) });
  });

  // GPS
  $("btn-gps").addEventListener("click", detectBrowserGPS);
  $("btn-settings-gps").addEventListener("click", detectBrowserGPS);

  // Mount mode
  $("mode-altaz").addEventListener("click", () => setMountMode("alt_az"));
  $("mode-eq").addEventListener("click", () => setMountMode("eq"));
  $("btn-recalc-mode").addEventListener("click", reoptimizeTasksForMountMode);

  // Mark manual window edits
  $("input-win-start").addEventListener("change", (e) => (e.target.dataset.userEdited = "1"));
  $("input-win-end").addEventListener("change", (e) => (e.target.dataset.userEdited = "1"));

  // Planner actions
  $("btn-parse").addEventListener("click", runParse);
  $("btn-auto-plan").addEventListener("click", runAutoPlan);
  $("btn-clear-input").addEventListener("click", () => { $("input-text").value = ""; });
  $("btn-add-target").addEventListener("click", () => openCatalogModal(null));

  // Sample chips
  $("sample-rosetta").addEventListener("click", () => {
    $("input-text").value = "I need to shoot Rosetta today";
    runParse();
  });
  $("sample-table").addEventListener("click", () => {
    $("input-text").value = [
      "Time\tTarget\tFilter\tShutter\tGain\tFrames",
      "7:35–8:55 pm\tAndromeda (M31)\tAstro\t15 s\t60\t280",
      "9:00–11:10 pm\tChristmas Tree (NGC 2264)\tDuo-Band\t15 s\t80\t455",
      "11:15 pm–12:45 am\tPleiades (M45)\tAstro\t15 s\t60\t315",
      "1:10–3:25 am\tChristmas Tree again\tDuo-Band\t15 s\t80\t475",
    ].join("\n");
    runParse();
  });
  $("sample-multi").addEventListener("click", () => {
    $("input-text").value = "Shoot Orion Nebula and Andromeda tonight";
    runParse();
  });

  // Confirm & Sync modal
  $("btn-open-confirm").addEventListener("click", openConfirmModal);
  $("btn-queue-offline").addEventListener("click", () => executeSync({ forceQueue: true }));
  $("btn-close-confirm").addEventListener("click", () => $("confirm-modal").classList.add("hidden"));
  $("btn-cancel-confirm").addEventListener("click", () => $("confirm-modal").classList.add("hidden"));
  $("btn-confirm-sync").addEventListener("click", () => executeSync({ forceQueue: false }));

  // Catalog modal
  $("btn-close-catalog").addEventListener("click", () => $("catalog-modal").classList.add("hidden"));
  let catTimer;
  $("catalog-search-input").addEventListener("input", (e) => {
    clearTimeout(catTimer);
    catTimer = setTimeout(() => searchCatalog(e.target.value), 180);
  });

  // Device tab buttons
  $("btn-refresh-queue").addEventListener("click", refreshQueue);
  $("btn-refresh-device").addEventListener("click", refreshDeviceSchedules);

  // Settings tab
  document.querySelectorAll("[data-ip]").forEach((c) => {
    c.addEventListener("click", () => { $("set-ip").value = c.dataset.ip; });
  });

  $("btn-test-conn").addEventListener("click", async () => {
    $("conn-test-msg").textContent = "Testing connection…";
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        dwarf_ip: $("set-ip").value.trim(),
        ws_port: Number($("set-ws-port").value) || 9900,
        http_port: Number($("set-http-port").value) || 8082,
        simulator_mode: $("set-simulator").checked,
      }),
    });
    const st = await api("/api/device/status");
    state.device = st;
    renderDevicePill();
    $("conn-test-msg").textContent = st.connected
      ? `Connected to ${st.deviceName} (${st.ip})${st.simulator ? " [Simulator]" : ""}`
      : st.error || "Could not reach DWARF 3.";
  });

  $("set-simulator").addEventListener("change", async () => {
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ simulator_mode: $("set-simulator").checked }),
    });
    await bootstrap(false);
    showToast($("set-simulator").checked ? "Simulator Mode enabled." : "Simulator Mode disabled.");
  });

  $("btn-city-search").addEventListener("click", async () => {
    const q = $("input-city-search").value.trim();
    if (q.length < 2) return;
    const data = await api(`/api/geocode?q=${encodeURIComponent(q)}`);
    const box = $("city-results");
    box.innerHTML = "";
    if (!(data.results || []).length) {
      box.classList.add("hidden");
      showToast("No matching city found.");
      return;
    }
    box.classList.remove("hidden");
    data.results.forEach((r) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "city-opt";
      b.textContent = `${r.name} (${r.latitude.toFixed(2)}, ${r.longitude.toFixed(2)} · ${r.timezone})`;
      b.onclick = () => {
        $("set-city").value = r.city || r.name;
        $("set-lat").value = r.latitude.toFixed(4);
        $("set-lon").value = r.longitude.toFixed(4);
        $("set-tz").value = r.timezone;
        box.classList.add("hidden");
      };
      box.appendChild(b);
    });
  });

  $("btn-save-settings").addEventListener("click", async () => {
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        dwarf_ip: $("set-ip").value.trim(),
        ws_port: Number($("set-ws-port").value) || 9900,
        http_port: Number($("set-http-port").value) || 8082,
        simulator_mode: $("set-simulator").checked,
        city_name: $("set-city").value.trim(),
        latitude: Number($("set-lat").value),
        longitude: Number($("set-lon").value),
        timezone: $("set-tz").value.trim(),
        min_alt_deg: Number($("set-min-alt").value) || 25,
      }),
    });
    $("settings-save-msg").textContent = "Saved!";
    await bootstrap(true);
    setTimeout(() => { $("settings-save-msg").textContent = ""; }, 2500);
  });

  bootstrap(false);
});
