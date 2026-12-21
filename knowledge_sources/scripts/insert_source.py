"""Insert a Markdown source and create its first version."""
from pathlib import Path
from source_manager import run

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Change these before inserting a source. Keep the same SOURCE_ID for updates.
MARKDOWN_FILE = PROJECT_ROOT / 'knowledge_sources' / 'data' / 'faq_and_personal.md'
TABLE_NAME = 'knowledge_documents'  # Must already exist and be registered in Supabase.
SOURCE_ID = 'faq_and_personal.md'

if __name__ == '__main__':
    run('insert', markdown_file=MARKDOWN_FILE, source_id=SOURCE_ID, table_name=TABLE_NAME)
