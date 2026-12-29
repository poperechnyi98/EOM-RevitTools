# -*- coding: utf-8 -*-
"""View Manager temporary workset graphics. Adapted from EOM Lab 0.4.0.

Call prepare from Revit API context before editing filters. Registration is
session-only, outside the document transaction. No model writes in this layer.
"""
import ntpath
from copy import copy
from math import hypot

from System import Guid, Int64
from System.Collections.Generic import List
from pyrevit.api import DB, DirectContext3D as dc, ExternalService as es
from pyrevit.revit import dc3dserver

from eomtools import vm_ducts
from eomtools.vm_dc_live import Watcher, UNCHANGED, chunks

try:
    unicode
except NameError:
    unicode = str

SERVER_ID = Guid('f7273211-dc15-4609-8997-04bd47ad7bda')
LAB_ID = Guid('f6154dee-9da7-45f5-8169-a8f2980ec13a')
SERVICE = es.ExternalServices.BuiltInExternalServices.DirectContext3DService


def title(doc):
    name = None
    if doc.IsWorkshared:
        try:
            path = doc.GetWorksharingCentralModelPath()
            if path:
                name = ntpath.basename(DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(path))
        except Exception:
            pass  # Detached models can have no usable central path.
    name = name or ntpath.basename(doc.Title)
    return name[:-4] if name.lower().endswith('.rvt') else name


def palette(doc, sets, paint, styles=None):
    key = title(doc).strip().lower()
    result = {}
    for workset in sets:
        style = paint(key, workset.Name) if callable(paint) else paint.get((key, workset.Name))
        if workset.IsOpen and style is not None:
            (r, g, b), percent = style
            if styles is not None:
                styles[workset.Id.IntegerValue] = (r, g, b, percent)
            alpha = int(percent * 255.0 / 100 + 0.5)
            result[workset.Id.IntegerValue] = (
                DB.ColorWithTransparency(r, g, b, alpha),
                DB.ColorWithTransparency(int(r*.58), int(g*.58), int(b*.58), alpha))
    return result


def service():
    return es.ExternalServiceRegistry.GetService(SERVICE)


def current():
    s = service()
    return s.GetServer(SERVER_ID) if s and s.IsRegisteredServerId(SERVER_ID) else None


def active(view):
    scene = current()
    return scene is not None and scene.matches(view)


def check(view):
    if (view is None or view.IsTemplate or not view.IsValidObject
            or view.ViewType not in (DB.ViewType.FloorPlan, DB.ViewType.EngineeringPlan,
                                     DB.ViewType.ThreeD)
            or getattr(view, 'IsPerspective', False)):
        raise ValueError(u'Для подсветки откройте план этажа или ортогональный 3D-вид.')
    s = service()
    if s is None:
        raise ValueError(u'Служба DirectContext3D недоступна.')
    if s.GetActiveServerIds().Contains(LAB_ID):
        raise ValueError(u'Сначала снимите «Подсветку КНК» в EOM Lab.')


def can_reuse(scene, view):
    if not scene or not scene.auto or scene.error or not scene.matches(view):
        return False
    watcher = scene.watcher
    return (watcher is not None and watcher.started and not watcher.running
            and not watcher.full and not watcher.ids and getattr(watcher, 'can_restyle', False)
            and hasattr(scene.snapshot, 'restyle'))


def prepare(view, paint, auto=True, allow_empty=False, reuse=False):
    check(view)
    paint = paint if callable(paint) else dict(paint)
    scene = current() if reuse and auto else None
    data = scene.snapshot.restyle(view, paint) if can_reuse(scene, view) else None
    if data is None:
        data = Cache(view, paint)
    if not data.count and not allow_empty:
        raise ValueError(u'Нет видимой геометрии выбранных рабочих наборов для подсветки.')
    return Scene(view, data, auto)


def _unregister(s):
    if not s.IsRegisteredServerId(SERVER_ID):
        return
    old = s.GetServer(SERVER_ID)
    if old.watcher is not None:
        old.watcher.stop()
    ids = s.GetActiveServerIds()
    if ids.Contains(SERVER_ID):
        ids.Remove(SERVER_ID)
        s.SetActiveServers(ids)
    s.RemoveServer(SERVER_ID)


def _register(s, uidoc, scene):
    if scene is None:
        return
    s.AddServer(scene)
    ids = s.GetActiveServerIds()
    if not ids.Contains(SERVER_ID):
        ids.Add(SERVER_ID)
        s.SetActiveServers(ids)
    if scene.watcher is None:
        scene.watcher = Watcher(uidoc.Application, scene, _release)
    scene.watcher.start()


def _release(scene):
    if current() is scene:
        remove()
    else:
        scene.watcher.stop()


def restore(uidoc, scene):
    """Also used after an unsuccessful Revit transaction, even across views."""
    previous = current()
    if previous is scene:
        return
    s = service()
    try:
        _unregister(s)
        _register(s, uidoc, scene)
        if uidoc is not None:
            uidoc.RefreshActiveView()
            if scene is not None and scene.error:
                raise RuntimeError(scene.error)
    except Exception as exc:
        try:
            _unregister(s)
            _register(s, uidoc, previous)
            if uidoc is not None:
                uidoc.RefreshActiveView()
        except Exception as rollback:
            raise RuntimeError(u'{0}. Ошибка восстановления подсветки — {1}'.format(
                exc, rollback))
        raise


def remove(uidoc=None):
    restore(uidoc, None)


def show(uidoc, scene):
    if not scene.matches(uidoc.ActiveView):
        raise ValueError(u'Сменился вид. Повторите применение.')
    check(uidoc.ActiveView)
    restore(uidoc, scene)


def buffer(style, rows, faces):
    # PositionColored keeps the chosen RGB in Hidden Line as well as shaded plans.
    bits = dc.VertexFormatBits.PositionColored
    fmt, effect = dc.VertexFormat(bits), dc.EffectInstance(bits)
    count = len(rows)*(3 if faces else 2)
    nf = count*dc.VertexPositionColored.GetSizeInFloats()
    vb, ib = dc.VertexBuffer(nf), dc.IndexBuffer(count)
    vb.Map(nf)
    try:
        ib.Map(count)
        try:
            vs = vb.GetVertexStreamPositionColored()
            ix = ib.GetIndexStreamTriangle() if faces else ib.GetIndexStreamLine()
            for i, (points, color) in enumerate(rows):
                for pt in points:
                    vs.AddVertex(dc.VertexPositionColored(pt, color))
                if faces:
                    ix.AddTriangle(dc.IndexTriangle(i*3,i*3+1,i*3+2))
                else:
                    ix.AddLine(dc.IndexLine(i*2,i*2+1))
        finally:
            ib.Unmap()
    finally:
        vb.Unmap()
    kind = dc.PrimitiveType.TriangleList if faces else dc.PrimitiveType.LineList
    return dc3dserver.Buffer(style,vb,count,ib,count,fmt,effect,kind,0,len(rows))


def append_polygon(self, pts, fill, ink=None, sides=None):
    for p in pts:
        if self.bounds is None:
            self.bounds = DB.Outline(p,p)
        else:
            self.bounds.AddPoint(p)
    for i in range(1,len(pts)-1):
        self.faces.append(((pts[0],pts[i],pts[i+1]),fill))
    if ink is not None:
        for i in (range(len(pts)) if sides is None else sides):
            self.lines.append(((pts[i],pts[(i+1)%len(pts)]),ink))


class Piece(object):
    """CPU primitives and lazily allocated graphics buffers for one batch."""
    def __init__(self):
        self.faces, self.lines = [], []
        self.bounds = None
        self.buffers = {}
        self.passes = {}

    def rows(self, transparent, faces):
        # Split once per immutable batch. A fully transparent edge must not
        # leave an opaque outline or write depth over the original element.
        if faces not in self.passes:
            groups = ([], [])
            for row in (self.faces if faces else self.lines):
                alpha = row[1].GetTransparency()
                if alpha < 255:
                    groups[alpha > 0].append(row)
            self.passes[faces] = groups
        return self.passes[faces][transparent]

    def recolor(self, replacements):
        # Each workset has its own pair of color objects, even for equal RGB.
        # Keep published vertices immutable and discard affected GPU buffers.
        fresh = Piece()
        fresh.bounds = self.bounds
        fresh.faces = [(pts, replacements.get(id(c), c)) for pts, c in self.faces]
        fresh.lines = [(pts, replacements.get(id(c), c)) for pts, c in self.lines]
        return fresh

    def add(self, part):
        if part.bounds is None:
            return
        if self.bounds is None:
            self.bounds = DB.Outline(part.bounds.MinimumPoint, part.bounds.MaximumPoint)
        else:
            self.bounds.AddPoint(part.bounds.MinimumPoint)
            self.bounds.AddPoint(part.bounds.MaximumPoint)
        self.faces.extend(part.faces)
        self.lines.extend(part.lines)

    @classmethod
    def combine(cls, pieces):
        result = cls()
        for part in pieces:
            result.add(part)
        return result

    def polygon(self, pts, fill, ink=None, sides=None):
        append_polygon(self, pts, fill, ink, sides)


class Scene(dc.IDirectContext3DServer):
    def __init__(self, view, data, auto):
        self.target = view
        self.auto = auto
        self.snapshot = data
        self.watcher = None
        self.error = ''

    @property
    def count(self):
        return self.snapshot.count

    @property
    def label(self):
        return u'Подсветка · {0} · элементов — {1}'.format(self.target.Name, self.count)

    def matches(self, view):
        try:
            return (self.target.IsValidObject and view.Id == self.target.Id
                    and self.target.Document.Equals(view.Document))
        except Exception:
            return False

    def CanExecute(self, view):
        return self.matches(view) and self.count > 0

    def GetServerId(self): return SERVER_ID
    def GetServiceId(self): return SERVICE
    def GetName(self): return 'MyRvtTools | View Manager'
    def GetVendorId(self): return 'EOMV'
    def GetDescription(self): return self.label
    def GetApplicationId(self): return ''
    def GetSourceId(self): return ''
    def UsesHandles(self): return False
    def UseInTransparentPass(self, view): return True

    def GetBoundingBox(self, view):
        bounds = self.snapshot.bounds
        if bounds is None:
            return DB.Outline(DB.XYZ.Zero, DB.XYZ.Zero)
        return DB.Outline(bounds.MinimumPoint, bounds.MaximumPoint)

    def RenderScene(self, view, display_style):
        try:
            data = self.snapshot
            if not self.matches(view):
                return
            transparent = dc.DrawContext.IsTransparentPass()
            for faces in (True, False):
                for part in data.parts:
                    rows = part.rows(transparent, faces)
                    # Keep each buffer below the signed 16-bit vertex index limit.
                    for start in range(0, len(rows), 6000):
                        if dc.DrawContext.IsInterrupted():
                            return
                        key = (transparent, faces, start)
                        b = part.buffers.get(key)
                        if b is None or not b.is_valid(display_style):
                            b = buffer(display_style, rows[start:start+6000], faces)
                            part.buffers[key] = b
                        b.flush()
        except Exception as exc:
            self.error = unicode(exc)


def area(points):
    return 0.5 * sum(a[0]*b[1] - b[0]*a[1]
                     for a, b in zip(points, points[1:] + points[:1]))


def strip(a, b, width):
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = hypot(dx, dy)
    if length < 1e-7 or width <= 0:
        return []
    x, y = -dy*width/(2*length), dx*width/(2*length)
    return [(a[0]-x, a[1]-y), (b[0]-x, b[1]-y),
            (b[0]+x, b[1]+y), (a[0]+x, a[1]+y)]


def plane(view):
    vr = view.GetViewRange()
    try:
        # Overhead MEP runs can be well above the cut plane. Keep the 2D
        # overlay inside the top clip. False means no resolvable upper level.
        top = DB.PlanViewPlane.TopClipPlane
        level = view.Document.GetElement(vr.GetLevelId(top))
        if level is None:
            return False
        return level.ProjectElevation + vr.GetOffset(top) - 0.02
    finally:
        vr.Dispose()


def solids(geo):
    if geo is None:
        return
    for g in geo:
        if isinstance(g,DB.GeometryInstance):
            for s in solids(g.GetInstanceGeometry()):
                yield s
        elif isinstance(g,DB.Solid) and g.Faces.Size:
            yield g


def project(scene, element, tr, z, fill, ink, opts):
    loc = element.Location
    if isinstance(loc,DB.LocationCurve) and isinstance(loc.Curve,DB.Line):
        a,b = [tr.OfPoint(loc.Curve.GetEndPoint(j)) for j in (0,1)]
        width = element.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM)
        if width:
            quad = strip((a.X,a.Y),(b.X,b.Y),width.AsDouble())
            if quad:
                scene.polygon([DB.XYZ(x,y,z) for x,y in quad],fill,ink)
                return
    # Fittings and vertical runs: project upper faces in host coordinates.
    for solid in solids(element.get_Geometry(opts)):
        for f in solid.Faces:
            mesh = f.Triangulate()
            for j in range(mesh.NumTriangles):
                tri = mesh.get_Triangle(j)
                xyz = [tr.OfPoint(tri.get_Vertex(k)) for k in (0,1,2)]
                s = area([(p.X,p.Y) for p in xyz])
                if (s if not tr.HasReflection else -s) > 1e-8:
                    if s < 0:
                        xyz.reverse()
                    scene.polygon([DB.XYZ(p.X,p.Y,z) for p in xyz],fill)
                    if len(scene.faces)>60000:
                        raise ValueError(u'Слишком сложная геометрия. Ограничьте область плана.')


def spatial(scene, element, tr, fill, ink, opts):
    # Draw real 3D faces, including vertical runs. A small normal offset
    # avoids a coplanar surface competing with the original in the depth buffer.
    for solid in solids(element.get_Geometry(opts)):
        for f in solid.Faces:
            mesh = f.Triangulate()
            if len(scene.faces) + mesh.NumTriangles > 160000:
                raise ValueError(u'Слишком много граней. Уменьшите границы 3D-вида или выберите меньше файлов.')
            pts = [tr.OfPoint(p) for p in mesh.Vertices]
            for j in range(mesh.NumTriangles):
                tri = mesh.get_Triangle(j)
                a,b,c = [pts[tri.get_Index(k)] for k in (0,1,2)]
                if tr.HasReflection:
                    b,c = c,b
                normal = (b-a).CrossProduct(c-a)
                if normal.IsZeroLength():
                    continue
                shift = normal.Normalize() * .001
                scene.polygon([a+shift,b+shift,c+shift],fill)
        for edge in solid.Edges:
            points = [tr.OfPoint(p) for p in edge.Tessellate()]
            for a,b in zip(points,points[1:]):
                scene.lines.append(((a,b),ink))


def drawable(e, ids_ws):
    return (e is not None and e.WorksetId.IntegerValue in ids_ws and not e.ViewSpecific
            and not isinstance(e, DB.RevitLinkInstance)
            and e.Category is not None and e.Category.CategoryType == DB.CategoryType.Model)


def draw(item, element, tr, index, opts, z, colors):
    fill, ink = colors[element.WorksetId.IntegerValue]
    if z is None:
        spatial(item,element,tr,fill,ink,opts)
    else:
        if z is False:
            box = element.get_BoundingBox(None)
            if box is None:
                return
            z = tr.OfPoint(box.Max).Z + .02
        project(item,element,tr,z-min(index*.0002, .01),fill,ink,opts)
        if len(item.faces) > 60000:
            raise ValueError(u'Слишком много геометрии. Ограничьте область плана.')


def visible_ids(view, link, colors):
    """Use the host view's per-instance visibility for links (Revit 2024)."""
    if link is not None:
        items = DB.FilteredElementCollector(view.Document, view.Id, link.Id)
    else:
        items = DB.FilteredElementCollector(view.Document, view.Id)
    filters = List[DB.ElementFilter]()
    for wid in colors:
        filters.Add(DB.ElementWorksetFilter(DB.WorksetId(wid)))
    filt = filters[0] if filters.Count == 1 else DB.LogicalOrFilter(filters)
    return items.WhereElementIsNotElementType().WherePasses(filt).ToElementIds()


class TrayContext(DB.IModelExportContext):
    """Read the actual displayed rails and rungs. get_Geometry returns a box even at Fine."""
    def __init__(self, jobs, budget):
        self.jobs = jobs
        self.links = set(link for link, eid in jobs if link is not None)
        self.link = self.pending = self.target = None
        self.transforms = [DB.Transform.Identity]
        self.pieces = {}
        self.remaining = budget

    def Start(self): return True
    def Finish(self): pass
    def IsCanceled(self): return self.remaining < 0
    def OnViewBegin(self, node): return DB.RenderNodeAction.Proceed
    def OnViewEnd(self, node): pass

    def OnElementBegin(self, eid):
        key = (self.link, eid.Value)
        if key in self.jobs:
            self.target = key
            if key not in self.pieces:
                self.pieces[key] = Piece()
            return DB.RenderNodeAction.Proceed
        if self.link is None and eid.Value in self.links:
            self.pending = eid.Value
            return DB.RenderNodeAction.Proceed
        return DB.RenderNodeAction.Skip

    def OnElementEnd(self, eid):
        if self.target == (self.link, eid.Value):
            self.target = None
        if self.link is None:
            self.pending = None

    def OnLinkBegin(self, node):
        self.link = self.pending
        return self.OnInstanceBegin(node)

    def OnLinkEnd(self, node):
        self.OnInstanceEnd(node)
        self.link = None

    def OnInstanceBegin(self, node):
        self.transforms.append(self.transforms[-1].Multiply(node.GetTransform()))
        return DB.RenderNodeAction.Proceed

    def OnInstanceEnd(self, node):
        self.transforms.pop()

    def OnPolymesh(self, mesh):
        if self.target is None:
            return
        self.remaining -= mesh.NumberOfFacets
        if self.remaining < 0:
            return
        item = self.pieces[self.target]
        fill, ink = self.jobs[self.target][2:]
        tr = self.transforms[-1]
        points = [tr.OfPoint(p) for p in mesh.GetPoints()]
        mirror = tr.HasReflection
        edges = set()
        for f in mesh.GetFacets():
            i, j, k = f.V1, f.V2, f.V3
            if mirror:
                j, k = k, j
            a, b, c = points[i], points[j], points[k]
            normal = (b-a).CrossProduct(c-a)
            if normal.IsZeroLength():
                continue
            shift = normal.Normalize() * .001
            item.polygon([a+shift, b+shift, c+shift], fill)
            # Only the border of each mesh, never its triangulation diagonals.
            for x, y in ((i,j), (j,k), (k,i)):
                edge = (min(x,y), max(x,y))
                if edge in edges:
                    edges.remove(edge)
                else:
                    edges.add(edge)
        for i, j in edges:
            item.lines.append(((points[i], points[j]), ink))

    def OnFaceBegin(self, node): return DB.RenderNodeAction.Proceed
    def OnFaceEnd(self, node): pass
    def OnPoint(self, node): pass
    def OnLineSegment(self, node): pass
    def OnPolylineSegments(self, node): pass
    def OnPolyline(self, node): return DB.RenderNodeAction.Skip
    def OnCurve(self, node): return DB.RenderNodeAction.Skip
    def OnText(self, node): pass
    def OnRPC(self, node): pass
    def OnLight(self, node): pass
    def OnMaterial(self, node): pass


def tray_pieces(view, jobs, opts, budget):
    if not jobs:
        return
    context = TrayContext(jobs, budget)
    exporter = DB.CustomExporter(view.Document, context)
    exporter.ShouldStopOnError = True
    exporter.IncludeGeometricObjects = False
    try:
        exporter.Export(view)
    finally:
        exporter.Dispose()
    if context.IsCanceled():
        raise ValueError(u'Слишком много граней лотков. Уменьшите область показа.')
    for key, (element, tr, fill, ink) in jobs.items():
        part = context.pieces.get(key)
        if part is None or not part.faces:
            part = Piece()
            spatial(part, element, tr, fill, ink, opts)
        if part.faces:
            yield key, part


class Cache(object):
    """One published snapshot. Keep linked batches separate from editable host blocks."""
    def __init__(self, view, paint):
        self.paint = paint
        self.host = {}
        # A real transparent surface must not have a second colored skin.
        native = None
        if getattr(view, 'IsTemporaryViewPropertiesModeEnabled', lambda: False)():
            native = vm_ducts.active(view)
        self.native_id = native.Id.Value if native else None
        if native:
            native_cats = set(c.Value for c in native.GetCategories())
            native_rule = native.GetElementFilter()
        self.links = []
        self.link_count = 0
        self.local_sets = {}
        self.palettes = {}
        self.dependencies = set([view.Id.Value, view.ViewTemplateId.Value])
        self.dependencies.update(i.Value for i in view.GetFilters())
        if view.ViewTemplateId.Value != -1:
            template = view.Document.GetElement(view.ViewTemplateId)
            if template:
                self.dependencies.update(i.Value for i in template.GetFilters())
        spatial_view = view.ViewType == DB.ViewType.ThreeD
        if not spatial_view and view.GenLevel:
            self.dependencies.add(view.GenLevel.Id.Value)
        self.limit = 160000 if spatial_view else 60000
        opts = DB.Options()
        opts.DetailLevel = DB.ViewDetailLevel.Fine
        z = None if spatial_view else plane(view)
        size = 0
        trays = {}
        # The view-scoped collector excludes hidden and unloaded instances.
        links = DB.FilteredElementCollector(view.Document, view.Id).OfClass(DB.RevitLinkInstance)
        for index, link in enumerate([None] + list(links)):
            if link is None:
                doc = view.Document
            else:
                self.dependencies.update([link.Id.Value, link.GetTypeId().Value])
                doc = link.GetLinkDocument()
            if doc is None or not doc.IsWorkshared:
                continue
            sets = DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset)
            styles = {}
            colors = palette(doc, sets, paint, styles)
            key = link.Id.Value if link is not None else None
            self.palettes[key] = (title(doc), styles, colors)
            if not colors:
                continue
            if link is None:
                self.local_sets = colors
            tr = link.GetTotalTransform() if link is not None else DB.Transform.Identity
            batch = Piece()
            for eid in visible_ids(view, link, colors):
                element = doc.GetElement(eid)
                if not drawable(element, colors):
                    continue
                if (native and link is not None and element.Category.Id.Value in native_cats
                        and native_rule.PassesFilter(element)):
                    continue
                if spatial_view and element.Category.Id.Value == int(DB.BuiltInCategory.OST_CableTray):
                    key = (link.Id.Value if link is not None else None, eid.Value)
                    trays[key] = (element, tr) + colors[element.WorksetId.IntegerValue]
                    if link is None:
                        self.dependencies.add(element.GetTypeId().Value)
                    continue
                item = Piece() if link is None else batch
                before = len(item.faces)
                draw(item, element, tr, index, opts, z, colors)
                if len(item.faces) == before:
                    continue
                size += len(item.faces) - before
                self.check_size(size)
                if link is None:
                    self.host[eid.Value] = item
                    self.dependencies.add(element.GetTypeId().Value)
                else:
                    self.link_count += 1
            if link is not None and batch.faces:
                self.links.append(batch)
        linked_trays = Piece()
        for (link_id, eid), item in tray_pieces(view, trays, opts, self.limit - size):
            if link_id is None:
                self.host[eid] = item
            else:
                linked_trays.add(item)
                self.link_count += 1
        if linked_trays.faces:
            self.links.append(linked_trays)
        self.blocks = chunks(self.host, {}, self.host, Piece.combine)
        self.assemble()

    def check_size(self, size):
        if size > self.limit:
            raise ValueError(u'Слишком много граней. Уменьшите область показа.')

    def assemble(self):
        self.parts = [self.blocks[k] for k in sorted(self.blocks)] + self.links
        self.count = len(self.host) + self.link_count
        self.check_size(sum(len(part.faces) for part in self.parts))
        self.bounds = None
        for part in self.parts:
            if self.bounds is None:
                self.bounds = DB.Outline(part.bounds.MinimumPoint, part.bounds.MaximumPoint)
            else:
                self.bounds.AddPoint(part.bounds.MinimumPoint)
                self.bounds.AddPoint(part.bounds.MaximumPoint)

    def restyle(self, view, paint):
        # Only for a quick RGB/opacity edit on a continuously watched scene.
        # Recheck every instance and workset before sharing any geometry.
        if getattr(view, 'IsTemporaryViewPropertiesModeEnabled', lambda: False)():
            native = vm_ducts.active(view)
            if (native.Id.Value if native else None) != self.native_id:
                return None
        elif self.native_id is not None:
            return None
        palettes = {}
        local, linked = {}, {}
        links = DB.FilteredElementCollector(view.Document, view.Id).OfClass(DB.RevitLinkInstance)
        for link in [None] + list(links):
            doc = link.GetLinkDocument() if link is not None else view.Document
            if doc is None or not doc.IsWorkshared:
                continue
            key = link.Id.Value if link is not None else None
            old = self.palettes.get(key)
            if old is None or title(doc) != old[0]:
                return None
            sets = DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset)
            styles = {}
            colors = palette(doc, sets, paint, styles)
            if set(styles) != set(old[1]):
                return None
            replacements = local if link is None else linked
            for wid, style in styles.items():
                pair = old[2][wid]
                if old[1][wid] == style:
                    colors[wid] = pair
                else:
                    for original, new in zip(pair, colors[wid]):
                        replacements[id(original)] = new
            palettes[key] = (old[0], styles, colors)
        if len(palettes) != len(self.palettes):
            return None
        fresh = copy(self)
        fresh.paint, fresh.palettes = paint, palettes
        if local:
            fresh.local_sets = palettes[None][2]
            fresh.host = dict((k, p.recolor(local)) for k, p in self.host.items())
            fresh.blocks = chunks(fresh.host, {}, fresh.host, Piece.combine)
        if linked:
            fresh.links = [p.recolor(linked) for p in self.links]
        fresh.assemble()
        return fresh

    def full(self, view):
        # Keep the original file/workset pairs while links reload.
        return Cache(view, self.paint)

    def update(self, view, ids):
        if self.dependencies.intersection(ids):
            return self.full(view)
        doc = view.Document
        candidates = {}
        removed = set()
        for key in ids:
            e = doc.GetElement(DB.ElementId(Int64(key)))
            if e is not None:
                if isinstance(e,(DB.RevitLinkInstance,DB.RevitLinkType)):
                    return self.full(view)
                if e.Category and e.Category.Id.Value == int(DB.BuiltInCategory.OST_SectionBox):
                    return self.full(view)
            if key in self.host:
                removed.add(key)
            if self.local_sets and drawable(e,self.local_sets):
                candidates[key] = e
        if not removed and not candidates:
            return UNCHANGED
        host = self.host.copy()
        for key in removed:
            del host[key]
        touched = set(removed)
        if candidates:
            # Recheck visibility only for changed candidates, including moves across the section box.
            probe = List[DB.ElementId]([e.Id for e in candidates.values()])
            visible = DB.FilteredElementCollector(doc,view.Id).WhereElementIsNotElementType()
            hits = visible.WherePasses(DB.ElementIdSetFilter(probe)).ToElementIds()
            opts = DB.Options()
            opts.DetailLevel = DB.ViewDetailLevel.Fine
            z = None if view.ViewType == DB.ViewType.ThreeD else plane(view)
            dependencies = set(self.dependencies)
            trays = {}
            for eid in hits:
                e = candidates[eid.Value]
                if z is None and e.Category.Id.Value == int(DB.BuiltInCategory.OST_CableTray):
                    trays[(None, eid.Value)] = (e, DB.Transform.Identity) + self.local_sets[e.WorksetId.IntegerValue]
                    dependencies.add(e.GetTypeId().Value)
                    continue
                item = Piece()
                draw(item, e, DB.Transform.Identity, 0, opts, z, self.local_sets)
                if item.faces:
                    host[eid.Value] = item
                    touched.add(eid.Value)
                    dependencies.add(e.GetTypeId().Value)
            for (_, key), item in tray_pieces(view, trays, opts, self.limit):
                host[key] = item
                touched.add(key)
        if not touched:
            return UNCHANGED
        blocks = chunks(host,self.blocks,touched,Piece.combine)
        fresh = copy(self)
        fresh.host, fresh.blocks = host, blocks
        if candidates:
            fresh.dependencies = dependencies
        fresh.assemble()
        return fresh
