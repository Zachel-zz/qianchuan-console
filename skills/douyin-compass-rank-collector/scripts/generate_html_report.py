#!/usr/bin/env python3
"""
generate_html_report.py — 爆款视频共性分析 HTML 报告生成器

输入：compass_clean.json（TOP200 结构化榜单）
输出：自包含 HTML 文件（内联 CSS，无外部依赖）

分析维度：
1. 概览仪表盘（总量、TOP1、平均互动率）
2. 观看量分布
3. 支付金额分布
4. 内容主题聚类（基于标题关键词）
5. 高频话题标签 TOP20
6. 发布时段分布
7. 多视频上榜账号排行
8. TOP20 爆款卡片
"""
import argparse, json, re, html
from collections import Counter, defaultdict
from datetime import datetime

# ---------- 数据清洗 ----------
def parse_range(s):
    """把 '250万 - 500万' / '5,599' / '¥25万 - ¥50万' 转成数值（单位：观看/元/次）"""
    if not s:
        return 0
    s = s.replace('¥', '').replace(',', '').strip()
    parts = re.split(r'\s*-\s*', s)
    nums = []
    for p in parts:
        p = p.strip()
        m = re.match(r'([\d.]+)(万)?', p)
        if m:
            v = float(m.group(1))
            if m.group(2) == '万':
                v *= 10000
            nums.append(v)
    if not nums:
        return 0
    return sum(nums) / len(nums)

# ---------- 主题聚类 ----------
THEMES = [
    ("马桶/洁厕", ['马桶', '洁厕', '蓝泡泡', '厕块', '洁厕宝', '洁厕块', '除垢', '香香']),
    ("浴室/水垢/玻璃", ['浴室', '水垢', '玻璃', '卫生间', '花洒', '水龙头', '镜子']),
    ("厨房/锅底", ['锅底', '厨房', '锅具', '烧黑', '除黑', '油污', '炉架']),
    ("管道疏通/下水道", ['管道', '疏通', '下水道', '地漏', '下水', '排水', '反味']),
    ("地板/洗地机", ['地板', '洗地', '拖地']),
    ("衣物/去渍", ['衣物', '去油', '去渍', '油渍', '霉斑', '羽绒服']),
    ("墙面/装修清洁", ['装修', '水泥', '瓷砖', '墙']),
]

def classify_theme(title):
    hits = []
    for name, kws in THEMES:
        if any(kw in title for kw in kws):
            hits.append(name)
    return hits if hits else ["其他"]

# ---------- 标题特征 ----------
def title_features(title):
    tags = re.findall(r'#([^#\s]+)', title)
    has_question = bool(re.search(r'[？?]', title))
    has_exclaim = bool(re.search(r'[！!]', title))
    has_number = bool(re.search(r'\d', title))
    colloquial = any(w in title for w in ['我去', '谁懂', '太好用', '真的', '绝了', '惊艳', '跟风', '保姆', '家政阿姨'])
    return tags, has_question, has_exclaim, has_number, colloquial

# ---------- 主流程 ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--title', default='爆款视频共性分析报告')
    ap.add_argument('--category', default='')
    ap.add_argument('--date-range', default='')
    args = ap.parse_args()

    with open(args.input, 'r', encoding='utf-8') as f:
        records = json.load(f)

    # 清洗数值
    for r in records:
        r['views_num'] = parse_range(r.get('views', ''))
        r['gmv_num'] = parse_range(r.get('gmv', ''))
        r['likes_num'] = parse_range(r.get('likes', ''))
        r['comments_num'] = parse_range(r.get('comments', ''))
        r['shares_num'] = parse_range(r.get('shares', ''))
        # 发布小时
        m = re.search(r'(\d{2})/(\d{2})\s+(\d{2}):(\d{2})', r.get('time', ''))
        r['hour'] = int(m.group(3)) if m else -1
        r['month'] = int(m.group(1)) if m else 0

    total = len(records)
    avg_views = sum(r['views_num'] for r in records) / total
    avg_gmv = sum(r['gmv_num'] for r in records) / total
    avg_like_rate = sum(r['likes_num']/r['views_num'] for r in records if r['views_num']>0) / total * 100
    avg_comment_rate = sum(r['comments_num']/r['views_num'] for r in records if r['views_num']>0) / total * 100
    avg_share_rate = sum(r['shares_num']/r['views_num'] for r in records if r['views_num']>0) / total * 100

    # 观看量分布
    view_buckets = [(0, 500000, '0-50万'), (500000, 1000000, '50-100万'),
                    (1000000, 2500000, '100-250万'), (2500000, 5000000, '250-500万'),
                    (5000000, 10000000, '500-1000万'), (10000000, float('inf'), '1000万+')]
    view_dist = Counter()
    for r in records:
        for lo, hi, label in view_buckets:
            if lo <= r['views_num'] < hi:
                view_dist[label] += 1
                break

    # 支付金额分布
    gmv_buckets = [(0, 2500, '¥0-250'), (2500, 25000, '¥0.25-2.5万'),
                   (25000, 50000, '¥2.5-5万'), (50000, 100000, '¥5-10万'),
                   (100000, 250000, '¥10-25万'), (250000, 500000, '¥25-50万'),
                   (500000, float('inf'), '¥50万+')]
    gmv_dist = Counter()
    for r in records:
        for lo, hi, label in gmv_buckets:
            if lo <= r['gmv_num'] < hi:
                gmv_dist[label] += 1
                break

    # 主题聚类
    theme_counter = Counter()
    for r in records:
        for t in classify_theme(r['title']):
            theme_counter[t] += 1

    # 话题标签
    tag_counter = Counter()
    for r in records:
        tags, *_ = title_features(r['title'])
        for t in tags:
            tag_counter[t] += 1

    # 发布小时
    hour_dist = Counter()
    for r in records:
        if r['hour'] >= 0:
            hour_dist[r['hour']] += 1

    # 多视频上榜账号
    account_counter = Counter(r['account'] for r in records)
    multi_accounts = [(a, c) for a, c in account_counter.most_common() if c >= 2]

    # 标题特征
    q_count = sum(1 for r in records if title_features(r['title'])[1])
    e_count = sum(1 for r in records if title_features(r['title'])[2])
    n_count = sum(1 for r in records if title_features(r['title'])[3])
    c_count = sum(1 for r in records if title_features(r['title'])[4])
    has_tag_count = sum(1 for r in records if title_features(r['title'])[0])

    # ---------- 生成 HTML ----------
    def fmt_num(n):
        if n >= 10000:
            return f'{n/10000:.1f}万'
        return f'{n:,.0f}'

    def bar_chart(counter, buckets_labels, color='#3370ff'):
        max_v = max(counter.values()) if counter else 1
        rows = []
        for lo, hi, label in buckets_labels:
            v = counter.get(label, 0)
            pct = v / total * 100
            width = v / max_v * 100
            rows.append(f'''
            <div class="bar-row">
              <div class="bar-label">{label}</div>
              <div class="bar-track"><div class="bar-fill" style="width:{width:.1f}%;background:{color}"></div></div>
              <div class="bar-val">{v} 条 ({pct:.0f}%)</div>
            </div>''')
        return '\n'.join(rows)

    def simple_bar(counter, color='#34a853', max_items=10):
        items = counter.most_common(max_items)
        max_v = items[0][1] if items else 1
        rows = []
        for name, v in items:
            width = v / max_v * 100
            rows.append(f'''
            <div class="bar-row">
              <div class="bar-label small">{html.escape(str(name))}</div>
              <div class="bar-track"><div class="bar-fill" style="width:{width:.1f}%;background:{color}"></div></div>
              <div class="bar-val">{v}</div>
            </div>''')
        return '\n'.join(rows)

    # TOP20 卡片
    top20_cards = []
    for r in records[:20]:
        themes = classify_theme(r['title'])
        top20_cards.append(f'''
        <div class="rank-card">
          <div class="rank-num">{r['rank']}</div>
          <div class="rank-body">
            <div class="rank-title">{html.escape(r['title'][:60])}</div>
            <div class="rank-meta">
              <span class="badge">{html.escape(r['account'])}</span>
              <span class="badge time">{r['time']}</span>
              {''.join(f'<span class="badge theme">{html.escape(t)}</span>' for t in themes)}
            </div>
            <div class="rank-stats">
              <span>观看 <b>{fmt_num(r['views_num'])}</b></span>
              <span>支付 <b>¥{fmt_num(r['gmv_num'])}</b></span>
              <span>赞 <b>{fmt_num(r['likes_num'])}</b></span>
              <span>评 <b>{fmt_num(r['comments_num'])}</b></span>
              <span>转 <b>{fmt_num(r['shares_num'])}</b></span>
            </div>
          </div>
        </div>''')

    hour_labels = [(h, f'{h:02d}:00') for h in range(24)]
    hour_rows = []
    max_h = max(hour_dist.values()) if hour_dist else 1
    for h, label in hour_labels:
        v = hour_dist.get(h, 0)
        width = v / max_h * 100
        hour_rows.append(f'''
        <div class="bar-row">
          <div class="bar-label small">{label}</div>
          <div class="bar-track"><div class="bar-fill" style="width:{width:.1f}%;background:#9b59b6"></div></div>
          <div class="bar-val">{v}</div>
        </div>''')

    multi_rows = []
    if multi_accounts:
        max_a = multi_accounts[0][1]
        for a, c in multi_accounts[:10]:
            width = c / max_a * 100
            multi_rows.append(f'''
            <div class="bar-row">
              <div class="bar-label small">{html.escape(a)}</div>
              <div class="bar-track"><div class="bar-fill" style="width:{width:.1f}%;background:#e67e22"></div></div>
              <div class="bar-val">{c} 条</div>
            </div>''')
    else:
        multi_rows.append('<p>本期无重复上榜账号</p>')

    # 共性结论
    top_theme = theme_counter.most_common(1)[0][0] if theme_counter else '-'
    top_tag = tag_counter.most_common(1)[0][0] if tag_counter else '-'
    peak_hour = hour_dist.most_common(1)[0][0] if hour_dist else '-'

    html_content = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>{html.escape(args.title)}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background: #f5f6f7; color: #1f2329; line-height: 1.6; }}
  .container {{ max-width: 960px; margin: 0 auto; padding: 32px 24px; }}
  h1 {{ font-size: 28px; margin-bottom: 8px; }}
  .subtitle {{ color: #646a73; margin-bottom: 32px; }}
  h2 {{ font-size: 20px; margin: 32px 0 16px; padding-left: 12px; border-left: 4px solid #3370ff; }}
  .cards {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 24px; }}
  .card {{ background: #fff; border-radius: 8px; padding: 16px; box-shadow: 0 1px 2px rgba(0,0,0,.05); }}
  .card .label {{ font-size: 12px; color: #8f959e; }}
  .card .value {{ font-size: 22px; font-weight: 600; margin-top: 4px; color: #3370ff; }}
  .panel {{ background: #fff; border-radius: 8px; padding: 20px; margin-bottom: 16px; box-shadow: 0 1px 2px rgba(0,0,0,.05); }}
  .bar-row {{ display: flex; align-items: center; margin-bottom: 8px; gap: 8px; }}
  .bar-label {{ width: 100px; font-size: 13px; color: #646a73; text-align: right; flex-shrink: 0; }}
  .bar-label.small {{ width: 180px; font-size: 12px; }}
  .bar-track {{ flex: 1; background: #f0f1f2; border-radius: 4px; height: 18px; overflow: hidden; }}
  .bar-fill {{ height: 100%; border-radius: 4px; transition: width .3s; }}
  .bar-val {{ width: 100px; font-size: 12px; color: #646a73; flex-shrink: 0; }}
  .insight {{ background: #e8f0ff; border-left: 4px solid #3370ff; padding: 12px 16px; border-radius: 4px; margin: 16px 0; font-size: 14px; }}
  .rank-card {{ display: flex; gap: 12px; background: #fff; border-radius: 8px; padding: 12px 16px; margin-bottom: 8px; box-shadow: 0 1px 2px rgba(0,0,0,.05); }}
  .rank-num {{ font-size: 24px; font-weight: 700; color: #3370ff; width: 40px; flex-shrink: 0; }}
  .rank-title {{ font-size: 14px; font-weight: 500; margin-bottom: 6px; }}
  .rank-meta {{ margin-bottom: 6px; }}
  .badge {{ display: inline-block; background: #f0f1f2; border-radius: 4px; padding: 2px 8px; font-size: 11px; margin-right: 4px; color: #646a73; }}
  .badge.theme {{ background: #e8f0ff; color: #3370ff; }}
  .badge.time {{ background: #fff3e0; color: #e67e22; }}
  .rank-stats {{ font-size: 12px; color: #646a73; }}
  .rank-stats span {{ margin-right: 12px; }}
  .rank-stats b {{ color: #1f2329; }}
  .tag-cloud {{ display: flex; flex-wrap: wrap; gap: 8px; }}
  .tag-cloud span {{ background: #f0f1f2; padding: 4px 12px; border-radius: 16px; font-size: 13px; }}
  .tag-cloud span.hot {{ background: #ffe8e8; color: #e53935; font-weight: 600; }}
</style>
</head>
<body>
<div class="container">
  <h1>{html.escape(args.title)}</h1>
  <p class="subtitle">类目：{html.escape(args.category) or '未指定'}　|　时间范围：{html.escape(args.date_range) or '未指定'}　|　样本：TOP{total}</p>

  <div class="insight">
    <b>核心共性：</b>本期爆款主要集中在「{top_theme}」题材，最高频标签为 #{html.escape(top_tag)}，发布高峰时段约在 {peak_hour}:00。
    平均观看 {fmt_num(avg_views)}，平均支付 ¥{fmt_num(avg_gmv)}，平均点赞率 {avg_like_rate:.2f}%、评论率 {avg_comment_rate:.2f}%、转发率 {avg_share_rate:.2f}%。
  </div>

  <div class="cards">
    <div class="card"><div class="label">上榜视频数</div><div class="value">{total}</div></div>
    <div class="card"><div class="label">平均观看</div><div class="value">{fmt_num(avg_views)}</div></div>
    <div class="card"><div class="label">平均支付</div><div class="value">¥{fmt_num(avg_gmv)}</div></div>
    <div class="card"><div class="label">平均点赞率</div><div class="value">{avg_like_rate:.2f}%</div></div>
  </div>

  <h2>一、观看量分布</h2>
  <div class="panel">{bar_chart(view_dist, view_buckets)}</div>

  <h2>二、支付金额分布</h2>
  <div class="panel">{bar_chart(gmv_dist, gmv_buckets, color='#34a853')}</div>

  <h2>三、内容主题聚类</h2>
  <div class="panel">{simple_bar(theme_counter, color='#9b59b6', max_items=8)}</div>

  <h2>四、高频话题标签 TOP20</h2>
  <div class="panel">
    <div class="tag-cloud">
    {''.join(f'<span class="{ "hot" if i<5 else "" }">#{html.escape(t)}（{c}）</span>' for i, (t, c) in enumerate(tag_counter.most_common(20)))}
    </div>
  </div>

  <h2>五、发布时段分布</h2>
  <div class="panel">{''.join(hour_rows)}</div>

  <h2>六、多视频上榜账号</h2>
  <div class="panel">{''.join(multi_rows)}</div>

  <h2>七、标题特征</h2>
  <div class="panel">
    <div class="bar-row"><div class="bar-label">含话题标签</div><div class="bar-track"><div class="bar-fill" style="width:{has_tag_count/total*100:.1f}%;background:#3370ff"></div></div><div class="bar-val">{has_tag_count} 条 ({has_tag_count/total*100:.0f}%)</div></div>
    <div class="bar-row"><div class="bar-label">口语化表达</div><div class="bar-track"><div class="bar-fill" style="width:{c_count/total*100:.1f}%;background:#3370ff"></div></div><div class="bar-val">{c_count} 条 ({c_count/total*100:.0f}%)</div></div>
    <div class="bar-row"><div class="bar-label">含数字</div><div class="bar-track"><div class="bar-fill" style="width:{n_count/total*100:.1f}%;background:#3370ff"></div></div><div class="bar-val">{n_count} 条 ({n_count/total*100:.0f}%)</div></div>
    <div class="bar-row"><div class="bar-label">疑问句</div><div class="bar-track"><div class="bar-fill" style="width:{q_count/total*100:.1f}%;background:#3370ff"></div></div><div class="bar-val">{q_count} 条 ({q_count/total*100:.0f}%)</div></div>
    <div class="bar-row"><div class="bar-label">感叹句</div><div class="bar-track"><div class="bar-fill" style="width:{e_count/total*100:.1f}%;background:#3370ff"></div></div><div class="bar-val">{e_count} 条 ({e_count/total*100:.0f}%)</div></div>
  </div>

  <h2>八、TOP20 爆款卡片</h2>
  {''.join(top20_cards)}

  <p style="text-align:center;color:#8f959e;font-size:12px;margin-top:32px;">
    数据来源：抖音电商罗盘 · 视频销量榜　|　本报告由 douyin-compass-rank-collector 自动生成
  </p>
</div>
</body>
</html>'''

    with open(args.out, 'w', encoding='utf-8') as f:
        f.write(html_content)
    print(f'HTML 报告已生成: {args.out} ({len(html_content)} bytes)')

if __name__ == '__main__':
    main()
