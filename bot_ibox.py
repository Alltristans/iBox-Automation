import os
import sys
import time
import glob
import datetime
import subprocess
import traceback
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import Select
from selenium.common.exceptions import (
    WebDriverException, TimeoutException, NoSuchElementException,
    StaleElementReferenceException, InvalidSessionIdException
)


# ==============================================================
# HELPER FUNCTIONS
# ==============================================================

def cleanup_stale_processes(profile_dir):
    """Kill stale chromedriver/chrome processes and remove profile lock files."""
    try:
        subprocess.run(
            ['taskkill', '/F', '/IM', 'chromedriver.exe'],
            capture_output=True, timeout=5
        )
    except Exception:
        pass
    
    lock_files = [
        os.path.join(profile_dir, 'SingletonLock'),
        os.path.join(profile_dir, 'SingletonSocket'),
        os.path.join(profile_dir, 'SingletonCookie'),
    ]
    for lock_file in lock_files:
        try:
            if os.path.exists(lock_file):
                os.remove(lock_file)
        except Exception:
            pass
    
    default_dir = os.path.join(profile_dir, 'Default')
    if os.path.isdir(default_dir):
        for lock_file in glob.glob(os.path.join(default_dir, 'LOCK')):
            try:
                os.remove(lock_file)
            except Exception:
                pass


def create_driver(profile_dir):
    """Create a fresh Chrome WebDriver instance."""
    chrome_options = Options()
    chrome_options.add_argument(f"user-data-dir={profile_dir}")
    chrome_options.add_experimental_option("detach", True)
    chrome_options.add_argument("--disable-notifications")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--disable-dev-shm-usage")
    
    service = Service()
    driver = webdriver.Chrome(service=service, options=chrome_options)
    return driver


def is_driver_alive(driver):
    """Check if the WebDriver session is still valid."""
    try:
        _ = driver.title
        return True
    except Exception:
        return False


def recover_driver(driver, profile_dir):
    """Attempt to quit old driver and create a fresh one."""
    print("    [🔧] Membuat ulang sesi browser...")
    try:
        driver.quit()
    except Exception:
        pass
    time.sleep(2)
    cleanup_stale_processes(profile_dir)
    time.sleep(1)
    new_driver = create_driver(profile_dir)
    return new_driver


def resilient_action(driver, action_fn, profile_dir, description="aksi",
                     max_retries=5, retry_delay=3, refresh_on_fail=True,
                     refresh_url=None):
    """
    Jalankan action_fn(driver) dengan retry otomatis.
    
    Jika gagal karena server mati / chromedriver crash:
    - Soft fail (TimeoutException, NoSuchElement): refresh halaman & retry
    - Hard fail (WebDriverException, InvalidSession): buat ulang driver & retry
    
    Returns: (driver, result) — driver mungkin berubah jika di-recreate.
    """
    for attempt in range(1, max_retries + 1):
        try:
            result = action_fn(driver)
            return driver, result
        except (TimeoutException, NoSuchElementException, StaleElementReferenceException) as e:
            # Soft failure — halaman mungkin belum load / server lambat
            print(f"    [⚠] {description} gagal (percobaan {attempt}/{max_retries}): {type(e).__name__}")
            if attempt < max_retries:
                if not is_driver_alive(driver):
                    driver = recover_driver(driver, profile_dir)
                    if refresh_url:
                        driver.get(refresh_url)
                        time.sleep(3)
                elif refresh_on_fail:
                    print(f"    [🔄] Refresh halaman & tunggu {retry_delay}s...")
                    try:
                        driver.refresh()
                    except Exception:
                        driver = recover_driver(driver, profile_dir)
                        if refresh_url:
                            driver.get(refresh_url)
                    time.sleep(retry_delay)
                else:
                    time.sleep(retry_delay)
            else:
                raise
        except (WebDriverException, InvalidSessionIdException) as e:
            # Hard failure — chromedriver crash / session mati
            err_msg = str(e).split('\n')[0][:100]  # Ambil baris pertama saja
            print(f"    [💀] CRASH terdeteksi (percobaan {attempt}/{max_retries}): {err_msg}")
            if attempt < max_retries:
                driver = recover_driver(driver, profile_dir)
                if refresh_url:
                    print(f"    [🔄] Navigasi ulang ke: {refresh_url}")
                    try:
                        driver.get(refresh_url)
                        time.sleep(3)
                    except Exception:
                        # Jika navigasi juga gagal, coba lagi dari awal
                        driver = recover_driver(driver, profile_dir)
                time.sleep(retry_delay)
            else:
                raise
        except Exception as e:
            # Unknown error
            print(f"    [❓] Error tidak terduga (percobaan {attempt}/{max_retries}): {type(e).__name__}: {e}")
            if attempt < max_retries:
                if not is_driver_alive(driver):
                    driver = recover_driver(driver, profile_dir)
                    if refresh_url:
                        driver.get(refresh_url)
                        time.sleep(3)
                time.sleep(retry_delay)
            else:
                raise
    return driver, None


def safe_get(driver, url, profile_dir, max_retries=3):
    """Navigate to URL with retry logic — recreates driver on failure."""
    def action(d):
        d.get(url)
        return True
    
    driver, _ = resilient_action(
        driver, action, profile_dir,
        description=f"Navigasi ke {url[:50]}...",
        max_retries=max_retries,
        retry_delay=3,
        refresh_on_fail=False,
        refresh_url=None
    )
    return driver


def is_server_error_page(driver):
    """
    Deteksi apakah halaman saat ini adalah halaman error server.
    Cek: HTTP 5xx (503/500/502/504), halaman 'Something went wrong',
    halaman kosong, atau halaman maintenance iBox.
    
    Returns True jika halaman adalah error page.
    """
    try:
        title = driver.title.lower()
        url   = driver.current_url.lower()
        
        # Judul halaman error umum
        error_titles = ['503', '502', '504', '500', 'error', 'service unavailable',
                        'bad gateway', 'gateway timeout', 'maintenance']
        if any(t in title for t in error_titles):
            return True
        
        # Cek teks error di body halaman
        try:
            body_text = driver.find_element(By.TAG_NAME, 'body').text.lower()
            error_phrases = [
                '503 service unavailable',
                '502 bad gateway',
                '504 gateway timeout',
                '500 internal server error',
                'something went wrong',
                'sedang dalam perbaikan',
                'sedang maintenance',
                'coba beberapa saat lagi',
                'please try again later',
                'server error',
            ]
            if any(phrase in body_text for phrase in error_phrases):
                return True
        except Exception:
            pass
        
        return False
    except Exception:
        return False


def wait_for_page_ready(driver, url, profile_dir, timeout=15, retry_on_error=True,
                        max_error_retries=8, error_retry_delay=3):
    """
    Tunggu halaman selesai load dan bukan error page.
    Jika server error terdeteksi, refresh otomatis sampai max_error_retries.
    
    Returns driver (mungkin di-recover jika crash).
    """
    for attempt in range(1, max_error_retries + 1):
        try:
            # Tunggu halaman selesai load (document.readyState == 'complete')
            WebDriverWait(driver, timeout).until(
                lambda d: d.execute_script("return document.readyState") == "complete"
            )
            
            if retry_on_error and is_server_error_page(driver):
                print(f"    [🔴] Server error page terdeteksi (percobaan {attempt}/{max_error_retries}). "
                      f"Refresh dalam {error_retry_delay}s...")
                time.sleep(error_retry_delay)
                try:
                    driver.get(url)
                except Exception:
                    if not is_driver_alive(driver):
                        driver = recover_driver(driver, profile_dir)
                    driver.get(url)
                continue
            
            return driver  # Halaman OK
        except Exception as e:
            print(f"    [⚠] wait_for_page_ready gagal (percobaan {attempt}): {type(e).__name__}")
            if not is_driver_alive(driver):
                driver = recover_driver(driver, profile_dir)
                try:
                    driver.get(url)
                except Exception:
                    pass
            elif attempt < max_error_retries:
                time.sleep(error_retry_delay)
    return driver


def check_cart_status(driver, profile_dir):
    """
    Cek kondisi keranjang belanja di iBox dengan cara menekan tombol cart (id='cart-btn').

    Langkah:
      1. Navigasi ke homepage iBox (agar tombol cart tersedia di navbar)
      2. Cek badge angka di dalam tombol cart sebagai shortcut cepat
         - Jika badge angka > 0  → langsung 'has_items'
         - Jika badge 0 / tidak ada → klik tombol cart, tunggu panel terbuka
      3. Baca teks h2 pada panel keranjang:
         - 'Keranjangmu'       → 'has_items'
         - 'Keranjangmu kosong'→ 'empty'
    
    Returns:
        tuple (driver, status)
        status: 'has_items' | 'empty' | 'unknown'
    """
    HOME_URL = "https://ibox.co.id"
    print("\n[CEK KERANJANG] Navigasi ke homepage untuk cek tombol keranjang...")
    try:
        driver = safe_get(driver, HOME_URL, profile_dir)
        time.sleep(2)

        # --- LANGKAH 1: Cek badge count di tombol cart (shortcut cepat) ---
        try:
            # Badge angka ada di: #cart-btn .label-s-regular-gen
            badge_els = driver.find_elements(
                By.CSS_SELECTOR, "#cart-btn .label-s-regular-gen"
            )
            if badge_els:
                badge_text = badge_els[0].text.strip()
                print(f" -> Badge keranjang: '{badge_text}'")
                try:
                    count = int(badge_text)
                    if count > 0:
                        print(f" -> [✅] Badge = {count}. Keranjang ADA BARANG. Langsung checkout!")
                        return driver, 'has_items'
                except ValueError:
                    pass  # Badge bukan angka, lanjut ke klik tombol
            else:
                print(" -> Badge tidak ditemukan. Akan klik tombol cart untuk konfirmasi.")
        except Exception:
            pass  # Jika gagal cek badge, lanjut ke klik tombol

        # --- LANGKAH 2: Klik tombol cart (id="cart-btn") ---
        print(" -> Menekan tombol keranjang (cart-btn)...")
        try:
            cart_btn = WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable((By.ID, "cart-btn"))
            )
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", cart_btn)
            time.sleep(0.3)
            driver.execute_script("arguments[0].click();", cart_btn)
            time.sleep(2)  # Tunggu panel/sidebar keranjang terbuka
        except TimeoutException:
            print(" -> [⚠] Tombol cart-btn tidak ditemukan. Asumsi keranjang kosong.")
            return driver, 'unknown'

        # --- LANGKAH 3: Baca teks h2 pada panel keranjang ---
        try:
            h2_el = WebDriverWait(driver, 10).until(
                EC.presence_of_element_located(
                    (By.XPATH, "//h2[contains(@class, 'headline-gen-semibold-s')]")
                )
            )
            h2_text = h2_el.text.strip()
            print(f" -> Teks keranjang: '{h2_text}'")

            if h2_text == "Keranjangmu":
                print(" -> [✅] Keranjang SUDAH ADA BARANG. Langsung checkout!")
                return driver, 'has_items'
            elif "kosong" in h2_text.lower():
                print(" -> [📭] Keranjang KOSONG. Akan buka halaman produk.")
                return driver, 'empty'
            else:
                print(f" -> [?] Teks tidak dikenal: '{h2_text}'. Asumsi kosong.")
                return driver, 'unknown'
        except TimeoutException:
            print(" -> [?] Panel keranjang tidak terbuka / h2 tidak ditemukan. Asumsi kosong.")
            return driver, 'unknown'

    except Exception as e:
        print(f" -> [⚠] Gagal cek keranjang: {e}. Asumsi kosong.")
        return driver, 'unknown'


# ==============================================================
# MAIN BOT
# ==============================================================

def run_ibox_bot():
    print("Mempersiapkan Bot iBox (Flash Sale Sniper)...")

    # ==========================================
    # DATA PENTING (MOHON DIUBAH SESUAI ASLINYA)
    # ==========================================
    USERNAME_STR = "masukkan nomor telepon"
    PASSWORD_STR = "masukkan password"
    NOMOR_KTP = "masukkan nomor KTP"
    PRODUCT_URL = "https://ibox.co.id/product/iphone-14-ibox-s8100074247"
    KODE_VOUCHER = "masukkan kode voucher"
    
    # WAKTU TARGET FLASH SALE (Ubah sesuai kebutuhan)
    JAM_TARGET = 17
    MENIT_TARGET = 0
    DETIK_TARGET = 1  # 17:00:01 sesuai informasi iBox

    # URL checkout untuk recovery
    CHECKOUT_URL = "https://ibox.co.id/checkout/shipping"
    
    current_dir = os.path.dirname(os.path.abspath(__file__))
    profile_dir = os.path.join(current_dir, "bot_profile")
    
    # Bersihkan proses lama & lock files sebelum mulai
    print("Membersihkan sesi lama...")
    cleanup_stale_processes(profile_dir)
    time.sleep(1)

    try:
        driver = create_driver(profile_dir)
        
        # ========================================================
        # 1. LOGIN
        # ========================================================
        print("\n[LANGKAH 1] Membuka halaman login iBox...")
        driver = safe_get(driver, "https://ibox.co.id/login", profile_dir)
        time.sleep(1) 

        try:
            wait = WebDriverWait(driver, 10)
            password_input = wait.until(EC.presence_of_element_located((By.XPATH, "//input[@type='password']")))
            username_inputs = driver.find_elements(By.XPATH, "//input[@type='text' or @type='email' or @type='tel' or contains(@name, 'email') or contains(@name, 'phone')]")
            if username_inputs:
                username_inputs[0].clear()
                username_inputs[0].send_keys(USERNAME_STR)
            time.sleep(0.5)
            password_input.clear()
            password_input.send_keys(PASSWORD_STR)
            time.sleep(0.5)
            password_input.send_keys(Keys.RETURN)
            
            print("Login diproses... menunggu 3 detik.")
            time.sleep(3)
        except Exception as e:
            print("Masih dalam kondisi login, atau gagal elemen. Lanjut.")

        # ========================================================
        # 2. CEK KERANJANG — KONDISI: ADA BARANG vs KOSONG
        # ========================================================
        print(f"\n[LANGKAH 2] Mengecek kondisi keranjang sebelum lanjut...")
        driver, cart_status = check_cart_status(driver, profile_dir)
        
        cart_has_items = (cart_status == 'has_items')
        
        if not cart_has_items:
            # ====================================================
            # KONDISI 2: KERANJANG KOSONG → Buka produk & sniper
            # ====================================================
            print(f"\n[LANGKAH 2B] Keranjang kosong. Membuka halaman produk...")
            driver = safe_get(driver, PRODUCT_URL, profile_dir)
            time.sleep(2)
            
            # Pastikan halaman produk sudah ter-load (dengan retry)
            def wait_product_page(d):
                WebDriverWait(d, 15).until(EC.presence_of_element_located((By.ID, "mcis-add-to-cart")))
                return True
            
            driver, _ = resilient_action(
                driver, wait_product_page, profile_dir,
                description="Menunggu halaman produk",
                max_retries=5, retry_delay=3,
                refresh_url=PRODUCT_URL
            )
            print(" -> Halaman produk sudah dimuat.")
            
            # SNIPER MODE: Tunggu tepat waktu target
            waktu_target = datetime.datetime.now().replace(
                hour=JAM_TARGET, minute=MENIT_TARGET, second=DETIK_TARGET, microsecond=0
            )
            
            print(f"\n{'='*50}")
            print(f"  SNIPER MODE AKTIF")
            print(f"  Target waktu : {waktu_target.strftime('%H:%M:%S')}")
            print(f"  Waktu sekarang: {datetime.datetime.now().strftime('%H:%M:%S')}")
            print(f"{'='*50}")
            print("  Menunggu... (jangan tutup browser!)\n")
            
            while datetime.datetime.now() < waktu_target:
                time.sleep(0.005)
            
            # JAM FLASH SALE TIBA! TAMBAH KERANJANG!
            print(f" -> [{datetime.datetime.now().strftime('%H:%M:%S')}] FLASH SALE DIMULAI! Menekan 'Tambah Keranjang'!")
            
            # Tambah keranjang: loop agresif sampai konfirmasi sukses (badge muncul / popup sukses)
            MAX_ATC_LOOP = 30          # max 30x percobaan klik
            ATC_SUCCESS  = False
            
            for atc_attempt in range(1, MAX_ATC_LOOP + 1):
                try:
                    if not is_driver_alive(driver):
                        driver = recover_driver(driver, profile_dir)
                        driver.get(PRODUCT_URL)
                        time.sleep(2)
                    
                    # Force klik tombol (hapus disabled)
                    driver.execute_script("""
                        let btn = document.getElementById('mcis-add-to-cart');
                        if (btn) { btn.removeAttribute('disabled'); btn.click(); }
                    """)
                    
                    # Cek hasil dalam 3 detik
                    try:
                        # Apakah ada pop-up error? (stok habis / server error)
                        popup = WebDriverWait(driver, 2).until(
                            EC.visibility_of_element_located(
                                (By.XPATH, "//div[@data-testid='qa-modalstatus-general']")
                            )
                        )
                        print(f"    [!] ATC percobaan {atc_attempt}: pop-up error muncul. Tutup & coba lagi...")
                        try:
                            btn_oke = WebDriverWait(driver, 2).until(
                                EC.element_to_be_clickable(
                                    (By.XPATH, "//button[@aria-label='button-modal-status']")
                                )
                            )
                            driver.execute_script("arguments[0].click();", btn_oke)
                        except Exception:
                            pass
                        time.sleep(0.3)
                        continue  # Coba lagi
                    except TimeoutException:
                        pass  # Tidak ada pop-up error — mungkin sukses
                    
                    # Cek apakah badge keranjang bertambah (konfirmasi item masuk)
                    try:
                        badge = driver.find_elements(
                            By.CSS_SELECTOR, "#cart-btn .label-s-regular-gen"
                        )
                        if badge:
                            count_text = badge[0].text.strip()
                            count = int(count_text) if count_text.isdigit() else 0
                            if count > 0:
                                print(f"    [✅] ATC SUKSES di percobaan {atc_attempt}! Badge = {count}")
                                ATC_SUCCESS = True
                                break
                    except Exception:
                        pass
                    
                    # Cek apakah tombol checkout muncul (tanda produk masuk keranjang)
                    try:
                        driver.find_element(
                            By.XPATH, "//a[@data-testid='qa-successatc-buttoncheckout']"
                        )
                        print(f"    [✅] ATC SUKSES di percobaan {atc_attempt}! Tombol Checkout muncul.")
                        ATC_SUCCESS = True
                        break
                    except NoSuchElementException:
                        pass
                    
                    # Belum ada konfirmasi, jika server error → refresh & coba lagi
                    if is_server_error_page(driver):
                        print(f"    [🔴] Server error. Refresh laman produk...")
                        driver.get(PRODUCT_URL)
                        time.sleep(2)
                    else:
                        time.sleep(0.2)  # Tunggu sebentar lalu coba lagi
                    
                except (WebDriverException, InvalidSessionIdException):
                    print(f"    [💀] Crash ATC percobaan {atc_attempt}. Recover...")
                    driver = recover_driver(driver, profile_dir)
                    driver.get(PRODUCT_URL)
                    time.sleep(2)
                except Exception as e:
                    print(f"    [?] ATC error ({atc_attempt}): {type(e).__name__}: {e}")
                    time.sleep(0.5)
            
            if ATC_SUCCESS:
                print(" -> Produk berhasil ditambahkan ke keranjang!")
            else:
                print(" -> [⚠] Tidak bisa konfirmasi ATC setelah banyak percobaan. Tetap lanjut checkout...")
        else:
            # ====================================================
            # KONDISI 1: KERANJANG SUDAH ADA BARANG → Skip sniper
            # ====================================================
            print(" -> Melewati sniper mode & tambah keranjang (sudah ada barang).")

        # ========================================================
        # 3. CHECKOUT -> SHIPPING & PICKUP
        #    (Mega-retry: jika server mati, ulangi dari awal step 3)
        # ========================================================
        MAX_CHECKOUT_RETRIES = 15          # naik dari 10
        CHECKOUT_RETRY_DELAY = 3          # lebih agresif: 3 detik (bukan 5)
        
        # Validasi sebelum mulai: pastikan URL sekarang bukan error page
        print("\n[PRE-CHECK] Memastikan browser dalam kondisi baik...")
        if is_server_error_page(driver):
            print(" -> [🔴] Error page. Navigasi ulang ke homepage...")
            driver = safe_get(driver, "https://ibox.co.id", profile_dir)
            time.sleep(2)
        
        for checkout_attempt in range(1, MAX_CHECKOUT_RETRIES + 1):
            try:
                print(f"\n[LANGKAH 3] Menuju halaman Shipping... (percobaan checkout #{checkout_attempt})")
                
                # --- 3.1 Buka keranjang ---
                def click_cart(d):
                    cart_icon = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                        (By.XPATH, "//*[local-name()='svg' and ./*[local-name()='path' and starts-with(@d, 'M2.47419')]]")
                    ))
                    d.execute_script("arguments[0].scrollIntoView({block: 'center'});", cart_icon)
                    time.sleep(0.5)
                    d.execute_script("arguments[0].dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, view: window}));", cart_icon)
                    time.sleep(1.5)
                    return True
                
                print(" -> Mengeklik icon Keranjang")
                try:
                    driver, _ = resilient_action(
                        driver, click_cart, profile_dir,
                        description="Klik keranjang",
                        max_retries=3, retry_delay=2,
                        refresh_on_fail=True
                    )
                except Exception:
                    print(" -> [Info] Keranjang icon tak ketemu. Coba navigasi langsung...")
                    driver = safe_get(driver, CHECKOUT_URL, profile_dir)
                    time.sleep(3)
                
                # --- 3.2 Klik Checkout ---
                def click_checkout(d):
                    btn = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                        (By.XPATH, "//a[@data-testid='qa-successatc-buttoncheckout']")
                    ))
                    d.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn)
                    time.sleep(0.5)
                    d.execute_script("arguments[0].click();", btn)
                    time.sleep(3)
                    return True
                
                print(" -> Mengeklik tombol 'Checkout'")
                try:
                    driver, _ = resilient_action(
                        driver, click_checkout, profile_dir,
                        description="Klik Checkout",
                        max_retries=3, retry_delay=3
                    )
                except Exception:
                    # Mungkin sudah di halaman shipping, coba langsung
                    print(" -> [Info] Tombol Checkout tidak ditemukan, coba navigasi langsung ke shipping...")
                    driver = safe_get(driver, CHECKOUT_URL, profile_dir)
                    time.sleep(3)
                
                # --- 3.3 Click & PickUp ---
                def click_pickup_fn(d):
                    el = WebDriverWait(d, 15).until(EC.element_to_be_clickable(
                        (By.XPATH, "//span[contains(text(), 'Click & PickUp')]")
                    ))
                    el.click()
                    time.sleep(1)
                    return True
                
                print(" -> Mengeklik 'Click & PickUp'")
                driver, _ = resilient_action(
                    driver, click_pickup_fn, profile_dir,
                    description="Klik Click & PickUp",
                    max_retries=5, retry_delay=CHECKOUT_RETRY_DELAY,
                    refresh_url=CHECKOUT_URL
                )
                
                # --- 3.4 Ubah lokasi ---
                def click_ubah_lokasi(d):
                    el = WebDriverWait(d, 15).until(EC.element_to_be_clickable(
                        (By.XPATH, "//button[contains(., 'Ubah lokasi')]")
                    ))
                    el.click()
                    time.sleep(1)
                    return True
                
                print(" -> Mengeklik 'Ubah lokasi'")
                driver, _ = resilient_action(
                    driver, click_ubah_lokasi, profile_dir,
                    description="Klik Ubah lokasi",
                    max_retries=5, retry_delay=CHECKOUT_RETRY_DELAY,
                    refresh_url=CHECKOUT_URL
                )
                
                # --- 3.5 Isi lokasi & cari ---
                def search_location(d):
                    inp = WebDriverWait(d, 10).until(EC.presence_of_element_located((By.ID, "store-name")))
                    inp.clear()
                    inp.send_keys("Surabaya")
                    time.sleep(0.5)
                    btn = WebDriverWait(d, 10).until(EC.element_to_be_clickable(
                        (By.XPATH, "//button[@data-testid='qa-cnpstore-searchstore']")
                    ))
                    btn.click()
                    time.sleep(2)
                    return True
                
                print(" -> Mengisi lokasi 'Surabaya' & Mengeklik 'Cari'")
                driver, _ = resilient_action(
                    driver, search_location, profile_dir,
                    description="Cari lokasi Surabaya",
                    max_retries=5, retry_delay=CHECKOUT_RETRY_DELAY,
                    refresh_url=CHECKOUT_URL
                )
                
                # --- 3.6 Lihat lebih banyak (opsional) ---
                def click_lihat_banyak(d):
                    try:
                        btn = WebDriverWait(d, 5).until(EC.presence_of_element_located(
                            (By.XPATH, "//button[contains(., 'Lihat lebih banyak')]")
                        ))
                        d.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn)
                        time.sleep(0.5)
                        d.execute_script("arguments[0].click();", btn)
                        time.sleep(1.5)
                    except TimeoutException:
                        pass  # Tombol tidak ada, lanjut saja
                    return True
                
                print(" -> Mengeklik 'Lihat lebih banyak' (Jika ada)")
                driver, _ = resilient_action(
                    driver, click_lihat_banyak, profile_dir,
                    description="Lihat lebih banyak",
                    max_retries=3, retry_delay=2
                )
                
                # --- 3.7 Pilih outlet ---
                def select_outlet(d):
                    label = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                        (By.XPATH, "//label[@for='X081']")
                    ))
                    d.execute_script("arguments[0].scrollIntoView({block: 'center'});", label)
                    time.sleep(0.5)
                    d.execute_script("arguments[0].click();", label)
                    time.sleep(1.5)
                    return True
                
                print(" -> Memilih outlet 'iBox Grand City Mall' (X081)")
                driver, _ = resilient_action(
                    driver, select_outlet, profile_dir,
                    description="Pilih outlet Grand City",
                    max_retries=5, retry_delay=CHECKOUT_RETRY_DELAY,
                    refresh_url=CHECKOUT_URL
                )

                # ========================================================
                # 4. PENGISIAN FORM (Tanggal, Waktu, KTP & Syarat)
                # ========================================================
                print("\n[LANGKAH 4] Mengisi Identitas & Menyetujui Syarat Ketentuan...")
                
                try:
                    def fill_date(d):
                        inp = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                            (By.XPATH, "//input[@data-testid='qa-cnpstore-selectdatepickup']")
                        ))
                        d.execute_script("arguments[0].scrollIntoView({block: 'center'});", inp)
                        time.sleep(0.5)
                        d.execute_script("arguments[0].click();", inp)
                        time.sleep(1)
                        pick = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                            (By.XPATH, "//div[contains(@aria-label, '5 April 2026')]")
                        ))
                        d.execute_script("arguments[0].scrollIntoView({block: 'center'});", pick)
                        time.sleep(0.5)
                        d.execute_script("arguments[0].click();", pick)
                        time.sleep(1)
                        return True
                    
                    print(" -> Memilih tanggal 5 April 2026")
                    driver, _ = resilient_action(
                        driver, fill_date, profile_dir,
                        description="Pilih tanggal",
                        max_retries=5, retry_delay=3
                    )
                    
                    def fill_time(d):
                        tw = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                            (By.XPATH, "//select[@data-testid='qa-cnpstore-timepickup']/following-sibling::div[@role='button']")
                        ))
                        d.execute_script("arguments[0].scrollIntoView({block: 'center'});", tw)
                        time.sleep(0.5)
                        d.execute_script("arguments[0].click();", tw)
                        time.sleep(1)
                        opt = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                            (By.XPATH, "//button[contains(text(), '19:00 - 19:59')]")
                        ))
                        d.execute_script("arguments[0].scrollIntoView({block: 'center'});", opt)
                        time.sleep(0.5)
                        d.execute_script("arguments[0].click();", opt)
                        time.sleep(1)
                        return True
                    
                    print(" -> Memilih waktu 19:00 - 19:59")
                    driver, _ = resilient_action(
                        driver, fill_time, profile_dir,
                        description="Pilih waktu",
                        max_retries=5, retry_delay=3
                    )
                    
                    def fill_ktp(d):
                        inp = WebDriverWait(d, 10).until(EC.presence_of_element_located((By.ID, "KTP/SIM")))
                        d.execute_script("arguments[0].scrollIntoView({block: 'center'});", inp)
                        time.sleep(0.5)
                        inp.clear()
                        inp.send_keys(NOMOR_KTP)
                        time.sleep(0.5)
                        return True
                    
                    print(" -> Memasukkan nomor KTP")
                    driver, _ = resilient_action(
                        driver, fill_ktp, profile_dir,
                        description="Isi KTP",
                        max_retries=5, retry_delay=3
                    )
                    
                    def accept_terms(d):
                        label = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                            (By.XPATH, "//label[@for='termAndCondition']")
                        ))
                        d.execute_script("arguments[0].scrollIntoView({block: 'center'});", label)
                        time.sleep(0.5)
                        d.execute_script("arguments[0].click();", label)
                        return True
                    
                    print(" -> Menyetujui syarat & ketentuan")
                    driver, _ = resilient_action(
                        driver, accept_terms, profile_dir,
                        description="Setujui S&K",
                        max_retries=5, retry_delay=3
                    )
                    
                except Exception as e:
                    print(f"Error saat mengisi Identitas/Tanggal/Waktu: {e}")
                    print("TINDAKAN DIBUTUHKAN: Silahkan isi form (tanggal/waktu/KTP) secara manual!")
                    input(">>> Jika Form sudah diisi manual, Tekan ENTER pada terminal ini untuk LANJUT PEMBAYARAN <<<")

                # ========================================================
                # 5. LANJUT PEMBAYARAN
                #    Hanya bisa diklik mulai jam JAM_TARGET:MENIT_TARGET
                # ========================================================
                print("\n[LANGKAH 5] Menghantam tombol 'Lanjut Pembayaran'...")
                
                # Tunggu sampai jam target sebelum menekan Lanjut Pembayaran
                waktu_bayar = datetime.datetime.now().replace(
                    hour=JAM_TARGET, minute=MENIT_TARGET, second=DETIK_TARGET, microsecond=0
                )
                sekarang = datetime.datetime.now()
                if sekarang < waktu_bayar:
                    sisa_detik = (waktu_bayar - sekarang).total_seconds()
                    print(f" -> [⏳] Tombol Lanjut Pembayaran terkunci. Menunggu jam {waktu_bayar.strftime('%H:%M:%S')}...")
                    print(f"        Sisa waktu: {sisa_detik:.1f} detik")
                    while datetime.datetime.now() < waktu_bayar:
                        time.sleep(0.005)
                    print(f" -> [{datetime.datetime.now().strftime('%H:%M:%S')}] ⏰ Waktu tiba! Menekan Lanjut Pembayaran!")
                else:
                    print(f" -> Sudah jam {sekarang.strftime('%H:%M:%S')}. Langsung menekan Lanjut Pembayaran.")
                
                # Klik Lanjut Pembayaran — loop agresif (server flash sale sering lambat merespons)
                LANJUT_MAX   = 20          # max 20x percobaan
                LANJUT_OK    = False
                current_url_before = driver.current_url
                
                for lanjut_attempt in range(1, LANJUT_MAX + 1):
                    try:
                        if not is_driver_alive(driver):
                            driver = recover_driver(driver, profile_dir)
                            driver.get(CHECKOUT_URL)
                            time.sleep(2)
                        
                        # Pastikan halaman bukan error page sebelum klik
                        if is_server_error_page(driver):
                            print(f"    [🔴] Server error page. Refresh checkout ({lanjut_attempt})...")
                            driver.get(CHECKOUT_URL)
                            driver = wait_for_page_ready(driver, CHECKOUT_URL, profile_dir,
                                                         timeout=15, max_error_retries=5,
                                                         error_retry_delay=2)
                            continue
                        
                        # Coba temukan tombol dan force-klik via JS (hapus disabled)
                        clicked = driver.execute_script("""
                            let btn = document.getElementById('mcis-choose-payment-button');
                            if (!btn) return 'not_found';
                            btn.removeAttribute('disabled');
                            btn.click();
                            return 'clicked';
                        """)
                        
                        if clicked == 'not_found':
                            print(f"    [⚠] Tombol Lanjut Pembayaran tidak ada di DOM " 
                                  f"(percobaan {lanjut_attempt}). Refresh...")
                            driver.refresh()
                            time.sleep(2)
                            continue
                        
                        # Tunggu 2 detik dan cek apakah URL berubah (navigasi ke halaman pembayaran)
                        time.sleep(2)
                        new_url = driver.current_url
                        if new_url != current_url_before and 'checkout' in new_url.lower():
                            # URL berubah — kemungkinan besar sudah lanjut ke payment
                            print(f"    [✅] Navigasi berhasil ke: {new_url[:60]}")
                            LANJUT_OK = True
                            break
                        elif new_url != current_url_before:
                            # URL berubah ke halaman lain
                            print(f"    [✅] Halaman berpindah ke: {new_url[:60]}")
                            LANJUT_OK = True
                            break
                        else:
                            # URL sama — server belum merespons, coba lagi
                            print(f"    [↺] Lanjut Pembayaran percobaan {lanjut_attempt}: " 
                                  f"url belum berubah, coba lagi...")
                            time.sleep(0.5)
                    
                    except (WebDriverException, InvalidSessionIdException):
                        print(f"    [💀] Crash saat Lanjut Pembayaran ({lanjut_attempt}). Recover...")
                        driver = recover_driver(driver, profile_dir)
                        driver.get(CHECKOUT_URL)
                        time.sleep(2)
                        current_url_before = driver.current_url
                    except Exception as ex:
                        print(f"    [?] Error Lanjut Pembayaran ({lanjut_attempt}): {type(ex).__name__}")
                        time.sleep(1)
                
                if not LANJUT_OK:
                    print(" -> [⚠] Gagal konfirmasi navigasi Lanjut Pembayaran. Tetap lanjut...")

                # ========================================================
                # 6. HALAMAN PEMBAYARAN & VOUCHER
                # ========================================================
                print("\n[LANGKAH 6] Memproses Pilihan Pembayaran & Voucher...")
                
                # 6.1 Pilih Metode Pembayaran
                def select_payment(d):
                    WebDriverWait(d, 20).until(EC.presence_of_element_located(
                        (By.XPATH, "//h1[@data-testid='qa-order-tab' and contains(., 'Voucher')]")
                    ))
                    time.sleep(1)
                    
                    radio_paylater = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                        (By.XPATH, "//label[@for='paylater']")
                    ))
                    d.execute_script("arguments[0].scrollIntoView({block: 'center'});", radio_paylater)
                    time.sleep(0.5)
                    d.execute_script("arguments[0].click();", radio_paylater)
                    time.sleep(1.5)
                    
                    radio_qris = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                        (By.XPATH, "//label[@for='paylater_bca_paylater']")
                    ))
                    d.execute_script("arguments[0].scrollIntoView({block: 'center'});", radio_qris)
                    time.sleep(0.5)
                    d.execute_script("arguments[0].click();", radio_qris)
                    time.sleep(1)
                    return True
                
                print(" -> Memilih pembayaran...")
                driver, _ = resilient_action(
                    driver, select_payment, profile_dir,
                    description="Pilih metode pembayaran",
                    max_retries=5, retry_delay=CHECKOUT_RETRY_DELAY
                )
                
                # 6.2 Buka Tab Voucher
                def open_voucher_tab(d):
                    details = WebDriverWait(d, 10).until(EC.presence_of_element_located(
                        (By.XPATH, "//details[.//h1[@data-testid='qa-order-tab' and contains(., 'Voucher')]]")
                    ))
                    if details.get_attribute("open") is None:
                        summary = details.find_element(By.XPATH, ".//summary")
                        d.execute_script("arguments[0].scrollIntoView({block: 'center'});", summary)
                        time.sleep(0.5)
                        d.execute_script("arguments[0].click();", summary)
                        time.sleep(1)
                    return True
                
                print(" -> Membuka tab Voucher")
                driver, _ = resilient_action(
                    driver, open_voucher_tab, profile_dir,
                    description="Buka tab Voucher",
                    max_retries=3, retry_delay=2
                )
                
                # 6.3 Isi Kode Voucher
                def fill_voucher(d):
                    inp = WebDriverWait(d, 10).until(EC.presence_of_element_located((By.ID, "voucher-code")))
                    d.execute_script("arguments[0].scrollIntoView({block: 'center'});", inp)
                    time.sleep(0.3)
                    inp.click()
                    time.sleep(0.2)
                    inp.clear()
                    inp.send_keys(KODE_VOUCHER)
                    time.sleep(0.5)
                    return True
                
                print(f" -> Memasukkan kode voucher: {KODE_VOUCHER}")
                driver, _ = resilient_action(
                    driver, fill_voucher, profile_dir,
                    description="Isi voucher",
                    max_retries=3, retry_delay=2
                )
                
                # 6.4 Klik Gunakan & Handle Pop-up Error (Barrage Mode)
                print(" -> Menekan tombol Gunakan...")
                
                percobaan = 1
                MAX_VOUCHER_ATTEMPTS = 30
                while percobaan <= MAX_VOUCHER_ATTEMPTS:
                    try:
                        # Paksa submit form voucher via JavaScript
                        driver.execute_script("""
                            let btn = document.querySelector('[data-testid="qa-order-buttongunakan"]');
                            if (btn) {
                                btn.removeAttribute('disabled');
                                btn.click();
                                let form = btn.closest('form');
                                if (form) form.dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
                            }
                        """)
                        
                        try:
                            WebDriverWait(driver, 3).until(
                                EC.visibility_of_element_located((By.XPATH, "//div[@data-testid='qa-modalstatus-general']"))
                            )
                            
                            print(f"    [!] Percobaan {percobaan}: Pop-up error muncul. Menutup dan mencoba lagi...")
                            btn_oke = WebDriverWait(driver, 2).until(
                                EC.element_to_be_clickable((By.XPATH, "//button[@aria-label='button-modal-status']"))
                            )
                            driver.execute_script("arguments[0].click();", btn_oke)
                            
                            WebDriverWait(driver, 3).until(
                                EC.invisibility_of_element_located((By.XPATH, "//div[@data-testid='qa-modalstatus-general']"))
                            )
                            time.sleep(0.3)
                            percobaan += 1
                            continue
                        except TimeoutException:
                            # Tidak ada pop-up error => voucher berhasil diterapkan!
                            print(f"    [✓] VOUCHER TEMBUS di percobaan ke-{percobaan}! Bersiap bayar...")
                            break
                    except (WebDriverException, InvalidSessionIdException) as crash_err:
                        # Server crash saat voucher — recover dan coba lagi
                        print(f"    [💀] Crash saat voucher (percobaan {percobaan}): {type(crash_err).__name__}")
                        if not is_driver_alive(driver):
                            driver = recover_driver(driver, profile_dir)
                        time.sleep(3)
                        percobaan += 1
                        continue

                # 6.5 Finalisasi Pembayaran
                def click_bayar(d):
                    btn = WebDriverWait(d, 15).until(EC.element_to_be_clickable(
                        (By.XPATH, "//button[@data-testid='qa-orderpayment-btnbayar']")
                    ))
                    d.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn)
                    time.sleep(0.5)
                    d.execute_script("arguments[0].click();", btn)
                    return True
                
                print("\n[LANGKAH 7] Memastikan Pembelian... menekan tombol BAYAR")
                driver, _ = resilient_action(
                    driver, click_bayar, profile_dir,
                    description="Klik BAYAR",
                    max_retries=5, retry_delay=3
                )
                
                print("\n" + "="*50)
                print("BINGO! PROSES CHECKOUT SELESAI!")
                print("Selamat berjuang dan segera selesaikan pembayaran di bank!")
                print("="*50)
                
                # Checkout berhasil, keluar dari loop retry
                break
                
            except Exception as e:
                print(f"\n    [💥] GAGAL di percobaan checkout #{checkout_attempt}: {type(e).__name__}")
                err_msg = str(e).split('\n')[0][:150]
                print(f"    Detail: {err_msg}")
                
                if checkout_attempt < MAX_CHECKOUT_RETRIES:
                    print(f"\n    [🔄] Server kemungkinan mati. Retry dalam {CHECKOUT_RETRY_DELAY}s...")
                    print(f"    (Percobaan {checkout_attempt}/{MAX_CHECKOUT_RETRIES})")
                    
                    # Pastikan driver masih hidup
                    if not is_driver_alive(driver):
                        driver = recover_driver(driver, profile_dir)
                    
                    time.sleep(CHECKOUT_RETRY_DELAY)
                    
                    # Coba navigasi ulang ke shipping
                    try:
                        driver = safe_get(driver, CHECKOUT_URL, profile_dir)
                        time.sleep(3)
                    except Exception:
                        driver = recover_driver(driver, profile_dir)
                    
                    continue
                else:
                    print(f"\n[❌] GAGAL setelah {MAX_CHECKOUT_RETRIES}x percobaan checkout.")
                    print("SILAHKAN LANJUTKAN MANUAL!")
                    break
        
    except Exception as e:
        print(f"\n[ERROR FATAL] Terdapat masalah yang tidak bisa di-recover:")
        print(f"  {type(e).__name__}: {e}")
        traceback.print_exc()

if __name__ == "__main__":
    run_ibox_bot()
