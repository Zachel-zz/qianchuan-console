#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按品类/产品从蝉妈妈采集视频 → 统一字段 → 打分分组（好组/差组）。

用法：
  python3 cmm_collect.py --keyword 唇膏 --days 7 --lens gmv --out ./out
  python3 cmm_collect.py --category 护肤品 --days 30 --lens run --source qianchuan --out ./out
  python3 cmm_collect.py --keyword 唇膏 --start 2026-10-28 --end 2026-11-04 --lens composite --pages 2 --out ./out

重要口径约束（平台规范）：
  销售额/销量是区间值（如 "25w~50w"），禁止加减乘除、求和、取平均。
  排序与分组一律使用数值型的「销售额指数 / 销量指数 / 跑量分 / 互动率」。
"""
import argparse
import csv
import json
import os
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta

DEFAULT_BASE = os.getenv("CMM_API_BASE_URL", "https://ai-api.chanmama.com")
EXECUTE_PATH = "/v1/cmm/api/execute"

GROUP_GOOD = "好组"
GROUP_BAD = "差组"
GROUP_SKIP = "中间组"


def call_api(api, query, key, base_url=DEFAULT_BASE, timeout=120):
    url = base_url.rstrip("/") + EXECUTE_PATH
    body = json.dumps({"api": api, "query": query}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8",
                 "Authorization": "Bearer " + key},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def unwrap(resp):
    """兼容 data.data 嵌套结构。"""
    if not isinstance(resp, dict):
        return None
    if resp.get("code") != 0:
        raise RuntimeError("api error: code=%s msg=%s" % (resp.get("code"), resp.get("msg")))
    data = resp.get("data")
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        return data["data"]
    return data


def to_num(v, default=0.0):
    """把 '1.2万' / '75494.58' / '-1' 之类转成 float，失败返回 default。"""
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    if not s:
        return default
    mult = 1.0
    if s.endswith("万") or s.endswith("w") or s.endswith("W"):
        mult, s = 10000.0, s[:-1]
    elif s.endswith("亿"):
        mult, s = 100000000.0, s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return default


def date_window(args):
    if args.start and args.end:
        return args.start, args.end
    end = date.today() - timedelta(days=1)
    start = end - timedelta(days=max(args.days, 1) - 1)
    return start.isoformat(), end.isoformat()


# ---------------- 采集：带货视频库 ----------------

def collect_commerce(args, key, start, end):
    rows = []
    for page in range(1, args.pages + 1):
        q = {"create_start_time": start, "create_end_time": end,
             "sort": "product_amount", "page": page}
        if args.keyword:
            q["keyword"] = args.keyword
        if args.category:
            q["category_id"] = args.category
        resp = call_api("video_commerce_video_library_custom_search_top_selling_video", q, key, args.api_base)
        inner = unwrap(resp) or {}
        items = inner.get("list") or []
        for it in items:
            vi = it.get("视频信息") or {}
            pi = it.get("带货商品信息") or {}
            ai = it.get("达人信息") or {}
            rows.append({
                "source": "带货视频库",
                "video_id": vi.get("视频ID"),
                "title": vi.get("视频标题"),
                "video_url": vi.get("抖音播放地址"),
                "duration_s": to_num(vi.get("视频时长")),
                "likes": to_num(vi.get("点赞数")),
                "comments": to_num(vi.get("评论数")),
                "favorites": to_num(vi.get("收藏数")),
                "shares": to_num(vi.get("转发数")),
                "exposure": to_num(vi.get("预估曝光")),
                "gmv_range": vi.get("视频销售额") or "",
                "gmv_index": to_num(vi.get("视频销售额指数")),
                "volume_range": vi.get("视频销量") or "",
                "volume_index": to_num(vi.get("视频销量指数")),
                "run_score": None,
                "video_category": vi.get("视频分类"),
                "publish_time": vi.get("视频发布时间"),
                "is_ai": vi.get("ai视频"),
                "product_title": pi.get("商品标题"),
                "product_id": pi.get("商品ID"),
                "author": ai.get("达人名称"),
                "author_id": ai.get("达人ID"),
                "fans": to_num(ai.get("粉丝数")),
                "material_type": "带货视频",
                "blue_words": "|".join(vi.get("看后搜小蓝词") or [])[:300],
            })
        if len(items) < 50:
            break
    return rows


# ---------------- 采集：千川素材库 ----------------

def collect_qianchuan(args, key, start, end):
    rows = []
    for page in range(1, args.pages + 1):
        q = {"start_date": start, "end_date": end, "sort_field": "run_score", "page": page}
        if args.keyword:
            q["keyword"] = args.keyword
        if args.category:
            q["category_id"] = args.category
        resp = call_api("video_library_custom_search", q, key, args.api_base)
        inner = unwrap(resp) or {}
        items = inner.get("素材列表") or []
        for it in items:
            likes = to_num(it.get("点赞数"))
            comments = to_num(it.get("评价数"))
            favorites = to_num(it.get("收藏数"))
            plays = to_num(it.get("总播放量"))
            rows.append({
                "source": "千川素材库",
                "video_id": it.get("素材ID"),
                "title": it.get("素材标题"),
                "video_url": "",
                "duration_s": None,
                "likes": likes,
                "comments": comments,
                "favorites": favorites,
                "shares": 0.0,
                "exposure": plays,
                "gmv_range": "",
                "gmv_index": 0.0,
                "volume_range": "",
                "volume_index": 0.0,
                "run_score": to_num(it.get("蝉妈妈跑量分")),
                "video_category": "",
                "publish_time": "",
                "is_ai": None,
                "product_title": it.get("商品标题"),
                "product_id": it.get("商品id"),
                "author": it.get("达人名称"),
                "author_id": it.get("达人id"),
                "fans": to_num(it.get("达人粉丝数")),
                "material_type": it.get("素材类型"),
                "blue_words": "",
            })
        if len(items) < 50:
            break
    return rows


# ---------------- 打分与分组 ----------------

def enrich(rows):
    for r in rows:
        exp = r.get("exposure") or 0.0
        engaged = (r.get("likes") or 0.0) + (r.get("comments") or 0.0) \
            + (r.get("favorites") or 0.0) + (r.get("shares") or 0.0)
        r["engage_total"] = engaged
        r["interact_rate"] = (engaged / exp) if exp > 0 else None
        dur = r.get("duration_s") or 0.0
        r["engage_per_1k_play"] = round(engaged / (exp / 1000.0), 2) if exp > 0 else None
    return rows


def zscore(vals):
    valid = [v for v in vals if v is not None]
    if len(valid) < 2:
        return [0.0 for _ in vals]
    mean = sum(valid) / len(valid)
    var = sum((v - mean) ** 2 for v in valid) / len(valid)
    sd = var ** 0.5
    if sd == 0:
        return [0.0 for _ in vals]
    return [0.0 if v is None else (v - mean) / sd for v in vals]


def score_and_group(rows, lens, ratio, min_exposure=0):
    for r in rows:
        r["_gmv"] = r.get("gmv_index") or 0.0
        r["_run"] = r.get("run_score") if r.get("run_score") is not None else None
        r["_interact"] = r.get("interact_rate")
        r["_volume"] = r.get("volume_index") or 0.0

    # 曝光过小的样本，互动率会被放大成噪音（例如曝光 720、点赞 3 → 0.4%），
    # 在 engage / composite 口径下不参与好差分档，避免把偶发小样本当标杆
    excluded = 0
    if min_exposure > 0 and lens in ("engage", "composite"):
        for r in rows:
            if (r.get("exposure") or 0.0) < min_exposure:
                r["_excluded"] = True
                excluded += 1

    if lens == "gmv":
        keys = ["_gmv"]
        label = "销售额指数"
    elif lens == "run":
        # 有跑量分就用跑量分，没有则退回销售额指数
        has_run = sum(1 for r in rows if r["_run"] is not None) >= max(5, len(rows) // 2)
        keys = ["_run"] if has_run else ["_gmv"]
        label = "蝉妈妈跑量分" if has_run else "销售额指数（无跑量分，已退化）"
    elif lens == "engage":
        keys = ["_interact"]
        label = "互动率（赞评藏转/预估曝光）"
    else:  # composite
        gz = zscore([r["_gmv"] for r in rows])
        ez = zscore([r["_interact"] for r in rows])
        for r, g, e in zip(rows, gz, ez):
            r["_composite"] = g + e
        keys = ["_composite"]
        label = "综合分 = z(销售额指数) + z(互动率)"

    def sort_key(r):
        vals = []
        for k in keys:
            v = r.get(k)
            # 排序按降序（取负值后升序），缺失值必须排到末尾 → 用正的大数
            vals.append(1e18 if v is None else -v)
        return tuple(vals)

    rows.sort(key=sort_key)
    ranked = [r for r in rows if not r.get("_excluded")]
    n = len(ranked)
    n_good = max(1, int(round(n * ratio)))
    n_bad = max(1, int(round(n * ratio)))
    for i, r in enumerate(ranked):
        r["lens_rank"] = i + 1
        if i < n_good:
            r["group"] = GROUP_GOOD
        elif i >= n - n_bad:
            r["group"] = GROUP_BAD
        else:
            r["group"] = GROUP_SKIP
    for r in rows:
        if r.get("_excluded"):
            r["group"] = GROUP_SKIP
            r["lens_rank"] = None
    return rows, label, excluded


def write_outputs(rows, meta, outdir):
    os.makedirs(outdir, exist_ok=True)
    fields = [
        "group", "lens_rank", "source", "video_id", "title", "video_url", "author", "fans",
        "duration_s", "likes", "comments", "favorites", "shares", "exposure",
        "interact_rate", "engage_per_1k_play", "gmv_range", "gmv_index",
        "volume_range", "volume_index", "run_score", "video_category",
        "publish_time", "material_type", "product_title", "blue_words",
    ]
    csv_path = os.path.join(outdir, "videos_scored.csv")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)

    json_path = os.path.join(outdir, "videos_scored.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "rows": rows}, f, ensure_ascii=False, indent=2)

    meta_path = os.path.join(outdir, "collect_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    return csv_path, json_path, meta_path


def main():
    p = argparse.ArgumentParser(description="蝉妈妈视频采集与好差分组")
    p.add_argument("--keyword", help="产品/视频关键词，如 唇膏")
    p.add_argument("--category", help="带货商品分类名或ID，如 护肤品")
    p.add_argument("--source", choices=["commerce", "qianchuan"], default="commerce")
    p.add_argument("--days", type=int, default=7, help="近N天（不含今天），默认7")
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--lens", choices=["gmv", "run", "engage", "composite"], default="gmv",
                   help="好差判据：gmv成交/run投放跑量/engage内容互动/composite综合")
    p.add_argument("--pages", type=int, default=2, help="抓取页数，每页50条")
    p.add_argument("--ratio", type=float, default=0.3, help="好组/差组各取比例，默认30%%")
    p.add_argument("--min-exposure", type=int, default=2000,
                   help="engage/composite 口径下的最小曝光门槛，低于此值不参与分档（默认2000，填0关闭）")
    p.add_argument("--out", default="./cmm_out")
    p.add_argument("--api-base", default=DEFAULT_BASE)
    args = p.parse_args()

    if not args.keyword and not args.category:
        sys.exit("必须提供 --keyword 或 --category 之一")

    key = os.getenv("CMM_API_KEY")
    if not key:
        sys.exit("CMM_API_KEY 未配置。请先 export CMM_API_KEY=...（获取：https://ai.chanmama.com/setting）")

    start, end = date_window(args)
    if args.source == "commerce":
        rows = collect_commerce(args, key, start, end)
    else:
        rows = collect_qianchuan(args, key, start, end)

    # 去重（同一视频可能在多页重复）
    seen, uniq = set(), []
    for r in rows:
        vid = r.get("video_id")
        if vid and vid in seen:
            continue
        seen.add(vid)
        uniq.append(r)

    enrich(uniq)
    uniq, label, excluded = score_and_group(uniq, args.lens, args.ratio, args.min_exposure)

    good = [r for r in uniq if r["group"] == GROUP_GOOD]
    bad = [r for r in uniq if r["group"] == GROUP_BAD]

    meta = {
        "query": {"keyword": args.keyword, "category": args.category, "source": args.source,
                  "start": start, "end": end, "lens": args.lens, "pages": args.pages},
        "lens_label": label,
        "collected": len(uniq),
        "good_count": len(good),
        "bad_count": len(bad),
        "decomposable": sum(1 for r in uniq if r.get("video_url")),
        "low_exposure_excluded": excluded,
        "min_exposure": args.min_exposure,
        "collected_at": datetime.now().isoformat(timespec="seconds"),
        "notes": [
            "销售额/销量为区间值，仅作定性描述，未做任何加总或均值运算",
            "好差分组依据为：" + label,
        ] + ([
            "因曝光低于 %d 未参与分档的样本：%d 条" % (args.min_exposure, excluded)
        ] if excluded else []),
    }
    csv_path, json_path, meta_path = write_outputs(uniq, meta, args.out)

    print("采集完成：%d 条（%s ~ %s，来源 %s）" % (len(uniq), start, end, args.source))
    print("分组依据：%s" % label)
    print("好组 %d 条 / 差组 %d 条 / 中间组 %d 条"
          % (len(good), len(bad), len(uniq) - len(good) - len(bad)))
    if len(good) < 5 or len(bad) < 5:
        print("⚠️  样本不足：好组或差组少于5条，结论不稳。建议加大 --pages 或放宽时间窗。")
    if excluded:
        print("ℹ️  %d 条因曝光低于 %d 未参与分档（避免小样本互动率被放大成假标杆）。"
              % (excluded, args.min_exposure))
    if meta["decomposable"] < len(uniq):
        print("⚠️  %d 条无视频播放地址（千川素材常见），无法做文案/分镜拆解，需走封面或人工回顾。"
              % (len(uniq) - meta["decomposable"]))
    print("\n好组样例：")
    for r in good[:5]:
        print("  #%d %s | 销售额指数 %s | 互动率 %s | 曝光 %s"
              % (r["lens_rank"], (r.get("title") or "")[:34],
                 r.get("gmv_index"), r.get("interact_rate"), r.get("exposure")))
    print("\n差组样例：")
    for r in bad[-5:]:
        print("  #%d %s | 销售额指数 %s | 互动率 %s | 曝光 %s"
              % (r["lens_rank"], (r.get("title") or "")[:34],
                 r.get("gmv_index"), r.get("interact_rate"), r.get("exposure")))
    print("\n输出：%s\n      %s\n      %s" % (csv_path, json_path, meta_path))


if __name__ == "__main__":
    main()
