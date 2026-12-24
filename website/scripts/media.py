"""检查录屏清单、源文件和构建副本。四个场景必须覆盖双端和明暗主题，不能残留未登记素材。"""

from __future__ import annotations

import json
import math
import re
import subprocess
from filecmp import cmp
from fractions import Fraction
from pathlib import Path
from typing import TypedDict

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "src/features/demos/catalog.json"
IDS = {"report", "team", "knowledge", "update"}


class Clip(TypedDict):
    """清单内文件均使用相对路径，时间点单位为秒。"""

    src: str
    poster: str
    width: int
    height: int
    starts: list[float]


def require(condition: bool, message: str) -> None:
    """显式校验，Python 的优化模式也必须报错。"""
    if not condition:
        raise ValueError(message)


def check_file(name: str, registered: set[str]) -> Path:
    """只接受 demos 下的本地文件，防止检查或发布到目录以外。"""
    require(isinstance(name, str) and bool(re.fullmatch(
        r"[a-zA-Z0-9_-]+\.[a-z0-9]+", name)), f"文件名不合法 {name}")
    for dirname in ("public", "dist"):
        path = ROOT / dirname / "demos" / name
        require(path.is_file() and path.resolve() == path and path.stat().st_size > 0,
                f"缺少文件或路径越界 {path}")
    source = ROOT / "public/demos" / name
    require(cmp(source, ROOT / "dist/demos" / name, shallow=False), f"构建副本不一致 {name}")
    require(name not in registered, f"不同场景和视图须独立录制 {name}")
    registered.add(name)
    return source


def verify_clip(clip: Clip, count: int, registered: set[str]) -> None:
    """验证静音视频的解码、尺寸、章节范围，以及匹配的封面与可选动图。"""
    from PIL import Image

    require(set(clip) in (set(Clip.__annotations__), set(Clip.__annotations__) | {"animation"}),
            "录屏字段不完整或有未知字段")
    video = check_file(clip["src"], registered)
    require(video.suffix in {".mp4", ".webm"}, "需要 MP4 或 WebM")
    dimensions = (clip["width"], clip["height"])
    require(all(type(value) is int and value > 0 for value in dimensions), "尺寸应为正整数")
    metadata = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)
    ], timeout=30))
    streams = metadata["streams"]
    require(len(streams) == 1 and streams[0]["codec_type"] == "video", "只接受单条静音视频轨道")
    require((streams[0]["width"], streams[0]["height"]) == dimensions, "视频尺寸与清单不符")
    require(10 <= Fraction(streams[0]["avg_frame_rate"]) <= 15, "录屏应为 10 至 15 帧每秒")
    seconds = float(metadata["format"]["duration"])
    times = clip["starts"]
    require(math.isfinite(seconds) and len(times) == count and times[0] == 0 and
            all(type(value) in (int, float) and 0 <= value < seconds for value in times)
            and all(a < b for a, b in zip(times, times[1:])), "章节与步骤数量或时长不符")
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(video), "-f", "null", "-"],
                   check=True, timeout=240)
    for key in ("poster", "animation"):
        if key not in clip:
            continue
        path = check_file(clip[key], registered)
        animated = key == "animation"
        extensions = {".gif", ".webp"} if animated else {".png", ".jpg", ".jpeg", ".webp"}
        require(path.suffix in extensions, f"图片格式错误 {path.name}")
        with Image.open(path) as image:
            require(image.size == dimensions and (getattr(image, "n_frames", 1) > 1) == animated,
                    f"图片尺寸或帧数不符 {path.name}")
            for index in range(getattr(image, "n_frames", 1)):
                image.seek(index)
                image.load()
    print(video.name, dimensions, seconds, "秒")


def validate() -> None:
    """校对版本、四个固定场景、端型、明暗两个主题和每个实际文件。"""
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    require(package["version"] == catalog["version"] == "1.0.1", "版本不一致")
    scenes = catalog["scenes"]
    require(len(scenes) == len(IDS) and {item["id"] for item in scenes} == IDS, "场景数量或标识有误")
    registered: set[str] = set()
    slots = 0
    for scene in scenes:
        require(len(scene["steps"]) == 4, "流程需要四步")
        for device, variants in scene["recordings"].items():
            require(device in {"desktop", "mobile"}, "端型不合法")
            for theme, clip in variants.items():
                require(theme in {"light", "dark"}, "主题不合法")
                verify_clip(clip, len(scene["steps"]), registered)
                slots += 1
    require(slots == len(IDS) * 2 * 2, "四个场景必须完整覆盖桌面、移动与明暗主题")
    for directory in ("public", "dist"):
        folder = ROOT / directory / "demos"
        require(not folder.is_symlink(), "录屏目录不能为符号链接")
        require({entry.name for entry in folder.glob("*")} == registered,
                f"{directory} 内有未登记或缺少的媒体")
    print(f"已验证 {len(scenes)} 个场景，{slots} 个录屏组合，{len(registered)} 个文件。")


if __name__ == "__main__":
    validate()
