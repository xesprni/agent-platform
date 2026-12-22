"""v4 Skill 的固定运行视图：安全名称、稳定来源目录和明确展示顺序。

原资产正文/摘要不变；只有缺 frontmatter 的运行视图添加固定头部。此模块
不执行 Skill 内容、不授予工具权限，也不复制 SDK 的目录发现实现。
"""

from dataclasses import dataclass
from math import isfinite
from typing import Final

import yaml
from yaml.tokens import (
    AliasToken,
    AnchorToken,
    BlockEndToken,
    BlockMappingStartToken,
    BlockSequenceStartToken,
    FlowMappingEndToken,
    FlowMappingStartToken,
    FlowSequenceEndToken,
    FlowSequenceStartToken,
)

from agent_platform.modules.agents.skill_package import SkillPackage
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError


class SkillLimits:
    """正文与 YAML 解析规模独立受限，不允许别名展开或递归容器。"""

    NAME_LENGTH: Final = 64
    DESCRIPTION_LENGTH: Final = 1024
    HEADER_BYTES: Final = 8192
    HEADER_TOKENS: Final = 512
    HEADER_DEPTH: Final = 12
    CONTENT_BYTES: Final = 256000


@dataclass(frozen=True, kw_only=True)
class PresentedSkillFile:
    """运行根目录内的固定文件；绝对路径只由受控计划装配，不接收用户连接路径。"""

    path: str
    content: str


@dataclass(frozen=True, kw_only=True)
class PresentedSkill:
    """单个固定正文的运行投影，source 下恰好一个 SDK 可发现子目录。"""

    asset_id: str
    runtime_name: str
    source: str
    files: tuple[PresentedSkillFile, ...]

    @property
    def path(self) -> str:
        return self.files[0].path

    @property
    def content(self) -> str:
        return self.files[0].content


@dataclass(frozen=True, kw_only=True)
class SkillPresentationPlan:
    """有序来源和内容的不可变装配值；只有新轮次才清除旧发现缓存。"""

    skills: tuple[PresentedSkill, ...]

    @property
    def sources(self) -> list[str]:
        return [item.source for item in self.skills]

    @classmethod
    def create(cls, snapshots: list[JsonObject]) -> "SkillPresentationPlan":
        """拒绝不安全路径/名称和 SDK 会静默覆盖的同名项，不修改传入快照。"""
        skills: list[PresentedSkill] = []
        names: set[str] = set()
        identifiers: set[str] = set()
        for snapshot in snapshots:
            identifier, content = snapshot.get("id"), snapshot.get("content")
            if (
                not isinstance(identifier, str)
                or not cls._safe_name(identifier)
                or not isinstance(content, str)
            ):
                raise DomainError("AGENT_SKILL_INVALID", "Skill 固定标识或正文无效")
            package = SkillPackage.from_config(snapshot)
            if content.startswith("---"):
                name = cls._frontmatter_name(content)
            else:
                name = f"skill-{identifier}"
                content = f"---\nname: {name}\ndescription: 受管理的风控分析技能\n---\n{content}"
            if not cls._safe_name(name):
                raise DomainError(
                    "AGENT_SKILL_INVALID", "Skill name 必须为安全的小写名称并符合 SDK 规范"
                )
            if name in names or identifier in identifiers:
                raise DomainError("AGENT_SKILL_DUPLICATE", "启用的 Skill 标识或运行名称重复")
            names.add(name)
            identifiers.add(identifier)
            source = f"/skills/{identifier}/"
            skills.append(
                PresentedSkill(
                    asset_id=identifier,
                    runtime_name=name,
                    source=source,
                    files=(PresentedSkillFile(path=f"{source}{name}/SKILL.md", content=content),
                        *(PresentedSkillFile(path=f"{source}{name}/{file.path}", content=file.content) for file in package.files)),
                )
            )
        return cls(skills=tuple(skills))

    @staticmethod
    def _safe_name(name: str) -> bool:
        return (
            0 < len(name) <= SkillLimits.NAME_LENGTH
            and not name.startswith("-")
            and not name.endswith("-")
            and "--" not in name
            and all(
                character == "-"
                or character.isdigit()
                or (character.isalpha() and character.islower())
                for character in name
            )
        )

    @staticmethod
    def _frontmatter_name(content: str) -> str:
        """先扫描有界 token/深度并禁用 YAML 别名，再用 SafeLoader 解析纯数据。"""
        lines = content.splitlines()
        if not lines or lines[0] != "---" or "---" not in lines[1:]:
            raise DomainError("AGENT_SKILL_INVALID", "Skill frontmatter 缺少完整分隔行")
        header = "\n".join(lines[1 : lines.index("---", 1)])
        if len(header.encode()) > SkillLimits.HEADER_BYTES:
            raise DomainError("AGENT_SKILL_INVALID", "Skill frontmatter 超过上限")
        starts = (
            BlockMappingStartToken,
            BlockSequenceStartToken,
            FlowMappingStartToken,
            FlowSequenceStartToken,
        )
        ends = (BlockEndToken, FlowMappingEndToken, FlowSequenceEndToken)
        try:
            depth = 0
            for count, token in enumerate(yaml.scan(header), 1):
                depth += int(isinstance(token, starts)) - int(isinstance(token, ends))
                if (
                    isinstance(token, (AliasToken, AnchorToken))
                    or count > SkillLimits.HEADER_TOKENS
                    or depth > SkillLimits.HEADER_DEPTH
                ):
                    raise DomainError(
                        "AGENT_SKILL_INVALID", "Skill frontmatter 不允许别名或超限结构"
                    )
            value = yaml.safe_load(header)
        except yaml.YAMLError as error:
            raise DomainError("AGENT_SKILL_INVALID", "Skill frontmatter 无法安全解析") from error
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("name"), str)
            or not isinstance(value.get("description"), str)
            or not value["description"].strip()
        ):
            raise DomainError(
                "AGENT_SKILL_INVALID", "Skill frontmatter 需要字符串 name 和非空 description"
            )
        if len(value["description"]) > SkillLimits.DESCRIPTION_LENGTH:
            raise DomainError("AGENT_SKILL_INVALID", "Skill description 超过 SDK 允许长度")
        pending = [value]
        while pending:
            item = pending.pop()
            if isinstance(item, dict):
                if not all(isinstance(key, str) for key in item):
                    raise DomainError("AGENT_SKILL_INVALID", "Skill frontmatter 只允许字符串键")
                pending.extend(item.values())
            elif isinstance(item, list):
                pending.extend(item)
            elif (isinstance(item, float) and not isfinite(item)) or (
                item is not None and not isinstance(item, (str, int, float, bool))
            ):
                raise DomainError("AGENT_SKILL_INVALID", "Skill frontmatter 包含非 JSON 标量")
        return str(value["name"])
