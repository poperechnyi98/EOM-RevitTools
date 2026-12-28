# -*- coding: utf-8 -*-
from __future__ import unicode_literals

import os
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'lib'))
from eomtools import vm_matrix as matrix


class LayoutTests(unittest.TestCase):
    def test_model_splitter_and_plain_headers(self):
        root=Path(matrix.__file__).parent
        xaml=(root/'vm_colors.xaml').read_text(encoding='utf-8')
        editor=(root/'vm_color_editor.py').read_text(encoding='utf-8')
        header=editor.split('    def header(self, model):')[1].split('    def cell(')[0]
        self.assertIn('GridSplitter',xaml)
        self.assertIn('ResizeBehavior="PreviousAndNext"',xaml)
        self.assertNotIn('self.selector(',header)
        self.assertNotIn('РБ модели (',editor)
        self.assertIn('label.TextWrapping = TextWrapping.Wrap',editor)

    def test_compact_picker(self):
        root = Path(matrix.__file__).parent
        ui = (root / 'vm_ui.py').read_text(encoding='utf-8')
        editor = (root / 'vm_color_editor.py').read_text(encoding='utf-8')
        self.assertNotIn(':02X', editor, 'RGB codes should not appear in cells')
        self.assertNotIn('add_transparency',editor.split('    def render_matrix')[1].split('    def header')[0])
        self.assertTrue('add_transparency' not in editor and 'matrix.opacity(' not in editor)
        self.assertIn('self.matrix_body.SizeChanged', editor)
        self.assertIn('self.matrix_body.ViewportWidth', editor)
        self.assertIn('slider.PreviewMouseUp += self.on_color_slider',ui)
        self.assertIn('ColorSelectionDialog', ui)
        self.assertIn('ItemSelectionDialogResult.Confirmed', ui)
        self.assertNotIn('System.Windows.Forms import ColorDialog', ui)

    def test_pinned_right_flags_and_dialog_commands(self):
        root = Path(matrix.__file__).parent
        xaml = (root / 'vm_colors.xaml').read_text(encoding='utf-8')
        style = (root / 'vm_style.xaml').read_text(encoding='utf-8')
        tree = ET.fromstring(xaml.replace('__VM_STYLE__', style))
        name = '{http://schemas.microsoft.com/winfx/2006/xaml}Name'
        controls = {el.get(name): el for el in tree.iter() if name in el.attrib}
        self.assertIn('matrix_body', controls)
        self.assertLess(int(controls['matrix_body'].get('Grid.Column')),
                        int(controls['flags_view'].get('Grid.Column')))
        self.assertEqual('True', controls['ok_button'].get('IsDefault'))
        self.assertEqual('True', controls['cancel_button'].get('IsCancel'))


def link(title, *names):
    return {'title': title, 'worksets': list(names)}


class MatrixTests(unittest.TestCase):
    def setUp(self):
        self.info = {'title': 'ЭОМ К00', 'own': ['2_А', '2_Б', '0_А', '2_Д (1)'],
                     'links': [link('CC Latin', '2_Д (1)'),
                               link('СС К01', '2_А', '2_Б', '2_В', '0_А', '2_Д (2)'),
                               link('СС К02', '2_В', '2_А', '2_Г'),
                               link('сс к02.RVT', '2_Г'), link('ОВ К01', '2_Г')]}
        self.colors = {'split': True, 'auto': True, 'rows': {}, 'legacy': [],
                       'items': [{'name': '2_А', 'scope': 'own', 'enabled': True,
                                  'color': [4, 5, 6], 'transparency': 45}]}
        self.m = matrix.Matrix(self.info, self.colors, [[10, 20, 30]])

    def rgb(self, title, name='2_А'):
        return matrix.resolve(self.m.colors, name, title)

    def test_new_repeated_rows_default_to_off_except_knk_and_okk(self):
        exceptions = ['2_КНК', '2_ОКК', '2_ОКК (с доступом)', '2_ОКК (без доступа)']
        others = ['2_ЭМ', '2_ЭГ', '2_Зона прокладки светильников', '0_А', '2_КНК запас']
        names = exceptions + others
        info = dict(title='К00 ЭОМ', own=names, links=[link('К01 ЭОМ', *names)])
        draft = matrix.Matrix(info, dict(items=[], rows={}, split=True), [[1, 2, 3]])
        for name in exceptions:
            self.assertEqual('common', draft.row_mode(name))
        for name in others:
            self.assertEqual('off', draft.row_mode(name))
        draft.set_mode('2_ЭГ', 'common')
        draft.set_cell('2_ЭМ', 'к01 эом', [8, 7, 6])
        saved = draft.snapshot()
        reopened = matrix.Matrix(info, saved, [[1, 2, 3]])
        self.assertEqual('common', reopened.row_mode('2_ЭГ'))
        self.assertEqual('custom', reopened.row_mode('2_ЭМ'))
        self.assertEqual('off', reopened.value('2_ЭМ', 'к00 эом'))
        self.assertEqual([8, 7, 6], reopened.value('2_ЭМ', 'к01 эом'))
        self.assertEqual('off', reopened.row_mode('0_А'))
        self.assertEqual('common', self.m.row_mode('2_А'))
        self.assertEqual('common', self.m.row_mode('2_Г'))

    def test_exact_name_distinct_target_files_including_link_only(self):
        self.assertEqual('дом_эом_1.2', matrix.key('C:\\Models\\Дом_ЭОМ_1.2.RVT'))
        self.assertEqual(['эом к00', 'сс к01', 'сс к02'], self.m.columns)
        self.assertEqual(['2_А', '2_Б', '2_В'], self.m.names())
        self.assertEqual(['0_А', '2_А', '2_Б', '2_В'], self.m.names(True))
        self.assertEqual(['2_А'], self.m.names(False, 'а 2_'))
        self.assertEqual(['сс к01', 'сс к02'], self.m.members['2_В'])

    def test_cell_overrides_disabled_common_and_split_is_reversible(self):
        self.m.set_cell('2_А', 'сс к01', [1, 2, 3])
        self.assertEqual([4, 5, 6], self.rgb('СС К02'))
        self.assertEqual([4, 5, 6], self.rgb('ОВ К01'))
        self.m.enable('2_А', False)
        self.assertIsNone(self.rgb('СС К02'))
        self.assertIsNone(self.rgb('ОВ К01'))
        self.assertEqual([1, 2, 3], self.rgb('СС К01'))
        self.m.colors['split'] = False
        self.assertIsNone(self.rgb('СС К01'))
        self.m.colors['split'] = True
        self.assertEqual([1, 2, 3], self.rgb('СС К01'))
        self.assertEqual(45, self.m.items['2_А']['transparency'])

    def test_checkboxes_restore_individual_choices(self):
        self.m.set_cell('2_А', 'сс к01', [1, 2, 3])
        self.m.set_cell('2_А', 'сс к02', 'off')
        self.m.set_mode('2_А', 'off')
        self.assertIsNone(self.rgb('СС К01'))
        self.assertIsNone(self.rgb('ОВ К01'))
        self.m.enable('2_А', False)
        self.m.set_mode('2_А', 'common')
        self.assertEqual([4, 5, 6], self.rgb('СС К02'))
        self.m.set_mode('2_А', 'custom')
        self.assertEqual([1, 2, 3], self.rgb('СС К01'))
        self.assertIsNone(self.rgb('СС К02'))
        self.assertEqual([4, 5, 6], self.rgb('ЭОМ К00'))

    def test_first_uncheck_off_starts_with_auto_for_every_member(self):
        self.m.set_mode('2_А', 'off')
        self.m.set_mode('2_А', 'custom')
        self.assertIsNone(self.rgb('ЭОМ К00'))
        self.assertIsNone(self.rgb('СС К02'))
        self.m.set_cell('2_А', 'сс к01', 'common')
        self.assertEqual([4, 5, 6], self.rgb('СС К01'))

    def test_column_preserves_visible_neighbors_and_ignores_search(self):
        self.m.set_cell('2_А', 'эом к00', [8, 8, 8])
        self.m.set_mode('2_А', 'off')
        self.m.set_mode('2_Б', 'common')
        self.assertEqual(['2_Б'], self.m.names(False, 'Б'))
        self.assertEqual(3, self.m.set_column('сс к01', [9, 8, 7], False))
        self.assertIsNone(self.rgb('ЭОМ К00'))
        self.assertEqual([10, 20, 30], self.rgb('ЭОМ К00', '2_Б'))
        for name in ['2_А', '2_Б', '2_В']:
            self.assertEqual([9, 8, 7], self.rgb('СС К01', name))
        self.assertNotIn('0_А', self.m.colors['rows'])
        self.assertNotIn('эом к00', self.m.colors['rows']['2_В']['cells'])
        self.assertEqual(4, self.m.set_column('сс к01', 'off', True))
        self.assertIsNone(self.rgb('СС К01', '2_Б'))
        self.m.set_column('сс к01', 'common', True)
        self.assertEqual([4, 5, 6], self.rgb('СС К01'))

    def test_edit_common_row_replaces_old_exceptions_in_other_visible_cells(self):
        self.m.set_cell('2_А', 'сс к01', 'off')
        self.m.set_mode('2_А', 'common')
        self.m.set_cell('2_А', 'сс к02', 'off')
        self.assertEqual([4, 5, 6], self.rgb('СС К01'))
        with self.assertRaises(ValueError):
            self.m.set_cell('2_В', 'эом к00', 'off')

    def test_draft_does_not_touch_profile_and_unloaded_link_returns(self):
        self.m.set_cell('2_А', 'сс к01', [1, 2, 3])
        self.m.items['2_А']['color'] = [9, 9, 9]
        self.assertEqual({}, self.colors['rows'])
        self.assertEqual([4, 5, 6], self.colors['items'][0]['color'])
        self.assertEqual(1, len(self.m.snapshot()['items']))
        self.info['links'] = []
        single = matrix.Matrix(self.info, self.m.snapshot(), [[1, 2, 3]])
        self.assertEqual(['2_А'], single.names())
        self.assertEqual(['эом к00'], single.members['2_А'])
        single.set_cell('2_А', 'эом к00', 'off')
        saved = single.snapshot()
        self.assertEqual([1, 2, 3], matrix.resolve(saved, '2_А', 'СС К01'))
        self.assertEqual([9, 9, 9], matrix.resolve(saved, '2_А', 'СС К03'))
