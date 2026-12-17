(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.BrandbaiDouyinCommerceDom = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";
  const GROUP = /^(?:口味分类|规格分类|选择规格|尺寸规格|颜色分类|颜色|尺码|尺寸|款式|型号|规格|套餐|套餐类型|净含量|容量|数量|选择)$/;
  const STOP = /^(?:购买数量|订单留言|优惠明细|订单运费|收货地址|配送至|支付|立即购买|领券购买|加入购物车|物流|保障|商品详情|商品评价|产品参数|价格说明|温馨提示|订单发票)/;
  const HIDDEN = '[hidden],[inert],[aria-hidden="true"],[id^="brandbai-"]';
  const clean = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const text = (node) => clean(node?.innerText || node?.textContent);
  // Review totals are presentation labels, not product identity. Douyin
  // abbreviates larger totals (1.5万/1.5w); all consumers must agree on the
  // tab grammar, while only an unabridged integer is an exact count.
  function parseReviewTabLabel(value) {
    const label = clean(value).replace(/\s+/g, "");
    if (label === "商品评价") return { countText: "", count: null, approximate: false };
    const match = label.match(/^商品评价(?:\(([^()（）]+)\)|（([^()（）]+)）)$/);
    if (!match) return null;
    const countText = match[1] || match[2];
    if (!/^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?(?:万|亿|千|[wWkK])?\+?$/.test(countText)) return null;
    const unit = /[万亿千wWkK]/.test(countText);
    if (countText.includes(".") && !unit) return null;
    const approximate = unit || countText.endsWith("+");
    const count = approximate ? null : Number(countText.replace(/,/g, ""));
    if (count !== null && !Number.isSafeInteger(count)) return null;
    return { countText, count, approximate };
  }
  function panelReadFailure(status) {
    if (status === "none") return "尚未检测到商品详情面板。请在作品画面手动点开小黄车，待商品标题和主图显示后，再读取商品资料；无需反复点击读取。";
    if (status === "ambiguous") return "当前存在多个商品面板，无法确认商品归属；请只保留目标商品后重试";
    return "商品面板已打开，但标题、来源或页面结构尚未稳定确认，已停止读取；请等待页面加载完成后重试，如仍失败可导出识别诊断。";
  }
  function mediaKey(value) {
    try {
      const url = new URL(value);
      if (!/(^|\.)(?:ecombdimg\.com|detailpage\.byteimg\.com)$/.test(url.hostname)) return "";
      if (/(?:qrcode|qr[-_]?code|avatar|girdle|second_page|priority|\/common\/|shop_)/i.test(url.pathname)) return "";
      // CDN transforms may differ between the main gallery and SKU thumbnail.
      return url.pathname.split("~tplv-")[0];
    } catch (_) { return ""; }
  }
  function createInspector({ document, window, isVisible, isRendered }) {
    const rendered = (node) => Boolean(node && node.isConnected !== false && !node.closest?.(HIDDEN) && isRendered(node));
    const live = (node) => rendered(node) && isVisible(node);
    const all = (node, selector) => Array.from(node?.querySelectorAll(selector) || []);
    const leaves = (node) => all(node, "h1,h2,h3,h4,p,div,span,button,label,dt,dd")
      .filter((child) => rendered(child) && text(child) && !Array.from(child.children).some((part) => text(part).length > 3));
    const minimal = (nodes) => nodes.filter((node) => !nodes.some((other) => node !== other && node.contains(other)));
    const images = (node) => all(node, "img").filter((image) => rendered(image) && mediaKey(image.currentSrc || image.src)
      && !image.closest('.FDag2E0P,.PEzhiR4O,[data-role="product-reviews"],[class*="avatar" i]')
      && (Math.min(image.naturalWidth || 0, image.naturalHeight || 0) >= 300 || image.getBoundingClientRect().width >= 100));
    function tabLeaves(node) {
      return leaves(node).filter((leaf) => text(leaf) === "商品详情" || parseReviewTabLabel(text(leaf)));
    }
    function hasTabs(node) {
      const labels = tabLeaves(node).map(text);
      return labels.includes("商品详情") && labels.some((label) => /^商品评价/.test(label));
    }
    function headerFields(panel) {
      const firstTab = tabLeaves(panel)[0];
      // DOM leaves are presentation fragments, not product fields. Preserve
      // the enclosing title/price component while staying before the tabs.
      return all(panel, "h1,h2,h3,h4,p,div,span,button,label,dt,dd,b,strong,em,small,a")
        .filter((node) => rendered(node) && (!firstTab || Boolean(node.compareDocumentPosition(firstTab) & 4))
          && !node.contains(firstTab) && text(node).length <= 260
          && !node.closest('.FDag2E0P,.PEzhiR4O,[data-role="product-reviews"],[role="radio"],[role="option"],[data-sku-id]'));
    }
    function pricesFromFields(fields) {
      const values = new Set();
      for (const node of fields) {
        let value = text(node).replace(/\s+/g, "");
        if (!value || value.length > 80) continue;
        // Currency may be a narrow child or a CSS pseudo element. Read it
        // only inside this small, visible monetary component, never from an
        // unrelated sibling or a guessed currency for a naked number.
        const before = clean(window.getComputedStyle(node, "::before").content).replace(/^["']|["']$/g, "");
        if (/^[￥¥]$/.test(before) && /^\d/.test(value)) value = before + value;
        const money = /(?:优惠前|券后|到手价?|原价|现价|预售价|售价|价格|活动价|限时价|平台补贴后)?[￥¥]\d+(?:\.\d+)?(?:元|起)?/g;
        const matches = value.match(money) || [];
        const remainder = value.replace(money, "");
        if (!matches.length || !/^(?:(?:优惠前|券后|到手价?|原价|现价|预售价|售价|价格|活动价|限时价|平台补贴后|起|元|[:：·|｜]))*$/.test(remainder)) continue;
        matches.forEach((price) => values.add(price));
      }
      const monetaryValue = (price) => price.match(/[￥¥]\d+(?:\.\d+)?/)?.[0];
      return Array.from(values).filter((price) => {
        if (!/[元起]$/.test(price) && (values.has(price + '起') || values.has(price + '元'))) return false;
        return !/^[￥¥]/.test(price) || !Array.from(values).some((other) => !/^[￥¥]/.test(other) && monetaryValue(other) === monetaryValue(price));
      });
    }
    function inspect(searchRoot = document) {
      // Start from actual tab labels, not every div's aggregate innerText.
      // Walk their ancestors so an underlying feed cannot outvote an open
      // detail pane merely because it also contains a purchase button.
      const tabs = all(searchRoot, "div,span,button,a").filter((node) => rendered(node)
        && parseReviewTabLabel(text(node)));
      const candidates = new Set();
      let incomplete = false;
      for (const tab of tabs) {
        for (let node = tab.parentElement; node && node !== document.body && node !== document.documentElement; node = node.parentElement) {
          if (!live(node)) continue;
          const rect = node.getBoundingClientRect();
          if (rect.width < 280 || rect.width > window.innerWidth + 32 || rect.height < 240) continue;
          if (!hasTabs(node) || !images(node).length) continue;
          incomplete = true;
          const identity = header(node);
          // Missing price is a field gap, not proof the product does not
          // exist. Title + shop + owned media may establish the surface;
          // ambiguous/missing title must still fail closed.
          if (!identity.title || (!identity.shopName && !identity.priceTexts.length)) continue;
          candidates.add(node);
          break;
        }
      }
      const panels = minimal(Array.from(candidates));
      return { status: panels.length === 1 ? "recognized" : panels.length ? "ambiguous" : incomplete ? "incomplete" : "none", panel: panels.length === 1 ? panels[0] : null };
    }
    function header(panel) {
      const firstTab = tabLeaves(panel)[0];
      const rows = leaves(panel).filter((row) => !firstTab || Boolean(row.compareDocumentPosition(firstTab) & 4));
      const fields = headerFields(panel);
      const priceTexts = pricesFromFields(fields);
      const shops = Array.from(new Set(rows.map(text).filter((value) => /(?:旗舰店|专卖店|专营店|官方店)$/.test(value) && value.length <= 80)));
      const explicit = fields.filter((row) => row.matches("h1,[data-e2e='product-title'],[data-role='product-title'],.vs9hmvGz"));
      if (new Set(explicit.map(text)).size > 1 || shops.length > 1) return { title: "", shopName: "", titleNode: null, priceTexts };
      const ranked = (explicit.length ? explicit : fields).filter((row) => {
        const value = text(row);
        return value.length >= 8 && value.length <= 220 && !shops.includes(value)
          && !STOP.test(value) && !/^(?:已选择|推荐|客服|进店|已售|销量|[￥¥\d])/.test(value)
          && !/[￥¥]\s*\d/.test(value) && !/推荐$/.test(value)
          && !all(row, "img,input,button").length
          && !GROUP.test(value) && !row.closest('[role="radio"],[role="option"],[data-sku-id]');
      }).map((node) => {
        const style = window.getComputedStyle(node);
        let priceContext = 0;
        for (let ancestor = node.parentElement, depth = 0; ancestor && ancestor !== panel && depth < 3; ancestor = ancestor.parentElement, depth += 1) {
          if (/[￥¥]\s*\d/.test(text(ancestor))) { priceContext = 80; break; }
        }
        return { node, value: text(node), score: (parseFloat(style.fontSize) || 0) * 10 + ((parseInt(style.fontWeight, 10) || 0) >= 600 ? 80 : 0) + priceContext };
      }).sort((a, b) => b.score - a.score);
      const titles = ranked.filter((row) => !ranked.some((other) => other.node !== row.node && other.node.contains(row.node) && other.score === row.score));
      const top = titles[0];
      const conflict = titles.some((row) => row.value !== top?.value && row.score >= (top?.score || 0));
      return { title: top && !conflict ? top.value : "", shopName: shops.length === 1 ? shops[0] : "", titleNode: top && !conflict ? top.node : null, priceTexts };
    }
    function diagnose() {
      const result = inspect();
      const tabs = all(document, "div,span,button,a").filter((node) => rendered(node) && parseReviewTabLabel(text(node)));
      const seen = new Set();
      const candidates = [];
      for (const tab of tabs) {
        for (let node = tab.parentElement; node && node !== document.body && node !== document.documentElement; node = node.parentElement) {
          if (seen.has(node) || !live(node) || !hasTabs(node)) continue;
          seen.add(node);
          const bounds = node.getBoundingClientRect();
          if (bounds.width < 280 || bounds.height < 240) continue;
          const info = header(node);
          candidates.push({ width: Math.round(bounds.width), height: Math.round(bounds.height),
            productImageCount: images(node).length, headerFieldCount: headerFields(node).length,
            titleConfirmed: Boolean(info.title), shopConfirmed: Boolean(info.shopName), priceCount: info.priceTexts.length,
            missing: [!images(node).length && "product_media", !info.title && "product_title", !info.shopName && !info.priceTexts.length && "shop_or_price"].filter(Boolean) });
          if (candidates.length >= 12) break;
        }
        if (candidates.length >= 12) break;
      }
      // Strict allowlist: no page text, URLs, IDs, DOM HTML, cookies, buyer
      // names, address, phone or comment content leave this function.
      return { schema: "brandbai.douyin.commerce-diagnostic.v1", status: result.status,
        viewport: { width: window.innerWidth, height: window.innerHeight }, reviewTabCount: tabs.length, candidates };
    }
    function purchaseScope(panel) {
      const keys = new Set(images(panel).map((image) => mediaKey(image.currentSrc || image.src)));
      const modal = panel.closest('[role="dialog"],[aria-modal="true"],.lqrK15Gt');
      const candidates = all(document, "aside,section,div").filter((node) => {
        if (!live(node) || node === panel || panel.contains(node) || node.contains(panel)) return false;
        const value = text(node);
        if (!/已选择/.test(value) || !/(?:购买数量|支付\s*[￥¥])/.test(value)) return false;
        // Never bind by generic labels such as 单只装/双支装 or 数量 alone.
        const sameModal = modal && modal !== document.body && modal.contains(node)
          && node.closest('[role="dialog"],[aria-modal="true"],.lqrK15Gt') === modal;
        return sameModal || images(node).some((image) => keys.has(mediaKey(image.currentSrc || image.src)));
      });
      const panes = minimal(candidates);
      return panes.length === 1 ? panes[0] : null;
    }
    function groupBlocks(scope) {
      const rows = leaves(scope);
      const headers = rows.filter((node) => GROUP.test(text(node)));
      const groups = [];
      for (const heading of headers) {
        // Find the smallest enclosing block with values but without another
        // group or checkout heading. This preserves wrapped option labels.
        let block = null;
        for (let node = heading.parentElement; node && scope.contains(node); node = node.parentElement) {
          const children = leaves(node).filter((row) => row !== heading && !row.contains(heading));
          if (children.some((row) => GROUP.test(text(row)) || STOP.test(text(row)))) break;
          if (children.length) { block = node; break; }
          if (node === scope) break;
        }
        if (!block) continue;
        const controls = all(block, 'button,[role="radio"],[role="option"],[data-sku-id]').filter((node) => rendered(node) && !node.contains(heading));
        let optionNodes = minimal(controls);
        if (!optionNodes.length) {
          // A common layout is heading + list + cards. Walk the sibling
          // branches, unwrapping a single list without splitting each card's
          // title, dimensions and thumbnail into fake options.
          let branch = heading;
          while (branch.parentElement && branch.parentElement !== block) branch = branch.parentElement;
          optionNodes = Array.from(block.children).filter((node) => node !== branch && rendered(node) && text(node));
          while (optionNodes.length === 1 && optionNodes[0].children.length > 1) {
            if (optionNodes[0].matches('button,[role="radio"],[role="option"],[data-sku-id]')
              || Array.from(optionNodes[0].children).some((node) => node.tagName === "IMG")
              || parseFloat(window.getComputedStyle(optionNodes[0]).borderTopWidth) > 0) break;
            const children = Array.from(optionNodes[0].children).filter((node) => rendered(node) && text(node));
            if (children.length < 2 || children.some((node) => node.tagName === "IMG")) break;
            optionNodes = children;
          }
        }
        const options = optionNodes.map((node) => ({ node, value: text(node) })).filter(({ value }) => value.length >= 1 && value.length <= 280
          && !GROUP.test(value) && !STOP.test(value) && !/^(?:[+−-]|已选择.*)$/.test(value));
        const unique = Array.from(new Map(options.map((option) => [option.value, option])).values());
        if (!unique.length) continue;
        if (text(heading) === "数量" && unique.every(({ value }) => /^\d+$/.test(value))) continue;
        groups.push({ name: text(heading) === "选择" ? "页面可见规格" : text(heading), scope: block, options: unique });
      }
      // Duplicate group headings with different values are ambiguous, not
      // an invitation to merge multiple products or fabricate combinations.
      return groups.filter((group) => groups.filter((other) => other.name === group.name).length === 1);
    }
    function skuGroups(panel) {
      const local = groupBlocks(panel);
      const purchase = purchaseScope(panel);
      const remote = purchase ? groupBlocks(purchase) : [];
      return remote.length ? remote : local;
    }
    function mainImage(panel) {
      const firstTab = tabLeaves(panel)[0];
      if (!firstTab) return null;
      const galleries = all(panel, '.swiper-container,[data-role="product-main-gallery"],[data-e2e="product-main-gallery"]')
        .filter((node) => rendered(node) && !node.contains(firstTab) && Boolean(node.compareDocumentPosition(firstTab) & 4)
          && !node.closest('.FDag2E0P,.PEzhiR4O,[data-role="product-reviews"]'));
      const distinct = minimal(galleries);
      if (distinct.length !== 1) return null;
      const slides = all(distinct[0], '[data-swiper-slide-index="0"]')
        .filter((node) => rendered(node) && !node.matches('.swiper-slide-duplicate'));
      if (slides.length !== 1) return null;
      const candidates = images(slides[0]).filter((image) => Math.min(image.naturalWidth || 0, image.naturalHeight || 0) >= 300);
      if (candidates.length !== 1) return null;
      return { node: candidates[0], kind: all(slides[0], 'video').length ? 'main_video_poster' : 'product_main' };
    }
    function reviewRegion(panel) {
      const bars = minimal(all(panel, 'div,section').filter((node) => rendered(node)
        && Array.from(node.children).some((part) => text(part) === '商品详情')
        && Array.from(node.children).some((part) => parseReviewTabLabel(text(part)))));
      if (bars.length !== 1) return null;
      const area = bars[0].parentElement;
      if (!area || area === panel || !panel.contains(area)) return null;
      const labels = leaves(area).map(text);
      return labels.includes('综合') && labels.includes('最新') && labels.some((label) => /^全部(?:\s*[（(][\d,]+[）)])?$/.test(label)) ? area : null;
    }
    function parameterLines(panel) {
      const heading = leaves(panel).find((node) => text(node) === "产品参数");
      if (!heading) return [];
      for (let node = heading.parentElement; node && panel.contains(node); node = node.parentElement) {
        const rows = leaves(node).map(text);
        if (rows.length > 1) {
          if (rows.some((value) => /^(?:已选择|购买数量|订单留言|收货地址|支付|优惠明细)/.test(value))) return [];
          // Pair each label with the value in the SAME row. A short value
          // such as 喜纯/无 is often repeated by nested div/span wrappers;
          // flattening "leaves" shifts every subsequent parameter.
          const pairs = all(node, 'div,li,tr').map((row) => {
            const parts = Array.from(row.children).filter((part) => rendered(part) && text(part));
            if (parts.length !== 2 || row.contains(heading) || all(row, 'img,input,button').length) return null;
            const name = text(parts[0]), value = text(parts[1]);
            if (!name || name.length > 40 || !value || value.length > 300 || !/[\p{L}]/u.test(name) || STOP.test(name)) return null;
            return { node: row, name, value };
          }).filter(Boolean);
          const local = pairs.filter((pair) => !pairs.some((other) => other !== pair && pair.node.contains(other.node)));
          const unique = local.filter((pair) => !local.some((other) => other.name === pair.name && other.value !== pair.value));
          return ['产品参数', ...Array.from(new Map(unique.map((pair) => [pair.name, pair])).values()).flatMap((pair) => [pair.name, pair.value])];
        }
        if (node === panel) break;
      }
      return [];
    }
    return Object.freeze({ inspect, header, mainImage, reviewRegion, purchaseScope, skuGroups, parameterLines, diagnose });
  }
  return Object.freeze({ createInspector, mediaKey, parseReviewTabLabel, panelReadFailure });
});
