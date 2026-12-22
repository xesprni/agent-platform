"""把显式本地指标JSONL汇总为有限JSON与中文Markdown，不查询数据库或运行网络调用。"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from agent_platform.shared.observability.export import ExportLimits, SnapshotMerger


def build_report(source: Path, destination: Path) -> None:
    """拒绝覆盖输出，最多20MiB输入，输入非法时只报告安全原因。"""
    if source.stat().st_size > ExportLimits.MAX_INPUT_BYTES:
        raise ValueError("指标输入超过20MiB")
    if destination.exists():
        raise ValueError("报告目录已存在，拒绝覆盖")
    merger = SnapshotMerger()
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        while raw := stream.readline(65538):
            if len(raw) > 65537:
                raise ValueError("指标行超过64KiB")
            digest.update(raw)
            try:
                line = raw.decode("utf-8").rstrip("\r\n")
            except UnicodeDecodeError:
                raise ValueError("指标输入不是有效UTF-8") from None
            merger.consume(line)
    report = merger.report()
    destination.mkdir(parents=True, exist_ok=False)
    document = {"input_sha256": digest.hexdigest(), "report": report.model_dump(mode="json")}
    (destination / "report.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    )
    lines = [
        "# 进程遥测离线报告",
        "",
        "仅覆盖输入日志中的进程，累计计数取各进程最新快照；不是集群总量，也不是24小时增量。",
        f"实例数：{report.instances}；不完整快照：{report.incomplete_snapshots}；拒绝输入：{report.rejected_inputs}。",
        f"输入SHA256：`{digest.hexdigest()}`",
        "",
        "| 指标 | 覆盖 |",
        "| --- | --- |",
        *[f"| {entry.name} | {entry.status} |" for entry in report.coverage],
        "",
        "具体计数/直方图桶/逐进程gauge见report.json；未接入和缺测不解释为0，未从桶估算精确分位。",
        "",
    ]
    (destination / "report.md").write_text("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description="有界进程指标JSONL离线报告")
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        build_report(args.source, args.destination)
    except (OSError, ValueError):
        parser.exit(2, "无法生成指标报告：检查输入格式/限额、文件权限及输出目录是否已存在。\n")


if __name__ == "__main__":
    main()
