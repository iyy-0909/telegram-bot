"""No account, DNS lookup or network connection is needed for these tests."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp

from bot import ai_transport as transport


class EndpointTests(unittest.TestCase):
    def test_normalization_is_idempotent_and_keeps_deployment_paths(self):
        for raw, expected in (
            (" HTTPS://Api.Example.com:443/v1/ ", "https://api.example.com/v1"),
            ("https://api.example.com/chat/completions", "https://api.example.com"),
            ("https://api.example.com:8443/my-Service/a.1/chat/completions/",
             "https://api.example.com:8443/my-Service/a.1"),
            ("https://1.1.1.1/v1", "https://1.1.1.1/v1"),
            ("https://[2606:4700:4700::1111]/v1", "https://[2606:4700:4700::1111]/v1"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(transport.normalize_base_url(raw), expected)
                self.assertEqual(transport.normalize_base_url(expected), expected)

    def test_reject_ambiguous_or_nonpublic_destinations_without_echo(self):
        for raw in (
            None, "", 1, "http://api.example.com", "https://localhost", "https://app.localhost",
            "https://app.internal/v1", "https://example.com:65536", "https://example.com:0",
            "https://example.com?key=private-value", "https://example.com/v1#private-value",
            "https://private-value@example.com/v1", "https://example.com\\host/path",
            "https://example.com//other", "https://example.com/%2E", "https://example.com/../v1",
            "https://examp\nle.com", "https://example..com", "https://127.0.0.1", "https://127.1",
            "https://169.254.1.1", "https://100.64.0.1", "https://10.0.0.1", "https://224.1.1.1",
            "https://[::1]", "https://[::ffff:127.0.0.1]", "https://[fe80::1]", "https://[ff02::1]",
        ):
            with self.subTest(url=raw):
                with self.assertRaises(ValueError) as err:
                    transport.normalize_base_url(raw)
                self.assertNotIn("private-value", str(err.exception))


def _answer(content="一段正文", finish="stop", **fields):
    return {"choices": [{"finish_reason": finish, "message": {"content": content, **fields}}]}


class TransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = {"kind": "openai", "model": "gpt-5.4-mini", "api_key": "offline-key"}
        self.payload = {"messages": [{"role": "user", "content": "测试"}], "max_completion_tokens": 500}
        self.post = self.enterContext(patch.object(aiohttp.ClientSession, "post"))

    async def request(self, data, *, status=200, **kwargs):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()

        async def chunks(size):
            for start in range(0, len(raw), size):
                yield raw[start:start + size]

        self.post.reset_mock()
        response = self.post.return_value.__aenter__.return_value
        response.status = status
        response.content.iter_chunked = MagicMock(side_effect=chunks)
        result = await transport.request_chat(self.config, self.payload, **kwargs)
        self.post.assert_called_once()
        self.assertNotIn(self.config["api_key"], str(result))
        return result

    async def test_official_url_and_key_are_bound_to_config_even_with_payload_overrides(self):
        self.config["base_url"] = "https://other.example.net/v1"
        messages = [{"role": "system", "content": "频道编辑"}, {"role": "user", "content": [
            {"type": "text", "text": "素材"}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}},
        ]}]
        self.payload.update(model="override", messages=messages, temperature=.4, base_url="ignored",
                            thinking={"type": "disabled"}, reasoning_effort="none", provider={}, stream=True)
        self.assertEqual(await self.request(_answer()), ("一段正文", None))
        call = self.post.call_args
        self.assertEqual(call.args, ("https://api.openai.com/v1/chat/completions",))
        self.assertFalse(call.kwargs["allow_redirects"])
        self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer offline-key")
        self.assertEqual(call.kwargs["json"], {"model": "override", "messages": messages, "max_completion_tokens": 500})

    async def test_compatible_url_token_parameter_and_model_fallback(self):
        self.config.update(kind="compatible", base_url="https://gateway.example.org/v1/chat/completions")
        self.payload.update(temperature=.2, thinking={"type": "disabled"})
        with patch.object(aiohttp, "TCPConnector", wraps=aiohttp.TCPConnector) as connector:
            self.assertEqual(await self.request(_answer()), ("一段正文", None))
            self.assertIsInstance(connector.call_args.kwargs["resolver"], transport._PublicResolver)
        call = self.post.call_args
        self.assertEqual(call.args, ("https://gateway.example.org/v1/chat/completions",))
        self.assertFalse(call.kwargs["allow_redirects"])
        self.assertEqual(call.kwargs["json"], {"model": self.config["model"], "messages": self.payload["messages"],
                                               "temperature": .2, "max_tokens": 500})
        self.assertIn("max_completion_tokens", self.payload)

    async def test_invalid_config_aborts_before_post(self):
        for options in ({"kind": "compatible", "base_url": "https://127.0.0.1/v1"},
                        {"api_key": "sk-or-offline"}, {"api_key": "invalid\nkey"},
                        {"kind": "unknown"}, {"model": ""}):
            with self.subTest(fields=list(options)):
                text, error = await transport.request_chat({**self.config, **options}, self.payload)
                self.assertFalse(text)
                self.assertTrue(error)
                self.post.assert_not_called()

    async def test_public_resolver_passes_validated_records_to_connector_or_rejects_entire_set(self):
        resolver = transport._PublicResolver()
        public = [{"host": "1.1.1.1"}, {"host": "2606:4700:4700::1111"}]
        parent = self.enterContext(patch.object(aiohttp.ThreadedResolver, "resolve", new_callable=AsyncMock))
        parent.return_value = public
        self.assertIs(await resolver.resolve("example.com", 443), public)
        parent.assert_awaited_once_with("example.com", 443)
        for records in ([], public + [{"host": "10.0.0.1"}], [{"host": "::1"}], [{"host": "224.1.1.1"}]):
            with self.subTest(records=records):
                parent.return_value = records
                with self.assertRaises(ValueError):
                    await resolver.resolve("example.com", 443)

    async def test_http_failures_including_redirects_stop_before_reading_body(self):
        for status in (301, 307, 400, 401, 403, 404, 429, 503):
            self.assertEqual(await self.request({"error": "offline-key"}, status=status), ("", f"HTTP {status}"))
            self.post.return_value.__aenter__.return_value.content.iter_chunked.assert_not_called()
        self.assertEqual(await self.request({"error": {"code": 429, "message": "offline-key"}}), ("", "HTTP 429"))

    async def test_truncation_refusal_and_incomplete_output_never_return_partial_text(self):
        for body, reason in ((_answer(finish="length"), "length"), (_answer(finish="content_filter"), "content_filter"),
                             (_answer(refusal="offline-key"), "content_filter"), (_answer(finish=None), "incomplete"),
                             (_answer(finish="tool_calls"), "incomplete")):
            self.assertEqual(await self.request(body), ("", reason))
        self.assertEqual(await self.request(_answer(finish=None), require_stop=False), ("", "incomplete"))
        without_reason = _answer()
        del without_reason["choices"][0]["finish_reason"]
        self.assertEqual(await self.request(without_reason, require_stop=False), ("一段正文", None))
        self.assertEqual(await self.request(_answer(finish="length"), require_stop=False), ("", "length"))

    async def test_bad_responses_are_bounded_and_sanitized(self):
        for data in (b"not JSON: offline-key", b"\xff", b"a" * (transport._MAX_RESPONSE + 1), [],
                     {"choices": ["bad"]}, _answer(None), _answer([]), _answer(" "), _answer("\ud800"),
                     _answer("echo offline-key"), {**_answer(), "error": {"message": "offline-key"}}):
            text, error = await self.request(data)
            self.assertEqual(text, "")
            self.assertTrue(error)

    async def test_network_errors_are_sanitized_and_cancellation_propagates(self):
        for exc in (asyncio.TimeoutError("offline-key"), aiohttp.ClientError("offline-key"), OSError("offline-key")):
            self.post.side_effect = exc
            text, error = await self.request(_answer())
            self.assertEqual(text, "")
            self.assertTrue(error)
        self.post.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await transport.request_chat(self.config, self.payload)
