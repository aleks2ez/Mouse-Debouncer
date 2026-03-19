# -*- coding: utf-8 -*-
"""Mouse Tık Debouncer — hayalet tık filtresi + rapid click."""

import ctypes
from ctypes import wintypes
import time
import sys
import struct
import threading

PTR_SIZE = struct.calcsize("P")
LRESULT = ctypes.c_longlong if PTR_SIZE > 4 else ctypes.c_long
WPARAM = ctypes.c_ulonglong if PTR_SIZE > 4 else ctypes.c_ulong
LPARAM = ctypes.c_void_p
WM_QUIT = 0x0012
LLMHF_INJECTED = 1

WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010

VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_XBUTTON1 = 0x05
VK_XBUTTON2 = 0x06
VK_F6 = 0x75

# Rapid tetik: "target" = seçili sol/sağ (sol için çoğu oyunda çalışmaz); xb1/xb2/f6 önerilir
RAPID_TRIGGER_MODES = frozenset(("target", "xb1", "xb2", "f6"))

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
WH_MOUSE_LL = 14

user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, WPARAM, LPARAM]
user32.CallNextHookEx.restype = LRESULT


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_cfg_lock = threading.Lock()
DEBOUNCE_DOWN_MS = 220
COOLDOWN_AFTER_UP_MS = 350
PRESS_LOCK_MS = 500
TARGET_BUTTON = "right"
RAPID_CLICK_ENABLED = False
RAPID_INTERVAL_MS = 0
RAPID_TRIGGER_MODE = "xb1"

last_down_time = 0.0
last_up_time = 0.0
first_press_time = 0.0
btn_is_down = False
suppressing_click = False

_hook_callback_ref = None
_hook_thread_id = 0
_hook_running = threading.Event()
_rapid_stop = threading.Event()


def _read_config():
    with _cfg_lock:
        return (
            DEBOUNCE_DOWN_MS,
            COOLDOWN_AFTER_UP_MS,
            PRESS_LOCK_MS,
            TARGET_BUTTON,
        )


def _read_rapid():
    with _cfg_lock:
        return RAPID_CLICK_ENABLED, RAPID_INTERVAL_MS, TARGET_BUTTON, RAPID_TRIGGER_MODE


def set_rapid_enabled(on: bool):
    global RAPID_CLICK_ENABLED
    with _cfg_lock:
        RAPID_CLICK_ENABLED = bool(on)


def set_rapid_interval_ms(ms: int):
    global RAPID_INTERVAL_MS
    with _cfg_lock:
        RAPID_INTERVAL_MS = max(0, min(500, int(ms)))


def set_rapid_trigger_mode(mode: str):
    global RAPID_TRIGGER_MODE
    m = str(mode).lower() if mode else "xb1"
    if m not in RAPID_TRIGGER_MODES:
        m = "xb1"
    with _cfg_lock:
        RAPID_TRIGGER_MODE = m


def _rapid_trigger_vk(which: str, mode: str) -> int:
    if mode == "target":
        return VK_RBUTTON if which == "right" else VK_LBUTTON
    if mode == "xb2":
        return VK_XBUTTON2
    if mode == "f6":
        return VK_F6
    return VK_XBUTTON1


def _reset_button_state():
    global last_down_time, last_up_time, first_press_time, btn_is_down, suppressing_click
    last_down_time = 0.0
    last_up_time = 0.0
    first_press_time = 0.0
    btn_is_down = False
    suppressing_click = False


def low_level_mouse_proc(nCode, wParam, lParam):
    global last_down_time, last_up_time, first_press_time, btn_is_down, suppressing_click

    if nCode >= 0 and lParam:
        try:
            info = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            if info.flags & LLMHF_INJECTED:
                return user32.CallNextHookEx(None, nCode, wParam, lParam)
        except Exception:
            pass

    deb_down, cool_up, press_lock, which = _read_config()

    if which == "right":
        down_msg, up_msg = WM_RBUTTONDOWN, WM_RBUTTONUP
    else:
        down_msg, up_msg = WM_LBUTTONDOWN, WM_LBUTTONUP

    if nCode >= 0:
        now_ms = time.perf_counter() * 1000
        msg = int(wParam)

        if msg == down_msg:
            if press_lock > 0 and first_press_time > 0 and (now_ms - first_press_time) < press_lock:
                suppressing_click = True
                btn_is_down = True
                return 1

            first_press_time = now_ms

            if btn_is_down:
                suppressing_click = True
                return 1

            if deb_down > 0 and (now_ms - last_down_time) < deb_down:
                suppressing_click = True
                return 1

            if cool_up > 0 and (now_ms - last_up_time) < cool_up:
                suppressing_click = True
                return 1

            last_down_time = now_ms
            btn_is_down = True
            suppressing_click = False

        elif msg == up_msg:
            btn_is_down = False

            if suppressing_click:
                suppressing_click = False
                return 1

            last_up_time = now_ms

            if press_lock > 0 and first_press_time > 0 and (now_ms - first_press_time) >= press_lock:
                first_press_time = 0.0

    return user32.CallNextHookEx(None, nCode, wParam, lParam)


def _rapid_click_loop():
    """Tetikleyici basılıyken seçili tuşa bas-çek sentetik tık (hook enjekte olanı yok sayar)."""
    while not _rapid_stop.is_set():
        en, interval_ms, which, trig = _read_rapid()
        if not en:
            time.sleep(0.03)
            continue
        tvk = _rapid_trigger_vk(which, trig)
        if user32.GetAsyncKeyState(tvk) & 0x8000:
            if which == "left":
                user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
                user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            else:
                user32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
                user32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
            if interval_ms > 0:
                time.sleep(interval_ms / 1000.0)
            else:
                time.sleep(0)
        else:
            time.sleep(0.012)


def _hook_thread_main():
    global _hook_callback_ref, _hook_thread_id
    tid = kernel32.GetCurrentThreadId()
    _hook_thread_id = tid

    CMPFUNC = ctypes.CFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)
    _hook_callback_ref = CMPFUNC(low_level_mouse_proc)

    hook_id = user32.SetWindowsHookExW(WH_MOUSE_LL, _hook_callback_ref, None, 0)
    if not hook_id:
        _hook_thread_id = 0
        return

    _hook_running.set()
    try:
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        user32.UnhookWindowsHookEx(hook_id)
        _hook_running.clear()
        _hook_thread_id = 0


def start_hook():
    if _hook_running.is_set():
        return True, None
    t = threading.Thread(target=_hook_thread_main, daemon=True)
    t.start()
    for _ in range(50):
        if _hook_running.is_set():
            return True, None
        if _hook_thread_id == 0 and not t.is_alive():
            return False, ("hook", kernel32.GetLastError())
        time.sleep(0.05)
    return False, ("timeout", None)


def stop_hook():
    tid = _hook_thread_id
    if tid:
        user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
    for _ in range(100):
        if not _hook_running.is_set():
            break
        time.sleep(0.02)


def apply_config(deb, cool, lock, rapid_ms=None, rapid_trigger=None):
    global DEBOUNCE_DOWN_MS, COOLDOWN_AFTER_UP_MS, PRESS_LOCK_MS, RAPID_INTERVAL_MS, RAPID_TRIGGER_MODE
    with _cfg_lock:
        DEBOUNCE_DOWN_MS = max(0, min(2000, int(deb)))
        COOLDOWN_AFTER_UP_MS = max(0, min(2000, int(cool)))
        PRESS_LOCK_MS = max(0, min(5000, int(lock)))
        if rapid_ms is not None:
            RAPID_INTERVAL_MS = max(0, min(500, int(rapid_ms)))
        if rapid_trigger is not None:
            m = str(rapid_trigger).lower()
            if m in RAPID_TRIGGER_MODES:
                RAPID_TRIGGER_MODE = m


def set_target_button(which: str):
    global TARGET_BUTTON
    w = "left" if which == "left" else "right"
    with _cfg_lock:
        TARGET_BUTTON = w
    _reset_button_state()


I18N = {
    "tr": {
        "window_title": "Mouse Tık Debouncer",
        "m_debouncer": "Debouncer",
        "m_mouse_btn": "Fare tıklaması",
        "m_right": "Sağ tık",
        "m_left": "Sol tık",
        "m_rapid": "Rapid click (basılı tutunca)",
        "m_start": "Başlat",
        "m_stop": "Durdur",
        "m_exit": "Çıkış",
        "m_settings": "Ayarlar...",
        "m_help": "Yardım",
        "m_about": "Hakkında",
        "m_lang": "Dil / Language",
        "m_trig": "Rapid tetikleyici",
        "m_trig_target": "Seçili fare tuşu (sol: çoğu oyunda olmaz)",
        "m_trig_xb1": "Mouse 4 (yan tuş / önerilen)",
        "m_trig_xb2": "Mouse 5",
        "m_trig_f6": "F6 tuşu",
        "m_lang_tr": "Türkçe",
        "m_lang_en": "English",
        "main_title": "Mouse Tık Debouncer",
        "hint_rapid": (
            "Rapid: Menüde Rapid açık + Sol/Sağ seç.\n"
            "Varsayılan tetik: Mouse 4 — basılı tutunca seçili tuşa bas-çek spam.\n"
            "Sol tıka basılı tutarak rapid çoğu oyunda çalışmaz; Mouse 4/F6 kullan."
        ),
        "hint_debouncer": "Hayalet tık için: Debouncer → Başlat.",
        "lbl_settings": "Geçerli ayarlar:",
        "info_filtered": "Filtrelenen tuş",
        "info_rapid": "Rapid click",
        "rapid_on": "Açık, ara {rms} ms ({cps})",
        "rapid_cps_max": "max. hız",
        "info_trig": "Rapid tetik",
        "rapid_off": "Kapalı",
        "info_debounce": "İki basış arası: {d} ms",
        "info_cooldown": "Bırakma sonrası: {c} ms",
        "info_lock": "Basılı tutma kilidi: {p} ms",
        "info_zero": "(0 = kapalı)",
        "status_stopped": "Durdu",
        "status_running": "Çalışıyor — {btn} filtre",
        "status_error": "Hata",
        "btn_right": "sağ tık",
        "btn_left": "sol tık",
        "footer": "Rapid debouncer’dan bağımsızdır. Çıkış: pencereyi kapat.",
        "sett_title": "Ayarlar",
        "sett_debouncer": "— Debouncer —",
        "sett_between": "İki basış arası (0=kapalı)",
        "sett_after_up": "Bırakma sonrası bekleme (0=kapalı)",
        "sett_hold_lock": "Basılı tutma kilidi (0=kapalı)",
        "sett_rapid": "— Rapid click —",
        "sett_rapid_ms": "Tıklar arası ms (0 = en hızlı bas-çek, 0–500)",
        "sett_trig": "Tetikleyici (basılı tutunca rapid)",
        "ms": "ms",
        "save": "Kaydet",
        "cancel": "İptal",
        "err_title": "Hata",
        "err_start": "Başlatılamadı",
        "err_hook": "Kanca kurulamadı (kod {code}). Yönetici olarak çalıştırın.",
        "err_timeout": "Zaman aşımı.",
        "about_title": "Hakkında",
        "about_text": (
            "Mouse Tık Debouncer\n\n"
            "• Debouncer: hayalet çift tık (Başlat)\n"
            "• Rapid: Mouse 4 veya F6 basılıyken sol/sağ spam\n\n"
            "Bazı oyunlar autoclicker sayabilir."
        ),
    },
    "en": {
        "window_title": "Mouse Click Debouncer",
        "m_debouncer": "Debouncer",
        "m_mouse_btn": "Mouse button",
        "m_right": "Right click",
        "m_left": "Left click",
        "m_rapid": "Rapid click (hold button)",
        "m_start": "Start",
        "m_stop": "Stop",
        "m_exit": "Exit",
        "m_settings": "Settings...",
        "m_help": "Help",
        "m_about": "About",
        "m_lang": "Language / Dil",
        "m_trig": "Rapid trigger",
        "m_trig_target": "Same mouse button (left: often fails in games)",
        "m_trig_xb1": "Mouse 4 (thumb / recommended)",
        "m_trig_xb2": "Mouse 5",
        "m_trig_f6": "F6 key",
        "m_lang_tr": "Türkçe",
        "m_lang_en": "English",
        "main_title": "Mouse Click Debouncer",
        "hint_rapid": (
            "Rapid: enable in menu + pick Left/Right click to spam.\n"
            "Default trigger: Mouse 4 — hold it for click spam.\n"
            "Holding left button for rapid usually fails; use Mouse 4 or F6."
        ),
        "hint_debouncer": "Ghost clicks: Debouncer → Start.",
        "lbl_settings": "Current settings:",
        "info_filtered": "Filtered button",
        "info_rapid": "Rapid click",
        "rapid_on": "On, gap {rms} ms ({cps})",
        "rapid_cps_max": "max speed",
        "info_trig": "Rapid trigger",
        "rapid_off": "Off",
        "info_debounce": "Min. between clicks: {d} ms",
        "info_cooldown": "After release wait: {c} ms",
        "info_lock": "Hold lock: {p} ms",
        "info_zero": "(0 = disabled)",
        "status_stopped": "Stopped",
        "status_running": "Running — filtering {btn}",
        "status_error": "Error",
        "btn_right": "right click",
        "btn_left": "left click",
        "footer": "Rapid works without debouncer. Close window to exit.",
        "sett_title": "Settings",
        "sett_debouncer": "— Debouncer —",
        "sett_between": "Min. time between clicks (0=off)",
        "sett_after_up": "Wait after release (0=off)",
        "sett_hold_lock": "Hold lock (0=off)",
        "sett_rapid": "— Rapid click —",
        "sett_rapid_ms": "Gap ms (0 = fastest click spam, 0–500)",
        "sett_trig": "Trigger (hold for rapid)",
        "ms": "ms",
        "save": "Save",
        "cancel": "Cancel",
        "err_title": "Error",
        "err_start": "Could not start",
        "err_hook": "Hook failed (code {code}). Run as administrator.",
        "err_timeout": "Timeout.",
        "about_title": "About",
        "about_text": (
            "Mouse Click Debouncer\n\n"
            "• Debouncer: ghost double-clicks (Start)\n"
            "• Rapid: hold Mouse 4 or F6 to spam left/right\n\n"
            "Some games may treat this as a macro."
        ),
    },
}


def main_gui():
    import tkinter as tk
    from tkinter import ttk, messagebox

    _rapid_stop.clear()
    threading.Thread(target=_rapid_click_loop, daemon=True).start()

    root = tk.Tk()
    root.geometry("460x460")
    root.minsize(440, 420)

    deb_var = tk.IntVar(value=DEBOUNCE_DOWN_MS)
    cool_var = tk.IntVar(value=COOLDOWN_AFTER_UP_MS)
    lock_var = tk.IntVar(value=PRESS_LOCK_MS)
    rapid_ms_var = tk.IntVar(value=RAPID_INTERVAL_MS)
    status_var = tk.StringVar()
    button_var = tk.StringVar(value=TARGET_BUTTON)
    rapid_var = tk.BooleanVar(value=RAPID_CLICK_ENABLED)
    rapid_trigger_var = tk.StringVar(value=RAPID_TRIGGER_MODE)
    lang_var = tk.StringVar(value="tr")

    def L(k, **fmt):
        d = I18N.get(lang_var.get(), I18N["tr"])
        s = d.get(k, str(k))
        if fmt:
            try:
                return s.format(**fmt)
            except Exception:
                return s
        return s

    def refresh_info():
        d, c, p, w = _read_config()
        en, rms, _, trig = _read_rapid()
        rname = L("m_right") if w == "right" else L("m_left")
        cps = L("rapid_cps_max") if rms <= 0 else f"~{1000 // max(rms, 1)} /s"
        rap = L("rapid_on", rms=rms, cps=cps) if en else L("rapid_off")
        tlab = {
            "target": L("m_trig_target"),
            "xb1": L("m_trig_xb1"),
            "xb2": L("m_trig_xb2"),
            "f6": L("m_trig_f6"),
        }.get(trig, trig)
        info.config(
            text=L("info_filtered") + f": {rname}\n"
            + L("info_rapid") + f": {rap}\n"
            + L("info_trig") + f": {tlab}\n"
            + L("info_debounce", d=d) + "\n"
            + L("info_cooldown", c=c) + "\n"
            + L("info_lock", p=p) + "\n"
            + L("info_zero")
        )

    def update_status_running():
        br = L("btn_right")
        bl = L("btn_left")
        b = br if button_var.get() == "right" else bl
        if _hook_running.is_set():
            status_var.set(L("status_running", btn=b))
            status_lbl.config(foreground="green")
        else:
            status_var.set(L("status_stopped"))
            status_lbl.config(foreground="gray")

    def on_pick_button():
        set_target_button(button_var.get())
        refresh_info()
        update_status_running()

    def on_rapid_toggle():
        set_rapid_enabled(rapid_var.get())
        refresh_info()

    def on_pick_trigger():
        set_rapid_trigger_mode(rapid_trigger_var.get())
        refresh_info()

    def do_start():
        ok, err = start_hook()
        if ok:
            update_status_running()
        else:
            kind, code = err
            msg = L("err_hook", code=code) if kind == "hook" else L("err_timeout")
            messagebox.showerror(L("err_title"), msg)
            status_var.set(L("status_error"))
            status_lbl.config(foreground="red")

    def do_stop():
        stop_hook()
        status_var.set(L("status_stopped"))
        status_lbl.config(foreground="gray")

    def about():
        messagebox.showinfo(L("about_title"), L("about_text"), parent=root)

    def open_settings():
        win = tk.Toplevel(root)
        win.title(L("sett_title"))
        win.geometry("440x520")
        win.transient(root)
        f = ttk.Frame(win, padding=12)
        f.pack(fill=tk.BOTH, expand=True)
        ttk.Label(f, text=L("sett_debouncer"), font=("Segoe UI", 9, "bold")).grid(
            row=0, column=0, columnspan=2, sticky=tk.W
        )
        ttk.Label(f, text=L("sett_between"), wraplength=380).grid(
            row=1, column=0, columnspan=2, sticky=tk.W, pady=(4, 0)
        )
        ttk.Spinbox(f, from_=0, to=2000, textvariable=deb_var, width=10).grid(row=2, column=0, sticky=tk.W, pady=2)
        ttk.Label(f, text=L("ms")).grid(row=2, column=1, sticky=tk.W, pady=2)
        ttk.Label(f, text=L("sett_after_up")).grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(8, 0))
        ttk.Spinbox(f, from_=0, to=2000, textvariable=cool_var, width=10).grid(row=4, column=0, sticky=tk.W, pady=2)
        ttk.Label(f, text=L("ms")).grid(row=4, column=1, sticky=tk.W, pady=2)
        ttk.Label(f, text=L("sett_hold_lock")).grid(row=5, column=0, columnspan=2, sticky=tk.W, pady=(8, 0))
        ttk.Spinbox(f, from_=0, to=5000, textvariable=lock_var, width=10).grid(row=6, column=0, sticky=tk.W, pady=2)
        ttk.Label(f, text=L("ms")).grid(row=6, column=1, sticky=tk.W, pady=2)
        ttk.Label(f, text=L("sett_rapid"), font=("Segoe UI", 9, "bold")).grid(
            row=7, column=0, columnspan=2, sticky=tk.W, pady=(14, 0)
        )
        ttk.Label(f, text=L("sett_rapid_ms"), wraplength=380).grid(
            row=8, column=0, columnspan=2, sticky=tk.W, pady=(4, 0)
        )
        ttk.Spinbox(f, from_=0, to=500, textvariable=rapid_ms_var, width=10).grid(row=9, column=0, sticky=tk.W, pady=2)
        ttk.Label(f, text=L("ms")).grid(row=9, column=1, sticky=tk.W, pady=2)
        tf = ttk.LabelFrame(f, text=L("sett_trig"))
        tf.grid(row=10, column=0, columnspan=2, sticky=tk.EW, pady=(12, 0))
        trig_rows = [
            ("xb1", "m_trig_xb1"),
            ("xb2", "m_trig_xb2"),
            ("f6", "m_trig_f6"),
            ("target", "m_trig_target"),
        ]
        for i, (val, key) in enumerate(trig_rows):
            ttk.Radiobutton(
                tf, text=L(key), variable=rapid_trigger_var, value=val, command=on_pick_trigger
            ).grid(row=i, column=0, sticky=tk.W, padx=4, pady=1)

        def save_settings():
            apply_config(
                deb_var.get(),
                cool_var.get(),
                lock_var.get(),
                rapid_ms_var.get(),
                rapid_trigger_var.get(),
            )
            refresh_info()
            win.destroy()

        bf = ttk.Frame(f)
        bf.grid(row=11, column=0, columnspan=2, pady=18, sticky=tk.W)
        ttk.Button(bf, text=L("save"), command=save_settings).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(bf, text=L("cancel"), command=win.destroy).pack(side=tk.LEFT)

    def rebuild_menus():
        mb = tk.Menu(root)
        md = tk.Menu(mb, tearoff=0)
        mb.add_cascade(label=L("m_debouncer"), menu=md)
        md.add_command(label=L("m_settings"), command=open_settings)
        md.add_separator()
        mt = tk.Menu(md, tearoff=0)
        mt.add_radiobutton(
            label=L("m_right"), variable=button_var, value="right", command=on_pick_button
        )
        mt.add_radiobutton(
            label=L("m_left"), variable=button_var, value="left", command=on_pick_button
        )
        md.add_cascade(label=L("m_mouse_btn"), menu=mt)
        md.add_checkbutton(label=L("m_rapid"), variable=rapid_var, command=on_rapid_toggle)
        mtr = tk.Menu(md, tearoff=0)
        for val, key in (
            ("xb1", "m_trig_xb1"),
            ("xb2", "m_trig_xb2"),
            ("f6", "m_trig_f6"),
            ("target", "m_trig_target"),
        ):
            mtr.add_radiobutton(
                label=L(key), variable=rapid_trigger_var, value=val, command=on_pick_trigger
            )
        md.add_cascade(label=L("m_trig"), menu=mtr)
        md.add_separator()
        md.add_command(label=L("m_start"), command=do_start)
        md.add_command(label=L("m_stop"), command=do_stop)
        md.add_separator()
        md.add_command(label=L("m_exit"), command=root.quit)
        ml = tk.Menu(mb, tearoff=0)
        mb.add_cascade(label=L("m_lang"), menu=ml)
        ml.add_radiobutton(
            label=L("m_lang_tr"), variable=lang_var, value="tr", command=apply_lang
        )
        ml.add_radiobutton(
            label=L("m_lang_en"), variable=lang_var, value="en", command=apply_lang
        )
        mh = tk.Menu(mb, tearoff=0)
        mb.add_cascade(label=L("m_help"), menu=mh)
        mh.add_command(label=L("m_about"), command=about)
        root.config(menu=mb)

    def apply_lang():
        root.title(L("window_title"))
        title_lbl.config(text=L("main_title"))
        hint_lbl.config(text=L("hint_rapid") + "\n" + L("hint_debouncer"))
        lbl_cur.config(text=L("lbl_settings"))
        footer_lbl.config(text=L("footer"))
        btn_start.config(text=L("m_start"))
        btn_stop.config(text=L("m_stop"))
        btn_sett.config(text=L("m_settings"))
        rebuild_menus()
        refresh_info()
        update_status_running()

    frm = ttk.Frame(root, padding=14)
    frm.pack(fill=tk.BOTH, expand=True)
    title_lbl = ttk.Label(frm, text="", font=("Segoe UI", 14, "bold"))
    title_lbl.pack(anchor=tk.W)
    status_lbl = ttk.Label(frm, textvariable=status_var, font=("Segoe UI", 10))
    status_lbl.pack(anchor=tk.W, pady=(8, 6))
    hint_lbl = ttk.Label(frm, text="", font=("Segoe UI", 9), justify=tk.LEFT)
    hint_lbl.pack(anchor=tk.W)
    lbl_cur = ttk.Label(frm, text="", font=("Segoe UI", 9, "bold"))
    lbl_cur.pack(anchor=tk.W, pady=(12, 0))
    info = ttk.Label(frm, text="", justify=tk.LEFT)
    info.pack(anchor=tk.W, pady=4)
    btnf = ttk.Frame(frm)
    btnf.pack(fill=tk.X, pady=12)
    btn_start = ttk.Button(btnf, text="", command=do_start)
    btn_start.pack(side=tk.LEFT, padx=(0, 8))
    btn_stop = ttk.Button(btnf, text="", command=do_stop)
    btn_stop.pack(side=tk.LEFT, padx=(0, 8))
    btn_sett = ttk.Button(btnf, text="", command=open_settings)
    btn_sett.pack(side=tk.LEFT)
    footer_lbl = ttk.Label(frm, text="", font=("Segoe UI", 8), wraplength=430, foreground="gray")
    footer_lbl.pack(anchor=tk.W, pady=(12, 0))

    apply_lang()

    def on_closing():
        _rapid_stop.set()
        stop_hook()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_closing)
    root.mainloop()


if __name__ == "__main__":
    try:
        main_gui()
    except Exception as e:
        print("HATA:", e, file=sys.stderr)
        import traceback

        traceback.print_exc()
        input("Cikmak icin Enter...")
        sys.exit(1)
