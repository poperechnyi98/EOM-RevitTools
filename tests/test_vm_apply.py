# -*- coding: utf-8 -*-
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib'))
from eomtools import vm_profile
try:
    from eomtools import vm_scheme as m
except ImportError:
    m=None

A='К00-ЭОМ'
B='К01-ЭОМ'
C='К00-СС'
K='2_КНК'
O='2_ОКК'
def item(name,scope='own',color=None):
    return dict(name=name,scope=scope,enabled=True,color=color or [1,2,3],transparency=25)

class ApplyTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(m)
        self.info=dict(title=A,own=[K],links=[dict(title=B,worksets=[K,O]),dict(title=C,worksets=[K,O])])
        self.raw=dict(auto=True,split=True,items=[item(K),item(O,'link')],rows={
            K:dict(mode='custom',cells={A.lower():[9,8,7],B.lower():'off'}),
            O:dict(mode='off',cells={})})

    def test_shared_template_apply_uses_preview_without_filter_writes(self):
        import ast
        from types import SimpleNamespace
        source = (Path(__file__).resolve().parents[1]/'lib/eomtools/vm_colors.py').read_text('utf-8-sig')
        tree = ast.parse(source)
        tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'apply']
        previews = []
        uidoc = SimpleNamespace(Document=object(), ActiveView=SimpleNamespace(Id=1))
        env = dict(vm_scheme=m, scan=lambda doc: self.info,
                   _view_owner=lambda doc, view: SimpleNamespace(Id=2),
                   _our_filters=lambda doc, owner: {'legacy_'+K: 5},
                   _definition_names=lambda name: ['legacy_'+name],
                   _template_count=lambda doc, owner: 2,
                   preview=lambda ui, colors, plan: previews.append(plan['paint']))
        exec(compile(tree, 'vm_colors.py', 'exec'), env)
        self.assertEqual(env['apply'](uidoc, self.raw, True, 'test'), (None, 0, 0))
        self.assertEqual(env['apply'](uidoc, self.raw, True, 'test', show_overlay=False), (None, 0, 0))
        self.assertEqual(previews, [m.route(self.info, self.raw)['paint']])

    def test_roundtrip(self):
        p=vm_profile.normalize(dict(colors=self.raw))
        self.assertEqual(p['colors']['rows'],self.raw['rows'])
        self.assertEqual(p,vm_profile.normalize(p))

    def test_single_filter_when_unsplit(self):
        self.raw['split']=False
        plan=m.route(self.info,self.raw)
        self.assertEqual(sorted(plan['native']),[K,O])
        self.assertFalse(plan['paint'])

    def test_legacy_conflict(self):
        legacy=[item(K,'link',[4,5,6]),item(K)]
        c=m.normalize(dict(items=legacy))
        self.assertEqual(c['items'],[item(K)])
        self.assertTrue(c['legacy'])
        self.assertEqual(m.normalize(c),c)
        self.assertNotIn('param',c)

    def test_off_and_override(self):
        plan=m.route(self.info,self.raw)
        self.assertEqual(plan['paint'],{(A.lower(),K):([9,8,7],25),(C.lower(),K):([1,2,3],25)})
        self.assertEqual(plan['managed'],set([K,O]))
        self.assertEqual(plan['native'],{})
        self.assertRaises(ValueError,m.guard_template,plan,2,set([K]))
        m.guard_template(plan,2,set(['untouched']))

    def test_only_links(self):
        self.raw['items']=[]
        self.raw['rows'][O]=dict(mode='custom',cells={C.lower():[45,55,66]})
        self.assertEqual(m.route(self.info,self.raw)['paint'][(C.lower(),O)],([45,55,66],0))

    def test_filtered_absent(self):
        self.raw['items'].append(item('absent'))
        plan=m.route(self.info,self.raw)
        self.assertEqual(plan['skipped'],1)
        self.assertNotIn('absent',plan['managed'])

    def test_explicit_off_after_unload(self):
        plan=m.route(dict(title='АР',own=[O],links=[]),self.raw)
        self.assertNotIn(O,plan['native'])

    def test_reload_resolves_saved_and_default(self):
        self.raw['rows'][K]['cells']['к04-cc-эом']=[4,5,6]
        resolve=m.styles(self.raw)
        self.assertEqual(resolve('к04-cc-эом',K),([4,5,6],25))
        self.assertEqual(resolve('к05-эом',K),([1,2,3],25))
        self.assertIsNone(resolve('к05-эом',O))
        self.assertIsNone(resolve('к05-эом','2_Другой'))

    def test_scoped_opacity_and_quick_rows(self):
        from eomtools import vm_matrix
        mat=vm_matrix.Matrix(self.info,self.raw,[[0,0,0]])
        mat.set_opacity(K,A.lower(),65)
        mat.set_cell(K,A.lower(),[123,9,8])
        c=m.normalize(mat.snapshot())
        self.assertEqual(m.styles(c)(A,K),([123,9,8],65))
        self.assertEqual(m.route(self.info,c)['paint'][(A.lower(),K)],([123,9,8],65))
        self.assertEqual(m.styles(c)(C,K),([1,2,3],25))
        self.assertIsNone(m.styles(c)(B,K))
        self.assertEqual([x['name'] for x in m.panel_rows(self.info,c)], [K,K])
        self.assertEqual(len([x for x in m.panel_rows(self.info,c) if x['enabled']]),2)
        mat.set_opacity(K,A.lower(),None)
        self.assertEqual(mat.opacity(K,A.lower()),25)

    def test_toggle_only_one_cell(self):
        from eomtools import vm_matrix
        mat=vm_matrix.Matrix(self.info,self.raw,[[0,0,0]])
        mat.toggle(K,A.lower())
        self.assertIsNone(m.styles(mat.snapshot())(A,K))
        restored=vm_matrix.Matrix(self.info,m.normalize(mat.snapshot()),[[0,0,0]])
        restored.toggle(K,A.lower())
        self.assertEqual(m.styles(restored.snapshot())(A,K),([9,8,7],25))
        self.assertIsNone(m.styles(restored.snapshot())(B,K))

    def test_quick_edit_guard_and_independent_native_style(self):
        from copy import deepcopy
        colors=deepcopy(self.raw)
        colors['items'].append(item('2_Вентиляция'))
        self.assertTrue(m.same_overlay(self.info,self.raw,colors))
        colors['rows'][K]['cells'][A.lower()]=[50,60,70]
        self.assertFalse(m.same_overlay(self.info,self.raw,colors))

    def test_legacy_preserved_when_taking_colors(self):
        c=m.normalize(dict(items=[item(K),item(K,'link',[3,8,7])]))
        updated=m.take(c,[item(O)])
        self.assertEqual(updated['legacy'],c['legacy'])
        self.assertTrue(updated['legacy'])
        self.assertEqual(len(updated['items']),2)

    def test_graphics_built_after_filter_visibility_and_rollback_on_failure(self):
        import ast
        from types import SimpleNamespace as Obj
        path = Path(m.__file__).with_name('vm_colors.py')
        tree=ast.parse(path.read_text(encoding='utf-8-sig'))
        tree.body=[n for n in tree.body if getattr(n,'name',None)=='_apply_changes']
        calls=[]
        tx=Obj(Start=lambda: calls.append('start'),GetStatus=lambda:'started',
               RollBack=lambda: calls.append('rollback'),Dispose=lambda:None,
               Assimilate=lambda: calls.append('commit'))
        scope=dict(TransactionGroup=lambda d,t:tx,TransactionStatus=Obj(Started='started',Committed=None),
                   vm_revit=Obj(TX_PREFIX='',_run=lambda doc,label,action:action()),
                   vm_dc=Obj(current=lambda:None,show=lambda ui,layer:calls.append('show')))
        exec(compile(tree,str(path),'exec'),scope)
        def fail():
            calls.append('collect')
            raise ValueError('geometry')
        with self.assertRaises(ValueError):
            scope['_apply_changes'](Obj(Document=None),'',lambda:calls.append('filters'),fail,True)
        self.assertEqual(calls,['start','filters','collect','rollback'])

    def test_model_controls_are_scoped_to_custom_rows(self):
        from eomtools import vm_matrix
        self.raw['rows'][O]=dict(mode='custom',cells={B.lower():[8,3,7],C.lower():[1,2,3]})
        self.raw['rows'][K]['cells'][B.lower()]=[50,60,70]
        mat=vm_matrix.Matrix(self.info,self.raw,[[1,2,3]])
        mat.toggle(K,B.lower())
        groups=m.panel_groups(self.info,mat.snapshot())
        self.assertEqual(len(groups),3)
        group=groups[1]
        self.assertEqual(group['names'],[K,O])
        self.assertEqual(group['count'],1)
        self.assertIsNone(group['enabled'])
        self.assertEqual(group['model'],B.lower())
        before=m.styles(mat.snapshot())
        mat.edit_model(group['model'],group['names'],'enable',True)
        self.assertEqual(m.panel_groups(self.info,mat.snapshot())[1]['count'],2)
        mat.edit_model(group['model'],group['names'],'rgb',[22,33,44])
        mat.edit_model(group['model'],group['names'],'alpha',35)
        mat.edit_model(group['model'],group['names'],'enable',False)
        self.assertEqual(m.panel_groups(self.info,mat.snapshot())[1]['count'],0)
        restored=vm_matrix.Matrix(self.info,m.normalize(mat.snapshot()),[[0,0,0]])
        restored.edit_model(group['model'],group['names'],'enable',True)
        after=m.styles(restored.snapshot())
        self.assertEqual(after(B,K),([22,33,44],35))
        self.assertEqual(after(B,O),([22,33,44],35))
        self.assertEqual(after(A,K),before(A,K))
        self.assertEqual(after(C,O),before(C,O))
        self.assertTrue(m.panel_groups(self.info,restored.snapshot())[1]['enabled'])

    def test_stale_group_does_not_change_any_cell(self):
        from eomtools import vm_matrix
        mat=vm_matrix.Matrix(self.info,self.raw,[[1,2,3]])
        with self.assertRaises(ValueError):
            mat.edit_model(A.lower(),[K,O],'enable',False)
        self.assertEqual(m.styles(mat.snapshot())(A,K),([9,8,7],25))

    def test_auto_hidden_even_with_last_rgb_and_not_affected_by_bulk(self):
        from eomtools import vm_matrix
        self.raw['rows'][K]['last']={B.lower():[9,9,9]}
        self.raw['rows'][O]=dict(mode='custom',cells={B.lower():[8,3,7],C.lower():'off'})
        mat=vm_matrix.Matrix(self.info,self.raw,[[1,2,3]])
        group=next(g for g in m.panel_groups(self.info,self.raw) if g['model']==B.lower())
        self.assertEqual(group['names'],[O])
        mat.edit_model(B.lower(),[O],'rgb',[44,55,66])
        mat.edit_model(B.lower(),[O],'enable',False)
        saved=m.normalize(mat.snapshot())
        self.assertEqual(saved['rows'][K]['cells'][B.lower()],'off')
        self.assertEqual(saved['rows'][O]['cells'][B.lower()],[44,55,66])
        self.assertIsNone(m.styles(saved)(B,O))
        self.assertEqual([x['name'] for x in m.panel_rows(self.info,saved) if x['model']==B.lower()],[O])

    def test_all_auto_model_not_shown(self):
        self.assertEqual([x['model'] for x in m.panel_groups(self.info,self.raw)],
                         [A.lower(),C.lower()])

    def test_protected_template_uses_only_visual_layer(self):
        plan=m.route(self.info,self.raw)
        self.assertTrue(m.preview_only(plan,2,{K},True))
        self.assertTrue(m.preview_only(plan,1,{K},False))
        self.assertFalse(m.preview_only(plan,1,{K},True))
        self.assertFalse(m.preview_only(plan,2,{'Other'},True))
        self.assertFalse(m.preview_only(plan,0,{K},False))


class ColorSaveTest(unittest.TestCase):
    def setUp(self):
        import ast
        from types import SimpleNamespace
        from unittest.mock import Mock
        source = (Path(__file__).resolve().parents[1]/'lib/eomtools/vm_ui.py').read_text('utf-8-sig')
        tree = ast.parse(source)
        controller = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Controller')
        tree.body = [node for node in controller.body if isinstance(node, ast.FunctionDef) and
                     node.name == 'edit_colors']
        self.editor = Mock()
        self.editor.preview_box.IsChecked = True
        self.new = m.normalize(dict(split=True, auto=False, items=[item(K)],
                                    rows={K:dict(mode='custom', cells={A.lower():[9,8,7]})}))
        self.editor.show.return_value = self.new
        self.colors, self.dc = Mock(), Mock()
        self.env = dict(vm_scheme=m, vm_colors=self.colors, vm_dc=self.dc, unicode=str,
                        vm_color_editor=SimpleNamespace(ColorEditor=Mock(return_value=self.editor)))
        exec(compile(tree, 'vm_ui.py', 'exec'), self.env)
        self.c = Mock(profile={'colors': m.normalize({})}, paused_views=set(), overlay_key=1,
                      color_info=dict(title=A, own=[K], links=[]))
        self.uidoc = self.c.uiapp.ActiveUIDocument

    def test_save_shows_colors_even_with_auto_update_off(self):
        self.env['edit_colors'](self.c)
        self.colors.preview.assert_called_once_with(self.uidoc, self.new, m.route(self.c.color_info, self.new))
        self.c.refresh.assert_called_once_with(self.c.uiapp)
        self.colors.apply.assert_not_called()

    def test_hide_and_restore_without_touching_other_views(self):
        self.c.paused_views.add(2)
        self.editor.preview_box.IsChecked = False
        self.env['edit_colors'](self.c)
        self.dc.remove.assert_called_once_with(self.uidoc)
        self.assertEqual(self.c.paused_views, {1,2})
        self.editor.preview_box.IsChecked = True
        self.env['edit_colors'](self.c)
        self.assertEqual(self.c.paused_views, {2})
        self.colors.preview.assert_called_once()

    def test_cancel_or_failed_save_leaves_layer_alone(self):
        old = self.c.profile['colors']
        self.editor.show.return_value = None
        self.env['edit_colors'](self.c)
        self.c.save_profile.assert_not_called()
        self.editor.show.return_value = self.new
        self.c.save_profile.return_value = False
        self.env['edit_colors'](self.c)
        self.assertIs(self.c.profile['colors'], old)
        self.colors.preview.assert_not_called()
        self.dc.remove.assert_not_called()
