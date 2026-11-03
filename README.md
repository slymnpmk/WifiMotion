# WifiMotion

**English** · [Türkçe](README.tr.md)

> Experimental, hardware-free motion detection for Windows: watch how your own Wi-Fi link fluctuates and raise an alert when someone moves in the room.

WifiMotion reads link metrics that every Windows laptop already exposes (RSSI, signal quality, PHY rx/tx rates) and pairs them with ICMP round-trip times to your router. It first learns what an empty, still room looks like, then flags *motion* whenever the fluctuation of those signals rises clearly above that baseline. There are two front ends: a terminal monitor and a radar-style desktop window.

It is a proof of concept, not a security product. Read [Limitations](#limitations) before relying on it.

---

## Features

- **No extra hardware**: uses the Wi-Fi adapter you already have, through the Windows Native Wi-Fi API (`wlanapi.dll`) via `ctypes`.
- **Four signals per sample**: RSSI (dBm), link quality (%), rx/tx rates (Mbps) and ping RTT to the default gateway (`iphlpapi.dll` `IcmpSendEcho`). The pings also keep the driver's signal readings fresh.
- **Self-calibrating**: an initial calibration period (30 s by default) builds a per-feature baseline. The top 25% of calibration windows are trimmed, so a brief movement or band switch during calibration does not inflate the threshold.
- **Robust scoring**: sliding window (3 s at 10 Hz), standardised deviation score averaged over features, and a hit counter so that single spikes do not trigger an alert.
- **Resilient connection handling**: reopens the WLAN session after roaming or band changes and clears the window on disconnect.
- **Terminal mode** (`wifi_motion.py`): coloured live status line, score bar, beep on new motion, optional CSV log.
- **Radar mode** (`radar.py`): Tkinter radar with sweep, intensity pulse and blips, live link stats, 60-second score graph with threshold line, adjustable sensitivity slider, recalibrate button, sound toggle and a recent-detections list.

## Tech stack

| Area | Choice |
|---|---|
| Language | Python 3.8+ (standard library only) |
| OS / platform | Windows 10/11 with a Wi-Fi adapter |
| Native APIs | `wlanapi.dll` (WlanOpenHandle, WlanEnumInterfaces, WlanQueryInterface), `iphlpapi.dll` (IcmpCreateFile, IcmpSendEcho) via `ctypes` |
| GUI | Tkinter (`radar.py`) |
| Gateway discovery | PowerShell `Get-NetRoute` (falls back to `192.168.1.1`) |
| Audio alert | `winsound` |
| Data output | CSV |
| Dependencies | none outside the standard library |

## Architecture

`wifi_motion.py` holds all measurement and scoring logic and is also the terminal app. `radar.py` imports those building blocks, runs them on a background `Detector` thread and renders the state at ~30 fps.

```mermaid
flowchart LR
    subgraph Windows
        WLAN["wlanapi.dll<br/>RSSI, quality, rx/tx"]
        ICMP["iphlpapi.dll<br/>ICMP echo to gateway"]
    end
    WR[WifiReader] --> WLAN
    PG[Pinger] --> ICMP
    WR --> S["Sample<br/>(rssi, quality, rx, tx, rtt)"]
    PG --> S
    S --> W["Sliding window<br/>3 s × 10 Hz"]
    W --> F["window_features<br/>std devs + rate changes"]
    F -->|calibration phase| B["build_baseline<br/>trimmed mean / std"]
    F -->|monitoring phase| SC["score vs baseline"]
    B --> SC
    SC --> H{"hits ≥ rate × 0.5?"}
    H -->|yes| M["MOTION<br/>alert + beep"]
    H -->|no| C[calm]
    M --> OUT1["Terminal UI<br/>(wifi_motion.py)"]
    C --> OUT1
    M --> OUT2["Tk radar<br/>(radar.py)"]
    C --> OUT2
    SC --> LOG[(CSV log)]
```

### Detection model

For each window the features are:

| Feature | Meaning |
|---|---|
| `rssi_std` | population std dev of RSSI |
| `qual_std` | population std dev of link quality |
| `rate_changes` | number of rx + tx rate changes |
| `rtt_std` | population std dev of ping RTT |

The score is the mean over features of `max(0, (value − mean) / max(std, 0.5))` using the calibration baseline. Each sample above the threshold increments a hit counter, each sample below decrements it; motion is declared while the counter is at least half the sample rate (≈ 0.5 s of sustained deviation).

## Project structure

```
WifiMotion/
├── wifi_motion.py      # Wi-Fi/ICMP readers, feature extraction, baseline, scoring, terminal app
├── radar.py            # Tkinter radar UI + background Detector thread
└── .gitignore
```

## Getting started

### Prerequisites

- Windows 10 or 11, connected to a Wi-Fi network (Ethernet-only machines will not work).
- Python 3.8 or newer with Tkinter (included in the python.org installer).
- The router should answer ICMP echo requests; otherwise RTT reads as 200 ms (timeout) and only the Wi-Fi features carry information.

### Run

```powershell
git clone https://github.com/slymnpmk/WifiMotion.git
cd WifiMotion

# terminal monitor: 30 s calibration, then live monitoring (Ctrl+C to quit)
python wifi_motion.py

# longer calibration, more sensitive threshold, write a CSV log
python wifi_motion.py --calib 60 --threshold 2.5 --log session.csv

# radar window
python radar.py --calib 30 --threshold 3.0
```

Leave the room (or stay perfectly still) during calibration. Keep the laptop in a fixed position afterwards; moving the PC itself changes the link and will register as motion.

### Command-line options

`wifi_motion.py`

| Option | Default | Description |
|---|---|---|
| `--calib` | `30` | calibration length in seconds (room should be empty) |
| `--threshold` | `3.0` | motion threshold; lower is more sensitive |
| `--window` | `3.0` | analysis window in seconds |
| `--rate` | `10` | samples per second |
| `--gateway` | auto | IP address to ping (default: gateway from the routing table) |
| `--log` | – | CSV file for measurements |
| `--no-beep` | off | do not beep on motion |

`radar.py` accepts `--calib` and `--threshold`; the threshold can also be changed live with the slider, and the window has a *recalibrate* button and a sound toggle.

### Test

There is no automated test suite. A practical check is to run the terminal mode with `--log`, calibrate in an empty room, then walk between the laptop and the router and confirm the score crosses the threshold.

## Configuration notes

- No configuration files, credentials or API keys are needed or present.
- `radar.py` always writes `radar_log.csv` next to the script and overwrites it on each start. The first row records the calibration baseline; later rows are `time, rssi, quality, rx_mbps, tx_mbps, rtt_ms, score, motion`.
- `wifi_motion.py` writes a header row (`zaman, rssi, kalite, rx_mbps, tx_mbps, rtt_ms, skor, hareket`) when `--log` is given.

## Localisation

The console output, CLI help and radar UI are in **Turkish** only, and the code comments are in Turkish too. There is no localisation layer; the strings live directly in the two scripts.

## Limitations

- A single Wi-Fi link has **no direction information**. The angle of the blips on the radar is purely decorative; only distance from the centre and brightness reflect the motion intensity.
- Sensitivity depends heavily on the room geometry, where the laptop and router sit, and how often the driver refreshes its readings. Adapters that report coarse RSSI produce weaker signals.
- Interference, roaming, band steering and other traffic can cause false positives. Recalibrate when the environment changes.
- Windows only, because it relies on Win32 DLLs, `winsound` and PowerShell.

## Status and roadmap

An experimental prototype (single initial commit). Ideas that follow naturally from the code, not commitments:

- English UI strings / a simple message table
- Packaging as a module with a `requirements`/`pyproject` file
- Recorded-data replay mode for tuning thresholds offline from CSV logs
- Using channel state information (CSI) on supported hardware for real localisation

## License

[MIT](LICENSE)
