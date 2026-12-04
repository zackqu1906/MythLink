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
    # The unified toolbar gives the traffic lights the same native insets as
    # Chatterfly and reports the titlebar's full safe area to QML.
    toolbar = AppKit.NSToolbar.alloc().initWithIdentifier_("MythlinkMainToolbar")
    native.setToolbarStyle_(AppKit.NSWindowToolbarStyleUnified)
    native.setToolbar_(toolbar)
    native.setShowsToolbarButton_(False)

    from PySide6.QtCore import QTimer

    native.setOpaque_(False)
    native.setBackgroundColor_(AppKit.NSColor.clearColor())
    frame = native.contentView().superview()
    frame.setWantsLayer_(True)

    def update_corners():
        fullscreen = window.visibility() == QWindow.FullScreen
        layer = frame.layer()
        radius = 0 if fullscreen else 24
        if layer.cornerRadius() != radius:
            layer.setCornerRadius_(radius)
            native.invalidateShadow()
        layer.setMasksToBounds_(True)

    update_corners()
    timer = QTimer(window)
    timer.setSingleShot(True)
    timer.timeout.connect(update_corners)
    timer.setInterval(0)

    def schedule_update(_):
        timer.start()

    window.visibilityChanged.connect(schedule_update)
