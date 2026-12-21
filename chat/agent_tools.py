"""Read-only tools exposed to the personal website assistant."""
from .chunk_builder import build_chunks, source_metadata
from .grounded_context import build_context
from .config import setting

TOOL_NAMES = ('search_knowledge', 'get_contact_options', 'get_resume')

TOOL_DECLARATIONS = [
    {'type': 'function', 'name': 'search_knowledge', 'description': 'Search Yue Zhang’s knowledge base for questions about her projects, skills, experience, background, or perspectives. Also use for a request to summarize her resume, as distinct from requesting its file.', 'parameters': {'type': 'object', 'properties': {}}},
    {'type': 'function', 'name': 'get_contact_options', 'description': 'Provide Yue’s contact email and a leave-a-message form link when the visitor asks to contact or message her. This never sends a message.', 'parameters': {'type': 'object', 'properties': {}}},
    {'type': 'function', 'name': 'get_resume', 'description': 'Provide the resume download action only when the visitor explicitly asks to see, get, or download Yue’s resume or CV document, or refers to such a request in a clear follow-up.', 'parameters': {'type': 'object', 'properties': {}}},
]


def search_knowledge(message, history):
    chunks = build_chunks(message, history)
    return {'context': build_context(chunks), 'sources': source_metadata(chunks)}


def get_contact_options():
    return {'contact_email': setting('CONTACT_EMAIL', 'yue.cynthia.zhang@gmail.com'), 'action': {'type': 'open_contact_form'}}


def get_resume():
    return {'type': 'download_resume'}
