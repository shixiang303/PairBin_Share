from __future__ import annotations

import io
from pathlib import Path
import shutil
import ssl
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.parse
import urllib.request

from werkzeug.serving import make_server

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = REPO_ROOT / "PairBin_Share"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PairBin_Share import app as app_module
from PairBin_Share import ssl_utils


class PairBinShareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="pairbin_test_"))
        self.data_dir = self.temp_dir / "rooms"
        self.cert_dir = self.temp_dir / "certs"
        self.app = app_module.create_app(
            data_dir=self.data_dir,
            room_ttl=0.3,
            max_upload_mb=10,
            start_cleanup=False,
        )
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        self.manager: app_module.RoomManager = self.app.extensions["room_manager"]

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_index_and_favicon(self) -> None:
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("请输入配对号", resp.get_data(as_text=True))

        fav = self.client.get("/favicon.ico")
        self.assertEqual(fav.status_code, 204)
        self.assertFalse((PACKAGE_DIR / "favicon.ico").exists())
        self.assertFalse((self.data_dir / "favicon.ico").exists())

    def test_templates_and_source_cannot_be_deleted_or_leaked(self) -> None:
        for dangerous_path in ("/templates", "/app.py", "/ssl_utils.py", "/robots.txt"):
            resp = self.client.get(dangerous_path)
            self.assertEqual(resp.status_code, 404)

        self.manager.cleanup_expired()
        self.assertTrue((PACKAGE_DIR / "templates" / "index.html").is_file())
        self.assertTrue((PACKAGE_DIR / "templates" / "ShareHost.html").is_file())
        self.assertTrue((PACKAGE_DIR / "app.py").is_file())

    def test_legacy_numeric_redirect_and_isolated_room_creation(self) -> None:
        resp = self.client.get("/123", follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers["Location"].endswith("/room/123"))

        room_resp = self.client.get("/room/123")
        self.assertEqual(room_resp.status_code, 200)
        self.assertTrue((self.data_dir / "123").is_dir())
        self.assertFalse((PACKAGE_DIR / "123").exists())

    def test_empty_upload_returns_400(self) -> None:
        resp = self.client.post("/post/1001", data={})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(resp.get_json()["ok"])

        resp2 = self.client.post(
            "/post/1001",
            data={"file": (io.BytesIO(b""), "")},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp2.status_code, 400)

    def test_upload_download_unicode_special_and_xss_filenames(self) -> None:
        samples = [
            ("hello.txt", b"plain text content"),
            ("中文报告 2026.txt", "你好，局域网！".encode("utf-8")),
            ("a#b?c%d&.txt", b"special chars"),
            ("<img src=x onerror=alert(1)>.txt", b"<script>alert(1)</script>"),
        ]

        saved_names: list[str] = []
        for raw_name, payload in samples:
            resp = self.client.post(
                "/post/room_a1",
                data={"file": (io.BytesIO(payload), raw_name)},
                content_type="multipart/form-data",
            )
            self.assertEqual(resp.status_code, 200)
            body = resp.get_json()
            self.assertTrue(body["ok"])
            saved_names.append(body["filename"])

        page_html = self.client.get("/room/room_a1").get_data(as_text=True)
        self.assertNotIn("<img src=x", page_html)

        for saved_name, (_, expected_bytes) in zip(saved_names, samples):
            encoded = urllib.parse.quote(saved_name, safe="")
            with self.client.get(f"/see/room_a1/{encoded}") as dl:
                self.assertEqual(dl.status_code, 200)
                self.assertIn("attachment", dl.headers.get("Content-Disposition", ""))
                self.assertEqual(dl.data, expected_bytes)

    def test_duplicate_filename_does_not_overwrite(self) -> None:
        r1 = self.client.post(
            "/post/dup01",
            data={"file": (io.BytesIO(b"first"), "note.txt")},
            content_type="multipart/form-data",
        )
        r2 = self.client.post(
            "/post/dup01",
            data={"file": (io.BytesIO(b"second"), "note.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r1.get_json()["filename"], "note.txt")
        self.assertEqual(r2.get_json()["filename"], "note (1).txt")

        self.assertEqual((self.data_dir / "dup01" / "note.txt").read_bytes(), b"first")
        self.assertEqual((self.data_dir / "dup01" / "note (1).txt").read_bytes(), b"second")

    def test_path_traversal_blocked(self) -> None:
        self.client.get("/room/safe1")

        for bad_url in (
            "/see/safe1/../../app.py",
            "/see/safe1/%2e%2e/%2e%2e/app.py",
            "/see/templates/index.html",
            "/see/safe1/sub/file.txt",
        ):
            resp = self.client.get(bad_url)
            self.assertEqual(resp.status_code, 404, msg=bad_url)

        bad_post = self.client.post(
            "/post/..",
            data={"file": (io.BytesIO(b"evil"), "evil.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_post.status_code, 400)

        upload_traversal = self.client.post(
            "/post/safe1",
            data={"file": (io.BytesIO(b"safe"), "../../evil.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(upload_traversal.status_code, 200)
        self.assertEqual(upload_traversal.get_json()["filename"], "evil.txt")
        self.assertTrue((self.data_dir / "safe1" / "evil.txt").is_file())
        self.assertFalse((self.data_dir / "evil.txt").exists())

    def test_heartbeat_renewal_ttl_cleanup_and_restart_scan(self) -> None:
        orphan_dir = self.data_dir / "orphan99"
        orphan_dir.mkdir(parents=True)
        (orphan_dir / "old.txt").write_bytes(b"stale")

        restarted_app = app_module.create_app(
            data_dir=self.data_dir,
            room_ttl=0.25,
            start_cleanup=False,
        )
        restarted_client = restarted_app.test_client()
        restarted_manager: app_module.RoomManager = restarted_app.extensions["room_manager"]

        # 进入新房间并上传文件，即使已接近 TTL，通过心跳续期应继续保留
        self.assertEqual(restarted_client.get("/room/alive1").status_code, 200)
        time.sleep(0.15)
        self.assertEqual(restarted_client.post("/life/alive1").status_code, 204)
        time.sleep(0.15)
        removed = restarted_manager.cleanup_expired()

        # orphan99 未续期超过 0.25s 已被清理；alive1 因心跳续期依然存在
        self.assertIn("orphan99", removed)
        self.assertNotIn("alive1", removed)
        self.assertFalse(orphan_dir.exists())
        self.assertTrue((self.data_dir / "alive1").is_dir())

        # 再等待超过 TTL 不发心跳，alive1 也应被回收
        time.sleep(0.3)
        removed_later = restarted_manager.cleanup_expired()
        self.assertIn("alive1", removed_later)
        self.assertFalse((self.data_dir / "alive1").exists())

    def test_https_cert_generation_reuse_openssl_fallback_and_tls_handshake(self) -> None:
        cert_path = self.cert_dir / "server.crt"
        key_path = self.cert_dir / "server.key"

        # 1. cryptography 生成证书并验证复用
        c1, k1 = ssl_utils.ensure_self_signed_cert(cert_path, key_path)
        self.assertTrue(c1.is_file() and k1.is_file())
        mtime_before = c1.stat().st_mtime_ns
        c2, _ = ssl_utils.ensure_self_signed_cert(cert_path, key_path)
        self.assertEqual(c2.stat().st_mtime_ns, mtime_before)

        # 2. 端到端真实 TLS 握手与 HTTPS 请求验证（使用生成的自签名证书做 cafile 校验）
        ssl_ctx = ssl_utils.build_ssl_context(c1, k1)
        server = make_server("127.0.0.1", 0, self.app, ssl_context=ssl_ctx)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client_ctx = ssl.create_default_context(cafile=str(c1))
            with urllib.request.urlopen(
                f"https://127.0.0.1:{port}/",
                context=client_ctx,
                timeout=5,
            ) as resp:
                self.assertEqual(resp.status, 200)
                html = resp.read().decode("utf-8")
                self.assertIn("请输入配对号", html)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        # 3. 验证 openssl CLI 兜底生成路径
        if shutil.which("openssl"):
            fallback_cert = self.cert_dir / "openssl.crt"
            fallback_key = self.cert_dir / "openssl.key"
            with mock.patch.dict(sys.modules, {"cryptography": None}):
                fc, fk = ssl_utils.ensure_self_signed_cert(fallback_cert, fallback_key)
            self.assertTrue(fc.is_file() and fk.is_file())
            fallback_ctx = ssl_utils.build_ssl_context(fc, fk)
            self.assertIsInstance(fallback_ctx, ssl.SSLContext)


if __name__ == "__main__":
    unittest.main()
