"""Ensure source launches on Windows use the GUI Python interpreter."""
from pathlib import Path
import subprocess
import sys


def relaunch_with_gui_python(script_path):
    """Return True after handing this source launch to pythonw.exe."""
    if sys.platform != "win32" or getattr(sys, "frozen", False):
        return False
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        return False
    gui_executable = executable.with_name("pythonw.exe")
    if not gui_executable.is_file():
        raise RuntimeError(
            "GUI 실행용 pythonw.exe를 찾지 못했습니다. "
            "Python 설치를 복구하거나 터미널에서 server.py를 실행하세요."
        )
    subprocess.Popen(
        [str(gui_executable), str(Path(script_path).resolve()), *sys.argv[1:]],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
        close_fds=True,
    )
    return True
