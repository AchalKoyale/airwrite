/**
 * AIRWRITE Ultimate — Main Dashboard & 16-Module Application Controller.
 */
(function () {
  "use strict";

  const inkCanvas = document.getElementById("wb-ink-canvas");
  const ptrCanvas = document.getElementById("wb-pointer-canvas");
  const stage = document.getElementById("canvas-stage");
  const board = new window.AirWriteCanvas(inkCanvas, ptrCanvas, stage);
  const gestureUI = new window.GestureUI();

  let appState = {
    theme: "blackboard",
    pen_color: "#38bdf8",
    brush_size: 6,
    eraser_size: 34,
    presentation_mode: false,
    current_slide: 0,
    total_slides: 1,
    layers: [],
    active_layer_id: null,
    shape_autocorrect: false,
  };
  let calibrationCfg = null;
  let appSettings = null;
  let mouseTool = "pen";
  let isMouseDrawing = false;
  let activeMouseStrokeId = null;
  let lastTrackingStatus = null;

  // Calibration elements
  const calOverlay = document.getElementById("cal-overlay-canvas");
  const calTestPad = document.getElementById("cal-test-pad");
  let calPrevPt = null;
  let draggingCornerIdx = -1;

  async function api(url, method = "GET", body = null) {
    const opts = { method, headers: {} };
    if (body !== null) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(url, opts);
    return res.json();
  }

  // -------------------------------------------------------------------------
  // Navigation & Quick Goto
  // -------------------------------------------------------------------------
  const viewTitles = {
    dashboard: "Dashboard",
    canvas: "Air Writing Studio",
    projector: "Projector Mode",
    ai: "AI Assistant & Voice",
    diagrams: "AI Diagram Generator",
    math: "Math Solver & Calculator",
    notes: "Smart Notes",
    presentation: "Presentation Mode",
    classroom: "Classroom Mode",
    meeting: "Meeting Room",
    collab: "Collaboration Workspace",
    recording: "Session Recording",
    gestures: "Gesture Settings",
    calibration: "Calibration Center",
    profile: "User Profile",
    settings: "Application Settings",
  };

  function navigateTo(target) {
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === target));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${target}`));
    document.getElementById("view-title").textContent = viewTitles[target] || "AIRWRITE";

    if (target === "calibration") {
      refreshCameraList();
      refreshDisplays();
      renderCalibrationOverlay();
    } else if (target === "projector") {
      refreshDisplays();
    } else if (target === "notes") {
      refreshNotesList();
    } else if (target === "dashboard") {
      refreshDashboardRecents();
    } else if (target === "recording") {
      refreshRecordings();
    } else if (target === "presentation") {
      renderSlidesDeck();
    }
  }

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => navigateTo(btn.dataset.view));
  });
  document.querySelectorAll("[data-goto]").forEach((btn) => {
    btn.addEventListener("click", () => navigateTo(btn.dataset.goto));
  });

  // -------------------------------------------------------------------------
  // WebSocket Real-Time Sync + BroadcastChannel (zero HTTP/1.1 pool hogging)
  // -------------------------------------------------------------------------
  const sseBadge = document.getElementById("sse-badge");
  const bc = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("airwrite_bus") : null;
  let syncWs = null;
  let videoWs = null;
  let activeBlobUrl = null;

  function broadcastLocal(type, data) {
    if (bc) {
      try { bc.postMessage({ type, data }); } catch (_) {}
    }
  }

  function connectSync() {
    if (syncWs) {
      try { syncWs.close(); } catch (_) {}
    }
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/ws/sync?role=dashboard`;
    try {
      syncWs = new WebSocket(wsUrl);
    } catch (e) {
      hydrateRestFallback();
      return;
    }

    let opened = false;
    syncWs.onopen = () => {
      opened = true;
      sseBadge.textContent = "Live";
      sseBadge.className = "pill pill-ok";
    };
    syncWs.onclose = () => {
      sseBadge.textContent = opened ? "Reconnecting" : "Cloud/Local";
      sseBadge.className = "pill pill-warn";
      if (!opened) {
        hydrateRestFallback();
      } else {
        setTimeout(connectSync, 1500);
      }
    };
    syncWs.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type && msg.type !== "ping") {
          handleServerEvent(msg.type, msg.data);
        }
      } catch (e) {
        console.error("WS parse error", e);
      }
    };
  }

  async function hydrateRestFallback() {
    try {
      const data = await api("/api/state");
      handleServerEvent("init", data);
      sseBadge.textContent = "Ready";
      sseBadge.className = "pill pill-accent";
    } catch (e) {
      sseBadge.textContent = "Offline";
      sseBadge.className = "pill pill-warn";
    }
  }

  function ensureVideoSocket() {
    if (videoWs && (videoWs.readyState === WebSocket.OPEN || videoWs.readyState === WebSocket.CONNECTING)) {
      return;
    }
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    try {
      videoWs = new WebSocket(`${proto}//${window.location.host}/ws/video`);
      videoWs.binaryType = "blob";
      videoWs.onmessage = (evt) => {
        if (!(evt.data instanceof Blob)) return;
        const nextUrl = URL.createObjectURL(evt.data);
        const feed = document.getElementById("webcam-feed");
        const calFeed = document.getElementById("cal-webcam-feed");
        if (feed) feed.src = nextUrl;
        if (calFeed) calFeed.src = nextUrl;
        if (activeBlobUrl) URL.revokeObjectURL(activeBlobUrl);
        activeBlobUrl = nextUrl;
      };
      videoWs.onclose = () => {
        videoWs = null;
        if (lastTrackingStatus?.camera_active) {
          setTimeout(ensureVideoSocket, 800);
        }
      };
    } catch (_) {
      // Fallback to snapshot image refresh if WebSocket is unavailable
    }
  }

  function stopVideoSocket() {
    if (videoWs) {
      try { videoWs.close(); } catch (_) {}
      videoWs = null;
    }
    if (activeBlobUrl) {
      URL.revokeObjectURL(activeBlobUrl);
      activeBlobUrl = null;
    }
  }

  function handleServerEvent(type, data) {
    if (type === "init") {
      applyState(data.state);
      applyTracking(data.tracking);
      if (data.calibration) applyCalibrationUI(data.calibration);
      if (data.projector) applyProjectorStatus(data.projector);
      if (data.settings) applySettingsUI(data.settings);
      if (data.recording) applyRecordingStatus(data.recording);
      applyUserUI(data.user);
      refreshDashboardRecents();
    } else if (type === "state_sync") {
      applyState(data);
    } else if (type === "stroke_start") {
      if (data.stroke && data.stroke.id !== activeMouseStrokeId) board.beginStroke(data.stroke);
    } else if (type === "stroke_point") {
      if (data.stroke_id !== activeMouseStrokeId) board.appendPoint(data.stroke_id, data.point);
    } else if (type === "stroke_end") {
      if (data.stroke_id !== activeMouseStrokeId) board.endStroke(data.stroke_id);
    } else if (type === "tools_update") {
      appState = { ...appState, ...data };
      syncToolUI();
    } else if (type === "tracking") {
      applyTracking(data);
    } else if (type === "pointer") {
      if (data.active && !lastTrackingStatus?.hand_detected) {
        board.updatePointer(data, "POINTER", appState.brush_size, appState.pen_color, appState.eraser_size);
      }
    } else if (type === "calibration_update") {
      applyCalibrationUI(data);
    } else if (type === "projector_status") {
      applyProjectorStatus(data);
    } else if (type === "settings_update") {
      applySettingsUI(data);
    } else if (type === "swipe") {
      showSwipeToast(data.direction === "SWIPE_LEFT" ? "Next Slide ▶" : "◀ Previous Slide");
    } else if (type === "shortcut_fired") {
      showSwipeToast(`Gesture: ${data.action}`);
    }
  }

  function applyState(state) {
    if (!state) return;
    appState = { ...appState, ...state };
    board.loadState(state);
    broadcastLocal("state_sync", state);
    syncToolUI();
    renderLayersList(state.layers || [], state.active_layer_id);
    renderSlidesDeck();

    document.getElementById("slide-indicator").textContent =
      `Page ${(state.current_slide || 0) + 1} / ${state.total_slides || 1}`;
    document.getElementById("theme-label").textContent =
      `Theme: ${state.theme === "whiteboard" ? "Whiteboard" : "Blackboard"}`;
    document.getElementById("proj-theme-select").value = state.theme || "blackboard";
  }

  function syncToolUI() {
    document.getElementById("brush-size-slider").value = appState.brush_size;
    document.getElementById("brush-size-val").textContent = `${appState.brush_size}px`;
    document.getElementById("chk-shape-autocorrect").checked = Boolean(appState.shape_autocorrect);
    document.querySelectorAll(".swatch").forEach((sw) => {
      sw.classList.toggle("active", sw.dataset.color.toLowerCase() === (appState.pen_color || "").toLowerCase());
    });
    const picker = document.getElementById("custom-color-picker");
    if (picker && appState.pen_color) picker.value = appState.pen_color;
  }

  function renderLayersList(layers, activeId) {
    const el = document.getElementById("layers-list");
    if (!el) return;
    el.innerHTML = "";
    layers.forEach((l) => {
      const row = document.createElement("div");
      row.className = `layer-item ${l.id === activeId ? "active" : ""}`;
      row.innerHTML = `
        <span>${l.name} <span class="muted">(${l.stroke_count})</span></span>
        <button class="btn btn-xs btn-ghost">${l.visible ? "👁️" : "🚫"}</button>
      `;
      row.addEventListener("click", (e) => {
        if (e.target.tagName === "BUTTON") return;
        api("/api/layers/select", "POST", { layer_id: l.id });
      });
      row.querySelector("button").addEventListener("click", () => {
        api("/api/layers/toggle", "POST", { layer_id: l.id });
      });
      el.appendChild(row);
    });
  }

  function renderSlidesDeck() {
    const grid = document.getElementById("slides-deck-grid");
    if (!grid || !appState.slides_meta) return;
    grid.innerHTML = "";
    appState.slides_meta.forEach((s, idx) => {
      const card = document.createElement("div");
      card.className = "note-card";
      card.innerHTML = `
        <div class="note-title">${s.title} ${idx === appState.current_slide ? '<span class="pill pill-ok">Active</span>' : ""}</div>
        <div class="note-meta">${s.stroke_count} strokes</div>
        <button class="btn btn-xs btn-primary">Open Slide</button>
      `;
      card.querySelector("button").addEventListener("click", () => {
        api("/api/slides/select", "POST", { index: idx });
        navigateTo("canvas");
      });
      grid.appendChild(card);
    });
  }

  function applyTracking(status) {
    if (!status) return;
    lastTrackingStatus = status;

    const camActive = Boolean(status.camera_active);
    const feed = document.getElementById("webcam-feed");
    const calFeed = document.getElementById("cal-webcam-feed");
    const calPlaceholder = document.getElementById("cal-webcam-placeholder");
    const placeholder = document.getElementById("webcam-placeholder");
    const camBadge = document.getElementById("sidebar-cam-badge");
    const dashCamPill = document.getElementById("dash-cam-pill");

    if (camActive) {
      ensureVideoSocket();
      feed.classList.remove("hidden");
      placeholder.classList.add("hidden");
      if (calFeed) calFeed.classList.remove("hidden");
      if (calPlaceholder) calPlaceholder.classList.add("hidden");
      camBadge.textContent = "Active";
      camBadge.className = "pill pill-ok";
      dashCamPill.textContent = "Active";
      dashCamPill.className = "pill pill-ok";
    } else {
      stopVideoSocket();
      feed.removeAttribute("src");
      if (calFeed) calFeed.removeAttribute("src");
      feed.classList.add("hidden");
      placeholder.classList.remove("hidden");
      if (calFeed) calFeed.classList.add("hidden");
      if (calPlaceholder) calPlaceholder.classList.remove("hidden");
      if (status.camera_error) {
        document.getElementById("webcam-status-msg").textContent = status.camera_error;
        document.getElementById("dash-cam-detail").textContent = status.camera_error;
      }
      camBadge.textContent = "Stopped";
      camBadge.className = "pill pill-muted";
      dashCamPill.textContent = "Stopped";
      dashCamPill.className = "pill pill-muted";
    }

    document.getElementById("dash-cam-fps").textContent = `${(status.fps || 0).toFixed(1)} FPS`;
    document.getElementById("dash-gesture-pill").textContent = status.gesture || "IDLE";
    document.getElementById("dash-gesture-label").textContent = status.gesture_label || "Standby";
    const orientEl = document.getElementById("metric-orient");
    if (orientEl) orientEl.textContent = `${status.orientation_deg || 0}°`;

    const effThresh = calibrationCfg
      ? calibrationCfg.pinch_threshold * (0.75 + 0.25 * calibrationCfg.sensitivity)
      : 0.36;
    gestureUI.update(status, effThresh);

    if (status.hand_detected && status.pointer) {
      board.updatePointer(status.pointer, status.gesture, appState.brush_size, appState.pen_color, appState.eraser_size);
      drawCalibrationTestPoint(status.pointer, status.gesture);
    } else if (!isMouseDrawing && mouseTool !== "pointer") {
      board.updatePointer(null);
      calPrevPt = null;
    }
  }

  function applyProjectorStatus(status) {
    const hwPill = document.getElementById("proj-hw-pill");
    const note = document.getElementById("proj-status-note");
    const countEl = document.getElementById("proj-clients-count");
    const sideBadge = document.getElementById("sidebar-proj-badge");
    const setupBadge = document.getElementById("proj-setup-badge");

    hwPill.textContent = status.has_external_display ? `${status.monitor_count} Displays` : "1 Display";
    hwPill.className = status.has_external_display ? "pill pill-ok" : "pill pill-warn";
    note.textContent = status.note || "";
    countEl.textContent = status.projector_clients_count || 0;

    document.getElementById("dash-proj-monitors").textContent = `${status.monitor_count} Display${status.monitor_count === 1 ? "" : "s"}`;
    document.getElementById("dash-proj-pill").textContent = status.projector_window_connected ? "Connected" : "Standby";
    document.getElementById("dash-proj-pill").className = status.projector_window_connected ? "pill pill-ok" : "pill pill-muted";
    document.getElementById("dash-proj-detail").textContent = status.note || "";

    if (status.projector_window_connected) {
      sideBadge.textContent = "Connected"; sideBadge.className = "pill pill-ok";
      setupBadge.textContent = `${status.projector_clients_count} Connected`; setupBadge.className = "pill pill-ok";
    } else {
      sideBadge.textContent = "Standby"; sideBadge.className = "pill pill-muted";
      setupBadge.textContent = "0 Connected"; setupBadge.className = "pill pill-muted";
    }
    renderDisplaysList(status.monitors || []);
  }

  function showSwipeToast(text) {
    const toast = document.getElementById("swipe-toast");
    toast.textContent = text;
    toast.classList.remove("hidden");
    clearTimeout(showSwipeToast._t);
    showSwipeToast._t = setTimeout(() => toast.classList.add("hidden"), 1100);
  }

  // -------------------------------------------------------------------------
  // Mouse / Touch Drawing & Shape Tools
  // -------------------------------------------------------------------------
  function getNormCoords(e) {
    const rect = inkCanvas.getBoundingClientRect();
    const clientX = e.touches ? e.touches[0].clientX : e.clientX;
    const clientY = e.touches ? e.touches[0].clientY : e.clientY;
    return {
      x: Math.max(0, Math.min(1, (clientX - rect.left) / rect.width)),
      y: Math.max(0, Math.min(1, (clientY - rect.top) / rect.height)),
    };
  }

  function onPointerDown(e) {
    if (e.button !== undefined && e.button !== 0) return;
    const pt = getNormCoords(e);
    if (mouseTool === "pointer") {
      board.updatePointer(pt, "POINTER", appState.brush_size, appState.pen_color, appState.eraser_size);
      api("/api/pointer", "POST", { x: pt.x, y: pt.y, active: true });
      return;
    }

    isMouseDrawing = true;
    const sid = `m-${Date.now()}-${Math.random().toString(16).slice(2, 7)}`;
    activeMouseStrokeId = sid;

    const stroke = {
      id: sid,
      tool: mouseTool,
      color: appState.pen_color,
      size: mouseTool === "eraser" ? appState.eraser_size : (mouseTool === "highlighter" ? appState.brush_size * 2 : appState.brush_size),
      alpha: mouseTool === "highlighter" ? 0.35 : 1.0,
      points: [pt],
    };
    board.beginStroke(stroke);
    broadcastLocal("stroke_start", { stroke });
    api("/api/draw/begin", "POST", {
      stroke_id: sid, x: pt.x, y: pt.y, tool: stroke.tool, color: stroke.color, size: stroke.size,
    });
  }

  let lastMouseSend = 0;
  function onPointerMove(e) {
    const pt = getNormCoords(e);
    if (mouseTool === "pointer") {
      board.updatePointer(pt, "POINTER", appState.brush_size, appState.pen_color, appState.eraser_size);
      const now = performance.now();
      if (now - lastMouseSend > 24) {
        lastMouseSend = now;
        api("/api/pointer", "POST", { x: pt.x, y: pt.y, active: true });
      }
      return;
    }
    if (!isMouseDrawing || !activeMouseStrokeId) return;

    if (["line", "rectangle", "circle", "arrow"].includes(mouseTool)) {
      // Throttle shape preview RPC slightly while drawing locally smoothly
      const st = board.activeMap.get(activeMouseStrokeId);
      if (st && st.points.length >= 1) {
        const p0 = st.points[0];
        const preview = buildClientShapePreview(mouseTool, p0, pt);
        board.appendPoint(activeMouseStrokeId, { replace_points: preview });
        broadcastLocal("stroke_point", { stroke_id: activeMouseStrokeId, point: { replace_points: preview } });
      }
    } else {
      board.appendPoint(activeMouseStrokeId, pt);
      broadcastLocal("stroke_point", { stroke_id: activeMouseStrokeId, point: pt });
    }

    board.updatePointer(
      pt,
      mouseTool === "eraser" ? "ERASER" : "DRAW",
      appState.brush_size,
      appState.pen_color,
      appState.eraser_size
    );
    api("/api/draw/point", "POST", { stroke_id: activeMouseStrokeId, x: pt.x, y: pt.y });
  }

  function buildClientShapePreview(tool, p0, p1) {
    if (tool === "line") return [p0, p1];
    if (tool === "rectangle") return [p0, { x: p1.x, y: p0.y }, p1, { x: p0.x, y: p1.y }, p0];
    if (tool === "circle") {
      const cx = (p0.x + p1.x) / 2, cy = (p0.y + p1.y) / 2;
      const rx = Math.abs(p1.x - p0.x) / 2, ry = Math.abs(p1.y - p0.y) / 2;
      const pts = [];
      for (let i = 0; i <= 36; i++) {
        const th = (2 * Math.PI * i) / 36;
        pts.push({ x: cx + rx * Math.cos(th), y: cy + ry * Math.sin(th) });
      }
      return pts;
    }
    if (tool === "arrow") {
      const dx = p1.x - p0.x, dy = p1.y - p0.y;
      const len = Math.hypot(dx, dy);
      const ang = Math.atan2(dy, dx);
      const hl = Math.min(0.028, len * 0.35);
      return [
        p0, p1,
        { x: p1.x - hl * Math.cos(ang - Math.PI / 6), y: p1.y - hl * Math.sin(ang - Math.PI / 6) },
        p1,
        { x: p1.x - hl * Math.cos(ang + Math.PI / 6), y: p1.y - hl * Math.sin(ang + Math.PI / 6) },
      ];
    }
    return [p0, p1];
  }

  function onPointerUp() {
    if (!isMouseDrawing) return;
    const sid = activeMouseStrokeId;
    isMouseDrawing = false;
    activeMouseStrokeId = null;
    if (sid) {
      board.endStroke(sid);
      broadcastLocal("stroke_end", { stroke_id: sid });
      api("/api/draw/end", "POST", { stroke_id: sid });
    }
    board.updatePointer(null);
  }

  inkCanvas.addEventListener("mousedown", onPointerDown);
  window.addEventListener("mousemove", onPointerMove);
  window.addEventListener("mouseup", onPointerUp);
  inkCanvas.addEventListener("touchstart", (e) => { e.preventDefault(); onPointerDown(e); }, { passive: false });
  inkCanvas.addEventListener("touchmove", (e) => { e.preventDefault(); onPointerMove(e); }, { passive: false });
  inkCanvas.addEventListener("touchend", onPointerUp);

  // Toolbar controls
  document.querySelectorAll(".swatch").forEach((sw) => {
    sw.addEventListener("click", () => {
      appState.pen_color = sw.dataset.color;
      setMouseTool("pen");
      syncToolUI();
      api("/api/draw/tools", "POST", { pen_color: appState.pen_color });
    });
  });

  document.getElementById("custom-color-picker").addEventListener("input", (e) => {
    appState.pen_color = e.target.value;
    setMouseTool("pen");
    syncToolUI();
    api("/api/draw/tools", "POST", { pen_color: appState.pen_color });
  });

  document.getElementById("brush-size-slider").addEventListener("input", (e) => {
    appState.brush_size = parseInt(e.target.value, 10);
    document.getElementById("brush-size-val").textContent = `${appState.brush_size}px`;
    api("/api/draw/tools", "POST", { brush_size: appState.brush_size });
  });

  function setMouseTool(tool) {
    mouseTool = tool;
    document.querySelectorAll("[data-tool]").forEach((b) => b.classList.toggle("active", b.dataset.tool === tool));
  }
  document.querySelectorAll("[data-tool]").forEach((b) => {
    b.addEventListener("click", () => setMouseTool(b.dataset.tool));
  });

  document.getElementById("chk-shape-autocorrect").addEventListener("change", (e) => {
    api("/api/draw/tools", "POST", { shape_autocorrect: e.target.checked });
  });
  document.getElementById("btn-snap-last").addEventListener("click", async () => {
    const res = await api("/api/draw/recognize-shape", "POST");
    if (res.recognized) showSwipeToast(`Snapped to ${res.shape}`);
  });

  document.getElementById("btn-undo").addEventListener("click", () => api("/api/draw/undo", "POST"));
  document.getElementById("btn-redo").addEventListener("click", () => api("/api/draw/redo", "POST"));
  document.getElementById("btn-clear").addEventListener("click", () => api("/api/draw/clear", "POST"));
  document.getElementById("btn-add-layer").addEventListener("click", () => api("/api/layers/add", "POST", {}));

  document.getElementById("btn-prev-slide").addEventListener("click", () => api("/api/slides/prev", "POST"));
  document.getElementById("btn-next-slide").addEventListener("click", () => api("/api/slides/next", "POST", { create_if_end: false }));
  document.getElementById("btn-add-slide").addEventListener("click", () => api("/api/slides/add", "POST"));
  document.getElementById("btn-pres-toggle-view").addEventListener("click", () => api("/api/slides/mode", "POST", { enabled: !appState.presentation_mode }));
  document.getElementById("btn-pres-add-slide").addEventListener("click", () => api("/api/slides/add", "POST"));
  document.getElementById("btn-pres-prev").addEventListener("click", () => api("/api/slides/prev", "POST"));
  document.getElementById("btn-pres-next").addEventListener("click", () => api("/api/slides/next", "POST", { create_if_end: false }));

  // Keyboard shortcuts fallback
  window.addEventListener("keydown", (e) => {
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
      e.preventDefault();
      api("/api/draw/undo", "POST");
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
      e.preventDefault();
      api("/api/draw/redo", "POST");
    } else if (e.key === "ArrowRight") {
      api("/api/slides/next", "POST", { create_if_end: false });
    } else if (e.key === "ArrowLeft") {
      api("/api/slides/prev", "POST");
    }
  });

  document.getElementById("btn-theme-toggle").addEventListener("click", () => {
    const next = appState.theme === "blackboard" ? "whiteboard" : "blackboard";
    api("/api/draw/theme", "POST", { theme: next });
  });

  document.getElementById("btn-fullscreen-canvas").addEventListener("click", () => {
    if (!document.fullscreenElement) stage.requestFullscreen?.();
    else document.exitFullscreen?.();
  });

  function triggerDownload(url, filename) {
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  document.getElementById("btn-export-png").addEventListener("click", async () => {
    const res = await api("/api/export/png", "POST");
    if (res.download_url) triggerDownload(res.download_url, res.filename);
  });
  document.getElementById("btn-export-pdf").addEventListener("click", async () => {
    const res = await api("/api/export/pdf", "POST", { all_slides: true });
    if (res.download_url) triggerDownload(res.download_url, res.filename);
  });
  document.getElementById("cls-export-pdf").addEventListener("click", () => document.getElementById("btn-export-pdf").click());
  document.getElementById("mtg-export-pdf").addEventListener("click", () => document.getElementById("btn-export-pdf").click());
  document.getElementById("mtg-save-bundle").addEventListener("click", async () => {
    await api("/api/notes/save", "POST", { title: `meeting_${Date.now()}`, workspace_mode: "office" });
    showSwipeToast("Meeting Notes Saved");
  });
  document.getElementById("mtg-mindmap-btn").addEventListener("click", async () => {
    await api("/api/ai/diagram", "POST", { type: "mindmap", prompt: "Meeting Agenda: Goals, Blockers, Architecture, Action Items" });
    navigateTo("canvas");
  });

  // Camera buttons with warmup polling fallback
  let camPollTimer = null;
  async function pollCameraReady(attempts = 20) {
    clearInterval(camPollTimer);
    let count = 0;
    camPollTimer = setInterval(async () => {
      count += 1;
      try {
        const res = await api("/api/state");
        if (res.tracking) {
          applyTracking(res.tracking);
          if (res.tracking.camera_active || res.tracking.camera_error || count >= attempts) {
            clearInterval(camPollTimer);
          }
        }
      } catch (e) {
        if (count >= attempts) clearInterval(camPollTimer);
      }
    }, 400);
  }

  const startCam = async () => {
    document.getElementById("webcam-status-msg").textContent = "Initializing camera & MediaPipe model (2–3s)…";
    document.getElementById("dash-cam-detail").textContent = "Initializing camera & MediaPipe model…";
    const res = await api("/api/camera/start", "POST", {});
    if (res.status) applyTracking(res.status);
    if (!res.status?.camera_active) pollCameraReady();
    return res;
  };
  document.getElementById("btn-cam-start").addEventListener("click", startCam);
  document.getElementById("dash-btn-start-cam").addEventListener("click", startCam);
  document.getElementById("btn-cam-stop").addEventListener("click", async () => {
    clearInterval(camPollTimer);
    const res = await api("/api/camera/stop", "POST");
    if (res.status) applyTracking(res.status);
  });

  ["webcam-feed", "cal-webcam-feed"].forEach((id) => {
    const img = document.getElementById(id);
    if (!img) return;
    img.addEventListener("error", () => {
      if (lastTrackingStatus?.camera_active) {
        ensureVideoSocket();
      }
    });
  });

  // -------------------------------------------------------------------------
  // Projector Mode
  // -------------------------------------------------------------------------
  document.getElementById("proj-url-input").value = `${window.location.origin}/projector`;
  async function launchProjector() {
    const monitorIdx = calibrationCfg ? calibrationCfg.projector_monitor_index : 1;
    const res = await api("/api/projector/launch", "POST", { monitor_index: monitorIdx });
    if (!res.launch || !res.launch.launched) {
      const t = res.launch?.target_monitor || { x: 0, y: 0, width: 1280, height: 720 };
      window.open("/projector", "AirWriteProjector", `left=${t.x},top=${t.y},width=${t.width},height=${t.height},menubar=no,toolbar=no,location=no,status=no`);
    }
  }
  document.getElementById("btn-launch-projector-top").addEventListener("click", launchProjector);
  document.getElementById("btn-launch-projector-side").addEventListener("click", launchProjector);
  document.getElementById("btn-launch-proj-window").addEventListener("click", launchProjector);
  document.getElementById("btn-copy-proj-url").addEventListener("click", () => navigator.clipboard?.writeText(`${window.location.origin}/projector`));
  document.getElementById("proj-theme-select").addEventListener("change", (e) => api("/api/draw/theme", "POST", { theme: e.target.value }));
  document.getElementById("btn-refresh-displays").addEventListener("click", refreshDisplays);

  async function refreshDisplays() {
    const res = await api("/api/displays");
    if (res.projector) applyProjectorStatus(res.projector);
  }

  function renderDisplaysList(monitors) {
    const list = document.getElementById("displays-list");
    const calSel = document.getElementById("cal-monitor-select");
    list.innerHTML = "";
    calSel.innerHTML = "";
    monitors.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.index;
      opt.textContent = `${m.name} (${m.width}x${m.height})${m.is_primary ? " [Primary]" : " [Extended]"}`;
      calSel.appendChild(opt);

      const item = document.createElement("div");
      item.className = "display-item";
      item.innerHTML = `
        <div><strong>${m.name}</strong> ${m.is_primary ? '<span class="pill pill-accent">Primary</span>' : '<span class="pill pill-ok">Extended</span>'}
        <div class="muted small">${m.width} × ${m.height} • Offset (${m.x}, ${m.y})</div></div>
        <button class="btn btn-xs btn-secondary">Select</button>`;
      item.querySelector("button").addEventListener("click", async () => {
        await api("/api/calibration", "POST", { projector_monitor_index: m.index });
        calSel.value = String(m.index);
      });
      list.appendChild(item);
    });
    if (calibrationCfg && calSel.options.length > 0) calSel.value = String(calibrationCfg.projector_monitor_index);
  }

  // -------------------------------------------------------------------------
  // AI Suite (OCR, Math Solver, Calculator, Diagrams, Circuits, Explain, Voice)
  // -------------------------------------------------------------------------
  document.getElementById("btn-run-ocr").addEventListener("click", async () => {
    const lang = document.getElementById("ocr-lang-select").value;
    const out = document.getElementById("ocr-output");
    out.value = "Recognizing handwriting…";
    const res = await api("/api/ai/ocr", "POST", { language: lang });
    out.value = res.ok ? (res.text || res.message || "") : (res.message || "OCR unavailable.");
  });

  document.getElementById("btn-ocr-to-math").addEventListener("click", () => {
    document.getElementById("math-input").value = document.getElementById("ocr-output").value.trim();
    navigateTo("math");
  });
  document.getElementById("btn-ocr-to-explain").addEventListener("click", () => {
    document.getElementById("explain-input").value = document.getElementById("ocr-output").value.trim();
    document.getElementById("btn-explain-text").click();
  });

  document.getElementById("btn-explain-text").addEventListener("click", async () => {
    const content = document.getElementById("explain-input").value.trim();
    const box = document.getElementById("explain-output");
    box.textContent = "Thinking…";
    const res = await api("/api/ai/explain", "POST", { content });
    box.textContent = res.ok ? `${res.summary} [${res.mode}]\n\n${res.explanation}` : res.error;
  });
  document.getElementById("btn-explain-board").addEventListener("click", async () => {
    const box = document.getElementById("explain-output");
    box.textContent = "Reading board and explaining…";
    const res = await api("/api/ai/explain", "POST", { from_canvas: true });
    box.textContent = res.ok ? `${res.summary} [${res.mode}]\n\n${res.explanation}` : res.error;
  });

  // Math Solver & Calculator
  async function solveMath(expr, fromCanvas = false) {
    const box = document.getElementById("math-steps-box");
    box.textContent = "Solving…";
    const res = await api("/api/ai/math", "POST", { expression: expr, from_canvas: fromCanvas });
    if (!res.ok) {
      box.textContent = res.error || "Unable to solve.";
      return;
    }
    box.textContent = [
      `Result: ${res.result}`,
      res.numeric && res.numeric.length ? `Numeric: ${Array.isArray(res.numeric) ? res.numeric.join(", ") : res.numeric}` : "",
      "",
      "Steps:",
      ...(res.steps || []).map((s, i) => `${i + 1}. ${s}`),
    ].filter(Boolean).join("\n");
  }
  document.getElementById("btn-solve-math").addEventListener("click", () => solveMath(document.getElementById("math-input").value));
  document.getElementById("btn-solve-board-math").addEventListener("click", () => solveMath("", true));

  const calcDisplay = document.getElementById("calc-display");
  document.querySelectorAll(".calc-key").forEach((b) => {
    b.addEventListener("click", () => { calcDisplay.value += b.dataset.k; });
  });
  document.getElementById("btn-calc-clear").addEventListener("click", () => {
    calcDisplay.value = "";
    document.getElementById("calc-result").textContent = "Ready";
  });
  document.getElementById("btn-calc-eval").addEventListener("click", async () => {
    const res = await api("/api/ai/math", "POST", { expression: calcDisplay.value });
    document.getElementById("calc-result").textContent = res.ok
      ? `= ${res.result}${res.numeric ? `  (≈ ${res.numeric})` : ""}`
      : res.error;
  });

  // Diagrams & Circuits
  async function generateDiagram(type, prompt) {
    const box = document.getElementById("diagram-result");
    const cBox = document.getElementById("circuit-components-box");
    box.textContent = "Generating diagram onto whiteboard…";
    const res = await api("/api/ai/diagram", "POST", { type, prompt, apply_to_canvas: true });
    if (res.ok) {
      box.textContent = `Generated ${res.diagram_type} (${res.strokes.length} elements) on Smart Wall.`;
      if (res.components) {
        cBox.textContent = `Components:\n• ${res.components.join("\n• ")}\n\nAnalysis:\n${res.analysis}`;
      }
    } else {
      box.textContent = res.error || "Failed";
    }
  }
  document.getElementById("btn-generate-diagram").addEventListener("click", () => {
    generateDiagram(document.getElementById("diagram-type").value, document.getElementById("diagram-prompt").value);
  });
  document.querySelectorAll(".circuit-preset").forEach((b) => {
    b.addEventListener("click", () => generateDiagram("circuit", b.dataset.prompt));
  });

  // Voice Commands
  const voice = new window.VoiceCommander(
    async (cmd) => {
      if (cmd.action === "color") {
        appState.pen_color = cmd.value;
        syncToolUI();
        await api("/api/draw/tools", "POST", { pen_color: cmd.value });
      } else if (cmd.action === "brush_delta") {
        const next = Math.max(2, Math.min(36, appState.brush_size + cmd.value));
        appState.brush_size = next;
        syncToolUI();
        await api("/api/draw/tools", "POST", { brush_size: next });
      } else if (cmd.action === "eraser") {
        setMouseTool("eraser");
      } else if (cmd.action === "clear") {
        await api("/api/draw/clear", "POST");
      } else if (cmd.action === "undo") {
        await api("/api/draw/undo", "POST");
      } else if (cmd.action === "redo") {
        await api("/api/draw/redo", "POST");
      } else if (cmd.action === "save_notes") {
        await api("/api/notes/save", "POST", {});
        showSwipeToast("Notes Saved");
      } else if (cmd.action === "projector") {
        launchProjector();
      } else if (cmd.action === "presentation") {
        await api("/api/slides/mode", "POST", { enabled: true });
        navigateTo("presentation");
      } else if (cmd.action === "mindmap") {
        await generateDiagram("mindmap", cmd.value);
        navigateTo("canvas");
      } else if (cmd.action === "solve") {
        navigateTo("math");
        await solveMath("", true);
      }
    },
    (st) => {
      const pill = document.getElementById("voice-status-pill");
      const msg = document.getElementById("voice-status-msg");
      const topBtn = document.getElementById("btn-voice-toggle");
      const dashVoice = document.getElementById("dash-voice-status");
      if (st.state === "listening") {
        pill.textContent = "Listening"; pill.className = "pill pill-ok";
        topBtn.textContent = "🎙️ Voice: On";
      } else if (st.state === "error" || st.state === "unsupported") {
        pill.textContent = st.state; pill.className = "pill pill-warn";
        topBtn.textContent = "🎙️ Voice: Off";
      } else {
        pill.textContent = "Stopped"; pill.className = "pill pill-muted";
        topBtn.textContent = "🎙️ Voice: Off";
      }
      if (st.message) { msg.textContent = st.message; dashVoice.textContent = st.message; }
      if (st.transcript) msg.textContent = `Heard: "${st.transcript}"`;
    }
  );
  document.getElementById("voice-lang-select").addEventListener("change", (e) => voice.setLanguage(e.target.value));
  document.getElementById("btn-voice-start").addEventListener("click", () => voice.start());
  document.getElementById("btn-voice-stop").addEventListener("click", () => voice.stop());
  document.getElementById("btn-voice-toggle").addEventListener("click", () => {
    if (voice.listening) voice.stop();
    else voice.start();
  });
  document.querySelectorAll(".voice-sim").forEach((b) => {
    b.addEventListener("click", () => voice.dispatchTranscript(b.dataset.cmd));
  });

  // -------------------------------------------------------------------------
  // Collaboration Workspace (Real WebSockets)
  // -------------------------------------------------------------------------
  const collabCanvas = document.getElementById("collab-canvas");
  const collabCtx = collabCanvas.getContext("2d");
  let collabWs = null;
  let collabRoom = null;
  let collabPid = null;
  let collabParticipant = null;
  let collabStrokes = [];
  let collabDrawing = false;
  let collabActiveStroke = null;

  function redrawCollab() {
    collabCtx.clearRect(0, 0, collabCanvas.width, collabCanvas.height);
    for (const s of collabStrokes) {
      const pts = s.points || [];
      if (!pts.length) continue;
      collabCtx.save();
      collabCtx.strokeStyle = s.color || "#38bdf8";
      collabCtx.lineWidth = s.size || 4;
      collabCtx.lineCap = "round";
      collabCtx.lineJoin = "round";
      collabCtx.beginPath();
      collabCtx.moveTo(pts[0].x * collabCanvas.width, pts[0].y * collabCanvas.height);
      for (let i = 1; i < pts.length; i++) {
        collabCtx.lineTo(pts[i].x * collabCanvas.width, pts[i].y * collabCanvas.height);
      }
      collabCtx.stroke();
      collabCtx.restore();
    }
  }

  function renderCollabRoom(room) {
    collabRoom = room;
    if (!room) return;
    document.getElementById("collab-code-badge").textContent = `Room: ${room.code}`;
    document.getElementById("collab-allow-guests").checked = Boolean(room.allow_guest_draw);
    document.getElementById("collab-room-info").textContent =
      `Room ${room.code} • Host: ${room.host_name} • Guest Drawing: ${room.allow_guest_draw ? "Allowed" : "Locked"}`;
    const list = document.getElementById("collab-participants");
    list.innerHTML = "";
    (room.participants || []).forEach((p) => {
      const row = document.createElement("div");
      row.className = "layer-item";
      row.innerHTML = `<span><span style="color:${p.color}">●</span> ${p.name} ${p.is_host ? "(Host)" : ""}</span>
        <span class="pill ${p.connected ? "pill-ok" : "pill-muted"}">${p.connected ? "Online" : "Offline"}</span>`;
      list.appendChild(row);
    });
  }

  function openCollabSocket(code, pid) {
    if (collabWs) collabWs.close();
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}/ws/collab/${encodeURIComponent(code)}?pid=${encodeURIComponent(pid)}`;
    collabWs = new WebSocket(url);

    const wsPill = document.getElementById("collab-ws-pill");
    collabWs.onopen = () => { wsPill.textContent = "Connected"; wsPill.className = "pill pill-ok"; };
    collabWs.onclose = () => { wsPill.textContent = "Disconnected"; wsPill.className = "pill pill-warn"; };
    collabWs.onmessage = (evt) => {
      const msg = JSON.parse(evt.data);
      if (msg.type === "room_init") {
        collabStrokes = msg.strokes || [];
        renderCollabRoom(msg.room);
        redrawCollab();
      } else if (msg.type === "room_update") {
        renderCollabRoom(msg.room);
      } else if (msg.type === "stroke_start") {
        collabStrokes.push(msg.stroke);
        redrawCollab();
      } else if (msg.type === "stroke_point") {
        const s = collabStrokes.find((item) => item.id === msg.stroke_id);
        if (s) { s.points.push(msg.point); redrawCollab(); }
      } else if (msg.type === "room_clear") {
        collabStrokes = [];
        redrawCollab();
      } else if (msg.type === "room_sync") {
        collabStrokes = msg.strokes || [];
        redrawCollab();
      } else if (msg.type === "permission_denied") {
        document.getElementById("collab-room-info").textContent = msg.message;
      }
    };
  }

  document.getElementById("btn-collab-create").addEventListener("click", async () => {
    const name = document.getElementById("collab-name").value.trim() || "Host";
    const res = await api("/api/collab/create", "POST", { host_name: name });
    if (res.ok) {
      collabParticipant = res.participant;
      collabPid = res.participant.id;
      document.getElementById("collab-join-code").value = res.room.code;
      renderCollabRoom(res.room);
      openCollabSocket(res.room.code, collabPid);
    }
  });

  document.getElementById("btn-collab-join").addEventListener("click", async () => {
    const code = document.getElementById("collab-join-code").value.trim().toUpperCase();
    const name = document.getElementById("collab-name").value.trim() || "Guest";
    const res = await api("/api/collab/join", "POST", { code, name });
    if (!res.ok) {
      document.getElementById("collab-room-info").textContent = res.error;
      return;
    }
    collabParticipant = res.participant;
    collabPid = res.participant.id;
    renderCollabRoom(res.room);
    openCollabSocket(res.room.code, collabPid);
  });

  document.getElementById("collab-allow-guests").addEventListener("change", (e) => {
    if (!collabRoom || !collabWs) return;
    collabWs.send(JSON.stringify({ type: "access_control", allow_guest_draw: e.target.checked }));
  });
  document.getElementById("btn-collab-clear").addEventListener("click", () => collabWs?.send(JSON.stringify({ type: "clear" })));
  document.getElementById("btn-collab-undo").addEventListener("click", () => collabWs?.send(JSON.stringify({ type: "undo" })));

  collabCanvas.addEventListener("mousedown", (e) => {
    if (!collabWs || collabWs.readyState !== 1) return;
    const r = collabCanvas.getBoundingClientRect();
    const pt = { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
    collabDrawing = true;
    const stroke = {
      id: `c-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
      color: collabParticipant?.color || "#38bdf8",
      size: 4,
      points: [pt],
    };
    collabActiveStroke = stroke;
    collabStrokes.push(stroke);
    redrawCollab();
    collabWs.send(JSON.stringify({ type: "stroke_start", stroke }));
  });
  collabCanvas.addEventListener("mousemove", (e) => {
    if (!collabDrawing || !collabActiveStroke || !collabWs) return;
    const r = collabCanvas.getBoundingClientRect();
    const pt = { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
    collabActiveStroke.points.push(pt);
    redrawCollab();
    collabWs.send(JSON.stringify({ type: "stroke_point", stroke_id: collabActiveStroke.id, point: pt }));
  });
  window.addEventListener("mouseup", () => {
    if (collabDrawing && collabActiveStroke && collabWs) {
      collabWs.send(JSON.stringify({ type: "stroke_end", stroke_id: collabActiveStroke.id }));
    }
    collabDrawing = false;
    collabActiveStroke = null;
  });

  // -------------------------------------------------------------------------
  // Session Recording & Playback
  // -------------------------------------------------------------------------
  const recPlayCanvas = document.getElementById("rec-playback-canvas");
  const recPlayBoard = new window.AirWriteCanvas(recPlayCanvas, document.createElement("canvas"), null);
  let loadedRecording = null;
  let playTimer = null;

  function applyRecordingStatus(rec) {
    if (!rec) return;
    const pill = document.getElementById("rec-status-pill");
    const topRec = document.getElementById("rec-indicator");
    pill.textContent = rec.status;
    pill.className = rec.status === "recording" ? "pill pill-warn" : (rec.status === "paused" ? "pill pill-accent" : "pill pill-muted");
    topRec.classList.toggle("hidden", rec.status === "idle");
    document.getElementById("rec-live-info").textContent =
      `Status: ${rec.status} • Events: ${rec.event_count} • Elapsed: ${(rec.duration_ms / 1000).toFixed(1)}s`;
  }

  async function refreshRecordings() {
    const res = await api("/api/recording/status");
    applyRecordingStatus(res.recording);
    const list = document.getElementById("recordings-list");
    list.innerHTML = "";
    (res.recordings || []).forEach((r) => {
      const card = document.createElement("div");
      card.className = "note-card";
      card.innerHTML = `
        <div class="note-title">${r.title}</div>
        <div class="note-meta">${(r.duration_ms / 1000).toFixed(1)}s • ${r.event_count} events</div>
        <button class="btn btn-xs btn-primary">Load Replay</button>
      `;
      card.querySelector("button").addEventListener("click", async () => {
        const data = await api(`/api/recording/${encodeURIComponent(r.session_uid)}`);
        if (data.ok) {
          loadedRecording = data.session;
          renderPlaybackAt(100);
          document.getElementById("rec-timeline-slider").value = "100";
        }
      });
      list.appendChild(card);
    });
  }

  function renderPlaybackAt(pct) {
    if (!loadedRecording) return;
    const totalMs = Math.max(1, loadedRecording.duration_ms || 1);
    const cutoff = (pct / 100) * totalMs;
    document.getElementById("rec-time-label").textContent = `${(cutoff / 1000).toFixed(1)}s`;
    recPlayBoard.loadState(loadedRecording.initial_state || { strokes: [] });
    for (const ev of loadedRecording.events || []) {
      if (ev.t_ms > cutoff) break;
      if (ev.type === "stroke_start") recPlayBoard.beginStroke(ev.data.stroke);
      else if (ev.type === "stroke_point") recPlayBoard.appendPoint(ev.data.stroke_id, ev.data.point);
      else if (ev.type === "stroke_end") recPlayBoard.endStroke(ev.data.stroke_id);
      else if (ev.type === "state_sync") recPlayBoard.loadState(ev.data);
    }
  }

  document.getElementById("btn-rec-start").addEventListener("click", async () => {
    const res = await api("/api/recording/start", "POST", { title: document.getElementById("rec-title-input").value.trim() });
    applyRecordingStatus(res.recording);
  });
  document.getElementById("btn-rec-pause").addEventListener("click", async () => applyRecordingStatus(await api("/api/recording/pause", "POST")));
  document.getElementById("btn-rec-resume").addEventListener("click", async () => applyRecordingStatus(await api("/api/recording/resume", "POST")));
  document.getElementById("btn-rec-stop").addEventListener("click", async () => {
    const res = await api("/api/recording/stop", "POST");
    applyRecordingStatus(res.recording);
    refreshRecordings();
  });
  document.getElementById("rec-timeline-slider").addEventListener("input", (e) => renderPlaybackAt(Number(e.target.value)));
  document.getElementById("btn-play-rec").addEventListener("click", () => {
    if (!loadedRecording) return;
    clearInterval(playTimer);
    let pct = 0;
    playTimer = setInterval(() => {
      pct += 2;
      document.getElementById("rec-timeline-slider").value = String(pct);
      renderPlaybackAt(pct);
      if (pct >= 100) clearInterval(playTimer);
    }, 60);
  });
  document.getElementById("btn-stop-play").addEventListener("click", () => clearInterval(playTimer));

  // -------------------------------------------------------------------------
  // Calibration Wizard
  // -------------------------------------------------------------------------
  async function refreshCameraList() {
    const sel = document.getElementById("cal-camera-select");
    sel.innerHTML = `<option value="0">Scanning…</option>`;
    const res = await api("/api/camera/list");
    sel.innerHTML = "";
    const cams = res.cameras || [];
    if (!cams.length) sel.innerHTML = `<option value="0">Camera 0 (Default)</option>`;
    else cams.forEach((c) => {
      const opt = document.createElement("option");
      opt.value = c.index; opt.textContent = c.label;
      sel.appendChild(opt);
    });
    if (calibrationCfg) sel.value = String(calibrationCfg.camera_index);
  }

  function applyCalibrationUI(cfg) {
    calibrationCfg = cfg;
    document.getElementById("cal-mirror-x").checked = Boolean(cfg.mirror_x);
    document.getElementById("cal-display-target").value = cfg.display_target || "projector";
    document.getElementById("cal-perspective-enabled").checked = Boolean(cfg.perspective_enabled);
    document.getElementById("roi-xmin").value = Math.round(cfg.roi.x_min * 100);
    document.getElementById("roi-xmax").value = Math.round(cfg.roi.x_max * 100);
    document.getElementById("roi-ymin").value = Math.round(cfg.roi.y_min * 100);
    document.getElementById("roi-ymax").value = Math.round(cfg.roi.y_max * 100);
    document.getElementById("roi-xmin-val").textContent = `${Math.round(cfg.roi.x_min * 100)}%`;
    document.getElementById("roi-xmax-val").textContent = `${Math.round(cfg.roi.x_max * 100)}%`;
    document.getElementById("roi-ymin-val").textContent = `${Math.round(cfg.roi.y_min * 100)}%`;
    document.getElementById("roi-ymax-val").textContent = `${Math.round(cfg.roi.y_max * 100)}%`;
    document.getElementById("cal-sensitivity").value = Math.round(cfg.sensitivity * 100);
    document.getElementById("cal-sens-val").textContent = `${cfg.sensitivity.toFixed(2)}x`;
    document.getElementById("cal-smoothing").value = Math.round(cfg.smoothing * 100);
    document.getElementById("cal-smooth-val").textContent = `${Math.round(cfg.smoothing * 100)}%`;
    renderCalibrationOverlay();
  }

  async function pushCalibration(persist = false) {
    const patch = {
      camera_index: parseInt(document.getElementById("cal-camera-select").value || "0", 10),
      mirror_x: document.getElementById("cal-mirror-x").checked,
      display_target: document.getElementById("cal-display-target").value,
      projector_monitor_index: parseInt(document.getElementById("cal-monitor-select").value || "1", 10),
      perspective_enabled: document.getElementById("cal-perspective-enabled").checked,
      perspective_points: calibrationCfg?.perspective_points,
      roi: {
        x_min: parseInt(document.getElementById("roi-xmin").value, 10) / 100,
        x_max: parseInt(document.getElementById("roi-xmax").value, 10) / 100,
        y_min: parseInt(document.getElementById("roi-ymin").value, 10) / 100,
        y_max: parseInt(document.getElementById("roi-ymax").value, 10) / 100,
      },
      sensitivity: parseInt(document.getElementById("cal-sensitivity").value, 10) / 100,
      smoothing: parseInt(document.getElementById("cal-smoothing").value, 10) / 100,
      persist,
    };
    const res = await api("/api/calibration", "POST", patch);
    if (res.calibration) applyCalibrationUI(res.calibration);
    if (persist) {
      const msg = document.getElementById("cal-save-msg");
      msg.textContent = "Saved to calibration_config.json";
      setTimeout(() => { msg.textContent = ""; }, 2200);
    }
  }

  ["roi-xmin", "roi-xmax", "roi-ymin", "roi-ymax", "cal-sensitivity", "cal-smoothing",
    "cal-mirror-x", "cal-display-target", "cal-monitor-select", "cal-perspective-enabled"].forEach((id) => {
    document.getElementById(id).addEventListener("input", () => pushCalibration(false));
  });
  document.getElementById("btn-cal-save").addEventListener("click", () => pushCalibration(true));
  document.getElementById("btn-cal-save-main").addEventListener("click", () => pushCalibration(true));
  document.getElementById("btn-cal-reset").addEventListener("click", async () => {
    const res = await api("/api/calibration/reset", "POST");
    if (res.calibration) applyCalibrationUI(res.calibration);
  });
  document.getElementById("btn-cal-refresh-cams").addEventListener("click", refreshCameraList);
  document.getElementById("btn-cal-start-cam").addEventListener("click", async () => {
    const camIdx = parseInt(document.getElementById("cal-camera-select").value || "0", 10);
    const res = await api("/api/camera/switch", "POST", { camera_index: camIdx });
    if (res.status) applyTracking(res.status);
    if (!res.status?.camera_active) pollCameraReady();
  });

  function renderCalibrationOverlay() {
    if (!calOverlay || !calibrationCfg) return;
    const ctx = calOverlay.getContext("2d");
    const w = calOverlay.width, h = calOverlay.height;
    ctx.clearRect(0, 0, w, h);
    if (calibrationCfg.perspective_enabled) {
      const pts = calibrationCfg.perspective_points || [];
      if (pts.length === 4) {
        ctx.strokeStyle = "#38bdf8"; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(pts[0][0] * w, pts[0][1] * h);
        for (let i = 1; i < 4; i++) ctx.lineTo(pts[i][0] * w, pts[i][1] * h);
        ctx.closePath(); ctx.stroke();
        pts.forEach((p, idx) => {
          ctx.beginPath(); ctx.arc(p[0] * w, p[1] * h, 8, 0, Math.PI * 2);
          ctx.fillStyle = "#38bdf8"; ctx.fill();
          ctx.fillStyle = "#060b16"; ctx.font = "bold 10px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
          ctx.fillText(String(idx + 1), p[0] * w, p[1] * h);
        });
      }
    } else {
      const r = calibrationCfg.roi;
      ctx.strokeStyle = "rgba(56, 189, 248, 0.9)"; ctx.lineWidth = 2; ctx.setLineDash([6, 4]);
      ctx.strokeRect(r.x_min * w, r.y_min * h, (r.x_max - r.x_min) * w, (r.y_max - r.y_min) * h);
      ctx.setLineDash([]);
    }
  }

  calOverlay.addEventListener("mousedown", (e) => {
    if (!calibrationCfg?.perspective_enabled) return;
    const rect = calOverlay.getBoundingClientRect();
    const nx = (e.clientX - rect.left) / rect.width, ny = (e.clientY - rect.top) / rect.height;
    let best = -1, bestDist = 0.06;
    (calibrationCfg.perspective_points || []).forEach((p, idx) => {
      const d = Math.hypot(p[0] - nx, p[1] - ny);
      if (d < bestDist) { bestDist = d; best = idx; }
    });
    draggingCornerIdx = best;
  });
  window.addEventListener("mousemove", (e) => {
    if (draggingCornerIdx < 0 || !calibrationCfg) return;
    const rect = calOverlay.getBoundingClientRect();
    calibrationCfg.perspective_points[draggingCornerIdx] = [
      Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)),
      Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height)),
    ];
    renderCalibrationOverlay();
  });
  window.addEventListener("mouseup", () => {
    if (draggingCornerIdx >= 0) { draggingCornerIdx = -1; pushCalibration(false); }
  });

  function drawCalibrationTestPoint(pointer, gesture) {
    if (!calTestPad || !pointer) return;
    const ctx = calTestPad.getContext("2d");
    const px = pointer.x * calTestPad.width, py = pointer.y * calTestPad.height;
    if (calPrevPt) {
      ctx.beginPath(); ctx.moveTo(calPrevPt.x, calPrevPt.y); ctx.lineTo(px, py);
      ctx.strokeStyle = gesture === "DRAW" ? "#34d399" : "#38bdf8";
      ctx.lineWidth = gesture === "DRAW" ? 3 : 1.5;
      ctx.stroke();
    }
    calPrevPt = { x: px, y: py };
  }
  document.getElementById("btn-cal-clear-test").addEventListener("click", () => {
    calTestPad.getContext("2d").clearRect(0, 0, calTestPad.width, calTestPad.height);
    calPrevPt = null;
  });

  // -------------------------------------------------------------------------
  // Notes, Settings, Gestures & User Profile
  // -------------------------------------------------------------------------
  async function refreshNotesList() {
    const res = await api("/api/notes");
    const container = document.getElementById("notes-list");
    container.innerHTML = "";
    const notes = res.notes || [];
    if (!notes.length) {
      container.innerHTML = `<p class="muted">No saved notes yet.</p>`;
      return;
    }
    notes.forEach((n) => {
      const card = document.createElement("div");
      card.className = "note-card";
      card.innerHTML = `
        <div class="note-title">${n.filename}</div>
        <div class="note-meta">${n.type.toUpperCase()} • ${(n.size_bytes / 1024).toFixed(1)} KB • ${n.modified}</div>
        <div class="note-actions">
          <a class="btn btn-xs btn-secondary" href="/api/notes/download/${encodeURIComponent(n.filename)}" download>Download</a>
          ${n.type === "json" ? `<button class="btn btn-xs btn-primary btn-load">Load</button>` : ""}
          <button class="btn btn-xs btn-danger-ghost btn-del">Delete</button>
        </div>`;
      card.querySelector(".btn-load")?.addEventListener("click", async () => {
        await api("/api/notes/load", "POST", { filename: n.filename });
        navigateTo("canvas");
      });
      card.querySelector(".btn-del").addEventListener("click", async () => {
        await api(`/api/notes/${encodeURIComponent(n.filename)}`, "DELETE");
        refreshNotesList();
      });
      container.appendChild(card);
    });
  }

  async function refreshDashboardRecents() {
    const [notesRes, recRes] = await Promise.all([api("/api/notes"), api("/api/recording/status")]);
    const el = document.getElementById("dash-recent-list");
    const notes = (notesRes.notes || []).slice(0, 4);
    const recs = (recRes.recordings || []).slice(0, 3);
    if (!notes.length && !recs.length) {
      el.textContent = "No saved notes or recordings yet. Open Air Writing Studio to create one!";
      return;
    }
    el.innerHTML = [
      ...notes.map((n) => `<div>📄 ${n.filename} (${n.modified})</div>`),
      ...recs.map((r) => `<div>⏺️ ${r.title} (${(r.duration_ms / 1000).toFixed(1)}s)</div>`),
    ].join("");
  }

  document.getElementById("btn-save-note-bundle").addEventListener("click", async () => {
    await api("/api/notes/save", "POST", { title: document.getElementById("save-note-title").value.trim() || null });
    document.getElementById("save-note-title").value = "";
    refreshNotesList();
  });
  document.getElementById("btn-restore-autosave").addEventListener("click", async () => {
    const res = await api("/api/draw/autosave/restore", "POST");
    if (res.ok) navigateTo("canvas");
  });
  document.getElementById("btn-notes-refresh").addEventListener("click", refreshNotesList);

  function applySettingsUI(s) {
    appSettings = s;
    if (!s) return;
    document.getElementById("set-workspace-mode").value = s.workspace_mode || "studio";
    document.getElementById("set-autosave").checked = Boolean(s.autosave_enabled);
    document.getElementById("set-ai-provider").value = s.ai_provider || "local";
    if (s.gesture_shortcuts) {
      document.getElementById("shortcut-three-fingers").value = s.gesture_shortcuts.THREE_FINGERS || "undo";
      document.getElementById("shortcut-rock-on").value = s.gesture_shortcuts.ROCK_ON || "toggle_theme";
    }
  }

  document.getElementById("btn-save-gestures").addEventListener("click", async () => {
    await api("/api/settings", "POST", {
      gesture_shortcuts: {
        THREE_FINGERS: document.getElementById("shortcut-three-fingers").value,
        ROCK_ON: document.getElementById("shortcut-rock-on").value,
      },
    });
    showSwipeToast("Gesture Shortcuts Saved");
  });

  document.getElementById("btn-save-app-settings").addEventListener("click", async () => {
    const payload = {
      workspace_mode: document.getElementById("set-workspace-mode").value,
      autosave_enabled: document.getElementById("set-autosave").checked,
      ai_provider: document.getElementById("set-ai-provider").value,
    };
    const key = document.getElementById("set-ai-key").value.trim();
    if (key) payload.ai_api_key = key;
    const res = await api("/api/settings", "POST", payload);
    if (res.ok) {
      document.getElementById("settings-save-msg").textContent = "Settings saved.";
      setTimeout(() => { document.getElementById("settings-save-msg").textContent = ""; }, 2000);
    }
  });

  // Profile / Auth
  function applyUserUI(user) {
    const badge = document.getElementById("sidebar-user-badge");
    const signed = document.getElementById("profile-signed-in");
    const forms = document.getElementById("profile-auth-forms");
    if (user) {
      badge.textContent = user.username; badge.className = "pill pill-ok";
      signed.classList.remove("hidden"); forms.classList.add("hidden");
      document.getElementById("prof-name").textContent = user.display_name;
      document.getElementById("prof-role").textContent = user.role;
      document.getElementById("prof-email").textContent = user.email;
    } else {
      badge.textContent = "Guest"; badge.className = "pill pill-muted";
      signed.classList.add("hidden"); forms.classList.remove("hidden");
    }
  }

  document.getElementById("btn-register").addEventListener("click", async () => {
    const res = await api("/api/auth/register", "POST", {
      username: document.getElementById("reg-username").value,
      email: document.getElementById("reg-email").value,
      password: document.getElementById("reg-pass").value,
      role: document.getElementById("reg-role").value,
    });
    document.getElementById("auth-msg").textContent = res.ok ? "Registered and signed in!" : res.error;
    if (res.ok) applyUserUI(res.user);
  });

  document.getElementById("btn-login").addEventListener("click", async () => {
    const res = await api("/api/auth/login", "POST", {
      identifier: document.getElementById("login-ident").value,
      password: document.getElementById("login-pass").value,
    });
    document.getElementById("auth-msg").textContent = res.ok ? "Signed in!" : res.error;
    if (res.ok) applyUserUI(res.user);
  });

  document.getElementById("btn-logout").addEventListener("click", async () => {
    await api("/api/auth/logout", "POST");
    applyUserUI(null);
  });

  // Boot
  connectSync();
})();
