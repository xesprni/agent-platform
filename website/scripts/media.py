"""解码所有 WebP 帧并抽取操作前、交接中和结束画面，证据不参与构建。"""

import json
from pathlib import Path
from typing import TypedDict

from PIL import Image

EVIDENCE = Path(".evidence/media")
SAMPLES = {
    "report": (1150, 3650, 6900, 11200, 14100),
    "team": (800, 3300, 6500, 9700, 14000),
    "update": (1500, 4500, 7800, 12200, 14900, 17400),
}


class Media(TypedDict):
    """一段动图的实际解码结果，长度与帧时长均为毫秒。"""

    file: str
    size: tuple[int, int]
    frames: int
    duration_ms: int
    bytes: int
    loop: int


def inspect(scene: str, mobile: bool) -> Media:
    """逐帧检查解码、循环与累计时长，并验证构建产物和源文件一致。"""
    suffix = "-mobile" if mobile else ""
    path = Path("public/demos") / f"{scene}{suffix}.webp"
    assert path.read_bytes() == (Path("dist/demos") / path.name).read_bytes()
    position = 0
    pending = set(SAMPLES[scene])
    with Image.open(path) as image:
        assert image.size == ((720, 840) if mobile else (1728, 832))
        assert image.is_animated and image.n_frames > 1 and image.info["loop"] == 0
        for index in range(image.n_frames):
            image.seek(index)
            image.load()
            duration = image.info["duration"]
            assert duration > 0 and image.info["timestamp"] == position
            for moment in pending.copy():
                if position <= moment < position + duration:
                    image.save(EVIDENCE / f"{path.stem}-{moment}.png")
                    pending.remove(moment)
            position += duration
        assert not pending and position == (18000 if scene == "update" else 15000)
        return Media(
            file=str(path),
            size=image.size,
            frames=image.n_frames,
            duration_ms=position,
            bytes=path.stat().st_size,
            loop=image.info["loop"],
        )


if __name__ == "__main__":
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    results = [inspect(name, phone) for name in SAMPLES for phone in (False, True)]
    report = json.dumps(results, ensure_ascii=False, indent=2)
    (EVIDENCE / "metadata.json").write_text(report, encoding="utf-8")
    print(report)
