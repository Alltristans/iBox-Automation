# iBox Automation — Flash Sale Sniper Bot

Bot otomasi pembelian Flash Sale di [iBox Indonesia](https://ibox.co.id) menggunakan Selenium. Bot ini mengincar tombol **Tambah Keranjang** tepat saat Flash Sale dimulai, lalu menyelesaikan proses checkout secara otomatis.

---

## Fitur

- **Sniper mode** — menunggu tepat waktu target (milidetik precision) sebelum menekan tombol
- **Auto checkout** — menangani seluruh alur: keranjang → shipping → Click & PickUp → pembayaran → voucher → bayar
- **Auto recovery** — jika browser crash atau server error, bot otomatis memulihkan sesi dan melanjutkan
- **Deteksi server error** — mengenali halaman 503/502/maintenance dan retry secara otomatis
- **Cek keranjang awal** — jika barang sudah ada di keranjang, langsung lanjut checkout tanpa sniper

---

## Persyaratan

- Python 3.8+
- Google Chrome (versi terbaru)
- ChromeDriver (dikelola otomatis oleh `webdriver-manager`)

---

## Instalasi

```bash
# 1. Clone repository
git clone https://github.com/Alltristans/iBox-Automation.git
cd iBox-Automation

# 2. Buat dan aktifkan virtual environment
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS/Linux
source .venv/bin/activate

# 3. Install dependensi
pip install -r requirements.txt
```

---

## Konfigurasi

Buka `bot_ibox.py` dan ubah nilai-nilai berikut di dalam fungsi `run_ibox_bot()`:

```python
USERNAME_STR = "masukkan nomor telepon"   # Nomor HP yang terdaftar di iBox
PASSWORD_STR = "masukkan password"         # Password akun iBox
NOMOR_KTP    = "masukkan nomor KTP"        # Nomor KTP untuk form pickup
PRODUCT_URL  = "https://ibox.co.id/product/..."  # URL produk target
KODE_VOUCHER = "masukkan kode voucher"     # Kode voucher (kosongkan jika tidak ada)

# Waktu Flash Sale
JAM_TARGET    = 17   # Jam target (format 24 jam)
MENIT_TARGET  = 0    # Menit target
DETIK_TARGET  = 1    # Detik target
```

> **Penting:** Jangan pernah commit file dengan data asli (nomor telepon, password, KTP). Gunakan nilai placeholder seperti di atas.

### Konfigurasi Lokasi Pickup

Secara default bot memilih **iBox Grand City Mall Surabaya** (kode outlet `X081`). Untuk mengubah outlet, cari bagian berikut di `bot_ibox.py` dan sesuaikan:

```python
# Kota pencarian
inp.send_keys("Surabaya")   # Ganti dengan kota Anda

# Kode outlet (label[@for='...'])
(By.XPATH, "//label[@for='X081']")   # Ganti dengan kode outlet target
```

### Konfigurasi Tanggal & Waktu Pickup

Cari bagian `fill_date` dan `fill_time` di `bot_ibox.py`:

```python
# Tanggal pickup — ganti sesuai tanggal yang tersedia
(By.XPATH, "//div[contains(@aria-label, '5 April 2026')]")

# Waktu pickup — ganti sesuai slot yang tersedia
(By.XPATH, "//button[contains(text(), '19:00 - 19:59')]")
```

---

## Cara Pakai

```bash
python bot_ibox.py
```

Bot akan:
1. Membuka Chrome dengan profil khusus (`bot_profile/`)
2. Login ke akun iBox
3. Mengecek kondisi keranjang
4. Menunggu tepat waktu Flash Sale, lalu menekan **Tambah Keranjang**
5. Melanjutkan ke proses checkout secara otomatis

> **Tips:** Jalankan bot 1–2 menit sebelum Flash Sale dimulai agar halaman sudah ter-load.

---

## Struktur Proyek

```
iBox-Automation/
├── bot_ibox.py        # Script utama
├── requirements.txt   # Dependensi Python
├── README.md
└── .gitignore
```

---

## Catatan

- `bot_profile/` (folder Chrome profile) dibuat otomatis saat pertama kali dijalankan dan **tidak di-commit** ke repository.
- Bot menggunakan metode pembayaran **BCA Paylater** secara default. Sesuaikan kode pemilihan pembayaran jika menggunakan metode lain.
- Seluruh proses berjalan di browser yang terlihat (non-headless) agar bisa dimonitor secara manual jika dibutuhkan.

---

## Lisensi

MIT License
