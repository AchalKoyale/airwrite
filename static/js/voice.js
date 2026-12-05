/**
 * Browser Web Speech API Voice Command Engine for AIRWRITE.
 * Supports English and Hindi commands where supported by the browser,
 * with explicit microphone status, permission handling, and button fallbacks.
 */
(function (global) {
  "use strict";

  class VoiceCommander {
    constructor(onCommand, onStatus) {
      this.onCommand = onCommand;
      this.onStatus = onStatus;
      this.SpeechRecognition = global.SpeechRecognition || global.webkitSpeechRecognition || null;
      this.recognition = null;
      this.listening = false;
      this.language = "en-US";
    }

    isSupported() {
      return Boolean(this.SpeechRecognition);
    }

    setLanguage(lang) {
      this.language = lang || "en-US";
      if (this.recognition) {
        this.recognition.lang = this.language;
      }
    }

    start() {
      if (!this.isSupported()) {
        this.onStatus({ state: "unsupported", message: "Web Speech API not supported in this browser. Use command buttons or keyboard shortcuts." });
        return;
      }
      if (this.listening) return;

      this.recognition = new this.SpeechRecognition();
      this.recognition.continuous = true;
      this.recognition.interimResults = false;
      this.recognition.lang = this.language;

      this.recognition.onstart = () => {
        this.listening = true;
        this.onStatus({ state: "listening", message: `Listening (${this.language})…` });
      };

      this.recognition.onerror = (evt) => {
        this.listening = false;
        const err = evt.error === "not-allowed"
          ? "Microphone permission denied. Allow mic access or use button/keyboard shortcuts."
          : `Voice error: ${evt.error}`;
        this.onStatus({ state: "error", message: err });
      };

      this.recognition.onend = () => {
        this.listening = false;
        this.onStatus({ state: "stopped", message: "Microphone stopped" });
      };

      this.recognition.onresult = (evt) => {
        const last = evt.results[evt.results.length - 1];
        if (!last || !last[0]) return;
        const transcript = last[0].transcript.trim();
        this.onStatus({ state: "listening", transcript });
        this.dispatchTranscript(transcript);
      };

      try {
        this.recognition.start();
      } catch (e) {
        this.onStatus({ state: "error", message: String(e) });
      }
    }

    stop() {
      if (this.recognition && this.listening) {
        this.recognition.stop();
      }
      this.listening = false;
    }

    dispatchTranscript(raw) {
      const text = (raw || "").toLowerCase();
      if (!text) return;

      // Color commands (English + Hindi basics)
      const colors = {
        red: "#fb7185", lal: "#fb7185", "लाल": "#fb7185",
        blue: "#38bdf8", neela: "#38bdf8", "नीला": "#38bdf8",
        green: "#34d399", hara: "#34d399", "हरा": "#34d399",
        yellow: "#fbbf24", peela: "#fbbf24", "पीला": "#fbbf24",
        white: "#f8fafc", safed: "#f8fafc", "सफेद": "#f8fafc",
        purple: "#a78bfa", violet: "#a78bfa",
      };
      for (const [k, hex] of Object.entries(colors)) {
        if (text.includes(k)) {
          this.onCommand({ action: "color", value: hex, transcript: raw });
          return;
        }
      }

      if (text.includes("increase brush") || text.includes("bigger brush") || text.includes("ब्रश बड़ा")) {
        this.onCommand({ action: "brush_delta", value: 4, transcript: raw });
      } else if (text.includes("decrease brush") || text.includes("smaller brush")) {
        this.onCommand({ action: "brush_delta", value: -4, transcript: raw });
      } else if (text.includes("clear board") || text.includes("clear canvas") || text.includes("साफ करो")) {
        this.onCommand({ action: "clear", transcript: raw });
      } else if (text.includes("erase") || text.includes("eraser") || text.includes("मिटाओ")) {
        this.onCommand({ action: "eraser", transcript: raw });
      } else if (text.includes("save note") || text.includes("save board") || text.includes("सेव")) {
        this.onCommand({ action: "save_notes", transcript: raw });
      } else if (text.includes("projector")) {
        this.onCommand({ action: "projector", transcript: raw });
      } else if (text.includes("presentation") || text.includes("start presentation")) {
        this.onCommand({ action: "presentation", transcript: raw });
      } else if (text.includes("mind map")) {
        const topic = raw.replace(/generate mind map( for| on)?/i, "").trim() || "Smart Wall Ideas";
        this.onCommand({ action: "mindmap", value: topic, transcript: raw });
      } else if (text.includes("solve") || text.includes("equation") || text.includes("हल करो")) {
        this.onCommand({ action: "solve", transcript: raw });
      } else if (text.includes("undo")) {
        this.onCommand({ action: "undo", transcript: raw });
      } else if (text.includes("redo")) {
        this.onCommand({ action: "redo", transcript: raw });
      }
    }
  }

  global.VoiceCommander = VoiceCommander;
})(window);
