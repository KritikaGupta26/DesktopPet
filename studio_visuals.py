"""Warm, accessible Panda Home styling and shared character presentation."""
from __future__ import annotations
import math
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from PIL import Image, ImageTk, ImageDraw

COLORS = {
    'window': '#F5F3ED', 'rail': '#153E35', 'surface': '#F6F8F4',
    'surface_hover': '#E5EDE2', 'border': '#DCE2D7', 'text': '#25392F',
    'muted': '#5C6D62', 'accent': '#326D53', 'accent_hover': '#2B614A',
    'nav_active':'#133D33', 'nav_bg':'#BBE9D4', 'nav_text':'#D8EAE0', 'aqua': '#68A98C', 'danger': '#AD4F57', 'card': '#FFFFFF',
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
    return soft_controls(style)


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


def soft_controls(style):
    photos = []
    def shape(w,h,color,edge,knob=None):
        im = Image.new("RGBA",(w*4,h*4))
        d=ImageDraw.Draw(im)
        d.rounded_rectangle((0,0,w*4-1,h*4-1),min(44,h*2-1),fill=color,outline=edge,width=4)
        if knob is not None:
            x = (w-h)*4 if knob else 0
            d.ellipse((x+11,11,x+h*4-12,h*4-12),'white')
        art=im.resize((w,h),Image.Resampling.LANCZOS)
        if knob is not None:
            padded=Image.new("RGBA",(w+9,h))
            padded.alpha_composite(art)
            art=padded
        photo=ImageTk.PhotoImage(art)
        photos.append(photo)
        return photo
    style.configure("Rail.Vertical.TScrollbar",background="#326051",troughcolor=COLORS["rail"],
                    bordercolor=COLORS["rail"],arrowcolor="#7B9D8D",arrowsize=6,
                    lightcolor=COLORS["rail"],darkcolor=COLORS["rail"])
    for name, base, active, edge, fg in [
            ("TButton","#E2EFE8","#D0E7DA","#D5E7DA","#184737"),
            ("Accent.TButton","#145E4E","#0C493B","#145E4E","#FFFFFF"),
            ("Pose.TButton","#FFFFFF","#E3F3E9","#DEE7DE","#163F33")]:
        element="Grove"+name
        if element not in style.element_names():
            style.element_create(element,'image',shape(28,28,base,edge),
                ('disabled',shape(28,28,'#E5EAE5','#D9DED9')),
                ('pressed',shape(28,28,active,'#609D83')),
                ('active',shape(28,28,active,edge)),
                ('focus',shape(28,28,base,'#499F83')),border=12,sticky='nsew')
        style.layout(name,[(element,{'sticky':'nsew','children':[
            ('Button.padding',{'sticky':'nsew','children':[('Button.label',{'sticky':'nsew'})]})]})])
        pose=name=="Pose.TButton"
        style.configure(name,anchor="w" if pose else "center",font=("Segoe UI",-14,"bold"),
                        width=0, padding=(6,1 if pose else 3), foreground=fg,background=COLORS["surface"])
        style.map(name,background=[("!disabled",COLORS["surface"])],foreground=[('disabled','#78887D'),('!disabled',fg)])
    if 'GroveToggle' not in style.element_names():
        style.element_create('GroveToggle','image',shape(34,20,'#9BAFA4','#91A79B',False),
            ('selected',shape(34,20,'#197360','#197360',True)),sticky='w')
    style.layout('TCheckbutton',[('Checkbutton.padding',{'sticky':'nswe','children':[
        ('GroveToggle',{'side':'left','sticky':'w'}),
        ('Checkbutton.focus',{'side':'left','sticky':'w','children':[('Checkbutton.label',{'sticky':'w'})]})]})])
    style.configure('TCheckbutton',font=('Segoe UI',-14),padding=(0,5))
    style.configure("TEntry",fieldbackground="white",insertcolor=COLORS["text"])
    style.map("TCombobox",fieldbackground=[("readonly","white")])
    style.configure("Treeview",background="white",fieldbackground="white")
    style.configure("CardSub.TLabel",font=("Segoe UI",-13))
    style.configure("Sub.TLabel",font=("Segoe UI",-14))
    style.configure("Hero.TLabel",font=("Segoe UI",-27,"bold"))
    style.configure("CardTitle.TLabel",font=("Segoe UI",-18,"bold"))
    return photos
