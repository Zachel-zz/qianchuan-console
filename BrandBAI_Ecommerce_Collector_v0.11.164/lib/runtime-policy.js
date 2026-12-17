(function initBrandbaiRuntimePolicy(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiRuntimePolicy = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildBrandbaiRuntimePolicy() {
  "use strict";

  const DISCLOSURE_VERSION = "2026-09-18-v0.11.161";
  const CONSENT_KEY = "brandbai_download_disclosure";
  const LEGACY_CONSENT_KEYS = ["brandbai_download_consent", "brandbai_inline_consent"];
  const PRIVACY_POLICY_URL = "https://brandbai7.github.io/brandbai-skills/douyin-extension/privacy.html";
  // DISCLOSURE_VERSION is an internal consent-record revision. Do not expose it as
  // the installed extension version in user-facing messages.
  const CONSENT_REQUIRED_ERROR = "请先在电商采集大师阅读并确认最新《使用与数据说明》";

  const PAGE_HOSTS = Object.freeze({
    douyin: ["www.douyin.com"],
    tiktok: ["www.tiktok.com"],
    xiaohongshu: ["www.xiaohongshu.com"],
    weibo: ["weibo.com", "www.weibo.com", "s.weibo.com"],
    commerce: ["detail.tmall.com", "detail.tmall.hk", "item.taobao.com"]
  });

  const MEDIA_HOSTS = Object.freeze({
    douyin: { exact: ["www.douyin.com"], suffix: ["douyinvod.com", "douyinpic.com", "douyinstatic.com", "byteimg.com", "ecombdimg.com"] },
    tiktok: { exact: [], suffix: ["tiktok.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokv.com", "tiktokv.us"] },
    xiaohongshu: { exact: ["www.xiaohongshu.com"], suffix: ["xhscdn.com"] },
    weibo: { exact: [], suffix: ["weibo.com", "sinaimg.cn", "sinajs.cn", "weibocdn.com", "sina.com.cn"] },
    commerce: {
      exact: ["detail.tmall.com", "detail.tmall.hk", "item.taobao.com", "img.alicdn.com", "gw.alicdn.com", "cloud.video.taobao.com", "video.alicdn.com", "tbm-auth.alicdn.com"],
      suffix: ["cloudvideocdn.taobao.com"]
    }
  });

  function normalizeHostname(value) {
    return String(value || "").trim().toLowerCase().replace(/\.$/, "");
  }

  function exactOrSubdomain(hostname, allowed) {
    const host = normalizeHostname(hostname);
    const base = normalizeHostname(allowed);
    return Boolean(host && base && (host === base || host.endsWith(`.${base}`)));
  }

  function parseHttpsUrl(value) {
    try {
      const parsed = new URL(String(value || ""));
      if (parsed.protocol !== "https:" || parsed.username || parsed.password) return null;
      return parsed;
    } catch (_error) {
      return null;
    }
  }

  function hostsForPlatform(table, platform) {
    return table[String(platform || "").toLowerCase()] || [];
  }

  function urlMatchesHosts(value, hosts) {
    const parsed = parseHttpsUrl(value);
    return Boolean(parsed && hosts.some((host) => exactOrSubdomain(parsed.hostname, host)));
  }

  function isPageUrlForPlatform(value, platform) {
    const parsed = parseHttpsUrl(value);
    const hostname = normalizeHostname(parsed?.hostname);
    return Boolean(parsed && hostsForPlatform(PAGE_HOSTS, platform).includes(hostname));
  }

  function platformForPageUrl(value) {
    return Object.keys(PAGE_HOSTS).find((platform) => isPageUrlForPlatform(value, platform)) || "";
  }

  function isAllowedMediaUrl(value, platform) {
    const parsed = parseHttpsUrl(value);
    const hosts = MEDIA_HOSTS[String(platform || "").toLowerCase()];
    if (!parsed || !hosts) return false;
    const hostname = normalizeHostname(parsed.hostname);
    return hosts.exact.includes(hostname) || hosts.suffix.some((host) => exactOrSubdomain(hostname, host));
  }

  function filterAllowedMediaUrls(values, platform) {
    return Array.from(new Set((Array.isArray(values) ? values : [values])
      .map((value) => String(value || "").trim())
      .filter((value) => isAllowedMediaUrl(value, platform))));
  }

  function consentStorageKeys() {
    return [CONSENT_KEY, ...LEGACY_CONSENT_KEYS];
  }

  function isCurrentConsent(storage) {
    const record = storage && storage[CONSENT_KEY];
    return Boolean(record && typeof record === "object"
      && record.accepted === true
      && record.version === DISCLOSURE_VERSION);
  }

  function consentStorageUpdate(accepted, acceptedAt = new Date().toISOString()) {
    return {
      [CONSENT_KEY]: {
        accepted: Boolean(accepted),
        version: DISCLOSURE_VERSION,
        acceptedAt: accepted ? String(acceptedAt || "") : ""
      },
      // Keep old extension builds from treating a pre-v0.10 Boolean as current consent.
      brandbai_download_consent: false,
      brandbai_inline_consent: false
    };
  }

  return Object.freeze({
    DISCLOSURE_VERSION,
    CONSENT_KEY,
    LEGACY_CONSENT_KEYS,
    PRIVACY_POLICY_URL,
    CONSENT_REQUIRED_ERROR,
    PAGE_HOSTS,
    MEDIA_HOSTS,
    normalizeHostname,
    exactOrSubdomain,
    parseHttpsUrl,
    isPageUrlForPlatform,
    platformForPageUrl,
    isAllowedMediaUrl,
    filterAllowedMediaUrls,
    consentStorageKeys,
    isCurrentConsent,
    consentStorageUpdate
  });
});
