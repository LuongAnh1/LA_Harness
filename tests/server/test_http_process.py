"""Kiểm thử process entrypoint cho các API smoke run độc lập."""

from __future__ import annotations

import contextlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from sdlc_server.http import SdlcRequestHandler, main


class HttpProcessEntrypointTests(unittest.TestCase):
    def test_main_applies_process_overrides_without_changing_api_contract(self) -> None:
        sentinel = object()
        with TemporaryDirectory() as directory, patch.dict(
            "os.environ",
            {
                "SDLC_API_HOST": "127.0.0.1",
                "SDLC_API_PORT": "7788",
                "SDLC_API_TOKEN": "process-token",
            },
            clear=False,
        ), patch("sdlc_server.http.create_server", return_value=sentinel) as create_server, patch(
            "sdlc_server.http.serve_forever",
            return_value=0,
        ) as serve_forever:
            exit_code = main(
                [
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "0",
                    "--runtime-root",
                    directory,
                ]
            )

            self.assertEqual(exit_code, 0)
            factory = serve_forever.call_args.kwargs["server_factory"]
            self.assertIs(factory(), sentinel)
            kwargs = create_server.call_args.kwargs
            self.assertEqual(kwargs["runtime_root"], Path(directory))
            self.assertEqual(kwargs["config"].host, "127.0.0.1")
            self.assertEqual(kwargs["config"].port, 0)
            self.assertEqual(kwargs["config"].token, "process-token")

    def test_main_rejects_invalid_process_port_as_json_error(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            exit_code = main(["--port", "70000"])

        self.assertEqual(exit_code, 1)
        self.assertIn('"error_code": "api_config_invalid"', stderr.getvalue())

    def test_a_browser_that_left_before_the_answer_is_not_an_error(self) -> None:
        """The ops page drops its running request on every page change; Windows reports that as WinError 10053."""

        for allowed_writes in (0, 1):  # gone before the headers, gone before the body
            for send in (lambda h: h._write_json(200, {"ok": True}),
                         lambda h: h._write_bytes(200, b"x", media_type="text/plain")):
                with self.subTest(allowed_writes=allowed_writes):
                    handler = object.__new__(SdlcRequestHandler)
                    handler.command, handler.request_version = "GET", "HTTP/1.1"
                    handler.requestline, handler.client_address = "GET / HTTP/1.1", ("127.0.0.1", 1)
                    handler.wfile = Mock()
                    handler.wfile.write.side_effect = [None] * allowed_writes + [ConnectionAbortedError(10053, "aborted")]
                    send(handler)
                    self.assertEqual(handler.wfile.write.call_count, allowed_writes + 1)
                    self.assertTrue(handler.close_connection)


if __name__ == "__main__":
    unittest.main()
