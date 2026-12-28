"""
A server for this computer only (127.0.0.1), whose stop ends it for everyone:
a client (a browser, QGIS's network) keeps its connections open, and each is
answered by a thread of its own that goes on after `server_close()`. The page
of 統合データ分析 (core/analysis_server.py) and 練習モード
(core/training/server.py) drop them when they stop.
"""
from __future__ import annotations

import socket
import sys
import threading
from http.server import ThreadingHTTPServer


class LocalServer(ThreadingHTTPServer):
    """A ThreadingHTTPServer that knows its open connections (`drop_connections` once it is shut down)."""

    daemon_threads = True

    def __init__(self, address: tuple[str, int], handler: type) -> None:
        self._connections: set[socket.socket] = set()
        self._connections_lock = threading.Lock()
        super().__init__(address, handler)

    def process_request(self, request, client_address) -> None:
        with self._connections_lock:
            self._connections.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request) -> None:
        with self._connections_lock:
            self._connections.discard(request)
        super().shutdown_request(request)

    def drop_connections(self) -> None:
        """Ends the connections still open (each one's thread then ends)."""
        with self._connections_lock:
            still = list(self._connections)
        for request in still:
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def handle_error(self, request, client_address) -> None:
        """A connection the client or a stop ended is no error to report; anything else as usual."""
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


__all__ = ["LocalServer"]
