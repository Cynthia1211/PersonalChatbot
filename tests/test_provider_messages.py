import unittest
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from chat.gemini import Gemini, ProviderError
from chat import main


def response(status):
    return httpx.Response(status, request=httpx.Request('POST', 'https://example.com'))


class ProviderMessageTests(unittest.TestCase):
    def test_busy_after_retries(self):
        with patch('chat.gemini.gemini_keys', return_value=['key']), patch('chat.gemini.httpx.post', return_value=response(503)), patch('chat.gemini.wait_before_503_retry'):
            with self.assertRaises(ProviderError) as caught:
                Gemini().generate('prompt', 'instruction')
        self.assertEqual(caught.exception.user_message, ProviderError.MESSAGES['busy'])

    def test_only_rate_limits_are_described_as_rate_limits(self):
        for statuses, expected in [([429, 429], 'rate_limited'), ([429, 403], 'unavailable'), ([401, 403], 'configuration')]:
            with self.subTest(statuses=statuses), patch('chat.gemini.gemini_keys', return_value=['a', 'b']), patch('chat.gemini.httpx.post', side_effect=[response(x) for x in statuses]):
                with self.assertRaises(ProviderError) as caught:
                    Gemini().generate('prompt', 'instruction')
                self.assertEqual(caught.exception.user_message, ProviderError.MESSAGES[expected])

    def test_sse_only_exposes_safe_message(self):
        with patch.object(main, 'enforce_rate_limit'), patch.object(main.graph, 'invoke', side_effect=ProviderError('secret provider detail', 'busy')):
            result = TestClient(main.app).post('/api/chat/stream', json={'message': 'hello'})
        self.assertEqual(result.status_code, 200)
        self.assertIn(ProviderError.MESSAGES['busy'], result.text)
        self.assertNotIn('secret provider detail', result.text)


if __name__ == '__main__':
    unittest.main()
