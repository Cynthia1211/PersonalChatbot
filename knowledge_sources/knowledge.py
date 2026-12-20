from chat.config import ROOT, setting
from .embedding import embed, embedding_model
from .markdown import parse_file
from .supabase import DatabaseError, request

KnowledgeError = DatabaseError


def documents(query=''):
    backend = setting('KNOWLEDGE_BACKEND', 'local').lower()
    if backend == 'local':
        return [chunk for path in sorted((ROOT / 'knowledge_sources' / 'data').glob('*.md')) for chunk in parse_file(path)]
    if backend != 'supabase':
        raise KnowledgeError('Unknown knowledge backend.')
    vector = embed(query, 'RETRIEVAL_QUERY')
    tables = list(dict.fromkeys(t.strip() for t in setting('KNOWLEDGE_TABLES', 'knowledge_documents').split(',') if t.strip()))
    if not tables:
        raise KnowledgeError('KNOWLEDGE_TABLES must list at least one table.')
    results = []
    for table in tables:
        results.extend(request('POST', 'rpc/match_knowledge_table', json={'p_table_name': table, 'query_embedding': vector, 'match_count': 8, 'embedding_model': embedding_model()}))
    return sorted(results, key=lambda item: item['similarity'], reverse=True)[:8]
