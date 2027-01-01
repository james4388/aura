"""A plain window over the whole screen, in front, as another program of the person's would be."""
import sys, threading, os
if sys.platform == "darwin":
    import AppKit
    a = AppKit.NSApplication.sharedApplication(); a.setActivationPolicy_(0)
    w = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(AppKit.NSScreen.mainScreen().frame(), 0, 2, False)
    w.setBackgroundColor_(AppKit.NSColor.darkGrayColor()); w.setOpaque_(True); w.makeKeyAndOrderFront_(None); w.orderFrontRegardless(); a.activateIgnoringOtherApps_(True)
    threading.Timer(float(sys.argv[1]), lambda: os._exit(0)).start(); a.run()
else:
    import tkinter
    t = tkinter.Tk(); t.attributes("-fullscreen", True); t.attributes("-topmost", True); t.after(int(float(sys.argv[1]) * 1000), t.destroy); t.mainloop()
