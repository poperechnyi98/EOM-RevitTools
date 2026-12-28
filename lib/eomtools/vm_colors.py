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
    TransactionGroup, TransactionStatus, View, ParameterFilterElement, ParameterFilterRuleFactory,
    ParameterFilterUtilities, RevitLinkInstance, WorksetKind)
from System.Collections.Generic import List

from eomtools import vm_revit, vm_scheme, vm_dc
from eomtools.vm_revit import ViewManagerError, _id_value

PREFIX = u'3_ВСЕ_РБ_'
COMMON_SUFFIX = u'_общий_VM'
LINK_SUFFIX = u'_связь'
BAD_CHARS = u'{}[]:\\|;<>?`~'


# ---------- что есть в модели ----------
def scan(doc):
    """Рабочие наборы нашей модели и загруженных связей.

    {'own': [имена], 'links': [{'title': имя файла связи, 'worksets': [имена]}]}"""
    result = {'own': [], 'links': [], 'title': vm_dc.title(doc)}
    if doc.IsWorkshared:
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


def _our_filters(doc, owner):
    """{имя: id} фильтров с префиксом 3_ВСЕ_РБ_, применённых к owner."""
    result = {}
    for fid in owner.GetFilters():
        f = doc.GetElement(fid)
        if f is not None and f.Name.startswith(PREFIX):
            result[f.Name] = fid
    return result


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


def view_filters(doc, view, own_names):
    """Фильтры 3_ВСЕ_РБ_ на виде (или в его шаблоне) с их настоящими настройками.

    [{'filter', 'name' (РБ), 'scope', 'enabled', 'color' ([r,g,b] или None),
      'transparency'}] — в порядке списка фильтров вида."""
    owner = _view_owner(doc, view)
    result = []
    for fname, fid in _our_filters(doc, owner).items():
        ogs = owner.GetFilterOverrides(fid)
        color = (_rgb(ogs.SurfaceForegroundPatternColor) or _rgb(ogs.ProjectionLineColor)
                 or _rgb(ogs.CutForegroundPatternColor))
        ws, scope = parse_filter_name(fname, own_names)
        # 'enabled' здесь — видны ли элементы фильтра (галочка «Видимость»);
        # выключенный фильтр («Включить фильтр» снят) элементы не скрывает — считаем видимым
        visible = owner.GetFilterVisibility(fid) or not owner.GetIsFilterEnabled(fid)
        result.append({'filter': fname, 'name': ws, 'scope': scope,
                       'enabled': visible, 'color': color,
                       'transparency': int(ogs.Transparency)})
    result.sort(key=lambda x: x['filter'].lower())
    return result


def _applied_filter(doc, view, fname, allow_template, confirm):
    owner = _view_owner(doc, view)
    fid = _our_filters(doc, owner).get(fname)
    if fid is not None:
        _check_owner(doc, view, owner, allow_template, confirm, {'special': set()}, set())
    return owner, fid


def set_enabled(doc, view, fname, visible, allow_template, label, confirm=None):
    """Показать/скрыть элементы фильтра на виде (галочка «Видимость»); сам фильтр
    остаётся включённым, цвет сохраняется. False — фильтра на виде нет."""
    owner, fid = _applied_filter(doc, view, fname, allow_template, confirm)
    if fid is None:
        return False

    def action():
        owner.SetIsFilterEnabled(fid, True)
        owner.SetFilterVisibility(fid, visible)
    vm_revit._run(doc, label, action)
    return True


def update_one(doc, view, fname, item, allow_template, label, confirm=None):
    """Записать цвет/прозрачность item в фильтр на виде. False — фильтра на виде нет."""
    owner, fid = _applied_filter(doc, view, fname, allow_template, confirm)
    if fid is None:
        return False
    ogs = _overrides(item, _solid_fill(doc))
    vm_revit._run(doc, label, lambda: owner.SetFilterOverrides(fid, ogs))
    return True


def _matches_workset(f, name):
    """Reuse only an existing exact single-rule workset definition."""
    try:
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


def _known_rule(f, name):
    # A same-named unrelated filter must never be removed just by its prefix.
    def rules(ef):
        if isinstance(ef, ElementParameterFilter) and not ef.Inverted:
            return list(ef.GetRules())
        if ef.GetType().Name == 'LogicalAndFilter':
            return [r for part in ef.GetFilters() for r in rules(part)]
        raise ValueError()
    try:
        parts = rules(f.GetElementFilter())
        if len(parts) == 2:
            parts = [r for r in parts if r.GetType().Name not in
                     ('HasValueFilterRule', 'FilterHasValueRule')]
        if len(parts) != 1:
            return False
        r = parts[0]
        if _id_value(r.GetRuleParameter()) != int(BuiltInParameter.ELEM_PARTITION_PARAM):
            return False
        return (r.GetEvaluator().GetType().Name == 'FilterStringEquals' and
                filter_name({'name': r.RuleString}, None) == filter_name({'name': name}, None))
    except Exception:
        return False


def _definition_names(name):
    base = filter_name({'name': name}, None)
    return (base, base + LINK_SUFFIX, base + COMMON_SUFFIX)


def _template_count(doc, owner):
    return sum(1 for v in FilteredElementCollector(doc).OfClass(View)
               if not v.IsTemplate and v.ViewTemplateId == owner.Id)


def _check_owner(doc, view, owner, allow, confirm, plan, removed):
    if owner.Id == view.Id:
        return
    count = _template_count(doc, owner)
    try:
        vm_scheme.guard_template(plan, count, removed)
    except ValueError as exc:
        raise ViewManagerError(u'«{0}». {1}'.format(owner.Name, unicode(exc)))
    vm_revit._owner(doc, view, vm_revit.targets(doc, view)['filters'], 'filters', allow)
    if count > 1 and (not confirm or not confirm(owner.Name, count)):
        raise ViewManagerError(u'Изменение общего шаблона отменено.')


def _apply_changes(uidoc, label, action, build, replace_layer):
    """Rollback filter edits as well if graphics installation fails."""
    doc = uidoc.Document
    group = TransactionGroup(doc, vm_revit.TX_PREFIX + label) if action else None
    previous = vm_dc.current() if replace_layer else None
    changed = False
    try:
        if group:
            group.Start()
            vm_revit._run(doc, label, action)
        if replace_layer:
            # Previously hidden worksets become visible only after filter removal.
            scene = build() if build is not None else None
            if scene is None:
                vm_dc.remove(uidoc)
            else:
                vm_dc.show(uidoc, scene)
            changed = True
        if group and group.Assimilate() != TransactionStatus.Committed:
            raise ViewManagerError(u'Не удалось применить схему цветов.')
    except Exception:
        if group and group.GetStatus() == TransactionStatus.Started:
            group.RollBack()
        if changed:
            vm_dc.restore(uidoc, previous)
        raise
    finally:
        if group:
            group.Dispose()


def _scene(view, colors, plan, allow_empty=False):
    scene = vm_dc.prepare(view, vm_scheme.styles(colors, plan['special']),
                          colors.get('auto', True), allow_empty=allow_empty)
    scene.vm_colors = deepcopy(colors)
    return scene


def preview(uidoc, colors, plan):
    """Update just the session layer. Never edit view or template filters here."""
    if plan['paint']:
        vm_dc.show(uidoc, _scene(uidoc.ActiveView, colors, plan, allow_empty=True))
    elif vm_dc.active(uidoc.ActiveView):
        vm_dc.remove(uidoc)


def apply(uidoc, colors, allow_template, label, confirm=None, show_overlay=True):
    doc, view = uidoc.Document, uidoc.ActiveView
    if colors.get('legacy'):
        raise ViewManagerError(u'В старой схеме разные цвета одинаковых РБ. Проверьте и сохраните настройки цветов.')
    plan = vm_scheme.route(scan(doc), colors)
    if not show_overlay:
        # Keep the existing filters behind the paused overlay intact.
        plan['managed'].difference_update(plan['special'])
        plan['special'].clear()
        plan['paint'].clear()
        if not plan['managed']:
            return None, plan['skipped'], 0
    owner = _view_owner(doc, view)
    ours = _our_filters(doc, owner)
    if owner.Id != view.Id and plan['special']:
        conflicts = set(name for name in plan['special']
                        if any(fname in ours for fname in _definition_names(name)))
        if conflicts and vm_scheme.preview_only(plan, _template_count(doc, owner), conflicts, allow_template):
            preview(uidoc, colors, plan)
            return None, plan['skipped'], 0
    by_name = {}
    if plan['native']:
        by_name = dict((f.Name, f) for f in FilteredElementCollector(doc).OfClass(ParameterFilterElement))
    chosen, remove = {}, {}
    for name in sorted(plan['managed']):
        variants = _definition_names(name)
        for fname in variants:
            if fname in ours:
                if not _known_rule(doc.GetElement(ours[fname]), name):
                    raise ViewManagerError(u'Проверьте правила фильтра «{0}». Он не изменён.'.format(fname))
                remove[fname] = name
        if name not in plan['native']:
            continue
        fname = variants[0]
        if fname in by_name and not _matches_workset(by_name[fname], name):
            fname = variants[2]
        if fname in chosen or (fname in by_name and not _matches_workset(by_name[fname], name)):
            raise ViewManagerError(u'Конфликт определения фильтра «{0}». Применение отменено.'.format(fname))
        chosen[fname] = plan['native'][name]
    for fname in chosen:
        remove.pop(fname, None)
    if remove or chosen:
        _check_owner(doc, view, owner, allow_template, confirm, plan, set(remove.values()))
    if plan['paint']:
        vm_dc.check(view)

    def build():
        return _scene(view, colors, plan)

    ws_param = ElementId(BuiltInParameter.ELEM_PARTITION_PARAM)
    cats = None
    if any(n not in by_name for n in chosen):
        cats = _categories_with(doc, [ws_param])
        if cats.Count == 0:
            raise ViewManagerError(u'Revit не даёт фильтровать по рабочему набору.')
    solid_id = _solid_fill(doc) if chosen else None

    def action():
        for fname in remove:
            owner.RemoveFilter(ours[fname])
        for fname, item in sorted(chosen.items()):
            f = by_name.get(fname)
            if f is None:
                rules = List[FilterRule]()
                rules.Add(_equals_rule(ws_param, item['name']))
                f = ParameterFilterElement.Create(doc, fname, cats, ElementParameterFilter(rules))
            if not owner.IsFilterApplied(f.Id):
                owner.AddFilter(f.Id)
            owner.SetFilterOverrides(f.Id, _overrides(item, solid_id))
            owner.SetFilterVisibility(f.Id, True)
            owner.SetIsFilterEnabled(f.Id, True)

    if plan['managed']:
        _apply_changes(uidoc, label, action if remove or chosen else None,
                       build if plan['paint'] else None, bool(plan['paint']) or vm_dc.active(view))
    return len(chosen), plan['skipped'], len(remove)


def clear(uidoc, allow_template, label, confirm=None):
    doc, view = uidoc.Document, uidoc.ActiveView
    owner = _view_owner(doc, view)
    ours = _our_filters(doc, owner)
    ours = dict((fname, fid) for fname, fid in ours.items()
                if _known_rule(doc.GetElement(fid), parse_filter_name(fname, set())[0]))
    if ours:
        _check_owner(doc, view, owner, allow_template, confirm, {'special': set()}, set())

    def action():
        for fid in ours.values():
            owner.RemoveFilter(fid)
    _apply_changes(uidoc, label, action if ours else None, None, vm_dc.active(view))
    return len(ours)
