"""Read-only special-key mappings in a transient native popover."""

from Cocoa import (
    NSButton, NSColor, NSFont, NSMakeRect, NSPopover,
    NSPopoverBehaviorTransient, NSTextAlignmentCenter, NSTextField,
    NSView, NSViewController,
)

from detectors.frustration import FrustrationDetector
from switchers.macos import NativeInputSources


def eligible_key_pairs(layouts):
    """Use the detector's exact eligible keys and native, non-switching translation."""
    us, french = layouts['en'][0], layouts['fr'][0]
    groups = []
    with NativeInputSources((us, french)) as native:
        for flags in (0, 1 << 17):
            pairs = []
            for vk in FrustrationDetector.FRUSTRATION_ELIGIBLE_KEYS:
                left = native.translate_key(us, vk, flags)
                right = native.translate_key(french, vk, flags)
                if left and right:
                    pairs.append((left, right))
            groups.append(tuple(pairs))
    return tuple(groups)


def make_key_popover(groups):
    """Show normal and Shift mappings side by side, with native light dismissal."""
    width = 360
    height = 100 + 22 * max((len(group) for group in groups), default=0)
    popover = NSPopover.alloc().init()
    popover.setBehavior_(NSPopoverBehaviorTransient)
    controller = NSViewController.alloc().init()
    view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, height))
    controller.setView_(view)
    popover.setContentViewController_(controller)

    def label(text, x, top, w, size=13, *, bold=False, secondary=False, mono=False):
        field = NSTextField.alloc().initWithFrame_(NSMakeRect(x, height - top - 22, w, 22))
        field.setEditable_(False)
        field.setSelectable_(False)
        field.setBezeled_(False)
        field.setDrawsBackground_(False)
        field.setAlignment_(NSTextAlignmentCenter)
        field.setFont_(NSFont.userFixedPitchFontOfSize_(size) if mono else
                       NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
        if secondary:
            field.setTextColor_(NSColor.secondaryLabelColor())
        field.setStringValue_(text)
        view.addSubview_(field)

    label("Eligible Special Keys", 18, 12, 324, 14, bold=True)
    label("U.S. ↔ Canadian–CSA", 18, 35, 324, 11, secondary=True)
    for column, (heading, pairs) in enumerate(zip(("Normal", "With Shift"), groups)):
        x = 18 + column * 172
        label(heading, x, 61, 152, 11, bold=True, secondary=True)
        for index, (left, right) in enumerate(pairs):
            top = 84 + 22 * index
            label(left, x, top, 48, 16, mono=True)
            label("↔", x + 50, top, 40, 14, secondary=True)
            label(right, x + 92, top, 48, 16, mono=True)

    close = NSButton.alloc().initWithFrame_(NSMakeRect(width - 30, height - 31, 22, 22))
    close.setTitle_("×")
    close.setBordered_(False)
    close.setTarget_(popover)
    close.setAction_("performClose:")
    close.setKeyEquivalent_("\x1b")
    close.setAccessibilityLabel_("Close eligible special keys")
    view.addSubview_(close)
    return popover
