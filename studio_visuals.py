"""Warm, accessible Panda Home styling and shared character presentation."""
from __future__ import annotations
import math
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from PIL import Image, ImageTk

COLORS = {
    'window': '#F5F3ED', 'rail': '#EEEFE6', 'surface': '#FAF9F5',
    'surface_hover': '#E5EDE2', 'border': '#DCE2D7', 'text': '#25392F',
    'muted': '#5C6D62', 'accent': '#326D53', 'accent_hover': '#2B614A',
    'aqua': '#68A98C', 'danger': '#AD4F57', 'card': '#FFFFFF',
}


def configure_studio(style):
    """Override native chrome consistently, including disabled and focus states."""
    c = COLORS
    for name in ('TLabel', 'Sub.TLabel', 'CardSub.TLabel'):
        style.configure(name, font=('Segoe UI', 11))
    style.configure('Hero.TLabel', font=('Segoe UI', 26, 'bold'))
    style.configure('CardTitle.TLabel', font=('Segoe UI', 16, 'bold'))
    style.configure('TButton', padding=(16, 11), font=('Segoe UI', 10), relief='flat')
    style.configure('Accent.TButton', padding=(16, 11), foreground='#FFFFFF', font=('Segoe UI', 10, 'bold'))
    style.map('Accent.TButton', foreground=[('disabled', '#89998F'), ('!disabled', '#FFFFFF')])
    style.map('TButton', foreground=[('disabled', '#89998F'), ('!disabled', c['text'])])
    style.configure('TCheckbutton', font=('Segoe UI', 11), padding=(0, 7))
    style.configure('Treeview', rowheight=38, font=('Segoe UI', 10), relief='flat',
                    borderwidth=0, bordercolor=c['surface'], lightcolor=c['surface'], darkcolor=c['surface'])
    style.layout('Treeview', [('Treeview.treearea', {'sticky': 'nswe'})])
    style.configure('Treeview.Heading', font=('Segoe UI', 10, 'bold'), padding=(12, 10),
                    background=c['surface_hover'], foreground=c['muted'], relief='flat')
    style.map('Treeview', background=[('selected', c['accent'])], foreground=[('selected', '#FFFFFF')])
    for direction in ('Vertical', 'Horizontal'):
        style.configure(f'{direction}.TScrollbar', background='#BBCABD', troughcolor=c['surface'],
                        bordercolor=c['surface'], arrowcolor=c['muted'], width=10,
                        lightcolor=c['surface'], darkcolor=c['surface'], arrowsize=10)
    style.configure('TEntry', padding=10, font=('Segoe UI', 11))
    style.configure('TCombobox', padding=9, font=('Segoe UI', 11))


def breathing_pose(sprite, phase, binary_alpha=True):
    """Subpixel breathing with a fixed floor; retain the reviewed face and outfit."""
    result = Image.new('RGBA', sprite.size)
    box = sprite.getchannel('A').getbbox()
    if not box:
        return result
    crop = sprite.crop(box)
    # Less than 1.5% expansion avoids a jumping head or sliding feet.
    scale = (1 - math.cos(phase * math.tau)) / 2
    height = crop.height * (1 + .014 * scale)
    width = crop.width * (1 - .004 * scale)
    cx = (box[0] + box[2]) / 2
    top = box[3] - height
    # Sample the original directly, including fractional movement.
    result = sprite.transform(sprite.size, Image.Transform.AFFINE,
        (crop.width / width, 0, box[0] - (cx-width/2)*crop.width/width,
         0, crop.height / height, box[1] - top*crop.height/height),
        resample=Image.Resampling.BICUBIC)
    if binary_alpha:
        result.putalpha(result.getchannel('A').point(lambda a: 255 if a >= 128 else 0))
    return result


class CompanionCard(tk.Canvas):
    """A live companion, today's total and a compact welcome in one hero card."""
    def __init__(self, parent, pet):
        super().__init__(parent, height=200, bg=COLORS['surface'], highlightthickness=0)
        self.pet = pet
        self.photo = None
        self._timer = None
        self._photos = {}
        self._title_font = tkfont.Font(self, family="Segoe UI", size=27, weight="bold")
        self.bind('<Configure>', lambda e: self.draw())
        self.bind('<Map>', self._start)
        self.bind('<Unmap>', self._stop)
        self.bind('<Destroy>', self._stop)

    def _start(self, event=None):
        if self._timer is None:
            self._animate()

    def _stop(self, event=None):
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer = None

    def _animate(self):
        self._timer = None
        if self.winfo_exists() and self.winfo_ismapped():
            self.draw()
            self._timer = self.after(100, self._animate)

    def draw(self):
        self.delete('all')
        w = max(260, self.winfo_width())
        compact = w < 510
        self.configure(height=200)
        c = COLORS
        self.create_rectangle(0, 0, w, 225, fill='#E7EEE1', outline='')
        art_x = w - (72 if compact else 110)
        self.create_oval(art_x-82, 4, art_x+82, 180, fill='#D8E6D2', outline='')
        self.create_oval(art_x-58, 180, art_x+58, 190, fill='#C5D5BD', outline='')
        theme = self.pet._current_theme()
        phase = int(time.monotonic() % 4.8 / 4.8 * 24)
        size = 130 if compact else 175
        key = (theme, phase, size)
        if key not in self._photos:
            raw = self.pet.image_pil['pack_happy_idle_0']
            dressed = raw if theme == 'classic' else self.pet.wardrobe.dress(raw, theme, 'pack_happy_idle_0')
            image = breathing_pose(dressed, phase/24, binary_alpha=False)
            image = image.resize((size,size), Image.Resampling.LANCZOS)
            self._photos[key] = ImageTk.PhotoImage(image)
            if len(self._photos) > 96:
                self._photos = {key: self._photos[key]}
        self.photo = self._photos[key]
        self.create_image(art_x, 183, image=self.photo, anchor='s')
        text_width = max(120, w - (170 if compact else 230))
        self.create_text(24, 26, anchor='nw', text='YOUR LITTLE DAILY COMPANION',
                         fill=c['accent'], font=('Segoe UI', 8, 'bold'), width=text_width)
        self._title_font.configure(size=21 if compact else 27)
        title = f'Hello, {self.pet.pet_name.get()}.'
        while self._title_font.measure(title) > text_width and len(title) > 8:
            title = title.rstrip('…')[:-1] + '…'
        self.create_text(24, 54, anchor='nw', text=title,
                         fill=c['text'], font=self._title_font)
        self.create_text(24, 104, anchor='nw', text='A little pause. A sip of water.\nA moment for you.',
                         fill=c['muted'], font=('Segoe UI', 10), width=text_width)
        self.create_text(24, 160, anchor='nw', text=f'{self.pet.today_total_cache:,} ml today',
                         fill=c['accent'], font=('Segoe UI', 15, 'bold'), width=text_width)
