from knowledge_sources.knowledge import documents


def build_chunks(message, history):
    previous = next((item['content'] for item in reversed(history) if item['role'] == 'user'), '')
    query = f'{previous}\n{message}' if previous else message
    return documents(query)


def source_metadata(chunks):
    result = []
    seen = set()
    for chunk in chunks:
        name, section = chunk.get('name'), chunk.get('section')
        if isinstance(name, str) and isinstance(section, str) and (name, section) not in seen:
            seen.add((name, section))
            result.append({'name': name, 'section': section})
            if len(result) == 20:
                break
    return result
