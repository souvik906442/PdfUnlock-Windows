"""Lettering for the photo editor.

Windows draws the text itself (GDI), because it joins Bengali letters correctly."""
import sys

from PIL import Image, ImageDraw, ImageFont

FONT = "Nirmala UI"      # ships with Windows, has Bengali and English


def text_mask(text, px):
    """An "L" image of the text, letters white."""
    if sys.platform == "win32":
        try:
            return _gdi(text, px)
        except Exception:
            pass
    return _pillow(text, px)


def _pillow(text, px):
    font = None
    for name in ("Nirmala.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(name, px)
            break
        except OSError:
            continue
    font = font or ImageFont.load_default(px)
    box = font.getbbox(text)
    w, h = max(1, box[2] - box[0]) + px // 2, max(1, round(px * 1.5))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).text((w / 2, h / 2), text, font=font, fill=255, anchor="mm")
    return mask


def _gdi(text, px):
    import win32con
    import win32gui
    import win32ui

    lf = win32gui.LOGFONT()
    lf.lfHeight = -px
    lf.lfWeight = 700
    lf.lfQuality = 4                 # antialiased (grey, no colour fringes)
    lf.lfFaceName = FONT
    font = win32gui.CreateFontIndirect(lf)
    screen = win32gui.GetDC(0)
    dc = win32ui.CreateDCFromHandle(screen)
    mem = dc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    try:
        win32gui.SelectObject(mem.GetSafeHdc(), font)
        tw, th = mem.GetTextExtent(text)
        w, h = max(1, tw) + px // 2, max(1, th) + px // 4
        bmp.CreateCompatibleBitmap(dc, w, h)
        mem.SelectObject(bmp)
        mem.FillSolidRect((0, 0, w, h), 0)
        mem.SetTextColor(0xFFFFFF)
        mem.SetBkMode(win32con.TRANSPARENT)
        mem.DrawText(text, (0, 0, w, h),
                     win32con.DT_CENTER | win32con.DT_VCENTER | win32con.DT_SINGLELINE | win32con.DT_NOPREFIX)
        bits = bmp.GetBitmapBits(True)
        return Image.frombuffer("RGB", (w, h), bits, "raw", "BGRX", 0, 1).convert("L")
    finally:
        mem.DeleteDC()
        win32gui.ReleaseDC(0, screen)
        win32gui.DeleteObject(bmp.GetHandle())
        win32gui.DeleteObject(font)
