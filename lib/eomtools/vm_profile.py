# -*- coding: utf-8 -*-
"""View Manager: профиль настроек пользователя.

Профиль хранится в %APPDATA%\\pyRevit\\EOMViewManager_profile.json и
подхватывается при каждом запуске. Копию можно сохранить в любой файл и
загрузить обратно (кнопки в панели). Группы хранят ИМЕНА рабочих наборов,
поэтому один профиль работает во всех проектах.
"""
try:
    unicode
except NameError:
    unicode = str

import copy
import fnmatch
import io
import json
from eomtools import vm_scheme
import os

FILE_NAME = 'EOMViewManager_profile.json'
VERSION = 1

OTHER_SECTION = u'Прочие'


def new_section(name, worksets=None, patterns=None, rest=False):
    return {'name': name, 'worksets': list(worksets or []), 'patterns': list(patterns or []),
            'hidden': False, 'rest': rest}


def default_sections():
    """Группы списка рабочих наборов по умолчанию (как было раньше — по префиксу)."""
    return [new_section(u'0 — Связи', patterns=[u'0_*']),
            new_section(u'1 — Второстепенные', patterns=[u'1_*']),
            new_section(u'2 — ЭОМ', patterns=[u'2_*']),
            new_section(OTHER_SECTION, rest=True)]


def default():
    return {'version': VERSION, 'allow_template': False,
            # Один список для кнопок и разделов. Явное назначение важнее маски.
            'groups': default_sections(),
            'collapsed': [], 'unpinned_filters': [],
            'categories': {'model': [], 'annotation': []},
            # как сокращать имена рабочих наборов на плитках (только показ)
            'workset_names': {'rules': []},
            # вкладка «Цвета»: окраска по рабочим наборам (в т.ч. внутри связей).
            # items: {'name', 'scope': 'own'|'link', 'enabled', 'color': [r,g,b], 'transparency'}
            'colors': dict(items=[], rows={}, split=False, auto=True, legacy=[]),
            # вкладка «Шаблоны вида»: папка с файлами шаблонов
            'templates_folder': u''}


def _rules(values):
    out = []
    for r in values or []:
        if isinstance(r, dict) and r.get('find'):
            out.append({'find': unicode(r['find']), 'replace': unicode(r.get('replace') or u'')})
    return out


def path():
    appdata = os.environ.get('APPDATA') or os.path.expanduser('~')
    folder = os.path.join(appdata, 'pyRevit')
    if not os.path.isdir(folder):
        os.makedirs(folder)
    return os.path.join(folder, FILE_NAME)


def _names(values):
    out = []
    for v in values or []:
        if isinstance(v, (str, unicode)) and v and v not in out:
            out.append(unicode(v))
    return out


def normalize(data):
    """Привести загруженный JSON к ожидаемому виду; лишнее отбросить."""
    if not isinstance(data, dict):
        raise ValueError(u'Файл не похож на профиль View Manager.')
    if data.get('format') == 'ViewManager.Colors':
        raise ValueError(u'Это файл цветов. Откройте «Цвета» → «Загрузить цвета».')
    result = default()
    result['allow_template'] = bool(data.get('allow_template', False))
    # В старых профилях кнопки и разделы были независимы. Если кнопки
    # не настроены, переносим прежнюю раскладку, включая маски и скрытие.
    groups = data.get('groups')
    legacy = not groups and isinstance(data.get('sections'), list)
    if legacy:
        groups = data['sections']
    if isinstance(groups, list):
        result['groups'] = []
        for g in groups:
            if not isinstance(g, dict) or not g.get('name'):
                continue
            patterns = _names(g.get('patterns'))
            rest = bool(g.get('rest', legacy and not patterns and 'worksets' not in g))
            group = new_section(unicode(g['name']), _names(g.get('worksets')), patterns, rest)
            group['hidden'] = bool(g.get('hidden', False))
            result['groups'].append(group)
    result['collapsed'] = _names(data.get('collapsed'))
    result['unpinned_filters'] = _names(data.get('unpinned_filters'))
    cats = data.get('categories') or {}
    if isinstance(cats, dict):
        result['categories']['model'] = _names(cats.get('model'))
        result['categories']['annotation'] = _names(cats.get('annotation'))
    naming = data.get('workset_names')
    if isinstance(naming, dict):
        result['workset_names'] = {'rules': _rules(naming.get('rules'))}
    colors = data.get('colors')
    if isinstance(colors, dict):
        result['colors'] = vm_scheme.normalize(colors)
    result['templates_folder'] = unicode(data.get('templates_folder') or u'').strip()
    return result


def short_workset_name(name, naming):
    """Имя рабочего набора для плитки по правилам «Наименование РБ»."""
    text = name
    for rule in naming.get('rules', []):
        text = text.replace(rule['find'], rule['replace'])
    text = u' '.join(text.split())
    return text or name


def _pattern_score(pattern, name):
    """Насколько правило подходит к имени РБ: None — не подходит, иначе «точность»
    (число значащих символов правила). Без * и ? — поиск подстроки, с ними — маска
    на всё имя. Регистр не важен."""
    pat = pattern.strip().lower()
    if not pat:
        return None
    low = name.lower()
    if '*' in pat or '?' in pat:
        ok = fnmatch.fnmatchcase(low, pat)
    else:
        ok = pat in low
    if not ok:
        return None
    return len(pat.replace('*', u'').replace('?', u''))


def auto_section(name, sections):
    """Группа для РБ, который никуда не перетащен вручную: по маске (побеждает самая
    точная — длинная, при равенстве — выше по списку), иначе группа «всё остальное»,
    иначе None (показывается как «Прочие»)."""
    best, best_score = None, -1
    for i, s in enumerate(sections):
        for pat in s.get('patterns', []):
            score = _pattern_score(pat, name)
            if score is not None and score > best_score:
                best, best_score = i, score
    if best is not None:
        return best
    for i, s in enumerate(sections):
        if s.get('rest'):
            return i
    return None


def section_members(names, sections):
    """{индекс группы или None: [(имя, 'manual'|'auto')]} в порядке names.

    Перетащенный вручную РБ может быть в нескольких группах сразу и тогда не попадает
    ни в одну группу автоматически."""
    manual = [set(s['worksets']) for s in sections]
    members = {}
    for name in names:
        hits = [i for i, ws in enumerate(manual) if name in ws]
        if hits:
            for i in hits:
                members.setdefault(i, []).append((name, 'manual'))
        else:
            members.setdefault(auto_section(name, sections), []).append((name, 'auto'))
    return members


def split_sections(names, sections):
    """[(индекс группы или None, [имена])] в порядке групп; пустые пропускаются."""
    members = section_members(names, sections)
    order = [i for i in range(len(sections)) if i in members]
    if None in members:
        order.append(None)
    return [(i, [n for n, _ in members[i]]) for i in order]


def read_file(file_path):
    with io.open(file_path, 'r', encoding='utf-8-sig') as f:
        return normalize(json.load(f))


def write_file(file_path, data):
    text = json.dumps(normalize(copy.deepcopy(data)), ensure_ascii=False, indent=2)
    if not isinstance(text, unicode):
        text = text.decode('utf-8')
    with io.open(file_path, 'w', encoding='utf-8') as f:
        f.write(text)


def load():
    try:
        return read_file(path())
    except Exception:
        return default()


def save(data, preserve_folder=False):
    # Другой экземпляр Revit мог изменить папку после открытия этой панели.
    # Не подменяем путь в уже показанном списке файлов при обычной записи.
    target = path()
    if preserve_folder and os.path.isfile(target):
        folder = read_file(target)['templates_folder']
        if folder:
            data = dict(data, templates_folder=folder)
    write_file(target, data)
