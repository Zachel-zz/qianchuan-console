"""素材原片拉片：整段原片或抽帧 → 多模态 LLM（OpenAI 兼容协议）→ 结构化结论。

定位：诊断面板的「内容维度」与「人群分析」数据源；结论按诊断周缓存
（DiagnosisVideoInsight），同一素材同一周只拉一次片。

两档（2026-12-15 起 provider 换成火山方舟 Doubao-Seed-2.1-lite）：
- 第二档「视频模式」（默认，MATERIAL_LLM_VIDEO_ENABLED=true）：原片经 Files API 上传
  拿 file_id → chat/completions 里以 video_url + fps 传入，由服务端抽帧并**直接听内嵌
  音频**；这一档自带「模型自己听」的逐句时间戳，所以不再跑本地 ASR；
- 第一档「帧模式」（降级）：ffmpeg 抽帧 + 本地 ASR 转写一起发，沿用旧链路。
降级链：原片缺失 / 上传失败 / 超 80K token 上限 / 接口报错 → 帧模式；
帧模式再失败 → status=failed + 原因落库，不允许静默返回空结论。

管线：
1. material_video_service.ensure_cached 把原片落到本地（需原片通道可用：
   用户代理 / 千川 file/video/ad/get 权限）；
2. 视频模式：ffprobe 取时长估 token（超限直接降级）→ Files API 上传 → video_url 调用；
3. 帧模式：ffmpeg 按 material_llm_frame_interval_sec 抽帧、缩放到短边 544，最多
   max_frames 帧；本地语音转写（ASR）用独立环境 `.asr-venv` 跑 data/asr_transcribe.py，
   产出带时间戳的分段文本，结果按 <stem>.asr.json 缓存复用（MATERIAL_ASR_ENABLED 可一键关）。
   ASR 是 CPU 密集，进程内加锁串行；失败/超时/无人声都不中断拉片，按「无转写」继续；
4. 帧图 base64 或 video_url + 提示词发给 chat/completions，强制 JSON 输出并手动解析；
5. 解析结果落库（含 _pipeline：档位/是否降级/降级原因/usage/耗时）；失败写 status=failed。

模型选型（2026-12 建议，详见 docs/素材复盘诊断线接入方案.md）：
- 默认：火山方舟 Doubao-Seed-2.1-lite（视频模式能吃音频，单条成本低于本地 ASR + 视觉模型）；
- 回退：去掉 ARK_API_KEY 即回到智谱 GLM（帧模式，行为与改造前一致）。
"""
from __future__ import annotations

import base64
import json
import logging
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR, settings
from app.models.catalog import DiagnosisVideoInsight
from app.services import material_video_service

logger = logging.getLogger(__name__)

# 帧缩放：短边压到 544px 足够看清服装款式/口播字幕，单帧 ~200KB base64
FRAME_SCALE = 544

# ---- 视频模式（第二档）常量 ----
# 单帧 token 估算：用于上传前对「80K 输入上限」做粗筛；真实是否超限以接口报错为准
VIDEO_TOKENS_PER_FRAME = 800
# 提示词 + schema 说明的固定开销（估算用）
VIDEO_PROMPT_TOKEN_OVERHEAD = 2000
# 单次上传原片大小上限：再大就别走视频模式（帧模式照样能拉）
VIDEO_MAX_UPLOAD_BYTES = 100 * 1024 * 1024

# ---- 本地 ASR：独立环境（不要往 backend/.venv 装 faster-whisper）----
DEFAULT_ASR_PYTHON = BACKEND_DIR.parent / ".asr-venv" / "Scripts" / "python.exe"
DEFAULT_ASR_SCRIPT = BACKEND_DIR / "data" / "asr_transcribe.py"
DEFAULT_ASR_OUT_DIR = BACKEND_DIR / "data" / "asr_out"
# ASR 是 CPU 密集：同进程内串行，批量拉片不会多条同时转写把 CPU 抢满（RTF 崩）
_ASR_LOCK = threading.Lock()

# 输出 JSON 的 schema 说明（写进提示词，模型按此返回）
# v2（2026-12-14）：内容形态按「来源 × 声音」细分（直播切片拆纯展示/纯口播/展示+口播），
# 并接入方法论字段：主导动能（千川素材增长飞轮）、进房理由/购买断点（引流/挂车自查表）、
# 题材/人性向量（全链路课程）。v1 字段 contentType 保留，兼容旧数据与聚合。
_INSIGHT_SCHEMA = {
    "form": "内容形态单选：直播切片-纯展示|直播切片-纯口播|直播切片-展示+口播|实拍-展示+语音|实拍-口播讲解|实拍-纯展示|混剪卡点|图文轮播",
    "source": "直播切片|实拍|混剪|图文",
    "voice": "口播|无人声",
    "liveEvidence": "判定为直播切片的画面依据（直播间贴片/弹幕/福袋/购物车/控台/货架背景）；非直播切片写空串",
    "contentType": "旧口径单选：真人出镜|口播讲解|剧情演绎|混剪卡点|图文轮播",
    "dynamics": {
        "primary": "主导动能单选：商品价值|交易行动|场景问题|内容表达|信任证明",
        "secondary": ["辅助动能"],
        "subTags": ["二级标签，如：价格福利/趋势话术/面料参数/一衣多穿/场景氛围/清仓/上新/福利钩子"],
    },
    "entryReason": "推直播素材的进房理由：场景唤起|商品解释|顾虑解除|决策辅助|交易收割|关系节点；挂车直接成交素材写「不适用」",
    "breakPoint": "购买判断首个断点：无|停下|看懂|有关|值得|可信|划算|下单|不后悔",
    "vectors": {
        "topic": "题材向量：让系统打赛道标签的画面元素",
        "human": "人性向量：决定推给谁的人物/穿着/场景档次/口吻/第一句话",
    },
    "sellingPoints": ["卖点1", "卖点2"],
    "audience": {
        "label": "主人群画像短语，如：25-35岁微胖通勤女性",
        "ageRange": "18-24|25-34|35-44|45+",
        "genderSkew": "female|male|neutral",
        "consumptionLevel": "性价比|中端|中高端",
        "confidence": "high|medium|low",
    },
    "hook": {"seconds": 3, "type": "场景|痛点|价格福利|趋势|反差|人物|悬念|货量", "desc": "前3秒钩子描述"},
    "audio": {
        "bgm": "有|无|听不清：是否听到人声之下的垫底音乐（只有真的听到才写「有/无」）",
        "bgmEvidence": "据以判断 BGM 的声音线索（乐器/节拍/能量起伏/静音段）；判断不了写空串",
        "voiceTone": "口播情绪与语速，如：热切偏快、约3.5字/秒",
    },
    "scriptStructure": [{"t": "0-3s", "shot": "镜头/画面", "content": "口播或字幕内容"}],
    "risks": ["内容风险/违规点，没有则空数组"],
    "assets": {"keep": ["已验证、迭代时必须保留的资产"], "change": ["最该改的一处"]},
    "nextTest": {"variable": "下一轮只改的一个变量", "keep": "必须保留", "metric": "主看指标"},
    "improvements": ["可改点1", "可改点2"],
}

# 旧口径 → 新形态的兜底映射（旧周数据没有 form 字段时聚合用）
_FORM_BY_CONTENT_TYPE = {
    "真人出镜": "实拍-展示+语音",
    "口播讲解": "实拍-口播讲解",
    "剧情演绎": "实拍-展示+语音",
    "混剪卡点": "混剪卡点",
    "图文轮播": "图文轮播",
}


def _form_of(insight: dict) -> str:
    """取素材内容形态：优先 v2 form，否则按 v1 contentType 兜底。"""
    form = (insight.get("form") or "").strip()
    if form:
        return form
    return _FORM_BY_CONTENT_TYPE.get((insight.get("contentType") or "").strip(), "")


def _prompt(audio_mode: str = "none") -> str:
    """按「声音从哪来」分三种口径写提示词，避免模型听得见声音还被要求照抄转写：

    - local_asr：帧模式 + 本地转写（audio 字段只能写「听不清」，没有音频可听）；
    - model：视频模式，原片带音轨，逐句时间戳与 BGM 判断都由模型自己听；
    - none：帧模式且无转写（无人声或 ASR 失败），只许按画面字幕写，严禁编口播。
    """
    base = (
        "你是女装抖音电商投手的素材拉片助手。下面是同一条带货短视频按时间顺序抽取的帧。"
        "请通读全部帧后输出结构化拉片结论，只输出 JSON，不要输出任何其他文字。"
        f"JSON 字段要求：{json.dumps(_INSIGHT_SCHEMA, ensure_ascii=False)}。"
        "内容形态判定规则：画面有直播间贴片/弹幕/福袋/购物车/控台等痕迹 → 直播切片，"
        "再按有没有人声口播分纯展示/纯口播/展示+口播；无直播间痕迹的真人拍摄 → 实拍；"
        "多镜头快切配乐无人声 → 混剪卡点；静态图切换 → 图文轮播。"
        "注意：画面中出现的服装款式、颜色、场景、字幕文字都可作为卖点与人群依据；"
        "人群只按画面与话术推断，推断不到的字段用空串，confidence 用 low，不要编造。"
    )
    if audio_mode == "local_asr":
        return base + (
            "本条视频另附「语音转写（带时间戳）」，以下字段一律以转写结果为准，不要只凭画面猜："
            "① voice：转写里有人说话 → 口播；转写为空/只有音乐 → 无人声；"
            "② hook：只看 0-3 秒对应的转写片段，desc 用该片段原话概括这 3 秒抓人的点；"
            "③ risks：逐句检查口播里的绝对化/极限用语（最、第一、绝对、唯一、顶级、国家级、"
            "百分百、史上、永久等）和效果承诺，命中就把原话与问题写进 risks，没有则空数组；"
            "④ scriptStructure[].content 直接用带时间戳的转写句子（形如「00:03 原话」），按时间顺序"
            "合并相邻短句，不要改写成自己的话；只有画面字幕、转写没覆盖的部分才补字幕内容。"
            "⑤ audio：这次你拿不到音频，只能看图，bgm 一律写「听不清」，bgmEvidence 留空串，"
            "voiceTone 只按字幕节奏粗估。"
        )
    if audio_mode == "model":
        return base + (
            "本条视频以「整段原片（含内嵌音频）」输入，不是抽帧截图：音频由你自己听，"
            "本次没有任何外部语音转写给你抄，也不许声称照抄了转写。逐句时间戳、钩子原话、"
            "BGM 判断都只能来自你实际听到的声音："
            "① voice：听到人说话 → 口播；全程只有音乐/音效 → 无人声；"
            "② hook：只听 0-3 秒的音频 + 画面，desc 用你听到的原话概括这 3 秒抓人的点；"
            "③ scriptStructure[].content 写你自己听出来的句子，格式「00:03 原话」，时间点用听到的起止秒；"
            "听不清的句子写「（听不清）」并标时间，严禁编造或改写没听清的内容；"
            "④ risks：逐句检查口播里的绝对化/极限用语（最、第一、绝对、唯一、顶级、国家级、"
            "百分百、史上、永久等）和效果承诺，命中把原话与问题写进 risks，没有则空数组；"
            "⑤ audio：bgm 只有在真的听到垫底音乐/节拍/乐器时才写「有」，确认是纯人声写「无」，"
            "分辨不出写「听不清」；bgmEvidence 写你据以判断的声音线索（不要无证据断言）。"
        )
    return base + (
        "本次没有可用的语音转写（无人声或转写失败）：voice 只能按画面字幕/口型推断，"
        "audience.confidence 用 low；hook 与 scriptStructure[].content 只写画面能确认的字幕，"
        "严禁编造口播内容；audio.bgm 一律写「听不清」，bgmEvidence 留空串。"
    )


def _llm_provider() -> str:
    """拉片 provider：配了方舟 key 就 ark，否则回退 zhipu（保留旧链路方便回退）。"""
    return "ark" if settings.llm_uses_ark else "zhipu"


def _llm_target(model: str = "") -> dict:
    """当前 provider 的 base_url / api_key / model；key 只在这里取，绝不写日志。"""
    if settings.llm_uses_ark:
        return {
            "provider": "ark",
            "base_url": settings.ark_base_url.rstrip("/"),
            "api_key": settings.ark_api_key,
            "model": model or settings.ark_model,
        }
    return {
        "provider": "zhipu",
        "base_url": settings.material_llm_base_url.rstrip("/"),
        "api_key": settings.material_llm_api_key,
        "model": model or settings.material_llm_model,
    }


def _model_for(pro: bool) -> str:
    if settings.llm_uses_ark:
        return settings.ark_model
    return (settings.material_llm_pro_model or settings.material_llm_model) if pro else settings.material_llm_model


def llm_configured() -> bool:
    """方舟 key 或智谱 key 任一存在即可拉片。"""
    if not settings.material_llm_enabled:
        return False
    return bool(settings.ark_api_key or settings.material_llm_api_key)


class _LLMApiError(RuntimeError):
    """chat/completions 返回非 2xx：带状态码与原文片段。"""

    def __init__(self, status: int, detail: str):
        self.status = status
        self.detail = detail
        super().__init__(f"LLM 接口 {status}：{detail}")


class _VideoModeError(RuntimeError):
    """视频模式不可用（原片缺失/上传失败/超 token 上限/接口报错）：调用方据此降级帧模式。"""


def _post_json(url: str, body: dict, api_key: str, timeout: float) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise _LLMApiError(exc.code, exc.read().decode(errors="ignore")[:400]) from exc


def _choice_text(data: dict) -> str:
    choices = data.get("choices") or []
    return ((choices[0].get("message") or {}).get("content") or "") if choices else ""


def _usage(data: dict) -> dict:
    """记 token 用量：单条成本按公示价折算用得到。

    视频模式的音频输入按「输入（音频）」单价计费，方舟会在 prompt_tokens_details
    里单列 audio_tokens，这里一并记下，折算成本时不用再猜。
    """
    raw = data.get("usage") or {}
    details = raw.get("prompt_tokens_details") or {}
    return {
        "promptTokens": int(raw.get("prompt_tokens") or 0),
        "completionTokens": int(raw.get("completion_tokens") or 0),
        "totalTokens": int(raw.get("total_tokens") or 0),
        "audioTokens": int(details.get("audio_tokens") or 0),
    }


def _is_token_limit_error(detail: str) -> bool:
    """识别「超输入 token 上限」类报错（方舟按 80K 视频输入上限返回 InvalidParameter）。"""
    text = (detail or "").lower()
    if not any(key in text for key in ("token", "context", "长度")):
        return False
    return any(
        key in text
        for key in ("exceed", "too long", "too large", "limit", "maximum", "超过", "上限", "超限", "过长")
    )



def _extract_frames(video_path: Path) -> list[Path]:
    """ffmpeg 抽帧：每 N 秒一帧、短边缩放、最多 max_frames。失败抛 RuntimeError。"""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("本机没有 ffmpeg，无法抽帧拉片")
    frames_dir = Path(tempfile.mkdtemp(prefix="qc_frames_"))
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video_path),
        "-vf", f"fps=1/{settings.material_llm_frame_interval_sec},scale=-2:{FRAME_SCALE}",
        "-frames:v", str(settings.material_llm_max_frames),
        "-q:v", "5", str(frames_dir / "frame_%02d.jpg"),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg 抽帧失败：{result.stderr.strip()[:200]}")
    frames = sorted(frames_dir.glob("frame_*.jpg"))
    if not frames:
        raise RuntimeError("ffmpeg 抽帧得到 0 帧（原片可能损坏）")
    return frames


def _fmt_ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60:02d}:{sec % 60:02d}"


def _asr_out_dir() -> Path:
    return Path(settings.material_asr_out_dir) if settings.material_asr_out_dir else DEFAULT_ASR_OUT_DIR


def _asr_cache_path(video_path: Path) -> Path:
    return _asr_out_dir() / f"{video_path.stem}.asr.json"


def _asr_gap(status: str, error: str = "", elapsed: float = 0.0, cached: bool = False) -> dict:
    """无转写结果的统一形状：拉片照常继续，只把这个状态记进结论的 _asr 字段。"""
    return {
        "status": status,
        "hasSpeech": False,
        "text": "",
        "segments": [],
        "chars": 0,
        "elapsedSec": round(elapsed, 2),
        "cached": cached,
        "error": error,
    }


def _read_asr_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("segments"), list):
        return None
    return data


def _asr_payload(data: dict, *, cached: bool, elapsed: float) -> dict:
    """把 asr_transcribe.py 的产物规整成拉片侧用的结构（保留时间戳分段）。"""
    segments = []
    for item in data.get("segments") or []:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        segments.append(
            {
                "start": round(float(item.get("start") or 0), 2),
                "end": round(float(item.get("end") or 0), 2),
                "text": text,
            }
        )
    text = str(data.get("text") or "").strip() or "".join(seg["text"] for seg in segments)
    has_speech = bool(data.get("has_speech")) and bool(segments)
    return {
        "status": "ok" if has_speech else "no_speech",
        "hasSpeech": has_speech,
        "text": text,
        "segments": segments,
        "chars": len(text),
        "elapsedSec": round(elapsed, 2),
        "cached": cached,
        "error": "",
    }


def _transcribe(video_path: Path) -> dict:
    """本地 ASR（独立 .asr-venv）：有缓存直接复用；任何失败都降级为「无转写」。

    返回 {status, hasSpeech, text, segments, chars, elapsedSec, cached, error}，
    status ∈ ok|no_speech|disabled|unavailable|failed|timeout。永不抛异常打断拉片。
    """
    if not settings.material_asr_enabled:
        return _asr_gap("disabled", "MATERIAL_ASR_ENABLED=false")

    cache_path = _asr_cache_path(video_path)
    # 锁内完成「查缓存 + 转写」：批量拉片时同进程只有一条在跑 whisper
    with _ASR_LOCK:
        cached = _read_asr_json(cache_path)
        if cached is not None:
            payload = _asr_payload(cached, cached=True, elapsed=0.0)
            logger.info(
                "ASR 复用缓存 %s：status=%s 片段=%s 字数=%s",
                cache_path.name, payload["status"], len(payload["segments"]), payload["chars"],
            )
            return payload

        python_bin = Path(settings.material_asr_python) if settings.material_asr_python else DEFAULT_ASR_PYTHON
        script = Path(settings.material_asr_script) if settings.material_asr_script else DEFAULT_ASR_SCRIPT
        if not python_bin.exists() or not script.exists():
            logger.warning("ASR 环境缺失，按无转写继续：python=%s script=%s", python_bin, script)
            return _asr_gap("unavailable", f"ASR 环境缺失：{python_bin} / {script}")

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(python_bin),
            str(script),
            str(video_path),
            "-o",
            str(cache_path.parent),
            "--model",
            settings.material_asr_model,
            "--threads",
            str(max(1, settings.material_asr_threads)),
        ]
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=settings.material_asr_timeout,
            )
        except subprocess.TimeoutExpired:
            elapsed = time.perf_counter() - started
            logger.warning("ASR 超时（%.0fs），按无转写继续：%s", settings.material_asr_timeout, video_path.name)
            return _asr_gap("timeout", f"ASR 超时（>{settings.material_asr_timeout:.0f}s）", elapsed)
        except OSError as exc:
            logger.warning("ASR 启动失败，按无转写继续：%s（%s）", video_path.name, exc)
            return _asr_gap("failed", f"ASR 启动失败：{exc}", time.perf_counter() - started)
        elapsed = time.perf_counter() - started

        if proc.returncode != 0:
            detail = ((proc.stderr or "") or (proc.stdout or "")).strip().splitlines()
            tail = detail[-1][:200] if detail else ""
            logger.warning("ASR 退出码 %s，按无转写继续：%s（%s）", proc.returncode, video_path.name, tail)
            return _asr_gap("failed", f"ASR 退出码 {proc.returncode}：{tail}", elapsed)

        data = _read_asr_json(cache_path)
        if data is None:
            logger.warning("ASR 没有产出可解析的 .asr.json，按无转写继续：%s", video_path.name)
            return _asr_gap("failed", "ASR 没有产出可解析的 .asr.json", elapsed)

        payload = _asr_payload(data, cached=False, elapsed=elapsed)
        logger.info(
            "ASR 完成 %s：status=%s 片段=%s 字数=%s 用时=%.1fs",
            video_path.name, payload["status"], len(payload["segments"]), payload["chars"], elapsed,
        )
        return payload


def _transcript_text(asr: dict) -> str:
    """把分段转写拼成提示词里的一段：每行「mm:ss-mm:ss 原话」。"""
    lines = [
        f"[{_fmt_ts(seg['start'])}-{_fmt_ts(seg['end'])}] {seg['text']}"
        for seg in asr.get("segments") or []
    ]
    if not lines:
        return ""
    return f"语音转写（带时间戳，共 {len(lines)} 段）：\n" + "\n".join(lines)


def _probe_duration(video_path: Path) -> float:
    """ffprobe 读时长（秒）；读不到返回 0，调用方跳过 token 粗筛（交给接口报错兜底）。"""
    if not shutil.which("ffprobe"):
        return 0.0
    try:
        proc = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0.0
    try:
        return max(0.0, float((proc.stdout or "").strip()))
    except ValueError:
        return 0.0


def _estimate_video_tokens(duration: float, fps: int) -> int:
    """粗估视频输入 token：帧数 × 单帧 token + 提示词开销。"""
    frames = max(1, int(round(duration * max(1, fps))))
    return frames * VIDEO_TOKENS_PER_FRAME + VIDEO_PROMPT_TOKEN_OVERHEAD


def _file_status(file_id: str, target: dict) -> str:
    request = urllib.request.Request(
        f"{target['base_url']}/files/{file_id}",
        headers={"Authorization": f"Bearer {target['api_key']}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise _VideoModeError(f"Files API 查询状态失败 {exc.code}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise _VideoModeError(f"Files API 查询状态失败：{exc}") from exc
    return str(data.get("status") or "")


def _wait_file_active(file_id: str, target: dict, timeout: float = 180.0) -> None:
    """上传后必须等文件 active 才能引用（处理中直接调用会 400）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = _file_status(file_id, target)
        if status in ("active", "processed", ""):
            return
        if status in ("failed", "error"):
            raise _VideoModeError(f"Files API 预处理失败（status={status}）")
        time.sleep(2)
    raise _VideoModeError(f"Files API 预处理超时（>{timeout:.0f}s 仍未 active）")


def _upload_video(video_path: Path, target: dict) -> str:
    """Files API 上传原片并等到 active，返回 file_id；任何失败都转 _VideoModeError。"""
    boundary = f"----qc{int(time.time() * 1000)}"
    head = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="purpose"\r\n\r\n'
        "user_data\r\n"
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{video_path.name}"\r\n'
        "Content-Type: video/mp4\r\n\r\n"
    ).encode()
    body = head + video_path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        f"{target['base_url']}/files",
        data=body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Authorization": f"Bearer {target['api_key']}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.material_llm_video_timeout) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="ignore")[:300]
        raise _VideoModeError(f"Files API 上传失败 {exc.code}：{detail}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise _VideoModeError(f"Files API 上传失败：{exc}") from exc
    file_id = str(data.get("id") or "")
    if not file_id:
        raise _VideoModeError(f"Files API 未返回 file_id：{json.dumps(data, ensure_ascii=False)[:200]}")
    status = str(data.get("status") or "")
    if status and status not in ("active", "processed"):
        _wait_file_active(file_id, target)
    return file_id



def _delete_video(file_id: str, target: dict) -> None:
    """上传产物用完即删（平台也会按保留期清理）；删除失败只记 info，不影响结论。"""
    try:
        request = urllib.request.Request(
            f"{target['base_url']}/files/{file_id}",
            headers={"Authorization": f"Bearer {target['api_key']}"},
            method="DELETE",
        )
        with urllib.request.urlopen(request, timeout=30):
            pass
    except Exception as exc:  # noqa: BLE001 - 清理失败不该影响拉片
        logger.info("删除方舟 file_id 失败（不影响结论）：%s（%s）", file_id, exc)


def _call_llm_video(video_path: Path, model: str, fps: int) -> dict:
    """第二档：整段原片 → Files API → chat/completions(video_url + fps)。

    这一档模型自己抽帧、自己听内嵌音频，所以提示词走「model」口径，不附任何转写。
    """
    target = _llm_target(model)
    if target["provider"] != "ark":
        raise _VideoModeError("视频模式只支持火山方舟（未配置 ARK_API_KEY）")
    duration = _probe_duration(video_path)
    estimate = _estimate_video_tokens(duration, fps)
    if estimate > settings.material_llm_video_token_limit:
        raise _VideoModeError(
            f"预计输入 {estimate} token 超过上限 {settings.material_llm_video_token_limit}"
            f"（{duration:.1f}s × {fps}fps）"
        )
    size = video_path.stat().st_size
    if size > VIDEO_MAX_UPLOAD_BYTES:
        raise _VideoModeError(f"原片 {size / 1024 / 1024:.0f}MB 超过视频模式上传上限 {VIDEO_MAX_UPLOAD_BYTES // 1024 // 1024}MB")

    file_id = _upload_video(video_path, target)
    try:
        body = {
            "model": target["model"],
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "video_url", "video_url": {"file_id": file_id, "fps": fps}},
                        {"type": "text", "text": _prompt("model")},
                    ],
                }
            ],
            "temperature": 0.2,
            "max_tokens": 1600,
        }
        try:
            data = _post_json(
                f"{target['base_url']}/chat/completions",
                body,
                target["api_key"],
                settings.material_llm_video_timeout,
            )
        except _LLMApiError as exc:
            reason = "超 token 上限" if _is_token_limit_error(exc.detail) else "接口报错"
            raise _VideoModeError(f"视频模式{reason}：{exc}") from exc
    finally:
        _delete_video(file_id, target)

    text = _choice_text(data)
    if not text:
        raise _VideoModeError(f"视频模式返回空内容：{json.dumps(data, ensure_ascii=False)[:200]}")
    return {"text": text, "usage": _usage(data), "fileId": file_id, "durationSec": round(duration, 2)}


def _call_llm_frames(frames: list[Path], model: str, asr: dict | None = None) -> dict:
    """第一档：帧图 base64 + 本地转写 → chat/completions（vision）。"""
    target = _llm_target(model)
    content: list[dict] = []
    for index, frame in enumerate(frames):
        payload = base64.b64encode(frame.read_bytes()).decode()
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{payload}"},
            }
        )
        if index == 0:
            content.append({"type": "text", "text": "（以上为按时间顺序抽帧，帧间隔均匀，不代表片尾）"})
    transcript = _transcript_text(asr or {})
    audio_mode = "local_asr" if transcript else "none"
    if transcript:
        content.append({"type": "text", "text": transcript})
    content.append({"type": "text", "text": _prompt(audio_mode)})

    body = {
        "model": target["model"],
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.2,
        "max_tokens": 1600,
    }
    try:
        data = _post_json(
            f"{target['base_url']}/chat/completions",
            body,
            target["api_key"],
            settings.material_llm_timeout,
        )
    except _LLMApiError as exc:
        raise RuntimeError(str(exc)) from exc

    text = _choice_text(data)
    if not text:
        raise RuntimeError(f"LLM 返回空内容：{json.dumps(data, ensure_ascii=False)[:200]}")
    return {"text": text, "usage": _usage(data), "audioMode": audio_mode}


def _call_llm(
    frames: list[Path] | None = None,
    model: str = "",
    *,
    asr: dict | None = None,
    video_path: Path | None = None,
    fps: int = 0,
) -> dict:
    """两档共用入口：给 video_path 走视频模式（模型自己听），给 frames 走帧模式。

    返回 {text, usage, tier, audioMode}；视频模式不可用统一抛 _VideoModeError，
    由 analyze_material 降级到帧模式；帧模式报错直接向上抛（两级都失败即失败）。
    """
    if video_path is not None:
        result = _call_llm_video(video_path, model, fps or settings.material_llm_video_fps)
        return {**result, "tier": "video", "audioMode": "model"}
    if not frames:
        raise ValueError("_call_llm 需要 frames（帧模式）或 video_path（视频模式）")
    result = _call_llm_frames(frames, model, asr=asr)
    return {**result, "tier": "frames"}



_JSON_BLOCK = re.compile(r"\{[\s\S]*\}")


def _parse_insight(text: str) -> dict:
    """容忍模型在 JSON 外带说明文字：取第一个 {...} 块解析。"""
    match = _JSON_BLOCK.search(text)
    if not match:
        raise RuntimeError("LLM 输出里没有 JSON 块")
    return json.loads(match.group(0))


def analyze_material(
    db: Session,
    advertiser_id: str,
    material_id: str,
    week_start: date,
    *,
    material_name: str = "",
    section: str = "",
    pro: bool = False,
) -> dict:
    """拉片一条素材（缓存优先）：返回 {ok, status, insight|error, cached, pipeline}。

    档位：视频模式（默认，模型自己听音频）→ 任何不可用降级帧模式（本地 ASR + 抽帧）；
    两级都失败才落 status=failed，不返回空结论。
    """
    existing = db.scalars(
        select(DiagnosisVideoInsight).where(
            DiagnosisVideoInsight.advertiser_id == str(advertiser_id),
            DiagnosisVideoInsight.material_id == str(material_id),
            DiagnosisVideoInsight.week_start == week_start,
        )
    ).first()
    if existing and existing.status == "ok" and not pro:
        return {"ok": True, "cached": True, "status": "ok", "insight": json.loads(existing.insight_json or "{}")}

    if not llm_configured():
        return {"ok": False, "status": "failed", "error": "未配置拉片模型（backend/.env 的 ARK_API_KEY 或 MATERIAL_LLM_API_KEY）"}

    model = _model_for(pro)
    frames_dir: Path | None = None
    if existing is None:
        existing = DiagnosisVideoInsight(
            advertiser_id=str(advertiser_id),
            material_id=str(material_id),
            week_start=week_start,
            material_name=material_name or "",
            section=section or "",
            status="pending",
            model=model,
        )
        db.add(existing)
    else:
        existing.status = "pending"
        existing.model = model
        existing.error = ""
    db.commit()

    try:
        cached = material_video_service.ensure_cached(db, advertiser_id, material_id)
        if not cached.get("ok"):
            raise RuntimeError(f"原片拉取失败：{cached.get('error') or '原片通道不可用'}")
        video_path = Path(cached["path"])

        # 降级链：视频模式不可用就退回帧模式；两级都失败才进 except 落 failed
        pipeline = {
            "provider": _llm_provider(),
            "tier": "frames",
            "degraded": False,
            "degradeReason": "",
            "videoFps": settings.material_llm_video_fps,
        }
        asr: dict | None = None
        started = time.perf_counter()
        result: dict | None = None
        if settings.material_llm_video_enabled:
            try:
                result = _call_llm(video_path=video_path, model=model)
                pipeline["tier"] = "video"
            except _VideoModeError as exc:
                pipeline["degraded"] = True
                pipeline["degradeReason"] = str(exc)[:300]
                logger.warning("素材 %s 视频模式不可用，降级帧模式：%s", material_id, exc)
        if result is None:
            frames = _extract_frames(video_path)
            frames_dir = frames[0].parent
            asr = _transcribe(video_path)
            result = _call_llm(frames, model, asr=asr)
            pipeline["tier"] = "frames"
        elapsed = round(time.perf_counter() - started, 1)

        insight = _parse_insight(result["text"])
        # 转写状态随结论落库：帧模式才有本地 ASR，视频模式由模型自己听（audioMode=model）
        if asr is not None:
            insight["_asr"] = {
                key: asr[key]
                for key in ("status", "hasSpeech", "chars", "cached", "elapsedSec", "error")
            }
        insight["_pipeline"] = {
            **pipeline,
            "model": model,
            "audioMode": result.get("audioMode") or "none",
            "usage": result.get("usage") or {},
            "elapsedSec": elapsed,
        }
        existing.status = "ok"
        existing.insight_json = json.dumps(insight, ensure_ascii=False)
        existing.error = ""
        db.commit()
        return {
            "ok": True,
            "cached": False,
            "status": "ok",
            "insight": insight,
            "asr": insight.get("_asr"),
            "pipeline": insight["_pipeline"],
        }
    except Exception as exc:  # 拉片失败落库原因，面板显式标注，不用空结论冒充
        db.rollback()
        row = db.scalars(
            select(DiagnosisVideoInsight).where(
                DiagnosisVideoInsight.advertiser_id == str(advertiser_id),
                DiagnosisVideoInsight.material_id == str(material_id),
                DiagnosisVideoInsight.week_start == week_start,
            )
        ).first()
        if row is not None:
            row.status = "failed"
            row.error = str(exc)[:500]
            db.commit()
        logger.warning("拉片失败 %s/%s: %s", advertiser_id, material_id, exc)
        return {"ok": False, "status": "failed", "error": str(exc)[:300]}
    finally:
        if frames_dir is not None:
            shutil.rmtree(frames_dir, ignore_errors=True)


def analyze_week_materials(
    db: Session,
    advertiser_id: str,
    rows: list[dict],
    week_start: date,
    *,
    section: str = "",
    limit: int = 10,
    pro: bool = False,
) -> dict:
    """批量拉片一个诊断周的素材（按消耗降序的 rows 取前 limit 条），逐条同步执行。

    设计为后台线程调用：单条 10~60 秒，limit 默认 10，HTTP 路径只负责入队与查进度。
    """
    done, failed, errors = 0, 0, []
    for row in rows[: max(1, limit)]:
        result = analyze_material(
            db,
            row["advertiserId"],
            row["materialId"],
            week_start,
            material_name=row.get("name") or "",
            section=section,
            pro=pro,
        )
        if result.get("ok"):
            done += 1
        else:
            failed += 1
            errors.append({"materialId": row["materialId"], "error": result.get("error")})
    return {"done": done, "failed": failed, "errors": errors}


def list_week_insights(db: Session, week_start: date) -> list[dict]:
    rows = db.scalars(
        select(DiagnosisVideoInsight).where(DiagnosisVideoInsight.week_start == week_start)
    ).all()
    items = []
    for row in rows:
        item = {
            "advertiserId": row.advertiser_id,
            "materialId": row.material_id,
            "materialName": row.material_name,
            "section": row.section,
            "status": row.status,
            "model": row.model,
            "error": row.error,
            "updatedAt": row.updated_at.isoformat() if row.updated_at else "",
        }
        if row.status == "ok":
            item["insight"] = json.loads(row.insight_json or "{}")
        items.append(item)
    return items


def week_insight_map(db: Session, week_start: date) -> dict[tuple[str, str], dict]:
    """该诊断周已成功拉片的结论，按 (账户, 素材) 索引；给人群卡与断点对照共用。"""
    return {
        (item["advertiserId"], item["materialId"]): item.get("insight") or {}
        for item in list_week_insights(db, week_start)
        if item["status"] == "ok" and item.get("insight")
    }


def aggregate_audience(
    db: Session,
    week_start: date,
    rows: list[dict],
    insights: dict[tuple[str, str], dict] | None = None,
) -> dict:
    """把本周已有拉片结论聚合成板块人群卡：按素材消耗加权的画像分布。

    rows 是该板块诊断素材行（含 cost），用于覆盖率与加权；没有拉片数据的
    板块返回 covered=0 并给出引导文案，不编造人群。
    """
    insights = insights if insights is not None else week_insight_map(db, week_start)
    if not rows:
        return {"covered": 0, "total": 0, "note": "本周无满足成本门槛的素材"}
    total_cost = sum(row["cost"] for row in rows)
    covered_cost = 0.0
    content_types: dict[str, float] = {}
    audience_labels: dict[str, float] = {}
    age_ranges: dict[str, float] = {}
    consumption: dict[str, float] = {}
    # v2 细分维度（按消耗加权占比）
    forms: dict[str, float] = {}
    voices: dict[str, float] = {}
    dynamics: dict[str, float] = {}
    entry_reasons: dict[str, float] = {}
    break_points: dict[str, float] = {}

    def _add(bucket: dict, key, share: float) -> None:
        key = (key or "").strip()
        if key and key != "不适用":
            bucket[key] = bucket.get(key, 0.0) + share

    for row in rows:
        insight = insights.get((row["advertiserId"], row["materialId"]))
        if not insight:
            continue
        covered_cost += row["cost"]
        share = row["cost"] / total_cost if total_cost else 0
        content_type = insight.get("contentType")
        if content_type:
            content_types[content_type] = content_types.get(content_type, 0.0) + share
        _add(forms, _form_of(insight), share)
        _add(voices, insight.get("voice"), share)
        _add(dynamics, (insight.get("dynamics") or {}).get("primary"), share)
        _add(entry_reasons, insight.get("entryReason"), share)
        _add(break_points, insight.get("breakPoint"), share)
        audience = insight.get("audience") or {}
        if audience.get("label"):
            audience_labels[audience["label"]] = audience_labels.get(audience["label"], 0.0) + share
        if audience.get("ageRange"):
            age_ranges[audience["ageRange"]] = age_ranges.get(audience["ageRange"], 0.0) + share
        if audience.get("consumptionLevel"):
            consumption[audience["consumptionLevel"]] = (
                consumption.get(audience["consumptionLevel"], 0.0) + share
            )

    def _rank(source: dict, top: int = 5) -> list[dict]:
        ordered = sorted(source.items(), key=lambda pair: pair[1], reverse=True)[:top]
        return [{"label": key, "costShare": round(value, 4)} for key, value in ordered]

    # 千川真实留存曲线：按播放次数加权。分两层——板块整体（不限是否拉片）与按内容形态/话术分组，
    # 用来回答「哪种形态/话术让人停留」，和模型推断的 breakPoint 互相印证，不混为一谈。
    def _play_bucket() -> dict:
        return {"play": 0.0, "show": 0.0, "click": 0.0, "r2": 0.0, "r3": 0.0, "r5": 0.0, "r10": 0.0, "fin": 0.0, "avg": 0.0, "cost": 0.0, "materials": 0}

    def _accumulate(bucket: dict, play: dict, cost: float) -> None:
        play_cnt = float(play.get("playCount") or 0)
        bucket["play"] += play_cnt
        bucket["show"] += float(play.get("showCount") or 0)
        bucket["click"] += float(play.get("clickCount") or 0)
        bucket["cost"] += cost
        for key, field in (("r2", "play2sRate"), ("r3", "play3sRate"), ("r5", "play5sRate"), ("r10", "play10sRate"), ("fin", "playFinishRate"), ("avg", "avgWatchSec")):
            value = play.get(field)
            if value is not None:
                bucket[key] += float(value) * play_cnt

    def _finish(bucket: dict) -> dict | None:
        play_cnt = bucket["play"]
        if play_cnt <= 0:
            return None

        def _rate(key: str) -> float | None:
            return round(bucket[key] / play_cnt, 2) if bucket[key] else None

        return {
            "playCount": int(play_cnt),
            "showCount": int(bucket["show"]),
            "clickCount": int(bucket["click"]),
            "ctr": round(bucket["click"] / bucket["show"] * 100, 2) if bucket["show"] else None,
            "play2sRate": _rate("r2"),
            "bounce2sRate": round(100 - bucket["r2"] / play_cnt, 2) if bucket["r2"] else None,
            "play3sRate": _rate("r3"),
            "play5sRate": _rate("r5"),
            "play10sRate": _rate("r10"),
            "playFinishRate": _rate("fin"),
            "avgWatchSec": _rate("avg"),
            "cost": round(bucket["cost"], 2),
            "materials": int(bucket.get("materials") or 0),
        }

    overall = _play_bucket()
    by_form: dict[str, dict] = {}
    by_voice: dict[str, dict] = {}
    for row in rows:
        play = row.get("play") or {}
        if not play.get("available"):
            continue
        insight = insights.get((row["advertiserId"], row["materialId"])) or {}
        overall["materials"] += 1
        _accumulate(overall, play, row["cost"])
        form = _form_of(insight) if insight else ""
        voice = (insight.get("voice") or "").strip() if insight else ""
        for bucket_key, group in ((form, by_form), (voice, by_voice)):
            if not bucket_key or bucket_key == "不适用":
                continue
            target = group.setdefault(bucket_key, _play_bucket())
            target["materials"] += 1
            _accumulate(target, play, row["cost"])

    def _grouped(source: dict) -> list[dict]:
        items = []
        for label, bucket in source.items():
            finished = _finish(bucket)
            if finished:
                finished["label"] = label
                items.append(finished)
        return sorted(items, key=lambda item: item["playCount"], reverse=True)

    return {
        "covered": sum(1 for row in rows if (row["advertiserId"], row["materialId"]) in insights),
        "total": len(rows),
        "coveredCostShare": round(covered_cost / total_cost, 4) if total_cost else 0,
        "contentTypes": _rank(content_types),
        "forms": _rank(forms, 8),
        "voices": _rank(voices),
        "dynamics": _rank(dynamics),
        "entryReasons": _rank(entry_reasons),
        "breakPoints": _rank(break_points, 9),
        "audienceLabels": _rank(audience_labels),
        "ageRanges": _rank(age_ranges),
        "consumptionLevels": _rank(consumption),
        # 千川真实留存：整体 + 按拉片形态/话术分组（仅含有播放数据的素材）
        "retention": _finish(overall),
        "retentionByForm": _grouped(by_form),
        "retentionByVoice": _grouped(by_voice),
        "retentionNote": (
            "留存曲线来自千川素材报表（2/3/5/10 秒播放率、完播率、平均观看时长），按播放次数加权；"
            "分组标签来自拉片，只统计既有拉片又有播放数据的素材。2026-12-14 起同步的日期才有播放数据。"
        ),
        "note": (
            "人群与内容类型来自原片拉片（多模态模型按画面与话术推断），按素材消耗加权；"
            "覆盖率不足时结论只代表已拉片素材，不代表板块整体。"
        )
        if insights
        else "本板块还没有拉片数据：点「AI 拉片」对 TOP 素材跑一轮，人群卡才会出结论。",
    }


# ---------------------------------------------------------------------------
# 拉片断点 vs 千川播放曲线落差对照（校准拉片准确度）
# ---------------------------------------------------------------------------
# 口径一：模型断点秒数。breakPoint 是「购买判断首个断点」的阶段标签，本身不是秒数；
# 千川素材报表只有 2/3/5/10 秒播放率 + 均播 + 完播 6 个锚点，所以按决策阶梯顺序
# 把阶段落到对应锚点（口径假设，改动只改这张表）：
# 停下=2s（划过即走）、看懂=3s、有关=5s、值得/可信/划算=10s（10 秒还在看，前三档已过，
# 千川没有 10 秒以后的里程碑，只能合并）、下单=均播（看到价格/购物车才下单）、
# 不后悔=视频时长（看到片尾）。
BREAK_POINT_ANCHORS: dict[str, tuple[str, float]] = {
    "停下": ("sec", 2.0),
    "看懂": ("sec", 3.0),
    "有关": ("sec", 5.0),
    "值得": ("sec", 10.0),
    "可信": ("sec", 10.0),
    "划算": ("sec", 10.0),
    "下单": ("avg", 0.0),
    "不后悔": ("duration", 0.0),
}
# 口径二：实际掉点 = 以 2 秒播放率（已停留人群）为基线，留存跌到基线一半的秒数。
# 不用「绝对留存跌破 50%」：千川 2 秒播放率中位数只有 3 成左右（即 2 秒跳出率约 66%），
# 按绝对 50% 判，几乎所有素材都会落在 1.5~1.8 秒，没有区分度；以 2 秒基线起算才是在问
# 「停下来的这批人，什么时候流失一半」，与模型断点阶段（停下之后的判断阶梯）可比。
HALF_BASELINE_RATIO = 0.5
# 口径三：一致 = |实际掉点 − 模型断点| ≤ 2 秒（千川锚点最密处 2→3 秒，容差取 2 秒）。
BREAK_POINT_TOLERANCE_SEC = 2.0
# 断点对照明细最多展示条数（与诊断表 MAX_MATERIALS 对齐）
BREAK_POINT_ROWS = 40


def _retention_points(play: dict, duration: int) -> list[tuple[float, float]]:
    """留存曲线锚点（秒, 留存%）：起点 100% + 千川 2/3/5/10 秒 + 完播兜底。

    超出视频时长的锚点丢弃（短素材没有 10 秒播放率），完播点只在时长大于
    最后一个锚点时补，保证横轴单调。
    """
    points: list[tuple[float, float]] = [(0.0, 100.0)]
    for sec, field in (
        (2.0, "play2sRate"),
        (3.0, "play3sRate"),
        (5.0, "play5sRate"),
        (10.0, "play10sRate"),
    ):
        value = play.get(field)
        if value is None:
            continue
        if duration and sec > duration:
            continue
        points.append((sec, float(value)))
    finish = play.get("playFinishRate")
    last_sec = points[-1][0]
    if finish is not None and duration and float(duration) > last_sec:
        points.append((float(duration), float(finish)))
    # 留存必须单调不增：千川跨天/跨侧加权偶尔出现 10 秒率高于 5 秒率的统计噪声，
    # 取前缀最小值修平，否则插值会把掉点推到片尾（那是噪声，不是内容掉点）。
    for index in range(1, len(points)):
        points[index] = (points[index][0], min(points[index][1], points[index - 1][1]))
    return points


def _baseline_rate(points: list[tuple[float, float]]) -> float | None:
    """2 秒播放率（停留基线）；缺 2 秒锚点时返回 None，不拿 3 秒冒充。"""
    for sec, value in points:
        if sec == 2.0:
            return value
    return None


def _half_baseline_sec(points: list[tuple[float, float]]) -> float | None:
    """2 秒基线的一半处的秒数：相邻千川锚点之间线性插值。

    基线以下全程未跌穿（长尾素材）返回 None，由调用方标「留存未跌破基线一半」。
    """
    base = _baseline_rate(points)
    if not base or base <= 0:
        return None
    threshold = base * HALF_BASELINE_RATIO
    started = False
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 == 2.0:
            started = True
        if not started or y0 <= y1:
            continue
        if y0 >= threshold >= y1:
            return round(x0 + (y0 - threshold) / (y0 - y1) * (x1 - x0), 1)
    return None


def _model_break_sec(break_point: str, play: dict, duration: int) -> tuple[float | None, str]:
    """模型断点阶段 → 千川锚点秒数；返回 (秒数, 口径标签)。"""
    kind, value = BREAK_POINT_ANCHORS.get(break_point, ("", 0.0))
    if kind == "sec":
        return value, f"{value:.0f}s"
    if kind == "avg":
        avg = play.get("avgWatchSec")
        return (float(avg) if avg is not None else None), "均播"
    if kind == "duration":
        return (float(duration) if duration else None), "时长"
    return None, ""


def build_breakpoint_alignment(
    rows: list[dict],
    insights: dict[tuple[str, str], dict],
    limit: int = BREAK_POINT_ROWS,
) -> dict:
    """每行一条素材：模型断点阶段 vs 千川播放曲线实际掉点，并给汇总与按形态准确度。

    只做对照，不改拉片结论：缺播放数据或未拉片的素材在明细里显式标「—」，
    汇总只统计「有断点 + 有播放曲线」的可比样本，样本不足直接标注。
    """
    items: list[dict] = []
    for row in rows[: max(1, limit)]:
        insight = insights.get((row["advertiserId"], row["materialId"])) or {}
        break_point = (insight.get("breakPoint") or "").strip()
        play = row.get("play") or {}
        duration = int(row.get("duration") or 0)
        has_play = bool(play.get("available")) and bool(play.get("playCount"))
        points = _retention_points(play, duration) if has_play else []
        actual = _half_baseline_sec(points) if points else None
        baseline = _baseline_rate(points) if points else None
        model_sec, anchor = (
            _model_break_sec(break_point, play, duration) if break_point else (None, "")
        )

        gap = round(actual - model_sec, 1) if actual is not None and model_sec is not None else None
        if not insight:
            status = "未拉片"
        elif break_point in ("", "无", "不适用"):
            status = "无断点"
        elif not has_play:
            status = "无播放数据"
        elif baseline is None:
            status = "缺 2 秒播放率"
        elif actual is None:
            status = "留存未跌破基线一半"
        elif model_sec is None:
            status = "缺时长/均播"
        else:
            status = "一致" if abs(gap) <= BREAK_POINT_TOLERANCE_SEC else "落差"

        items.append(
            {
                "advertiserId": row["advertiserId"],
                "materialId": row["materialId"],
                "name": row.get("name") or "",
                "cost": round(float(row.get("cost") or 0), 2),
                "form": _form_of(insight) if insight else "",
                "breakPoint": break_point,
                "modelSec": round(model_sec, 1) if model_sec is not None else None,
                "modelAnchor": anchor,
                "play2sRate": play.get("play2sRate"),
                "play3sRate": play.get("play3sRate"),
                "play5sRate": play.get("play5sRate"),
                "play10sRate": play.get("play10sRate"),
                "avgWatchSec": play.get("avgWatchSec"),
                "playFinishRate": play.get("playFinishRate"),
                "duration": duration or None,
                "baseline2sRate": baseline,
                "dropThresholdRate": (
                    round(baseline * HALF_BASELINE_RATIO, 2) if baseline is not None else None
                ),
                "actualSec": actual,
                "gapSec": gap,
                "consistent": (abs(gap) <= BREAK_POINT_TOLERANCE_SEC) if gap is not None else None,
                "status": status,
            }
        )

    comparable = [item for item in items if item["gapSec"] is not None]
    consistent = [item for item in comparable if item["consistent"]]
    pulled = sum(1 for row in rows if (row["advertiserId"], row["materialId"]) in insights)

    def _avg(values: list[float]) -> float | None:
        return round(sum(values) / len(values), 2) if values else None

    by_form: dict[str, list[dict]] = {}
    for item in comparable:
        form = item["form"] or "（无拉片形态）"
        by_form.setdefault(form, []).append(item)
    form_rows = []
    for form, group in by_form.items():
        ok = sum(1 for item in group if item["consistent"])
        form_rows.append(
            {
                "form": form,
                "materials": len(group),
                "consistent": ok,
                "consistentRate": round(ok / len(group), 4),
                "avgGapAbs": _avg([abs(item["gapSec"]) for item in group]),
                "avgActualSec": _avg([item["actualSec"] for item in group]),
                "avgModelSec": _avg([item["modelSec"] for item in group]),
                "cost": round(sum(item["cost"] for item in group), 2),
            }
        )
    form_rows.sort(key=lambda item: (item["materials"], item["cost"]), reverse=True)

    return {
        "total": len(rows),
        "listed": len(items),
        "pulled": pulled,
        "withPlay": sum(1 for item in items if item["play2sRate"] is not None),
        "comparable": len(comparable),
        "consistent": len(consistent),
        "consistentRate": round(len(consistent) / len(comparable), 4) if comparable else None,
        "avgGapAbs": _avg([abs(item["gapSec"]) for item in comparable]),
        "avgGap": _avg([item["gapSec"] for item in comparable]),
        "avgModelSec": _avg([item["modelSec"] for item in comparable]),
        "avgActualSec": _avg([item["actualSec"] for item in comparable]),
        "counts": {
            "unread": len(rows) - pulled,
            "noPlay": sum(1 for item in items if item["status"] == "无播放数据"),
            "noBreakPoint": sum(1 for item in items if item["status"] == "无断点"),
            "noDropPoint": sum(1 for item in items if item["status"] == "留存未跌破基线一半"),
            "noBaseline": sum(1 for item in items if item["status"] == "缺 2 秒播放率"),
        },
        "toleranceSec": BREAK_POINT_TOLERANCE_SEC,
        "halfBaselineRatio": HALF_BASELINE_RATIO,
        "byForm": form_rows,
        "items": items,
        "sampleNote": (
            f"可对照样本 {len(comparable)} 条（有消耗素材 {len(rows)} 条，已拉片 {pulled} 条）；"
            + (
                "样本不足 5 条，一致率只能当线索，不能当结论"
                if len(comparable) < 5
                else f"占已拉片素材 {len(comparable)}/{pulled}"
            )
        ),
        "note": (
            "模型断点秒数 = 拉片 breakPoint 阶段按决策阶梯落到千川锚点（停下 2s / 看懂 3s / 有关 5s / "
            "值得·可信·划算 10s / 下单 均播 / 不后悔 时长）；实际掉点 = 以 2 秒播放率（已停留人群）为基线，"
            "留存跌到基线一半的秒数（相邻 2/3/5/10 秒锚点之间线性插值，短素材用完播兜底）；"
            f"一致 = |实际掉点 − 模型断点| ≤ {BREAK_POINT_TOLERANCE_SEC:.0f} 秒，落差为正表示实际掉得比模型判断晚。"
        ),
    }
