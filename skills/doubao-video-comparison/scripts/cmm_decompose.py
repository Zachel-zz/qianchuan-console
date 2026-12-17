#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用蝉妈妈视频工具批量拆解好/差视频：口播文案 + 分镜 + 画面理解。

替代「下载视频→抽帧→人工打标」的重流程。带磁盘缓存，重跑不重复计费。

用法：
  python3 cmm_decompose.py --input ./out/videos_scored.json --out ./out --max-per-group 8
  python3 cmm_decompose.py --input ./out/videos_scored.json --tools copy,storyboard --groups good --out ./out
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

DEFAULT_BASE = os.getenv("CMM_API_BASE_URL", "https://ai-api.chanmama.com")
EXECUTE_PATH = "/v1/cmm/api/execute"
POLL_API = "video_understanding_task_info"
ACTIVE = {"pending", "running", "retrying"}


def call_api(api, query, key, base_url=DEFAULT_BASE, timeout=180):
    url = base_url.rstrip("/") + EXECUTE_PATH
    body = json.dumps({"api": api, "query": query}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8",
                 "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def unwrap(resp):
    data = resp.get("data") if isinstance(resp, dict) else None
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        return data["data"]
    return data


def safe_name(s):
    s = re.sub(r"[^\w\-]", "_", str(s))
    return s[:60]


def understand(urls, key, base, timeout_s=600):
    resp = call_api("video_understanding", {"video_urls": urls}, key, base)
    if resp.get("code") != 0:
        raise RuntimeError("video_understanding: %s %s" % (resp.get("code"), resp.get("msg")))
    inner = unwrap(resp) or {}
    task_id = inner.get("task_id")
    if not task_id:
        return inner.get("result") or inner
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        r2 = call_api(POLL_API, {"task_id": task_id}, key, base)
        if r2.get("code") != 0:
            raise RuntimeError("poll: %s %s" % (r2.get("code"), r2.get("msg")))
        t = unwrap(r2) or {}
        if t.get("status") not in ACTIVE:
            return t.get("result") or t
        time.sleep(3)
    raise TimeoutError("understanding task timeout: " + str(task_id))


def decompose_one(row, tools, key, base, cache_dir):
    vid = row.get("video_id") or row.get("lens_rank")
    cache = os.path.join(cache_dir, safe_name(vid) + ".json")

    # 缓存是按视频存的全量结果：只补跑缺失的工具，已有结果直接复用
    cached_data = {}
    if os.path.exists(cache):
        try:
            with open(cache, encoding="utf-8") as f:
                cached_data = json.load(f)
        except Exception:
            cached_data = {}

    done = set()
    if cached_data.get("copywriting"):
        done.add("copy")
    if cached_data.get("shots"):
        done.add("storyboard")
    if cached_data.get("understanding"):
        done.add("understand")
    todo = tools - done

    url = cached_data.get("video_url") or row.get("video_url")
    out = {"video_id": vid, "title": row.get("title") or cached_data.get("title"),
           "group": row.get("group") or cached_data.get("group"),
           "lens_rank": row.get("lens_rank") or cached_data.get("lens_rank"),
           "video_url": url, "author": row.get("author") or cached_data.get("author"),
           "duration_meta_s": row.get("duration_s"), "errors": []}
    for k in ("copywriting", "shots", "shot_count", "duration_s", "understanding"):
        if k in cached_data:
            out[k] = cached_data[k]

    if not url:
        out["errors"].append("无视频播放地址，无法拆解（千川素材常见）")
        return out, True
    if not todo:
        return out, True

    tools = todo

    if "copy" in tools:
        try:
            r = call_api("extract_video_copywriting", {"video_url": url}, key, base)
            if r.get("code") == 0:
                cw = unwrap(r)
                if isinstance(cw, dict) and "data" in cw:
                    cw = cw.get("data")
                out["copywriting"] = cw
            else:
                out["errors"].append("copywriting: %s %s" % (r.get("code"), r.get("msg")))
        except Exception as e:
            out["errors"].append("copywriting: %s" % e)

    if "storyboard" in tools:
        try:
            r = call_api("video_storyboard", {"video_url": url}, key, base)
            if r.get("code") == 0:
                inner = unwrap(r) or {}
                shots = inner.get("result") or []
                out["duration_s"] = inner.get("duration")
                out["shot_count"] = len(shots)
                out["shots"] = [{"st": s.get("st"), "ed": s.get("ed"),
                                 "voice": s.get("voice"),
                                 "clip": s.get("clip_video_url")} for s in shots]
            else:
                out["errors"].append("storyboard: %s %s" % (r.get("code"), r.get("msg")))
        except Exception as e:
            out["errors"].append("storyboard: %s" % e)

    if "understand" in tools:
        try:
            out["understanding"] = understand([url], key, base)
        except Exception as e:
            out["errors"].append("understanding: %s" % e)

    with open(cache, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return out, False


def to_markdown(items):
    lines = []
    for g, label in (("好组", "好组"), ("差组", "差组"), ("中间组", "中间组")):
        grp = [x for x in items if x.get("group") == g]
        if not grp:
            continue
        lines.append("\n## %s（%d 条）\n" % (label, len(grp)))
        for x in grp:
            lines.append("### 第%s名｜%s" % (x.get("lens_rank"), (x.get("title") or "")[:60]))
            lines.append("- 达人：%s｜时长：%s 秒｜镜头数：%s"
                         % (x.get("author"), x.get("duration_s") or x.get("duration_meta_s"),
                            x.get("shot_count")))
            if x.get("copywriting"):
                lines.append("\n**口播文案**\n\n> " + str(x["copywriting"]).replace("\n", "\n> "))
            if x.get("shots"):
                lines.append("\n**分镜表**\n")
                lines.append("| # | 开始 | 结束 | 时长 | 语音 |")
                lines.append("|---|---|---|---|---|")
                for i, s in enumerate(x["shots"], 1):
                    try:
                        dur = round(float(s["ed"]) - float(s["st"]), 2)
                    except Exception:
                        dur = "-"
                    lines.append("| %d | %s | %s | %s | %s |"
                                 % (i, s.get("st"), s.get("ed"), dur,
                                    (s.get("voice") or "").replace("|", "/")[:80]))
            if x.get("understanding"):
                u = x["understanding"]
                text = u if isinstance(u, str) else json.dumps(u, ensure_ascii=False)
                lines.append("\n**画面理解**\n\n" + text[:1200])
            if x.get("errors"):
                lines.append("\n⚠️ " + "；".join(x["errors"]))
            lines.append("")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description="蝉妈妈视频拆解（文案/分镜/画面理解）")
    p.add_argument("--input", required=True, help="cmm_collect.py 产出的 videos_scored.json")
    p.add_argument("--out", default="./cmm_out")
    p.add_argument("--groups", default="good,bad", help="good,bad,middle")
    p.add_argument("--max-per-group", type=int, default=8)
    p.add_argument("--tools", default="copy,storyboard,understand", help="copy,storyboard,understand")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--api-base", default=DEFAULT_BASE)
    args = p.parse_args()

    key = os.getenv("CMM_API_KEY")
    if not key:
        sys.exit("CMM_API_KEY 未配置。先 export CMM_API_KEY=...（获取：https://ai.chanmama.com/setting）")

    with open(args.input, encoding="utf-8") as f:
        payload = json.load(f)
    rows = payload.get("rows", payload if isinstance(payload, list) else [])

    gmap = {"good": "好组", "bad": "差组", "middle": "中间组"}
    wanted = [gmap[g.strip()] for g in args.groups.split(",") if g.strip() in gmap]

    picked = []
    for g in wanted:
        grp = [r for r in rows if r.get("group") == g]
        picked.extend(grp[:args.max_per_group])

    tools = set(t.strip() for t in args.tools.split(",") if t.strip())
    cache_dir = os.path.join(args.out, "decompose_cache")
    os.makedirs(cache_dir, exist_ok=True)

    print("待拆解 %d 条（好组取前%d、差组取前%d），工具：%s"
          % (len(picked), args.max_per_group, args.max_per_group, ",".join(sorted(tools))))

    results, cached = [], 0
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = {ex.submit(decompose_one, r, tools, key, args.api_base, cache_dir): r for r in picked}
        for i, fut in enumerate(as_completed(futs), 1):
            r = futs[fut]
            try:
                out, hit = fut.result()
            except Exception as e:
                out = {"video_id": r.get("video_id"), "title": r.get("title"),
                       "group": r.get("group"), "errors": [str(e)]}
                hit = False
            cached += 1 if hit else 0
            results.append(out)
            print("  [%d/%d] %s %s%s" % (i, len(picked), out.get("group"),
                                        (out.get("title") or "")[:30],
                                        "（缓存）" if hit else ""))

    results.sort(key=lambda x: (x.get("group") != "好组", x.get("lens_rank") or 0))

    json_path = os.path.join(args.out, "decomposed.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    md_path = os.path.join(args.out, "decomposed.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("# 蝉妈妈视频拆解结果\n")
        f.write(to_markdown(results))

    ok = sum(1 for x in results if x.get("copywriting") or x.get("shots") or x.get("understanding"))
    failed = [x for x in results if not (x.get("copywriting") or x.get("shots") or x.get("understanding"))]
    print("\n拆解成功 %d 条，失败/跳过 %d 条（缓存命中 %d）" % (ok, len(failed), cached))
    if failed:
        print("失败原因：")
        for x in failed[:5]:
            print("  - %s: %s" % ((x.get("title") or "")[:24], "；".join(x.get("errors") or [])[:100]))
    print("\n输出：%s\n      %s" % (json_path, md_path))


if __name__ == "__main__":
    main()
