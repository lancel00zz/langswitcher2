#!/usr/bin/env python3
"""Preview the real permission window with simulated, read-only states.

Run with .build-venv/bin/python preview_permissions.py [--state missing].
This does not launch LangSwitcher, probe permissions, or create an event tap.
"""

import argparse
import importlib.util
from pathlib import Path

from Cocoa import NSApplication, NSApplicationActivationPolicyRegular, NSObject
from PyObjCTools import AppHelper

from keyboard_access import AccessReport


REPORTS = {
    "upgrade": AccessReport(False, True, True, "keyboard_events_filtered"),
    "missing": AccessReport(False, False, False, "tap_missing"),
    "input-missing": AccessReport(False, True, False, "tap_missing"),
    "control-missing": AccessReport(False, False, True, "tap_missing"),
    "ready": AccessReport(True, True, True),
    "unknown": AccessReport(False, None, None, "verification_unavailable"),
}
NOTICE = "Simulation only. macOS permissions are unchanged; keyboard monitoring is not running."


def load_permission_window():
    # Load only this view, avoiding ui.__init__ and the menu-bar application's
    # keyboard/detection imports. The normal app never imports this preview.
    path = Path(__file__).resolve().parent / "ui" / "permissions_window.py"
    spec = importlib.util.spec_from_file_location("langswitcher_permissions_preview", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PreviewController(NSObject):
    """Exit this preview when either window close control is used."""

    def close_(self, _sender):
        AppHelper.stopEventLoop()

    def windowWillClose_(self, _notification):
        AppHelper.stopEventLoop()


def create_preview(permissions, state):
    report = REPORTS[state]
    # Supply an example bundle path so source mode displays packaged-app help.
    # This assignment affects this standalone process's isolated view only.
    permissions.running_application_path = lambda: "/Applications/LangSwitcher.app"
    window = permissions.KeyboardAccessWindow.alloc().initWithReport_(report)
    window.win.setTitle_(f"Preview — macOS Keyboard Permissions ({state})")
    window.on_retry = lambda: report
    window._retry_button.setToolTip_("Reapply this simulated state without checking macOS.")
    for button in window._settings_buttons:
        button.setEnabled_(False)
        button.setToolTip_("Disabled in this read-only preview.")
    controller = PreviewController.alloc().init()
    window.win.setDelegate_(controller)
    window._close_button.setTarget_(controller)
    return window, controller


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", choices=REPORTS, default="upgrade",
                        help="Simulated state (default: upgrade, both switches enabled but access blocked).")
    args = parser.parse_args()
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    permissions = load_permission_window()
    window, controller = create_preview(permissions, args.state)
    print(NOTICE, flush=True)
    try:
        window.show()
        AppHelper.runEventLoop()
    finally:
        window.dispose()


if __name__ == "__main__":
    main()
