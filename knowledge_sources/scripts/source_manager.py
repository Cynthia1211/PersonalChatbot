"""Build all embeddings before an atomic Supabase source version activation."""
import argparse
import hashlib
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from knowledge_sources.embedding import embed, embedding_dimension, embedding_model
from knowledge_sources.markdown import parse_markdown
from knowledge_sources.supabase import request


def run(mode, *, markdown_file, source_id=None, table_name='knowledge_documents'):
    parser = argparse.ArgumentParser(description=f'{mode} a Markdown source')
    parser.add_argument('file', nargs='?', type=Path, help='Optional Markdown file override')
    parser.add_argument('--source-id', help='Stable unique source identifier; defaults to the filename')
    parser.add_argument('--table', default=table_name, help='Registered knowledge table')
    args = parser.parse_args()
    path = args.file or Path(markdown_file)
    source_id = args.source_id or (path.name if args.file is not None else source_id or path.name)
    model = embedding_model()
    dimension = embedding_dimension()
    raw = path.read_bytes()
    chunks = parse_markdown(raw.decode('utf-8'))
    digest = hashlib.sha256(raw).hexdigest()
    current = request('GET', 'sources', params={'select': 'id,current_version,table_name', 'id': f'eq.{source_id}'})
    if mode == 'insert' and current:
        raise SystemExit('Source exists; use update_source.py instead.')
    if mode == 'update' and not current:
        raise SystemExit('Source not found; use insert_source.py first.')
    if current and current[0]['table_name'] != args.table:
        raise SystemExit('Source belongs to a different table; use its original table.')
    if current:
        versions = request('GET', 'source_versions', params={'select': 'content_sha256,embedding_model,embedding_dimension', 'source_id': f'eq.{source_id}', 'version_number': f"eq.{current[0]['current_version']}"})
        if versions and versions[0]['content_sha256'] == digest and versions[0]['embedding_model'] == model and versions[0]['embedding_dimension'] == dimension:
            raise SystemExit('No change: this file matches the active version.')
    for chunk in chunks:
        chunk['embedding'] = embed(f"{chunk['name']}\n{chunk['section']}\n{chunk['content']}", 'RETRIEVAL_DOCUMENT')
    result = request('POST', 'rpc/save_source_version_for_table', json={'p_table_name': args.table, 'p_source_id': source_id, 'p_mode': mode, 'p_expected_version': current[0]['current_version'] if current else None, 'p_content_sha256': digest, 'p_embedding_model': model, 'p_embedding_dimension': dimension, 'p_chunks': chunks})
    print(f"{source_id}: activated version {result}, {len(chunks)} sections.")

if __name__ == '__main__':
    raise SystemExit('Use insert_source.py or update_source.py')
