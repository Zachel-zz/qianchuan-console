(function attachTranslationModel(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiTranslationModel = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildTranslationModel() {
  "use strict";

  const CACHE_KEY = "brandbai_translation_cache_v1";
  const ENGINE = "chrome_local_v1";
  const TOKEN_PATTERN = /https?:\/\/[^\s]+|www\.[^\s]+|@[A-Za-z0-9._-]+|#[\p{L}\p{N}_-]+/giu;

  function asText(value) {
    return value === null || value === undefined ? "" : String(value).replace(/\s+/g, " ").trim();
  }

  function normalizeLanguage(value) {
    const tag = asText(value).toLowerCase().replaceAll("_", "-");
    if (!tag) return "und";
    if (tag === "zh" || tag.startsWith("zh-") || tag === "cmn") return "zh";
    if (tag === "en" || tag.startsWith("en-")) return "en";
    return tag.split("-")[0] || "und";
  }

  function strippedLanguageText(value) {
    return asText(value)
      .replace(TOKEN_PATTERN, " ")
      .replace(/[\p{N}\p{P}\p{S}\p{Z}\p{C}]+/gu, "")
      .trim();
  }

  function isNonLinguistic(value) {
    return !/\p{L}/u.test(strippedLanguageText(value));
  }

  function translationTargets(sourceLanguage) {
    const source = normalizeLanguage(sourceLanguage);
    if (source === "zh") return ["en"];
    if (source === "en") return ["zh"];
    if (source === "und") return [];
    return ["zh", "en"];
  }

  function splitProtectedText(value) {
    const text = asText(value);
    const parts = [];
    let offset = 0;
    for (const match of text.matchAll(TOKEN_PATTERN)) {
      if (match.index > offset) parts.push({ text: text.slice(offset, match.index), translate: true });
      parts.push({ text: match[0], translate: false });
      offset = match.index + match[0].length;
    }
    if (offset < text.length) parts.push({ text: text.slice(offset), translate: true });
    return parts.length ? parts : [{ text, translate: true }];
  }

  function stableHash(value) {
    const text = asText(value);
    let hash = 0x811c9dc5;
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index);
      hash = Math.imul(hash, 0x01000193);
    }
    return (hash >>> 0).toString(16).padStart(8, "0");
  }

  function recordCacheKey(value) {
    return `${ENGINE}:${stableHash(value)}:${asText(value).length}`;
  }

  function emptyRecord(sourceText, overrides = {}) {
    return {
      sourceText: asText(sourceText),
      detectedLanguage: "und",
      languageConfidence: null,
      translationZh: "",
      translationEn: "",
      translationStatus: "pending",
      translationEngine: ENGINE,
      translationGeneratedAt: "",
      ...overrides
    };
  }

  function isUsableRecord(record, sourceText) {
    return Boolean(record && record.sourceText === asText(sourceText) && record.translationEngine === ENGINE
      && ["translated_local", "translated_local_low_confidence", "skipped_nonlinguistic"].includes(record.translationStatus));
  }

  return {
    CACHE_KEY,
    ENGINE,
    asText,
    normalizeLanguage,
    isNonLinguistic,
    translationTargets,
    splitProtectedText,
    stableHash,
    recordCacheKey,
    emptyRecord,
    isUsableRecord
  };
});
