"""WiFi hareket algılama - radar görünümlü arayüz.

wifi_motion.py'deki ölçüm ve skor mantığını kullanır. Not: tek bir WiFi
bağlantısı hareketin yönünü bilemez; radar üzerindeki açı görseldir,
merkeze yakınlık ve parlaklık hareketin şiddetini gösterir.

Kullanım:
    python radar.py [--calib 30] [--threshold 3.0]
"""
import argparse
import math
import random
import statistics
import threading
import time
import tkinter as tk
from collections import deque
from pathlib import Path

from wifi_motion import Pinger, WifiReader, build_baseline, default_gateway, score, window_features

LOG_PATH = Path(__file__).with_name("radar_log.csv")

BG = "#030a05"
GRID = "#0f3d1c"
GREEN = "#2bff6a"
DIM = "#1a7a3a"
AMBER = "#ffb02e"
RED = "#ff3b3b"
TEXT = "#b8ffcc"
FONT = "Consolas"


class Detector(threading.Thread):
    """Arka planda ölçüm yapar; arayüz bu nesnenin alanlarını okur."""

    def __init__(self, calib, threshold, window=3.0, rate=10):
        super().__init__(daemon=True)
        self.calib, self.threshold, self.rate = calib, threshold, rate
        self.wifi = WifiReader()
        self.gateway = default_gateway()
        self.pinger = Pinger(self.gateway)
        self.win = deque(maxlen=int(window * rate))
        self.history = deque([0.0] * 600, maxlen=600)  # son 60 sn
        self.events = deque(maxlen=12)
        self.reading, self.rtt = None, 0
        self.score, self.moving, self.connected = 0.0, False, True
        self.calib_left, self.baseline = calib, None
        self.beep = True
        self.recalibrate_requested = False
        self.log = open(LOG_PATH, "w", buffering=1, encoding="utf-8")

    def _log(self, *fields):
        self.log.write(time.strftime("%H:%M:%S") + "," + ",".join(map(str, fields)) + "\n")

    def recalibrate(self):
        self.recalibrate_requested = True

    def _sample(self):
        reading = self.wifi.read()
        self.connected = reading is not None
        if not reading:
            self.win.clear()
            time.sleep(1)
            return False
        self.reading, self.rtt = reading, self.pinger.ping()
        self.win.append((*reading, self.rtt))
        return len(self.win) >= 2

    def _calibrate(self):
        self.baseline, self.moving, self.score = None, False, 0.0
        feats, start = [], time.time()
        while time.time() - start < self.calib:
            t0 = time.time()
            if self._sample() and len(self.win) == self.win.maxlen:
                feats.append(window_features(self.win))
            self.calib_left = self.calib - (time.time() - start)
            time.sleep(max(0, 1 / self.rate - (time.time() - t0)))
        if not feats:  # bağlantı yoksa tekrar dene
            return self._calibrate()
        self.baseline = build_baseline(feats)
        self._log("kalibrasyon", {k: (round(m, 3), round(s, 3)) for k, (m, s) in self.baseline.items()})

    def run(self):
        self._calibrate()
        hits = 0
        while True:
            if self.recalibrate_requested:
                self.recalibrate_requested = False
                self._calibrate()
                hits = 0
            t0 = time.time()
            if self._sample():
                self.score = score(window_features(self.win), self.baseline)
                hits = hits + 1 if self.score > self.threshold else max(0, hits - 1)
                was_moving, self.moving = self.moving, hits >= self.rate * 0.5
                self._log(*self.reading, self.rtt, round(self.score, 3), int(self.moving))
                if self.moving and not was_moving:
                    self.events.appendleft((time.strftime("%H:%M:%S"), self.score))
                    if self.beep:
                        import winsound
                        winsound.Beep(1200, 200)
            else:
                self.score, hits = 0.0, 0
            self.history.append(self.score)
            time.sleep(max(0, 1 / self.rate - (time.time() - t0)))


class RadarApp:
    SIZE = 520
    SWEEP_SPEED = 90  # derece/sn

    def __init__(self, root, det):
        self.root, self.det = root, det
        self.angle, self.blips, self.last_frame = 0.0, [], time.time()
        root.title("WiFi Radar")
        root.configure(bg=BG)
        root.minsize(900, 700)

        self.radar = tk.Canvas(root, width=self.SIZE, height=self.SIZE, bg=BG, highlightthickness=0)
        self.radar.grid(row=0, column=0, padx=16, pady=16)

        side = tk.Frame(root, bg=BG)
        side.grid(row=0, column=1, sticky="nsew", padx=(0, 16), pady=16)
        root.columnconfigure(1, weight=1)

        self.status = tk.Label(side, font=(FONT, 26, "bold"), bg=BG, fg=GREEN, anchor="w")
        self.status.pack(fill="x")
        self.score_lbl = tk.Label(side, font=(FONT, 14), bg=BG, fg=TEXT, anchor="w")
        self.score_lbl.pack(fill="x", pady=(4, 12))
        self.stats = tk.Label(side, font=(FONT, 11), bg=BG, fg=TEXT, justify="left", anchor="w")
        self.stats.pack(fill="x")

        tk.Label(side, text="Hassasiyet eşiği (düşük = hassas)", font=(FONT, 10), bg=BG,
                 fg=DIM, anchor="w").pack(fill="x", pady=(16, 0))
        self.thr = tk.Scale(side, from_=1.0, to=8.0, resolution=0.1, orient="horizontal",
                            bg=BG, fg=TEXT, troughcolor=GRID, highlightthickness=0,
                            activebackground=GREEN, command=self._set_threshold)
        self.thr.set(det.threshold)
        self.thr.pack(fill="x")

        buttons = tk.Frame(side, bg=BG)
        buttons.pack(fill="x", pady=8)
        tk.Button(buttons, text="Yeniden kalibre et", command=det.recalibrate, bg=GRID, fg=TEXT,
                  activebackground=DIM, relief="flat", font=(FONT, 10), padx=10).pack(side="left")
        self.beep_var = tk.BooleanVar(value=True)
        tk.Checkbutton(buttons, text="Ses", variable=self.beep_var, bg=BG, fg=TEXT,
                       selectcolor=GRID, activebackground=BG, font=(FONT, 10),
                       command=lambda: setattr(det, "beep", self.beep_var.get())).pack(side="left", padx=12)

        tk.Label(side, text="Son algılamalar", font=(FONT, 10), bg=BG, fg=DIM,
                 anchor="w").pack(fill="x", pady=(12, 0))
        self.events = tk.Label(side, font=(FONT, 11), bg=BG, fg=AMBER, justify="left", anchor="nw")
        self.events.pack(fill="both", expand=True)

        tk.Label(side, text="Not: yön bilgisi yoktur. Merkeze yakınlık\nve parlaklık hareket şiddetini gösterir.",
                 font=(FONT, 9), bg=BG, fg=DIM, justify="left", anchor="w").pack(fill="x", side="bottom")

        self.graph = tk.Canvas(root, height=130, bg=BG, highlightthickness=0)
        self.graph.grid(row=1, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 16))
        root.rowconfigure(1, weight=1)

        self._tick()

    def _set_threshold(self, value):
        self.det.threshold = float(value)

    # --- çizim ---

    def _draw_radar(self, dt):
        c, det = self.radar, self.det
        c.delete("all")
        cx = cy = self.SIZE / 2
        r = self.SIZE / 2 - 10
        intensity = min(1.0, det.score / (det.threshold * 2)) if det.baseline else 0.0

        for k in range(1, 5):
            rr = r * k / 4
            c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, outline=GRID, width=1)
        for a in range(0, 360, 30):
            x, y = cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))
            c.create_line(cx, cy, x, y, fill=GRID)

        # Merkezde skorla büyüyen nabız halkası
        pulse = r * 0.08 + r * 0.35 * intensity * (0.85 + 0.15 * math.sin(time.time() * 8))
        color = RED if det.moving else (AMBER if intensity > 0.35 else DIM)
        c.create_oval(cx - pulse, cy - pulse, cx + pulse, cy + pulse, outline=color, width=2)

        # Tarama çizgisi ve iz
        self.angle = (self.angle + self.SWEEP_SPEED * dt) % 360
        for i in range(24):
            a = math.radians(self.angle - i * 1.5)
            shade = max(0, 255 - i * 11)
            c.create_line(cx, cy, cx + r * math.cos(a), cy + r * math.sin(a),
                          fill=f"#00{shade:02x}{int(shade * 0.4):02x}", width=2)

        # Skor yüksekse tarama çizgisi üzerine iz bırak
        if det.baseline and intensity > 0.25 and random.random() < intensity:
            dist = r * (1 - intensity) * 0.85 + r * 0.1 + random.uniform(-12, 12)
            self.blips.append([self.angle + random.uniform(-4, 0), dist, 1.0, det.moving])

        alive = []
        for blip in self.blips:
            ang, dist, life, hot = blip
            a = math.radians(ang)
            x, y = cx + dist * math.cos(a), cy + dist * math.sin(a)
            size = 3 + 6 * life
            base = (255, 59, 59) if hot else (255, 176, 46)
            col = "#%02x%02x%02x" % tuple(int(v * life) for v in base)
            c.create_oval(x - size, y - size, x + size, y + size, fill=col, outline="")
            blip[2] -= dt / 3.5
            if blip[2] > 0:
                alive.append(blip)
        self.blips = alive[-150:]

        c.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, fill=GREEN, outline="")
        c.create_text(cx, cy + 16, text="PC", fill=DIM, font=(FONT, 9))

        if not det.baseline:
            c.create_text(cx, cy - r * 0.55, text=f"KALİBRASYON  {max(0, det.calib_left):.0f} sn",
                          fill=AMBER, font=(FONT, 16, "bold"))
            c.create_text(cx, cy - r * 0.55 + 24, text="lütfen kıpırdamayın", fill=DIM, font=(FONT, 11))

    def _draw_graph(self):
        g, det = self.graph, self.det
        g.delete("all")
        w, h = max(g.winfo_width(), 100), max(g.winfo_height(), 60)
        top = det.threshold * 2
        y_of = lambda v: h - 8 - (h - 16) * min(v, top) / top
        ty = y_of(det.threshold)
        g.create_line(0, ty, w, ty, fill=RED, dash=(4, 4))
        g.create_text(6, ty - 8, text=f"eşik {det.threshold:.1f}", fill=RED, anchor="w", font=(FONT, 9))
        hist = list(det.history)
        step = w / (len(hist) - 1)
        pts = []
        for i, v in enumerate(hist):
            pts += [i * step, y_of(v)]
        g.create_line(*pts, fill=GREEN, width=2)
        g.create_text(w - 6, 8, text="son 60 sn", fill=DIM, anchor="e", font=(FONT, 9))

    def _update_panel(self):
        det = self.det
        if not det.connected:
            self.status.config(text="BAĞLANTI YOK", fg=AMBER)
        elif not det.baseline:
            self.status.config(text="KALİBRASYON", fg=AMBER)
        elif det.moving:
            self.status.config(text="HAREKET VAR", fg=RED)
        else:
            self.status.config(text="SAKİN", fg=GREEN)
        self.score_lbl.config(text=f"Skor: {det.score:5.2f}")
        if det.reading:
            rssi, qual, rx, tx = det.reading
            self.stats.config(text=f"RSSI     {rssi} dBm\nKalite   %{qual}\n"
                                   f"Rx / Tx  {rx:.0f} / {tx:.0f} Mbps\nPing     {det.rtt} ms\n"
                                   f"Modem    {det.gateway}")
        self.events.config(text="\n".join(f"{t}  skor {s:.1f}" for t, s in det.events) or "-")

    def _tick(self):
        now = time.time()
        dt, self.last_frame = now - self.last_frame, now
        self._draw_radar(dt)
        self._draw_graph()
        self._update_panel()
        self.root.after(33, self._tick)


def main():
    ap = argparse.ArgumentParser(description="WiFi hareket radarı")
    ap.add_argument("--calib", type=int, default=30, help="kalibrasyon süresi, sn")
    ap.add_argument("--threshold", type=float, default=3.0, help="başlangıç eşiği")
    args = ap.parse_args()

    det = Detector(args.calib, args.threshold)
    det.start()
    root = tk.Tk()
    RadarApp(root, det)
    root.mainloop()


if __name__ == "__main__":
    main()
