#!/usr/bin/env python3
# Managed by Maze Linux (maze-installer).
#
# sb-enroll-guide — the first-boot Secure Boot key screen, shown step by step
# before the reboot that leads to it.
#
# MokManager (shim's blue key screen) is the one part of a Maze install the
# user meets with no Maze UI around it: plain text on a blue screen, keyboard
# only. Seen cold it reads like a crash. This window draws each of its screens
# the way they look on real hardware (the photos in the wiki, /wiki/FirstBoot)
# with the item to pick marked, so the screen is recognised, not feared.
#
# The screens are drawn, not photographed: they stay sharp at any size, follow
# the language, and show this disk's real partition name.
#
# Usage: sb-enroll-guide.py [--lang tr|en] [--label NAME] [--reboot]
#        sb-enroll-guide.py --render DIR      (writes every page as PNG; tests)
# Exit: 0 when closed (either way). Anything else: the caller falls back to text.

import argparse
import os
import sys

from PySide6.QtCore import QByteArray, QRectF, Qt, QSize
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QIcon, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

# --- MokManager look ---------------------------------------------------------
# Virtual canvas: an 80x25-ish text screen, scaled to the widget.
VW, VH = 640.0, 400.0
BLUE = QColor("#2f6fdc")
WHITE = QColor("#f4f6fb")
BLACK = QColor("#08090c")
MARK = QColor("#ffcf3f")           # Maze's hint, not part of MokManager

TEXT = {
    "tr": {
        "window": "Secure Boot açık: ilk açılışta yapmanız gereken adım",
        "subtitle": "Secure Boot · ilk açılış",
        "step": "Adım {n} / {total}",
        "back": "Geri",
        "next": "İleri",
        "reboot": "Yeniden başlat",
        "close": "Kapat",
        "key_enter": "Enter",
        "key_any": "Herhangi bir tuş",
        "key_down": "↓ ile seçin, Enter",
        "pages": [
            ("Secure Boot açık: bu adımı yapmanız gerekiyor",
             "Bu bilgisayarda Secure Boot açık olduğu için ilk açılışta Maze'in anahtarını "
             "bir kez kaydetmeniz gerekiyor. Bu adım yapılmazsa Maze açılmaz.\n\n"
             "Anahtar yalnızca bu bilgisayara aittir; kayıt 1 dakika sürer ve bir daha "
             "istenmez.\n\n"
             "Yeniden başlatınca mavi bir ekran gelecek. Bu normaldir, bir hata değildir. "
             "Aşağıdaki adımlar o ekranları birebir gösteriyor.\n\n"
             "Başlamadan önce USB belleği çıkarın."),
            ("“Verification failed” yazar",
             "İlk açılışta anahtar henüz tanınmadığı için bu uyarı çıkar. Beklenen bir durumdur. "
             "OK seçili gelir: Enter'a basın."),
            ("“Press any key” yazar",
             "Herhangi bir tuşa basın. Ekran siz basana kadar bekler, acele etmeyin."),
            ("“Enroll key from disk” seçin",
             "Aşağı ok tuşuyla ikinci satıra inin ve Enter'a basın."),
            ("Diskinizi seçin",
             "Listede bu bilgisayarın açılış bölümü “{label}” adıyla görünür: onu seçip Enter'a basın. "
             "“MAZE_USB” de görünüyorsa o kurulum belleğidir, bu bilgisayar değil."),
            ("MOK.cer dosyasını seçin",
             "Ok tuşlarıyla MOK.cer satırına inin ve Enter'a basın."),
            ("“Continue” seçin",
             "Aşağı ok tuşuyla Continue satırına inin ve Enter'a basın."),
            ("“Yes” seçin",
             "Aşağı ok tuşuyla Yes satırına inin ve Enter'a basın. Anahtar kaydedildi."),
            ("“Reboot” seçin",
             "Reboot seçili gelir: Enter'a basın. Bilgisayar Maze ile açılır; "
             "bu ekranı bir daha görmezsiniz.\n\n"
             "Bir şey ters giderse: Secure Boot kapalıyken Maze her zaman açılır. "
             "Adımlar /var/lib/maze-secureboot/ENROLLMENT.txt dosyasında da var."),
        ],
    },
    "en": {
        "window": "Secure Boot is on: one step on the first start",
        "subtitle": "Secure Boot · first start",
        "step": "Step {n} of {total}",
        "back": "Back",
        "next": "Next",
        "reboot": "Restart now",
        "close": "Close",
        "key_enter": "Enter",
        "key_any": "Any key",
        "key_down": "↓ to select, Enter",
        "pages": [
            ("Secure Boot is on: you need to do this step",
             "Because Secure Boot is on in this computer, Maze's key has to be enrolled "
             "once, on the first start. Without it, Maze does not start.\n\n"
             "The key belongs to this computer only; enrolling it takes a minute and is "
             "never asked again.\n\n"
             "After the restart a blue screen appears. That is expected, not an error. "
             "The steps below show those screens exactly as they look.\n\n"
             "Remove the USB stick before you start."),
            ("It says “Verification failed”",
             "On the first start the key is not known yet, so this appears. It is expected. "
             "OK is already selected: press Enter."),
            ("It says “Press any key”",
             "Press any key. The screen waits until you do, so take your time."),
            ("Choose “Enroll key from disk”",
             "Press the down arrow once to reach the second line, then press Enter."),
            ("Choose your disk",
             "This computer's boot partition is listed as “{label}”: select it and press Enter. "
             "If “MAZE_USB” is listed too, that is the install stick, not this computer."),
            ("Choose the file MOK.cer",
             "Use the arrow keys to reach MOK.cer, then press Enter."),
            ("Choose “Continue”",
             "Press the down arrow to reach Continue, then press Enter."),
            ("Choose “Yes”",
             "Press the down arrow to reach Yes, then press Enter. The key is enrolled."),
            ("Choose “Reboot”",
             "Reboot is already selected: press Enter. The computer starts Maze, and you "
             "will not see this screen again.\n\n"
             "If anything goes wrong: Maze always starts with Secure Boot turned off. "
             "The steps are also in /var/lib/maze-secureboot/ENROLLMENT.txt."),
        ],
    },
}


def screens(label):
    """Each MokManager screen as data: (title, header lines, kind, items, selected, key).

    kind: "none" (intro page, no screen), "center" (message mid-screen),
    "menu" (bordered list, bottom centre), "wide" (the full-width volume list).
    key: which hint goes beside the marked item ("enter", "any", "down").
    """
    sel_key = ["The selected key will be enrolled into the MOK database",
               "This means any binaries signed with it will be run without prompting",
               "Remember to make sure it is a genuine key before Enrolling it"]
    path = "PciRoot(0x0)/Pci(0x6,0x0)/Pci(0x0,0x0)/NVMe(0x1)/HD(1,GPT,…)"
    return [
        None,
        ("ERROR", ["Verification failed: (0x1A) Security Violation"], "ok",
         ["OK"], 0, "enter"),
        ("Shim UEFI key management", [], "center",
         ["Press any key to perform MOK management"], -1, "any"),
        ("Perform MOK management", [], "menu",
         ["Continue boot", "Enroll key from disk", "Enroll hash from disk"], 1, "down"),
        ("Select Key", sel_key, "wide", [label, path], 0, "enter"),
        ("Select Key", sel_key, "menu", ["EFI/", "loader/", "MOK.cer"], 2, "down"),
        ("[Enroll MOK]", [], "menu", ["View key 0", "Continue"], 1, "down"),
        ("Enroll the key(s)?", [], "menu", ["No", "Yes"], 1, "down"),
        ("Perform MOK management", [], "menu",
         ["Reboot", "Enroll key from disk", "Enroll hash from disk"], 0, "enter"),
    ]


def mono_font():
    """A scalable monospace: the screen is drawn scaled, which bitmap fonts
    (Terminus on the ISO) do not survive."""
    for fam in ("DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono"):
        if fam in QFontDatabase.families():
            f = QFont(fam)
            break
    else:
        f = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    f.setStyleHint(QFont.Monospace)
    f.setBold(True)
    return f


class Screen(QWidget):
    """Paints one MokManager screen on a 16:10 canvas."""

    def __init__(self, keys):
        super().__init__()
        self.data = None
        self.keys = keys
        self.setMinimumSize(560, 350)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_screen(self, data):
        self.data = data
        self.update()

    def sizeHint(self):
        return QSize(720, 450)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        w, h = self.width(), self.height()
        s = min(w / VW, h / VH)
        ox, oy = (w - VW * s) / 2, (h - VH * s) / 2
        p.translate(ox, oy)
        p.scale(s, s)

        # The monitor: a dark bezel around the blue screen.
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#1a1a1e"))
        p.drawRoundedRect(QRectF(0, 0, VW, VH), 14, 14)
        scr = QRectF(10, 10, VW - 20, VH - 20)
        p.setBrush(BLUE)
        p.drawRect(scr)
        if self.data is None:
            self._intro(p, scr)
            return

        title, header, kind, items, sel, key = self.data
        font = mono_font()
        font.setPixelSize(10)
        p.setFont(font)
        fm = QFontMetricsF(font)
        lh = fm.height() + 5

        # Title line with the thin rule across the top, as shim draws it.
        p.setPen(QPen(WHITE, 1))
        p.drawLine(scr.left() + 2, scr.top() + 3, scr.right() - 2, scr.top() + 3)
        p.drawText(QRectF(scr.left(), scr.top() + 8, scr.width(), lh), Qt.AlignHCenter, title)
        y = scr.top() + 8 + lh * 2
        for line in header:
            p.drawText(QRectF(scr.left(), y, scr.width(), lh), Qt.AlignHCenter, line)
            y += lh

        mark = None
        if kind == "center":
            r = QRectF(scr.left(), scr.center().y() - lh / 2, scr.width(), lh)
            p.drawText(r, Qt.AlignHCenter, items[0])
            tw = fm.horizontalAdvance(items[0])
            mark = QRectF(scr.center().x() - tw / 2 - 8, r.top() - 4, tw + 16, lh + 8)
        elif kind in ("menu", "ok"):
            bw = max(fm.horizontalAdvance(t) for t in items) + 28
            bh = lh * len(items) + 8
            cy = scr.center().y() - bh / 2 if kind == "ok" else scr.bottom() - 70 - bh
            box = QRectF(scr.center().x() - bw / 2, cy, bw, bh)
            mark = self._list(p, box, items, sel, lh, Qt.AlignHCenter)
        elif kind == "wide":
            box = QRectF(scr.left() + 14, scr.bottom() - 70 - (lh * 2 + 8), scr.width() - 28, lh * 2 + 8)
            # One entry spanning two lines (volume name + device path), selected.
            p.setPen(QPen(WHITE, 1))
            p.setBrush(Qt.NoBrush)
            p.drawRect(box)
            row = QRectF(box.left() + 3, box.top() + 4, box.width() - 6, lh * 2)
            p.fillRect(row, BLACK)
            p.setPen(WHITE)
            p.drawText(QRectF(row.left(), row.top(), row.width(), lh), Qt.AlignHCenter, items[0])
            p.drawText(QRectF(row.left() + 4, row.top() + lh, row.width() - 8, lh),
                       Qt.AlignLeft, items[1])
            mark = row.adjusted(-6, -2, 6, 2)

        if mark is not None:
            self._mark(p, mark, scr, self.keys[key])

    def _list(self, p, box, items, sel, lh, align):
        p.setPen(QPen(WHITE, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(box)
        hit = None
        for i, t in enumerate(items):
            r = QRectF(box.left() + 3, box.top() + 4 + i * lh, box.width() - 6, lh)
            if i == sel:
                p.fillRect(r, BLACK)
                hit = r.adjusted(-6, 0, 6, 0)      # stays inside its own row
            p.setPen(WHITE)
            p.drawText(r, align | Qt.AlignVCenter, t)
        return hit

    def _mark(self, p, r, scr, hint):
        # Maze's own marking on top of the screen: a ring and the key to press.
        p.setPen(QPen(MARK, 2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, 3, 3)
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setBold(True)
        p.setFont(f)
        fm = QFontMetricsF(f)
        tw = fm.horizontalAdvance(hint) + 16
        th = fm.height() + 8
        x = r.right() + 14
        if x + tw > scr.right() - 4:              # no room on the right: go below
            x = r.center().x() - tw / 2
            y = r.bottom() + 10
        else:
            y = r.center().y() - th / 2
        cap = QRectF(x, y, tw, th)
        p.setPen(Qt.NoPen)
        p.setBrush(MARK)
        p.drawRoundedRect(cap, 6, 6)
        p.setPen(BLACK)
        p.drawText(cap, Qt.AlignCenter, hint)

    def _intro(self, p, scr):
        # Intro page: the blank blue screen with a reassuring tick.
        p.setPen(QPen(WHITE, 6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        c = scr.center()
        p.drawLine(c.x() - 34, c.y() + 2, c.x() - 10, c.y() + 26)
        p.drawLine(c.x() - 10, c.y() + 26, c.x() + 38, c.y() - 26)


LOGO = os.environ.get("MAZE_GUIDE_LOGO", "/usr/share/calamares/branding/maze/maze-simple-logo.png")
_CLOSE_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
              'stroke="{c}" stroke-width="1.7" stroke-linecap="round">'
              '<path d="m6.5 6.5 11 11M17.5 6.5l-11 11"/></svg>')


def close_icon(colour):
    """The ✕ of the other Maze apps' title bars (Maze Donate, Maze Store)."""
    pm = QPixmap(32, 32)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(_CLOSE_SVG.format(c=colour).encode())).render(p)
    p.end()
    pm.setDevicePixelRatio(2.0)
    return QIcon(pm)


class TitleBar(QWidget):
    """Frameless header as in the other Maze apps: drags the window with
    startSystemMove(), which is what works on Wayland."""

    def __init__(self, window):
        super().__init__(objectName="header")
        self._window = window
        self.setAttribute(Qt.WA_StyledBackground, True)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton and self._window.windowHandle():
            self._window.windowHandle().startSystemMove()
        super().mousePressEvent(ev)


class CloseButton(QPushButton):
    def __init__(self, tip):
        super().__init__(objectName="win_close")
        self.setToolTip(tip)
        self.setIconSize(QSize(16, 16))
        self.setIcon(close_icon("#9a9aa0"))

    def enterEvent(self, ev):
        self.setIcon(close_icon("#000000"))
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self.setIcon(close_icon("#9a9aa0"))
        super().leaveEvent(ev)


class Guide(QDialog):
    def __init__(self, lang, label, reboot):
        super().__init__()
        self.lang = "tr" if lang.startswith("tr") else "en"
        self.t = TEXT[self.lang]
        self.label = label
        self.reboot = reboot
        self.screens = screens(label)
        self.i = 0
        self.setWindowTitle(self.t["window"])
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        if os.path.exists(LOGO):
            self.setWindowIcon(QIcon(LOGO))
        self.setStyleSheet("""
            QDialog { background: #0e0e10; border: 1px solid #26262b; }
            QWidget#header { background: #000000; border-bottom: 1px solid #1c1c20; }
            QLabel#wordmark { font-size: 10pt; font-weight: bold; letter-spacing: 4px; }
            QLabel#subtitle { color: #8a8a92; font-size: 9.5pt; }
            QPushButton#win_close { background: transparent; border: none; border-radius: 0;
                                    padding: 0; min-width: 46px; max-width: 46px;
                                    min-height: 50px; max-height: 50px; }
            QPushButton#win_close:hover { background: #f2f2f4; }
            QPushButton#lang { background: transparent; color: #8a8a92; border: 1px solid #2c2c32;
                               border-radius: 6px; padding: 3px 10px; font-size: 9pt;
                               font-weight: bold; letter-spacing: 1px; }
            QPushButton#lang:hover { color: #ececf0; border-color: #4a4a52; }
            QLabel { color: #ececf0; background: transparent; }
            QLabel#step { color: #9a9aa2; font-size: 10pt; }
            QLabel#title { font-size: 16pt; font-weight: 600; }
            QLabel#body { font-size: 11pt; color: #d6d6dc; }
            QPushButton { background: #161619; color: #ececf0; border: 1px solid #2c2c32;
                          border-radius: 8px; padding: 8px 18px; font-size: 10.5pt; }
            QPushButton:hover { background: #1d1d21; border-color: #3e3e46; }
            QPushButton:disabled { color: #55555c; }
            QPushButton#primary { background: #e6e6ea; color: #0b0b0c; border: none; }
            QPushButton#primary:hover { background: #ffffff; }
        """)
        keys = {"enter": self.t["key_enter"], "any": self.t["key_any"], "down": self.t["key_down"]}
        self.screen = Screen(keys)
        self.step = QLabel(objectName="step")
        self.title = QLabel(objectName="title")
        self.body = QLabel(objectName="body")
        self.body.setWordWrap(True)
        self.body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.body.setMinimumHeight(150)   # the longest page: no jumping canvas
        self.back = QPushButton(self.t["back"])
        self.next = QPushButton(objectName="primary")
        self.back.clicked.connect(lambda: self.go(-1))
        self.next.clicked.connect(self.forward)

        header = TitleBar(self)
        header.setFixedHeight(50)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 0, 0, 0)
        hl.setSpacing(10)
        if os.path.exists(LOGO):
            logo = QLabel()
            logo.setPixmap(QPixmap(LOGO).scaled(26, 26, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            hl.addWidget(logo)
        hl.addWidget(QLabel("MAZE LINUX", objectName="wordmark"))
        self.subtitle = QLabel(objectName="subtitle")
        hl.addWidget(self.subtitle)
        hl.addStretch(1)
        # English first; one click switches the whole guide to Turkish.
        self.lang_btn = QPushButton(objectName="lang")
        self.lang_btn.setCursor(Qt.PointingHandCursor)
        self.lang_btn.clicked.connect(self.toggle_lang)
        hl.addWidget(self.lang_btn)
        hl.addSpacing(6)
        close = CloseButton(self.t["close"])
        close.clicked.connect(self.reject)
        hl.addWidget(close)

        nav = QHBoxLayout()
        nav.addWidget(self.step)
        nav.addStretch(1)
        nav.addWidget(self.back)
        nav.addWidget(self.next)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)
        outer.addWidget(header)
        lay = QVBoxLayout()
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        outer.addLayout(lay, 1)
        lay.addWidget(self.screen, 1)
        lay.addWidget(self.title)
        lay.addWidget(self.body)
        lay.addLayout(nav)
        self.resize(780, 770)
        self.show_page()

    def toggle_lang(self):
        self.lang = "en" if self.lang == "tr" else "tr"
        self.t = TEXT[self.lang]
        self.show_page()

    def last(self):
        return self.i == len(self.screens) - 1

    def go(self, d):
        self.i = max(0, min(len(self.screens) - 1, self.i + d))
        self.show_page()

    def forward(self):
        if self.last():
            self.accept()
        else:
            self.go(1)

    def show_page(self):
        self.setWindowTitle(self.t["window"])
        self.subtitle.setText(self.t["subtitle"])
        self.lang_btn.setText("TÜRKÇE" if self.lang == "en" else "ENGLISH")
        self.lang_btn.setToolTip("Türkçe göster" if self.lang == "en" else "Show in English")
        self.back.setText(self.t["back"])
        self.screen.keys = {"enter": self.t["key_enter"], "any": self.t["key_any"], "down": self.t["key_down"]}
        self.screen.update()
        title, body = self.t["pages"][self.i]
        self.screen.set_screen(self.screens[self.i])
        self.title.setText(title)
        self.body.setText(body.format(label=self.label))
        self.step.setText(self.t["step"].format(n=self.i + 1, total=len(self.screens)))
        self.back.setEnabled(self.i > 0)
        self.next.setText((self.t["reboot"] if self.reboot else self.t["close"])
                          if self.last() else self.t["next"])
        self.next.setFocus()

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Right, Qt.Key_PageDown):
            self.go(1)
        elif ev.key() in (Qt.Key_Left, Qt.Key_PageUp):
            self.go(-1)
        else:
            super().keyPressEvent(ev)


def main():
    ap = argparse.ArgumentParser()
    # Always opens in English; the title bar's button switches to Turkish.
    ap.add_argument("--lang", default="en")
    ap.add_argument("--label", default="MAZE_SYSTEM")
    ap.add_argument("--reboot", action="store_true")
    ap.add_argument("--render", metavar="DIR")
    a = ap.parse_args()

    app = QApplication(sys.argv[:1])
    g = Guide(a.lang, a.label or "MAZE_SYSTEM", a.reboot)
    if a.render:
        os.makedirs(a.render, exist_ok=True)
        g.show()
        for n in range(len(g.screens)):
            g.i = n
            g.show_page()
            app.processEvents()
            g.grab().save(os.path.join(a.render, f"page-{n + 1}.png"))
        return 0
    g.show()
    g.raise_()
    g.activateWindow()
    app.exec()
    return 0


if __name__ == "__main__":
    sys.exit(main())
