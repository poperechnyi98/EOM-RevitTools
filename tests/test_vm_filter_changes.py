# -*- coding: utf-8 -*-
import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

LIB = Path(__file__).resolve().parents[1] / 'lib'
sys.path.insert(0, str(LIB))
from eomtools import vm_filter_changes as fc

def row(key=1, **values):
    r = dict(id=key, uid='uid'+str(key), name='2_КНК', filter='test'+str(key),
             color=[52,152,219], transparency=55, enabled=True, editable=True, visible=True)
    r.update(values)
    return r

class Changes(unittest.TestCase):
    def test_disabled_paint_is_visible_until_hidden_and_can_be_undone(self):
        for r in [row(enabled=False), row(enabled=False, visible=False), row()]:
            self.assertTrue(fc.shown(r))
            draft = {}
            fc.toggle_visibility(draft, r)
            hidden = fc.rows([r], draft)[0]
            self.assertFalse(fc.shown(hidden))
            self.assertTrue(hidden['enabled'])
            fc.toggle_visibility(draft, hidden)
            self.assertEqual(draft, {})

    def test_restore_hidden_keeps_filter_color_and_can_cancel(self):
        r = row(visible=False)
        draft = {}
        fc.toggle_visibility(draft, r)
        fc.validate([r], draft)
        self.assertEqual(fc.rows([r], draft), [row()])
        fc.toggle_visibility(draft, fc.rows([r], draft)[0])
        self.assertFalse(draft)
        with self.assertRaises(ValueError):
            fc.toggle_visibility({}, row(editable=False))

    def test_unpin_is_local_and_reversible(self):
        from eomtools import vm_profile
        current = [row(), row(2)]
        profile = vm_profile.normalize({})
        fc.pin(profile, current[0], False)
        reloaded = vm_profile.normalize(profile)
        self.assertEqual(fc.quick_rows(current, reloaded, False), current[1:])
        self.assertEqual(fc.quick_rows(current, reloaded, True), current)
        self.assertEqual(current, [row(), row(2)])
        fc.pin(reloaded, current[0], True)
        self.assertEqual(fc.quick_rows(current, reloaded, False), current)

    def test_edit_opacity_enables_paused_filter_without_hiding(self):
        for visible in (True, False):
            draft = {}
            r = row(enabled=False, visible=visible)
            fc.stage(draft, r, 'transparency', 50)
            self.assertEqual(fc.rows([r], draft), [row(transparency=50)])
            fc.stage(draft, fc.rows([r], draft)[0], 'transparency', 55)
            self.assertFalse(draft)

    def test_ui_state_does_not_build_a_draft(self):
        for current, paused in [([row()], {}), ([row(visible=False)], {}),
                                ([row(enabled=False)], {1: 'uid1'}),
                                ([row()], {1: 'old'}), ([], {})]:
            with unittest.mock.patch.object(fc, 'stage', side_effect=AssertionError):
                restore, available = fc.switch_state(current, paused)
            self.assertEqual(restore, bool(paused and fc.switches(current, paused)))
            self.assertEqual(available, bool(fc.switches(current, paused if restore else {})))

    def test_rendered_and_staged_colors_are_independent(self):
        original = row(fills=([1,2,3], [4,5,6], 7, 8), definition=((1,2),(3,)))
        current = fc.rows([original], {})[0]
        draft = {}
        rgb = [11,22,33]
        fc.stage(draft, current, 'color', rgb)
        current['fills'][0][0] = 77
        current['color'][0] = 99
        rgb[0] = 88
        rendered = fc.rows([original], draft)[0]
        rendered['color'][1] = 77
        rendered['fills'][1][0] = 44
        self.assertEqual(draft[1]['before'], original)
        self.assertEqual(draft[1]['after']['color'], [11,22,33])
        self.assertEqual(draft[1]['after']['fills'], ([1,2,3],[4,5,6],7,8))

    def test_visible_until_committed_and_hidden_until_restored(self):
        for r in (row(enabled=False), row(visible=False)):
            edits = {}
            fc.toggle_visibility(edits, r)
            shown, pending = fc.display_state(fc.rows([r], edits)[0], edits)
            self.assertEqual(shown, fc.shown(r))
            self.assertEqual(pending, not shown)
            self.assertEqual(fc.display_state(edits[1]['after'], {}), (not shown, None))

    def test_visibility_click_never_commits_other_drafts(self):
        edits = {}
        fc.stage(edits, row(), 'transparency', 45)
        vis = fc.visibility_changes(row(2, enabled=False), edits)
        self.assertEqual(list(vis), [2])
        self.assertEqual(list(edits), [1])
        self.assertFalse(fc.shown(vis[2]['after']))
        self.assertEqual(edits[1]['after']['transparency'], 45)
        self.assertRaises(ValueError, fc.visibility_changes, row(), edits)

    def test_duct_target_only_accepts_a_single_linked_cc_workset(self):
        own = 'А-ЭОМ_SMNX'
        cc = 'А-СС_SMNX'
        r = row(title=cc, model=cc.lower())
        self.assertEqual(fc.duct_target([r], own), r)
        for other in (dict(r, enabled=False), dict(r, name='2_ОКК'), dict(r, title=own),
                      dict(r, title='А-ОВиК_SMNX')):
            self.assertIsNone(fc.duct_target([other], own))
        self.assertIsNone(fc.duct_target([r], cc))
        self.assertIsNone(fc.duct_target([r,dict(r,title='Б-СС_SMNX')],own))

    def test_duct_scope_rejects_mixed_models_or_other_worksets(self):
        good = [('cc','2_КНК',50,44)]
        self.assertEqual(fc.duct_count(good, 'cc'),94)
        for hits in ([], good+[('host','2_КНК',1,0)], [('cc','2_КНК_другой',1,0)]):
            with self.assertRaises(ValueError):
                fc.duct_count(hits, 'cc')

    def test_select_only_visibility_drafts_no_unrelated_graphics(self):
        edits = {}
        fc.stage(edits, row(), 'transparency', 45)
        for i in [2,3]:
            fc.toggle_visibility(edits, row(i, enabled=False))
        self.assertEqual(set(fc.only_visibility(edits)), {2,3})
        self.assertEqual(len(edits), 3)
        fc.toggle_visibility(edits, edits[1]['after'])
        self.assertEqual(set(fc.only_visibility(edits)), {2,3})

    def test_pair(self):
        pair = [row(), row(2)]
        changes = {}
        fc.stage(changes, pair[0], 'transparency', 10)
        self.assertEqual(list(changes), [1])
        shown = fc.rows(pair, changes)
        self.assertEqual([r['transparency'] for r in shown], [10,55])
        fc.stage(changes, shown[0], 'transparency', 55)
        self.assertEqual(changes, {})

    def test_pause(self):
        current = [row(), row(2, enabled=False), row(3, visible=False), row(4, editable=False)]
        off = fc.switches(current, {})
        self.assertEqual(list(off), [1])
        paused = fc.rows(current, off)
        self.assertFalse(paused[0]['enabled'])
        restore = fc.switches(paused, {1:'uid1'})
        self.assertEqual(list(restore), [1])
        self.assertEqual(fc.rows(paused, restore), current)
        self.assertFalse(fc.switches([row(1, uid='other', enabled=False)], {1:'uid1'}))

    def test_stale(self):
        changes = {}
        fc.stage(changes, row(), 'enabled', False)
        for actual in [[], [row(transparency=45)], [row(uid='other')], [row(visible=False)]]:
            with self.assertRaises(ValueError):
                fc.validate(actual, changes)

    def test_add_and_cancel(self):
        changes = {}
        fc.add(changes, dict(name='2_КНК',color=[1,2,3],transparency=10,scope='own'))
        with self.assertRaises(ValueError):
            fc.validate([row()], changes)
        fc.stage(changes, fc.rows([], changes)[0], 'enabled', False)
        self.assertEqual(changes, {})

def functions(file, names, **env):
    tree = ast.parse((LIB/'eomtools'/file).read_text('utf-8-sig'))
    tree.body = [n for n in tree.body if getattr(n, 'name', None) in names]
    exec(compile(tree, file, 'exec'), env)
    return env


class RevitBoundary(unittest.TestCase):
    def setUp(self):
        self.owner = Mock(UniqueId='template', Id=2)
        self.ui = Mock()
        self.ui.ActiveView.Id = 1
        self.ui.ActiveView.UniqueId = 'v'
        self.ui.Document.GetHashCode.return_value = 10
        self.vm = Mock()
        self.vm._run.side_effect = lambda doc, label, action: action()
        self.vm.targets.return_value = {'filters':dict(controlled=True, template=self.owner, uses=3)}
        self.confirm = Mock(return_value=True)
        self.env = functions('vm_colors.py', ['apply_changes','_write_existing','target_key'],
                             vm_revit=self.vm, fc=fc, ViewManagerError=ValueError,
                             view_filters=lambda *args: [row(),row(2,enabled=False)],
                             ElementId=int, _solid_fill=lambda doc:1,
                             scan=lambda doc:dict(own=['2_КНК'],links=[]))
        self.changes = fc.switches([row()], {})

    def apply(self, key=(10,'v','template')):
        self.env['apply_changes'](self.ui, key, self.changes, True, self.confirm)

    def test_hide_with_disabled_paint_keeps_filter_and_uses_visibility(self):
        self.changes = {}
        fc.toggle_visibility(self.changes, row(2, enabled=False))
        self.apply()
        self.owner.SetIsFilterEnabled.assert_called_once_with(2, True)
        self.owner.SetFilterVisibility.assert_called_once_with(2, False)
        self.owner.SetFilterOverrides.assert_not_called()
        self.owner.RemoveFilter.assert_not_called()

    def test_show_without_rewriting_style(self):
        before = row(visible=False)
        self.env['_write_existing'](self.owner, before, row())
        self.assertEqual(self.owner.method_calls, [unittest.mock.call.SetFilterVisibility(1,True)])

    def test_refusal(self):
        self.confirm.return_value = False
        with self.assertRaises(ValueError):
            self.apply()
        self.vm._run.assert_not_called()

    def test_no_removal(self):
        self.apply()
        self.assertEqual(self.owner.method_calls, [unittest.mock.call.SetIsFilterEnabled(1,False)])
        self.assertEqual(self.vm._run.call_count, 1)

    def test_changed_owner(self):
        with self.assertRaises(ValueError):
            self.apply((10,'v','old'))
        self.vm._run.assert_not_called()

    def test_transparency_only_preserves_other_graphics(self):
        self.changes = {}
        fc.stage(self.changes, row(), 'transparency', 30)
        self.apply()
        original = self.owner.GetFilterOverrides.return_value
        self.assertEqual(original.method_calls, [unittest.mock.call.SetSurfaceTransparency(30)])
        self.owner.SetFilterOverrides.assert_called_once_with(1,original)
        self.owner.SetIsFilterEnabled.assert_not_called()

class TemporarySurface(unittest.TestCase):
    def test_surface_on_view_only(self):
        view = Mock()
        view.IsTemporaryViewPropertiesModeEnabled.side_effect = [False, True]
        view.IsFilterApplied.return_value = False
        view.GetIsFilterEnabled.return_value = True
        view.GetFilterVisibility.return_value = True
        settings = view.GetFilterOverrides.return_value
        settings.Transparency = 60
        f = SimpleNamespace(Id=6)
        write = functions('vm_ducts.py', ['write'], supported=lambda f: True,
                          DB=SimpleNamespace(Color=lambda *rgb:rgb))['write']
        write(view, f, dict(color=[255,0,128], transparency=60), 70)
        view.EnableTemporaryViewPropertiesMode.assert_called_once_with(view.Id)
        view.AddFilter.assert_called_once_with(6)
        settings.SetSurfaceTransparency.assert_called_once_with(60)
        settings.SetSurfaceForegroundPatternColor.assert_called_once_with((255,0,128))
        view.SetFilterOverrides.assert_called_once_with(6, settings)
        view.Document.GetElement.assert_not_called()

    def test_refuse_when_temporary_mode_fails(self):
        view = Mock()
        view.IsTemporaryViewPropertiesModeEnabled.return_value = False
        write = functions('vm_ducts.py', ['write'], supported=lambda f: True)['write']
        self.assertRaises(ValueError, write, view, object(), {}, 70)
        view.AddFilter.assert_not_called()
        view.SetFilterOverrides.assert_not_called()

    def test_drafts_parked_until_original_owner_returns(self):
        source = ast.parse((LIB/'eomtools/vm_ui.py').read_text('utf-8-sig'))
        source.body = [next(n for n in ast.walk(source) if getattr(n, 'name', '') == 'sync_colors')]
        env = {}
        exec(compile(source,'vm_ui.py','exec'),env)
        orig, temporary = (1,'view','template'), (1,'view','view')
        changes = {}
        fc.stage(changes,row(),'transparency',45)
        panel = SimpleNamespace(color_target=orig, color_changes=changes, saved_drafts={},
                                temporary_filters=True, status=Mock(), colors_applied=[])
        panel.paused_filters = {}
        env['sync_colors'](panel, temporary)
        self.assertEqual(panel.color_changes, {})
        panel.temporary_filters = False
        env['sync_colors'](panel, orig)
        self.assertEqual(panel.color_changes[1]['after']['transparency'],45)


class Panel(unittest.TestCase):
    def test_panel_rows(self):
        from eomtools import vm_scheme as scheme
        source = ast.parse((LIB/'eomtools/vm_ui.py').read_text('utf-8-sig'))
        fn = next(n for n in ast.walk(source) if getattr(n, 'name', '') == 'color_rows')
        source.body = [fn]
        env = dict(fc=fc,vm_scheme=scheme,vm_colors=SimpleNamespace(
            present_names=lambda info: {'own':set(info['own']),'link':set()},
            shared_names=lambda info: set()))
        exec(compile(source,'vm_ui.py','exec'),env)
        rows = [row(),row(2,scope='link')] + [row(i,name='2_'+str(i)) for i in range(3,9)]
        panel = SimpleNamespace(colors_applied=rows, color_changes={},
            color_info=dict(title='ЭОМ',own=['2_КНК'],links=[]),
            profile=dict(colors=scheme.normalize(dict(split=True,rows={'2_КНК':dict(mode='off')}))))
        self.assertEqual(len(env['color_rows'](panel)),8)
        panel.profile['colors'] = scheme.normalize({})
        self.assertEqual(len(env['color_rows'](panel)),8)

    def test_named_controls(self):
        import xml.etree.ElementTree as ET
        tree = ET.parse(LIB/'eomtools/vm_panel.xaml')
        names = {node.get('{http://schemas.microsoft.com/winfx/2006/xaml}Name') for node in tree.iter()}
        self.assertTrue({'colors_undo_button','colors_add_button','overlay_button'} <= names)
        ET.parse(LIB/'eomtools/vm_add_colors.xaml')

class ReviewCases(unittest.TestCase):
    def test_external_cut_color_or_pattern_or_categories(self):
        fill = SimpleNamespace(SurfaceForegroundPatternColor=[1,2,3],CutForegroundPatternColor=[1,2,3],
            SurfaceForegroundPatternId=42,CutForegroundPatternId=42,Transparency=0,
            ProjectionLineColor=None,CutLineColor=None)
        owner = SimpleNamespace(GetOrderedFilters=lambda:[1],GetFilterOverrides=lambda fid:fill,
            GetFilterVisibility=lambda fid:True, GetIsFilterEnabled=lambda fid:True)
        cats = [1,2]
        f = SimpleNamespace(Name='vm_K', UniqueId='uid', GetCategories=lambda:cats,
                            GetElementFilter=lambda: SimpleNamespace(GetRules=lambda:[]))
        doc = SimpleNamespace(GetElement=lambda fid:f)
        env = functions('vm_colors.py',['view_filters','_snapshot_rules'],
                        PREFIX='vm_',_view_owner=lambda *a:owner,
                        _rule_name=lambda doc, f:'K',_rgb=lambda c:c, _id_value=int,
                        parse_filter_name=lambda *args:('K','own'),
                        _definition_names=lambda name:('vm_K','vm_K_link','vm_K_common'))
        read = lambda: env['view_filters'](doc, owner, {'K'})
        draft = {}
        fc.stage(draft, read()[0], 'color', [7,8,9])
        for attr, value in [('CutForegroundPatternColor',[7,7,7]),('SurfaceForegroundPatternId',13)]:
            old = getattr(fill, attr)
            setattr(fill, attr, value)
            with self.assertRaises(ValueError):
                fc.validate(read(), draft)
            setattr(fill, attr, old)
        cats.append(3)
        with self.assertRaises(ValueError):
            fc.validate(read(), draft)

    def test_restore_survives_cleared_color(self):
        paused = row(enabled=False, color=None)
        self.assertEqual(list(fc.switches([paused], {1:'uid1'})), [1])
        self.assertFalse(fc.switches([row(color=None)], {}))

    def test_profile_conflict_does_not_silently_discard_second_color(self):
        from eomtools import vm_scheme
        a = row(scope='own')
        b = row(2,scope='own',color=[1,2,3])
        link = row(3,scope='link',color=[4,5,6])
        good = row(4,scope='own',name='other')
        picked, skipped = vm_scheme.profile_rows([a,b,link,good])
        self.assertEqual(picked, [good])
        self.assertEqual(skipped, ['2_КНК'])
        self.assertEqual(vm_scheme.profile_rows([a,link]), ([a,link], []))
