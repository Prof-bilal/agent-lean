from email.message import Message
from io import BytesIO
import socket
import sys
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import helper


class Reply(BytesIO):
    def __init__(self, body, mime="text/html", length=None):
        super().__init__(body)
        self.length = length
        self.headers = Message()
        self.headers["Content-Type"] = mime


class HelperTests(unittest.TestCase):
    def test_url_boundary(self):
        for url in ("file:///tmp/test", "http://example.org", "https://u:p@example.org", "https://example.org:44",
                    "https://example.org/\n", "https://example.org\\path", "https://[fe80::1%25eth0]/"):
            with self.subTest(url=url), self.assertRaises(helper.Unavailable):
                helper.public_url(url)
        self.assertEqual(helper.public_url("https://example.org/a?q=x").hostname, "example.org")

    def test_private_and_special_addresses(self):
        for ip in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "100.64.0.1", "224.0.0.1",
                   "::ffff:127.0.0.1", "fd00::1", "2002:7f00:1::1", "64:ff9b::7f00:1"):
            result = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 443))]
            with self.subTest(ip=ip), patch.object(socket, "getaddrinfo", return_value=result), self.assertRaises(helper.Unavailable):
                helper.public_addresses("example.org")

    def test_redirect_checks_and_pin(self):
        conn = MagicMock()
        request = conn.getresponse.return_value.__enter__.return_value
        request.status = 302
        request.getheader.return_value = "https://127.0.0.1/"
        with patch.object(helper.http.client, "HTTPSConnection", return_value=conn) as constructor, \
                patch.object(helper, "public_addresses", side_effect=[["public-address"], helper.Unavailable("private")]) as resolve, \
                patch.object(helper, "connect_pinned", return_value="socket") as pinned:
            with self.assertRaisesRegex(helper.Unavailable, "private"), helper.fetch("https://example.org/a"):
                self.fail("Private redirect must not yield a response")
            constructor.assert_called_once_with("example.org", 443, timeout=6)
            self.assertEqual(resolve.call_args.args, ("127.0.0.1",))
            self.assertEqual(conn._create_connection(("ignored", 443), 6, None), "socket")
            pinned.assert_called_once_with(["public-address"], 6)

    def test_download_limits_and_media_type(self):
        for reply in (Reply(b"12345"), Reply(b"12345", length=5), Reply(b"12", length=4)):
            with self.assertRaises(helper.Unavailable):
                list(helper.chunks(reply, 4))
        with self.assertRaises(helper.Unavailable):
            helper.play(Reply(b"playlist", "application/vnd.apple.mpegurl"))

    def test_missing_tool_does_not_fetch(self):
        with patch.object(helper.shutil, "which", return_value=None), patch.object(helper, "fetch") as fetch:
            with self.assertRaisesRegex(helper.Unavailable, "Install evince"):
                helper.main("pdf", "https://example.org/manual.pdf")
            fetch.assert_not_called()

    def test_article_keeps_text_and_safe_links(self):
        html = b"""<html><head><title>Article fixture</title></head><body><article>
        <h1>Article fixture</h1><p>This fixture contains an explanation long enough to extract.
        This paragraph tests that reader mode displays text and provides links for optional navigation.
        <a href="/reference">Read the reference</a> for more context and more detail.</p>
        <script>window.mustNotRun = true</script></article></body></html>"""
        result = helper.article(Reply(html), "https://example.org/articles/one")
        self.assertEqual(result["source"], "example.org")
        self.assertIn("https://example.org/reference", [row.get("url") for row in result["blocks"]])
        self.assertNotIn("mustNotRun", str(result))
        with self.assertRaises(helper.Unavailable):
            helper.article(Reply(b"<html><body>Login</body></html>"), "https://example.org/")


if __name__ == "__main__":
    unittest.main()
