import ctypes
import ctypes.wintypes as w

SPI_GETFILTERKEYS = 0x0032
SPI_SETFILTERKEYS = 0x0033
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02
FKF_FILTERKEYSON = 0x01
FKF_HOTKEYACTIVE = 0x04

user32 = ctypes.windll.user32
user32.SystemParametersInfoW.restype = w.BOOL
user32.SystemParametersInfoW.argtypes = [w.UINT, w.UINT, ctypes.c_void_p, w.UINT]


class FILTERKEYS(ctypes.Structure):
    _fields_ = [("cbSize", w.UINT), ("dwFlags", w.DWORD), ("iWaitMSec", w.DWORD),
                ("iDelayMSec", w.DWORD), ("iRepeatMSec", w.DWORD), ("iBounceMSec", w.DWORD)]


def _get():
    fk = FILTERKEYS()
    fk.cbSize = ctypes.sizeof(fk)
    ok = user32.SystemParametersInfoW(SPI_GETFILTERKEYS, fk.cbSize, ctypes.byref(fk), 0)
    return bool(ok), fk


def disable_filter_keys():
    ok, fk = _get()
    if not ok:
        return False, "读取筛选键状态失败"
    was_on = bool(fk.dwFlags & FKF_FILTERKEYSON)
    fk.dwFlags &= ~(FKF_FILTERKEYSON | FKF_HOTKEYACTIVE)
    if fk.iBounceMSec == 0 and (fk.iWaitMSec == 0 or fk.iDelayMSec == 0 or fk.iRepeatMSec == 0):
        fk.iWaitMSec, fk.iDelayMSec, fk.iRepeatMSec = 1000, 1000, 500
    ok = user32.SystemParametersInfoW(
        SPI_SETFILTERKEYS, fk.cbSize, ctypes.byref(fk), SPIF_UPDATEINIFILE | SPIF_SENDCHANGE)
    ok2, fk2 = _get()
    if not ok or not ok2 or (fk2.dwFlags & FKF_FILTERKEYSON):
        return False, "关闭筛选键失败"
    return True, "筛选键已关闭" if was_on else "筛选键本来就是关闭的"


def toast(message, success=True):
    try:
        import tkinter as tk
        root = tk.Tk()
        root.overrideredirect(True)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"260x72+{sw - 300}+{sh - 150}")
        root.attributes("-topmost", True)
        tk.Label(root, text=message, font=("Microsoft YaHei", 11), fg="white",
                 bg="#2f6f44" if success else "#9b2c2c").pack(expand=True, fill="both")
        root.after(1600, root.destroy)
        root.mainloop()
    except Exception:
        pass


if __name__ == "__main__":
    ok, message = disable_filter_keys()
    toast(("✓ " if ok else "✗ ") + message, ok)
