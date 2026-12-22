"""显式初始化本地RS256密钥文件；不连接数据库、不覆盖已有文件、不输出私钥。"""

import argparse
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def initialize_key(private_file: Path, public_file: Path) -> None:
    """文件必须位于现有受控目录；私钥以O_EXCL和0600原子创建。"""
    if private_file.exists() or public_file.exists() or private_file == public_file:
        raise ValueError("目标密钥文件必须不存在，且不能使用相同路径")
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    with os.fdopen(
        os.open(private_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as handle:
        handle.write(private)
    with os.fdopen(
        os.open(public_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "wb"
    ) as handle:
        handle.write(public)


def main() -> None:
    """仅打印完成状态；配置通过AGENT_PLATFORM_JWT_PRIVATE_KEY_FILE及PUBLIC_KEY_FILE传入。"""
    parser = argparse.ArgumentParser(description="创建受控RS256签名密钥，不输出秘密")
    parser.add_argument("--private-file", type=Path, required=True)
    parser.add_argument("--public-file", type=Path, required=True)
    args = parser.parse_args()
    initialize_key(args.private_file, args.public_file)
    print("RS256密钥文件已创建；请将路径写入受控部署配置。")


if __name__ == "__main__":
    main()
