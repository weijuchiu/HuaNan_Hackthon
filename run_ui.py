"""Start the local browser UI for the subscription recognition engine."""

import argparse
import socket
import webbrowser
from http.server import ThreadingHTTPServer

from ui_server import UIRequestHandler


class LocalUIServer(ThreadingHTTPServer):
    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true", help="Start without opening a new browser tab.")
    args = parser.parse_args()
    try:
        server = LocalUIServer(("127.0.0.1", args.port), UIRequestHandler)
    except OSError as error:
        parser.exit(1, "Cannot start the local UI on port %d: %s\n" % (args.port, error))
    address = "http://127.0.0.1:%d" % server.server_address[1]
    print("Subscription review is ready at %s (Ctrl+C to stop)." % address)
    if not args.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping local UI.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
