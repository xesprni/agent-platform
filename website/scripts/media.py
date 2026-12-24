"""完整解码官网实录，校对清单、无损首帧、循环边界与发布副本。"""

from __future__ import annotations

from collections.abc import Iterator
import hashlib
import json
from filecmp import cmp
from pathlib import Path
from typing import Final, TypedDict

from PIL import Image, ImageSequence


class Media:
    """本机实录规格。相同采样画面合并后，保留实际展示时长。"""

    ROOT: Final = Path(__file__).resolve().parent.parent
    IDS: Final = {"report", "team", "knowledge", "connect", "update"}
    SIZES: Final = {"desktop": (2880, 1920), "mobile": (780, 1688)}
    THEMES: Final = {"light", "dark"}
    MIN_FRAMES: Final = 24
    MIN_MS: Final = 3000
    MAX_MS: Final = 121000
    MAX_FRAME_MS: Final = 3000
    MAX_BYTES: Final = 8 * 1024 * 1024


class Recording(TypedDict):
    """配对文件名和实际像素尺寸。"""

    poster: str
    animation: str
    width: int
    height: int


def require(condition: bool, message: str) -> None:
    """使用显式异常，优化模式不得跳过失败条件。"""
    if not condition:
        raise ValueError(message)


def blocks(data: bytes, offset: int) -> Iterator[tuple[bytes, bytes]]:
    """逐块检查 RIFF 的长度和偶数字节对齐，忽略与图像无关的元数据。"""
    while offset < len(data):
        require(offset + 8 <= len(data), "块头不完整")
        tag = data[offset:offset + 4]
        length = int.from_bytes(data[offset + 4:offset + 8], "little")
        end = offset + 8 + length
        require(end <= len(data), "块数据越界")
        yield tag, data[offset + 8:end]
        offset = end + length % 2
    require(offset == len(data), "块边界未对齐")


def lossless(path: Path, count: int) -> None:
    """静态图与每一帧的图像块必须是 VP8L，不能只凭编码参数判断质量。"""
    data = path.read_bytes()
    require(data[:4] == b"RIFF" and data[8:12] == b"WEBP", f"容器异常 {path.name}")
    require(int.from_bytes(data[4:8], "little") + 8 == len(data), f"长度异常 {path.name}")
    decoded = 0
    for tag, content in blocks(data, 12):
        if tag == b"ANMF":
            require(count > 1 and len(content) > 16, f"动图帧异常 {path.name}")
            kinds = [kind for kind, _ in blocks(content, 16) if kind in (b"VP8 ", b"VP8L")]
            require(kinds == [b"VP8L"], f"非无损帧 {path.name}")
            decoded += 1
        elif tag in (b"VP8 ", b"VP8L"):
            require(count == 1 and tag == b"VP8L", f"非无损首帧 {path.name}")
            decoded += 1
    require(decoded == count, f"帧块数量不一致 {path.name}")


def check_file(name: str, registered: dict[str, str], root: Path) -> Path:
    """名称已按场景限定，逐字节比对构建副本，不允许别名或重复文件。"""
    source = root / "public/demos" / name
    built = root / "dist/demos" / name
    for path in (source, built):
        require(path.is_file() and path.resolve() == path, f"缺少文件或路径越界 {path}")
        require(0 < path.stat().st_size <= Media.MAX_BYTES, f"文件大小异常 {path}")
    require(cmp(source, built, shallow=False), f"构建副本不一致 {name}")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    require(name not in registered and digest not in registered.values(), f"素材重复 {name}")
    registered[name] = digest
    return source


def verify_pair(clip: Recording, name: str, registered: dict[str, str], *, root: Path = Media.ROOT) -> None:
    """逐帧验收，静帧和动图首尾必须像素完全一致，且中间存在真实变化。"""
    require(set(clip) == set(Recording.__annotations__), f"清单字段异常 {name}")
    require(clip["poster"] == f"{name}.webp" and clip["animation"] == f"{name}-loop.webp",
            f"素材配对错误 {name}")
    still = check_file(clip["poster"], registered, root)
    loop = check_file(clip["animation"], registered, root)
    size = (clip["width"], clip["height"])
    with Image.open(still, formats=["WEBP"]) as cover:
        require(cover.size == size and not cover.is_animated, f"首帧尺寸或格式异常 {name}")
        lossless(still, 1)
        pixels = cover.convert("RGBA").tobytes()
    with Image.open(loop, formats=["WEBP"]) as image:
        require(image.size == size and image.is_animated and image.info.get("loop") == 0,
                f"尺寸或无限循环设置异常 {name}")
        require(image.n_frames >= Media.MIN_FRAMES, f"帧数不足 {name}")
        lossless(loop, image.n_frames)
        elapsed = 0
        changes = 0
        last = pixels
        for index, frame in enumerate(ImageSequence.Iterator(image)):
            frame.load()
            duration = frame.info["duration"]
            require(0 < duration <= Media.MAX_FRAME_MS, f"第 {index} 帧停留异常 {name}")
            elapsed += duration
            current = frame.convert("RGBA").tobytes()
            if index == 0:
                require(current == pixels, f"首帧不匹配 {name}")
            if current != last:
                changes += 1
            last = current
        require(index + 1 == image.n_frames and changes >= Media.MIN_FRAMES - 1,
                f"解码不完整或画面变化不足 {name}")
        require(last == pixels, f"循环首尾不一致 {name}")
        require(Media.MIN_MS <= elapsed <= Media.MAX_MS, f"时长异常 {name}")
        print(name, size, image.n_frames, "帧", elapsed, "毫秒", "首尾与静帧一致",
              "无损 VP8L，动图与静帧字节", loop.stat().st_size, still.stat().st_size)


def validate() -> None:
    """读取唯一业务清单，强制覆盖五场景、双端型、双主题和全部发布文件。"""
    package = json.loads((Media.ROOT / "package.json").read_text(encoding="utf-8"))
    catalog = json.loads((Media.ROOT / "src/features/demos/catalog.json").read_text(encoding="utf-8"))
    require(package["version"] == catalog["version"] == "1.0.1", "版本不一致")
    scenes = catalog["scenes"]
    require(len(scenes) == len(Media.IDS) and {s["id"] for s in scenes} == Media.IDS, "场景有误")
    registered: dict[str, str] = {}
    for scene in scenes:
        require(len(scene["steps"]) == 4 and all(
            all(step[key].strip() for key in ("label", "detail", "page", "path"))
            for step in scene["steps"]), "流程需要四个完整操作步骤")
        require(set(scene["recordings"]) == set(Media.SIZES), "端型不完整")
        for device, variants in scene["recordings"].items():
            require(set(variants) == Media.THEMES, "主题不完整")
            for theme, clip in variants.items():
                name = f"{scene['id']}-{device}-{theme}"
                size = (clip["width"], clip["height"])
                require(all(type(n) is int for n in size) and size == Media.SIZES[device],
                        f"清单尺寸异常 {name}")
                verify_pair(clip, name, registered)
    for directory in ("public", "dist"):
        folder = Media.ROOT / directory / "demos"
        require(not folder.is_symlink(), "素材目录不能为符号链接")
        require({entry.name for entry in folder.iterdir()} == set(registered),
                f"{directory} 内有未登记或缺少的媒体")
    print(f"已验证 {len(scenes)} 个场景，{len(registered) // 2} 组，{len(registered)} 个文件。")


if __name__ == "__main__":
    validate()
