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

    def test_trash_on_new_row_cancels_only_its_addition(self):
        changes = {}
        fc.stage(changes,row(),'transparency',10)
        fc.add(changes,dict(name='Другой',color=[1,2,3],transparency=0,scope='own'))
        fc.toggle_remove(changes,fc.rows([row()],changes)[1])
        self.assertEqual(list(changes),[1])
        self.assertEqual(changes[1]['after']['transparency'],10)

    def test_edit_hidden_filter_keeps_it_hidden(self):
        changes = {}
        original = row(visible=False)
        fc.stage(changes, original, 'color', [6,7,8])
        fc.stage(changes, fc.rows([original],changes)[0], 'transparency', 35)
        self.assertEqual(fc.rows([original],changes), [row(visible=False,color=[6,7,8],transparency=35)])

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


class ProfileDifferences(unittest.TestCase):
    def setUp(self):
        self.info = dict(title='А-ЭОМ', own=['2_КНК','Зона'], links=[
            dict(title='Б-ЭОМ', worksets=['2_КНК']), dict(title='В-СС', worksets=['2_КНК'])])
        self.colors = dict(split=True, items=[
            dict(name='Зона',enabled=True,color=[231,76,60],transparency=55),
            dict(name='2_КНК',enabled=False,color=[121,85,72],transparency=0)],
            rows={'2_КНК':dict(mode='custom',cells={
                'а-эом':[128,128,192], 'б-эом':[255,0,128], 'в-сс':[128,64,0]})})
        self.rows = [row(1,legacy_scope='own',transparency=0),
                     row(2,legacy_scope='link'),row(3,name='Зона',transparency=30)]

    def compare(self):
        return fc.profile_differences(self.info,self.colors,self.rows)

    def test_view_defaults_are_local_and_never_overwrite_an_explicit_profile(self):
        from eomtools import vm_scheme
        saved = vm_scheme.normalize(self.colors)
        rows = [dict(r,scope='own') for r in self.rows]
        rows.extend([row(4,name='Новый',scope='own',transparency=37),
                     row(5,name='Общий',scope='own'),row(6,name='Общий',scope='link',color=[1,2,3])])
        view = vm_scheme.view_defaults(saved,rows)
        lookup = {i['name']:i for i in view['items']}
        self.assertEqual(lookup['Новый']['transparency'],37)
        self.assertEqual(lookup['Новый']['color'],[52,152,219])
        self.assertNotIn('Общий',lookup)
        self.assertEqual(lookup['Зона']['color'],[231,76,60])
        self.assertEqual(len(saved['items']),2)
        self.assertEqual(vm_scheme.edited_profile(saved,view,view), saved)
        from copy import deepcopy
        edited = deepcopy(view)
        next(i for i in edited['items'] if i['name']=='Новый')['color']=[12,34,56]
        self.assertEqual(len(vm_scheme.edited_profile(saved,view,edited)['items']),3)

    def test_existing_filters_use_scoped_colors_and_detect_link_conflict(self):
        diff, conflicts = self.compare()
        self.assertEqual(set(diff), {1,3})
        self.assertEqual(diff[1]['after']['color'], [128,128,192])
        self.assertEqual(diff[3]['after']['color'], [231,76,60])
        self.assertEqual(diff[3]['after']['transparency'],30)
        self.assertTrue(diff[1]['overlap'])
        self.assertEqual(set(conflicts), {2})
        self.assertEqual(self.rows[0]['color'],[52,152,219])
        fc.validate(self.rows, diff)
        self.rows = fc.rows(self.rows, diff)
        self.assertFalse(self.compare()[0])

    def test_same_rgb_different_overlay_opacity_is_not_a_color_conflict(self):
        target = self.colors['rows']['2_КНК']
        target['cells']['б-эом'] = target['cells']['в-сс']
        target['alpha'] = {'б-эом':65,'в-сс':10}
        diff, conflicts = self.compare()
        self.assertFalse(conflicts)
        self.assertEqual(diff[2]['after']['color'],[128,64,0])
        self.assertEqual(diff[2]['after']['transparency'],55)

    def test_mixed_common_filter_cannot_be_silently_assigned_one_models_color(self):
        self.rows = [row()]
        diff, conflicts = self.compare()
        self.assertEqual(diff,{})
        self.assertEqual(set(conflicts),{1})

    def test_inactive_or_unspecified_targets_never_turn_on_or_create_filters(self):
        self.colors['rows']['2_КНК']['muted']=['а-эом']
        self.rows = [self.rows[0], row(4,name='Зона',editable=False),row(5,name='Missing')]
        self.assertFalse(self.compare()[0])
        self.rows = [row(3,name='Зона',enabled=False,visible=False)]
        edit = self.compare()[0][3]
        self.assertFalse(edit['after']['enabled'])
        self.assertFalse(edit['after']['visible'])

    def test_apply_all_profile_colors_without_mixing_manual_edits(self):
        diff, _ = self.compare()
        manual = {}
        self.assertEqual(set(fc.to_apply(manual,diff)),{1,3})
        fc.toggle_remove(manual,self.rows[1])
        self.assertEqual(fc.to_apply(manual,diff),manual)

    def test_transparency_only_and_stale_duplicates(self):
        self.rows = [row(3,name='Зона',color=[231,76,60],transparency=30)]
        self.assertFalse(self.compare()[0])
        self.rows[0]['color'] = [64,237,33]
        diff = self.compare()[0]
        self.assertEqual(diff[3]['after']['transparency'],30)
        with self.assertRaises(ValueError):
            fc.validate([dict(self.rows[0],uid='changed')],diff)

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

    def test_workset_numeric_equality_requires_matching_name_and_workset_parameter(self):
        rule = SimpleNamespace(GetRuleParameter=lambda:-1002053, RuleValue=1942,
                               GetType=lambda:SimpleNamespace(Name='FilterIntegerRule'),
                               GetEvaluator=lambda:SimpleNamespace(GetType=lambda:SimpleNamespace(Name='FilterNumericEquals')))
        filt = SimpleNamespace(Inverted=False,GetRules=lambda:[rule])
        f = SimpleNamespace(Name='prefix_Зона',GetElementFilter=lambda:filt)
        table = SimpleNamespace(GetWorkset=lambda wid:SimpleNamespace(Name='Зона') if wid==1942 else None)
        doc = SimpleNamespace(GetWorksetTable=lambda:table)
        match = functions('vm_colors.py',['_rule_name'],ElementParameterFilter=SimpleNamespace,
                          BuiltInParameter=SimpleNamespace(ELEM_PARTITION_PARAM=-1002053),_id_value=int,
                          WorksetId=int,_definition_names=lambda n:['prefix_'+n])['_rule_name']
        self.assertEqual(match(doc,f),'Зона')
        f.Name = 'prefix_Другой'
        self.assertIsNone(match(doc,f))
        f.Name = 'prefix_Зона'
        rule.GetRuleParameter = lambda: -1
        self.assertIsNone(match(doc,f))

    def test_apply_rechecks_model_scope_before_profile_write(self):
        info = dict(title='А-ЭОМ',own=['2_КНК'],links=[])
        colors = dict(split=True,items=[],rows={
            '2_КНК':dict(mode='custom',cells={'а-эом':[10,20,30],'б-сс':[30,20,10]})})
        edits, _ = fc.profile_differences(info, colors, [row()])
        self.env['scan'] = lambda doc: dict(info,links=[dict(title='Б-СС',worksets=['2_КНК'])])
        with self.assertRaises(ValueError):
            self.env['apply_changes'](self.ui,(10,'v','template'), edits,True,self.confirm,colors)
        self.vm._run.assert_not_called()
        self.env['scan'] = lambda doc: info
        self.env['Color'] = lambda *rgb: rgb
        settings = self.owner.GetFilterOverrides.return_value
        settings.SurfaceForegroundPatternId = 70
        self.env['_id_value'] = int
        self.env['apply_changes'](self.ui,(10,'v','template'), edits,True,self.confirm,colors)
        self.owner.SetFilterOverrides.assert_called_once()

    def test_detach_never_deletes_definition_or_writes_other_changes_on_row(self):
        self.changes = {1:dict(before=row(), after=row(transparency=20), remove=True)}
        self.apply()
        self.confirm.assert_called_once()
        self.assertEqual(self.owner.method_calls, [unittest.mock.call.RemoveFilter(1)])
        self.ui.Document.Delete.assert_not_called()

    def test_detach_is_reversible_and_excluded_from_visibility_only(self):
        changes = {}
        fc.toggle_visibility(changes, row())
        hidden = fc.rows([row()], changes)[0]
        fc.toggle_remove(changes, hidden)
        self.assertFalse(fc.only_visibility(changes))
        self.assertEqual(len(changes), 1)
        with self.assertRaises(ValueError):
            fc.validate([row(uid='replaced')], changes)
        fc.toggle_remove(changes, hidden)
        self.assertEqual(list(fc.only_visibility(changes)), [1])
        fc.toggle_visibility(changes, hidden)
        self.assertEqual(changes, {})
        fc.toggle_remove(changes, row())
        fc.toggle_remove(changes, row())
        self.assertEqual(changes, {})
        with self.assertRaises(ValueError):
            fc.toggle_remove({}, row(editable=False))

    def test_trash_on_view_without_template_only_detaches_from_view(self):
        self.vm.targets.return_value = {'filters':dict(controlled=False,template=None,uses=0)}
        self.changes = {}
        fc.toggle_remove(self.changes,row())
        self.env['apply_changes'](self.ui,(10,'v','v'),self.changes,False,self.confirm)
        self.ui.ActiveView.RemoveFilter.assert_called_once_with(1)
        self.confirm.assert_not_called()
        self.owner.RemoveFilter.assert_not_called()
        self.ui.Document.Delete.assert_not_called()

    def test_detach_needs_shared_template_consent_and_same_target(self):
        self.changes = {1:dict(before=row(), after=row(), remove=True)}
        with self.assertRaises(ValueError):
            self.apply((10,'v','other'))
        self.confirm.return_value = False
        with self.assertRaises(ValueError):
            self.apply()
        self.vm._run.assert_not_called()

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

class PlanLayer(unittest.TestCase):
    def layer(self, top):
        vr = Mock()
        vr.GetLevelId.side_effect = lambda plane: plane
        vr.GetOffset.side_effect = {'cut':1200/304.8,'top':3700/304.8}.get
        view = Mock()
        view.GetViewRange.return_value = vr
        view.Document.GetElement.side_effect = {'cut':SimpleNamespace(ProjectElevation=-7050/304.8),
                                                 'top':top}.get
        db = SimpleNamespace(PlanViewPlane=SimpleNamespace(CutPlane='cut', TopClipPlane='top'))
        z = functions('vm_dc.py',['plane'], DB=db)['plane'](view)
        vr.Dispose.assert_called_once()
        return z

    def test_p1_layer_above_both_tray_runs_inside_range(self):
        mm = self.layer(SimpleNamespace(ProjectElevation=-7050/304.8))*304.8
        self.assertGreater(mm, -3400)
        self.assertLess(mm, -3350)

    def test_unlimited_top_uses_geometry_instead_of_cut_plane(self):
        seen = []
        def project(item, element, tr, z, *rest):
            seen.append(z * 304.8)
        elem = Mock()
        elem.WorksetId.IntegerValue = 15
        elem.get_BoundingBox.return_value.Max.Z = -3400/304.8
        tr = SimpleNamespace(OfPoint=lambda p:p)
        draw = functions('vm_dc.py',['draw'],project=project)['draw']
        draw(SimpleNamespace(faces=[]),elem,tr,1,None,self.layer(None),{15:(1,2)})
        self.assertGreater(seen[0], -3400)
        self.assertLess(seen[0], -3390)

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
    def test_view_without_template_reads_own_filters_and_ignores_other_prefixes(self):
        native = SimpleNamespace(Name='3_ВСЕ_РБ_2_КНК',UniqueId='knk')
        doc = SimpleNamespace(GetElement=lambda i:{1:SimpleNamespace(Name='3_ЭОМ'),2:native}[i])
        view = SimpleNamespace(GetOrderedFilters=lambda:[1,2],
            GetFilterOverrides=lambda i:SimpleNamespace(SurfaceForegroundPatternColor=[1,2,3],
                CutForegroundPatternColor=None,SurfaceForegroundPatternId=42,CutForegroundPatternId=-1,Transparency=35),
            GetFilterVisibility=lambda i:True, GetIsFilterEnabled=lambda i:True)
        vm = SimpleNamespace(targets=lambda d,v:dict(filters=dict(controlled=False,template=None)))
        env = functions('vm_colors.py',['view_filters','_view_owner'],vm_revit=vm,
            PREFIX='3_ВСЕ_РБ_',_rule_name=lambda d,f:'2_КНК',_rgb=lambda c:c,_id_value=int,
            parse_filter_name=lambda *args:('2_КНК','own'), _snapshot_rules=lambda f:((1,),(2,)),
            _definition_names=lambda name:(native.Name,native.Name+'_связь'))
        rows = env['view_filters'](doc,view,{'2_КНК'})
        self.assertEqual([(r['uid'],r['color'],r['transparency']) for r in rows],[('knk',[1,2,3],35)])
        view.GetOrderedFilters=lambda:[1]
        self.assertEqual(env['view_filters'](doc,view,{'2_КНК'}),[])

    def test_loaded_worksets_before_unavailable_and_host_before_links(self):
        info = dict(title='А',own=['2_КНК'],links=[dict(title='Б',worksets=['2_КНК'])])
        rows = [row(3,name='Другой'),row(2,legacy_scope='link'),row(1,legacy_scope='own')]
        groups = fc.filter_groups(info,rows)
        self.assertEqual([r['id'] for _,_,group in groups for r in group],[1,2,3])
        self.assertEqual([r['id'] for r in rows],[3,2,1])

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

    def test_filter_toolbar_cannot_take_horizontal_space_from_list(self):
        import xml.etree.ElementTree as ET
        tree = ET.parse(LIB/'eomtools/vm_panel.xaml')
        name = '{http://schemas.microsoft.com/winfx/2006/xaml}Name'
        box = next(e for e in tree.iter() if any(x.get(name)=='colors_state_label' for x in e))
        self.assertTrue(any(x.get(name)=='colors_panel' for x in box[-1].iter()))
        for child in box[:-1]:
            self.assertIn(child.get('DockPanel.Dock'),('Top','Bottom'))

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
