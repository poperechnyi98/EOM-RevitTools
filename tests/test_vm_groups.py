# -*- coding: utf-8 -*-
"""Controller actions without WPF, Revit or a user's real profile."""
import ast
import json
import sys
import uuid
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch

LIB = Path(__file__).resolve().parents[1] / 'lib'
sys.path.insert(0, str(LIB))
from eomtools import vm_profile
sys.path.pop(0)


class LayoutNode:
    """WPF container boundary. The controller builds all children and wires the handlers."""
    def __init__(self):
        self.items = []
        self.Children = Obj(Add=self.items.append, Clear=self.items.clear)
        self.ColumnDefinitions = Obj(Add=lambda col: None)

    @staticmethod
    def SetColumn(button, index):
        button.column = index

    @staticmethod
    def SetDock(control, dock):
        pass


def controller(dialog=None):
    path = LIB / 'eomtools' / 'vm_ui.py'
    module = ast.parse(path.read_text(encoding='utf-8-sig'))
    node = next(n for n in module.body if getattr(n, 'name', '') == 'Controller')
    module.body = [node]
    node.body = [n for n in node.body if isinstance(n, ast.FunctionDef)]
    scope = dict(KINDS=(), Border=LayoutNode, StackPanel=LayoutNode,
                 DockPanel=LayoutNode, Grid=LayoutNode, ColumnDefinition=LayoutNode,
                 HorizontalAlignment=Obj(Center=0), Dock=Obj(Right=1),
                 CornerRadius=lambda n: n, Thickness=lambda *x: x,
                 COLORS={k: (k, None, None) for k in ('part', 'on', 'off', 'none')},
                 FontWeights=Obj(SemiBold=1), _text=lambda value: Obj(Text=value),
                 vm_profile=vm_profile, OTHER_SECTION=vm_profile.OTHER_SECTION, unicode=str,
                 OpenFileDialog=lambda: dialog, SaveFileDialog=lambda: dialog)
    exec(compile(module, str(path), 'exec'), scope)
    cls = scope['Controller']
    view = cls.__new__(cls)
    view.allow_template_box = Obj()
    view.requests = []
    view.request = lambda op, **args: view.requests.append((op, args))
    view.status = lambda text: None
    return view


class Groups(unittest.TestCase):
    def setUp(self):
        self.view = controller()
        self.view.snap = {'worksets': [
            dict(name='2_A', visible=True), dict(name='2_B', visible=False),
            dict(name='0_X', visible=True), dict(name='1_Z', visible=True)]}

    def test_existing_groups_define_order_even_in_old_profiles_with_sections(self):
        v = self.view
        v.profile = vm_profile.normalize(dict(
            groups=[dict(name='B', worksets=['2_B', 'missing']),
                    dict(name='AB', worksets=['2_A', '2_B'])],
            sections=vm_profile.default_sections(), collapsed=['B']))
        self.assertEqual([(g['name'] if g else 'Прочие', ns) for g, _, ns in v.ws_sections()],
                         [('B', ['2_B']), ('AB', ['2_A', '2_B']), ('Прочие', ['0_X', '1_Z'])])
        self.assertEqual(v.profile['collapsed'], ['B'])
        self.assertCountEqual(v.shown_names(), ['2_A', '2_B', '0_X', '1_Z'])

    def test_section_only_profile_keeps_masks_hidden_and_rest_after_round_trip(self):
        v = self.view
        old = dict(groups=[], sections=[dict(name='ЭОМ', patterns=['2_*']),
                                        dict(name='Х', worksets=['0_X'], hidden=True),
                                        dict(name='Остаток', rest=True)])
        v.profile = vm_profile.normalize(vm_profile.normalize(old))
        self.assertEqual([g['name'] for g in v.profile['groups']], ['ЭОМ', 'Х', 'Остаток'])
        self.assertEqual(v.shown_names(), ['2_A', '2_B', '1_Z'])

    def test_partial_group_allows_either_direction_without_toggling_first(self):
        v = self.view
        v.profile = vm_profile.normalize(dict(groups=[
            dict(name='ЭОМ', patterns=['2_*'], worksets=['missing']),
            dict(name='Скрытая', worksets=['1_Z'], hidden=True)]))
        v.groups_panel = LayoutNode()
        v.new_wrap = lambda *args: None
        v.tile = lambda text, state, tip, tag, action: Obj(caption=text, click=action)
        v.render_groups()
        self.assertEqual(len(v.groups_panel.items), 2)
        tile, other = v.groups_panel.items
        self.assertEqual(tile.Background, 'part')
        self.assertEqual(other.Background, 'on')
        header, actions = tile.Child.items
        self.assertEqual([x.Text for x in header.items], ['1/2', 'ЭОМ'])
        buttons = sorted(actions.items, key=lambda x: x.column)
        self.assertEqual([b.caption for b in buttons], ['On', 'Off'])
        for button in reversed(buttons):
            self.assertTrue(button.IsEnabled)
            button.click(button, Obj())
        self.assertEqual([(op, args['names'], args['show']) for op, args in v.requests],
                         [('worksets', ['2_A', '2_B'], False),
                          ('worksets', ['2_A', '2_B'], True)])


class TemplatesFolder(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parent / uuid.uuid4().hex
        local = base.with_suffix('.local.json')
        self.file = base.with_suffix('.portable.json')
        for path in (local, self.file):
            self.addCleanup(path.unlink, missing_ok=True)
        local_path = patch.object(vm_profile, 'path', return_value=str(local))
        local_path.start()
        self.addCleanup(local_path.stop)
        dialog = Obj()
        def choose():
            dialog.FileName = str(self.file)
            return True
        dialog.ShowDialog = choose
        self.v = controller(dialog)
        self.v.profile = vm_profile.default()
        self.v.profile['templates_folder'] = r'C:\Шаблоны'
        vm_profile.save(self.v.profile)

    def test_missing_empty_or_whitespace_folder_keeps_previous_path(self):
        for profile in ({}, {'templates_folder': ''}, {'templates_folder': '   '}):
            with self.subTest(profile=profile):
                self.file.write_text(json.dumps(profile))
                self.v.on_load_profile(None, None)
                self.assertEqual(self.v.profile['templates_folder'], r'C:\Шаблоны')
                self.assertEqual(vm_profile.load()['templates_folder'], r'C:\Шаблоны')

    def test_explicit_folder_survives_import_restart_and_export(self):
        source = r'\\server\share\Новая'
        self.file.write_text(json.dumps({'templates_folder': source}))
        self.v.on_load_profile(None, None)
        self.assertEqual(vm_profile.load()['templates_folder'], source)
        self.file.write_text('{}')
        self.v.on_save_profile(None, None)
        self.assertEqual(vm_profile.read_file(self.file)['templates_folder'], source)

    def test_unrelated_save_from_stale_instance_keeps_new_folder(self):
        updated = dict(self.v.profile, templates_folder=r'D:\Выбранная')
        vm_profile.save(updated)
        self.v.profile['collapsed'] = ['Прочие']
        self.v.save_profile()
        self.assertEqual(vm_profile.load()['templates_folder'], r'D:\Выбранная')
        self.assertEqual(vm_profile.load()['collapsed'], ['Прочие'])


if __name__ == '__main__':
    unittest.main()
