"""Pure Gio.DBus StatusNotifierItem + DBusMenu tray indicator (no GTK3 required)."""

from __future__ import annotations

from typing import Callable

from gi.repository import Gio, GLib

SNI_OBJECT_PATH = "/StatusNotifierItem"
MENU_OBJECT_PATH = "/StatusNotifierItem/Menu"
SNI_INTERFACE = "org.kde.StatusNotifierItem"
MENU_INTERFACE = "com.canonical.dbusmenu"

SNI_XML = f"""
<node>
  <interface name="{SNI_INTERFACE}">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="ProvideXdgActivationToken">
      <arg name="token" type="s" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="XAyatanaSecondaryActivate">
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <signal name="NewIcon"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
  </interface>
</node>
"""

MENU_XML = f"""
<node>
  <interface name="{MENU_INTERFACE}">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{{sv}}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{{sv}})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u" direction="out"/>
      <arg name="parent" type="i" direction="out"/>
    </signal>
  </interface>
</node>
"""


class TrayIndicator:
    """Top-bar StatusNotifierItem indicator compatible with Ubuntu AppIndicators."""

    def __init__(
        self,
        on_open: Callable[[str | None], None],
        on_toggle_pause: Callable[[], None],
        on_open_prefs: Callable[[str | None], None],
        on_clear_unpinned: Callable[[], None],
        on_quit: Callable[[], None],
        is_paused: Callable[[], bool],
    ) -> None:
        self._on_open = on_open
        self._on_toggle_pause = on_toggle_pause
        self._on_open_prefs = on_open_prefs
        self._on_clear_unpinned = on_clear_unpinned
        self._on_quit = on_quit
        self._is_paused = is_paused

        self._sni_info = Gio.DBusNodeInfo.new_for_xml(SNI_XML)
        self._menu_info = Gio.DBusNodeInfo.new_for_xml(MENU_XML)
        self._conn: Gio.DBusConnection | None = None
        self._owner_id = 0
        self._sni_reg_id = 0
        self._menu_reg_id = 0
        self._watch_id = 0
        self._revision = 1
        self._bus_name = "org.kde.StatusNotifierItem-ubuntu-clipboard-manager"
        self._activation_token: str | None = None

    def start(self) -> None:
        if self._owner_id:
            return
        self._owner_id = Gio.bus_own_name(
            Gio.BusType.SESSION,
            self._bus_name,
            Gio.BusNameOwnerFlags.NONE,
            self._on_bus_acquired,
            None,
            None,
        )
        self._watch_id = Gio.bus_watch_name(
            Gio.BusType.SESSION,
            "org.kde.StatusNotifierWatcher",
            Gio.BusNameWatcherFlags.NONE,
            self._on_watcher_appeared,
            None,
        )

    def stop(self) -> None:
        if self._watch_id:
            Gio.bus_unwatch_name(self._watch_id)
            self._watch_id = 0
        if self._conn:
            if self._sni_reg_id:
                self._conn.unregister_object(self._sni_reg_id)
                self._sni_reg_id = 0
            if self._menu_reg_id:
                self._conn.unregister_object(self._menu_reg_id)
                self._menu_reg_id = 0
        if self._owner_id:
            Gio.bus_unown_name(self._owner_id)
            self._owner_id = 0

    def notify_state_changed(self) -> None:
        """Notify StatusNotifierHost that menu/icon state changed."""
        self._revision += 1
        if not self._conn:
            return
        try:
            self._conn.emit_signal(
                None,
                MENU_OBJECT_PATH,
                MENU_INTERFACE,
                "LayoutUpdated",
                GLib.Variant("(ui)", (self._revision, 0)),
            )
            self._conn.emit_signal(
                None,
                SNI_OBJECT_PATH,
                SNI_INTERFACE,
                "NewIcon",
                None,
            )
        except GLib.Error:
            pass

    def _on_bus_acquired(self, connection: Gio.DBusConnection, _name: str) -> None:
        self._conn = connection
        self._sni_reg_id = connection.register_object(
            SNI_OBJECT_PATH,
            self._sni_info.lookup_interface(SNI_INTERFACE),
            self._on_sni_method,
            self._on_sni_get_prop,
            None,
        )
        self._menu_reg_id = connection.register_object(
            MENU_OBJECT_PATH,
            self._menu_info.lookup_interface(MENU_INTERFACE),
            self._on_menu_method,
            self._on_menu_get_prop,
            None,
        )
        self._register_with_watcher()

    def _on_watcher_appeared(self, _conn: Gio.DBusConnection, _name: str, _owner: str) -> None:
        self._register_with_watcher()

    def _register_with_watcher(self) -> None:
        if not self._conn:
            return
        try:
            self._conn.call(
                "org.kde.StatusNotifierWatcher",
                "/StatusNotifierWatcher",
                "org.kde.StatusNotifierWatcher",
                "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (self._bus_name,)),
                None,
                Gio.DBusCallFlags.NONE,
                1000,
                None,
                None,
            )
        except GLib.Error:
            pass

    def _on_sni_get_prop(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        prop_name: str,
    ) -> GLib.Variant | None:
        icon_name = "media-playback-pause-symbolic" if self._is_paused() else "edit-paste-symbolic"
        mapping = {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", "ubuntu-clipboard-manager"),
            "Title": GLib.Variant("s", "Ubuntu Clipboard Manager"),
            "Status": GLib.Variant("s", "Active"),
            "WindowId": GLib.Variant("i", 0),
            "IconThemePath": GLib.Variant("s", ""),
            "Menu": GLib.Variant("o", MENU_OBJECT_PATH),
            "ItemIsMenu": GLib.Variant("b", False),
            "IconName": GLib.Variant("s", icon_name),
            "IconPixmap": GLib.Variant("a(iiay)", []),
            "OverlayIconName": GLib.Variant("s", ""),
            "OverlayIconPixmap": GLib.Variant("a(iiay)", []),
            "AttentionIconName": GLib.Variant("s", ""),
            "AttentionIconPixmap": GLib.Variant("a(iiay)", []),
            "AttentionMovieName": GLib.Variant("s", ""),
        }
        return mapping.get(prop_name)

    def _on_sni_method(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        method_name: str,
        params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method_name == "ProvideXdgActivationToken":
            (token,) = params.unpack()
            self._activation_token = str(token) if token else None
        elif method_name in ("Activate", "SecondaryActivate", "XAyatanaSecondaryActivate"):
            token = self._activation_token
            self._activation_token = None
            self._on_open(token)
        invocation.return_value(None)

    def _menu_items_spec(self) -> list[tuple[int, dict[str, GLib.Variant]]]:
        pause_label = "Resume Monitoring" if self._is_paused() else "Pause Monitoring"
        return [
            (1, {"label": GLib.Variant("s", "Open Clipboard History"), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)}),
            (2, {"label": GLib.Variant("s", pause_label), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)}),
            (3, {"type": GLib.Variant("s", "separator"), "visible": GLib.Variant("b", True)}),
            (4, {"label": GLib.Variant("s", "Preferences…"), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)}),
            (5, {"label": GLib.Variant("s", "Clear Unpinned History"), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)}),
            (6, {"type": GLib.Variant("s", "separator"), "visible": GLib.Variant("b", True)}),
            (7, {"label": GLib.Variant("s", "Quit"), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)}),
        ]

    def _build_layout_variant(self, parent_id: int) -> GLib.Variant:
        if parent_id != 0:
            for item_id, props in self._menu_items_spec():
                if item_id == parent_id:
                    return GLib.Variant("(ia{sv}av)", (item_id, props, []))
            return GLib.Variant("(ia{sv}av)", (parent_id, {}, []))

        children = [
            GLib.Variant("(ia{sv}av)", (item_id, props, []))
            for item_id, props in self._menu_items_spec()
        ]
        return GLib.Variant(
            "(ia{sv}av)",
            (0, {"children-display": GLib.Variant("s", "submenu")}, children),
        )

    def _on_menu_get_prop(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        prop_name: str,
    ) -> GLib.Variant | None:
        mapping = {
            "Version": GLib.Variant("u", 3),
            "TextDirection": GLib.Variant("s", "ltr"),
            "Status": GLib.Variant("s", "normal"),
            "IconThemePath": GLib.Variant("as", []),
        }
        return mapping.get(prop_name)

    def _on_menu_method(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        method_name: str,
        params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        try:
            if method_name == "GetLayout":
                parent_id, _depth, _props = params.unpack()
                layout = self._build_layout_variant(parent_id)
                invocation.return_value(
                    GLib.Variant.new_tuple(GLib.Variant.new_uint32(self._revision), layout)
                )
                return
            if method_name == "GetGroupProperties":
                ids, _props = params.unpack()
                spec = dict(self._menu_items_spec())
                res = [(i, spec.get(i, {})) for i in ids]
                invocation.return_value(GLib.Variant("(a(ia{sv}))", (res,)))
                return
            if method_name == "GetProperty":
                item_id, prop_name = params.unpack()
                spec = dict(self._menu_items_spec())
                val = spec.get(item_id, {}).get(prop_name, GLib.Variant("s", ""))
                invocation.return_value(GLib.Variant("(v)", (val,)))
                return
            if method_name == "AboutToShow":
                invocation.return_value(GLib.Variant("(b)", (True,)))
                return
            if method_name == "AboutToShowGroup":
                ids, = params.unpack()
                invocation.return_value(GLib.Variant("(aiai)", (list(ids), [])))
                return
            if method_name == "Event":
                item_id, event_id, _data, _ts = params.unpack()
                if event_id == "clicked":
                    self._dispatch_menu_click(item_id)
                invocation.return_value(None)
                return
            if method_name == "EventGroup":
                (events,) = params.unpack()
                for item_id, event_id, _data, _ts in events:
                    if event_id == "clicked":
                        self._dispatch_menu_click(item_id)
                invocation.return_value(GLib.Variant("(ai)", ([],)))
                return
            invocation.return_value(None)
        except Exception as exc:
            invocation.return_error_literal(
                Gio.dbus_error_quark(),
                Gio.DBusError.FAILED,
                str(exc),
            )

    def _dispatch_menu_click(self, item_id: int) -> None:
        if item_id == 1:
            token = self._activation_token
            self._activation_token = None
            self._on_open(token)
        elif item_id == 2:
            self._on_toggle_pause()
        elif item_id == 4:
            token = self._activation_token
            self._activation_token = None
            self._on_open_prefs(token)
        elif item_id == 5:
            self._on_clear_unpinned()
        elif item_id == 7:
            self._on_quit()
