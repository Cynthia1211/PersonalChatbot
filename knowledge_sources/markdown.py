"""Parse # name / ## section / ### content blocks without losing text."""
import re
from pathlib import Path


def parse_markdown(text: str):
    name = section = None
    body = []
    chunks = []
    fenced = False

    def finish():
        if section is not None:
            content = '\n'.join(body).strip()
            if not content or not re.search(r'^###\s+\S', content, re.MULTILINE):
                raise ValueError(f'Section {section!r} must contain a ### heading and content.')
            chunks.append({'name': name, 'section': section, 'content': content})

    for line in text.splitlines():
        if re.match(r'^\s*(```|~~~)', line):
            fenced = not fenced
        if not fenced and re.match(r'^#\s+', line):
            if name is not None or section is not None:
                raise ValueError('A document must have exactly one # name.')
            name = line[2:].strip()
            if not name:
                raise ValueError('Name cannot be empty.')
        elif not fenced and re.match(r'^##\s+', line):
            if not name:
                raise ValueError('A # name must precede all sections.')
            finish()
            section = line[3:].strip()
            if not section:
                raise ValueError('Section cannot be empty.')
            body = []
        elif section is not None:
            body.append(line)
        elif line.strip():
            raise ValueError('Content must be under a ## section.')
    finish()
    if not chunks:
        raise ValueError('Document must contain at least one ## section with ### content.')
    if len({c['section'] for c in chunks}) != len(chunks):
        raise ValueError('Section headings must be unique within each source.')
    return chunks


def parse_file(path: Path):
    return parse_markdown(path.read_text(encoding='utf-8'))
