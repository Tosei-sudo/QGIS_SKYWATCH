"""
The server of one run (compare.py starts it): the Esri stand-in of the older version with its sample data, for both
versions, writing each request down as a line of JSON when it comes and when it is answered.

    python3 serve.py PORT DATA_FOLDER REQUESTS.jsonl     (PYTHONPATH: the older version)
"""
import json
import mmap
import os
import select
import socket
import struct
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

import ids

ids.steady()

from mikage.core.request.day_sample import register_daily  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.core.training.server import Service, load_services, make_handler, open_data  # noqa: E402


class Loop:
    """QGIS's own loop, by the count drive.py puts up each time it has come round (the second number of CLOCK_FILE)."""

    def __init__(self):
        with open(os.environ["CLOCK_FILE"], "rb") as f:
            self.at = mmap.mmap(f.fileno(), 16, access=mmap.ACCESS_READ)

    def count(self) -> int:
        return struct.unpack("=q", self.at[8:])[0]

    def round(self, times: int = 3, most: float = 0.3) -> None:
        """Until it has come round a few times (not long: it may be waiting for this very answer)."""
        first, end = self.count(), time.monotonic() + most
        while self.count() < first + times and time.monotonic() < end:
            time.sleep(0.003)


def left(connection: socket.socket) -> bool:
    """Whether who asked has gone (a read given up)."""
    if not select.select([connection], [], [], 0)[0]:
        return False
    try:
        return connection.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True


def main() -> None:
    port, folder, log = int(sys.argv[1]), sys.argv[2], sys.argv[3]
    files, base = os.path.join(folder, "files"), f"http://127.0.0.1:{port}"
    store = open_data(folder, base)
    load_services(store, sample.web_map_services(), replace=True)
    sample.write_config(os.path.join(folder, "config.mock.jsonc"), base, files, daily=True)
    service = Service(store, log=lambda *_: None)
    service.web_maps = sample.web_maps(base)
    register_daily(service)

    lock, count, loop = threading.Lock(), [0], Loop()
    out = open(log, "a", encoding="utf-8", buffering=1)

    def write(**line) -> None:
        with lock:
            out.write(json.dumps(line, ensure_ascii=False) + "\n")

    class Handler(make_handler(service, files, quiet=True)):
        def _form(self, uploaded=None):
            self.form = super()._form(uploaded)
            return self.form

        def _handle(self, method):
            with lock:
                count[0] += 1
                number = count[0]
            path = urlsplit(self.path).path
            self.form = {}
            write(n=number, at="start", path=path)
            # (A read started and given up in the same moment, as another image is chosen, is sent or not as the threads
            # happen to run: given time to be given up, it is not written down.)
            loop.round()
            gone = left(self.connection)
            try:
                if not gone:
                    super()._handle(method)
            finally:
                write(n=number, at="end", method=method, path=path, form=self.form, range=self.headers.get("Range") or "", left=gone)

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    write(n=0, at="ready", path="")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
