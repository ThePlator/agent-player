// Vesper Windows: lets Vesper list windows and bring one to the front.
//
// On Wayland no app can see or raise another app's windows; GNOME Shell can. This extension offers
// exactly two calls on the session bus (org.agentplayer.VesperWindows): List, and Activate one window.
// It can't close, move or read the contents of any window.

import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const BUS_NAME = 'org.agentplayer.VesperWindows';
const OBJECT_PATH = '/org/agentplayer/VesperWindows';
const IFACE = `
<node>
  <interface name="org.agentplayer.VesperWindows">
    <method name="List">
      <arg type="s" direction="out" name="json"/>
    </method>
    <method name="Activate">
      <arg type="u" direction="in" name="id"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
  </interface>
</node>`;

const SHOWN = [Meta.WindowType.NORMAL, Meta.WindowType.DIALOG, Meta.WindowType.MODAL_DIALOG, Meta.WindowType.UTILITY];

function windows() {
    // Bottom to top: the last one is on top.
    const all = global.get_window_actors().map(actor => actor.meta_window).filter(w => w && SHOWN.includes(w.get_window_type()));
    return global.display.sort_windows_by_stacking(all);
}

class Service {
    List() {
        const tracker = Shell.WindowTracker.get_default();
        const focus = global.display.focus_window;
        const active = global.workspace_manager.get_active_workspace_index();
        const list = windows().map((w, stack) => {
            const r = w.get_frame_rect();
            const app = tracker.get_window_app(w);
            const ws = w.get_workspace();
            return {
                id: w.get_id(), title: w.get_title() || '', app: app ? app.get_name() : (w.get_wm_class() || ''),
                app_id: app ? (app.get_id() || '') : '', wm_class: w.get_wm_class() || '', pid: w.get_pid(),
                x: r.x, y: r.y, width: r.width, height: r.height, monitor: w.get_monitor(),
                workspace: ws ? ws.index() : -1, on_active_workspace: ws ? ws.index() === active || w.is_on_all_workspaces() : true,
                focused: w === focus, minimized: w.minimized, skip_taskbar: w.skip_taskbar, stack,
            };
        });
        const monitors = [];
        for (let i = 0; i < global.display.get_n_monitors(); i++) {
            const g = global.display.get_monitor_geometry(i);
            monitors.push({x: g.x, y: g.y, width: g.width, height: g.height, scale: global.display.get_monitor_scale(i)});
        }
        return JSON.stringify({windows: list, monitors});
    }

    Activate(id) {
        const w = windows().find(win => win.get_id() === id);
        if (!w)
            return false;
        Main.activateWindow(w); // switches workspace and unminimizes as needed
        return true;
    }
}

export default class VesperWindows extends Extension {
    enable() {
        this._service = new Service();
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE, this._service);
        this._dbus.export(Gio.DBus.session, OBJECT_PATH);
        this._name = Gio.bus_own_name_on_connection(Gio.DBus.session, BUS_NAME, Gio.BusNameOwnerFlags.NONE, null, null);
    }

    disable() {
        this._dbus?.unexport();
        this._dbus = null;
        if (this._name)
            Gio.bus_unown_name(this._name);
        this._name = 0;
        this._service = null;
    }
}
