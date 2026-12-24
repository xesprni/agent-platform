"""离线生成 Ed25519 密钥、签名并自验清单。私钥文件不覆盖、不打印、不部署到 API。"""

import argparse
import base64
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agent_platform.modules.updates.contracts import Release, ReleaseLimits, SignedRelease


def sign(release: Release, key: Ed25519PrivateKey) -> SignedRelease:
    """对规范化正文签名，返回与两端读取契约一致的对象。"""
    release.require_fresh()
    return SignedRelease(
        release=release, signature=base64.b64encode(key.sign(release.canonical())).decode()
    )


def main() -> None:
    """首次 --generate-key，仅输出公钥。发布时从受保护文件读私钥。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--generate-key", action="store_true")
    parser.add_argument("--release", type=Path)
    parser.add_argument("--prefix", action="append")
    parser.add_argument("--output", type=Path, default=Path("manifest.json"))
    args = parser.parse_args()
    if args.generate_key:
        key = Ed25519PrivateKey.generate()
        with os.fdopen(
            os.open(args.key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
        ) as stream:
            stream.write(key.private_bytes_raw())
        print(base64.b64encode(key.public_key().public_bytes_raw()).decode())
        return
    if not args.release or not args.prefix:
        parser.error("签名需要 --release 和 --prefix")
    if args.key.is_symlink() or not args.key.is_file() or args.key.stat().st_mode & 0o077:
        parser.error("要求仅本人可读的普通私钥文件")
    key = Ed25519PrivateKey.from_private_bytes(args.key.read_bytes())
    release = Release.model_validate_json(args.release.read_bytes())
    signed = sign(release, key)
    signed.verify(
        base64.b64encode(key.public_key().public_bytes_raw()).decode(),
        tuple(args.prefix),
        release.version,
    )
    body = signed.model_dump_json().encode()
    if len(body) > ReleaseLimits.BYTES:
        parser.error("签名清单超过 64 KiB")
    with args.output.open("xb") as stream:
        stream.write(body)


if __name__ == "__main__":
    main()
