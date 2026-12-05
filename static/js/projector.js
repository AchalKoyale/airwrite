/**
 * Clean Fullscreen Projector Wall Controller for AIRWRITE (/projector).
 * Uses WebSocket (/ws/sync) with SSE + BroadcastChannel fallback so it never
 * exhausts browser HTTP/1.1 connection limits.
 */
(function () {
  "use strict";

  const inkCanvas = document.getElementById("proj-ink-canvas");
  const ptrCanvas = document.getElementById("proj-pointer-canvas");
  const stage = document.getElementById("projector-stage");
  const hud = document.getElementById("proj-hud");
  const slideBadge = document.getElementById("proj-slide-badge");
  const btnFullscreen = document.getElementById("btn-proj-fullscreen");

  const board = new window.AirWriteCanvas(inkCanvas, ptrCanvas, stage);
  const clientId = `proj-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
  const bc = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("airwrite_bus") : null;

  let localMeta = {
    pen_color: "#38bdf8",
    brush_size: 6,
    eraser_size: 34,
  };

  function connectSync() {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/ws/sync?role=projector&client_id=${encodeURIComponent(clientId)}`;
    let ws;
    try {
      ws = new WebSocket(wsUrl);
    } catch (e) {
      connectSSEFallback();
      return;
    }

    let opened = false;
    ws.onopen = () => { opened = true; };
    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type && msg.type !== "ping") handleEvent(msg.type, msg.data);
      } catch (e) {
        console.error("Projector WS error", e);
      }
    };
    ws.onclose = () => {
      if (!opened) connectSSEFallback();
      else setTimeout(connectSync, 1500);
    };
  }

  function connectSSEFallback() {
    fetch("/api/state").then((r) => r.json()).then((data) => {
      if (data.state) applyState(data.state);
    }).catch(() => {});
  }

  if (bc) {
    bc.onmessage = (evt) => {
      const msg = evt.data;
      if (msg && msg.type) handleEvent(msg.type, msg.data);
    };
  }

  function handleEvent(type, data) {
    if (type === "init") {
      applyState(data.state);
      if (data.tracking) applyTracking(data.tracking);
    } else if (type === "state_sync") {
      applyState(data);
    } else if (type === "stroke_start") {
      if (data.stroke) board.beginStroke(data.stroke);
    } else if (type === "stroke_point") {
      board.appendPoint(data.stroke_id, data.point);
    } else if (type === "stroke_end") {
      board.endStroke(data.stroke_id);
    } else if (type === "tools_update") {
      localMeta = { ...localMeta, ...data };
    } else if (type === "tracking") {
      applyTracking(data);
    } else if (type === "pointer") {
      if (data.active) {
        board.updatePointer(data, "POINTER", localMeta.brush_size, localMeta.pen_color, localMeta.eraser_size);
      } else {
        board.updatePointer(null);
      }
    }
  }

  function applyState(state) {
    if (!state) return;
    localMeta.pen_color = state.pen_color || localMeta.pen_color;
    localMeta.brush_size = state.brush_size || localMeta.brush_size;
    localMeta.eraser_size = state.eraser_size || localMeta.eraser_size;
    board.loadState(state);
    if (slideBadge) {
      slideBadge.textContent = `${(state.current_slide || 0) + 1} / ${state.total_slides || 1}`;
    }
  }

  function applyTracking(status) {
    if (status.hand_detected && status.pointer) {
      board.updatePointer(
        status.pointer,
        status.gesture,
        localMeta.brush_size,
        localMeta.pen_color,
        localMeta.eraser_size
      );
    } else {
      board.updatePointer(null);
    }
  }

  function toggleFullscreen() {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen?.().catch(() => {});
    } else {
      document.exitFullscreen?.().catch(() => {});
    }
  }

  btnFullscreen.addEventListener("click", toggleFullscreen);
  stage.addEventListener("dblclick", toggleFullscreen);
  window.addEventListener("keydown", (e) => {
    if (e.key === "f" || e.key === "F") toggleFullscreen();
  });

  let hideTimer = null;
  function pokeHud() {
    hud.classList.remove("idle-hidden");
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => hud.classList.add("idle-hidden"), 2500);
  }
  window.addEventListener("mousemove", pokeHud);
  pokeHud();

  connectSync();
})();
