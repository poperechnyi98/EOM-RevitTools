# -*- coding: utf-8 -*-
"""Exercise View Manager list actions without importing Revit or opening a window."""
import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj

LIB = Path(__file__).resolve().parents[1] / 'lib'
sys.path.insert(0, str(LIB))
from eomtools import vm_profile
sys.path.pop(0)


def load_board():
    path = LIB / 'eomtools' / 'vm_ui.py'
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    tree.body = [node for node in tree.body
                 if getattr(node, 'name', '') in ('BucketBoard', '_matches', '_find_parent')]
    scope = dict(vm_profile=vm_profile, OTHER_SECTION=vm_profile.OTHER_SECTION,
                 Visibility=Obj(Visible=0, Collapsed=2), ListBoxItem=Obj,
                 MouseButtonState=Obj(Pressed=1),
                 SystemParameters=Obj(MinimumHorizontalDragDistance=4,
                                      MinimumVerticalDragDistance=4))
    exec(compile(tree, str(path), 'exec'), scope)
    return scope['BucketBoard']


BucketBoard = load_board()


class WorksetSelection(unittest.TestCase):
    def setUp(self):
        board = self.board = BucketBoard.__new__(BucketBoard)
        names = ['AR-K7', 'AR-K01', 'KR-K7', 'OV-K02', 'OV-K7', 'EOM-K7']
        board.ed = Obj(model_names=names)
        board.sections = True
        board.buckets = [vm_profile.new_section('Target')]
        board.selected = 0
        board.search = Obj(Text='K7')
        board.only_free = Obj(IsChecked=False)
        board.left_count = Obj()
        self.rows = [Obj(Tag=n, Visibility=0, IsSelected=False) for n in names]
        board.left = {i.Tag: (i, Obj()) for i in self.rows}
        board.render = lambda: None
        board.listbox = Obj()
        board.update_left()

    def select_range(self, rows):
        # Extended selection can include collapsed WPF items between the endpoints.
        for item in rows:
            item.IsSelected = True
        self.board.listbox.SelectedItems = rows

    def test_drag_filtered_range_into_section(self):
        b = self.board
        self.select_range(self.rows)
        b.drag_start = Obj(X=0, Y=0)
        b.drag_item = self.rows[0]
        def drop(element, names, source, manual):
            b.ed.drag = dict(names=names, source=source, manual=manual)
            b.dropped(None, 0)
        b.start_drag = drop
        b.on_list_move(None, Obj(LeftButton=1, GetPosition=lambda _: Obj(X=10, Y=0)))
        self.assertEqual(b.buckets[0]['worksets'], ['AR-K7', 'KR-K7', 'OV-K7', 'EOM-K7'])

    def test_double_click_with_only_free_groups(self):
        b = self.board
        b.sections = False
        b.buckets.append(dict(name='Other', worksets=['KR-K7']))
        b.only_free.IsChecked = True
        b.update_left()
        self.select_range(self.rows[:5])
        b.on_list_double(None, Obj(OriginalSource=self.rows[0]))
        self.assertEqual(b.buckets[0]['worksets'], ['AR-K7', 'OV-K7'])

    def test_clearing_filter_keeps_only_previously_visible_selection(self):
        self.select_range(self.rows[:3])
        self.board.search.Text = ''
        self.board.update_left()
        self.assertEqual([i.Tag for i in self.rows if i.IsSelected], ['AR-K7', 'KR-K7'])

    def test_drag_origin_hidden_before_move(self):
        b = self.board
        self.select_range([])
        b.drag_start = Obj(X=0, Y=0)
        b.drag_item = self.rows[1]
        b.start_drag = lambda *args: self.fail('Dragged a hidden workset')
        b.on_list_move(None, Obj(LeftButton=1, GetPosition=lambda _: Obj(X=10, Y=0)))

    def test_unfiltered_non_contiguous_selection(self):
        self.board.search.Text = ''
        self.board.update_left()
        self.select_range([self.rows[1], self.rows[4]])
        self.assertEqual(self.board.selected_names(), ['AR-K01', 'OV-K7'])


if __name__ == '__main__':
    unittest.main()
