"""Combine globally ranked vector and PostgreSQL keyword results with RRF."""

RRF_K = 60


def fuse_candidates(vector_candidates, keyword_candidates, limit=8):
    """Candidates are (table_name, row) pairs with similarity or keyword_rank."""
    combined = {}
    for candidates, score_field in ((vector_candidates, 'similarity'), (keyword_candidates, 'keyword_rank')):
        ranked = sorted(candidates, key=lambda item: item[1][score_field], reverse=True)
        seen = set()
        for rank, (table_name, row) in enumerate(ranked, 1):
            # Identical text within a table is equivalent context, even if it
            # originates from multiple active sources with the same headings.
            key = (table_name, row['name'], row['section'], row['content'])
            if key in seen:
                continue
            seen.add(key)
            if key not in combined:
                combined[key] = {'name': row['name'], 'section': row['section'], 'content': row['content'], '_score': 0.0}
            combined[key]['_score'] += 1 / (RRF_K + rank)
    ranked = sorted(combined.values(), key=lambda item: item['_score'], reverse=True)
    return [{key: row[key] for key in ('name', 'section', 'content')} for row in ranked[:limit]]
