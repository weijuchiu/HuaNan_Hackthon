"""Start the local browser UI for the subscription recognition engine."""

import argparse
import webbrowser
from http.server import ThreadingHTTPServer

from ui_server import UIRequestHandler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), UIRequestHandler)
    address = "http://127.0.0.1:%d" % server.server_address[1]
    print("Subscription review is ready at %s (Ctrl+C to stop)." % address)
    webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping local UI.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
