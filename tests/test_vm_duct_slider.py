# -*- coding: utf-8 -*-
import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, call

LIB = Path(__file__).resolve().parents[1] / 'lib'
sys.path.insert(0, str(LIB))
from eomtools import vm_filter_changes as fc, vm_scheme, vm_matrix

CC, HOST, K = 'А-СС_SMNX', 'А-ЭОМ_SMNX', '2_КНК'


def methods(file, names, **env):
    tree = ast.parse((LIB/'eomtools'/file).read_text('utf-8-sig'))
    tree.body = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(tree, file, 'exec'), env)
    return Obj(**env)


class DirectSlider(unittest.TestCase):
    def setUp(self):
        self.info = dict(title=HOST, own=[K],links=[dict(title=CC,worksets=[K])])
        self.colors = vm_scheme.normalize(dict(split=True,auto=True,items=[],
            rows={K:dict(mode='custom', cells={CC.lower():[255,0,128],HOST.lower():[0,0,160]},
                         alpha={CC.lower():55,HOST.lower():0})}))
        self.groups = vm_scheme.panel_groups(self.info, self.colors)
        self.ss = next(g for g in self.groups if g['title']==CC)
        self.host = next(g for g in self.groups if g['title']==HOST)

    def test_reflect_native_value_after_undo_without_mutating_profile(self):
        fc.reflect_duct_percent(self.groups, HOST, 60)
        self.assertEqual(self.ss['transparency'],60)
        self.assertEqual(self.ss['members'][0]['transparency'],60)
        self.assertEqual(self.host['transparency'],0)
        self.assertEqual(self.colors['rows'][K]['alpha'][CC.lower()],55)
        self.ss['members'].append(dict(self.ss['members'][0],name='2_ОКК',transparency=15))
        fc.reflect_duct_percent(self.groups,HOST,0)
        self.assertIsNone(self.ss['transparency'])
        self.assertEqual(self.ss['members'][0]['transparency'],0)

    def test_slider_dispatch_updates_native_once_only_for_linked_cc(self):
        for group in (self.ss, self.host):
            for row in (group,group['members'][0]):
                api = Mock()
                previous = Mock(vm_colors=self.colors,error='')
                dc = Mock()
                dc.current.return_value=previous
                dc.title.return_value=HOST
                colors = Mock()
                colors.scan.return_value=self.info
                ui = methods('vm_ui.py', ['edit_overlay','on_color_slider'],
                    vm_matrix=vm_matrix,vm_scheme=vm_scheme,vm_colors=colors,vm_dc=dc,
                    vm_ducts=api,fc=fc,PALETTE=[[1,2,3]],vm_revit=Mock())
                panel = Mock(profile={'colors':self.colors},overlay=True,overlay_matches=True)
                panel.save_profile.return_value=True
                uidoc=Mock()
                ui.on_color_slider(panel,Obj(Tag=row,Value=75),None)
                panel.request.assert_called_once_with('cell_edit',row=row,action='alpha',value=75)
                ui.edit_overlay(panel,uidoc,row,'alpha',75)
                if group is self.ss:
                    api.apply_slider.assert_called_once()
                    chosen=api.apply_slider.call_args.args[1]
                    self.assertEqual((chosen['title'],chosen['name'],chosen['transparency']),(CC,K,75))
                else:
                    api.apply_slider.assert_not_called()
                    colors.preview.assert_called_once()

    def test_profile_failure_restores_previous_scene_and_preferences(self):
        previous = Mock(vm_colors=self.colors,error='')
        dc = Mock()
        dc.current.return_value=previous
        colors=Mock()
        colors.scan.return_value=self.info
        storage=Mock()
        storage.save.side_effect=IOError('locked file')
        api=Mock()
        api.apply_slider.side_effect=lambda *a:a[-1](a[-2]())
        ui=methods('vm_ui.py',['edit_overlay'], vm_matrix=vm_matrix,vm_scheme=vm_scheme,
                   vm_colors=colors,vm_dc=dc,vm_ducts=api,fc=fc,vm_profile=storage,
                   PALETTE=[[1,2,3]],vm_revit=Mock())
        panel=Mock(profile={'colors':self.colors})
        uidoc=Mock()
        with self.assertRaises(IOError):
            ui.edit_overlay(panel,uidoc,self.ss['members'][0],'alpha',70)
        dc.show.assert_called_once()
        dc.restore.assert_called_once_with(uidoc,previous)
        self.assertIs(panel.profile['colors'],self.colors)
        self.assertEqual(self.colors['rows'][K]['alpha'][CC.lower()],55)

    def test_ambiguous_link_never_pretends_to_change_surface(self):
        other='Б-СС_SMNX'
        self.info['links'].append(dict(title=other,worksets=[K]))
        self.colors['rows'][K]['cells'][other.lower()]=[1,2,3]
        colors=Mock()
        colors.scan.return_value=self.info
        api=Mock()
        ui=methods('vm_ui.py',['edit_overlay'],vm_matrix=vm_matrix,vm_scheme=vm_scheme,
                   vm_colors=colors,vm_dc=Mock(),vm_ducts=api,fc=fc,PALETTE=[[1,2,3]])
        with self.assertRaises(ValueError):
            ui.edit_overlay(Mock(profile={'colors':self.colors}),Mock(),self.ss,'alpha',75)
        colors.preview.assert_not_called()
        api.apply_slider.assert_not_called()

    def test_update_active_only_writes_transparency_and_rollback_on_failure(self):
        for fail in (True,False):
            view, f, db, prepare, publish = Mock(),Mock(),Mock(),Mock(),Mock()
            tx=db.TransactionGroup.return_value
            tx.Start.return_value=tx.GetStatus.return_value=db.TransactionStatus.Started
            tx.Assimilate.return_value=db.TransactionStatus.Committed
            settings=view.GetFilterOverrides.return_value
            settings.Transparency=80
            if fail:
                publish.side_effect=ValueError('failed profile')
            api=methods('vm_ducts.py',['apply_slider'],DB=db,active=lambda v:f,
                inspect=lambda *a:(f,94),write=Mock())
            run=lambda doc,name,act:act()
            args=(view,dict(transparency=80),str,Mock(),run,prepare,publish)
            if fail:
                self.assertRaises(ValueError,api.apply_slider,*args)
                tx.RollBack.assert_called_once()
            else:
                api.apply_slider(*args)
                tx.Assimilate.assert_called_once()
            self.assertEqual(settings.method_calls,[call.SetSurfaceTransparency(80)])
            view.SetFilterOverrides.assert_called_once_with(f.Id,settings)
            view.EnableTemporaryViewPropertiesMode.assert_not_called()
            view.AddFilter.assert_not_called()
            api.write.assert_not_called()

    def test_first_slide_enters_temporary_mode_before_building_graphics(self):
        order=[]
        view, f, db = Mock(),Mock(),Mock()
        tx=db.TransactionGroup.return_value
        tx.Start.return_value=db.TransactionStatus.Started
        tx.Assimilate.return_value=db.TransactionStatus.Committed
        api=methods('vm_ducts.py',['apply_slider'],DB=db,active=lambda v:None,
            inspect=lambda *a:(f,94),write=lambda *a: order.append('write'))
        api.apply_slider(view,dict(transparency=80),str,Mock(),lambda doc,name,act:act(),
                         lambda:order.append('prepare'),lambda scene:order.append('publish'))
        self.assertEqual(order,['write','prepare','publish'])
