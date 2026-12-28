# -*- coding: utf-8 -*-
"""Модальный редактор общей и индивидуальной окраски рабочих наборов."""
import re

from System.Windows import (GridLength, GridUnitType, HorizontalAlignment, MessageBox,
                            MessageBoxButton, MessageBoxImage, MessageBoxResult,
                            SystemParameters, TextAlignment, TextWrapping, TextTrimming, Thickness, VerticalAlignment)
from System.Windows.Controls import (Border, Button, CheckBox, ColumnDefinition, ContextMenu,
                                     Grid, MenuItem, Orientation, Slider, StackPanel)
from System.Windows.Controls.Primitives import PlacementMode
from System.Windows.Media import Color, SolidColorBrush

from eomtools import vm_matrix
from eomtools.vm_ui import PALETTE, _load_xaml, _matches, _owner_window, _text, pick_color


def _strip():
    panel = StackPanel()
    panel.Orientation = Orientation.Horizontal
    return panel


def _chip(rgb, width=22):
    chip = Border()
    chip.Width, chip.Height = width, 14
    chip.Background = SolidColorBrush(Color.FromRgb(*rgb))
    return chip


def _short_title(title):
    base = re.sub(u'[.]rvt$', u'', title, flags=re.I)
    discipline = (re.search(u'(?:^|[-_ .])(ЭОМ|СС)(?:$|[-_ .])', base, re.I) or
                  re.search(u'(ЭОМ|СС)', base, re.I))
    building = re.search(u'(?:^|[-_ ])([КK][0-9]+[А-Яа-яA-Za-z]?(?:[.][0-9]+)*)', base, re.I)
    if discipline and building:
        return discipline.group(1).upper() + u' ' + building.group(1).upper()
    return base


def _transparency(percent):
    slider = Slider()
    slider.Maximum = 100
    slider.TickFrequency = 5
    slider.SmallChange = 5
    slider.IsSnapToTickEnabled = True
    slider.Value = percent
    slider.VerticalAlignment = VerticalAlignment.Center
    value = _text(u'{0} %'.format(percent))
    value.Margin = Thickness(6, 0, 0, 0)
    return slider, value


class ColorEditor(object):
    NAMES = ('tabs sources_list source_title search_box all_on_button all_off_button '
             'rows_panel ok_button show_all_box split_box preview_box auto_box matrix_hint matrix_grid '
             'header_view headers labels_view labels matrix_body cells flags_view flags').split()
    ROW = 32
    MIN_COLUMN = 128

    def __init__(self, info, colors, owner_hwnd, preview_on=True):
        self.win = _load_xaml('vm_colors.xaml')
        for name in self.NAMES:
            setattr(self, name, self.win.FindName(name))
        _owner_window(self.win, owner_hwnd)
        self.result = None
        self.matrix = vm_matrix.Matrix(info, colors, PALETTE)
        self.own = vm_matrix.key(info['title'])
        self.sources = [(u'Эта модель · ' + info['title'], info['own'])]
        self.sources.extend((s['title'], s['worksets']) for s in info['links'])
        for title, names in self.sources:
            label = _text(title)
            label.TextWrapping = TextWrapping.Wrap
            label.TextTrimming = getattr(TextTrimming, 'None')
            label.ToolTip = title
            self.sources_list.Items.Add(label)
        self.sources_list.SelectedIndex = 0
        self.split_box.IsChecked = colors.get('split', False)
        self.preview_box.IsChecked = preview_on
        self.auto_box.IsChecked = colors.get('auto', True)
        self.tabs.SelectionChanged += self.on_tab
        self.sources_list.SelectionChanged += self.render
        self.show_all_box.Click += self.render
        self.search_box.TextChanged += self.render
        self.all_on_button.Click += self.bulk
        self.all_off_button.Click += self.bulk
        self.split_box.Click += self.render
        self.ok_button.Click += self.on_ok
        self.header_view.Margin = Thickness(0, 0, SystemParameters.VerticalScrollBarWidth, 0)
        for pane in (self.labels_view, self.flags_view):
            pane.Margin = Thickness(0, 0, 0, SystemParameters.HorizontalScrollBarHeight)
            pane.PreviewMouseWheel += self.on_wheel
        self.last_size = None
        self.matrix_body.SizeChanged += self.resize_matrix
        self.matrix_body.ScrollChanged += self.on_scroll
        self.render()

    def show(self):
        self.win.ShowDialog()
        return self.result

    def on_ok(self, sender, args):
        legacy = self.matrix.colors.get('legacy')
        if legacy:
            names = sorted(set(item['name'] for item in legacy))
            message = (u'В прежней схеме цвета основной модели и связей различаются. '
                       u'За основу взяты настройки основной модели.\n\n{0}\n\n'
                       u'Сохранить текущие настройки и убрать прежние варианты?').format(
                           u', '.join(names))
            answer = MessageBox.Show(self.win, message, u'View Manager', MessageBoxButton.YesNo,
                                     MessageBoxImage.Warning, MessageBoxResult.No)
            if answer != MessageBoxResult.Yes:
                return
        self.result = self.matrix.snapshot()
        self.result.update(split=bool(self.split_box.IsChecked), auto=bool(self.auto_box.IsChecked),
                           legacy=[])
        self.win.DialogResult = True

    def on_tab(self, sender, args):
        if args.OriginalSource == self.tabs:
            self.render()

    def show_all(self):
        return bool(self.show_all_box.IsChecked)

    def found(self):
        names = self.sources[self.sources_list.SelectedIndex][1]
        return [n for n in names if (self.show_all() or n.startswith(u'2_'))
                and _matches(n, self.search_box.Text)]

    def update_counts(self):
        for i, (title, names) in enumerate(self.sources):
            visible = [n for n in names if self.show_all() or n.startswith(u'2_')]
            count = sum(1 for n in visible if self.matrix.items[n]['enabled'])
            self.sources_list.Items[i].Text = u'({0}/{1})   {2}'.format(count, len(visible), title)

    def render(self, sender=None, args=None):
        if self.tabs.SelectedIndex == 1:
            self.render_matrix()
            return
        self.update_counts()
        self.rows_panel.Children.Clear()
        index = self.sources_list.SelectedIndex
        if index < 0:
            return
        self.source_title.Text = self.sources[index][0]
        self.source_title.ToolTip = self.source_title.Text
        names = self.found()
        self.all_off_button.IsEnabled = self.all_on_button.IsEnabled = bool(names)
        if not names:
            self.rows_panel.Children.Add(_text(u'Нет подходящих рабочих наборов.', gray=True))
        for name in names:
            self.rows_panel.Children.Add(self.row(name))

    def bulk(self, sender, args):
        for name in self.found():
            self.matrix.enable(name, sender == self.all_on_button)
        self.render()

    def row(self, name):
        item = self.matrix.items[name]
        grid = Grid()
        grid.Margin = Thickness(0, 2, 0, 2)
        for width in (GridLength(1, GridUnitType.Star), GridLength(44), GridLength(130),
                      GridLength(40)):
            col = ColumnDefinition()
            col.Width = width
            grid.ColumnDefinitions.Add(col)
        cb = CheckBox()
        cb.VerticalAlignment = VerticalAlignment.Center
        cb.Content = _text(name)
        cb.ToolTip = name
        cb.IsChecked = item['enabled']
        cb.Tag = name
        cb.Click += self.toggle
        slider, value = _transparency(item['transparency'])
        slider.Tag = (name, value)
        slider.ValueChanged += self.slide
        for col, ctl in enumerate((cb, self.swatch(name), slider, value)):
            Grid.SetColumn(ctl, col)
            grid.Children.Add(ctl)
        return grid

    def toggle(self, sender, args):
        self.matrix.enable(sender.Tag, bool(sender.IsChecked))
        self.update_counts()

    def slide(self, sender, args):
        name, label = sender.Tag
        value = int(round(sender.Value))
        self.matrix.items[name]['transparency'] = value
        self.matrix.keep.add(name)
        label.Text = u'{0} %'.format(value)

    def swatch(self, name):
        button = Button()
        button.Width, button.Height = 34, 22
        button.Padding = Thickness(2)
        button.Content = _chip(self.matrix.items[name]['color'])
        button.ToolTip = u'Выбрать общий цвет и включить окраску РБ'
        button.Tag = name
        button.Click += self.pick_common
        return button

    def pick_common(self, sender, args):
        name = sender.Tag
        item = self.matrix.items[name]
        rgb = pick_color(item['color'])
        if rgb is not None:
            item['color'] = rgb
            self.matrix.enable(name, True)
            self.render()

    def resize_matrix(self, sender=None, args=None):
        count = self.headers.Children.Count
        if not count:
            return
        width = self.matrix_body.ViewportWidth
        height = self.matrix_body.ViewportHeight
        # A single width keeps the fixed header and the scrolling body aligned.
        cell = max(self.MIN_COLUMN, width / float(count))
        n = self.cells.Children.Count
        row_height = min(42, max(self.ROW, int(height / max(1, n))))
        sizes = (cell, row_height, count, n, width, height)
        if sizes == self.last_size:
            return
        self.last_size = sizes
        for model in self.headers.Children:
            model.Width = cell
        for i in range(n):
            line = self.cells.Children[i]
            line.Height = row_height
            self.labels.Children[i].Height = row_height
            self.flags.Children[i].Height = row_height
            for control in line.Children:
                control.Width = cell
                if isinstance(control, Grid):
                    for button in control.Children:
                        button.Height = row_height - 7
                    swatch = control.Children[0].Content
                    if isinstance(swatch, Border):
                        swatch.Width = max(30, cell - 50)
                        swatch.Height = row_height - 17
        if height > 0:
            bottom = max(0, self.matrix_body.ActualHeight - height)
            for pane in (self.labels_view, self.flags_view):
                pane.Margin = Thickness(0, 0, 0, bottom)
        if width > 0:
            right = max(0, self.matrix_body.ActualWidth - width)
            self.header_view.Margin = Thickness(0, 0, right, 0)

    def on_scroll(self, sender, args):
        self.resize_matrix()
        self.header_view.ScrollToHorizontalOffset(sender.HorizontalOffset)
        self.labels_view.ScrollToVerticalOffset(sender.VerticalOffset)
        self.flags_view.ScrollToVerticalOffset(sender.VerticalOffset)

    def on_wheel(self, sender, args):
        self.matrix_body.ScrollToVerticalOffset(self.matrix_body.VerticalOffset -
                                                args.Delta * self.ROW / 40.0)
        args.Handled = True

    def render_matrix(self):
        active = bool(self.split_box.IsChecked)
        self.matrix.colors['split'] = active
        self.preview_box.IsEnabled = self.auto_box.IsEnabled = self.matrix_grid.IsEnabled = active
        for panel in (self.headers, self.labels, self.cells, self.flags):
            panel.Children.Clear()
        self.last_size = None
        names = self.matrix.names(self.show_all(), self.search_box.Text)
        for model in self.matrix.columns:
            self.headers.Children.Add(self.header(model))
        if not names:
            self.resize_matrix()
            self.matrix_hint.Text = u'Не найдено повторяющихся РБ в доступных моделях ЭОМ и СС.'
            return
        if active:
            self.matrix_hint.Text = (u'«Общий» берёт цвет с первой вкладки. «Авто» оставляет исходную '
                                     u'графику. Галочки справа действуют на всю строку.')
        else:
            self.matrix_hint.Text = (u'Действуют настройки первой вкладки. Для изменения сохранённых '
                                     u'цветов по моделям включите разделение.')
        for name in names:
            label = StackPanel()
            label.Height = self.ROW
            label.VerticalAlignment = VerticalAlignment.Center
            label.ToolTip = name
            single = len(self.matrix.members[name]) == 1
            text = _text(name)
            text.Margin = Thickness(0, 0 if single else 8, 6, 0)
            label.Children.Add(text)
            if single:
                note = _text(u'Одна модель доступна', gray=True)
                note.FontSize = 10.5
                label.Children.Add(note)
            self.labels.Children.Add(label)
            cells = _strip()
            cells.Height = self.ROW
            for model in self.matrix.columns:
                cells.Children.Add(self.cell(name, model))
            self.cells.Children.Add(cells)
            self.flags.Children.Add(self.row_flags(name))
        self.resize_matrix()

    def row_flags(self, name):
        panel = Grid()
        panel.Height = self.ROW
        for mode, title in (('common', u'Общий цвет всей строки'), ('off', u'Не красить всю строку')):
            col = ColumnDefinition()
            col.Width = GridLength(100 if mode == 'common' else 94)
            panel.ColumnDefinitions.Add(col)
            cb = CheckBox()
            cb.VerticalAlignment = VerticalAlignment.Center
            cb.HorizontalAlignment = HorizontalAlignment.Center
            cb.ToolTip = name + u' · ' + title
            cb.IsChecked = self.matrix.row_mode(name) == mode
            cb.Tag = (name, mode)
            cb.Click += self.change_mode
            group = _strip()
            group.HorizontalAlignment = HorizontalAlignment.Center
            group.Children.Add(cb)
            if mode == 'common':
                cb.Margin = Thickness(0, 0, 9, 0)
                group.Children.Add(self.swatch(name))
            Grid.SetColumn(group, panel.ColumnDefinitions.Count - 1)
            panel.Children.Add(group)
        return panel

    def change_mode(self, sender, args):
        name, mode = sender.Tag
        self.matrix.set_mode(name, mode if sender.IsChecked else 'custom')
        self.render_matrix()

    def header(self, model):
        panel = StackPanel()
        panel.Width = self.MIN_COLUMN
        title = self.matrix.titles[model]
        caption = _short_title(title)
        text = _text(caption + (u' · наша' if model == self.own else u''))
        text.FontSize = 12
        text.TextAlignment = TextAlignment.Center
        text.ToolTip = title
        panel.Children.Add(text)
        text.Margin = Thickness(4, 3, 4, 7)
        panel.ToolTip = title
        return panel

    def cell(self, name, model):
        if model not in self.matrix.members[name]:
            placeholder = _text(u'—', gray=True)
            placeholder.Width = self.MIN_COLUMN
            placeholder.TextAlignment = TextAlignment.Center
            return placeholder
        item = self.matrix.items[name]
        value = self.matrix.value(name, model)
        group = Grid()
        group.Width = self.MIN_COLUMN
        group.ColumnDefinitions.Add(ColumnDefinition())
        arrow_col = ColumnDefinition()
        arrow_col.Width = GridLength(29)
        group.ColumnDefinitions.Add(arrow_col)
        chip = self.selector(name, model, direct=True)
        chip.Margin = Thickness(3, 0, 1, 0)
        title = u'{0} · {1}'.format(name, self.matrix.titles[model])
        if value == 'common':
            caption = u'Общий цвет' if item['enabled'] else u'Общий цвет выключен'
            if item['enabled']:
                content = _strip()
                content.Children.Add(_chip(item['color'], 17))
                content.Children.Add(_text(u' Общий'))
                chip.Content = content
            else:
                chip.Content = u'Выкл.'
        elif value == 'off':
            caption = chip.Content = u'Авто'
        else:
            caption = u'Индивидуальный цвет'
            chip.Content = _chip(value, self.MIN_COLUMN - 50)
        chip.ToolTip = title + u' · ' + caption + u'\nВыбрать цвет'
        group.Children.Add(chip)
        arrow = self.selector(name, model)
        arrow.Margin = Thickness(0, 0, 3, 0)
        arrow.Content = u'▾'
        arrow.ToolTip = title + u' · Общий цвет или Авто'
        Grid.SetColumn(arrow, 1)
        group.Children.Add(arrow)
        return group

    def selector(self, name, model, direct=False):
        button = Button()
        button.Height = 25
        button.FontSize = 12
        button.Padding = Thickness(1)
        if direct:
            button.Tag = (name, model, 'rgb')
            button.Click += self.choose
        else:
            button.Tag = (name, model)
            button.Click += self.open_menu
        return button

    def open_menu(self, sender, args):
        menu = ContextMenu()
        menu.PlacementTarget = sender
        menu.Placement = PlacementMode.Bottom
        name, model = sender.Tag
        choices = [('common', u'Общий'), ('off', u'Авто')]
        for value, title in choices:
            option = MenuItem()
            option.Header = title
            option.Tag = (name, model, value)
            option.IsChecked = self.matrix.value(name, model) == value
            option.Click += self.choose
            menu.Items.Add(option)
        menu.IsOpen = True

    def choose(self, sender, args):
        name, model, value = sender.Tag
        if value == 'rgb':
            current = self.matrix.value(name, model)
            initial = current if isinstance(current, list) else self.matrix.items[name]['color']
            value = pick_color(initial)
            if value is None:
                return
        self.matrix.set_cell(name, model, value)
        self.render_matrix()
