(function installBrandbaiCommerceSelection(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.BrandbaiCommerceSelection = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function createBrandbaiCommerceSelection() {
  "use strict";

  function numeric(value) {
    const parsed = Number.parseFloat(String(value ?? ""));
    return Number.isFinite(parsed) ? parsed : 0;
  }

  function rgbChannels(value) {
    const text = String(value || "").trim().toLowerCase();
    const match = text.match(/^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:\s*[,/]\s*([\d.]+))?\s*\)$/);
    if (!match) return null;
    return {
      red: Math.min(255, numeric(match[1])),
      green: Math.min(255, numeric(match[2])),
      blue: Math.min(255, numeric(match[3])),
      alpha: match[4] == null ? 1 : Math.max(0, Math.min(1, numeric(match[4])))
    };
  }

  function chroma(value) {
    const channels = rgbChannels(value);
    if (!channels || channels.alpha <= 0) return 0;
    return ((Math.max(channels.red, channels.green, channels.blue)
      - Math.min(channels.red, channels.green, channels.blue)) / 255) * channels.alpha;
  }

  function visualSignalScore(signal = {}) {
    const foreground = chroma(signal.color);
    const border = Math.max(chroma(signal.borderColor), chroma(signal.outlineColor));
    const borderWidth = Math.max(
      numeric(signal.borderWidth),
      numeric(signal.borderTopWidth),
      numeric(signal.borderRightWidth),
      numeric(signal.borderBottomWidth),
      numeric(signal.borderLeftWidth),
      numeric(signal.outlineWidth)
    );
    const borderStyle = `${signal.borderStyle || ""} ${signal.outlineStyle || ""}`.toLowerCase();
    const visibleBorder = borderWidth >= 0.25 && !/(?:^|\s)(?:none|hidden)(?:\s|$)/.test(borderStyle);
    const fontWeight = numeric(signal.fontWeight);
    return (foreground * 70)
      + (border * 60)
      + (visibleBorder ? 35 : 0)
      + (fontWeight >= 500 ? 8 : 0);
  }

  function optionVisualScore(option = {}) {
    const signals = Array.isArray(option.visualSignals) ? option.visualSignals : [];
    return signals.reduce((highest, signal) => Math.max(highest, visualSignalScore(signal)), 0);
  }

  function resolveSelectedValue(options, { explicitValue = "", minimumScore = 50, minimumGap = 20 } = {}) {
    const candidates = (Array.isArray(options) ? options : [])
      .filter((option) => option && String(option.value || "").trim());
    const selectable = candidates.filter((option) => !option.disabled);

    const semantic = selectable.filter((option) => option.selected);
    if (semantic.length === 1) return String(semantic[0].value).trim();

    const explicit = String(explicitValue || "").trim();
    if (explicit) {
      const match = selectable.find((option) => String(option.value || "").trim() === explicit);
      if (match) return String(match.value).trim();
    }

    const ranked = selectable
      .map((option) => ({ value: String(option.value).trim(), score: optionVisualScore(option) }))
      .sort((left, right) => right.score - left.score);
    if (!ranked.length || ranked[0].score < minimumScore) return "";
    const runnerUpScore = ranked[1]?.score || 0;
    if (ranked[0].score - runnerUpScore < minimumGap) return "";
    return ranked[0].value;
  }

  function resolveBoundSelectionScope(scopes, options) {
    const values = new Set((Array.isArray(options) ? options : [])
      .map((option) => String(option?.value ?? option ?? "").trim())
      .filter(Boolean));
    if (!values.size) return null;
    const minimumOverlap = Math.min(2, values.size);
    const ranked = (Array.isArray(scopes) ? scopes : [])
      .map((scope, index) => {
        const selectedValue = String(scope?.selectedValue || "").trim();
        const overlap = new Set((Array.isArray(scope?.optionValues) ? scope.optionValues : [])
          .map((value) => String(value || "").trim())
          .filter((value) => values.has(value)));
        const area = numeric(scope?.area) || (numeric(scope?.width) * numeric(scope?.height));
        return { scope, index, selectedValue, overlap: overlap.size, area: area > 0 ? area : Number.MAX_SAFE_INTEGER };
      })
      .filter((row) => row.scope?.visible !== false
        && row.scope?.hasTransactionControl === true
        && values.has(row.selectedValue)
        && row.overlap >= minimumOverlap)
      .sort((left, right) => right.overlap - left.overlap || left.area - right.area || left.index - right.index);
    return ranked[0]?.scope || null;
  }

  return Object.freeze({
    chroma,
    visualSignalScore,
    optionVisualScore,
    resolveSelectedValue,
    resolveBoundSelectionScope
  });
});
