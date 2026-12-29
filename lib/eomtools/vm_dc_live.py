# -*- coding: utf-8 -*-
"""Coalesce Revit transactions until the target view is idle. No model writes."""
try:
    unicode
except NameError:
    unicode = str


UNCHANGED = object()


def chunks(host, previous, touched, combine):
    """Reuse unchanged host draw buffers. A link has a separate, stable batch."""
    result = previous.copy()
    dirty = {key % 16 for key in touched}
    parts = dict((slot, []) for slot in dirty)
    for key, fragment in host.items():
        slot = key % 16
        if slot in dirty:
            parts[slot].append(fragment)
    for slot, members in parts.items():
        if members:
            result[slot] = combine(members)
        else:
            result.pop(slot, None)
    return result


class Watcher(object):
    """Keep cleanup active even when the user turned automatic refresh off."""
    def __init__(self, app, layer, release):
        self.app = app
        self.core = app.Application
        self.layer = layer
        self.release = release
        self.running = False
        self.can_restyle = True
        self.ids = set()
        self.full = False
        self.started = False
        # Keep identical bound functions for subscription and removal.
        self.changed = self.on_changed
        self.idle = self.on_idle
        self.closed = self.on_closed

    def start(self):
        if self.started:
            return
        self.core.DocumentClosed += self.closed
        try:
            self.app.Idling += self.idle
            try:
                if self.layer.auto:
                    self.core.DocumentChanged += self.changed
            except Exception:
                self.app.Idling -= self.idle
                raise
        except Exception:
            self.core.DocumentClosed -= self.closed
            raise
        self.started = True

    def stop(self):
        if self.started:
            self.started = False
            self.can_restyle = False
            try:
                if self.layer.auto:
                    self.core.DocumentChanged -= self.changed
            finally:
                try:
                    self.app.Idling -= self.idle
                finally:
                    self.core.DocumentClosed -= self.closed

    def on_closed(self, sender, args):
        try:
            if self.started and not self.layer.target.IsValidObject:
                self.release(self.layer)
        except Exception as exc:
            self.layer.error = unicode(exc)

    def on_changed(self, sender, args):
        # Never reuse geometry across edits, even after incremental updates.
        self.can_restyle = False
        # Only copy ids here. Resolve their final state on Idling, including undo/redo.
        try:
            v = self.layer.target
            if not self.started or not v.IsValidObject or not v.Document.Equals(args.GetDocument()):
                return
            if not self.full:
                for ids in (args.GetAddedElementIds(), args.GetModifiedElementIds(),
                            args.GetDeletedElementIds()):
                    self.ids.update(i.Value for i in ids)
                if len(self.ids) > 2048:
                    self.full = True
        except Exception:
            self.full = True

    def on_idle(self, sender, args):
        if not self.started or self.running:
            return
        try:
            v = self.layer.target
            if not v.IsValidObject:
                self.release(self.layer)
                return
            if not self.full and not self.ids:
                return
            ui = self.app.ActiveUIDocument
            if (ui is None or not v.Document.Equals(ui.Document) or ui.ActiveView is None
                    or v.Id != ui.ActiveView.Id or ui.Document.IsModifiable):
                return
            self.running = True
            ids, full = self.ids, self.full
            self.ids, self.full = set(), False
            data = self.layer.snapshot
            if full or self.layer.error:
                fresh = data.full(v)
            else:
                fresh = data.update(v, ids)
            if fresh is not UNCHANGED:
                self.layer.snapshot = fresh
                self.layer.error = ''
                try:
                    ui.RefreshActiveView()
                    if self.layer.error:
                        raise RuntimeError(self.layer.error)
                except Exception:
                    self.layer.snapshot = data
                    try:
                        ui.RefreshActiveView()
                    except Exception:
                        pass
                    raise
        except Exception as exc:
            # Preserve the last complete snapshot and rebuild at the next edit.
            self.layer.error = unicode(exc)
        finally:
            self.running = False
