#!/usr/bin/env python3
"""Maze Linux Calamares slideshow generator — "Gölge" design: a full-bleed maze
under a low raking light, black and grey only. Writes slide-NN.svg (English)
or slide-NN.tr.svg (Turkish), 1600x960; render each to PNG with rsvg-convert, then save it greyscale
(magick f.png -colorspace Gray -define png:color-type=0 f.png) — the design has
no colour, and that keeps each slide ~40% smaller.
show.qml picks the set for the installer's language.

Usage: gen.py <brand-pixmaps-dir> [en|tr]

The slides are shown scaled down to roughly 880x530, so keep text sizes as
they are: anything smaller than ~20px here becomes unreadable on screen."""
import base64, os, random, sys

OUT = os.path.dirname(os.path.abspath(__file__))
BRAND = sys.argv[1]
LANG = sys.argv[2] if len(sys.argv) > 2 else "en"
SUFFIX = "" if LANG == "en" else "." + LANG
W, H = 1600, 960
TOTAL = 7

def b64(name):
    with open(os.path.join(BRAND, name), "rb") as f:
        return base64.b64encode(f.read()).decode()

MARK = b64("maze-simple-logo.png")
LOGO = b64("maze-logo.png")       # 669x373 wordmark

SANS = "Inter, 'DejaVu Sans', sans-serif"
DISP = "'Inter Display', Inter, 'DejaVu Sans', sans-serif"

# Every word on the slides. Title lines ~18 characters, sub lines ~44,
# feature titles ~24, feature descriptions ~44 — longer runs into the maze.
TEXT = {
    "en": {
        1: ("Welcome to Maze Linux",
            ["A private, secure and AI-native desktop.",
             "Sit back — the installation takes a few minutes."]),
        2: ("SECURE BY DEFAULT", ["Protected from", "the first instruction"],
            ["Secure Boot, full-disk encryption and a", "firewall are on from the very first boot."],
            [("Secure Boot", "Signed with a key unique to your PC"),
             ("LUKS2 encryption", "Your whole disk, locked with your passphrase"),
             ("AppArmor + firewall", "Apps and network traffic kept in check")]),
        3: ("YOUR NETWORK, YOUR RULES", ["Every connection", "under your control"],
            ["On café Wi-Fi as much as at home,", "you decide what gets in and what goes out."],
            [("Maze Guard", "Spots attacks on public Wi-Fi"),
             ("Maze Cloak", "Randomizes your MAC address"),
             ("Kill switches", "For the camera, microphone and radios")]),
        4: ("ANONYMOUS BY DESIGN", ["Private conversations,", "private files"],
            ["Tools that route through Tor and I2P,", "built in rather than bolted on."],
            [("Haze", "Encrypted peer-to-peer chat over Tor"),
             ("HazeDrop", "Anonymous, encrypted file transfer"),
             ("Entropy Shield", "Tor, DNSCrypt and I2P protection")]),
        5: ("AI THAT STAYS HOME", ["Your AI,", "on your machine"],
            ["Maze AI runs language models locally,", "so your questions stay on your computer."],
            [("Maze AI", "Runs local models with Ollama"),
             ("Private by default", "By default, nothing leaves your computer"),
             ("You stay in charge", "Every risky action asks you first")]),
        6: ("SAFETY NET", ["Broke something?", "Just go back."],
            ["Updates can be undone, so a bad one", "never costs you a working system."],
            [("Automatic snapshots", "Taken before every update"),
             ("maze-rollback", "Roll back with a single command"),
             ("Recovery image", "For when an update breaks startup")]),
        7: ("ALWAYS UP TO DATE", ["Rolling, signed,", "and checked"],
            ["Fresh software every day, with every", "package verified before it installs."],
            [("Signed updates", "By Maze and Arch Linux"),
             ("Maze Control Center", "Everyday settings in one place"),
             ("maze-doctor", "Tells you if anything is wrong")]),
    },
    "tr": {
        1: ("Maze Linux'a hoş geldiniz",
            ["Gizli, güvenli ve yapay zekâ destekli bir masaüstü.",
             "Arkanıza yaslanın — kurulum birkaç dakika sürer."]),
        2: ("VARSAYILAN OLARAK GÜVENLİ", ["İlk komuttan", "itibaren korumalı"],
            ["Secure Boot, tam disk şifreleme ve güvenlik", "duvarı ilk açılıştan itibaren etkin."],
            [("Secure Boot", "Size özel anahtarla imzalı açılış"),
             ("LUKS2 şifreleme", "Diskin tamamı parolanızla kilitli"),
             ("AppArmor + güvenlik duvarı", "Uygulamalar ve ağ trafiği denetimde")]),
        3: ("AĞINIZ, KURALLARINIZ", ["Her bağlantı", "sizin kontrolünüzde"],
            ["Kafedeki Wi-Fi'da da evdeki gibi, neyin", "girip çıkacağına siz karar verirsiniz."],
            [("Maze Guard", "Açık Wi-Fi'daki saldırıları yakalar"),
             ("Maze Cloak", "MAC adresinizi rastgele yapar"),
             ("Kapatma anahtarları", "Kamera, mikrofon ve radyolar için")]),
        4: ("TASARIMDAN ANONİM", ["Gizli sohbetler,", "gizli dosyalar"],
            ["Tor ve I2P üzerinden çalışan araçlar;", "sonradan eklenmiş değil, sistemin parçası."],
            [("Haze", "Tor üzerinden şifreli P2P sohbet"),
             ("HazeDrop", "Anonim, şifreli dosya aktarımı"),
             ("Entropy Shield", "Tor, DNSCrypt ve I2P koruması")]),
        5: ("EVDE KALAN YAPAY ZEKÂ", ["Yapay zekânız,", "kendi makinenizde"],
            ["Maze AI dil modellerini yerelde çalıştırır;", "sorularınız bilgisayarınızda kalır."],
            [("Maze AI", "Yerel modelleri Ollama ile çalıştırır"),
             ("Varsayılan olarak gizli", "Hiçbir şey bilgisayarınızdan çıkmaz"),
             ("Kontrol sizde", "Riskli her işlemde önce size sorar")]),
        6: ("GÜVENLİK AĞI", ["Bir şey mi bozuldu?", "Geri dönün."],
            ["Güncellemeler geri alınabilir; kötü bir", "güncelleme çalışan sisteminize mal olmaz."],
            [("Otomatik anlık görüntü", "Her güncellemeden önce alınır"),
             ("maze-rollback", "Tek komutla geri alın"),
             ("Kurtarma imajı", "Güncelleme açılışı bozarsa diye")]),
        7: ("HER ZAMAN GÜNCEL", ["Sürekli, imzalı", "ve denetlenmiş"],
            ["Her gün güncel yazılım; her paket", "kurulmadan önce doğrulanır."],
            [("İmzalı güncellemeler", "Maze ve Arch Linux imzalı"),
             ("Maze Control Center", "Günlük ayarlar tek yerde"),
             ("maze-doctor", "Bir sorun varsa size söyler")]),
    },
}
L = TEXT[LANG]

DEFS = """
<filter id="grain" x="0" y="0" width="100%" height="100%">
  <feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed="3" stitchTiles="stitch"/>
  <feColorMatrix values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 0.04 0"/></filter>
<filter id="soft" x="-5%" y="-5%" width="110%" height="110%"><feGaussianBlur stdDeviation="3"/></filter>
<linearGradient id="silver" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#a8a8a8"/></linearGradient>
<linearGradient id="fadeL" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#0a0a0b"/>
  <stop offset="0.44" stop-color="#0a0a0b" stop-opacity="0.95"/><stop offset="0.70" stop-color="#0a0a0b" stop-opacity="0"/></linearGradient>
<radialGradient id="center" cx="0.5" cy="0.48" r="0.5"><stop offset="0" stop-color="#0a0a0b" stop-opacity="0.98"/>
  <stop offset="0.62" stop-color="#0a0a0b" stop-opacity="0.93"/><stop offset="1" stop-color="#0a0a0b" stop-opacity="0.45"/></radialGradient>
<radialGradient id="edge" cx="0.5" cy="0.5" r="0.75"><stop offset="0.7" stop-color="#0a0a0b" stop-opacity="0"/>
  <stop offset="1" stop-color="#0a0a0b" stop-opacity="0.9"/></radialGradient>"""


# ----------------------------------------------------------------------------- maze
def make_maze(cols, rows, seed):
    rnd = random.Random(seed)
    east = [[True]*rows for _ in range(cols)]
    south = [[True]*rows for _ in range(cols)]
    seen = [[False]*rows for _ in range(cols)]
    stack = [(0, 0)]; seen[0][0] = True
    while stack:
        c, r = stack[-1]
        nb = [(c+dc, r+dr) for dc, dr in ((1,0),(-1,0),(0,1),(0,-1))
              if 0 <= c+dc < cols and 0 <= r+dr < rows and not seen[c+dc][r+dr]]
        if not nb: stack.pop(); continue
        nc, nr = rnd.choice(nb)
        if nc > c: east[c][r] = False
        elif nc < c: east[nc][r] = False
        elif nr > r: south[c][r] = False
        else: south[c][nr] = False
        seen[nc][nr] = True; stack.append((nc, nr))
    segs = []                       # merged wall runs, in cell units
    for c in range(cols - 1):
        r = 0
        while r < rows:
            if east[c][r]:
                r0 = r
                while r < rows and east[c][r]: r += 1
                segs.append(((c+1, r0), (c+1, r)))
            else: r += 1
    for r in range(rows - 1):
        c = 0
        while c < cols:
            if south[c][r]:
                c0 = c
                while c < cols and south[c][r]: c += 1
                segs.append(((c0, r+1), (c, r+1)))
            else: c += 1
    return segs

def maze_layer(seed, light, clear=None):
    """Full-bleed maze, lit from `light` (cx, cy as fractions); the cast
    shadows fall away from the light."""
    S, cols, rows = 72, 24, 15
    ox, oy = -40, -60
    segs = make_maze(cols, rows, seed)
    lx, ly = light
    sx = -46 if lx > 0.5 else 46
    sy = 46 if ly < 0.5 else -46
    sh, wl = [], []
    for (a, b) in segs:
        x1, y1, x2, y2 = ox + a[0]*S, oy + a[1]*S, ox + b[0]*S, oy + b[1]*S
        if clear:   # leave an open room (no walls) inside this ellipse
            ccx, ccy, rx, ry = clear
            if any(((x1 + (x2-x1)*k/8 - ccx)/rx)**2 + ((y1 + (y2-y1)*k/8 - ccy)/ry)**2 < 1 for k in range(9)):
                continue
        sh.append(f'<polygon points="{x1},{y1} {x2},{y2} {x2+sx},{y2+sy} {x1+sx},{y1+sy}"/>')
        wl.append(f'M{x1},{y1} L{x2},{y2}')
    hx, hy = (2 if sx < 0 else -2), (-2 if sy > 0 else 2)
    walls = "".join(wl)
    return f"""
<radialGradient id="light" cx="{lx}" cy="{ly}" r="0.8"><stop offset="0" stop-color="#3a3a3a"/>
  <stop offset="0.5" stop-color="#1c1c1c"/><stop offset="1" stop-color="#0a0a0b"/></radialGradient>
<rect width="{W}" height="{H}" fill="url(#light)"/>
<g fill="#000" opacity="0.6" filter="url(#soft)">{''.join(sh)}</g>
<path d="{walls}" stroke="#cfcfcf" stroke-width="7" stroke-linecap="square" fill="none"/>
<path d="{walls}" stroke="#ffffff" stroke-opacity="0.5" stroke-width="2" stroke-linecap="square" fill="none" transform="translate({hx},{hy})"/>
<rect width="{W}" height="{H}" fill="url(#edge)"/>"""


# ----------------------------------------------------------------------------- chrome
def mark(x, y, s, op=1.0):
    return f'<image href="data:image/png;base64,{MARK}" x="{x}" y="{y}" width="{s}" height="{s}" opacity="{op}"/>'

def progress(n, x, y, w=320, h=4, gap=10):
    seg = (w - (TOTAL - 1) * gap) / TOTAL
    return "".join(f'<rect x="{x + i*(seg+gap):.1f}" y="{y}" width="{seg:.1f}" height="{h}" rx="{h/2}" '
                   f'fill="{"#e6e6e6" if i < n else "#2e2e30"}"/>' for i in range(TOTAL))

def brand(x=96, y=74):
    return (mark(x, y, 38, 0.92) +
            f'<text x="{x+56}" y="{y+27}" font-family="{SANS}" font-size="19" font-weight="600" '
            f'letter-spacing="5" fill="#8a8a8a">MAZE LINUX</text>')

def bullet(x, y):
    return (f'<rect x="{x}" y="{y-20}" width="20" height="20" fill="none" stroke="#c4c4c4" stroke-width="2.5"/>'
            f'<rect x="{x+7}" y="{y-13}" width="6" height="6" fill="#c4c4c4"/>')

def feature_slide(n, kicker, title, sub, feats):
    x = 96
    o = [f'<text x="{x}" y="222" font-family="{SANS}" font-size="20" font-weight="600" letter-spacing="5" fill="#8f8f8f">{kicker}</text>']
    for i, t in enumerate(title):
        o.append(f'<text x="{x}" y="{310 + i*84}" font-family="{DISP}" font-size="72" font-weight="700" '
                 f'letter-spacing="-1.8" fill="url(#silver)">{t}</text>')
    for i, s in enumerate(sub):
        o.append(f'<text x="{x}" y="{470 + i*38}" font-family="{SANS}" font-size="27" fill="#8c8c8c">{s}</text>')
    for i, (t, d) in enumerate(feats):
        y = 610 + i * 84
        o.append(bullet(x, y))
        o.append(f'<text x="{x+40}" y="{y}" font-family="{SANS}" font-size="29" font-weight="600" fill="#ededed">{t}</text>')
        o.append(f'<text x="{x+40}" y="{y+34}" font-family="{SANS}" font-size="22" fill="#7a7a7a">{d}</text>')
    return (maze_layer(seed=100 + n, light=LIGHTS[n]) +
            f'<rect width="{W}" height="{H}" fill="url(#fadeL)"/>' +
            brand() + "".join(o) + progress(n, x, 880))

def welcome(title, sub):
    lw = 520
    lh = lw * 373 / 669
    o = [maze_layer(seed=101, light=(0.5, 0.15), clear=(800, 450, 640, 380)),
         f'<rect width="{W}" height="{H}" fill="url(#center)"/>',
         f'<image href="data:image/png;base64,{LOGO}" x="{(W-lw)/2:.0f}" y="150" width="{lw}" height="{lh:.0f}"/>',
         f'<text x="800" y="530" text-anchor="middle" font-family="{DISP}" font-size="68" font-weight="700" '
         f'letter-spacing="-1.6" fill="url(#silver)">{title}</text>']
    for i, s in enumerate(sub):
        o.append(f'<text x="800" y="{600 + i*42}" text-anchor="middle" font-family="{SANS}" font-size="28" fill="#8c8c8c">{s}</text>')
    o.append(progress(1, 640, 860))
    return "".join(o)

# Light comes from a different corner on each slide so consecutive slides
# don't look identical; always from the right, where the maze is visible.
LIGHTS = {2: (0.80, 0.25), 3: (0.85, 0.75), 4: (0.70, 0.20), 5: (0.90, 0.50),
          6: (0.75, 0.80), 7: (0.82, 0.30)}

def svg(body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">'
            f'<defs>{DEFS}</defs>{body}<rect width="{W}" height="{H}" filter="url(#grain)"/></svg>')

slides = [welcome(*L[1])] + [feature_slide(n, *L[n]) for n in range(2, TOTAL + 1)]
for i, body in enumerate(slides, 1):
    with open(os.path.join(OUT, f"slide-{i:02d}{SUFFIX}.svg"), "w") as f:
        f.write(svg(body))
print(f"{len(slides)} slides ({LANG})")
