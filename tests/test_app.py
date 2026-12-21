import json
import os
import unittest
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from chat.gemini import Gemini, ProviderError
from chat.chat_graph import build_graph
from chat import main


def setUpModule():
    global _rate_limit_patch
    _rate_limit_patch = patch('chat.main.enforce_rate_limit')
    _rate_limit_patch.start()


def tearDownModule():
    _rate_limit_patch.stop()


class FakeLLM:
    def __init__(self, route):
        self.route = route
        self.calls = []

    def generate(self, prompt, instruction, *, purpose='answer', tools=None):
        self.calls.append((prompt, instruction))
        if tools is not None:
            name = {'personal': 'search_knowledge', 'contact': 'get_contact_options', 'general': None}.get(self.route, 'invalid')
            return [{'type': 'function_call', 'name': name, 'arguments': {}}] if name else []
        return 'Test answer'


class GraphTests(unittest.TestCase):
    def test_personal_includes_documents_and_history(self):
        llm = FakeLLM('personal')
        with patch('chat.chunk_builder.documents', return_value=[{'name': 'about.md', 'content': 'Cynthia builds software.'}]):
            result = build_graph(llm).invoke({'message': 'What does she do?', 'history': [{'role': 'user', 'content': 'Who is Cynthia?'}]})
        self.assertEqual(result['intent'], 'personal')
        self.assertIn('Cynthia builds software.', llm.calls[1][0])
        self.assertIn('Yue Zhang (Cynthia)', llm.calls[1][1])
        self.assertIn('lead with her identity and experience as a software developer', llm.calls[1][1])
        self.assertIn('specifically asks about QA or testing', llm.calls[1][1])
        self.assertIn('Who is Cynthia?', llm.calls[1][0])

    def test_missing_personal_information_uses_contact_and_does_not_claim_action(self):
        llm = FakeLLM('personal')
        with patch('chat.chunk_builder.documents', return_value=[]), patch.dict(os.environ, {'CONTACT_EMAIL': 'contact@example.com'}):
            result = build_graph(llm).invoke({'message': 'Does Cynthia speak French?', 'history': []})
        self.assertEqual(result['intent'], 'personal')
        self.assertIn('contact@example.com', llm.calls[1][0])
        self.assertIn('do not know', llm.calls[1][1])
        self.assertIn('Never invent', llm.calls[1][1])

    def test_followup_passes_previous_question_to_retrieval(self):
        llm = FakeLLM('personal')
        with patch('chat.chunk_builder.documents', return_value=[]) as search:
            build_graph(llm).invoke({'message': 'What tools did she use?', 'history': [{'role': 'user', 'content': 'Tell me about the AI project'}]})
        self.assertIn('AI project', search.call_args.args[0])
        self.assertIn('What tools', search.call_args.args[0])

    def test_general_does_not_load_documents(self):
        with patch('chat.chunk_builder.documents', side_effect=AssertionError('unexpected read')):
            result = build_graph(FakeLLM('general')).invoke({'message': 'Hello', 'history': []})
        self.assertEqual(result['answer'], 'Test answer')

    def test_unknown_route_fails_closed(self):
        with self.assertRaises(ValueError):
            build_graph(FakeLLM('unknown')).invoke({'message': 'hello', 'history': []})


class GeminiTests(unittest.TestCase):
    def test_quota_fails_over_and_cools_down(self):
        def response(status, payload):
            return httpx.Response(status, json=payload, request=httpx.Request('POST', 'https://example.com'))
        with patch('chat.gemini.gemini_keys', return_value=['first', 'second']), patch('chat.gemini.httpx.post', side_effect=[response(429, {}), response(200, {'output_text': 'OK'}), response(200, {'output_text': 'Again'})]) as post:
            gemini = Gemini()
            self.assertEqual(gemini.generate('hello', 'system'), 'OK')
            self.assertEqual(gemini.generate('hello', 'system'), 'Again')
            self.assertEqual([call.kwargs['headers']['x-goog-api-key'] for call in post.call_args_list], ['first', 'second', 'second'])

    def test_missing_key(self):
        with patch('chat.gemini.gemini_keys', return_value=[]):
            with self.assertRaises(ProviderError):
                Gemini().generate('hello', 'system')


class ApiTests(unittest.TestCase):
    def test_history_limit_and_source_metadata_validation(self):
        client = TestClient(main.app)
        history = [{'role': 'user', 'content': 'hello'}] * 9
        self.assertEqual(client.post('/api/chat', json={'message': 'hi', 'history': history}).status_code, 422)
        history = [{'role': 'assistant', 'content': 'hi', 'sources': [{'name': 'Profile', 'section': 'Info', 'content': 'raw text'}]}]
        self.assertEqual(client.post('/api/chat', json={'message': 'hi', 'history': history}).status_code, 422)

    def test_retrieved_source_metadata_excludes_content(self):
        client = TestClient(main.app)
        with patch('chat.chunk_builder.documents', return_value=[{'name': 'Profile', 'section': 'Info', 'content': 'private raw text'}]), patch.object(main, 'graph', build_graph(FakeLLM('personal'))):
            response = client.post('/api/chat', json={'message': 'Who is Yue?'})
        self.assertEqual(response.json()['sources'], [{'name': 'Profile', 'section': 'Info'}])
        self.assertNotIn('private raw text', response.text)

    def test_endpoint_and_validation(self):
        client = TestClient(main.app)
        with patch.object(main, 'graph', build_graph(FakeLLM('general'))):
            response = client.post('/api/chat', json={'message': 'Hello'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'answer': 'Test answer', 'intent': 'general', 'sources': []})
        self.assertEqual(client.post('/api/chat', json={'message': '  '}).status_code, 422)
        self.assertEqual(client.post('/api/chat', json={'message': 'hi', 'history': [{'role': 'system', 'content': 'x'}]}).status_code, 422)


if __name__ == '__main__':
    unittest.main()


class StreamTests(unittest.TestCase):
    def test_stream_events_and_session_history(self):
        import json
        from chat.session_store import SessionStore
        class StreamLLM(FakeLLM):
            def generate(self, prompt, instruction, *, purpose='answer', tools=None):
                self.calls.append((prompt, instruction))
                return []
            def stream_answer(self, prompt, instruction, on_delta):
                self.calls.append((prompt, instruction))
                on_delta('Hello ')
                on_delta('there')
                return 'Hello there'
        llm = StreamLLM('general')
        store = SessionStore()
        client = TestClient(main.app)
        with patch.object(main, 'graph', build_graph(llm)), patch('chat.session_store.store', store):
            first = client.post('/api/chat/stream', json={'message': 'Hi'})
            self.assertEqual(first.status_code, 200)
            self.assertIn('event: status', first.text)
            self.assertIn('event: answer\ndata: {"text": "Hello "}', first.text)
            self.assertIn('event: sources', first.text)
            self.assertIn('event: done', first.text)
            session = json.loads(first.text.split('data: ', 1)[1].split('\n', 1)[0])['session_id']
            second = client.post('/api/chat/stream', json={'message': 'What did I say?', 'session_id': session})
            self.assertEqual(second.status_code, 200)
            self.assertIn('Hello there', llm.calls[-1][0])
            self.assertIn('Hi', llm.calls[-1][0])

    def test_completed_turn_does_not_unlock_a_followup_request(self):
        from chat.session_store import SessionStore

        class InterleavedStore(SessionStore):
            def __init__(self):
                super().__init__()
                self.started_followup = False

            def finish(self, session_id, turn=None):
                super().finish(session_id, turn)
                if turn is not None and not self.started_followup:
                    self.started_followup = True
                    self.begin(session_id)

        class ResultGraph:
            def invoke(self, state, config):
                return {'answer': 'Hello', 'intent': 'general', 'sources': []}

        store = InterleavedStore()
        with patch.object(main, 'graph', ResultGraph()), patch('chat.session_store.store', store):
            response = TestClient(main.app).post('/api/chat/stream', json={'message': 'Hi'})
        self.assertIn('event: done', response.text)
        session_id = next(iter(store._sessions))
        with self.assertRaises(RuntimeError):
            store.begin(session_id)
        store.finish(session_id)

    def test_store_retains_only_four_completed_turns(self):
        from chat.session_store import SessionStore
        store = SessionStore()
        sid, _ = store.begin(None)
        for i in range(5):
            store.finish(sid, {'query': str(i), 'answer': 'ok', 'sources': []})
            sid, history = store.begin(sid)
        self.assertEqual([item['query'] for item in history], ['1', '2', '3', '4'])
        store.finish(sid)


class ProviderStreamingTests(unittest.TestCase):
    def test_only_model_text_deltas_are_published(self):
        from contextlib import contextmanager
        import json
        class Response:
            status_code = 200
            is_success = True
            def iter_lines(self):
                events = [
                    {'event_type': 'step.start', 'index': 0, 'step': {'type': 'thought'}},
                    {'event_type': 'step.delta', 'index': 0, 'delta': {'type': 'text', 'text': 'hidden'}},
                    {'event_type': 'step.start', 'index': 1, 'step': {'type': 'model_output'}},
                    {'event_type': 'step.delta', 'index': 1, 'delta': {'type': 'text', 'text': 'hello'}},
                    {'event_type': 'interaction.completed', 'interaction': {'status': 'completed'}},
                ]
                for event in events:
                    yield 'data: ' + json.dumps(event)
                    yield ''
        @contextmanager
        def stream(*args, **kwargs):
            yield Response()
        output = []
        with patch('chat.gemini.gemini_keys', return_value=['key']), patch('chat.gemini.httpx.stream', side_effect=stream):
            answer = Gemini().stream_answer('hello', 'system', output.append)
        self.assertEqual(answer, 'hello')
        self.assertEqual(output, ['hello'])


class KeyFailoverTests(unittest.TestCase):
    def test_all_keys_exhausted_for_routing(self):
        def res(code):
            return httpx.Response(code, json={}, request=httpx.Request('POST', 'https://example.com'))
        with patch('chat.gemini.gemini_keys', return_value=['key1', 'key2', 'key3']), patch('chat.gemini.httpx.post', side_effect=[res(401), res(403), res(429)]) as post:
            with self.assertRaises(ProviderError):
                Gemini().generate('hi', 'system', purpose='routing')
            self.assertEqual([c.kwargs['headers']['x-goog-api-key'] for c in post.call_args_list], ['key1', 'key2', 'key3'])

    def test_stream_fails_over_and_all_keys_exhausted(self):
        from contextlib import contextmanager
        import json
        class Response:
            def __init__(self, status):
                self.status_code = status
                self.is_success = status == 200
            def iter_lines(self):
                for event in [{'event_type': 'step.start', 'index': 0, 'step': {'type': 'model_output'}}, {'event_type': 'step.delta', 'index': 0, 'delta': {'type': 'text', 'text': 'OK'}}, {'event_type': 'interaction.completed', 'interaction': {'status': 'completed'}}]:
                    yield 'data: ' + json.dumps(event)
                    yield ''
        statuses = iter([429, 403, 200])
        seen = []
        @contextmanager
        def stream(*args, **kwargs):
            seen.append(kwargs['headers']['x-goog-api-key'])
            yield Response(next(statuses))
        with patch('chat.gemini.gemini_keys', return_value=['key1', 'key2', 'key3']), patch('chat.gemini.httpx.stream', side_effect=stream):
            self.assertEqual(Gemini().stream_answer('hi', 'system', lambda text: None), 'OK')
        self.assertEqual(seen, ['key1', 'key2', 'key3'])
        statuses = iter([401, 403, 429])
        with patch('chat.gemini.gemini_keys', return_value=['key1', 'key2', 'key3']), patch('chat.gemini.httpx.stream', side_effect=stream):
            with self.assertRaises(ProviderError):
                Gemini().stream_answer('hi', 'system', lambda text: None)

    def test_unavailable_message_in_json_and_sse(self):
        class BrokenGraph:
            def invoke(self, *args, **kwargs):
                raise ProviderError('private provider detail')
        client = TestClient(main.app)
        with patch.object(main, 'graph', BrokenGraph()):
            regular = client.post('/api/chat', json={'message': 'hello'})
            stream = client.post('/api/chat/stream', json={'message': 'hello'})
        self.assertEqual(regular.status_code, 503)
        self.assertEqual(regular.json()['detail'], main.UNAVAILABLE_MESSAGE)
        self.assertIn(main.UNAVAILABLE_MESSAGE, stream.text)
        self.assertNotIn('private provider detail', stream.text)
        self.assertIn('event: error', stream.text)

    def test_key_names_sorted_and_duplicates_removed(self):
        from chat.config import gemini_keys
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'main', 'GEMINI_API_KEY_BACKUP_3': 'three', 'GEMINI_API_KEY_BACKUP_1': 'one', 'GEMINI_API_KEY_BACKUP_2': 'one', 'GEMINI_API_KEY_BACKUP_10': 'ten'}, clear=True):
            self.assertEqual(gemini_keys(), ['main', 'one', 'three', 'ten'])


class ErrorLoggingTests(unittest.TestCase):
    def test_stream_logs_the_original_exception(self):
        class BrokenGraph:
            def invoke(self, *args, **kwargs):
                raise ValueError('diagnostic failure')
        with patch.object(main, 'graph', BrokenGraph()), self.assertLogs('uvicorn.error', level='ERROR') as captured:
            response = TestClient(main.app).post('/api/chat/stream', json={'message': 'hello'})
        self.assertIn('diagnostic failure', '\n'.join(captured.output))
        self.assertIn('event: error', response.text)
        self.assertNotIn('diagnostic failure', response.text)

    def test_gemini_failure_includes_http_code_without_key(self):
        response = httpx.Response(500, json={}, request=httpx.Request('POST', 'https://example.com'))
        with patch('chat.gemini.gemini_keys', return_value=['secret-test-key']), patch('chat.gemini.httpx.post', return_value=response):
            with self.assertRaises(ProviderError) as raised:
                Gemini().generate('hello', 'system')
        self.assertIn('HTTP 500', str(raised.exception))
        self.assertNotIn('secret-test-key', str(raised.exception))


class StreamEndMarkerTests(unittest.TestCase):
    def test_done_marker_after_completion_does_not_fail(self):
        from contextlib import contextmanager
        import json
        class Response:
            status_code = 200
            is_success = True
            def iter_lines(self):
                for event in [
                    {'event_type': 'step.start', 'index': 1, 'step': {'type': 'model_output'}},
                    {'event_type': 'step.delta', 'index': 1, 'delta': {'type': 'text', 'text': 'Hello'}},
                    {'event_type': 'interaction.completed', 'interaction': {'status': 'completed'}},
                ]:
                    yield 'data: ' + json.dumps(event)
                    yield ''
                yield 'data: [DONE]'
                yield ''
        @contextmanager
        def stream(*args, **kwargs):
            yield Response()
        chunks = []
        with patch('chat.gemini.gemini_keys', return_value=['key']), patch('chat.gemini.httpx.stream', side_effect=stream):
            self.assertEqual(Gemini().stream_answer('hi', 'system', chunks.append), 'Hello')
        self.assertEqual(chunks, ['Hello'])

    def test_done_before_completion_is_failure(self):
        from contextlib import contextmanager
        class Response:
            status_code = 200
            is_success = True
            def iter_lines(self):
                yield 'data: [DONE]'
                yield ''
        @contextmanager
        def stream(*args, **kwargs):
            yield Response()
        with patch('chat.gemini.gemini_keys', return_value=['key']), patch('chat.gemini.httpx.stream', side_effect=stream):
            with self.assertRaisesRegex(ProviderError, 'before completion'):
                Gemini().stream_answer('hi', 'system', lambda text: None)
