(function attachTmallModel(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiTmallModel = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildTmallModel() {
  "use strict";

  const ITEM_SITES = Object.freeze({
    "detail.tmall.com": { path: "/item.htm", platform: "tmall", market: "domestic", platformName: "天猫" },
    "detail.tmall.hk": { path: "/hk/item.htm", platform: "tmall", market: "global", platformName: "天猫国际" },
    "item.taobao.com": { path: "/item.htm", platform: "taobao", market: "domestic", platformName: "淘宝" }
  });
  const IMAGE_HOSTS = new Set(["img.alicdn.com", "gw.alicdn.com"]);
  const VIDEO_HOSTS = new Set(["cloud.video.taobao.com", "video.alicdn.com"]);
  const VIDEO_HOST_SUFFIXES = ["cloudvideocdn.taobao.com"];
  const PLATFORM_NOTICE_IMAGE_IDS = new Set(["O1CN01XU1Y2d1Sk7fIMOkeU"]);
  const SKU_GROUP_LABEL_PATTERN = /^(?:套餐类型|套餐|颜色分类|颜色|食品口味|口味|香味|香型|商品规格|产品规格|规格|包装规格|净含量|容量|重量|尺寸|款式|型号|版本|数量组合|组合|适用阶段|适用肤质|适合肤质|肤质|功效|色号|尺码|度数|形状|花色|内存容量|机身颜色|版本类型)$/;
  const SKU_GROUP_LABEL_BLOCKLIST = /^(?:数量|购买数量|已选|价格|优惠|促销|服务|保障|配送|物流|运费|支付|评价|商品详情|图文详情|参数信息|商品参数|产品参数)$/;

  function asText(value) {
    return value === null || value === undefined ? "" : String(value).replace(/\s+/g, " ").trim();
  }

  function parseItemUrl(value) {
    try {
      const url = new URL(value);
      const site = ITEM_SITES[url.hostname.toLowerCase()];
      if (!site || url.protocol !== "https:" || url.username || url.password || url.port || url.pathname !== site.path) return null;
      const ids = url.searchParams.getAll("id");
      if (ids.length !== 1 || !/^\d{6,24}$/.test(ids[0])) return null;
      return { url, site, itemId: ids[0] };
    } catch (_error) {
      return null;
    }
  }

  function itemIdFromUrl(value) {
    return parseItemUrl(value)?.itemId || "";
  }

  function itemSiteFromUrl(value) {
    const site = parseItemUrl(value)?.site;
    return site ? { platform: site.platform, market: site.market, platformName: site.platformName } : {};
  }

  function platformLabel(product) {
    const source = product?.canonicalUrl || product?.sourceUrl || product?.url;
    return itemSiteFromUrl(source).platformName || (product?.platform === "tmall" ? "天猫" : "淘宝");
  }

  function isSupportedItemUrl(value) {
    return Boolean(itemIdFromUrl(value));
  }

  function canonicalItemUrl(value) {
    const parsed = parseItemUrl(value);
    if (!parsed) return "";
    return `${parsed.url.origin}${parsed.site.path}?id=${encodeURIComponent(parsed.itemId)}`;
  }

  function safeMediaUrl(value, kind = "image") {
    try {
      const normalized = String(value || "").startsWith("//") ? `https:${value}` : String(value || "");
      const url = new URL(normalized);
      const hostname = url.hostname.toLowerCase();
      const allowed = kind === "video"
        ? VIDEO_HOSTS.has(hostname) || VIDEO_HOST_SUFFIXES.some((suffix) => hostname === suffix || hostname.endsWith(`.${suffix}`))
        : IMAGE_HOSTS.has(hostname);
      if (!allowed) return "";
      if (url.protocol === "http:") url.protocol = "https:";
      if (url.protocol !== "https:") return "";
      return url.href;
    } catch (_error) {
      return "";
    }
  }

  function unique(values) {
    return Array.from(new Set((values || []).map(asText).filter(Boolean)));
  }

  function imageDownloadCandidates(values) {
    const candidates = [];
    for (const value of Array.isArray(values) ? values : [values]) {
      const safe = safeMediaUrl(value, "image");
      if (!safe) continue;
      candidates.push(safe);
      const url = new URL(safe);
      const imageExtensions = url.pathname.match(/\.(?:jpe?g|png|gif|webp|avif)/gi) || [];
      const isUntransformedSource = imageExtensions.length === 1
        && /\.(?:jpe?g|png)$/i.test(url.pathname)
        && !/(?:_q\d+(?:s\d+)?|_\d+x\d+|~(?:crop|resize),|_\.(?:webp|avif))(?:[./]|$)/i.test(url.pathname);
      if (isUntransformedSource) {
        url.pathname = `${url.pathname}_.webp`;
        candidates.push(url.href);
      }
    }
    return unique(candidates);
  }

  function parameterValueFromRow(label, rowText) {
    const normalizedLabel = asText(label).replace(/[：:]$/, "");
    const normalizedRow = asText(rowText);
    if (!normalizedLabel || !normalizedRow) return "";
    if (normalizedRow.startsWith(`${normalizedLabel}：`) || normalizedRow.startsWith(`${normalizedLabel}:`)) {
      return asText(normalizedRow.slice(normalizedLabel.length + 1)).slice(0, 1000);
    }
    if (normalizedRow.startsWith(normalizedLabel)) {
      return asText(normalizedRow.slice(normalizedLabel.length)).slice(0, 1000);
    }
    return "";
  }

  function normalizeParameterPair(name, value, rowText = "") {
    const normalizedName = asText(name).replace(/[：:]$/, "").slice(0, 80);
    let normalizedValue = asText(value);
    if (!normalizedValue && normalizedName) normalizedValue = parameterValueFromRow(normalizedName, rowText);
    normalizedValue = normalizedValue.slice(0, 2000);
    if (!normalizedName || !normalizedValue || normalizedName === normalizedValue) return null;
    if (/^(?:参数信息|商品参数|产品参数|包装参数|规格参数)$/.test(normalizedName)) return null;
    return { name: normalizedName, value: normalizedValue };
  }

  function isSkuGroupLabel(value) {
    return SKU_GROUP_LABEL_PATTERN.test(asText(value));
  }

  function isPotentialSkuGroupLabel(value) {
    const text = asText(value).replace(/[：:]$/, "");
    if (!text || text.length > 24 || SKU_GROUP_LABEL_BLOCKLIST.test(text)) return false;
    if (/^(?:[¥￥]?\d|[-+]|有货|无货|库存|限购)/.test(text)) return false;
    return !/(?:加入购物车|立即购买|领券购买|客服|咨询|收藏|分享|展开|收起)/.test(text);
  }

  function isUsableSkuOption(value) {
    const text = asText(value);
    if (!text || text.length > 80) return false;
    if (/^(?:[¥￥]?\d+(?:\.\d{1,2})?|[-+]|数量|有货|无货|已选)$/.test(text)) return false;
    return !/(?:点击查看大图|查看大图|查看详情|展开|收起|加入会员|开通会员|店铺会员|会员权益|会员尊享|尊享特权|立即领取|领取优惠|领券|加购|购物车|客服|咨询|分享)/.test(text);
  }

  function skuGroupOptionRows(group) {
    const options = Array.isArray(group?.options) && group.options.length
      ? group.options
      : (group?.values || []).map((value) => ({ value, disabled: false }));
    const seen = new Set();
    return options.map((option) => ({
      value: asText(option?.value),
      disabled: option?.disabled === true,
      crossItem: option?.crossItem === true,
      linkedItemId: asText(option?.linkedItemId)
    })).filter((option) => {
      if (!isUsableSkuOption(option.value) || seen.has(option.value)) return false;
      seen.add(option.value);
      return true;
    });
  }

  function skuGroupOptionSignature(group) {
    return skuGroupOptionRows(group)
      .map((option) => `${option.value}\u241f${option.disabled ? "disabled" : option.crossItem ? `linked:${option.linkedItemId || "item"}` : "available"}`)
      .sort().join("\u241e");
  }

  function skuGroupSelectedValue(group) {
    return asText(group?.selectedValue ?? group?.selected_value)
      || asText((group?.options || []).find((option) => option?.selected === true)?.value);
  }

  function sameSkuOptionNodes(left, right) {
    const leftNodes = (left?.options || []).map((option) => option?.node).filter(Boolean);
    const rightNodes = (right?.options || []).map((option) => option?.node).filter(Boolean);
    if (!leftNodes.length || leftNodes.length !== rightNodes.length) return false;
    const rightSet = new Set(rightNodes);
    return leftNodes.every((node) => rightSet.has(node));
  }

  function canonicalSkuGroups(groups) {
    const canonical = [];
    for (const group of Array.isArray(groups) ? groups : []) {
      const name = asText(group?.name);
      const signature = skuGroupOptionSignature(group);
      if (!name || !signature) continue;
      const selectedValue = skuGroupSelectedValue(group);
      const aliasIndex = canonical.findIndex((existing) => {
        if (skuGroupOptionSignature(existing) !== signature) return false;
        const existingSelected = skuGroupSelectedValue(existing);
        const selectionCompatible = !existingSelected || !selectedValue || existingSelected === selectedValue;
        if (!selectionCompatible) return false;
        if (asText(existing?.name) === name) return true;
        if (sameSkuOptionNodes(existing, group)) return true;
        return isSkuGroupLabel(existing?.name) !== isSkuGroupLabel(name);
      });
      if (aliasIndex < 0) {
        canonical.push(group);
        continue;
      }
      const existing = canonical[aliasIndex];
      if (!isSkuGroupLabel(existing?.name) && isSkuGroupLabel(name)) canonical[aliasIndex] = group;
    }
    return canonical;
  }

  function isPrimaryPriceCandidate(value) {
    if (value?.product_scope === true) return true;
    const pageTop = Number(value?.page_top);
    return !Number.isFinite(pageTop) || pageTop <= 2200;
  }

  function normalizePriceCandidates(values) {
    const rows = [];
    const seen = new Set();
    const trimGluedChineseDate = (amount, followingText) => {
      if (!amount) return amount;
      const following = String(followingText || "");
      if (/^\s+(?:0?[1-9]|1[0-2])\s*月\s*(?:0?[1-9]|[12]\d|3[01])\s*日/.test(following)) return amount;
      for (const movedDigits of [1, 2]) {
        if (amount.length <= movedDigits) continue;
        const price = amount.slice(0, -movedDigits);
        const datePrefix = `${amount.slice(-movedDigits)}${following}`;
        if (!/^\d+(?:\.\d{1,2})?$/.test(price)) continue;
        if (/^(?:0?[1-9]|1[0-2])\s*月\s*(?:0?[1-9]|[12]\d|3[01])\s*日/.test(datePrefix)) return price;
      }
      return amount;
    };
    const labelRole = (label) => {
      if (/(?:首单礼金|平台礼金|专属礼金|优惠券|红包|满减|百亿补贴|官方立减)/.test(label)) return "benefit_amount";
      if (/(?:优惠前|原价|划线价)/.test(label)) return "original_price";
      if (/(?:领消费券后|领券后|券后约)/.test(label)) return "conditional_price";
      if (/(?:到手价|券后价|活动价|促销价|平台加补后|店铺优惠后|补贴后)/.test(label)) return "promotion_price";
      if (/(?:售价|现价|价格)/.test(label)) return "current_price";
      return "observed_price";
    };
    for (const value of values || []) {
      if (typeof value === "object" && !isPrimaryPriceCandidate(value)) continue;
      const text = asText(typeof value === "object" ? value?.text : value);
      const context = asText(typeof value === "object" ? value?.context : "");
      const textHasAmount = /[¥￥]\s*\d|(?:到手价|券后价|活动价|促销价|售价|现价|价格|优惠前|原价|店铺优惠后|补贴后)[^0-9]{0,12}\d/.test(text);
      const combined = textHasAmount ? text : asText(`${context} ${text}`);
      const observations = [];
      let previousAmountEnd = 0;
      for (const match of combined.matchAll(/[¥￥]\s*(\d+(?:\.\d{1,2})?)/g)) {
        const before = combined.slice(previousAmountEnd, match.index);
        const after = combined.slice(match.index + match[0].length, match.index + match[0].length + 24);
        const labels = [...before.matchAll(/领消费券后(?:约)?|领券后(?:约)?|券后约|到手价|券后价|活动价|促销价|售价|现价|价格|优惠前|原价|平台加补后|店铺优惠后|补贴后|首单礼金|专属平台礼金|平台礼金|专属礼金|优惠券|红包|满减|百亿补贴|官方立减/g)];
        const followingBenefit = after.match(/^\s*(?:元)?\s*(首单礼金|专属平台礼金|平台礼金|专属礼金|优惠券|红包|满减|百亿补贴|官方立减)/)?.[1] || "";
        observations.push({ amount: trimGluedChineseDate(match[1], after), label: labels.at(-1)?.[0] || followingBenefit });
        previousAmountEnd = match.index + match[0].length;
      }
      if (!observations.length) {
        const labelled = combined.match(/(领消费券后(?:约)?|领券后(?:约)?|券后约|到手价|券后价|活动价|促销价|售价|现价|价格|优惠前|原价|店铺优惠后|补贴后)[^0-9]{0,12}(\d+(?:\.\d{1,2})?)/);
        if (labelled) observations.push({
          amount: trimGluedChineseDate(labelled[2], combined.slice((labelled.index || 0) + labelled[0].length)),
          label: labelled[1]
        });
      }
      for (const observation of observations) {
        const amount = observation.amount;
        if (!amount || Number(amount) > 100000000) continue;
        const role = labelRole(observation.label);
        const display = `${observation.label || "页面价格"} ￥${amount}`;
        const key = observation.label ? `${role}:${observation.label}` : `${role}:页面价格`;
        if (seen.has(key)) continue;
        seen.add(key);
        rows.push({ role, amount, text: display, context: (context || text).slice(0, 120) });
      }
    }
    return rows.slice(0, 16);
  }

  function normalizeTransactionSnapshot(raw = {}) {
    const textRows = (name, limit = 40) => unique(raw?.[name]).map((value) => value.slice(0, 240)).slice(0, limit);
    const statusTexts = textRows("status_texts", 20);
    const appliedBenefits = textRows("applied_benefit_texts");
    const availableBenefits = textRows("available_benefit_texts");
    const promotionTexts = textRows("promotion_texts");
    const fulfillmentTexts = textRows("fulfillment_texts");
    const serviceTexts = textRows("service_texts");
    const paymentTexts = textRows("payment_texts");
    const deliveryRegionTexts = textRows("delivery_region_texts", 20);
    const callToActionTexts = textRows("call_to_action_texts", 12);
    const stockTexts = textRows("stock_texts", 20);
    const limitTexts = textRows("limit_texts", 20);
    const rawTexts = textRows("raw_texts", 160);
    const quantityText = asText(raw?.quantity_selected);
    const modules = {
      status: statusTexts,
      applied_benefits: appliedBenefits,
      available_benefits: availableBenefits,
      promotions: promotionTexts,
      fulfillment: fulfillmentTexts,
      services: serviceTexts,
      payment: paymentTexts,
      delivery_region: deliveryRegionTexts,
      stock_and_limit: [...stockTexts, ...limitTexts],
      call_to_action: callToActionTexts,
      quantity: quantityText ? [quantityText] : []
    };
    const observedModules = Object.entries(modules).filter(([, values]) => values.length).map(([name]) => name);
    const regionObserved = raw?.region_observed === true;
    return {
      regionStatus: regionObserved ? "observed" : observedModules.length ? "partial" : "not_observed",
      coverageStatus: observedModules.length ? "observed_modules" : "not_observed",
      observedModules,
      statusTexts,
      benefits: { applied: appliedBenefits, available: availableBenefits },
      promotionTexts,
      fulfillmentTexts,
      serviceTexts,
      paymentTexts,
      deliveryRegionTexts,
      stockTexts,
      limitTexts,
      quantity: { selectedText: quantityText },
      callToActionTexts,
      rawTexts
    };
  }

  function skuMappingStatus(selectedSkuId, groups) {
    const hasGroups = (groups || []).some((group) => group?.values?.length);
    const hasSelectedValue = (groups || []).some((group) => asText(group?.selectedValue));
    if (asText(selectedSkuId) && hasSelectedValue) return "selected_sku_mapped";
    if (asText(selectedSkuId) && !hasSelectedValue) return "sku_id_unmapped";
    if (!asText(selectedSkuId) && hasSelectedValue) return "visible_selection_without_sku_id";
    if (hasGroups) return "visible_options_no_selection";
    return "not_observed";
  }

  function skuParameterWarnings(selectedSnapshot, parameters) {
    const selected = (selectedSnapshot || []).map((row) => ({
      name: asText(row?.name), value: asText(row?.value)
    })).filter((row) => row.name && row.value);
    const pageParameters = (parameters || []).map((row) => ({
      name: asText(row?.name), value: asText(row?.value)
    })).filter((row) => row.name && row.value);
    const warnings = [];
    const seen = new Set();
    const add = (selectedRow, parameterRow, reason) => {
      const key = `${selectedRow.name}:${selectedRow.value}|${parameterRow.name}:${parameterRow.value}|${reason}`;
      if (seen.has(key)) return;
      seen.add(key);
      warnings.push({
        selectedName: selectedRow.name,
        selectedValue: selectedRow.value,
        parameterName: parameterRow.name,
        parameterValue: parameterRow.value,
        reason,
        status: "requires_human_confirmation"
      });
    };
    const unitValues = (value) => [...value.matchAll(/(\d+(?:\.\d+)?)\s*(片|支|袋|盒|瓶|罐|毫升|ml|克|kg|千克|g)(?:\b|以下|以上|装|$)/gi)]
      .map((match) => `${Number(match[1])}:${match[2].toLowerCase().replace("千克", "kg").replace("克", "g").replace("毫升", "ml")}`);
    const colorCodes = (value) => [...value.matchAll(/\b[A-Z]{1,4}\s*0?\d{1,3}\b/gi)].map((match) => match[0].replace(/\s+/g, "").toUpperCase());
    const forms = (value) => [...value.matchAll(/纸尿裤|拉拉裤|成长裤|纸尿片|安睡裤|卫生巾|洗脸巾|棉柔巾/gi)].map((match) => match[0]);
    for (const selectedRow of selected) {
      for (const parameterRow of pageParameters) {
        // Directions and shelf-life are not package quantities, even if they share units.
        if (/(?:用法|用量|食用|服用|使用方法|储存|储藏|保质期|生产日期|效期)/.test(parameterRow.name)) continue;
        const selectedUnits = unitValues(selectedRow.value);
        const parameterUnits = unitValues(parameterRow.value);
        for (const selectedUnit of selectedUnits) {
          const [, unit] = selectedUnit.split(":");
          const comparable = parameterUnits.find((value) => value.endsWith(`:${unit}`));
          if (comparable && comparable !== selectedUnit) add(selectedRow, parameterRow, "same_unit_value_conflict");
        }
        if (/(?:颜色|色号|色彩)/.test(`${selectedRow.name}${parameterRow.name}`)) {
          const selectedCodes = colorCodes(selectedRow.value);
          const parameterCodes = colorCodes(parameterRow.value);
          if (selectedCodes.length && parameterCodes.length && !selectedCodes.some((code) => parameterCodes.includes(code))) {
            add(selectedRow, parameterRow, "color_code_conflict");
          }
        }
        const selectedForms = forms(selectedRow.value);
        const parameterForms = forms(parameterRow.value);
        if (selectedForms.length && parameterForms.length && !selectedForms.some((form) => parameterForms.includes(form))) {
          add(selectedRow, parameterRow, "product_form_conflict");
        }
      }
    }
    return warnings.slice(0, 20);
  }

  function imageDimensionsFromUrl(value) {
    const text = asText(value);
    const crop = text.match(/~crop,\d+,\d+,(\d+),(\d+)~/i);
    if (!crop) return null;
    const width = Number(crop[1] || 0);
    const height = Number(crop[2] || 0);
    return width > 0 && height > 0 ? { width, height } : null;
  }

  function imageQuality(image, kind) {
    const width = Number(image?.width || 0);
    const height = Number(image?.height || 0);
    if (isPlatformNoticeImageUrl(image?.url || image?.src)) {
      return { usable: false, reason: "platform_notice_not_product_content" };
    }
    if (!width || !height) return { usable: false, reason: "unknown_dimensions" };
    if (width < 300) return { usable: false, reason: "width_below_300" };
    if (kind === "main_image" && height < 200) return { usable: false, reason: "main_image_too_short" };
    if (kind === "detail_image" && (height < 80 || width / height > 12.5)) {
      return { usable: false, reason: "detail_spacer_or_strip" };
    }
    if (kind === "detail_image" && height < 320 && width / height >= 4.5) {
      return { usable: true, reason: "separator_candidate", contentStatus: "separator_candidate" };
    }
    return { usable: true, reason: "", contentStatus: "content_image" };
  }

  function detailContentStatus(image) {
    if (image?.kind !== "detail_image") return "content_image";
    const width = Number(image?.width || image?.actualWidth || 0);
    const height = Number(image?.height || image?.actualHeight || 0);
    const bytes = Number(image?.downloadedBytes || image?.bytes || 0);
    const quality = imageQuality({ width, height, url: image?.url || image?.src }, "detail_image");
    if (!quality.usable) return "excluded_quality";
    if (quality.contentStatus === "separator_candidate") return "separator_candidate";
    if (bytes > 0 && width > 0 && height > 0 && height < 420 && bytes / (width * height) < 0.04) {
      return "low_information_candidate";
    }
    return "content_image";
  }

  function isPlatformNoticeImageUrl(value) {
    const text = asText(value);
    return [...PLATFORM_NOTICE_IMAGE_IDS].some((assetId) => text.includes(assetId));
  }

  function canonicalImageAssetKey(value) {
    const safe = safeMediaUrl(value, "image");
    if (!safe) return "";
    const url = new URL(safe);
    let path = url.pathname;
    path = path.replace(/_(?:q\d+(?:s\d+)?\.)?(?:jpg|jpeg|png)_\.(?:webp|avif)$/i, "");
    path = path.replace(/_\.(?:webp|avif)$/i, "");
    return `${url.hostname.toLowerCase()}${path}`;
  }

  function imagePreferenceScore(image) {
    const url = asText(image?.src || image?.url);
    const pixels = Math.max(0, Number(image?.width || 0)) * Math.max(0, Number(image?.height || 0));
    const transformedPenalty = /_q\d+/i.test(url) ? 2 : /_\.(?:webp|avif)(?:$|[?#])/i.test(url) ? 1 : 0;
    return pixels * 10 - transformedPenalty;
  }

  function normalizeVideoGroups(values) {
    const groups = [];
    const seen = new Set();
    for (const value of values || []) {
      const candidates = unique((typeof value === "object" ? value?.candidates : [value])
        .map((candidate) => safeMediaUrl(candidate, "video"))).filter(Boolean);
      if (!candidates.length) continue;
      const key = candidates.join("|");
      if (seen.has(key)) continue;
      seen.add(key);
      groups.push({ url: candidates[0], candidates });
    }
    return groups;
  }

  function hashText(value) {
    let hash = 0x811C9DC5;
    const text = String(value || "");
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index);
      hash = Math.imul(hash, 0x01000193);
    }
    return (hash >>> 0).toString(36).padStart(7, "0");
  }

  function skuSelectionLabel(selectedSnapshot) {
    return (selectedSnapshot || [])
      .map((row) => `${asText(row?.name)}：${asText(row?.value)}`)
      .filter((value) => !value.endsWith("："))
      .join("；");
  }

  function availableSkuCombinationUpperBound(groups, cap = Number.MAX_SAFE_INTEGER) {
    const rows = canonicalSkuGroups(groups);
    if (!rows.length) return 1;
    const safeCap = Math.max(1, Number(cap || Number.MAX_SAFE_INTEGER));
    return rows.reduce((total, group) => {
      const options = Array.isArray(group?.options) && group.options.length
        ? group.options
        : (group?.values || []).map((value) => ({ value, disabled: false }));
      const availableCount = new Set(options
        .filter((option) => option?.disabled !== true && option?.crossItem !== true && asText(option?.value))
        .map((option) => asText(option.value))).size;
      return Math.min(safeCap, total * Math.max(1, availableCount));
    }, 1);
  }

  function skuSelectionAfterChoice(selection, groupName, value) {
    const targetName = asText(groupName);
    const targetValue = asText(value);
    let replaced = false;
    const rows = (Array.isArray(selection) ? selection : []).map((row) => {
      const name = asText(row?.name);
      const currentValue = asText(row?.value ?? row?.selected_value);
      if (name === targetName && targetValue) {
        replaced = true;
        return { name, value: targetValue };
      }
      return { name, value: currentValue };
    }).filter((row) => row.name && row.value);
    if (!replaced && targetName && targetValue) rows.push({ name: targetName, value: targetValue });
    return rows;
  }

  function skuSnapshotKey(snapshot) {
    const skuId = asText(snapshot?.skuId || snapshot?.selectedSkuId || snapshot?.selected_sku_id);
    const label = asText(snapshot?.selectionLabel || snapshot?.selection_label)
      || skuSelectionLabel(snapshot?.selectedSkuSnapshot || snapshot?.selected_sku_snapshot);
    if (skuId) return label ? `sku:${skuId}:selection:${hashText(label)}` : `sku:${skuId}`;
    return label ? `selection:${hashText(label)}` : "selection:unknown";
  }

  function mainGalleryFingerprint(images) {
    const keys = (images || [])
      .filter((row) => asText(row?.kind) === "main_image")
      .map((row) => canonicalImageAssetKey(row?.url || row?.src))
      .filter(Boolean);
    return keys.length ? `gallery:${hashText(keys.join("\u241f"))}` : "gallery:unobserved";
  }

  function skuMainImagesForSnapshot(images) {
    const rows = (images || [])
      .filter((row) => asText(row?.kind) === "main_image")
      .sort((left, right) => Number(left?.order || 0) - Number(right?.order || 0));
    const primaryIndex = rows.findIndex((row) => row?.primary === true);
    if (primaryIndex <= 0) return rows;
    // Tmall can retain the default SKU hero in its thumbnail list after the
    // large visible hero has changed. Promote the visible hero and remove only
    // that stale first thumbnail; the remaining carousel is still reusable.
    const ordered = [rows[primaryIndex], ...rows.filter((_row, index) => index !== primaryIndex && index !== 0)];
    return ordered.map((row, index) => ({
      ...row,
      pageOrder: Number(row.pageOrder || row.order || index + 1),
      order: index + 1
    }));
  }

  function pseudonymizeAuthor(value) {
    const source = asText(value) || "匿名用户";
    return `用户_${hashText(`brandbai-tmall:${source}`).slice(0, 8)}`;
  }

  function derivedReviewId(itemId, author, dateText, purchasedSku, content, role = "review") {
    const signature = [itemId, author, dateText, purchasedSku, content, role].map(asText).join("\u241f");
    return `derived:${hashText(signature)}`;
  }

  function normalizeProduct(raw, sourceUrl, collectedAt = new Date().toISOString()) {
    const itemId = asText(raw?.item_id) || itemIdFromUrl(sourceUrl);
    if (!itemId) throw new Error("当前页面没有可识别的商品编号");
    const canonicalUrl = canonicalItemUrl(sourceUrl);
    const images = [];
    const ignoredImages = [];
    const imageGroups = new Map();
    for (const image of raw?.media?.images || []) {
      const kind = ["main_image", "detail_image"].includes(image?.kind) ? image.kind : "other";
      const candidates = imageDownloadCandidates([
        ...(Array.isArray(image?.candidates) ? image.candidates : []),
        image?.src
      ]);
      const url = candidates[0] || "";
      const assetKey = canonicalImageAssetKey(url);
      const key = `${kind}:${assetKey}`;
      if (!url || !assetKey || kind === "other") continue;
      const normalized = {
        kind,
        url,
        candidates,
        width: Number(image?.width || 0),
        height: Number(image?.height || 0),
        primary: image?.primary === true,
        order: Number(image?.index || images.length) + 1,
        pageOrder: Number(image?.index || images.length) + 1
      };
      const previous = imageGroups.get(key);
      if (!previous) imageGroups.set(key, normalized);
      else {
        const preferred = imagePreferenceScore(normalized) > imagePreferenceScore(previous) ? normalized : previous;
        const alternative = preferred === normalized ? previous : normalized;
        imageGroups.set(key, {
          ...preferred,
          candidates: unique([...preferred.candidates, ...alternative.candidates]),
          primary: previous.primary === true || normalized.primary === true,
          order: Math.min(previous.order, normalized.order)
        });
      }
    }
    for (const normalized of [...imageGroups.values()].sort((left, right) => left.order - right.order)) {
      const quality = imageQuality(normalized, normalized.kind);
      if (!quality.usable) ignoredImages.push({ ...normalized, status: "excluded_quality", reason: quality.reason });
      else images.push({ ...normalized, contentStatus: quality.contentStatus || "content_image" });
    }
    const videos = normalizeVideoGroups(raw?.media?.videos || []);
    const skuGroups = canonicalSkuGroups((raw?.sku_groups || []).map((group) => {
      const options = (group?.options || []).map((option) => ({
        value: asText(option?.value),
        disabled: option?.disabled === true,
        selected: option?.selected === true,
        crossItem: option?.crossItem === true,
        linkedItemId: asText(option?.linkedItemId)
      })).filter((option) => isUsableSkuOption(option.value));
      const values = unique([...(group?.values || []), ...options.map((option) => option.value)])
        .filter(isUsableSkuOption).slice(0, 60);
      const selectedValue = asText(group?.selected_value)
        || asText(options.find((option) => option.selected)?.value);
      return { name: asText(group?.name), values, selectedValue, options };
    }).filter((group) => group.name && group.values.length));
    const selectedSkuId = asText(raw?.selected_sku_id);
    const priceCandidates = normalizePriceCandidates([
      ...(raw?.snapshot?.price_candidates || []),
      ...(raw?.snapshot?.price_texts || [])
    ]);
    const observedPrices = priceCandidates.filter((row) => row.role !== "benefit_amount");
    const observedBenefits = priceCandidates.filter((row) => row.role === "benefit_amount");
    const transaction = normalizeTransactionSnapshot(raw?.transaction);
    const selectedSkuSnapshot = skuGroups.filter((group) => group.selectedValue)
      .map((group) => ({ name: group.name, value: group.selectedValue }));
    const parameters = (raw?.parameters || []).map((row) => ({ name: asText(row?.name), value: asText(row?.value) })).filter((row) => row.name && row.value);
    const parameterWarnings = skuParameterWarnings(selectedSkuSnapshot, parameters);
    const skuStatus = skuMappingStatus(selectedSkuId, skuGroups);
    const detailLoadState = asText(raw?.detail_load_state) || "not_requested";
    const detailLoadRequested = raw?.detail_load_requested === true;
    const detailImageCount = images.filter((row) => row.kind === "detail_image").length;
    const effectiveDetailImageCount = images.filter((row) => row.kind === "detail_image" && detailContentStatus(row) === "content_image").length;
    const moduleStates = Object.fromEntries(Object.entries(raw?.module_states || {}).map(([name, state]) => [
      asText(name),
      {
        status: ["observed", "partial", "not_observed", "failed"].includes(asText(state?.status)) ? asText(state.status) : "not_observed",
        count: Math.max(0, Number(state?.count || 0))
      }
    ]).filter(([name]) => name));
    const videoProbe = {
      status: asText(raw?.video_probe?.status) || "no_player_observed",
      playerCount: Math.max(0, Number(raw?.video_probe?.playerCount || 0)),
      blobPlayerCount: Math.max(0, Number(raw?.video_probe?.blobPlayerCount || 0)),
      stableCandidateCount: Math.max(0, Number(raw?.video_probe?.stableCandidateCount || 0)),
      transientCandidateCount: Math.max(0, Number(raw?.video_probe?.transientCandidateCount || 0))
    };
    let completionState = "complete_observed_product";
    if (skuStatus === "sku_id_unmapped") completionState = "partial_product_identity";
    else if (detailLoadRequested && !detailImageCount) completionState = "partial_detail_images_not_observed";
    else if (detailLoadRequested && !["detail_stable", "stopped_before_recommendations", "detail_module_observed"].includes(detailLoadState)) {
      completionState = "partial_detail_loading_not_stable";
    }
    const requiredMaterialPartial = Object.entries(moduleStates)
      .some(([name, state]) => !["video", "transaction_area"].includes(name) && state?.status !== "observed");
    return {
      key: `tmall:${itemId}`,
      productId: `tmall:${itemId}`,
      itemId,
      ...itemSiteFromUrl(canonicalUrl),
      sourceUrl: asText(sourceUrl),
      canonicalUrl,
      title: asText(raw?.title) || `商品_${itemId}`,
      shopName: asText(raw?.shop?.text),
      shopUrl: asText(raw?.shop?.href),
      selectedSkuId,
      parameters,
      parameterScopeStatus: raw?.parameters?.length ? "page_level_not_confirmed_for_selected_sku" : "not_observed",
      parameterWarnings,
      skuGroups,
      selectedSkuSnapshot,
      skuMappingStatus: skuStatus,
      skuSnapshots: Array.isArray(raw?.skuSnapshots) ? raw.skuSnapshots : [],
      skuCollectionState: asText(raw?.skuCollectionState) || "current_selection_only",
      skuCollectionSummary: raw?.skuCollectionSummary || {},
      snapshot: {
        priceTexts: observedPrices.map((row) => row.text),
        benefitTexts: unique([
          ...observedBenefits.map((row) => row.text),
          ...transaction.benefits.applied,
          ...transaction.benefits.available
        ]),
        priceCandidates,
        priceStatus: observedPrices.length ? "observed_structured" : "not_reliably_observed",
        salesTexts: unique(raw?.snapshot?.sales_texts),
        stockTexts: unique([...(raw?.snapshot?.stock_texts || []), ...transaction.stockTexts, ...transaction.limitTexts]),
        commerceHighlights: unique(raw?.snapshot?.commerce_highlights),
        serviceTexts: unique([
          ...(raw?.snapshot?.service_texts || []),
          ...transaction.fulfillmentTexts,
          ...transaction.serviceTexts,
          ...transaction.paymentTexts
        ]),
        promotionTexts: unique([...(raw?.snapshot?.promotion_texts || []), ...transaction.promotionTexts]),
        reviewTags: unique(raw?.snapshot?.review_tags),
        observedAt: collectedAt,
        selectedSkuId
      },
      transaction,
      media: { images, ignoredImages, videos },
      effectiveDetailImageCount,
      materialStatus: completionState === "complete_observed_product" && !requiredMaterialPartial
        ? "complete_observed_material"
        : "partial_observed_material",
      commerceSnapshotStatus: observedPrices.length || raw?.snapshot?.sales_texts?.length || raw?.snapshot?.stock_texts?.length
        || raw?.snapshot?.commerce_highlights?.length || raw?.snapshot?.promotion_texts?.length
        || transaction.observedModules.length
        ? "observed_partial_snapshot" : "not_observed",
      detailLoadRequested,
      detailLoadState,
      detailLoadSteps: Math.max(0, Number(raw?.detail_load_steps || 0)),
      moduleStates,
      videoProbe,
      completionState,
      collectedAt
    };
  }

  function mergeProductModule(existing, incoming, moduleName) {
    if (!existing) return incoming;
    if (!incoming) return existing;
    if (asText(existing.itemId) !== asText(incoming.itemId)) throw new Error("商品模块不能跨商品合并");
    const module = asText(moduleName) || "overview";
    const keepImageKind = (kind) => {
      if (module === "overview") return false;
      if (module === "main_images") return kind !== "main_image";
      if (module === "detail_images") return kind !== "detail_image";
      return true;
    };
    const incomingImageKind = (kind) => {
      if (module === "overview") return kind === "main_image";
      if (module === "main_images") return kind === "main_image";
      if (module === "detail_images") return kind === "detail_image";
      return false;
    };
    const existingImages = existing.media?.images || [];
    const incomingImages = incoming.media?.images || [];
    const existingIgnored = existing.media?.ignoredImages || [];
    const incomingIgnored = incoming.media?.ignoredImages || [];
    const replaceData = module === "overview" || module === "product_data";
    const replaceVideo = module === "overview" || module === "video";
    const merged = {
      ...existing,
      ...(replaceData ? incoming : {
        sourceUrl: incoming.sourceUrl || existing.sourceUrl,
        canonicalUrl: incoming.canonicalUrl || existing.canonicalUrl,
        title: incoming.title || existing.title,
        shopName: incoming.shopName || existing.shopName,
        shopUrl: incoming.shopUrl || existing.shopUrl,
        collectedAt: incoming.collectedAt || existing.collectedAt
      }),
      media: {
        images: [
          ...existingImages.filter((row) => keepImageKind(row.kind)),
          ...incomingImages.filter((row) => incomingImageKind(row.kind))
        ],
        ignoredImages: [
          ...existingIgnored.filter((row) => keepImageKind(row.kind)),
          ...incomingIgnored.filter((row) => incomingImageKind(row.kind))
        ],
        videos: replaceVideo ? (incoming.media?.videos || []) : (existing.media?.videos || [])
      },
      skuSnapshots: replaceData && Array.isArray(incoming.skuSnapshots) && incoming.skuSnapshots.length
        ? incoming.skuSnapshots
        : (existing.skuSnapshots || []),
      skuCollectionState: replaceData
        ? (incoming.skuCollectionState || existing.skuCollectionState || "current_selection_only")
        : (existing.skuCollectionState || incoming.skuCollectionState || "current_selection_only"),
      skuCollectionSummary: replaceData
        ? (incoming.skuCollectionSummary || existing.skuCollectionSummary || {})
        : (existing.skuCollectionSummary || incoming.skuCollectionSummary || {}),
      moduleStates: { ...(existing.moduleStates || {}), ...(incoming.moduleStates || {}) },
      qaData: incoming.qaData || existing.qaData || null
    };
    if (module === "detail_images") {
      merged.detailLoadRequested = incoming.detailLoadRequested;
      merged.detailLoadState = incoming.detailLoadState;
      merged.detailLoadSteps = incoming.detailLoadSteps;
    }
    if (module === "video") merged.videoProbe = incoming.videoProbe;
    const incompleteRequiredModule = Object.entries(merged.moduleStates || {}).some(([name, state]) => {
      if (["video", "transaction_area"].includes(name)) return false;
      const status = state?.status;
      if (status === "failed" || status === "partial") return true;
      return status === "not_observed";
    });
    if (incompleteRequiredModule) {
      merged.completionState = "partial_product_modules";
    } else if (merged.completionState === "partial_product_modules") {
      merged.completionState = "complete_observed_product";
    }
    return merged;
  }

  function rowsFromRawReview(raw, itemId, collectedAt = new Date().toISOString()) {
    const author = asText(raw?.username);
    const contents = (raw?.contents || []).filter((row) => asText(row?.text));
    const dates = unique(raw?.dates);
    const purchasedSku = asText(raw?.purchased_sku);
    const platformId = asText(raw?.platform_review_id);
    const media = (raw?.media || []).map((row) => ({
      kind: row?.kind === "video" ? "video" : "image",
      url: safeMediaUrl(row?.src, row?.kind === "video" ? "video" : "image")
    })).filter((row) => row.url);
    return contents.map((contentRow, index) => {
      const role = contentRow?.role === "followup" ? "followup" : "review";
      const content = asText(contentRow?.text);
      const dateText = role === "followup"
        ? asText(contentRow?.relative_event)
        : asText(dates[Math.min(index, Math.max(0, dates.length - 1))]);
      const reviewId = platformId && index === 0
        ? platformId
        : derivedReviewId(itemId, author, dateText, purchasedSku, content, role);
      return {
        key: `${itemId}:${reviewId}:${role}`,
        reviewId,
        reviewIdType: platformId && index === 0 ? "platform" : "derived",
        itemId: asText(itemId),
        productId: `tmall:${asText(itemId)}`,
        role,
        authorId: pseudonymizeAuthor(author),
        dateText,
        purchasedSkuText: purchasedSku,
        content,
        media: index === 0 ? media : [],
        collectedAt
      };
    });
  }

  function chooseReviewCompleteness({ exhausted = false, foldedCount = 0, limitReached = false, paused = false } = {}) {
    if (paused) return "partial_user_paused";
    if (limitReached) return "partial_limit_sample";
    if (Number(foldedCount || 0) > 0) return "partial_platform_folded";
    return exhausted ? "complete_visible_panel_exhausted" : "partial_browser_visibility";
  }

  function normalizeQaData(raw, itemId, collectedAt = new Date().toISOString()) {
    const normalizedItemId = asText(itemId);
    const questions = [];
    const seenQuestions = new Set();
    for (const item of raw?.items || []) {
      const questionText = asText(item?.question);
      if (!questionText) continue;
      const questionId = `question:${hashText(`${normalizedItemId}\u241f${questionText}`)}`;
      if (seenQuestions.has(questionId)) continue;
      seenQuestions.add(questionId);
      const answers = [];
      const seenAnswers = new Set();
      for (const answer of item?.answers || []) {
        const content = asText(answer?.content);
        if (!content) continue;
        const author = asText(answer?.author);
        const metaText = asText(answer?.meta_text);
        const buyerTag = asText(answer?.buyer_tag);
        const answerId = `answer:${hashText([normalizedItemId, questionText, author, content, metaText].join("\u241f"))}`;
        if (seenAnswers.has(answerId)) continue;
        seenAnswers.add(answerId);
        answers.push({
          answerId,
          authorId: pseudonymizeAuthor(author),
          content,
          metaText,
          buyerTag
        });
      }
      questions.push({ questionId, questionText, answers });
    }
    const totalHint = Number(raw?.total_hint || 0);
    const exhausted = Boolean(raw?.exhausted);
    return {
      itemId: normalizedItemId,
      questions,
      questionCount: questions.length,
      answerCount: questions.reduce((sum, row) => sum + row.answers.length, 0),
      totalHint,
      answerPolicy: asText(raw?.answer_policy) || "visible_first_answer_only",
      completeness: exhausted && (!totalHint || questions.length >= totalHint)
        ? "complete_visible_qa_exhausted"
        : "partial_visible_qa",
      collectedAt
    };
  }

  function safeFilename(value, fallback = "商品", maxLength = 48) {
    const cleaned = asText(value).replace(/[<>:"/\\|?*\u0000-\u001F]/g, "_").replace(/[. ]+$/g, "");
    return (cleaned || fallback).slice(0, maxLength);
  }

  return {
    asText,
    canonicalItemUrl,
    chooseReviewCompleteness,
    derivedReviewId,
    hashText,
    isSupportedItemUrl,
    itemIdFromUrl,
    itemSiteFromUrl,
    platformLabel,
    normalizeProduct,
    mergeProductModule,
    normalizeQaData,
    pseudonymizeAuthor,
    rowsFromRawReview,
    safeFilename,
    safeMediaUrl,
    normalizePriceCandidates,
    parameterValueFromRow,
    skuMappingStatus,
    skuParameterWarnings,
    imageDimensionsFromUrl,
    imageQuality,
    detailContentStatus,
    isPlatformNoticeImageUrl,
    canonicalImageAssetKey,
    normalizeParameterPair,
    isPrimaryPriceCandidate,
    isSkuGroupLabel,
    isPotentialSkuGroupLabel,
    isUsableSkuOption,
    canonicalSkuGroups,
    normalizeTransactionSnapshot,
    normalizeVideoGroups,
    imageDownloadCandidates,
    skuSelectionLabel,
    availableSkuCombinationUpperBound,
    skuSelectionAfterChoice,
    skuSnapshotKey,
    mainGalleryFingerprint,
    skuMainImagesForSnapshot,
    unique
  };
});
