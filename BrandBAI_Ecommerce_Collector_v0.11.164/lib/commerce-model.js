(function attachCommerceModel(root, factory) {
  const recognitionState = typeof module === "object" && module.exports
    ? require("./recognition-state.js")
    : root.BrandbaiRecognitionState;
  const api = factory(recognitionState);
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiCommerceModel = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildCommerceModel(RecognitionState) {
  "use strict";

  function asText(value, maxLength = 500) {
    return value === null || value === undefined
      ? ""
      : String(value).replace(/\s+/g, " ").trim().slice(0, maxLength);
  }

  function uniqueText(values, maxItems = 120, maxLength = 500) {
    return Array.from(new Set((Array.isArray(values) ? values : [])
      .map((value) => asText(value, maxLength))
      .filter(Boolean))).slice(0, maxItems);
  }

  function safeHttpUrl(value) {
    try {
      const parsed = new URL(asText(value, 4096));
      return ["http:", "https:"].includes(parsed.protocol) ? parsed.href : "";
    } catch (_error) {
      return "";
    }
  }

  function numericId(value) {
    const text = asText(value, 40);
    return /^\d{6,30}$/.test(text) ? text : "";
  }

  function hashText(value) {
    let hash = 2166136261;
    for (const character of asText(value, 8192)) {
      hash ^= character.codePointAt(0);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(16).padStart(8, "0");
  }

  function mediaKey(value) {
    const url = safeHttpUrl(value);
    if (!url) return "";
    try {
      const parsed = new URL(url);
      return `${parsed.hostname.toLowerCase()}${parsed.pathname.split("~tplv-")[0]}`;
    } catch (_error) {
      return url;
    }
  }

  function normalizeImage(value, index = 0) {
    const row = typeof value === "string" ? { url: value } : value || {};
    const url = safeHttpUrl(row.url || row.src);
    if (!url) return null;
    return {
      url,
      key: asText(row.key, 500) || mediaKey(url),
      width: Math.max(0, Number(row.width || 0) || 0),
      height: Math.max(0, Number(row.height || 0) || 0),
      order: Math.max(1, Number(row.order || index + 1) || index + 1),
      kind: asText(row.kind, 40) || "product_image",
      observedAt: asText(row.observedAt || row.observed_at, 60)
    };
  }

  function normalizeImages(values) {
    const images = [];
    const seen = new Set();
    for (const [index, value] of (Array.isArray(values) ? values : []).entries()) {
      const image = normalizeImage(value, index);
      if (!image || seen.has(image.key)) continue;
      seen.add(image.key);
      images.push(image);
    }
    return images.slice(0, 300).map((image, index) => ({ ...image, order: index + 1 }));
  }

  function normalizeSkuGroup(value) {
    const row = value || {};
    const name = asText(row.name, 100);
    const options = (Array.isArray(row.options) ? row.options : [])
      .map((option) => typeof option === "string" ? { value: option } : option || {})
      .map((option) => ({
        value: asText(option.value || option.name, 260),
        selected: option.selected === true,
        disabled: option.disabled === true
      }))
      .filter((option) => option.value)
      .slice(0, 200);
    if (!name && !options.length) return null;
    return {
      name: name || "页面可见规格",
      selectedValue: asText(row.selectedValue || row.selected_value, 260)
        || options.find((option) => option.selected)?.value || "",
      options
    };
  }

  function normalizeParameter(value) {
    const row = value || {};
    const name = asText(row.name || row.label, 180);
    const parameterValue = asText(row.value, 500);
    if (!name || !parameterValue) return null;
    return { name, value: parameterValue, scope: asText(row.scope, 80) || "page_visible" };
  }

  function isSkuSummaryText(value) {
    const text = asText(value, 300);
    return !text
      || /^(?:共\s*\d+\s*(?:种|个).*(?:可选|分类|规格)?|已选择|口味分类|选择规格|规格分类)$/.test(text)
      || /^(?:立即购买|支付|客服|进店|物流|保障|商家资质|温馨提示|推荐)$/.test(text);
  }

  function productKey(value) {
    const productId = numericId(value?.productId || value?.product_id || value?.goodsId || value?.goods_id);
    if (productId) return `product:${productId}`;
    const promotionId = numericId(value?.promotionId || value?.promotion_id);
    if (promotionId) return `promotion:${promotionId}`;
    const detailUrl = safeHttpUrl(value?.detailUrl || value?.detail_url || value?.url);
    if (detailUrl) return `url:${detailUrl}`;
    const firstImage = normalizeImages(value?.images)[0]?.key || "";
    const title = asText(value?.title || value?.displayName || value?.name, 300);
    const shopName = asText(value?.shopName || value?.shop_name, 180);
    return title || firstImage ? `visible:${hashText([title, shopName, firstImage].join("|"))}` : "";
  }

  function normalizeProduct(value, context = {}) {
    if (!value || typeof value !== "object") return null;
    const title = asText(value.title || value.displayName || value.name, 300);
    const images = normalizeImages(value.images);
    const detailUrl = safeHttpUrl(value.detailUrl || value.detail_url || value.url);
    const key = productKey({ ...value, title, images, detailUrl });
    if (!key) return null;
    const observationStatus = asText(value.observationStatus || value.observation_status, 80)
      || (images.length || value.parameters?.length || value.skuGroups?.length ? "detail_observed"
        : detailUrl ? "card_with_link" : "anchor_only");
    const normalized = {
      productKey: key,
      productId: numericId(value.productId || value.product_id || value.goodsId || value.goods_id),
      promotionId: numericId(value.promotionId || value.promotion_id),
      skuId: numericId(value.skuId || value.sku_id),
      title,
      shortTitle: asText(value.shortTitle || value.short_title, 180),
      detailUrl,
      shopName: asText(value.shopName || value.shop_name, 180),
      priceTexts: uniqueText(value.priceTexts || value.price_texts, 20, 120),
      benefitTexts: uniqueText(value.benefitTexts || value.benefit_texts, 80, 300),
      salesTexts: uniqueText(value.salesTexts || value.sales_texts, 20, 160),
      serviceTexts: uniqueText(value.serviceTexts || value.service_texts, 80, 300),
      deliveryTexts: uniqueText(value.deliveryTexts || value.delivery_texts, 20, 300),
      reviewCountText: asText(value.reviewCountText || value.review_count_text, 100),
      skuGroups: (Array.isArray(value.skuGroups) ? value.skuGroups : [])
        .map(normalizeSkuGroup).filter(Boolean).slice(0, 30),
      skuObservationStatus: value.skuObservationStatus === "current_snapshot" ? "current_snapshot" : "",
      parameters: (Array.isArray(value.parameters) ? value.parameters : [])
        .map(normalizeParameter).filter(Boolean).slice(0, 300),
      images,
      observationStatus,
      completeness: asText(value.completeness, 100)
        || (observationStatus === "detail_observed"
          ? (numericId(value.productId || value.product_id) || detailUrl ? "complete_visible_detail" : "partial_product_identity")
          : "partial_anchor_only"),
      observedAt: asText(value.observedAt || value.observed_at || context.observedAt, 60),
      source: asText(value.source || context.source, 80),
      sourceWorkId: numericId(value.sourceWorkId || value.source_work_id || context.sourceWorkId),
      sourceSurfaceInstance: asText(value.sourceSurfaceInstance || value.source_surface_instance || context.sourceSurfaceInstance, 180)
    };
    normalized.recognitionState = RecognitionState?.douyinProduct(normalized) || null;
    return normalized;
  }

  function normalizeObservation(value, context = {}) {
    if (!value || typeof value !== "object") return null;
    const observedAt = asText(value.observedAt || value.observed_at || context.observedAt, 60);
    const source = asText(value.source || context.source, 80);
    const sourceWorkId = numericId(value.sourceWorkId || value.source_work_id || context.sourceWorkId);
    const sourceSurfaceInstance = asText(value.sourceSurfaceInstance || value.source_surface_instance || context.sourceSurfaceInstance, 180);
    const products = (Array.isArray(value.products) ? value.products : [])
      .map((product) => normalizeProduct(product, { observedAt, source, sourceWorkId, sourceSurfaceInstance }))
      .filter(Boolean)
      .slice(0, 100);
    const status = products.length
      ? (products.some((product) => product.observationStatus === "detail_observed") ? "detail_observed" : "anchor_observed")
      : asText(value.status, 80) === "not_observed" ? "not_observed" : "";
    if (!status) return null;
    return {
      status,
      collectorBuild: asText(value.collectorBuild || value.collector_build, 40),
      observedAt,
      source,
      sourceWorkId,
      sourceSurfaceInstance,
      products,
      productCount: products.length,
      completeness: asText(value.completeness, 100)
        || (status === "detail_observed"
          ? (products.every((product) => product.completeness === "complete_visible_detail")
            ? "complete_visible_products" : "partial_product_identity")
          : status === "anchor_observed" ? "partial_anchor_only" : "not_observed"),
      warnings: uniqueText(value.warnings, 40, 300)
    };
  }

  function mergeProduct(existing, incoming) {
    if (!existing) return incoming;
    if (!incoming) return existing;
    // A user-triggered structural re-read is a new public product snapshot.
    // Do not resurrect old wrong titles, images, parameters or selections by
    // picking the longer text or unioning every previously observed field.
    if (incoming.observationStatus === "detail_observed" && incoming.skuObservationStatus === "current_snapshot") return normalizeProduct(incoming);
    const richer = (left, right) => asText(right).length > asText(left).length ? right : left;
    const incomingDetailed = incoming.observationStatus === "detail_observed";
    const images = normalizeImages([...(existing.images || []), ...(incoming.images || [])]);
    return normalizeProduct({
      ...existing,
      ...incoming,
      title: richer(existing.title, incoming.title),
      shortTitle: richer(existing.shortTitle, incoming.shortTitle),
      detailUrl: incoming.detailUrl || existing.detailUrl,
      shopName: richer(existing.shopName, incoming.shopName),
      productId: incoming.productId || existing.productId,
      promotionId: incoming.promotionId || existing.promotionId,
      skuId: incoming.skuId || existing.skuId,
      priceTexts: incoming.priceTexts?.length ? incoming.priceTexts : existing.priceTexts,
      benefitTexts: uniqueText([...(existing.benefitTexts || []), ...(incoming.benefitTexts || [])], 80, 300),
      salesTexts: incoming.salesTexts?.length ? incoming.salesTexts : existing.salesTexts,
      serviceTexts: uniqueText([...(existing.serviceTexts || []), ...(incoming.serviceTexts || [])], 80, 300),
      deliveryTexts: incoming.deliveryTexts?.length ? incoming.deliveryTexts : existing.deliveryTexts,
      reviewCountText: incoming.reviewCountText || existing.reviewCountText,
      skuGroups: mergeSkuGroups(existing.skuGroups, incoming.skuGroups),
      skuObservationStatus: incoming.skuObservationStatus || existing.skuObservationStatus,
      parameters: incoming.parameters?.length ? incoming.parameters : existing.parameters,
      images,
      observationStatus: incomingDetailed ? incoming.observationStatus : existing.observationStatus || incoming.observationStatus,
      completeness: incomingDetailed ? incoming.completeness : existing.completeness || incoming.completeness,
      observedAt: incoming.observedAt || existing.observedAt,
      source: incoming.source || existing.source,
      sourceWorkId: incoming.sourceWorkId || existing.sourceWorkId,
      sourceSurfaceInstance: incoming.sourceSurfaceInstance || existing.sourceSurfaceInstance
    });
  }

  function mergeSkuGroups(existingGroups, incomingGroups) {
    const existing = (Array.isArray(existingGroups) ? existingGroups : []).map(normalizeSkuGroup).filter(Boolean);
    const incoming = (Array.isArray(incomingGroups) ? incomingGroups : []).map(normalizeSkuGroup).filter(Boolean);
    if (!incoming.length) return existing;
    const merged = [...existing];
    for (const next of incoming) {
      const nextValues = new Set((next.options || []).map((option) => option.value));
      let index = merged.findIndex((current) => current.name === next.name);
      if (index < 0) {
        index = merged.findIndex((current) => (current.options || []).some((option) => nextValues.has(option.value)));
      }
      if (index < 0) {
        merged.push(next);
        continue;
      }
      const previous = merged[index];
      const optionMap = new Map((previous.options || []).map((option) => [option.value, option]));
      for (const option of next.options || []) optionMap.set(option.value, option);
      const selectedValue = next.selectedValue || previous.selectedValue || "";
      const options = Array.from(optionMap.values()).map((option) => ({
        ...option,
        selected: Boolean(selectedValue && option.value === selectedValue)
      }));
      merged[index] = normalizeSkuGroup({
        name: next.name || previous.name,
        selectedValue,
        options
      });
    }
    return merged.slice(0, 30);
  }

  function productsEquivalent(left, right) {
    if (!left || !right) return false;
    if (left.productKey && left.productKey === right.productKey) return true;
    for (const field of ["productId", "promotionId", "skuId", "detailUrl"]) {
      if (left[field] && right[field] && left[field] === right[field]) return true;
    }
    const leftMedia = new Set((left.images || []).map((image) => image.key).filter(Boolean));
    if ((right.images || []).some((image) => image.key && leftMedia.has(image.key))) return true;
    const leftTitles = new Set([left.title, left.shortTitle].map((value) => asText(value, 300)).filter(Boolean));
    return [right.title, right.shortTitle]
      .map((value) => asText(value, 300))
      .some((value) => value && leftTitles.has(value));
  }

  function mergeObservation(existingValue, incomingValue) {
    const existing = normalizeObservation(existingValue || {});
    const incoming = normalizeObservation(incomingValue || {});
    if (!existing) return incoming;
    if (!incoming) return existing;
    if (existing.sourceWorkId && incoming.sourceWorkId && existing.sourceWorkId !== incoming.sourceWorkId) return incoming;
    if (existing.sourceSurfaceInstance && incoming.sourceSurfaceInstance
        && existing.sourceSurfaceInstance !== incoming.sourceSurfaceInstance) return incoming;
    if (incoming.status === "not_observed" && existing.products.length) return existing;
    const existingDetailed = existing.products.some((product) => product.observationStatus === "detail_observed");
    const incomingDetailed = incoming.products.some((product) => product.observationStatus === "detail_observed");
    // Automatic DOM snapshots keep reporting the lightweight cart anchor after
    // a user has explicitly opened and captured the product panel. The later
    // anchor must not duplicate or demote the bound detail observation.
    if (existingDetailed && !incomingDetailed) return existing;
    if (incomingDetailed && !existingDetailed
        && existing.products.length === 1 && incoming.products.length === 1) {
      return normalizeObservation({
        ...existing,
        ...incoming,
        products: [mergeProduct(existing.products[0], incoming.products[0])],
        warnings: uniqueText([...(existing.warnings || []), ...(incoming.warnings || [])], 40, 300)
      });
    }
    const products = new Map(existing.products.map((product) => [product.productKey, product]));
    for (const product of incoming.products) {
      const matchingEntry = Array.from(products.entries()).find(([, current]) => productsEquivalent(current, product));
      const matchingKey = matchingEntry?.[0] || product.productKey;
      const merged = mergeProduct(matchingEntry?.[1], product);
      if (matchingEntry && matchingKey !== merged.productKey) products.delete(matchingKey);
      products.set(merged.productKey, merged);
    }
    return normalizeObservation({
      ...existing,
      ...incoming,
      products: Array.from(products.values()),
      collectorBuild: incoming.collectorBuild || existing.collectorBuild,
      observedAt: incoming.observedAt || existing.observedAt,
      warnings: uniqueText([...(existing.warnings || []), ...(incoming.warnings || [])], 40, 300)
    });
  }

  function legacyAnchor(value) {
    const observation = normalizeObservation(value || {});
    const product = observation?.products?.[0];
    if (!observation || !product) {
      return observation?.status === "not_observed" ? {
        status: "not_observed", displayName: "", url: "", observedAt: observation.observedAt, source: observation.source
      } : null;
    }
    return {
      status: product.detailUrl ? "visible_direct_link" : "visible_name_only",
      displayName: product.shortTitle || product.title,
      url: product.detailUrl,
      observedAt: product.observedAt || observation.observedAt,
      source: product.source || observation.source
    };
  }

  return {
    asText,
    hashText,
    isSkuSummaryText,
    legacyAnchor,
    mediaKey,
    mergeObservation,
    normalizeImages,
    normalizeObservation,
    normalizeProduct,
    safeHttpUrl,
    uniqueText
  };
});
