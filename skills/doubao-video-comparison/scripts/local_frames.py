#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地/在线视频逐秒抽帧 + 镜头切换检测，产出可直接读图的触点图。

模式一（自备素材复盘）的拆解入口，不依赖蝉妈妈。

用法：
  python3 local_frames.py --video ./a.mp4 --interval 1 --out ./frames/a
  python3 local_frames.py --video ./my_videos --interval 0.5 --out ./frames --cols 4 --thumb-width 260

产出：
  <out>/frames/frame_0001.jpg ...   逐秒帧（文件名序号对应时间）
  <out>/contact_1.jpg ...          触点图（多帧拼一张，带时间码，方便一次性读图）
  <out>/frames_manifest.json       时长、帧清单、镜头切换时间点、镜头数、平均镜头时长
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

FRAME_EXTS = (".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm")


def sh(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def probe_duration(path):
    r = sh(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path])
    if r.returncode != 0:
        return None
    try:
        return float(json.loads(r.stdout)["format"]["duration"])
    except Exception:
        return None


def detect_scenes(path, threshold=0.30):
    """用 ffmpeg 场景检测拿镜头切换时间点，用于镜头数/平均镜头时长标签。"""
    tmp = path + ".scenes.txt"
    r = sh(["ffmpeg", "-y", "-i", path,
            "-vf", "select='gt(scene,%s)',metadata=print:file=%s" % (threshold, tmp),
            "-f", "null", "-"])
    ts = []
    if os.path.exists(tmp):
        with open(tmp, encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = re.search(r"pts_time:([0-9.]+)", line)
                if m:
                    ts.append(round(float(m.group(1)), 2))
        os.remove(tmp)
    return sorted(set(ts))


def extract_frames(path, outdir, interval):
    if os.path.isdir(outdir):
        for f in os.listdir(outdir):
            if f.endswith(".jpg"):
                os.remove(os.path.join(outdir, f))
    os.makedirs(outdir, exist_ok=True)
    pattern = os.path.join(outdir, "frame_%04d.jpg")
    r = sh(["ffmpeg", "-y", "-i", path, "-vf", "fps=1/%s" % interval,
            "-q:v", "3", pattern])
    if r.returncode != 0:
        raise RuntimeError("抽帧失败：%s" % r.stderr.strip()[:300])
    frames = sorted(f for f in os.listdir(outdir) if f.endswith(".jpg"))
    return [{"idx": i + 1, "t": round(i * interval, 2),
             "path": os.path.join(outdir, f)} for i, f in enumerate(frames)]


def build_contacts(frames, outdir, cols, rows, thumb_w):
    from PIL import Image, ImageDraw
    pages = []
    per_page = cols * rows
    for pi in range(0, len(frames), per_page):
        chunk = frames[pi:pi + per_page]
        imgs = []
        for fr in chunk:
            try:
                im = Image.open(fr["path"]).convert("RGB")
            except Exception:
                continue
            ratio = thumb_w / im.width
            im = im.resize((thumb_w, max(1, int(im.height * ratio))))
            imgs.append((im, fr["t"]))
        if not imgs:
            continue
        cell_h = max(i.height for i, _ in imgs) + 22
        sheet = Image.new("RGB", (cols * thumb_w, rows * cell_h), (255, 255, 255))
        draw = ImageDraw.Draw(sheet)
        for k, (im, t) in enumerate(imgs):
            x = (k % cols) * thumb_w
            y = (k // cols) * cell_h
            sheet.paste(im, (x, y))
            draw.rectangle([x, y + im.height, x + thumb_w, y + cell_h], fill=(240, 240, 240))
            draw.text((x + 6, y + im.height + 4), "%.1fs" % t, fill=(0, 0, 0))
        page = pi // per_page + 1
        p = os.path.join(outdir, "contact_%d.jpg" % page)
        sheet.save(p, quality=88)
        pages.append(p)
    return pages


def process_one(video, out_root, interval, cols, rows, thumb_w, scene_thr):
    name = os.path.splitext(os.path.basename(video))[0]
    out_dir = os.path.join(out_root, name)
    frames_dir = os.path.join(out_dir, "frames")
    os.makedirs(out_dir, exist_ok=True)

    dur = probe_duration(video)
    frames = extract_frames(video, frames_dir, interval)
    scenes = detect_scenes(video, scene_thr)
    pages = build_contacts(frames, out_dir, cols, rows, thumb_w)

    shot_count = len(scenes) + 1
    avg_shot = round((dur or 0) / shot_count, 2) if shot_count else None
    manifest = {
        "video": os.path.abspath(video),
        "duration_s": round(dur, 2) if dur else None,
        "interval_s": interval,
        "frame_count": len(frames),
        "frames": frames,
        "scene_changes": scenes,
        "shot_count": shot_count,
        "avg_shot_len_s": avg_shot,
        "contact_sheets": pages,
    }
    with open(os.path.join(out_dir, "frames_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return manifest


def main():
    p = argparse.ArgumentParser(description="逐秒抽帧 + 镜头检测")
    p.add_argument("--video", required=True, help="视频文件或目录")
    p.add_argument("--interval", type=float, default=1.0, help="抽帧间隔秒，默认1（0.5=逐半秒）")
    p.add_argument("--out", default="./frames")
    p.add_argument("--cols", type=int, default=3)
    p.add_argument("--rows", type=int, default=4)
    p.add_argument("--thumb-width", type=int, default=320)
    p.add_argument("--scene-threshold", type=float, default=0.30, help="镜头切换灵敏度，越高越严格")
    args = p.parse_args()

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        sys.exit("需要 ffmpeg / ffprobe：brew install ffmpeg")

    targets = []
    if os.path.isdir(args.video):
        for f in sorted(os.listdir(args.video)):
            if f.lower().endswith(FRAME_EXTS):
                targets.append(os.path.join(args.video, f))
    elif os.path.isfile(args.video):
        targets.append(args.video)
    if not targets:
        sys.exit("没有找到视频文件：" + args.video)

    for v in targets:
        m = process_one(v, args.out, args.interval, args.cols, args.rows,
                        args.thumb_width, args.scene_threshold)
        print("■ %s" % os.path.basename(v))
        print("  时长 %ss｜抽帧 %d 张（每 %ss）｜镜头 %d 个｜平均镜头 %ss"
              % (m["duration_s"], m["frame_count"], m["interval_s"],
                 m["shot_count"], m["avg_shot_len_s"]))
        print("  镜头切换点：%s" % (m["scene_changes"] if m["scene_changes"] else "（未检测到，可能是长镜头）"))
        print("  触点图 %d 张：%s" % (len(m["contact_sheets"]),
                                    "、".join(os.path.basename(x) for x in m["contact_sheets"])))
        print("  manifest：%s" % os.path.join(args.out, os.path.splitext(os.path.basename(v))[0],
                                              "frames_manifest.json"))


if __name__ == "__main__":
    main()
