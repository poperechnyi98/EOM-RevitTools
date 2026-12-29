# -*- coding: utf-8 -*-
"""Один фильтр по имени РБ либо визуальная раскраска по файлам."""
try:
    unicode
except NameError:
    unicode = str

from copy import deepcopy
from Autodesk.Revit.DB import (
    BuiltInParameter, Color, ElementId, ElementParameterFilter, FilteredElementCollector,
    FilteredWorksetCollector, FillPatternElement, FilterRule, OverrideGraphicSettings,
    ParameterFilterElement, ParameterFilterRuleFactory,
    ParameterFilterUtilities, RevitLinkInstance, WorksetId, WorksetKind)
from System.Collections.Generic import List

from eomtools import vm_revit, vm_scheme, vm_dc, vm_filter_changes as fc
from eomtools.vm_revit import ViewManagerError, _id_value

PREFIX = u'3_\u0412\u0421\u0415_\u0420\u0411_'
COMMON_SUFFIX = u'_\u043e\u0431\u0449\u0438\u0439_VM'
LINK_SUFFIX = u'_\u0441\u0432\u044f\u0437\u044c'
BAD_CHARS = u'{}[]:\\|;<>?`~'


# ---------- что есть в модели ----------
def scan(doc, own=None):
    """Рабочие наборы нашей модели и загруженных связей.

    {'own': [имена], 'links': [{'title': имя файла связи, 'worksets': [имена]}]}"""
    result = {'own': [], 'links': [], 'title': vm_dc.title(doc)}
    if own is not None:
        result['own'] = list(own)
    elif doc.IsWorkshared:
        result['own'] = sorted((ws.Name for ws in
                                FilteredWorksetCollector(doc).OfKind(WorksetKind.UserWorkset)),
                               key=lambda n: n.lower())
    seen = set()
    for link in FilteredElementCollector(doc).OfClass(RevitLinkInstance):
        ldoc = link.GetLinkDocument()
        if ldoc is None:
            continue
        title = vm_dc.title(ldoc)
        if title in seen:
            continue
        seen.add(title)
        names = []
        if ldoc.IsWorkshared:
            names = sorted((ws.Name for ws in
                            FilteredWorksetCollector(ldoc).OfKind(WorksetKind.UserWorkset)),
                           key=lambda n: n.lower())
        result['links'].append({'title': title, 'worksets': names})
    result['links'].sort(key=lambda x: x['title'].lower())
    return result


def shared_names(info):
    """Имена РБ, которые есть и у нас, и хотя бы в одной связи."""
    own = set(info['own'])
    linked = set()
    for link in info['links']:
        linked.update(link['worksets'])
    return own & linked


def present_names(info):
    """{'own': имена РБ нашей модели, 'link': имена РБ во всех связях}."""
    linked = set()
    for link in info['links']:
        linked.update(link['worksets'])
    return {'own': set(info['own']), 'link': linked}


def missing_items(info, items):
    """Пункты схемы, РБ которых нет в этой модели (в своей области: наша/связи)."""
    present = present_names(info)
    return [it for it in items if it['name'] not in (present['own'] | present['link'])]


def filter_name(item, shared):
    name = PREFIX + item['name']
    for ch in BAD_CHARS:
        name = name.replace(ch, u'_')
    return name


# ---------- применение ----------
def _categories_with(doc, param_ids):
    """Категории, в которых все параметры из param_ids доступны для фильтра."""
    wanted = set(_id_value(p) for p in param_ids)
    cats = List[ElementId]()
    for cid in ParameterFilterUtilities.GetAllFilterableCategories():
        try:
            ids = ParameterFilterUtilities.GetFilterableParametersInCommon(doc, List[ElementId]([cid]))
        except Exception:
            continue
        have = set(_id_value(p) for p in ids)
        if wanted <= have:
            cats.Add(cid)
    return cats


def _equals_rule(param_id, text):
    try:
        return ParameterFilterRuleFactory.CreateEqualsRule(param_id, text)
    except TypeError:
        return ParameterFilterRuleFactory.CreateEqualsRule(param_id, text, True)


def _solid_fill(doc):
    for fp in FilteredElementCollector(doc).OfClass(FillPatternElement):
        if fp.GetFillPattern().IsSolidFill:
            return fp.Id
    return None


def _overrides(item, solid_id):
    r, g, b = item['color']
    color = Color(r, g, b)
    ogs = OverrideGraphicSettings()
    # линии — чёрные и тонкие, чтобы элементы не сливались; цветом — только заливка
    black = Color(0, 0, 0)
    ogs.SetProjectionLineColor(black)
    ogs.SetCutLineColor(black)
    ogs.SetProjectionLineWeight(1)
    ogs.SetCutLineWeight(1)
    if solid_id is not None:
        ogs.SetSurfaceForegroundPatternId(solid_id)
        ogs.SetSurfaceForegroundPatternColor(color)
        ogs.SetCutForegroundPatternId(solid_id)
        ogs.SetCutForegroundPatternColor(color)
    ogs.SetSurfaceTransparency(int(item['transparency']))
    return ogs


def _view_owner(doc, view):
    tg = vm_revit.targets(doc, view)['filters']
    return tg['template'] if tg['controlled'] else view


def parse_filter_name(fname, own_names):
    """Имя фильтра 3_ВСЕ_РБ_… → (имя РБ, 'own'|'link')."""
    ws = fname[len(PREFIX):]
    if ws.endswith(COMMON_SUFFIX):
        ws = ws[:-len(COMMON_SUFFIX)]
    elif ws.endswith(LINK_SUFFIX):
        return ws[:-len(LINK_SUFFIX)], 'link'
    return ws, ('own' if ws in own_names else 'link')


def _rgb(color):
    try:
        if color is not None and color.IsValid:
            return [int(color.Red), int(color.Green), int(color.Blue)]
    except Exception:
        pass
    return None


def target_key(doc, view, owner):
    return doc.GetHashCode(), view.UniqueId, owner.UniqueId


def _rule_name(doc, f):
    """Match only a workset equality, optionally paired with the old host marker."""
    def unpack(ef):
        if isinstance(ef, ElementParameterFilter) and not ef.Inverted:
            return list(ef.GetRules())
        if ef.GetType().Name == 'LogicalAndFilter':
            return [r for part in ef.GetFilters() for r in unpack(part)]
        raise ValueError()
    try:
        parts = unpack(f.GetElementFilter())
        if len(parts) == 2:
            for rule in parts:
                if rule.GetType().Name in ('HasValueFilterRule', 'FilterHasValueRule'):
                    marker = doc.GetElement(rule.GetRuleParameter())
                    if marker and marker.Name == u'SMNX_\u0424\u0438\u043b\u044c\u0442\u0440':
                        parts.remove(rule)
                    break
        if len(parts) == 1:
            rule = parts[0]
            if _id_value(rule.GetRuleParameter()) != int(BuiltInParameter.ELEM_PARTITION_PARAM):
                return None
            evaluator = rule.GetEvaluator().GetType().Name
            if evaluator == 'FilterStringEquals':
                name = rule.RuleString
            elif evaluator == 'FilterNumericEquals' and rule.GetType().Name == 'FilterIntegerRule':
                ws = doc.GetWorksetTable().GetWorkset(WorksetId(rule.RuleValue))
                if not ws:
                    return None
                name = ws.Name
            else:
                return None
            if f.Name in _definition_names(name):
                return name
    except Exception:
        pass  # Non-parameter, inverted or unsupported definition: read only.
    return None


def _snapshot_rules(f):
    def parameters(ef):
        if hasattr(ef, 'GetFilters'):
            return [pid for child in ef.GetFilters() for pid in parameters(child)]
        return [_id_value(rule.GetRuleParameter()) for rule in ef.GetRules()]
    return (tuple(sorted(_id_value(cid) for cid in f.GetCategories())),
            tuple(sorted(parameters(f.GetElementFilter()))))


def view_filters(doc, view, own_names, owner=None):
    if owner is None:
        owner = _view_owner(doc, view)
    result = []
    for fid in owner.GetOrderedFilters():
        f = doc.GetElement(fid)
        if not f.Name.startswith(PREFIX):
            continue
        ogs = owner.GetFilterOverrides(fid)
        color = (_rgb(ogs.SurfaceForegroundPatternColor) or _rgb(ogs.CutForegroundPatternColor)
                 or _rgb(ogs.ProjectionLineColor) or _rgb(ogs.CutLineColor))
        name = _rule_name(doc, f)
        fallback, scope = parse_filter_name(f.Name, own_names)
        if name:
            scope = ('link' if f.Name == _definition_names(name)[1] or name not in own_names
                     else 'own')
        definition = _snapshot_rules(f) if name else None
        legacy_scope = None
        if name and f.Name == _definition_names(name)[1]:
            legacy_scope = 'link'
        elif definition and len(definition[1]) > 1:
            legacy_scope = 'own'
        result.append(dict(id=_id_value(fid), uid=f.UniqueId, filter=f.Name, name=name or fallback,
                           definition=definition, legacy_scope=legacy_scope,
                           fills=(_rgb(ogs.SurfaceForegroundPatternColor), _rgb(ogs.CutForegroundPatternColor),
                                  _id_value(ogs.SurfaceForegroundPatternId), _id_value(ogs.CutForegroundPatternId)),
                           scope=scope, editable=bool(name), visible=owner.GetFilterVisibility(fid),
                           enabled=owner.GetIsFilterEnabled(fid), color=color,
                           transparency=int(ogs.Transparency)))
    return result


def _matches_workset(f, name):
    """Reuse only an existing exact single-rule workset definition."""
    try:
        if f.Name not in _definition_names(name):
            return False
        ef = f.GetElementFilter()
        if not isinstance(ef, ElementParameterFilter) or ef.Inverted:
            return False
        rules = list(ef.GetRules())
        if len(rules) != 1:
            return False
        r = rules[0]
        return (_id_value(r.GetRuleParameter()) == int(BuiltInParameter.ELEM_PARTITION_PARAM)
                and r.GetEvaluator().GetType().Name == 'FilterStringEquals'
                and r.RuleString == name)
    except Exception:
        return False


def _definition_names(name):
    base = filter_name({'name': name}, None)
    return (base, base + LINK_SUFFIX, base + COMMON_SUFFIX)


def _scene(view, colors, plan, allow_empty=False, reuse=False):
    scene = vm_dc.prepare(view, vm_scheme.styles(colors, plan['special']),
                          colors.get('auto', True), allow_empty=allow_empty, reuse=reuse)
    scene.vm_colors = deepcopy(colors)
    return scene


def preview(uidoc, colors, plan, reuse=False):
    """Update just the session layer. Never edit view or template filters here."""
    if plan['paint']:
        vm_dc.show(uidoc, _scene(uidoc.ActiveView, colors, plan, allow_empty=True, reuse=reuse))
    elif vm_dc.active(uidoc.ActiveView):
        vm_dc.remove(uidoc)


def _write_existing(owner, before, after):
    fid = ElementId(before['id'])
    rgb = after['color'] != before['color']
    alpha = after['transparency'] != before['transparency']
    if rgb or alpha:
        ogs = owner.GetFilterOverrides(fid)
        if rgb:
            color = Color(*after['color'])
            if (_id_value(ogs.SurfaceForegroundPatternId) < 0 and
                    _id_value(ogs.CutForegroundPatternId) < 0):
                solid = _solid_fill(owner.Document)
                if solid is None:
                    raise ViewManagerError(u'Нет сплошной заливки.')
                ogs.SetSurfaceForegroundPatternId(solid)
                ogs.SetCutForegroundPatternId(solid)
            ogs.SetSurfaceForegroundPatternColor(color)
            ogs.SetCutForegroundPatternColor(color)
        if alpha:
            ogs.SetSurfaceTransparency(int(after['transparency']))
        owner.SetFilterOverrides(fid, ogs)
    if after['enabled'] != before['enabled']:
        owner.SetIsFilterEnabled(fid, after['enabled'])
    if after['visible'] != before['visible']:
        owner.SetFilterVisibility(fid, after['visible'])


def _catalog(doc):
    catalog = {}
    for f in FilteredElementCollector(doc).OfClass(ParameterFilterElement):
        if not f.Name.startswith(PREFIX):
            continue
        name = _rule_name(doc, f)
        if not name:
            continue
        definition = _snapshot_rules(f)
        scope = ('link' if f.Name == _definition_names(name)[1] else
                 'own' if len(definition[1]) > 1 else None)
        catalog[f.Name] = dict(name=name, filter=f.Name, id=_id_value(f.Id), uid=f.UniqueId,
                               legacy_scope=scope, definition=definition, editable=True)
    return catalog


def _prepare_import(doc, items):
    available = _catalog(doc)
    solid = _solid_fill(doc)
    if solid is None:
        raise ViewManagerError(u'Нет сплошной заливки.')
    matches = []
    for item in sorted(items, key=lambda r: r['source_order']):
        found = available.get(item['filter'])
        if (not found or found['uid'] != item['reference'] or found['name'] != item['name']
                or found.get('definition') != item['definition']
                or found.get('legacy_scope') != item.get('legacy_scope')):
            raise ViewManagerError(u'Изменился фильтр «{0}». Загрузите цвета заново.'.format(item['filter']))
        matches.append((ElementId(found['id']), item))

    def attach(owner):
        for fid, item in matches:
            if owner.IsFilterApplied(fid):
                raise ViewManagerError(u'Фильтр уже на виде. Загрузите цвета заново.')
            owner.AddFilter(fid)
            owner.SetFilterOverrides(fid, _overrides(item, solid))
            owner.SetIsFilterEnabled(fid, True)
    return attach


def _prepare_new(doc, info, items):
    available = present_names(info)
    by_name = dict((f.Name.lower(), f) for f in FilteredElementCollector(doc).OfClass(ParameterFilterElement))
    chosen, used = [], set()
    for item in sorted(items, key=lambda it: it['name'].lower()):
        name = item['name']
        if name not in available['own'] | available['link']:
            raise ViewManagerError(u'Рабочий набор «{0}» больше недоступен.'.format(name))
        base, _, common = _definition_names(name)
        candidates = [by_name.get(s.lower()) for s in (base, common)]
        valid = [f for f in candidates if f and _matches_workset(f, name)]
        free = [s for s in (base, common) if s.lower() not in by_name]
        if valid:
            f, fname = valid[0], valid[0].Name
        elif free:
            f, fname = None, free[0]
        else:
            raise ViewManagerError(u'Конфликт правил для РБ «{0}».'.format(name))
        if fname.lower() in used:
            raise ViewManagerError(u'Совпадение имён фильтров для РБ «{0}».'.format(name))
        used.add(fname.lower())
        chosen.append((fname, f, item))
    param = ElementId(BuiltInParameter.ELEM_PARTITION_PARAM)
    cats = None
    if any(f is None for _, f, _ in chosen):
        cats = _categories_with(doc, [param])
        if cats.Count == 0:
            raise ViewManagerError(u'Revit не даёт фильтровать по рабочему набору.')
    solid = _solid_fill(doc)
    if solid is None:
        raise ViewManagerError(u'Нет сплошной заливки.')

    def attach(owner):
        for fname, f, item in chosen:
            if f is None:
                rules = List[FilterRule]()
                rules.Add(_equals_rule(param, item['name']))
                f = ParameterFilterElement.Create(doc, fname, cats, ElementParameterFilter(rules))
            if owner.IsFilterApplied(f.Id):
                raise ViewManagerError(u'Фильтр уже на виде. Обновите список.')
            owner.AddFilter(f.Id)
            owner.SetFilterOverrides(f.Id, _overrides(item, solid))
            owner.SetIsFilterEnabled(f.Id, True)
    return attach


def apply_changes(uidoc, owner_key, changes, allow_template, confirm, profile=None):
    if not changes:
        return 0
    doc, view = uidoc.Document, uidoc.ActiveView
    target = vm_revit.targets(doc, view)['filters']
    owner = target['template'] if target['controlled'] else view
    if target_key(doc, view, owner) != owner_key:
        raise ViewManagerError(u'Вид или шаблон изменился. Обновите список.')
    vm_revit._owner(doc, view, target, 'filters', allow_template)
    info = scan(doc)
    current = view_filters(doc, view, set(info['own']))
    fc.validate(current, changes)
    if any(change.get('profile') for change in changes.values()):
        fresh, _ = fc.profile_differences(info, profile, current)
        if any(fresh.get(key) != change for key, change in changes.items()):
            raise ViewManagerError(u'Состав моделей или профиль изменился. Проверьте отличия заново.')
    added = [c['after'] for c in changes.values() if c['before'] is None]
    imports = [row for row in added if 'reference' in row]
    manual = [row for row in added if 'reference' not in row]
    reuse = _prepare_import(doc, imports) if imports else None
    attach = _prepare_new(doc, info, manual) if manual else None
    if target['controlled'] and target['uses'] > 1:
        if not confirm(owner.Name, target['uses'], changes):
            raise ViewManagerError(u'Изменение общего шаблона отменено.')

    def action():
        for change in changes.values():
            if change.get('remove'):
                owner.RemoveFilter(ElementId(change['before']['id']))
            elif change['before'] is not None:
                _write_existing(owner, change['before'], change['after'])
        if reuse:
            reuse(owner)
        if attach:
            attach(owner)
    vm_revit._run(doc, u'окраска РБ', action)
    return len(changes)
