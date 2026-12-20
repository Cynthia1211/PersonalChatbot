import json


def build_context(chunks):
    if len(json.dumps(chunks, ensure_ascii=False)) > 150000:
        raise ValueError('Knowledge base is too large for the current full-context setup.')
    return chunks
