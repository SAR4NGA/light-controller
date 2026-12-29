"""
Bass Light v3: control ELK-BLEDOB (Lotus Lantern / Lotuslamp X) LED strips from a PC.

Modes
- Bass pulse:  one fixed color, brightness follows the bass of the PC audio
- Static color: one fixed color, fixed brightness
- Color flow:  a pattern of changing colors
    * choose your own palette (or a preset)
    * order: in sequence, random from palette, or fully random colors
    * change: smooth fade over time, or jump to the next color on each bass hit
    * optional brightness pulsing with the bass

Also: auto-reconnect, follows the Windows default output device.

Install:
    python -m pip install bleak soundcard numpy
Run:
    python bass_light.py

Close Lotus Lantern / Lotuslamp X on your phone first (BLE allows 1 connection).
"""
import asyncio
import colorsys
import random
import threading
import time
import tkinter as tk
from tkinter import ttk, colorchooser

import numpy as np
import soundcard as sc
from bleak import BleakScanner, BleakClient

CHAR_UUID = "0000fff3-0000-1000-8000-00805f9b34fb"
SAMPLE_RATE = 48000
BLOCK = 1024
WINDOW = 2048  # rolling FFT window, ~23 Hz resolution at 48 kHz

PRESETS = {
    "Rainbow": [(255, 0, 0), (255, 128, 0), (255, 255, 0), (0, 255, 0),
                (0, 255, 255), (0, 0, 255), (160, 0, 255), (255, 0, 200)],
    "Fire": [(255, 0, 0), (255, 80, 0), (255, 160, 0), (255, 220, 0)],
    "Ocean": [(0, 60, 255), (0, 160, 255), (0, 255, 220), (0, 255, 120)],
    "Party": [(255, 0, 200), (0, 255, 255), (255, 255, 0), (255, 0, 60)],
    "Red / Blue": [(255, 0, 0), (0, 0, 255)],
}


def pkt_color(r, g, b):
    return bytes([0x7E, 0x00, 0x05, 0x03, r, g, b, 0x00, 0xEF])


PKT_ON = bytes.fromhex("7E0004F00001FF00EF")


class App:
    def __init__(self, root):
        self.root = root
        root.title("Bass Light")
        root.geometry("440x780")

        # shared state (plain attributes so other threads can read them safely)
        self.rgb = (255, 0, 80)
        self.mode = "bass"
        self.master = 1.0
        self.floor = 0.15
        self.min_b = 0.03
        self.release = 0.75
        self.bass_lo = 30
        self.bass_hi = 150
        self.fps = 20
        self.power = True
        self.level = 0.0
        self.running = True

        # color flow settings
        self.palette = list(PRESETS["Rainbow"])
        self.flow_order = "seq"      # seq, rand, full
        self.flow_change = "fade"    # fade, beat
        self.flow_speed = 3.0        # seconds per color (fade mode)
        self.flow_pulse = False      # pulse brightness with bass
        self.f_cur = None
        self.f_next = None
        self.f_t = 0.0
        self.f_idx = -1
        self.f_last = None
        self.prev_level = 0.0
        self.last_beat = 0.0

        # BLE state
        self.client = None
        self.char = None
        self.device = None
        self.last_pkt = None
        self.smooth = 0.0
        self.last_frame_t = time.perf_counter()
        self.task = None

        # background asyncio loop for BLE
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

        # audio capture thread
        threading.Thread(target=self.audio_loop, daemon=True).start()

        self.build_ui()
        self.refresh_palette()
        self.poll_meter()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------------- UI ----------------
    def build_ui(self):
        pad = {"padx": 12, "pady": 5}
        self.status = tk.StringVar(value="Not connected")
        ttk.Label(self.root, textvariable=self.status).pack(anchor="w", **pad)
        self.audio_status = tk.StringVar(value="Audio: starting...")
        ttk.Label(self.root, textvariable=self.audio_status).pack(anchor="w", padx=12)
        ttk.Button(self.root, text="Connect to ELK-BLEDOB", command=self.connect).pack(fill="x", **pad)

        row = ttk.Frame(self.root)
        row.pack(fill="x", **pad)
        self.swatch = tk.Label(row, width=6, bg=self.hex(), relief="sunken")
        self.swatch.pack(side="left")
        ttk.Button(row, text="Pick color", command=self.pick_color).pack(side="left", padx=8)
        self.power_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="Power", variable=self.power_var,
                        command=lambda: setattr(self, "power", self.power_var.get())).pack(side="right")

        mode_row = ttk.Frame(self.root)
        mode_row.pack(fill="x", **pad)
        self.mode_var = tk.StringVar(value="bass")
        for text, val in (("Bass pulse", "bass"), ("Static color", "static"), ("Color flow", "flow")):
            ttk.Radiobutton(mode_row, text=text, value=val, variable=self.mode_var,
                            command=self.on_mode).pack(side="left", padx=6)

        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=8, pady=4)
        tune = ttk.Frame(nb)
        flow = ttk.Frame(nb)
        nb.add(tune, text="Tuning")
        nb.add(flow, text="Color flow")
        self.nb = nb
        self.flow_tab = flow

        # --- tuning tab ---
        self.slider(tune, "Master brightness (%)", 0, 100, 100, lambda v: setattr(self, "master", float(v) / 100))
        self.slider(tune, "Bass threshold (higher = only strong beats)", 0, 90, 15,
                    lambda v: setattr(self, "floor", float(v) / 100))
        self.slider(tune, "Minimum glow between beats (%)", 0, 50, 3,
                    lambda v: setattr(self, "min_b", float(v) / 100))
        self.slider(tune, "Fade speed (left = slow fade, right = sharp blink)", 0, 100, 60,
                    lambda v: setattr(self, "release", 0.95 - float(v) / 100 * 0.85))
        self.slider(tune, "Bass low cutoff (Hz)", 20, 100, 30, lambda v: setattr(self, "bass_lo", int(float(v))))
        self.slider(tune, "Bass high cutoff (Hz)", 80, 300, 150, lambda v: setattr(self, "bass_hi", int(float(v))))
        self.slider(tune, "Update rate (Hz), lower = more stable with other Bluetooth devices", 8, 40, 20,
                    lambda v: setattr(self, "fps", max(8, int(float(v)))))

        # --- color flow tab ---
        ttk.Label(flow, text="Palette (the colors the flow uses)").pack(anchor="w", padx=8, pady=(8, 2))
        lb_row = ttk.Frame(flow)
        lb_row.pack(fill="x", padx=8)
        self.lb = tk.Listbox(lb_row, height=6, exportselection=False)
        self.lb.pack(side="left", fill="both", expand=True)
        btns = ttk.Frame(lb_row)
        btns.pack(side="left", padx=(8, 0), anchor="n")
        ttk.Button(btns, text="Add color", command=self.add_color).pack(fill="x", pady=1)
        ttk.Button(btns, text="Remove", command=self.remove_color).pack(fill="x", pady=1)
        ttk.Button(btns, text="Clear", command=self.clear_palette).pack(fill="x", pady=1)

        pre = ttk.Frame(flow)
        pre.pack(fill="x", padx=8, pady=6)
        ttk.Label(pre, text="Preset:").pack(side="left")
        self.preset_var = tk.StringVar(value="Rainbow")
        cb = ttk.Combobox(pre, textvariable=self.preset_var, values=list(PRESETS.keys()), state="readonly", width=14)
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", self.load_preset)

        ttk.Label(flow, text="Color order").pack(anchor="w", padx=8)
        self.order_var = tk.StringVar(value="seq")
        orow = ttk.Frame(flow)
        orow.pack(fill="x", padx=8)
        for text, val in (("In sequence", "seq"), ("Random from palette", "rand"), ("Fully random", "full")):
            ttk.Radiobutton(orow, text=text, value=val, variable=self.order_var,
                            command=self.on_flow_opts).pack(side="left", padx=4)

        ttk.Label(flow, text="Change colors").pack(anchor="w", padx=8, pady=(8, 0))
        self.change_var = tk.StringVar(value="fade")
        crow = ttk.Frame(flow)
        crow.pack(fill="x", padx=8)
        for text, val in (("Smooth fade over time", "fade"), ("Jump on each bass hit", "beat")):
            ttk.Radiobutton(crow, text=text, value=val, variable=self.change_var,
                            command=self.on_flow_opts).pack(side="left", padx=4)

        self.slider(flow, "Seconds per color (fade mode)", 0.5, 10, 3,
                    lambda v: setattr(self, "flow_speed", float(v)))

        self.pulse_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(flow, text="Also pulse brightness with the bass", variable=self.pulse_var,
                        command=lambda: setattr(self, "flow_pulse", self.pulse_var.get())).pack(anchor="w", padx=8, pady=6)

        ttk.Label(self.root, text="Bass level").pack(anchor="w", padx=12)
        self.meter = ttk.Progressbar(self.root, maximum=100)
        self.meter.pack(fill="x", padx=12, pady=(0, 10))

    def slider(self, parent, label, lo, hi, init, cb):
        ttk.Label(parent, text=label).pack(anchor="w", padx=8, pady=(4, 0))
        s = ttk.Scale(parent, from_=lo, to=hi, command=cb)
        s.set(init)
        s.pack(fill="x", padx=8, pady=(0, 2))

    def on_mode(self):
        self.mode = self.mode_var.get()
        if self.mode == "flow":
            self.nb.select(self.flow_tab)
            self.f_cur = None  # restart the flow

    def on_flow_opts(self):
        self.flow_order = self.order_var.get()
        self.flow_change = self.change_var.get()
        self.f_cur = None

    # ---- palette editing ----
    def hex(self):
        return "#%02x%02x%02x" % self.rgb

    def refresh_palette(self):
        self.lb.delete(0, "end")
        for i, c in enumerate(self.palette):
            hx = "#%02x%02x%02x" % tuple(c)
            self.lb.insert("end", "  " + hx)
            lum = 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
            self.lb.itemconfig(i, bg=hx, fg="black" if lum > 140 else "white")
        self.f_cur = None

    def add_color(self):
        c = colorchooser.askcolor(title="Add a color to the palette")
        if c and c[0]:
            self.palette.append(tuple(int(x) for x in c[0]))
            self.refresh_palette()

    def remove_color(self):
        sel = self.lb.curselection()
        if sel:
            del self.palette[sel[0]]
            self.refresh_palette()

    def clear_palette(self):
        self.palette = []
        self.refresh_palette()

    def load_preset(self, _event=None):
        self.palette = list(PRESETS[self.preset_var.get()])
        self.refresh_palette()

    def pick_color(self):
        c = colorchooser.askcolor(color=self.hex())
        if c and c[0]:
            self.rgb = tuple(int(x) for x in c[0])
            self.swatch.config(bg=self.hex())

    def poll_meter(self):
        self.meter["value"] = self.level * 100
        if self.running:
            self.root.after(50, self.poll_meter)

    def set_status(self, text):
        self.root.after(0, lambda: self.status.set(text))

    def set_audio_status(self, text):
        self.root.after(0, lambda: self.audio_status.set(text))

    # ---------------- Audio ----------------
    def audio_loop(self):
        """Capture loopback audio from the current default speaker.
        Re-opens automatically when the default output device changes."""
        win = np.hanning(WINDOW).astype(np.float32)
        freqs = np.fft.rfftfreq(WINDOW, 1 / SAMPLE_RATE)
        peak = 1e-6
        while self.running:
            try:
                spk = sc.default_speaker()
                name = str(spk.name)
                mic = sc.get_microphone(id=name, include_loopback=True)
                self.set_audio_status(f"Audio: {name}")
                buf = np.zeros(WINDOW, dtype=np.float32)
                last_check = time.time()
                with mic.recorder(samplerate=SAMPLE_RATE, channels=2, blocksize=BLOCK) as rec:
                    while self.running:
                        data = rec.record(numframes=BLOCK)
                        mono = data.mean(axis=1).astype(np.float32)
                        buf = np.concatenate((buf[BLOCK:], mono))
                        spec = np.abs(np.fft.rfft(buf * win))
                        band = (freqs >= self.bass_lo) & (freqs <= self.bass_hi)
                        if band.any():
                            energy = float(spec[band].mean())
                            # auto gain: track recent peak, decay slowly
                            peak = max(energy, peak * 0.9985)
                            norm = energy / (peak + 1e-9)
                            norm = (norm - self.floor) / (1 - self.floor)
                            self.level = float(min(1.0, max(0.0, norm)))
                        # every second, check whether the default speaker changed
                        if time.time() - last_check > 1.0:
                            last_check = time.time()
                            if str(sc.default_speaker().name) != name:
                                break
            except Exception as e:
                self.set_audio_status(f"Audio error, retrying: {e}")
                self.level = 0.0
                time.sleep(2)

    # ---------------- BLE ----------------
    def connect(self):
        asyncio.run_coroutine_threadsafe(self._start(), self.loop)

    async def _start(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except BaseException:
                pass
        await self._drop_client()
        self.device = None
        self.task = asyncio.create_task(self.supervisor())

    async def _drop_client(self):
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = None
        self.char = None
        self.last_pkt = None

    def find_char(self):
        # prefer FFF3, otherwise first writable characteristic
        fallback = None
        for s in self.client.services:
            for c in s.characteristics:
                if c.uuid.lower() == CHAR_UUID:
                    return c
                if fallback is None and ("write" in c.properties or "write-without-response" in c.properties):
                    fallback = c
        return fallback

    async def supervisor(self):
        """Keeps the light connected and streams frames. Reconnects on any failure."""
        while self.running:
            try:
                if not (self.client and self.client.is_connected):
                    self.set_status("Scanning for ELK-BLEDOB...")
                    if self.device is None:
                        self.device = await BleakScanner.find_device_by_filter(
                            lambda d, ad: (d.name or "").upper().startswith("ELK-"), timeout=8)
                    if self.device is None:
                        self.set_status("Not found (close the phone app). Retrying...")
                        await asyncio.sleep(3)
                        continue
                    self.client = BleakClient(self.device)
                    await self.client.connect()
                    self.char = self.find_char()
                    await self.client.write_gatt_char(self.char, PKT_ON, response=False)
                    self.last_pkt = None
                    self.set_status(f"Connected to {self.device.name}")
                await self.send_frame()
                await asyncio.sleep(1 / self.fps)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.set_status(f"Link lost ({type(e).__name__}), reconnecting...")
                await self._drop_client()
                self.device = None  # force a fresh scan, the address may have changed
                await asyncio.sleep(2)

    # ---------------- Color flow engine ----------------
    def pick_next(self, pal):
        if self.flow_order == "full" or not pal:
            r, g, b = colorsys.hsv_to_rgb(random.random(), 1.0, 1.0)
            return (r * 255, g * 255, b * 255)
        if self.flow_order == "rand":
            choices = [c for c in pal if c != self.f_last] or pal
            c = random.choice(choices)
        else:
            self.f_idx = (self.f_idx + 1) % len(pal)
            c = pal[self.f_idx]
        self.f_last = c
        return tuple(float(x) for x in c)

    def flow_color(self, dt, raw, now):
        pal = list(self.palette)
        if self.f_cur is None:
            self.f_idx = -1
            self.f_last = None
            self.f_cur = self.pick_next(pal)
            self.f_next = self.pick_next(pal)
            self.f_t = 0.0

        if self.flow_change == "beat":
            beat = raw > 0.6 and self.prev_level <= 0.6 and (now - self.last_beat) > 0.2
            self.prev_level = raw
            if beat:
                self.last_beat = now
                self.f_cur = self.pick_next(pal)
            return self.f_cur

        self.prev_level = raw
        self.f_t += dt / max(0.2, self.flow_speed)
        while self.f_t >= 1.0:
            self.f_t -= 1.0
            self.f_cur = self.f_next
            self.f_next = self.pick_next(pal)
        t = self.f_t
        return tuple(a + (b - a) * t for a, b in zip(self.f_cur, self.f_next))

    async def send_frame(self):
        now = time.perf_counter()
        dt = min(0.25, now - self.last_frame_t)
        self.last_frame_t = now

        raw = self.level
        self.smooth = raw if raw > self.smooth else max(raw, self.smooth * self.release)
        pulse_out = (self.min_b + (1 - self.min_b) * self.smooth) * self.master

        color = self.rgb
        if not self.power:
            out = 0.0
        elif self.mode == "static":
            out = self.master
        elif self.mode == "bass":
            out = pulse_out
        else:
            color = self.flow_color(dt, raw, now)
            out = pulse_out if self.flow_pulse else self.master

        r, g, b = (int(max(0, min(255, c * out))) for c in color)
        pkt = pkt_color(r, g, b)
        if pkt != self.last_pkt:
            await self.client.write_gatt_char(self.char, pkt, response=False)
            self.last_pkt = pkt

    def on_close(self):
        self.running = False
        if self.client and self.client.is_connected:
            fut = asyncio.run_coroutine_threadsafe(self.client.disconnect(), self.loop)
            try:
                fut.result(timeout=3)
            except Exception:
                pass
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()