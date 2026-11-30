"""Native guidance for repairing keyboard access without changing permissions."""

import logging
import math
import sys

import objc
from Cocoa import (
    NSApplicationActivateIgnoringOtherApps,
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
    NSProcessInfo,
    NSRunningApplication,
    NSTextField,
    NSTextAlignmentLeft,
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
        # PyObjC may expose NSOperatingSystemVersion as a named struct or as a
        # plain tuple, depending on the bundled bridge/runtime combination.
        major_version = getattr(version, "majorVersion", None)
        if major_version is None:
            major_version = version[0]
    return "Device Control and Data Access" if major_version >= 27 else "Accessibility"


def running_application_path():
    """Return the actual app bundle, without misidentifying a source-run Python."""
    if not getattr(sys, "frozen", False):
        return None
    path = str(NSBundle.mainBundle().bundlePath() or "")
    return path if path.lower().endswith(".app") else None


def permission_status(value):
    if value is True:
        return "Allowed"
    if value is False:
        return "Not allowed"
    return "Not confirmed"


def window_copy(report, app_path, control_label):
    """Build user guidance independently of Cocoa controls and diagnostic masks."""
    ready = bool(report.keyboard_access)
    if app_path:
        location = app_path
        recovery = (
            f"1. Open Input Monitoring and {control_label} using the buttons above.\n\n"
            "2. In each list, select LangSwitcher and click the minus (−) button to remove its entry. "
            "If no entry is listed, continue to the next step.\n\n"
            "3. In each list, click the plus (+) button, add the exact running app shown above, "
            "and turn its switch on.\n\n"
            "4. Quit LangSwitcher from its menu bar menu, then reopen that same app."
        )
    else:
        location = "Source mode (Python): no packaged LangSwitcher.app is running."
        recovery = (
            "1. Quit this source or test copy of LangSwitcher.\n\n"
            "2. Open the built LangSwitcher.app you intend to use, then open macOS Keyboard Permissions from its menu.\n\n"
            f"3. In Input Monitoring and {control_label}, remove any old LangSwitcher entry, "
            "add the exact app shown by that copy, and turn it on.\n\n"
            "4. Quit and reopen that app. Permission granted to Terminal or Python may not apply to the app."
        )
    explanations = {
        "tap_missing": "LangSwitcher could not connect to keyboard input.",
        "keyboard_events_filtered": "macOS connected LangSwitcher without allowing keyboard input.",
        "tap_disabled": "macOS paused LangSwitcher's keyboard connection.",
        "verification_unavailable": "LangSwitcher could not verify its keyboard connection.",
        "check_failed": "LangSwitcher could not finish checking keyboard access.",
    }
    problem = explanations.get(
        report.reason, "LangSwitcher could not confirm keyboard access."
    )
    summary = problem + " Automatic switching is unavailable. Use the steps below to reconnect it."
    if (report.reason == "keyboard_events_filtered"
            and report.accessibility is True and report.input_monitoring is True):
        summary = (
            "macOS may still be using an approval from an older app version, even when both switches are on. "
            "Automatic switching is unavailable. Remove and re-add this copy using the steps below."
        )
    steps_title = "Reconnect keyboard access"
    if report.reason == "check_failed":
        summary = "LangSwitcher could not finish checking keyboard access. Quit and reopen it, then check again."
        steps_title = "Try the check again"
        recovery = (
            "1. Quit LangSwitcher from its menu bar menu, then reopen the same copy.\n\n"
            "2. If the check still fails, open Settings → Advanced → Diagnostics → Open Debug Log to see why it could not finish.\n\n"
            "3. Keep your existing permission settings. An incomplete check does not mean permissions need to be reset."
        )
    input_status = permission_status(report.input_monitoring)
    if ready and report.input_monitoring is False:
        # Accessibility can cover listening without a separate grant. The
        # effective event-tap check, rather than this preflight, decides readiness.
        input_status = "Not granted separately; keyboard access is working"
    return {
        "title": "Keyboard access is ready" if ready else "Keyboard access needs attention",
        "summary": (
            "LangSwitcher can receive keyboard input. No permission setup is needed."
            if ready else
            summary
        ),
        "statuses": (
            f"Input Monitoring: {input_status}\n"
            f"{control_label}: {permission_status(report.accessibility)}"
        ),
        "location": location,
        "steps_title": "You are ready to type" if ready else steps_title,
        "steps": (
            "Close this window and use LangSwitcher normally.\n\n"
            "If an update stops responding to typing, reopen macOS Keyboard Permissions from the menu. "
            "Only remove and re-add permissions when access needs attention."
            if ready else recovery
        ),
        "footer": "Check Again checks access without resetting your macOS permissions.",
    }



def permission_indicator(value, *, covered=False):
    """Keep permission probes distinct from verified, effective keyboard access."""
    if value is True:
        return "✓ Allowed", "allowed"
    if covered:
        return "— Not granted separately", "unknown"
    if value is False:
        return "! Not allowed", "denied"
    return "— Not confirmed", "unknown"


def compact_summary(report):
    """Only show the short instruction needed for the current access problem."""
    if report.keyboard_access:
        return ""
    if report.reason == "check_failed":
        return "The check could not finish. Quit and reopen LangSwitcher, then check again."
    if report.reason == "verification_unavailable":
        return "Keyboard access could not be verified. Check again or open Repair Steps."
    if report.accessibility is True and report.input_monitoring is True:
        return "Permissions are allowed, but keyboard access needs reconnecting."
    if report.accessibility is False or report.input_monitoring is False:
        return "Open the settings above and enable LangSwitcher. If access still fails, open Repair Steps."
    return "Keyboard access could not be confirmed. Check again or open Repair Steps."


def open_permission_settings(pane):
    """Open the requested system pane; never grant or reset a permission."""
    url = NSURL.URLWithString_(SETTINGS_LINKS[pane])
    return bool(NSWorkspace.sharedWorkspace().openURL_(url))


class KeyboardAccessWindow(NSObject):
    """Show status and recovery instructions while leaving consent to the user."""

    def initWithReport_(self, report):
        self = objc.super(KeyboardAccessWindow, self).init()
        if not self:
            return None
        self.on_retry = None
        self.report = report
        self._control_label = control_permission_label()
        self._app_path = running_application_path()
        self._details_open = False
        width, height = 620, 230
        self.win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, width, height),
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable,
            NSBackingStoreBuffered,
            False,
        )
        self.win.setTitle_("macOS Keyboard Permissions")
        self.win.setReleasedWhenClosed_(False)
        content = self.win.contentView()
        self._title_field = self._text(content, (0, 0, 572, 28), 18, bold=True)
        self._permission_labels = [
            self._text(content, (0, 0, 264, 22), 13, "Input Monitoring"),
            self._text(content, (0, 0, 264, 22), 13, self._control_label),
        ]
        self._permission_statuses = [self._text(content, (0, 0, 172, 22), 12) for _ in range(2)]
        for field in (*self._permission_labels, *self._permission_statuses):
            field.setUsesSingleLineMode_(True)
            field.setMaximumNumberOfLines_(1)
        self._settings_buttons = [
            self._button(content, "Open Settings", (0, 0, 112, 32), "openInputMonitoring:"),
            self._button(content, "Open Settings", (0, 0, 112, 32), "openControlSettings:"),
        ]
        for button, label in zip(self._settings_buttons, ("Input Monitoring", self._control_label)):
            button.setAccessibilityLabel_(f"Open {label} settings")
        self._row_separator = NSBox.alloc().initWithFrame_(NSMakeRect(0, 0, 572, 1))
        self._row_separator.setBoxType_(NSBoxSeparator)
        content.addSubview_(self._row_separator)
        self._summary_field = self._text(content, (0, 0, 572, 40), 12)
        self._summary_field.setTextColor_(NSColor.secondaryLabelColor())
        self._details_button = self._button(content, "▸ Repair Steps", (0, 0, 200, 26), "toggleRepairSteps:")
        self._details_button.setBordered_(False)
        self._details_button.setAlignment_(NSTextAlignmentLeft)
        self._location_label = self._text(content, (0, 0, 572, 20), 12, "Current copy", bold=True)
        self._location_field = self._text(content, (0, 0, 572, 46), 12, selectable=True)
        self._location_field.setFont_(NSFont.userFixedPitchFontOfSize_(12))
        self._steps_field = self._text(content, (0, 0, 572, 220), 13)
        self._footer_field = self._text(content, (0, 0, 572, 40), 12)
        self._footer_field.setTextColor_(NSColor.secondaryLabelColor())
        self._retry_button = self._button(content, "Check Again", (0, 0, 112, 32), "retry:")
        self._retry_button.setKeyEquivalent_("\r")
        self._close_button = self._button(content, "Close", (0, 0, 88, 32), "close:")
        self._close_button.setKeyEquivalent_("\x1b")
        self.set_report(report)
        self.win.center()
        return self

    @objc.python_method
    def _text(self, content, frame, size, value="", bold=False, selectable=False):
        field = NSTextField.alloc().initWithFrame_(NSMakeRect(*frame))
        field.setEditable_(False)
        field.setSelectable_(selectable)
        field.setBezeled_(False)
        field.setDrawsBackground_(False)
        field.setUsesSingleLineMode_(False)
        field.setMaximumNumberOfLines_(0)
        field.cell().setWraps_(True)
        field.cell().setScrollable_(False)
        field.cell().setLineBreakMode_(NSLineBreakByWordWrapping)
        font = NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size)
        field.setFont_(font)
        field.setStringValue_(value)
        content.addSubview_(field)
        return field

    @objc.python_method
    def _button(self, content, title, frame, action):
        button = NSButton.alloc().initWithFrame_(NSMakeRect(*frame))
        button.setTitle_(title)
        button.setBezelStyle_(1)
        button.setTarget_(self)
        button.setAction_(action)
        content.addSubview_(button)
        return button

    @objc.python_method
    def set_report(self, report):
        self.report = report
        copy = window_copy(report, self._app_path, self._control_label)
        ready = bool(report.keyboard_access)
        self._title_field.setStringValue_(("✓ " if ready else "! ") + copy["title"])
        self._title_field.setTextColor_(NSColor.systemGreenColor() if ready else NSColor.systemOrangeColor())
        for field, value, covered in zip(
                self._permission_statuses, (report.input_monitoring, report.accessibility),
                (ready and report.input_monitoring is False, False)):
            label, tone = permission_indicator(value, covered=covered)
            field.setStringValue_(label)
            field.setTextColor_({"allowed": NSColor.systemGreenColor(),
                                 "denied": NSColor.systemOrangeColor(),
                                 "unknown": NSColor.secondaryLabelColor()}[tone])
            field.setToolTip_("Keyboard access is working without a separate Input Monitoring grant."
                              if covered else None)
        self._summary_field.setStringValue_(compact_summary(report))
        self._location_field.setStringValue_(copy["location"])
        self._steps_field.setStringValue_(copy["steps"])
        self._footer_field.setStringValue_("")
        if ready:
            self._details_open = False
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
        """Fit the content, keeping the window's top edge steady when expanded."""
        ready = bool(self.report.keyboard_access)
        placements = []
        def place(view, x, top, width, height):
            placements.append((view, x, top, width, height))
        place(self._title_field, 24, 20, 572, 28)
        for index, (label, status, button) in enumerate(zip(
                self._permission_labels, self._permission_statuses, self._settings_buttons)):
            top = 66 + index * 44
            place(label, 24, top + 6, 264, 22)
            place(status, 296, top + 6, 172, 22)
            place(button, 484, top, 112, 32)
        place(self._row_separator, 24, 104, 572, 1)
        top = 158
        self._summary_field.setHidden_(ready)
        self._details_button.setHidden_(ready)
        if not ready:
            height = self._text_height(self._summary_field, 572)
            place(self._summary_field, 24, top, 572, height)
            top += height + 5
            self._details_button.setTitle_("▾ Repair Steps" if self._details_open else "▸ Repair Steps")
            self._details_button.setAccessibilityLabel_("Hide Repair Steps" if self._details_open else "Show Repair Steps")
            place(self._details_button, 20, top, 200, 26)
            top += 34
        expanded = not ready and self._details_open
        for field in (self._location_label, self._location_field, self._steps_field):
            field.setHidden_(not expanded)
        if expanded:
            place(self._location_label, 24, top, 572, 20)
            top += 22
            height = self._text_height(self._location_field, 572)
            place(self._location_field, 24, top, 572, height)
            top += height + 12
            height = self._text_height(self._steps_field, 572)
            place(self._steps_field, 24, top, 572, height)
            top += height + 8
        error = bool(self._footer_field.stringValue())
        self._footer_field.setHidden_(not error)
        if error:
            height = self._text_height(self._footer_field, 572)
            place(self._footer_field, 24, top + 4, 572, height)
            top += height + 12
        footer_top = max(176, top + 10)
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

    def toggleRepairSteps_(self, _sender):
        self._details_open = not self._details_open
        self._layout()

    def openInputMonitoring_(self, _sender):
        self._open_settings("input_monitoring")

    def openControlSettings_(self, _sender):
        self._open_settings("accessibility")

    @objc.python_method
    def _open_settings(self, pane):
        try:
            opened = open_permission_settings(pane)
        except Exception:
            logger.exception("Could not open the keyboard permission settings")
            opened = False
        if not opened:
            self._show_error(
                "System Settings could not be opened. Open Privacy & Security from the Apple menu."
            )

    def retry_(self, _sender):
        self._retry_button.setEnabled_(False)
        try:
            if self.on_retry is None:
                raise RuntimeError("Keyboard access retry callback is not available")
            self.set_report(self.on_retry())
        except Exception:
            logger.exception("Could not refresh keyboard access status")
            self._show_error(
                "The check could not finish. Quit and reopen LangSwitcher, then try again."
            )
        finally:
            self._retry_button.setEnabled_(True)

    def close_(self, _sender):
        self.win.orderOut_(None)

    def show(self):
        NSRunningApplication.currentApplication().activateWithOptions_(
            NSApplicationActivateIgnoringOtherApps
        )
        self.win.makeKeyAndOrderFront_(None)
