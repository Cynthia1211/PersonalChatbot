import unittest
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from chat import main
from chat.chat_graph import build_graph
from chat.gemini import Gemini
from chat.tool_selector import select_tools


class FakeAgent:
    def __init__(self, names):
        self.names = names
        self.answer_prompt = ''
        self.answer_instruction = ''

    def generate(self, prompt, instruction, *, purpose='answer', tools=None):
        if tools is not None:
            return [{'type': 'function_call', 'name': n, 'arguments': {}} for n in self.names]
        self.answer_prompt, self.answer_instruction = prompt, instruction
        return 'Answer.'

    def stream_answer(self, prompt, instruction, on_delta):
        self.answer_prompt, self.answer_instruction = prompt, instruction
        on_delta('Answer.')
        return 'Answer.'


class AgentToolTests(unittest.TestCase):
    def test_multiple_tools_preserve_actions_and_grounded_answer(self):
        llm = FakeAgent(['search_knowledge', 'get_contact_options', 'get_resume'])
        chunks = [{'name': 'Projects', 'section': 'AI', 'content': 'Yue built an assistant.'}]
        with patch('chat.main.enforce_rate_limit'), patch('chat.chunk_builder.documents', return_value=chunks) as search, patch.object(main, 'graph', build_graph(llm)), patch('contact.router.send_notification') as send:
            result = TestClient(main.app).post('/api/chat/stream', json={'message': 'What AI projects has she built? How can I contact her and get her CV?'})
        self.assertEqual(result.status_code, 200)
        self.assertIn('Yue built an assistant.', llm.answer_prompt)
        self.assertIn('visitor also requested contact information', llm.answer_instruction)
        self.assertIn('event: action\ndata: {"type": "open_contact_form"}', result.text)
        self.assertIn('event: action\ndata: {"type": "download_resume"}', result.text)
        self.assertIn('"intent": "personal"', result.text)
        search.assert_called_once()
        send.assert_not_called()

    def test_rejects_unknown_and_invalid_argument_types(self):
        class Fake:
            def __init__(self, calls): self.calls = calls
            def generate(self, *args, **kwargs): return self.calls
        for calls in [[{'type': 'function_call', 'name': 'unknown'}], [{'type': 'function_call', 'name': 'get_resume', 'arguments': []}], [{'type': 'function_call', 'name': 'get_resume', 'arguments': 'invalid'}]]:
            with self.subTest(calls=calls), self.assertRaises(ValueError):
                select_tools(Fake(calls), 'hi', [])

    def test_deduplicates_and_discards_unused_arguments(self):
        class Fake:
            def generate(self, *args, **kwargs):
                return [
                    {'type': 'function_call', 'name': 'search_knowledge', 'arguments': '{"query":"private content"}'},
                    {'type': 'function_call', 'name': 'search_knowledge', 'arguments': {}},
                    {'type': 'function_call', 'name': 'get_resume', 'arguments': '{}'},
                ]
        with self.assertLogs('uvicorn.error', level='WARNING') as logs:
            self.assertEqual(select_tools(Fake(), 'hi', []), ['search_knowledge', 'get_resume'])
        self.assertNotIn('private content', ' '.join(logs.output))

    def test_gemini_function_call_declarations_and_response(self):
        payload = {'status': 'requires_action', 'steps': [{'type': 'function_call', 'id': 'id1', 'name': 'search_knowledge', 'arguments': {}}, {'type': 'function_call', 'id': 'id2', 'name': 'get_contact_options', 'arguments': {}}]}
        response = httpx.Response(200, json=payload, request=httpx.Request('POST', 'https://example.com'))
        with patch('chat.gemini.gemini_keys', return_value=['key']), patch('chat.gemini.httpx.post', return_value=response) as post:
            names = select_tools(Gemini(), 'What projects and how to contact?', [])
        self.assertEqual(names, ['search_knowledge', 'get_contact_options'])
        self.assertEqual(len(post.call_args.kwargs['json']['tools']), 3)
        self.assertFalse(post.call_args.kwargs['json']['store'])

    def test_no_tool_response_handles_greeting(self):
        with patch('chat.chunk_builder.documents', side_effect=AssertionError('should not search')):
            result = build_graph(FakeAgent([])).invoke({'message': 'Hello', 'history': []})
        self.assertEqual(result['intent'], 'general')
        self.assertNotIn('action', result)


if __name__ == '__main__':
    unittest.main()
