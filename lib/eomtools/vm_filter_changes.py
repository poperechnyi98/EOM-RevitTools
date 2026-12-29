# -*- coding: utf-8 -*-
"""View-local edits. Keep the original snapshot separate until Revit commits."""


def _copy_row(row):
    # Revit ids, rule tuples and strings are immutable. RGB values are lists.
    saved = row.copy()
    if row.get('color') is not None:
        saved['color'] = row['color'][:]
    if row.get('fills'):
        saved['fills'] = tuple(v[:] if isinstance(v, list) else v for v in row['fills'])
    return saved


def _draft(changes, row):
    key = row['id']
    if key not in changes:
        changes[key] = dict(before=_copy_row(row), after=_copy_row(row))
    return changes[key]


def rows(current, changes):
    result = [_copy_row(changes[r['id']]['after'] if r['id'] in changes else r)
              for r in current]
    added = [_copy_row(c['after']) for c in changes.values() if c['before'] is None]
    return result + sorted(added, key=lambda r: r['name'].lower())


def add(changes, item):
    name = item['name']
    if name not in changes:
        record = dict(_copy_row(item), id=name, enabled=True, visible=True, editable=True)
        changes[name] = dict(before=None, after=record)


def pin(profile, row, checked):
    excluded = set(profile.get('unpinned_filters', []))
    if checked:
        excluded.discard(row['uid'])
    else:
        excluded.add(row['uid'])
    profile['unpinned_filters'] = sorted(excluded)


def quick_rows(current, profile, show_all):
    excluded = set(profile.get('unpinned_filters', []))
    return [r for r in current if show_all or r.get('uid') not in excluded]


def shown(row):
    # A disabled filter cannot hide its matches even with Visibility unchecked.
    return not row['enabled'] or row['visible']


def _sync_visibility(before, after, show):
    # Undoing a toggle must restore both flags, even for an initially disabled rule.
    styled = any(after[k] != before[k] for k in ('color', 'transparency'))
    if show == shown(before) and not styled:
        after['enabled'], after['visible'] = before['enabled'], before['visible']
    else:
        after['enabled'], after['visible'] = True, show


def duct_target(rows, own):
    selected = [r for r in rows if r['enabled'] and r['name'] == u'2_КНК'
                and r['title'] != own and u'-СС_' in r['title'].upper()]
    return selected[0] if len(selected) == 1 else None


def duct_slider(row):
    # The group slider must route by the selected workset, not its caption.
    return (u'-СС_' in row.get('title', u'').upper() and
            u'2_КНК' in row.get('names', [row.get('name')]))


def reflect_duct_percent(groups, own, percent):
    if percent is None:
        return
    target = duct_target([r for g in groups for r in g['members']], own)
    if target is None:
        return
    target['transparency'] = percent
    for group in groups:
        if group['model'] == target['model']:
            values = set(r['transparency'] for r in group['members'])
            group['transparency'] = percent if len(values) == 1 else None


def duct_count(hits, model):
    if any(title != model or name != u'2_КНК' for title, name, _, _ in hits):
        raise ValueError(u'Фильтр затрагивает другие модели или РБ. Изменения отменены.')
    count = sum(ducts + fittings for _, _, ducts, fittings in hits)
    if not count:
        raise ValueError(u'На виде нет подходящих коробов СС.')
    return count


def display_state(row, changes):
    before = changes.get(row['id'], {}).get('before') or row
    actual, desired = shown(before), shown(row)
    return actual, desired if desired != actual else None


def only_visibility(changes):
    selected = {}
    for key, edit in changes.items():
        before, after = edit['before'], edit['after']
        if (before and shown(before) != shown(after) and before['color'] == after['color']
                and before['transparency'] == after['transparency']):
            selected[key] = edit
    return selected


def visibility_changes(row, changes):
    if row['id'] in changes:
        raise ValueError(u'Примените или отмените правку этой строки.')
    single = {}
    toggle_visibility(single, row)
    return single


def toggle_visibility(changes, row):
    if not row['editable'] or 'uid' not in row:
        raise ValueError(u'Фильтр доступен только для чтения.')
    key = row['id']
    change = _draft(changes, row)
    _sync_visibility(change['before'], change['after'], not shown(row))
    if change['after'] == change['before']:
        del changes[key]


def stage(changes, row, field, value):
    if field not in ('enabled', 'color', 'transparency') or not row['editable'] or not shown(row):
        raise ValueError(u'Фильтр доступен только для чтения.')
    key = row['id']
    change = _draft(changes, row)
    after = change['after']
    after[field] = value[:] if field == 'color' and value is not None else value
    if change['before'] is not None and field != 'enabled':
        _sync_visibility(change['before'], after, True)
    if after == change['before'] or (change['before'] is None and not after['enabled']):
        del changes[key]


def validate(current, changes):
    indexed = dict((r['id'], r) for r in current)
    names = set(r['name'] for r in current if r['editable'])
    for key, change in changes.items():
        before, after = change['before'], change['after']
        if before is None:
            ok = after['name'] not in names
        else:
            ok = (indexed.get(key) == before and before['editable'])
        if not ok:
            raise ValueError(u'Фильтр «{0}» изменился. Отмените правки и обновите список.'
                             .format(after['name']))


def _switchable(current, paused):
    for row in current:
        if not row['editable'] or not row['visible'] or (not paused and row['color'] is None):
            continue
        if paused:
            if paused.get(row['id']) != row['uid'] or row['enabled']:
                continue
        elif not row['enabled']:
            continue
        yield row


def switch_state(current, paused):
    # Checking button availability must not create drafts for every filter.
    if paused and any(_switchable(current, paused)):
        return True, True
    return False, any(_switchable(current, {}))


def switches(current, paused):
    changes = {}
    for row in _switchable(current, paused):
        stage(changes, row, 'enabled', bool(paused))
    return changes


def picker_groups(info, used):
    """Preserve file membership. The filter itself is shared by workset name."""
    models = [(info['title'], info['own'])]
    models.extend((link['title'], link['worksets']) for link in info['links'])
    groups = []
    for title, names in models:
        available = sorted(set(names) - used, key=lambda n: n.lower())
        if available:
            groups.append((title, available))
    return groups


def pick_range(chosen, visible, anchor, key, checked, shift):
    """Shift extends the last plain click in display order, never through hidden rows."""
    if shift and anchor and anchor[0] in visible:
        lo, hi = sorted((visible.index(anchor[0]), visible.index(key)))
        keys, checked = visible[lo:hi + 1], anchor[1]
    else:
        keys, anchor = [key], (key, checked)
    names = set(name for _, name in keys)
    if checked:
        chosen.update(names)
    else:
        chosen.difference_update(names)
    return anchor


def sources(info, row):
    """Files containing this exact name. Legacy split rules have a narrower scope."""
    scope = row.get('legacy_scope')
    name = row['name']
    found = []
    if scope != 'link' and name in info['own']:
        found.append(info['title'])
    if scope != 'own':
        found.extend(link['title'] for link in info['links'] if name in link['worksets'])
    return tuple(found)


def can_edit_overlay(active, paused, groups):
    return bool(active or (groups and not paused and not any(g['count'] for g in groups)))
