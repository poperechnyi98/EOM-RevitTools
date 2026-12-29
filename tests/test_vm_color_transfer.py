# -*- coding: utf-8 -*-
import sys, tempfile, unittest
from pathlib import Path
from unittest.mock import Mock, call
from test_vm_filter_changes import functions, row
from eomtools import vm_color_profile as vp, vm_filter_changes as fc

def entry(n, suffix='', **kw):
    return row(n, filter='3_ВСЕ_РБ_2_КНК'+suffix, legacy_scope='link' if suffix else 'own', **kw)


class ColorTransfer(unittest.TestCase):
    def setUp(self):
        self.rows = [entry(1),entry(2,'_связь',color=[12,10,88],transparency=45)]
        self.available = {r['filter']:r for r in self.rows}

    def export(self):
        return vp.export_profile(self.rows)

    def test_roundtrip_actual_filters_distinct_from_overlay_without_revit_ids(self):
        with tempfile.NamedTemporaryFile(dir=Path(__file__).parent,suffix='профиль.json',delete_on_close=False) as tmp:
            path = tmp.name
            vp.write_file(path,self.export())
            loaded = vp.read_file(path)
        self.assertNotIn('colors',loaded)
        self.assertNotIn('groups',loaded)
        self.assertEqual([(i['filter'],i['color'],i['transparency']) for i in loaded['filter_colors']],
                         [(r['filter'],r['color'],r['transparency']) for r in self.rows])
        self.assertNotIn('uid',loaded['filter_colors'][0])
        self.assertNotIn('id',loaded['filter_colors'][0])
        with self.assertRaises(ValueError):
            vp.normalize({'groups':[]})

    def test_color_file_cannot_reset_general_preferences(self):
        from eomtools import vm_profile
        with self.assertRaises(ValueError):
            vm_profile.normalize(self.export())

    def test_reject_duplicate_and_out_of_range_styles(self):
        data = self.export()
        data['filter_colors'][1]['transparency'] = 101
        with self.assertRaises(ValueError):
            vp.normalize(data)
        with self.assertRaises(ValueError):
            vp.export_profile([self.rows[0],self.rows[0]])

    def test_empty_plan_reuses_existing_definitions_in_source_order(self):
        saved = self.export()['filter_colors']
        edits, skipped = fc.transfer_colors(saved, [], self.available)
        self.assertFalse(skipped)
        fc.validate([],edits)
        rows = fc.rows([],edits)
        self.assertEqual([r['filter'] for r in rows],[r['filter'] for r in self.rows])
        fc.toggle_remove(edits, rows[0])
        self.assertEqual(len(edits),1)
        self.assertEqual(len(saved),2)

    def test_existing_hidden_row_changes_style_only_and_second_rule_is_independent(self):
        saved=self.export()['filter_colors']
        current=[entry(7,visible=False,transparency=14,color=[9,8,7])]
        edits, skipped=fc.transfer_colors(saved,current,self.available)
        fc.validate(current,edits)
        self.assertEqual(len(edits),2)
        self.assertEqual(edits[7]['after'],entry(7,visible=False))
        self.assertFalse(skipped)
        self.assertFalse(fc.transfer_colors(saved,self.rows,self.available)[0])

    def test_reject_wrong_scope_missing_rule_foreign_prefix_and_readonly(self):
        saved=self.export()['filter_colors']
        edits, skipped=fc.transfer_colors(saved,[],{self.rows[0]['filter']:dict(self.rows[0],legacy_scope=None)})
        self.assertFalse(edits)
        self.assertEqual(len(skipped),2)
        self.assertFalse(vp.export_profile([row(filter='3_ЭОМ'),entry(2,editable=False)])['filter_colors'])

    def test_attach_rechecks_definition_and_never_recreates_a_missing_filter(self):
        saved=self.export()['filter_colors']
        edits,_=fc.transfer_colors(saved,[],self.available)
        items=[x['after'] for x in edits.values()]
        env=functions('vm_colors.py',['_prepare_import'],_catalog=lambda doc:self.available,
                      _solid_fill=lambda doc:9, _overrides=lambda row,solid:row['transparency'],
                      ElementId=int, ViewManagerError=ValueError)
        owner=Mock()
        owner.IsFilterApplied.return_value=False
        env['_prepare_import'](None,list(reversed(items)))(owner)
        self.assertEqual(owner.AddFilter.call_args_list,[call(1),call(2)])
        self.assertEqual(owner.SetFilterOverrides.call_args_list,[call(1,55),call(2,45)])
        self.available[self.rows[0]['filter']]['uid']='other'
        with self.assertRaises(ValueError):
            env['_prepare_import'](None,items)
