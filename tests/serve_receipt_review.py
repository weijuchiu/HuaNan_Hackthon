"""Serve the normal app with a synthetic CSV selected for browser regression testing."""

import json
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ui_server import UIRequestHandler

FIXTURE = Path(__file__).with_name("fixtures") / "receipt_review.csv"


class ReceiptReviewHarness(UIRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path not in ("/", "/test-receipt-review.js") or not self._is_local_request():
            super().do_GET()
            return
        if path == "/":
            html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
            content = html.replace("</body>", '<script src="/test-receipt-review.js"></script></body>')
            content_type = "text/html"
        else:
            fixture = json.dumps(FIXTURE.read_text(encoding="utf-8"))
            content = f"""
            const uploads = new DataTransfer();
            uploads.items.add(new File([{fixture}], "receipt_review.csv", {{type: "text/csv"}}));
            const input = document.getElementById("csv-file");
            input.files = uploads.files;
            input.dispatchEvent(new Event("change", {{bubbles: true}}));
            document.getElementById("as-of").value = "2026-11-07";
            const testReceiptFile = document.getElementById("email-receipt-file");
            const receiptFixtureButton = document.createElement("button");
            receiptFixtureButton.type = "button";
            receiptFixtureButton.textContent = "測試載入合成收據檔";
            testReceiptFile.after(receiptFixtureButton);
            receiptFixtureButton.addEventListener("click", () => {{
              const receipt = new DataTransfer();
              receipt.items.add(new File([emailReceiptExamples.apple], "synthetic_receipt.txt", {{type: "text/plain"}}));
              testReceiptFile.files = receipt.files;
              testReceiptFile.dispatchEvent(new Event("change", {{bubbles: true}}));
            }});
            const originalFetch = window.fetch.bind(window);
            document.body.dataset.testPostCount = "0";
            window.fetch = (url, options) => {{
              if (options?.method === "POST") {{
                document.body.dataset.testPostCount = String(Number(document.body.dataset.testPostCount) + 1);
              }}
              return originalFetch(url, options);
            }};
            """
            content_type = "text/javascript"
        body = content.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 8771), ReceiptReviewHarness) as server:
        server.serve_forever()
