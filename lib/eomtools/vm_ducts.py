# -*- coding: utf-8 -*-
"""Temporary native graphics for the CC duct casings in the company template."""
from pyrevit.api import DB
from eomtools import vm_filter_changes as fc

NAME = u'0_РБ_ОКК_СС'


def categories():
    return (DB.BuiltInCategory.OST_DuctCurves, DB.BuiltInCategory.OST_DuctFitting)


def supported(f):
    if not f or f.Name != NAME or not isinstance(f, DB.ParameterFilterElement):
        return False
    if set(x.IntegerValue for x in f.GetCategories()) != set(int(x) for x in categories()):
        return False
    ef = f.GetElementFilter()
    while isinstance(ef, DB.LogicalAndFilter):
        children = list(ef.GetFilters())
        if len(children) != 1:
            return False
        ef = children[0]
    if not isinstance(ef, DB.ElementParameterFilter) or ef.Inverted:
        return False
    rules = list(ef.GetRules())
    if len(rules) != 1 or not isinstance(rules[0], DB.FilterStringRule):
        return False
    rule = rules[0]
    return (rule.GetRuleParameter().IntegerValue == int(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
            and rule.GetEvaluator().GetType().Name == 'FilterStringContains'
            and rule.RuleString == u'КНК')


def active(view):
    if not getattr(view, 'IsTemporaryViewPropertiesModeEnabled', lambda: False)():
        return None
    for fid in view.GetFilters():
        f = view.Document.GetElement(fid)
        if supported(f) and view.GetIsFilterEnabled(fid) and view.GetFilterVisibility(fid):
            return f
    return None


def inspect(view, row, title):
    doc = view.Document
    if (not view.IsTemporaryViewPropertiesModeEnabled()
            and not view.CanEnableTemporaryViewPropertiesMode()):
        raise ValueError(u'Временные свойства недоступны на этом виде.')
    f = active(view)
    if f is None:
        filters = DB.FilteredElementCollector(doc).OfClass(DB.ParameterFilterElement)
        f = next((f for f in filters if supported(f)), None)
    if f is None:
        raise ValueError(u'Нет подходящего фильтра «{0}» для коробов СС.'.format(NAME))
    if view.IsFilterApplied(f.Id) and not active(view):
        raise ValueError(u'Фильтр уже используется на виде. Его настройки сохранены.')
    hits = {}
    rule = f.GetElementFilter()
    links = DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance)
    for link in [None] + list(links):
        source = link.GetLinkDocument() if link else doc
        if not source:
            continue
        model = title(source)
        for i, cat in enumerate(categories()):
            col = (DB.FilteredElementCollector(doc, view.Id, link.Id) if link
                   else DB.FilteredElementCollector(doc, view.Id))
            for el in col.OfCategory(cat).WhereElementIsNotElementType().WherePasses(rule):
                if link is None:
                    raise ValueError(u'Фильтр также затрагивает основную модель.')
                ws = source.GetWorksetTable().GetWorkset(el.WorksetId).Name
                counts = hits.setdefault((model, ws), [0, 0])
                counts[i] += 1
    counts = [(k[0], k[1], v[0], v[1]) for k, v in hits.items()]
    return f, fc.duct_count(counts, row['title'])


def write(view, f, row, solid):
    # Caller owns the transaction and has checked the exact workset scope.
    if solid is None or not supported(f):
        raise ValueError(u'Проверьте фильтр и сплошную заливку.')
    if not view.IsTemporaryViewPropertiesModeEnabled():
        view.EnableTemporaryViewPropertiesMode(view.Id)
        view.Document.Regenerate()
    if not view.IsTemporaryViewPropertiesModeEnabled():
        raise ValueError(u'Не удалось включить временные свойства.')
    if not view.IsFilterApplied(f.Id):
        view.AddFilter(f.Id)
    if not view.GetFilterVisibility(f.Id) or not view.GetIsFilterEnabled(f.Id):
        raise ValueError(u'Фильтр выключен или скрывает элементы.')
    settings = view.GetFilterOverrides(f.Id)
    settings.SetSurfaceForegroundPatternId(solid)
    settings.SetSurfaceForegroundPatternColor(DB.Color(*row['color']))
    settings.SetSurfaceForegroundPatternVisible(True)
    settings.SetSurfaceTransparency(int(row['transparency']))
    view.SetFilterOverrides(f.Id, settings)
    if view.GetFilterOverrides(f.Id).Transparency != int(row['transparency']):
        raise ValueError(u'Revit не принял прозрачность.')


def apply_slider(view, row, title, solid_fill, run, prepare, publish):
    # One undo step. Keep the existing surface and all other filters intact.
    f, count = inspect(view, row, title)
    current = active(view)
    value = int(row['transparency'])
    if not 0 <= value <= 100:
        raise ValueError(u'Прозрачность должна быть от 0 до 100%.')
    doc = view.Document
    label = u'Прозрачность коробов СС'
    # Build before DocumentChanged invalidates geometry on a pure style edit.
    scene = prepare() if current is not None else None

    def change():
        if current is None:
            write(view, f, row, solid_fill(doc))
        else:
            settings = view.GetFilterOverrides(f.Id)
            settings.SetSurfaceTransparency(value)
            view.SetFilterOverrides(f.Id, settings)
            if view.GetFilterOverrides(f.Id).Transparency != value:
                raise ValueError(u'Revit не принял прозрачность.')

    group = DB.TransactionGroup(doc, u'View Manager: ' + label)
    try:
        if group.Start() != DB.TransactionStatus.Started:
            raise ValueError(u'Не удалось начать изменение прозрачности.')
        run(doc, label, change)
        # On first use the new native surface must exist before mesh collection.
        publish(scene if scene is not None else prepare())
        if group.Assimilate() != DB.TransactionStatus.Committed:
            raise ValueError(u'Revit отменил изменение прозрачности.')
    finally:
        if group.GetStatus() == DB.TransactionStatus.Started:
            group.RollBack()
        group.Dispose()
    return count
