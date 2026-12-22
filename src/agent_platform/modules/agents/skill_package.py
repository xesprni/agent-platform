"""有界Skill文本包：统一路径、UTF-8体积与稳定顺序，不读写宿主文件。

根SKILL.md仍由content唯一表示；附属文件随同一MySQL修订固定。此模块没有
数据库或SDK依赖，保存和运行投影共享校验，不执行脚本或自动改写引用。
"""

import unicodedata
from dataclasses import dataclass
from typing import Final

from pydantic import ConfigDict, Field, TypeAdapter, ValidationError, field_validator

from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json


class SkillPackageLimits:
    """额度按UTF-8字节计算；整体运行仍遵守更外层快照和状态预算。"""

    ROOT: Final = "SKILL.md"
    MAX_FILES: Final = 64
    MAX_ROOT_CHARACTERS: Final = 64000
    MAX_FILE_BYTES: Final = 256000
    MAX_PACKAGE_BYTES: Final = 512 * 1024
    MAX_PATH_CHARACTERS: Final = 240
    MAX_SEGMENT_CHARACTERS: Final = 64
    MAX_DEPTH: Final = 8


def _utf8_size(value: str) -> int:
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise ValueError("文件内容必须是有效UTF-8文本，不能含未配对代理字符") from error


def normalize_skill_path(path: str) -> str:
    """NFC规范化后校验相对文件路径；保留正文，不使用宿主路径容错规则。"""
    normalized = unicodedata.normalize("NFC", path)
    parts = normalized.split("/")
    if (
        not normalized
        or normalized != normalized.strip()
        or normalized.startswith("/")
        or any(character in normalized for character in ("\\", ":", "%"))
        or any(unicodedata.category(character) == "Cc" for character in normalized)
        or len(normalized) > SkillPackageLimits.MAX_PATH_CHARACTERS
        or len(parts) > SkillPackageLimits.MAX_DEPTH
        or any(not part or part in {".", ".."} or len(part) > SkillPackageLimits.MAX_SEGMENT_CHARACTERS for part in parts)
    ):
        raise ValueError("文件路径须为最多240字符、8层且无点段/编码/控制字符的相对路径")
    if any(part.casefold() == SkillPackageLimits.ROOT.casefold() for part in parts):
        raise ValueError("SKILL.md是固定入口，不能创建同名附属文件或目录")
    return normalized


class SkillTextFile(StrictModel):
    """不可变附属文本；输入验证与内部包值使用同一字段和路径契约。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    path: str = Field(min_length=1, max_length=SkillPackageLimits.MAX_PATH_CHARACTERS)
    content: str = Field(max_length=SkillPackageLimits.MAX_FILE_BYTES)

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        return normalize_skill_path(value)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        if _utf8_size(value) > SkillPackageLimits.MAX_FILE_BYTES:
            raise ValueError("单文件最多256000个UTF-8字节")
        return value


@dataclass(frozen=True, kw_only=True)
class SkillPackage:
    """一个不可变内容包；附属集合为tuple，创建时校验并排序，不变更旧修订。"""

    content: str
    files: tuple[SkillTextFile, ...]

    @classmethod
    def create(cls, content: str, files: tuple[SkillTextFile, ...] = ()) -> "SkillPackage":
        """校验根、重名/前缀冲突和规范JSON体积；失败不会修改调用方数据。"""
        if not content or len(content) > SkillPackageLimits.MAX_ROOT_CHARACTERS:
            raise DomainError("SKILL_PACKAGE_INVALID", "SKILL.md必须非空且最多64000个字符")
        try:
            if _utf8_size(content) > SkillPackageLimits.MAX_FILE_BYTES:
                raise ValueError("SKILL.md最多256000个UTF-8字节")
        except ValueError as error:
            raise DomainError("SKILL_PACKAGE_INVALID", str(error)) from error
        if len(files) + 1 > SkillPackageLimits.MAX_FILES:
            raise DomainError("SKILL_PACKAGE_INVALID", "每个技能最多64个文件（含SKILL.md）")
        paths: set[str] = set()
        for file in files:
            folded = file.path.casefold()
            if folded in paths or any(folded.startswith(other + "/") or other.startswith(folded + "/") for other in paths):
                raise DomainError("SKILL_PACKAGE_INVALID", f"文件路径重名或与目录冲突：{file.path}")
            paths.add(folded)
        package = cls(content=content, files=tuple(sorted(files, key=lambda file: file.path)))
        if package.total_bytes > SkillPackageLimits.MAX_PACKAGE_BYTES:
            raise DomainError("SKILL_PACKAGE_TOO_LARGE", "技能包规范JSON不能超过512KiB", 413)
        return package

    @classmethod
    def from_config(cls, config: JsonObject) -> "SkillPackage":
        """读取精确版本；缺files是原单文件包，错误字段不会静默变成空附件。"""
        content = config.get("content")
        if not isinstance(content, str):
            raise DomainError("SKILL_PACKAGE_INVALID", "技能固定版本缺少入口正文")
        try:
            files = TypeAdapter(list[SkillTextFile]).validate_python(config.get("files", []))
        except ValidationError as error:
            message = error.errors(include_input=False)[0]["msg"]
            raise DomainError("SKILL_PACKAGE_INVALID", f"技能附属文件无效：{message}") from error
        return cls.create(content, tuple(files))

    def to_config(self) -> JsonObject:
        """返回新JSON副本，顺序稳定；内容换行和空白保持原样。"""
        return {"content": self.content, "files": [file.model_dump(mode="json") for file in self.files]}

    @property
    def file_count(self) -> int:
        return len(self.files) + 1

    @property
    def total_bytes(self) -> int:
        return _utf8_size(canonical_json(self.to_config()))
