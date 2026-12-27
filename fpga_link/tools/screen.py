"""Visible mouse and keyboard control of the X11 desktop, without any extra package (libX11 + libXtst through ctypes).
Every key is typed only while the wanted window has the focus: nothing is ever typed into another program."""
import ctypes as C, os, subprocess, time

X, T = C.CDLL("libX11.so.6"), C.CDLL("libXtst.so.6")
P, UL, L, I, U = C.c_void_p, C.c_ulong, C.c_long, C.c_int, C.c_uint
for lib, name, res, args in (
        (X, "XOpenDisplay", P, [C.c_char_p]), (X, "XDefaultRootWindow", UL, [P]), (X, "XInternAtom", UL, [P, C.c_char_p, I]),
        (X, "XGetWindowProperty", I, [P, UL, UL, L, L, I, UL, C.POINTER(UL), C.POINTER(I), C.POINTER(UL), C.POINTER(UL), C.POINTER(P)]),
        (X, "XFree", I, [P]), (X, "XFlush", I, [P]), (X, "XSync", I, [P, I]), (X, "XSendEvent", I, [P, UL, I, L, P]),
        (X, "XMoveResizeWindow", I, [P, UL, I, I, U, U]), (X, "XKeysymToKeycode", C.c_ubyte, [P, UL]),
        (X, "XkbKeycodeToKeysym", UL, [P, C.c_ubyte, I, I]), (X, "XkbGetState", I, [P, U, P]),
        (X, "XTranslateCoordinates", I, [P, UL, UL, I, I, C.POINTER(I), C.POINTER(I), C.POINTER(UL)]),
        (X, "XGetGeometry", I, [P, UL, C.POINTER(UL), C.POINTER(I), C.POINTER(I), C.POINTER(U), C.POINTER(U), C.POINTER(U), C.POINTER(U)]),
        (X, "XQueryPointer", I, [P, UL, C.POINTER(UL), C.POINTER(UL), C.POINTER(I), C.POINTER(I), C.POINTER(I), C.POINTER(I), C.POINTER(U)]),
        (T, "XTestFakeKeyEvent", I, [P, U, I, UL]), (T, "XTestFakeButtonEvent", I, [P, U, I, UL]),
        (T, "XTestFakeMotionEvent", I, [P, I, I, I, UL])):
    f = getattr(lib, name); f.restype, f.argtypes = res, args
HANDLER = C.CFUNCTYPE(I, P, P)(lambda d, e: 0)           # a window that closes meanwhile must not end the program
X.XSetErrorHandler(HANDLER)
KEYS = dict(Return=0xFF0D, Escape=0xFF1B, Control=0xFFE3, Shift=0xFFE1, Super=0xFFEB)


class ClientMessage(C.Structure):
    _fields_ = [("type", I), ("serial", UL), ("send_event", I), ("display", P), ("window", UL), ("message_type", UL),
                ("format", I), ("data", L * 5), ("pad", L * 12)]


class Desk:
    def __init__(self):
        self.d = X.XOpenDisplay(None)
        if not self.d:
            raise RuntimeError("no X11 display")
        self.root = X.XDefaultRootWindow(self.d)

    def atom(self, n): return X.XInternAtom(self.d, n.encode(), 0)

    def prop(self, win, name):
        t, f, n, left, p = UL(), I(), UL(), UL(), P()
        if X.XGetWindowProperty(self.d, win, self.atom(name), 0, 4096, 0, 0, t, f, n, left, p) or not p.value:
            return []
        out = list(C.cast(p, C.POINTER(UL))[:n.value]) if f.value == 32 else C.string_at(p, n.value)
        X.XFree(p); return out

    def windows(self): return self.prop(self.root, "_NET_CLIENT_LIST")
    def active(self): return (self.prop(self.root, "_NET_ACTIVE_WINDOW") or [0])[0]
    def title(self, w): return (self.prop(w, "_NET_WM_NAME") or b"").decode("utf8", "replace")

    @staticmethod
    def locked():
        r = subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.ScreenSaver", "--object-path", "/org/gnome/ScreenSaver",
                            "--method", "org.gnome.ScreenSaver.GetActive"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return b"true" in r.stdout

    def new_window(self, before, timeout=15, word=""):
        end = time.time() + timeout
        while time.time() < end:
            for w in self.windows():
                if w not in before and word in self.title(w):
                    time.sleep(0.5); return w
            time.sleep(0.1)
        raise RuntimeError("the window did not open")

    def message(self, win, name, *data):
        e = ClientMessage(type=33, send_event=1, display=self.d, window=win, message_type=self.atom(name), format=32)
        for i, x in enumerate(data):
            e.data[i] = x
        X.XSendEvent(self.d, self.root, 0, (1 << 19) | (1 << 20), C.byref(e)); X.XSync(self.d, 0)

    def focus(self, w):
        for _ in range(5):
            if self.active() == w:
                return
            self.message(w, "_NET_ACTIVE_WINDOW", 2, 0, 0); time.sleep(0.4)
        raise RuntimeError("the window did not get the focus: stopped, nothing typed")

    def place(self, w, x, y, wd, h):
        X.XMoveResizeWindow(self.d, w, x, y, wd, h); X.XSync(self.d, 0); time.sleep(0.4)

    def box(self, w):
        r, x, y, a, b, c, d = UL(), I(), I(), U(), U(), U(), U()
        X.XGetGeometry(self.d, w, r, x, y, a, b, c, d); X.XTranslateCoordinates(self.d, w, self.root, 0, 0, x, y, r)
        return x.value, y.value, a.value, b.value

    def mouse(self, x, y, secs=0.7):
        r, c, x0, y0, a, b, m = UL(), UL(), I(), I(), I(), I(), U()
        X.XQueryPointer(self.d, self.root, r, c, x0, y0, a, b, m)
        n = max(2, int(secs * 100))
        for i in range(1, n + 1):
            k = i / n; k = k * k * (3 - 2 * k)
            T.XTestFakeMotionEvent(self.d, -1, int(x0.value + (x - x0.value) * k), int(y0.value + (y - y0.value) * k), 0)
            X.XFlush(self.d); time.sleep(0.01)

    def click(self, w, fx=0.5, fy=0.5, button=1):
        """Move the mouse to a place in window w (fractions of its size) and click there."""
        self.focus(w); x, y, wd, h = self.box(w); self.mouse(x + wd * fx, y + h * fy); self.focus(w)
        self.button(button)

    def button(self, b):
        T.XTestFakeButtonEvent(self.d, b, 1, 0); T.XTestFakeButtonEvent(self.d, b, 0, 0); X.XFlush(self.d); time.sleep(0.15)

    def key(self, w, keysym, mods=()):
        self.focus(w)
        kc = X.XKeysymToKeycode(self.d, keysym)
        if not kc:
            raise RuntimeError("no key for %r" % keysym)
        shift = X.XkbKeycodeToKeysym(self.d, kc, 0, 0) != keysym and X.XkbKeycodeToKeysym(self.d, kc, 0, 1) == keysym
        ms = [X.XKeysymToKeycode(self.d, KEYS[m]) for m in tuple(mods) + (("Shift",) if shift else ())]
        for m in ms: T.XTestFakeKeyEvent(self.d, m, 1, 0)
        T.XTestFakeKeyEvent(self.d, kc, 1, 0); T.XTestFakeKeyEvent(self.d, kc, 0, 0)
        for m in reversed(ms): T.XTestFakeKeyEvent(self.d, m, 0, 0)
        X.XSync(self.d, 0)

    def english(self):
        """Is the keyboard on a Latin layout now?"""
        b = (C.c_ubyte * 32)(); X.XSync(self.d, 0); X.XkbGetState(self.d, 0x100, b)
        return X.XkbKeycodeToKeysym(self.d, 38, b[0], 0) == ord("a")

    def language(self, english):
        """Super+Space until the layout is English / not English (GNOME puts back a layout that is set in any other way)."""
        sup = X.XKeysymToKeycode(self.d, KEYS["Super"])
        for _ in range(4):
            if self.english() == english:
                return
            for kc, down in ((sup, 1), (65, 1), (65, 0), (sup, 0)):
                T.XTestFakeKeyEvent(self.d, kc, down, 0); X.XFlush(self.d); time.sleep(0.05)
            time.sleep(0.6)
        raise RuntimeError("could not switch the keyboard language")

    def caps(self, on):
        """Caps Lock on / off -> how it was."""
        b = (C.c_ubyte * 32)(); X.XSync(self.d, 0); X.XkbGetState(self.d, 0x100, b); was = bool(b[9] & 2)      # b[9] = locked modifiers
        if was != on:
            kc = X.XKeysymToKeycode(self.d, 0xFFE5)
            T.XTestFakeKeyEvent(self.d, kc, 1, 0); T.XTestFakeKeyEvent(self.d, kc, 0, 0); X.XSync(self.d, 0); time.sleep(0.1)
        return was

    def type(self, w, text, enter=True, delay=0.035):
        self.focus(w); self.language(True); was = self.caps(False)
        try:
            for c in text:
                self.key(w, ord(c)); time.sleep(delay)
        finally:
            self.caps(was)
        if enter:
            time.sleep(0.5); self.key(w, KEYS["Return"])

    def picture(self, w, path):
        from PIL import ImageGrab
        x, y, wd, h = self.box(w)
        ImageGrab.grab(bbox=(max(x, 0), max(y, 0), x + wd, y + h), xdisplay=os.environ.get("DISPLAY")).save(path)
