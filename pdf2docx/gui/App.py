"""Window, keyboard shortcuts and lifecycle for the optional Tk app."""

import tkinter as tk
from tkinter import messagebox, ttk

from .MainFrame import MainFrame


class App(tk.Tk):
    def __init__(self, title="PDF to Word", width=720, height=510):
        super().__init__()
        self.title(title)
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        self.widget = MainFrame(self)
        self.widget.pack(fill="both", expand=True)
        self.update_idletasks()
        minimum = (max(520, self.widget.winfo_reqwidth()), self.widget.winfo_reqheight())
        self.minsize(*minimum)
        self.geometry(f"{max(minimum[0], width)}x{max(minimum[1], height)}")
        self.protocol("WM_DELETE_WINDOW", self._on_closing)
        modifier = "Command" if self.tk.call("tk", "windowingsystem") == "aqua" else "Control"
        self.bind(f"<{modifier}-o>", lambda _: self.widget.add_button.invoke())
        self.bind("<Escape>", lambda _: self.widget.cancel())

    def _on_closing(self):
        if not self.widget.running:
            self.destroy()
        elif messagebox.askokcancel(
            "Stop converting and quit?",
            "Completed documents will be kept. The current conversion will stop at the next checkpoint.",
            parent=self,
        ):
            if self.widget.running:
                self.widget.close_when_done = True
                self.widget.cancel()
            else:
                self.destroy()


if __name__ == "__main__":
    App().mainloop()
