"""Finish the macOS native titlebar while retaining the standard window buttons."""
import sys


def configure_main_window_chrome(window) -> None:
    if sys.platform != "darwin":
        return

    from PySide6.QtGui import QGuiApplication, QWindow

    if QGuiApplication.platformName() != "cocoa":
        return

    import ctypes
    import AppKit
    import objc

    # Qt's expanded client area keeps the NSWindow and native traffic lights.
    # Hide just the centered title; window.title still identifies it to macOS.
    view = objc.objc_object(c_void_p=ctypes.c_void_p(int(window.winId())))
    native = view.window()
    native.setTitleVisibility_(AppKit.NSWindowTitleHidden)
    native.setTitlebarSeparatorStyle_(AppKit.NSTitlebarSeparatorStyleNone)

    from PySide6.QtCore import QTimer

    native.setOpaque_(False)
    native.setBackgroundColor_(AppKit.NSColor.clearColor())
    frame = native.contentView().superview()
    frame.setWantsLayer_(True)

    def update_chrome():
        fullscreen = window.visibility() == QWindow.FullScreen
        layer = frame.layer()
        radius = 0 if fullscreen else 24
        if layer.cornerRadius() != radius:
            layer.setCornerRadius_(radius)
            native.invalidateShadow()
        layer.setMasksToBounds_(True)
        if fullscreen or native.styleMask() & AppKit.NSWindowStyleMaskFullScreen:
            return

        # Translate the native group as a unit. AppKit supplies the button sizes,
        # spacing and hit targets, and manages its own toolbar in full screen.
        kinds = (AppKit.NSWindowCloseButton, AppKit.NSWindowMiniaturizeButton, AppKit.NSWindowZoomButton)
        buttons = [native.standardWindowButton_(kind) for kind in kinds]
        if any(button is None for button in buttons):
            return
        close = buttons[0]
        bounds = close.convertRect_toView_(close.bounds(), frame)
        dx = 19 - bounds.origin.x  # Align the leading button with the brand below.
        top = frame.bounds().size.height - bounds.origin.y - bounds.size.height
        titlebar = close.superview()
        inset = min(12, max(0, titlebar.bounds().size.height - bounds.size.height))
        dy = top - inset
        if dx or dy:
            for button in buttons:
                origin = button.frame().origin
                button.setFrameOrigin_((origin.x + dx, origin.y - dy if titlebar.isFlipped() else origin.y + dy))

    update_chrome()
    timer = QTimer(window)
    timer.setSingleShot(True)
    timer.timeout.connect(update_chrome)
    timer.setInterval(0)

    def schedule_update(_):
        timer.start()

    window.visibilityChanged.connect(schedule_update)
    window.widthChanged.connect(schedule_update)
    window.heightChanged.connect(schedule_update)
