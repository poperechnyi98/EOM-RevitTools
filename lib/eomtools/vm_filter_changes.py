# -*- coding: utf-8 -*-
"""View-local edits. Keep the original snapshot separate until Revit commits."""


from eomtools import vm_matrix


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
    return result + sorted(added, key=lambda r: (r.get('source_order', -1), r['name'].lower()))


def transfer_colors(styles, current, available):
    # A name may have separate host/link filters. Match the complete filter name.
    attached = dict((r['filter'], r) for r in current)
    changes, skipped = {}, []
    for order, style in enumerate(styles):
        key = style['filter']
        row = attached.get(key)
        target = row or available.get(key)
        if (not target or not target['editable'] or target['name'] != style['name']
                or target.get('legacy_scope') != style.get('legacy_scope')):
            skipped.append(key)
            continue
        if row is not None:
            if row['color'] != style['color'] or row['transparency'] != style['transparency']:
                edit = _draft(changes, row)
                edit['after'].update(color=style['color'][:], transparency=style['transparency'])
            continue
        draft_key = ('attach', key)
        after = dict(_copy_row(style), id=draft_key, editable=True, enabled=True, visible=True,
                     source_order=order, reference=target['uid'], definition=target.get('definition'))
        changes[draft_key] = dict(before=None, after=after)
    return changes, skipped


def add(changes, item):
    name = item['name']
    if name not in changes:
        record = dict(_copy_row(item), id=name, enabled=True, visible=True, editable=True)
        changes[name] = dict(before=None, after=record)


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
        if (before and not edit.get('remove') and shown(before) != shown(after)
                and before['color'] == after['color']
                and before['transparency'] == after['transparency']):
            selected[key] = edit
    return selected


def visibility_changes(row, changes):
    if row['id'] in changes:
        raise ValueError(u'Примените или отмените правку этой строки.')
    single = {}
    toggle_visibility(single, row)
    return single


def toggle_remove(changes, row):
    if 'uid' not in row and row['id'] in changes and changes[row['id']]['before'] is None:
        del changes[row['id']]
        return
    # Preserve any earlier edits so undoing just the removal restores the draft.
    if not row['editable'] or 'uid' not in row:
        raise ValueError(u'Фильтр доступен только для чтения.')
    edit = _draft(changes, row)
    if edit.pop('remove', False):
        if edit['before'] == edit['after']:
            del changes[row['id']]
    else:
        edit['remove'] = True


def toggle_visibility(changes, row):
    if not row['editable'] or 'uid' not in row:
        raise ValueError(u'Фильтр доступен только для чтения.')
    key = row['id']
    change = _draft(changes, row)
    _sync_visibility(change['before'], change['after'], not shown(row))
    if change['after'] == change['before']:
        del changes[key]


def stage(changes, row, field, value):
    if field not in ('enabled', 'color', 'transparency') or not row['editable']:
        raise ValueError(u'Фильтр доступен только для чтения.')
    key = row['id']
    change = _draft(changes, row)
    after = change['after']
    after[field] = value[:] if field == 'color' and value is not None else value
    if change['before'] is not None and field != 'enabled':
        _sync_visibility(change['before'], after, shown(row))
    if after == change['before'] or (change['before'] is None and not after['enabled']):
        del changes[key]


def validate(current, changes):
    indexed = dict((r['id'], r) for r in current)
    names = set(r['name'] for r in current if r['editable'])
    attached = set(r.get('filter') for r in current)
    for key, change in changes.items():
        before, after = change['before'], change['after']
        if before is None:
            free = (after['filter'] not in attached if 'reference' in after else after['name'] not in names)
            ok = not change.get('remove') and free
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


def filter_groups(info, rows):
    # Display loaded worksets first without changing Revit's filter priority.
    groups, order = {}, []
    for row in rows:
        key = ('uid' not in row, sources(info, row))
        if key not in groups:
            order.append(key)
            groups[key] = []
        groups[key].append(row)
    order.sort(key=lambda key: (not key[1], key[0], info['title'] not in key[1]))
    return [(adding, models, groups[adding, models]) for adding, models in order]


def profile_differences(info, colors, current):
    # Compare against the actual filter snapshot.
    # An individual overlay color is not a valid choice for a mixed scope.
    edits, conflicts = {}, {}
    for row in current:
        if not row['editable']:
            continue
        name = row['name']
        titles = sources(info, row)
        if not titles:
            continue
        values = [vm_matrix.resolve(colors, name, title) for title in titles]
        if any(value != values[0] for value in values):
            conflicts[row['id']] = row
            continue
        rgb = values[0]
        if rgb is None or row['color'] == rgb:
            continue
        edit = _draft(edits, row)
        edit['after']['color'] = rgb[:]
        edit['profile'] = True
        edit['overlap'] = bool(row.get('legacy_scope') and name in info['own']
                               and any(name in link['worksets'] for link in info['links']))
    return edits, conflicts


def to_apply(manual, profile_edits):
    # A deliberate edit (including removal) must not apply unrelated colors.
    return dict(manual or profile_edits)


def can_edit_overlay(active, paused, groups):
    return bool(active or (groups and not paused and not any(g['count'] for g in groups)))
