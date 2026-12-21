#!/usr/bin/env python3
"""Upload one archive object to the R2 bucket over the S3 API.

Why this exists
---------------
``wrangler r2 object put`` refuses any file larger than 300 MiB:

    ✘ [ERROR] Error: Wrangler only supports uploading files up to 300 MiB in size
      daily/2026-12-20/images.tar.gz is 308 MiB in size

The image bundle crossed that line on 2026-12-20 (675 files, 322,886,011 bytes
before compression). The database and the manifest kept landing in the bucket,
so the archive looked healthy from the outside while every day's images were
silently missing.

R2's S3 endpoint has no equivalent ceiling: a single PUT accepts up to 5 GiB and
multipart uploads go far beyond that. boto3 switches to multipart on its own
above the threshold configured here, then this script HEADs the object and
compares sizes, because "wrangler exited 0" was never the same thing as "the
bytes are in the bucket".

Exit codes
----------
0  the object is in the bucket and its size matches the local file
2  the upload failed, or the size did not match — treat as a real failure
3  the S3 credentials are absent — the caller should fall back to wrangler

Exit 3 keeps a repo without the S3 secrets working exactly as before: the
database and manifest are small enough for wrangler, and only the 300 MiB
ceiling is lost. The daily.yml step falls back on 3 and fails on anything else.

Environment
-----------
  R2_ACCOUNT_ID       required  secrets.CLOUDFLARE_ACCOUNT_ID
  R2_ACCESS_KEY_ID    required  R2 API token's Access Key ID
  R2_SECRET_ACCESS_KEY required R2 API token's Secret Access Key

The two R2_* values come from Cloudflare dashboard → R2 → Manage R2 API Tokens,
not from the wrangler API token: wrangler authenticates with a Cloudflare API
token, while the S3 endpoint authenticates with an access key pair.
"""

from __future__ import annotations

import argparse
import os
import sys

MISSING_CREDENTIALS = 3
UPLOAD_FAILED = 2

# 64 MiB sits above R2's 5 MiB minimum part size with room to spare and keeps a
# 320 MiB bundle at five parts instead of sixty.
PART_SIZE = 64 * 1024 * 1024


def endpoint_for(account_id: str) -> str:
    return f"https://{account_id.strip()}.r2.cloudflarestorage.com"


def credentials_from_env(env: dict[str, str] | None = None) -> tuple[str, str] | None:
    """(access_key, secret_key) or None when either half is missing."""
    values = os.environ if env is None else env
    access = (values.get("R2_ACCESS_KEY_ID") or "").strip()
    secret = (values.get("R2_SECRET_ACCESS_KEY") or "").strip()
    if not access or not secret:
        return None
    return access, secret


def account_id_from_env(env: dict[str, str] | None = None) -> str:
    values = os.environ if env is None else env
    return (
        (values.get("R2_ACCOUNT_ID") or "").strip()
        or (values.get("CLOUDFLARE_ACCOUNT_ID") or "").strip()
    )


def normalise_key(key: str) -> str:
    """Bucket object keys have no leading slash, and an empty key is a bug."""
    cleaned = (key or "").strip().lstrip("/")
    if not cleaned:
        raise ValueError("object key is empty")
    return cleaned


def make_client(account_id: str, access_key: str, secret_key: str):
    """A boto3 S3 client pointed at R2.

    Imported here rather than at module level so the unit tests — and any run
    where the credentials are absent — never need boto3 installed.
    """
    import boto3
    from boto3.s3.transfer import TransferConfig
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=endpoint_for(account_id),
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        # R2 ignores the region but botocore insists on one; "auto" is what
        # Cloudflare's own examples use.
        region_name="auto",
        config=Config(
            retries={"max_attempts": 5, "mode": "standard"},
            signature_version="s3v4",
        ),
    ), TransferConfig(
        multipart_threshold=PART_SIZE,
        multipart_chunksize=PART_SIZE,
    )


def upload(client, bucket: str, key: str, path: str, content_type: str,
           transfer_config=None) -> int:
    """Upload and confirm the stored size. Returns the byte count."""
    size = os.path.getsize(path)
    kwargs = {
        "Filename": path,
        "Bucket": bucket,
        "Key": key,
        "ExtraArgs": {"ContentType": content_type},
    }
    if transfer_config is not None:
        kwargs["Config"] = transfer_config
    client.upload_file(**kwargs)

    head = client.head_object(Bucket=bucket, Key=key)
    stored = int(head.get("ContentLength", -1))
    if stored != size:
        raise RuntimeError(
            f"size mismatch for {bucket}/{key}: uploaded {size} bytes, "
            f"bucket reports {stored}"
        )
    return size


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--file", required=True)
    parser.add_argument("--content-type", default="application/octet-stream")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, client_factory=make_client,
         env: dict[str, str] | None = None) -> int:
    args = parse_args(argv)

    creds = credentials_from_env(env)
    if creds is None:
        print(
            "::warning::R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY 未配置，"
            "回退到 wrangler 上传（300 MiB 上限仍然生效）",
            flush=True,
        )
        return MISSING_CREDENTIALS

    account_id = account_id_from_env(env)
    if not account_id:
        print("::warning::缺少 CLOUDFLARE_ACCOUNT_ID，无法确定 R2 S3 端点", flush=True)
        return MISSING_CREDENTIALS

    try:
        key = normalise_key(args.key)
    except ValueError as exc:
        print(f"::error::{exc}", flush=True)
        return UPLOAD_FAILED

    try:
        client, transfer_config = client_factory(account_id, *creds)
    except ImportError as exc:
        # boto3 is installed by the workflow step, but a failed install must
        # degrade to the wrangler fallback rather than fail the archive: the
        # database and manifest are small enough for wrangler, and losing them
        # as well would be worse than losing the images.
        print(
            f"::warning::boto3 不可用（{exc}），回退到 wrangler 上传"
            "（300 MiB 上限仍然生效）",
            flush=True,
        )
        return MISSING_CREDENTIALS

    try:
        size = upload(
            client,
            args.bucket,
            key,
            args.file,
            args.content_type,
            transfer_config,
        )
    except Exception as exc:  # noqa: BLE001 - any failure must be reported, not raised
        print(f"::error::{type(exc).__name__}: {exc}", flush=True)
        return UPLOAD_FAILED

    mib = size / (1024 * 1024)
    print(
        f"上传完成：{args.bucket}/{key} {size} B ({mib:.1f} MiB) "
        f"content-type={args.content_type}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
