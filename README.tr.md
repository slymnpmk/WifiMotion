# WifiMotion

[English](README.md) · **Türkçe**

> Windows için deneysel, ek donanım gerektirmeyen hareket algılama: kendi Wi-Fi bağlantınızdaki dalgalanmayı izler, odada biri hareket edince uyarır.

WifiMotion, her Windows dizüstünün zaten sunduğu bağlantı ölçümlerini (RSSI, sinyal kalitesi, rx/tx bağlantı hızları) okur ve bunları modeme atılan ICMP ping sürelerle birlikte değerlendirir. Önce boş ve sakin bir odanın nasıl göründüğünü öğrenir; sonra bu sinyallerdeki dalgalanma normalin belirgin şekilde üstüne çıktığında *hareket* uyarısı verir. İki arayüzü vardır: terminal izleyicisi ve radar görünümlü masaüstü penceresi.

Bu bir kavram kanıtıdır, güvenlik ürünü değildir. Güvenmeden önce [Sınırlamalar](#sınırlamalar) bölümüne göz atın.

---

## Özellikler

- **Ek donanım yok**: mevcut Wi-Fi kartını, `ctypes` üzerinden Windows Native Wi-Fi API'si (`wlanapi.dll`) ile kullanır.
- **Her örnekte dört sinyal**: RSSI (dBm), bağlantı kalitesi (%), rx/tx hızları (Mbps) ve varsayılan ağ geçidine ping süresi (`iphlpapi.dll` `IcmpSendEcho`). Ping'ler aynı zamanda sürücünün sinyal verisini taze tutar.
- **Kendi kendini kalibre eder**: başlangıçtaki kalibrasyon süresinde (varsayılan 30 sn) her özellik için normal seviye çıkarılır. Kalibrasyon pencerelerinin en yüksek %25'lik dilimi atıldığından, bu sırada biri kıpırdasa ya da bant değişse bile eşik şişmez.
- **Sağlam puanlama**: kayan pencere (10 Hz'de 3 sn), özellikler üzerinden ortalaması alınan standart sapma skoru ve tek tük sıçramaların alarm üretmesini engelleyen isabet sayacı.
- **Bağlantı kopmalarına dayanıklı**: dolaşım (roaming) ya da bant değişiminden sonra WLAN oturumunu yeniden açar, bağlantı koptuğunda pencereyi temizler.
- **Terminal modu** (`wifi_motion.py`): renkli canlı durum satırı, skor çubuğu, yeni harekette bip sesi, isteğe bağlı CSV kaydı.
- **Radar modu** (`radar.py`): tarama çizgisi, şiddet halkası ve izlerle Tkinter radarı; canlı bağlantı değerleri, eşik çizgili son 60 saniyelik skor grafiği, hassasiyet kaydırıcısı, yeniden kalibre düğmesi, ses açma/kapama ve son algılamalar listesi.

## Teknoloji yığını

| Alan | Seçim |
|---|---|
| Dil | Python 3.8+ (yalnızca standart kütüphane) |
| İşletim sistemi | Wi-Fi kartı olan Windows 10/11 |
| Yerel API'ler | `ctypes` ile `wlanapi.dll` (WlanOpenHandle, WlanEnumInterfaces, WlanQueryInterface) ve `iphlpapi.dll` (IcmpCreateFile, IcmpSendEcho) |
| Arayüz | Tkinter (`radar.py`) |
| Ağ geçidi bulma | PowerShell `Get-NetRoute` (bulunamazsa `192.168.1.1`) |
| Sesli uyarı | `winsound` |
| Veri çıktısı | CSV |
| Bağımlılık | standart kütüphane dışında yok |

## Mimari

Ölçüm ve puanlama mantığının tamamı `wifi_motion.py` içindedir; bu dosya aynı zamanda terminal uygulamasıdır. `radar.py` bu yapı taşlarını içe aktarır, arka planda bir `Detector` iş parçacığında çalıştırır ve durumu saniyede ~30 kare çizer.

```mermaid
flowchart LR
    subgraph Windows
        WLAN["wlanapi.dll<br/>RSSI, kalite, rx/tx"]
        ICMP["iphlpapi.dll<br/>modeme ICMP ping"]
    end
    WR[WifiReader] --> WLAN
    PG[Pinger] --> ICMP
    WR --> S["Örnek<br/>(rssi, kalite, rx, tx, rtt)"]
    PG --> S
    S --> W["Kayan pencere<br/>3 sn × 10 Hz"]
    W --> F["window_features<br/>std sapmalar + hız değişimleri"]
    F -->|kalibrasyon| B["build_baseline<br/>kırpılmış ortalama / std"]
    F -->|izleme| SC["normale göre skor"]
    B --> SC
    SC --> H{"isabet ≥ hız × 0,5?"}
    H -->|evet| M["HAREKET<br/>uyarı + bip"]
    H -->|hayır| C[sakin]
    M --> OUT1["Terminal arayüzü<br/>(wifi_motion.py)"]
    C --> OUT1
    M --> OUT2["Tk radarı<br/>(radar.py)"]
    C --> OUT2
    SC --> LOG[(CSV kaydı)]
```

### Algılama modeli

Her pencere için hesaplanan özellikler:

| Özellik | Anlamı |
|---|---|
| `rssi_std` | RSSI'nin standart sapması |
| `qual_std` | bağlantı kalitesinin standart sapması |
| `rate_changes` | rx + tx hızının kaç kez değiştiği |
| `rtt_std` | ping süresinin standart sapması |

Skor, kalibrasyondaki normal değerlere göre her özellik için `max(0, (değer − ortalama) / max(std, 0,5))` hesaplanıp ortalaması alınarak bulunur. Eşiği aşan her örnek isabet sayacını bir artırır, aşmayan her örnek bir azaltır; sayaç örnekleme hızının en az yarısındayken (yaklaşık 0,5 sn süren sapma) hareket var kabul edilir.

## Proje yapısı

```
WifiMotion/
├── wifi_motion.py      # Wi-Fi/ICMP okuyucular, özellik çıkarımı, normal seviye, skor, terminal uygulaması
├── radar.py            # Tkinter radar arayüzü + arka plandaki Detector iş parçacığı
└── .gitignore
```

## Başlarken

### Gereksinimler

- Wi-Fi ağına bağlı Windows 10 veya 11 (yalnızca kabloyla bağlı makinelerde çalışmaz).
- Tkinter'lı Python 3.8 veya üstü (python.org kurulumunda hazır gelir).
- Modemin ICMP ping'e yanıt vermesi gerekir; vermezse ping süresi 200 ms (zaman aşımı) okunur ve yalnızca Wi-Fi özellikleri bilgi taşır.

### Çalıştırma

```powershell
git clone https://github.com/slymnpmk/WifiMotion.git
cd WifiMotion

# terminal izleyicisi: 30 sn kalibrasyon, ardından canlı izleme (çıkmak için Ctrl+C)
python wifi_motion.py

# daha uzun kalibrasyon, daha hassas eşik, CSV kaydı
python wifi_motion.py --calib 60 --threshold 2.5 --log oturum.csv

# radar penceresi
python radar.py --calib 30 --threshold 3.0
```

Kalibrasyon sırasında odadan çıkın ya da hiç kıpırdamayın. Sonrasında dizüstünün yerini değiştirmeyin; bilgisayarın kendisini oynatmak bağlantıyı değiştirir ve hareket olarak algılanır.

### Komut satırı seçenekleri

`wifi_motion.py`

| Seçenek | Varsayılan | Açıklama |
|---|---|---|
| `--calib` | `30` | kalibrasyon süresi, saniye (oda boş olmalı) |
| `--threshold` | `3.0` | hareket eşiği; düşük değer daha hassas |
| `--window` | `3.0` | analiz penceresi, saniye |
| `--rate` | `10` | saniyedeki örnek sayısı |
| `--gateway` | otomatik | ping atılacak IP (varsayılan: yönlendirme tablosundaki ağ geçidi) |
| `--log` | – | ölçümlerin yazılacağı CSV dosyası |
| `--no-beep` | kapalı | harekette bip sesi çalma |

`radar.py` yalnızca `--calib` ve `--threshold` alır; eşik pencerede kaydırıcıyla da değiştirilebilir, ayrıca *yeniden kalibre et* düğmesi ve ses seçeneği vardır.

### Test

Otomatik test yoktur. Pratik bir doğrulama: terminal modunu `--log` ile çalıştırın, boş odada kalibre edin, ardından dizüstü ile modem arasında yürüyüp skorun eşiği geçtiğini görün.

## Yapılandırma notları

- Yapılandırma dosyası, kimlik bilgisi ya da API anahtarı gerekmez; depoda da yoktur.
- `radar.py`, betiğin yanındaki `radar_log.csv` dosyasına her açılışta baştan yazar. İlk satır kalibrasyondaki normal değerleri, sonraki satırlar `zaman, rssi, kalite, rx_mbps, tx_mbps, rtt_ms, skor, hareket` alanlarını içerir.
- `wifi_motion.py`, `--log` verildiğinde aynı alanlarla bir başlık satırı yazar.

## Yerelleştirme

Konsol çıktıları, komut satırı yardımı ve radar arayüzü yalnızca **Türkçe**dir; kod yorumları da Türkçedir. Ayrı bir yerelleştirme katmanı yoktur, metinler doğrudan iki betiğin içindedir.

## Sınırlamalar

- Tek bir Wi-Fi bağlantısı **yön bilgisi vermez**. Radardaki izlerin açısı tamamen görseldir; yalnızca merkeze uzaklık ve parlaklık hareketin şiddetini gösterir.
- Hassasiyet; odanın yapısına, dizüstü ile modemin konumuna ve sürücünün ölçümleri ne sıklıkta yenilediğine çok bağlıdır. RSSI'yi kaba adımlarla bildiren kartlarda sinyal zayıf kalır.
- Parazit, dolaşım, bant yönlendirme ve ağdaki diğer trafik yanlış alarma yol açabilir. Ortam değişince yeniden kalibre edin.
- Win32 DLL'lerine, `winsound`'a ve PowerShell'e dayandığı için yalnızca Windows'ta çalışır.

## Durum ve yol haritası

Deneysel bir prototip (tek ilk commit). Aşağıdakiler koddan doğal olarak çıkan fikirlerdir, taahhüt değildir:

- İngilizce arayüz metinleri / basit bir mesaj tablosu
- `requirements`/`pyproject` dosyasıyla modül olarak paketleme
- Eşikleri CSV kayıtlarından çevrimdışı ayarlamak için kayıt oynatma modu
- Destekleyen donanımlarda gerçek konum tespiti için kanal durum bilgisi (CSI) kullanımı

## Lisans

[MIT](LICENSE)
