"""Desktop PDF selection, conversion queue and per-file results."""

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk

from .batch import Batch, Update


BG = "#0f172a"
PANEL = "#1e293b"
LINE = "#394961"
TEXT = "#f8fafc"
MUTED = "#becbe0"
ACCENT = "#ff8178"


def _style(frame):
    style = ttk.Style(frame)
    size = font.nametofont("TkDefaultFont").metrics("linespace")
    style.configure("File.TButton", background=PANEL, foreground=TEXT, bordercolor=LINE,
                    darkcolor=PANEL, lightcolor=PANEL, padding=(12, 7), focuscolor=TEXT)
    style.map("File.TButton", background=[("pressed", LINE), ("active", LINE)],
              foreground=[("disabled", "#93a3ba")])
    style.configure("Convert.File.TButton", background=ACCENT, bordercolor=ACCENT,
                    darkcolor=ACCENT, lightcolor=ACCENT, foreground=BG, focuscolor=BG)
    style.map("Convert.File.TButton",
              background=[("disabled", LINE), ("pressed", "#ffa099"), ("active", "#ff968f")],
              bordercolor=[("disabled", LINE)], lightcolor=[("disabled", LINE)],
              darkcolor=[("disabled", LINE)], foreground=[("disabled", MUTED)])
    style.configure("Files.Treeview", background=PANEL, fieldbackground=PANEL,
                    foreground=TEXT, rowheight=size + 13, bordercolor=LINE,
                    darkcolor=LINE, lightcolor=LINE)
    style.map("Files.Treeview", background=[("selected", "#385273")],
              foreground=[("selected", TEXT)], bordercolor=[("focus", ACCENT)])
    style.configure("Files.Treeview.Heading", background=BG, foreground=MUTED, padding=(6, 6),
                    bordercolor=LINE, lightcolor=BG, darkcolor=BG)
    style.map("Files.Treeview.Heading", background=[("active", BG)])
    style.configure("Files.Vertical.TScrollbar", background=LINE, troughcolor=BG, arrowcolor=MUTED,
                    bordercolor=LINE, darkcolor=LINE, lightcolor=LINE)
    style.map("Files.Vertical.TScrollbar", background=[("active", "#52637c")])
    style.configure("Files.Horizontal.TProgressbar", background=ACCENT, lightcolor=ACCENT,
                    darkcolor=ACCENT, troughcolor=PANEL, bordercolor=PANEL, thickness=5)


class MainFrame(tk.Frame):
    def __init__(self, parent):
        super().__init__(parent, bg=BG, padx=24, pady=20)
        self.sources = []
        self.folder = tk.StringVar(self)
        self.detail = tk.StringVar(self)
        self.running = self.close_when_done = False
        self.details = {}
        _style(self)
        self._layout()
        self._refresh()
        self.add_button.focus_set()

    def _layout(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.title_font = font.nametofont("TkDefaultFont").copy()
        self.title_font.configure(size=19, weight="bold")
        tk.Label(self, text="PDF to Word", font=self.title_font, bg=BG, fg=TEXT).grid(
            row=0, column=0, sticky="w")
        self.remove_button = ttk.Button(self, text="Remove", command=self.remove, style="File.TButton")
        self.remove_button.grid(row=0, column=1, padx=(8, 8))
        self.add_button = ttk.Button(self, text="Add PDFs…", command=self.add, style="File.TButton")
        self.add_button.grid(row=0, column=2, sticky="ew")
        tk.Label(self, text="Each PDF becomes a separate Word document.", bg=BG, fg=MUTED).grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(2, 14))

        pane = tk.Frame(self, bg=BG)
        pane.grid(row=2, column=0, columnspan=3, sticky="nsew")
        self.files = ttk.Treeview(pane, columns=("pdf", "result"), show="headings",
                                  height=4, style="Files.Treeview")
        for column, label in (("pdf", "PDF file"), ("result", "Status")):
            self.files.heading(column, text=label, anchor="w")
            self.files.column(column, width=190, minwidth=120)
        scroll = ttk.Scrollbar(pane, orient="vertical", command=self.files.yview,
                               style="Files.Vertical.TScrollbar")
        scroll.pack(side="right", fill="y")
        self.files.configure(yscrollcommand=scroll.set)
        self.files.pack(fill="both", expand=True)
        self.files.tag_configure("failure", foreground="#ffb5ac")
        self.empty = tk.Label(self.files, text="Add PDFs to choose your files.\nScanned pages need OCR for editable text.",
                              bg=PANEL, fg=MUTED, justify="center")
        self.files.bind("<<TreeviewSelect>>", self._selection)
        self.files.bind("<Delete>", self.remove)
        self.files.bind("<BackSpace>", self.remove)

        def field(value):
            return tk.Entry(self, textvariable=value, width=12, state="readonly",
                            readonlybackground=BG, fg=MUTED, relief="flat",
                            highlightbackground=BG, highlightcolor=ACCENT, highlightthickness=1)

        field(self.detail).grid(row=3, column=0, columnspan=3, sticky="ew", pady=(5, 14))
        tk.Label(self, text="Save Word files in", bg=BG, fg=TEXT).grid(row=4, column=0, sticky="w")
        self.destination = field(self.folder)
        self.destination.configure(readonlybackground=PANEL, fg=TEXT, highlightbackground=LINE)
        self.destination.grid(row=5, column=0, columnspan=2, sticky="nsew", padx=(0, 8), pady=4)
        self.folder_button = ttk.Button(self, text="Browse…", command=self.browse, style="File.TButton")
        self.folder_button.grid(row=5, column=2, sticky="ew", pady=4)
        tk.Label(self, text="Existing files are kept. New copies get a number.", bg=BG, fg=MUTED).grid(
            row=6, column=0, columnspan=3, sticky="w")
        track = tk.Frame(self, bg=PANEL, height=7)
        track.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(21, 17))
        self.progress = ttk.Progressbar(track, style="Files.Horizontal.TProgressbar")
        self.progress.place(relwidth=1, relheight=1)
        self.status = tk.Label(self, bg=BG, fg=TEXT, anchor="w", width=1)
        self.status.grid(row=8, column=0, columnspan=2, sticky="ew")
        self.action = ttk.Button(self, text="Convert", command=self.start, style="Convert.File.TButton")
        self.action.grid(row=8, column=2, sticky="ew")

    def add(self):
        paths = filedialog.askopenfilenames(parent=self, title="Add PDFs", filetypes=[("PDF", "*.pdf *.PDF")])
        if not paths:
            return
        self.sources = list(dict.fromkeys([*self.sources, *map(Path, paths)]))
        if not self.folder.get():
            self.folder.set(str(self.sources[0].parent))
        self._refresh()

    def remove(self, event=None):
        if self.running or not self.files.selection():
            return
        selected = set(self.files.selection())
        self.sources = [path for i, path in enumerate(self.sources) if str(i) not in selected]
        self._refresh()

    def browse(self):
        folder = filedialog.askdirectory(parent=self, title="Save Word files in",
                                          initialdir=self.folder.get(), mustexist=True)
        if folder:
            self.folder.set(folder)
            self._refresh()

    def _refresh(self):
        self.details.clear()
        self.files.delete(*self.files.get_children())
        for i, source in enumerate(self.sources):
            self.files.insert("", "end", iid=str(i), values=(source.name, "Ready"))
        count = len(self.sources)
        if count:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.60, anchor="center")
        self.progress.configure(maximum=count or 1, value=0)
        self.status.configure(text=("No files selected" if not count else
                                    "1 file ready" if count == 1 else f"{count} files ready"))
        self.action.configure(state="normal" if count and self.folder.get() else "disabled")
        self._selection()

    def _selection(self, event=None):
        selected = self.files.selection()
        enabled = selected and not self.running
        self.remove_button.configure(state="normal" if enabled else "disabled")
        if len(selected) == 1:
            i = int(selected[0])
            self.detail.set(self.details.get(i, str(self.sources[i])))
        elif selected:
            self.detail.set(f"{len(selected)} files selected")
        else:
            self.detail.set("Select a file to see its path or error." if self.sources else "")

    def start(self):
        if self.running or not self.sources or not self.folder.get():
            return
        try:
            self.batch = Batch(tuple(self.sources), Path(self.folder.get()))
        except (OSError, RuntimeError) as exc:
            messagebox.showerror("Could not start the converter", str(exc), parent=self)
            return
        self.running = True
        self._refresh()
        self.saved = self.failed = 0
        self.add_button.configure(state="disabled")
        self.folder_button.configure(state="disabled")
        self.action.configure(text="Cancel", command=self.cancel)
        self.status.configure(text="Starting…")
        self.after(50, self._poll)

    def cancel(self):
        if self.running:
            self.batch.cancel()
            self.status.configure(text="Stopping…")
            self.action.configure(state="disabled")

    def _poll(self):
        if not self.batch.poll(self._update_file):
            self.after(50, self._poll)
            return

        self.running = False
        if self.close_when_done:
            self.winfo_toplevel().destroy()
            return
        skipped = len(self.sources) - self.saved - self.failed
        for i in range(len(self.sources) - skipped, len(self.sources)):
            self.files.set(str(i), "result", "Cancelled" if self.batch.stopping else "Interrupted")
        summary = f"{self.saved} saved"
        if self.failed:
            if self.files.selection():
                self.files.see(self.files.selection()[0])
            summary += f"   ·   {self.failed} failed"
        if skipped:
            summary += f"   ·   {skipped} stopped"
        self.status.configure(text=summary)
        self.add_button.configure(state="normal")
        self.folder_button.configure(state="normal")
        self.action.configure(state="normal", text="Convert", command=self.start)
        self._selection()

    def _update_file(self, update: Update):
        i = update.index
        self.files.set(str(i), "result", update.status)
        if update.output:
            self.saved += 1
            self.details[i] = f"{self.sources[i]}  →  {update.output}"
        elif update.detail:
            self.failed += 1
            self.files.item(str(i), tags=("failure",))
            self.details[i] = update.detail
            if self.failed == 1 and not self.files.selection():
                self.files.selection_set(str(i))
        elif update.status == "Reading PDF":
            self.files.see(str(i))
            if not self.batch.stopping:
                self.status.configure(text=f"Converting file {i + 1} of {len(self.sources)}")
        self.progress.configure(value=self.saved + self.failed)
        if str(i) in self.files.selection():
            self._selection()
