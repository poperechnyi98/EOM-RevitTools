# -*- coding: utf-8 -*-
"""View Manager: интерфейс закреплённой панели и окна настройки.

WPF только ставит запросы в очередь; чтение и изменение модели выполняются
в ExternalEvent (``execute``) или в Idling (``on_idle``) — это контекст Revit API.
"""
try:
    unicode
except NameError:
    unicode = str

import copy
import io
import os
import re

import clr
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')
from System.Windows import (CornerRadius, FontWeights, MessageBox, MessageBoxButton,
                            MessageBoxImage, MessageBoxResult, Thickness, VerticalAlignment,
                            TextTrimming, TextWrapping)
from System.Windows import GridLength, GridUnitType, HorizontalAlignment
from System.Windows import (DataObject, DragDrop, DragDropEffects, DragDropKeyStates, FontStyles,
                            SystemParameters, Visibility)
from System.Windows.Controls import ColumnDefinition, Grid
from System.Windows.Controls import Slider
from System.Windows.Controls import (Border, Button, CheckBox, DockPanel, Expander, ListBox,
                                     ListBoxItem, ScrollViewer, ScrollBarVisibility, SelectionMode,
                                     StackPanel, TabItem, TextBlock, TextBox,
                                     WrapPanel, Dock, Orientation)
from System.Windows.Documents import LineBreak, Run
from System.Windows.Input import Cursors, Keyboard, ModifierKeys, MouseButtonState
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Markup import XamlReader
from System.Windows.Media import Brushes, Color, SolidColorBrush, VisualTreeHelper
from Microsoft.Win32 import OpenFileDialog, SaveFileDialog
from Autodesk.Revit.UI import ExternalEventRequest

from eomtools import vm_filter_changes as fc, vm_color_profile
from eomtools import vm_ducts
from eomtools import vm_colors, vm_profile, vm_revit, vm_templates, vm_dc, vm_scheme

HERE = os.path.dirname(os.path.abspath(__file__))

TILE_MIN_WIDTH = 125.0
KINDS = ('model', 'annotation')
KIND_TITLES = {'model': u'Элементы', 'annotation': u'Аннотации'}


def _brush(hex_color):
    h = hex_color.lstrip('#')
    brush = SolidColorBrush(Color.FromRgb(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)))
    brush.Freeze()
    return brush


# состояние -> (фон, текст, рамка)
COLORS = {
    'on': (_brush('#2E7D32'), Brushes.White, _brush('#1B5E20')),
    'off': (_brush('#E3E6E9'), _brush('#455A64'), _brush('#B0BEC5')),
    'part': (_brush('#F9A825'), _brush('#212121'), _brush('#C68400')),
    'none': (_brush('#F5F5F5'), _brush('#9E9E9E'), _brush('#D6D6D6')),
}
LEGEND = (('on', u'включено'), ('off', u'выключено'), ('part', u'частично'))
TEXT_GRAY = Brushes.Gray
TEXT_RED = Brushes.Firebrick
TEXT_ORANGE = Brushes.DarkOrange

OTHER_SECTION = vm_profile.OTHER_SECTION


# Сокращения названий категорий на плитках (полное имя — в подсказке).
# Порядок важен: сначала длинные сочетания, потом отдельные слова.
CATEGORY_ABBR = (
    (u'Соединительные детали', u'Соед. дет.'),
    (u'соединительные детали', u'соед. дет.'),
    (u'Соединительная деталь', u'Соед. дет.'),
    (u'Осветительные приборы', u'Освет. приборы'),
    (u'Электрооборудование', u'Электрообор.'),
    (u'Электрические приборы', u'Эл. приборы'),
    (u'Электрические цепи', u'Эл. цепи'),
    (u'Механическое оборудование', u'Мех. оборуд.'),
    (u'Оборудование', u'Оборуд.'),
    (u'оборудования', u'оборуд.'),
    (u'Арматура', u'Арм.'),
    (u'арматуры', u'арм.'),
    (u'Пожарная сигнализация', u'Пож. сигнализация'),
    (u'Устройства связи', u'Устр. связи'),
    (u'Предохранительные устройства', u'Предохр. устр.'),
    (u'Обобщенные модели', u'Обобщ. модели'),
    (u'Обобщённые модели', u'Обобщ. модели'),
    (u'Кабельные лотки', u'Каб. лотки'),
    (u'кабельных лотков', u'каб. лотков'),
    (u'кабельного лотка', u'каб. лотка'),
    (u'воздуховодов', u'возд.'),
    (u'воздуховода', u'возд.'),
    (u'трубопроводов', u'труб.'),
    (u'трубопровода', u'труб.'),
    (u'Воздухораспределители', u'Воздухораспр.'),
    (u'по осевой', u'(ось)'),
    (u'изоляции', u'изол.'),
    (u'Изоляция', u'Изол.'),
    (u'Несущие колонны', u'Нес. колонны'),
    (u'Каркас несущий', u'Карк. несущ.'),
    (u'Обозначения', u'Обозн.'),
    (u'Границы 3D вида', u'Границы 3D'),
)


def short_category_name(name):
    text = name
    for long_, short in CATEGORY_ABBR:
        text = text.replace(long_, short)
    return u' '.join(text.split())


# «None» у перечислений .NET — ключевое слово Python, обращаемся через getattr
DDE_NONE = getattr(DragDropEffects, 'None')
MOD_NONE = getattr(ModifierKeys, 'None')
STYLE_SLOT = u'__VM_STYLE__'


def _ctrl(args):
    """Нажат ли Ctrl во время перетаскивания."""
    return (args.KeyStates & DragDropKeyStates.ControlKey) == DragDropKeyStates.ControlKey


def _read(name):
    with io.open(os.path.join(HERE, name), 'r', encoding='utf-8') as f:
        return f.read()


def _load_xaml(name):
    """Загрузить XAML; окна настройки получают общий стиль vm_style.xaml на место
    метки __VM_STYLE__."""
    text = _read(name)
    if STYLE_SLOT in text:
        text = text.replace(STYLE_SLOT, _read('vm_style.xaml'))
    return XamlReader.Parse(text)


def _matches(text, query):
    words = (query or u'').lower().split()
    low = text.lower()
    return all(w in low for w in words)


def _id_value(eid):
    value = getattr(eid, 'Value', None)
    return eid.IntegerValue if value is None else value


def _hex_rgb(color):
    return u'#{0:02X}{1:02X}{2:02X}'.format(*color) if color else u'без цвета'


def _text(value, gray=False):
    """Текст как TextBlock: в подписи кнопки/галочки WPF съедает первый «_»."""
    tb = TextBlock()
    tb.Text = value
    tb.VerticalAlignment = VerticalAlignment.Center
    tb.TextTrimming = TextTrimming.CharacterEllipsis
    if gray:
        tb.Foreground = TEXT_GRAY
    return tb


# Длинные имена на плитках: чем длиннее, тем мельче шрифт; самые длинные — в две строки.
# (символов, размер шрифта, перенос на 2 строки)
FONT_STEPS = ((20, 12.0, False), (26, 11.0, False), (34, 10.0, False))
FONT_LONG = 9.5


def _fit_font(label, text):
    n = len(text)
    for limit, size, _ in FONT_STEPS:
        if n <= limit:
            label.FontSize = size
            return
    label.FontSize = FONT_LONG
    label.TextWrapping = TextWrapping.Wrap
    label.LineHeight = FONT_LONG * 1.2
    label.MaxHeight = FONT_LONG * 1.2 * 2 + 1   # не больше двух строк, дальше «…»


def _owner_window(win, hwnd):
    try:
        WindowInteropHelper(win).Owner = hwnd
    except Exception:
        pass


class Controller(object):
    """Логика и интерфейс панели. Заменяется целиком при обновлении кода."""

    NAMES = ('tabs', 'view_label', 'target_label', 'legend_panel', 'allow_template_box',
             'save_button', 'load_button', 'status_label',
             # рабочие наборы
             'all_on_button', 'all_off_button', 'groups_button', 'groups_panel', 'search_box',
             'worksets_panel', 'content_panel', 'hidden_sections_label',
             # категории
             'cat_all_on_button', 'cat_all_off_button', 'cat_setup_button', 'cat_content_panel',
             'model_on_button', 'model_off_button', 'annotation_on_button', 'annotation_off_button',
             'model_header', 'model_panel', 'annotation_header', 'annotation_panel',
             # цвета
             'colors_apply_button', 'colors_clear_button', 'colors_setup_button',
             'save_colors_file', 'load_colors_file',
             'colors_take_button', 'colors_add_button', 'colors_undo_button', 'colors_refresh_button',
             'overlay_button', 'overlay_panel', 'color_modes',
             # шаблоны вида
             'tpl_folder_button', 'tpl_folder_label', 'tpl_search_box', 'tpl_model_list',
             'tpl_export_button', 'tpl_export_current_button', 'tpl_library_list',
             'tpl_import_button', 'tpl_open_button', 'tpl_rescan_button',
             'colors_state_label', 'colors_panel', 'colors_columns', 'visibility_only_button')

    def __init__(self, host):
        self.host = host
        self.uiapp = host.uiapp
        self.root = _load_xaml('vm_panel.xaml')
        for name in self.NAMES:
            setattr(self, name, self.root.FindName(name))
        self.tile_style = self.root.FindResource('Tile')
        self.filter_action_style = self.root.FindResource('FilterAction')
        self.widths = {'ws': TILE_MIN_WIDTH, 'wsx': TILE_MIN_WIDTH, 'cat': TILE_MIN_WIDTH}
        self.wraps = {'ws': [], 'wsx': [], 'cat': []}
        self.profile = vm_profile.load()
        self.snap = None
        self.doc = None
        self.view_id = None
        self.pending = None
        self.dirty = True
        self.busy = False
        self.detached = False
        self.model_open = {}
        self.build_legend()
        self.allow_template_box.IsChecked = self.profile['allow_template']
        self.content_panel.SizeChanged += self.on_ws_resize
        self.cat_content_panel.SizeChanged += self.on_cat_resize
        self.tabs.SelectionChanged += self.on_tab
        self.all_on_button.Click += self.on_all_on
        self.all_off_button.Click += self.on_all_off
        self.groups_button.Click += self.on_edit_groups
        self.search_box.TextChanged += self.on_search
        self.cat_all_on_button.Click += self.on_cat_all_on
        self.cat_all_off_button.Click += self.on_cat_all_off
        self.cat_setup_button.Click += self.on_cat_setup
        for kind in KINDS:
            getattr(self, kind + '_on_button').Click += self._kind_handler(kind, True)
            getattr(self, kind + '_off_button').Click += self._kind_handler(kind, False)
        self.color_changes, self.paused_filters = {}, {}
        self.profile_edits, self.profile_conflicts = {}, {}
        self.temporary_filters = False
        self.saved_drafts = {}
        self.duct_percent = None
        self.color_target = None
        self.color_read_error = self.color_error = None
        self.colors_add_button.Click += lambda s, e: self.request('colors_add')
        self.visibility_only_button.Click += lambda s, e: self.request('visibility_only')
        self.colors_undo_button.Click += self.on_colors_undo
        self.colors_refresh_button.Click += lambda s, e: self.request('refresh')
        self.overlay_button.Click += lambda s, e: self.request('overlay')
        self.color_modes.SelectionChanged += self.on_tab
        self.colors_apply_button.Click += self.on_colors_apply
        self.colors_clear_button.Click += self.on_colors_clear
        self.colors_setup_button.Click += self.on_colors_setup
        self.colors_take_button.Click += self.on_colors_take
        self.save_colors_file.Click += lambda s, e: self.request('save_filter_colors')
        self.load_colors_file.Click += lambda s, e: self.request('load_filter_colors')
        self.templates = []
        self.view_template_id = None
        self.tpl_folder_button.Click += self.on_tpl_folder
        self.tpl_search_box.TextChanged += self.on_tpl_search
        self.tpl_export_button.Click += self.on_tpl_export
        self.tpl_export_current_button.Click += self.on_tpl_export_current
        self.tpl_import_button.Click += self.on_tpl_import
        self.tpl_open_button.Click += self.on_tpl_open
        self.tpl_rescan_button.Click += self.on_tpl_rescan
        self.paused_views = set()
        self.overlay_key = None
        self.overlay = None
        self.applied_colors = None
        self.color_info = None
        self.colors_applied = None
        self.allow_template_box.Click += self.on_allow_template
        self.save_button.Click += self.on_save_profile
        self.load_button.Click += self.on_load_profile
        self.root.IsVisibleChanged += self.on_visible
        self.render()

    # ---------- жизненный цикл ----------
    def detach(self):
        self.detached = True
        vm_dc.remove()

    def on_visible(self, sender, args):
        self.dirty = True

    def on_idle(self, uiapp):
        if self.detached or not self.dirty or self.pending is not None:
            return
        if not self.root.IsVisible:
            return
        try:
            self.refresh(uiapp)
        except Exception as exc:
            self.dirty = False
            self.status(u'Ошибка: {0}'.format(unicode(exc)))

    def refresh(self, uiapp):
        self.dirty = False
        uidoc = uiapp.ActiveUIDocument
        self.overlay = None
        self.applied_colors = None
        self.overlay_key = None
        self.color_info, self.colors_applied = None, None
        target = None
        self.color_read_error = None
        self.temporary_filters = False
        self.duct_percent = None
        if uidoc is not None and vm_dc.active(uidoc.ActiveView):
            current = vm_dc.current()
            self.overlay = current.error or (current.label if current.count else u'Нет видимых элементов для подсветки.')
            if not current.error:
                self.applied_colors = getattr(current, 'vm_colors', None)
        if uidoc is None:
            self.snap, self.doc, self.view_id = None, None, None
        else:
            view = uidoc.ActiveView
            self.doc = uidoc.Document
            self.view_id = view.Id if view is not None else None
            if view is not None:
                self.overlay_key = (self.doc.GetHashCode(), view.UniqueId)
            self.snap = vm_revit.snapshot(self.doc, view, self.profile)
            self.color_info, self.colors_applied = None, None
            self.templates, self.view_template_id = [], None
            if not self.doc.IsFamilyDocument:
                try:
                    self.templates = vm_templates.view_templates(self.doc)
                    if view is not None and _id_value(view.ViewTemplateId) > 0:
                        self.view_template_id = _id_value(view.ViewTemplateId)
                except Exception:
                    pass
            if not self.doc.IsFamilyDocument:
                try:
                    # Reuse only data from this same read. Writes always recheck the owner.
                    own = [item['name'] for item in self.snap['worksets']]
                    self.color_info = vm_colors.scan(self.doc, own)
                    if self.snap['supported']:
                        self.temporary_filters = view.IsTemporaryViewPropertiesModeEnabled()
                        if self.temporary_filters:
                            native = vm_ducts.active(view)
                            if native:
                                self.duct_percent = view.GetFilterOverrides(native.Id).Transparency
                        controlled = self.snap['targets']['filters']['controlled']
                        owner = self.doc.GetElement(view.ViewTemplateId) if controlled else view
                        target = vm_colors.target_key(self.doc, view, owner)
                        self.colors_applied = vm_colors.view_filters(
                            self.doc, view, set(own), owner)
                except Exception as exc:
                    self.color_read_error = u'Не удалось прочитать окраску: {0}'.format(unicode(exc))
        self.sync_colors(target)
        self.render()

    # ---------- запросы к Revit ----------
    def request(self, kind, **payload):
        if self.pending is not None or self.detached:
            return
        self.pending = (kind, self.doc, self.view_id, payload)
        self.set_busy(True)
        try:
            result = self.host.event.Raise()
        except Exception as exc:
            self.pending = None
            self.set_busy(False)
            self.status(u'Ошибка: {0}'.format(unicode(exc)))
            return
        if result not in (ExternalEventRequest.Accepted, ExternalEventRequest.Pending):
            self.pending = None
            self.set_busy(False)
            self.status(u'Revit занят. Повторите действие.')

    def execute(self, uiapp):
        req, self.pending = self.pending, None
        try:
            if req is None:
                return
            kind, doc, view_id, p = req
            if kind == 'refresh':
                self.refresh(uiapp)
                return
            uidoc = uiapp.ActiveUIDocument
            if (uidoc is None or doc is None or not uidoc.Document.Equals(doc)
                    or view_id is None or _id_value(uidoc.ActiveView.Id) != _id_value(view_id)):
                self.refresh(uiapp)
                self.status(u'Вид изменился. Повторите действие на нужном виде.')
                return
            allow = self.profile['allow_template']
            if kind == 'visibility_only':
                changes = fc.only_visibility(self.color_changes)
                vm_colors.apply_changes(uidoc, self.color_target, changes, allow,
                                        self.confirm_filter_template)
                for key in changes:
                    self.color_changes.pop(key, None)
                self.refresh(uiapp)
                self.status(u'Видимость обновлена. Остальные правки не применены.')
                return
            if kind == 'visibility_now':
                changes = fc.visibility_changes(p['row'], self.color_changes)
                vm_colors.apply_changes(uidoc, self.color_target, changes, allow,
                                        self.confirm_filter_template)
                self.refresh(uiapp)
                self.status((u'Скрыт РБ «{0}».' if fc.shown(p['row']) else
                             u'Показан РБ «{0}».').format(p['row']['name']))
                return
            if kind in ('save_filter_colors', 'load_filter_colors'):
                self.refresh(uiapp)
                self.filter_color_file(kind == 'save_filter_colors')
                return
            if kind == 'colors_add':
                self.on_add_colors(None, None)
                return
            if kind == 'overlay':
                self.toggle_overlay(uidoc)
                return
            if kind == 'colors_setup':
                self.edit_colors()
                return
            if kind == 'color_pick':
                row = p['row']
                rgb = pick_color(row['color'] or [200, 200, 200])
                if rgb is None:
                    return
                if row.get('model'):
                    self.edit_overlay(uidoc, row, 'rgb', rgb)
                    return
                self.stage_color(row, 'color', rgb)
                return
            if kind == 'cell_edit':
                self.edit_overlay(uidoc, p['row'], p['action'], p.get('value'))
                return
            if kind in ('colors_apply', 'colors_clear'):
                self.apply_filters(uidoc, kind == 'colors_clear')
                return
            if kind == 'tpl_export':
                saved = vm_templates.export(uiapp, doc, p['ids'], self.profile['templates_folder'])
                self.render_templates()
                self.status(u'Экспортировано шаблонов: {0} → {1}'.format(
                    len(saved), self.profile['templates_folder']))
                return
            if kind == 'tpl_import':
                report = vm_templates.import_files(uiapp, doc, p['paths'], p['mode'],
                                                   u'импорт шаблонов вида')
                self.refresh(uiapp)
                self.status(u'Импортировано: ' + u'; '.join(
                    u'{0} ({1})'.format(n, how) for n, how in report))
                return
            if kind == 'worksets':
                changed, missing = vm_revit.set_worksets(
                    doc, uidoc.ActiveView, p['names'], p['show'], allow, p['label'])
                extra = u' Нет в модели: {0}.'.format(missing) if missing else u''
            else:
                changed, skipped = vm_revit.set_categories(
                    doc, uidoc.ActiveView, p['keys'], p['show'], allow, p['label'])
                extra = u' Недоступно на этом виде: {0}.'.format(skipped) if skipped else u''
            self.refresh(uiapp)
            if changed:
                msg = (u'Включено' if p['show'] else u'Выключено') + u': {0}.'.format(changed)
            else:
                msg = u'Без изменений.'
            self.status(msg + extra)
        except vm_revit.ViewManagerError as exc:
            self._safe_refresh(uiapp)
            self.status(unicode(exc))
        except Exception as exc:
            self._safe_refresh(uiapp)
            self.status(u'Ошибка: {0}'.format(unicode(exc)))
        finally:
            self.set_busy(False)

    def _safe_refresh(self, uiapp):
        try:
            self.refresh(uiapp)
        except Exception:
            pass

    # ---------- состояние ----------
    def status(self, text):
        self.status_label.Text = text

    def can_edit(self, scope):
        s = self.snap
        if not s or not s['supported'] or self.busy:
            return False
        if scope == 'worksets' and not s['workshared']:
            return False
        return not s['blocked'].get(scope, False)

    def set_busy(self, busy):
        self.busy = busy
        self.update_enabled()

    def update_enabled(self):
        ws = self.can_edit('worksets')
        for ctl in (self.all_on_button, self.all_off_button, self.groups_panel, self.worksets_panel):
            ctl.IsEnabled = ws
        for kind in KINDS:
            ok = self.can_edit(kind)
            for suffix in ('_panel', '_on_button', '_off_button'):
                getattr(self, kind + suffix).IsEnabled = ok
        any_cat = self.can_edit('model') or self.can_edit('annotation')
        self.cat_all_on_button.IsEnabled = any_cat
        self.cat_all_off_button.IsEnabled = any_cat
        self.update_color_buttons()
        for ctl in (self.groups_button, self.cat_setup_button,
                    self.allow_template_box, self.save_button, self.load_button):
            ctl.IsEnabled = not self.busy
        # кнопки вкладки «Шаблоны» тоже зависят от «занято» — иначе после действия
        # они оставались серыми (включались до снятия флага)
        self.update_tpl_buttons()

    # ---------- отрисовка ----------
    def render(self):
        self.render_header()
        self.render_ws_area()
        self.render_categories()
        self.render_colors()
        self.render_templates()
        self.update_enabled()

    def current_scopes(self):
        if self.tabs.SelectedIndex == 1:
            return ('model', 'annotation')
        if self.tabs.SelectedIndex == 2:
            return ('filters',)
        return ('worksets',)

    def render_header(self):
        overlay_mode = self.tabs.SelectedIndex == 2 and self.color_modes.SelectedIndex == 1
        local_only = overlay_mode or (self.tabs.SelectedIndex == 2 and
            (self.temporary_filters or not self.snap or not self.snap['supported']
             or not self.snap['targets']['filters']['controlled']))
        self.allow_template_box.Visibility = Visibility.Collapsed if local_only else Visibility.Visible
        self.legend_panel.Visibility = Visibility.Collapsed if self.tabs.SelectedIndex == 2 else Visibility.Visible
        s = self.snap
        inlines = self.target_label.Inlines
        inlines.Clear()
        info = self.view_label.Inlines
        info.Clear()
        if s is None:
            self._field(u'Модель', u'не открыта')
            return
        self._field(u'Модель', s['doc_title'])
        self._field(u'Вид', s['view_name'])
        t = (s['targets'] or {}).get('worksets') if s['supported'] else None
        if t and t['has_template']:
            self._field(u'Шаблон', u'{0} (видов: {1})'.format(t['name'], t['uses']))
        elif s['supported']:
            self._field(u'Шаблон', u'нет')
        if not s['supported']:
            self._line(u'Откройте план, разрез, фасад или 3D-вид проекта.', TEXT_GRAY)
            return
        if self.tabs.SelectedIndex == 2 and self.temporary_filters:
            self._line(u'Временные свойства. Шаблон не меняется.', TEXT_GRAY)
            return
        if self.tabs.SelectedIndex == 2 and self.color_modes.SelectedIndex == 1:
            self._line(u'Временная подсветка видна только вам.', TEXT_GRAY)
            return
        scopes = self.current_scopes()
        if scopes == ('worksets',) and not s['workshared']:
            self._line(u'В модели нет рабочих наборов.', TEXT_GRAY)
            return
        text, brush = self.target_text(scopes)
        self._line(text, brush)

    def _field(self, caption, value):
        """Строка «Подпись: значение» в блоке информации внизу панели."""
        info = self.view_label.Inlines
        if info.Count:
            info.Add(LineBreak())
        label = Run(caption + u': ')
        label.Foreground = TEXT_GRAY
        info.Add(label)
        text = Run(value)
        text.FontWeight = FontWeights.SemiBold
        info.Add(text)

    def _line(self, text, brush):
        inlines = self.target_label.Inlines
        if inlines.Count:
            inlines.Add(LineBreak())
        run = Run(text)
        run.Foreground = brush
        inlines.Add(run)

    def target_text(self, scopes):
        """Одна строка: куда пишутся изменения на текущей вкладке."""
        infos = [self.snap['targets'][s] for s in scopes]
        first = infos[0]
        if not first['has_template']:
            return u'Изменения вносятся в вид.', TEXT_GRAY
        controlled = [i for i in infos if i['controlled']]
        if not controlled:
            return u'Шаблон этим не управляет — изменения вносятся в вид.', TEXT_GRAY
        if any(self.snap['blocked'][s] for s in scopes):
            return (u'Шаблон управляет этим. Чтобы менять, поставьте галочку '
                    u'«Разрешаю менять шаблон вида».'), TEXT_RED
        return u'Изменения вносятся в шаблон — коснутся всех его видов.', TEXT_ORANGE

    # ---------- плитки ----------
    def build_legend(self):
        for state, caption in LEGEND:
            bg, _, border = COLORS[state]
            swatch = Border()
            swatch.Width = swatch.Height = 11
            swatch.Background = bg
            swatch.BorderBrush = border
            swatch.BorderThickness = Thickness(1)
            swatch.CornerRadius = CornerRadius(2)
            swatch.Margin = Thickness(0, 0, 4, 0)
            swatch.VerticalAlignment = VerticalAlignment.Center
            label = _text(caption, gray=True)
            label.FontSize = 11
            pair = StackPanel()
            pair.Orientation = Orientation.Horizontal
            pair.Margin = Thickness(0, 0, 10, 2)
            pair.Children.Add(swatch)
            pair.Children.Add(label)
            self.legend_panel.Children.Add(pair)   # пара «цвет + подпись» не разрывается

    def on_ws_resize(self, sender, args):
        self._resize('ws', sender.ActualWidth)
        self._resize('wsx', sender.ActualWidth - 22)   # группы — внутри Expander

    def on_cat_resize(self, sender, args):
        self._resize('cat', sender.ActualWidth - 22)   # отступ содержимого Expander

    def _resize(self, area, width):
        if width <= 0:
            return
        columns = max(1, int(width // TILE_MIN_WIDTH))
        self.widths[area] = width / columns
        for wrap in self.wraps[area]:
            wrap.ItemWidth = self.widths[area]

    def new_wrap(self, area, wrap=None):
        if wrap is None:
            wrap = WrapPanel()
        wrap.ItemWidth = self.widths[area]
        self.wraps[area].append(wrap)
        return wrap

    def tile(self, text, state, tooltip, tag, handler):
        bg, fg, border = COLORS[state]
        b = Button()
        b.Style = self.tile_style
        b.Background = bg
        b.BorderBrush = border
        label = _text(text)
        label.Foreground = fg
        _fit_font(label, text)
        b.Content = label
        b.ToolTip = tooltip
        b.Tag = tag
        b.Click += handler
        return b

    # ---------- вкладка «Рабочие наборы» ----------
    def visibility(self):
        if not self.snap:
            return {}
        return dict((w['name'], w['visible']) for w in self.snap['worksets'])

    def render_ws_area(self):
        self.wraps['ws'] = []
        self.wraps['wsx'] = []
        self.render_groups()
        self.render_worksets()

    def render_groups(self):
        panel = self.groups_panel
        panel.Children.Clear()
        self.new_wrap('ws', panel)
        vis = self.visibility()
        for group, hidden, names in self.ws_sections():
            if hidden:
                continue
            states = [vis[n] for n in names if vis.get(n) is not None]
            count = sum(1 for visible in states if visible)
            if not states:
                state = 'none'
            elif count == len(states):
                state = 'on'
            else:
                state = 'part' if count else 'off'
            title = group['name'] if group else OTHER_SECTION
            panel.Children.Add(self.group_tile(title, names, state, count))

    def group_tile(self, title, names, state, count):
        """Общий заголовок показывает состояние, каждая половина задаёт явное действие."""
        bg, fg, edge = COLORS[state]
        tile = Border()
        tile.Margin = Thickness(2)
        tile.CornerRadius = CornerRadius(4)
        tile.BorderThickness = Thickness(1)
        tile.Background = bg
        tile.BorderBrush = edge
        tip = u'{0}\n{1}'.format(title, u'\n'.join(names))
        tile.ToolTip = tip
        panel = StackPanel()
        header = DockPanel()
        header.Margin = Thickness(6, 3, 6, 2)
        number = _text(u'{0}/{1}'.format(count, len(names)) if state != 'none' else u'—')
        number.FontSize = 11
        number.Foreground = fg
        number.Margin = Thickness(4, 0, 0, 0)
        DockPanel.SetDock(number, Dock.Right)
        header.Children.Add(number)
        label = _text(title)
        label.Foreground = fg
        label.FontWeight = FontWeights.SemiBold
        label.FontSize = 12
        header.Children.Add(label)
        panel.Children.Add(header)
        actions = Grid()
        for i, (caption, show) in enumerate(((u'On', True), (u'Off', False))):
            actions.ColumnDefinitions.Add(ColumnDefinition())
            action = u'Показать' if show else u'Скрыть'
            button = self.tile(caption, 'on' if show else 'off',
                               u'{0} все РБ группы «{1}»\n{2}'.format(action, title, u'\n'.join(names)),
                               None, self._section_handler(title, names, show))
            button.HorizontalContentAlignment = HorizontalAlignment.Center
            button.Padding = Thickness(2, 2, 2, 2)
            button.Margin = Thickness(2, 1, 1, 2) if show else Thickness(1, 1, 2, 2)
            button.IsEnabled = state != 'none'
            Grid.SetColumn(button, i)
            actions.Children.Add(button)
        panel.Children.Add(actions)
        tile.Child = panel
        return tile

    def ws_sections(self):
        """Состав кнопок и разделов вычисляется по одним и тем же правилам."""
        groups = self.profile['groups']
        out = []
        for index, part in vm_profile.split_sections(self.all_names(), groups):
            group = groups[index] if index is not None else None
            out.append((group, bool(group and group.get('hidden')), part))
        return out

    def render_worksets(self):
        panel = self.worksets_panel
        panel.Children.Clear()
        self.hidden_sections_label.Text = u''
        if not self.snap or not self.snap['worksets']:
            return
        query = self.search_box.Text
        by_name = dict((w['name'], w) for w in self.snap['worksets'])
        naming = self.profile['workset_names']
        hidden = []
        for section, is_hidden, names in self.ws_sections():
            title = section['name'] if section else OTHER_SECTION
            if is_hidden:
                hidden.append(u'{0} ({1})'.format(title, len(names)))
                continue
            items = [by_name[n] for n in names if _matches(n, query)]
            if not items:
                continue
            known = [i for i in items if i['visible'] is not None]
            if known:
                count = u'{0}/{1}'.format(sum(1 for i in known if i['visible']), len(items))
            else:
                count = unicode(len(items))
            wrap = self.new_wrap('wsx')
            panel.Children.Add(self.section_expander(title, count, wrap, bool(query)))
            for item in items:
                if item['visible'] is None:
                    state = 'none'
                    tip = u'{0}\nОткройте план, разрез, фасад или 3D-вид, чтобы переключать.'.format(
                        item['name'])
                else:
                    state = 'on' if item['visible'] else 'off'
                    tip = item['name']
                short = vm_profile.short_workset_name(item['name'], naming)
                wrap.Children.Add(self.tile(short, state, tip,
                                            (item['name'], item['visible']), self.on_workset_tile))
        if hidden:
            self.hidden_sections_label.Text = (u'Скрытые группы: {0}. Показать — ⚙ → «Группы».'
                                               .format(u', '.join(hidden)))

    def section_expander(self, title, count, wrap, searching):
        """Переключатели группы находятся в верхней карточке."""
        exp = Expander()
        exp.Margin = Thickness(0, 2, 0, 4)
        collapsed = title in self.profile['collapsed']
        exp.IsExpanded = searching or not collapsed   # при поиске показываем найденное
        label = _text(u'{0}   {1}'.format(title, count))
        label.FontWeight = FontWeights.Bold
        exp.Header = label
        wrap.Margin = Thickness(0, 2, 0, 0)
        exp.Content = wrap
        exp.Expanded += self._collapse_handler(title, False)
        exp.Collapsed += self._collapse_handler(title, True)
        return exp

    def _section_handler(self, title, names, show):
        def handler(sender, args):
            args.Handled = True
            self.set_worksets(names, show, u'{0} — {1}'.format(title, u'On' if show else u'Off'))
        return handler

    def _collapse_handler(self, title, collapsed):
        def handler(sender, args):
            if not sender.Equals(args.OriginalSource) or self.search_box.Text:
                return
            names = self.profile['collapsed']
            if collapsed and title not in names:
                names.append(title)
            elif not collapsed and title in names:
                names.remove(title)
            else:
                return
            self.save_profile()
        return handler

    def all_names(self):
        return [w['name'] for w in self.snap['worksets']] if self.snap else []

    def shown_names(self):
        """РБ видимых групп — на них действуют All On / All Off."""
        shown = set()
        for _, is_hidden, names in self.ws_sections():
            if not is_hidden:
                shown.update(names)
        return [name for name in self.all_names() if name in shown]

    def set_worksets(self, names, show, label):
        self.request('worksets', names=list(names), show=show, label=label)

    def on_all_on(self, sender, args):
        self.set_worksets(self.shown_names(), True, u'все рабочие наборы — On')

    def on_all_off(self, sender, args):
        self.set_worksets(self.shown_names(), False, u'все рабочие наборы — Off')

    def on_workset_tile(self, sender, args):
        name, visible = sender.Tag
        show = not visible
        self.set_worksets([name], show, u'{0} — {1}'.format(name, u'On' if show else u'Off'))

    def on_search(self, sender, args):
        self.render_ws_area()
        self.update_enabled()

    def on_edit_groups(self, sender, args):
        editor = GroupEditor(self.all_names(), self.profile['groups'],
                             self.profile['workset_names'],
                             self.uiapp.MainWindowHandle)
        result = editor.show()
        if result is None:
            return
        self.profile['groups'], self.profile['workset_names'] = result
        if not self.save_profile():
            return
        self.render_ws_area()
        self.update_enabled()
        self.status(u'Настройки рабочих наборов сохранены.')

    # ---------- вкладка «Категории» ----------
    def render_categories(self):
        self.wraps['cat'] = []
        for kind in KINDS:
            panel = getattr(self, kind + '_panel')
            header = getattr(self, kind + '_header')
            panel.Children.Clear()
            items = self.snap['categories'][kind] if self.snap else []
            keys = self.profile['categories'][kind]
            on = sum(1 for i in items if i['visible'])
            header.Text = u'{0}   {1}/{2}'.format(KIND_TITLES[kind], on, len(keys))
            if not keys:
                panel.ItemWidth = float('nan')
                panel.Children.Add(_text(u'Не выбрано — нажмите ⚙ вверху справа.', gray=True))
                continue
            self.new_wrap('cat', panel)
            if not items:   # нет модели / неподходящий вид — показываем по профилю
                names = dict(self.snap['catalog'][kind]) if self.snap else {}
                items = [{'key': k, 'name': names.get(k, k), 'exists': True, 'available': False,
                          'visible': False} for k in keys]
            for item in items:
                if not item['exists']:
                    state, tip = 'none', u'{0}\nНет такой категории в этой модели.'.format(item['name'])
                elif not item['available']:
                    state, tip = 'none', u'{0}\nКатегорию нельзя скрыть на этом виде.'.format(item['name'])
                else:
                    state, tip = ('on' if item['visible'] else 'off'), item['name']
                panel.Children.Add(self.tile(short_category_name(item['name']), state, tip,
                                             (kind, item['key'], item['visible'], state, item['name']),
                                             self.on_category_tile))

    def set_categories(self, keys_by_kind, show, label):
        self.request('categories', keys=keys_by_kind, show=show, label=label)

    def on_category_tile(self, sender, args):
        kind, key, visible, state, name = sender.Tag
        if state == 'none':
            self.status(sender.ToolTip)
            return
        show = not visible
        self.set_categories({kind: [key]}, show, u'категория «{0}» — {1}'.format(
            name, u'On' if show else u'Off'))

    def _all_categories(self, show, kinds=KINDS):
        keys = dict((kind, list(self.profile['categories'][kind])) for kind in kinds
                    if self.can_edit(kind))
        if not any(keys.values()):
            self.status(u'Нет быстрых категорий, которые можно изменить на этом виде.')
            return
        what = (u'все быстрые категории' if len(kinds) > 1
                else u'быстрые категории: {0}'.format(KIND_TITLES[kinds[0]].lower()))
        self.set_categories(keys, show, u'{0} — {1}'.format(what, u'On' if show else u'Off'))

    def on_cat_all_on(self, sender, args):
        self._all_categories(True)

    def on_cat_all_off(self, sender, args):
        self._all_categories(False)

    def _kind_handler(self, kind, show):
        """On/Off в заголовке раздела «Элементы» или «Аннотации»."""
        def handler(sender, args):
            args.Handled = True   # не сворачивать раздел
            self._all_categories(show, (kind,))
        return handler

    def on_cat_setup(self, sender, args):
        catalog = self.snap['catalog'] if self.snap else {'model': [], 'annotation': []}
        if not catalog['model'] and not catalog['annotation']:
            self.status(u'Откройте модель проекта, чтобы выбрать категории.')
            return
        editor = CategoryEditor(catalog, self.profile['categories'], self.uiapp.MainWindowHandle)
        result = editor.show()
        if result is None:
            return
        self.profile['categories'] = result
        if not self.save_profile():
            return
        self.status(u'Быстрые категории сохранены.')
        self.request('refresh')

    # ---------- вкладка «Цвета» ----------
    def color_rows(self):
        return fc.rows(self.colors_applied or [], self.color_changes)

    def sync_colors(self, target):
        if self.color_target != target:
            # Do not silently transfer template drafts to temporary view properties.
            if (self.color_target and target and self.color_target[:2] == target[:2]
                    and self.temporary_filters and self.color_changes):
                self.saved_drafts[self.color_target] = self.color_changes
                self.color_changes = {}
            if self.color_target and not self.color_changes:
                self.status(u'')
            if self.color_changes:
                self.color_changes.clear()
                self.status(u'Вид или шаблон сменился. Несохранённые правки цветов сброшены.')
            self.color_target = target
            if target and not self.temporary_filters:
                self.color_changes = self.saved_drafts.pop(target, {})
        if target and self.colors_applied is not None:
            paused = self.paused_filters.get(target[::2], {})
            remaining = dict((r['id'], r['uid']) for r in self.colors_applied
                             if not r['enabled'] and r['editable']
                             and paused.get(r['id']) == r['uid'])
            self.paused_filters[target[::2]] = remaining

    def color_switches(self, prepare=False):
        paused = self.paused_filters.get(self.color_target[::2], {}) if self.color_target else {}
        current = self.colors_applied or []
        restore, available = fc.switch_state(current, paused)
        if not prepare:
            return restore, available
        return restore, fc.switches(current, paused if restore else {})

    def update_color_buttons(self):
        ready = bool(self.color_target and self.colors_applied is not None and not self.busy)
        write = ready and self.can_edit('filters') and not self.color_error
        count = len(self.color_changes)
        restore, available = self.color_switches()
        total = count or len(self.profile_edits)
        self.colors_apply_button.Content = u'Применить ({0})'.format(total)
        self.colors_apply_button.IsEnabled = bool(write and total)
        separate = len(fc.only_visibility(self.color_changes))
        self.visibility_only_button.Visibility = (Visibility.Visible if 0 < separate < count
                                                   else Visibility.Collapsed)
        self.visibility_only_button.Content = u'Только видимость ({0})'.format(separate)
        self.visibility_only_button.IsEnabled = bool(write and separate)
        self.colors_undo_button.IsEnabled = bool(count and not self.busy)
        self.colors_clear_button.Content = u'Включить обратно' if restore else u'Выключить окраску'
        self.colors_clear_button.IsEnabled = bool(write and available and not count)
        self.colors_clear_button.ToolTip = (u'Вернуть только выключенную этой кнопкой окраску' if restore else
                                           u'Выключить окраску всех видимых РБ. Элементы останутся видны.')
        self.colors_add_button.IsEnabled = bool(write)
        self.colors_refresh_button.IsEnabled = not self.busy
        self.colors_panel.IsEnabled = bool(ready and not self.color_error)
        self.colors_take_button.IsEnabled = bool(ready and self.colors_applied and not count)
        self.save_colors_file.IsEnabled = bool(ready and not count and not self.color_error
            and any(r['editable'] and r['color'] for r in self.colors_applied))
        # A profile with no applied filters can still receive a color file.
        self.load_colors_file.IsEnabled = bool(write and not count)
        self.colors_setup_button.IsEnabled = bool(self.color_info and not self.busy)
        self.overlay_panel.IsEnabled = bool(self.color_info and not self.busy)
        self.overlay_button.IsEnabled = bool(self.overlay_key and not self.busy and
                                             (self.overlay or self.color_info))
        self.overlay_button.Content = u'Выключить' if self.overlay else u'Включить'

    def render_colors(self):
        panel = self.colors_panel
        panel.Children.Clear()
        self.color_error = self.color_read_error
        if self.colors_applied is not None:
            try:
                fc.validate(self.colors_applied, self.color_changes)
            except ValueError as exc:
                self.color_error = unicode(exc)
        self.profile_edits, self.profile_conflicts = {}, {}
        if self.color_info and self.colors_applied and not self.color_error:
            self.profile_edits, self.profile_conflicts = fc.profile_differences(
                self.color_info, self.profile['colors'], self.colors_applied)
        tip = u'Применить ручные правки' if self.color_changes else u'Цвета совпадают с профилем.'
        if self.profile_edits and not self.color_changes:
            lines = [u'Цвета из профиля. Прозрачность и видимость сохранятся.']
            for edit in self.profile_edits.values():
                before, after = edit['before'], edit['after']
                lines.append(u'{0}   {1} → {2}'.format(before['filter'], _hex_rgb(before['color']),
                                                       _hex_rgb(after['color'])))
            tip = u'\n'.join(lines)
        if self.profile_conflicts:
            if not self.profile_edits and not self.color_changes:
                tip = u'Нет однозначной замены.'
            tip += u'\nРазные цвета по моделям. Пропущены фильтры\n' + u'\n'.join(
                r['filter'] for r in self.profile_conflicts.values())
        self.colors_apply_button.ToolTip = tip
        note = self.color_error
        if not note and not self.color_target:
            note = u'Откройте план, разрез, фасад или 3D-вид.'
        if not note:
            target = self.snap['targets']['filters']
            if self.temporary_filters:
                note = u'Временные свойства · только этот вид'
                if any(k[:2] == self.color_target[:2] for k in self.saved_drafts):
                    note += u'\nПравки шаблона отложены до выхода из временного режима.'
            elif target['controlled']:
                note = u'Шаблон «{0}» · видов {1}'.format(target['name'], target['uses'])
                if self.snap['blocked']['filters']:
                    note += u'\nТолько чтение. Для правок включите «Разрешаю менять шаблон вида».'
            else:
                note = u'Вид «{0}»'.format(self.snap['view_name'])
        if self.overlay:
            note += u'\nВключена временная подсветка.'
        if self.duct_percent is not None:
            note += u'\nКороба СС · прозрачность Revit {0}%'.format(self.duct_percent)
        if self.color_changes and not self.color_error:
            note += u'\nНе применено правок — {0}.'.format(len(self.color_changes))
        elif self.profile_edits:
            note += u'\nЦвета из профиля → ' + u', '.join(
                e['before']['name'] for e in list(self.profile_edits.values())[:3])
            if len(self.profile_edits) > 3:
                note += u' и ещё {0}'.format(len(self.profile_edits)-3)
        if self.profile_conflicts:
            names = sorted(r['filter'][len(vm_colors.PREFIX):] for r in self.profile_conflicts.values())
            label = names[0] if len(names) == 1 else u'{0} и ещё {1}'.format(names[0], len(names)-1)
            note += u'\n{0} · разные цвета по моделям. Сохранён цвет Revit.'.format(label)
        rows = self.color_rows() if not self.color_error else self.colors_applied or []
        self.colors_state_label.Text = note
        self.colors_columns.Visibility = Visibility.Visible if rows else Visibility.Collapsed
        self.colors_take_button.Visibility = Visibility.Visible if self.colors_applied else Visibility.Collapsed
        if not rows and self.color_target and not self.color_error:
            source = u'В шаблоне' if target['controlled'] and not self.temporary_filters else u'На виде'
            empty = _text(source + u' нет фильтров РБ.', gray=True)
            empty.Margin = Thickness(2, 6, 2, 0)
            empty.ToolTip = u'Здесь отображаются фильтры с префиксом 3_ВСЕ_РБ_.'
            empty.TextWrapping = TextWrapping.Wrap
            empty.TextTrimming = getattr(TextTrimming, 'None')
            panel.Children.Add(empty)
        for adding, models, part in fc.filter_groups(self.color_info, rows):
            names = [vm_color_editor._short_title(title) for title in models]
            if not names:
                title = u'РБ нет в загруженных моделях'
            elif len(names) == 1:
                title = names[0]
            else:
                title = u'Общий РБ · ' + u', '.join(names)
            if adding:
                title = u'К добавлению · ' + title
            header = _text(u'{0} ({1})'.format(title, len(part)))
            header.TextWrapping = TextWrapping.Wrap
            header.TextTrimming = getattr(TextTrimming, 'None')
            header.ToolTip = u'\n'.join(models) or title
            header.FontWeight = FontWeights.SemiBold
            header.Margin = Thickness(0, 7, 0, 3)
            panel.Children.Add(header)
            for row in part:
                panel.Children.Add(self.color_row(row, None))
        self.render_overlay()
        self.update_color_buttons()

    def render_overlay(self):
        panel = self.overlay_panel
        panel.Children.Clear()
        info = self.color_info
        self.overlay_matches = bool(self.overlay and info and
            vm_scheme.same_overlay(info, self.applied_colors, self.profile['colors']))
        if self.overlay:
            label = _text(self.overlay)
            label.TextWrapping = TextWrapping.Wrap
            panel.Children.Add(label)
        groups = vm_scheme.panel_groups(info, self.profile['colors']) if info else []
        if self.overlay_matches:
            fc.reflect_duct_percent(groups, info['title'], self.duct_percent)
        editable = fc.can_edit_overlay(self.overlay, self.overlay_key in self.paused_views, groups)
        if self.overlay and not self.overlay_matches:
            hint = u'На виде другая подсветка. Настройте её заново или выключите.'
            editable = False
        elif not groups:
            hint = u'Для разных цветов одноимённых РБ откройте «Настроить по моделям».'
        elif not self.overlay and editable:
            hint = u'Подсветка выключена. Нажмите на название РБ или выберите модель.'
        elif not self.overlay:
            hint = u'Подсветка выключена. Нажмите «Включить», чтобы вернуть цвета.'
        else:
            hint = None
        if hint:
            label = _text(hint, gray=True)
            label.TextWrapping = TextWrapping.Wrap
            panel.Children.Add(label)
        for group in groups:
            controls = [self.color_row(group, None)]
            if self.model_open.get(group['model'], True):
                for cell in group['members']:
                    detail = self.color_row(cell, None)
                    detail.Margin = Thickness(26, 1, 0, 1)
                    controls.append(detail)
            for ctl in controls:
                if not editable:
                    for part in ctl.Children:
                        part.IsEnabled = False
                    if ctl is controls[0]:
                        summary = ctl.Children[0]
                        summary.IsEnabled = True
                        summary.Children[1].IsEnabled = False
                panel.Children.Add(ctl)
        if self.duct_percent is not None:
            hint = _text(u'Короба СС · прозрачность Revit {0}%. Сброс — через выход из временных свойств вида.'.format(self.duct_percent))
            hint.TextWrapping = TextWrapping.Wrap
            hint.Margin = Thickness(0, 6, 0, 2)
            panel.Children.Add(hint)
        if info and self.applied_colors:
            paint = vm_scheme.route(info, self.applied_colors)['paint']
            for model, name in sorted(paint):
                if not vm_matrix.is_target(model):
                    label = _text(u'Общий цвет · {0} · {1}'.format(model, name))
                    label.TextWrapping = TextWrapping.Wrap
                    panel.Children.Add(label)

    def stage_color(self, row, field, value):
        fc.stage(self.color_changes, row, field, value)
        self.render_colors()

    def on_filter_remove(self, sender, args):
        fc.toggle_remove(self.color_changes, sender.Tag)
        self.render_colors()

    def on_filter_tile(self, sender, args):
        row = sender.Tag
        if row['id'] in self.color_changes:
            # Never include pending style edits in an immediate visibility change.
            fc.toggle_visibility(self.color_changes, row)
            self.render_colors()
        else:
            self.request('visibility_now', row=row)

    def apply_filters(self, uidoc, bulk):
        if bulk:
            restore, changes = self.color_switches(prepare=True)
        else:
            changes = fc.to_apply(self.color_changes, self.profile_edits)
        count = vm_colors.apply_changes(uidoc, self.color_target, changes,
                                        self.profile['allow_template'], self.confirm_filter_template,
                                        self.profile['colors'])
        if bulk:
            paused = self.paused_filters.setdefault(self.color_target[::2], {})
            for key, change in changes.items():
                if restore:
                    paused.pop(key, None)
                else:
                    paused[key] = change['before']['uid']
        else:
            self.color_changes.clear()
        self.refresh(self.uiapp)
        removed = sum(1 for c in changes.values() if c.get('remove'))
        if removed:
            self.status(u'Снято фильтров — {0}. Остальных правок — {1}.'.format(removed, count - removed))
            return
        hidden = sum(1 for c in changes.values() if c['before'] and
                     fc.shown(c['before']) and not fc.shown(c['after']))
        shown = sum(1 for c in changes.values() if c['before'] and
                    not fc.shown(c['before']) and fc.shown(c['after']))
        self.status(u'Скрыто РБ — {0}. Показано — {1}.'.format(hidden, shown) if hidden or shown
                    else u'Обновлено фильтров РБ: {0}.'.format(count))

    def on_add_colors(self, sender, args):
        info = self.color_info
        mat = vm_matrix.Matrix(info, self.view_colors(), PALETTE)
        used = set(r['name'] for r in self.color_rows() if r['editable'])
        groups = fc.picker_groups(info, used)
        chosen = WorksetPicker(groups, self.uiapp.MainWindowHandle).show()
        for name in chosen:
            fc.add(self.color_changes, mat.items[name])
        if chosen:
            self.render_colors()

    def on_colors_undo(self, sender, args):
        self.color_changes.clear()
        self.render_colors()
        self.status(u'Правки отменены.')

    def toggle_overlay(self, uidoc):
        if vm_dc.active(uidoc.ActiveView):
            vm_dc.remove(uidoc)
            self.paused_views.add(self.overlay_key)
        else:
            colors = self.profile['colors']
            plan = vm_scheme.route(vm_colors.scan(uidoc.Document), colors)
            if not plan['paint']:
                self.paused_views.discard(self.overlay_key)
                self.render_colors()
                self.status(u'Отметьте нужные РБ или откройте «Настроить по моделям».')
                return
            vm_colors.preview(uidoc, colors, plan)
            self.paused_views.discard(self.overlay_key)
        self.refresh(self.uiapp)
        self.status(u'Подсветка включена.' if self.overlay else u'Подсветка выключена.')

    def model_summary(self, group):
        key = group['model']
        count = len(group['names'])
        expanded = self.model_open.get(key, True)
        line = Grid()
        line.Margin = Thickness(0, 3, 0, 3)
        for width in (GridLength(26), GridLength(1, GridUnitType.Star), GridLength(40)):
            col = ColumnDefinition()
            col.Width = width
            line.ColumnDefinitions.Add(col)
        arrow = Button()
        arrow.Content = u'▾' if expanded else u'▸'
        arrow.ToolTip = u'Свернуть рабочие наборы' if expanded else u'Показать рабочие наборы'
        arrow.Padding = Thickness(0)
        arrow.Tag = (key, expanded)
        arrow.Click += self.toggle_model_list
        action = u'Выключить' if group['enabled'] else u'Включить'
        tip = u'{0} подсветку всех РБ в группе «{1}»'.format(action, group['title'])
        title = self.color_tile(vm_color_editor._short_title(group['title']),
                                group['enabled'] and self.overlay_matches, tip,
                                group, self.toggle_model_colors)
        title.Content.FontWeight = FontWeights.SemiBold
        if group['enabled'] is None and self.overlay_matches:
            title.Background, title.Content.Foreground, title.BorderBrush = COLORS['part']
        total = _text(u'{0}/{1}'.format(group['count'], count), gray=True)
        total.HorizontalAlignment = HorizontalAlignment.Center
        total.ToolTip = u'Включено РБ в схеме из общего числа в этой группе'
        for i, ctl in enumerate((arrow, title, total)):
            Grid.SetColumn(ctl, i)
            line.Children.Add(ctl)
        return line

    def toggle_model_list(self, sender, args):
        model, expanded = sender.Tag
        self.model_open[model] = not expanded
        self.render_colors()

    def toggle_model_colors(self, sender, args):
        group = sender.Tag
        enable = group['enabled'] is not True
        self.request('cell_edit', row=group, action='enable', value=enable)

    def color_tile(self, caption, on, tip, row, handler):
        tile = self.tile(caption, 'on' if on else 'off', tip, row, handler)
        tile.Margin = Thickness(0, 1, 0, 1)
        tile.Content.FontSize = 12
        tile.Content.TextWrapping = TextWrapping.Wrap
        tile.Content.TextTrimming = getattr(TextTrimming, 'None')
        if not on:
            tile.Background = Brushes.Transparent
        return tile

    def color_row(self, row, present):
        grid = Grid()
        grid.Margin = Thickness(0, 1, 0, 1)
        for index, width in enumerate((GridLength(3.3, GridUnitType.Star), GridLength(32),
                                       GridLength(1, GridUnitType.Star), GridLength(40))):
            col = ColumnDefinition()
            col.Width = width
            if index == 2:
                col.MinWidth, col.MaxWidth = 48, 78
            grid.ColumnDefinitions.Add(col)
        removing = False
        caption = vm_profile.short_workset_name(row['name'], self.profile['workset_names'])
        if 'members' in row:
            tile = self.model_summary(row)
        elif row.get('model'):
            on = row['enabled'] and self.overlay_matches
            tip = u'{0} · {1}\n{2} подсветку. Видимость элементов не меняется.'.format(
                row['title'], row['name'], u'Выключить' if on else u'Включить')
            tile = self.color_tile(caption, on, tip, row, self.on_color_tile)
        else:
            current = 'uid' in row
            if row.get('legacy_scope') == 'own':
                caption += u' · основная'
            elif row.get('legacy_scope') == 'link':
                caption += u' · связь'
            action_col = ColumnDefinition()
            action_col.Width = GridLength(28)
            grid.ColumnDefinitions.Add(action_col)
            removing = bool(self.color_changes.get(row['id'], {}).get('remove'))
            on, pending = fc.display_state(row, self.color_changes)
            writable = row['editable'] and not self.snap['blocked']['filters']
            if not row['editable']:
                caption += u' · другое правило'
            elif removing:
                on = fc.shown(self.color_changes[row['id']]['before'])
            elif pending is not None:
                caption += u' · к показу' if pending else u' · к скрытию'
            elif not row['enabled']:
                caption += u' · без окраски'
            elif row.get('filter', '').endswith(vm_colors.COMMON_SUFFIX):
                caption += u' · общий'
            tip = row.get('filter', row['name']) + u'\n'
            tip += (u'Скрыть' if on else u'Показать') + u' элементы этого РБ'
            if pending is not None:
                tip = u'Отменить ожидающее изменение видимости'
            elif row['id'] in self.color_changes:
                tip += u' вместе с правками строки после «Применить»'
            if not current:
                tip = u'После добавления нажмите на название, чтобы скрыть элементы.'
            button = self.color_tile(caption, on, tip, row, self.on_filter_tile)
            button.IsEnabled = bool(writable and current and not removing)
            if row['editable']:
                owner = (u'с шаблона' if self.snap['targets']['filters']['controlled']
                         else u'с вида')
                hint = (u'Отменить снятие фильтра' if removing else
                        u'Снять фильтр {0} после «Применить». Сам фильтр останется в проекте.'.format(owner))
                if not current:
                    hint = u'Отменить добавление РБ'
                action = _icon_button(u'\uE7A7' if removing else u'\uE74D',
                                      hint + u'\n' + row.get('filter', row['name']), self.on_filter_remove,
                                      self.filter_action_style)
                action.Tag = row
                action.IsEnabled = bool(writable or removing or not current)
                Grid.SetColumn(action, 4)
                grid.Children.Add(action)
            tile = button
        if removing:
            marker = _text(u'К снятию')
            marker.Foreground = _brush('#A33724')
            marker.HorizontalAlignment = HorizontalAlignment.Center
            marker.VerticalAlignment = VerticalAlignment.Center
            marker.ToolTip = row['filter']
            Grid.SetColumn(marker, 1)
            Grid.SetColumnSpan(marker, 3)
            grid.Children.Add(tile)
            grid.Children.Add(marker)
            return grid
        color = row['color'] or [200, 200, 200]
        swatch = Button()
        swatch.Style = self.tile_style
        swatch.Height = 22
        swatch.VerticalAlignment = VerticalAlignment.Center
        swatch.Background = SolidColorBrush(Color.FromRgb(*color))
        swatch.BorderBrush = Brushes.Gray
        swatch.Margin = Thickness(4, 2, 2, 2)
        swatch.ToolTip = u'Цвет — нажмите, чтобы изменить'
        if 'members' in row:
            swatch.ToolTip = u'Задать цвет всем РБ в этой группе и включить их окраску'
            if not row['color']:
                swatch.Content = u'…'
                swatch.ToolTip = u'Разные цвета. Нажмите, чтобы выбрать один цвет для всей группы.'
        swatch.Tag = row
        swatch.Click += self.on_color_swatch
        slider = Slider()
        slider.Minimum = 0
        slider.Maximum = 100
        slider.TickFrequency = 5
        slider.IsSnapToTickEnabled = True
        slider.Value = row['transparency'] or 0
        slider.VerticalAlignment = VerticalAlignment.Center
        if row.get('model') and fc.duct_slider(row) and row['title'] != self.color_info['title']:
            slider.ToolTip = u'Прозрачность коробов СС и подсветки КНК. Только на этом виде.'
        elif row.get('model'):
            slider.ToolTip = (u'Прозрачность подсветки всех РБ этой модели' if 'members' in row
                              else u'Прозрачность подсветки. Геометрия не меняется.')
        else:
            slider.ToolTip = u'Прозрачность поверхностей по фильтру Revit'
            swatch.IsEnabled = slider.IsEnabled = bool(writable and pending is None)
            if not row['enabled']:
                slider.ToolTip += u'. Изменение включит фильтр.'
                swatch.ToolTip += u'. Изменение включит фильтр.'
        slider.Tag = row
        value = _text(u'—' if row['transparency'] is None else u'{0}%'.format(row['transparency']))
        value.FontSize = 12
        value.Margin = Thickness(4, 0, 0, 0)
        slider.ValueChanged += self._slider_label(value)
        slider.PreviewMouseUp += self.on_color_slider
        slider.KeyUp += self.on_color_slider
        for col, ctl in enumerate((tile, swatch, slider, value)):
            Grid.SetColumn(ctl, col)
            grid.Children.Add(ctl)
        return grid

    @staticmethod
    def _slider_label(label):
        def handler(sender, args):
            if sender.Tag['transparency'] is None:
                sender.Tag['_slider_moved'] = True
            label.Text = u'{0}%'.format(int(round(sender.Value)))
        return handler

    def on_color_tile(self, sender, args):
        self.request('cell_edit', row=sender.Tag, action='toggle')

    def edit_overlay(self, uidoc, row, action, value):
        info = vm_colors.scan(uidoc.Document)
        old = self.profile['colors']
        matrix = vm_matrix.Matrix(info, old, PALETTE)
        name, model = row['name'], row['model']
        if 'members' in row:
            matrix.edit_model(model, row['names'], action, value)
        elif not matrix.in_panel(name, model):
            raise ValueError(u'Изменился состав моделей. Повторите настройку.')
        elif action == 'rgb':
            matrix.set_cell(name, model, value)
        elif action == 'alpha':
            matrix.set_opacity(name, model, value)
        else:
            matrix.toggle(name, model)
        updated = matrix.snapshot()
        previous = vm_dc.current()
        plan = vm_scheme.route(info, updated)
        if action == 'alpha' and fc.duct_slider(row) and row['title'] != info['title']:
            rows = vm_scheme.panel_rows(info, updated)
            target = fc.duct_target(rows, info['title'])
            enabled = any(r['model'] == model and fc.duct_slider(r) and r['enabled'] for r in rows)
            if enabled and (not target or target['model'] != model):
                raise ValueError(u'Несколько моделей СС с активным КНК. Изменение отменено.')
            if enabled:
                view = uidoc.ActiveView
                if (not previous or not previous.matches(view) or previous.error or
                        not vm_scheme.same_overlay(info, previous.vm_colors, old)):
                    raise ValueError(u'Подсветка изменилась. Обновите список.')
                saved = [False]

                def prepare():
                    return vm_colors._scene(view, updated, plan, allow_empty=True, reuse=True)

                def publish(scene):
                    vm_dc.show(uidoc, scene)
                    self.profile['colors'] = updated
                    vm_profile.save(self.profile, preserve_folder=True)
                    saved[0] = True

                try:
                    vm_ducts.apply_slider(view, target, vm_dc.title, vm_colors._solid_fill,
                                          vm_revit._run, prepare, publish)
                except Exception:
                    self.profile['colors'] = old
                    try:
                        if saved[0]:
                            vm_profile.save(self.profile, preserve_folder=True)
                    finally:
                        vm_dc.restore(uidoc, previous)
                    raise
                self.refresh(self.uiapp)
                self.status(u'Прозрачность коробов СС — {0}%. Только этот вид.'.format(value))
                return
        vm_colors.preview(uidoc, updated, plan, reuse=action in ('rgb', 'alpha'))
        self.profile['colors'] = updated
        if not self.save_profile():
            self.profile['colors'] = old
            vm_dc.restore(uidoc, previous)
            self.refresh(self.uiapp)
            return
        self.refresh(self.uiapp)
        self.status(u'Подсветка обновлена на этом виде.' if self.overlay else u'Подсветка отключена.')

    def on_color_swatch(self, sender, args):
        self.request('color_pick', row=sender.Tag)

    def on_color_slider(self, sender, args):
        row = sender.Tag
        value = int(round(sender.Value))
        if value == row['transparency'] or (row['transparency'] is None and not value and not row.get('_slider_moved')):
            return
        if row.get('model'):
            self.request('cell_edit', row=row, action='alpha', value=value)
            return
        self.stage_color(row, 'transparency', value)

    def filter_color_file(self, save):
        if self.color_error or self.colors_applied is None or self.color_changes:
            raise ValueError(u'Сначала примените или отмените правки цветов.')
        dlg = SaveFileDialog() if save else OpenFileDialog()
        dlg.Title = u'Сохранить цвета РБ' if save else u'Загрузить цвета РБ'
        dlg.Filter = u'Цвета View Manager (*.colors.json)|*.colors.json'
        dlg.DefaultExt = '.colors.json'
        if save:
            dlg.FileName = u'Цвета РБ.colors.json'
        if dlg.ShowDialog() != True:
            return
        if save:
            data = vm_color_profile.export_profile(self.colors_applied)
            if not data['filter_colors']:
                raise ValueError(u'На виде нет цветов РБ для сохранения.')
            vm_color_profile.write_file(dlg.FileName, data)
            self.status(u'Сохранено цветов РБ — {0}.'.format(len(data['filter_colors'])))
        else:
            self.load_filter_colors(vm_color_profile.read_file(dlg.FileName))

    def load_filter_colors(self, data):
        if self.color_changes or not self.color_target or self.colors_applied is None:
            raise ValueError(u'Проверьте вид и завершите текущие правки цветов.')
        edits, skipped = fc.transfer_colors(data['filter_colors'], self.colors_applied,
                                             vm_colors._catalog(self.doc))
        fc.validate(self.colors_applied, edits)
        self.color_changes = edits
        self.render_colors()
        added = sum(1 for e in edits.values() if e['before'] is None)
        if edits:
            note = u'Добавить фильтров — {0}, обновить — {1}. Нажмите «Применить».'.format(
                added, len(edits) - added)
        else:
            note = u'В файле нет изменений для этого вида.'
        if skipped:
            note += u' Не найдено подходящих фильтров — {0}.'.format(len(skipped))
        self.status(note)

    def on_colors_take(self, sender, args):
        rows = [r for r in self.colors_applied or [] if r['editable'] and r['color'] and r['visible']]
        if not rows:
            self.status(u'На виде нет фильтров 3_ВСЕ_РБ_ — забирать нечего.')
            return
        rows, conflicts = vm_scheme.profile_rows(rows)
        if rows:
            old = self.profile['colors']
            self.profile['colors'] = vm_scheme.take(old, rows)
            if not self.save_profile():
                self.profile['colors'] = old
                return
            self.render_colors()
        msg = u'В профиль сохранено РБ: {0}.'.format(len(set(r['name'] for r in rows)))
        own = dict((r['name'], (r['color'], r['transparency'])) for r in rows if r['scope'] == 'own')
        split = [r['name'] for r in rows if r['scope'] == 'link' and r['name'] in own
                 and own[r['name']] != (r['color'], r['transparency'])]
        if split:
            msg += u' Для разных цветов выбран цвет основной модели: ' + u', '.join(split)
        if conflicts:
            msg += u' Пропущены разные настройки одного РБ: ' + u', '.join(conflicts)
        self.status(msg)

    def on_colors_setup(self, sender, args):
        self.request('colors_setup')

    def view_colors(self):
        return vm_scheme.view_defaults(self.profile['colors'], self.colors_applied or [])

    def edit_colors(self):
        info = self.color_info
        if not info or (not info['own'] and not info['links']):
            self.status(u'Откройте модель с рабочими наборами или связями.')
            return
        initial = self.view_colors()
        editor = vm_color_editor.ColorEditor(info, initial, self.uiapp.MainWindowHandle,
                                             self.overlay_key not in self.paused_views)
        result = editor.show()
        if result is None:
            return
        old = self.profile['colors']
        result = vm_scheme.edited_profile(old, initial, result)
        self.profile['colors'] = result
        if not self.save_profile():
            self.profile['colors'] = old
            return
        uidoc = self.uiapp.ActiveUIDocument
        plan = vm_scheme.route(info, result)
        paused = result['split'] and not editor.preview_box.IsChecked
        try:
            if paused:
                if vm_dc.active(uidoc.ActiveView):
                    vm_dc.remove(uidoc)
            else:
                vm_colors.preview(uidoc, result, plan)
        except Exception as exc:
            self.refresh(self.uiapp)
            self.status(u'Схема сохранена. Не удалось обновить подсветку: {0}'.format(unicode(exc)))
            return
        if paused:
            self.paused_views.add(self.overlay_key)
        else:
            self.paused_views.discard(self.overlay_key)
        self.refresh(self.uiapp)
        if not result['split']:
            self.status(u'Профиль сохранён. Подсветка по моделям выключена.')
            return
        if paused:
            msg = u'Подсветка на этом виде выключена.'
        elif self.overlay:
            msg = u'Подсветка на этом виде обновлена.'
        else:
            msg = u'Нет выбранных РБ для подсветки.'
        self.status(u'Профиль сохранён. ' + msg)

    def confirm_filter_template(self, name, count, changes):
        lines = []
        for change in changes.values():
            before, after = change['before'], change['after']
            if change.get('remove'):
                action = u'снять с шаблона, сохранить в проекте'
            elif before is None:
                action = u'добавить'
            else:
                edits = []
                if before['enabled'] != after['enabled']:
                    edits.append(u'включить фильтр' if after['enabled'] else u'выключить окраску')
                if fc.shown(before) != fc.shown(after):
                    edits.append(u'показать элементы' if fc.shown(after) else u'скрыть элементы')
                if before['color'] != after['color']:
                    edits.append(u'{0} → {1}'.format(_hex_rgb(before['color']), _hex_rgb(after['color'])))
                    if change.get('overlap'):
                        edits.append(u'может затронуть одноимённый РБ в связях')
                if before['transparency'] != after['transparency']:
                    edits.append(u'прозрачность')
                action = u', '.join(edits)
            lines.append(u'{0} — {1}'.format(after.get('filter', after['name']), action))
        text = u'Изменить шаблон «{0}»?\nЗатронуто видов: {1}. Фильтров: {2}.\n\n'.format(
            name, count, len(lines))
        removed = sum(1 for c in changes.values() if c.get('remove'))
        if removed:
            text += u'Будет снято фильтров — {0}. Их настройки в шаблоне будут потеряны.\n\n'.format(removed)
        text += u'\n'.join(sorted(lines)[:12])
        if len(lines) > 12:
            text += u'\n… ещё {0}'.format(len(lines)-12)
        return MessageBox.Show(text, u'View Manager', MessageBoxButton.YesNo,
                               MessageBoxImage.Question, MessageBoxResult.No) == MessageBoxResult.Yes

    def on_colors_apply(self, sender, args):
        self.request('colors_apply')

    def on_colors_clear(self, sender, args):
        self.request('colors_clear')

    # ---------- вкладка «Шаблоны» ----------
    def render_templates(self):
        folder = self.profile['templates_folder']
        self.tpl_folder_label.Text = folder or u'Папка не выбрана — нажмите «Папка…»'
        query = self.tpl_search_box.Text
        self.tpl_model_list.Items.Clear()
        for t in self.templates:
            if not _matches(t['name'], query):
                continue
            item = _text(t['name'])
            item.Tag = t['id']
            item.ToolTip = u'{0}\nТип вида: {1}'.format(t['name'], t['type'])
            if t['id'] == self.view_template_id:
                item.FontWeight = FontWeights.Bold
                item.ToolTip += u'\nШаблон текущего вида'
            self.tpl_model_list.Items.Add(item)
        self.tpl_library_list.Items.Clear()
        in_model = set(t['name'] for t in self.templates)
        for f in vm_templates.library(folder):
            item = _text(f['name'] + (u'   · есть в модели' if f['name'] in in_model else u''))
            item.Tag = f['path']
            item.ToolTip = f['path']
            self.tpl_library_list.Items.Add(item)
        self.update_tpl_buttons()

    def update_tpl_buttons(self):
        has_folder = bool(self.profile['templates_folder'])
        self.tpl_export_current_button.IsEnabled = self.view_template_id is not None and not self.busy
        for ctl in (self.tpl_export_button, self.tpl_import_button, self.tpl_open_button,
                    self.tpl_rescan_button):
            ctl.IsEnabled = has_folder and not self.busy
        self.tpl_folder_button.IsEnabled = not self.busy

    def on_tpl_search(self, sender, args):
        self.render_templates()

    def on_tpl_rescan(self, sender, args):
        self.render_templates()

    def on_tpl_folder(self, sender, args):
        clr.AddReference('System.Windows.Forms')
        from System.Windows.Forms import DialogResult, FolderBrowserDialog
        dlg = FolderBrowserDialog()
        dlg.Description = u'Папка для шаблонов вида'
        if self.profile['templates_folder']:
            dlg.SelectedPath = self.profile['templates_folder']
        if dlg.ShowDialog() != DialogResult.OK:
            return
        try:
            updated = dict(self.profile, templates_folder=dlg.SelectedPath)
            vm_profile.save(updated)
        except Exception as exc:
            self.status(u'Не удалось сохранить папку шаблонов: {0}'.format(unicode(exc)))
            return
        self.profile = updated
        self.render_templates()
        self.status(u'Папка шаблонов: {0}'.format(dlg.SelectedPath))

    def on_tpl_open(self, sender, args):
        folder = self.profile['templates_folder']
        if folder and os.path.isdir(folder):
            os.startfile(folder)

    def _need_folder(self):
        folder = self.profile['templates_folder']
        if not folder or not os.path.isdir(folder):
            self.status(u'Сначала выберите папку для шаблонов («Папка…»).')
            return False
        return True

    def _confirm_overwrite(self, names):
        folder = self.profile['templates_folder']
        exist = [n for n in names if os.path.exists(os.path.join(folder, vm_templates.file_name(n)))]
        if not exist:
            return True
        answer = MessageBox.Show(
            u'В папке уже есть: {0}.\nПерезаписать?'.format(u', '.join(exist)), u'View Manager',
            MessageBoxButton.YesNo, MessageBoxImage.Question)
        return answer == MessageBoxResult.Yes

    def on_tpl_export(self, sender, args):
        if not self._need_folder():
            return
        chosen = list(self.tpl_model_list.SelectedItems)
        if not chosen:
            self.status(u'Выберите шаблоны в списке «В модели».')
            return
        if not self._confirm_overwrite([c.Text for c in chosen]):
            return
        self.request('tpl_export', ids=[c.Tag for c in chosen])

    def on_tpl_export_current(self, sender, args):
        if not self._need_folder() or self.view_template_id is None:
            return
        name = [t['name'] for t in self.templates if t['id'] == self.view_template_id]
        if name and not self._confirm_overwrite(name):
            return
        self.request('tpl_export', ids=[self.view_template_id])

    def on_tpl_import(self, sender, args):
        chosen = list(self.tpl_library_list.SelectedItems)
        if not chosen:
            self.status(u'Выберите шаблоны в списке «В папке».')
            return
        in_model = set(t['name'] for t in self.templates)
        clash = [os.path.splitext(os.path.basename(c.Tag))[0] for c in chosen]
        clash = [n for n in clash if n in in_model]
        mode = 'copy'
        if clash:
            answer = MessageBox.Show(
                u'В модели уже есть: {0}.\n\nДа — заменить (виды с этим шаблоном переключатся на '
                u'новый).\nНет — добавить копией «… (импорт)».\nОтмена — ничего не делать.'
                .format(u', '.join(clash)), u'View Manager',
                MessageBoxButton.YesNoCancel, MessageBoxImage.Question)
            if answer == MessageBoxResult.Cancel:
                return
            mode = 'replace' if answer == MessageBoxResult.Yes else 'copy'
        self.request('tpl_import', paths=[c.Tag for c in chosen], mode=mode)

    # ---------- общее ----------
    def on_tab(self, sender, args):
        if sender.Equals(args.OriginalSource):
            self.render_header()

    def on_allow_template(self, sender, args):
        self.profile['allow_template'] = bool(self.allow_template_box.IsChecked)
        if not self.save_profile():
            return
        self.request('refresh')

    def save_profile(self):
        try:
            vm_profile.save(self.profile, preserve_folder=True)
            return True
        except Exception as exc:
            self.status(u'Не удалось сохранить настройки: {0}'.format(unicode(exc)))
            return False

    def on_save_profile(self, sender, args):
        dlg = SaveFileDialog()
        dlg.Title = u'Сохранить профиль View Manager'
        dlg.Filter = u'Профиль View Manager (*.json)|*.json'
        dlg.FileName = u'ViewManager_профиль.json'
        if dlg.ShowDialog() != True:
            return
        try:
            vm_profile.write_file(dlg.FileName, self.profile)
            self.status(u'Профиль сохранён: {0}'.format(dlg.FileName))
        except Exception as exc:
            self.status(u'Не удалось сохранить профиль: {0}'.format(unicode(exc)))

    def on_load_profile(self, sender, args):
        dlg = OpenFileDialog()
        dlg.Title = u'Загрузить профиль View Manager'
        dlg.Filter = u'Профиль View Manager (*.json)|*.json|Все файлы (*.*)|*.*'
        if dlg.ShowDialog() != True:
            return
        try:
            imported = vm_profile.read_file(dlg.FileName)
            if not imported['templates_folder']:
                imported['templates_folder'] = (vm_profile.load()['templates_folder']
                                                or self.profile['templates_folder'])
            vm_profile.save(imported)
        except Exception as exc:
            self.status(u'Не удалось загрузить профиль: {0}'.format(unicode(exc)))
            return
        self.profile = imported
        self.allow_template_box.IsChecked = self.profile['allow_template']
        self.status(u'Профиль загружен: {0}'.format(dlg.FileName))
        self.request('refresh')


def _workset_check(name, checked, tag, handler):
    box = CheckBox()
    box.Content = _text(name)
    box.Content.TextWrapping = TextWrapping.Wrap
    box.Content.TextTrimming = getattr(TextTrimming, 'None')
    box.Content.FontSize = 12
    box.HorizontalAlignment = HorizontalAlignment.Stretch
    box.VerticalContentAlignment = VerticalAlignment.Center
    box.Background = Brushes.White
    box.Padding = Thickness(4, 0, 0, 0)
    box.Tag = tag
    box.Click += handler
    frame = Border()
    frame.Child = box
    frame.CornerRadius = CornerRadius(3)
    frame.Padding = Thickness(6, 4, 6, 4)
    frame.BorderThickness = Thickness(1)
    frame.Margin = Thickness(0, 1, 0, 1)
    _check_state(frame, checked)
    return frame


def _check_state(frame, checked):
    box = frame.Child
    box.IsChecked = checked
    frame.Background = COLORS['on'][0] if checked else Brushes.Transparent
    frame.BorderBrush = COLORS['on'][2] if checked else COLORS['none'][2]
    box.Content.Foreground = Brushes.White if checked else COLORS['off'][1]


class WorksetPicker(object):
    def __init__(self, groups, hwnd):
        self.win = _load_xaml('vm_add_colors.xaml')
        _owner_window(self.win, hwnd)
        for key in ('query', 'all_sets', 'listing', 'accept', 'count'):
            setattr(self, key, self.win.FindName(key))
        self.groups, self.chosen = groups, set()
        self.expanded = {}
        self.query.TextChanged += self.render
        self.all_sets.Click += self.render
        self.accept.Click += self.on_ok
        self.win.Loaded += self.focus_query
        self.render()

    def focus_query(self, sender, args):
        self.query.Focus()

    def render(self, sender=None, args=None):
        self.anchor = None
        self.listing.Children.Clear()
        self.sections = []
        query = self.query.Text.strip()
        for index, (title, names) in enumerate(self.groups):
            found = [n for n in names if (self.all_sets.IsChecked or n.startswith('2_'))
                     and _matches(n, query)]
            if not found:
                continue
            exp = Expander()
            exp.Tag = index
            exp.IsExpanded = bool(query) or self.expanded.get(index, not self.sections)
            exp.Margin = Thickness(0, 1, 0, 5)
            exp.Background = self.win.FindResource('WindowBg')
            exp.HorizontalContentAlignment = HorizontalAlignment.Stretch
            header = _text(title)
            header.FontWeight = FontWeights.SemiBold
            header.TextWrapping = TextWrapping.Wrap
            header.TextTrimming = getattr(TextTrimming, 'None')
            header.ToolTip = title
            header.Margin = Thickness(4, 5, 6, 5)
            exp.Header = header
            panel = StackPanel()
            panel.Background = self.win.FindResource('Surface')
            exp.Content = panel
            for name in found:
                frame = _workset_check(name, name in self.chosen, (index, name), self.select)
                frame.Margin = Thickness(19, 1, 1, 1)
                panel.Children.Add(frame)
            exp.Expanded += self.on_expand
            exp.Collapsed += self.on_expand
            self.listing.Children.Add(exp)
            self.sections.append((exp, title, found))
        if not self.sections:
            self.listing.Children.Add(_text(u'Нет доступных РБ по заданным условиям.', gray=True))
        self.update_count()

    def on_expand(self, sender, args):
        if not self.query.Text.strip():
            self.expanded[sender.Tag] = bool(sender.IsExpanded)
        if self.anchor and self.anchor[0][0] == sender.Tag and not sender.IsExpanded:
            self.anchor = None

    def select(self, sender, args):
        self.choose(sender.Tag, bool(sender.IsChecked), Keyboard.Modifiers.HasFlag(ModifierKeys.Shift))

    def choose(self, key, checked, shift):
        visible = [(exp.Tag, name) for exp, title, names in self.sections
                   if exp.IsExpanded for name in names]
        self.anchor = fc.pick_range(self.chosen, visible, self.anchor, key, checked, shift)
        self.update_count()

    def update_count(self):
        for exp, title, names in self.sections:
            hits = 0
            for frame in exp.Content.Children:
                picked = frame.Child.Tag[1] in self.chosen
                _check_state(frame, picked)
                hits += int(picked)
            exp.Header.Text = u'{0}  ({1}/{2})'.format(title, hits, len(names))
        shown = set(name for _, _, names in self.sections for name in names)
        hidden = len(self.chosen - shown)
        self.count.Text = u'Фильтров: {0}'.format(len(self.chosen))
        if hidden:
            self.count.Text += u' (вне поиска: {0})'.format(hidden)
        self.accept.IsEnabled = bool(self.chosen)

    def on_ok(self, sender, args):
        self.win.DialogResult = True

    def show(self):
        return sorted(self.chosen) if self.win.ShowDialog() else []


class CategoryEditor(object):
    """Модальное окно выбора быстрых категорий: вкладки «Элементы» и «Аннотации»."""

    def __init__(self, catalog, chosen, owner_hwnd):
        self.win = _load_xaml('vm_categories.xaml')
        self.tabs = self.win.FindName('tabs')
        self.win.FindName('ok_button').Click += self.on_ok
        _owner_window(self.win, owner_hwnd)
        self.catalog = catalog
        self.chosen = dict((kind, list(chosen.get(kind, []))) for kind in KINDS)
        self.result = None
        self.parts = {}
        for kind in KINDS:
            self.tabs.Items.Add(self.build_tab(kind))
            self.render(kind)

    @staticmethod
    def _handler(func, *bound):
        """Обработчик события WPF (sender, args), вызывающий func(*bound)."""
        def handler(sender, args):
            func(*bound)
        return handler

    def build_tab(self, kind):
        card = Border()
        card.Style = self.win.FindResource('Card')
        dock = DockPanel()
        top = StackPanel()
        DockPanel.SetDock(top, Dock.Top)
        search = TextBox()
        search.Margin = Thickness(0, 0, 0, 8)
        search.ToolTip = u'Поиск категории'
        search.TextChanged += self._handler(self.render, kind)
        buttons = DockPanel()
        buttons.Margin = Thickness(0, 0, 0, 8)
        count = _text(u'', gray=True)
        DockPanel.SetDock(count, Dock.Right)
        buttons.Children.Add(count)
        row = StackPanel()
        row.Orientation = Orientation.Horizontal
        for caption, value in ((u'Отметить найденные', True), (u'Снять с найденных', False)):
            b = Button()
            b.Content = caption
            b.Margin = Thickness(0, 0, 6, 0)
            b.Click += self._handler(self.set_shown, kind, value)
            row.Children.Add(b)
        buttons.Children.Add(row)
        top.Children.Add(search)
        top.Children.Add(buttons)
        dock.Children.Add(top)
        scroll = ScrollViewer()
        scroll.VerticalScrollBarVisibility = ScrollBarVisibility.Auto
        scroll.HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled
        listing = StackPanel()
        listing.Margin = Thickness(2)
        scroll.Content = listing
        dock.Children.Add(scroll)
        card.Child = dock
        tab = TabItem()
        tab.Header = KIND_TITLES[kind]
        tab.Content = card
        self.parts[kind] = {'search': search, 'list': listing, 'count': count}
        return tab

    def render(self, kind):
        part = self.parts[kind]
        listing = part['list']
        listing.Children.Clear()
        chosen = self.chosen[kind]
        known = [k for k, _ in self.catalog[kind]]
        rows = list(self.catalog[kind]) + [(k, k) for k in chosen if k not in known]
        query = part['search'].Text
        for key, name in rows:
            if not _matches(name, query):
                continue
            cb = CheckBox()
            cb.Tag = (kind, key)
            cb.IsChecked = key in chosen
            cb.Margin = Thickness(0, 2, 0, 2)
            cb.Content = _text(name if key in known else name + u'  — нет в этой модели',
                               gray=key not in known)
            cb.Click += self.on_check
            listing.Children.Add(cb)
        self.update_count(kind)

    def update_count(self, kind):
        self.parts[kind]['count'].Text = u'выбрано: {0}'.format(len(self.chosen[kind]))

    def set_one(self, kind, key, on):
        chosen = self.chosen[kind]
        if on and key not in chosen:
            chosen.append(key)
        elif not on and key in chosen:
            chosen.remove(key)

    def on_check(self, sender, args):
        kind, key = sender.Tag
        self.set_one(kind, key, bool(sender.IsChecked))
        self.update_count(kind)

    def set_shown(self, kind, on):
        for cb in self.parts[kind]['list'].Children:
            cb.IsChecked = on
            self.set_one(kind, cb.Tag[1], on)
        self.update_count(kind)

    def show(self):
        self.win.ShowDialog()
        return self.result

    def on_ok(self, sender, args):
        for kind in KINDS:
            order = dict((k, i) for i, (k, _) in enumerate(self.catalog[kind]))
            self.chosen[kind].sort(key=lambda k: (order.get(k, len(order)), k))
        self.result = self.chosen
        self.win.DialogResult = True


PALETTE = ((231, 76, 60), (52, 152, 219), (46, 204, 113), (243, 156, 18), (155, 89, 182),
           (26, 188, 156), (233, 30, 99), (121, 85, 72), (0, 150, 136), (63, 81, 181),
           (205, 220, 57), (255, 87, 34))


def pick_color(rgb):
    """Use the native modal Revit chooser from an ExternalEvent."""
    from Autodesk.Revit.UI import ColorSelectionDialog, ItemSelectionDialogResult
    from Autodesk.Revit.DB import Color as RevitColor
    dlg = ColorSelectionDialog()
    try:
        dlg.OriginalColor = RevitColor(*rgb)
        if dlg.Show() != ItemSelectionDialogResult.Confirmed:
            return None
        chosen = dlg.SelectedColor
        return [int(chosen.Red), int(chosen.Green), int(chosen.Blue)]
    finally:
        dlg.Dispose()


# Keep the editor bound in the panel engine across external event callbacks.
from eomtools import vm_matrix, vm_color_editor


def _find_parent(element, cls):
    """Ближайший предок нужного типа в визуальном дереве (или None)."""
    while element is not None:
        if isinstance(element, cls):
            return element
        try:
            element = VisualTreeHelper.GetParent(element)
        except Exception:
            return None
    return None


def _icon_button(glyph, tooltip, handler, style):
    b = Button()
    b.Style = style
    b.Content = glyph
    b.ToolTip = tooltip
    b.Click += handler
    return b


CHIP_COLORS = {
    # (фон, рамка, текст)
    'manual': (_brush('#E8F5E9'), _brush('#A5D6A7'), _brush('#1B5E20')),
    'auto': (_brush('#F7F9FA'), _brush('#CFD8DC'), _brush('#607D8B')),
    'missing': (_brush('#F5F5F5'), _brush('#E0E0E0'), _brush('#9E9E9E')),
}
CARD_BORDER = _brush('#D5DBE1')
CARD_SELECTED = _brush('#2E7D32')
CARD_DROP_BG = _brush('#F1F8F1')
ZONE_BG = _brush('#FAFBFC')
ZONE_BORDER = _brush('#B0BEC5')
DRAG_FORMAT = 'EOM.ViewManager.Worksets'


class BucketBoard(object):
    """РБ добавляются в одну или несколько групп вручную или по маске.
    Между карточками перетаскивание переносит РБ, а с Ctrl копирует его."""

    def __init__(self, editor):
        self.ed = editor
        self.buckets = editor.groups
        self.word = u'группа'
        self.selected = 0 if self.buckets else None
        self.cards = []
        self.left = {}                         # имя РБ -> (ListBoxItem, подпись)
        self.drag_start = None
        self.drag_item = None
        self.pending_select = None
        self.root = self.build()
        self.fill_left()
        self.render()

    # ---------- построение ----------
    def build(self):
        grid = Grid()
        for width in (GridLength(340), GridLength(12), GridLength(1, GridUnitType.Star)):
            col = ColumnDefinition()
            col.Width = width
            grid.ColumnDefinitions.Add(col)

        left = Border()
        left.Style = self.ed.style('Card')
        dock = DockPanel()
        top = StackPanel()
        DockPanel.SetDock(top, Dock.Top)
        title = DockPanel()
        self.left_count = TextBlock()
        self.left_count.Style = self.ed.style('Hint')
        self.left_count.VerticalAlignment = VerticalAlignment.Center
        DockPanel.SetDock(self.left_count, Dock.Right)
        title.Children.Add(self.left_count)
        h = TextBlock()
        h.Text = u'Рабочие наборы модели'
        h.Style = self.ed.style('H2')
        title.Children.Add(h)
        top.Children.Add(title)
        self.search = TextBox()
        self.search.Margin = Thickness(0, 8, 0, 6)
        self.search.ToolTip = u'Поиск по имени рабочего набора'
        self.search.TextChanged += self.on_filter
        top.Children.Add(self.search)
        self.only_free = CheckBox()
        self.only_free.Margin = Thickness(0, 0, 0, 6)
        self.only_free.Content = _text(u'Только не распределённые вручную')
        self.only_free.Click += self.on_filter
        top.Children.Add(self.only_free)
        dock.Children.Add(top)
        hint = TextBlock()
        hint.Style = self.ed.style('Hint')
        hint.Margin = Thickness(0, 8, 0, 0)
        hint.Text = (u'Перетащите РБ в карточку справа — в списке он останется. Ctrl или Shift — '
                     u'выбрать несколько. Двойной щелчок — добавить в выделенную карточку.')
        DockPanel.SetDock(hint, Dock.Bottom)
        dock.Children.Add(hint)
        self.listbox = ListBox()
        self.listbox.SelectionMode = SelectionMode.Extended
        self.listbox.AllowDrop = True
        self.listbox.PreviewMouseLeftButtonDown += self.on_list_down
        self.listbox.PreviewMouseLeftButtonUp += self.on_list_up
        self.listbox.PreviewMouseMove += self.on_list_move
        self.listbox.MouseDoubleClick += self.on_list_double
        self.listbox.DragOver += self.on_list_drag_over
        self.listbox.Drop += self.on_list_drop
        dock.Children.Add(self.listbox)
        left.Child = dock
        Grid.SetColumn(left, 0)
        grid.Children.Add(left)

        right = DockPanel()
        bar = DockPanel()
        bar.LastChildFill = False
        bar.Margin = Thickness(0, 0, 0, 8)
        DockPanel.SetDock(bar, Dock.Top)
        add = Button()
        add.Content = u'+  Новая ' + self.word
        add.Click += self.on_add
        DockPanel.SetDock(add, Dock.Left)
        bar.Children.Add(add)
        reset = Button()
        reset.Content = u'По умолчанию'
        reset.ToolTip = u'Вернуть группы 0 — Связи, 1 — Второстепенные, 2 — ЭОМ, Прочие'
        reset.Click += self.on_reset
        DockPanel.SetDock(reset, Dock.Right)
        bar.Children.Add(reset)
        right.Children.Add(bar)
        scroll = ScrollViewer()
        scroll.VerticalScrollBarVisibility = ScrollBarVisibility.Auto
        scroll.HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled
        self.cards_panel = StackPanel()
        self.cards_panel.Margin = Thickness(0, 0, 4, 0)
        scroll.Content = self.cards_panel
        right.Children.Add(scroll)
        Grid.SetColumn(right, 2)
        grid.Children.Add(right)
        return grid

    # ---------- список РБ слева ----------
    def short(self, name):
        return vm_profile.short_workset_name(name, self.ed.naming)

    def fill_left(self):
        self.listbox.Items.Clear()
        self.left = {}
        for name in self.ed.model_names:
            item = ListBoxItem()
            item.Tag = name
            item.ToolTip = name
            box = StackPanel()
            label = _text(self.short(name))
            tags = _text(u'', gray=True)
            tags.FontSize = 10.5
            box.Children.Add(label)
            box.Children.Add(tags)
            item.Content = box
            self.listbox.Items.Add(item)
            self.left[name] = (item, tags)
        if not self.ed.model_names:
            note = ListBoxItem()
            note.IsEnabled = False
            note.Content = _text(u'Откройте модель с рабочими наборами.', gray=True)
            self.listbox.Items.Add(note)
        self.update_left()

    def members(self):
        """{индекс карточки: [(имя, 'manual'|'auto'|'missing')]}."""
        names = self.ed.model_names
        known = set(names)
        raw = vm_profile.section_members(names, self.buckets)
        result = {}
        for i, b in enumerate(self.buckets):
            part = list(raw.get(i, []))
            part += [(n, 'missing') for n in b['worksets'] if n not in known]
            result[i] = part
        if None in raw:
            result[None] = raw[None]
        return result

    def update_left(self):
        manual, auto = {}, {}
        for i, part in self.members().items():
            title = self.buckets[i]['name'] if i is not None else OTHER_SECTION
            for name, how in part:
                (manual if how == 'manual' else auto).setdefault(name, []).append(title)
        query = self.search.Text
        free_only = bool(self.only_free.IsChecked)
        shown = 0
        for name, (item, tags) in self.left.items():
            if name in manual:
                tags.Text = u'вручную: ' + u', '.join(manual[name])
            elif name in auto:
                tags.Text = u'авто: ' + u', '.join(auto[name])
            else:
                tags.Text = u'без группы'
            visible = _matches(name, query) and not (free_only and name in manual)
            # Shift может выделить и скрытые строки. Не возвращаем их выделение при смене фильтра.
            if not visible or item.Visibility != Visibility.Visible:
                item.IsSelected = False
            item.Visibility = Visibility.Visible if visible else Visibility.Collapsed
            shown += 1 if visible else 0
        self.left_count.Text = u'{0} из {1}'.format(shown, len(self.left))

    def on_filter(self, sender, args):
        self.update_left()

    def selected_names(self):
        return [i.Tag for i in self.listbox.SelectedItems
                if i.Tag and i.Visibility == Visibility.Visible]

    def on_list_down(self, sender, args):
        item = _find_parent(args.OriginalSource, ListBoxItem)
        # нажатие мимо РБ (полоса прокрутки и т.п.) перетаскивание не начинает
        self.drag_start = args.GetPosition(None) if item is not None else None
        self.drag_item = item
        self.pending_select = None
        # нажатие на уже выделенный РБ при нескольких выделенных не должно сбрасывать
        # выделение — иначе нельзя перетащить сразу несколько
        if (item is not None and item.IsSelected and len(self.selected_names()) > 1
                and Keyboard.Modifiers == MOD_NONE):
            self.pending_select = item
            args.Handled = True

    def on_list_up(self, sender, args):
        if self.pending_select is not None:
            self.listbox.SelectedItems.Clear()
            self.pending_select.IsSelected = True
        self.pending_select = None
        self.drag_start = None

    def on_list_move(self, sender, args):
        if self.drag_start is None or args.LeftButton != MouseButtonState.Pressed:
            return
        pos = args.GetPosition(None)
        if (abs(pos.X - self.drag_start.X) < SystemParameters.MinimumHorizontalDragDistance and
                abs(pos.Y - self.drag_start.Y) < SystemParameters.MinimumVerticalDragDistance):
            return
        names = self.selected_names()
        if (not names and self.drag_item is not None and self.drag_item.Tag
                and self.drag_item.Visibility == Visibility.Visible):
            names = [self.drag_item.Tag]
        self.drag_start = None
        self.pending_select = None
        if names:
            self.start_drag(self.listbox, names, None, False)

    def on_list_double(self, sender, args):
        if _find_parent(args.OriginalSource, ListBoxItem) is None:
            return
        names = self.selected_names()
        if not names:
            return
        if self.selected is None or self.selected >= len(self.buckets):
            self.create(names)
            return
        self.add_to(self.selected, names)

    def on_list_drag_over(self, sender, args):
        d = self.ed.drag
        ok = d is not None and d['source'] is not None and d['manual']
        args.Effects = DragDropEffects.Move if ok else DDE_NONE
        args.Handled = True

    def on_list_drop(self, sender, args):
        d = self.ed.drag
        if d is None or d['source'] is None or not d['manual']:
            return
        self.remove_from(d['source'], d['names'])
        args.Handled = True

    # ---------- перетаскивание ----------
    def start_drag(self, element, names, source, manual):
        self.ed.drag = {'names': list(names), 'source': source, 'manual': manual}
        try:
            DragDrop.DoDragDrop(element, DataObject(DRAG_FORMAT, u'\n'.join(names)),
                                DragDropEffects.Copy | DragDropEffects.Move)
        finally:
            self.ed.drag = None

    def effect(self, args, target):
        d = self.ed.drag
        if d is None:
            return DDE_NONE
        if d['source'] is None or d['source'] == target:
            return DragDropEffects.Copy if d['source'] is None else DDE_NONE
        if d['manual'] and not _ctrl(args):
            return DragDropEffects.Move
        return DragDropEffects.Copy

    def dropped(self, args, target):
        """Положить перетаскиваемые РБ в карточку target (None — новая карточка)."""
        d = self.ed.drag
        if d is None:
            return
        move = (d['source'] is not None and d['source'] != target and d['manual']
                and not _ctrl(args))
        names, source = d['names'], d['source']
        if target is None:
            target = self.create(names, render=False)
            if source is not None and source >= target:
                source += 1   # новая карточка вставлена выше источника
        else:
            self.add_to(target, names, render=False)
        if move:
            self.remove_from(source, names, render=False)
        self.selected = target
        self.refresh()

    # ---------- изменения ----------
    def add_to(self, index, names, render=True):
        chosen = self.buckets[index]['worksets']
        for n in names:
            if n not in chosen:
                chosen.append(n)
        self.selected = index
        if render:
            self.refresh()

    def remove_from(self, index, names, render=True):
        chosen = self.buckets[index]['worksets']
        for n in names:
            if n in chosen:
                chosen.remove(n)
        if render:
            self.refresh()

    def unique_name(self):
        taken = set(b['name'] for b in self.buckets)
        base = self.word.capitalize()
        n = len(self.buckets) + 1
        while u'{0} {1}'.format(base, n) in taken:
            n += 1
        return u'{0} {1}'.format(base, n)

    def create(self, names=None, render=True):
        bucket = vm_profile.new_section(self.unique_name(), names)
        pos = len(self.buckets)
        for i, b in enumerate(self.buckets):
            if b.get('rest'):
                pos = i
                break
        self.buckets.insert(pos, bucket)
        self.selected = pos
        self.focus_name = True
        if render:
            self.refresh()
        return pos

    def on_add(self, sender, args):
        self.create()

    def on_reset(self, sender, args):
        answer = MessageBox.Show(self.ed.win, u'Вернуть группы по умолчанию? Ваши группы '
                                 u'удалятся.', u'View Manager', MessageBoxButton.YesNo,
                                 MessageBoxImage.Question)
        if answer != MessageBoxResult.Yes:
            return
        self.buckets[:] = vm_profile.default_sections()
        self.selected = 0
        self.refresh()

    def refresh(self):
        self.render()
        self.update_left()

    # ---------- карточки ----------
    def render(self):
        panel = self.cards_panel
        panel.Children.Clear()
        self.cards = []
        members = self.members()
        focus = getattr(self, 'focus_name', False)
        self.focus_name = False
        for index, bucket in enumerate(self.buckets):
            card, name_box = self.card(index, bucket, members.get(index, []))
            panel.Children.Add(card)
            self.cards.append(card)
            if focus and index == self.selected:
                name_box.Loaded += self._focus_handler(name_box)
        if None in members and members[None]:
            other = {'name': OTHER_SECTION, 'worksets': [], 'patterns': [], 'hidden': False,
                     'rest': True}
            card, _ = self.card(None, other, members[None])
            panel.Children.Add(card)
        panel.Children.Add(self.new_zone())
        self.paint_selection()

    @staticmethod
    def _focus_handler(box):
        def handler(sender, args):
            box.Focus()
            box.SelectAll()
        return handler

    def paint_selection(self):
        for i, card in enumerate(self.cards):
            card.BorderBrush = CARD_SELECTED if i == self.selected else CARD_BORDER

    def card(self, index, bucket, part):
        card = Border()
        card.Style = self.ed.style('Card')
        card.Margin = Thickness(0, 0, 0, 8)
        card.Tag = index
        hidden = bucket.get('hidden')
        if hidden:
            card.Opacity = 0.6
        box = StackPanel()
        header = DockPanel()
        name_box = None
        if index is not None:
            tools = StackPanel()
            tools.Orientation = Orientation.Horizontal
            DockPanel.SetDock(tools, Dock.Right)
            icon = self.ed.style('Icon')
            tools.Children.Add(_icon_button(
                u'' if hidden else u'',
                u'Показать на панели' if hidden else u'Скрыть на панели',
                self._bucket_handler(self.toggle_hidden, index), icon))
            up = _icon_button(u'', u'Выше', self._bucket_handler(self.move, index, -1), icon)
            up.IsEnabled = index > 0
            down = _icon_button(u'', u'Ниже', self._bucket_handler(self.move, index, 1), icon)
            down.IsEnabled = index < len(self.buckets) - 1
            tools.Children.Add(up)
            tools.Children.Add(down)
            tools.Children.Add(_icon_button(u'', u'Удалить',
                                            self._bucket_handler(self.delete, index), icon))
            header.Children.Add(tools)
        count = TextBlock()
        count.Style = self.ed.style('Hint')
        count.VerticalAlignment = VerticalAlignment.Center
        count.Margin = Thickness(8, 0, 8, 0)
        present = sum(1 for _, how in part if how != 'missing')
        count.Text = u'{0} РБ'.format(present) + (u' · скрыта на панели' if hidden else u'')
        DockPanel.SetDock(count, Dock.Right)
        header.Children.Add(count)
        if index is None:
            title = _text(bucket['name'])
            title.FontWeight = FontWeights.SemiBold
            title.FontSize = 13
            header.Children.Add(title)
        else:
            name_box = TextBox()
            name_box.Text = bucket['name']
            name_box.FontWeight = FontWeights.SemiBold
            name_box.FontSize = 13
            name_box.BorderThickness = Thickness(0, 0, 0, 1)
            name_box.Background = Brushes.Transparent
            name_box.ToolTip = u'Название — можно править'
            name_box.TextChanged += self._name_handler(index)
            name_box.LostFocus += self._lost_focus_left
            header.Children.Add(name_box)
        box.Children.Add(header)
        box.Children.Add(self.auto_row(index, bucket))
        chips = WrapPanel()
        chips.Margin = Thickness(0, 8, 0, 0)
        for name, how in part:
            chips.Children.Add(self.chip(index, name, how))
        if not part:
            empty = _text(u'Перетащите сюда рабочие наборы из списка слева', gray=True)
            empty.FontSize = 11
            chips.Children.Add(empty)
        box.Children.Add(chips)
        card.Child = box
        if index is not None:
            card.AllowDrop = True
            card.PreviewMouseLeftButtonDown += self._bucket_handler(self.select, index)
            card.DragEnter += self._drag_over(index, card)
            card.DragOver += self._drag_over(index, card)
            card.DragLeave += self._drag_leave(card)
            card.Drop += self._drop(index, card)
        return card, name_box

    def auto_row(self, index, bucket):
        if bucket.get('rest'):
            note = TextBlock()
            note.Style = self.ed.style('Hint')
            note.Margin = Thickness(0, 4, 0, 0)
            note.Text = u'Сюда сами попадают РБ, которые не попали ни в одну другую группу.'
            return note
        row = DockPanel()
        row.Margin = Thickness(0, 4, 0, 0)
        label = TextBlock()
        label.Style = self.ed.style('Hint')
        label.Text = u'Маски имён РБ'
        label.VerticalAlignment = VerticalAlignment.Center
        label.Margin = Thickness(0, 0, 6, 0)
        DockPanel.SetDock(label, Dock.Left)
        row.Children.Add(label)
        box = TextBox()
        box.FontSize = 11
        box.Padding = Thickness(3, 1, 3, 1)
        box.Text = u'; '.join(bucket['patterns'])
        box.ToolTip = (u'Необязательно. Например 0_* — все РБ, имя которых начинается с «0_». '
                       u'Несколько — через «;». РБ, перетащенные вручную, сюда не попадают.')
        box.LostFocus += self._patterns_handler(index)
        row.Children.Add(box)
        return row

    def chip(self, index, name, how):
        bg, border, fg = CHIP_COLORS[how]
        chip = Border()
        chip.Background = bg
        chip.BorderBrush = border
        chip.BorderThickness = Thickness(1)
        chip.CornerRadius = CornerRadius(3)
        chip.Padding = Thickness(7, 2, 2 if how != 'auto' else 7, 2)
        chip.Margin = Thickness(0, 0, 4, 4)
        chip.Cursor = Cursors.SizeAll
        row = StackPanel()
        row.Orientation = Orientation.Horizontal
        label = _text(self.short(name) + (u'  — нет в модели' if how == 'missing' else u''))
        label.Foreground = fg
        label.FontSize = 11.5
        if how == 'auto':
            label.FontStyle = FontStyles.Italic
        row.Children.Add(label)
        if how == 'auto':
            chip.ToolTip = (u'{0}\nПопал автоматически. Перетащите в другую группу, '
                            u'чтобы перенести.'.format(name))
        else:
            chip.ToolTip = name
            remove = Button()
            remove.Style = self.ed.style('Icon')
            remove.Width = remove.Height = 18
            remove.FontSize = 8
            remove.Margin = Thickness(4, 0, 0, 0)
            remove.Content = u''
            remove.ToolTip = u'Убрать из карточки'
            remove.Click += self._chip_remove(index, name)
            row.Children.Add(remove)
        chip.Child = row
        if index is not None and how != 'missing':
            chip.PreviewMouseLeftButtonDown += self._chip_down
            chip.PreviewMouseMove += self._chip_move(index, name, how == 'manual')
        elif index is None:
            chip.PreviewMouseLeftButtonDown += self._chip_down
            chip.PreviewMouseMove += self._chip_move(None, name, False)
        return chip

    def new_zone(self):
        zone = Border()
        zone.Tag = 'zone'
        zone.BorderBrush = ZONE_BORDER
        zone.BorderThickness = Thickness(1)
        zone.CornerRadius = CornerRadius(6)
        zone.Background = ZONE_BG
        zone.Padding = Thickness(14)
        zone.Margin = Thickness(0, 0, 0, 8)
        zone.Cursor = Cursors.Hand
        zone.AllowDrop = True
        text = _text(u'+  Перетащите сюда — будет новая ' + self.word, gray=True)
        text.HorizontalAlignment = HorizontalAlignment.Center
        zone.Child = text
        zone.MouseLeftButtonUp += self._new_zone_click
        zone.DragEnter += self._drag_over(None, zone)
        zone.DragOver += self._drag_over(None, zone)
        zone.DragLeave += self._drag_leave(zone)
        zone.Drop += self._drop(None, zone)
        return zone

    # ---------- обработчики карточек ----------
    def _bucket_handler(self, func, *bound):
        def handler(sender, args):
            func(*bound)
        return handler

    def select(self, index):
        if self.selected != index:
            self.selected = index
            self.paint_selection()

    def toggle_hidden(self, index):
        b = self.buckets[index]
        b['hidden'] = not b.get('hidden')
        self.render()

    def move(self, index, delta):
        j = index + delta
        if not (0 <= j < len(self.buckets)):
            return
        self.buckets[index], self.buckets[j] = self.buckets[j], self.buckets[index]
        self.selected = j
        self.refresh()

    def delete(self, index):
        name = self.buckets[index]['name']
        answer = MessageBox.Show(self.ed.win, u'Удалить группу «{0}»? Рабочие наборы останутся в '
                                 u'модели.'.format(name), u'View Manager',
                                 MessageBoxButton.YesNo, MessageBoxImage.Question)
        if answer != MessageBoxResult.Yes:
            return
        del self.buckets[index]
        self.selected = min(index, len(self.buckets) - 1) if self.buckets else None
        self.refresh()

    def _name_handler(self, index):
        def handler(sender, args):
            if index < len(self.buckets):
                self.buckets[index]['name'] = sender.Text
        return handler

    def _lost_focus_left(self, sender, args):
        self.update_left()

    def _patterns_handler(self, index):
        def handler(sender, args):
            parts = [p.strip() for p in re.split(u'[;\n]', sender.Text or u'')]
            patterns = []
            for p in parts:
                if p and p not in patterns:
                    patterns.append(p)
            if patterns != self.buckets[index]['patterns']:
                self.buckets[index]['patterns'] = patterns
                self.refresh()
        return handler

    def _chip_remove(self, index, name):
        def handler(sender, args):
            self.remove_from(index, [name])
        return handler

    def _chip_down(self, sender, args):
        self.drag_start = args.GetPosition(None)

    def _chip_move(self, index, name, manual):
        def handler(sender, args):
            if self.drag_start is None or args.LeftButton != MouseButtonState.Pressed:
                return
            pos = args.GetPosition(None)
            if (abs(pos.X - self.drag_start.X) < SystemParameters.MinimumHorizontalDragDistance
                    and abs(pos.Y - self.drag_start.Y) < SystemParameters.MinimumVerticalDragDistance):
                return
            self.drag_start = None
            self.start_drag(sender, [name], index, manual)
        return handler

    def _drag_over(self, index, element):
        def handler(sender, args):
            effect = self.effect(args, index)
            args.Effects = effect
            if effect != DDE_NONE:
                element.Background = CARD_DROP_BG
                if index is not None:
                    element.BorderBrush = CARD_SELECTED
            args.Handled = True
        return handler

    def _drag_leave(self, element):
        def handler(sender, args):
            self.unpaint(element)
        return handler

    def unpaint(self, element):
        element.Background = ZONE_BG if element.Tag == 'zone' else Brushes.White
        if element.Tag == 'zone':
            element.BorderBrush = ZONE_BORDER
        self.paint_selection()

    def _drop(self, index, element):
        def handler(sender, args):
            args.Handled = True
            if self.effect(args, index) == DDE_NONE:
                self.unpaint(element)
                return
            self.dropped(args, index)
        return handler

    def _new_zone_click(self, sender, args):
        self.create()


class GroupEditor(object):
    """Окно настройки рабочих наборов: группы и наименование."""

    NAMES = ('tabs', 'groups_tab', 'ok_button', 'footer_hint',
             'rules_panel', 'preview_panel', 'add_rule_button')

    def __init__(self, model_names, groups, naming, owner_hwnd, tab=0):
        self.win = _load_xaml('vm_groups.xaml')
        for name in self.NAMES:
            setattr(self, name, self.win.FindName(name))
        _owner_window(self.win, owner_hwnd)
        self.model_names = list(model_names)
        self.groups = copy.deepcopy(groups)
        self.naming = copy.deepcopy(naming)
        self.drag = None
        self.result = None
        self.footer_hint.Text = (u'Группы хранятся по именам РБ в вашем профиле — '
                                 u'в других проектах с такими же РБ они тоже сработают.')
        self.groups_board = BucketBoard(self)
        self.groups_tab.Content = self.groups_board.root
        self.add_rule_button.Click += self.on_add_rule
        self.render_rules()
        self.ok_button.Click += self.on_ok
        self.tabs.SelectedIndex = tab

    def style(self, key):
        return self.win.FindResource(key)

    def show(self):
        self.win.ShowDialog()
        return self.result

    # ---------- наименование РБ ----------
    def render_rules(self):
        panel = self.rules_panel
        panel.Children.Clear()
        for index, rule in enumerate(self.naming['rules']):
            row = Grid()
            row.Margin = Thickness(0, 0, 0, 6)
            for width in (GridLength(1, GridUnitType.Star), GridLength(22),
                          GridLength(1, GridUnitType.Star), GridLength(30)):
                col = ColumnDefinition()
                col.Width = width
                row.ColumnDefinitions.Add(col)
            find = TextBox()
            find.Text = rule['find']
            find.TextChanged += self._rule_handler(index, 'find')
            arrow = _text(u'→', gray=True)
            arrow.HorizontalAlignment = HorizontalAlignment.Center
            repl = TextBox()
            repl.Text = rule['replace']
            repl.TextChanged += self._rule_handler(index, 'replace')
            remove = _icon_button(u'', u'Удалить правило', self._remove_handler(index),
                                  self.style('Icon'))
            remove.Margin = Thickness(4, 0, 0, 0)
            for col, ctl in enumerate((find, arrow, repl, remove)):
                Grid.SetColumn(ctl, col)
                row.Children.Add(ctl)
            panel.Children.Add(row)
        if not self.naming['rules']:
            panel.Children.Add(_text(u'Правил нет. Пример: найти «0_Связи » → заменить на пусто.',
                                     gray=True))
        self.render_preview()

    def _rule_handler(self, index, field):
        def handler(sender, args):
            self.naming['rules'][index][field] = sender.Text
            self.render_preview()
        return handler

    def _remove_handler(self, index):
        def handler(sender, args):
            del self.naming['rules'][index]
            self.render_rules()
        return handler

    def on_add_rule(self, sender, args):
        self.naming['rules'].append({'find': u'', 'replace': u''})
        self.render_rules()
        last = self.rules_panel.Children[len(self.naming['rules']) - 1]
        last.Children[0].Focus()

    def render_preview(self):
        panel = self.preview_panel
        panel.Children.Clear()
        naming = {'rules': [r for r in self.naming['rules'] if r['find']]}
        for name in self.model_names:
            short = vm_profile.short_workset_name(name, naming)
            row = TextBlock()
            row.Margin = Thickness(0, 2, 0, 2)
            row.TextTrimming = TextTrimming.CharacterEllipsis
            old = Run(name + u'  →  ')
            old.Foreground = TEXT_GRAY
            new = Run(short)
            new.FontWeight = FontWeights.SemiBold
            row.Inlines.Add(old)
            row.Inlines.Add(new)
            panel.Children.Add(row)
        if not self.model_names:
            panel.Children.Add(_text(u'Откройте модель с рабочими наборами, чтобы увидеть пример.',
                                     gray=True))

    def on_ok(self, sender, args):
        self.ok_button.Focus()  # зафиксировать маску при Enter до чтения карточек
        # порядок наборов — как в модели, отсутствующие в конце
        order = dict((n, i) for i, n in enumerate(self.model_names))
        for bucket in self.groups:
            bucket['name'] = (bucket['name'] or u'').strip() or u'Без названия'
            bucket['worksets'].sort(key=lambda n: (order.get(n, len(order)), n.lower()))
        self.naming['rules'] = [r for r in self.naming['rules'] if r['find']]
        self.result = (self.groups, self.naming)
        self.win.DialogResult = True
