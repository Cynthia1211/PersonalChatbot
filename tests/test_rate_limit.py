import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from chat import main
from chat.rate_limit import check_limit


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        values = {
            'RATE_LIMIT_DB_PATH': str(Path(self.directory.name) / 'limits.sqlite3'),
            'RATE_LIMIT_TIMEZONE': 'America/Toronto',
            'CHAT_IP_PER_MINUTE': '100', 'CHAT_IP_PER_DAY': '2',
            'CONTACT_IP_PER_10_MINUTES': '100', 'CONTACT_IP_PER_DAY': '2',
            'CONTACT_GLOBAL_PER_DAY': '3',
        }
        self.env = patch.dict('os.environ', values)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.now = datetime(2026, 12, 20, 23, 59, tzinfo=ZoneInfo('America/Toronto')).timestamp()

    def test_chat_daily_limit_is_per_ip_and_resets_at_local_midnight(self):
        self.assertIsNone(check_limit('chat', '192.0.2.1', timestamp=self.now))
        self.assertIsNone(check_limit('chat', '192.0.2.1', timestamp=self.now))
        self.assertEqual(check_limit('chat', '192.0.2.1', timestamp=self.now), ('daily', 60))
        self.assertIsNone(check_limit('chat', '192.0.2.2', timestamp=self.now))
        self.assertIsNone(check_limit('chat', '192.0.2.1', timestamp=self.now + 60))

    def test_contact_per_ip_and_global_limit(self):
        self.assertIsNone(check_limit('contact', '192.0.2.1', timestamp=self.now))
        self.assertIsNone(check_limit('contact', '192.0.2.1', timestamp=self.now))
        self.assertEqual(check_limit('contact', '192.0.2.1', timestamp=self.now)[0], 'daily')
        self.assertIsNone(check_limit('contact', '192.0.2.2', timestamp=self.now))
        self.assertEqual(check_limit('contact', '192.0.2.3', timestamp=self.now)[0], 'global_daily')

    def test_contact_short_window_and_global_daily_reset(self):
        with patch.dict('os.environ', {'CONTACT_IP_PER_10_MINUTES': '1', 'CONTACT_GLOBAL_PER_DAY': '2'}):
            self.assertIsNone(check_limit('contact', '192.0.2.1', timestamp=self.now))
            self.assertEqual(check_limit('contact', '192.0.2.1', timestamp=self.now + 1), ('short', 599))
            self.assertIsNone(check_limit('contact', '192.0.2.2', timestamp=self.now))
            self.assertEqual(check_limit('contact', '192.0.2.3', timestamp=self.now)[0], 'global_daily')
            self.assertIsNone(check_limit('contact', '192.0.2.3', timestamp=self.now + 60))

    def test_short_window_and_persistence(self):
        with patch.dict('os.environ', {'CHAT_IP_PER_MINUTE': '1', 'CHAT_IP_PER_DAY': '10'}):
            self.assertIsNone(check_limit('chat', '192.0.2.1', timestamp=self.now))
            self.assertEqual(check_limit('chat', '192.0.2.1', timestamp=self.now + 10), ('short', 50))
            self.assertIsNone(check_limit('chat', '192.0.2.1', timestamp=self.now + 60))

    def test_concurrent_requests_cannot_exceed_limit(self):
        with patch.dict('os.environ', {'CHAT_IP_PER_DAY': '5'}):
            with ThreadPoolExecutor(max_workers=10) as pool:
                results = list(pool.map(lambda _: check_limit('chat', '192.0.2.1', timestamp=self.now), range(20)))
        self.assertEqual(results.count(None), 5)
        self.assertEqual(sum(result is not None for result in results), 15)

    def test_both_chat_endpoints_share_limit_before_model_call(self):
        class Graph:
            def invoke(self, state, config=None):
                return {'answer': 'Hello', 'intent': 'general', 'sources': []}
        with patch.dict('os.environ', {'CHAT_IP_PER_DAY': '1'}), patch.object(main, 'graph', Graph()):
            client = TestClient(main.app)
            self.assertEqual(client.post('/api/chat/stream', json={'message': 'Hi'}).status_code, 200)
            response = client.post('/api/chat', json={'message': 'Hello'})
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response.headers)

    def test_contact_limit_stops_storage_and_email(self):
        client = TestClient(main.app)
        with patch('contact.router.save_message', return_value='id') as save, \
             patch('contact.router.send_notification', return_value='accepted') as send, \
             patch('contact.router.update_notification'):
            payload = {'name': 'Alex', 'message': 'Hello'}
            self.assertEqual(client.post('/api/contact', json=payload).status_code, 201)
            self.assertEqual(client.post('/api/contact', json=payload).status_code, 201)
            response = client.post('/api/contact', json=payload)
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response.headers)
        self.assertEqual(save.call_count, 2)
        self.assertEqual(send.call_count, 2)

    def test_unavailable_database_fails_closed(self):
        with patch.dict('os.environ', {'RATE_LIMIT_DB_PATH': self.directory.name}):
            response = TestClient(main.app).post('/api/chat', json={'message': 'Hi'})
        self.assertEqual(response.status_code, 503)


if __name__ == '__main__':
    unittest.main()
