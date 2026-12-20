"""Create a new version of an existing Markdown source."""
from pathlib import Path
from source_manager import run

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Match the SOURCE_ID used when the source was first inserted.
MARKDOWN_FILE = PROJECT_ROOT / 'knowledge_sources' / 'data' / 'profile.md'
TABLE_NAME = 'knowledge_documents'  # Must already exist and be registered in Supabase.
SOURCE_ID = 'profile.md'

if __name__ == '__main__':
    run('update', markdown_file=MARKDOWN_FILE, source_id=SOURCE_ID, table_name=TABLE_NAME)
