"""Delete files to the Recycle Bin, so a mistake can be undone."""
import os
import sys


def to_recycle_bin(paths):
    """Raises OSError if something could not be moved there."""
    paths = [os.path.abspath(p) for p in paths]
    if sys.platform != "win32":
        raise OSError("The Recycle Bin is only available on Windows")
    from win32com.shell import shell, shellcon
    flags = (shellcon.FOF_ALLOWUNDO | shellcon.FOF_NOCONFIRMATION | shellcon.FOF_SILENT
             | 0x4000)   # FOF_WANTNUKEWARNING: ask first if a drive has no Recycle Bin
    for p in paths:
        code, aborted = shell.SHFileOperation((0, shellcon.FO_DELETE, p, None, flags, None, None))
        if code or aborted or os.path.exists(p):
            raise OSError(f"Couldn't delete {os.path.basename(p)}")
