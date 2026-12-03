import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const DAEMON_BUS_NAME = 'org.local.UbuntuClipboardManager';
const DAEMON_OBJECT_PATH = '/org/local/UbuntuClipboardManager';
const DAEMON_INTERFACE = 'org.local.UbuntuClipboardManager';

const EXT_BUS_NAME = 'org.local.UbuntuClipboardManager.Extension';
const EXT_OBJECT_PATH = '/org/local/UbuntuClipboardManager/Extension';
const EXT_INTERFACE_XML = `
<node>
  <interface name="org.local.UbuntuClipboardManager.Extension">
    <method name="Ping">
      <arg type="b" name="ok" direction="out"/>
    </method>
    <method name="SetText">
      <arg type="s" name="text" direction="in"/>
    </method>
    <method name="SetImage">
      <arg type="ay" name="data" direction="in"/>
      <arg type="s" name="mime_type" direction="in"/>
    </method>
    <method name="ActivatePopup">
      <arg type="b" name="activated" direction="out"/>
    </method>
  </interface>
</node>`;

const IMAGE_MIMES = ['image/png', 'image/jpeg', 'image/webp', 'image/bmp'];
const TEXT_MIMES = ['text/plain;charset=utf-8', 'text/plain', 'UTF8_STRING', 'STRING', 'TEXT'];
const MAX_IMAGE_BYTES = 10 * 1024 * 1024;
const MAX_TEXT_CHARS = 1024 * 1024;

export default class UbuntuClipboardExtension extends Extension {
    enable() {
        this._selection = global.display.get_selection();
        this._clipboard = St.Clipboard.get_default();
        this._cancellable = new Gio.Cancellable();
        this._pendingTimerId = 0;
        this._pendingActivateUntil = 0;
        this._windowCreatedId = 0;
        this._dbusImpl = null;
        this._ownerId = 0;

        this._windowCreatedId = global.display.connect('window-created', (_display, win) => {
            if (GLib.get_monotonic_time() <= this._pendingActivateUntil && this._isPopupWindow(win)) {
                this._pendingActivateUntil = 0;
                GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                    this._activateMetaWindow(win);
                    return GLib.SOURCE_REMOVE;
                });
            }
        });

        this._selectionHandlerId = this._selection.connect(
            'owner-changed',
            (_selection, selectionType, _selectionSource) => {
                if (selectionType !== Meta.SelectionType.SELECTION_CLIPBOARD)
                    return;
                this._scheduleCapture();
            }
        );

        this._ownerId = Gio.bus_own_name(
            Gio.BusType.SESSION,
            EXT_BUS_NAME,
            Gio.BusNameOwnerFlags.NONE,
            (connection, _name) => {
                this._dbusImpl = Gio.DBusExportedObject.wrapJSObject(EXT_INTERFACE_XML, this);
                this._dbusImpl.export(connection, EXT_OBJECT_PATH);
            },
            null,
            null
        );
    }

    disable() {
        if (this._pendingTimerId) {
            GLib.source_remove(this._pendingTimerId);
            this._pendingTimerId = 0;
        }
        this._pendingActivateUntil = 0;
        if (this._windowCreatedId) {
            global.display.disconnect(this._windowCreatedId);
            this._windowCreatedId = 0;
        }
        if (this._cancellable) {
            this._cancellable.cancel();
            this._cancellable = null;
        }
        if (this._selection && this._selectionHandlerId) {
            this._selection.disconnect(this._selectionHandlerId);
            this._selectionHandlerId = 0;
        }
        if (this._dbusImpl) {
            this._dbusImpl.unexport();
            this._dbusImpl = null;
        }
        if (this._ownerId) {
            Gio.bus_unown_name(this._ownerId);
            this._ownerId = 0;
        }
        this._selection = null;
        this._clipboard = null;
    }

    Ping() {
        return true;
    }

    SetText(text) {
        if (this._clipboard && typeof text === 'string')
            this._clipboard.set_text(St.ClipboardType.CLIPBOARD, text);
    }

    SetImage(dataBytes, mimeType) {
        if (!this._clipboard || !dataBytes)
            return;
        const bytes = dataBytes instanceof Uint8Array
            ? GLib.Bytes.new(dataBytes)
            : GLib.Bytes.new(Uint8Array.from(dataBytes));
        this._clipboard.set_content(
            St.ClipboardType.CLIPBOARD,
            mimeType || 'image/png',
            bytes
        );
    }

    ActivatePopup() {
        const win = this._findPopupWindow();
        if (win) {
            this._pendingActivateUntil = 0;
            this._activateMetaWindow(win);
            return true;
        }
        // Surface may still be committing on Wayland; activate on window-created within 1s
        this._pendingActivateUntil = GLib.get_monotonic_time() + 1000000;
        return false;
    }

    _isPopupWindow(win) {
        if (!win)
            return false;
        const appId = (win.get_gtk_application_id() || '').toLowerCase();
        const wmClass = (win.get_wm_class() || '').toLowerCase();
        return appId === 'org.local.ubuntuclipboardmanager' ||
            wmClass === 'ubuntu-clipboard-manager';
    }

    _findPopupWindow() {
        let fallback = null;
        for (const actor of global.get_window_actors()) {
            const win = actor.meta_window;
            if (!this._isPopupWindow(win))
                continue;
            if (win.get_title() === 'Clipboard')
                return win;
            fallback = win;
        }
        return fallback;
    }

    _activateMetaWindow(win) {
        if (!win)
            return;
        try {
            const activeWs = global.workspace_manager.get_active_workspace();
            const winWs = win.get_workspace();
            if (activeWs && winWs && winWs !== activeWs)
                win.change_workspace(activeWs);
            if (win.minimized)
                win.unminimize();
            Main.activateWindow(win, global.get_current_time());
        } catch (_e) {
            // Ignore transient window destruction errors
        }
    }

    _getFocusedAppName() {
        try {
            const win = global.display.get_focus_window();
            if (!win)
                return '';
            return win.get_wm_class() || win.get_gtk_application_id() || '';
        } catch (_e) {
            return '';
        }
    }

    _scheduleCapture() {
        if (this._pendingTimerId)
            GLib.source_remove(this._pendingTimerId);

        // Small debounce so rapid multi-mime selection updates settle
        this._pendingTimerId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 80, () => {
            this._pendingTimerId = 0;
            this._captureClipboard();
            return GLib.SOURCE_REMOVE;
        });
    }

    _captureClipboard() {
        if (!this._selection || !this._clipboard)
            return;

        let mimeTypes = [];
        try {
            mimeTypes = this._selection.get_mimetypes(Meta.SelectionType.SELECTION_CLIPBOARD) || [];
        } catch (_e) {
            return;
        }
        if (mimeTypes.length === 0)
            return;

        const lowerMimes = mimeTypes.map(m => m.toLowerCase());
        if (lowerMimes.includes('x-kde-passwordmanagerhint'))
            return;

        const sourceApp = this._getFocusedAppName();

        const imageMime = IMAGE_MIMES.find(m => mimeTypes.includes(m));
        if (imageMime) {
            this._captureImage(imageMime, sourceApp, mimeTypes);
            return;
        }

        const hasText = TEXT_MIMES.some(m => mimeTypes.includes(m)) ||
            lowerMimes.some(m => m.startsWith('text/plain'));
        if (hasText) {
            this._clipboard.get_text(St.ClipboardType.CLIPBOARD, (_cb, text) => {
                if (!text || !text.trim())
                    return;
                const payload = text.length > MAX_TEXT_CHARS
                    ? text.slice(0, MAX_TEXT_CHARS)
                    : text;
                this._callDaemon('RecordText', new GLib.Variant('(ssas)', [
                    payload,
                    sourceApp,
                    mimeTypes,
                ]));
            });
        }
    }

    _captureImage(mimeType, sourceApp, mimeTypes) {
        const outStream = Gio.MemoryOutputStream.new_resizable();
        this._selection.transfer_async(
            Meta.SelectionType.SELECTION_CLIPBOARD,
            mimeType,
            MAX_IMAGE_BYTES + 1,
            outStream,
            this._cancellable,
            (selection, res) => {
                try {
                    const ok = selection.transfer_finish(res);
                    outStream.close(null);
                    if (!ok)
                        return;
                    const gbytes = outStream.steal_as_bytes();
                    const size = gbytes.get_size();
                    if (size <= 0 || size > MAX_IMAGE_BYTES)
                        return;
                    const param = GLib.Variant.new_tuple([
                        GLib.Variant.new_from_bytes(new GLib.VariantType('ay'), gbytes, true),
                        GLib.Variant.new_string(mimeType),
                        GLib.Variant.new_string(sourceApp),
                        GLib.Variant.new_strv(mimeTypes),
                    ]);
                    this._callDaemon('RecordImage', param);
                } catch (_e) {
                    // Ignore cancelled or transient selection errors
                }
            }
        );
    }

    _callDaemon(methodName, parameters) {
        Gio.DBus.session.call(
            DAEMON_BUS_NAME,
            DAEMON_OBJECT_PATH,
            DAEMON_INTERFACE,
            methodName,
            parameters,
            null,
            Gio.DBusCallFlags.NONE,
            1500,
            null,
            null
        );
    }
}
