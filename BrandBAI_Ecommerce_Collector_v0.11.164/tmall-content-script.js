"use strict";

(() => {
  const TmallModel = globalThis.BrandbaiTmallModel;
  const RuntimePolicy = globalThis.BrandbaiRuntimePolicy;
  const BatchOutcome = globalThis.BrandbaiBatchOutcome;
  if (!TmallModel || !TmallModel.isSupportedItemUrl(location.href)) return;

  const LAUNCHER_POSITION_KEY = "brandbai_commerce_launcher_position_v1";
  const VIDEO_RESOLVE_REQUEST = "BRANDBAI_TMALL_RESOLVE_VIDEO";
  const VIDEO_RESOLVE_RESPONSE = "BRANDBAI_TMALL_RESOLVED_VIDEO";
  const VIDEO_DISABLE_EVENT = "BRANDBAI_TMALL_DISABLE_BRIDGE";
  const RECOMMENDATION_LABELS = new Set(["看了又看", "猜你喜欢", "相关推荐", "更多推荐", "更多宝贝"]);
  const TRANSIENT_VIDEO_HOST = "tbm-auth.alicdn.com";
  const SKU_COMBINATION_HARD_LIMIT = 240;
  let reviewRun = null;
  let qaRun = null;
  let floatingRoot = null;
  let pageModuleBusy = false;
  let skuCollectionRun = null;
  let activePageModuleJob = null;
  let drawerDownloadBusy = false;
  let moduleButtonTimer = null;
  let moduleOutsideClickInstalled = false;
  let disclosureAccepted = false;
  let mainBridgeInstalled = false;
  let relatedAuctionCache = { itemId: "", scriptCount: 0, groups: null };

  const clean = (value) => String(value || "").replace(/\s+/g, " ").trim();

  class SkuCollectionCancelledError extends Error {
    constructor() {
      super("已取消全部规格读取");
      this.name = "SkuCollectionCancelledError";
    }
  }

  function isSkuCollectionCancelled(error) {
    return error instanceof SkuCollectionCancelledError || /已取消全部规格读取/.test(clean(error?.message || error));
  }

  function skuCollectionState() {
    return {
      active: Boolean(skuCollectionRun),
      progress: skuCollectionRun?.progress || null
    };
  }

  function syncCommerceDownloadLocks() {
    const locked = Boolean(pageModuleBusy || skuCollectionRun);
    document.querySelectorAll('[data-brandbai-module-entry] button').forEach((button) => {
      if (locked) {
        if (button.dataset.brandbaiTaskLocked !== "1") {
          button.dataset.brandbaiTaskLocked = "1";
          button.dataset.brandbaiPreviousTitle = button.title || "";
        }
        button.disabled = true;
        button.title = "当前商品下载任务进行中，请先暂停、取消或等待完成";
      } else if (button.dataset.brandbaiTaskLocked === "1") {
        delete button.dataset.brandbaiTaskLocked;
        button.disabled = false;
        button.title = button.dataset.brandbaiPreviousTitle || "";
        delete button.dataset.brandbaiPreviousTitle;
      }
    });
  }

  async function requireCurrentDisclosureConsent() {
    const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
    disclosureAccepted = RuntimePolicy.isCurrentConsent(stored);
    if (disclosureAccepted) return true;
    await chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" }).catch(() => {});
    showModuleToast(RuntimePolicy.CONSENT_REQUIRED_ERROR, "error");
    return false;
  }

  async function ensureMainBridgeForVideoResolution() {
    if (!(await requireCurrentDisclosureConsent())) return false;
    if (mainBridgeInstalled) return true;
    const installed = await chrome.runtime.sendMessage({ type: "INSTALL_MAIN_BRIDGE", platform: "commerce" }).catch(() => null);
    mainBridgeInstalled = Boolean(installed?.ok);
    if (mainBridgeInstalled) setTimeout(() => { mainBridgeInstalled = false; }, 31000);
    return mainBridgeInstalled;
  }

  function visible(element) {
    if (!element) return false;
    const rect = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    return rect.width > 0 && rect.height > 0 && style.display !== "none" && style.visibility !== "hidden";
  }

  function pageTop(element) {
    return element?.getBoundingClientRect ? element.getBoundingClientRect().top + window.scrollY : Number.POSITIVE_INFINITY;
  }

  function detailStartTop() {
    const rootTop = pageTop(headingModuleRoot("图文详情"));
    if (Number.isFinite(rootTop)) return rootTop;
    const values = exactVisibleText("图文详情").map(pageTop).filter(Number.isFinite);
    return values.length ? Math.max(...values) : Number.POSITIVE_INFINITY;
  }

  function recommendationBoundaryTop(afterTop = 0, pageLeaves = null) {
    const values = (pageLeaves || leafText()).filter((row) => RECOMMENDATION_LABELS.has(row.text))
      .map((row) => pageTop(row.element))
      .filter((top) => Number.isFinite(top) && top > afterTop + 240);
    return values.length ? Math.min(...values) : Number.POSITIVE_INFINITY;
  }

  function isInsideRecommendationSurface(element, knownBoundary = null) {
    if (!element?.closest) return false;
    if (element.closest([
      '[class*="recommend" i]', '[class*="tb-pick" i]', '[class*="feeds" i]',
      '[class*="guess" i]', '[class*="waterfall" i]', '[class*="hotSell" i]',
      '[data-spm*="recommend" i]', '[data-spm*="rec" i]'
    ].join(","))) return true;
    const detailTop = Number.isFinite(knownBoundary?.detailTop) ? knownBoundary.detailTop : detailStartTop();
    const boundary = Number.isFinite(knownBoundary?.recommendationTop)
      ? knownBoundary.recommendationTop
      : recommendationBoundaryTop(Number.isFinite(detailTop) ? detailTop : 0);
    return Number.isFinite(boundary) && pageTop(element) >= boundary;
  }

  function isCurrentProductTradeElement(element, knownBoundary = null) {
    if (!element?.closest) return false;
    if (element.closest('a[href*="item.htm"],a[href*="detail.tmall.com"]') || isInsideRecommendationSurface(element, knownBoundary)) return false;
    if (element.closest('[class*="rightWrap--"],[class*="ItemHeadFixed--"],[class*="skuContent--"],[class*="buyBtn--"]')) return true;
    if (element.closest('[class*="detail" i],[class*="desc" i]')) return false;
    const top = pageTop(element);
    const detailTop = Number.isFinite(knownBoundary?.detailTop) ? knownBoundary.detailTop : detailStartTop();
    const recommendationTop = Number.isFinite(knownBoundary?.recommendationTop)
      ? knownBoundary.recommendationTop
      : recommendationBoundaryTop(Number.isFinite(detailTop) ? detailTop : 0);
    const upperBoundary = Math.min(2200, detailTop, recommendationTop);
    return top < upperBoundary;
  }

  function currentProductTradeRoot(knownBoundary = null) {
    const candidates = [...document.querySelectorAll([
      '[class*="rightWrap--"]', '[class*="skuContent--"]', '[class*="trade" i]',
      '[class*="buyWrap" i]', '[class*="purchase" i]', '[class*="ItemHead--"]'
    ].join(","))].filter((element) => visible(element)
      && !isInsideRecommendationSurface(element, knownBoundary)
      && isCurrentProductTradeElement(element, knownBoundary));
    for (const element of [...document.querySelectorAll('button,[role="button"],a')].filter((node) => {
      const text = clean(node.textContent);
      return visible(node) && /^(?:加入购物车|立即购买|领券购买|立即抢购|马上抢)$/.test(text);
    })) {
      let current = element.parentElement;
      for (let depth = 0; current && depth < 7; depth += 1, current = current.parentElement) {
        if (!isCurrentProductTradeElement(current, knownBoundary)) break;
        const text = clean(current.textContent);
        if (text.length >= 60 && text.length <= 12000) candidates.push(current);
      }
    }
    const uniqueCandidates = [...new Set(candidates)];
    return uniqueCandidates.map((element) => {
      const text = clean(element.textContent);
      const rect = element.getBoundingClientRect();
      const className = typeof element.className === "string" ? element.className : "";
      const score = (/(?:加入购物车|立即购买|领券购买|立即抢购)/.test(text) ? 12 : 0)
        + (/[¥￥]\s*\d|优惠前|到手价|券后价/.test(text) ? 8 : 0)
        + (/(?:有货|无货|库存|限购|发货|运费|退货|支付)/.test(text) ? 6 : 0)
        + (element.querySelector('[class*="sku" i],[class*="spec" i],[role="radio"],[aria-selected]') ? 8 : 0)
        + (/(?:PurchasePanel--)/.test(className) ? 10 : 0)
        + (/(?:rightWrap--|ItemHead--)/.test(className) ? 6 : 0)
        - (/(?:ItemHeadFixed--|fixed|sticky)/i.test(className) ? 8 : 0)
        - Math.min(5, Math.max(0, text.length - 5000) / 1000);
      return { element, score, area: Math.max(0, rect.width * rect.height), textLength: text.length };
    }).filter((row) => row.score >= 12)
      .sort((left, right) => right.score - left.score || left.area - right.area || left.textLength - right.textLength)[0]?.element || null;
  }

  function pageSummary() {
    const itemId = TmallModel.itemIdFromUrl(location.href);
    return {
      ...TmallModel.itemSiteFromUrl(location.href),
      pageType: "commerce_item",
      itemId,
      url: location.href,
      canonicalUrl: TmallModel.canonicalItemUrl(location.href),
      title: clean(document.title).replace(/[-_]tmall\.com.*$/i, "").replace(/-天猫.*$/i, "") || `商品_${itemId}`
    };
  }

  function limitedPageSummary() {
    return {
      ...TmallModel.itemSiteFromUrl(location.href),
      pageType: "commerce_item",
      itemId: TmallModel.itemIdFromUrl(location.href),
      url: location.href
    };
  }

  function leafText(root = document) {
    return [...root.querySelectorAll("*")]
      .filter((element) => !element.closest('[data-brandbai-ui="1"]')
        && visible(element) && element.children.length === 0 && clean(element.textContent))
      .map((element) => ({ element, text: clean(element.textContent) }));
  }

  function headingModuleRoot(label) {
    const candidates = exactVisibleText(label).map((element) => element.closest(
      '[class*="tabDetailItem--"],section,[class*="module" i],[class*="detailContent" i]'
    )).filter(Boolean);
    return candidates.sort((left, right) => right.querySelectorAll("img").length - left.querySelectorAll("img").length)[0] || null;
  }

  function productModuleRoots({ main = true, parameters = true, detail = true } = {}) {
    return {
      main: main ? document.querySelector('[class*="picGallery--"],[class*="galleryWrap" i],[class*="mainPic" i]') : null,
      parameters: parameters ? document.querySelector('[class*="paramsInfoArea"]') || headingModuleRoot("参数信息") : null,
      detail: detail ? headingModuleRoot("图文详情") : null
    };
  }

  function imageSourceCandidates(image, preferCurrentSource = false) {
    const srcset = clean(image?.getAttribute?.("srcset")).split(",").map((part) => clean(part).split(/\s+/)[0]).filter(Boolean);
    const current = [image?.currentSrc, image?.src, ...srcset.reverse()];
    const lazy = [
      image?.getAttribute?.("data-src"), image?.getAttribute?.("data-original"),
      image?.getAttribute?.("data-ks-lazyload"), image?.getAttribute?.("data-lazyload")
    ];
    // The large visible hero can retain an old lazy-load URL after a SKU switch.
    // Its currentSrc/src is the resource the user is actually looking at, while
    // thumbnail rows still prefer their higher-resolution lazy-load candidates.
    return TmallModel.unique(preferCurrentSource ? [...current, ...lazy] : [...lazy, ...current])
      .map((value) => TmallModel.safeMediaUrl(value, "image")).filter(Boolean);
  }

  function collectModuleImages(root, kind) {
    if (!root) return [];
    const nodes = [...root.querySelectorAll("img")].filter((image) => !image.closest('[data-brandbai-ui="1"]'));
    const measurements = nodes.map((image) => {
      const rect = image.getBoundingClientRect();
      return {
        renderedWidth: Math.max(0, Math.round(rect.width || 0)),
        renderedHeight: Math.max(0, Math.round(rect.height || 0))
      };
    });
    const primaryIndex = kind === "main_image" && measurements.length
      ? measurements.reduce((bestIndex, row, index) => {
        const area = row.renderedWidth * row.renderedHeight;
        const best = measurements[bestIndex];
        const bestArea = best ? best.renderedWidth * best.renderedHeight : 0;
        return area > bestArea ? index : bestIndex;
      }, 0)
      : -1;
    const rows = nodes.map((image, index) => {
      const measurement = measurements[index];
      const candidates = imageSourceCandidates(image, kind === "main_image" && index === primaryIndex);
      const src = candidates[0] || "";
      const sourceDimensions = TmallModel.imageDimensionsFromUrl(src);
      return {
        index,
        src,
        candidates,
        kind,
        width: sourceDimensions?.width || Math.max(Number(image.naturalWidth || 0), Number(image.getAttribute("width") || 0), measurement.renderedWidth),
        height: sourceDimensions?.height || Math.max(Number(image.naturalHeight || 0), Number(image.getAttribute("height") || 0), measurement.renderedHeight),
        renderedArea: measurement.renderedWidth * measurement.renderedHeight,
        context: clean(root.textContent).slice(0, 120)
      };
    }).filter((row) => row.src);
    if (kind !== "main_image" || !rows.length) return rows;
    return rows.map((row) => ({ ...row, primary: Boolean(row.renderedArea && row.index === primaryIndex) }));
  }

  const wait = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

  function productHeaderServiceRows(leaves, boundaryTop, knownBoundary = null) {
    const headerRows = leaves.filter((row) =>
      pageTop(row.element) < boundaryTop && !isInsideRecommendationSurface(row.element, knownBoundary)
    );
    const serviceRoots = [...document.querySelectorAll([
      '[class*="GuaranteeInfo"]', '[class*="guaranteeText"]',
      '[class*="DomesticDelivery"]', '[class*="delivery" i]',
      '[class*="shipping" i]', '[class*="freight" i]',
      '[class*="payInfoItem"]'
    ].join(","))].filter(visible);
    const serviceRows = serviceRoots.flatMap((root) => [
      { element: root, text: clean(root.textContent) },
      ...leafText(root)
    ]).filter((row) => row.text);
    const uniqueRows = new Map();
    for (const row of [...headerRows, ...serviceRows]) {
      if (!row?.text || pageTop(row.element) >= boundaryTop || isInsideRecommendationSurface(row.element, knownBoundary)) continue;
      uniqueRows.set(`${row.text}|${Math.round(pageTop(row.element))}`, row);
    }
    return [...uniqueRows.values()];
  }

  async function waitForProductHeaderFields() {
    const readinessSelectors = [
      '[class*="paramsInfoArea"]', '[class*="skuContent--"]', '[class*="GuaranteeInfo"]',
      '[class*="guaranteeText"]', '[class*="DomesticDelivery"]', '[class*="payInfoItem"]'
    ].join(",");
    for (let attempt = 0; attempt < 3; attempt += 1) {
      const ready = [...document.querySelectorAll(readinessSelectors)].some((element) =>
        visible(element) && clean(element.textContent).length > 1
      );
      if (ready) return;
      await wait(120);
    }
  }

  async function loadDetailModuleImages() {
    const originalScrollY = window.scrollY;
    let steps = 0;
    let stableRounds = 0;
    let previousSignature = "";
    try {
      let root = headingModuleRoot("图文详情");
      if (!root) return { steps, status: "detail_module_not_observed" };
      window.scrollTo({ top: Math.max(0, pageTop(root) - 120), behavior: "instant" });
      await wait(360);

      for (let attempt = 0; attempt < 24; attempt += 1) {
        root = headingModuleRoot("图文详情");
        if (!root) break;
        const detailRows = collectModuleImages(root, "detail_image");
        const signature = detailRows.map((row) => row.src).join("|");
        stableRounds = signature && signature === previousSignature ? stableRounds + 1 : 0;
        previousSignature = signature;

        const rootTop = pageTop(root);
        const rootRect = root.getBoundingClientRect();
        const detailRootBottom = rootTop + Math.max(Number(rootRect.height || 0), Number(root.scrollHeight || 0));
        const recommendationTop = recommendationBoundaryTop(rootTop);
        const boundedBottom = Math.min(detailRootBottom, recommendationTop);
        const lastSafeScrollY = Math.max(rootTop, boundedBottom - Math.max(180, window.innerHeight * 0.55));
        if (window.scrollY >= lastSafeScrollY - 32 && stableRounds >= 2) break;

        const nextScrollY = Math.min(
          lastSafeScrollY,
          window.scrollY + Math.max(520, window.innerHeight * 0.72)
        );
        if (nextScrollY <= window.scrollY + 8) {
          if (stableRounds >= 2) break;
          await wait(240);
          continue;
        }
        window.scrollTo({ top: nextScrollY, behavior: "instant" });
        steps += 1;
        await wait(320);
      }
      return { steps, status: previousSignature ? "detail_module_observed" : "partial_detail_images_not_observed" };
    } finally {
      window.scrollTo({ top: originalScrollY, behavior: "instant" });
    }
  }

  async function activateProductVideo() {
    const playVisibleVideos = async () => {
      let observed = false;
      for (const video of document.querySelectorAll("video")) {
        const top = pageTop(video);
        if (top > Math.min(detailStartTop(), 1800) || isInsideRecommendationSurface(video)) continue;
        observed = true;
        try {
          video.muted = true;
          await video.play();
        } catch (_error) {
          // A blob/currentSrc or resource entry may still appear without playback.
        }
      }
      return observed;
    };
    if (await playVisibleVideos()) {
      await new Promise((resolve) => setTimeout(resolve, 1200));
      if (collectVideoProbe().stableCandidateCount || collectVideoProbe().transientCandidateCount) return true;
    }
    const candidates = leafText().filter((row) => row.text === "视频" && visible(row.element)
      && pageTop(row.element) < Math.min(detailStartTop(), 1800)
      && !isInsideRecommendationSurface(row.element));
    for (const row of candidates.slice(0, 8)) {
      const rect = row.element.getBoundingClientRect();
      if (rect.left > 1400) continue;
      const target = row.element.closest('button,[role="tab"],[class*="video" i],[class*="thumbnail" i],[class*="tab" i]') || row.element;
      try {
        target.click();
        await new Promise((resolve) => setTimeout(resolve, 1000));
        await playVisibleVideos();
        await new Promise((resolve) => setTimeout(resolve, 1200));
        return true;
      } catch (_error) {
        // Try the next ordinary visible control.
      }
    }
    return false;
  }

  function collectParameters(parameterLabels, excludedNames = [], pageLeaves = null) {
    const scopes = [...document.querySelectorAll([
      '[class*="parameter" i]', '[class*="params" i]', '[class*="attributes" i]',
      '[class*="specification" i]', '[class*="properties" i]', '[class*="attrs" i]'
    ].join(","))].filter(visible);
    for (const heading of (pageLeaves || leafText()).filter((row) => /^(?:商品|产品|包装|规格)?参数$/.test(row.text))) {
      const scope = heading.element.closest('section,[class*="detail" i],[class*="module" i]') || heading.element.parentElement?.parentElement;
      if (scope && visible(scope)) scopes.push(scope);
    }
    const rows = [];
    const seen = new Set();
    const seenNames = new Set();
    const excluded = new Set(excludedNames.map(clean).filter(Boolean));
    const structuredRoots = [...document.querySelectorAll([
      '[class*="emphasisParamsInfoItem--" i]', '[class*="generalParamsInfoItem--" i]', '[class*="parameterItem--" i]',
      '[class*="paramItem--" i]', '[class*="attributeItem--" i]'
    ].join(","))].filter(visible);
    for (const root of structuredRoots) {
      const directChildren = [...root.children].filter(visible);
      const emphasis = /(?:^|\s)emphasisParamsInfoItem--/i.test(typeof root.className === "string" ? root.className : "");
      const titleNode = root.querySelector('[class*="InfoItemTitle--" i],[class*="parameterItemTitle--" i],[class*="paramName" i],[class*="attributeName" i]')
        || directChildren[0];
      const subTitleNode = root.querySelector('[class*="InfoItemSubTitle--" i],[class*="parameterItemValue--" i],[class*="paramValue" i],[class*="attributeValue" i]')
        || directChildren[1];
      const nameNode = emphasis ? subTitleNode : titleNode;
      const valueNode = emphasis ? titleNode : subTitleNode;
      const name = clean(nameNode?.getAttribute?.("title") || nameNode?.textContent);
      if (excluded.has(name)) continue;
      const value = clean(valueNode?.getAttribute?.("title") || valueNode?.textContent);
      const pair = TmallModel.normalizeParameterPair(name, value, clean(root.textContent));
      const key = pair ? `${pair.name}:${pair.value}` : "";
      if (pair && !seen.has(key) && !seenNames.has(pair.name)) {
        seen.add(key);
        seenNames.add(pair.name);
        rows.push(pair);
      }
    }
    for (const scope of scopes) {
      const scopedLeaves = leafText(scope);
      for (const label of parameterLabels) {
        if (excluded.has(label)) continue;
        const labelNode = scopedLeaves.find((row) => row.text === label || row.text === `${label}：` || row.text === `${label}:`)?.element;
        let value = "";
        if (labelNode) {
          let itemRoot = null;
          let current = labelNode.parentElement;
          for (let depth = 0; current && depth < 4; depth += 1, current = current.parentElement) {
            const className = typeof current.className === "string" ? current.className : "";
            if (/(?:generalParamsInfoItem|parameterItem|paramItem|attributeItem)--/i.test(className)) {
              itemRoot = current;
              break;
            }
          }
          value = TmallModel.parameterValueFromRow(label, clean(itemRoot?.textContent));
        }
        if (!value) {
          const inline = scopedLeaves.map((row) => row.text).find((text) => text.startsWith(`${label}：`) || text.startsWith(`${label}:`));
          value = clean(inline || "").replace(new RegExp(`^${label}[：:]\\s*`), "");
        }
        const pair = TmallModel.normalizeParameterPair(label, value);
        const key = pair ? `${pair.name}:${pair.value}` : "";
        if (pair && !seen.has(key) && !seenNames.has(pair.name)) {
          seen.add(key);
          seenNames.add(pair.name);
          rows.push(pair);
        }
      }
    }
    return rows;
  }

  function skuOptionDisabled(node) {
    if (!node) return true;
    const classTrail = [node, node.parentElement, node.parentElement?.parentElement]
      .map((element) => typeof element?.className === "string" ? element.className : "").join(" ");
    return node.matches(":disabled,[disabled]")
      || node.getAttribute("aria-disabled") === "true"
      || node.getAttribute("data-disabled") === "true"
      || /(?:^|[-_\s])(disabled|soldout|outofstock|nostock|unavailable|invalid)(?:$|[-_\s])/i.test(classTrail);
  }

  function skuOptionSelected(node) {
    if (!node) return false;
    return node.matches('[aria-selected="true"],[aria-checked="true"],[data-selected="true"]')
      || /(?:^|[-_\s])(selected|active|checked)(?:$|[-_\s])/i.test(typeof node.className === "string" ? node.className : "")
      || Boolean(node.closest('[class*="isSelected" i],[class*="selected" i],[class*="active" i]'));
  }

  function skuOptionLinkedItemId(node) {
    if (!node) return "";
    const currentItemId = TmallModel.itemIdFromUrl(location.href);
    const anchors = [
      node.matches?.("a[href]") ? node : null,
      node.closest?.("a[href]"),
      node.querySelector?.("a[href]")
    ].filter(Boolean);
    for (const anchor of anchors) {
      try {
        const href = new URL(anchor.getAttribute("href") || anchor.href || "", location.href).href;
        const linkedItemId = TmallModel.itemIdFromUrl(href);
        if (linkedItemId && currentItemId && linkedItemId !== currentItemId) return linkedItemId;
      } catch (_error) {}
    }
    return "";
  }

  function jsonObjectAfterKey(source, key, fromIndex = 0) {
    const keyIndex = source.indexOf(`"${key}"`, fromIndex);
    if (keyIndex < 0) return null;
    const colonIndex = source.indexOf(":", keyIndex + key.length + 2);
    const objectStart = source.indexOf("{", colonIndex + 1);
    if (colonIndex < 0 || objectStart < 0) return null;
    let depth = 0;
    let quoted = false;
    let escaped = false;
    for (let index = objectStart; index < source.length; index += 1) {
      const char = source[index];
      if (quoted) {
        if (escaped) escaped = false;
        else if (char === "\\") escaped = true;
        else if (char === '"') quoted = false;
        continue;
      }
      if (char === '"') {
        quoted = true;
        continue;
      }
      if (char === "{") depth += 1;
      else if (char === "}") {
        depth -= 1;
        if (depth === 0) {
          try {
            return JSON.parse(source.slice(objectStart, index + 1));
          } catch (_error) {
            return null;
          }
        }
      }
    }
    return null;
  }

  function relatedAuctionOptionMap() {
    const currentItemId = TmallModel.itemIdFromUrl(location.href);
    if (relatedAuctionCache.itemId === currentItemId
      && relatedAuctionCache.scriptCount === document.scripts.length
      && relatedAuctionCache.groups?.size) {
      return relatedAuctionCache.groups;
    }
    const groups = new Map();
    for (const script of document.scripts) {
      const source = script.textContent || "";
      if (!source.includes('"relatedAuctions"')) continue;
      let fromIndex = 0;
      while (fromIndex < source.length) {
        const keyIndex = source.indexOf('"relatedAuctions"', fromIndex);
        if (keyIndex < 0) break;
        const related = jsonObjectAfterKey(source, "relatedAuctions", keyIndex);
        const title = clean(related?.title);
        const items = Array.isArray(related?.items) ? related.items : [];
        if (title && items.length) {
          const options = groups.get(title) || new Map();
          for (const item of items) {
            const itemId = clean(item?.itemId);
            for (const value of item?.itemNameList || []) {
              const label = clean(value);
              if (label && itemId) options.set(label, itemId);
            }
          }
          if (options.size) groups.set(title, options);
        }
        fromIndex = keyIndex + 18;
      }
    }
    if (groups.size) {
      relatedAuctionCache = { itemId: currentItemId, scriptCount: document.scripts.length, groups };
    }
    return groups;
  }

  function collectSkuOptionGroups(leaves = leafText(), tradeRoot = null) {
    const optionSelector = [
      '[role="radio"]', '[aria-checked]', '[aria-selected]', '[data-sku-id]', '[data-skuid]',
      '[class*="valueItem--"]', '[class*="skuOption--"]',
      '[class*="propItem" i]', '[class*="specItem" i]', '[role="button"][aria-pressed]'
    ].join(",");
    const groups = [];
    const seenNames = new Set();
    const relatedAuctionGroups = relatedAuctionOptionMap();
    const currentItemId = TmallModel.itemIdFromUrl(location.href);
    const labelRows = leaves.filter((row) => {
      if (tradeRoot && !tradeRoot.contains(row.element)) return false;
      if (row.element.closest(optionSelector)) return false;
      if (TmallModel.isSkuGroupLabel(row.text)) return true;
      if (!TmallModel.isPotentialSkuGroupLabel(row.text)) return false;
      let current = row.element.parentElement;
      for (let depth = 0; current && depth < 5; depth += 1, current = current.parentElement) {
        if (tradeRoot && current !== tradeRoot && !tradeRoot.contains(current)) break;
        const optionCount = [...current.querySelectorAll(optionSelector)].filter((node) => visible(node)).length;
        if (optionCount && /(?:sku|spec|prop|value|choice|select|trade)/i.test(typeof current.className === "string" ? current.className : "")) return true;
        if (current === tradeRoot) break;
      }
      return false;
    });
    for (const { element, text } of labelRows) {
      let root = null;
      let current = element.parentElement;
      for (let depth = 0; current && depth < 6; depth += 1, current = current.parentElement) {
        const options = [...current.querySelectorAll(optionSelector)].filter((node) => visible(node)
          && node !== element
          && !node.closest('[data-brandbai-ui="1"]'));
        const className = typeof current.className === "string" ? current.className : "";
        const structurallyInsideTrade = Boolean(tradeRoot && (current === tradeRoot || tradeRoot.contains(current)));
        if (options.length && (structurallyInsideTrade || /(?:sku|spec|prop|value|choice|select|item|trade)/i.test(className + " " + options.map((node) => node.className || "").join(" ")))) {
          root = current;
          break;
        }
        if (current === tradeRoot) break;
      }
      if (!root || seenNames.has(text)) continue;
      const rawNodes = [...root.querySelectorAll(optionSelector)].filter((node) => visible(node) && !node.closest('[data-brandbai-ui="1"]'));
      const optionText = (node) => clean(node.querySelector('[class*="valueItemText" i]')?.textContent
        || node.textContent || node.getAttribute("aria-label") || node.getAttribute("title"));
      const optionNodes = rawNodes.filter((node) => {
        const value = optionText(node);
        return value !== text && TmallModel.isUsableSkuOption(value);
      });
      const optionMap = new Map();
      for (const node of optionNodes) {
        const value = optionText(node);
        const previous = optionMap.get(value);
        if (!previous || skuOptionSelected(node) || (!skuOptionSelected(previous) && skuOptionDisabled(node))) optionMap.set(value, node);
      }
      const uniqueOptionNodes = [...optionMap.values()];
      const values = [...optionMap.keys()].slice(0, 40);
      if (!values.length) continue;
      const selected = uniqueOptionNodes.find(skuOptionSelected);
      seenNames.add(text);
      groups.push({
        name: text,
        root,
        options: uniqueOptionNodes.map((node) => {
          const linkedItemId = skuOptionLinkedItemId(node);
          return {
            node,
            value: optionText(node),
            disabled: skuOptionDisabled(node),
            selected: node === selected,
            linkedItemId,
            crossItem: Boolean(linkedItemId)
          };
        }),
        values,
        selected_value: selected ? optionText(selected) : ""
      });
      const relatedOptions = relatedAuctionGroups.get(text);
      if (relatedOptions) {
        const group = groups[groups.length - 1];
        group.options = group.options.map((option) => {
          const linkedItemId = clean(option.linkedItemId) || clean(relatedOptions.get(option.value));
          return {
            ...option,
            linkedItemId,
            crossItem: Boolean(linkedItemId && currentItemId && linkedItemId !== currentItemId)
          };
        });
      }
    }
    return TmallModel.canonicalSkuGroups(groups);
  }

  function collectSkuGroups(leaves, tradeRoot = null) {
    return collectSkuOptionGroups(leaves, tradeRoot).map((group) => ({
      name: group.name,
      values: group.values,
      selected_value: group.selected_value,
      options: group.options.map((option) => ({
        value: option.value,
        disabled: Boolean(option.disabled),
        selected: Boolean(option.selected),
        crossItem: Boolean(option.crossItem),
        linkedItemId: clean(option.linkedItemId)
      }))
    }));
  }

  function collectTransactionArea(root, priceCandidates = []) {
    if (!root) return { region_observed: false };
    const leaves = leafText(root).filter((row) => row.text.length <= 240);
    const structuredRows = [...root.querySelectorAll([
      '[class*="couponInfo--"]', '[class*="shipping--"]', '[class*="freight--"]',
      '[class*="deliveryAddrWrap--"]', '[class*="guaranteeText--"]', '[class*="payInfoItem--"]',
      '[class*="quantityTip--"]', '[class*="status" i]'
    ].join(","))].filter(visible).map((element) => ({ element, text: clean(element.textContent) }))
      .filter((row) => row.text && row.text.length <= 240);
    const transactionRows = [...leaves, ...structuredRows];
    const texts = TmallModel.unique(transactionRows.map((row) => row.text));
    const groupedRowText = (pattern) => {
      const rows = [];
      for (const row of transactionRows.filter((item) => pattern.test(item.text))) {
        let best = row.text;
        if (!/[：:]$/.test(best) && best.length >= 8) {
          rows.push(best);
          continue;
        }
        let current = row.element.parentElement;
        for (let depth = 0; current && depth < 3 && root.contains(current); depth += 1, current = current.parentElement) {
          const text = clean(current.textContent);
          if (text.length > best.length && text.length <= 240) {
            best = text;
            break;
          }
        }
        rows.push(best);
      }
      return TmallModel.unique(rows);
    };
    const matching = (pattern, limit = 40) => texts.filter((text) => pattern.test(text)).slice(0, limit);
    const appliedBenefitTexts = groupedRowText(/^(?:已享受|已享|已领取)[：:]?/);
    const availableBenefitTexts = groupedRowText(/^(?:可再享|还可享|可领取|领券(?!购买))[：:]?/);
    const fulfillmentTexts = matching(/(?:预售|预计[^ ]{0,30}(?:发货|送达)|承诺[^ ]{0,30}发货|快递|运费|包邮|配送|物流)/, 40);
    const serviceTexts = matching(/(?:退货宝|退货包运费|过敏包退|假一赔|极速退款|无理由|价保|运费险|退换|售后)/, 40);
    const paymentTexts = matching(/(?:信用卡支付|花呗|分期|免息|贴息|支付方式)/, 30);
    const stockTexts = matching(/^(?:有货|无货|库存|仅剩)/, 20);
    const limitTexts = matching(/(?:限购|每人限购|单次限购)/, 20);
    const deliveryRegionTexts = matching(/\S{2,24}\s+至\s+\S{2,24}/, 20);
    const callToActionTexts = matching(/^(?:加入购物车|立即购买|领券购买|立即抢购|马上抢)$/, 12);
    const statusTexts = matching(/^(?:热卖中|新品|预售|即将开售|活动中|限时抢购)$/, 20);
    const promotionTexts = TmallModel.unique([
      ...appliedBenefitTexts,
      ...availableBenefitTexts,
      ...matching(/(?:红包|优惠券|领券|满\d+(?:\.\d+)?减\d|立减|补贴|贴息|送赠品|赠品)/, 40)
        .filter((text) => !callToActionTexts.includes(text))
    ]);
    let quantitySelected = "";
    const quantityLabel = transactionRows.find((row) => /^(?:数量|购买数量)$/.test(row.text));
    if (quantityLabel) {
      let current = quantityLabel.element.parentElement;
      for (let depth = 0; current && depth < 4 && root.contains(current); depth += 1, current = current.parentElement) {
        const input = current.querySelector('input[type="number"],input[aria-label*="数量"],input[class*="quantity" i],input[class*="countValue" i],input');
        const value = clean(input?.value || input?.getAttribute?.("value"));
        if (/^\d+$/.test(value)) { quantitySelected = value; break; }
      }
    }
    const rawTexts = TmallModel.unique([
      ...priceCandidates.map((row) => clean(row.text)),
      ...statusTexts,
      ...promotionTexts,
      ...fulfillmentTexts,
      ...serviceTexts,
      ...paymentTexts,
      ...deliveryRegionTexts,
      ...stockTexts,
      ...limitTexts,
      ...callToActionTexts
    ]);
    return {
      region_observed: true,
      status_texts: statusTexts,
      applied_benefit_texts: appliedBenefitTexts,
      available_benefit_texts: availableBenefitTexts,
      promotion_texts: promotionTexts,
      fulfillment_texts: fulfillmentTexts,
      service_texts: serviceTexts,
      payment_texts: paymentTexts,
      delivery_region_texts: deliveryRegionTexts,
      stock_texts: stockTexts,
      limit_texts: limitTexts,
      quantity_selected: quantitySelected,
      call_to_action_texts: callToActionTexts,
      raw_texts: rawTexts
    };
  }

  function selectedSkuIdFromDom() {
    const candidates = [...document.querySelectorAll('[data-sku-id],[data-skuid],[data-skuId]')].filter(visible);
    const selected = candidates.find((node) => node.matches('[aria-selected="true"],[aria-checked="true"],[data-selected="true"]')
      || /(?:^|[-_\s])(selected|active|checked)(?:$|[-_\s])/i.test(typeof node.className === "string" ? node.className : "")
      || node.closest('[class*="isSelected" i],[class*="selected" i]'));
    const value = selected?.getAttribute("data-sku-id") || selected?.getAttribute("data-skuid") || selected?.getAttribute("data-skuId") || "";
    return /^\d{5,24}$/.test(value) ? value : "";
  }

  function collectPriceCandidates(pageLeaves = null, knownBoundary = null) {
    const roots = [...document.querySelectorAll('[class*="price" i],[id*="price" i],[class*="trade" i]')].filter(visible);
    const isProductTradePriceElement = (element) => {
      return isCurrentProductTradeElement(element, knownBoundary)
        && Boolean(element.closest('[class*="highlightPrice--"],[class*="normalPrice--"],[class*="beltPrice--"],[class*="priceWrap--"]'));
    };
    const priceLeaves = (pageLeaves || leafText()).filter((item) => {
      const pageTop = item.element.getBoundingClientRect().top + window.scrollY;
      if (pageTop > 2200 && !isProductTradePriceElement(item.element)) return false;
      return /^(?:平台加补后|到手价|券后价|店铺优惠后|补贴后|活动价|促销价|售价|现价|价格|优惠前|原价|划线价)$/.test(item.text)
        || (item.text.length <= 80 && /[¥￥]\s*\d/.test(item.text));
    });
    for (const row of priceLeaves) {
      let current = row.element;
      for (let depth = 0; current && depth < 5; depth += 1, current = current.parentElement) {
        const text = clean(current.textContent);
        if (text.length <= 160 && /\d/.test(text)
          && (/[¥￥]/.test(text) || /(?:平台加补后|到手价|券后价|店铺优惠后|补贴后|活动价|促销价|售价|现价|价格|优惠前|原价|划线价)/.test(text))) {
          roots.push(current);
          break;
        }
      }
    }
    const candidates = [];
    const seen = new Set();
    for (const root of roots) {
      const pageTop = root.getBoundingClientRect().top + window.scrollY;
      const productScope = isProductTradePriceElement(root);
      if (!TmallModel.isPrimaryPriceCandidate({ page_top: pageTop, product_scope: productScope })) continue;
      const text = clean(root.textContent);
      if (!text || text.length > 160 || !/\d/.test(text)) continue;
      if (!/[¥￥]/.test(text) && !/(?:到手价|券后价|活动价|促销价|售价|现价|价格|优惠前|原价|店铺优惠后|补贴后)/.test(text)) continue;
      const context = clean(root.parentElement?.textContent).slice(0, 160);
      const key = `${text}:${context}`;
      if (seen.has(key)) continue;
      seen.add(key);
      candidates.push({ text, context, page_top: Math.round(pageTop), product_scope: productScope });
    }
    return candidates.slice(0, 24);
  }

  function unescapeInlineUrl(value) {
    return clean(value).replace(/\\u002[fF]/g, "/").replace(/\\\//g, "/").replace(/&amp;/g, "&");
  }

  function inlineVideoCandidates() {
    const values = [];
    let scanned = 0;
    const pattern = /https?:\\?\/\\?\/(?:cloud\.video\.taobao\.com|video\.alicdn\.com|tbm-auth\.alicdn\.com)[^"'<>\s\\]+/gi;
    for (const script of document.querySelectorAll("script:not([src])")) {
      const text = String(script.textContent || "");
      if (!text || scanned >= 8_000_000) break;
      const slice = text.slice(0, Math.max(0, 8_000_000 - scanned));
      scanned += slice.length;
      for (const match of slice.matchAll(pattern)) values.push(unescapeInlineUrl(match[0]));
    }
    return values;
  }

  function directVideoCandidateValues() {
    const values = [];
    const selector = [
      "video", "video source", "[data-video-url]", "[data-play-url]", "[data-video-src]",
      '[src*="cloud.video.taobao.com"]', '[src*="video.alicdn.com"]', '[src*="tbm-auth.alicdn.com"]',
      '[data-src*="cloud.video.taobao.com"]', '[data-src*="video.alicdn.com"]', '[data-src*="tbm-auth.alicdn.com"]'
    ].join(",");
    for (const element of document.querySelectorAll(selector)) {
      values.push(element.currentSrc, element.src);
      for (const name of ["src", "data-src", "data-url", "data-video-url", "data-play-url", "data-video-src"]) {
        values.push(element.getAttribute?.(name));
      }
    }
    values.push(...inlineVideoCandidates());
    return [...new Set(values.map(unescapeInlineUrl).filter(Boolean))];
  }

  function collectVideoGroups() {
    const allowed = (value) => TmallModel.safeMediaUrl(value, "video");
    const candidates = directVideoCandidateValues().map(allowed).filter(Boolean);
    const resourceUrls = performance.getEntriesByType("resource").map((entry) => allowed(entry.name)).filter(Boolean);
    const urls = [...new Set([...candidates, ...resourceUrls])];
    return urls.length ? [{ candidates: urls }] : [];
  }

  function transientVideoUrl(value, direct = false) {
    try {
      const url = new URL(String(value || ""));
      if (url.protocol !== "https:" || url.hostname.toLowerCase() !== TRANSIENT_VIDEO_HOST) return "";
      if (/\.(?:m3u8|ts)(?:$|[?#])/i.test(url.href)) return "";
      if (!direct && !/\.(?:mp4|mov|webm)(?:$|[?#])/i.test(url.href)) return "";
      return url.href;
    } catch (_error) {
      return "";
    }
  }

  function collectTransientVideoCandidates() {
    const direct = directVideoCandidateValues().map((value) => transientVideoUrl(value, true)).filter(Boolean);
    const resources = performance.getEntriesByType("resource").map((entry) => {
      const likelyWholeVideo = entry.initiatorType === "video" || /\.(?:mp4|mov|webm)(?:$|[?#])/i.test(entry.name || "");
      return likelyWholeVideo ? transientVideoUrl(entry.name, false) : "";
    }).filter(Boolean);
    return [...new Set([...direct, ...resources])];
  }

  function collectVideoProbe() {
    const players = [...document.querySelectorAll("video")].filter((video) => !isInsideRecommendationSurface(video)
      && pageTop(video) < Math.min(detailStartTop(), 2000));
    const stableCandidateCount = collectVideoGroups().reduce((total, group) => total + group.candidates.length, 0);
    const transientCandidateCount = collectTransientVideoCandidates().length;
    const blobPlayerCount = players.filter((video) => String(video.currentSrc || video.src || "").startsWith("blob:")).length;
    let status = "no_player_observed";
    if (stableCandidateCount || transientCandidateCount) status = "direct_candidate_found";
    else if (blobPlayerCount) status = "blob_player_without_direct_file";
    else if (players.length) status = "player_present_no_direct_source";
    return { status, playerCount: players.length, blobPlayerCount, stableCandidateCount, transientCandidateCount };
  }

  function resolveVideoUrl(sourceUrl) {
    return new Promise((resolve) => {
      const requestId = `tmall-${crypto.randomUUID()}`;
      const timer = setTimeout(() => {
        window.removeEventListener("message", onMessage);
        resolve("");
      }, 15000);
      function onMessage(event) {
        if (event.source !== window || event.origin !== location.origin || event.data?.type !== VIDEO_RESOLVE_RESPONSE || event.data?.requestId !== requestId) return;
        clearTimeout(timer);
        window.removeEventListener("message", onMessage);
        try {
          const finalUrl = new URL(String(event.data?.finalUrl || ""));
          resolve(event.data?.ok && finalUrl.protocol === "https:" && finalUrl.hostname === "tbm-auth.alicdn.com" ? finalUrl.href : "");
        } catch (_error) {
          resolve("");
        }
      }
      window.addEventListener("message", onMessage);
      window.postMessage({ type: VIDEO_RESOLVE_REQUEST, requestId, url: sourceUrl }, location.origin);
    });
  }

  function isDirectProductVideoCdnUrl(value) {
    try {
      const hostname = new URL(String(value || "")).hostname.toLowerCase();
      return hostname === "cloudvideocdn.taobao.com" || hostname.endsWith(".cloudvideocdn.taobao.com");
    } catch (_error) {
      return false;
    }
  }

  async function resolveVideoGroups(videos) {
    if (!(await ensureMainBridgeForVideoResolution())) return [];
    const output = [];
    for (const [index, video] of (videos || []).entries()) {
      const sources = (typeof video === "string" ? [video] : (video?.candidates || [video?.url]))
        .map((value) => TmallModel.safeMediaUrl(value, "video")).filter(Boolean);
      let resolved = "";
      for (const source of sources) {
        if (isDirectProductVideoCdnUrl(source)) {
          resolved = source;
          break;
        }
        resolved = await resolveVideoUrl(source);
        if (resolved) break;
      }
      output.push({ index, candidates: resolved ? [resolved] : [], resolutionStatus: resolved ? "resolved_for_current_download" : "not_resolved" });
    }
    const transientCandidates = collectTransientVideoCandidates();
    if (transientCandidates.length) {
      const reusable = output.find((row) => !row.candidates.length) || output[0];
      if (reusable) {
        reusable.candidates = [...new Set([...reusable.candidates, ...transientCandidates])];
        reusable.resolutionStatus = "resolved_for_current_download";
      } else {
        output.push({ index: 0, candidates: transientCandidates, resolutionStatus: "resolved_for_current_download" });
      }
    }
    window.dispatchEvent(new Event(VIDEO_DISABLE_EVENT));
    mainBridgeInstalled = false;
    return output;
  }

  function collectProductRaw(requestedModules = ["overview"]) {
    const modules = new Set(requestedModules);
    const includeData = modules.has("overview") || modules.has("product_data");
    const includeMainImages = modules.has("overview") || modules.has("main_images");
    const includeDetailImages = modules.has("detail_images");
    const includeVideo = modules.has("overview") || modules.has("video");
    const roots = productModuleRoots({ main: includeMainImages, parameters: includeData, detail: includeDetailImages });
    const leaves = includeData ? leafText() : [];
    const detailTop = includeData ? detailStartTop() : Number.POSITIVE_INFINITY;
    const recommendationTop = includeData
      ? recommendationBoundaryTop(Number.isFinite(detailTop) ? detailTop : 0, leaves)
      : Number.POSITIVE_INFINITY;
    const knownBoundary = { detailTop, recommendationTop };
    const titleFromDocument = clean(document.title).replace(/[-_]tmall\.com.*$/i, "").replace(/-天猫.*$/i, "");
    const titleCandidates = [...document.querySelectorAll('h1,[class*="title" i],[class*="Title"]')]
      .filter(visible).map((element) => clean(element.textContent)).filter((text) => text.length >= 8 && text.length <= 220);
    const title = titleFromDocument || titleCandidates.sort((left, right) => right.length - left.length)[0] || "";
    const itemId = TmallModel.itemIdFromUrl(location.href);
    const selectedSkuId = new URL(location.href).searchParams.get("skuId") || selectedSkuIdFromDom();

    const shopBoundary = Math.min(detailStartTop(), 2200);
    const shopLinks = leaves.filter((row) => /^.{1,36}(?:旗舰店|专卖店|专营店|企业店|官方店)$/.test(row.text)
      && pageTop(row.element) < shopBoundary
      && !isInsideRecommendationSurface(row.element, knownBoundary)).map((row) => {
      const link = row.element.closest("a[href]");
      const trail = [row.element, row.element.parentElement, row.element.parentElement?.parentElement]
        .map((element) => typeof element?.className === "string" ? element.className : "").join(" ");
      const href = link?.href ? link.href.split("?")[0].split("#")[0] : "";
      const score = (/(?:shop|store|seller)/i.test(trail) ? 4 : 0)
        + (/(?:shop|store)/i.test(href) ? 3 : 0)
        + (isCurrentProductTradeElement(row.element, knownBoundary) ? 2 : 0)
        - Math.min(2, pageTop(row.element) / 1000);
      return { text: row.text, href, score };
    }).sort((left, right) => right.score - left.score);

    const parameterLabels = [
      "品牌", "系列", "规格", "净含量", "包装方式", "产地", "省份", "城市", "保质期", "储藏方法", "生产日期",
      "厂名", "厂址", "厂家联系方式", "生产许可证编号", "产品标准号", "配料表", "食品添加剂", "适用对象",
      "商品条形码", "进口食品", "口味", "是否含糖", "生鲜储存温度", "原产国/地区", "产品名称", "类别",
      "食用方法", "适用人群", "执行标准", "生产标准号"
    ];
    const transactionRoot = includeData ? currentProductTradeRoot(knownBoundary) : null;
    const skuGroups = includeData ? collectSkuGroups(leaves, transactionRoot) : [];
    const parameters = includeData ? collectParameters(parameterLabels, skuGroups.map((group) => group.name), leaves) : [];
    const priceCandidates = includeData ? collectPriceCandidates(leaves, knownBoundary) : [];
    const transaction = includeData ? collectTransactionArea(transactionRoot, priceCandidates) : { region_observed: false };
    const transactionState = TmallModel.normalizeTransactionSnapshot(transaction);
    const tradeLeaves = includeData
      ? transactionRoot ? leafText(transactionRoot) : leaves.filter((row) => isCurrentProductTradeElement(row.element, knownBoundary))
      : [];
    const productHeaderBoundary = Math.min(detailStartTop(), 2200);
    const productHeaderLeaves = includeData ? productHeaderServiceRows(leaves, productHeaderBoundary, knownBoundary) : [];
    const salesTexts = tradeLeaves.map((row) => row.text).filter((text) => /(?:已售|月销|付款|销量)\s*[0-9.万+]+/.test(text)).slice(0, 12);
    const stockTexts = tradeLeaves.map((row) => row.text).filter((text) => /^(有货|无货|库存\s*\d+.*)$/.test(text)).slice(0, 10);
    const commerceHighlights = tradeLeaves.map((row) => row.text).filter((text) =>
      /^(?:可开专票|[^\n]{0,18}热销榜[^\n]{0,18}|超[0-9.万+]+(?:人)?(?:回头客|加购)|[0-9.万+]+人评价[^\n]{0,30})$/.test(text)
    ).slice(0, 20);
    const serviceTexts = productHeaderLeaves.map((row) => row.text).filter((text) =>
      /^(?:预计[^\n]{0,30}(?:发货|送达)|承诺[^\n]{0,30}发货|快递:\s*免运费|大促价保|\d+天价保|退货宝|88VIP退货包运费|假一赔四|极速退款|7天无理由退换|信用卡支付)$/.test(text)
    ).slice(0, 24);
    const promotionTexts = tradeLeaves.map((row) => row.text).filter((text) =>
      /^(?:官方立减[^\n]{0,30}|平台加补后|优惠前￥?\s*\d+(?:\.\d{1,2})?)$/.test(text)
    ).slice(0, 16);
    const reviewSection = [...document.querySelectorAll("*")].find((element) => visible(element) && clean(element.textContent) === "用户评价")?.parentElement;
    const reviewTags = reviewSection ? leafText(reviewSection).map((row) => row.text)
      .filter((text) => /[^0-9\s]+\d+$/.test(text) && text.length <= 32).slice(0, 24) : [];

    const images = [
      ...(includeMainImages ? collectModuleImages(roots.main, "main_image") : []),
      ...(includeDetailImages ? collectModuleImages(roots.detail, "detail_image") : [])
    ];
    const videos = includeVideo ? collectVideoGroups() : [];
    const videoProbe = collectVideoProbe();
    const moduleStates = {};
    if (includeData) moduleStates.product_data = {
      status: title && (parameters.length || skuGroups.length) ? "observed" : title ? "partial" : "not_observed",
      count: parameters.length + skuGroups.length
    };
    if (includeData) moduleStates.transaction_area = {
      status: transactionState.observedModules.length ? "observed" : transaction.region_observed ? "partial" : "not_observed",
      count: transactionState.observedModules.length
    };
    if (includeMainImages) moduleStates.main_images = {
      status: roots.main && images.some((row) => row.kind === "main_image") ? "observed" : roots.main ? "partial" : "not_observed",
      count: images.filter((row) => row.kind === "main_image").length
    };
    if (includeDetailImages) moduleStates.detail_images = {
      status: roots.detail && images.some((row) => row.kind === "detail_image") ? "observed" : roots.detail ? "partial" : "not_observed",
      count: images.filter((row) => row.kind === "detail_image").length
    };
    if (modules.has("video")) moduleStates.video = {
      status: videos.length || ["stable_url_observed", "transient_player_only"].includes(videoProbe.status) ? "observed" : "not_observed",
      count: videos.length
    };

    return {
      item_id: itemId,
      selected_sku_id: selectedSkuId,
      title,
      shop: shopLinks[0] || { text: "", href: "" },
      parameters,
      sku_groups: skuGroups,
      transaction,
      snapshot: {
        price_candidates: priceCandidates,
        sales_texts: [...new Set(salesTexts)],
        stock_texts: [...new Set(stockTexts)],
        commerce_highlights: [...new Set(commerceHighlights)],
        service_texts: [...new Set(serviceTexts)],
        promotion_texts: [...new Set(promotionTexts)],
        review_tags: [...new Set(reviewTags)]
      },
      media: { images, videos },
      video_probe: videoProbe,
      module_states: moduleStates
    };
  }

  async function collectSingleProduct(requestedModules = ["overview"]) {
    const modules = TmallModel.unique(requestedModules);
    if (modules.includes("product_data")) await waitForProductHeaderFields();
    const detailLoad = modules.includes("detail_images")
      ? await loadDetailModuleImages()
      : { steps: 0, status: "not_requested" };
    if (modules.includes("video")) await activateProductVideo();
    const raw = collectProductRaw(modules);
    const detailState = raw.module_states?.detail_images;
    raw.detail_load_requested = modules.includes("detail_images");
    raw.detail_load_state = raw.detail_load_requested
      ? detailState?.status === "observed" ? "detail_module_observed" : "partial_detail_images_not_observed"
      : "not_requested";
    raw.detail_load_steps = detailLoad.steps;
    if (!clean(raw.title)) throw new Error("当前页面尚未加载出商品标题，请稍后重试");
    const product = TmallModel.normalizeProduct(raw, location.href);
    const currentSnapshots = assignSkuGalleryIds([skuSnapshotFromProduct(product, "current_selection")]);
    return {
      ...product,
      skuSnapshots: currentSnapshots,
      skuCollectionState: "current_selection_only",
      skuCollectionSummary: {
        detectedGroupCount: product.skuGroups?.length || 0,
        expectedCombinationUpperBound: 1,
        attemptedCount: 1,
        capturedCount: currentSnapshots.length,
        failedCount: 0,
        uniqueGalleryCount: currentSnapshots.length ? 1 : 0,
        restoredOriginalSelection: true,
        failures: []
      }
    };
  }

  function skuSnapshotFromProduct(product, status = "observed") {
    const mainImages = TmallModel.skuMainImagesForSnapshot(product.media?.images || []);
    const snapshot = {
      snapshotKey: TmallModel.skuSnapshotKey(product),
      skuId: clean(product.selectedSkuId),
      selectedSkuSnapshot: (product.selectedSkuSnapshot || []).map((row) => ({ name: clean(row.name), value: clean(row.value) })),
      selectionLabel: TmallModel.skuSelectionLabel(product.selectedSkuSnapshot || []),
      skuMappingStatus: clean(product.skuMappingStatus),
      availability: "available",
      status,
      galleryFingerprint: TmallModel.mainGalleryFingerprint(mainImages),
      galleryId: "",
      mainImages,
      videos: product.media?.videos || [],
      snapshot: product.snapshot || {},
      observedAt: product.snapshot?.observedAt || product.collectedAt || new Date().toISOString()
    };
    return snapshot;
  }

  function assignSkuGalleryIds(snapshots) {
    const galleryIds = new Map();
    let nextGallery = 0;
    return snapshots.map((snapshot) => {
      const fingerprint = clean(snapshot.galleryFingerprint) || "gallery:unobserved";
      let galleryId = galleryIds.get(fingerprint);
      if (!galleryId) {
        nextGallery += 1;
        galleryId = `SKU图库_${String(nextGallery).padStart(3, "0")}`;
        galleryIds.set(fingerprint, galleryId);
      }
      return { ...snapshot, galleryId };
    });
  }

  function skuSelectionMatches(groupName, value) {
    const group = collectSkuOptionGroups().find((row) => row.name === groupName);
    return Boolean(group && clean(group.selected_value) === clean(value));
  }

  function skuSurfaceProbe(optionNode = null) {
    const root = productModuleRoots({ main: true, parameters: false, detail: false }).main;
    const images = collectModuleImages(root, "main_image");
    return {
      selected: optionNode ? skuOptionSelected(optionNode) : true,
      selectedSkuId: selectedSkuIdFromDom(),
      galleryFingerprint: TmallModel.mainGalleryFingerprint(images),
      imageCount: images.length
    };
  }

  function reportSkuProgress(progress = {}) {
    const phase = clean(progress.phase) || "collecting";
    const finished = ["complete", "partial", "error", "cancelled"].includes(phase);
    const current = Math.max(0, Number(progress.current || 0));
    const total = Math.max(0, Number(progress.total || 0));
    const percent = finished ? 100 : total ? Math.min(96, Math.max(4, Math.round(current / total * 100))) : 4;
    const next = {
      phase, current, total, percent,
      currentLabel: clean(progress.currentLabel),
      uniqueGalleryCount: Math.max(0, Number(progress.uniqueGalleryCount || 0)),
      failureCount: Math.max(0, Number(progress.failureCount || 0)),
      excludedOptionCount: Math.max(0, Number(progress.excludedOptionCount || 0)),
      linkedProductOptionCount: Math.max(0, Number(progress.linkedProductOptionCount || 0)),
      canPause: ["preparing", "collecting", "resuming"].includes(phase),
      canResume: phase === "paused",
      canCancel: !finished
    };
    if (skuCollectionRun) skuCollectionRun.progress = next;
    chrome.runtime.sendMessage({ type: "TMALL_SKU_PROGRESS", progress: next }).catch(() => {});
    return next;
  }

  function wakeSkuCollection(run) {
    const waiters = Array.isArray(run?.waiters) ? run.waiters.splice(0) : [];
    waiters.forEach((resolve) => resolve());
  }

  function controlSkuCollection(action) {
    const run = skuCollectionRun;
    if (!run) return { ok: true, active: false, progress: null };
    const detail = run.progress || {};
    if (action === "pause") {
      run.pauseRequested = true;
      reportSkuProgress({ ...detail, phase: "pausing" });
    } else if (action === "resume") {
      run.pauseRequested = false;
      reportSkuProgress({ ...detail, phase: "resuming" });
      wakeSkuCollection(run);
    } else if (action === "cancel") {
      run.cancelRequested = true;
      run.pauseRequested = false;
      reportSkuProgress({ ...detail, phase: "cancelling" });
      wakeSkuCollection(run);
    } else {
      return { ok: false, active: true, progress: run.progress, error: "不支持的任务操作" };
    }
    return { ok: true, active: true, progress: run.progress };
  }

  async function waitForSkuCollectionControl(run) {
    if (run.cancelRequested) throw new SkuCollectionCancelledError();
    if (!run.pauseRequested) return;
    reportSkuProgress({ ...(run.progress || {}), phase: "paused" });
    await new Promise((resolve) => run.waiters.push(resolve));
    if (run.cancelRequested) throw new SkuCollectionCancelledError();
    reportSkuProgress({ ...(run.progress || {}), phase: "collecting" });
  }

  async function waitForSkuStable(groupName = "", value = "", timeoutMs = 6000, options = {}) {
    const startedAt = Date.now();
    let optionNode = options.optionNode || null;
    let previousSignature = "";
    let stableReads = 0;
    let stableAt = 0;
    let latest = null;
    let latestProbe = null;
    while (Date.now() - startedAt < timeoutMs) {
      await new Promise((resolve) => setTimeout(resolve, 140));
      try {
        if (optionNode && !optionNode.isConnected) optionNode = null;
        if (!optionNode && groupName) {
          const group = collectSkuOptionGroups().find((row) => row.name === groupName);
          optionNode = group?.options.find((row) => clean(row.value) === clean(value))?.node || null;
        }
        latestProbe = skuSurfaceProbe(optionNode);
        const selected = !groupName || latestProbe.selected;
        const signature = JSON.stringify({
          selectedSkuId: latestProbe.selectedSkuId,
          galleryFingerprint: latestProbe.galleryFingerprint,
          imageCount: latestProbe.imageCount
        });
        const matchesPrevious = selected && latestProbe.imageCount > 0
          && latestProbe.galleryFingerprint !== "gallery:unobserved"
          && signature === previousSignature;
        stableReads = matchesPrevious ? stableReads + 1 : 0;
        if (!matchesPrevious) stableAt = 0;
        previousSignature = signature;
        if (stableReads >= 1 && !stableAt) stableAt = Date.now();
        const stableDuration = stableAt ? Date.now() - stableAt : 0;
        const identityChanged = Boolean(
          (options.baselineSkuId && latestProbe.selectedSkuId && latestProbe.selectedSkuId !== options.baselineSkuId)
          || (options.baselineGalleryFingerprint
            && latestProbe.galleryFingerprint !== "gallery:unobserved"
            && latestProbe.galleryFingerprint !== options.baselineGalleryFingerprint)
        );
        const requiredStableDuration = identityChanged ? 280 : 700;
        if (selected && stableReads >= 1 && stableDuration >= requiredStableDuration) {
          latest = await collectSingleProduct(["product_data", "main_images"]);
          const finalSelected = !groupName || skuSelectionMatches(groupName, value);
          const finalMainImages = (latest.media?.images || []).filter((row) => clean(row?.kind) === "main_image");
          if (finalSelected && finalMainImages.length > 0) return latest;
          previousSignature = "";
          stableReads = 0;
          stableAt = 0;
        }
      } catch (_error) {
        previousSignature = "";
        stableReads = 0;
        stableAt = 0;
      }
    }
    latest = await collectSingleProduct(["product_data", "main_images"]).catch(() => latest);
    if (latest && (!groupName || skuSelectionMatches(groupName, value))) return latest;
    throw new Error(`规格“${groupName}：${value}”切换后页面未稳定`);
  }

  async function clickSkuOption(groupName, value) {
    const group = collectSkuOptionGroups().find((row) => row.name === groupName);
    const option = group?.options.find((row) => clean(row.value) === clean(value));
    if (!option || option.disabled || option.crossItem) return { ok: false, product: null, changed: false };
    if (option.selected) return { ok: true, product: null, changed: false };
    const baseline = skuSurfaceProbe();
    if (!option.selected) {
      option.node.scrollIntoView({ block: "center", inline: "nearest", behavior: "auto" });
      option.node.click();
    }
    const product = await waitForSkuStable(groupName, value, 6000, {
      optionNode: option.node,
      baselineSkuId: baseline.selectedSkuId,
      baselineGalleryFingerprint: baseline.galleryFingerprint
    });
    return { ok: true, product, changed: true };
  }

  async function restoreSkuSelection(initialSelection) {
    let product = null;
    for (const row of initialSelection || []) {
      try {
        const result = await clickSkuOption(clean(row.name), clean(row.value));
        if (!result.ok) return { ok: false, product };
        if (result.product) product = result.product;
      }
      catch (_error) { return { ok: false, product }; }
    }
    return {
      ok: (initialSelection || []).every((row) => skuSelectionMatches(clean(row.name), clean(row.value))),
      product
    };
  }

  async function collectAllSkuProduct(requestedModules = ["overview"]) {
    if (skuCollectionRun) throw new Error("全部规格与主图任务已经在运行");
    const run = {
      pauseRequested: false,
      cancelRequested: false,
      waiters: [],
      progress: null
    };
    skuCollectionRun = run;
    syncCommerceDownloadLocks();
    try {
      return await collectAllSkuProductRun(requestedModules, run);
    } finally {
      wakeSkuCollection(run);
      skuCollectionRun = null;
      syncCommerceDownloadLocks();
    }
  }

  async function collectAllSkuProductRun(requestedModules = ["overview"], run) {
    const requested = TmallModel.unique(requestedModules);
    const captureModules = TmallModel.unique([
      "product_data",
      ...(requested.includes("main_images") || requested.includes("overview") ? ["main_images"] : [])
    ]);
    const needsVideo = requested.includes("video") || requested.includes("overview");
    reportSkuProgress({ phase: "preparing" });
    const stableFirst = await waitForSkuStable();
    const first = needsVideo
      ? await collectSingleProduct(TmallModel.unique([...captureModules, "video"]))
      : stableFirst;
    await waitForSkuCollectionControl(run);
    const initialSelection = (first.selectedSkuSnapshot || []).map((row) => ({ name: clean(row.name), value: clean(row.value) }));
    const initialGroups = collectSkuOptionGroups();
    if (!initialGroups.length) {
      const skuSnapshots = assignSkuGalleryIds([skuSnapshotFromProduct(first)]);
      reportSkuProgress({
        phase: "complete",
        current: 1,
        total: 1,
        uniqueGalleryCount: 1,
        failureCount: 0
      });
      return {
        ...first,
        skuSnapshots,
        skuCollectionState: "complete_single_sku",
        skuCollectionSummary: { detectedGroupCount: 0, capturedCount: 1, failedCount: 0, uniqueGalleryCount: 1, restoredOriginalSelection: true }
      };
    }

    const upperBound = TmallModel.availableSkuCombinationUpperBound(initialGroups, SKU_COMBINATION_HARD_LIMIT + 1);
    const excludedOptionCount = initialGroups.reduce((total, group) => total + new Set(
      group.options.filter((option) => option.disabled && clean(option.value)).map((option) => clean(option.value))
    ).size, 0);
    const linkedProductOptionCount = initialGroups.reduce((total, group) => total + new Set(
      group.options.filter((option) => option.crossItem && clean(option.value)).map((option) => clean(option.value))
    ).size, 0);
    if (upperBound > SKU_COMBINATION_HARD_LIMIT) {
      throw new Error(`页面最多可能有 ${upperBound} 个可成交规格组合，超过单次安全上限 ${SKU_COMBINATION_HARD_LIMIT}，请缩小商品规格范围后重试`);
    }
    const snapshots = new Map();
    const failures = [];
    const visitedSelections = new Set();
    let attempted = 0;
    let latestGalleryCount = 0;
    const captureState = async (stableProduct = null) => {
      await waitForSkuCollectionControl(run);
      const stable = stableProduct || await waitForSkuStable();
      const selection = collectSkuGroups(leafText()).map((row) => ({ name: clean(row.name), value: clean(row.selected_value) })).filter((row) => row.name && row.value);
      const selectionLabel = TmallModel.skuSelectionLabel(selection);
      if (!selectionLabel) throw new Error("页面未返回可见选中规格");
      if (visitedSelections.has(selectionLabel)) return false;
      visitedSelections.add(selectionLabel);
      attempted += 1;
      try {
        const snapshot = skuSnapshotFromProduct(stable);
        snapshots.set(snapshot.snapshotKey, snapshot);
        latestGalleryCount = new Set([...snapshots.values()].map((row) => row.galleryFingerprint)).size;
      } catch (error) {
        failures.push({ selection: selectionLabel, error: error?.message || String(error) });
      }
      reportSkuProgress({
        phase: "collecting",
        current: attempted,
        total: upperBound,
        currentLabel: selectionLabel,
        uniqueGalleryCount: latestGalleryCount,
        failureCount: failures.length,
        excludedOptionCount,
        linkedProductOptionCount
      });
      return true;
    };

    const explore = async (stableProduct = null) => {
      await waitForSkuCollectionControl(run);
      const stable = stableProduct || await waitForSkuStable();
      if (!(await captureState(stable))) return;
      const currentGroups = collectSkuOptionGroups();
      const parentSelection = currentGroups
        .map((group) => ({ name: clean(group.name), value: clean(group.selectedValue) }))
        .filter((row) => row.name && row.value);
      const neighbors = currentGroups.flatMap((group) => group.options
        .filter((option) => !option.disabled && !option.crossItem && !option.selected && clean(option.value))
        .map((option) => ({ groupName: clean(group.name), value: clean(option.value) })));
      if (currentGroups.length === 1) {
        for (const neighbor of neighbors) {
          await waitForSkuCollectionControl(run);
          const candidateSelection = TmallModel.skuSelectionAfterChoice(parentSelection, neighbor.groupName, neighbor.value);
          const candidateLabel = TmallModel.skuSelectionLabel(candidateSelection);
          if (candidateLabel && visitedSelections.has(candidateLabel)) continue;
          try {
            const clicked = await clickSkuOption(neighbor.groupName, neighbor.value);
            if (!clicked.ok) continue;
            await captureState(clicked.product);
          } catch (error) {
            if (isSkuCollectionCancelled(error)) throw error;
            failures.push({ selection: `${neighbor.groupName}：${neighbor.value}`, error: error?.message || String(error) });
          }
        }
        return;
      }
      for (const neighbor of neighbors) {
        await waitForSkuCollectionControl(run);
        const candidateSelection = TmallModel.skuSelectionAfterChoice(parentSelection, neighbor.groupName, neighbor.value);
        const candidateLabel = TmallModel.skuSelectionLabel(candidateSelection);
        if (candidateLabel && visitedSelections.has(candidateLabel)) continue;
        try {
          const clicked = await clickSkuOption(neighbor.groupName, neighbor.value);
          if (!clicked.ok) continue;
          await waitForSkuCollectionControl(run);
          await explore(clicked.product);
          const restoredParent = await restoreSkuSelection(parentSelection);
          if (!restoredParent.ok) {
            failures.push({ selection: TmallModel.skuSelectionLabel(parentSelection), error: "无法恢复上一可成交规格状态" });
            return;
          }
        } catch (error) {
          if (isSkuCollectionCancelled(error)) throw error;
          failures.push({ selection: `${neighbor.groupName}：${neighbor.value}`, error: error?.message || String(error) });
        }
      }
    };

    let cancelled = false;
    try {
      await explore(first);
    } catch (error) {
      if (!isSkuCollectionCancelled(error)) throw error;
      cancelled = true;
    } finally {
      reportSkuProgress({
        phase: cancelled || run.cancelRequested ? "cancelling" : "restoring",
        current: attempted,
        total: upperBound,
        uniqueGalleryCount: latestGalleryCount,
        failureCount: failures.length,
        excludedOptionCount,
        linkedProductOptionCount
      });
      await restoreSkuSelection(initialSelection);
    }
    if (cancelled || run.cancelRequested) {
      reportSkuProgress({
        phase: "cancelled",
        current: attempted,
        total: upperBound,
        uniqueGalleryCount: latestGalleryCount,
        failureCount: failures.length,
        excludedOptionCount,
        linkedProductOptionCount
      });
      throw new SkuCollectionCancelledError();
    }
    const restoredOriginalSelection = initialSelection.every((row) => skuSelectionMatches(row.name, row.value));
    const restored = first;
    if (!snapshots.size) snapshots.set(TmallModel.skuSnapshotKey(first), skuSnapshotFromProduct(first, "fallback_current_selection"));
    const skuSnapshots = assignSkuGalleryIds([...snapshots.values()]);
    const uniqueGalleryCount = new Set(skuSnapshots.map((row) => row.galleryId)).size;
    const unprocessedCount = Math.max(0, upperBound - attempted);
    const partial = Boolean(failures.length || unprocessedCount || !restoredOriginalSelection);
    reportSkuProgress({
      phase: partial ? "partial" : "complete",
      current: attempted,
      total: upperBound,
      uniqueGalleryCount,
      failureCount: failures.length,
      excludedOptionCount,
      linkedProductOptionCount
    });
    return {
      ...restored,
      skuSnapshots,
      skuCollectionState: partial ? "partial_all_visible_skus" : "complete_all_visible_skus",
      completionState: partial ? "partial_all_sku_snapshots" : restored.completionState,
      skuCollectionSummary: {
        detectedGroupCount: initialGroups.length,
        expectedCombinationUpperBound: upperBound,
        attemptedCount: attempted,
        capturedCount: skuSnapshots.length,
        failedCount: failures.length,
        unprocessedCount,
        uniqueGalleryCount,
        excludedOptionCount,
        linkedProductOptionCount,
        restoredOriginalSelection,
        failures
      }
    };
  }

  async function collectProduct(requestedModules = ["overview"], options = {}) {
    const modules = TmallModel.unique(requestedModules);
    const needsSkuTraversal = options.allSkus === true
      && modules.some((module) => ["overview", "product_data", "main_images", "video"].includes(module));
    if (!needsSkuTraversal) {
      if (modules.includes("main_images")) await waitForSkuStable();
      return collectSingleProduct(modules);
    }
    try {
      return await collectAllSkuProduct(modules);
    } catch (error) {
      if (!isSkuCollectionCancelled(error)) {
        reportSkuProgress({ phase: "error", currentLabel: error?.message || String(error) });
      }
      throw error;
    }
  }

  function findReviewRoot() {
    let best = null;
    let bestHeight = -1;
    for (const candidate of document.querySelectorAll('div[class*="comments--"]')) {
      if (!visible(candidate)) continue;
      const height = Number(candidate.scrollHeight || 0);
      if (height > bestHeight) {
        best = candidate;
        bestHeight = height;
      }
    }
    return best;
  }

  function exactVisibleText(label) {
    return [...document.querySelectorAll("*")].filter((element) => visible(element) && clean(element.textContent) === label);
  }

  function reviewPanelState() {
    const root = findReviewRoot();
    const cards = root ? root.querySelectorAll('[class*="Comment--"]').length : 0;
    const scrollable = Boolean(root && root.scrollHeight > root.clientHeight + 100);
    const totalHint = Number(clean(document.body?.innerText).match(/(\d+)\s*人评价/)?.[1] || 0);
    const hasOpenButton = exactVisibleText("查看全部评价").length > 0;
    const inExpandedSurface = Boolean(root && [root, ...function ancestors(element) {
      const rows = [];
      let current = element?.parentElement;
      while (current && rows.length < 8) {
        rows.push(current);
        current = current.parentElement;
      }
      return rows;
    }(root)].some((element) => {
      const className = typeof element.className === "string" ? element.className : "";
      const style = getComputedStyle(element);
      return element.getAttribute("role") === "dialog"
        || /(?:drawer|dialog|modal|popup|overlay)/i.test(className)
        || style.position === "fixed";
    }));
    return {
      ready: Boolean(root && cards > 0 && (
        inExpandedSurface
        || (scrollable && cards > 2)
        || (!hasOpenButton && totalHint > 0 && totalHint <= cards)
      )),
      previewCount: cards,
      totalHint,
      hasOpenButton,
      inExpandedSurface,
      root
    };
  }

  function guideOpenReviewPanel() {
    const target = exactVisibleText("查看全部评价")[0] || exactVisibleText("全部评价")[0];
    if (!target) return reviewPanelState();
    target.scrollIntoView({ block: "center", behavior: "smooth" });
    const previousOutline = target.style.outline;
    const previousOffset = target.style.outlineOffset;
    target.style.outline = "4px solid #ff7a00";
    target.style.outlineOffset = "5px";
    setTimeout(() => {
      target.style.outline = previousOutline;
      target.style.outlineOffset = previousOffset;
    }, 8000);
    return reviewPanelState();
  }

  function readReviewCard(card) {
    const text = clean(card.innerText);
    const lines = (card.innerText || "").split(/\n+/).map(clean).filter(Boolean);
    const username = clean(card.querySelector('[class*="userName--"]')?.textContent || lines[0] || "");
    const contentNodes = [...card.querySelectorAll('[class^="content--"],[class*=" content--"]')]
      .filter(visible).map((element) => ({
        text: clean(element.textContent),
        role: element.closest('[class*="append--"]') ? "followup" : "review",
        relative_event: clean(element.closest('[class*="append--"]')?.textContent).match(/\d+\s*天后追评|追评/)?.[0] || ""
      })).filter((row) => row.text);
    const seen = new Set();
    const contents = contentNodes.filter((row) => {
      const key = `${row.role}\u241f${row.text}`;
      if (row.text.length < 2 || seen.has(key)) return false;
      seen.add(key);
      return true;
    });
    const headerLines = (card.querySelector('[class*="header--"]')?.innerText || "").split(/\n+/).map(clean).filter(Boolean);
    const purchasedLine = headerLines.find((line) => /已购[：:]/.test(line)) || lines.find((line) => /已购[：:]/.test(line)) || "";
    const purchasedIndex = purchasedLine.search(/已购[：:]/);
    const purchasedSku = purchasedIndex >= 0 ? purchasedLine.slice(purchasedIndex) : purchasedLine;
    const datePrefix = purchasedIndex > 0 ? clean(purchasedLine.slice(0, purchasedIndex).replace(/[|·]+$/, "")) : "";
    const dates = [datePrefix, ...[...text.matchAll(/(?:20\d{2}(?:[-/.年]\d{1,2})?(?:[-/.月]\d{1,2}日?)?|\d{1,2}[-/.]\d{1,2}|\d+\s*(?:天|月|年)前)(?:\s+\d{1,2}:\d{2})?/g)].map((match) => match[0])].filter(Boolean);
    const platformReviewId = card.getAttribute("data-review-id") || card.getAttribute("data-id") || card.id || "";
    const media = [...card.querySelectorAll("img,video,video source")]
      .filter((element) => !element.closest('[class*="userInfo" i],[class*="avatar" i],[class*="header--"]'))
      .map((element) => ({
        kind: element.tagName === "IMG" ? "image" : "video",
        src: element.currentSrc || element.src || element.getAttribute("src") || ""
      })).filter((row) => TmallModel.safeMediaUrl(row.src, row.kind));
    return { username, contents, dates, purchased_sku: purchasedSku, platform_review_id: platformReviewId, media };
  }

  function foldedCount() {
    const match = clean(document.body?.innerText).match(/已折叠\s*([0-9]+)\s*条/);
    return match ? Number(match[1]) : 0;
  }

  async function finishReviews(run, detail) {
    const finished = await chrome.runtime.sendMessage({
      type: "FINISH_TMALL_REVIEWS",
      taskId: run.taskId,
      tabId: run.tabId,
      itemId: run.itemId,
      ...detail
    }).catch((error) => ({ ok: false, error: error?.message || String(error) }));
    if (run.autoExport) {
      try {
        if (!finished?.ok) throw new Error(finished?.error || "评价任务完成状态保存失败");
        const exported = await chrome.runtime.sendMessage({
          type: "EXPORT_TMALL_REVIEWS",
          tabId: run.tabId,
          itemId: run.itemId,
          taskId: run.taskId
        });
        if (!exported?.ok) throw new Error(exported?.error || "评价导出失败");
        setModuleButtonState(run.sourceButton, "success");
        const completionText = finished.task?.completeness === "complete_visible_panel_exhausted"
          ? "当前可见评价列表已加载到底"
          : "已按当前可访问进度导出";
        showModuleToast(`${completionText}，已生成 ${exported.reviewCount} 条评价 Excel。`, "success");
      } catch (error) {
        setModuleButtonState(run.sourceButton, "error");
        showModuleToast(error?.message || String(error), "error");
      } finally {
        drawerDownloadBusy = false;
        setTimeout(() => setModuleButtonState(run.sourceButton, "idle"), 1800);
      }
    }
    if (reviewRun === run) reviewRun = null;
  }

  async function runReviews(run) {
    const state = reviewPanelState();
    const root = state.root;
    if (!state.ready || !root) {
      guideOpenReviewPanel();
      await finishReviews(run, { completeness: "partial_user_action_required", doneReason: "open_all_reviews_required", exhausted: false, foldedCount: 0 });
      return;
    }
    let noGrowthRounds = 0;
    let scrollActions = 0;
    let savedCount = Number(run.savedCount || 0);
    while (!run.pauseRequested && scrollActions <= 1200) {
      const cards = [...root.querySelectorAll('[class*="Comment--"]')];
      const rawCards = cards.slice(Math.max(0, cards.length - 250)).map(readReviewCard);
      const response = await chrome.runtime.sendMessage({
        type: "CAPTURE_TMALL_REVIEWS",
        taskId: run.taskId,
        tabId: run.tabId,
        itemId: run.itemId,
        rawCards,
        scrollActions
      });
      const nextSaved = Number(response?.task?.reviewCount ?? savedCount);
      noGrowthRounds = nextSaved === savedCount ? noGrowthRounds + 1 : 0;
      savedCount = nextSaved;
      const atBottom = root.scrollTop + root.clientHeight >= root.scrollHeight - 4;
      if (atBottom && noGrowthRounds >= 3) {
        const hidden = foldedCount();
        await finishReviews(run, {
          completeness: TmallModel.chooseReviewCompleteness({ exhausted: true, foldedCount: hidden }),
          doneReason: hidden ? "platform_folded" : "visible_panel_exhausted",
          exhausted: true,
          foldedCount: hidden,
          scrollActions
        });
        return;
      }
      root.scrollTo({ top: Math.min(root.scrollHeight, root.scrollTop + Math.max(500, root.clientHeight * 0.85)), behavior: "instant" });
      await new Promise((resolve) => setTimeout(resolve, 550));
      scrollActions += 1;
    }
    if (run.pauseRequested) {
      await finishReviews(run, {
        completeness: "partial_user_paused",
        doneReason: "user_paused",
        exhausted: false,
        foldedCount: foldedCount(),
        scrollActions
      });
    } else {
      await finishReviews(run, {
        completeness: "partial_browser_visibility",
        doneReason: "scroll_safety_limit",
        exhausted: false,
        foldedCount: foldedCount(),
        scrollActions
      });
    }
  }

  function findQaRoot() {
    return [...document.querySelectorAll('[class*="AskAnswersWrap--"]')].find(visible) || null;
  }

  function qaPanelState() {
    const root = findQaRoot();
    const questionCount = root ? root.querySelectorAll('[class*="qaItem--"]').length : 0;
    return {
      ready: Boolean(root && questionCount > 0),
      questionCount,
      hasOpenButton: exactVisibleText("查看全部问答").length > 0,
      root
    };
  }

  function guideOpenQaPanel() {
    const target = exactVisibleText("查看全部问答")[0];
    if (!target) return qaPanelState();
    target.scrollIntoView({ block: "center", behavior: "smooth" });
    const previousOutline = target.style.outline;
    const previousOffset = target.style.outlineOffset;
    target.style.outline = "4px solid #ff7a00";
    target.style.outlineOffset = "5px";
    setTimeout(() => {
      target.style.outline = previousOutline;
      target.style.outlineOffset = previousOffset;
    }, 8000);
    return qaPanelState();
  }

  function findQaScrollRoot(root) {
    if (!root) return null;
    const candidates = [root, ...root.querySelectorAll("*")].filter((element) => visible(element)
      && element.scrollHeight > element.clientHeight + 80);
    return candidates.sort((left, right) => (right.scrollHeight - right.clientHeight) - (left.scrollHeight - left.clientHeight))[0] || root;
  }

  function readQaCard(card) {
    const questionNode = card.querySelector('[class*="questionTitle--"]')
      || card.querySelector('[class*="questionSection--"]');
    const question = clean(questionNode?.textContent).replace(/^问\s*/, "");
    const answerNodes = [
      ...card.querySelectorAll('[class*="answerItem--"]'),
      ...card.querySelectorAll('[class*="answerSection--"]')
    ];
    const firstVisibleAnswer = answerNodes.find((answer) => {
      if (!visible(answer)) return false;
      const text = clean(answer.textContent);
      return text && !/买家正在赶来解答/.test(text);
    });
    let answer = null;
    if (firstVisibleAnswer) {
      const buyerTag = clean(firstVisibleAnswer.querySelector(
        '[class*="userTag--"],[class*="initTag--"],[class*="buyerTag--"]'
      )?.textContent);
      const contentNode = firstVisibleAnswer.querySelector('[class*="answerContent--"]')
        || firstVisibleAnswer.querySelector('[class*="initContent--"] [class*="convertEmoji--"]')
        || firstVisibleAnswer.querySelector('[class*="answerText--"]')
        || firstVisibleAnswer.querySelector('[class*="initContent--"]');
      let content = clean(contentNode?.textContent || firstVisibleAnswer.textContent)
        .replace(/查看全部回答.*$/, "");
      if (buyerTag && content.startsWith(buyerTag)) content = clean(content.slice(buyerTag.length));
      if (content && !/买家正在赶来解答/.test(content)) {
        answer = {
          author: clean(firstVisibleAnswer.querySelector(
            '[class*="userNick--"],[class*="userName--"],[class*="answerNick--"]'
          )?.textContent),
          buyer_tag: buyerTag,
          content,
          meta_text: clean(firstVisibleAnswer.querySelector(
            '[class*="answerMeta--"],[class*="timeAgo--"],[class*="skuInfo--"]'
          )?.textContent)
        };
      }
    }
    const answers = answer ? [answer] : [];
    return { question, answers, answer_policy: "visible_first_answer_only" };
  }

  function qaTotalHint(root) {
    const rootText = clean(root?.innerText);
    const bodyText = clean(document.body?.innerText);
    return Number(
      rootText.match(/(?:问大家\s*[·・]?\s*|全部)(\d+)/)?.[1]
      || bodyText.match(/问大家\s*[·・]?\s*(\d+)/)?.[1]
      || 0
    );
  }

  async function finishQa(run, detail) {
    const finished = await chrome.runtime.sendMessage({
      type: "FINISH_TMALL_QA",
      taskId: run.taskId,
      tabId: run.tabId,
      itemId: run.itemId,
      ...detail
    }).catch((error) => ({ ok: false, error: error?.message || String(error) }));
    const paused = finished?.task?.completeness === "partial_user_paused";
    if (run.autoExport && !paused) {
      try {
        if (!finished?.ok) throw new Error(finished?.error || "问大家任务完成状态保存失败");
        const exported = await chrome.runtime.sendMessage({
          type: "EXPORT_TMALL_QA",
          tabId: run.tabId,
          itemId: run.itemId,
          taskId: run.taskId
        });
        if (!exported?.ok) throw new Error(exported?.error || "问大家导出失败");
        setModuleButtonState(run.sourceButton, "success");
        showModuleToast(`已生成 ${exported.questionCount} 个问题、${exported.answerCount} 条展示回答 Excel。`, "success");
      } catch (error) {
        setModuleButtonState(run.sourceButton, "error");
        showModuleToast(error?.message || String(error), "error");
      }
    } else if (run.autoExport && paused) {
      setModuleButtonState(run.sourceButton, "idle");
      showModuleToast(`问大家下载已暂停，已保存 ${Number(finished?.task?.questionCount || 0)} 个问题；可在侧栏继续。`, "warning");
    }
    if (run.autoExport) {
      drawerDownloadBusy = false;
      setTimeout(() => setModuleButtonState(run.sourceButton, "idle"), 1800);
    }
    if (qaRun === run) qaRun = null;
  }

  async function runQa(run) {
    const state = qaPanelState();
    const root = state.root;
    if (!state.ready || !root) {
      guideOpenQaPanel();
      await finishQa(run, {
        completeness: "partial_user_action_required",
        doneReason: "open_all_questions_required",
        exhausted: false,
        scrollActions: 0
      });
      return;
    }
    const scrollRoot = findQaScrollRoot(root);
    let noGrowthRounds = 0;
    let scrollActions = 0;
    let savedCount = Number(run.savedCount || 0);
    while (!run.pauseRequested && scrollActions < 500) {
      const cards = [...root.querySelectorAll('[class*="qaItem--"]')];
      const items = cards.slice(Math.max(0, cards.length - 250)).map(readQaCard).filter((row) => row.question);
      const totalHint = qaTotalHint(root);
      const response = await chrome.runtime.sendMessage({
        type: "CAPTURE_TMALL_QA",
        taskId: run.taskId,
        tabId: run.tabId,
        itemId: run.itemId,
        qa: {
          items,
          total_hint: totalHint,
          exhausted: false,
          answer_policy: "visible_first_answer_only",
          scroll_actions: scrollActions
        },
        scrollActions
      });
      const nextSaved = Number(response?.task?.questionCount ?? savedCount);
      noGrowthRounds = nextSaved === savedCount ? noGrowthRounds + 1 : 0;
      savedCount = nextSaved;
      const atBottom = scrollRoot.scrollTop + scrollRoot.clientHeight >= scrollRoot.scrollHeight - 4;
      if (atBottom && noGrowthRounds >= 3) {
        await finishQa(run, {
          completeness: totalHint && savedCount < totalHint
            ? "partial_visible_count_below_page_hint"
            : "complete_visible_qa_exhausted",
          doneReason: totalHint && savedCount < totalHint
            ? "visible_count_below_page_hint"
            : "visible_question_panel_exhausted",
          exhausted: true,
          totalHint,
          scrollActions
        });
        return;
      }
      scrollRoot.scrollTo({
        top: Math.min(scrollRoot.scrollHeight, scrollRoot.scrollTop + Math.max(420, scrollRoot.clientHeight * 0.78)),
        behavior: "instant"
      });
      await new Promise((resolve) => setTimeout(resolve, 420));
      scrollActions += 1;
    }
    await finishQa(run, run.pauseRequested ? {
      completeness: "partial_user_paused",
      doneReason: "user_paused",
      exhausted: false,
      totalHint: qaTotalHint(root),
      scrollActions
    } : {
      completeness: "partial_browser_visibility",
      doneReason: "scroll_safety_limit",
      exhausted: false,
      totalHint: qaTotalHint(root),
      scrollActions
    });
  }

  function showModuleToast(message, tone = "success") {
    let toast = document.getElementById("brandbai-commerce-module-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "brandbai-commerce-module-toast";
      toast.dataset.brandbaiUi = "1";
      toast.style.cssText = "position:fixed;right:24px;bottom:24px;z-index:2147483647;max-width:360px;box-sizing:border-box;padding:12px 16px;border-radius:12px;color:#fff;font:600 13px/1.6 'Microsoft YaHei','PingFang SC',sans-serif;box-shadow:0 10px 30px rgba(0,0,0,.2);transition:opacity .18s ease,transform .18s ease";
      document.documentElement.appendChild(toast);
    }
    toast.textContent = message;
    toast.style.background = tone === "error" ? "#c9372c" : tone === "progress" ? "#125db2" : tone === "warning" ? "#b36b00" : "#087e5b";
    toast.style.opacity = "1";
    toast.style.transform = "translateY(0)";
    clearTimeout(showModuleToast.hideTimer);
    showModuleToast.hideTimer = setTimeout(() => {
      toast.style.opacity = "0";
      toast.style.transform = "translateY(8px)";
    }, tone === "progress" ? 5000 : 3200);
  }

  function setModuleButtonState(button, state) {
    if (!button) return;
    const label = button.querySelector('[data-brandbai-label]');
    if (label) {
      label.textContent = {
        idle: button.dataset.idleLabel || "下载",
        busy: "处理中…",
        success: "已完成",
        warning: "部分完成",
        error: "重试"
      }[state] || button.dataset.idleLabel || "下载";
    }
    button.disabled = state === "busy";
    button.setAttribute("aria-busy", state === "busy" ? "true" : "false");
    button.style.cursor = state === "busy" ? "wait" : "pointer";
    button.style.background = state === "error" ? "#c9372c" : state === "success" ? "#087e5b" : state === "warning" ? "#b36b00" : "#1677ff";
    button.style.borderColor = state === "error" ? "#c9372c" : state === "success" ? "#087e5b" : state === "warning" ? "#b36b00" : "#1677ff";
  }

  async function runPageModuleDownload(requestedModules, button, menu = null, runOptions = {}) {
    if (!(await requireCurrentDisclosureConsent())) return;
    if (pageModuleBusy || skuCollectionRun) {
      showModuleToast("当前商品下载任务正在进行，请先在右侧栏暂停、取消或等待完成。", "progress");
      return;
    }
    const modules = TmallModel.unique(requestedModules).filter((module) => ["product_data", "main_images", "detail_images", "video"].includes(module));
    if (!modules.length) {
      showModuleToast("请至少选择一个下载模块。", "error");
      return;
    }
    pageModuleBusy = true;
    syncCommerceDownloadLocks();
    const allSkuMainImages = modules.includes("main_images") && runOptions.allSkuMainImages === true;
    setModuleButtonState(button, "busy");
    if (menu) menu.hidden = true;
    const failures = [];
    const completedModules = new Set();
    let keepBusyForZip = false;
    let itemId = "";
    let videoProduct = null;
    try {
      const skuModules = TmallModel.unique(["product_data", ...modules.filter((module) => module !== "detail_images" && module !== "product_data")]);
      const requests = [
        ...(modules.some((module) => module !== "detail_images") ? [{ modules: skuModules, label: allSkuMainImages ? "全部规格与对应主图" : "当前规格商品素材", mergeModule: "overview" }] : []),
        ...(modules.includes("detail_images") ? [{ modules: ["detail_images"], label: "商品详情图", mergeModule: "detail_images" }] : [])
      ];
      for (const request of requests) {
        showModuleToast(allSkuMainImages
          ? `正在读取${request.label}，会依次切换页面可售规格……`
          : `正在读取${request.label}……`, "progress");
        try {
          const product = await collectProduct(request.modules, { allSkus: allSkuMainImages });
          const saved = await chrome.runtime.sendMessage({ type: "SAVE_TMALL_PRODUCT", product, module: request.mergeModule });
          if (!saved?.ok) throw new Error(saved?.error || `${request.label}保存失败`);
          itemId = saved.product?.itemId || product.itemId || itemId;
          if (request.modules.includes("video")) videoProduct = product;
          request.modules.forEach((module) => completedModules.add(module));
        } catch (error) {
          failures.push({ name: request.label, error: error?.message || String(error) });
        }
      }
      if (!itemId || !completedModules.size) throw new Error(failures[0]?.error || "当前模块尚未加载完成，请稍后重试");
      if (modules.length === 1 && modules[0] === "product_data") {
        const response = await chrome.runtime.sendMessage({ type: "EXPORT_TMALL_PRODUCT", itemId, scope: "product_data_only" });
        if (!response?.ok) throw new Error(response?.error || "商品资料导出失败");
        setModuleButtonState(button, "success");
        showModuleToast("商品资料 Excel 已开始下载。", "success");
        return;
      }
      const options = {
        mainImages: completedModules.has("main_images"),
        detailImages: completedModules.has("detail_images"),
        video: completedModules.has("video"),
        allSkuMainImages
      };
      const resolvedVideos = options.video
        ? await resolveVideoGroups(videoProduct?.media?.videos || [])
        : [];
      const response = await chrome.runtime.sendMessage({
        type: "DOWNLOAD_TMALL_PACKAGE",
        mode: "module",
        itemId,
        options,
        videoCandidates: resolvedVideos,
        collectionFailures: failures
      });
      if (!response?.ok) throw new Error(response?.error || "商品模块下载创建失败");
      if (!response?.jobId) throw new Error("商品模块下载缺少任务编号，请重试");
      activePageModuleJob = { jobId: response.jobId, button };
      keepBusyForZip = true;
      setModuleButtonState(button, "busy");
      showModuleToast("已读取所选模块，正在生成 ZIP，完成后会自动下载。", "progress");
    } catch (error) {
      setModuleButtonState(button, "error");
      showModuleToast(error?.message || String(error), "error");
    } finally {
      if (!keepBusyForZip) {
        pageModuleBusy = false;
        syncCommerceDownloadLocks();
        setTimeout(() => setModuleButtonState(button, "idle"), 1800);
      }
    }
  }

  function ensureModuleRootPosition(root) {
    if (!root || root.dataset.brandbaiPositionReady === "1") return;
    if (getComputedStyle(root).position === "static") root.style.position = "relative";
    root.dataset.brandbaiPositionReady = "1";
  }

  function createModuleTrigger(label) {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.brandbaiUi = "1";
    button.dataset.brandbaiButtonVariant = "pill";
    button.dataset.idleLabel = label;
    button.innerHTML = `<img data-brandbai-logo alt="" src="${chrome.runtime.getURL("assets/brandbai-logo.png")}"><span data-brandbai-label>${label}</span>`;
    button.title = `BrandBAI：${label}`;
    button.setAttribute("aria-label", `BrandBAI：${label}`);
    button.style.cssText = "box-sizing:border-box;height:36px;min-width:126px;padding:0 13px 0 5px;border:1px solid #1677ff;border-radius:18px;background:#1677ff;color:#fff;font:700 13px/1 'Microsoft YaHei','PingFang SC',sans-serif;box-shadow:0 4px 14px rgba(22,119,255,.22);cursor:pointer;white-space:nowrap;display:inline-flex;gap:7px;align-items:center;justify-content:flex-start;transition:transform .15s ease,filter .15s ease";
    button.querySelector('[data-brandbai-logo]').style.cssText = "width:26px;height:26px;display:block;flex:0 0 26px;border-radius:50%;object-fit:cover";
    button.addEventListener("mouseenter", () => { if (!button.disabled) { button.style.transform = "translateY(-1px)"; button.style.filter = "brightness(1.08)"; } });
    button.addEventListener("mouseleave", () => { button.style.transform = ""; button.style.filter = ""; });
    button.addEventListener("focus", () => { button.style.outline = "3px solid rgba(84,185,255,.55)"; button.style.outlineOffset = "2px"; });
    button.addEventListener("blur", () => { button.style.outline = ""; button.style.outlineOffset = ""; });
    return button;
  }

  function moduleButtonRight(root) {
    return root.querySelector(".overview_download_button") ? 52 : 8;
  }

  function installMainModuleButton(root) {
    let host = root.querySelector('[data-brandbai-module-entry="main"]');
    if (host) {
      host.style.right = `${moduleButtonRight(root)}px`;
      return;
    }
    ensureModuleRootPosition(root);
    host = document.createElement("div");
    host.dataset.brandbaiUi = "1";
    host.dataset.brandbaiModuleEntry = "main";
    host.style.cssText = `position:absolute;right:${moduleButtonRight(root)}px;top:8px;z-index:2147483600;font-family:'Microsoft YaHei','PingFang SC',sans-serif`;
    const trigger = createModuleTrigger("下载主图/视频");
    const menu = document.createElement("div");
    menu.hidden = true;
    menu.dataset.brandbaiModuleMenu = "1";
    menu.style.cssText = "position:absolute;right:0;top:46px;width:176px;box-sizing:border-box;padding:12px;border:1px solid #dfe7f2;border-radius:12px;background:#fff;color:#183153;box-shadow:0 10px 28px rgba(16,43,77,.2);font:500 13px/1.5 'Microsoft YaHei','PingFang SC',sans-serif";
    menu.innerHTML = `<label style="display:flex;align-items:center;gap:8px;margin-bottom:8px;cursor:pointer;font-weight:700"><input data-brandbai-choice="main_images" type="checkbox" checked>下载商品主图</label><div style="margin:0 0 11px 24px;padding:8px 9px;border-radius:9px;background:#f5f8fc"><label style="display:flex;align-items:center;gap:7px;margin-bottom:7px;cursor:pointer"><input data-brandbai-sku-scope="current" name="brandbai-sku-scope" type="radio" value="current" checked>当前规格（推荐）</label><label style="display:flex;align-items:center;gap:7px;cursor:pointer"><input data-brandbai-sku-scope="all" name="brandbai-sku-scope" type="radio" value="all">全部规格（耗时较长）</label></div><label style="display:flex;align-items:center;gap:8px;margin-bottom:11px;cursor:pointer"><input data-brandbai-choice="video" type="checkbox" checked>下载商品视频</label><button data-brandbai-start type="button" style="width:100%;height:34px;border:0;border-radius:9px;background:#1677ff;color:#fff;font:700 13px 'Microsoft YaHei','PingFang SC',sans-serif;cursor:pointer">开始下载</button>`;
    trigger.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      event.stopPropagation();
      menu.hidden = !menu.hidden;
    });
    menu.addEventListener("click", (event) => event.stopPropagation());
    menu.querySelector("[data-brandbai-start]").addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      const modules = [...menu.querySelectorAll("[data-brandbai-choice]:checked")].map((input) => input.dataset.brandbaiChoice);
      const allSkuMainImages = menu.querySelector('[data-brandbai-sku-scope]:checked')?.value === "all";
      runPageModuleDownload(modules, trigger, menu, { allSkuMainImages });
    });
    host.append(trigger, menu);
    root.appendChild(host);
  }

  function installDirectModuleButton(root, slot, label, module) {
    let host = root.querySelector(`[data-brandbai-module-entry="${slot}"]`);
    if (host) {
      host.style.right = `${moduleButtonRight(root)}px`;
      return;
    }
    ensureModuleRootPosition(root);
    host = document.createElement("div");
    host.dataset.brandbaiUi = "1";
    host.dataset.brandbaiModuleEntry = slot;
    host.style.cssText = `position:absolute;right:${moduleButtonRight(root)}px;top:-10px;z-index:2147483600`;
    const button = createModuleTrigger(label);
    button.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      event.stopPropagation();
      runPageModuleDownload([module], button);
    });
    host.appendChild(button);
    root.appendChild(host);
  }

  function installPageModuleButtons() {
    if (!disclosureAccepted) return;
    const roots = productModuleRoots();
    if (roots.main) installMainModuleButton(roots.main);
    if (roots.parameters) installDirectModuleButton(roots.parameters, "product-data", "下载商品资料", "product_data");
    if (roots.detail) installDirectModuleButton(roots.detail, "detail-images", "下载图文详情", "detail_images");
    installExpandedReviewButton();
    installExpandedQaButton();
    if (!moduleOutsideClickInstalled) {
      moduleOutsideClickInstalled = true;
      document.addEventListener("click", () => {
        document.querySelectorAll('[data-brandbai-module-menu="1"]').forEach((menu) => { menu.hidden = true; });
      });
    }
    syncCommerceDownloadLocks();
  }

  function startPageModuleButtons() {
    requireCurrentDisclosureConsent().then((accepted) => {
      if (accepted) installPageModuleButtons();
    }).catch(() => {});
    if (!moduleButtonTimer) moduleButtonTimer = setInterval(installPageModuleButtons, 1400);
  }

  function createDrawerDownloadButton(label) {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.brandbaiUi = "1";
    button.dataset.brandbaiButtonVariant = "pill";
    button.dataset.idleLabel = label;
    button.innerHTML = `<img data-brandbai-logo alt="" src="${chrome.runtime.getURL("assets/brandbai-logo.png")}"><span data-brandbai-label>${label}</span>`;
    button.title = `BrandBAI：${label}`;
    button.setAttribute("aria-label", `BrandBAI：${label}`);
    button.style.cssText = "box-sizing:border-box;height:34px;min-width:112px;padding:0 13px 0 5px;border:1px solid #1677ff;border-radius:17px;background:#1677ff;color:#fff;font:700 13px/1 'Microsoft YaHei','PingFang SC',sans-serif;box-shadow:0 4px 12px rgba(22,119,255,.2);cursor:pointer;white-space:nowrap;display:inline-flex;gap:7px;align-items:center;justify-content:flex-start;flex:0 0 auto;transition:transform .15s ease,filter .15s ease";
    button.querySelector('[data-brandbai-logo]').style.cssText = "width:24px;height:24px;display:block;flex:0 0 24px;border-radius:50%;object-fit:cover";
    button.addEventListener("mouseenter", () => { if (!button.disabled) { button.style.transform = "translateY(-1px)"; button.style.filter = "brightness(1.08)"; } });
    button.addEventListener("mouseleave", () => { button.style.transform = ""; button.style.filter = ""; });
    button.addEventListener("focus", () => { button.style.outline = "3px solid rgba(84,185,255,.5)"; button.style.outlineOffset = "2px"; });
    button.addEventListener("blur", () => { button.style.outline = ""; button.style.outlineOffset = ""; });
    return button;
  }

  async function ensureProductForEvidenceExport() {
    const product = await collectProduct(["product_data"]);
    const saved = await chrome.runtime.sendMessage({ type: "SAVE_TMALL_PRODUCT", product, module: "product_data" });
    if (!saved?.ok) throw new Error(saved?.error || "商品基础资料保存失败");
    return saved.product;
  }

  async function downloadReviewsFromDrawer(button) {
    if (!(await requireCurrentDisclosureConsent())) return;
    if (drawerDownloadBusy || reviewRun || qaRun) {
      showModuleToast("评价或问答下载已经在运行。", "progress");
      return;
    }
    const state = reviewPanelState();
    if (!state.ready || !state.root) {
      showModuleToast("请先打开“查看全部评价”展开层。", "error");
      return;
    }
    drawerDownloadBusy = true;
    setModuleButtonState(button, "busy");
    try {
      const product = await ensureProductForEvidenceExport();
      const response = await chrome.runtime.sendMessage({
        type: "START_TMALL_TASK",
        itemId: product.itemId,
        sourceUrl: product.sourceUrl || location.href,
        sourceTitle: product.title
      });
      if (!response?.ok) throw new Error(response?.error || "评价任务创建失败");
      reviewRun = {
        taskId: response.task.id,
        tabId: Number(response.task.tabId),
        itemId: product.itemId,
        savedCount: Number(response.task.reviewCount || 0),
        pauseRequested: false,
        autoExport: true,
        sourceButton: button
      };
      showModuleToast("正在读取评价展开层；完成或遇到平台边界后会自动导出 Excel。", "progress");
      runReviews(reviewRun).catch((error) => finishReviews(reviewRun, {
        completeness: "partial_browser_visibility",
        doneReason: error?.message || String(error),
        exhausted: false,
        foldedCount: foldedCount()
      }));
    } catch (error) {
      drawerDownloadBusy = false;
      setModuleButtonState(button, "error");
      showModuleToast(error?.message || String(error), "error");
      setTimeout(() => setModuleButtonState(button, "idle"), 1800);
    }
  }

  async function downloadQaFromDrawer(button) {
    if (!(await requireCurrentDisclosureConsent())) return;
    if (drawerDownloadBusy || reviewRun || qaRun) {
      showModuleToast("评价或问答下载已经在运行。", "progress");
      return;
    }
    const state = qaPanelState();
    if (!state.ready || !state.root) {
      showModuleToast("请先打开“查看全部问答”展开层。", "error");
      return;
    }
    drawerDownloadBusy = true;
    setModuleButtonState(button, "busy");
    try {
      const product = await ensureProductForEvidenceExport();
      const response = await chrome.runtime.sendMessage({
        type: "START_TMALL_TASK",
        taskKind: "qa",
        itemId: product.itemId,
        sourceUrl: product.sourceUrl || location.href,
        sourceTitle: product.title
      });
      if (!response?.ok) throw new Error(response?.error || "问大家任务创建失败");
      qaRun = {
        taskId: response.task.id,
        tabId: Number(response.task.tabId),
        itemId: product.itemId,
        savedCount: Number(response.task.questionCount || 0),
        pauseRequested: false,
        autoExport: true,
        sourceButton: button
      };
      await chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" }).catch(() => {});
      showModuleToast("正在读取当前展示的问答；可在侧栏查看进度、暂停或继续。", "progress");
      const run = qaRun;
      runQa(run).catch((error) => finishQa(run, {
        completeness: "partial_browser_visibility",
        doneReason: error?.message || String(error),
        exhausted: false,
        scrollActions: 0
      }));
    } catch (error) {
      qaRun = null;
      drawerDownloadBusy = false;
      setModuleButtonState(button, "error");
      showModuleToast(error?.message || String(error), "error");
      setTimeout(() => setModuleButtonState(button, "idle"), 1800);
    }
  }

  function installExpandedReviewButton() {
    const drawer = [...document.querySelectorAll('[class*="Drawer--"],[class*="drawer" i]')].find((element) =>
      visible(element) && getComputedStyle(element).position === "fixed"
      && element.querySelector('[class*="comments--"]')
      && clean(element.querySelector('[class*="titleWrapper--"]')?.textContent).startsWith("用户评价")
    );
    const title = drawer?.querySelector('[class*="titleWrapper--"]');
    if (!title || title.querySelector('[data-brandbai-module-entry="reviews"]')) return;
    const host = document.createElement("span");
    host.dataset.brandbaiUi = "1";
    host.dataset.brandbaiModuleEntry = "reviews";
    host.style.cssText = "display:inline-flex;align-items:center;margin-left:12px;flex:0 0 auto";
    const button = createDrawerDownloadButton("下载评价");
    button.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      event.stopPropagation();
      downloadReviewsFromDrawer(button);
    });
    host.appendChild(button);
    title.appendChild(host);
  }

  function installExpandedQaButton() {
    const drawer = [...document.querySelectorAll('[class*="askAnswerInfoDrawer--"],[class*="drawer" i]')].find((element) =>
      visible(element) && getComputedStyle(element).position === "fixed" && element.querySelector('[class*="AskAnswersWrap--"]')
    );
    const header = drawer?.querySelector('[class*="headerWrap--"]');
    if (!header || header.querySelector('[data-brandbai-module-entry="qa"]')) return;
    const host = document.createElement("span");
    host.dataset.brandbaiUi = "1";
    host.dataset.brandbaiModuleEntry = "qa";
    host.style.cssText = "display:inline-flex;align-items:center;margin-left:12px;margin-right:12px;flex:0 0 auto";
    const button = createDrawerDownloadButton("下载问答");
    button.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      event.stopPropagation();
      downloadQaFromDrawer(button);
    });
    host.appendChild(button);
    const search = header.querySelector('[class*="searchWrap--"]');
    header.insertBefore(host, search || null);
  }

  async function collectQaRaw() {
    const root = findQaRoot();
    if (!root) throw new Error("请先在商品页点击“查看全部问答”，打开问答列表后再下载");
    const scrollRoot = findQaScrollRoot(root);
    const questionMap = new Map();
    let noGrowthRounds = 0;
    let previousQuestionCount = 0;
    let scrollActions = 0;
    while (scrollActions < 500) {
      const cards = [...root.querySelectorAll('[class*="qaItem--"]')];
      for (const card of cards) {
        const row = readQaCard(card);
        if (!row.question) continue;
        const existing = questionMap.get(row.question);
        if (!existing) {
          questionMap.set(row.question, {
            question: row.question,
            answers: row.answers.slice(0, 1),
            answer_policy: "visible_first_answer_only"
          });
        } else if (!existing.answers.length && row.answers.length) {
          existing.answers = row.answers.slice(0, 1);
        }
      }
      const currentCount = questionMap.size;
      noGrowthRounds = currentCount === previousQuestionCount ? noGrowthRounds + 1 : 0;
      previousQuestionCount = currentCount;
      const atBottom = scrollRoot.scrollTop + scrollRoot.clientHeight >= scrollRoot.scrollHeight - 4;
      if (atBottom && noGrowthRounds >= 3) break;
      scrollRoot.scrollTo({
        top: Math.min(scrollRoot.scrollHeight, scrollRoot.scrollTop + Math.max(420, scrollRoot.clientHeight * 0.78)),
        behavior: "instant"
      });
      await new Promise((resolve) => setTimeout(resolve, 420));
      scrollActions += 1;
    }
    const totalHint = qaTotalHint(root);
    const exhausted = scrollRoot.scrollTop + scrollRoot.clientHeight >= scrollRoot.scrollHeight - 4;
    return {
      items: [...questionMap.values()],
      total_hint: totalHint,
      exhausted,
      answer_policy: "visible_first_answer_only",
      scroll_actions: scrollActions
    };
  }

  function installFloatingButton() {
    if (floatingRoot || document.getElementById("brandbai-commerce-entry")) return;
    floatingRoot = document.createElement("button");
    floatingRoot.id = "brandbai-commerce-entry";
    floatingRoot.type = "button";
    floatingRoot.title = "按住可拖动位置；点击下载商品";
    floatingRoot.setAttribute("aria-label", "打开电商采集大师：下载商品");
    floatingRoot.innerHTML = `<img alt="BrandBAI" src="${chrome.runtime.getURL("assets/brandbai-logo.png")}"><span>下载商品</span><span class="brandbai-commerce-note">免费</span>`;
    floatingRoot.style.cssText = "position:fixed;right:24px;top:150px;z-index:2147483647;box-sizing:border-box;height:42px;display:inline-flex;align-items:center;gap:8px;padding:0 13px 0 7px;border:1px solid #1677ff;border-radius:13px;background:#1677ff;color:#fff;font:700 13px/1 'Microsoft YaHei','PingFang SC',sans-serif;white-space:nowrap;box-shadow:0 8px 20px rgba(16,88,183,.28);cursor:grab;touch-action:none;user-select:none;transition:transform .16s ease,filter .16s ease";
    floatingRoot.querySelector("img").style.cssText = "width:28px;height:28px;display:block;flex:0 0 28px;border-radius:50%;object-fit:cover";
    floatingRoot.querySelector(".brandbai-commerce-note").style.cssText = "font-size:10px;font-weight:500;color:#d7ecff;margin-left:1px";
    floatingRoot.addEventListener("mouseenter", () => { floatingRoot.style.filter = "brightness(1.1)"; floatingRoot.style.transform = "translateY(-1px)"; });
    floatingRoot.addEventListener("mouseleave", () => { if (!drag) { floatingRoot.style.filter = ""; floatingRoot.style.transform = ""; } });
    floatingRoot.addEventListener("focus", () => { floatingRoot.style.outline = "3px solid rgba(84,185,255,.5)"; floatingRoot.style.outlineOffset = "3px"; });
    floatingRoot.addEventListener("blur", () => { floatingRoot.style.outline = ""; floatingRoot.style.outlineOffset = ""; });
    let drag = null;
    let suppressClick = false;
    floatingRoot.addEventListener("pointerdown", (event) => {
      const rect = floatingRoot.getBoundingClientRect();
      drag = { x: event.clientX - rect.left, y: event.clientY - rect.top, startX: event.clientX, startY: event.clientY, moved: false };
      floatingRoot.style.cursor = "grabbing";
      floatingRoot.style.transform = "none";
      floatingRoot.setPointerCapture(event.pointerId);
    });
    floatingRoot.addEventListener("pointermove", (event) => {
      if (!drag) return;
      if (!drag.moved && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 5) return;
      drag.moved = true;
      floatingRoot.style.left = `${Math.max(8, Math.min(innerWidth - floatingRoot.offsetWidth - 8, event.clientX - drag.x))}px`;
      floatingRoot.style.top = `${Math.max(8, Math.min(innerHeight - floatingRoot.offsetHeight - 8, event.clientY - drag.y))}px`;
      floatingRoot.style.right = "auto";
    });
    const finishDrag = () => {
      if (!drag) return;
      suppressClick = drag.moved;
      if (drag.moved) {
        const rect = floatingRoot.getBoundingClientRect();
        chrome.storage.local.set({ [LAUNCHER_POSITION_KEY]: { left: rect.left, top: rect.top } }).catch(() => {});
      }
      drag = null;
      floatingRoot.style.cursor = "grab";
      floatingRoot.style.filter = "";
      floatingRoot.style.transform = "";
    };
    floatingRoot.addEventListener("pointerup", finishDrag);
    floatingRoot.addEventListener("pointercancel", finishDrag);
    floatingRoot.addEventListener("click", async (event) => {
      if (!event.isTrusted) return;
      if (suppressClick) {
        suppressClick = false;
        return;
      }
      await chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" }).catch(() => {});
    });
    document.documentElement.appendChild(floatingRoot);
    chrome.storage.local.get(LAUNCHER_POSITION_KEY).then((result) => {
      const position = result?.[LAUNCHER_POSITION_KEY];
      if (!position || !Number.isFinite(position.left) || !Number.isFinite(position.top)) return;
      floatingRoot.style.left = `${Math.max(8, Math.min(innerWidth - floatingRoot.offsetWidth - 8, position.left))}px`;
      floatingRoot.style.top = `${Math.max(8, Math.min(innerHeight - floatingRoot.offsetHeight - 8, position.top))}px`;
      floatingRoot.style.right = "auto";
    }).catch(() => {});
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (!message || typeof message !== "object") return false;
    if (activePageModuleJob && message.jobId === activePageModuleJob.jobId) {
      if (message.type === "BATCH_ZIP_DOWNLOAD_STARTED") {
        showModuleToast("ZIP 已生成，正在保存到浏览器下载目录……", "progress");
        return false;
      }
      if (message.type === "BATCH_ZIP_DONE") {
        const button = activePageModuleJob.button;
        activePageModuleJob = null;
        pageModuleBusy = false;
        syncCommerceDownloadLocks();
        const outcome = BatchOutcome.classify(message);
        setModuleButtonState(button, outcome.hasRealGap ? "warning" : "success");
        const gapParts = [
          outcome.unavailableCount ? `${outcome.unavailableCount} 项页面未提供` : "",
          outcome.failureCount ? `${outcome.failureCount} 项下载失败` : "",
          outcome.pendingCount ? `${outcome.pendingCount} 项尚未处理` : ""
        ].filter(Boolean);
        const filteredPart = outcome.qualityExcludedCount ? `另已过滤 ${outcome.qualityExcludedCount} 项无效素材` : "";
        showModuleToast(
          outcome.hasRealGap
            ? `商品模块 ZIP 部分完成：${[...gapParts, filteredPart].filter(Boolean).join("、")}；请查看压缩包说明。`
            : outcome.qualityOnly
              ? `商品模块 ZIP 下载完成：已自动过滤 ${outcome.qualityExcludedCount} 项无效素材，不计为资料缺口；详情见压缩包说明。`
            : `商品模块 ZIP 下载完成：${clean(message.filename) || "已保存"}`,
          outcome.tone
        );
        setTimeout(() => setModuleButtonState(button, "idle"), 1800);
        return false;
      }
      if (message.type === "BATCH_ZIP_FAILED") {
        const button = activePageModuleJob.button;
        activePageModuleJob = null;
        pageModuleBusy = false;
        syncCommerceDownloadLocks();
        setModuleButtonState(button, "error");
        showModuleToast(`商品模块 ZIP 未完成：${clean(message.error) || "请重试"}`, "error");
        setTimeout(() => setModuleButtonState(button, "idle"), 3200);
        return false;
      }
    }
    if (message.type === "PING_TMALL") {
      requireCurrentDisclosureConsent()
        .then((accepted) => sendResponse({ ok: true, page: accepted ? pageSummary() : limitedPageSummary() }))
        .catch(() => sendResponse({ ok: true, page: limitedPageSummary() }));
      return true;
    }
    if (message.type === "GET_TMALL_SKU_COLLECTION_STATE") {
      sendResponse({ ok: true, ...skuCollectionState() });
      return false;
    }
    if (message.type === "CONTROL_TMALL_SKU_COLLECTION") {
      sendResponse(controlSkuCollection(clean(message.action)));
      return false;
    }
    if (message.type === "COLLECT_TMALL_PRODUCT") {
      const modules = ["product_data", "main_images"];
      if (message.loadDetails) modules.push("detail_images");
      if (message.loadVideo) modules.push("video");
      requireCurrentDisclosureConsent().then((accepted) => {
        if (!accepted) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
        return collectProduct(modules, { allSkus: true });
      })
        .then((product) => sendResponse({ ok: true, product }))
        .catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "COLLECT_TMALL_MODULE") {
      requireCurrentDisclosureConsent().then((accepted) => {
        if (!accepted) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
        const modules = Array.isArray(message.modules) && message.modules.length
          ? message.modules.map(clean).filter(Boolean)
          : [clean(message.module) || "overview"];
        return collectProduct(modules, { allSkus: message.allSkus === true });
      })
        .then((product) => sendResponse({ ok: true, product }))
        .catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "RESOLVE_TMALL_VIDEOS") {
      requireCurrentDisclosureConsent().then((accepted) => {
        if (!accepted) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
        return resolveVideoGroups(message.videos || []);
      })
        .then((videoCandidates) => sendResponse({ ok: true, videoCandidates }))
        .catch(() => sendResponse({ ok: false, videoCandidates: [] }));
      return true;
    }
    if (message.type === "CHECK_TMALL_REVIEWS_READY") {
      requireCurrentDisclosureConsent().then((accepted) => {
        if (!accepted) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
        const state = reviewPanelState();
        return { ok: true, ready: state.ready, previewCount: state.previewCount, hasOpenButton: state.hasOpenButton };
      }).then(sendResponse).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "GUIDE_TMALL_OPEN_REVIEWS") {
      requireCurrentDisclosureConsent().then((accepted) => {
        if (!accepted) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
        const state = guideOpenReviewPanel();
        return { ok: true, ready: state.ready, previewCount: state.previewCount, hasOpenButton: state.hasOpenButton };
      }).then(sendResponse).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "CHECK_TMALL_QA_READY") {
      requireCurrentDisclosureConsent().then((accepted) => {
        if (!accepted) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
        const state = qaPanelState();
        return { ok: true, ready: state.ready, questionCount: state.questionCount, hasOpenButton: state.hasOpenButton };
      }).then(sendResponse).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "GUIDE_TMALL_OPEN_QA") {
      requireCurrentDisclosureConsent().then((accepted) => {
        if (!accepted) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
        const state = guideOpenQaPanel();
        return { ok: true, ready: state.ready, questionCount: state.questionCount, hasOpenButton: state.hasOpenButton };
      }).then(sendResponse).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "COLLECT_TMALL_QA") {
      requireCurrentDisclosureConsent().then((accepted) => {
        if (!accepted) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
        return collectQaRaw();
      })
        .then((qa) => sendResponse({ ok: true, qa }))
        .catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "START_TMALL_QA") {
      (async () => {
        if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
        if (qaRun) return { ok: false, error: "问大家下载已经在运行" };
        if (reviewRun) return { ok: false, error: "评价下载已经在运行，请先暂停评价任务" };
        qaRun = {
          taskId: message.taskId,
          tabId: Number(sender.tab?.id || message.tabId),
          itemId: TmallModel.itemIdFromUrl(location.href),
          savedCount: Number(message.savedCount || 0),
          pauseRequested: false,
          autoExport: false
        };
        const run = qaRun;
        runQa(run).catch((error) => finishQa(run, {
          completeness: "partial_browser_visibility",
          doneReason: error?.message || String(error),
          exhausted: false,
          scrollActions: 0
        }));
        return { ok: true, accepted: true };
      })().then(sendResponse).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "START_TMALL_REVIEWS") {
      (async () => {
        if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
        if (reviewRun) return { ok: false, error: "评价下载已经在运行" };
        reviewRun = {
          taskId: message.taskId,
          tabId: Number(sender.tab?.id || message.tabId),
          itemId: TmallModel.itemIdFromUrl(location.href),
          savedCount: Number(message.savedCount || 0),
          pauseRequested: false
        };
        runReviews(reviewRun).catch((error) => finishReviews(reviewRun, {
          completeness: "partial_browser_visibility",
          doneReason: error?.message || String(error),
          exhausted: false,
          foldedCount: foldedCount()
        }));
        return { ok: true, accepted: true };
      })().then(sendResponse).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "PAUSE_TMALL_REVIEWS") {
      if (reviewRun) reviewRun.pauseRequested = true;
      sendResponse({ ok: true, pausing: Boolean(reviewRun) });
      return false;
    }
    if (message.type === "PAUSE_TMALL_QA") {
      if (qaRun) qaRun.pauseRequested = true;
      sendResponse({ ok: true, pausing: Boolean(qaRun) });
      return false;
    }
    return false;
  });

  const installCommerceUi = () => {
    installFloatingButton();
    startPageModuleButtons();
  };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", installCommerceUi, { once: true });
  } else {
    installCommerceUi();
  }
  chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName !== "local" || !RuntimePolicy.consentStorageKeys().some((key) => Object.hasOwn(changes, key))) return;
    const record = changes[RuntimePolicy.CONSENT_KEY]?.newValue;
    disclosureAccepted = RuntimePolicy.isCurrentConsent({ [RuntimePolicy.CONSENT_KEY]: record });
    if (!disclosureAccepted) {
      mainBridgeInstalled = false;
      if (reviewRun) reviewRun.pauseRequested = true;
      document.querySelectorAll('[data-brandbai-module-entry]').forEach((node) => node.remove());
    } else {
      installPageModuleButtons();
    }
  });
})();
