# AI Smart RAM Manager

Akıllı RAM yönetimi, uygulama sınıflandırma, başlangıç yönetimi ve **Windows + Linux** üzerinde çalışan görev yöneticisi tarzında bir masaüstü uygulaması.

## Temel Teknolojiler
- **GUI:** PySide6 (Qt 6) — saf siyah (Koyu) / saf beyaz (Açık) katmanlı `task-manager-design-skill` arayüzü ve özel `QPainter` canlı grafikleri
- **Sistem İzleme ve Süreç Yönetimi:** `psutil`, Windows `NtQuerySystemInformation` / PDH GPU sayaçları ve `pywin32`
- **Uygulama Veritabanı:** Yerel `AI_Smart_RAM_Manager_DataBase/app_database.json` (GitHub raw üzerinden tek dosya SHA-256 doğrulamalı otomatik indirme & güncelleme)
- **AI RAM & OOM Motoru:** `core/ai_ram_engine.py` (`ask_user`, `auto`, `never_close` modları, oyun/tam ekran erteleme ve kritik OOM koruması)
- **Yerel Ayarlar & Çoklu Dil:** `config/default_settings.json`, `config/settings.json` ve XML tabanlı `locales/tr.xml` / `locales/en.xml`

## Klasör Yapısı

```text
AI_Smart_RAM_Manager/
├── main.py                              # Uygulama giriş noktası
├── requirements.txt                     # Python bağımlılıkları (cross-platform)
├── .gitignore                           # venv ve önbellek kuralları
├── AI_Smart_RAM_Manager_DataBase/
│   └── app_database.json                # Otomatik indirilen sınıflandırma veritabanı
├── config/
│   └── default_settings.json            # Varsayılan yerel ayar şeması
├── core/                                # Arka plan servisleri (GUI'den bağımsız)
│   ├── ai_ram_engine.py                 # RAM/OOM analiz ve müdahale motoru
│   ├── app_database.py                  # Uygulama sınıflandırma ve güvenlik eşleştirmesi
│   ├── db_updater.py                    # GitHub raw SHA-256 güncelleyici
│   ├── performance_monitor.py           # 60 sn canlı CPU/RAM/Disk/Ağ/GPU telemetrisi
│   ├── process_manager.py               # Güvenli görev başlatma ve sonlandırma
│   ├── startup_manager.py               # Windows (HKCU/HKLM/Startup/UWP) ve Linux XDG
│   └── system_monitor.py                # Yüksek performanslı canlı süreç tarayıcısı
├── services/                            # Ayarlar, lokalizasyon ve sistem entegrasyonu
│   ├── localization_service.py          # XML dil yöneticisi
│   ├── settings_service.py              # Atomik yerel JSON ayar yöneticisi
│   └── system_integration.py            # Otomatik başlatma, bildirim ve yerel telemetri
├── ui/                                  # PySide6 arayüz katmanı
│   ├── theme/                           # Renk token'ları, QSS, ikonlar, OS vurgu okuma
│   ├── widgets/                         # Ortak yardımcılar, grafik, kart, kenar çubuğu
│   ├── views/                           # İşlemler, Performans, AI, Başlangıç, Ayarlar
│   └── main_window.py                   # Çerçevesiz ana pencere ve sistem tepsisi
├── build/                               # PyInstaller spec dosyaları (uygulama + Setup.exe)
├── installer/
│   └── windows/                         # Inno Setup (setup.iss) ve PySide6 kurulum sihirbazı
├── scripts/                             # Windows/Linux derleme ve installer betikleri
└── tests/                               # pytest test paketi
```

## Kurulum (Windows & Linux)

### Windows (PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Linux (Bash)
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Çalıştırma ve Testler
```powershell
.\.venv\Scripts\python.exe main.py
$env:QT_QPA_PLATFORM='offscreen'; .\.venv\Scripts\pytest.exe -v
```

## Windows Paketleme ve Setup.exe Oluşturma
Uygulamayı derleyip **Inno Setup 6** ile `dist\AI_Smart_RAM_Manager_Setup.exe` üretmek için (eksik araçları da otomatik kurar):
```powershell
.\scripts\build_installer.ps1 -InstallTools -BuildApp
```
Inno Setup yerine hafif **PySide6 GUI kurulum sihirbazını** tek dosyalı `Setup.exe` olarak paketlemek için:
```powershell
.\scripts\build_installer.ps1 -InstallTools -BuildApp -UsePythonInstaller
```
Sihirbazı derlemeden doğrudan Python ile çalıştırmak için:
```powershell
.\.venv\Scripts\python.exe installer\windows\gui_installer.py
```
