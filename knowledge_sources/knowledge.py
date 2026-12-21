from chat.config import ROOT, setting
from .embedding import embed, embedding_model
from .hybrid_search import fuse_candidates
from .markdown import parse_file
from .supabase import DatabaseError, request

KnowledgeError = DatabaseError


def documents(query=''):
    backend = setting('KNOWLEDGE_BACKEND', 'local').lower()
    if backend == 'local':
        return [chunk for path in sorted((ROOT / 'knowledge_sources' / 'data').glob('*.md')) for chunk in parse_file(path)]
    if backend != 'supabase':
        raise KnowledgeError('Unknown knowledge backend.')
    mode = setting('KNOWLEDGE_SEARCH_MODE', 'vector').lower()
    if mode not in ('vector', 'hybrid'):
        raise KnowledgeError('KNOWLEDGE_SEARCH_MODE must be vector or hybrid.')
    tables = list(dict.fromkeys(t.strip() for t in setting('KNOWLEDGE_TABLES', 'knowledge_documents').split(',') if t.strip()))
    if not tables:
        raise KnowledgeError('KNOWLEDGE_TABLES must list at least one table.')
    vector = embed(query, 'RETRIEVAL_QUERY')
    model = embedding_model()
    vector_candidates, keyword_candidates = [], []
    for table in tables:
        matches = request('POST', 'rpc/match_knowledge_table', json={'p_table_name': table, 'query_embedding': vector, 'match_count': 20 if mode == 'hybrid' else 8, 'embedding_model': model})
        vector_candidates.extend((table, row) for row in matches)
        if mode == 'hybrid':
            matches = request('POST', 'rpc/match_knowledge_keyword_table', json={'p_table_name': table, 'query_text': query, 'match_count': 20, 'embedding_model': model})
            keyword_candidates.extend((table, row) for row in matches)
    if mode == 'hybrid':
        return fuse_candidates(vector_candidates, keyword_candidates)
    return sorted((row for _, row in vector_candidates), key=lambda item: item['similarity'], reverse=True)[:8]
