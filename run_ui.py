"""Start the local browser UI for the subscription recognition engine."""

import argparse
import errno
import socket
import sys
import webbrowser
from http.server import ThreadingHTTPServer

from ui_server import UIRequestHandler


DEFAULT_PORT = 8766


class LocalUIServer(ThreadingHTTPServer):
    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--port", type=int,
        help=f"Local port (default: {DEFAULT_PORT}, or an available port if busy). Use 0 to let the OS choose.",
    )
    parser.add_argument("--no-browser", action="store_true", help="Start without opening a new browser tab.")
    args = parser.parse_args()
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    ports = (DEFAULT_PORT, 0) if args.port is None else (args.port,)
    for port in ports:
        try:
            server = LocalUIServer(("127.0.0.1", port), UIRequestHandler)
        except OSError as error:
            if args.port is None and port == DEFAULT_PORT and error.errno == errno.EADDRINUSE:
                print(f"Port {port} is already in use. Trying an available port.", file=sys.stderr)
                continue
            message = f"Cannot start the local UI on port {port}: {error}"
            if error.errno == errno.EADDRINUSE:
                message += "\nChoose a different port or use --port 0."
            parser.exit(1, message + "\n")
        break
    try:
        address = "http://127.0.0.1:%d" % server.server_address[1]
        print("Subscription review is ready at %s (Ctrl+C to stop)." % address, flush=True)
        if not args.no_browser:
            try:
                browser_opened = webbrowser.open(address)
            except (webbrowser.Error, OSError):
                browser_opened = False
            if not browser_opened:
                print("Could not open a browser automatically. Open %s manually." % address, file=sys.stderr)
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping local UI.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
