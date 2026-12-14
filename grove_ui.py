"""Panda Home presentation. Logging and navigation remain in WaterPet."""
from datetime import datetime, timedelta
from tkinter import ttk
import tkinter as tk
import time
from PIL import Image, ImageTk, ImageDraw, ImageOps, ImageFilter
from studio_visuals import COLORS as C
from grove_motion import SIP, cel
from seasonal_themes import THEMES

def nav_icon(i,color):
    image=Image.new('RGBA',(120,80))
    d=ImageDraw.Draw(image)
    def path(*pts):
        d.line([(x*4,y*4) for x,y in pts],fill=color,width=7,joint='curve')
    def oval(l,t,r,b):
        d.ellipse((l*4,t*4,r*4,b*4),outline=color,width=7)
    if i==0:
        path((2,9),(10,2),(18,9),(18,18),(12,18),(12,12),(8,12),(8,18),(2,18),(2,9))
    elif i==1:
        oval(2,2,19,19)
        path((10,5),(10,11),(14,13))
    elif i==2:
        d.arc((16,12,64,60),180,360,color,7)
        path((4,9),(4,11),(2,15),(18,15),(16,11),(16,9))
        path((8,18),(12,18))
    elif i==3:
        for y,x in [(5,7),(14,13)]:
            path((1,y),(x-3,y))
            path((x+3,y),(19,y))
            oval(x-3,y-3,x+3,y+3)
    elif i==4:
        oval(1,1,19,19)
        d.polygon([(32,22),(58,40),(32,58)],fill=color)
    elif i==5:
        path((1,11),(5,11),(8,3),(12,17),(15,9),(19,9))
    else:
        path((3,19),(14,7))
        path((4,15),(3,10),(6,6),(17,2),(17,11),(14,15),(10,16),(4,15))
    return ImageTk.PhotoImage(image.resize((30,20),Image.Resampling.LANCZOS))


def build_brand(pet,rail):
    portrait = pet.grove.sips[0].crop((25,16,155,108))
    badge=Image.new('RGBA',(108,108))
    ImageDraw.Draw(badge).ellipse((0,0,107,107),fill='#D2EDDA')
    badge.alpha_composite(portrait,(-11,14))
    mask=Image.new("L",badge.size)
    ImageDraw.Draw(mask).ellipse((0,0,107,107),fill=255)
    badge.putalpha(mask)
    pet.brand=ImageTk.PhotoImage(badge.resize((43,43),Image.Resampling.LANCZOS))
    tk.Label(rail, image=pet.brand, compound='left',text='  Water Panda',fg='#FFFFFF',bg=C['rail'],
             font=('Segoe UI',-18,'bold')).pack(anchor='w',padx=12,pady=(22,22))
    tk.Frame(rail,bg='#376052',height=1).pack(fill='x',padx=18,pady=(0,16))


THUMBS = {'feed':'eat_bamboo_2','walk':'walk_3','run':'run_3','jump':'jump_4','cursor_follow':'cursor_follow_0',
    'cursor_avoid':'run_left_3','log':'balance_on_log_1','bamboo_hang':'bamboo_hang_1','kung_fu':'kung_fu_1',
    'wind_down':'sleep_0','meditate':'meditate_0','groom':'wash_face_1','forward_roll':'forward_roll_3',
    'petting':'petting_1','water':'water_offer_7','movement':'hula_hoop_3','peekaboo':'bashful_0',
    'mirror':'mirror_1','boo':'mirror_3','kungfu_story':'kung_fu_2','snack_story':'dumpling_balance_0',
    'staff_practice':'staff_ready_0','balance_story':'balance_on_log_2','shadow_game':'shadow_look_0'}

def activity_icon(pet,key):
    source = pet.image_pil.get('pack_'+THUMBS.get(key,key+'_0'),pet.grove.faces[0])
    if key=='lemon_break':
        source=pet.grove.sips[0]
    if key in ('meditate','log'):
        source=pet.image_pil['scene_'+key+'_0']
    icon=Image.new('RGBA',(66,54))
    icon.alpha_composite(source.resize((54,54),Image.Resampling.LANCZOS),(0,0))
    photo=ImageTk.PhotoImage(icon)
    pet.activity_art.append(photo)
    return photo


def preview_theme(pet):
    if not hasattr(pet,'look_strip') or not hasattr(pet,'grove'):
        return
    strip=pet.look_strip
    for child in strip.winfo_children():
        child.destroy()
    theme=pet._current_theme()
    pet.looks=[]
    for idx in (0,3,5):
        art=pet.grove.dressed(pet,idx,theme)
        pet.looks.append(ImageTk.PhotoImage(art.resize((88,88),Image.Resampling.LANCZOS)))
        ttk.Label(strip,image=pet.looks[-1]).pack(side='left')
    ttk.Label(strip,text=THEMES[theme][0],style='CardTitle.TLabel').pack(side='left',padx=8)


class Grove(tk.Canvas):
    responsive=True
    def __init__(self,parent,pet):
        super().__init__(parent,bg=C['surface'],highlightthickness=0,width=1,height=212)
        self.pet=pet
        with Image.open(pet.app_dir/'assets'/'grove.webp') as im:
            self.land=im.convert("RGBA")
        self.message=''
        self.expires=0
        self.start=None
        self.last=''
        self.cache={}
        self.timer=None
        self.previous=None
        self.bind('<Configure>',self.resize)
        self.bind('<Map>',self.play)
        self.bind('<Unmap>',self.stop)
        self.bind('<Destroy>',self.stop)

    def resize(self,event):
        w,h=event.width,event.height
        if w<100 or h<80:
            return
        self.delete('all')
        art=self.land.resize((w,h), Image.Resampling.LANCZOS)
        r=18
        alpha=Image.new('L',(w*2,h*2))
        ImageDraw.Draw(alpha).rounded_rectangle((0,0,w*2-1,h*2-1),radius=r*2,fill=255)
        art.putalpha(alpha.resize((w,h),Image.Resampling.LANCZOS))
        self.bg=ImageTk.PhotoImage(art)
        self.create_image(0,0,image=self.bg,anchor='nw')
        self.center=int(w*.795)
        self.size=min(208,int(w*.43))
        shadow=Image.new('RGBA',(150,26))
        ImageDraw.Draw(shadow).ellipse((17,8,133,18),fill=(18,63,36,112))
        self.shadow=ImageTk.PhotoImage(shadow.filter(ImageFilter.GaussianBlur(3)))
        self.create_image(self.center,h-19,image=self.shadow)
        self.figure=self.create_image(self.center,h-10,anchor='s')
        self.previous=None
        self.redraw()

    def refresh(self,rows):
        self.last="Ready for your first sip"
        if rows:
            try:
                when=datetime.fromisoformat(rows[0][0])
                if when.date()==datetime.now().date():
                    self.last="Last sip at "+when.strftime('%I:%M %p').lstrip('0')
            except ValueError:
                pass
        self.redraw()

    def notice(self,msg):
        self.message=msg
        self.expires=time.monotonic()+3.6
        self.redraw()

    def cheers(self,amount):
        self.start=time.monotonic()
        self.notice(f'+{amount} ml logged')

    def play(self,event=None):
        if self.timer is None:
            self.tick()

    def stop(self,event=None):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer=None

    def tick(self):
        self.timer=None
        if self.winfo_ismapped():
            notebook=getattr(self.pet,'studio_notebook',None)
            if notebook is None or notebook.current==0:
                self.redraw()
            self.timer=self.after(85,self.tick)

    def redraw(self):
        if not hasattr(self,'figure'):
            return
        now=time.monotonic()
        t=now-self.start if self.start is not None else -1
        index=cel(SIP,t) if 0<=t<SIP[-1][0] else 0
        key=(index,self.size)
        if key not in self.cache:
            if len(self.cache)>12:
                self.cache.clear()
            sprite=self.pet.grove.sips[index].resize((self.size,self.size),Image.Resampling.LANCZOS)
            self.cache[key]=ImageTk.PhotoImage(sprite)
        self.current=self.cache[key]
        self.itemconfigure(self.figure,image=self.current)
        text=self.message if now<self.expires else self.last
        today=datetime.now()
        stamp=(text,today.date(),self.pet.today_total_cache)
        if stamp==self.previous:
            return
        self.previous=stamp
        self.delete("copy")
        x=26 if self.winfo_width()>490 else 16
        def line(y,label,size,weight='normal',color='#133D33'):
            self.create_text(x,y,text=label,font=('Segoe UI',-size,weight),fill=color,
                             tags=('copy',),anchor='w')
        line(35,today.strftime('%a, %d %B').upper(),12,'bold','#295946')
        line(78,'Water today',21,'bold')
        line(119,f'{self.pet.today_total_cache:,} ml',42 if self.winfo_width()>480 else 32,'bold')
        line(172,text,14,'bold' if now<self.expires else 'normal')


def render_chart(canvas,totals):
    canvas.delete("all")
    w=max(160,canvas.winfo_width())
    today=datetime.now().date()
    days=[today-timedelta(days=i) for i in range(6,-1,-1)]
    amounts=[max(0,int(totals.get(d.isoformat(),0))) for d in days]
    peak=max(1,*amounts)
    step=(w-10)/7
    thick=min(29,max(9,int(step*.49)))
    for j,(day,v) in enumerate(zip(days,amounts)):
        x=5+step*(j+.5)
        y=125
        canvas.create_line(x,32,x,y,fill='#EEF3ED',width=thick,capstyle='round')
        if v:
            top=y-(y-32)*v/peak
            canvas.create_line(x,top,x,y,fill='#14614C' if j==6 else '#73B59B',width=thick,capstyle='round')
            label=str(v) if v<10000 or step>50 else f'{v/1000:.1f}k'
            canvas.create_text(x,top-thick/2-9,text=label,fill=C['text'],font=('Segoe UI',-11,'bold'))
        canvas.create_text(x,158,text=day.strftime('%a'),font=('Segoe UI',-12,'bold' if j==6 else 'normal'),
                           fill=C['accent'] if j==6 else C['muted'])


def build_home(pet, parent):
    pet.companion_card=Grove(parent,pet)
    pet.companion_card.pack(fill='x')
    tools=ttk.Frame(parent)
    tools.pack(fill='x',pady=(14,18))
    tools.columnconfigure((0,1,2),weight=1,uniform='log')
    pet.sip_buttons=[]
    for i,ml in enumerate((100,200,300)):
        b=ttk.Button(tools,text=f'+ {ml} ml',style='Accent.TButton' if i==1 else 'TButton',
                     command=lambda amount=ml:pet._log_home_water(amount))
        b.grid(row=0,column=i,sticky='ew',padx=(0 if not i else 5,0 if i==2 else 5))
        pet.sip_buttons.append(b)
    panels=ttk.Frame(parent)
    panels.responsive=True
    panels.pack(fill='x')
    def panel():
        return tk.Frame(panels,bg='white',highlightbackground='#DFE7DE',highlightthickness=1,padx=15,pady=12)
    chart=panel()
    recent=panel()
    def heading(frame,title):
        return tk.Label(frame,text=title,bg='white',fg=C['text'],font=('Segoe UI',-19,'bold'),anchor='w')
    pet.today_label=heading(chart,'Your week')
    pet.today_label.pack(fill='x')
    pet.summary_label=tk.Label(chart,text='',fg=C['muted'],bg='white',anchor='w',font=('Segoe UI',-12),justify='left')
    pet.summary_label.pack(fill='x',pady=(2,6))
    chart.bind('<Configure>',lambda e:pet.summary_label.configure(wraplength=max(100,e.width-32)))
    pet.chart_canvas=tk.Canvas(chart,height=173,width=1,bg='white',highlightthickness=0)
    pet.chart_canvas.responsive=True
    pet.chart_canvas.pack(fill='x')
    pet.chart_canvas.bind('<Configure>',lambda e:pet._draw_week_chart(getattr(pet,'_week_totals',{})))
    heading(recent,'Recent sips').pack(fill='x',pady=(0,8))
    ttk.Style().configure('Sip.Treeview',font=('Segoe UI',-13),rowheight=40)
    pet.entry_tree=ttk.Treeview(recent,columns=('time','amount'),show='tree',height=3,style='Sip.Treeview',selectmode='none')
    pet.entry_tree.column('#0',width=0,minwidth=0,stretch=False)
    pet.entry_tree.column('time',width=120,minwidth=55,anchor='w')
    pet.entry_tree.column('amount',width=65,minwidth=50,anchor='e')
    pet.entry_tree.tag_configure('stripe',background='#F3F7F4')
    pet.entry_tree.pack(fill='x')
    pet.empty_label=tk.Label(recent,text="Log a sip above to start.",bg='white',fg=C['muted'],font=('Segoe UI',-13))
    ttk.Button(recent,text="Water history  →",command=lambda:pet.studio_notebook.select(1)).pack(side='bottom',fill='x',pady=(8,0))
    def layout(event):
        wide=event.width>=650
        panels.columnconfigure(0,weight=55,minsize=0,uniform='split' if wide else '')
        panels.columnconfigure(1,weight=45 if wide else 0,minsize=0,uniform='split' if wide else '')
        chart.grid(row=0,column=0,sticky='nsew',padx=(0,6 if wide else 0))
        recent.grid(row=0 if wide else 1,column=1 if wide else 0,sticky='nsew',
                    padx=(6 if wide else 0,0),pady=(0 if wide else 12,0))
    panels.bind('<Configure>',layout)
    chart.grid(row=0,column=0,sticky='nsew')
    recent.grid(row=1,column=0,sticky='nsew')
    panels.columnconfigure(0,weight=1)

