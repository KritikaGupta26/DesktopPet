"""Fit shaded costume components to each animated body, preserving foreground paws."""
from collections import OrderedDict
import math
from ghost_cloak import dress_ghost
from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageFilter


# Reviewed source coordinates: inner linings belong behind the panda, not on
# top of its face/chest. Coordinates are fractions of each original cutout.
REAR_SURFACES = {
    ("navratri", "front"): ((.29,.04),(.71,.04),(.59,.97),(.43,.97)),
    ("navratri", "profile"): ((.26,.24),(.48,.20),(.61,.30),(.62,.49),(.53,.61),(.33,.58),(.23,.44)),
    ("diwali", "front"): ((.29,.01),(.72,.01),(.64,.065),(.40,.065)),
    ("diwali", "profile"): ((.25,.01),(.61,.01),(.54,.06),(.32,.06)),
    ("holi", "front"): ((.30,.01),(.70,.01),(.61,.07),(.41,.07)),
    ("krishna", "front"): ((.29,.02),(.71,.02),(.54,.35),(.46,.35)),
    ("krishna", "profile"): ((.11,.22),(.25,.18),(.37,.26),(.39,.42),(.28,.55),(.13,.49),(.07,.35)),
    ("new_year", "front"): ((.30,.01),(.71,.01),(.62,.095),(.40,.095)),
    ("new_year", "profile"): ((.12,.25),(.26,.22),(.39,.33),(.40,.46),(.30,.59),(.14,.53),(.08,.39)),
    ("ganesh", "front"): ((.31,.015),(.70,.015),(.58,.13),(.41,.13)),
    ("ganesh", "profile"): ((.12,.21),(.26,.18),(.38,.27),(.39,.42),(.28,.54),(.13,.48),(.07,.34)),
    ("navratri", "head_profile"): ((.70,.67),(.98,.64),(.92,.99),(.76,.91)),
}


def front_surface(part, theme, name):
    """Remove occluded rear source surfaces before fitting, without repainting."""
    polygon = REAR_SURFACES.get((theme, name))
    if not polygon:
        return part
    out = part.copy()
    mask = out.getchannel("A")
    ImageDraw.Draw(mask).polygon([(round(x*part.width), round(y*part.height)) for x,y in polygon], fill=0)
    out.putalpha(mask)
    return out


# (brim centre x, inner seam y, width/head width, correction in degrees).
# Measurements are on the visible front band, excluding pom-poms and tails.
BRIMS = {
    "christmas": ((.63,.53,.89,-9),(.63,.53,.78,-9)),
    "winter":    ((.50,.60,.82,0),(.50,.60,.84,-2)),
    "summer":    ((.57,.46,1.07,-4),(.57,.46,1.03,-5)),
    "navratri":  ((.50,.59,.84,0),(.50,.59,.73,-3)),
    "krishna":   ((.50,.69,.58,0),(.50,.69,.57,-14)),
    "birthday":  ((.50,.93,.46,0),(.50,.93,.45,-7)),
    "new_year":  ((.50,.77,.48,0),(.50,.77,.44,-8)),
}

# The centre of the chest does not track the direction of a turning face.
# Positive angles tip the left ear down. Values follow the original pose order.
TILTS = {
    "grove": (7,7,14,21,7,5),
    "pack_water_offer": (12,12,12,10,8,5,0,0),
    "pack_alternate_offer": (5,10,12,12,12,7),
    "pack_fetch": (-12,-11,8,5,0,3,7,0),
    "pack_jump": (8,8,11,16,16,14,9,4),
    "pack_wave": (6,-13,-26,-20),
    "pack_petting": (6,24,-23,-7),
    "pack_cursor_follow": (0,14,16,16),
    "pack_cursor_avoid": (15,19,14,14),
    "pack_bored_shuffle": (0,0,-8,-10,-12,-12),
    "pack_drink_water": (5,13,13,15,10,2),
    "pack_bamboo_hang": (27,23,22,26,29,18),
    "pack_alternate_hoop": (0,13,-11,5,12,-9),
    "pack_hula_hoop": (4,15,-12,7,12,-12,6,11),
    "pack_dance": (6,15,22,3),
    "pack_lazy_stretch": (-7,12,-42,3),
    "pack_side_roll": (-14,50,-36,-34),
    "pack_sploot": (-7,-6,11,11),
    "pack_forward_roll": (5,8,0,-24,180,17,0,5),
    "pack_sleep": (18,)*6,
    "pack_wake_up": (32,27,7,3),
    "pack_snore_sleep": (39,)*4,
    "pack_mirror": (0,8,6,15,4,1,1,1),
    "scene_peekaboo": (6,7,0,23,0,-20,8,0),
}
# Forehead contact x/y and projected skull width in the 180px fitted frame.
# These poses expose a partial forehead or put the body above the head.
CROWNS = {
    "pack_sploot_0":(89,96,90), "pack_sploot_1":(88,111,91),
    "pack_sploot_2":(72,118,88), "pack_sploot_3":(79,120,86),
    "pack_side_roll_1":(56,98,84), "pack_side_roll_2":(126,89,77),
    "pack_side_roll_3":(125,110,80), "pack_lazy_stretch_2":(137,60,85),
    "pack_wake_up_0":(55,119,79), "pack_wake_up_1":(58,116,79),
    "pack_forward_roll_2":(90,62,97), "pack_forward_roll_3":(128,102,78), "pack_forward_roll_4":(91,151,97),
    "scene_peekaboo_3":(122,48,74), "scene_peekaboo_5":(222,48,74)
}


def profile_view(key):
    return key.startswith(("pack_walk_", "pack_run_", "pack_bored_shuffle_")) and key not in (
        "pack_bored_shuffle_0","pack_bored_shuffle_left_0")


def headgear_geometry(head, torso, cap_size, theme, key):
    """Return the brim contact point and the local face rotation."""
    hl,ht,hr,hb=head
    width,depth=hr-hl,hb-ht
    family,_,frame=key.replace("_left_","_").rpartition("_")
    angles=TILTS.get(family,())
    tilt=angles[int(frame)] if frame.isdigit() and int(frame)<len(angles) else 0
    if "_left_" in key:
        tilt=-tilt
    x=(hl+hr)/2-math.sin(math.radians(tilt))*width*.32
    y=ht+depth*(.20 if key.startswith("grove_") else .165)
    if profile_view(key):
        x=(hl+hr)/2 + (5 if "_left_" in key else -5)
        y=ht+depth*.195
    if key.startswith("pack_sleep_"):
        x,y,width=66,111,78
    if key.startswith("pack_snore_sleep_"):
        x,y,width=46,118,77
    x,y,width=CROWNS.get(key,(x,y,width))
    _,_,ratio,_=BRIMS[theme][int(profile_view(key))]
    w=max(12,round(width*ratio))
    h=max(10,round(w*cap_size[1]/cap_size[0]))
    if theme in ("birthday","new_year","krishna"):
        y-=1 if abs(tilt)<90 else -1
    if profile_view(key):
        x+=(-4 if "_left_" in key else 4)
        if theme=="winter":
            y+=3
        if key.startswith("pack_bored_shuffle_"):
            x+=(-3 if "_left_" in key else 3)
    return w,h,tilt,(x,y)


def knit_cap(cap):
    """Map the continuous front knit panel over the crown behind the ears.

    The old profile texture has an ear opening on the opposite side. In
    both views use the original middle panel, with the real ear above it.
    """
    result=Image.new("RGBA",cap.size)
    # The supplied pom is truncated at the top. Sample a round section
    # of its fleece and tuck its lower edge behind the band.
    pom=cap.crop((97,0,185,36)).resize((77,76),Image.Resampling.LANCZOS)
    circle=Image.new("L",pom.size)
    ImageDraw.Draw(circle).ellipse((0,0,76,75),fill=255)
    pom.putalpha(circle)
    result.alpha_composite(pom,(102,0))
    pixels=cap.load()
    target=result.load()
    for x in range(cap.width):
        u=(x-140)/140
        edge=math.sqrt(max(0,1-u*u))
        top=round(172-122*edge)
        bottom=round(181-41*edge)
        # Resample the fitted knitted fabric between its curved seams.
        xx=round(140+80*u)
        start=round(40+34*u*u)
        end=round(139+25*u*u)
        for y in range(top,bottom):
            yy=round(start+(end-start)*(y-top)/(bottom-top))
            target[x,y]=pixels[xx,yy]
    return result


def hat_layer(image,cap,head,torso,theme,key):
    """Resample around the inner brim. Keep it seated even at screen edges."""
    profile=profile_view(key)
    w,h,tilt,(x,y)=headgear_geometry(head,torso,cap.size,theme,key)
    u,v,_,offset=BRIMS[theme][int(profile)]
    left="_left_" in key
    if left:
        u=1-u
        offset=-offset
        cap=ImageOps.mirror(cap)
    radians=math.radians(tilt+offset)
    c,s=math.cos(radians),math.sin(radians)
    # Compress the crown into the free space above the forehead rather
    # than pushing its brim down across the eyes.
    if abs(c)>.65:
        avail=(y-3 if c>0 else image.height-y-3)
        room=max(8,avail-abs(s)*w*.16)
        if room<v*h*abs(c):
            scale=room/(v*h*abs(c))
            if theme in ("birthday","new_year","krishna"):
                w*=max(.70,scale)
            h*=max(.49,scale)
    sx,sy=cap.width/w,cap.height/h
    # Inverse affine lookup from canvas coordinates into the original texture.
    coeff=(c*sx,-s*sx,u*cap.width+(-x*c+y*s)*sx,
           s*sy,c*sy,v*cap.height+(-x*s-y*c)*sy)
    layer=cap.transform(image.size,Image.Transform.AFFINE,coeff,Image.Resampling.BICUBIC)
    box=layer.getchannel("A").point(lambda a:255 if a>=128 else 0).getbbox()
    if box:
        dx=max(2-box[0],min(0,image.width-2-box[2]))
        dy=max(2-box[1],min(0,image.height-2-box[3]))
        if dx or dy:
            shifted=Image.new("RGBA",image.size)
            shifted.paste(layer,(dx,dy))
            layer=shifted
    if key.startswith("grove_") and theme=="christmas":
        # Tuck the last few pixels of the rim behind the right brow.
        alpha=layer.getchannel("A")
        ImageDraw.Draw(alpha).rectangle((round(x)+12,60,180,180),fill=0)
        layer.putalpha(alpha)
    if profile and theme=="christmas":
        # The return edge is inside the hat, behind the near brow.
        alpha=layer.getchannel("A")
        draw=ImageDraw.Draw(alpha)
        d=-1 if left else 1
        draw.polygon([(x+d*15,y+1),(x+d*50,y+6),(x+d*50,y+40),(x+d*15,y+40)],fill=0)
        layer.putalpha(alpha)
    if profile and theme in ("winter","summer","navratri"):
        # Put the actual near ear in front of the hat, never a synthetic hole.
        hl,ht,hr,hb=head
        ear=Image.new("L",image.size)
        center=hr-.20*(hr-hl) if left else hl+.20*(hr-hl)
        ImageDraw.Draw(ear).ellipse((center-23,ht-14,center+21,ht+34),fill=255)
        dark=image.convert("L").point(lambda l:255 if l<118 else 0)
        mask=ImageChops.multiply(ear,ImageChops.multiply(dark,image.getchannel("A")))
        # Remove the hidden back rim on the far side of the near ear.
        if theme in ("summer","navratri"):
            rear=(center,0,image.width,image.height) if left else (0,0,center,image.height)
            ImageDraw.Draw(mask).rectangle(rear,fill=255)
        layer.putalpha(ImageChops.subtract(layer.getchannel("A"),mask))
    return layer


def fur_components(image):
    pixels = list(image.getdata())
    width, height = image.size
    remaining = {i for i,(r,g,b,a) in enumerate(pixels)
                 if a >= 128 and r > 150 and g > 130 and b > 110 and r-b < 75}
    groups = []
    while remaining:
        first = remaining.pop()
        stack, points = [first], []
        while stack:
            point = stack.pop()
            x, y = point % width, point // width
            points.append((x,y))
            for other in (point-1 if x else -1, point+1 if x+1<width else -1,
                          point-width if y else -1, point+width if y+1<height else -1):
                if other in remaining:
                    remaining.remove(other)
                    stack.append(other)
        if len(points) > 20:
            xs,ys = zip(*points)
            groups.append((len(points), (min(xs),min(ys),max(xs)+1,max(ys)+1)))
    return sorted(groups, reverse=True)


def landmarks(image, key):
    groups = fur_components(image)
    opaque = image.getchannel("A").getbbox()
    if not opaque:
        return None
    large = groups[:5]
    if large:
        candidates=[g for g in large if g[0]>=max(150,large[0][0]*.25)]
        head = min(candidates or large,key=lambda g:g[1][1])[1]
    else:
        head=(opaque[0],opaque[1],opaque[2],opaque[1]+int((opaque[3]-opaque[1])*.5))
    bodies=[g for g in groups if g[1]!=head and g[0]>35]
    if bodies:
        torso=max(bodies,key=lambda g:g[0])[1]
    else:
        l,t,r,b=head
        torso=(int(l+(r-l)*.25),b-1,int(r-(r-l)*.20),opaque[3]-5)
    if torso[3]<=torso[1]+3:
        torso=(opaque[0]+10,opaque[1]+int((opaque[3]-opaque[1])*.55),opaque[2]-10,opaque[3]-6)
    profile=key.startswith(("pack_walk", "pack_run", "pack_bored_shuffle"))
    # Review overrides for poses where fur regions join or the body is occluded.
    overrides={
        "pack_water_offer_6":((43,24,135,95),(64,103,122,150)),
        "pack_water_offer_7":((43,24,135,94),(65,107,127,153)),
        "pack_alternate_offer_3":((44,32,134,100),(63,105,126,154)),
        "pack_alternate_offer_4":((43,34,130,103),(60,111,120,156)),
        "pack_drink_water_4":((44,31,134,103),(65,113,129,158)),
        "pack_sploot_0":((43,110,131,169),(80,64,130,115)),
        "pack_sploot_1":((45,129,135,174),(75,91,135,135)),
        "pack_sploot_2":((45,133,125,177),(114,144,162,172)),
        "pack_sploot_3":((48,137,123,178),(122,146,162,172)),
        "pack_wake_up_0":((43,114,109,166),(103,123,139,164)),
        "pack_wake_up_1":((44,112,115,166),(112,124,149,168)),
        "pack_fetch_1":((37,57,136,122),(76,121,127,151)),
        "pack_fetch_2":((45,49,140,122),(68,123,126,157)),
        "scene_log_3":((50,64,135,132),(66,124,125,137)),
        "pack_forward_roll_1":((46,48,128,115),(62,116,111,146)),
        "pack_forward_roll_2":((44,83,138,156),(61,58,120,87)),
        "pack_forward_roll_3":((102,68,164,160),(59,60,115,109)),
        "pack_forward_roll_4":((47,93,137,165),(60,47,127,99)),
        "pack_forward_roll_6":((45,66,138,140),(61,48,120,78)),
        "scene_peekaboo_2":((116,60,210,114),(123,114,209,151)),
        "scene_peekaboo_3":((97,36,154,115),(135,113,203,151)),
        "scene_peekaboo_4":((116,60,210,113),(117,114,210,152)),
        "scene_peekaboo_5":((174,34,242,112),(132,111,221,147)),
    }
    spooky_heads=[(56,42,124,94),(56,41,124,94),(49,73,126,122),(54,58,126,116),(48,42,136,119),(48,42,136,120),(48,42,136,120),(48,42,136,120)]
    if key.startswith("scene_spooky_"):
        index=int(key.rsplit("_",1)[1])
        overrides[key]=(spooky_heads[index],(55,115,130,155))
    if key in overrides:
        head,torso=overrides[key]
    if key.startswith("pack_sleep_"):
        head=(44,107,135,162)
        torso=(121,120,158,153)
    # A visible cream patch is not a body boundary. Crossed paws, a bamboo
    # stalk or a near leg can split that patch into tiny disconnected islands.
    # Fit to the anatomical torso, then retain foreground limbs separately.
    if key.startswith(("pack_walk_", "pack_run_", "pack_bored_shuffle_")):
        torso=(int((head[0]+head[2])/2-30),head[3]+5,
               int((head[0]+head[2])/2+30),min(158,opaque[3]-16))
    elif key.startswith(("pack_walk_left_", "pack_run_left_", "pack_bored_shuffle_left_")):
        torso=(int((head[0]+head[2])/2-30),head[3]+5,
               int((head[0]+head[2])/2+30),min(158,opaque[3]-16))
    if key.startswith(("pack_eat_bamboo_", "pack_sit_down_", "pack_belly_scratch_",
                       "pack_noodles_", "pack_doodle_", "pack_belly_rub_")):
        torso=(head[0]+17,head[3]+4,head[2]-17,opaque[3]-6)
    if key.startswith("pack_staff_turn_"):
        # The pale staff motion arc is not part of the belly. Detecting it
        # as torso fabric painted a detached sleeve over empty space.
        width=head[2]-head[0]
        torso=(head[0]+round(width*.23),head[3]+3,
               head[2]-round(width*.23),opaque[3]-8)
    return head,torso,profile,key.startswith(("pack_walk_left", "pack_run_left", "pack_bored_shuffle_left"))


# The neck seam and direction of the chest in bent poses. Project the
# collar into this local frame, leaving the face in the foreground.
NECKS = {
    # x, y, angle, visible width, visible torso length
    "pack_sploot_0": (123,103,132,48,29),
    "pack_sploot_1": (120,113,128,47,25),
    "pack_sploot_2": (120,131,111,39,24),
    "pack_sploot_3": (123,133,111,39,24),
    "pack_side_roll_1": (91,131,61,46,43),
    "pack_side_roll_2": (89,122,-67,53,44),
    "pack_side_roll_3": (79,120,-74,52,38),
    "pack_lazy_stretch_2": (95,111,-44,65,50),
    "pack_forward_roll_2": (90,72,180,64,25),
    "pack_forward_roll_3": (96,100,-135,52,41),
    "pack_forward_roll_4": (90,91,180,62,35),
    "pack_forward_roll_5": (93,120,31,41,37),
    "pack_forward_roll_6": (90,123,0,35,30),
    "pack_fetch_1":(62,103,-61,42,37),
    "fetch_chase":(62,103,-78,41,29),
    "bored_7":(79,130,0,43,16),
}
for side in ("left","right"):
    for frame in range(1,5):
        NECKS[f"run_{side}_{frame}"]=(100 if side=="left" else 80,
                                            111 if frame<3 else 124,
                                            90 if side=="left" else -90,50,42)


def wrapped_garment(image, cloth, key, scarf):
    x,y,angle,width,length=NECKS[key]
    if scarf:
        length=min(length,18)
    else:
        # Wrap the textile past the torso silhouette. The foreground paws
        # and face are restored by the depth masks during compositing.
        width=round(width*1.60)
        length=round(length*1.38)
        if key.startswith("pack_sploot_"):
            width,length=54,22
        if key=="pack_side_roll_3":
            length=27
    radians=math.radians(angle)
    mid_x=x+math.sin(radians)*length/2
    mid_y=y+math.cos(radians)*length/2
    patch=cloth.resize((width,length),Image.Resampling.LANCZOS).rotate(
        angle,Image.Resampling.BICUBIC,expand=True)
    layer=Image.new("RGBA",image.size)
    layer.alpha_composite(patch,(round(mid_x-patch.width/2),round(mid_y-patch.height/2)))
    return layer


class Wardrobe:
    def __init__(self, assets):
        self.assets=assets
        self.parts={}
        self.geometry={}
        self.prop_masks={}
        self.cache=OrderedDict()

    def part(self, theme, name):
        cache_key=(theme,name)
        if cache_key not in self.parts:
            path=self.assets/f"wardrobe_{theme}_{name}.png"
            self.parts[cache_key]=front_surface(Image.open(path).convert("RGBA"), theme, name) if path.exists() else None
            if cache_key==("winter","head_front"):
                self.parts[cache_key]=knit_cap(self.parts[cache_key])
        return self.parts[cache_key]

    def dress(self, image, theme, key):
        if theme == "classic":
            return image
        if key not in self.geometry:
            self.geometry[key]=landmarks(image,key)
        geometry=self.geometry[key]
        if geometry is None:
            return image
        head,torso,profile,left=geometry
        # Measured after sequence scaling. The original boxes included
        # glass highlights or used the body in place of the face.
        if image.size==(180,180):
            corrected={
                "pack_drink_water_4":(43,17,138,104),
                "pack_fetch_1":(54,42,155,135),
                "pack_fetch_2":(44,37,145,123),
                "pack_fetch_4":(40,23,127,99),
                "pack_forward_roll_1":(40,36,137,119),
                "pack_forward_roll_2":(33,47,145,152),
                "pack_forward_roll_6":(44,45,149,123),
                "pack_side_roll_2":(73,77,158,150),
                "pack_side_roll_3":(79,90,159,151),
                "pack_sploot_0":(37,81,138,157),
                "pack_sploot_1":(37,98,142,168),
                "pack_sploot_2":(32,105,128,161),
                "pack_sploot_3":(36,106,132,161),
            }
            if key.startswith(("pack_wiggle_","pack_bow_","pack_sneeze_")):
                head=(*head[:3],head[3]+4)
            if key=="offer_6":
                head=(43,13,134,84)
            if key.startswith(("run_right_","run_left_")):
                center=56 if "left" in key else 124
                head=(center-42,head[1],center+42,head[3]-10)
            head=corrected.get(key,head)
            if key in ("feed_0","action_bamboo","offer_6","fetch_look","pack_shadow_look_0"):
                torso=(64,head[3]+6,117,151 if key!="pack_shadow_look_0" else 159)
            if key.startswith("pack_sleep_"):
                head=(41,98,120,167)
            geometry=head,torso,profile,left
        if theme == "spooky":
            out=dress_ghost(image, self.part(theme, "full_profile" if profile else "full_front"), geometry, key)
            if key in self.prop_masks:
                out.paste(image,(0,0),ImageChops.multiply(self.prop_masks[key].point(lambda a:255 if a>=128 else 0),image.getchannel('A')))
                out.putalpha(out.getchannel('A').point(lambda a:255 if a>=128 else 0))
            return out
        out=image.copy()
        l,t,r,b=torso
        hl,ht,hr,hb=head
        lying=key.startswith(("pack_sleep_","pack_snore_sleep_")) or key in ("pack_sploot_2","pack_sploot_3","pack_wake_up_0","pack_wake_up_1")
        name="profile" if profile or lying else "front"
        cloth=self.part(theme,name)
        if cloth is None:
            raise ValueError(f"Missing persistent outfit: {theme}/{name}")
        scarf=theme in ("autumn","thanksgiving","christmas","valentine","birthday","shiva","spring","summer","winter")
        tucked=key in NECKS
        if lying and not tucked:
            # Only the near edge of the collar shows behind the cheek.
            cloth=cloth.rotate(68,Image.Resampling.BICUBIC,expand=True)
            box=(hr-16,ht+12,hr+10,hb-3)
        elif tucked:
            overlay=wrapped_garment(image,cloth,key,scarf)
        elif scarf and profile:
            width=round((hr-hl)*.67)
            center=(hl+hr)//2 + (6 if left else -6)
            box=(center-width//2,hb-6,center+width//2,hb+18)
        elif scarf:
            width=max(15,int((hr-hl)*.75))
            height=max(12,int((hb-ht)*.34))
            box=(int((hl+hr-width)/2),hb-5,int((hl+hr+width)/2),hb-5+height)
        else:
            expand=max(3,int((r-l)*.14))
            box=(l-expand,max(ht+int((hb-ht)*.75),t-10),r+expand,b+4)
        if not tucked:
            garment=cloth.resize((max(1,box[2]-box[0]),max(1,box[3]-box[1])),Image.Resampling.LANCZOS)
            if left:
                garment=ImageOps.mirror(garment)
            overlay=Image.new("RGBA",image.size)
            overlay.alpha_composite(garment,(box[0],box[1]))
        mask=image.getchannel("A")
        # Keep dark foreground limbs, glasses, bamboo, and the peekaboo pillar.
        protect=Image.new("L",image.size)
        protected=[]
        props=[]
        for red,green,blue,alpha in image.getdata():
            dark=max(red,green,blue)<120 and not (lying or tucked and scarf)
            blue_prop=blue>red*1.10 and blue>green*.95
            bamboo=green>red*1.10 and green>blue*1.10
            saturated=max(red,green,blue)>=160 and max(red,green,blue)-min(red,green,blue)>90 and min(red,green,blue)<130
            pillar=key.startswith("scene_peekaboo") and red>green*1.15 and green>blue*1.3
            wood=key.startswith(("scene_log_","pack_sit_on_log_","pack_balance_on_log_")) and red>90 and red>green*1.15 and green>blue*1.3
            prop=blue_prop or bamboo or pillar or saturated or wood
            protected.append(255 if alpha>=128 and (dark or prop) else 0)
            props.append(255 if alpha>=128 and prop else 0)
        protect.putdata(protected)
        seated = key.startswith(("pack_eat_bamboo_", "pack_belly_scratch_")) or key in ("pack_sit_down_2", "pack_sit_down_3")
        if seated:
            # Pale paw pads are neither dark fur nor a saturated prop. Keep
            # the entire foreground feet, including their highlighted pads.
            feet=ImageDraw.Draw(protect)
            ground=image.getchannel("A").getbbox()[3]
            feet.ellipse((hl-17,ground-34,l+8,ground+2),fill=255)
            feet.ellipse((r-8,ground-34,hr+17,ground+2),fill=255)
        glass=None
        if key.startswith(("pack_water_offer_", "pack_alternate_offer_", "pack_drink_water_", "offer_")):
            # Locate water in the fitted image. Old pixel coordinates become
            # wrong as soon as the whole sequence is scaled or repositioned.
            water=Image.new("L",image.size)
            water.putdata([255 if a>=128 and blue>105 and blue>red*1.10 and blue>green*.95 else 0
                           for red,green,blue,a in image.getdata()])
            bounds=water.getbbox()
            if bounds:
                gl,gt,gr,gb=bounds
                glass=(max(0,gl-4),max(0,gt-12),min(image.width-1,gr+4),min(image.height-1,gb+3))
                ImageDraw.Draw(protect).rectangle(glass,fill=255)
        if not lying and not tucked:
            # The central collar sits over the dark shoulder band; preserve
            # crossed foreground paws elsewhere.
            collar=ImageDraw.Draw(protect)
            collar.rectangle((l+3,max(0,hb-3),r-3,min(image.height-1,hb+3)), fill=0)
        if scarf and not lying and not tucked and not profile:
            # Wrap the visible neck in one continuous band across black fur.
            # The lower edge still tucks behind paws, drinks and props.
            ImageDraw.Draw(protect).rectangle((hl,hb-5,hr,hb+9),fill=0)
        if profile and scarf:
            # The continuous scarf lies across the dark shoulder fur. Legs
            # and paws stay in front below the collar.
            ImageDraw.Draw(protect).rectangle((0,hb-6,image.width,hb+14),fill=0)
        if key.startswith("grove_"):
            # The dark band at the neck belongs underneath the scarf. Only
            # the waving paw crosses it in these six standing drawings.
            protect = Image.new("L",image.size)
            if key in ("grove_4","grove_5"):
                ImageDraw.Draw(protect).ellipse((22,76,62,124), fill=255)
        prop_mask=Image.new("L",image.size)
        prop_mask.putdata(props)
        protect=ImageChops.lighter(protect,prop_mask)
        if key in self.prop_masks:
            protect=ImageChops.lighter(protect,self.prop_masks[key])
        if key in ("pack_sploot_0","pack_sploot_1"):
            ImageDraw.Draw(protect).ellipse((77,38 if key.endswith("_0") else 58,113,78 if key.endswith("_0") else 96),fill=255)
        if key.startswith(("pack_fetch_","pack_catch_ball_","pack_chase_ball_")):
            # Include the pale highlight in the ball's foreground mask.
            # Saturation alone leaves a piece of collar in the reflection.
            ball=Image.new("L",image.size)
            ball.putdata([255 if a>=128 and r>150 and r>g*1.28 and b>g*.68 else 0
                          for r,g,b,a in image.getdata()])
            ball=ball.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5))
            protect=ImageChops.lighter(protect,ball)
            if key in ("pack_fetch_2","pack_fetch_3","pack_fetch_4","pack_fetch_5","pack_fetch_6","pack_fetch_7",
                       "pack_catch_ball_1","pack_catch_ball_2","pack_catch_ball_3"):
                arms=Image.new("L",image.size)
                arms.paste(image.convert("L").point(lambda v:255 if v<100 else 0).crop((0,hb+3,image.width,image.height)),(0,hb+3))
                protect=ImageChops.lighter(protect,arms)
        if key=="pack_fetch_1":
            ImageDraw.Draw(protect).ellipse((76,88,153,136),fill=255)
        if key=="bored_7":
            ImageDraw.Draw(protect).rectangle((0,139,180,180),fill=255)
        if glass:
            ImageDraw.Draw(protect).rectangle(glass,fill=255)
        mask=ImageChops.subtract(mask,protect)
        face_mask=Image.new("L",image.size)
        ImageDraw.Draw(face_mask).ellipse((hl,ht,hr,hb-3),fill=255)
        if key in ("pack_forward_roll_2","pack_forward_roll_3"):
            # The back of the neck is visible between (or behind) the ears.
            face_mask=Image.new("L",image.size)
            bounds=(32,68,147,154) if key.endswith("_2") else (94,92,171,173)
            ImageDraw.Draw(face_mask).ellipse(bounds,fill=255)
        mask=ImageChops.subtract(mask,face_mask)
        overlay.putalpha(ImageChops.multiply(overlay.getchannel("A"),mask))
        out=Image.alpha_composite(out,overlay)
        cap=self.part(theme,"head_front")
        if cap is not None and key not in ("scene_peekaboo_2","scene_peekaboo_4"):
            layer=hat_layer(image,cap,head,torso,theme,key)
            out=Image.alpha_composite(out,layer)
        if key in self.prop_masks:
            out.paste(image,(0,0),ImageChops.multiply(self.prop_masks[key].point(lambda a:255 if a>=128 else 0),image.getchannel('A')))
        out.putalpha(out.getchannel("A").point(lambda a:255 if a>=128 else 0))
        return out
