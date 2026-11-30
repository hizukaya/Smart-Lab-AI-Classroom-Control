const state = {
  ws: null,
  students: new Map(),
  selected: new Set(),
  frameUrls: new Map(),
  broadcasting: false,
  focusedId: null,
  hostConns: [],
  incidents: [],
  aiConfig: null,
  trafficHistory: [],
  viewMode: "grid", // grid | seatmap
  filterMode: "all", // all | online | ai | locked | blocked
  soundEnabled: true,
  seatmap: { rows: 4, cols: 8, seats: {} },
  presets: {},
  focusedProcesses: [],
  assigningSeatId: null,
};

const PAGE_TITLES = {
  lab: "ควบคุมห้องคอมพิวเตอร์แบบเรียลไทม์ (v2.1)",
  ai: "ระบบ AI ฟรีตรวจจับคนทำผิดกฎ & รายงานหลักฐาน",
  internet: "ตรวจสอบการใช้อินเทอร์เน็ตทั้งหมด (LAN & Wi-Fi)",
  files: "ส่งไฟล์แจกนักเรียน & เก็บไฟล์งาน",
};

// Web Audio API Synthesizer Chime for AI Violation Alert
let audioCtx = null;
function playViolationChime() {
  if (!state.soundEnabled) return;
  try {
    if (!audioCtx) {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume();
    }
    const now = audioCtx.currentTime;
    // Tone 1
    const osc1 = audioCtx.createOscillator();
    const gain1 = audioCtx.createGain();
    osc1.type = "sine";
    osc1.frequency.setValueAtTime(587.33, now); // D5
    gain1.gain.setValueAtTime(0.18, now);
    gain1.gain.exponentialRampToValueAtTime(0.001, now + 0.35);
    osc1.connect(gain1);
    gain1.connect(audioCtx.destination);
    osc1.start(now);
    osc1.stop(now + 0.35);

    // Tone 2
    const osc2 = audioCtx.createOscillator();
    const gain2 = audioCtx.createGain();
    osc2.type = "sine";
    osc2.frequency.setValueAtTime(880.0, now + 0.12); // A5
    gain2.gain.setValueAtTime(0.22, now + 0.12);
    gain2.gain.exponentialRampToValueAtTime(0.001, now + 0.55);
    osc2.connect(gain2);
    gain2.connect(audioCtx.destination);
    osc2.start(now + 0.12);
    osc2.stop(now + 0.55);
  } catch (e) {
    // Audio context may require first user gesture
  }
}

function toggleSoundAlert() {
  state.soundEnabled = !state.soundEnabled;
  const btn = document.getElementById("soundToggleBtn");
  if (state.soundEnabled) {
    btn.className = "btn-sound-toggle";
    btn.textContent = "🔔 เสียงเตือน: เปิด";
    showToast("เปิดเสียงแจ้งเตือน AI แล้ว");
    playViolationChime();
  } else {
    btn.className = "btn-sound-toggle muted-sound";
    btn.textContent = "🔕 เสียงเตือน: ปิด";
    showToast("ปิดเสียงแจ้งเตือน AI ชั่วคราว");
  }
}

function fmtRate(bps) {
  if (!bps || bps < 1024) return `${Math.round(bps || 0)} B/s`;
  if (bps < 1024 * 1024) return `${(bps / 1024).toFixed(1)} KB/s`;
  return `${(bps / (1024 * 1024)).toFixed(2)} MB/s`;
}

function fmtBytes(b) {
  if (!b || b < 1024) return `${b || 0} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  if (b < 1024 * 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} MB`;
  return `${(b / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function showToast(msg, ok = true) {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${ok ? "ok" : "err"}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4800);
}

// Sidebar navigation
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const tab = btn.dataset.tab;
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${tab}`).classList.add("active");
    document.getElementById("pageTitle").textContent = PAGE_TITLES[tab] || "Smart Lab AI";
    if (tab === "internet") refreshHostNetwork();
    if (tab === "files") loadCollectedFiles();
    if (tab === "ai") loadAiStatus();
  });
});

document.getElementById("selectAllChk").addEventListener("change", (e) => {
  if (e.target.checked) {
    for (const [cid, s] of state.students.entries()) {
      if (s.online) state.selected.add(cid);
    }
  } else {
    state.selected.clear();
  }
  renderAll();
});

document.getElementById("searchStudent").addEventListener("input", renderAll);
document.getElementById("filterHostConn").addEventListener("input", renderHostConnections);

// View Switching: Grid vs Seat Map
function switchView(mode) {
  state.viewMode = mode;
  document.getElementById("btnViewGrid").classList.toggle("active", mode === "grid");
  document.getElementById("btnViewGrid").className = mode === "grid" ? "btn btn-sky btn-xs active" : "btn btn-slate btn-xs";
  document.getElementById("btnViewSeat").classList.toggle("active", mode === "seatmap");
  document.getElementById("btnViewSeat").className = mode === "seatmap" ? "btn btn-sky btn-xs active" : "btn btn-slate btn-xs";

  document.getElementById("btnConfigSeat").classList.toggle("hidden", mode !== "seatmap");
  document.getElementById("studentGrid").classList.toggle("hidden", mode !== "grid");
  document.getElementById("seatMapContainer").classList.toggle("hidden", mode !== "seatmap");
  renderAll();
}

function setQuickFilter(mode) {
  state.filterMode = mode;
  document.querySelectorAll(".filter-pill").forEach((pill) => {
    pill.classList.toggle("active", pill.dataset.filter === mode);
  });
  renderAll();
}

function getTargetIds() {
  if (state.selected.size > 0) return Array.from(state.selected);
  return "all";
}

function sendWs(payload) {
  if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
    showToast("ยังไม่ได้เชื่อมต่อ WebSocket กับเซิร์ฟเวอร์", false);
    return;
  }
  state.ws.send(JSON.stringify(payload));
}

async function initOverview() {
  try {
    const res = await fetch("/api/overview");
    const data = await res.json();
    document.getElementById("serverInfoText").innerHTML =
      `IP: <strong>${esc(data.teacher_ip)}:${data.http_port}</strong><br>UDP Discovery: ${data.discovery_port} • Key: ${esc(data.lab_key)}`;
    for (const s of data.students || []) {
      state.students.set(s.client_id, s);
    }
    state.broadcasting = Boolean(data.broadcasting);
    if (data.seatmap) state.seatmap = data.seatmap;
    if (data.presets) state.presets = data.presets;
    renderAll();
  } catch (e) {
    console.error(e);
  }
}

function connectWs() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws/dashboard`);
  ws.binaryType = "arraybuffer";
  state.ws = ws;

  ws.onopen = () => {
    const badge = document.getElementById("wsBadge");
    badge.className = "badge badge-ok";
    badge.textContent = "เชื่อมต่อแล้ว (Real-time)";
  };

  ws.onclose = () => {
    const badge = document.getElementById("wsBadge");
    badge.className = "badge badge-danger";
    badge.textContent = "ขาดการเชื่อมต่อ — กำลังต่อใหม่...";
    setTimeout(connectWs, 2000);
  };

  ws.onmessage = (ev) => {
    if (typeof ev.data === "string") {
      handleWsJson(JSON.parse(ev.data));
    } else {
      handleWsBinary(ev.data);
    }
  };
}

function handleWsJson(msg) {
  if (msg.type === "state_snapshot") {
    for (const s of msg.students || []) {
      state.students.set(s.client_id, s);
    }
    state.broadcasting = Boolean(msg.broadcasting);
    if (msg.seatmap) state.seatmap = msg.seatmap;
    pushTrafficSample();
    renderAll();
  } else if (msg.type === "student_joined") {
    state.students.set(msg.student.client_id, msg.student);
    showToast(`เครื่อง ${msg.student.name} เชื่อมต่อเข้ามาแล้ว`);
    renderAll();
  } else if (msg.type === "student_left") {
    const s = state.students.get(msg.client_id);
    if (s) {
      s.online = false;
      s.broadcasting = false;
    }
    renderAll();
  } else if (msg.type === "cmd_result") {
    showToast(`[${msg.student_name}] ${msg.message}`, msg.ok);
  } else if (msg.type === "net_detail") {
    if (state.focusedId === msg.client_id) renderDetailNetwork(msg);
  } else if (msg.type === "process_list") {
    if (state.focusedId === msg.client_id) {
      state.focusedProcesses = msg.processes || [];
      renderProcessTable();
    }
  } else if (msg.type === "snapshot_taken") {
    showToast(`📸 ถ่ายภาพหน้าจอ ${msg.student_name} สำเร็จ!`);
    const s = state.students.get(msg.client_id);
    if (s) s.has_snapshot = true;
    if (state.focusedId === msg.client_id) {
      const modalImg = document.getElementById("detailScreenImg");
      if (modalImg) modalImg.src = msg.url;
    }
  } else if (msg.type === "file_collected") {
    showToast(`เก็บไฟล์จาก ${msg.student_name}: ${msg.path}`, true);
    loadCollectedFiles();
  } else if (msg.type === "ai_violation") {
    state.incidents.unshift(msg.incident);
    if (state.incidents.length > 300) state.incidents.pop();
    showToast(`🚨 AI พบผิดกฎ [${msg.incident.student_name}]: ${msg.incident.reason}`, false);
    playViolationChime();
    renderIncidents();
    renderAll();
  } else if (msg.type === "ai_config_updated") {
    applyAiConfigToUi(msg.config);
  } else if (msg.type === "seatmap_updated") {
    state.seatmap = msg.seatmap;
    renderSeatMap();
  }
}

function handleWsBinary(buf) {
  const view = new DataView(buf);
  if (buf.byteLength < 3) return;
  const ftype = view.getUint8(0);
  const idLen = view.getUint16(1, false);
  const cid = new TextDecoder().decode(new Uint8Array(buf, 3, idLen));
  const jpgBytes = new Uint8Array(buf, 3 + idLen);
  const blob = new Blob([jpgBytes], { type: "image/jpeg" });
  const newUrl = URL.createObjectURL(blob);

  const oldUrl = state.frameUrls.get(cid);
  if (oldUrl) URL.revokeObjectURL(oldUrl);
  state.frameUrls.set(cid, newUrl);

  const thumb = document.getElementById(`screen-${cid}`);
  if (thumb) {
    thumb.src = newUrl;
    thumb.style.display = "block";
    const ph = document.getElementById(`ph-${cid}`);
    if (ph) ph.style.display = "none";
  }

  // Update in Seat Map if present
  const seatThumb = document.getElementById(`seat-screen-${cid}`);
  if (seatThumb) {
    seatThumb.src = newUrl;
    seatThumb.style.display = "block";
  }

  if (state.focusedId === cid) {
    const modalImg = document.getElementById("detailScreenImg");
    if (modalImg) modalImg.src = newUrl;
  }
}

function pushTrafficSample() {
  let d = 0;
  let u = 0;
  for (const s of state.students.values()) {
    if (s.online) {
      d += s.down_bps || 0;
      u += s.up_bps || 0;
    }
  }
  state.trafficHistory.push({ d, u });
  if (state.trafficHistory.length > 36) state.trafficHistory.shift();
  renderSparkline(d, u);
}

function renderSparkline(curDown, curUp) {
  document.getElementById("chartLiveText").textContent = `⬇ ${fmtRate(curDown)} • ⬆ ${fmtRate(curUp)}`;
  const hist = state.trafficHistory;
  if (hist.length < 2) return;
  const maxVal = Math.max(1024, ...hist.map((x) => Math.max(x.d, x.u)));
  const w = 220;
  const h = 34;
  const ptsD = hist.map((pt, i) => `${((i / (hist.length - 1)) * w).toFixed(1)},${(h - (pt.d / maxVal) * (h - 4)).toFixed(1)}`).join(" ");
  const ptsU = hist.map((pt, i) => `${((i / (hist.length - 1)) * w).toFixed(1)},${(h - (pt.u / maxVal) * (h - 4)).toFixed(1)}`).join(" ");
  document.getElementById("sparkDown").setAttribute("points", ptsD);
  document.getElementById("sparkUp").setAttribute("points", ptsU);
}

function renderAll() {
  const query = document.getElementById("searchStudent").value.trim().toLowerCase();
  const list = Array.from(state.students.values()).sort((a, b) => {
    const aRisk = a.ai_status?.risk_score || 0;
    const bRisk = b.ai_status?.risk_score || 0;
    if (a.online !== b.online) return a.online ? -1 : 1;
    if (bRisk !== aRisk) return bRisk - aRisk;
    return a.name.localeCompare(b.name);
  });

  let onlineCount = 0;
  let totalDown = 0;
  let totalUp = 0;
  let lockedCount = 0;
  let blockedCount = 0;
  let aiDangerCount = 0;

  for (const s of list) {
    if (s.online) {
      onlineCount++;
      totalDown += s.down_bps || 0;
      totalUp += s.up_bps || 0;
      if (s.locked) lockedCount++;
      if (s.internet_blocked) blockedCount++;
      if (s.ai_status?.level === "danger") aiDangerCount++;
    }
  }

  document.getElementById("kpiOnline").textContent = `${onlineCount} / ${list.length}`;
  document.getElementById("kpiDown").textContent = fmtRate(totalDown);
  document.getElementById("kpiUp").textContent = fmtRate(totalUp);
  document.getElementById("kpiRestricted").textContent = `${aiDangerCount} / ${lockedCount} / ${blockedCount}`;
  document.getElementById("selectedCount").textContent = String(state.selected.size);

  // Update quick filter counters
  document.getElementById("countFilterAll").textContent = String(list.length);
  document.getElementById("countFilterOnline").textContent = String(onlineCount);
  document.getElementById("countFilterAi").textContent = String(aiDangerCount);
  document.getElementById("countFilterLocked").textContent = String(lockedCount);
  document.getElementById("countFilterBlocked").textContent = String(blockedCount);

  const openInc = state.incidents.filter((x) => x.status === "open").length;
  const pill = document.getElementById("aiAlertPill");
  pill.textContent = String(openInc);
  pill.classList.toggle("hidden", openInc === 0);

  const bcBtn = document.getElementById("btnBroadcast");
  bcBtn.textContent = state.broadcasting ? "⏹️ หยุดแชร์หน้าจอครู" : "📺 แชร์หน้าจอครู";
  bcBtn.className = state.broadcasting ? "btn btn-red" : "btn btn-cyan";

  // Filter list by query & quick filter mode
  const filtered = list.filter((s) => {
    if (query) {
      const matchQuery =
        s.name.toLowerCase().includes(query) ||
        (s.ip || "").toLowerCase().includes(query) ||
        (s.username || "").toLowerCase().includes(query);
      if (!matchQuery) return false;
    }
    if (state.filterMode === "online") return s.online;
    if (state.filterMode === "ai") return s.online && s.ai_status?.level === "danger";
    if (state.filterMode === "locked") return s.locked;
    if (state.filterMode === "blocked") return s.internet_blocked;
    return true;
  });

  const grid = document.getElementById("studentGrid");
  if (filtered.length === 0) {
    grid.innerHTML = `<div class="empty-state"><h3>ไม่พบเครื่องนักเรียนที่ตรงเงื่อนไข</h3><p>รัน Student Agent บนเครื่องนักเรียนเพื่อเริ่มควบคุมห้องคอมพิวเตอร์</p></div>`;
  } else {
    grid.innerHTML = filtered.map((s) => {
      const checked = state.selected.has(s.client_id) ? "checked" : "";
      const frameUrl = state.frameUrls.get(s.client_id) || "";
      const wifiLabel = s.wifi && s.wifi.ssid ? `Wi-Fi (${s.wifi.ssid})` : (s.connection_kind || "LAN");
      const ai = s.ai_status || { risk_score: 0, level: "ok", label: "ปกติ", reasons: [] };
      const aiClass = s.online && ai.level === "danger" ? "ai-danger" : (s.online && ai.level === "warn" ? "ai-warn" : "");

      const badges = [
        s.online ? `<span class="badge badge-ok">ออนไลน์</span>` : `<span class="badge badge-danger">ออฟไลน์</span>`,
      ];
      if (s.seat) badges.push(`<span class="card-seat-badge">โต๊ะ ${esc(s.seat)}</span>`);
      if (s.online && ai.level === "danger") badges.push(`<span class="badge badge-danger">🤖 ${esc(ai.label)}</span>`);
      else if (s.online && ai.level === "warn") badges.push(`<span class="badge badge-warn">🤖 ${esc(ai.label)}</span>`);
      if (s.locked) badges.push(`<span class="badge badge-warn">ล็อกจอ</span>`);
      if (s.internet_blocked) badges.push(`<span class="badge badge-danger">ตัดเน็ต</span>`);
      if (s.broadcasting) badges.push(`<span class="badge badge-info">รับชมครู</span>`);

      const ribbon = s.online && ai.reasons && ai.reasons.length && ai.level !== "ok"
        ? `<div class="card-ai-ribbon" title="${esc(ai.reasons.join(" | "))}">🚨 ${esc(ai.reasons[0])}</div>`
        : "";

      const cpu = Math.min(100, Math.round(s.cpu_percent || 0));
      const ram = Math.min(100, Math.round(s.ram?.percent || 0));

      return `
        <div class="student-card ${s.online ? "" : "offline"} ${checked ? "selected" : ""} ${aiClass}">
          <div class="card-head">
            <div class="card-title-row">
              <input type="checkbox" ${checked} ${s.online ? "" : "disabled"} onchange="toggleSelect('${esc(s.client_id)}', this.checked)" />
              <span class="card-title" title="${esc(s.name)}">${esc(s.name)}</span>
            </div>
            <span class="muted" style="font-size:11px">${esc(s.ip || "-")}</span>
          </div>
          <div class="screen-box" onclick="openDetailModal('${esc(s.client_id)}')">
            <img id="screen-${esc(s.client_id)}" src="${frameUrl}" style="display:${frameUrl && s.online ? "block" : "none"}" alt="screen" />
            <div id="ph-${esc(s.client_id)}" class="screen-placeholder" style="display:${frameUrl && s.online ? "none" : "block"}">
              ${s.online ? "กำลังรับภาพหน้าจอ..." : "เครื่องออฟไลน์ (Wake-on-LAN ได้)"}
            </div>
            <div class="card-badges">${badges.join("")}</div>
            ${ribbon}
          </div>
          <div class="card-meta">
            <div class="meta-row">
              <span>${esc(wifiLabel)} ${s.is_admin ? "🛡️" : ""}</span>
              <span>⬇ ${fmtRate(s.down_bps)} | ⬆ ${fmtRate(s.up_bps)}</span>
            </div>
            <div class="mini-bars">
              <div class="mini-bar-wrap">
                <span>CPU ${cpu}%</span>
                <div class="bar-track"><div class="bar-fill-cpu" style="width:${cpu}%"></div></div>
              </div>
              <div class="mini-bar-wrap">
                <span>RAM ${ram}%</span>
                <div class="bar-track"><div class="bar-fill-ram" style="width:${ram}%"></div></div>
              </div>
            </div>
            <div class="meta-window" title="${esc(s.active_window || "-")}">
              🪟 ${esc(s.active_window || "-")}
            </div>
            <div class="card-foot-actions">
              <button class="btn btn-slate btn-xs" onclick="takeSnapshotDirect('${esc(s.client_id)}')">📸 ถ่ายภาพ</button>
              <button class="btn btn-slate btn-xs" onclick="openProcessManagerForDirect('${esc(s.client_id)}')">⚙️ ดูโปรแกรม</button>
              <button class="btn btn-sky btn-xs" onclick="openDetailModal('${esc(s.client_id)}')">🔍 คุมสด</button>
            </div>
          </div>
        </div>
      `;
    }).join("");
  }

  // Render Seat Map
  if (state.viewMode === "seatmap") {
    renderSeatMap();
  }

  // Lab Network table
  const netBody = document.getElementById("labNetTableBody");
  if (list.length === 0) {
    netBody.innerHTML = `<tr><td colspan="9" class="muted center">ยังไม่มีเครื่องนักเรียนเชื่อมต่อ</td></tr>`;
  } else {
    const byTraffic = [...list].sort((a, b) => (b.down_bps + b.up_bps) - (a.down_bps + a.up_bps));
    netBody.innerHTML = byTraffic.map((s) => {
      const ai = s.ai_status || { level: "ok", label: "ปกติ" };
      const aiBadge = ai.level === "danger"
        ? `<span class="badge badge-danger">${esc(ai.label)}</span>`
        : (ai.level === "warn" ? `<span class="badge badge-warn">${esc(ai.label)}</span>` : `<span class="badge badge-ok">ปกติ</span>`);
      return `
        <tr>
          <td><strong>${esc(s.name)}</strong> ${s.online ? "🟢" : "⚫"} ${s.seat ? `[โต๊ะ ${esc(s.seat)}]` : ""}</td>
          <td>${esc(s.ip)}<br><span class="muted" style="font-size:11px">${esc(s.mac)}</span></td>
          <td>${esc(s.wifi?.ssid ? `Wi-Fi: ${s.wifi.ssid}` : s.connection_kind)}</td>
          <td class="text-cyan">${fmtRate(s.down_bps)}</td>
          <td class="text-emerald">${fmtRate(s.up_bps)}</td>
          <td>${fmtBytes(s.session_in_bytes)} / ${fmtBytes(s.session_out_bytes)}</td>
          <td>${s.internet_blocked ? `<span class="badge badge-danger">ตัดเน็ต</span>` : aiBadge}</td>
          <td style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.active_window || "-")}</td>
          <td><button class="btn btn-sky btn-xs" onclick="openDetailModal('${esc(s.client_id)}')">🔍 ดู</button></td>
        </tr>
      `;
    }).join("");
  }
}

// Seat Map Classroom Layout Renderer
function renderSeatMap() {
  const container = document.getElementById("seatMapGrid");
  const rows = state.seatmap.rows || 4;
  const cols = state.seatmap.cols || 8;
  const seatsMap = state.seatmap.seats || {};

  container.style.gridTemplateColumns = `repeat(${cols}, minmax(115px, 1fr))`;

  const html = [];
  for (let r = 1; r <= rows; r++) {
    for (let c = 1; c <= cols; c++) {
      const seatId = `${String.fromCharCode(64 + r)}${c}`; // e.g. A1, A2, B1...
      const cid = seatsMap[seatId] || "";
      const student = cid ? state.students.get(cid) : null;

      if (student) {
        const frameUrl = state.frameUrls.get(cid) || "";
        const ai = student.ai_status || { level: "ok" };
        const statusClass = student.online ? (ai.level === "danger" ? "danger" : "online") : "offline";

        html.push(`
          <div class="seat-node occupied ${statusClass}" onclick="openDetailModal('${esc(cid)}')">
            <div class="seat-node-top">
              <span class="seat-node-id">${seatId}</span>
              <span class="badge ${student.online ? (ai.level === "danger" ? "badge-danger" : "badge-ok") : "badge-danger"}" style="font-size:9px">
                ${student.online ? (ai.level === "danger" ? "🚨 AI" : "🟢") : "⚫"}
              </span>
            </div>
            <img id="seat-screen-${esc(cid)}" class="seat-node-screen" src="${frameUrl}" style="display:${frameUrl && student.online ? "block" : "none"}" alt="screen" />
            <div class="seat-node-name" title="${esc(student.name)}">${esc(student.name)}</div>
            <div class="seat-node-meta">${esc(student.ip || "-")}</div>
          </div>
        `);
      } else {
        html.push(`
          <div class="seat-node empty" onclick="openAssignSeatModal('${seatId}')">
            <span class="seat-node-id">${seatId}</span>
            <span class="muted" style="font-size:11px">+ กำหนดเครื่อง</span>
          </div>
        `);
      }
    }
  }
  container.innerHTML = html.join("");
}

function openSeatConfigModal() {
  document.getElementById("inpSeatRows").value = state.seatmap.rows || 4;
  document.getElementById("inpSeatCols").value = state.seatmap.cols || 8;
  document.getElementById("seatConfigModal").classList.remove("hidden");
}
function closeSeatConfigModal() {
  document.getElementById("seatConfigModal").classList.add("hidden");
}

async function saveSeatmapDimensions() {
  const rows = parseInt(document.getElementById("inpSeatRows").value, 10);
  const cols = parseInt(document.getElementById("inpSeatCols").value, 10);
  state.seatmap.rows = Math.max(1, Math.min(10, rows));
  state.seatmap.cols = Math.max(1, Math.min(14, cols));

  await fetch("/api/seatmap", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state.seatmap),
  });
  closeSeatConfigModal();
  renderSeatMap();
  showToast("บันทึกขนาดผังห้องเรียบร้อยแล้ว");
}

function openAssignSeatModal(seatId) {
  state.assigningSeatId = seatId;
  document.getElementById("assignSeatTitle").textContent = `กำหนดเครื่องประจำโต๊ะ ${seatId}`;
  const sel = document.getElementById("selectSeatStudent");
  sel.innerHTML = Array.from(state.students.values()).map((s) => `
    <option value="${esc(s.client_id)}">${esc(s.name)} (${esc(s.ip || "-")})</option>
  `).join("");
  document.getElementById("assignSeatModal").classList.remove("hidden");
}
function closeAssignSeatModal() {
  document.getElementById("assignSeatModal").classList.add("hidden");
  state.assigningSeatId = null;
}

async function confirmAssignSeat() {
  if (!state.assigningSeatId) return;
  const sel = document.getElementById("selectSeatStudent");
  const cid = sel.value;
  if (!cid) return;

  state.seatmap.seats[state.assigningSeatId] = cid;
  const student = state.students.get(cid);
  if (student) student.seat = state.assigningSeatId;

  await fetch("/api/seatmap", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state.seatmap),
  });
  closeAssignSeatModal();
  renderAll();
  showToast(`กำหนดเครื่อง ${student?.name || cid} ประจำโต๊ะ ${state.assigningSeatId} แล้ว`);
}

async function unassignSeat() {
  if (!state.assigningSeatId) return;
  const cid = state.seatmap.seats[state.assigningSeatId];
  delete state.seatmap.seats[state.assigningSeatId];
  if (cid && state.students.has(cid)) {
    state.students.get(cid).seat = "";
  }
  await fetch("/api/seatmap", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state.seatmap),
  });
  closeAssignSeatModal();
  renderAll();
  showToast("นำเครื่องออกจากตำแหน่งโต๊ะนี้แล้ว");
}

function toggleSelect(cid, checked) {
  if (checked) state.selected.add(cid);
  else state.selected.delete(cid);
  renderAll();
}

// AI Guard API & Rendering
async function loadAiStatus() {
  try {
    const res = await fetch("/api/ai/status");
    const data = await res.json();
    state.incidents = data.incidents || [];
    applyAiConfigToUi(data.config || {});
    renderIncidents();
    renderAll();
  } catch (e) {
    console.error(e);
  }
}

function applyAiConfigToUi(cfg) {
  state.aiConfig = cfg;
  document.getElementById("aiEnabledChk").checked = cfg.enabled !== false;
  const mode = cfg.mode || "normal";
  const radio = document.querySelector(`input[name="aiMode"][value="${mode}"]`);
  if (radio) radio.checked = true;
  document.getElementById("aiSensitivity").value = cfg.sensitivity || "medium";
  document.getElementById("aiCustomKeywords").value = (cfg.custom_keywords || []).join(", ");
  document.getElementById("aiWhitelistDomains").value = (cfg.whitelist_domains || []).join(", ");
  document.getElementById("aiAutoEvidence").checked = cfg.auto_capture_evidence !== false;
  document.getElementById("aiAutoWarn").checked = Boolean(cfg.auto_warn);
  document.getElementById("aiAutoLock").checked = Boolean(cfg.auto_lock);
  document.getElementById("aiAutoBlockNet").checked = Boolean(cfg.auto_block_internet);
  document.getElementById("aiVisionProvider").value = cfg.vision_provider || "none";
  document.getElementById("aiOllamaModel").value = cfg.ollama_model || "llava";

  const modeLabels = { normal: "โหมดเรียนปกติ", exam: "โหมดสอบเข้มงวด", focus: "โหมดทำงาน/โค้ด" };
  document.getElementById("sidebarAiMode").textContent =
    cfg.enabled === false ? "ปิด AI ชั่วคราว" : `เปิดทำงาน (${modeLabels[mode] || mode})`;
}

function applyPreset(presetKey) {
  const p = state.presets[presetKey];
  if (!p) return;
  if (presetKey === "classroom_whitelist") {
    document.querySelector('input[name="aiMode"][value="exam"]').checked = true;
    document.getElementById("aiWhitelistDomains").value = p.domains.join(", ");
    showToast(`ใช้เทมเพลต ${p.name}: บังคับโหมดสอบ + อนุญาตเฉพาะ ${p.domains.slice(0, 3).join(", ")}`);
  } else {
    const cur = document.getElementById("aiCustomKeywords").value;
    const existing = cur.split(",").map((s) => s.trim()).filter(Boolean);
    const merged = Array.from(new Set([...existing, ...p.domains]));
    document.getElementById("aiCustomKeywords").value = merged.join(", ");
    showToast(`เพิ่มเทมเพลต ${p.name} ลงในคำต้องห้ามแล้ว`);
  }
}

async function saveAiConfig() {
  const mode = document.querySelector('input[name="aiMode"]:checked')?.value || "normal";
  const kwRaw = document.getElementById("aiCustomKeywords").value;
  const wlRaw = document.getElementById("aiWhitelistDomains").value;
  const payload = {
    enabled: document.getElementById("aiEnabledChk").checked,
    mode,
    sensitivity: document.getElementById("aiSensitivity").value,
    custom_keywords: kwRaw.split(",").map((s) => s.trim()).filter(Boolean),
    whitelist_domains: wlRaw.split(",").map((s) => s.trim()).filter(Boolean),
    auto_capture_evidence: document.getElementById("aiAutoEvidence").checked,
    auto_warn: document.getElementById("aiAutoWarn").checked,
    auto_lock: document.getElementById("aiAutoLock").checked,
    auto_block_internet: document.getElementById("aiAutoBlockNet").checked,
    vision_provider: document.getElementById("aiVisionProvider").value,
    ollama_model: document.getElementById("aiOllamaModel").value.trim() || "llava",
  };
  const gKey = document.getElementById("aiGeminiKey").value.trim();
  if (gKey) payload.gemini_api_key = gKey;

  try {
    const res = await fetch("/api/ai/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (data.ok) {
      applyAiConfigToUi(data.config);
      showToast("บันทึกการตั้งค่า AI Guard เรียบร้อยแล้ว");
    }
  } catch (e) {
    showToast("บันทึกการตั้งค่า AI ไม่สำเร็จ", false);
  }
}

async function setIncidentStatus(id, status) {
  await fetch(`/api/ai/incidents/${encodeURIComponent(id)}/status`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status }),
  });
  const inc = state.incidents.find((x) => x.id === id);
  if (inc) inc.status = status;
  renderIncidents();
  renderAll();
}

async function clearAiIncidents() {
  await fetch("/api/ai/incidents/clear", { method: "POST" });
  state.incidents = [];
  renderIncidents();
  renderAll();
}

function zoomEvidence(url, title) {
  document.getElementById("evidenceTitle").textContent = title;
  document.getElementById("evidenceZoomImg").src = url;
  const btn = document.getElementById("btnDownloadEvidence");
  btn.href = url;
  btn.download = `evidence_${title.replace(/[^a-zA-Z0-9]/g, "_")}.jpg`;
  document.getElementById("evidenceModal").classList.remove("hidden");
}

function renderIncidents() {
  const feed = document.getElementById("aiIncidentFeed");
  if (!state.incidents.length) {
    feed.innerHTML = `<div class="empty-state small"><p>ยังไม่พบพฤติกรรมผิดกฎในห้องเรียน</p></div>`;
    return;
  }
  feed.innerHTML = state.incidents.map((inc) => {
    const t = new Date(inc.timestamp * 1000).toLocaleTimeString("th-TH");
    const thumb = inc.evidence_url
      ? `<img class="incident-thumb" src="${esc(inc.evidence_url)}" onclick="zoomEvidence('${esc(inc.evidence_url)}','หลักฐาน: ${esc(inc.student_name)} (${t})')" alt="evidence" />`
      : `<div class="incident-thumb" style="display:grid;place-items:center;font-size:11px;color:#64748b">ไม่มีภาพ</div>`;
    return `
      <div class="incident-card ${inc.status === "open" ? "open" : "resolved"}">
        ${thumb}
        <div class="incident-meta">
          <div class="incident-top">
            <strong>${esc(inc.student_name)}</strong>
            <span class="badge badge-danger">เสี่ยง ${inc.risk_score}%</span>
            <span class="muted" style="font-size:11px">${t}</span>
          </div>
          <div style="font-size:12.5px">${esc(inc.reason)}</div>
          <div class="muted" style="font-size:11px">หน้าต่าง: ${esc(inc.active_window || "-")} ${inc.ai_note ? `• ${esc(inc.ai_note)}` : ""}</div>
          <div class="incident-actions">
            <button class="btn btn-sky btn-xs" onclick="sendWs({action:'show_message',targets:['${esc(inc.client_id)}'],title:'เตือนจากครู',message:'กรุณาหยุดพฤติกรรม: ${esc(inc.reason)}',duration:15})">📢 เตือน</button>
            <button class="btn btn-amber btn-xs" onclick="sendWs({action:'lock_screen',targets:['${esc(inc.client_id)}'],locked:true})">🔒 ล็อกจอ</button>
            <button class="btn btn-red btn-xs" onclick="sendWs({action:'block_internet',targets:['${esc(inc.client_id)}'],blocked:true})">🚫 ตัดเน็ต</button>
            <button class="btn btn-slate btn-xs" onclick="openDetailModal('${esc(inc.client_id)}')">🔍 ดูสด</button>
            ${inc.status === "open" ? `<button class="btn btn-emerald btn-xs" onclick="setIncidentStatus('${esc(inc.id)}','resolved')">✅ ปิดเคส</button>` : `<span class="badge badge-ok">จัดการแล้ว</span>`}
          </div>
        </div>
      </div>
    `;
  }).join("");
}

async function inspectFocusedWithAi() {
  if (!state.focusedId) return;
  const banner = document.getElementById("detailAiInspectResult");
  banner.classList.remove("hidden");
  banner.textContent = "🤖 กำลังส่งภาพหน้าจอให้ Vision AI วิเคราะห์...";
  try {
    const res = await fetch(`/api/ai/inspect/${encodeURIComponent(state.focusedId)}`, { method: "POST" });
    const data = await res.json();
    if (data.ok) {
      const r = data.result || {};
      banner.innerHTML = `<strong>🤖 ${esc(data.provider)}</strong>: ${r.violation ? "⚠️ พบความเสี่ยง" : "✅ ปกติ"} (${r.risk_score ?? "-"}%) — ${esc(r.summary || JSON.stringify(r))}`;
    } else {
      const s = state.students.get(state.focusedId);
      const localAi = s?.ai_status || {};
      banner.innerHTML = `<strong>🤖 On-Device AI</strong>: ${esc(localAi.label || "ปกติ")} ${localAi.reasons?.length ? `(${esc(localAi.reasons.join(", "))})` : ""} • <span class="muted">${esc(data.error)}</span>`;
    }
  } catch (e) {
    banner.textContent = "วิเคราะห์ด้วย Vision AI ไม่สำเร็จ";
  }
}

// Toolbar Commands
function cmdLock(locked) {
  const msg = locked ? "หน้าจอถูกล็อกโดยครูผู้สอน กรุณาฟังคำชี้แจง" : "";
  sendWs({ action: "lock_screen", targets: getTargetIds(), locked, message: msg });
}

function toggleBroadcast() {
  if (state.broadcasting) {
    sendWs({ action: "broadcast_stop" });
    state.broadcasting = false;
  } else {
    sendWs({ action: "broadcast_start", targets: getTargetIds() });
    state.broadcasting = true;
  }
  renderAll();
}

function cmdInternet(blocked) {
  sendWs({ action: "block_internet", targets: getTargetIds(), blocked });
}

function cmdWolAll() {
  sendWs({ action: "wake_on_lan", targets: state.selected.size ? Array.from(state.selected) : "all" });
}

function openSiteBlockModal() {
  openActionModal("🛡️ จัดการการเข้าเว็บไซต์ (Blacklist & Whitelist)", `
    <div class="form-stack">
      <div class="preset-section">
        <span class="muted" style="font-size:12px;font-weight:600">⚡ เลือกเทมเพลตด่วน:</span>
        <div class="preset-chips">
          <button type="button" class="preset-chip" onclick="fillBlockPreset('games')">🎮 เกมยอดฮิต</button>
          <button type="button" class="preset-chip" onclick="fillBlockPreset('social')">💬 โซเชียล/บันเทิง</button>
          <button type="button" class="preset-chip" onclick="fillBlockPreset('ai_exam')">🤖 AI ทำข้อสอบ</button>
          <button type="button" class="preset-chip" onclick="fillBlockPreset('gambling')">🔞 เว็บพนัน/18+</button>
        </div>
      </div>
      <label>
        <span>ใส่โดเมนที่ต้องการบล็อก (คั่นด้วยบรรทัดใหม่)</span>
        <textarea id="inpDomains" rows="6" placeholder="youtube.com&#10;tiktok.com&#10;facebook.com&#10;roblox.com"></textarea>
      </label>
      <div class="row-actions">
        <button class="btn btn-indigo" onclick="submitBlockSites('blacklist')">🚫 สั่งบล็อกเว็บไซต์ (Blacklist)</button>
        <button class="btn btn-slate" onclick="document.getElementById('inpDomains').value='';submitBlockSites('blacklist')">🔓 ปลดบล็อกทั้งหมด</button>
      </div>
    </div>
  `);
}

function fillBlockPreset(key) {
  const p = state.presets[key];
  if (!p) return;
  document.getElementById("inpDomains").value = p.domains.join("\n");
}

function submitBlockSites(mode = "blacklist") {
  const raw = document.getElementById("inpDomains").value;
  const domains = raw.split(/[\n,]+/).map((s) => s.trim()).filter(Boolean);
  sendWs({ action: "set_web_filter", targets: getTargetIds(), mode, domains });
  closeActionModal();
}

function openMessageModal() {
  openActionModal("📢 ส่งข้อความประกาศถึงนักเรียน", `
    <div class="form-stack">
      <label><span>หัวข้อ</span><input type="text" id="inpMsgTitle" value="ประกาศจากครูผู้สอน" /></label>
      <label><span>ข้อความ</span><textarea id="inpMsgBody" rows="4" placeholder="พิมพ์ข้อความที่ต้องการแจ้งนักเรียน..."></textarea></label>
      <button class="btn btn-sky" onclick="submitMessage()">ส่งข้อความ</button>
    </div>
  `);
}

function submitMessage() {
  sendWs({
    action: "show_message",
    targets: getTargetIds(),
    title: document.getElementById("inpMsgTitle").value,
    message: document.getElementById("inpMsgBody").value,
    duration: 25,
  });
  closeActionModal();
}

function openUrlModal() {
  openActionModal("🔗 สั่งเปิดเว็บไซต์บนเครื่องนักเรียน", `
    <div class="form-stack">
      <label><span>URL เว็บไซต์</span><input type="text" id="inpUrl" placeholder="https://www.google.com" /></label>
      <button class="btn btn-cyan" onclick="submitOpenUrl()">เปิดเว็บพร้อมกัน</button>
    </div>
  `);
}

function submitOpenUrl() {
  sendWs({ action: "open_url", targets: getTargetIds(), url: document.getElementById("inpUrl").value });
  closeActionModal();
}

function openAppModal() {
  openActionModal("🚀 สั่งเปิดโปรแกรมบนเครื่องนักเรียน", `
    <div class="form-stack">
      <label><span>ชื่อโปรแกรม / คำสั่ง (เช่น notepad, calc, mspaint, cmd)</span><input type="text" id="inpApp" placeholder="notepad" /></label>
      <button class="btn btn-cyan" onclick="submitOpenApp()">สั่งเปิดโปรแกรม</button>
    </div>
  `);
}

function submitOpenApp() {
  sendWs({ action: "launch_app", targets: getTargetIds(), command: document.getElementById("inpApp").value });
  closeActionModal();
}

function openPowerModal() {
  openActionModal("⏻ จัดการพลังงานเครื่องนักเรียน", `
    <div class="form-stack">
      <p class="muted">เลือกคำสั่งสำหรับเครื่องที่เลือก (หรือทุกเครื่องที่ออนไลน์)</p>
      <div class="row-actions">
        <button class="btn btn-amber" onclick="submitPower('logoff')">🚪 ออกจากระบบ</button>
        <button class="btn btn-sky" onclick="submitPower('restart')">🔄 รีสตาร์ท</button>
        <button class="btn btn-red" onclick="submitPower('shutdown')">⏻ ปิดเครื่อง</button>
        <button class="btn btn-slate" onclick="submitPower('cancel')">↩️ ยกเลิกคำสั่งปิด</button>
      </div>
    </div>
  `);
}

function submitPower(power_action) {
  sendWs({ action: "power", targets: getTargetIds(), power_action });
  closeActionModal();
}

function openActionModal(title, html) {
  document.getElementById("actionModalTitle").textContent = title;
  document.getElementById("actionModalBody").innerHTML = html;
  document.getElementById("actionModal").classList.remove("hidden");
}
function closeActionModal() {
  document.getElementById("actionModal").classList.add("hidden");
}

// Student Detail & Remote Control Modal
function openDetailModal(cid) {
  const s = state.students.get(cid);
  if (!s) return;
  state.focusedId = cid;
  document.getElementById("detailTitle").textContent = `${s.name} (${s.hostname}) ${s.seat ? `— โต๊ะ ${s.seat}` : ""}`;
  document.getElementById("detailSubtitle").textContent =
    `IP: ${s.ip || "-"} • MAC: ${s.mac || "-"} • ผู้ใช้: ${s.username || "-"} • ${s.is_admin ? "Admin 🛡️" : "Standard User"}`;

  const img = document.getElementById("detailScreenImg");
  img.src = state.frameUrls.get(cid) || "";
  document.getElementById("remoteControlToggle").checked = false;
  document.getElementById("detailAiInspectResult").classList.add("hidden");
  document.getElementById("detailNetBody").innerHTML = `<tr><td colspan="5" class="muted center">กำลังดึงข้อมูลการใช้อินเทอร์เน็ต...</td></tr>`;
  document.getElementById("detailModal").classList.remove("hidden");

  if (s.online) {
    sendWs({ action: "focus_student", client_id: cid });
    sendWs({ action: "request_net_detail", targets: [cid] });
  }
}

function closeDetailModal() {
  if (state.focusedId) sendWs({ action: "focus_student", client_id: null });
  state.focusedId = null;
  document.getElementById("remoteControlToggle").checked = false;
  document.getElementById("detailModal").classList.add("hidden");
}

function takeSnapshotDirect(cid) {
  sendWs({ action: "take_snapshot", client_id: cid });
  showToast("ส่งคำสั่งถ่ายภาพหน้าจอความละเอียดสูงแล้ว...");
}

function takeSnapshotForFocused() {
  if (!state.focusedId) return;
  takeSnapshotDirect(state.focusedId);
}

function sendSpecialKey(key) {
  if (!state.focusedId) return;
  sendWs({ action: "remote_input", client_id: state.focusedId, event: "key", key });
  showToast(`ส่งคีย์ ${key.toUpperCase()} ไปยังเครื่องนักเรียนแล้ว`);
}

function toggleFullscreenDetail() {
  const img = document.getElementById("detailScreenImg");
  if (!document.fullscreenElement) {
    img.requestFullscreen?.().catch(() => {});
  } else {
    document.exitFullscreen?.().catch(() => {});
  }
}

function requestStudentNetDetail() {
  if (state.focusedId) sendWs({ action: "request_net_detail", targets: [state.focusedId] });
}
function cmdLockTarget(locked) {
  if (state.focusedId) sendWs({ action: "lock_screen", targets: [state.focusedId], locked });
}
function cmdInternetTarget(blocked) {
  if (state.focusedId) sendWs({ action: "block_internet", targets: [state.focusedId], blocked });
}
function cmdPowerTarget(power_action) {
  if (state.focusedId) sendWs({ action: "power", targets: [state.focusedId], power_action });
}

function renderDetailNetwork(msg) {
  const d = msg.detail || {};
  const wifi = msg.wifi || {};
  document.getElementById("detailNetSummary").textContent =
    `TCP: ${d.tcp_count || 0} (Established: ${d.established_count || 0}) • UDP: ${d.udp_count || 0}` +
    (wifi.ssid ? ` • Wi-Fi: ${wifi.ssid} (${wifi.signal || "-"})` : "");

  const conns = d.connections || [];
  const tbody = document.getElementById("detailNetBody");
  if (!conns.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted center">ไม่พบการเชื่อมต่อภายนอก</td></tr>`;
    return;
  }
  tbody.innerHTML = conns.slice(0, 100).map((c) => `
    <tr>
      <td>${esc(c.proto)}</td>
      <td><strong>${esc(c.process)}</strong></td>
      <td>${esc(c.remote_host || c.remote_ip)}</td>
      <td>${c.remote_port || "-"}</td>
      <td>${esc(c.state)}</td>
    </tr>
  `).join("");
}

// Remote Process Manager
function openProcessManagerForFocused() {
  if (!state.focusedId) return;
  openProcessManagerForDirect(state.focusedId);
}

function openProcessManagerForDirect(cid) {
  const s = state.students.get(cid);
  if (!s) return;
  state.focusedId = cid;
  document.getElementById("processModalTitle").textContent = `รายการโปรแกรมบนเครื่อง ${s.name} (${s.hostname})`;
  document.getElementById("processModalSubtitle").textContent = `IP: ${s.ip || "-"} • สั่งปิดเกมหรือโปรแกรมที่ไม่ต้องการได้ทันที`;
  document.getElementById("processModal").classList.remove("hidden");
  refreshStudentProcesses();
}

function closeProcessModal() {
  document.getElementById("processModal").classList.add("hidden");
}

function refreshStudentProcesses() {
  if (!state.focusedId) return;
  sendWs({ action: "get_process_list", client_id: state.focusedId });
}

function renderProcessTable() {
  const q = document.getElementById("filterProcInp").value.trim().toLowerCase();
  const list = state.focusedProcesses.filter((p) => {
    if (!q) return true;
    return p.name.toLowerCase().includes(q) || String(p.pid).includes(q);
  });

  const tbody = document.getElementById("studentProcTableBody");
  if (!list.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted center">ไม่พบโปรแกรมที่ตรงเงื่อนไข</td></tr>`;
    return;
  }

  tbody.innerHTML = list.map((p) => `
    <tr>
      <td><code>${p.pid}</code></td>
      <td><strong>${esc(p.name)}</strong></td>
      <td>${esc(p.session || "-")}</td>
      <td>${esc(p.memory || "-")}</td>
      <td>
        <button class="btn btn-red btn-xs" onclick="submitKillProcess(${p.pid}, '${esc(p.name)}')">🚫 ปิดโปรแกรม</button>
      </td>
    </tr>
  `).join("");
}

function submitKillProcess(pid, name) {
  if (!state.focusedId) return;
  if (!confirm(`ยืนยันการสั่งปิดโปรแกรม "${name}" (PID: ${pid}) บนเครื่องนักเรียน?`)) return;
  sendWs({ action: "kill_process", client_id: state.focusedId, pid, name });
  showToast(`ส่งคำสั่งปิดโปรแกรม ${name} แล้ว`);
  setTimeout(refreshStudentProcesses, 1200);
}

function submitKillByName() {
  if (!state.focusedId) return;
  const name = document.getElementById("killNameInp").value.trim();
  if (!name) return;
  sendWs({ action: "kill_process", client_id: state.focusedId, name });
  showToast(`ส่งคำสั่งปิดโปรแกรม ${name} แล้ว`);
  document.getElementById("killNameInp").value = "";
  setTimeout(refreshStudentProcesses, 1200);
}

// Remote mouse & keyboard capture on Detail Screen
const detailImg = document.getElementById("detailScreenImg");
function getNormalizedCoords(e) {
  const rect = detailImg.getBoundingClientRect();
  return {
    x: Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width))),
    y: Math.max(0, Math.min(1, (e.clientY - rect.top) / Math.max(1, rect.height))),
  };
}
let lastMoveSent = 0;
detailImg.addEventListener("mousemove", (e) => {
  if (!document.getElementById("remoteControlToggle").checked || !state.focusedId) return;
  const now = performance.now();
  if (now - lastMoveSent < 45) return;
  lastMoveSent = now;
  const pt = getNormalizedCoords(e);
  sendWs({ action: "remote_input", client_id: state.focusedId, event: "move", ...pt });
});
detailImg.addEventListener("click", (e) => {
  if (!document.getElementById("remoteControlToggle").checked || !state.focusedId) return;
  detailImg.focus();
  const pt = getNormalizedCoords(e);
  sendWs({ action: "remote_input", client_id: state.focusedId, event: "click", button: "left", ...pt });
});
detailImg.addEventListener("contextmenu", (e) => {
  if (!document.getElementById("remoteControlToggle").checked || !state.focusedId) return;
  e.preventDefault();
  const pt = getNormalizedCoords(e);
  sendWs({ action: "remote_input", client_id: state.focusedId, event: "click", button: "right", ...pt });
});
detailImg.addEventListener("wheel", (e) => {
  if (!document.getElementById("remoteControlToggle").checked || !state.focusedId) return;
  e.preventDefault();
  const pt = getNormalizedCoords(e);
  sendWs({ action: "remote_input", client_id: state.focusedId, event: "wheel", delta: e.deltaY < 0 ? 120 : -120, ...pt });
});
detailImg.addEventListener("keydown", (e) => {
  if (!document.getElementById("remoteControlToggle").checked || !state.focusedId) return;
  e.preventDefault();
  sendWs({ action: "remote_input", client_id: state.focusedId, event: "key", key: e.key, ctrl: e.ctrlKey });
});

// Host & LAN Network Monitor
async function refreshHostNetwork() {
  try {
    const res = await fetch("/api/network/self?resolve=1");
    const data = await res.json();
    const bw = data.bandwidth || {};
    const wifi = data.wifi || {};
    const conns = data.connections || {};
    document.getElementById("hostNetSummary").textContent =
      `IP: ${data.ip} • ${wifi.ssid ? `Wi-Fi: ${wifi.ssid} (${wifi.signal || "-"})` : bw.connection_kind} • ⬇ ${fmtRate(bw.down_bps)} | ⬆ ${fmtRate(bw.up_bps)}`;
    document.getElementById("hostConnStats").textContent =
      `TCP: ${conns.tcp_count || 0} (Established: ${conns.established_count || 0}) • UDP: ${conns.udp_count || 0}`;

    const procs = conns.process_summary || [];
    document.getElementById("hostProcTableBody").innerHTML = procs.length
      ? procs.map((p) => `
          <tr>
            <td><strong>${esc(p.process)}</strong></td>
            <td>${p.established}</td>
            <td>${p.total}</td>
            <td class="muted">${esc((p.sample_remotes || []).join(", ") || "-")}</td>
          </tr>
        `).join("")
      : `<tr><td colspan="4" class="muted center">ไม่พบ Process ที่กำลังเชื่อมต่อ</td></tr>`;

    state.hostConns = conns.connections || [];
    renderHostConnections();
  } catch (e) {
    showToast("โหลดข้อมูลเครือข่ายเครื่องนี้ไม่สำเร็จ", false);
  }
}

function renderHostConnections() {
  const q = document.getElementById("filterHostConn").value.trim().toLowerCase();
  const rows = state.hostConns.filter((c) => {
    if (!q) return true;
    return (
      (c.process || "").toLowerCase().includes(q) ||
      (c.remote_ip || "").toLowerCase().includes(q) ||
      (c.remote_host || "").toLowerCase().includes(q) ||
      String(c.remote_port || "").includes(q)
    );
  });
  const tbody = document.getElementById("hostConnTableBody");
  tbody.innerHTML = rows.length
    ? rows.slice(0, 150).map((c) => `
        <tr>
          <td>${esc(c.proto)}</td>
          <td><strong>${esc(c.process)}</strong></td>
          <td>${c.pid}</td>
          <td>${esc(c.local)}</td>
          <td>${esc(c.remote_host ? `${c.remote_host} (${c.remote_ip})` : c.remote_ip)}</td>
          <td>${c.remote_port || "-"}</td>
          <td>${esc(c.state)}</td>
        </tr>
      `).join("")
    : `<tr><td colspan="7" class="muted center">ไม่พบรายการที่ตรงเงื่อนไข</td></tr>`;
}

async function scanLanDevices() {
  const btn = document.getElementById("btnScanLan");
  btn.disabled = true;
  btn.textContent = "⏳ กำลังสแกนวง LAN/Wi-Fi...";
  try {
    const res = await fetch("/api/network/scan?ping=1");
    const data = await res.json();
    const devs = data.devices || [];
    document.getElementById("lanScanTableBody").innerHTML = devs.length
      ? devs.map((d) => `
          <tr>
            <td><strong>${esc(d.ip)}</strong></td>
            <td><code>${esc(d.mac)}</code></td>
            <td>${esc(d.student_name || d.hostname || "-")}</td>
            <td>${d.has_agent ? (d.online ? `<span class="badge badge-ok">Agent ออนไลน์</span>` : `<span class="badge badge-warn">Agent ออฟไลน์</span>`) : `<span class="badge badge-info">อุปกรณ์ทั่วไป</span>`}</td>
            <td>${d.has_agent && d.online ? `⬇ ${fmtRate(d.down_bps)} / ⬆ ${fmtRate(d.up_bps)}` : "-"}</td>
            <td><button class="btn btn-slate btn-xs" onclick="sendWs({action:'wake_on_lan',mac:'${esc(d.mac)}'})">⚡ WoL</button></td>
          </tr>
        `).join("")
      : `<tr><td colspan="6" class="muted center">ไม่พบอุปกรณ์อื่นในวง LAN/Wi-Fi</td></tr>`;
    showToast(`พบอุปกรณ์ทั้งหมด ${devs.length} เครื่องในวง LAN/Wi-Fi`);
  } catch (e) {
    showToast("สแกนวง LAN/Wi-Fi ไม่สำเร็จ", false);
  } finally {
    btn.disabled = false;
    btn.textContent = "🔍 สแกนวง LAN / Wi-Fi";
  }
}

// File Distribution & Collection
document.getElementById("distributeForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fileInput = document.getElementById("distFileInput");
  if (!fileInput.files.length) return;
  const form = new FormData();
  form.append("file", fileInput.files[0]);
  form.append("dest_dir", document.getElementById("distDestDir").value.trim() || "LabFiles");
  form.append("targets", JSON.stringify(getTargetIds()));

  try {
    const res = await fetch("/api/files/distribute", { method: "POST", body: form });
    const data = await res.json();
    if (data.ok) {
      showToast(`ส่งไฟล์ ${data.filename} ไปยัง ${data.sent_to} เครื่องแล้ว`);
      fileInput.value = "";
    } else {
      showToast(data.error || "ส่งไฟล์ไม่สำเร็จ", false);
    }
  } catch (err) {
    showToast("อัปโหลดไฟล์ล้มเหลว", false);
  }
});

function collectStudentFiles() {
  sendWs({
    action: "collect_files",
    targets: getTargetIds(),
    source_dir: document.getElementById("collectSrcDir").value.trim() || "Submit",
    pattern: document.getElementById("collectPattern").value.trim() || "*",
  });
  showToast("ส่งคำสั่งเก็บไฟล์งานไปยังเครื่องนักเรียนแล้ว");
}

async function loadCollectedFiles() {
  try {
    const res = await fetch("/api/files/collected");
    const data = await res.json();
    const files = data.files || [];
    document.getElementById("collectedTableBody").innerHTML = files.length
      ? files.map((f) => `
          <tr>
            <td><strong>${esc(f.student || "-")}</strong></td>
            <td>${esc(f.name)}</td>
            <td>${fmtBytes(f.size)}</td>
            <td>${new Date(f.mtime * 1000).toLocaleString("th-TH")}</td>
            <td><a class="btn btn-sky btn-xs" href="/api/files/collected/download?path=${encodeURIComponent(f.path)}">⬇️ โหลด</a></td>
          </tr>
        `).join("")
      : `<tr><td colspan="5" class="muted center">ยังไม่มีไฟล์ที่เก็บกลับมาจากนักเรียน</td></tr>`;
  } catch (e) {
    console.error(e);
  }
}

initOverview();
loadAiStatus();
connectWs();
