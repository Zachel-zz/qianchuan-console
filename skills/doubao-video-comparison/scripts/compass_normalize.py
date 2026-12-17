#!/usr/bin/env python3
"""把抖店罗盘（罗盘后台）页面采到的表格，标准化成统一结构并分好差组。

采集本身由 agent 在浏览器里完成（罗盘接口有 a_bogus 签名，不能直调 API），
本脚本只负责：解析 -> 统一字段 -> 打分 -> 分好差组 -> 产出 videos_scored.json。

支持两种输入：
  1) 罗盘「本店数据 → 自营视频」表（--source self）
  2) 罗盘「行业竞对 → 视频榜单」表（--source rank）

输入格式：markdown 表格文本 / 制表符分隔 / 逗号分隔 均可（页面复制出来就能用）。

用法：
  python3 scripts/compass_normalize.py --input self_table.txt --source self --out ./compass_out
  python3 scripts/compass_normalize.py --input rank_table.txt --source rank --ratio 0.3 --out ./compass_out
"""
import argparse
import json
import os
import re
import sys

# 区间值标记：出现这些形态就按区间处理，禁止算术
RANGE_SPLIT = re.compile(r"\s*[-~—至]\s*")


def parse_number(raw):
    """把 '15.93万' / '¥1.77万' / '¥1,617.75' / '6,557' / '250万 - 500万' 转成 (下限, 上限或None, 是否区间)。

    - 区间值只取上下限，不求和、不平均、不换算成精确值。
    - 识别不出时返回 (None, None, False)。
    """
    if raw is None:
        return None, None, False
    text = str(raw).replace("¥", "").replace(",", "").strip()
    if not text:
        return None, None, False

    def to_float(seg):
        seg = seg.strip().replace("¥", "").replace(",", "").replace("%", "")
        seg = seg.split()[0] if seg.split() else ""
        m = re.match(r"^([\d.]+)\s*(万|w|W|亿)?\+?$", seg)
        if not m:
            return None
        num = float(m.group(1))
        unit = m.group(2)
        if unit in ("万", "w", "W"):
            num *= 10000
        elif unit == "亿":
            num *= 100000000
        return round(num, 2)

    # 先判区间（如 250万 - 500万 / ¥25万 - ¥50万），区间只取上下限，不做任何算术
    parts = [p for p in RANGE_SPLIT.split(text) if p.strip()]
    if len(parts) >= 2:
        lo, hi = to_float(parts[0]), to_float(parts[-1])
        if lo is not None and hi is not None:
            return lo, hi, True

    # 单一值：只取第一个 token，丢掉后面的占比尾巴（如 15.93万 12.55%）
    return to_float(text), None, False


def split_row(line):
    line = line.strip()
    if line.startswith("|"):
        line = line.strip("|")
        cells = [c.strip() for c in line.split("|")]
    elif "\t" in line:
        cells = [c.strip() for c in line.split("\t")]
    else:
        cells = [c.strip() for c in line.split(",")]
    return [re.sub(r"<[^>]+>", "", c).strip() for c in cells]


def is_separator(cells):
    return all(re.match(r"^:?-{2,}:?$", c) for c in cells if c)


def find_col(headers, *keywords):
    for i, h in enumerate(headers):
        for kw in keywords:
            if kw in h:
                return i
    return None


def load_rows(path):
    with open(path, encoding="utf-8") as f:
        lines = [ln for ln in f.read().splitlines() if ln.strip()]
    rows = [split_row(ln) for ln in lines]
    rows = [r for r in rows if r and not is_separator(r)]
    # 表头 = 第一行；后面重复出现的表头行丢掉
    headers = rows[0]
    body = []
    for r in rows[1:]:
        if r == headers:
            continue
        if len(r) < 3:
            continue
        body.append(r)
    return headers, body


def extract(headers, body, source):
    idx = {
        "rank": find_col(headers, "排名"),
        "video": find_col(headers, "视频信息", "短视频", "视频"),
        "publish": find_col(headers, "发布时间"),
        "views": find_col(headers, "观看次数", "视频观看次数"),
        "gmv": find_col(headers, "用户支付金额"),
        "refund": find_col(headers, "退款金额"),
        "likes": find_col(headers, "点赞"),
        "comments": find_col(headers, "评论"),
        "shares": find_col(headers, "转发"),
        "product": find_col(headers, "带货商品", "关联商品"),
    }

    def cell(row, key):
        i = idx.get(key)
        if i is None or i >= len(row):
            return ""
        return row[i]

    records = []
    for row in body:
        raw_video = cell(row, "video")
        if not raw_video:
            continue
        views_lo, views_hi, views_range = parse_number(cell(row, "views"))
        gmv_lo, gmv_hi, gmv_range = parse_number(cell(row, "gmv"))
        refund_lo, _, _ = parse_number(cell(row, "refund"))
        likes_lo, _, _ = parse_number(cell(row, "likes"))

        # 自营视频页：第一列是 标题 + 账号 + 店铺内视频ID(+投放/诊断按钮文字)
        vid = None
        title = raw_video
        m = re.search(r"ID\s*(\d+)", raw_video)
        if m:
            vid = m.group(1)
            title = raw_video[: m.start()].strip()
        title = re.sub(r"\s*(投放|详情|诊断)\s*$", "", title).strip()

        records.append({
            "source": source,
            "raw_video_cell": raw_video,
            "title": title[:120],
            "compass_video_id": vid,
            "rank": cell(row, "rank") or None,
            "publish_time": cell(row, "publish") or None,
            "views": views_lo,
            "views_upper": views_hi,
            "views_is_range": views_range,
            "views_raw": cell(row, "views"),
            "gmv": gmv_lo,
            "gmv_upper": gmv_hi,
            "gmv_is_range": gmv_range,
            "gmv_raw": cell(row, "gmv"),
            "refund": refund_lo,
            "likes": likes_lo,
            "comments": parse_number(cell(row, "comments"))[0],
            "shares": parse_number(cell(row, "shares"))[0],
            "product": cell(row, "product") or None,
            "video_url": None,  # 罗盘不给抖音播放链接，需按标题反查或用户自贴
        })
    return records


def score_and_group(records, metric, ratio):
    """按 metric 排序分好差组；区间值用下限排序（保守，不放大）。缺失值排末尾。"""
    valid = [r for r in records if r.get(metric) is not None]
    missing = [r for r in records if r.get(metric) is None]
    valid.sort(key=lambda r: r[metric], reverse=True)

    n = len(valid)
    cut = max(1, int(round(n * ratio))) if n >= 3 else 0
    for i, r in enumerate(valid):
        r["group"] = "good" if i < cut else ("bad" if i >= n - cut else "mid")
        r["score_value"] = r[metric]
    for r in missing:
        r["group"] = "missing"
        r["score_value"] = None
    return valid + missing, cut


def main():
    ap = argparse.ArgumentParser(description="标准化罗盘表格并分好差组")
    ap.add_argument("--input", required=True, help="页面表格文本（markdown/tab/逗号分隔）")
    ap.add_argument("--source", choices=["self", "rank"], required=True,
                    help="self=本店自营视频表；rank=行业视频榜单")
    ap.add_argument("--metric", default=None,
                    help="打分字段，默认 self→gmv，rank→gmv")
    ap.add_argument("--ratio", type=float, default=0.3, help="好差各取比例，默认 0.3")
    ap.add_argument("--out", default="./compass_out", help="输出目录")
    args = ap.parse_args()

    if not os.path.exists(args.input):
        sys.exit(f"输入文件不存在：{args.input}")

    headers, body = load_rows(args.input)
    if not body:
        sys.exit("没解析到数据行：请确认复制的是含表头的表格文本")
    records = extract(headers, body, args.source)
    if not records:
        sys.exit("没解析到视频行：检查表格列是否包含「短视频」或「视频信息」列")

    metric = args.metric or "gmv"
    grouped, cut = score_and_group(records, metric, args.ratio)

    os.makedirs(args.out, exist_ok=True)
    out_json = os.path.join(args.out, "videos_scored.json")
    payload = {
        "source": args.source,
        "metric": metric,
        "ratio": args.ratio,
        "total": len(grouped),
        "good_count": sum(1 for r in grouped if r["group"] == "good"),
        "bad_count": sum(1 for r in grouped if r["group"] == "bad"),
        "missing_count": sum(1 for r in grouped if r["group"] == "missing"),
        "notes": [
            "罗盘的观看次数/用户支付金额可能是区间值（如 250万-500万），排序只用下限，禁止求和或求平均。",
            "自营视频页只有店铺内视频 ID，没有抖音播放链接；做画面拆解需按标题反查或用户自贴链接。",
        ],
        "videos": grouped,
    }
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"解析 {len(grouped)} 条（好 {payload['good_count']} / 差 {payload['bad_count']} / 缺失 {payload['missing_count']}）")
    print(f"打分字段：{metric}，分组比例：{args.ratio}")
    print(f"输出：{out_json}")
    rng = sum(1 for r in grouped if r.get(f"{metric}_is_range"))
    if rng:
        print(f"注意：{rng} 条为区间值，已按区间下限排序，报告中必须标注区间口径")


if __name__ == "__main__":
    main()
