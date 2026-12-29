# -*- coding: utf-8 -*-
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from eomtools import vm_filter_changes as fc


class PickerTests(unittest.TestCase):
    def setUp(self):
        self.info = dict(title='ЭОМ', own=['2_Б', '2_А', '2_В', '0_АР'],
                         links=[dict(title='СС', worksets=['2_Б', '2_Г', '2_Д']),
                                dict(title='ОВ', worksets=['2_Е'])])

    def test_group_by_file_exclude_existing_and_keep_duplicates(self):
        self.assertEqual(fc.picker_groups(self.info, {'2_А', '2_Е'}), [
            ('ЭОМ', ['0_АР', '2_Б', '2_В']), ('СС', ['2_Б', '2_Г', '2_Д'])])

    def test_same_filter_in_two_groups_is_counted_once(self):
        chosen = set()
        keys = [(0,'2_Б'), (0,'2_В'), (1,'2_Б')]
        anchor = fc.pick_range(chosen, keys, None, keys[0], True, False)
        fc.pick_range(chosen, keys, anchor, keys[2], False, True)
        self.assertEqual(chosen, {'2_Б','2_В'})

    def test_reverse_range_and_uncheck(self):
        keys = [(0,'A'), (0,'B'), (1,'C'), (1,'D')]
        chosen = set()
        start = fc.pick_range(chosen, keys, None, keys[3], True, False)
        fc.pick_range(chosen, keys, start, keys[1], True, True)
        self.assertEqual(chosen, {'B','C','D'})
        start = fc.pick_range(chosen, keys, None, keys[1], False, False)
        fc.pick_range(chosen, keys, start, keys[2], False, True)
        self.assertEqual(chosen, {'D'})

    def test_hidden_anchor_never_extends_selection(self):
        chosen = {'A'}
        keys = [(1,'C'), (1,'D')]
        fc.pick_range(chosen, keys, ((0,'A'), True), keys[1], True, True)
        self.assertEqual(chosen, {'A','D'})

    def test_exact_membership_not_substrings(self):
        info = dict(title='ЭОМ', own=['2_ОКК (с доступом)', '2_КНК'],
                    links=[dict(title='СС', worksets=['2_ОКК','2_КНК'])])
        self.assertEqual(fc.sources(info, {'name':'2_ОКК'}), ('СС',))
        self.assertEqual(fc.sources(info, {'name':'2_КНК'}), ('ЭОМ','СС'))
        self.assertEqual(fc.sources(info, {'name':'2_ОКК (с доступом)'}), ('ЭОМ',))
        self.assertEqual(fc.sources(info, {'name':'2_КНК', 'legacy_scope':'link'}), ('СС',))

    def test_unmute_last_row(self):
        from eomtools import vm_scheme, vm_matrix
        info = dict(title='ЭОМ', own=['КНК'],links=[])
        colors = vm_scheme.normalize(dict(split=True,rows={'КНК':dict(
            mode='custom', cells={'эом':[1,2,3]}, muted=['эом'])}))
        self.assertFalse(vm_scheme.route(info, colors)['paint'])
        groups = vm_scheme.panel_groups(info, colors)
        self.assertTrue(fc.can_edit_overlay(False, False, groups))
        self.assertFalse(fc.can_edit_overlay(False, True, groups))
        m = vm_matrix.Matrix(info, colors, [[1,2,3]])
        m.toggle('КНК', 'эом')
        self.assertEqual(vm_scheme.route(info, m.snapshot())['paint'],{('эом','КНК'):([1,2,3],0)})

    def test_mixed_alpha_tab_key_does_not_edit(self):
        from types import SimpleNamespace
        import ast
        path = Path(__file__).resolve().parents[1]/'lib/eomtools/vm_ui.py'
        tree = ast.parse(path.read_text('utf8'))
        method = next(n for n in ast.walk(tree) if getattr(n,'name','')=='on_color_slider')
        tree.body = [method]
        env = {}
        exec(compile(tree,str(path),'exec'),env)
        changes = []
        ctrl = SimpleNamespace(request=lambda *args,**kw:changes.append(kw['value']))
        group = dict(transparency=None, model='СС')
        slider = SimpleNamespace(Value=0,Tag=group)
        env['on_color_slider'](ctrl, slider, None)
        self.assertEqual(changes, [])
        slider.Value = 30
        env['on_color_slider'](ctrl, slider, None)
        self.assertEqual(changes,[30])

    def test_filter_must_be_readable_after_attachment(self):
        from types import SimpleNamespace
        import ast
        path = Path(__file__).resolve().parents[1]/'lib/eomtools/vm_colors.py'
        tree = ast.parse(path.read_text('utf8'))
        tree.body=[n for n in tree.body if getattr(n,'name','')=='_matches_workset']
        class Filter:
            Inverted=False
            def GetRules(self):
                return [SimpleNamespace(GetRuleParameter=lambda:1,RuleString='Kitchen',
                    GetEvaluator=lambda:SimpleNamespace(GetType=lambda:SimpleNamespace(Name='FilterStringEquals')))]
        env = dict(ElementParameterFilter=Filter,BuiltInParameter=SimpleNamespace(ELEM_PARTITION_PARAM=1),
                   _id_value=int,_definition_names=lambda n:('VM_Kitchen','VM_Kitchen_link','VM_Kitchen_common'))
        exec(compile(tree,str(path),'exec'),env)
        candidate = SimpleNamespace(Name='vm_kitchen', GetElementFilter=Filter)
        self.assertFalse(env['_matches_workset'](candidate,'Kitchen'))
        candidate.Name='VM_Kitchen'
        self.assertTrue(env['_matches_workset'](candidate,'Kitchen'))
