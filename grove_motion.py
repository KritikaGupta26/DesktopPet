"""Mochi's anchored expression and lemon-water animation tracks."""
import time
from pathlib import Path
from PIL import Image, ImageTk
from collections import OrderedDict

# Each track is (end time in seconds, cel). Holds are deliberately asymmetric.
IDLE = ((2.6,0),(2.76,1),(4.9,0),(5.14,2),(6.5,3),(6.78,2),(8.9,0),
        (9.07,1),(9.28,0),(9.43,1),(12.,0))
WAVE = ((.17,4),(.44,5),(.63,4),(.92,5),(1.09,4),(1.26,1),(1.48,0))
SIP = ((.53,0),(.91,1),(1.67,2),(1.93,1),(2.18,0),(3.03,3),(3.6,0))

def cel(track, t):
    return next((i for end,i in track if t < end), track[-1][1])

def expression(t, since_enter=None):
    if since_enter is not None and 0 <= since_enter < WAVE[-1][0]:
        return cel(WAVE, since_enter)
    return cel(IDLE,t % IDLE[-1][0])

def asset_path(assets, name):
    # Prefer the packaged textures even in a directory upgraded from PNG-only v39.
    texture = assets / (name+'.webp')
    return texture if texture.is_file() else assets/(name+'.png')

def frames(assets, stem):
    cols = 3 if stem == 'greeting' else 2
    with Image.open(assets / (stem+'.webp')) as atlas:
        width, height = atlas.width//cols, atlas.height//2
        result = []
        for i in range(cols*2):
            x,y = i%cols*width, i//cols*height
            frame = atlas.crop((x,y,x+width,y+height))
            box = frame.getchannel('A').point(lambda a: 255 if a>=112 else 0).getbbox()
            # The feet, not the head or the raised paw, define the pivot.
            foot = frame.getchannel('A').crop((0,box[3]-40,width,box[3])).point(
                lambda a:255 if a>=128 else 0).getbbox()
            px = (foot[0]+foot[2])/2
            s = .325 if cols==3 else .259
            if cols==2:
                # Align the fixed feet of the seated cels independently of the scarf.
                px = (box[0]+box[2])/2
            scaled = frame.resize((round(width*s),round(height*s)),Image.Resampling.LANCZOS)
            out = Image.new('RGBA',(180,180))
            out.alpha_composite(scaled,(round(90-px*s),172-round(box[3]*s)))
            result.append(out)
        return result

def keyed(image):
    sprite=image.copy()
    sprite.putalpha(sprite.getchannel('A').point(lambda a:255 if a>=128 else 0))
    return sprite

class GroveMotion:
    def __init__(self,assets):
        self.faces = [keyed(x) for x in frames(assets,'greeting')]
        self.sips = frames(assets,'lemon')
        self.base = {}
        self.photos = OrderedDict()
        self.hover_time = None

    def dressed(self,pet,index,theme):
        if (theme,index) not in self.base:
            sprite = self.faces[index]
            self.base[theme,index] = pet.wardrobe.dress(sprite,theme,'grove_'+str(index))
        return self.base[theme,index]

    def standing(self,pet,breath):
        now = time.monotonic()
        wave_time = now-self.hover_time if self.hover_time is not None else None
        index = expression(now-pet.animation_epoch,wave_time)
        theme = pet._current_theme()
        phase = int(now*5)%24
        key = (theme,index,phase)
        if key not in self.photos:
            self.photos[key] = ImageTk.PhotoImage(breath(self.dressed(pet,index,theme),phase/24))
            if len(self.photos)>128:
                self.photos.popitem(last=False)
        self.photos.move_to_end(key)
        return self.photos[key]

    def drink(self,pet,elapsed):
        index = cel(SIP,elapsed)
        key = ('lemon',index)
        if key not in self.photos:
            self.photos[key] = ImageTk.PhotoImage(keyed(self.sips[index]))
        pet.canvas.create_image(90,94,image=self.photos[key],tags=('lemon_sip',))
        if index == 3:
            for x,y,d in [(27,74,0),(150,43,.18),(142,94,.28)]:
                k=(elapsed-2.18-d)/.55
                if 0<k<1:
                    r=6*(1-abs(2*k-1))
                    y-=k*15
                    pet.canvas.create_polygon(x,y-r,x+r*.27,y-r*.27,x+r,y,x+r*.27,y+r*.27,
                        x,y+r,x-r*.27,y+r*.27,x-r,y,x-r*.27,y-r*.27,fill='#FFC75B',outline='')

