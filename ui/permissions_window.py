"""Compact keyboard-permission status with help only where it is needed."""

import logging
import math
import sys

import objc
from Cocoa import (
    NSApplicationActivateIgnoringOtherApps,
    NSApplicationDidBecomeActiveNotification,
    NSBackingStoreBuffered,
    NSBox,
    NSBoxSeparator,
    NSBundle,
    NSButton,
    NSColor,
    NSFont,
    NSLineBreakByWordWrapping,
    NSMakeRect,
    NSMakeSize,
    NSObject,
    NSNotificationCenter,
    NSProcessInfo,
    NSRunningApplication,
    NSTextAlignmentCenter,
    NSTextField,
    NSStringDrawingUsesLineFragmentOrigin,
    NSStringDrawingUsesFontLeading,
    NSURL,
    NSWindow,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskTitled,
    NSWorkspace,
)


logger = logging.getLogger(__name__)

SETTINGS_LINKS = {
    "input_monitoring": "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
}


def control_permission_label(major_version=None):
    """Use the permission name displayed by this version of macOS."""
    if major_version is None:
        version = NSProcessInfo.processInfo().operatingSystemVersion()
        major_version = getattr(version, "majorVersion", None)
        if major_version is None:
            major_version = version[0]
    return "Device Control and Data Access" if major_version >= 27 else "Accessibility"


def running_application_path():
    """Return the actual app bundle, without misidentifying source-run Python."""
    if not getattr(sys, "frozen", False):
        return None
    path = str(NSBundle.mainBundle().bundlePath() or "")
    return path if path.lower().endswith(".app") else None


def permission_rows(report, app_path):
    """Keep verified readiness, individual grants, and inconclusive checks distinct."""
    ready = bool(report.keyboard_access)
    uncertain = report.reason in {"check_failed", "verification_unavailable"}
    reconnect = (not ready and not uncertain
                 and report.input_monitoring is True and report.accessibility is True)
    repair = (
        "Remove LangSwitcher (−) if listed, then add it (+) and enable it."
        if app_path else
        "Open the built LangSwitcher.app, then check its permissions."
    )
    rows = []
    for value in (report.input_monitoring, report.accessibility):
        if ready:
            # Effective event access can work without a separate preflight grant.
            rows.append(("✓ Allowed", "allowed", "") if value is True else
                        ("— Not needed", "unknown", ""))
        elif uncertain:
            rows.append(("— Not confirmed", "unknown", "Click Check Again, or quit and reopen LangSwitcher."))
        elif value is False or reconnect:
            rows.append(("× To be fixed", "denied", repair))
        elif value is True:
            rows.append(("✓ Allowed", "allowed", ""))
        else:
            rows.append(("— Not confirmed", "unknown", "Click Check Again."))
    return tuple(rows)


def open_permission_settings(pane):
    """Open the requested system pane; never grant or reset a permission."""
    url = NSURL.URLWithString_(SETTINGS_LINKS[pane])
    return bool(NSWorkspace.sharedWorkspace().openURL_(url))


class KeyboardAccessWindow(NSObject):
    """Two permission rows, with a short instruction under a row needing help."""

    def initWithReport_(self, report):
        self = objc.super(KeyboardAccessWindow, self).init()
        if not self:
            return None
        self.on_retry = None
        self.report = report
        self._control_label = control_permission_label()
        self._app_path = running_application_path()
        self._recheck_on_return = False
        self._notification_center = None
        self.win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 620, 230),
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable,
            NSBackingStoreBuffered,
            False,
        )
        self.win.setTitle_("macOS Keyboard Permissions")
        self.win.setReleasedWhenClosed_(False)
        self.win.setDelegate_(self)
        content = self.win.contentView()
        self._title_field = self._text(content, 18, bold=True)
        self._permission_labels = [
            self._text(content, 13, "Input Monitoring"),
            self._text(content, 13, self._control_label),
        ]
        self._permission_statuses = [self._text(content, 12) for _ in range(2)]
        for field in (*self._permission_labels, *self._permission_statuses):
            field.setUsesSingleLineMode_(True)
            field.setMaximumNumberOfLines_(1)
        self._settings_buttons = [
            self._button(content, "Open Settings", "openInputMonitoring:"),
            self._button(content, "Open Settings", "openControlSettings:"),
        ]
        for button, label in zip(self._settings_buttons, ("Input Monitoring", self._control_label)):
            button.setAccessibilityLabel_(f"Open {label} settings")
            if self._app_path:
                button.setToolTip_(f"Add this copy: {self._app_path}")
        self._row_hints = [self._text(content, 11) for _ in range(2)]
        for field in self._row_hints:
            field.setTextColor_(NSColor.secondaryLabelColor())
            field.setAlignment_(NSTextAlignmentCenter)
        self._row_separator = NSBox.alloc().initWithFrame_(NSMakeRect(0, 0, 572, 1))
        self._row_separator.setBoxType_(NSBoxSeparator)
        content.addSubview_(self._row_separator)
        self._footer_field = self._text(content, 12)
        self._footer_field.setTextColor_(NSColor.secondaryLabelColor())
        self._retry_button = self._button(content, "Check Again", "retry:")
        self._retry_button.setKeyEquivalent_("\r")
        self._close_button = self._button(content, "Close", "close:")
        self._close_button.setKeyEquivalent_("\x1b")
        self.set_report(report)
        self.win.center()
        return self

    @objc.python_method
    def _text(self, content, size, value="", bold=False):
        field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 572, 22))
        field.setEditable_(False)
        field.setSelectable_(False)
        field.setBezeled_(False)
        field.setDrawsBackground_(False)
        field.setUsesSingleLineMode_(False)
        field.setMaximumNumberOfLines_(0)
        field.cell().setWraps_(True)
        field.cell().setScrollable_(False)
        field.cell().setLineBreakMode_(NSLineBreakByWordWrapping)
        field.setFont_(NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
        field.setStringValue_(value)
        content.addSubview_(field)
        return field

    @objc.python_method
    def _button(self, content, title, action):
        button = NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, 112, 32))
        button.setTitle_(title)
        button.setBezelStyle_(1)
        button.setTarget_(self)
        button.setAction_(action)
        content.addSubview_(button)
        return button

    @objc.python_method
    def set_report(self, report):
        self.report = report
        ready = bool(report.keyboard_access)
        self._title_field.setStringValue_("✓ Keyboard access is ready" if ready else "! Keyboard access needs attention")
        self._title_field.setTextColor_(NSColor.systemGreenColor() if ready else NSColor.systemOrangeColor())
        for field, hint, (label, tone, instruction) in zip(
                self._permission_statuses, self._row_hints, permission_rows(report, self._app_path)):
            field.setStringValue_(label)
            field.setTextColor_({"allowed": NSColor.systemGreenColor(),
                                 "denied": NSColor.systemOrangeColor(),
                                 "unknown": NSColor.secondaryLabelColor()}[tone])
            hint.setStringValue_(instruction)
        self._footer_field.setStringValue_("")
        self._layout()

    @objc.python_method
    def _text_height(self, field, width):
        bounds = field.attributedStringValue().boundingRectWithSize_options_(
            NSMakeSize(width, 10000),
            NSStringDrawingUsesLineFragmentOrigin | NSStringDrawingUsesFontLeading,
        )
        return max(20, math.ceil(bounds.size.height) + 6)

    @objc.python_method
    def _layout(self):
        """Keep the ready window compact; grow only for visible row instructions."""
        placements = []
        def place(view, x, top, width, height):
            placements.append((view, x, top, width, height))
        place(self._title_field, 24, 20, 572, 28)
        top = 66
        for index, (label, status, button, hint) in enumerate(zip(
                self._permission_labels, self._permission_statuses, self._settings_buttons, self._row_hints)):
            place(label, 24, top + 6, 264, 22)
            place(status, 296, top + 6, 172, 22)
            place(button, 484, top, 112, 32)
            top += 38
            show_hint = bool(hint.stringValue())
            hint.setHidden_(not show_hint)
            if show_hint:
                height = self._text_height(hint, 572)
                place(hint, 24, top, 572, height)
                top += height + 10
            if index == 0:
                place(self._row_separator, 24, top, 572, 1)
                top += 6
        error = bool(self._footer_field.stringValue())
        self._footer_field.setHidden_(not error)
        if error:
            height = self._text_height(self._footer_field, 572)
            place(self._footer_field, 24, top + 4, 572, height)
            top += height + 12
        footer_top = max(176, top + 12)
        place(self._retry_button, 386, footer_top, 112, 32)
        place(self._close_button, 508, footer_top, 88, 32)
        height = footer_top + 54
        old = self.win.frame()
        self.win.setContentSize_(NSMakeSize(620, height))
        current = self.win.frame()
        self.win.setFrameOrigin_((old.origin.x, old.origin.y + old.size.height - current.size.height))
        for view, x, top, width, item_height in placements:
            view.setFrame_(NSMakeRect(x, height - top - item_height, width, item_height))

    @objc.python_method
    def _show_error(self, message):
        self._footer_field.setStringValue_(message)
        self._layout()

    def openInputMonitoring_(self, _sender):
        self._open_settings("input_monitoring")

    def openControlSettings_(self, _sender):
        self._open_settings("accessibility")

    @objc.python_method
    def _open_settings(self, pane):
        self._recheck_on_return = True
        try:
            opened = open_permission_settings(pane)
        except Exception:
            logger.exception("Could not open the keyboard permission settings")
            opened = False
        if not opened:
            self._recheck_on_return = False
            self._show_error("Open Privacy & Security in System Settings.")

    def retry_(self, _sender):
        self._recheck_on_return = False
        self._retry_button.setEnabled_(False)
        try:
            if self.on_retry is None:
                raise RuntimeError("Keyboard access retry callback is not available")
            self.set_report(self.on_retry())
        except Exception:
            logger.exception("Could not refresh keyboard access status")
            self._show_error("Quit and reopen LangSwitcher, then check again.")
        finally:
            self._retry_button.setEnabled_(True)

    def applicationBecameActive_(self, _notification):
        if self._recheck_on_return and self.win.isVisible():
            self.retry_(None)

    def windowWillClose_(self, _notification):
        self._recheck_on_return = False

    def close_(self, _sender):
        self._recheck_on_return = False
        self.win.orderOut_(None)

    @objc.python_method
    def dispose(self):
        self.close_(None)
        if self._notification_center is not None:
            self._notification_center.removeObserver_name_object_(
                self, NSApplicationDidBecomeActiveNotification, None,
            )
            self._notification_center = None
        self.on_retry = None

    def show(self):
        if self._notification_center is None:
            center = NSNotificationCenter.defaultCenter()
            center.addObserver_selector_name_object_(
                self, "applicationBecameActive:", NSApplicationDidBecomeActiveNotification, None,
            )
            self._notification_center = center
        NSRunningApplication.currentApplication().activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        self.win.makeKeyAndOrderFront_(None)
