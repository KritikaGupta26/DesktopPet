"""One scrollable, responsive viewport for every Panda Home page."""
import tkinter as tk
from tkinter import ttk


class HomePage(ttk.Frame):
    def __init__(self, parent, background, style="Glass.TFrame", padding=(4, 4, 12, 20), fit_width=False):
        super().__init__(parent, style=style)
        self.fit_width = fit_width
        self.auto_hide_scrollbar = style != "Rail.TFrame"
        self.canvas = tk.Canvas(self, bg=background, highlightthickness=0,
                                borderwidth=0, width=1, height=1, yscrollincrement=24)
        self.vertical = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.vertical.set, xscrollcommand=self.horizontal.set)
        if style == "Rail.TFrame":
            self.vertical.configure(style="Rail.Vertical.TScrollbar")
        self.vertical.grid(row=0, column=1, sticky="ns")
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.body = ttk.Frame(self.canvas, style=style, padding=padding)
        self.item = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._layout)
        self.canvas.bind("<Configure>", self._layout)

    def _layout(self, event=None):
        width = max(1, self.canvas.winfo_width())
        def wrap(widget):
            for child in widget.winfo_children():
                if getattr(child, "responsive", False):
                    continue
                if isinstance(child, (ttk.Label, tk.Label)) and not child.cget("width") and not child.cget("image"):
                    child.configure(wraplength=max(100, width - 32))
                if isinstance(child, ttk.Treeview):
                    columns = child.cget("columns")
                    available = max(100, width - 24)
                    weights = [2 if col in ("time", "title", "message") else 1 for col in columns]
                    for col, weight in zip(columns, weights):
                        child.column(col, width=max(40, int(available * weight / sum(weights))), minwidth=40, stretch=True)
                elif isinstance(child, tk.Canvas) and not getattr(child, "responsive", False):
                    child.configure(width=max(100, width - 24))
                wrap(child)
        if width > 80:
            wrap(self.body)
        needed = width if self.fit_width else self.body.winfo_reqwidth()
        self.canvas.itemconfigure(self.item, width=max(width, needed))
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        if not self.auto_hide_scrollbar or self.body.winfo_reqheight() > self.canvas.winfo_height() + 2:
            self.vertical.grid(row=0, column=1, sticky="ns")
        else:
            self.vertical.grid_remove()
            self.canvas.yview_moveto(0)
        if needed > width + 2:
            self.horizontal.grid(row=1, column=0, sticky="ew")
        else:
            self.horizontal.grid_remove()
            self.canvas.xview_moveto(0)

    def wheel(self, event):
        if event.delta:
            units = -max(1, round(abs(event.delta) / 120)) * (1 if event.delta > 0 else -1)
        else:
            units = -1 if event.num == 4 else 1
        self.canvas.yview_scroll(units, "units")
        return "break"


def bind_page_wheel(window, pages):
    """Window-level routing also works over newly added controls and empty space."""
    def wheel(event):
        widget = event.widget
        while widget is not None:
            for page in pages:
                if widget is page or widget is page.body or widget is page.canvas:
                    return page.wheel(event)
            widget = getattr(widget, "master", None)
    tag = "PandaHomeWheel" + str(window.winfo_id())
    for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        window.bind_class(tag, sequence, wheel)
    def install(widget):
        tags = widget.bindtags()
        if tag not in tags:
            widget.bindtags((tags[0], tag, *tags[1:]))
        for child in widget.winfo_children():
            install(child)
    install(window)
    window.bind("<Map>", lambda event: install(event.widget), add="+")
