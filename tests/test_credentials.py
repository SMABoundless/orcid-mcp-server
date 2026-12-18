"""Requests with and without ORCID credentials. Offline: every reply is canned."""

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

FOUND = {"expanded-result": [{"orcid-id": "0000-0002-1825-0097", "given-names": "Josiah", "family-names": "Carberry"}], "num-found": 1}


class CredentialsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        server._access_token = ""
        server._token_refused = False
        self.requests = []
        self.token_reply = httpx.Response(200, json={"access_token": "canned-token"})
        self.api_replies = []

    async def search(self, client_id="", client_secret=""):
        """Run a search with the given credentials; returns the tool's text and what was logged."""

        def handler(request):
            self.requests.append(request)
            if request.url.host == "orcid.org":
                return self.token_reply
            if self.api_replies:
                return self.api_replies.pop(0)
            return httpx.Response(200, json=FOUND)

        real_client = httpx.AsyncClient

        def client(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        log = io.StringIO()
        with mock.patch.object(server, "CLIENT_ID", client_id), \
                mock.patch.object(server, "CLIENT_SECRET", client_secret), \
                mock.patch.object(server.httpx, "AsyncClient", client), \
                contextlib.redirect_stderr(log):
            text = await server.orcid_search("Josiah Carberry")
        return text, log.getvalue()

    def hosts(self):
        return [r.url.host for r in self.requests]

    async def test_no_credentials_asks_for_no_token_and_sends_none(self):
        text, log = await self.search()
        self.assertEqual(self.hosts(), ["pub.orcid.org"])
        self.assertNotIn("authorization", self.requests[0].headers)
        self.assertIn("0000-0002-1825-0097", text)
        self.assertNotIn("Warning", log)

    async def test_one_credential_alone_is_not_used(self):
        for creds in ({"client_id": "APP-EXAMPLE"}, {"client_secret": "example"}):
            with self.subTest(creds=creds):
                self.requests.clear()
                text, _ = await self.search(**creds)
                self.assertEqual(self.hosts(), ["pub.orcid.org"])
                self.assertIn("0000-0002-1825-0097", text)

    async def test_credentials_get_one_token_that_is_reused(self):
        await self.search("APP-EXAMPLE", "example")
        text, _ = await self.search("APP-EXAMPLE", "example")
        self.assertEqual(self.hosts(), ["orcid.org", "pub.orcid.org", "pub.orcid.org"])
        for request in self.requests[1:]:
            self.assertEqual(request.headers["authorization"], "Bearer canned-token")
        self.assertIn("0000-0002-1825-0097", text)

    async def test_refused_credentials_fall_back_and_are_not_tried_again(self):
        self.token_reply = httpx.Response(401, json={"error": "invalid_client"})
        text, log = await self.search("APP-EXAMPLE", "wrong")
        self.assertIn("0000-0002-1825-0097", text)
        self.assertIn("did not accept ORCID_CLIENT_ID and ORCID_CLIENT_SECRET (HTTP 401)", log)
        self.assertNotIn("wrong", log)
        await self.search("APP-EXAMPLE", "wrong")
        self.assertEqual(self.hosts(), ["orcid.org", "pub.orcid.org", "pub.orcid.org"])
        for request in self.requests[1:]:
            self.assertNotIn("authorization", request.headers)

    async def test_a_token_reply_that_is_not_json_falls_back(self):
        self.token_reply = httpx.Response(200, text="<html>busy</html>")
        text, log = await self.search("APP-EXAMPLE", "example")
        self.assertIn("0000-0002-1825-0097", text)
        self.assertIn("could not get an ORCID token", log)

    async def test_a_token_orcid_stops_accepting_is_dropped_and_the_request_repeated(self):
        self.api_replies = [httpx.Response(401, json={"error": "invalid_token"})]
        text, log = await self.search("APP-EXAMPLE", "example")
        self.assertEqual(self.hosts(), ["orcid.org", "pub.orcid.org", "pub.orcid.org"])
        self.assertEqual(self.requests[1].headers["authorization"], "Bearer canned-token")
        self.assertNotIn("authorization", self.requests[2].headers)
        self.assertIn("0000-0002-1825-0097", text)
        self.assertIn("no longer accepts the token", log)

    async def test_an_empty_query_is_not_sent(self):
        text, _ = await self.search()
        self.requests.clear()
        with contextlib.redirect_stderr(io.StringIO()):
            text = await server.orcid_search("   ")
        self.assertEqual(self.requests, [])
        self.assertIn("empty", text)


if __name__ == "__main__":
    unittest.main()
