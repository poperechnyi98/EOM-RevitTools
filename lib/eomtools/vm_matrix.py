# -*- coding: utf-8 -*-
"""Рабочая копия цветов и правила раскраски. Не зависит от WPF и Revit."""
from __future__ import unicode_literals

import copy


def key(title):
    base = (title or '').replace('\\', '/').rsplit('/', 1)[-1].strip().lower()
    return base[:-4] if base.endswith('.rvt') else base


def is_target(title):
    model = key(title)
    return 'эом' in model or 'сс' in model


def default_row_mode(name, repeated, enabled):
    # A default must not override a saved row or an existing common color.
    if not repeated or enabled:
        return 'common'
    normalized = ' '.join(name.upper().split())
    if normalized.startswith('2_'):
        normalized = normalized[2:]
    if normalized in ('КНК', 'ОКК', 'ОКК (С ДОСТУПОМ)', 'ОКК (БЕЗ ДОСТУПА)'):
        return 'common'
    return 'off'


def mode(colors, name):
    if not colors.get('split'):
        return 'common'
    return colors.get('rows', {}).get(name, {}).get('mode', 'common')


def resolve(colors, name, title):
    """Вернуть RGB либо None для исходной графики, в том числе у смежников."""
    setting = mode(colors, name)
    if setting == 'custom':
        row = colors['rows'][name]
        if key(title) in row.get('muted', ()):
            return None
        cells = row['cells']
        setting = cells.get(key(title), 'common') if is_target(title) else 'common'
    if setting == 'common':
        for item in colors['items']:
            if item['name'] == name:
                return item['color'] if item['enabled'] else None
        return None
    return None if setting == 'off' else setting


class Matrix(object):
    def __init__(self, info, colors, palette):
        self.colors = copy.deepcopy(colors)
        self.rows = self.colors.setdefault('rows', {})
        self.items = dict((item['name'], item) for item in self.colors['items'])
        self.keep = set(self.items)
        self.columns = []
        self.members = {}
        self.titles = {}
        own = set(info['own'])
        sources = [(info['title'], info['own'])]
        sources.extend((link['title'], link['worksets']) for link in info['links'])
        for title, names in sources:
            model = key(title)
            target = is_target(title)
            if target and model not in self.titles:
                self.columns.append(model)
                self.titles[model] = title
            for name in names:
                if name not in self.items:
                    item = {'name': name, 'enabled': False, 'transparency': 0,
                            'scope': 'own' if name in own else 'link',
                            'color': list(palette[len(self.items) % len(palette)])}
                    self.items[name] = item
                    self.colors['items'].append(item)
                if target:
                    members = self.members.setdefault(name, [])
                    if model not in members:
                        members.append(model)

    def names(self, show_all=False, search=''):
        words = search.lower().split()
        return sorted((name for name, models in self.members.items()
                       if (len(models) > 1 or name in self.rows)
                       and (show_all or name.startswith('2_'))
                       and all(word in name.lower() for word in words)),
                      key=lambda name: name.lower())

    def enable(self, name, enabled):
        self.items[name]['enabled'] = enabled
        self.keep.add(name)

    def row_mode(self, name):
        if name in self.rows:
            return self.rows[name]['mode']
        return default_row_mode(name, len(self.members.get(name, ())) > 1,
                                self.items[name]['enabled'])

    def value(self, name, model):
        current = self.row_mode(name)
        if current == 'custom':
            return self.rows[name]['cells'].get(model, 'common')
        return current

    def set_mode(self, name, new_mode):
        old = self.row_mode(name)
        row = self.rows.setdefault(name, {'cells': {}})
        if new_mode == 'common':
            self.enable(name, True)
        elif new_mode == 'custom' and not row['cells'] and old != 'custom':
            row['cells'] = dict.fromkeys(self.members[name], old)
        row['mode'] = new_mode

    def set_cell(self, name, model, value):
        if model not in self.members.get(name, ()):
            raise ValueError('Рабочий набор отсутствует в модели.')
        old = self.row_mode(name)
        self.set_mode(name, 'custom')
        cells = self.rows[name]['cells']
        # Прямая правка сохраняет вид соседей. Скрытые связи не затрагиваем.
        if old != 'custom':
            cells.update(dict.fromkeys(self.members[name], old))
            for current in self.members[name]:
                self.rows[name].get('alpha', {}).pop(current, None)
        cells[model] = value
        muted = self.rows[name].get('muted', [])
        if model in muted:
            muted.remove(model)

    def opacity(self, name, model):
        fallback = self.items[name]['transparency']
        if self.row_mode(name) != 'custom':
            return fallback
        return self.rows[name].get('alpha', {}).get(model, fallback)

    def set_opacity(self, name, model, percent):
        if self.row_mode(name) != 'custom':
            if percent is None:
                return
            self.set_cell(name, model, self.value(name, model))
        alpha = self.rows[name].setdefault('alpha', {})
        if percent is None:
            alpha.pop(model, None)
        else:
            alpha[model] = max(0, min(100, int(percent)))

    def in_panel(self, name, model):
        if self.row_mode(name) != 'custom' or model not in self.members.get(name, ()):
            return False
        value = self.value(name, model)
        return value != 'off' and (value != 'common' or self.items[name]['enabled'])

    def toggle(self, name, model):
        # The panel temporarily mutes a color. Only the settings editor selects Auto.
        if not self.in_panel(name, model):
            raise ValueError('Эта ячейка не участвует в раскраске.')
        muted = self.rows[name].setdefault('muted', [])
        if model in muted:
            muted.remove(model)
        else:
            muted.append(model)

    def edit_model(self, model, names, action, value):
        # Only the individual rows shown under this file belong to the control.
        current = [n for n in self.rows if self.in_panel(n, model)]
        if not current or set(current) != set(names):
            raise ValueError('Изменился состав модели. Обновите список.')
        for name in current:
            if action == 'rgb':
                self.set_cell(name, model, list(value))
            elif action == 'alpha':
                self.set_opacity(name, model, value)
            elif action == 'enable':
                if bool(resolve(self.colors, name, model)) != bool(value):
                    self.toggle(name, model)
            else:
                raise ValueError('Неизвестная команда модели.')

    def column_names(self, model, show_all):
        return [name for name in self.names(show_all) if model in self.members[name]]

    def set_column(self, model, value, show_all):
        names = self.column_names(model, show_all)
        for name in names:
            self.set_cell(name, model, value)
        return len(names)

    def snapshot(self):
        result = dict(self.colors)
        result['items'] = [item for item in self.colors['items']
                           if item['name'] in self.keep or item['name'] in self.rows]
        return copy.deepcopy(result)
