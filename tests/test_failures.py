"""What ORCID's tools say when ORCID does not answer or the connection drops. Offline: no request is sent."""

import contextlib
import io
import pathlib
import sys
import unittest
from unittest import mock

import httpx

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from orcid_mcp_server import server  # noqa: E402

TIMED_OUT = "Error: ORCID did not answer in time. Try again shortly."
TOOLS = {
    "orcid_search": ("Josiah Carberry",),
    "orcid_read_record": ("0000-0002-1825-0097",),
    "orcid_read_works": ("0000-0002-1825-0097",),
}


def failing(failure):
    """httpx.AsyncClient, with every request ending in the given failure."""
    real_client = httpx.AsyncClient

    def fail(request):
        raise failure

    return lambda **kwargs: real_client(transport=httpx.MockTransport(fail), **kwargs)


class FailuresTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Without credentials no token is asked for, so the request itself is what fails
        for name in ("CLIENT_ID", "CLIENT_SECRET", "_access_token"):
            patch = mock.patch.object(server, name, "")
            patch.start()
            self.addCleanup(patch.stop)

    async def replies(self, failure):
        """What each tool says when its request fails this way."""
        with mock.patch.object(server.httpx, "AsyncClient", failing(failure)):
            return {name: await getattr(server, name)(*args) for name, args in TOOLS.items()}

    async def test_a_timeout_is_explained(self):
        # httpx raises these without a message
        for failure in (httpx.ReadTimeout(""), httpx.ConnectTimeout("")):
            for name, reply in (await self.replies(failure)).items():
                with self.subTest(tool=name, failure=type(failure).__name__):
                    self.assertEqual(reply, TIMED_OUT)

    async def test_a_failure_without_a_message_is_named(self):
        for name, reply in (await self.replies(httpx.ReadError(""))).items():
            with self.subTest(tool=name):
                self.assertEqual(reply, "Error: ReadError")

    async def test_a_failure_with_a_message_keeps_it(self):
        for name, reply in (await self.replies(httpx.ConnectError("no route to host"))).items():
            with self.subTest(tool=name):
                self.assertEqual(reply, "Error: no route to host")

    async def test_the_log_says_why_there_is_no_token(self):
        log = io.StringIO()
        with mock.patch.object(server, "CLIENT_ID", "APP-EXAMPLE"), \
                mock.patch.object(server, "CLIENT_SECRET", "example"), \
                mock.patch.object(server, "_token_refused", False), \
                contextlib.redirect_stderr(log):
            await self.replies(httpx.ReadTimeout(""))
        self.assertIn("could not get an ORCID token (ReadTimeout).", log.getvalue())


if __name__ == "__main__":
    unittest.main()
