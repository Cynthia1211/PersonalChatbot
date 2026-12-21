import unittest
from unittest.mock import patch

from knowledge_sources.hybrid_search import fuse_candidates
from knowledge_sources.knowledge import KnowledgeError, documents


def candidate(name, section, content, **score):
    return {'name': name, 'section': section, 'content': content, **score}


class HybridSearchTests(unittest.TestCase):
    def test_rrf_combines_global_ranks_and_deduplicates(self):
        vector = [
            ('profiles', candidate('Profile', 'Education', 'Education details', similarity=0.91)),
            ('projects', candidate('Projects', 'Swift', 'Built with Swift', similarity=0.80)),
        ]
        keyword = [
            ('projects', candidate('Projects', 'Game', 'A Swift game', keyword_rank=0.99)),
            ('projects', candidate('Projects', 'Swift', 'Built with Swift', keyword_rank=0.10)),
        ]
        results = fuse_candidates(vector, keyword)
        self.assertEqual([item['section'] for item in results], ['Swift', 'Education', 'Game'])
        self.assertEqual(set(results[0]), {'name', 'section', 'content'})

    def test_empty_keyword_keeps_vector_order_and_distinguishes_tables(self):
        vector = [
            ('a', candidate('Shared', 'Info', 'Same', similarity=0.8)),
            ('b', candidate('Shared', 'Info', 'Same', similarity=0.9)),
        ]
        self.assertEqual(len(fuse_candidates(vector, [])), 2)
        self.assertEqual(len(fuse_candidates(vector, [], limit=1)), 1)

    def test_hybrid_calls_both_methods_for_each_table(self):
        replies = [
            [candidate('Profile', 'Info', 'General profile', similarity=0.9)],
            [candidate('Profile', 'Info', 'General profile', keyword_rank=0.5)],
            [candidate('Projects', 'iOS', 'Swift app', similarity=0.7)],
            [candidate('Projects', 'iOS', 'Swift app', keyword_rank=0.9)],
        ]
        env = {'KNOWLEDGE_BACKEND': 'supabase', 'KNOWLEDGE_TABLES': 'profiles,projects', 'KNOWLEDGE_SEARCH_MODE': 'hybrid'}
        with patch.dict('os.environ', env), patch('knowledge_sources.knowledge.embed', return_value=[0.1]), patch('knowledge_sources.knowledge.embedding_model', return_value='model'), patch('knowledge_sources.knowledge.request', side_effect=replies) as rpc:
            result = documents('Swift project')
        self.assertEqual(len(result), 2)
        self.assertEqual([call.args[1] for call in rpc.call_args_list], [
            'rpc/match_knowledge_table', 'rpc/match_knowledge_keyword_table',
            'rpc/match_knowledge_table', 'rpc/match_knowledge_keyword_table',
        ])
        self.assertTrue(all(call.kwargs['json']['match_count'] == 20 for call in rpc.call_args_list))
        self.assertEqual(rpc.call_args_list[1].kwargs['json']['query_text'], 'Swift project')

    def test_keyword_failure_is_not_silently_treated_as_hybrid(self):
        env = {'KNOWLEDGE_BACKEND': 'supabase', 'KNOWLEDGE_TABLES': 'profiles', 'KNOWLEDGE_SEARCH_MODE': 'hybrid'}
        with patch.dict('os.environ', env), patch('knowledge_sources.knowledge.embed', return_value=[0.1]), patch('knowledge_sources.knowledge.request', side_effect=[[], KnowledgeError('missing RPC')]):
            with self.assertRaises(KnowledgeError):
                documents('Swift')

    def test_invalid_mode_fails_before_embedding(self):
        with patch.dict('os.environ', {'KNOWLEDGE_BACKEND': 'supabase', 'KNOWLEDGE_SEARCH_MODE': 'wrong'}), patch('knowledge_sources.knowledge.embed') as embedding:
            with self.assertRaises(KnowledgeError):
                documents('Swift')
        embedding.assert_not_called()


if __name__ == '__main__':
    unittest.main()
