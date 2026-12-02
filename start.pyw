"""Open the local Korean web application without a console window on Windows."""
from windows_startup import relaunch_with_gui_python

if __name__ == "__main__":
    if not relaunch_with_gui_python(__file__):
        try:
            import sys
            from app import main
            sys.argv.append("--open-browser")
            main()
        except Exception as error:
            import tkinter as tk
            from tkinter import messagebox
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("감리 문서함 실행", "실행 환경이나 포트 상태를 확인하세요.\n" + str(error))
            root.destroy()
