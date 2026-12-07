"""
CleanCut - Batch Background Removal
CMSC 162 Introduction to Image and Video Processing - Final Project (Project 1: Background Subtraction)

    Run with:  python main.py
"""

import ctypes
import tkinter as tk

from cleancut.ui import CleanCutApp

# Sharper text on high-DPI Windows displays (has no effect on other systems).
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

if __name__ == "__main__":
    root = tk.Tk()
    CleanCutApp(root)
    root.mainloop()
