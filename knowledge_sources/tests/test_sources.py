import os
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from knowledge_sources.markdown import parse_file, parse_markdown
from knowledge_sources.embedding import embed
DIMENSION = 768
from knowledge_sources.supabase import request


class SourceTests(unittest.TestCase):
    def test_all_markdown_is_parseable(self):
        paths = list((Path(__file__).resolve().parents[1] / 'data').glob('*.md'))
        if not paths:
            self.skipTest('Local knowledge sources are not included in the repository')
        for path in paths:
            with self.subTest(path=path):
                chunks = parse_file(path)
                self.assertTrue(all(c['name'] and c['section'] and '### ' in c['content'] for c in chunks))

    def test_parser_rejects_duplicates_and_missing_headings(self):
        for content in ['# Name\n## A\nNo heading', '# Name\n## A\n### X\na\n## A\n### X\nb']:
            with self.assertRaises(ValueError):
                parse_markdown(content)

    def test_embedding_shape_and_failover(self):
        def res(code, body):
            return httpx.Response(code, json=body, request=httpx.Request('POST', 'https://example.com'))
        with patch('knowledge_sources.embedding.gemini_keys', return_value=['one', 'two']), patch('knowledge_sources.embedding.httpx.post', side_effect=[res(429, {}), res(200, {'embedding': {'values': [0.1] * DIMENSION}})]) as post:
            self.assertEqual(len(embed('x', 'RETRIEVAL_DOCUMENT')), DIMENSION)
            self.assertEqual(post.call_args.kwargs['json']['taskType'], 'RETRIEVAL_DOCUMENT')

    def test_new_supabase_key_not_sent_as_bearer(self):
        response = httpx.Response(200, json=[], request=httpx.Request('GET', 'https://example.com'))
        with patch.dict(os.environ, {'SUPABASE_URL': 'https://example.com', 'SUPABASE_SECRET_KEY': 'sb_secret_example'}), patch('knowledge_sources.supabase.httpx.request', return_value=response) as call:
            request('GET', 'sources')
            self.assertEqual(call.call_args.kwargs['headers'], {'apikey': 'sb_secret_example'})

class ModelConfigTests(unittest.TestCase):
    def test_embedding2_uses_instruction_not_task_type(self):
        response = httpx.Response(200, json={'embedding': {'values': [0.1] * DIMENSION}}, request=httpx.Request('POST', 'https://example.com'))
        with patch.dict(os.environ, {'GEMINI_EMBEDDING_MODEL': 'gemini-embedding-2'}), patch('knowledge_sources.embedding.gemini_keys', return_value=['key']), patch('knowledge_sources.embedding.httpx.post', return_value=response) as call:
            embed('hello', 'RETRIEVAL_QUERY')
            body = call.call_args.kwargs['json']
            self.assertNotIn('taskType', body)
            self.assertIn('task: question answering', body['content']['parts'][0]['text'])
            self.assertEqual(body['model'], 'models/gemini-embedding-2')

    def test_model_specific_routing_and_answer(self):
        from chat.gemini import Gemini
        response = httpx.Response(200, json={'output_text': 'ok'}, request=httpx.Request('POST', 'https://example.com'))
        with patch.dict(os.environ, {'GEMINI_ROUTING_MODEL': 'route-model', 'GEMINI_ANSWER_MODEL': 'answer-model'}), patch('chat.gemini.gemini_keys', return_value=['key']), patch('chat.gemini.httpx.post', return_value=response) as call:
            llm = Gemini()
            llm.generate('hi', 'system', purpose='routing')
            llm.generate('hi', 'system', purpose='answer')
            self.assertEqual([c.kwargs['json']['model'] for c in call.call_args_list], ['route-model', 'answer-model'])


class DimensionConfigTests(unittest.TestCase):
    def test_configured_dimension_in_request_and_validation(self):
        response = httpx.Response(200, json={'embedding': {'values': [0.1] * 1536}}, request=httpx.Request('POST', 'https://example.com'))
        with patch.dict(os.environ, {'GEMINI_EMBEDDING_DIMENSION': '1536', 'GEMINI_EMBEDDING_MODEL': 'gemini-embedding-001'}), patch('knowledge_sources.embedding.gemini_keys', return_value=['key']), patch('knowledge_sources.embedding.httpx.post', return_value=response) as call:
            self.assertEqual(len(embed('hello', 'RETRIEVAL_QUERY')), 1536)
            self.assertEqual(call.call_args.kwargs['json']['outputDimensionality'], 1536)

    def test_invalid_dimension_rejected_before_request(self):
        from knowledge_sources.embedding import embedding_dimension
        for value in ('abc', '0', '3073'):
            with patch.dict(os.environ, {'GEMINI_EMBEDDING_DIMENSION': value}), self.assertRaises(ValueError):
                embedding_dimension()

class MultiTableTests(unittest.TestCase):
    def test_query_merges_and_ranks_registered_tables(self):
        from knowledge_sources.knowledge import documents
        with patch.dict(os.environ, {'KNOWLEDGE_BACKEND': 'supabase', 'KNOWLEDGE_TABLES': 'knowledge_documents,knowledge_projects', 'KNOWLEDGE_SEARCH_MODE': 'vector'}), patch('knowledge_sources.knowledge.embed', return_value=[0.1]), patch('knowledge_sources.knowledge.request', side_effect=[[{'name': 'a', 'similarity': 0.2}], [{'name': 'b', 'similarity': 0.9}]]) as rpc:
            result = documents('test')
        self.assertEqual([item['name'] for item in result], ['b', 'a'])
        self.assertEqual([c.kwargs['json']['p_table_name'] for c in rpc.call_args_list], ['knowledge_documents', 'knowledge_projects'])
