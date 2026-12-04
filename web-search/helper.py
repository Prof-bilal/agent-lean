"""On-demand fetches for the Omarchy overlay. One JSON response per request."""
from contextlib import contextmanager
import fcntl
import http.client
import ipaddress
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urljoin, urlsplit
from xml.etree import ElementTree

MiB = 1024 * 1024
MEDIA = {
    "audio/mpeg": "mp3", "audio/ogg": "ogg", "video/ogg": "ogg",
    "audio/webm": "matroska", "video/webm": "matroska",
    "video/mp4": "mov", "audio/mp4": "mov",
}


class Unavailable(Exception):
    pass


def public_url(url):
    try:
        if len(url) > 4096 or any(c.isspace() or c == "\\" or ord(c) < 32 or ord(c) == 127 for c in url):
            raise ValueError
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.port not in (443, None) or "%" in parts.hostname):
            raise ValueError
        return parts
    except ValueError:
        raise Unavailable("Use a public HTTPS address without credentials.") from None


def public_addresses(host):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for family, kind, protocol, _, address in addresses:
        ip = ipaddress.ip_address(address[0])
        candidate = getattr(ip, "ipv4_mapped", None) or ip
        if (not candidate.is_global or candidate.is_multicast or candidate.is_reserved
                or (ip.version == 6 and (ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96")))):
            raise Unavailable("This address is outside the public internet.")
    return addresses


def connect_pinned(addresses, timeout):
    for family, kind, protocol, _, address in addresses:
        sock = socket.socket(family, kind, protocol)
        try:
            sock.settimeout(timeout)
            sock.connect(address)
            return sock
        except OSError:
            sock.close()
    raise Unavailable("Could not reach the source.")


@contextmanager
def fetch(url):
    for hop in range(4):
        parts = public_url(url)
        host = parts.hostname.encode("idna").decode("ascii")
        addresses = public_addresses(host)
        with_connection = http.client.HTTPSConnection(host, 443, timeout=6)
        # Pin the socket address while HTTPSConnection keeps the original hostname for TLS.
        with_connection._create_connection = lambda ignored, timeout, source: connect_pinned(addresses, timeout)
        try:
            path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
            query = quote(parts.query, safe="/%?:@!$&'()*+,;=-._~")
            with_connection.request("GET", path + ("?" + query if query else ""),
                                    headers={"User-Agent": "AgentLeanWebSearch/1.0", "Accept-Encoding": "identity"})
            with with_connection.getresponse() as reply:
                if reply.status in (301, 302, 303, 307, 308):
                    location = reply.getheader("Location")
                    if not location or hop == 3:
                        raise Unavailable("The source redirected too many times.")
                    url = urljoin(url, location)
                    continue
                if reply.status != 200:
                    raise Unavailable(f"The source returned HTTP {reply.status}. Try opening it in the browser.")
                if reply.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise Unavailable("The source returned an unsupported encoding.")
                yield reply, url
                return
        finally:
            with_connection.close()


def chunks(reply, limit):
    if reply.length is not None and reply.length > limit:
        raise Unavailable("The file exceeds the size limit.")
    total = 0
    while data := reply.read1(65536):
        total += len(data)
        if total > limit:
            raise Unavailable("The file exceeds the size limit.")
        yield data
    if reply.length:
        raise Unavailable("The download ended early.")


def article(reply, url):
    if reply.headers.get_content_type() not in ("text/html", "application/xhtml+xml", "text/plain"):
        raise Unavailable("This link does not contain a readable article.")
    raw = b"".join(chunks(reply, 2 * MiB))
    if reply.headers.get_content_type() == "text/plain":
        blocks = [{"kind": "p", "text": raw.decode(reply.headers.get_content_charset() or "utf-8", "replace")[:120000]}]
        title = ""
    else:
        import trafilatura
        xml = trafilatura.extract(raw, url=url, output_format="xml", with_metadata=True,
                                  include_comments=False, include_links=True, include_images=False)
        if not xml:
            raise Unavailable("No article text was found. The page may need sign-in or scripts.")
        document = ElementTree.fromstring(xml)
        title = document.get("title", "")
        main = document.find("main")
        blocks = []
        if main is not None:
            for node in main:
                body = "\n".join("".join(item.itertext()) for item in node) if node.tag == "list" else "".join(node.itertext())
                if body.strip():
                    blocks.append({"kind": node.tag, "text": body[:16000]})
                for link in node.iter("ref"):
                    href = urljoin(url, link.get("target", ""))
                    try:
                        public_url(href)
                    except Unavailable:
                        continue
                    if link.get("target"):
                        blocks.append({"kind": "link", "text": "".join(link.itertext())[:500] or href, "url": href})
                if len(blocks) >= 300:
                    break
    if sum(len(row["text"].strip()) for row in blocks if row["kind"] != "link") < 80:
        raise Unavailable("Too little article text was found. Try opening the page in the browser.")
    budget = 120000
    for block in blocks:
        block["text"] = block["text"][:budget]
        budget -= len(block["text"])
    return {"title": title[:350] or urlsplit(url).hostname, "url": url,
            "source": urlsplit(url).hostname, "blocks": [block for block in blocks[:300] if block["text"]]}


def pdf(reply):
    if reply.headers.get_content_type() != "application/pdf":
        raise Unavailable("This link did not return a PDF.")
    directory = Path(os.environ["XDG_RUNTIME_DIR"]) / "agentlean-web-search"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise Unavailable("The private PDF directory is unavailable.")
    with (directory / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for old in directory.iterdir():
            if old.suffix == ".part" or (old.suffix == ".pdf" and time.time() - old.stat().st_mtime > 86400):
                old.unlink()
        remaining = 100 * MiB - sum(old.stat().st_size for old in directory.glob("*.pdf"))
        parts = iter(chunks(reply, min(50 * MiB, remaining)))
        first = next(parts, b"")
        if not first.startswith(b"%PDF-"):
            raise Unavailable("The download is not a valid PDF.")
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as file:
            completed = Path(file.name).with_suffix(".pdf")
            try:
                file.write(first)
                for data in parts:
                    file.write(data)
                file.close()
                Path(file.name).rename(completed)
                subprocess.Popen(["evince", str(completed)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            except BaseException:
                Path(file.name).unlink(missing_ok=True)
                completed.unlink(missing_ok=True)
                raise
    return {}


def play(reply):
    demuxer = MEDIA.get(reply.headers.get_content_type())
    if not demuxer:
        raise Unavailable("Use a direct MP3, Ogg, WebM, or streamable MP4 URL.")
    command = ["mpv", "--no-config", "--no-ytdl", "--access-references=no", "--autoload-files=no",
               "--demuxer=lavf", f"--demuxer-lavf-format={demuxer}", "--", "-"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as player:
        try:
            while player.poll() is None and (data := reply.read1(65536)):
                player.stdin.write(data)
            player.stdin.close()
            # Keep ownership until the player finishes its buffered data.
            if player.wait():
                raise Unavailable("mpv could not play this stream.")
        except BrokenPipeError:
            if player.wait():
                raise Unavailable("mpv could not play this stream.") from None
        finally:
            if player.poll() is None:
                player.terminate()
    return {}


def abort(signum, frame):
    raise Unavailable("The request was stopped or timed out.")


def main(action, url):
    tool = {"pdf": "evince", "play": "mpv"}.get(action)
    if tool and not shutil.which(tool):
        raise Unavailable(f"Install {tool} to use this action.")
    signal.signal(signal.SIGALRM, abort)
    signal.signal(signal.SIGTERM, abort)
    signal.alarm(10 if action == "read" else 30)
    with fetch(url) as (reply, final):
        if action == "play":
            signal.alarm(0)
            return play(reply)
        return article(reply, final) if action == "read" else pdf(reply)


if __name__ == "__main__":
    action, url = sys.argv[1:]
    assert action in ("read", "pdf", "play")
    try:
        print(json.dumps(main(action, url)))
    except (Unavailable, OSError, http.client.HTTPException, ValueError, LookupError, KeyError, ImportError) as error:
        message = str(error) if isinstance(error, Unavailable) else "Could not complete this action. Try opening the source in the browser."
        if action == "play" and shutil.which("notify-send"):
            subprocess.run(["notify-send", "Web Search", message], check=False)
        print(json.dumps({"error": message}))
        sys.exit(1)
