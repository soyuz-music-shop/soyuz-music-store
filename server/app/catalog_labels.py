"""Public label facets from visible catalog cards. Preserve punctuation in names."""
import unicodedata

UNSPECIFIED = {'', '-', '—', '–', 'нет', 'не указан', 'не указано', 'без лейбла',
               'другой', 'другой лейбл', 'other', 'other label', 'n/a'}

def normalize(value):
    return ' '.join(unicodedata.normalize('NFKC', value).split()) if isinstance(value, str) else ''

def card_labels(specs, publisher):
    fields = {normalize(k).lower(): v for k,v in specs.items()} if isinstance(specs, dict) else {}
    for value in (fields.get('лейбл'), fields.get('музыкальный лейбл'), publisher,
                  fields.get('издатель'), fields.get('издательство')):
        names = {}
        for part in value if isinstance(value, list) else [value]:
            for token in normalize(part).split(';'):
                name = token.strip()
                key = name.lower()
                if key not in UNSPECIFIED:
                    names[key] = name
        if names:
            return names
    return {}

def facets(rows):
    out = {}
    for row in rows:
        for key, name in card_labels(row['specs'], row['publisher']).items():
            current = out.setdefault(key, {'name': name, 'count': 0})
            current['count'] += 1
            if name != name.upper() and name != name.lower() and current['name'] in (name.upper(), name.lower()):
                current['name'] = name
    return sorted(out.values(), key=lambda item: item['name'].lower())
