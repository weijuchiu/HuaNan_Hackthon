import errno
import sys
import unittest
from unittest.mock import call, patch

import run_ui


class RunUITests(unittest.TestCase):
    @patch("sys.stderr")
    @patch("sys.stdout")
    @patch("run_ui.LocalUIServer")
    def test_occupied_default_port_retries_with_an_available_port(self, server_factory, stdout, stderr):
        server = server_factory.return_value
        server.server_address = ("127.0.0.1", 12345)
        server_factory.side_effect = [OSError(errno.EADDRINUSE, "port in use"), server]

        with patch.object(sys, "argv", ["run_ui.py", "--no-browser"]):
            run_ui.main()

        self.assertEqual(server_factory.call_args_list, [
            call(("127.0.0.1", 8766), run_ui.UIRequestHandler),
            call(("127.0.0.1", 0), run_ui.UIRequestHandler),
        ])
        stderr.write.assert_any_call("Port 8766 is already in use. Trying an available port.")
        stdout.write.assert_any_call("Subscription review is ready at http://127.0.0.1:12345 (Ctrl+C to stop).")
        server.serve_forever.assert_called_once_with()

    @patch("sys.stderr")
    @patch("run_ui.LocalUIServer", side_effect=OSError(errno.EADDRINUSE, "port in use"))
    def test_occupied_explicit_port_exits_with_a_suggestion(self, server_factory, stderr):
        with patch.object(sys, "argv", ["run_ui.py", "--port", "8766"]):
            with self.assertRaises(SystemExit) as exit_error:
                run_ui.main()

        self.assertEqual(exit_error.exception.code, 1)
        server_factory.assert_called_once_with(("127.0.0.1", 8766), run_ui.UIRequestHandler)
        stderr.write.assert_called_once_with(
            f"Cannot start the local UI on port 8766: [Errno {errno.EADDRINUSE}] port in use\n"
            "Choose a different port or use --port 0.\n"
        )

    @patch("run_ui.LocalUIServer")
    @patch("run_ui.webbrowser.open")
    @patch("sys.stdout")
    @patch("sys.stderr")
    def test_browser_failure_keeps_server_available(self, stderr, _stdout, open_browser, server_factory):
        server = server_factory.return_value
        server.server_address = ("127.0.0.1", 12345)
        address = "http://127.0.0.1:12345"

        for error in (None, run_ui.webbrowser.Error("no browser"), OSError("could not launch")):
            with self.subTest(error=error):
                server.reset_mock()
                open_browser.reset_mock()
                stderr.reset_mock()
                open_browser.return_value = False
                open_browser.side_effect = error

                with patch.object(sys, "argv", ["run_ui.py", "--port", "0"]):
                    run_ui.main()

                open_browser.assert_called_once_with(address)
                self.assertEqual(server.method_calls, [
                    call.serve_forever(),
                    call.server_close(),
                ])
                stderr.write.assert_any_call(
                    f"Could not open a browser automatically. Open {address} manually."
                )

    @patch("sys.stdout")
    @patch("run_ui.webbrowser.open", side_effect=KeyboardInterrupt)
    @patch("run_ui.LocalUIServer")
    def test_interrupt_while_opening_browser_closes_server(self, server_factory, _open_browser, _stdout):
        server = server_factory.return_value
        server.server_address = ("127.0.0.1", 8766)

        with patch.object(sys, "argv", ["run_ui.py"]):
            run_ui.main()

        server.serve_forever.assert_not_called()
        server.server_close.assert_called_once_with()
