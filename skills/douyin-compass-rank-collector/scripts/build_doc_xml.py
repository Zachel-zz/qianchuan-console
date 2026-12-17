#!/usr/bin/env python3
"""
读取 compass_clean.json（TOP200 结构化榜单）和 details.json（TOP N 详情），
生成飞书文档 XML。

用法：
  python3 build_doc_xml.py --clean compass_clean.json --details details.json \
      --out compass-ranking.xml --video-dir compass-videos \
      --top-n 10 --title "个护家清 爆款视频榜"

输入 JSON 格式见 README 注释。
"""
import argparse, json, re, html, os

def esc(s):
    return html.escape(str(s), quote=True)

def clean_title(t):
    return re.sub(r'^(新上榜|\d+)\s*', '', t).strip()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--clean', required=True, help='TOP200 榜单 JSON 文件')
    ap.add_argument('--details', default='', help='TOP N 详情 JSON（含 douyin_id, duration, product 等），可选')
    ap.add_argument('--out', required=True)
    ap.add_argument('--video-dir', default='compass-videos')
    ap.add_argument('--top-n', type=int, default=10)
    ap.add_argument('--title', default='爆款视频榜 TOP200')
    ap.add_argument('--date-range', default='近7天')
    ap.add_argument('--category', default='')
    args = ap.parse_args()

    with open(args.clean, 'r', encoding='utf-8') as f:
        records = json.load(f)
    for r in records:
        r['title'] = clean_title(r['title'])

    details_map = {}
    if args.details and os.path.exists(args.details):
        with open(args.details, 'r', encoding='utf-8') as f:
            details_list = json.load(f)
        for d in details_list:
            details_map[d['rank']] = d

    p = []
    p.append(f'<title>{esc(args.title)}</title>')
    meta_parts = []
    if args.category:
        meta_parts.append(f'<b>类目：</b>{esc(args.category)}')
    meta_parts.append(f'<b>时间范围：</b>{esc(args.date_range)}')
    meta_parts.append('<b>数据来源：</b>抖音电商罗盘 · 视频销量榜')
    p.append('<p>' + '　|　'.join(meta_parts) + '</p>')
    p.append('<callout emoji="📊" background-color="light-blue"><p>本文档由罗盘爆款视频采集流程自动生成。TOP' + str(args.top_n) + ' 已附原视频文件；数据为罗盘区间值，非精确值。</p></callout>')

    # TOP N 详细卡片
    p.append(f'<h1>TOP{args.top_n} 爆款视频（含原视频）</h1>')
    for r in records[:args.top_n]:
        rank = r['rank']
        d = details_map.get(rank, {})
        p.append(f'<h2>TOP {rank}　{esc(r["title"][:40])}{"…" if len(r["title"])>40 else ""}</h2>')
        p.append('<table>')
        p.append('<colgroup><col width="120"/><col width="300"/><col width="120"/><col width="280"/></colgroup>')
        p.append('<tbody>')
        p.append(f'<tr><td background-color="light-gray"><p><b>账号</b></p></td><td><p>{esc(r["account"])}</p></td>'
                 f'<td background-color="light-gray"><p><b>抖音号</b></p></td><td><p>{esc(d.get("douyin_id","-"))}</p></td></tr>')
        video_path = f'./{args.video_dir}/rank{rank:02d}.mp4'
        video_cell = f'<source path="@.{video_path}" name="TOP{rank:02d}.mp4"/>' if os.path.exists(video_path) else '<p>（视频文件未下载）</p>'
        p.append(f'<tr><td background-color="light-gray"><p><b>发布时间</b></p></td><td><p>{esc(r["time"])}</p></td>'
                 f'<td background-color="light-gray"><p><b>视频文件</b></p></td><td>{video_cell}</td></tr>')
        if d.get('product'):
            p.append(f'<tr><td background-color="light-gray"><p><b>带货商品</b></p></td><td colspan="3"><p>{esc(d["product"])}</p></td></tr>')
        p.append('</tbody></table>')
        p.append('<table>')
        p.append('<colgroup><col width="160"/><col width="160"/><col width="160"/><col width="160"/></colgroup>')
        p.append('<thead><tr>')
        for h in ['观看次数', '用户支付金额', '点赞数', '评论/转发']:
            p.append(f'<th background-color="light-gray"><p><b>{h}</b></p></th>')
        p.append('</tr></thead>')
        p.append('<tbody><tr>')
        p.append(f'<td><p>{esc(r.get("views",""))}</p></td>')
        p.append(f'<td><p>{esc(r.get("gmv",""))}</p></td>')
        p.append(f'<td><p>{esc(r.get("likes",""))}</p></td>')
        p.append(f'<td><p>评论 {esc(r.get("comments",""))} / 转发 {esc(r.get("shares",""))}</p></td>')
        p.append('</tr></tbody></table>')
        p.append(f'<p><b>完整标题：</b>{esc(r["title"])}</p>')
        p.append('<hr/>')

    # TOP200 总表
    p.append(f'<h1>TOP{len(records)} 完整榜单</h1>')
    p.append('<table>')
    p.append('<colgroup><col width="50"/><col width="300"/><col width="140"/><col width="100"/><col width="120"/><col width="80"/><col width="80"/></colgroup>')
    p.append('<thead><tr>')
    for h in ['排名', '视频标题', '账号', '观看次数', '支付金额', '点赞', '评论/转发']:
        p.append(f'<th background-color="light-gray"><p><b>{h}</b></p></th>')
    p.append('</tr></thead>')
    p.append('<tbody>')
    for r in records:
        t = r['title'][:35] + ('…' if len(r['title']) > 35 else '')
        p.append('<tr>')
        p.append(f'<td><p>{r["rank"]}</p></td>')
        p.append(f'<td><p>{esc(t)}</p></td>')
        p.append(f'<td><p>{esc(r["account"])}</p></td>')
        p.append(f'<td><p>{esc(r.get("views",""))}</p></td>')
        p.append(f'<td><p>{esc(r.get("gmv",""))}</p></td>')
        p.append(f'<td><p>{esc(r.get("likes",""))}</p></td>')
        p.append(f'<td><p>{esc(r.get("comments",""))}/{esc(r.get("shares",""))}</p></td>')
        p.append('</tr>')
    p.append('</tbody></table>')

    with open(args.out, 'w', encoding='utf-8') as f:
        f.write('\n'.join(p))
    print(f'XML 已生成: {args.out} ({os.path.getsize(args.out)} bytes)')

if __name__ == '__main__':
    main()
