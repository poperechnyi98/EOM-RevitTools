# -*- coding: utf-8 -*-
"""Portable, ordered Revit workset filter styles. No model or user identifiers."""
import io
import json

try:
    unicode
except NameError:
    unicode = str

FORMAT = 'ViewManager.Colors'
PREFIX = u'3_ВСЕ_РБ_'


def normalize(data):
    if (not isinstance(data, dict) or data.get('format') != FORMAT
            or data.get('version') != 1 or not isinstance(data.get('filter_colors'), list)):
        raise ValueError(u'Выберите файл цветов View Manager (*.colors.json).')
    rows, seen = [], set()
    for entry in data['filter_colors']:
        try:
            name, key = entry['name'], entry['filter']
            rgb, alpha = entry['color'], entry['transparency']
            scope = entry.get('legacy_scope')
            if (not isinstance(name, (str, unicode)) or not name.strip()
                    or key not in (PREFIX + name, PREFIX + name + u'_связь', PREFIX + name + u'_общий_VM')
                    or key in seen or scope not in (None, 'own', 'link')
                    or not isinstance(rgb, list) or len(rgb) != 3
                    or any(type(n) is not int or not 0 <= n <= 255 for n in rgb)
                    or type(alpha) is not int or not 0 <= alpha <= 100):
                raise ValueError()
        except (TypeError, KeyError, ValueError):
            raise ValueError(u'Некорректная запись в файле цветов, строка {0}.'.format(len(rows)+1))
        seen.add(key)
        rows.append(dict(name=name, filter=key, color=rgb[:], transparency=alpha, legacy_scope=scope))
    return dict(format=FORMAT, version=1, filter_colors=rows)


def export_profile(rows):
    selected = [r for r in rows if r['editable'] and r['color'] is not None
                and r['filter'].startswith(PREFIX)]
    return normalize(dict(format=FORMAT, version=1, filter_colors=selected))


def write_file(path, data):
    text = json.dumps(normalize(data), ensure_ascii=False, indent=2)
    if not isinstance(text, unicode):
        text = text.decode('utf-8')
    with io.open(path, 'w', encoding='utf-8') as output:
        output.write(text)


def read_file(path):
    with io.open(path, 'r', encoding='utf-8-sig') as source:
        return normalize(json.load(source))
