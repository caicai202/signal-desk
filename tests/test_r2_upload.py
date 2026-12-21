"""The S3 upload path for the daily R2 archive (scripts/upload_r2.py).

The reason this file exists is a failure that looked like success: on
2026-12-20 the image bundle reached 308 MiB, wrangler refused it, the step was
`continue-on-error`, and the run stayed green while every day's images stopped
being archived. So these tests care most about the two things that would let
that happen again unnoticed:

* a wrong exit code — 2 must mean "failed", 3 must mean "no credentials, fall
  back", because daily.yml branches on exactly those two values;
* an upload that returns before the bytes are actually in the bucket, which is
  why the size check is asserted rather than assumed.
"""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("upload_r2", ROOT / "scripts" / "upload_r2.py")
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


class FakeS3:
    """Records calls; reports a configurable stored size on HEAD."""

    def __init__(self, stored_size=None, upload_exc=None, head_exc=None):
        self.stored_size = stored_size
        self.upload_exc = upload_exc
        self.head_exc = head_exc
        self.uploads: list[dict] = []
        self.heads: list[tuple] = []

    def upload_file(self, **kwargs):
        if self.upload_exc:
            raise self.upload_exc
        self.uploads.append(kwargs)
        if self.stored_size is None:
            self.stored_size = os.path.getsize(kwargs["Filename"])

    def head_object(self, Bucket, Key):  # noqa: N803 - boto3 keyword names
        self.heads.append((Bucket, Key))
        if self.head_exc:
            raise self.head_exc
        return {"ContentLength": self.stored_size}


class TempFile:
    """A file of a chosen size, deleted afterwards."""

    def __init__(self, size_bytes: int):
        self.size = size_bytes

    def __enter__(self) -> str:
        handle = tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False)
        handle.write(b"0" * self.size)
        handle.close()
        self.path = handle.name
        return self.path

    def __exit__(self, *_args) -> bool:
        os.unlink(self.path)
        return False


def factory_for(client: FakeS3, calls: list | None = None):
    def factory(account_id, access_key, secret_key):
        if calls is not None:
            calls.append((account_id, access_key, secret_key))
        return client, object()

    return factory


CREDS = {
    "R2_ACCOUNT_ID": "acct123",
    "R2_ACCESS_KEY_ID": "AKID",
    "R2_SECRET_ACCESS_KEY": "SECRET",
}


class TestCredentials(unittest.TestCase):
    def test_both_halves_are_required(self):
        self.assertIsNone(mod.credentials_from_env({"R2_ACCESS_KEY_ID": "a"}))
        self.assertIsNone(mod.credentials_from_env({"R2_SECRET_ACCESS_KEY": "b"}))
        self.assertIsNone(mod.credentials_from_env({}))
        self.assertEqual(
            mod.credentials_from_env({"R2_ACCESS_KEY_ID": " a ", "R2_SECRET_ACCESS_KEY": " b "}),
            ("a", "b"),
        )

    def test_account_id_falls_back_to_the_cloudflare_name(self):
        self.assertEqual(
            mod.account_id_from_env({"CLOUDFLARE_ACCOUNT_ID": "acct"}),
            "acct",
        )
        self.assertEqual(mod.account_id_from_env({}), "")

    def test_endpoint_is_built_from_the_account(self):
        self.assertEqual(
            mod.endpoint_for("acct123"),
            "https://acct123.r2.cloudflarestorage.com",
        )


class TestKeys(unittest.TestCase):
    def test_leading_slash_is_not_part_of_a_key(self):
        self.assertEqual(mod.normalise_key("/daily/2026-12-20/signals.db"),
                         "daily/2026-12-20/signals.db")

    def test_blank_key_is_rejected(self):
        for value in ("", "   ", "/"):
            with self.assertRaises(ValueError):
                mod.normalise_key(value)


class TestExitCodes(unittest.TestCase):
    """daily.yml branches on 2 and 3; nothing else may leak out."""

    def test_missing_credentials_exit_three_and_do_not_touch_the_bucket(self):
        client = FakeS3()
        with TempFile(1024) as path:
            code = mod.main(
                ["--bucket", "b", "--key", "k", "--file", path],
                client_factory=factory_for(client),
                env=CREDS | {"R2_ACCESS_KEY_ID": ""},
            )
        self.assertEqual(code, mod.MISSING_CREDENTIALS)
        self.assertEqual(client.uploads, [])

    def test_successful_upload_exits_zero(self):
        client = FakeS3()
        with TempFile(4096) as path:
            code = mod.main(
                ["--bucket", "b", "--key", "/daily/x/a.tar.gz", "--file", path,
                 "--content-type", "application/gzip"],
                client_factory=factory_for(client),
                env=CREDS,
            )
        self.assertEqual(code, 0)
        self.assertEqual(client.uploads[0]["Key"], "daily/x/a.tar.gz")
        self.assertEqual(client.uploads[0]["ExtraArgs"]["ContentType"], "application/gzip")
        self.assertEqual(client.heads, [("b", "daily/x/a.tar.gz")])

    def test_size_mismatch_is_a_failure_not_a_success(self):
        client = FakeS3(stored_size=123)  # bucket kept fewer bytes than sent
        with TempFile(4096) as path:
            code = mod.main(
                ["--bucket", "b", "--key", "k", "--file", path],
                client_factory=factory_for(client),
                env=CREDS,
            )
        self.assertEqual(code, mod.UPLOAD_FAILED)

    def test_upload_exception_is_a_failure(self):
        client = FakeS3(upload_exc=RuntimeError("connection reset"))
        with TempFile(1024) as path:
            code = mod.main(
                ["--bucket", "b", "--key", "k", "--file", path],
                client_factory=factory_for(client),
                env=CREDS,
            )
        self.assertEqual(code, mod.UPLOAD_FAILED)

    def test_head_failure_is_a_failure(self):
        client = FakeS3(head_exc=PermissionError("no s3:GetObject"))
        with TempFile(1024) as path:
            code = mod.main(
                ["--bucket", "b", "--key", "k", "--file", path],
                client_factory=factory_for(client),
                env=CREDS,
            )
        self.assertEqual(code, mod.UPLOAD_FAILED)

    def test_missing_account_id_exits_three(self):
        client = FakeS3()
        with TempFile(1024) as path:
            code = mod.main(
                ["--bucket", "b", "--key", "k", "--file", path],
                client_factory=factory_for(client),
                env={"R2_ACCESS_KEY_ID": "a", "R2_SECRET_ACCESS_KEY": "b"},
            )
        self.assertEqual(code, mod.MISSING_CREDENTIALS)

    def test_missing_boto3_falls_back_instead_of_failing(self):
        """A failed pip install must not cost the database upload as well."""
        def no_boto3(*_args):
            raise ImportError("No module named 'boto3'")

        with TempFile(1024) as path:
            code = mod.main(
                ["--bucket", "b", "--key", "k", "--file", path],
                client_factory=no_boto3,
                env=CREDS,
            )
        self.assertEqual(code, mod.MISSING_CREDENTIALS)


class TestUploadParts(unittest.TestCase):
    def test_large_files_switch_to_multipart(self):
        """The whole point: 308 MiB must not go up as one PUT."""
        self.assertLess(mod.PART_SIZE, 308 * 1024 * 1024)
        self.assertGreaterEqual(mod.PART_SIZE, 5 * 1024 * 1024,
                                "R2 rejects parts below 5 MiB")

    def test_upload_returns_the_byte_count(self):
        client = FakeS3()
        with TempFile(2048) as path:
            size = mod.upload(client, "b", "k", path, "application/gzip")
        self.assertEqual(size, 2048)

    def test_credentials_reach_the_client_factory(self):
        calls: list[tuple] = []
        client = FakeS3()
        with TempFile(1024) as path:
            mod.main(
                ["--bucket", "b", "--key", "k", "--file", path],
                client_factory=factory_for(client, calls),
                env=CREDS,
            )
        self.assertEqual(calls, [("acct123", "AKID", "SECRET")])


if __name__ == "__main__":
    unittest.main()
