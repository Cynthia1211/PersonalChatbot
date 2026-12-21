import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from chat import main
from chat.chat_graph import build_graph
from chat.intent_router import classify
from chat.session_store import SessionStore


class ResumeLLM:
    def __init__(self, intent, wants_resume):
        self.intent = intent
        self.wants_resume = wants_resume
        self.routing_prompts = []
        self.answer_instructions = []

    def generate(self, prompt, instruction, *, purpose='answer'):
        if purpose == 'routing':
            self.routing_prompts.append(prompt)
            return json.dumps({'intent': self.intent, 'wants_resume': self.wants_resume})
        self.answer_instructions.append(instruction)
        return 'Test answer.'

    def stream_answer(self, prompt, instruction, on_delta):
        self.answer_instructions.append(instruction)
        on_delta('Test answer.')
        return 'Test answer.'


class ResumeActionTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.store = SessionStore()
        for target, value in [('chat.main.enforce_rate_limit', None), ('chat.session_store.store', self.store)]:
            patcher = patch(target, new=value) if value is not None else patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_resume_only_stream_does_not_require_knowledge_lookup(self):
        llm = ResumeLLM('general', True)
        with patch.object(main, 'graph', build_graph(llm)), patch('chat.chunk_builder.documents', side_effect=AssertionError('unexpected retrieval')):
            response = self.client.post('/api/chat/stream', json={'message': 'Can I download her resume?'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('event: action\ndata: {"type": "download_resume"}', response.text)
        self.assertIn('event: done', response.text)
        self.assertIn('website will display a separate link', llm.answer_instructions[0])

    def test_experience_and_resume_keep_grounded_answer_and_action(self):
        llm = ResumeLLM('personal', True)
        chunks = [{'name': 'Resume', 'section': 'Experience', 'content': 'Yue builds software.'}]
        with patch.object(main, 'graph', build_graph(llm)), patch('chat.chunk_builder.documents', return_value=chunks) as search:
            response = self.client.post('/api/chat/stream', json={'message': 'What is her experience and can I see her CV?'})
        search.assert_called_once()
        self.assertIn('event: answer', response.text)
        self.assertIn('"section": "Experience"', response.text)
        self.assertIn('event: action\ndata: {"type": "download_resume"}', response.text)
        self.assertIn('answer any other question first', llm.answer_instructions[0])

    def test_experience_without_resume_has_no_resume_action(self):
        llm = ResumeLLM('personal', False)
        with patch.object(main, 'graph', build_graph(llm)), patch('chat.chunk_builder.documents', return_value=[]):
            response = self.client.post('/api/chat/stream', json={'message': 'What is her experience?'})
        self.assertNotIn('event: action', response.text)
        self.assertNotIn('website will display a separate link', llm.answer_instructions[0])

    def test_contact_and_resume_emit_both_actions(self):
        llm = ResumeLLM('contact', True)
        with patch.object(main, 'graph', build_graph(llm)):
            response = self.client.post('/api/chat/stream', json={'message': 'How can I contact her and get her resume?'})
            nonstream = self.client.post('/api/chat', json={'message': 'How can I contact her and get her resume?'})
        self.assertEqual(response.text.count('event: action'), 2)
        self.assertIn('{"type": "open_contact_form"}', response.text)
        self.assertIn('{"type": "download_resume"}', response.text)
        self.assertEqual(nonstream.json()['action'], {'type': 'open_contact_form'})
        self.assertEqual(nonstream.json()['actions'], [{'type': 'open_contact_form'}, {'type': 'download_resume'}])

    def test_single_resume_action_is_returned_by_json_endpoint(self):
        with patch.object(main, 'graph', build_graph(ResumeLLM('general', True))):
            response = self.client.post('/api/chat', json={'message': 'May I see her CV?'})
        self.assertEqual(response.json()['action'], {'type': 'download_resume'})
        self.assertNotIn('actions', response.json())

    def test_followup_history_reaches_router(self):
        llm = ResumeLLM('general', True)
        sid, _ = self.store.begin(None)
        self.store.finish(sid, {'query': 'Can I see her resume?', 'answer': 'You can use the link.', 'sources': []})
        with patch.object(main, 'graph', build_graph(llm)):
            response = self.client.post('/api/chat/stream', json={'message': 'Could you show it again?', 'session_id': sid})
        self.assertIn('event: action\ndata: {"type": "download_resume"}', response.text)
        self.assertIn('Can I see her resume?', llm.routing_prompts[0])

    def test_router_accepts_json_and_rejects_invalid_flags(self):
        class Model:
            def __init__(self, output): self.output = output
            def generate(self, prompt, instruction, *, purpose): return self.output
        self.assertEqual(classify(Model('```json\n{"intent":"general","wants_resume":true}\n```'), 'CV?', []), {'intent': 'general', 'wants_resume': True})
        for output in ['{"intent":"general","wants_resume":"true"}', '{"intent":"general"}', 'personal', '[]', '{"intent":"wrong","wants_resume":true}']:
            with self.subTest(output=output), self.assertRaises(ValueError):
                classify(Model(output), 'Hello', [])


if __name__ == '__main__':
    unittest.main()
