# -*- coding: utf-8 -*-
"""Profile migration and routing. No Revit or WPF dependency."""
try:
    unicode
except NameError:
    unicode = str


from copy import deepcopy
from eomtools import vm_matrix as matrix


def _color(value):
    try:
        r, g, b = [max(0, min(255, int(x))) for x in value]
        return [r, g, b]
    except Exception:
        return [128, 128, 128]


def _color_items(values):
    out, seen = [], set()
    for it in values or []:
        if not isinstance(it, dict) or not it.get('name'):
            continue
        scope = it.get('scope') if it.get('scope') in ('own', 'link') else 'link'
        key = (scope, unicode(it['name']))
        if key in seen:
            continue
        seen.add(key)
        out.append({'name': key[1], 'scope': scope, 'enabled': bool(it.get('enabled', True)),
                    'color': _color(it.get('color')),
                    'transparency': max(0, min(100, int(it.get('transparency') or 0)))})
    return out


def normalize(data):
    items, seen = [], {}
    legacy = _color_items(data.get('legacy'))
    old = _color_items(data.get('items'))
    for it in sorted(old, key=lambda x: x['scope'] != 'own'):
        name = it['name']
        if name not in seen:
            items.append(it)
            seen[name] = it
        elif any(seen[name][k] != it[k] for k in ('color', 'enabled', 'transparency')):
            for record in (seen[name], it):
                if record not in legacy:
                    legacy.append(record)
    rows = {}
    raw = data.get('rows')
    for name, row in (raw.items() if isinstance(raw, dict) else []):
        if not name or not isinstance(row, dict):
            continue
        mode = row.get('mode')
        if mode not in ('custom', 'off', 'common'):
            continue
        cells = {}
        for title, value in (row['cells'].items() if isinstance(row.get('cells'), dict) else []):
            if value in ('off', 'common'):
                cells[unicode(title).lower()] = value
            elif isinstance(value, (tuple, list)) and len(value) == 3:
                cells[unicode(title).lower()] = _color(value)
        clean = dict(mode=mode, cells=cells)
        if isinstance(row.get('muted'), list) and row['muted']:
            clean['muted'] = sorted(set(unicode(model).lower() for model in row['muted'] if model))
        for key in ('alpha', 'last'):
            data_map = row.get(key)
            if isinstance(data_map, dict) and data_map:
                clean[key] = dict((unicode(model).lower(),
                                   _color(v) if key == 'last' else max(0, min(100, int(v))))
                                  for model,v in data_map.items())
        rows[unicode(name)] = clean
    return dict(items=items, legacy=legacy, rows=rows, split=bool(data.get('split')),
                auto=bool(data.get('auto', True)))


def route(info, colors):
    sources = [(info['title'], set(info['own']))]
    sources.extend((l['title'], set(l['worksets'])) for l in info['links'])
    items = dict((it['name'], it) for it in colors['items'])
    names = set(items)
    if colors.get('split'):
        names.update(colors.get('rows', {}))
    resolve = styles(colors)
    native, paint, managed, special, skipped = {}, {}, set(), set(), 0
    for name in sorted(names):
        files = [title for title, worksets in sources if name in worksets]
        item = items.get(name)
        if not files:
            if item and item['enabled']:
                skipped += 1
            continue
        mode = matrix.mode(colors, name)
        if mode == 'custom' and not any(matrix.is_target(title) for title in files):
            mode = 'common'
        if mode == 'common':
            if item:
                managed.add(name)
                if item['enabled']:
                    native[name] = item
            continue
        managed.add(name)
        special.add(name)
        if mode == 'off':
            continue
        for title in files:
            pair = resolve(title, name)
            if pair is not None:
                paint[(matrix.key(title), name)] = pair
    return dict(native=native, paint=paint, managed=managed, special=special, skipped=skipped)


def preview_only(plan, count, removed, allow_template):
    return bool(count and (count > 1 or not allow_template)
                and plan['special'].intersection(removed))


def guard_template(plan, count, removed):
    if count > 1 and plan['special'].intersection(removed):
        raise ValueError(u'Фильтрами управляет общий шаблон ({0} видов). '
                         u'Откройте вид без общего шаблона фильтров.'.format(count))


def styles(colors, managed=None):
    # Preserve the applied scheme across link reloads and later editor changes.
    saved = deepcopy(colors)
    transparency = dict((it['name'], it['transparency']) for it in saved['items'])

    def resolve(title, name):
        if managed is not None and name not in managed:
            return None
        if matrix.mode(saved, name) != 'custom':
            return None
        rgb = matrix.resolve(saved, name, title)
        if rgb is not None:
            alpha = saved['rows'][name].get('alpha', {}) if matrix.is_target(title) else {}
            return (rgb, alpha.get(matrix.key(title), transparency.get(name, 0)))
    return resolve


def panel_rows(info, colors):
    if not colors.get('split'):
        return []
    mat = matrix.Matrix(info, colors, [[128,128,128]])
    result = []
    for model in mat.columns:
        for name in sorted(mat.rows):
            if not mat.in_panel(name, model):
                continue
            rgb = matrix.resolve(colors, name, model)
            value = mat.value(name, model)
            fallback = mat.items[name]['color'] if value == 'common' else value
            result.append(dict(name=name, model=model, title=mat.titles[model],
                               color=rgb or fallback, enabled=bool(rgb),
                               transparency=mat.opacity(name, model)))
    return result


def same_overlay(info, previous, current):
    if not previous or previous.get('auto') != current.get('auto'):
        return False
    a, b = route(info, previous), route(info, current)
    return a['special'] == b['special'] and a['paint'] == b['paint']


def profile_rows(rows):
    # A legacy profile can store one value per scope and workset.
    by_key, unique, conflicts = {}, [], set()
    for row in rows:
        key = (row['name'], row['scope'])
        value = (row['color'], row['transparency'])
        if key not in by_key:
            by_key[key] = value
            unique.append(row)
        elif by_key[key] != value:
            conflicts.add(row['name'])
    return [r for r in unique if r['name'] not in conflicts], sorted(conflicts)


def view_defaults(colors, rows):
    # View-local seed for the editor. Never flatten distinct host/link styles.
    known = set(it['name'] for it in colors['items']) | set(colors.get('rows', {}))
    candidates = {}
    for row in rows:
        if row['editable'] and row['name'] not in known and row['color']:
            item = dict((k, row[k]) for k in ('name','color','transparency','scope','enabled'))
            items = candidates.setdefault(row['name'], [])
            items.append(item)
    result = deepcopy(colors)
    for name in sorted(candidates):
        items = candidates[name]
        if all(all(it[k] == items[0][k] for k in ('color','transparency','enabled'))
               for it in items):
            result['items'].append(deepcopy(items[0]))
    return result


def edited_profile(saved, initial, edited):
    # Merely opening and saving the editor must not copy this view into other views.
    known = set(it['name'] for it in saved['items'])
    seeds = dict((it['name'], it) for it in initial['items'] if it['name'] not in known)
    keep = [it for it in edited['items'] if it != seeds.get(it['name'])
            or it['name'] in edited.get('rows', {})]
    return dict(edited, items=keep)


def take(colors, rows):
    names = set(r['name'] for r in rows)
    keep = [it for it in colors['items'] if it['name'] not in names]
    items = [dict(name=r['name'], scope=r['scope'], enabled=True,
                  color=r['color'] or [128,128,128], transparency=r['transparency']) for r in rows]
    return normalize(dict(colors, items=items + keep))


def panel_groups(info, colors):
    """One summary per file, preserving rows for drill-down."""
    groups = []
    for row in panel_rows(info, colors):
        if not groups or groups[-1]['model'] != row['model']:
            groups.append(dict(model=row['model'], name=row['title'], title=row['title'], members=[]))
        groups[-1]['members'].append(row)
    for group in groups:
        rows = group['members']
        group['names'] = [r['name'] for r in rows]
        count = sum(1 for r in rows if r['enabled'])
        group['count'] = count
        group['enabled'] = None if 0 < count < len(rows) else bool(count)
        for key in ('color', 'transparency'):
            first = rows[0][key]
            group[key] = first if all(r[key] == first for r in rows) else None
    return groups
