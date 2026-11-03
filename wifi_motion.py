"""WiFi hareket algılama (deneysel, ek donanımsız).

Windows Native WiFi API'den RSSI, sinyal kalitesi ve bağlantı hızlarını,
modeme gönderilen ICMP ping'lerden gecikmeyi okur. Önce boş odada
kalibrasyon yapar, sonra bu sinyallerdeki dalgalanma normalin üstüne
çıkınca "hareket" uyarısı verir.

Kullanım:
    python wifi_motion.py                 # 30 sn kalibrasyon + izleme
    python wifi_motion.py --calib 60 --threshold 2.5 --log kayit.csv
"""
import argparse
import csv
import ctypes
import socket
import statistics
import struct
import subprocess
import sys
import time
from collections import deque
from ctypes import wintypes as w

WLAN_OPCODE_CURRENT_CONNECTION = 7
WLAN_OPCODE_RSSI = 0x10000102


class GUID(ctypes.Structure):
    _fields_ = [("a", w.DWORD), ("b", w.WORD), ("c", w.WORD), ("d", ctypes.c_ubyte * 8)]


class WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [("guid", GUID), ("desc", w.WCHAR * 256), ("state", ctypes.c_int)]


class WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [("count", w.DWORD), ("index", w.DWORD), ("items", WLAN_INTERFACE_INFO * 1)]


class DOT11_SSID(ctypes.Structure):
    _fields_ = [("length", w.ULONG), ("ssid", ctypes.c_ubyte * 32)]


class WLAN_ASSOCIATION_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("ssid", DOT11_SSID), ("bss_type", ctypes.c_int), ("bssid", ctypes.c_ubyte * 6),
                ("phy_type", ctypes.c_int), ("phy_index", w.ULONG), ("quality", w.ULONG),
                ("rx_rate", w.ULONG), ("tx_rate", w.ULONG)]


class WLAN_CONNECTION_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("state", ctypes.c_int), ("mode", ctypes.c_int), ("profile", w.WCHAR * 256),
                ("assoc", WLAN_ASSOCIATION_ATTRIBUTES)]


class WifiReader:
    def __init__(self):
        self.api = ctypes.windll.wlanapi
        self.handle = None
        if not self._open():
            sys.exit("WiFi arayüzü bulunamadı.")

    def _open(self):
        """WLAN oturumunu (yeniden) açar; bant/erişim noktası değişiminden sonra gerekir."""
        if self.handle:
            self.api.WlanCloseHandle(self.handle, None)
        self.handle = w.HANDLE()
        version = w.DWORD()
        if self.api.WlanOpenHandle(2, None, ctypes.byref(version), ctypes.byref(self.handle)):
            return False
        ifaces = ctypes.POINTER(WLAN_INTERFACE_INFO_LIST)()
        if self.api.WlanEnumInterfaces(self.handle, None, ctypes.byref(ifaces)) or not ifaces.contents.count:
            return False
        items = ctypes.cast(ctypes.byref(ifaces.contents.items),
                            ctypes.POINTER(WLAN_INTERFACE_INFO * ifaces.contents.count)).contents
        # Birden fazla arayüz varsa bağlı olanı (state 1) seç
        chosen = next((i for i in items if i.state == 1), items[0])
        self.guid, self.name = GUID.from_buffer_copy(chosen.guid), chosen.desc
        self.api.WlanFreeMemory(ifaces)
        return True

    def _query(self, opcode, ctype):
        size, ptr = w.DWORD(), ctypes.c_void_p()
        if self.api.WlanQueryInterface(self.handle, ctypes.byref(self.guid), opcode, None,
                                       ctypes.byref(size), ctypes.byref(ptr), None):
            return None
        value = ctypes.cast(ptr, ctypes.POINTER(ctype)).contents
        result = value.value if ctype is ctypes.c_long else (
            value.assoc.quality, value.assoc.rx_rate / 1000, value.assoc.tx_rate / 1000)
        self.api.WlanFreeMemory(ptr)
        return result

    def read(self):
        for attempt in range(2):
            rssi = self._query(WLAN_OPCODE_RSSI, ctypes.c_long)
            conn = self._query(WLAN_OPCODE_CURRENT_CONNECTION, WLAN_CONNECTION_ATTRIBUTES)
            if rssi is not None and conn is not None:
                return rssi, *conn
            if attempt == 0:
                self._open()
        return None


class Pinger:
    """Modeme ICMP ping atar: hem gecikme ölçer hem de sürücünün sinyal verisini taze tutar."""

    def __init__(self, host):
        self.api = ctypes.windll.iphlpapi
        self.api.IcmpCreateFile.restype = w.HANDLE
        self.api.IcmpSendEcho.argtypes = [w.HANDLE, w.ULONG, ctypes.c_void_p, w.WORD,
                                          ctypes.c_void_p, ctypes.c_void_p, w.DWORD, w.DWORD]
        self.handle = self.api.IcmpCreateFile()
        self.addr = struct.unpack("<I", socket.inet_aton(host))[0]
        self.reply = ctypes.create_string_buffer(256)

    def ping(self):
        if self.api.IcmpSendEcho(self.handle, self.addr, b"x" * 32, 32, None, self.reply, 256, 200):
            return struct.unpack_from("<I", self.reply, 8)[0]
        return 200


def default_gateway():
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-NetRoute -DestinationPrefix 0.0.0.0/0 | Sort-Object RouteMetric"
                          " | Select-Object -First 1).NextHop"],
                         capture_output=True, text=True).stdout.strip()
    return out or "192.168.1.1"


def window_features(samples):
    """Bir pencere içindeki dalgalanmayı özetler: her sinyal için std + değişim sayısı."""
    rssi, qual, rx, tx, rtt = zip(*samples)
    changes = lambda xs: sum(a != b for a, b in zip(xs, xs[1:]))
    return {
        "rssi_std": statistics.pstdev(rssi),
        "qual_std": statistics.pstdev(qual),
        "rate_changes": changes(rx) + changes(tx),
        "rtt_std": statistics.pstdev(rtt),
    }


def build_baseline(calib_feats, trim=0.25):
    """Kalibrasyon pencerelerinden normal seviyeyi çıkarır.

    Her özellikte en yüksek %25'lik dilim atılır; böylece kalibrasyon sırasında
    biri kıpırdasa veya bant değişse bile eşik şişmez.
    """
    baseline = {}
    for key in calib_feats[0]:
        values = sorted(f[key] for f in calib_feats)
        kept = values[:max(2, int(len(values) * (1 - trim)))]
        baseline[key] = (statistics.mean(kept), statistics.pstdev(kept))
    return baseline


def score(features, baseline):
    """Her özelliğin kalibrasyondaki normale göre kaç kat saptığının ağırlıklı toplamı."""
    total = 0.0
    for key, value in features.items():
        mean, std = baseline[key]
        total += max(0.0, (value - mean) / max(std, 0.5))
    return total / len(features)


def bar(value, threshold, width=30):
    filled = min(width, int(value / (threshold * 2) * width))
    mark = int(width / 2)
    cells = ["█" if i < filled else "·" for i in range(width)]
    cells[mark] = "|" if cells[mark] == "·" else cells[mark]
    return "".join(cells)


def main():
    ap = argparse.ArgumentParser(description="WiFi sinyalinden hareket algılama (deneysel)")
    ap.add_argument("--calib", type=int, default=30, help="kalibrasyon süresi, sn (oda boş olmalı)")
    ap.add_argument("--threshold", type=float, default=3.0, help="hareket eşiği (düşük = hassas)")
    ap.add_argument("--window", type=float, default=3.0, help="analiz penceresi, sn")
    ap.add_argument("--rate", type=float, default=10, help="saniyedeki örnek sayısı")
    ap.add_argument("--gateway", help="ping atılacak modem IP'si (varsayılan: otomatik)")
    ap.add_argument("--log", help="ölçümleri yazacağı CSV dosyası")
    ap.add_argument("--no-beep", action="store_true", help="hareket algılanınca ses çalma")
    args = ap.parse_args()

    import os
    os.system("")  # Windows konsolunda ANSI renklerini aç
    sys.stdout.reconfigure(encoding="utf-8")

    wifi = WifiReader()
    gateway = args.gateway or default_gateway()
    pinger = Pinger(gateway)
    period = 1 / args.rate
    win = deque(maxlen=int(args.window * args.rate))
    log = csv.writer(open(args.log, "w", newline="", buffering=1)) if args.log else None
    if log:
        log.writerow(["zaman", "rssi", "kalite", "rx_mbps", "tx_mbps", "rtt_ms", "skor", "hareket"])

    print(f"Arayüz: {wifi.name}  |  Modem: {gateway}")
    print(f"Kalibrasyon {args.calib} sn sürecek. Lütfen odadan çıkın veya kıpırdamayın...")

    calib_feats, start = [], time.time()
    while time.time() - start < args.calib:
        t0 = time.time()
        reading = wifi.read()
        if reading:
            win.append((*reading, pinger.ping()))
        if len(win) == win.maxlen:
            calib_feats.append(window_features(win))
        left = args.calib - (time.time() - start)
        print(f"\r  kalan {left:4.0f} sn", end="", flush=True)
        time.sleep(max(0, period - (time.time() - t0)))

    if not calib_feats:
        sys.exit("\nKalibrasyon için yeterli veri yok, --calib değerini artırın.")
    baseline = build_baseline(calib_feats)
    print("\rKalibrasyon tamam. İzleniyor (çıkmak için Ctrl+C)\n")

    hits, moving, last_alert = 0, False, 0.0
    try:
        while True:
            t0 = time.time()
            reading = wifi.read()
            if not reading:
                print("\r\033[KWiFi bağlantısı yok...", end="", flush=True)
                win.clear()  # kopma öncesi veriler yeni bağlantıyla karışmasın
                hits = 0
                time.sleep(1)
                continue
            rtt = pinger.ping()
            win.append((*reading, rtt))
            if len(win) < 2:
                continue
            s = score(window_features(win), baseline)

            # Tek tük sıçramaları yoksay: üst üste birkaç örnek eşiği aşmalı
            hits = hits + 1 if s > args.threshold else max(0, hits - 1)
            was_moving, moving = moving, hits >= args.rate * 0.5
            if moving and not was_moving:
                stamp = time.strftime("%H:%M:%S")
                print(f"\r\033[K\033[91m[{stamp}] HAREKET ALGILANDI\033[0m")
                if not args.no_beep and time.time() - last_alert > 5:
                    import winsound
                    winsound.Beep(1200, 250)
                    last_alert = time.time()

            rssi, qual, rx, tx = reading
            status = "\033[91mHAREKET\033[0m" if moving else "\033[92msakin  \033[0m"
            print(f"\r\033[K{status} skor {s:5.2f} [{bar(s, args.threshold)}]  "
                  f"RSSI {rssi} dBm  kalite %{qual}  rx/tx {rx:.0f}/{tx:.0f} Mbps  ping {rtt} ms",
                  end="", flush=True)
            if log:
                log.writerow([time.strftime("%H:%M:%S"), rssi, qual, rx, tx, rtt, round(s, 3), int(moving)])
            time.sleep(max(0, period - (time.time() - t0)))
    except KeyboardInterrupt:
        print("\nÇıkılıyor.")


if __name__ == "__main__":
    main()
