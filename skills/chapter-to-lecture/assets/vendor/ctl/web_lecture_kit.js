/*!
 * chapter-to-lecture WebLectureKit (MIT License)
 * Deterministic pure-JS WebScene runtime: easings, scrubbable timelines,
 * audio cue/word sync, SFX & beat-offset collectors, seeded rough.js wrapper,
 * offline KaTeX helper, 2x rAF flush, and Seam B dual-mode widget registry.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory(root);
  } else {
    var api = factory(root);
    root.WebLectureKit = api;
    root.ctl = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : typeof window !== "undefined" ? window : this, function (g) {
  "use strict";

  var VERSION = "1.0.0";
  var DEFAULT_FPS = 30;
  var SFX_REFRACTORY_S = 0.45;
  var SFX_CUE_NAMES = Object.freeze([
    "whoosh_in",
    "whoosh_out",
    "tick_soft",
    "pop_reveal",
    "bloom_formula",
    "chime_ponder",
    "thud_alert",
    "lock_click",
  ]);
  var SFX_CUE_SET = {};
  for (var i = 0; i < SFX_CUE_NAMES.length; i++) {
    SFX_CUE_SET[SFX_CUE_NAMES[i]] = true;
  }
  var SFX_PRIORITY_SET = {
    chime_ponder: true,
    bloom_formula: true,
    thud_alert: true,
  };

  // Ensure Seam B globals exist cleanly without overwriting init-script payloads
  if (typeof g.__ctlMode === "undefined") {
    g.__ctlMode = "render";
  }
  if (typeof g.__ctlTokens === "undefined") {
    g.__ctlTokens = {};
  }
  if (typeof g.__ctlData === "undefined") {
    g.__ctlData = {};
  }
  if (typeof g.__ctlAnchors === "undefined") {
    g.__ctlAnchors = {};
  }

  // -------------------------------------------------------------------------
  // Deterministic Math & Easings (exact parity with lecture_kit.Ease)
  // -------------------------------------------------------------------------

  function clamp(v, lo, hi) {
    var n = Number(v);
    if (Number.isNaN(n)) return lo;
    return n < lo ? lo : n > hi ? hi : n;
  }

  function clamp01(t) {
    return clamp(t, 0, 1);
  }

  function lerp(a, b, u) {
    return a + (b - a) * u;
  }

  function invLerp(a, b, v) {
    if (b === a) return v >= b ? 1 : 0;
    return clamp01((v - a) / (b - a));
  }

  function smoothstep(edge0, edge1, x) {
    var u = invLerp(edge0, edge1, x);
    return u * u * (3 - 2 * u);
  }

  function roundN(val, digits) {
    var factor = Math.pow(10, digits);
    return Math.round(Number(val) * factor) / factor;
  }

  function linear(t) {
    return clamp01(t);
  }

  function outCubic(t) {
    var u = clamp01(t);
    var inv = 1 - u;
    return 1 - inv * inv * inv;
  }

  function inCubic(t) {
    var u = clamp01(t);
    return u * u * u;
  }

  function inOutCubic(t) {
    var u = clamp01(t);
    return u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2;
  }

  function outExpo(t) {
    var u = clamp01(t);
    return u >= 1 ? 1 : 1 - Math.pow(2, -10 * u);
  }

  function outBack(t) {
    var u = clamp01(t);
    if (u <= 0) return 0;
    if (u >= 1) return 1;
    // Exact c1=1.15 damped settle matching lecture_kit.Ease.out_back
    var c1 = 1.15;
    var c3 = c1 + 1.0;
    var d = u - 1.0;
    return 1.0 + c3 * d * d * d + c1 * d * d;
  }

  function snapEase(t) {
    var u = clamp01(t);
    var inv = 1 - u;
    return 1 - inv * inv * inv * inv;
  }

  var ease = Object.freeze({
    linear: linear,
    in_out_cubic: inOutCubic,
    out_cubic: outCubic,
    in_cubic: inCubic,
    out_expo: outExpo,
    out_back: outBack,
    snap: snapEase,
    inOutCubic: inOutCubic,
    outCubic: outCubic,
    inCubic: inCubic,
    outExpo: outExpo,
    outBack: outBack,
  });

  function resolveEase(easeSpec) {
    if (typeof easeSpec === "function") return easeSpec;
    if (typeof easeSpec === "string" && Object.prototype.hasOwnProperty.call(ease, easeSpec)) {
      return ease[easeSpec];
    }
    return linear;
  }

  function progress(t, startS, endS, easeSpec) {
    var s = Number(startS);
    var e = Number(endS);
    var cur = Number(t);
    if (cur <= s) return 0;
    if (cur >= e || e <= s) return 1;
    var raw = (cur - s) / (e - s);
    return resolveEase(easeSpec)(raw);
  }

  function segment(t, startS, durationS, easeSpec) {
    var dur = Math.max(0, Number(durationS));
    return progress(t, startS, Number(startS) + dur, easeSpec || "out_cubic");
  }

  // Deterministic 32-bit PRNG (Mulberry32) for procedural visuals without non-deterministic RNG
  function mulberry32(seed) {
    var a = (Number(seed) || 1) | 0;
    return function nextFloat() {
      a = (a + 0x6d2b79f5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  // Pure stateless scrubbable timeline (zero wall-clock timers)
  function createTimeline(initialTracks) {
    var tracks = [];
    var tl = {
      tracks: tracks,
      add: function (track) {
        if (!track || typeof track.onUpdate !== "function") {
          throw new Error("Timeline track requires an onUpdate(easedP, t, rawP) function");
        }
        var start = Number(track.start || 0);
        var end =
          typeof track.end === "number"
            ? Number(track.end)
            : start + Math.max(0, Number(track.duration || 0));
        tracks.push({
          id: track.id || null,
          start: start,
          end: end,
          ease: resolveEase(track.ease || "out_cubic"),
          onUpdate: track.onUpdate,
        });
        return tl;
      },
      to: function (startS, durationS, easeOrFn, onUpdate) {
        var fn = typeof easeOrFn === "function" && typeof onUpdate !== "function" ? easeOrFn : onUpdate;
        var easeName = typeof easeOrFn === "function" && typeof onUpdate !== "function" ? "out_cubic" : easeOrFn;
        return tl.add({
          start: startS,
          duration: durationS,
          ease: easeName,
          onUpdate: fn,
        });
      },
      seek: function (t) {
        var cur = Number(t);
        for (var idx = 0; idx < tracks.length; idx++) {
          var tr = tracks[idx];
          var rawP = cur <= tr.start ? 0 : cur >= tr.end || tr.end <= tr.start ? 1 : (cur - tr.start) / (tr.end - tr.start);
          var easedP = rawP <= 0 ? 0 : rawP >= 1 ? 1 : tr.ease(rawP);
          tr.onUpdate(easedP, cur, rawP);
        }
        return tl;
      },
    };
    if (Array.isArray(initialTracks)) {
      for (var j = 0; j < initialTracks.length; j++) {
        tl.add(initialTracks[j]);
      }
    }
    return tl;
  }

  // -------------------------------------------------------------------------
  // Seam B Accessors & Audio Manifest Anchor / Word Lookups
  // -------------------------------------------------------------------------

  function mode() {
    return g.__ctlMode === "interactive" ? "interactive" : "render";
  }

  function tokens() {
    return g.__ctlTokens && typeof g.__ctlTokens === "object" ? g.__ctlTokens : {};
  }

  function data() {
    return g.__ctlData && typeof g.__ctlData === "object" ? g.__ctlData : {};
  }

  function anchors() {
    return g.__ctlAnchors && typeof g.__ctlAnchors === "object" ? g.__ctlAnchors : {};
  }

  var _SURFACE_CSS_MAP = {
    canvas_bg: "--ctl-bg-canvas",
    canvas_center: "--ctl-bg-center",
    canvas_edge: "--ctl-bg-edge",
    surface: "--ctl-surface",
    surface_elevated: "--ctl-surface-elevated",
    surface_code: "--ctl-surface-code",
    surface_code_border: "--ctl-border-code",
    border: "--ctl-border",
    border_soft: "--ctl-border-soft",
    scrim: "--ctl-scrim",
    text_primary: "--ctl-text-primary",
    code_ink: "--ctl-code-ink",
    text_muted: "--ctl-text-muted",
    text_on_accent: "--ctl-text-on-accent",
    dark_ink: "--ctl-dark-ink",
    dark_ink_guard: "--ctl-dark-ink",
    card_bg: "--ctl-card-bg",
    card_bg_elevated: "--ctl-card-bg-elevated",
    card_border: "--ctl-card-border",
  };

  function _readCssVar(varName) {
    if (!g.document || !g.document.documentElement || typeof g.getComputedStyle !== "function") {
      return "";
    }
    try {
      var val = g.getComputedStyle(g.documentElement).getPropertyValue(varName);
      return typeof val === "string" ? val.trim() : "";
    } catch (_err) {
      return "";
    }
  }

  function _readRootAttr(attrName) {
    if (!g.document || !g.document.documentElement || typeof g.document.documentElement.getAttribute !== "function") {
      return "";
    }
    var val = g.document.documentElement.getAttribute(attrName);
    return typeof val === "string" ? val.trim() : "";
  }

  function cssVar(varName, fallbackVal) {
    var key = String(varName || "").trim();
    if (!key) return fallbackVal !== undefined ? String(fallbackVal) : "";
    if (key.slice(0, 2) !== "--") {
      key = "--" + key;
    }
    var val = _readCssVar(key);
    return val || (fallbackVal !== undefined ? String(fallbackVal) : "");
  }

  function themeId() {
    var tok = tokens();
    if (typeof tok.theme_id === "string" && tok.theme_id.trim()) {
      return tok.theme_id.trim();
    }
    var fromAttr = _readRootAttr("data-ctl-theme") || _readRootAttr("data-theme");
    return fromAttr || "warm_chalkboard";
  }

  function polarity() {
    var tok = tokens();
    if (typeof tok.polarity === "string" && tok.polarity.trim()) {
      return tok.polarity.trim();
    }
    var fromAttr = _readRootAttr("data-ctl-polarity") || _readRootAttr("data-polarity");
    if (fromAttr) return fromAttr;
    var fromCss = _readCssVar("--ctl-polarity");
    return fromCss || "dark_matte";
  }

  function surface(name, fallbackHex) {
    var tok = tokens();
    var key = String(name || "").trim().toLowerCase();
    if (key && tok.surfaces && typeof tok.surfaces[key] === "string") {
      return tok.surfaces[key];
    }
    if (key && Object.prototype.hasOwnProperty.call(_SURFACE_CSS_MAP, key)) {
      var mapped = _readCssVar(_SURFACE_CSS_MAP[key]);
      if (mapped) return mapped;
    }
    if (key) {
      var direct = _readCssVar("--ctl-" + key.replace(/_/g, "-"));
      if (direct) return direct;
    }
    if (fallbackHex !== undefined) {
      return fallbackHex;
    }
    return _readCssVar("--ctl-bg-canvas") || "#19231F";
  }

  function accent(name, fallbackHex) {
    var tok = tokens();
    var key = String(name || "").trim().toLowerCase();
    if (key && tok.accents && typeof tok.accents[key] === "string") {
      return tok.accents[key];
    }
    if (key) {
      var cssKey = key === "warning_ink" ? "--ctl-accent-warning" : "--ctl-accent-" + key.replace(/_/g, "-");
      var fromCss = _readCssVar(cssKey);
      if (fromCss) return fromCss;
    }
    if (fallbackHex !== undefined) {
      return fallbackHex;
    }
    return (
      (tok.accents && typeof tok.accents.primary === "string" && tok.accents.primary) ||
      (tok.palette && typeof tok.palette.BLUE === "string" && tok.palette.BLUE) ||
      _readCssVar("--ctl-accent-primary") ||
      "#93D2EC"
    );
  }

  function font(slot, fallbackFont) {
    var tok = tokens();
    var key = String(slot || "").trim().toLowerCase();
    if (key && tok.typography && typeof tok.typography[key] === "string") {
      return tok.typography[key];
    }
    if (key) {
      var fromCss = _readCssVar("--ctl-font-" + key.replace(/_/g, "-"));
      if (fromCss) return fromCss;
    }
    return fallbackFont !== undefined ? String(fallbackFont) : "";
  }

  function color(name, fallbackHex) {
    var tok = tokens();
    var key = String(name || "").trim();
    if (key && tok.palette && typeof tok.palette[key] === "string") {
      return tok.palette[key];
    }
    var upper = key.toUpperCase();
    if (upper && tok.palette && typeof tok.palette[upper] === "string") {
      return tok.palette[upper];
    }
    var lower = key.toLowerCase();
    if (lower && tok.accents && typeof tok.accents[lower] === "string") {
      return tok.accents[lower];
    }
    if (lower && tok.surfaces && typeof tok.surfaces[lower] === "string") {
      return tok.surfaces[lower];
    }
    if (lower) {
      if (Object.prototype.hasOwnProperty.call(_SURFACE_CSS_MAP, lower)) {
        var surfCss = _readCssVar(_SURFACE_CSS_MAP[lower]);
        if (surfCss) return surfCss;
      }
      var slug = lower.replace(/_/g, "-");
      var accentCss = _readCssVar(lower === "warning_ink" ? "--ctl-accent-warning" : "--ctl-accent-" + slug);
      if (accentCss) return accentCss;
      var palCss = _readCssVar("--ctl-" + slug);
      if (palCss) return palCss;
    }
    return (
      fallbackHex ||
      (tok.accents && typeof tok.accents.primary === "string" && tok.accents.primary) ||
      (tok.palette && typeof tok.palette.BLUE === "string" && tok.palette.BLUE) ||
      _readCssVar("--ctl-accent-primary") ||
      "#93D2EC"
    );
  }

  function getFps(fpsOverride) {
    var raw = fpsOverride != null ? fpsOverride : anchors().fps;
    var parsed = Math.round(Number(raw));
    if (!Number.isFinite(parsed) || parsed < 1 || parsed > 120) {
      return DEFAULT_FPS;
    }
    return parsed;
  }

  function snap(t, fpsOverride) {
    var fps = getFps(fpsOverride);
    return Math.round(Number(t) * fps) / fps;
  }

  function _collectCueMap() {
    var a = anchors();
    var map = {};
    if (a.cues && typeof a.cues === "object") {
      var topKeys = Object.keys(a.cues);
      for (var i = 0; i < topKeys.length; i++) {
        map[topKeys[i]] = Number(a.cues[topKeys[i]]);
      }
    }
    if (Array.isArray(a.beats)) {
      for (var b = 0; b < a.beats.length; b++) {
        var beat = a.beats[b];
        if (beat && beat.cues && typeof beat.cues === "object") {
          var bKeys = Object.keys(beat.cues);
          for (var k = 0; k < bKeys.length; k++) {
            map[bKeys[k]] = Number(beat.cues[bKeys[k]]);
          }
        }
      }
    }
    return map;
  }

  function at(cueId, fallbackS) {
    var key = String(cueId || "");
    var map = _collectCueMap();
    if (Object.prototype.hasOwnProperty.call(map, key) && Number.isFinite(map[key])) {
      return map[key];
    }
    if (fallbackS !== undefined) {
      return Number(fallbackS);
    }
    var available = Object.keys(map).sort().join(", ");
    throw new Error("Unknown audio cue '" + key + "' (available: " + available + ")");
  }

  function _normalizeWordToken(raw) {
    var s = String(raw || "").trim().toLowerCase();
    // Strip leading/trailing punctuation while keeping internal digits, letters, and symbols
    var stripped = s.replace(/^[^a-z0-9$%]+|[^a-z0-9%]+$/gi, "");
    return stripped || s;
  }

  function _normalizeAlnumToken(raw) {
    return String(raw || "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "");
  }

  function _tokensMatch(manifestWord, queryWord) {
    var mwNorm = _normalizeWordToken(manifestWord);
    var qwNorm = _normalizeWordToken(queryWord);
    if (mwNorm && qwNorm && mwNorm === qwNorm) return true;
    var mwAlnum = _normalizeAlnumToken(manifestWord);
    var qwAlnum = _normalizeAlnumToken(queryWord);
    return Boolean(mwAlnum && qwAlnum && mwAlnum === qwAlnum);
  }

  function _collectWords(beatId) {
    var a = anchors();
    var out = [];
    if (Array.isArray(a.beats)) {
      for (var b = 0; b < a.beats.length; b++) {
        var beat = a.beats[b];
        if (!beat) continue;
        if (beatId != null && beat.beat_id !== beatId) continue;
        if (Array.isArray(beat.words)) {
          for (var w = 0; w < beat.words.length; w++) {
            var item = beat.words[w];
            if (!item) continue;
            var label = item.word !== undefined ? item.word : item.text;
            out.push({
              beat_id: beat.beat_id || null,
              word: String(label || ""),
              start_s: Number(item.start_s),
              end_s: Number(item.end_s !== undefined ? item.end_s : item.start_s),
            });
          }
        }
      }
    }
    if (out.length === 0 && beatId == null && Array.isArray(a.words)) {
      for (var j = 0; j < a.words.length; j++) {
        var wItem = a.words[j];
        if (!wItem) continue;
        var wLabel = wItem.word !== undefined ? wItem.word : wItem.text;
        out.push({
          beat_id: wItem.beat_id || null,
          word: String(wLabel || ""),
          start_s: Number(wItem.start_s),
          end_s: Number(wItem.end_s !== undefined ? wItem.end_s : wItem.start_s),
        });
      }
    }
    return out;
  }

  function wordTime(phrase, beatIdOrOpts, occurrence, edge, fallbackS) {
    var beatId = null;
    var occ = 1;
    var whichEdge = "start";
    var fb = fallbackS;

    if (beatIdOrOpts && typeof beatIdOrOpts === "object") {
      beatId = beatIdOrOpts.beatId != null ? String(beatIdOrOpts.beatId) : null;
      occ = Math.max(1, Math.trunc(Number(beatIdOrOpts.occurrence || 1)));
      whichEdge = beatIdOrOpts.edge === "end" ? "end" : "start";
      if (beatIdOrOpts.fallbackS !== undefined) {
        fb = beatIdOrOpts.fallbackS;
      }
    } else {
      beatId = beatIdOrOpts != null ? String(beatIdOrOpts) : null;
      occ = occurrence != null ? Math.max(1, Math.trunc(Number(occurrence))) : 1;
      whichEdge = edge === "end" ? "end" : "start";
    }

    var queryTokens = String(phrase || "")
      .trim()
      .split(/\s+/)
      .filter(Boolean);
    if (queryTokens.length === 0) {
      if (fb !== undefined) return Number(fb);
      throw new Error("wordTime() requires a non-empty phrase");
    }

    var words = _collectWords(beatId);
    var hits = 0;
    var qLen = queryTokens.length;
    for (var idx = 0; idx <= words.length - qLen; idx++) {
      var matched = true;
      for (var k = 0; k < qLen; k++) {
        if (!_tokensMatch(words[idx + k].word, queryTokens[k])) {
          matched = false;
          break;
        }
      }
      if (matched) {
        hits += 1;
        if (hits === occ) {
          var target = whichEdge === "end" ? words[idx + qLen - 1].end_s : words[idx].start_s;
          return Number(target);
        }
      }
    }

    if (fb !== undefined) {
      return Number(fb);
    }
    var sample = words
      .slice(0, 12)
      .map(function (w) {
        return w.word;
      })
      .join(" ");
    throw new Error(
      "Word phrase '" +
        phrase +
        "' (beatId=" +
        String(beatId) +
        ", occurrence=" +
        occ +
        ") not found in __ctlAnchors (sample: " +
        sample +
        ")"
    );
  }

  function beatRange(beatId) {
    var a = anchors();
    if (!Array.isArray(a.beats)) return null;
    for (var i = 0; i < a.beats.length; i++) {
      var b = a.beats[i];
      if (b && b.beat_id === beatId) {
        return {
          beat_id: b.beat_id,
          start_s: Number(b.timeline_start_s || 0),
          end_s: Number(b.timeline_end_s || 0),
          speech_start_s: Number(b.speech_start_s != null ? b.speech_start_s : b.timeline_start_s || 0),
          speech_end_s: Number(b.speech_end_s != null ? b.speech_end_s : b.timeline_end_s || 0),
        };
      }
    }
    return null;
  }

  function beatIds() {
    var a = anchors();
    if (!Array.isArray(a.beats)) return [];
    var ids = [];
    for (var i = 0; i < a.beats.length; i++) {
      if (a.beats[i] && a.beats[i].beat_id) {
        ids.push(String(a.beats[i].beat_id));
      }
    }
    return ids;
  }

  function duration(fallbackS) {
    var a = anchors();
    if (typeof a.total_scene_duration_s === "number" && Number.isFinite(a.total_scene_duration_s)) {
      return a.total_scene_duration_s;
    }
    if (Array.isArray(a.beats) && a.beats.length > 0) {
      var maxEnd = 0;
      for (var i = 0; i < a.beats.length; i++) {
        var endVal = Number(a.beats[i] && a.beats[i].timeline_end_s);
        if (Number.isFinite(endVal) && endVal > maxEnd) maxEnd = endVal;
      }
      if (maxEnd > 0) return maxEnd;
    }
    return fallbackS !== undefined ? Number(fallbackS) : 0;
  }

  // -------------------------------------------------------------------------
  // SFX Collector & Beat Offsets Sidecars (assemble.py schema parity)
  // -------------------------------------------------------------------------

  var _sfxRegistry = [];
  var _sfxDedupKeys = {};

  function resetSfx() {
    _sfxRegistry = [];
    _sfxDedupKeys = {};
  }

  function sfx(cueName, offsetS, volumeDb, beatId) {
    var cue = String(cueName || "");
    if (!SFX_CUE_SET[cue]) {
      throw new Error("Unknown SFX cue '" + cue + "'; expected one of: " + SFX_CUE_NAMES.join(", "));
    }
    var timeS = Math.max(0, Number(offsetS || 0));
    if (!Number.isFinite(timeS)) {
      throw new Error("SFX offsetS must be a finite number");
    }
    var vol = volumeDb == null ? 0.0 : Number(volumeDb);
    if (!Number.isFinite(vol) || vol < -24.0 || vol > 6.0) {
      throw new Error("SFX volumeDb must lie in [-24.0, 6.0]; got " + String(vol));
    }

    var resolvedBeat = beatId != null ? String(beatId) : null;
    if (resolvedBeat === null && Array.isArray(anchors().beats)) {
      var beats = anchors().beats;
      for (var b = 0; b < beats.length; b++) {
        var bt = beats[b];
        if (bt && timeS >= Number(bt.timeline_start_s || 0) - 1e-6 && timeS <= Number(bt.timeline_end_s || 0) + 1e-6) {
          resolvedBeat = String(bt.beat_id);
          break;
        }
      }
    }

    var dedupKey = cue + "@" + Math.round(timeS * 1000);
    if (Object.prototype.hasOwnProperty.call(_sfxDedupKeys, dedupKey)) {
      return false;
    }
    _sfxDedupKeys[dedupKey] = true;
    _sfxRegistry.push({
      time_s: timeS,
      cue_name: cue,
      volume_db: roundN(vol, 3),
      beat_id: resolvedBeat,
      order: _sfxRegistry.length,
    });
    return true;
  }

  function collectSfx(fpsOverride) {
    var fps = getFps(fpsOverride);
    var a = anchors();
    var sceneId = typeof a.scene_id === "string" && a.scene_id ? a.scene_id : "scene_00_web";

    var sorted = _sfxRegistry.slice().sort(function (x, y) {
      if (x.time_s !== y.time_s) return x.time_s - y.time_s;
      return x.order - y.order;
    });

    var events = [];
    var lastTimeS = -Infinity;
    for (var idx = 0; idx < sorted.length; idx++) {
      var ev = sorted[idx];
      var isPriority = Boolean(SFX_PRIORITY_SET[ev.cue_name]);
      if (!isPriority && ev.time_s - lastTimeS < SFX_REFRACTORY_S - 1e-9) {
        continue;
      }
      if (ev.time_s > lastTimeS) {
        lastTimeS = ev.time_s;
      }
      events.push({
        frame: Math.max(0, Math.round(ev.time_s * fps)),
        cue_name: ev.cue_name,
        volume_db: ev.volume_db,
        beat_id: ev.beat_id,
      });
    }

    return {
      schema_version: "1.0",
      scene_id: sceneId,
      fps: fps,
      events: events,
    };
  }

  function beatOffsets(fpsOverride) {
    var fps = getFps(fpsOverride);
    var a = anchors();
    var sceneId = typeof a.scene_id === "string" && a.scene_id ? a.scene_id : "scene_00_web";
    var beatsIn = Array.isArray(a.beats) ? a.beats : [];
    var beatsOut = [];
    var maxEnd = 0;

    for (var i = 0; i < beatsIn.length; i++) {
      var b = beatsIn[i];
      if (!b || !b.beat_id) continue;
      var startS = roundN(Number(b.timeline_start_s || 0), 4);
      var endS = roundN(Number(b.timeline_end_s || startS), 4);
      if (endS > maxEnd) maxEnd = endS;
      beatsOut.push({
        beat_id: String(b.beat_id),
        planned_start_s: startS,
        planned_end_s: endS,
        actual_start_s: startS,
        actual_end_s: endS,
        overrun_s: 0.0,
        cue_misses: [],
      });
    }

    var plannedTotal =
      typeof a.total_scene_duration_s === "number" && Number.isFinite(a.total_scene_duration_s)
        ? roundN(a.total_scene_duration_s, 4)
        : roundN(maxEnd, 4);

    return {
      schema_version: "1.0",
      scene_id: sceneId,
      fps: fps,
      planned_total_s: plannedTotal,
      actual_total_s: plannedTotal,
      has_overrun: false,
      total_overrun_s: 0.0,
      max_overrun_s: 0.0,
      beats: beatsOut,
    };
  }

  // Expose exact top-level hooks consumed by render_assets.py / render_scene.py
  g.__ctlCollectSfx = collectSfx;
  g.__ctlBeatOffsets = beatOffsets;

  // -------------------------------------------------------------------------
  // Seeded rough.js SVG Wrapper & Offline KaTeX Helper
  // -------------------------------------------------------------------------

  function _mergeSeed(baseSeed, opts) {
    var merged = {};
    if (opts && typeof opts === "object") {
      var keys = Object.keys(opts);
      for (var i = 0; i < keys.length; i++) {
        merged[keys[i]] = opts[keys[i]];
      }
    }
    if (!Number.isFinite(Number(merged.seed)) || Number(merged.seed) === 0) {
      merged.seed = baseSeed;
    } else {
      merged.seed = Math.trunc(Number(merged.seed));
    }
    return merged;
  }

  function roughSvg(svgEl, seed) {
    if (!g.rough || typeof g.rough.svg !== "function") {
      throw new Error("rough.js is not loaded; include https://ctl.local/vendor/roughjs/rough.js first");
    }
    var resolvedSeed =
      seed != null && Number.isFinite(Number(seed)) && Math.trunc(Number(seed)) !== 0
        ? Math.trunc(Number(seed))
        : 42;
    var rc = g.rough.svg(svgEl, { options: { seed: resolvedSeed } });

    return {
      seed: resolvedSeed,
      raw: rc,
      line: function (x1, y1, x2, y2, opts) {
        return rc.line(x1, y1, x2, y2, _mergeSeed(resolvedSeed, opts));
      },
      rectangle: function (x, y, w, h, opts) {
        return rc.rectangle(x, y, w, h, _mergeSeed(resolvedSeed, opts));
      },
      ellipse: function (x, y, w, h, opts) {
        return rc.ellipse(x, y, w, h, _mergeSeed(resolvedSeed, opts));
      },
      circle: function (x, y, d, opts) {
        return rc.circle(x, y, d, _mergeSeed(resolvedSeed, opts));
      },
      linearPath: function (pts, opts) {
        return rc.linearPath(pts, _mergeSeed(resolvedSeed, opts));
      },
      polygon: function (pts, opts) {
        return rc.polygon(pts, _mergeSeed(resolvedSeed, opts));
      },
      arc: function (x, y, w, h, start, stop, closed, opts) {
        return rc.arc(x, y, w, h, start, stop, closed, _mergeSeed(resolvedSeed, opts));
      },
      curve: function (pts, opts) {
        return rc.curve(pts, _mergeSeed(resolvedSeed, opts));
      },
      path: function (d, opts) {
        return rc.path(d, _mergeSeed(resolvedSeed, opts));
      },
      draw: function (drawable) {
        return rc.draw(drawable);
      },
    };
  }

  function renderMath(el, tex, opts) {
    if (!g.katex || typeof g.katex.render !== "function") {
      throw new Error("KaTeX is not loaded; include https://ctl.local/vendor/katex/katex.min.js first");
    }
    var target = typeof el === "string" && g.document ? g.document.querySelector(el) : el;
    if (!target) {
      throw new Error("renderMath() target element not found");
    }
    var cfg = {
      displayMode: false,
      throwOnError: false,
      strict: "ignore",
      trust: false,
    };
    if (opts && typeof opts === "object") {
      var keys = Object.keys(opts);
      for (var i = 0; i < keys.length; i++) {
        cfg[keys[i]] = opts[keys[i]];
      }
    }
    g.katex.render(String(tex || ""), target, cfg);
    return target;
  }

  function renderMathToString(tex, opts) {
    if (!g.katex || typeof g.katex.renderToString !== "function") {
      throw new Error("KaTeX is not loaded; include https://ctl.local/vendor/katex/katex.min.js first");
    }
    var cfg = {
      displayMode: false,
      throwOnError: false,
      strict: "ignore",
      trust: false,
    };
    if (opts && typeof opts === "object") {
      var keys = Object.keys(opts);
      for (var i = 0; i < keys.length; i++) {
        cfg[keys[i]] = opts[keys[i]];
      }
    }
    return g.katex.renderToString(String(tex || ""), cfg);
  }

  // -------------------------------------------------------------------------
  // 2x rAF Flush & Seam B Dual-Mode Widget Registry
  // -------------------------------------------------------------------------

  function flush() {
    if (typeof g.requestAnimationFrame !== "function") {
      return Promise.resolve();
    }
    return new Promise(function (resolve) {
      g.requestAnimationFrame(function () {
        g.requestAnimationFrame(function () {
          resolve();
        });
      });
    });
  }

  var widgets = {};

  function registerWidget(widgetDef) {
    if (!widgetDef || typeof widgetDef !== "object" || typeof widgetDef.id !== "string" || !widgetDef.id) {
      throw new Error("registerWidget() requires an object with a non-empty string 'id'");
    }
    widgets[widgetDef.id] = widgetDef;
    g.__ctlWidget = widgetDef;
    if (typeof widgetDef.setTime === "function" && typeof g.__ctlSetTime !== "function") {
      g.__ctlSetTime = function (t) {
        return widgetDef.setTime(Number(t), data(), anchors());
      };
    }
    return widgetDef;
  }

  function getWidget(id) {
    if (id != null && Object.prototype.hasOwnProperty.call(widgets, String(id))) {
      return widgets[String(id)];
    }
    return g.__ctlWidget || null;
  }

  return Object.freeze({
    version: VERSION,
    SFX_CUE_NAMES: SFX_CUE_NAMES,
    SFX_REFRACTORY_S: SFX_REFRACTORY_S,
    ease: ease,
    Ease: ease,
    clamp: clamp,
    clamp01: clamp01,
    lerp: lerp,
    invLerp: invLerp,
    smoothstep: smoothstep,
    progress: progress,
    segment: segment,
    mulberry32: mulberry32,
    createTimeline: createTimeline,
    timeline: createTimeline,
    mode: mode,
    tokens: tokens,
    data: data,
    anchors: anchors,
    themeId: themeId,
    polarity: polarity,
    surface: surface,
    accent: accent,
    font: font,
    cssVar: cssVar,
    color: color,
    snap: snap,
    at: at,
    wordTime: wordTime,
    beatRange: beatRange,
    beatIds: beatIds,
    duration: duration,
    sfx: sfx,
    resetSfx: resetSfx,
    collectSfx: collectSfx,
    beatOffsets: beatOffsets,
    roughSvg: roughSvg,
    renderMath: renderMath,
    renderMathToString: renderMathToString,
    flush: flush,
    widgets: widgets,
    registerWidget: registerWidget,
    getWidget: getWidget,
  });
});
