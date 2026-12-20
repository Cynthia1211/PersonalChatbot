import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from chat import main
from chat.chat_graph import build_graph
from contact.router import LocalRateLimit
from knowledge_sources.supabase import DatabaseError


class ContactLLM:
    def generate(self, prompt, instruction, *, purpose='answer'):
        return 'contact' if purpose == 'routing' else 'You can leave a message.'
    def stream_answer(self, prompt, instruction, on_delta):
        on_delta('You can leave a message.')
        return 'You can leave a message.'


class ContactTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.rate = patch('contact.router.limiter', LocalRateLimit(limit=100))
        self.rate.start()
        self.addCleanup(self.rate.stop)

    def test_contact_intent_emits_action_but_never_sends(self):
        with patch.object(main, 'graph', build_graph(ContactLLM())), patch('contact.router.send_notification') as send:
            response = self.client.post('/api/chat/stream', json={'message': 'I want to contact Cynthia'})
        self.assertIn('event: action\ndata: {"type": "open_contact_form"}', response.text)
        self.assertIn('"intent": "contact"', response.text)
        send.assert_not_called()

    def test_contact_post_only_saves_message(self):
        with patch('contact.router.save_message', return_value='message-id') as save, patch('contact.router.send_notification', return_value='accepted') as send, patch('contact.router.update_notification') as update:
            response = self.client.post('/api/contact', json={'name': ' Alex ', 'contact_info': ' alex@example.com ', 'message': ' Please contact me. '})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json(), {'status': 'received'})
        save.assert_called_once_with('Alex', 'alex@example.com', 'Please contact me.')
        send.assert_called_once_with('Alex', 'alex@example.com', 'Please contact me.', 'message-id')
        update.assert_called_once_with('message-id', 'accepted')
        self.assertEqual(self.client.post('/api/contact', json={'name': 'Alex', 'message': 'ok', 'history': ['private']}).status_code, 422)

    def test_notification_unavailable_does_not_lose_message(self):
        with patch('contact.router.save_message', return_value='id'), patch('contact.router.send_notification', return_value='not_configured'), patch('contact.router.update_notification') as update:
            response = self.client.post('/api/contact', json={'name': 'Alex', 'message': 'hello'})
        self.assertEqual(response.status_code, 201)
        update.assert_called_once_with('id', 'not_configured')

    def test_storage_failure_does_not_send(self):
        with patch('contact.router.save_message', side_effect=DatabaseError('failure')), patch('contact.router.send_notification') as send:
            response = self.client.post('/api/contact', json={'name': 'Alex', 'message': 'hello'})
        self.assertEqual(response.status_code, 503)
        send.assert_not_called()

    def test_honeypot_and_limit(self):
        with patch('contact.router.save_message') as save:
            self.assertEqual(self.client.post('/api/contact', json={'name': 'Alex', 'message': 'hello', 'website': 'spam'}).status_code, 201)
            save.assert_not_called()
        limiter = LocalRateLimit(limit=1)
        self.assertTrue(limiter.allow('client'))
        self.assertFalse(limiter.allow('client'))
        self.assertTrue(limiter.allow('another'))

    def test_validation(self):
        self.assertEqual(self.client.post('/api/contact', json={'name': 'Alex', 'message': '  '}).status_code, 422)
        self.assertEqual(self.client.post('/api/contact', json={'name': 'Alex', 'message': 'x' * 2001}).status_code, 422)

    def test_optional_contact_and_required_name(self):
        with patch('contact.router.save_message', return_value='id') as save, patch('contact.router.send_notification', return_value='not_configured'), patch('contact.router.update_notification'):
            response = self.client.post('/api/contact', json={'name': 'Alex', 'message': 'Hello'})
        self.assertEqual(response.status_code, 201)
        save.assert_called_once_with('Alex', None, 'Hello')
        self.assertEqual(self.client.post('/api/contact', json={'name': '  ', 'message': 'Hello'}).status_code, 422)
        self.assertEqual(self.client.post('/api/contact', json={'message': 'Hello'}).status_code, 422)
        self.assertEqual(self.client.post('/api/contact', json={'name': 'Alex', 'contact_info': 'a\nb', 'message': 'Hello'}).status_code, 422)

    def test_notification_only_contains_message(self):
        from contact.notification import send_notification
        class Success:
            is_success = True
        with patch('contact.notification.setting', side_effect=lambda name, default='': {'RESEND_API_KEY': 'key', 'RESEND_FROM': 'from@example.com', 'CONTACT_NOTIFY_EMAIL': 'to@example.com'}.get(name, default)), patch('contact.notification.httpx.post', return_value=Success()) as post:
            self.assertEqual(send_notification('Alex', 'alex@example.com', 'Hello', 'message-id'), 'accepted')
        self.assertIn('Hello', post.call_args.kwargs['json']['text'])
        self.assertIn('Alex', post.call_args.kwargs['json']['text'])
        self.assertIn('alex@example.com', post.call_args.kwargs['json']['text'])
        self.assertEqual(post.call_args.kwargs['json']['to'], ['to@example.com'])


class ContactPromptTests(unittest.TestCase):
    def test_prompt_uses_configured_email_then_website_link(self):
        from contact.assistant import contact_answer
        class Fake:
            def generate(self, prompt, instruction):
                self.prompt, self.instruction = prompt, instruction
                return 'You can leave a message using the form link.'
        llm = Fake()
        with patch('contact.assistant.setting', return_value='contact@example.com'):
            contact_answer(llm, 'How can I contact her?', [])
        self.assertIn('website displays the form link separately', llm.instruction)
        self.assertIn('Do not ask whether to open', llm.instruction)
        self.assertIn('contact@example.com', llm.prompt)
        self.assertIn('first give the supplied contact_email', llm.instruction)
        self.assertIn('Do not create links', llm.instruction)
