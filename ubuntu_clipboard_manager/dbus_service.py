"""Session D-Bus service and client helpers for Ubuntu Clipboard Manager."""

from __future__ import annotations

from typing import Callable

from gi.repository import Gio, GLib

DBUS_BUS_NAME = "org.local.UbuntuClipboardManager"
DBUS_OBJECT_PATH = "/org/local/UbuntuClipboardManager"
DBUS_INTERFACE = "org.local.UbuntuClipboardManager"

EXT_DBUS_BUS_NAME = "org.local.UbuntuClipboardManager.Extension"
EXT_DBUS_OBJECT_PATH = "/org/local/UbuntuClipboardManager/Extension"
EXT_DBUS_INTERFACE = "org.local.UbuntuClipboardManager.Extension"

INTROSPECTION_XML = f"""
<node>
  <interface name="{DBUS_INTERFACE}">
    <method name="Toggle"/>
    <method name="ToggleWithToken">
      <arg type="s" name="activation_token" direction="in"/>
    </method>
    <method name="Show"/>
    <method name="ShowWithToken">
      <arg type="s" name="activation_token" direction="in"/>
    </method>
    <method name="Hide"/>
    <method name="Quit"/>
    <method name="Ping">
      <arg type="b" name="ok" direction="out"/>
    </method>
    <method name="SetPaused">
      <arg type="b" name="paused" direction="in"/>
    </method>
    <method name="GetPaused">
      <arg type="b" name="paused" direction="out"/>
    </method>
    <method name="RecordText">
      <arg type="s" name="text" direction="in"/>
      <arg type="s" name="source_app" direction="in"/>
      <arg type="as" name="mime_types" direction="in"/>
    </method>
    <method name="RecordImage">
      <arg type="ay" name="data" direction="in"/>
      <arg type="s" name="mime_type" direction="in"/>
      <arg type="s" name="source_app" direction="in"/>
      <arg type="as" name="mime_types" direction="in"/>
    </method>
    <signal name="StateChanged">
      <arg type="b" name="paused" direction="out"/>
    </signal>
  </interface>
</node>
"""


class ClipboardDBusService:
    """Owns the session D-Bus name and dispatches IPC calls to the daemon."""

    def __init__(
        self,
        on_toggle: Callable[[str | None], None],
        on_show: Callable[[str | None], None],
        on_hide: Callable[[], None],
        on_quit: Callable[[], None],
        on_set_paused: Callable[[bool], None],
        get_paused: Callable[[], bool],
        on_record_text: Callable[[str, str, list[str]], None],
        on_record_image: Callable[[bytes, str, str, list[str]], None],
    ) -> None:
        self._on_toggle = on_toggle
        self._on_show = on_show
        self._on_hide = on_hide
        self._on_quit = on_quit
        self._on_set_paused = on_set_paused
        self._get_paused = get_paused
        self._on_record_text = on_record_text
        self._on_record_image = on_record_image

        self._node_info = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML)
        self._reg_id = 0
        self._owner_id = 0
        self._connection: Gio.DBusConnection | None = None

    def start(self) -> None:
        self._owner_id = Gio.bus_own_name(
            Gio.BusType.SESSION,
            DBUS_BUS_NAME,
            Gio.BusNameOwnerFlags.NONE,
            self._on_bus_acquired,
            None,
            None,
        )

    def stop(self) -> None:
        if self._connection and self._reg_id:
            self._connection.unregister_object(self._reg_id)
            self._reg_id = 0
        if self._owner_id:
            Gio.bus_unown_name(self._owner_id)
            self._owner_id = 0

    def emit_state_changed(self, paused: bool) -> None:
        if not self._connection:
            return
        try:
            self._connection.emit_signal(
                None,
                DBUS_OBJECT_PATH,
                DBUS_INTERFACE,
                "StateChanged",
                GLib.Variant("(b)", (bool(paused),)),
            )
        except GLib.Error:
            pass

    def _on_bus_acquired(self, connection: Gio.DBusConnection, _name: str) -> None:
        self._connection = connection
        iface_info = self._node_info.lookup_interface(DBUS_INTERFACE)
        self._reg_id = connection.register_object(
            DBUS_OBJECT_PATH,
            iface_info,
            self._handle_method_call,
            None,
            None,
        )

    def _handle_method_call(
        self,
        _connection: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        _interface_name: str,
        method_name: str,
        parameters: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        try:
            if method_name == "Toggle":
                self._on_toggle(None)
                invocation.return_value(None)
            elif method_name == "ToggleWithToken":
                (token,) = parameters.unpack()
                self._on_toggle(token or None)
                invocation.return_value(None)
            elif method_name == "Show":
                self._on_show(None)
                invocation.return_value(None)
            elif method_name == "ShowWithToken":
                (token,) = parameters.unpack()
                self._on_show(token or None)
                invocation.return_value(None)
            elif method_name == "Hide":
                self._on_hide()
                invocation.return_value(None)
            elif method_name == "Quit":
                invocation.return_value(None)
                self._on_quit()
            elif method_name == "Ping":
                invocation.return_value(GLib.Variant("(b)", (True,)))
            elif method_name == "SetPaused":
                (paused,) = parameters.unpack()
                self._on_set_paused(bool(paused))
                invocation.return_value(None)
            elif method_name == "GetPaused":
                invocation.return_value(GLib.Variant("(b)", (bool(self._get_paused()),)))
            elif method_name == "RecordText":
                text, source_app, mime_types = parameters.unpack()
                self._on_record_text(text, source_app, list(mime_types))
                invocation.return_value(None)
            elif method_name == "RecordImage":
                raw_bytes = parameters.get_child_value(0).get_data_as_bytes().get_data()
                mime_type = parameters.get_child_value(1).get_string()
                source_app = parameters.get_child_value(2).get_string()
                mime_types = list(parameters.get_child_value(3).unpack())
                self._on_record_image(raw_bytes, mime_type, source_app, mime_types)
                invocation.return_value(None)
            else:
                invocation.return_error_literal(
                    Gio.dbus_error_quark(),
                    Gio.DBusError.UNKNOWN_METHOD,
                    f"Unknown method: {method_name}",
                )
        except Exception as exc:
            invocation.return_error_literal(
                Gio.dbus_error_quark(),
                Gio.DBusError.FAILED,
                str(exc),
            )


def call_daemon_method(
    method_name: str,
    timeout_ms: int = 1200,
    activation_token: str | None = None,
) -> bool:
    """Invoke a method on an already-running daemon over Session D-Bus."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        target_method = method_name
        params: GLib.Variant | None = None
        if activation_token and method_name in ("Toggle", "Show"):
            target_method = f"{method_name}WithToken"
            params = GLib.Variant("(s)", (activation_token,))
        bus.call_sync(
            DBUS_BUS_NAME,
            DBUS_OBJECT_PATH,
            DBUS_INTERFACE,
            target_method,
            params,
            None,
            Gio.DBusCallFlags.NONE,
            timeout_ms,
            None,
        )
        return True
    except GLib.Error:
        if activation_token and method_name in ("Toggle", "Show"):
            return call_daemon_method(method_name, timeout_ms=timeout_ms, activation_token=None)
        return False


def activate_popup_via_extension() -> None:
    """Asynchronously ask the GNOME Shell extension to raise and focus the popup."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call(
            EXT_DBUS_BUS_NAME,
            EXT_DBUS_OBJECT_PATH,
            EXT_DBUS_INTERFACE,
            "ActivatePopup",
            None,
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            400,
            None,
            None,
        )
    except GLib.Error:
        pass


def is_extension_bridge_active(timeout_ms: int = 400) -> bool:
    """Return True if the GNOME Shell companion extension is active on Session D-Bus."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        res = bus.call_sync(
            EXT_DBUS_BUS_NAME,
            EXT_DBUS_OBJECT_PATH,
            EXT_DBUS_INTERFACE,
            "Ping",
            None,
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            timeout_ms,
            None,
        )
        return bool(res.unpack()[0])
    except GLib.Error:
        return False


def set_clipboard_via_extension(
    *, text: str | None = None, image_bytes: bytes | None = None, mime_type: str = "image/png"
) -> bool:
    """Ask the GNOME Shell extension to write to St.Clipboard directly."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        if text is not None:
            bus.call_sync(
                EXT_DBUS_BUS_NAME,
                EXT_DBUS_OBJECT_PATH,
                EXT_DBUS_INTERFACE,
                "SetText",
                GLib.Variant("(s)", (text,)),
                None,
                Gio.DBusCallFlags.NONE,
                1500,
                None,
            )
            return True
        if image_bytes is not None:
            variant = GLib.Variant.new_tuple(
                GLib.Variant.new_from_bytes(
                    GLib.VariantType("ay"), GLib.Bytes.new(image_bytes), True
                ),
                GLib.Variant.new_string(mime_type),
            )
            bus.call_sync(
                EXT_DBUS_BUS_NAME,
                EXT_DBUS_OBJECT_PATH,
                EXT_DBUS_INTERFACE,
                "SetImage",
                variant,
                None,
                Gio.DBusCallFlags.NONE,
                2500,
                None,
            )
            return True
    except GLib.Error:
        return False
    return False
