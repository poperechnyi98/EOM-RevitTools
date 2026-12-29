# -*- coding: utf-8 -*-
"""Exercise the VM scene and event lifecycle without Revit or a graphics driver."""
import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch


LIB = Path(__file__).resolve().parents[1] / 'lib'
LAB = 'f6154dee-9da7-45f5-8169-a8f2980ec13a'
YES, NO = '2_ОКК (с доступом)', '2_ОКК (без доступа)'


class Event(list):
    def __iadd__(self, handler):
        self.append(handler)
        return self

    def __isub__(self, handler):
        self.remove(handler)
        return self

    def fire(self, args=None):
        for handler in self[:]:
            handler(None, args)


class NetList(list):
    Add = list.append
    Remove = list.remove
    Contains = list.__contains__
    Count = property(len)


class Service(dict):
    GetServer = dict.__getitem__
    IsRegisteredServerId = dict.__contains__
    RemoveServer = dict.__delitem__

    def AddServer(self, scene):
        self[scene.GetServerId()] = scene

    def GetActiveServerIds(self):
        return NetList(self.ids)

    def SetActiveServers(self, ids):
        self.ids = list(ids)


def ident(n):
    return Obj(Value=n, IntegerValue=n)


def load(service):
    es = Obj(ExternalServices=Obj(BuiltInExternalServices=Obj(DirectContext3DService=1)),
             ExternalServiceRegistry=Obj(GetService=lambda key: service))
    db = Obj(IModelExportContext=object, RenderNodeAction=Obj(Proceed=1, Skip=0), ModelPathUtils=Obj(ConvertModelPathToUserVisiblePath=str),
             ViewType=Obj(FloorPlan=0, EngineeringPlan=1, ThreeD=2),
             ColorWithTransparency=lambda *args: args)
    modules = {'System': Obj(Guid=str, Int64=int),
               'System.Collections.Generic': Obj(List=NetList),
               'pyrevit.api': Obj(DB=db, DirectContext3D=Obj(IDirectContext3DServer=object),
                                  ExternalService=es),
               'pyrevit.revit': Obj(dc3dserver=Obj())}
    with patch.dict(sys.modules, modules), patch.object(sys, 'path', [str(LIB)] + sys.path):
        return Obj(**runpy.run_path(str(LIB / 'eomtools' / 'vm_dc.py')))


class Overlay(unittest.TestCase):
    def setUp(self):
        self.service = Service()
        self.service.ids = ['other']
        self.dc = load(self.service)
        self.doc = Obj(Title='Блок.ЭОМ_ivan.rvt', IsWorkshared=True, IsModifiable=False,
                       GetWorksharingCentralModelPath=lambda: r'X:\Папка\Блок.ЭОМ.RVT')
        self.doc.Equals = lambda d: d is self.doc
        self.view = Obj(Id=1, Name='V', Document=self.doc, IsTemplate=False,
                        ViewType=0, IsValidObject=True)
        self.core = Obj(DocumentClosed=Event(), DocumentChanged=Event())
        self.app = Obj(Application=self.core, Idling=Event())
        self.ui = Obj(Application=self.app, Document=self.doc, ActiveView=self.view,
                      RefreshActiveView=lambda: None)
        self.app.ActiveUIDocument = self.ui

    def scene(self, auto=True):
        return self.dc.Scene(self.view, Obj(count=1, parts=[], bounds=None), auto)

    def test_title_uses_central_path_without_guessing_user_suffix(self):
        self.assertEqual(self.dc.title(self.doc), 'Блок.ЭОМ')
        self.doc.GetWorksharingCentralModelPath = lambda: None
        self.assertEqual(self.dc.title(self.doc), 'Блок.ЭОМ_ivan')

    def test_exact_worksets_and_transparency(self):
        sets = [Obj(Id=ident(i), Name=name, IsOpen=i != 3)
                for i, name in enumerate([YES, NO, '2_ОКК', '2_КНК'])]
        paint = {('блок.эом', YES): ([1, 2, 3], 40), ('блок.эом', NO): ([3, 5, 6], 100),
                 ('блок.эом', '2_КНК'): ([1, 1, 1], 0), ('другой', '2_ОКК'): ([4, 4, 4], 0)}
        colors = self.dc.palette(self.doc, sets, paint)
        self.assertEqual(set(colors), {0, 1})
        self.assertEqual(colors[0][0], (1, 2, 3, 102))
        self.assertEqual(colors[1][0], (3, 5, 6, 255))
        self.assertEqual(colors[1][1][-1], 255)

    def test_preflight_guards_do_not_replace_previous_scene(self):
        old = self.scene()
        self.dc.show(self.ui, old)
        paint = {('блок.эом', YES): ([1, 2, 3], 40)}
        self.view.ViewType = 2
        self.view.IsPerspective = True
        with self.assertRaisesRegex(ValueError, '3D'):
            self.dc.prepare(self.view, paint)
        self.view.IsPerspective = False
        self.service[LAB] = object()
        self.service.ids.append(LAB)
        with self.assertRaisesRegex(ValueError, 'КНК'):
            self.dc.prepare(self.view, paint)
        self.assertIs(self.dc.current(), old)

    def test_reuse_requires_an_unchanged_watched_scene_in_the_same_view(self):
        old = self.scene()
        self.dc.show(self.ui, old)
        self.assertFalse(self.dc.can_reuse(old, self.view))  # pre-upgrade layer
        old.snapshot.restyle = lambda view, paint: old.snapshot
        self.assertTrue(self.dc.can_reuse(old, self.view))
        self.assertFalse(self.dc.can_reuse(old, Obj(Id=9, Document=self.doc)))
        old.error = 'GPU'
        self.assertFalse(self.dc.can_reuse(old, self.view))
        old.error = ''
        old.watcher.full = True
        self.assertFalse(self.dc.can_reuse(old, self.view))
        old.watcher.full = False
        old.watcher.stop()
        old.watcher.start()
        self.assertFalse(self.dc.can_reuse(old, self.view))
        manual = self.scene(False)
        manual.snapshot.restyle = old.snapshot.restyle
        self.dc.show(self.ui, manual)
        self.assertFalse(self.dc.can_reuse(manual, self.view))

    def test_return_previous_on_buffer_failure(self):
        old, fresh = self.scene(), self.scene()
        self.dc.show(self.ui, old)
        def refresh():
            if self.dc.current() is fresh:
                fresh.error = 'GPU'
        self.ui.RefreshActiveView = refresh
        with self.assertRaisesRegex(RuntimeError, 'GPU'):
            self.dc.show(self.ui, fresh)
        self.assertIs(self.dc.current(), old)

    def test_idle_rollback_on_render_failure(self):
        old = self.scene()
        self.dc.show(self.ui, old)
        before = old.snapshot
        before.update = lambda view, ids: self.scene().snapshot
        old.watcher.ids = {7}
        self.ui.RefreshActiveView = lambda: setattr(old, 'error', 'GPU')
        old.watcher.on_idle(None, None)
        self.assertIs(old.snapshot, before)
        self.assertEqual(old.error, 'GPU')

    def test_failed_registration_restores_previous_scene_and_handlers(self):
        old, fresh = self.scene(), self.scene(False)
        self.dc.show(self.ui, old)
        def refresh():
            if self.dc.current() is fresh:
                raise RuntimeError('refresh')
        self.ui.RefreshActiveView = refresh
        with self.assertRaisesRegex(RuntimeError, 'refresh'):
            self.dc.show(self.ui, fresh)
        self.assertIs(self.dc.current(), old)
        self.assertEqual(len(self.core.DocumentChanged), 1)
        self.assertEqual(len(self.core.DocumentClosed), 1)
        self.assertEqual(len(self.app.Idling), 1)
        self.dc.remove()
        self.assertEqual(self.service.ids, ['other'])
        self.assertFalse(self.core.DocumentChanged or self.core.DocumentClosed or self.app.Idling)

    def test_manual_scene_detaches_on_document_close_and_is_view_bound(self):
        scene = self.scene(False)
        self.dc.show(self.ui, scene)
        self.assertTrue(self.dc.active(self.view))
        self.assertFalse(self.dc.active(Obj(Id=2, Document=self.doc)))
        self.assertFalse(self.dc.active(Obj(Id=1, Document=object())))
        self.assertFalse(self.core.DocumentChanged)
        self.core.DocumentClosed.fire()
        self.assertIs(self.dc.current(), scene)
        self.view.IsValidObject = False
        self.core.DocumentClosed.fire()
        self.assertIsNone(self.dc.current())
        self.assertFalse(self.core.DocumentClosed or self.app.Idling)

    def test_incremental_refresh_waits_for_original_view_and_combines_ids(self):
        scene = self.scene()
        updates = []
        scene.snapshot.update = lambda view, ids: updates.append(ids) or scene.snapshot
        self.dc.show(self.ui, scene)
        self.ui.ActiveView = Obj(Id=2, Document=self.doc)
        for i in [3, 7]:
            self.core.DocumentChanged.fire(Obj(GetDocument=lambda: self.doc,
                GetModifiedElementIds=lambda: [ident(i)], GetDeletedElementIds=lambda: [ident(9)],
                GetAddedElementIds=lambda: []))
        self.app.Idling.fire()
        self.assertEqual(updates, [])
        self.ui.ActiveView = self.view
        self.app.Idling.fire()
        self.app.Idling.fire()
        self.assertEqual(updates, [{3, 7, 9}])

    def test_reuses_unchanged_host_blocks(self):
        host = {1:'A', 2:'B', 17:'C'}
        first = self.dc.chunks(host, {}, host, tuple)
        del host[1]
        host[17] = 'D'
        other = self.dc.chunks(host, first, {1, 17}, tuple)
        self.assertIs(first[2], other[2])
        self.assertEqual(other[1], ('D',))

    def test_faces_and_edges_follow_the_same_render_pass(self):
        part = self.dc.Piece()
        for i in [0, 102, 255]:
            color = Obj(GetTransparency=lambda value=i: value)
            part.faces.append((i, color))
            part.lines.append((i, color))
        for faces in (True, False):
            self.assertEqual([row[0] for row in part.rows(False, faces)], [0])
            self.assertEqual([row[0] for row in part.rows(True, faces)], [102])

    def test_tray_export_is_scoped_to_instance_and_element(self):
        class Shift:
            def __init__(self, shift):
                self.shift = shift
            def Multiply(self, transform):
                return Shift(self.shift + transform.shift)
        self.dc.DB.Transform = Obj(Identity=Shift(0))
        jobs = {(11,8): ('tray',None,'fill','ink'), (None,8): ('host',None,'red','ink')}
        ctx = self.dc.TrayContext(jobs, 50)
        self.assertEqual(ctx.OnElementBegin(ident(12)),0)
        self.assertEqual(ctx.OnElementBegin(ident(11)),1)
        link = Obj(GetTransform=lambda: Shift(10))
        self.assertEqual(ctx.OnLinkBegin(link),1)
        self.assertEqual(ctx.OnElementBegin(ident(8)),1)
        node = Obj(GetTransform=lambda: Shift(2))
        ctx.OnInstanceBegin(node)
        self.assertEqual(ctx.transforms[-1].shift,12)
        self.assertEqual(ctx.target,(11,8))
        ctx.OnInstanceEnd(node)
        ctx.OnElementEnd(ident(8))
        ctx.OnLinkEnd(link)
        ctx.OnElementEnd(ident(11))
        self.assertEqual(ctx.OnElementBegin(ident(8)),1)
        self.assertEqual(ctx.target,(None,8))
        self.assertEqual(ctx.transforms[-1].shift,0)
        ctx.OnPolymesh(Obj(NumberOfFacets=51))
        self.assertTrue(ctx.IsCanceled())

    def test_prepare_and_move_keep_instance_transforms_and_workset_colors(self):
        db = self.dc.DB
        self.view.Id, self.view.ViewTemplateId = ident(501), ident(-1)
        self.view.GetFilters = lambda: []
        self.view.GenLevel = Obj(Id=ident(502), ProjectElevation=0)
        self.view.GetViewRange = lambda: Obj(GetLevelId=lambda _: ident(502),
                                            GetOffset=lambda _: 10, Dispose=lambda: None)
        db.PlanViewPlane = Obj(CutPlane=1, TopClipPlane=2)
        db.ViewDetailLevel = Obj(Medium=1, Fine=2)
        levels = []
        def options():
            opt = Obj()
            levels.append(opt)
            return opt
        db.Options, db.ElementId, db.WorksetId = options, ident, ident
        db.WorksetKind, db.CategoryType = Obj(UserWorkset=1), Obj(Model=1)
        db.BuiltInParameter = Obj(RBS_CABLETRAY_WIDTH_PARAM=1)
        db.BuiltInCategory = Obj(OST_SectionBox=-211)
        db.XYZ = lambda x, y, z: Obj(X=x, Y=y, Z=z)
        db.Outline = lambda a, b: Obj(MinimumPoint=a, MaximumPoint=b, AddPoint=lambda p: None)
        db.Line = type('Line', (Obj,), {})
        db.LocationCurve = type('LocationCurve', (Obj,), {})
        db.RevitLinkInstance = type('Link', (Obj,), {})
        db.RevitLinkType = type('LinkType', (Obj,), {})
        db.ElementFilter = object
        db.ElementWorksetFilter = db.LogicalOrFilter = db.ElementIdSetFilter = lambda x: x
        db.FilteredWorksetCollector = lambda d: Obj(OfKind=lambda k: [
            Obj(Id=ident(5), Name=YES, IsOpen=True), Obj(Id=ident(6), Name=NO, IsOpen=True)])

        def transform(offset):
            return Obj(OfPoint=lambda p: db.XYZ(p.X+offset, p.Y, p.Z))

        db.Transform = Obj(Identity=transform(0))
        tray = Obj(Id=ident(8), WorksetId=ident(5), GetTypeId=lambda: ident(50),
                   ViewSpecific=False, Category=Obj(CategoryType=1, Id=ident(51)),
                   Location=db.LocationCurve(Curve=db.Line(GetEndPoint=lambda i: db.XYZ(i, 0, 0))),
                   get_Parameter=lambda p: Obj(AsDouble=lambda: 1))
        self.doc.GetElement = lambda eid: {8:tray, 502:self.view.GenLevel}.get(eid.Value)
        linked = Obj(Title='А.СС.rvt', IsWorkshared=True, GetElement=self.doc.GetElement)
        links = [db.RevitLinkInstance(Id=ident(n), GetTypeId=lambda: ident(100),
                 GetLinkDocument=lambda: linked, GetTotalTransform=lambda k=n: transform(k))
                 for n in (10, 20)]

        class Collector:
            def OfClass(self, cls): return links
            def WhereElementIsNotElementType(self): return self
            def WherePasses(self, filt): return self
            def ToElementIds(self): return [tray.Id]

        db.FilteredElementCollector = lambda *args: Collector()
        paint = {('блок.эом', YES): ([1, 2, 3], 40), ('блок.эом', NO): ([3, 5, 6], 0),
                 ('а.сс', YES): ([9, 8, 7], 0)}
        with self.assertRaisesRegex(ValueError, 'геометри'):
            self.dc.prepare(self.view, {('а.сс', NO): ([1, 2, 3], 0)})
        scene = self.dc.prepare(self.view, paint)
        self.assertIsNone(self.dc.current())
        self.assertEqual(scene.count, 3)
        before = scene.snapshot
        for p in before.parts:
            self.assertTrue(9.9 < p.faces[0][0][0].Z < 10)
        self.assertEqual([p.faces[0][0][0].X for p in before.parts], [0, 10, 20])
        self.assertEqual([p.faces[0][1] for p in before.parts],
                         [(1, 2, 3, 102), (9, 8, 7, 0), (9, 8, 7, 0)])
        self.dc.show(self.ui, scene)
        changed = dict(paint)
        changed['а.сс', YES] = ([1, 2, 3], 40)  # same value as host, distinct worksets
        first = self.dc.prepare(self.view, changed, reuse=True)
        self.assertEqual(len(levels), 2)
        self.assertIs(first.snapshot.parts[0], before.parts[0])
        self.assertIs(first.snapshot.parts[1].faces[0][0], before.parts[1].faces[0][0])
        self.assertEqual(first.snapshot.parts[1].faces[0][1], (1, 2, 3, 102))
        self.assertEqual(before.parts[1].faces[0][1], (9, 8, 7, 0))
        self.dc.show(self.ui, first)
        changed['блок.эом', YES] = ([1, 2, 3], 100)
        fresh = self.dc.prepare(self.view, changed, reuse=True)
        self.assertEqual(len(levels), 2)
        self.assertEqual([p.faces[0][1][-1] for p in fresh.snapshot.parts], [255,102,102])
        self.assertEqual([p.lines[0][1][-1] for p in fresh.snapshot.parts], [255,102,102])
        self.assertEqual(fresh.snapshot.local_sets[5][0][-1], 255)
        self.assertIsNot(fresh.snapshot.parts[0].buffers, first.snapshot.parts[0].buffers)
        self.assertIsNone(first.snapshot.restyle(self.view, {}))
        self.assertIsNone(first.snapshot.restyle(self.view, {('а.сс', YES): ([1,2,3],0)}))
        self.core.DocumentChanged.fire(Obj(GetDocument=lambda: self.doc,
            GetAddedElementIds=lambda: [], GetDeletedElementIds=lambda: [],
            GetModifiedElementIds=lambda: [ident(30)]))
        self.assertFalse(self.dc.can_reuse(first, self.view))
        self.app.Idling.fire()
        self.assertFalse(self.dc.can_reuse(first, self.view))
        tray.WorksetId = ident(6)
        after = before.update(self.view, {8})
        self.assertEqual(after.parts[0].faces[0][1], (3, 5, 6, 0))
        self.assertIs(after.parts[1], before.parts[1])
        self.assertIs(after.parts[2], before.parts[2])
        self.assertEqual([opt.DetailLevel for opt in levels], [2,2,2])
        # Native transparency replaces only matching linked surfaces. A duplicate
        # overlay here would hide the objects behind the ducts again.
        tray.WorksetId = ident(5)
        self.view.IsTemporaryViewPropertiesModeEnabled = lambda: True
        native = Obj(Id=ident(18), GetCategories=lambda:[ident(51)],
                     GetElementFilter=lambda:Obj(PassesFilter=lambda el: True))
        with patch.object(self.dc.vm_ducts, 'active', return_value=native):
            filtered = self.dc.prepare(self.view, paint)
            self.assertEqual(filtered.count, 1)
            self.assertEqual(filtered.snapshot.links, [])
            self.assertEqual(filtered.snapshot.native_id, 18)
            self.assertEqual(set(filtered.snapshot.host), {8})
        self.view.IsTemporaryViewPropertiesModeEnabled = lambda: False
        self.assertIsNone(filtered.snapshot.restyle(self.view, paint))
        self.assertEqual(self.dc.prepare(self.view, paint).count, 3)


if __name__ == '__main__':
    unittest.main()
