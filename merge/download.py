"""Download a versioned HTTPS object in parallel through the local merge proxy."""
import argparse
import concurrent.futures
import hashlib
import http.client
import os
from pathlib import Path
import re
import ssl
import secrets
import tempfile
import threading
from urllib.parse import urlsplit


def download(url, output, workers=6, size=524288, sha256=None, factory=None, cancel=None):
    if sha256 and not re.fullmatch("[0-9a-fA-F]{64}",sha256):
        raise ValueError("Expected a 64-digit hexadecimal SHA-256")
    def check_cancelled():
        if cancel and cancel.is_set():
            raise InterruptedError("Download cancelled")
    check_cancelled()
    dest = Path(output)
    if dest.exists():
        raise FileExistsError(dest)
    u = urlsplit(url)
    if (u.scheme != "https" or not u.hostname or u.username is not None or
            u.port not in (443, None) or u.fragment or not 1 <= workers <= 32 or size < 1024):
        raise ValueError("Expected a direct public HTTPS URL and 1–32 workers")
    path = (u.path or "/") + ("?" + u.query if u.query else "")
    ctx = ssl.create_default_context()

    def connect(token=None):
        if factory:
            return factory()
        c = http.client.HTTPSConnection("127.0.0.1", 48179, context=ctx, timeout=20)
        c.set_tunnel(u.hostname, 443, headers={"X-Merge-Worker":token} if token else {})
        return c

    headers = {"Accept-Encoding": "identity", "Host": u.hostname}
    c = connect()
    try:
        c.request("HEAD", path, headers=headers)
        r = c.getresponse()
        etag = r.getheader("ETag", "")
        length = int(r.getheader("Content-Length", "0"))
        if r.status != 200 or length <= 0 or not re.fullmatch(r'"[^"\r\n]*"', etag):
            raise ValueError("A direct URL with Content-Length and a strong ETag is required")
    finally:
        c.close()

    spans = iter(range(0, length, size))
    lock = threading.Lock()
    stop = threading.Event()

    def worker():
        token = secrets.token_hex(16)
        c = None
        try:
            while not stop.is_set():
                with lock:
                    start = next(spans, None)
                if start is None:
                    return
                end = min(start+size, length)-1
                n = end-start+1
                for attempt in range(3):
                    check_cancelled()
                    try:
                        if c is None:
                            c = connect(token)
                        c.request("GET", path, headers={**headers, "Range": f"bytes={start}-{end}",
                                                       "If-Match": etag})
                        r = c.getresponse()
                        if (r.status != 206 or r.getheader("Content-Range") != f"bytes {start}-{end}/{length}"
                                or r.getheader("ETag") != etag or r.getheader("Content-Encoding","identity") != "identity"):
                            raise ValueError("Server changed the file or rejected byte ranges")
                        data = bytearray()
                        while len(data) <= n:
                            check_cancelled()
                            chunk = r.read1(min(n+1-len(data),65536))
                            if not chunk:
                                break
                            data.extend(chunk)
                        if len(data) != n:
                            raise IOError("Partial or oversized range")
                        if getattr(r, "will_close", False):
                            c.close()
                            c = None
                            token = secrets.token_hex(16)
                        break
                    except (OSError, http.client.HTTPException):
                        if c:
                            c.close()
                        c = None
                        check_cancelled()
                        if attempt == 2:
                            raise
                with lock:
                    f.seek(start)
                    f.write(data)
        except BaseException:
            stop.set()
            raise
        finally:
            if c:
                c.close()

    tmp = tempfile.NamedTemporaryFile(dir=dest.parent, delete=False)
    try:
        with tmp as f:
            with concurrent.futures.ThreadPoolExecutor(workers) as pool:
                jobs = [pool.submit(worker) for _ in range(workers)]
                for job in jobs:
                    job.result()
            f.seek(0)
            digest = hashlib.file_digest(f, "sha256").hexdigest()
            if sha256 and digest != sha256.lower():
                raise ValueError("SHA-256 mismatch")
        check_cancelled()
        os.link(tmp.name, dest)
        return digest
    finally:
        Path(tmp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("output")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    print(download(args.url, args.output, args.workers, sha256=args.sha256))
