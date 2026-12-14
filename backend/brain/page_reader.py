"""Read short passages from public HTTPS search results without browser credentials."""
from __future__ import annotations

import asyncio
import http.client
import ipaddress
import re
import socket
import ssl
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

_MAX_BYTES = 384 * 1024


class Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.current = None
        self.passages = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "nav", "footer", "form", "noscript", "header"}:
            self.hidden += 1
        if tag == "p" and not self.hidden:
            self.current = []

    def handle_data(self, data):
        if not self.hidden and self.current is not None:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag in {"script", "style", "nav", "footer", "form", "noscript", "header"}:
            self.hidden = max(0, self.hidden - 1)
        if tag == "p" and self.current is not None:
            passage = " ".join("".join(self.current).split())
            if len(passage) >= 48:
                self.passages.append(passage)
            self.current = None


def public_endpoint(host):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for _, _, _, _, address in addresses:
        ip = ipaddress.ip_address(address[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError("non-public destination")
    return addresses[0][4][0]


class PublicHTTPS(http.client.HTTPSConnection):
    def connect(self):
        # Connect to the validated address, preserving hostname verification/SNI.
        address = public_endpoint(self.host)
        raw = socket.create_connection((address, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def read_passage(url):
    deadline = time.monotonic() + 5
    try:
        for _ in range(3):
            if time.monotonic() >= deadline:
                return ""
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                    or parsed.password is not None or parsed.port not in (443, None)
                    or "%" in parsed.hostname or "\\" in url or re.search(r"[\x00-\x20]", url)):
                return ""
            conn = PublicHTTPS(parsed.hostname, timeout=3, context=ssl.create_default_context())
            try:
                path = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
                conn.request("GET", path, headers={"Accept": "text/html", "User-Agent": "JarvisPersonal/1.0"})
                response = conn.getresponse()
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location:
                        return ""
                    url = urljoin(url, location)
                    continue
                if response.status != 200 or response.headers.get_content_type() != "text/html":
                    return ""
                parser = Paragraphs()
                chunks = bytearray()
                while len(chunks) < _MAX_BYTES and time.monotonic() < deadline:
                    chunk = response.read1(min(32768, _MAX_BYTES - len(chunks)))
                    if not chunk:
                        break
                    chunks.extend(chunk)
                parser.feed(chunks.decode(response.headers.get_content_charset() or "utf-8", "replace"))
                return " ".join(parser.passages)[:2400]
            finally:
                conn.close()
    except (OSError, ValueError, LookupError, http.client.HTTPException):
        pass
    return ""


async def add_passages(sources):
    async def read_one(source):
        try:
            passage = await asyncio.wait_for(asyncio.to_thread(read_passage, source["url"]), 5)
        except asyncio.TimeoutError:
            return
        if passage:
            source["page_passage"] = passage

    await asyncio.gather(*(read_one(source) for source in sources[:3]))
