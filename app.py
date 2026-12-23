"""Aplikasi Warkah - katalog, sirkulasi, dan inventarisasi arsip pertanahan.

Jalankan:  python app.py
Lalu buka: http://localhost:8000   (dari komputer lain: http://<ip-server>:8000)
"""
import io
import json
import os
import re
from datetime import date, datetime, timedelta
from urllib.parse import quote, urlsplit

import uvicorn
from starlette.applications import Starlette
from starlette.datastructures import QueryParams, UploadFile
from starlette.formparsers import MultiPartException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

import auth
import db
import impor
import impor_residu
import laporan
import tindak_lanjut as tl

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

PER_HAL = 50
LAMA_PINJAM_HARI = 14

# halaman yang boleh dibuka tanpa masuk
BEBAS = ("/masuk", "/keluar", "/static")


# ------------------------------------------------------------------ bantuan
def pengguna(request: Request):
    """Data pengguna yang sedang masuk, atau None."""
    return getattr(request.state, "pengguna", None)


def petugas_aktif(request: Request) -> str:
    p = pengguna(request)
    return p["nama"] if p else ""


def is_admin(request: Request) -> bool:
    p = pengguna(request)
    return bool(p and p["peran"] == "Admin")


def tolak(request: Request, pesan="Halaman ini hanya untuk Admin."):
    return templates.TemplateResponse(request, "tolak.html",
                                      konteks(request, pesan=pesan), status_code=403)


# ------------------------------------------- akun khusus Tim Residu PTSL
# Halaman yang boleh dibuka akun Petugas Residu dan akun Wilayah I-IV.
JALUR_RESIDU = ("/residu", "/opname", "/ganti-sandi")
PESAN_TANPA_AKSES = "Anda tidak memiliki akses."


def hanya_residu(request: Request) -> bool:
    """Akun yang hanya boleh membuka menu Residu PTSL."""
    p = pengguna(request)
    return bool(p and p["peran"] in auth.PERAN_RESIDU_SAJA)


def kunci_kec(nama) -> str:
    """Nama kecamatan tanpa spasi/tanda baca, huruf besar: 'Bone Pantai',
    'BONEPANTAI', dan 'bone pantai' dianggap sama."""
    return re.sub(r"[^A-Z]", "", (nama or "").upper())


def cakupan(request: Request):
    """Kunci kecamatan yang boleh diubah akun wilayah; None = tanpa batas."""
    p = pengguna(request)
    if p and p["peran"] in auth.WILAYAH_TIM:
        return {kunci_kec(k) for k in auth.WILAYAH_TIM[p["peran"]]}
    return None


def boleh_kec(request: Request, kecamatan) -> bool:
    c = cakupan(request)
    return c is None or kunci_kec(kecamatan) in c


def kec_residu(kon, rid):
    r = kon.execute(
        "SELECT COALESCE(NULLIF(TRIM(w.nama_kecamatan), ''), r.kecamatan_teks) AS kec "
        "FROM residu r LEFT JOIN wilayah w ON w.id = r.wilayah_id WHERE r.id = ?",
        (rid,)).fetchone()
    return r["kec"] if r else None


def pesan_luar_wilayah(request: Request) -> str:
    p = pengguna(request)
    return ("Berkas ini di luar wilayah kerja %s (%s). Akun wilayah hanya bisa "
            "mengubah berkas di kecamatan wilayahnya sendiri."
            % (p["peran"], ", ".join(auth.WILAYAH_TIM[p["peran"]])))


def hari_ini() -> str:
    return date.today().isoformat()


def sekarang() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def tulis_log(kon, petugas, aksi, bidang_id=None, rincian=None):
    kon.execute(
        "INSERT INTO log_aktivitas (waktu, petugas, aksi, bidang_id, rincian) "
        "VALUES (?,?,?,?,?)", (sekarang(), petugas or None, aksi, bidang_id, rincian))


def konteks(request: Request, **tambahan):
    dasar = {
        "pengguna": pengguna(request),
        "petugas_aktif": petugas_aktif(request),
        "admin": is_admin(request),
        "hanya_residu": hanya_residu(request),
        "boleh_tl": boleh_tl(request),
        "pengatur_tl": pengatur_tl(request),
        "wilayah_tim": auth.WILAYAH_TIM,
        "boleh_kec": lambda kec: boleh_kec(request, kec),
        "pilihan": db.PILIHAN,
        "path": request.url.path,
    }
    dasar.update(tambahan)
    return dasar


def isi(form, nama):
    """Ambil nilai form, string kosong dianggap NULL."""
    v = form.get(nama)
    if v is None:
        return None
    v = str(v).strip()
    return v or None


# SELECT dasar untuk daftar bidang, lengkap dengan status pinjam & periksa
SQL_BIDANG = """
SELECT b.id, b.nomor_hak, b.surat_ukur, b.nib, b.luas, b.produk, b.kw,
       b.pemilik_akhir, b.jenis_hak, j.nama AS nama_hak,
       w.nama_desa, w.nama_kecamatan, w.kode_desa, w.kelompok,
       s.ruang, s.lemari, s.rak, s.box,
       p.bt_ada, p.su_ada, p.status_identifikasi, p.petugas AS petugas_periksa,
       pj.id AS pinjam_id, pj.peminjam, pj.tanggal_pinjam, pj.jatuh_tempo,
       rs.id AS residu_id, rs.sumber AS residu_sumber, rs.status AS residu_status,
       tb.bidang_id AS tambahan_id, tb.alasan AS tambahan_alasan,
       tb.catatan AS tambahan_catatan, tb.tautan_id AS tambahan_tautan,
       tk.n AS ditaut, tk.satu AS ditaut_id, tk.nomor AS ditaut_nomor
FROM bidang b
JOIN wilayah w      ON w.id = b.wilayah_id
JOIN jenis_hak j    ON j.kode = b.jenis_hak
LEFT JOIN penyimpanan s ON s.bidang_id = b.id
LEFT JOIN pemeriksaan p ON p.bidang_id = b.id
LEFT JOIN peminjaman pj ON pj.bidang_id = b.id AND pj.tanggal_kembali IS NULL
LEFT JOIN residu rs     ON rs.bidang_id = b.id
LEFT JOIN bidang_tambahan tb ON tb.bidang_id = b.id
-- arah sebaliknya: nomor hak lama mana saja yang menaut ke bidang ini.
-- Dikelompokkan sekali di subkueri, bukan per baris, karena tabelnya kecil.
LEFT JOIN (SELECT tt.tautan_id AS tid, COUNT(*) AS n, MIN(tt.bidang_id) AS satu,
                  GROUP_CONCAT(b2.nomor_hak, ', ') AS nomor
           FROM bidang_tambahan tt JOIN bidang b2 ON b2.id = tt.bidang_id
           WHERE tt.tautan_id IS NOT NULL GROUP BY tt.tautan_id) tk ON tk.tid = b.id
"""


def bangun_filter(qp):
    """Susun potongan WHERE + parameter dari query string."""
    syarat, par = [], []
    q = (qp.get("q") or "").strip()
    if q:
        pola = "%" + q + "%"
        syarat.append("(b.nomor_hak LIKE ? OR b.nib LIKE ? OR b.surat_ukur LIKE ? "
                      "OR b.pemilik_akhir LIKE ? OR b.pemilik_pertama LIKE ?)")
        par += [pola] * 5
    # desa disaring memakai id wilayah, bukan kode desa: kode desa tidak selalu unik
    # (mis. 18040303 dipakai BUBE dan DUANO, yang harus tetap terpisah)
    for kolom, kunci in (("w.nama_kecamatan", "kecamatan"), ("w.id", "desa"),
                         ("b.jenis_hak", "hak"), ("b.kw", "kw")):
        nilai = (qp.get(kunci) or "").strip()
        if nilai:
            syarat.append("%s = ?" % kolom)
            par.append(nilai)
    sp = (qp.get("pinjam") or "").strip()
    if sp == "dipinjam":
        syarat.append("pj.id IS NOT NULL")
    elif sp == "tersedia":
        syarat.append("pj.id IS NULL")
    pg = (qp.get("petugas") or "").strip()
    if pg:
        syarat.append("p.petugas = ?")
        par.append(pg)
    rd = (qp.get("residu") or "").strip()
    if rd == "ada":
        syarat.append("rs.id IS NOT NULL")
    elif rd == "belum":
        syarat.append("rs.id IS NULL")
    tb = (qp.get("tambahan") or "").strip()
    if tb == "ada":
        syarat.append("tb.bidang_id IS NOT NULL")
    elif tb == "belum":
        syarat.append("tb.bidang_id IS NULL")
    elif tb == "ditaut":
        # nomor hak aktif yang dipakai sebagai pengganti oleh bidang tambahan;
        # ditulis sebagai EXISTS supaya kueri penghitung jumlah tidak perlu
        # ikut menggabungkan subkueri tk
        syarat.append("EXISTS (SELECT 1 FROM bidang_tambahan tt "
                      "WHERE tt.tautan_id = b.id)")
    st = (qp.get("periksa") or "").strip()
    if st == "belum":
        syarat.append("(p.status_identifikasi IS NULL OR p.status_identifikasi = 'Belum Diperiksa')")
    elif st == "sudah":
        syarat.append("(p.status_identifikasi IS NOT NULL AND p.status_identifikasi <> 'Belum Diperiksa')")
    elif st:
        syarat.append("p.status_identifikasi = ?")
        par.append(st)
    where = (" WHERE " + " AND ".join(syarat)) if syarat else ""
    return where, par


# ------------------------------------------------------------------ halaman
async def beranda(request: Request):
    kon = db.sambung()
    ringkas = kon.execute(
        "SELECT (SELECT COUNT(*) FROM bidang) bidang, "
        "       (SELECT COUNT(*) FROM wilayah) desa, "
        "       (SELECT COUNT(DISTINCT nama_kecamatan) FROM wilayah) kecamatan, "
        "       (SELECT COUNT(*) FROM peminjaman WHERE tanggal_kembali IS NULL) dipinjam, "
        "       (SELECT COUNT(*) FROM pemeriksaan WHERE status_identifikasi IS NOT NULL "
        "        AND status_identifikasi <> 'Belum Diperiksa') diperiksa, "
        "       (SELECT COUNT(*) FROM penyimpanan WHERE COALESCE(ruang,lemari,rak,box) IS NOT NULL) berlokasi"
    ).fetchone()
    per_hak = kon.execute(
        "SELECT j.nama, COUNT(b.id) n FROM jenis_hak j LEFT JOIN bidang b ON b.jenis_hak=j.kode "
        "GROUP BY j.kode, j.nama ORDER BY n DESC").fetchall()
    per_kw = kon.execute(
        "SELECT COALESCE(kw,'(kosong)') kw, COUNT(*) n FROM bidang GROUP BY kw ORDER BY kw").fetchall()
    telat = kon.execute(
        "SELECT pj.id, pj.peminjam, pj.jatuh_tempo, b.nomor_hak, w.nama_desa "
        "FROM peminjaman pj JOIN bidang b ON b.id=pj.bidang_id JOIN wilayah w ON w.id=b.wilayah_id "
        "WHERE pj.tanggal_kembali IS NULL AND pj.jatuh_tempo IS NOT NULL AND pj.jatuh_tempo < ? "
        "ORDER BY pj.jatuh_tempo LIMIT 10", (hari_ini(),)).fetchall()
    aktivitas = kon.execute(
        "SELECT * FROM log_aktivitas ORDER BY id DESC LIMIT 12").fetchall()
    top_kec = kon.execute(
        "SELECT w.nama_kecamatan, w.kelompok, COUNT(b.id) n FROM wilayah w "
        "LEFT JOIN bidang b ON b.wilayah_id=w.id GROUP BY w.kelompok, w.nama_kecamatan "
        "ORDER BY n DESC LIMIT 8").fetchall()
    kon.close()
    return templates.TemplateResponse(request, "beranda.html", konteks(
        request, ringkas=ringkas, per_hak=per_hak, per_kw=per_kw, telat=telat,
        aktivitas=aktivitas, top_kec=top_kec))


# nama parameter yang hanya dipakai memunculkan pesan hasil simpan; tidak boleh
# ikut menempel di tautan halaman berikutnya atau di alamat kembali
KABAR_KATALOG = {"tersimpan", "res_tandai", "res_batal", "res_tetap"}


async def katalog(request: Request):
    qp = request.query_params
    try:
        hal = max(1, int(qp.get("hal", 1)))
    except ValueError:
        hal = 1
    where, par = bangun_filter(qp)

    kon = db.sambung()
    jumlah = kon.execute(
        "SELECT COUNT(*) FROM bidang b JOIN wilayah w ON w.id=b.wilayah_id "
        "LEFT JOIN pemeriksaan p ON p.bidang_id=b.id "
        "LEFT JOIN peminjaman pj ON pj.bidang_id=b.id AND pj.tanggal_kembali IS NULL "
        "LEFT JOIN residu rs ON rs.bidang_id=b.id "
        "LEFT JOIN bidang_tambahan tb ON tb.bidang_id=b.id"
        + where, par).fetchone()[0]
    baris = kon.execute(
        SQL_BIDANG + where + " ORDER BY w.nama_kecamatan, w.nama_desa, b.nomor_hak "
        "LIMIT ? OFFSET ?", par + [PER_HAL, (hal - 1) * PER_HAL]).fetchall()
    kecamatan = kon.execute(
        "SELECT DISTINCT nama_kecamatan FROM wilayah ORDER BY nama_kecamatan").fetchall()
    desa = [dict(r) for r in kon.execute(
        "SELECT id, kode_desa, nama_desa, nama_kecamatan FROM wilayah "
        "ORDER BY nama_kecamatan, nama_desa")]
    daftar_hak = kon.execute("SELECT kode, nama FROM jenis_hak ORDER BY kode").fetchall()
    # nama yang pernah tercatat sebagai pemeriksa, untuk saringan "Petugas periksa"
    petugas_periksa = kon.execute(
        "SELECT DISTINCT petugas FROM pemeriksaan "
        "WHERE NULLIF(TRIM(COALESCE(petugas, '')), '') IS NOT NULL "
        "ORDER BY petugas").fetchall()
    kon.close()

    # daftar desa yang ditampilkan mengikuti kecamatan yang sedang dipilih
    kec_terpilih = (qp.get("kecamatan") or "").strip()
    desa_tampil = [d for d in desa
                   if not kec_terpilih or d["nama_kecamatan"] == kec_terpilih]

    kon2 = db.sambung()
    daftar_petugas = kon2.execute(
        "SELECT nama FROM petugas WHERE aktif = 1 ORDER BY nama").fetchall()
    kon2.close()

    dasar = {k: v for k, v in qp.items() if k not in KABAR_KATALOG | {"hal"} and v}
    # alamat kembali setelah simpan centang: saringan yang sama, tanpa pesan lama
    sisa = [(k, v) for k, v in qp.multi_items() if k not in KABAR_KATALOG and v]
    kembali_ke = "/katalog" + (("?" + "&".join(
        "%s=%s" % (k, quote(v, safe="")) for k, v in sisa)) if sisa else "")

    return templates.TemplateResponse(request, "katalog.html", konteks(
        request, baris=baris, jumlah=jumlah, hal=hal, per_hal=PER_HAL,
        halaman_akhir=max(1, (jumlah + PER_HAL - 1) // PER_HAL),
        kecamatan=kecamatan, desa=desa, desa_tampil=desa_tampil,
        kec_terpilih=kec_terpilih, daftar_hak=daftar_hak, qp=qp, dasar=dasar,
        petugas_periksa=petugas_periksa,
        daftar_petugas=daftar_petugas, hari_ini=hari_ini(), kembali_ke=kembali_ke,
        tersimpan=request.query_params.get("tersimpan")))


# Nomor hak yang ditandai residu langsung dari halaman Katalog. Sebagian residu
# PTSL tidak ikut tertulis di berkas RESIDU yang diimpor, padahal bidangnya ada
# di katalog; Admin menandainya sendiri lewat kolom centang Residu. Sumbernya
# ditulis khusus supaya baris seperti ini bisa dibedakan dari hasil impor — dan
# supaya hanya baris ini yang boleh dibatalkan lagi dari katalog.
SUMBER_KATALOG = "Ditandai dari katalog"


def kunci_residu(kon, b):
    """Kunci baris residu untuk satu bidang.

    Nomor hak berformat 14 digit dipakai apa adanya, sama seperti impor, supaya
    impor RESIDU PTSL berikutnya memperbarui baris ini dan tidak menambah baris
    kembar. Bila bentuknya lain — atau kuncinya sudah dipakai baris lain —
    dipakai kunci tersendiri yang pasti tidak bentrok.
    """
    nomor = (b["nomor_hak"] or "").strip()
    if re.fullmatch(r"\d{2}(\.\d{2}){3}\.\d\.\d{5}", nomor) and not kon.execute(
            "SELECT 1 FROM residu WHERE kunci = ?", (nomor,)).fetchone():
        return nomor
    return "katalog|%d" % b["id"]


def tandai_residu(kon, bid, siapa):
    """Catat satu bidang sebagai residu; True bila ada yang berubah."""
    b = kon.execute(
        "SELECT b.id, b.nomor_hak, b.jenis_hak, b.luas, b.pemilik_akhir, "
        "       b.wilayah_id, j.nama AS nama_hak, w.nama_desa, w.nama_kecamatan "
        "FROM bidang b JOIN wilayah w ON w.id = b.wilayah_id "
        "JOIN jenis_hak j ON j.kode = b.jenis_hak WHERE b.id = ?", (bid,)).fetchone()
    if b is None or kon.execute(
            "SELECT 1 FROM residu WHERE bidang_id = ?", (bid,)).fetchone():
        return False

    # baris residu hasil impor yang nomor haknya sama tetapi belum tertaut ke
    # bidang cukup ditautkan saja — jangan dibuatkan baris baru yang kembar
    lepas = kon.execute(
        "SELECT id FROM residu WHERE bidang_id IS NULL AND nomor_hak = ? "
        "ORDER BY id", (b["nomor_hak"],)).fetchone()
    if lepas:
        kon.execute(
            "UPDATE residu SET bidang_id = ?, wilayah_id = COALESCE(wilayah_id, ?), "
            "diubah_oleh = ?, diubah_pada = ? WHERE id = ?",
            (bid, b["wilayah_id"], siapa or None, sekarang(), lepas["id"]))
        return True

    kon.execute(
        "INSERT INTO residu (kunci, bidang_id, wilayah_id, nomor_hak, nomor_hak_asli, "
        "jenis_hak, jenis_hak_teks, desa_teks, kecamatan_teks, nama_pemegang, luas, "
        "sudah_diserahkan, sumber, diimpor_pada, diubah_oleh, diubah_pada) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?)",
        (kunci_residu(kon, b), bid, b["wilayah_id"], b["nomor_hak"], b["nomor_hak"],
         b["jenis_hak"], b["nama_hak"], b["nama_desa"], b["nama_kecamatan"],
         b["pemilik_akhir"], b["luas"], SUMBER_KATALOG, sekarang(),
         siapa or None, sekarang()))
    return True


def batal_residu(kon, bid):
    """Batalkan tanda residu satu bidang.

    Kembaliannya: "hapus" bila barisnya dibuang, "impor" bila baris residunya
    berasal dari berkas impor sehingga tidak boleh dihapus dari katalog, atau
    "" bila memang tidak ada apa-apa yang perlu diubah.
    """
    r = kon.execute("SELECT id, sumber FROM residu WHERE bidang_id = ?",
                    (bid,)).fetchone()
    if r is None:
        return ""
    if r["sumber"] != SUMBER_KATALOG:
        return "impor"
    kon.execute("DELETE FROM residu WHERE id = ?", (r["id"],))
    return "hapus"


async def simpan_centang(request: Request):
    """Simpan centang massal dari halaman katalog.

    Hanya baris yang benar-benar diubah petugas yang dikirim (ditandai di sisi
    peramban), sehingga baris lain tidak ikut tertimpa. Kolom pemeriksaan lain
    — kondisi, warkah, verifikator — tidak disentuh sama sekali. Centang Residu
    dikirim terpisah dari centang BT/SU supaya menandai residu tidak ikut
    menuliskan hasil pemeriksaan yang belum tentu sudah dikerjakan.
    """
    form = await request.form()
    siapa = petugas_aktif(request)

    diubah = [i for i in form.getlist("ubah") if i.isdigit()]
    # kolom Residu hanya tampil untuk Admin; kiriman dari peran lain diabaikan
    ubah_residu = ([i for i in form.getlist("ubah_residu") if i.isdigit()]
                   if is_admin(request) else [])
    if not diubah and not ubah_residu:
        return RedirectResponse(form.get("kembali_ke") or "/katalog", status_code=303)

    # petugas hanya boleh mencatat atas namanya sendiri; admin bebas memilih
    petugas_pilihan = isi(form, "petugas") if is_admin(request) else siapa
    tanggal = isi(form, "tanggal") or hari_ini()
    tempat = isi(form, "tempat")
    status_pilihan = isi(form, "status")

    kon = db.sambung()
    n = 0
    for bid in diubah:
        ada_bt = form.get("bt_" + bid) == "1"
        ada_su = form.get("su_" + bid) == "1"
        bt = "Ada" if ada_bt else "Tidak Ada"
        su = "Ada" if ada_su else "Tidak Ada"
        # "(otomatis)" -> Lengkap bila buku tanah dan surat ukur sama-sama ada
        status = status_pilihan or ("Lengkap" if ada_bt and ada_su else "Tidak Lengkap")
        kon.execute(
            "INSERT INTO pemeriksaan (bidang_id, bt_ada, su_ada, status_identifikasi, "
            "petugas, tanggal, tempat, diubah_pada) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT (bidang_id) DO UPDATE SET bt_ada=excluded.bt_ada, "
            "su_ada=excluded.su_ada, status_identifikasi=excluded.status_identifikasi, "
            "petugas=excluded.petugas, tanggal=excluded.tanggal, "
            "tempat=COALESCE(excluded.tempat, pemeriksaan.tempat), "
            "diubah_pada=excluded.diubah_pada",
            (int(bid), bt, su, status, petugas_pilihan, tanggal, tempat, sekarang()))
        n += 1

    if n:
        tulis_log(kon, siapa, "Centang massal katalog", None, "%d bidang" % n)

    ditandai = dibatalkan = tetap = 0
    for bid in ubah_residu:
        if form.get("residu_" + bid) == "1":
            ditandai += 1 if tandai_residu(kon, int(bid), siapa) else 0
        else:
            hasil = batal_residu(kon, int(bid))
            dibatalkan += 1 if hasil == "hapus" else 0
            tetap += 1 if hasil == "impor" else 0
    if ditandai or dibatalkan:
        tulis_log(kon, siapa, "Tandai residu dari katalog", None,
                  "%d ditandai, %d dibatalkan" % (ditandai, dibatalkan))

    kon.commit()
    kon.close()

    tujuan = form.get("kembali_ke") or "/katalog"
    pisah = "&" if "?" in tujuan else "?"
    kabar = []
    if n:
        kabar.append("tersimpan=%d" % n)
    for nama, jml in (("res_tandai", ditandai), ("res_batal", dibatalkan),
                      ("res_tetap", tetap)):
        if jml:
            kabar.append("%s=%d" % (nama, jml))
    if not kabar:
        return RedirectResponse(tujuan, status_code=303)
    return RedirectResponse(tujuan + pisah + "&".join(kabar), status_code=303)


# ------------------------------------------------------- bidang tambahan
# Buku tanah dan surat ukurnya ada di rak, tetapi bidangnya tidak ikut terbawa
# berkas tarikan KKP: nomor haknya sudah tidak aktif -- umumnya karena
# penggantian/pemekaran desa, sehingga di KKP terbit nomor hak baru yang
# tercatat di desa lain. Bidang seperti itu dimasukkan sendiri lewat halaman
# "Tambah bidang", ditandai di tabel bidang_tambahan (penanda + catatan), dan
# boleh ditautkan ke bidang pengganti yang kode haknya masih aktif.

# kolom tabel bidang yang boleh diisi lewat borang, urut seperti di borangnya
KOLOM_TAMBAH = ["surat_ukur", "nib", "luas", "produk", "luas_peta",
                "validator_tekstual", "validator_peta", "blokir_internal",
                "kw", "pemilik_pertama", "pemilik_akhir"]

POLA_NOMOR_HAK = re.compile(r"\d{2}(\.\d{2}){3}\.\d\.\d{5}")


def awalan_hak(kode_desa, jenis_hak):
    """Awalan nomor hak dari kode desa + angka jenis hak, mis. 18.04.01.01.1."""
    kode = re.sub(r"\D", "", kode_desa or "")
    angka = re.sub(r"\D", "", jenis_hak or "")
    if len(kode) != 8 or not angka:
        return ""
    return "%s.%s.%s.%s.%s." % (kode[0:2], kode[2:4], kode[4:6], kode[6:8], angka)


def susun_nomor_hak(kode_desa, jenis_hak, teks):
    """Lengkapi nomor hak yang ditulis singkat menjadi bentuk baku KKP.

    Petugas cukup mengetik nomor urutnya (mis. ``123``); awalannya diambil dari
    desa dan jenis hak yang dipilih. Nomor yang sudah lengkap dipakai apa
    adanya, dan bentuk lain dibiarkan seperti yang diketik supaya nomor lama
    yang tidak mengikuti pola KKP tetap bisa dicatat.
    """
    n = re.sub(r"\s+", "", teks or "")
    if not n or POLA_NOMOR_HAK.fullmatch(n):
        return n
    awalan = awalan_hak(kode_desa, jenis_hak)
    if awalan and n.isdigit() and len(n) <= 5:
        return awalan + n.zfill(5)
    return n


def angka_luas(teks):
    """Luas dalam m2; isian yang bukan angka dianggap kosong."""
    n = re.sub(r"[^\d]", "", teks or "")
    return int(n) if n else None


def bidang_ringkas(kon, bid):
    """Satu baris bidang secukupnya untuk ditampilkan sebagai tautan."""
    if not bid:
        return None
    return kon.execute(
        "SELECT b.id, b.nomor_hak, b.surat_ukur, b.nib, b.luas, b.kw, "
        "       b.pemilik_akhir, j.nama AS nama_hak, w.nama_desa, w.nama_kecamatan "
        "FROM bidang b JOIN wilayah w ON w.id = b.wilayah_id "
        "JOIN jenis_hak j ON j.kode = b.jenis_hak WHERE b.id = ?", (bid,)).fetchone()


def tautan_sah(kon, teks, bukan=None):
    """Id bidang tautan dari borang; None bila kosong atau tidak ditemukan."""
    t = (teks or "").strip()
    if not t.isdigit():
        return None
    tid = int(t)
    if bukan is not None and tid == bukan:
        return None
    return tid if kon.execute("SELECT 1 FROM bidang WHERE id = ?", (tid,)).fetchone() else None


def isian_tambah(form):
    """Nilai borang tambah bidang, dipakai ulang saat borang harus tampil lagi."""
    nilai = {k: isi(form, k) for k in KOLOM_TAMBAH}
    nilai.update({
        "wilayah_id": isi(form, "wilayah_id"),
        "jenis_hak": isi(form, "jenis_hak"),
        "nomor_hak": isi(form, "nomor_hak"),
        "alasan": isi(form, "alasan"),
        "catatan": isi(form, "catatan"),
        "tautan_id": isi(form, "tautan_id"),
        "tautan_catatan": isi(form, "tautan_catatan"),
    })
    return nilai


def halaman_tambah(request, kon, nilai=None, galat=None, bentrok=None):
    """Tampilkan borang tambah bidang, lengkap dengan daftar desa & jenis hak."""
    desa = [dict(r) for r in kon.execute(
        "SELECT id, kode_desa, nama_desa, nama_kecamatan FROM wilayah "
        "ORDER BY nama_kecamatan, nama_desa")]
    kecamatan = kon.execute(
        "SELECT DISTINCT nama_kecamatan FROM wilayah ORDER BY nama_kecamatan").fetchall()
    daftar_hak = kon.execute("SELECT kode, nama FROM jenis_hak ORDER BY kode").fetchall()
    tautan = bidang_ringkas(kon, tautan_sah(kon, (nilai or {}).get("tautan_id")))
    return templates.TemplateResponse(request, "bidang_baru.html", konteks(
        request, desa=desa, kecamatan=kecamatan, daftar_hak=daftar_hak,
        nilai=nilai or {}, galat=galat, bentrok=bentrok, tautan=tautan),
        status_code=400 if galat else 200)


async def tambah_bidang(request: Request):
    """Borang tambah bidang; GET menampilkan, POST menyimpan."""
    kon = db.sambung()
    if request.method == "GET":
        hasil = halaman_tambah(request, kon)
        kon.close()
        return hasil

    form = await request.form()
    nilai = isian_tambah(form)
    siapa = petugas_aktif(request)

    w = None
    if (nilai["wilayah_id"] or "").isdigit():
        w = kon.execute("SELECT id, kode_desa, nama_desa FROM wilayah WHERE id = ?",
                        (int(nilai["wilayah_id"]),)).fetchone()
    jenis = nilai["jenis_hak"] if kon.execute(
        "SELECT 1 FROM jenis_hak WHERE kode = ?",
        (nilai["jenis_hak"] or "",)).fetchone() else None

    galat = None
    if w is None:
        galat = "Desa belum dipilih."
    elif not jenis:
        galat = "Jenis hak belum dipilih."
    elif not nilai["nomor_hak"]:
        galat = "Nomor hak wajib diisi."
    if galat:
        hasil = halaman_tambah(request, kon, nilai, galat)
        kon.close()
        return hasil

    nomor = susun_nomor_hak(w["kode_desa"], jenis, nilai["nomor_hak"])
    nilai["nomor_hak"] = nomor
    bentrok = kon.execute(
        "SELECT b.id, b.nomor_hak, w.nama_desa FROM bidang b "
        "JOIN wilayah w ON w.id = b.wilayah_id "
        "WHERE b.wilayah_id = ? AND b.jenis_hak = ? AND b.nomor_hak = ?",
        (w["id"], jenis, nomor)).fetchone()
    if bentrok:
        hasil = halaman_tambah(
            request, kon, nilai,
            "Nomor hak %s sudah ada di desa %s, jadi tidak ditambahkan lagi."
            % (nomor, w["nama_desa"]), bentrok)
        kon.close()
        return hasil

    kolom = ["wilayah_id", "jenis_hak", "nomor_hak"] + KOLOM_TAMBAH
    isian = [w["id"], jenis, nomor] + [
        angka_luas(nilai["luas"]) if k == "luas" else nilai[k] for k in KOLOM_TAMBAH]
    bid = kon.execute(
        "INSERT INTO bidang (%s) VALUES (%s)"
        % (", ".join(kolom), ",".join("?" * len(kolom))), isian).lastrowid
    kon.execute(
        "INSERT INTO bidang_tambahan (bidang_id, alasan, catatan, tautan_id, "
        "tautan_catatan, dibuat_oleh, dibuat_pada, diubah_oleh, diubah_pada) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (bid, nilai["alasan"], nilai["catatan"],
         tautan_sah(kon, nilai["tautan_id"], bid), nilai["tautan_catatan"],
         siapa or None, sekarang(), siapa or None, sekarang()))
    tulis_log(kon, siapa, "Tambah bidang", bid,
              "%s - %s" % (nomor, nilai["alasan"] or "tanpa penanda"))
    kon.commit()
    kon.close()
    return RedirectResponse("/bidang/%d?pesan=dibuat" % bid, status_code=303)


async def cari_bidang(request: Request):
    """Pencarian bidang untuk memilih tautan; dipanggil dari borang lewat JS."""
    q = (request.query_params.get("q") or "").strip()
    if len(q) < 3:
        return JSONResponse([])
    par = ["%" + q + "%"] * 3
    syarat = "(b.nomor_hak LIKE ? OR b.nib LIKE ? OR b.pemilik_akhir LIKE ?)"
    kecuali = (request.query_params.get("kecuali") or "").strip()
    if kecuali.isdigit():
        syarat += " AND b.id <> ?"
        par.append(int(kecuali))
    kon = db.sambung()
    baris = kon.execute(
        "SELECT b.id, b.nomor_hak, b.surat_ukur, b.pemilik_akhir, j.nama AS nama_hak, "
        "w.nama_desa, w.nama_kecamatan, tb.bidang_id AS tambahan "
        "FROM bidang b JOIN wilayah w ON w.id = b.wilayah_id "
        "JOIN jenis_hak j ON j.kode = b.jenis_hak "
        "LEFT JOIN bidang_tambahan tb ON tb.bidang_id = b.id "
        "WHERE " + syarat + " ORDER BY b.nomor_hak LIMIT 20", par).fetchall()
    kon.close()
    return JSONResponse([dict(r) for r in baris])


async def simpan_tambahan(request: Request):
    """Simpan data, penanda, catatan, dan tautan satu bidang tambahan.

    Hanya bidang yang memang dimasukkan lewat aplikasi yang boleh diubah dari
    sini; bidang hasil tarikan KKP tetap tidak bisa disunting supaya isinya
    tidak melenceng dari sumbernya.
    """
    bid = int(request.path_params["bidang_id"])
    form = await request.form()
    siapa = petugas_aktif(request)
    kon = db.sambung()
    if kon.execute("SELECT 1 FROM bidang_tambahan WHERE bidang_id = ?",
                   (bid,)).fetchone() is None:
        kon.close()
        return tolak(request, "Bidang ini bukan bidang tambahan, datanya tidak "
                              "bisa diubah dari sini.")

    b = kon.execute(
        "SELECT b.wilayah_id, b.jenis_hak, w.kode_desa FROM bidang b "
        "JOIN wilayah w ON w.id = b.wilayah_id WHERE b.id = ?", (bid,)).fetchone()
    # nomor hak hanya diganti bila terisi dan tidak bentrok dengan bidang lain
    # di desa yang sama; bila bentrok, nomor lamanya dibiarkan
    nomor = susun_nomor_hak(b["kode_desa"], b["jenis_hak"], isi(form, "nomor_hak"))
    if nomor and not kon.execute(
            "SELECT 1 FROM bidang WHERE wilayah_id = ? AND jenis_hak = ? "
            "AND nomor_hak = ? AND id <> ?",
            (b["wilayah_id"], b["jenis_hak"], nomor, bid)).fetchone():
        kon.execute("UPDATE bidang SET nomor_hak = ? WHERE id = ?", (nomor, bid))
    kon.execute(
        "UPDATE bidang SET %s WHERE id = ?"
        % ", ".join("%s = ?" % k for k in KOLOM_TAMBAH),
        [angka_luas(form.get("luas")) if k == "luas" else isi(form, k)
         for k in KOLOM_TAMBAH] + [bid])
    kon.execute(
        "UPDATE bidang_tambahan SET alasan = ?, catatan = ?, tautan_id = ?, "
        "tautan_catatan = ?, diubah_oleh = ?, diubah_pada = ? WHERE bidang_id = ?",
        (isi(form, "alasan"), isi(form, "catatan"),
         tautan_sah(kon, isi(form, "tautan_id"), bid), isi(form, "tautan_catatan"),
         siapa or None, sekarang(), bid))
    tulis_log(kon, siapa, "Ubah bidang tambahan", bid, isi(form, "alasan"))
    kon.commit()
    kon.close()
    return RedirectResponse("/bidang/%d?pesan=tersimpan" % bid, status_code=303)


async def hapus_bidang(request: Request):
    """Buang satu bidang tambahan yang ternyata salah dimasukkan (khusus Admin).

    Bidang yang sudah punya riwayat peminjaman atau tercatat sebagai residu
    tidak dibuang supaya riwayatnya tidak ikut hilang.
    """
    if not is_admin(request):
        return tolak(request)
    bid = int(request.path_params["bidang_id"])
    kon = db.sambung()
    if kon.execute("SELECT 1 FROM bidang_tambahan WHERE bidang_id = ?",
                   (bid,)).fetchone() is None:
        kon.close()
        return tolak(request, "Hanya bidang tambahan yang boleh dihapus dari sini.")
    terpakai = [nama for tabel, nama in (("peminjaman", "riwayat peminjaman"),
                                         ("residu", "catatan residu"))
                if kon.execute("SELECT 1 FROM %s WHERE bidang_id = ?" % tabel,
                               (bid,)).fetchone()]
    if terpakai:
        kon.close()
        return tolak(request, "Bidang ini sudah punya %s, jadi tidak dihapus."
                     % " dan ".join(terpakai))
    r = kon.execute("SELECT nomor_hak FROM bidang WHERE id = ?", (bid,)).fetchone()
    # tautan dari bidang tambahan lain dilepas dulu supaya kunci asingnya aman
    kon.execute("UPDATE bidang_tambahan SET tautan_id = NULL WHERE tautan_id = ?", (bid,))
    for tabel in ("penyimpanan", "pemeriksaan", "bidang_tambahan"):
        kon.execute("DELETE FROM %s WHERE bidang_id = ?" % tabel, (bid,))
    kon.execute("DELETE FROM bidang WHERE id = ?", (bid,))
    tulis_log(kon, petugas_aktif(request), "Hapus bidang tambahan", None,
              r["nomor_hak"] if r else str(bid))
    kon.commit()
    kon.close()
    return RedirectResponse("/katalog?dihapus=1", status_code=303)


async def detail(request: Request):
    bid = int(request.path_params["bidang_id"])
    kon = db.sambung()
    b = kon.execute(SQL_BIDANG + " WHERE b.id = ?", (bid,)).fetchone()
    if b is None:
        kon.close()
        return Response("Bidang tidak ditemukan", status_code=404)
    pemeriksaan = kon.execute(
        "SELECT * FROM pemeriksaan WHERE bidang_id = ?", (bid,)).fetchone()
    penyimpanan = kon.execute(
        "SELECT * FROM penyimpanan WHERE bidang_id = ?", (bid,)).fetchone()
    riwayat = kon.execute(
        "SELECT * FROM peminjaman WHERE bidang_id = ? ORDER BY id DESC", (bid,)).fetchall()
    detail_bidang = kon.execute(
        "SELECT b.*, w.nama_desa, w.nama_kecamatan, w.kode_desa, w.kelompok, j.nama nama_hak "
        "FROM bidang b JOIN wilayah w ON w.id=b.wilayah_id JOIN jenis_hak j ON j.kode=b.jenis_hak "
        "WHERE b.id = ?", (bid,)).fetchone()
    daftar_petugas = kon.execute(
        "SELECT nama FROM petugas WHERE aktif=1 ORDER BY nama").fetchall()
    baris_residu = kon.execute(
        "SELECT * FROM residu WHERE bidang_id = ?", (bid,)).fetchone()
    # bidang ini dimasukkan sendiri lewat aplikasi? kalau ya, penanda, catatan,
    # dan tautannya ikut ditampilkan dan boleh disunting di halaman ini
    tambahan = kon.execute(
        "SELECT * FROM bidang_tambahan WHERE bidang_id = ?", (bid,)).fetchone()
    tautan = bidang_ringkas(kon, tambahan["tautan_id"] if tambahan else None)
    # arah sebaliknya: bidang tambahan mana saja yang menaut ke bidang ini
    penaut = kon.execute(
        "SELECT b.id, b.nomor_hak, b.surat_ukur, j.nama AS nama_hak, "
        "w.nama_desa, w.nama_kecamatan, t.alasan, t.catatan, t.tautan_catatan "
        "FROM bidang_tambahan t JOIN bidang b ON b.id = t.bidang_id "
        "JOIN wilayah w ON w.id = b.wilayah_id JOIN jenis_hak j ON j.kode = b.jenis_hak "
        "WHERE t.tautan_id = ? ORDER BY b.nomor_hak", (bid,)).fetchall()
    kon.close()
    return templates.TemplateResponse(request, "detail.html", konteks(
        request, b=b, d=detail_bidang, pemeriksaan=pemeriksaan, penyimpanan=penyimpanan,
        riwayat=riwayat, daftar_petugas=daftar_petugas, residu=baris_residu,
        tambahan=tambahan, tautan=tautan, penaut=penaut,
        hari_ini=hari_ini(),
        jatuh_tempo=(date.today() + timedelta(days=LAMA_PINJAM_HARI)).isoformat()))


async def simpan_bidang(request: Request):
    bid = int(request.path_params["bidang_id"])
    form = await request.form()
    siapa = petugas_aktif(request)
    kon = db.sambung()
    kon.execute(
        "INSERT INTO penyimpanan (bidang_id, ruang, lemari, rak, box, no_urut, catatan, "
        "diubah_oleh, diubah_pada) VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (bidang_id) DO UPDATE SET ruang=excluded.ruang, lemari=excluded.lemari, "
        "rak=excluded.rak, box=excluded.box, no_urut=excluded.no_urut, "
        "catatan=excluded.catatan, diubah_oleh=excluded.diubah_oleh, "
        "diubah_pada=excluded.diubah_pada",
        (bid, isi(form, "ruang"), isi(form, "lemari"), isi(form, "rak"), isi(form, "box"),
         isi(form, "no_urut"), isi(form, "catatan_simpan"), siapa or None, sekarang()))
    kolom = ["bt_ada", "bt_kondisi", "bt_sesuai", "su_ada", "su_kondisi", "su_sesuai",
             "warkah_ada", "warkah_no_berkas", "status_identifikasi", "tindak_lanjut",
             "tempat", "tanggal", "petugas", "verifikator", "tanggal_verifikasi", "catatan"]
    nilai = [isi(form, k) for k in kolom]
    # petugas hanya boleh mencatat atas namanya sendiri; admin bebas memilih
    if not is_admin(request):
        nilai[kolom.index("petugas")] = siapa or None
    set_klausa = ", ".join("%s=excluded.%s" % (k, k) for k in kolom)
    kon.execute(
        "INSERT INTO pemeriksaan (bidang_id, %s, diubah_pada) VALUES (?%s,?) "
        "ON CONFLICT (bidang_id) DO UPDATE SET %s, diubah_pada=excluded.diubah_pada"
        % (", ".join(kolom), ",?" * len(kolom), set_klausa),
        [bid] + nilai + [sekarang()])
    tulis_log(kon, siapa, "Simpan lokasi & pemeriksaan", bid,
              isi(form, "status_identifikasi"))
    kon.commit()
    kon.close()
    return RedirectResponse("/bidang/%d?pesan=tersimpan" % bid, status_code=303)


async def pinjam(request: Request):
    bid = int(request.path_params["bidang_id"])
    form = await request.form()
    siapa = petugas_aktif(request)
    kon = db.sambung()
    aktif = kon.execute(
        "SELECT id FROM peminjaman WHERE bidang_id=? AND tanggal_kembali IS NULL",
        (bid,)).fetchone()
    if aktif:
        kon.close()
        return RedirectResponse("/bidang/%d?pesan=masih-dipinjam" % bid, status_code=303)
    kon.execute(
        "INSERT INTO peminjaman (bidang_id, peminjam, unit, keperluan, petugas_pinjam, "
        "tanggal_pinjam, jatuh_tempo, catatan) VALUES (?,?,?,?,?,?,?,?)",
        (bid, isi(form, "peminjam") or "(tanpa nama)", isi(form, "unit"),
         isi(form, "keperluan"), siapa or None,
         isi(form, "tanggal_pinjam") or hari_ini(), isi(form, "jatuh_tempo"),
         isi(form, "catatan_pinjam")))
    tulis_log(kon, siapa, "Peminjaman", bid, isi(form, "peminjam"))
    kon.commit()
    kon.close()
    return RedirectResponse("/bidang/%d?pesan=dipinjam" % bid, status_code=303)


async def kembalikan(request: Request):
    pid = int(request.path_params["pinjam_id"])
    form = await request.form()
    siapa = petugas_aktif(request)
    kon = db.sambung()
    r = kon.execute("SELECT bidang_id FROM peminjaman WHERE id=?", (pid,)).fetchone()
    kon.execute(
        "UPDATE peminjaman SET tanggal_kembali=?, petugas_kembali=?, "
        "catatan=COALESCE(catatan,'') || CASE WHEN ?='' THEN '' ELSE ' | ' || ? END "
        "WHERE id=? AND tanggal_kembali IS NULL",
        (isi(form, "tanggal_kembali") or hari_ini(), siapa or None,
         form.get("catatan_kembali", ""), form.get("catatan_kembali", ""), pid))
    if r:
        tulis_log(kon, siapa, "Pengembalian", r["bidang_id"])
    kon.commit()
    kon.close()
    tujuan = form.get("kembali_ke") or ("/bidang/%d" % r["bidang_id"] if r else "/sirkulasi")
    return RedirectResponse(tujuan, status_code=303)


async def sirkulasi(request: Request):
    qp = request.query_params
    tampil = qp.get("tampil", "aktif")
    kon = db.sambung()
    syarat = "pj.tanggal_kembali IS NULL"
    if tampil == "telat":
        syarat = "pj.tanggal_kembali IS NULL AND pj.jatuh_tempo IS NOT NULL AND pj.jatuh_tempo < '%s'" % hari_ini()
    elif tampil == "selesai":
        syarat = "pj.tanggal_kembali IS NOT NULL"
    elif tampil == "semua":
        syarat = "1=1"
    baris = kon.execute(
        "SELECT pj.*, b.nomor_hak, b.id AS bidang_id, w.nama_desa, w.nama_kecamatan, "
        "s.ruang, s.lemari, s.rak, s.box "
        "FROM peminjaman pj JOIN bidang b ON b.id=pj.bidang_id "
        "JOIN wilayah w ON w.id=b.wilayah_id LEFT JOIN penyimpanan s ON s.bidang_id=b.id "
        "WHERE " + syarat + " ORDER BY pj.tanggal_kembali IS NOT NULL, "
        "COALESCE(pj.jatuh_tempo, pj.tanggal_pinjam), pj.id DESC LIMIT 500").fetchall()
    hitung = kon.execute(
        "SELECT SUM(tanggal_kembali IS NULL) aktif, "
        "SUM(tanggal_kembali IS NULL AND jatuh_tempo IS NOT NULL AND jatuh_tempo < ?) telat, "
        "SUM(tanggal_kembali IS NOT NULL) selesai, COUNT(*) semua "
        "FROM peminjaman", (hari_ini(),)).fetchone()
    kon.close()
    return templates.TemplateResponse(request, "sirkulasi.html", konteks(
        request, baris=baris, hitung=hitung, tampil=tampil, hari_ini=hari_ini()))


# tiga berkas fisik yang didata saat inventarisasi, urut seperti di laporan
JENIS_BERKAS = ("Buku Tanah", "Surat Ukur", "Warkah")

SUDAH_PERIKSA = ("p.status_identifikasi IS NOT NULL "
                 "AND p.status_identifikasi <> 'Belum Diperiksa'")


def saring_periode(qp):
    """Baca tanggal awal/akhir dari query string.

    Kembalikan (dari, sampai, potongan SQL, parameter) untuk menyaring
    pemeriksaan berdasarkan kolom pemeriksaan.tanggal. Bidang yang tanggal
    periksanya kosong otomatis tidak ikut bila periode dipakai.
    """
    def tgl(kunci):
        v = (qp.get(kunci) or "").strip()
        try:
            return date.fromisoformat(v).isoformat()
        except ValueError:
            return None

    dari, sampai = tgl("dari"), tgl("sampai")
    if dari and sampai and dari > sampai:          # terbalik, tukar saja
        dari, sampai = sampai, dari
    syarat, par = [], []
    if dari:
        syarat.append("NULLIF(p.tanggal, '') >= ?")
        par.append(dari)
    if sampai:
        syarat.append("NULLIF(p.tanggal, '') <= ?")
        par.append(sampai)
    return dari, sampai, "".join(" AND " + x for x in syarat), par


def rekap_petugas(kon, periode="", par_periode=()):
    """Rekap kerja per petugas berdasarkan siapa yang benar-benar memeriksa.

    Angka diambil dari kolom pemeriksaan.petugas (bukan dari penugasan desa),
    lengkap dengan rentang tanggal periksa dan daftar desa yang disentuh.
    ``periode`` adalah potongan SQL dari saring_periode(); bila kosong, seluruh
    tanggal ikut terhitung. Data penugasan tetap ditampilkan sebagai pembanding
    target dan sengaja tidak ikut disaring tanggal.
    """
    par = list(par_periode)
    dasar_where = ("WHERE NULLIF(TRIM(COALESCE(p.petugas, '')), '') IS NOT NULL "
                   "AND " + SUDAH_PERIKSA + periode)

    kerja = kon.execute("""
        SELECT p.petugas AS nama,
               COUNT(*) diperiksa,
               COUNT(DISTINCT w.id) desa,
               COUNT(DISTINCT w.nama_kecamatan) kecamatan,
               MIN(NULLIF(p.tanggal, '')) tgl_awal,
               MAX(NULLIF(p.tanggal, '')) tgl_akhir,
               COUNT(DISTINCT NULLIF(p.tanggal, '')) hari,
               SUM(NULLIF(p.tanggal, '') IS NULL) tanpa_tanggal
        FROM pemeriksaan p
        JOIN bidang b  ON b.id = p.bidang_id
        JOIN wilayah w ON w.id = b.wilayah_id
        """ + dasar_where + """
        GROUP BY p.petugas""", par).fetchall()

    rinci = kon.execute("""
        SELECT p.petugas AS nama, w.id wilayah_id, w.kode_desa,
               w.nama_desa, w.nama_kecamatan,
               COUNT(*) bidang,
               SUM(COALESCE(p.bt_ada, '') = 'Ada') bt_ada,
               SUM(COALESCE(p.su_ada, '') = 'Ada') su_ada,
               SUM(COALESCE(p.warkah_ada, '') = 'Ada') wk_ada,
               MIN(NULLIF(p.tanggal, '')) tgl_awal,
               MAX(NULLIF(p.tanggal, '')) tgl_akhir
        FROM pemeriksaan p
        JOIN bidang b  ON b.id = p.bidang_id
        JOIN wilayah w ON w.id = b.wilayah_id
        """ + dasar_where + """
        GROUP BY p.petugas, w.id
        ORDER BY COUNT(*) DESC, w.nama_desa""", par).fetchall()

    status = kon.execute("""
        SELECT p.petugas AS nama, p.status_identifikasi, COUNT(*) bidang
        FROM pemeriksaan p
        """ + dasar_where + """
        GROUP BY p.petugas, p.status_identifikasi
        ORDER BY COUNT(*) DESC""", par).fetchall()

    # kelengkapan fisik berkas: buku tanah, surat ukur, dan warkah
    dokumen = kon.execute("""
        SELECT p.petugas AS nama,
               COALESCE(NULLIF(TRIM(p.bt_ada), ''), '') bt,
               COALESCE(NULLIF(TRIM(p.su_ada), ''), '') su,
               COALESCE(NULLIF(TRIM(p.warkah_ada), ''), '') wk,
               COUNT(*) bidang
        FROM pemeriksaan p
        """ + dasar_where + """
        GROUP BY p.petugas, bt, su, wk""", par).fetchall()

    tugas = kon.execute("""
        SELECT t.petugas AS nama,
               COUNT(DISTINCT t.wilayah_id) desa_tugas,
               COUNT(DISTINCT CASE WHEN t.status = 'Selesai Periksa'
                                   THEN t.wilayah_id END) desa_selesai,
               COUNT(b.id) bidang_tugas,
               SUM(CASE WHEN """ + SUDAH_PERIKSA + """ THEN 1 ELSE 0 END) periksa_tugas
        FROM penugasan t
        LEFT JOIN bidang b      ON b.wilayah_id = t.wilayah_id
        LEFT JOIN pemeriksaan p ON p.bidang_id = b.id
        WHERE NULLIF(TRIM(COALESCE(t.petugas, '')), '') IS NOT NULL
        GROUP BY t.petugas""").fetchall()

    terdaftar = {r["nama"]: r["aktif"] for r in kon.execute(
        "SELECT nama, aktif FROM petugas")}

    baris = {}

    def ambil(nama):
        return baris.setdefault(nama, {
            "nama": nama, "diperiksa": 0, "desa": 0, "kecamatan": 0,
            "tgl_awal": None, "tgl_akhir": None, "hari": 0, "tanpa_tanggal": 0,
            "desa_tugas": 0, "desa_selesai": 0, "bidang_tugas": 0,
            "periksa_tugas": 0, "daftar_desa": [], "status": [],
            "dokumen": {j: {} for j in JENIS_BERKAS}, "bt_su_lengkap": 0,
            "terdaftar": nama in terdaftar, "aktif": terdaftar.get(nama, 0),
        })

    # petugas aktif selalu muncul walau belum memeriksa apa pun
    for nama, aktif in terdaftar.items():
        if aktif:
            ambil(nama)
    for r in kerja:
        ambil(r["nama"]).update(
            {k: r[k] for k in ("diperiksa", "desa", "kecamatan", "tgl_awal",
                               "tgl_akhir", "hari", "tanpa_tanggal")})
    for r in tugas:
        ambil(r["nama"]).update(
            {k: (r[k] or 0) for k in ("desa_tugas", "desa_selesai",
                                      "bidang_tugas", "periksa_tugas")})
    for r in rinci:
        ambil(r["nama"])["daftar_desa"].append(dict(r))
    for r in status:
        ambil(r["nama"])["status"].append(dict(r))
    for r in dokumen:
        b = ambil(r["nama"])
        for jenis, nilai in zip(JENIS_BERKAS, (r["bt"], r["su"], r["wk"])):
            hitung = b["dokumen"][jenis]
            hitung[nilai] = hitung.get(nilai, 0) + r["bidang"]
        if r["bt"] == "Ada" and r["su"] == "Ada":
            b["bt_su_lengkap"] += r["bidang"]

    # nama desa bisa kembar (kode desa tidak selalu unik): tandai agar kode
    # desanya ikut ditampilkan supaya tidak terbaca sebagai desa yang sama
    for r in baris.values():
        jumlah_nama = {}
        for d in r["daftar_desa"]:
            jumlah_nama[d["nama_desa"]] = jumlah_nama.get(d["nama_desa"], 0) + 1
        for d in r["daftar_desa"]:
            d["kembar"] = jumlah_nama[d["nama_desa"]] > 1

    return sorted(baris.values(),
                  key=lambda r: (-r["diperiksa"], r["nama"].lower()))


async def monitoring(request: Request):
    dari, sampai, periode, par = saring_periode(request.query_params)
    kon = db.sambung()
    kec = kon.execute("""
        SELECT w.kelompok, w.nama_kecamatan,
               COUNT(DISTINCT w.id) desa,
               COUNT(b.id) bidang,
               SUM(CASE WHEN """ + SUDAH_PERIKSA + periode + """
                        THEN 1 ELSE 0 END) diperiksa,
               SUM(CASE WHEN s.bidang_id IS NOT NULL THEN 1 ELSE 0 END) berlokasi
        FROM wilayah w
        LEFT JOIN bidang b      ON b.wilayah_id = w.id
        LEFT JOIN pemeriksaan p ON p.bidang_id = b.id
        LEFT JOIN penyimpanan s ON s.bidang_id = b.id
        GROUP BY w.kelompok, w.nama_kecamatan
        ORDER BY w.kelompok, w.nama_kecamatan""", par).fetchall()
    ptg = rekap_petugas(kon, periode, par)
    # bidang yang sudah diperiksa tetapi tidak tercatat siapa pemeriksanya
    tanpa_petugas = kon.execute(
        "SELECT COUNT(*) FROM pemeriksaan p WHERE " + SUDAH_PERIKSA + periode +
        " AND NULLIF(TRIM(COALESCE(p.petugas, '')), '') IS NULL", par).fetchone()[0]
    # tanggal periksa paling awal & akhir di basis data, sebagai batas isian
    batas = kon.execute(
        "SELECT MIN(NULLIF(tanggal, '')) awal, MAX(NULLIF(tanggal, '')) akhir "
        "FROM pemeriksaan").fetchone()
    kon.close()
    return templates.TemplateResponse(request, "monitoring.html", konteks(
        request, kec=kec, ptg=ptg, tanpa_petugas=tanpa_petugas,
        dari=dari or "", sampai=sampai or "",
        batas_awal=batas["awal"] or "", batas_akhir=batas["akhir"] or "",
        teks_periode=laporan.teks_periode(dari, sampai)))


async def laporan_pdf(request: Request):
    """Unduh laporan pemeriksaan dalam bentuk PDF, per petugas."""
    qp = request.query_params
    dari, sampai, periode, par = saring_periode(qp)
    nama = (qp.get("petugas") or "").strip()
    kon = db.sambung()
    daftar = rekap_petugas(kon, periode, par)
    kon.close()
    if nama:
        daftar = [r for r in daftar if r["nama"] == nama]
        if not daftar:
            return tolak(request, "Petugas %s tidak ada dalam rekap." % nama)
    else:
        # laporan gabungan: petugas tanpa pemeriksaan tidak perlu ikut dicetak
        daftar = [r for r in daftar if r["diperiksa"]] or daftar

    isi = laporan.buat_pdf(daftar, dari, sampai,
                           dicetak_oleh=petugas_aktif(request),
                           dicetak_pada=sekarang())
    berkas = "Laporan-Pemeriksaan-%s-%s-sd-%s.pdf" % (
        re.sub(r"[^A-Za-z0-9]+", "-", nama).strip("-") if nama else "Semua-Petugas",
        dari or "awal", sampai or hari_ini())
    return Response(isi, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="%s"' % berkas})


async def monitoring_desa(request: Request):
    qp = request.query_params
    syarat, par = [], []
    if qp.get("kecamatan"):
        syarat.append("w.nama_kecamatan = ?")
        par.append(qp["kecamatan"])
    if qp.get("petugas") == "-":
        syarat.append("t.petugas IS NULL")
    elif qp.get("petugas"):
        syarat.append("t.petugas = ?")
        par.append(qp["petugas"])
    where = (" WHERE " + " AND ".join(syarat)) if syarat else ""
    kon = db.sambung()
    baris = kon.execute("""
        SELECT w.id, w.kelompok, w.kode_kec, w.nama_kecamatan, w.kode_desa, w.nama_desa,
               COUNT(b.id) bidang,
               SUM(CASE WHEN p.status_identifikasi IS NOT NULL
                        AND p.status_identifikasi <> 'Belum Diperiksa' THEN 1 ELSE 0 END) diperiksa,
               t.petugas, t.tanggal_mulai, t.target_selesai, t.tanggal_selesai,
               t.status, t.kendala, t.catatan
        FROM wilayah w
        LEFT JOIN bidang b      ON b.wilayah_id = w.id
        LEFT JOIN pemeriksaan p ON p.bidang_id = b.id
        LEFT JOIN penugasan t   ON t.wilayah_id = w.id""" + where + """
        GROUP BY w.id ORDER BY w.kelompok, w.nama_kecamatan, w.nama_desa""", par).fetchall()
    kecamatan = kon.execute(
        "SELECT DISTINCT nama_kecamatan FROM wilayah ORDER BY nama_kecamatan").fetchall()
    daftar_petugas = kon.execute(
        "SELECT nama FROM petugas WHERE aktif=1 ORDER BY nama").fetchall()
    kon.close()
    return templates.TemplateResponse(request, "monitoring_desa.html", konteks(
        request, baris=baris, kecamatan=kecamatan, daftar_petugas=daftar_petugas, qp=qp))


async def simpan_penugasan(request: Request):
    if not is_admin(request):
        return tolak(request, "Penugasan desa hanya bisa diatur oleh Admin.")
    wid = int(request.path_params["wilayah_id"])
    form = await request.form()
    kon = db.sambung()
    kon.execute(
        "INSERT INTO penugasan (wilayah_id, petugas, tanggal_mulai, target_selesai, "
        "tanggal_selesai, status, kendala, catatan) VALUES (?,?,?,?,?,?,?,?) "
        "ON CONFLICT (wilayah_id) DO UPDATE SET petugas=excluded.petugas, "
        "tanggal_mulai=excluded.tanggal_mulai, target_selesai=excluded.target_selesai, "
        "tanggal_selesai=excluded.tanggal_selesai, status=excluded.status, "
        "kendala=excluded.kendala, catatan=excluded.catatan",
        (wid, isi(form, "petugas"), isi(form, "tanggal_mulai"), isi(form, "target_selesai"),
         isi(form, "tanggal_selesai"), isi(form, "status"), isi(form, "kendala"),
         isi(form, "catatan")))
    tulis_log(kon, petugas_aktif(request), "Penugasan desa", None, isi(form, "petugas"))
    kon.commit()
    kon.close()
    return RedirectResponse(form.get("kembali_ke") or "/monitoring/desa", status_code=303)


# ------------------------------------------------------------------ rekap desa
# urutan kolom KW pada tabel rekap; kolom terakhir menampung KW yang kosong
KOLOM_KW = ["KW1", "KW2", "KW3", "KW4", "KW5", "KW6"]

SQL_REKAP = """
SELECT w.id, w.kelompok, w.kode_kec, w.nama_kecamatan, w.kode_desa, w.nama_desa,
       COUNT(b.id) bidang,
       SUM(CASE WHEN b.kw = 'KW1' THEN 1 ELSE 0 END) kw1,
       SUM(CASE WHEN b.kw = 'KW2' THEN 1 ELSE 0 END) kw2,
       SUM(CASE WHEN b.kw = 'KW3' THEN 1 ELSE 0 END) kw3,
       SUM(CASE WHEN b.kw = 'KW4' THEN 1 ELSE 0 END) kw4,
       SUM(CASE WHEN b.kw = 'KW5' THEN 1 ELSE 0 END) kw5,
       SUM(CASE WHEN b.kw = 'KW6' THEN 1 ELSE 0 END) kw6,
       SUM(CASE WHEN b.id IS NOT NULL AND NULLIF(TRIM(COALESCE(b.kw, '')), '') IS NULL
                THEN 1 ELSE 0 END) kw0,
       k.jumlah AS kkp, k.catatan AS catatan_kkp
FROM wilayah w
LEFT JOIN bidang b    ON b.wilayah_id = w.id
LEFT JOIN rekap_kkp k ON k.wilayah_id = w.id
"""

KUNCI_ANGKA = ("bidang", "kw1", "kw2", "kw3", "kw4", "kw5", "kw6", "kw0")

# jumlah bidang satu desa, dipakai saringan agar cocok dengan kolom Bidang
HITUNG_BIDANG = "(SELECT COUNT(*) FROM bidang b2 WHERE b2.wilayah_id = w.id)"


def saring_rekap(qp):
    """Potongan WHERE untuk halaman rekap dari query string."""
    syarat, par = [], []
    for kolom, kunci in (("w.kelompok", "kelompok"), ("w.kode_kec", "kode_kec"),
                         ("w.nama_kecamatan", "kecamatan")):
        nilai = (qp.get(kunci) or "").strip()
        if nilai:
            syarat.append("%s = ?" % kolom)
            par.append(nilai)
    beda = (qp.get("beda") or "").strip()
    if beda == "beda":
        syarat.append("k.jumlah IS NOT NULL AND k.jumlah <> " + HITUNG_BIDANG)
    elif beda == "cocok":
        syarat.append("k.jumlah IS NOT NULL AND k.jumlah = " + HITUNG_BIDANG)
    elif beda == "belum":
        syarat.append("k.jumlah IS NULL")
    elif beda == "kosong":
        syarat.append(HITUNG_BIDANG + " = 0")
    return (" WHERE " + " AND ".join(syarat)) if syarat else "", par


def kumpulkan_rekap(kon, qp):
    """Baris rekap desa dikelompokkan per kecamatan, lengkap dengan subtotalnya."""
    where, par = saring_rekap(qp)
    baris = kon.execute(
        SQL_REKAP + where + " GROUP BY w.id "
        "ORDER BY w.kelompok, w.kode_kec, w.nama_kecamatan, w.kode_desa, w.nama_desa",
        par).fetchall()

    grup = []
    total = {k: 0 for k in KUNCI_ANGKA}
    total.update({"kkp": 0, "desa": 0, "terisi": 0, "beda": 0, "belum": 0, "kosong": 0})
    for r in baris:
        d = dict(r)
        d["selisih"] = (d["bidang"] - d["kkp"]) if d["kkp"] is not None else None
        kunci = (d["kelompok"], d["kode_kec"], d["nama_kecamatan"])
        if not grup or grup[-1]["kunci"] != kunci:
            awal = {k: 0 for k in KUNCI_ANGKA}
            awal.update({"kunci": kunci, "kelompok": d["kelompok"],
                         "kode_kec": d["kode_kec"], "nama": d["nama_kecamatan"],
                         "desa": [], "jumlah_desa": 0, "kkp": 0, "ada_kkp": False})
            grup.append(awal)
        g = grup[-1]
        g["desa"].append(d)
        g["jumlah_desa"] += 1
        total["desa"] += 1
        for k in KUNCI_ANGKA:
            g[k] += d[k]
            total[k] += d[k]
        if not d["bidang"]:
            total["kosong"] += 1
        if d["kkp"] is None:
            total["belum"] += 1
        else:
            g["kkp"] += d["kkp"]
            g["ada_kkp"] = True
            total["kkp"] += d["kkp"]
            total["terisi"] += 1
            if d["selisih"]:
                total["beda"] += 1
    for g in grup:
        g["selisih"] = (g["bidang"] - g["kkp"]) if g["ada_kkp"] else None
    total["selisih"] = (total["bidang"] - total["kkp"]) if total["terisi"] else None
    total["kecamatan"] = len(grup)
    return grup, total


async def rekap(request: Request):
    """Rekap jumlah bidang per desa per kecamatan, untuk dicocokkan dengan KKP."""
    kon = db.sambung()
    grup, total = kumpulkan_rekap(kon, request.query_params)
    daftar_kec = kon.execute(
        "SELECT kelompok, kode_kec, nama_kecamatan, COUNT(*) desa FROM wilayah "
        "GROUP BY kelompok, kode_kec, nama_kecamatan "
        "ORDER BY kelompok, kode_kec, nama_kecamatan").fetchall()
    # angka seluruh basis data, tetap ditampilkan walau tabel sedang disaring
    semua = kon.execute(
        "SELECT (SELECT COUNT(*) FROM bidang) bidang, "
        "(SELECT COUNT(*) FROM wilayah) desa, "
        "(SELECT COUNT(*) FROM rekap_kkp WHERE jumlah IS NOT NULL) terisi, "
        "(SELECT COALESCE(SUM(jumlah), 0) FROM rekap_kkp) kkp").fetchone()
    kon.close()
    # query string dirakit di sini, bukan di templat: penyaring urlencode Jinja
    # tidak mengenali QueryParams dan akan membacanya sebagai daftar kunci saja
    kueri = str(request.url.query)
    return templates.TemplateResponse(request, "rekap.html", konteks(
        request, grup=grup, total=total, daftar_kec=daftar_kec, semua=semua,
        kolom_kw=KOLOM_KW, qp=request.query_params, kueri=kueri,
        tautan=request.url.path + (("?" + kueri) if kueri else "")))


def sel_csv(v):
    """Satu sel CSV; pemisah titik koma supaya langsung rapi di Excel."""
    t = "" if v is None else str(v)
    if any(c in t for c in ';"\r\n'):
        return '"' + t.replace('"', '""') + '"'
    return t


JUDUL_CSV = ["Kelompok", "Kode_Kecamatan", "Kecamatan", "Kode_Desa", "Desa",
             "Bidang_Terinput", "KW1", "KW2", "KW3", "KW4", "KW5", "KW6",
             "Tanpa_KW", "Jumlah_KKP", "Selisih", "Catatan"]


async def rekap_csv(request: Request):
    """Unduh rekap sebagai CSV agar bisa disandingkan dengan tarikan KKP di Excel."""
    kon = db.sambung()
    grup, total = kumpulkan_rekap(kon, request.query_params)
    kon.close()

    angka = ("bidang", "kw1", "kw2", "kw3", "kw4", "kw5", "kw6", "kw0")
    larik = [";".join(JUDUL_CSV)]
    for g in grup:
        for d in g["desa"]:
            larik.append(";".join(sel_csv(v) for v in
                                  [d["kelompok"], d["kode_kec"], d["nama_kecamatan"],
                                   d["kode_desa"], d["nama_desa"]]
                                  + [d[k] for k in angka]
                                  + [d["kkp"], d["selisih"], d["catatan_kkp"]]))
        larik.append(";".join(sel_csv(v) for v in
                              [g["kelompok"], g["kode_kec"], "JUMLAH " + g["nama"], "", ""]
                              + [g[k] for k in angka]
                              + [g["kkp"] if g["ada_kkp"] else None, g["selisih"], ""]))
    larik.append(";".join(sel_csv(v) for v in
                          ["", "", "JUMLAH SELURUHNYA", "", ""]
                          + [total[k] for k in angka]
                          + [total["kkp"] if total["terisi"] else None,
                             total["selisih"], ""]))

    nama = "rekap_bidang_%s.csv" % hari_ini()
    return Response("﻿" + "\r\n".join(larik) + "\r\n",
                    media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % nama})


async def simpan_kkp(request: Request):
    """Simpan angka pembanding KKP yang diketik di halaman rekap."""
    if not is_admin(request):
        return tolak(request, "Angka pembanding KKP hanya bisa diubah oleh Admin.")
    form = await request.form()
    kon = db.sambung()
    diisi, dihapus = 0, 0
    for kunci in form:
        if not kunci.startswith("kkp_"):
            continue
        try:
            wid = int(kunci[4:])
        except ValueError:
            continue
        nilai = isi(form, kunci)
        if nilai is None:
            dihapus += kon.execute("DELETE FROM rekap_kkp WHERE wilayah_id = ?",
                                   (wid,)).rowcount
            continue
        try:
            jumlah = int(float(nilai.replace(".", "").replace(",", ".")))
        except ValueError:
            continue
        kon.execute(
            "INSERT INTO rekap_kkp (wilayah_id, jumlah, catatan, diubah_oleh, "
            "diubah_pada) VALUES (?,?,?,?,?) ON CONFLICT (wilayah_id) DO UPDATE SET "
            "jumlah=excluded.jumlah, catatan=excluded.catatan, "
            "diubah_oleh=excluded.diubah_oleh, diubah_pada=excluded.diubah_pada",
            (wid, jumlah, isi(form, "catatan_%d" % wid), petugas_aktif(request),
             sekarang()))
        diisi += 1
    if diisi or dihapus:
        tulis_log(kon, petugas_aktif(request), "Isi angka pembanding KKP", None,
                  "%d desa diisi, %d dikosongkan" % (diisi, dihapus))
    kon.commit()
    kon.close()
    return RedirectResponse(form.get("kembali_ke") or "/rekap", status_code=303)


# ------------------------------------------------------------------ impor data
MAKS_BERKAS = 400


def ringkas_impor():
    """Angka besar isi basis data untuk kepala halaman impor."""
    kon = db.sambung()
    r = kon.execute(
        "SELECT (SELECT COUNT(*) FROM bidang) bidang, "
        "(SELECT COUNT(*) FROM wilayah) desa, "
        "(SELECT COUNT(DISTINCT wilayah_id) FROM bidang) desa_terisi").fetchone()
    kon.close()
    return r


async def halaman_impor(request: Request):
    """Borang unggah berkas data bidang (format folder per_desa)."""
    if not is_admin(request):
        return tolak(request, "Impor data hanya bisa dilakukan oleh Admin.")
    return templates.TemplateResponse(request, "impor.html", konteks(
        request, ringkas=ringkas_impor(), mode_pilihan=impor.MODE, hasil=None,
        terpilih={"mode": "perbarui", "buat_desa": False, "arsip": True}))


async def jalankan_impor(request: Request):
    if not is_admin(request):
        return tolak(request, "Impor data hanya bisa dilakukan oleh Admin.")

    try:
        form = await request.form(max_files=MAKS_BERKAS + 10, max_fields=50)
    except MultiPartException:
        return templates.TemplateResponse(request, "impor.html", konteks(
            request, ringkas=ringkas_impor(), mode_pilihan=impor.MODE, hasil=None,
            galat="Unggahan tidak terbaca. Kirim paling banyak %d berkas sekali "
                  "jalan." % MAKS_BERKAS,
            terpilih={"mode": "perbarui", "buat_desa": False, "arsip": True}),
            status_code=400)
    mode = form.get("mode") if form.get("mode") in impor.MODE else "perbarui"
    buat_desa = form.get("buat_desa") == "1"
    arsip = form.get("arsip") == "1"
    simpan = form.get("aksi") == "simpan"

    berkas, galat = [], None
    for item in form.getlist("berkas"):
        if not isinstance(item, UploadFile) or not item.filename:
            continue
        berkas.append((item.filename, await item.read()))
        await item.close()
    if len(berkas) > MAKS_BERKAS:
        galat = "Maksimal %d berkas sekali unggah, yang dipilih %d." % (
            MAKS_BERKAS, len(berkas))
    elif not berkas:
        galat = "Belum ada berkas yang dipilih."

    hasil = None
    if not galat:
        try:
            hasil = impor.jalankan(berkas, mode=mode, buat_desa=buat_desa,
                                   simpan=simpan, arsip=arsip)
        except Exception as e:                                  # noqa: BLE001
            galat = "Impor dihentikan, tidak ada perubahan yang disimpan: %s" % e

    if hasil and simpan:
        t = hasil["total"]
        kon = db.sambung()
        tulis_log(kon, petugas_aktif(request), "Impor data bidang", None,
                  "%d berkas, %d desa, mode %s: %d baru, %d diperbarui, %d dibuang"
                  % (t["berkas"], t["desa"], mode, t["baru"], t["diperbarui"],
                     t["dibuang"]))
        kon.commit()
        kon.close()

    return templates.TemplateResponse(request, "impor.html", konteks(
        request, ringkas=ringkas_impor(), mode_pilihan=impor.MODE, hasil=hasil,
        galat=galat, terpilih={"mode": mode, "buat_desa": buat_desa, "arsip": arsip}))


# ------------------------------------------------------------------- residu
# Residu PTSL: sertipikat yang sudah terbit tetapi belum diserahkan ke pemohon.
# Satu baris residu menempel satu-lawan-satu ke satu bidang lewat bidang_id.

SQL_RESIDU = """
SELECT r.*, w.nama_desa, w.nama_kecamatan, w.kode_desa,
       b.surat_ukur, b.nib, b.pemilik_akhir, b.luas AS luas_bidang,
       s.ruang, s.lemari, s.rak, s.box
FROM residu r
LEFT JOIN wilayah w     ON w.id = r.wilayah_id
LEFT JOIN bidang b      ON b.id = r.bidang_id
LEFT JOIN penyimpanan s ON s.bidang_id = r.bidang_id
"""

# kolom kerja: hanya ini yang boleh diubah petugas, sisanya milik hasil impor
KOLOM_KERJA = ["status", "tindak_lanjut", "petugas", "tanggal_serah", "penerima",
               "catatan", "catatan_kode"]


def daftar_catatan(kon, semua=False):
    """Catatan baku, terurut kelompok lalu urut; hanya yang aktif kecuali diminta."""
    return kon.execute(
        "SELECT kode, kelompok, teks, urut, aktif FROM catatan_baku"
        + ("" if semua else " WHERE aktif = 1")
        + " ORDER BY urut, kode").fetchall()


def kelompokkan_catatan(baris):
    """Ubah daftar catatan baku jadi [(kelompok, [baris, ...]), ...].

    Kelompok "Umum" ditaruh paling akhir karena isinya berlaku untuk tindak
    lanjut apa pun, sedangkan kelompok lain menempel pada satu tindak lanjut.
    """
    grup = {}
    for c in baris:
        grup.setdefault(c["kelompok"], []).append(c)
    return sorted(grup.items(), key=lambda g: (g[0] == "Umum", g[0]))


def kode_catatan(kon, form):
    """Kode catatan baku yang dicentang, dirapikan jadi "LB1,PD2".

    Kode yang tidak dikenal dibuang supaya isi kolomnya tetap bisa dipakai
    sebagai saringan dan rekap.
    """
    sah = {c["kode"] for c in kon.execute("SELECT kode FROM catatan_baku")}
    dipilih = [k.strip() for k in form.getlist("catatan_kode") if k.strip() in sah]
    # urutan mengikuti daftar centang di borang, duplikat dibuang
    unik = list(dict.fromkeys(dipilih))
    return ",".join(unik) or None


def kode_tipologi(kon, form):
    """Kode tipologi yang dicentang, dirapikan jadi "T1.1,T2.2" (urutan tabel tipologi).

    Dipakai borang Opname Fisik Residu, yang boleh mencentang lebih dari satu
    kode sekaligus (mis. berkas yang sama bermasalah di T2.2 dan T3.3).
    """
    sah = [t["kode"] for t in kon.execute("SELECT kode FROM tipologi ORDER BY urut")]
    dipilih = {k.strip() for k in form.getlist("tipologi")}
    return ",".join(k for k in sah if k in dipilih) or None


# label tab untuk baris residu yang kolom tahunnya kosong (NULL)
TANPA_TAHUN = "(tanpa tahun)"


def syarat_tipologi(kode):
    """Potongan WHERE untuk satu kode tipologi atau satu kelompok tipologi.

    Tipologi disimpan sebagai daftar kode dipisah koma, mis. "T1.1,T2.2";
    koma pembungkus dipakai agar T1.1 tidak ikut cocok dengan T1.10. Kode
    tanpa titik (mis. "T2") juga mencakup seluruh anak kelompoknya (T2.1 ..
    T2.4), dipakai oleh tautan di halaman rekap tipologi.
    """
    if "." in kode:
        return "(',' || r.tipologi || ',') LIKE ?", ["%," + kode + ",%"]
    return ("((',' || r.tipologi || ',') LIKE ? OR (',' || r.tipologi) LIKE ?)",
            ["%," + kode + ",%", "%," + kode + ".%"])


def syarat_cari(teks):
    """Potongan WHERE pencarian Daftar Residu dari satu kotak isian.

    Angka saja: nomor berkas (nol di depan diabaikan, termasuk bentuk
    "275/2023") ATAU digit akhir nomor hak -- petugas biasanya hanya hafal
    1-5 digit terakhir, mis. "308" untuk 30.05.16.02.1.00308. Selain itu: nama
    pemegang hak (tiap kata harus ada, urutannya bebas), nomor hak lengkap,
    atau nomor berkas yang memuat teks itu.
    """
    t = " ".join(teks.split())
    if t.isdigit():
        n = t.lstrip("0") or "0"
        s = ["LTRIM(TRIM(r.nomor_berkas), '0') = ?", "TRIM(r.nomor_berkas) LIKE ?",
             "LTRIM(TRIM(r.nomor_hak), '0') = ?", "LTRIM(TRIM(r.nomor_hak_asli), '0') = ?"]
        p = [n, n + "/%", n, n]
        if len(n) <= 5:
            s += ["TRIM(r.nomor_hak) LIKE ?", "TRIM(r.nomor_hak_asli) LIKE ?"]
            p += ["%." + n.zfill(5)] * 2
        return "(" + " OR ".join(s) + ")", p
    kata = t.split(" ")
    s = ["(" + " AND ".join(["r.nama_pemegang LIKE ?"] * len(kata)) + ")",
         "r.nomor_hak LIKE ?", "r.nomor_hak_asli LIKE ?", "r.nomor_berkas LIKE ?"]
    return "(" + " OR ".join(s) + ")", ["%" + k + "%" for k in kata] + ["%" + t + "%"] * 3


def filter_residu(qp, kecuali=()):
    """Susun potongan WHERE + parameter untuk daftar residu.

    ``kecuali`` berisi nama saringan yang dilewati; dipakai untuk menghitung
    jumlah per tahun tanpa ikut terpotong oleh tahun yang sedang dipilih.

    Daftar Residu (beserta unduhannya) hanya memuat hasil Opname Fisik
    Residu -- data paling mutakhir. Baris lama hasil impor tetap tersimpan,
    hanya tidak ditampilkan di sini.
    """
    syarat, par = ["r.sumber = ?"], [SUMBER_OPNAME]
    cari = (qp.get("cari") or "").strip() if "cari" not in kecuali else ""
    if cari:
        s_c, p_c = syarat_cari(cari)
        syarat.append(s_c)
        par += p_c
    # bawaannya hanya residu aktif: baris yang berkasnya tidak ditemukan
    # disisihkan (bukan dihapus) dan hanya tampil bila diminta
    tampil = (qp.get("tampil") or "").strip() if "tampil" not in kecuali else "semua"
    if tampil == "tidak_ditemukan":
        syarat.append("r.tidak_ditemukan = 1")
    elif tampil != "semua":
        syarat.append("r.tidak_ditemukan = 0")
    q = (qp.get("q") or "").strip() if "q" not in kecuali else ""
    if q:
        pola = "%" + q + "%"
        # tahun ikut dicari supaya mengetik "2021" di kotak kata kunci langsung
        # menyaring tahun anggarannya, bukan cuma nomor berkas yang memuat 2021
        syarat.append("(r.tahun LIKE ? OR r.nomor_hak LIKE ? OR r.nomor_hak_asli LIKE ? "
                      "OR r.nama_pemegang LIKE ? OR r.nomor_berkas LIKE ? "
                      "OR r.no_seri_blanko LIKE ?)")
        par += [pola] * 6
    # pencarian cepat seperti aplikasi kementerian: nomor berkas + tahun.
    # Nomor berkas dicocokkan persis (bukan "memuat"), dengan spasi dan nol di
    # depan diabaikan, karena nomor yang sama bisa dipakai lagi di tahun lain;
    # tahunnya dipilih lewat saringan tahun di bawah.
    berkas = (qp.get("berkas") or "").strip() if "berkas" not in kecuali else ""
    if berkas:
        if berkas.lstrip("0"):
            syarat.append("LTRIM(TRIM(r.nomor_berkas), '0') = ?")
            par.append(berkas.lstrip("0"))
        else:
            syarat.append("TRIM(r.nomor_berkas) = ?")
            par.append(berkas)
    th = (qp.get("tahun") or "").strip() if "tahun" not in kecuali else ""
    if th == TANPA_TAHUN:
        # tab "(tanpa tahun)" hanyalah label untuk baris yang tahunnya kosong
        syarat.append("r.tahun IS NULL")
    elif th:
        syarat.append("r.tahun = ?")
        par.append(th)
    for kolom, kunci in (("w.nama_kecamatan", "kecamatan"),
                         ("r.wilayah_id", "desa"), ("r.status", "status"),
                         ("r.petugas", "petugas")):
        nilai = (qp.get(kunci) or "").strip() if kunci not in kecuali else ""
        if nilai:
            syarat.append("%s = ?" % kolom)
            par.append(nilai)

    # saringan Tim Wilayah: semua kecamatan wilayah itu sekaligus, dicocokkan
    # tanpa spasi/tanda baca seperti kunci_kec (BONEPANTAI = Bone Pantai)
    wl = (qp.get("wilayah") or "").strip() if "wilayah" not in kecuali else ""
    if wl in auth.WILAYAH_TIM:
        kunci = [kunci_kec(k) for k in auth.WILAYAH_TIM[wl]]
        syarat.append(
            "UPPER(REPLACE(REPLACE(REPLACE(COALESCE(NULLIF(TRIM(w.nama_kecamatan), ''), "
            "r.kecamatan_teks, ''), ' ', ''), '-', ''), '.', '')) IN (%s)"
            % ",".join("?" * len(kunci)))
        par += kunci

    t = (qp.get("tipologi") or "").strip() if "tipologi" not in kecuali else ""
    if t:
        s_t, p_t = syarat_tipologi(t)
        syarat.append(s_t)
        par += p_t
    elif (qp.get("tipologi_kosong") or "") == "1":
        syarat.append("NULLIF(TRIM(COALESCE(r.tipologi, '')), '') IS NULL")

    ct = (qp.get("catatan") or "").strip() if "catatan" not in kecuali else ""
    if ct:
        # sama seperti tipologi: kode disimpan dipisah koma, mis. "LB1,PD2"
        syarat.append("(',' || r.catatan_kode || ',') LIKE ?")
        par.append("%," + ct + ",%")

    serah = (qp.get("serah") or "").strip() if "serah" not in kecuali else ""
    if serah == "belum":
        syarat.append("r.sudah_diserahkan = 0")
    elif serah == "sudah":
        syarat.append("r.sudah_diserahkan = 1")

    bl = (qp.get("blanko") or "").strip() if "blanko" not in kecuali else ""
    if bl == "belum":
        syarat.append("r.blanko_ada IS NULL")
    elif bl:
        syarat.append("r.blanko_ada = ?")
        par.append(bl)

    cocok = (qp.get("cocok") or "").strip() if "cocok" not in kecuali else ""
    if cocok == "cocok":
        syarat.append("r.bidang_id IS NOT NULL")
    elif cocok == "belum":
        syarat.append("r.bidang_id IS NULL")

    where = (" WHERE " + " AND ".join(syarat)) if syarat else ""
    return where, par


def angka_residu(kon, where="", par=()):
    """Angka besar untuk kepala halaman residu."""
    return kon.execute(
        "SELECT COUNT(*) jumlah, "
        "SUM(CASE WHEN r.sudah_diserahkan = 1 THEN 1 ELSE 0 END) diserahkan, "
        "SUM(CASE WHEN r.bidang_id IS NOT NULL THEN 1 ELSE 0 END) cocok, "
        "SUM(CASE WHEN r.status IS NOT NULL AND r.status <> 'Belum Ditindaklanjuti' "
        "         THEN 1 ELSE 0 END) ditindaklanjuti, "
        "SUM(CASE WHEN r.blanko_ada = 'Ada' THEN 1 ELSE 0 END) blanko_ada, "
        "SUM(CASE WHEN r.blanko_ada IS NULL THEN 1 ELSE 0 END) blanko_belum "
        "FROM residu r LEFT JOIN wilayah w ON w.id = r.wilayah_id" + where,
        list(par)).fetchone()


def rekap_tahun(kon, qp):
    """Jumlah residu per tahun anggaran, mengikuti saringan selain tahun.

    Tahun dihitung tanpa memperhatikan tahun yang sedang dipilih supaya tab
    tahun tetap menampilkan angka seluruh tahun.
    """
    where, par = filter_residu(qp, kecuali=("tahun",))
    return kon.execute(
        "SELECT COALESCE(r.tahun, ?) tahun, COUNT(*) jumlah, "
        "SUM(CASE WHEN r.sudah_diserahkan = 1 THEN 1 ELSE 0 END) diserahkan, "
        "SUM(CASE WHEN r.bidang_id IS NOT NULL THEN 1 ELSE 0 END) cocok "
        "FROM residu r LEFT JOIN wilayah w ON w.id = r.wilayah_id" + where
        + " GROUP BY r.tahun ORDER BY r.tahun", [TANPA_TAHUN] + par).fetchall()


async def residu(request: Request):
    qp = request.query_params
    try:
        hal = max(1, int(qp.get("hal", 1)))
    except ValueError:
        hal = 1
    where, par = filter_residu(qp)

    kon = db.sambung()
    ringkas = angka_residu(kon, where, par)
    jumlah = ringkas["jumlah"]
    baris = kon.execute(
        SQL_RESIDU + where + " ORDER BY r.tahun, w.nama_kecamatan, w.nama_desa, "
        "r.nomor_hak LIMIT ? OFFSET ?", par + [PER_HAL, (hal - 1) * PER_HAL]).fetchall()

    per_tahun = rekap_tahun(kon, qp)
    # jumlah tiap pilihan "Tampilkan", mengikuti saringan lain yang aktif
    w_semua, p_semua = filter_residu(qp, kecuali=("tampil",))
    per_tampil = kon.execute(
        "SELECT COALESCE(SUM(r.tidak_ditemukan = 0), 0) aktif, "
        "COALESCE(SUM(r.tidak_ditemukan = 1), 0) tidak_ditemukan, COUNT(*) semua "
        "FROM residu r LEFT JOIN wilayah w ON w.id = r.wilayah_id" + w_semua,
        p_semua).fetchone()
    # daftar isian tahun sengaja tidak ikut disaring, supaya tahun yang sedang
    # dipilih tetap ada di dalam kotaknya walau saringan lain mengosongkannya
    semua_tahun = kon.execute(
        "SELECT DISTINCT tahun FROM residu WHERE tahun IS NOT NULL AND sumber = ? "
        "ORDER BY tahun", (SUMBER_OPNAME,)).fetchall()
    kecamatan = kon.execute(
        "SELECT DISTINCT w.nama_kecamatan FROM residu r JOIN wilayah w "
        "ON w.id = r.wilayah_id WHERE r.sumber = ? ORDER BY w.nama_kecamatan",
        (SUMBER_OPNAME,)).fetchall()
    desa = [dict(r) for r in kon.execute(
        "SELECT DISTINCT w.id, w.nama_desa, w.nama_kecamatan FROM residu r "
        "JOIN wilayah w ON w.id = r.wilayah_id WHERE r.sumber = ? "
        "ORDER BY w.nama_kecamatan, w.nama_desa", (SUMBER_OPNAME,))]
    daftar_tipologi = kon.execute(
        "SELECT kode, kelompok, nama FROM tipologi ORDER BY urut").fetchall()
    # berapa baris memakai tiap kode tipologi, mengikuti saringan yang sedang aktif
    hitung_tipologi = {}
    # kelompok yang beranak (T1 = T1.1 .. T1.4) juga dihitung supaya bisa
    # dipilih utuh dari kotak saringan Tipologi
    kode_hitung = list(dict.fromkeys(
        [t["kelompok"] for t in daftar_tipologi if t["kelompok"] != t["kode"]]
        + [t["kode"] for t in daftar_tipologi]))
    for kode in kode_hitung:
        s_t, p_t = syarat_tipologi(kode)
        hitung_tipologi[kode] = kon.execute(
            "SELECT COUNT(*) FROM residu r LEFT JOIN wilayah w ON w.id = r.wilayah_id"
            + (where + " AND " if where else " WHERE ") + s_t, par + p_t
        ).fetchone()[0]
    daftar_petugas = kon.execute(
        "SELECT nama FROM petugas WHERE aktif = 1 ORDER BY nama").fetchall()
    catatan_aktif = daftar_catatan(kon)
    # peta kode -> teks dipakai baris tabel supaya catatan tercentang bisa
    # ditampilkan sebagai kalimat, bukan kodenya saja
    peta_catatan = {c["kode"]: c["teks"] for c in daftar_catatan(kon, semua=True)}
    kon.close()

    kec_terpilih = (qp.get("kecamatan") or "").strip()
    desa_tampil = [d for d in desa
                   if not kec_terpilih or d["nama_kecamatan"] == kec_terpilih]

    dasar = {k: v for k, v in qp.items() if k != "hal" and v}
    sisa = [(k, v) for k, v in qp.multi_items() if k != "tersimpan" and v]
    kembali_ke = "/residu" + (("?" + "&".join(
        "%s=%s" % (k, quote(v, safe="")) for k, v in sisa)) if sisa else "")

    return templates.TemplateResponse(request, "residu.html", konteks(
        request, baris=baris, jumlah=jumlah, ringkas=ringkas, hal=hal,
        per_hal=PER_HAL, halaman_akhir=max(1, (jumlah + PER_HAL - 1) // PER_HAL),
        per_tahun=per_tahun, semua_tahun=semua_tahun, per_tampil=per_tampil,
        tampil=(qp.get("tampil") or "").strip(),
        kecamatan=kecamatan, desa=desa, desa_tampil=desa_tampil,
        kec_terpilih=kec_terpilih, daftar_tipologi=daftar_tipologi,
        hitung_tipologi=hitung_tipologi, daftar_petugas=daftar_petugas,
        grup_catatan=kelompokkan_catatan(catatan_aktif),
        kode_aktif=[c["kode"] for c in catatan_aktif], peta_catatan=peta_catatan,
        qp=qp, dasar=dasar, kembali_ke=kembali_ke, hari_ini=hari_ini(),
        tersimpan=qp.get("tersimpan")))


# ------------------------------------------------ dashboard penyelesaian residu
NAMA_BULAN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
NAMA_BULAN_PANJANG = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus",
                      "September", "Oktober", "November", "Desember"]


def data_dasbor_residu(kon, periode):
    """Angka dashboard penyelesaian residu, hanya dari baris Opname Fisik.

    Residu aktif = baris opname yang berkasnya tidak ditandai "tidak
    ditemukan"; capaian = sudah diserahkan / residu aktif. ``periode`` adalah
    tahun kalender penyerahan (dari tanggal serah) untuk grafik bulanan.
    """
    dasar = (" FROM residu r LEFT JOIN wilayah w ON w.id = r.wilayah_id "
             "WHERE r.sumber = ? ")
    p = [SUMBER_OPNAME]
    aktif = dasar + "AND r.tidak_ditemukan = 0 "

    t = kon.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(r.sudah_diserahkan = 1), 0) serah, "
        "COALESCE(SUM(r.blanko_ada = 'Ada'), 0) blanko_ada, "
        "COALESCE(SUM(r.blanko_ada = 'Tidak Ada'), 0) blanko_tidak, "
        "COALESCE(SUM(r.blanko_ada IS NULL), 0) blanko_belum" + aktif, p).fetchone()
    tidak_ditemukan = kon.execute(
        "SELECT COUNT(*)" + dasar + "AND r.tidak_ditemukan = 1", p).fetchone()[0]

    per_tahun = [dict(x) for x in kon.execute(
        "SELECT r.tahun tahun, COUNT(*) n, COALESCE(SUM(r.sudah_diserahkan = 1), 0) serah"
        + aktif + "AND r.tahun IS NOT NULL GROUP BY r.tahun ORDER BY r.tahun", p)]

    bulan = {x["b"]: x["n"] for x in kon.execute(
        "SELECT CAST(substr(" + TGL_SERAH + ", 6, 2) AS INTEGER) b, COUNT(*) n" + aktif
        + "AND r.sudah_diserahkan = 1 AND substr(" + TGL_SERAH + ", 1, 4) = ? GROUP BY b",
        p + [periode])}
    per_bulan = [{"label": NAMA_BULAN[i], "n": bulan.get(i + 1, 0)} for i in range(12)]
    bulan_ini = kon.execute(
        "SELECT COUNT(*)" + aktif + "AND r.sudah_diserahkan = 1 AND substr("
        + TGL_SERAH + ", 1, 7) = ?", p + [hari_ini()[:7]]).fetchone()[0]

    kel_dari_kode = {x["kode"]: x["kelompok"] for x in kon.execute(
        "SELECT kode, kelompok FROM tipologi")}
    per_kel = {}
    for x in kon.execute("SELECT r.tipologi" + aktif + "AND r.sudah_diserahkan = 0", p):
        kels = {kel_dari_kode.get(k.strip(), k.strip().split(".")[0])
                for k in (x["tipologi"] or "").split(",") if k.strip()} or {"Tanpa tipologi"}
        for k in kels:
            per_kel[k] = per_kel.get(k, 0) + 1
    kelompok = sorted(per_kel.items(), key=lambda kv: impor_residu.urut_tipologi(kv[0]))

    desa = [dict(x) for x in kon.execute(
        "SELECT r.wilayah_id wid, COALESCE(w.nama_desa, r.desa_teks, '(tanpa desa)') desa, "
        "COALESCE(w.nama_kecamatan, r.kecamatan_teks, '') kec, COUNT(*) n"
        + aktif + "AND r.sudah_diserahkan = 0 GROUP BY 1, 2, 3 ORDER BY n DESC, 2 LIMIT 8", p)]
    petugas = [dict(x) for x in kon.execute(
        "SELECT " + PETUGAS_SERAH + " nama, COUNT(*) n" + aktif + "AND r.sudah_diserahkan = 1 "
        "AND substr(" + TGL_SERAH + ", 1, 4) = ? GROUP BY 1 ORDER BY n DESC, 1 LIMIT 5",
        p + [periode])]

    # progres per Tim Wilayah (SK Tim Penyelesaian Residu): dikelompokkan per
    # kecamatan dulu, lalu kecamatan dipetakan ke wilayahnya
    tim = {w: {"wilayah": w, "kecamatan": list(kec), "n": 0, "serah": 0, "proses": 0,
               "bulan_ini": 0, "rinci": []} for w, kec in auth.WILAYAH_TIM.items()}
    peta_kec = {kunci_kec(k): w for w, daftar in auth.WILAYAH_TIM.items() for k in daftar}
    luar = 0
    for x in kon.execute(
            "SELECT COALESCE(NULLIF(TRIM(w.nama_kecamatan), ''), r.kecamatan_teks, '') kec, "
            "COUNT(*) n, COALESCE(SUM(r.sudah_diserahkan = 1), 0) serah, "
            "COALESCE(SUM(r.sudah_diserahkan = 0 AND r.status IN "
            "('Dalam Proses', 'Siap Diserahkan')), 0) proses, "
            "COALESCE(SUM(r.sudah_diserahkan = 1 AND substr(" + TGL_SERAH + ", 1, 7) = ?), 0) "
            "bulan_ini" + aktif + "GROUP BY 1 ORDER BY 2 DESC", [hari_ini()[:7]] + p):
        w = peta_kec.get(kunci_kec(x["kec"]))
        if w is None:
            luar += x["n"]
            continue
        g = tim[w]
        for k in ("n", "serah", "proses", "bulan_ini"):
            g[k] += x[k]
        g["rinci"].append({"kec": x["kec"], "n": x["n"], "belum": x["n"] - x["serah"]})
    for g in tim.values():
        g["belum"] = g["n"] - g["serah"]
        g["capaian"] = round(g["serah"] * 100.0 / g["n"], 1) if g["n"] else 0.0

    n, serah = t["n"], t["serah"]
    return {
        "tim": list(tim.values()), "tim_luar": luar,
        "aktif": n, "serah": serah, "belum": n - serah, "tidak_ditemukan": tidak_ditemukan,
        "capaian": round(serah * 100.0 / n, 1) if n else 0.0,
        "blanko": {"ada": t["blanko_ada"], "tidak": t["blanko_tidak"], "belum": t["blanko_belum"]},
        "per_tahun": per_tahun, "per_bulan": per_bulan,
        "serah_periode": sum(b["n"] for b in per_bulan), "bulan_ini": bulan_ini,
        "kelompok": kelompok, "desa": desa, "petugas": petugas,
    }


async def residu_dasbor(request: Request):
    """Dashboard penyelesaian residu K1 PTSL (hasil Opname Fisik)."""
    kon = db.sambung()
    tahun_serah = [x[0] for x in kon.execute(
        "SELECT DISTINCT substr(" + TGL_SERAH + ", 1, 4) FROM residu r WHERE r.sumber = ? "
        "AND r.sudah_diserahkan = 1 AND " + TGL_SERAH + " IS NOT NULL ORDER BY 1 DESC",
        (SUMBER_OPNAME,))]
    sekarang_th = hari_ini()[:4]
    pilihan = sorted(set(tahun_serah) | {sekarang_th}, reverse=True)
    periode = request.query_params.get("periode") or sekarang_th
    if periode not in pilihan:
        periode = sekarang_th
    d = data_dasbor_residu(kon, periode)
    kon.close()
    return templates.TemplateResponse(request, "residu_dasbor.html", konteks(
        request, d=d, periode=periode, pilihan_periode=pilihan,
        bulan_sekarang=NAMA_BULAN_PANJANG[int(hari_ini()[5:7]) - 1]))


# ------------------------------------------------------------ residu ganda
# Satu sertipikat kadang tercatat di lebih dari satu baris residu: diketik dua
# kali di RESIDU PTSL.xlsx dengan nomor hak/berkas yang sedikit berbeda, atau
# ditandai dua kali dari katalog karena bidangnya sendiri kembar. Halaman ini
# mengelompokkan baris yang dicurigai kembar dan membiarkan Admin membuang
# yang berlebih. Baris yang dibuang disalin utuh ke residu_dihapus.

ALASAN_GANDA = {
    "hak": "Nomor hak sama",
    "berkas": "Tahun + nomor berkas sama",
    "pemegang": "Desa + pemegang + luas sama",
}


def nomor_hak_sah(nomor):
    """Nomor hak yang layak dipakai mencari kembaran.

    Nomor isian sementara seperti 30050200000000 (lima digit terakhir nol)
    dipakai banyak berkas berbeda, jadi tidak dianggap tanda kembar.
    """
    angka_saja = re.sub(r"[^0-9]", "", nomor or "")
    return len(angka_saja) >= 5 and not angka_saja.endswith("00000")


def ciri_ganda(r):
    """Daftar (jenis, kunci) yang membuat satu baris bisa kembar dengan lain."""
    ciri = []
    if nomor_hak_sah(r["nomor_hak"]):
        ciri.append(("hak", r["nomor_hak"].strip()))
    berkas = (r["nomor_berkas"] or "").strip().lstrip("0")
    if berkas and r["tahun"]:
        ciri.append(("berkas", "%s|%s" % (r["tahun"], berkas)))
    nama = " ".join((r["nama_pemegang"] or "").upper().split())
    desa = r["wilayah_id"] or (r["desa_teks"] or "").strip().upper()
    if nama and r["luas"] and desa:
        ciri.append(("pemegang", "%s|%s|%s" % (desa, nama, r["luas"])))
    return ciri


def bobot_kerja(r):
    """Seberapa banyak isian kerja petugas pada satu baris residu.

    Dipakai menyarankan baris mana yang dipertahankan: baris yang sudah
    tertaut ke bidang atau sudah diisi petugas sebaiknya tidak dibuang.
    """
    nilai = 0
    for k in ("tindak_lanjut", "petugas", "tanggal_serah", "penerima", "catatan",
              "catatan_kode", "blanko_ada", "tipologi", "no_seri_blanko"):
        nilai += 1 if r[k] else 0
    nilai += 1 if r["status"] and r["status"] != "Belum Ditindaklanjuti" else 0
    nilai += 2 if r["bidang_id"] else 0
    nilai += 2 if r["sudah_diserahkan"] else 0
    return nilai


def kelompok_ganda(kon):
    """Kelompok baris residu yang dicurigai kembar.

    Baris disatukan bila berbagi salah satu ciri (lihat ``ciri_ganda``);
    kaitannya menular, jadi A-B lewat nomor hak dan B-C lewat nomor berkas
    menjadi satu kelompok A-B-C. Kembaliannya daftar dict
    {"baris": [...], "alasan": [...], "jenis": [...], "saran": id baris yang
    disarankan tetap disimpan}.
    """
    baris = kon.execute(
        "SELECT r.*, w.nama_desa, w.nama_kecamatan FROM residu r "
        "LEFT JOIN wilayah w ON w.id = r.wilayah_id ORDER BY r.id").fetchall()
    induk = {r["id"]: r["id"] for r in baris}

    def akar(i):
        while induk[i] != i:
            induk[i] = induk[induk[i]]
            i = induk[i]
        return i

    pemilik, alasan = {}, {}
    for r in baris:
        for jenis, kunci in ciri_ganda(r):
            lain = pemilik.setdefault((jenis, kunci), r["id"])
            if lain != r["id"]:
                a, b = akar(lain), akar(r["id"])
                if a != b:
                    induk[b] = a
                alasan.setdefault(r["id"], set()).add(jenis)
                alasan.setdefault(lain, set()).add(jenis)

    grup = {}
    for r in baris:
        grup.setdefault(akar(r["id"]), []).append(r)
    hasil = []
    for anggota in grup.values():
        if len(anggota) < 2:
            continue
        jenis = set().union(*(alasan.get(r["id"], set()) for r in anggota))
        saran = max(anggota, key=lambda r: (bobot_kerja(r), -r["id"]))["id"]
        hasil.append({"baris": anggota, "saran": saran,
                      "alasan": [ALASAN_GANDA[j] for j in ALASAN_GANDA if j in jenis],
                      "jenis": sorted(jenis)})
    hasil.sort(key=lambda g: (g["baris"][0]["tahun"] or "~",
                              g["baris"][0]["nomor_hak"] or ""))
    return hasil


async def residu_ganda(request: Request):
    """Daftar kelompok residu kembar (khusus Admin)."""
    if not is_admin(request):
        return tolak(request)
    qp = request.query_params
    kon = db.sambung()
    grup = kelompok_ganda(kon)
    jenis = (qp.get("jenis") or "").strip()
    hitung_jenis = {j: sum(1 for g in grup if j in g["jenis"]) for j in ALASAN_GANDA}
    semua = len(grup)
    if jenis in ALASAN_GANDA:
        grup = [g for g in grup if jenis in g["jenis"]]
    riwayat = kon.execute(
        "SELECT residu_id, nomor_hak, data, alasan, dihapus_oleh, dihapus_pada "
        "FROM residu_dihapus ORDER BY id DESC LIMIT 50").fetchall()
    jumlah_dihapus = kon.execute("SELECT COUNT(*) FROM residu_dihapus").fetchone()[0]
    kon.close()
    riwayat = [dict(r, isi=json.loads(r["data"])) for r in riwayat]
    return templates.TemplateResponse(request, "residu_ganda.html", konteks(
        request, grup=grup, semua=semua, jenis=jenis, alasan_ganda=ALASAN_GANDA,
        hitung_jenis=hitung_jenis, riwayat=riwayat, jumlah_dihapus=jumlah_dihapus,
        galat=qp.get("galat"), dihapus=qp.get("dihapus")))


async def hapus_residu_ganda(request: Request):
    """Buang baris residu kembar yang dicentang Admin.

    Hanya baris yang memang masuk kelompok ganda yang boleh dibuang, dan dari
    setiap kelompok minimal satu baris harus tersisa, supaya halaman ini tidak
    bisa dipakai menghapus residu sembarangan. Isi baris disalin dulu ke
    residu_dihapus sebagai cadangan.
    """
    if not is_admin(request):
        return tolak(request)
    form = await request.form()
    pilih = {int(i) for i in form.getlist("hapus") if str(i).isdigit()}
    alasan = (form.get("alasan") or "").strip()[:300] or None
    jenis = form.get("jenis")
    kembali = "/residu/ganda?" + (("jenis=%s&" % jenis) if jenis in ALASAN_GANDA else "")
    if not pilih:
        return RedirectResponse(kembali + "galat=kosong", status_code=303)

    siapa = petugas_aktif(request)
    kon = db.sambung()
    try:
        anggota = {}
        for g in kelompok_ganda(kon):
            ids = {r["id"] for r in g["baris"]}
            for r in g["baris"]:
                anggota[r["id"]] = (ids, r)
        if any(i not in anggota for i in pilih):
            return RedirectResponse(kembali + "galat=bukan_ganda", status_code=303)
        if any(anggota[i][0] <= pilih for i in pilih):
            return RedirectResponse(kembali + "galat=habis", status_code=303)

        waktu = sekarang()
        for rid in sorted(pilih):
            r = anggota[rid][1]
            data = {k: r[k] for k in r.keys() if k not in ("nama_desa", "nama_kecamatan")}
            kon.execute(
                "INSERT INTO residu_dihapus (residu_id, kunci, nomor_hak, data, alasan, "
                "dihapus_oleh, dihapus_pada) VALUES (?,?,?,?,?,?,?)",
                (rid, r["kunci"], r["nomor_hak"], json.dumps(data, ensure_ascii=False),
                 alasan, siapa or None, waktu))
            kon.execute("DELETE FROM residu WHERE id = ?", (rid,))
            tulis_log(kon, siapa, "Hapus residu ganda", r["bidang_id"],
                      "%s (tahun %s, berkas %s, %s)%s" % (
                          r["nomor_hak"] or "-", r["tahun"] or "-",
                          r["nomor_berkas"] or "-", r["nama_pemegang"] or "-",
                          ("; " + alasan) if alasan else ""))
        kon.commit()
    except Exception:
        kon.rollback()
        raise
    finally:
        kon.close()
    return RedirectResponse(kembali + "dihapus=%d" % len(pilih), status_code=303)


# ---- gabung otomatis: berkas Opname yang tercatat lebih dari sekali
# Satu sertipikat (desa + tahun + nomor berkas + pemegang hak sama) kadang
# diinput beberapa kali saat Opname fisik K1, sering dengan tipologi berbeda.
# Baris yang paling lengkap dipertahankan; tipologinya diambil dari baris yang
# paling akhir diubah petugas; kolom kosong, kode catatan, dan catatan dilengkapi
# dari baris lain; bila salah satu baris sudah diserahkan, hasilnya sudah
# diserahkan. Baris lain disalin utuh ke residu_dihapus lalu dibuang, dan
# rujukan tindak lanjut (surat/jadwal) dipindahkan ke baris yang dipertahankan.
# Baris impor lama (RESIDU PTSL.xlsx) tidak disentuh.

KOLOM_LENGKAPI_GABUNG = [
    "bidang_id", "wilayah_id", "nomor_hak", "nomor_hak_asli", "jenis_hak", "jenis_hak_teks",
    "desa_teks", "kecamatan_teks", "no_seri_blanko", "luas", "keterangan", "blanko_ada",
    "blanko_petugas", "blanko_tanggal", "blanko_tempat", "blanko_diubah", "tindak_lanjut",
    "petugas", "tanggal_serah", "penerima"]


def _waktu_ubah(r):
    return r["diubah_pada"] or r["diimpor_pada"] or ""


def kunci_gabung(r):
    nb, th = (r["nomor_berkas"] or "").strip(), (r["tahun"] or "").strip()
    if "/" in nb:
        nb, _, th2 = nb.partition("/")
        th = th2.strip() or th
    nb = nb.strip().lstrip("0")
    nama = " ".join((r["nama_pemegang"] or "").upper().split())
    desa = r["wilayah_id"] or " ".join((r["desa_teks"] or "").upper().split())
    if not (nb and th and nama and desa):
        return None
    return (str(desa), th, nb, nama)


def hak_gabung_cocok(rs):
    """True bila nomor hak baris-baris sekelompok menunjuk hak yang sama.

    Nomor lengkap 30.05.04.11.1.00021 (14 digit: kode wilayah + jenis hak +
    nomor urut) dianggap sama dengan nomor pendek 21 / 00021 bila nomor
    urutnya sama. Dua nomor lengkap harus sama persis."""
    awalan, urut = set(), set()
    for r in rs:
        d = re.sub(r"\D", "", r["nomor_hak"] or "")
        if not d:
            continue
        if len(d) == 14:
            awalan.add(d[:9])
            urut.add(int(d[9:]))
        elif len(d) <= 5:
            urut.add(int(d))
        else:
            awalan.add(d)
            urut.add("x" + d)
    return len(awalan) <= 1 and len(urut) <= 1


def tipologi_gabung(urut):
    """Tipologi hasil gabungan dari baris yang terurut terbaru dahulu.

    Dipakai tipologi baris yang paling akhir diubah, kecuali bila isinya hanya
    kelompok umum (mis. "T1") sementara baris lain sudah mencatat rinciannya
    (mis. "T1.4"): yang lebih rinci dipakai supaya rinciannya tidak hilang."""
    isi = [r["tipologi"].strip() for r in urut if (r["tipologi"] or "").strip()]
    if not isi:
        return None
    kode = lambda t: [k for k in re.split(r"[,;\s]+", t.upper()) if k]
    terbaru = kode(isi[0])
    if all(re.fullmatch(r"T\d+", k) for k in terbaru):
        for t in isi[1:]:
            if any(k.startswith(u + ".") for k in kode(t) for u in terbaru):
                return t
    return isi[0]


def rencana_gabung(kon):
    """(rencana, perlu_cek): rencana = daftar kelompok yang aman digabung
    otomatis; perlu_cek = kelompok yang nomor haknya berbeda (dicek manual)."""
    baris = kon.execute(
        "SELECT r.*, w.nama_desa, w.nama_kecamatan FROM residu r "
        "LEFT JOIN wilayah w ON w.id = r.wilayah_id WHERE r.sumber = ? ORDER BY r.id",
        (SUMBER_OPNAME,)).fetchall()
    grup = {}
    for r in baris:
        k = kunci_gabung(r)
        if k:
            grup.setdefault(k, []).append(r)
    rencana, perlu_cek = [], []
    for rs in grup.values():
        if len(rs) < 2:
            continue
        if not hak_gabung_cocok(rs):
            perlu_cek.append({"baris": rs})
            continue
        urut = sorted(rs, key=lambda r: (_waktu_ubah(r), r["id"]), reverse=True)
        simpan = max(rs, key=lambda r: (not r["tidak_ditemukan"], bobot_kerja(r),
                                         _waktu_ubah(r), r["id"]))
        ubah = {}
        for k in KOLOM_LENGKAPI_GABUNG:
            if simpan[k] in (None, ""):
                v = next((r[k] for r in urut if r[k] not in (None, "")), None)
                if v not in (None, ""):
                    ubah[k] = v
        if len(re.sub(r"\D", "", simpan["nomor_hak"] or "")) != 14:
            lengkap = next((r["nomor_hak"] for r in urut
                            if len(re.sub(r"\D", "", r["nomor_hak"] or "")) == 14), None)
            if lengkap:
                ubah["nomor_hak"] = lengkap
        tip = tipologi_gabung(urut)
        if tip and tip != simpan["tipologi"]:
            ubah["tipologi"] = tip
        kode = []
        for r in [simpan] + urut:
            for c in (r["catatan_kode"] or "").split(","):
                c = c.strip()
                if c and c not in kode:
                    kode.append(c)
        if ",".join(kode) != (simpan["catatan_kode"] or "") and kode:
            ubah["catatan_kode"] = ",".join(kode)
        baris_cat = []
        for r in [simpan] + urut:
            for c in (r["catatan"] or "").splitlines():
                c = c.strip()
                if c and c not in baris_cat:
                    baris_cat.append(c)
        if baris_cat and "\n".join(baris_cat) != (simpan["catatan"] or "").strip():
            ubah["catatan"] = "\n".join(baris_cat)
        serah = [r for r in urut if r["sudah_diserahkan"]]
        if serah and not simpan["sudah_diserahkan"]:
            s = serah[0]
            ubah.update(sudah_diserahkan=1, status="Sudah Diserahkan")
            for k in ("tanggal_serah", "penerima", "petugas"):
                if s[k]:
                    ubah[k] = s[k]
        elif not serah and (not simpan["status"] or simpan["status"] == "Belum Ditindaklanjuti"):
            st = next((r["status"] for r in urut
                       if r["status"] and r["status"] != "Belum Ditindaklanjuti"), None)
            if st:
                ubah["status"] = st
        rencana.append({
            "baris": sorted(rs, key=lambda r: r["id"]), "simpan": simpan,
            "buang": [r for r in rs if r["id"] != simpan["id"]], "ubah": ubah,
            "tipologi": ubah.get("tipologi", simpan["tipologi"]),
            "serah": bool(ubah.get("sudah_diserahkan", simpan["sudah_diserahkan"])),
            "tip_beda": len({(r["tipologi"] or "").replace(" ", "") for r in rs}) > 1})
    kunci_urut = lambda g: (g["baris"][0]["nama_kecamatan"] or "", g["baris"][0]["nama_desa"] or "",
                            g["baris"][0]["tahun"] or "", g["baris"][0]["nomor_berkas"] or "")
    rencana.sort(key=kunci_urut)
    perlu_cek.sort(key=kunci_urut)
    return rencana, perlu_cek


def jalankan_gabung(kon, rencana, siapa):
    """Gabungkan semua kelompok; kembalikan jumlah baris yang dibuang."""
    waktu = sekarang()
    n = 0
    for g in rencana:
        sid = g["simpan"]["id"]
        for r in g["buang"]:
            data = {k: r[k] for k in r.keys() if k not in ("nama_desa", "nama_kecamatan")}
            kon.execute(
                "INSERT INTO residu_dihapus (residu_id, kunci, nomor_hak, data, alasan, "
                "dihapus_oleh, dihapus_pada) VALUES (?,?,?,?,?,?,?)",
                (r["id"], r["kunci"], r["nomor_hak"], json.dumps(data, ensure_ascii=False),
                 "Gabung otomatis ke residu #%d (berkas ganda Opname)" % sid, siapa or None,
                 waktu))
            for tabel in ("tl_berkas", "tl_jadwal_berkas"):
                kon.execute("UPDATE OR IGNORE %s SET residu_id = ? WHERE residu_id = ?" % tabel,
                            (sid, r["id"]))
                kon.execute("DELETE FROM %s WHERE residu_id = ?" % tabel, (r["id"],))
            kon.execute("DELETE FROM residu WHERE id = ?", (r["id"],))
            n += 1
        if g["ubah"]:
            ubah = dict(g["ubah"], diubah_oleh=siapa or None, diubah_pada=waktu)
            kon.execute("UPDATE residu SET %s WHERE id = ?" % ", ".join("%s = ?" % k for k in ubah),
                        list(ubah.values()) + [sid])
        s = g["simpan"]
        tulis_log(kon, siapa, "Gabung residu ganda", g["ubah"].get("bidang_id", s["bidang_id"]),
                  "%s/%s %s: pertahankan #%d, buang %s; tipologi %s%s" % (
                      s["nomor_berkas"] or "-", s["tahun"] or "-", s["nama_pemegang"] or "-", sid,
                      ", ".join("#%d" % r["id"] for r in g["buang"]), g["tipologi"] or "-",
                      ", sudah diserahkan" if g["serah"] else ""))
    return n


async def gabung_residu_ganda(request: Request):
    """Pratinjau (GET) dan jalankan (POST) penggabungan otomatis berkas Opname ganda."""
    if not is_admin(request):
        return tolak(request)
    kon = db.sambung()
    rencana, perlu_cek = rencana_gabung(kon)
    if request.method == "POST":
        form = await request.form()
        harap = str(form.get("jumlah") or "")
        if harap != str(len(rencana)):
            kon.close()
            return RedirectResponse("/residu/ganda/gabung?galat=berubah", status_code=303)
        siapa = petugas_aktif(request)
        try:
            n = jalankan_gabung(kon, rencana, siapa)
            kon.commit()
        except Exception:
            kon.rollback()
            raise
        finally:
            kon.close()
        return RedirectResponse("/residu/ganda/gabung?selesai=%d&berkas=%d" % (n, len(rencana)),
                                status_code=303)
    kon.close()
    qp = request.query_params
    return templates.TemplateResponse(request, "residu_ganda_gabung.html", konteks(
        request, rencana=rencana, perlu_cek=perlu_cek,
        jumlah_buang=sum(len(g["buang"]) for g in rencana),
        jumlah_baris=sum(len(g["baris"]) for g in rencana),
        tip_beda=sum(1 for g in rencana if g["tip_beda"]),
        serah=sum(1 for g in rencana if g["serah"] and any(not r["sudah_diserahkan"] for r in g["baris"])),
        galat=qp.get("galat"), selesai=qp.get("selesai"), berkas=qp.get("berkas")))


# kolom hasil impor yang boleh dilengkapi petugas selama masih kosong; urutan
# ini juga urutan tombol "+ ..." di dialog Ubah
KOLOM_LENGKAPI = ["tahun", "nomor_berkas", "no_seri_blanko", "tipologi", "keterangan"]
# kolom yang selalu tampil di dialog Ubah dan boleh dikoreksi kapan saja,
# walau sudah terisi dari impor atau dari katalog
KOLOM_POKOK = ["nama_pemegang", "luas"]


def baca_luas(teks):
    """Luas m² dari isian borang ("1.250" -> 1250); None bila kosong."""
    t = (teks or "").strip().replace(".", "").replace(" ", "")
    if not t:
        return None
    if not t.isdigit() or not 0 < int(t) < 10_000_000:
        raise ValueError("Luas harus bilangan bulat meter persegi, mis. 250")
    return int(t)


def ubah_pokok(kon, rid, form, admin=False):
    """Perubahan nama pemegang, luas & tipologi (dan tahun, khusus admin) dari
    dialog Ubah. Tipologi yang sudah terisi hanya boleh dipindah pada baris
    hasil Opname; baris impor lama tetap terkunci.

    Isian kosong dianggap "tidak diubah" supaya nilai lama tidak terhapus
    tanpa sengaja. Tahun yang sudah terisi hanya boleh dikoreksi admin, mis.
    bila tahun hasil impor tidak sesuai matriks Pusat/surat.
    Kembaliannya ({kolom: nilai baru}, {kolom: nilai lama}).
    """
    if not any(k in form for k in KOLOM_POKOK):      # borang lain: tidak disentuh
        return {}, {}
    r = kon.execute("SELECT nama_pemegang, luas, tahun, tipologi, sumber "
                    "FROM residu WHERE id = ?",
                    (rid,)).fetchone()
    baru = {}
    th = (form.get("tahun_koreksi") or "").strip()
    if admin and th and th != (r["tahun"] or ""):
        if not re.fullmatch(r"\d{4}", th) or not 1960 <= int(th) <= date.today().year + 1:
            raise ValueError("Tahun harus 4 angka, mis. 2021")
        baru["tahun"] = th
    nama = (form.get("nama_pemegang") or "").strip()[:200]
    if nama and nama != (r["nama_pemegang"] or ""):
        baru["nama_pemegang"] = nama
    luas = baca_luas(form.get("luas"))
    if luas is not None and luas != r["luas"]:
        baru["luas"] = luas
    if (form.get("isian_tipologi") == "1" and r["sumber"] == SUMBER_OPNAME
            and (r["tipologi"] or "").strip()):
        sah = [t["kode"] for t in kon.execute("SELECT kode FROM tipologi ORDER BY urut")]
        dipilih = {k.strip() for k in form.getlist("tipologi_koreksi")} & set(sah)
        lama = {k.strip() for k in r["tipologi"].split(",")} & set(sah)
        if dipilih != lama:
            if not dipilih:
                raise ValueError("Tipologi belum dicentang. Pilih minimal satu.")
            baru["tipologi"] = ",".join(k for k in sah if k in dipilih)
    return baru, {k: r[k] for k in baru}


def isian_kosong(kon, rid, form):
    """Kolom hasil impor yang boleh diisi petugas untuk satu baris residu.

    Hanya berlaku bila kolomnya masih kosong - umumnya baris yang ditandai dari
    katalog, yang tidak membawa tahun, nomor berkas, seri blanko, tipologi dan
    sebagainya. Nilai hasil impor tidak pernah ditimpa dari sini.
    Kembaliannya {kolom: nilai} yang sah.
    """
    r = kon.execute("SELECT %s FROM residu WHERE id = ?" % ", ".join(KOLOM_LENGKAPI),
                    (rid,)).fetchone()
    ubah = {}
    if r is None:
        return ubah

    def kosong(k):
        return r[k] is None or not str(r[k]).strip()

    th = (form.get("tahun") or "").strip()
    if kosong("tahun") and th:
        if not re.fullmatch(r"\d{4}", th) or not 1960 <= int(th) <= date.today().year + 1:
            raise ValueError("Tahun harus 4 angka, mis. 2021")
        ubah["tahun"] = th
    for k, batas in (("nomor_berkas", 100), ("no_seri_blanko", 50),
                     ("keterangan", 500)):
        v = (form.get(k) or "").strip()[:batas]
        if kosong(k) and v:
            ubah[k] = v
    if kosong("tipologi"):
        # kode yang tidak dikenal dibuang, urutannya mengikuti tabel tipologi
        sah = [t["kode"] for t in kon.execute(
            "SELECT kode FROM tipologi ORDER BY urut")]
        dipilih = {k.strip() for k in form.getlist("tipologi")}
        kode = [k for k in sah if k in dipilih]
        if kode:
            ubah["tipologi"] = ",".join(kode)
    return ubah


def ubah_tidak_ditemukan(kon, rid, form, siapa):
    """Perubahan tanda "berkas tidak ditemukan" dari borang Ubah.

    Kembaliannya ({kolom: nilai}, teks log atau None). Siapa & kapan hanya
    dicatat saat tanda dipasang, supaya menyunting alasannya belakangan tidak
    menggeser jejak petugas yang pertama kali memeriksa.
    """
    if form.get("isian_tidak_ditemukan") != "1":     # borang lain: tidak disentuh
        return {}, None
    r = kon.execute("SELECT tidak_ditemukan, tidak_ditemukan_alasan FROM residu "
                    "WHERE id = ?", (rid,)).fetchone()
    pasang = form.get("tidak_ditemukan") == "1"
    alasan = (form.get("tidak_ditemukan_alasan") or "").strip()[:500] or None
    if pasang and not r["tidak_ditemukan"]:
        return ({"tidak_ditemukan": 1, "tidak_ditemukan_alasan": alasan,
                 "tidak_ditemukan_oleh": siapa or None,
                 "tidak_ditemukan_pada": sekarang()},
                "Tandai berkas tidak ditemukan")
    if pasang:
        if alasan == r["tidak_ditemukan_alasan"]:
            return {}, None
        return {"tidak_ditemukan_alasan": alasan}, "Ubah alasan berkas tidak ditemukan"
    if r["tidak_ditemukan"]:
        return ({"tidak_ditemukan": 0, "tidak_ditemukan_alasan": None,
                 "tidak_ditemukan_oleh": None, "tidak_ditemukan_pada": None},
                "Batalkan tanda berkas tidak ditemukan")
    return {}, None


def minta_json(request: Request) -> bool:
    """True bila borangnya dikirim lewat fetch, bukan pengiriman halaman biasa.

    Dipakai supaya menyimpan satu baris residu tidak perlu memuat ulang seluruh
    halaman. Bila JavaScript-nya mati, borangnya terkirim seperti biasa dan
    jawabannya tetap berupa pengalihan halaman.
    """
    return request.headers.get("x-requested-with") == "XMLHttpRequest"


def ringkas_baris(kon, rid, kembali_ke=""):
    """Keadaan satu baris residu sesudah disimpan, untuk jawaban fetch.

    ``kembali_ke`` berisi saringan yang sedang dipakai halaman; angka besar di
    kepala halaman dihitung ulang mengikutinya supaya ikut bergerak tanpa
    memuat ulang halaman.
    """
    r = kon.execute(SQL_RESIDU + " WHERE r.id = ?", (rid,)).fetchone()
    peta = {c["kode"]: c["teks"] for c in daftar_catatan(kon, semua=True)}
    sel = templates.get_template("bagian_status_residu.html").render(
        r=r, peta_catatan=peta)
    where, par = filter_residu(QueryParams(urlsplit(kembali_ke).query))
    ringkas = angka_residu(kon, where, par)
    # baris yang baru ditandai bisa jadi tidak lagi masuk saringan halaman
    # (mis. ditandai berkas tidak ditemukan saat melihat residu aktif)
    masuk = kon.execute(
        "SELECT 1 FROM residu r LEFT JOIN wilayah w ON w.id = r.wilayah_id"
        + (where + " AND " if where else " WHERE ") + "r.id = ?",
        list(par) + [rid]).fetchone() is not None
    return {
        "ok": True,
        "id": rid,
        "masuk_saringan": masuk,
        "sel_status": sel.strip(),
        "diubah": ("%s oleh %s" % (r["diubah_pada"], r["diubah_oleh"] or "-")
                   if r["diubah_pada"] else "belum pernah"),
        "petugas": r["petugas"] or "",
        "lengkapi": {k: ("" if r[k] is None else str(r[k]))
                     for k in KOLOM_LENGKAPI + KOLOM_POKOK},
        "ringkas": {
            "jumlah": ringkas["jumlah"],
            "diserahkan": ringkas["diserahkan"] or 0,
            "cocok": ringkas["cocok"] or 0,
            "ditindaklanjuti": ringkas["ditindaklanjuti"] or 0,
            "blanko_ada": ringkas["blanko_ada"] or 0,
            "blanko_belum": ringkas["blanko_belum"] or 0,
        },
    }


def cek_tanggal_serah(serah, teks):
    """Tanggal serah yang sah (YYYY-MM-DD), atau ValueError.

    Wajib diisi bila sertipikat dicentang sudah diserahkan, karena laporan
    penyerahan per periode berpatokan pada tanggal ini; tanpa tanggal,
    penyerahannya tidak pernah terhitung di periode mana pun.
    """
    teks = (teks or "").strip()
    if not teks:
        if serah:
            raise ValueError("Tanggal serah wajib diisi bila sertipikat "
                             "sudah diserahkan.")
        return None
    try:
        return date.fromisoformat(teks).isoformat()
    except ValueError:
        raise ValueError("Tanggal serah tidak valid: %s" % teks)


async def simpan_residu(request: Request):
    """Simpan kolom kerja satu baris residu; kolom hasil impor tidak disentuh."""
    rid = int(request.path_params["residu_id"])
    form = await request.form()
    siapa = petugas_aktif(request)

    nilai = [isi(form, k) for k in KOLOM_KERJA]
    # petugas hanya boleh mencatat atas namanya sendiri; admin bebas memilih
    if not is_admin(request):
        nilai[KOLOM_KERJA.index("petugas")] = siapa or None
    serah = 1 if form.get("sudah_diserahkan") == "1" else 0

    kon = db.sambung()
    # catatan tercentang dikirim sebagai daftar kode, bukan satu kotak teks
    nilai[KOLOM_KERJA.index("catatan_kode")] = kode_catatan(kon, form)
    ada = kon.execute("SELECT nomor_hak FROM residu WHERE id = ?", (rid,)).fetchone()
    if ada is None:
        kon.close()
        if minta_json(request):
            return JSONResponse({"ok": False, "pesan": "Data residu tidak ditemukan"},
                                status_code=404)
        return Response("Data residu tidak ditemukan", status_code=404)
    if not boleh_kec(request, kec_residu(kon, rid)):
        kon.close()
        if minta_json(request):
            return JSONResponse({"ok": False, "pesan": pesan_luar_wilayah(request)},
                                status_code=403)
        return tolak(request, pesan_luar_wilayah(request))
    try:
        nilai[KOLOM_KERJA.index("tanggal_serah")] = cek_tanggal_serah(
            serah, nilai[KOLOM_KERJA.index("tanggal_serah")])
        lengkapi = isian_kosong(kon, rid, form)
        pokok, pokok_lama = ubah_pokok(kon, rid, form, is_admin(request))
    except ValueError as galat:
        kon.close()
        if minta_json(request):
            return JSONResponse({"ok": False, "pesan": str(galat)}, status_code=400)
        return Response(str(galat), status_code=400)
    tanda, log_tanda = ubah_tidak_ditemukan(kon, rid, form, siapa)
    tambahan = {**lengkapi, **pokok, **tanda}
    kon.execute(
        "UPDATE residu SET %s, sudah_diserahkan = ?, diubah_oleh = ?, "
        "diubah_pada = ? WHERE id = ?"
        % ", ".join("%s = ?" % k for k in KOLOM_KERJA + list(tambahan)),
        nilai + list(tambahan.values()) + [serah, siapa or None, sekarang(), rid])
    tulis_log(kon, siapa, "Simpan residu", None,
              "%s: %s" % (ada["nomor_hak"] or "-", isi(form, "status") or "-"))
    if pokok:
        tulis_log(kon, siapa, "Koreksi data pokok residu", None,
                  "%s: %s" % (ada["nomor_hak"] or "-", ", ".join(
                      "%s: %s -> %s" % (k, pokok_lama[k] if pokok_lama[k] is not None else "-", v)
                      for k, v in pokok.items())))
    if lengkapi:
        tulis_log(kon, siapa, "Lengkapi data residu", None,
                  "%s: %s" % (ada["nomor_hak"] or "-", ", ".join(
                      "%s=%s" % kv for kv in lengkapi.items())))
    if log_tanda:
        tulis_log(kon, siapa, log_tanda, None, "%s: %s" % (
            ada["nomor_hak"] or "-", tanda.get("tidak_ditemukan_alasan") or "-"))
    kon.commit()

    tujuan = form.get("kembali_ke") or "/residu"
    if minta_json(request):
        jawab = ringkas_baris(kon, rid, tujuan)
        kon.close()
        return JSONResponse(jawab)
    kon.close()
    pisah = "&" if "?" in tujuan else "?"
    return RedirectResponse("%s%stersimpan=1" % (tujuan, pisah), status_code=303)


async def centang_blanko(request: Request):
    """Simpan centang blanko massal dari halaman residu.

    Sama seperti centang BT/SU di katalog: hanya baris yang benar-benar diubah
    petugas yang dikirim, sehingga baris lain tidak ikut tertimpa. Ini semata
    mencatat kondisi yang ada - blanko fisiknya ketemu atau tidak - dan tidak
    dicocokkan dengan nomor seri blanko di berkas.
    """
    form = await request.form()
    siapa = petugas_aktif(request)

    diubah = [i for i in form.getlist("ubah") if i.isdigit()]
    if not diubah:
        return RedirectResponse(form.get("kembali_ke") or "/residu", status_code=303)

    # petugas hanya boleh mencatat atas namanya sendiri; admin bebas memilih
    petugas_pilihan = isi(form, "petugas") if is_admin(request) else siapa
    tanggal = isi(form, "tanggal") or hari_ini()
    tempat = isi(form, "tempat")

    kon = db.sambung()
    n = 0
    for rid in diubah:
        # akun wilayah: baris di luar wilayahnya dilewati
        if not boleh_kec(request, kec_residu(kon, int(rid))):
            continue
        ada = "Ada" if form.get("blanko_" + rid) == "1" else "Tidak Ada"
        cur = kon.execute(
            "UPDATE residu SET blanko_ada = ?, blanko_petugas = ?, "
            "blanko_tanggal = ?, blanko_tempat = COALESCE(?, blanko_tempat), "
            "blanko_diubah = ? WHERE id = ?",
            (ada, petugas_pilihan, tanggal, tempat, sekarang(), int(rid)))
        n += cur.rowcount

    tulis_log(kon, siapa, "Centang blanko residu", None, "%d baris" % n)
    kon.commit()
    kon.close()

    tujuan = form.get("kembali_ke") or "/residu"
    pisah = "&" if "?" in tujuan else "?"
    return RedirectResponse("%s%stercentang=%d" % (tujuan, pisah, n), status_code=303)


# --------------------------------------------- rekap pengecekan blanko residu
# Bagian residu yang dipakai berulang oleh rekap: baris residu beserta nama
# wilayahnya, nama petugas pencentang, dan tanggal centangnya. blanko_ada hanya
# terisi lewat tombol centang di halaman Residu, jadi "tidak kosong" berarti
# blankonya memang sudah pernah dicek petugas.
DARI_BLANKO = " FROM residu r LEFT JOIN wilayah w ON w.id = r.wilayah_id"
SUDAH_DICEK = "NULLIF(TRIM(COALESCE(r.blanko_ada, '')), '') IS NOT NULL"
PETUGAS_BLANKO = "COALESCE(NULLIF(TRIM(r.blanko_petugas), ''), '(tanpa petugas)')"
TANGGAL_BLANKO = "COALESCE(NULLIF(r.blanko_tanggal, ''), '(tanpa tanggal)')"
KEC_BLANKO = ("COALESCE(NULLIF(TRIM(w.nama_kecamatan), ''), "
              "NULLIF(TRIM(r.kecamatan_teks), ''), '(tanpa kecamatan)')")
DESA_BLANKO = ("COALESCE(NULLIF(TRIM(w.nama_desa), ''), "
               "NULLIF(TRIM(r.desa_teks), ''), '(tanpa desa)')")


def saring_blanko(qp):
    """Susun saringan halaman rekap pengecekan blanko.

    Dipisah dua supaya progres per desa punya penyebut yang benar: ``umum``
    hanya menyaring tahun dan wilayah sehingga berlaku untuk seluruh baris
    residu di desa itu, sedangkan ``cek`` menambahkan syarat blankonya sudah
    dicek berikut batas tanggal, petugas, dan hasil pengecekannya.
    """
    def tgl(kunci):
        v = (qp.get(kunci) or "").strip()
        try:
            return date.fromisoformat(v).isoformat()
        except ValueError:
            return None

    dari, sampai = tgl("dari"), tgl("sampai")
    if dari and sampai and dari > sampai:          # terbalik, tukar saja
        dari, sampai = sampai, dari

    umum, par_umum = [], []
    for kolom, kunci in (("r.tahun", "tahun"), ("w.nama_kecamatan", "kecamatan"),
                         ("r.wilayah_id", "desa")):
        nilai = (qp.get(kunci) or "").strip()
        if nilai:
            umum.append("%s = ?" % kolom)
            par_umum.append(nilai)

    cek, par_cek = [SUDAH_DICEK], []
    if dari:
        cek.append("NULLIF(r.blanko_tanggal, '') >= ?")
        par_cek.append(dari)
    if sampai:
        cek.append("NULLIF(r.blanko_tanggal, '') <= ?")
        par_cek.append(sampai)
    nama = (qp.get("petugas") or "").strip()
    if nama:
        cek.append(PETUGAS_BLANKO + " = ?")
        par_cek.append(nama)
    hasil = (qp.get("hasil") or "").strip()
    if hasil:
        cek.append("r.blanko_ada = ?")
        par_cek.append(hasil)

    return {
        "dari": dari or "", "sampai": sampai or "", "petugas": nama, "hasil": hasil,
        "where_umum": (" WHERE " + " AND ".join(umum)) if umum else "",
        "par_umum": par_umum,
        "where_cek": " WHERE " + " AND ".join(umum + cek),
        "par_cek": par_umum + par_cek,
    }


def rincian_blanko(kon, s):
    """Satu baris per tanggal + petugas + desa; inti rekap hariannya.

    Dipakai bersama oleh halaman rekap dan unduhan CSV-nya supaya angka di
    layar dan di berkas selalu sama.
    """
    return kon.execute(
        "SELECT " + TANGGAL_BLANKO + " tanggal, " + PETUGAS_BLANKO + " nama, "
        + KEC_BLANKO + " kecamatan, " + DESA_BLANKO + " desa, r.wilayah_id, "
        "COUNT(*) dicek, "
        "SUM(r.blanko_ada = 'Ada') ada, "
        "SUM(r.blanko_ada <> 'Ada') tidak_ada, "
        "GROUP_CONCAT(DISTINCT NULLIF(TRIM(r.blanko_tempat), '')) tempat"
        + DARI_BLANKO + s["where_cek"] +
        " GROUP BY tanggal, nama, kecamatan, desa "
        "ORDER BY tanggal DESC, nama, kecamatan, desa", s["par_cek"]).fetchall()


async def rekap_blanko(request: Request):
    """Rekap harian pengecekan blanko, per petugas dan per desa/kecamatan."""
    qp = request.query_params
    s = saring_blanko(qp)
    where, par = s["where_cek"], s["par_cek"]

    kon = db.sambung()
    ringkas = kon.execute(
        "SELECT COUNT(*) dicek, "
        "SUM(r.blanko_ada = 'Ada') ada, "
        "SUM(r.blanko_ada <> 'Ada') tidak_ada, "
        "COUNT(DISTINCT NULLIF(r.blanko_tanggal, '')) hari, "
        "COUNT(DISTINCT " + PETUGAS_BLANKO + ") petugas, "
        "COUNT(DISTINCT " + DESA_BLANKO + ") desa, "
        "COUNT(DISTINCT " + KEC_BLANKO + ") kecamatan, "
        "SUM(NULLIF(r.blanko_tanggal, '') IS NULL) tanpa_tanggal"
        + DARI_BLANKO + where, par).fetchone()

    # seluruh baris residu di tahun/wilayah yang sedang dipilih, sebagai
    # pembanding: berapa yang sama sekali belum pernah dicek blankonya
    lingkup = kon.execute(
        "SELECT COUNT(*) jumlah, SUM(NOT (" + SUDAH_DICEK + ")) belum"
        + DARI_BLANKO + s["where_umum"], s["par_umum"]).fetchone()

    per_petugas = kon.execute(
        "SELECT " + PETUGAS_BLANKO + " nama, COUNT(*) dicek, "
        "SUM(r.blanko_ada = 'Ada') ada, "
        "SUM(r.blanko_ada <> 'Ada') tidak_ada, "
        "COUNT(DISTINCT NULLIF(r.blanko_tanggal, '')) hari, "
        "COUNT(DISTINCT " + DESA_BLANKO + ") desa, "
        "COUNT(DISTINCT " + KEC_BLANKO + ") kecamatan, "
        "MIN(NULLIF(r.blanko_tanggal, '')) tgl_awal, "
        "MAX(NULLIF(r.blanko_tanggal, '')) tgl_akhir"
        + DARI_BLANKO + where + " GROUP BY nama ORDER BY dicek DESC, nama",
        par).fetchall()

    harian = kon.execute(
        "SELECT " + TANGGAL_BLANKO + " tanggal, " + PETUGAS_BLANKO + " nama, "
        "COUNT(*) dicek, "
        "SUM(r.blanko_ada = 'Ada') ada, "
        "SUM(r.blanko_ada <> 'Ada') tidak_ada, "
        "COUNT(DISTINCT " + DESA_BLANKO + ") desa, "
        "GROUP_CONCAT(DISTINCT " + DESA_BLANKO + ") daftar_desa, "
        "GROUP_CONCAT(DISTINCT " + KEC_BLANKO + ") daftar_kecamatan"
        + DARI_BLANKO + where + " GROUP BY tanggal, nama "
        "ORDER BY tanggal DESC, dicek DESC, nama", par).fetchall()

    # jumlah per hari saja, dipakai sebagai baris pembuka tiap tanggal
    per_hari = {x["tanggal"]: x for x in kon.execute(
        "SELECT " + TANGGAL_BLANKO + " tanggal, COUNT(*) dicek, "
        "SUM(r.blanko_ada = 'Ada') ada, "
        "SUM(r.blanko_ada <> 'Ada') tidak_ada, "
        "COUNT(DISTINCT " + PETUGAS_BLANKO + ") petugas, "
        "COUNT(DISTINCT " + DESA_BLANKO + ") desa"
        + DARI_BLANKO + where + " GROUP BY tanggal", par)}

    per_desa = [dict(x) for x in kon.execute(
        "SELECT " + KEC_BLANKO + " kecamatan, " + DESA_BLANKO + " desa, "
        "COUNT(*) dicek, "
        "SUM(r.blanko_ada = 'Ada') ada, "
        "SUM(r.blanko_ada <> 'Ada') tidak_ada, "
        "COUNT(DISTINCT NULLIF(r.blanko_tanggal, '')) hari, "
        "MIN(NULLIF(r.blanko_tanggal, '')) tgl_awal, "
        "MAX(NULLIF(r.blanko_tanggal, '')) tgl_akhir, "
        "GROUP_CONCAT(DISTINCT " + PETUGAS_BLANKO + ") daftar_petugas"
        + DARI_BLANKO + where + " GROUP BY kecamatan, desa "
        "ORDER BY kecamatan, desa", par)]

    # penyebut progres per desa sengaja tidak ikut disaring tanggal/petugas:
    # yang ditanya "berapa isi desa ini seluruhnya", bukan "berapa hari itu"
    seluruh = {}
    for t in kon.execute(
            "SELECT " + KEC_BLANKO + " kecamatan, " + DESA_BLANKO + " desa, "
            "COUNT(*) jumlah, SUM(NOT (" + SUDAH_DICEK + ")) belum"
            + DARI_BLANKO + s["where_umum"] + " GROUP BY kecamatan, desa",
            s["par_umum"]):
        seluruh[(t["kecamatan"], t["desa"])] = t
    for d in per_desa:
        t = seluruh.get((d["kecamatan"], d["desa"]))
        d["total"] = t["jumlah"] if t else d["dicek"]
        d["belum"] = (t["belum"] or 0) if t else 0

    rincian = rincian_blanko(kon, s)

    # isian saringan; petugas diambil dari yang benar-benar pernah mencentang
    batas = kon.execute(
        "SELECT MIN(NULLIF(blanko_tanggal, '')) awal, "
        "MAX(NULLIF(blanko_tanggal, '')) akhir FROM residu").fetchone()
    daftar_petugas = [x[0] for x in kon.execute(
        "SELECT DISTINCT " + PETUGAS_BLANKO + " FROM residu r WHERE "
        + SUDAH_DICEK + " ORDER BY 1")]
    semua_tahun = kon.execute(
        "SELECT DISTINCT tahun FROM residu WHERE tahun IS NOT NULL "
        "ORDER BY tahun").fetchall()
    kecamatan = kon.execute(
        "SELECT DISTINCT w.nama_kecamatan FROM residu r JOIN wilayah w "
        "ON w.id = r.wilayah_id ORDER BY w.nama_kecamatan").fetchall()
    desa = [dict(x) for x in kon.execute(
        "SELECT DISTINCT w.id, w.nama_desa, w.nama_kecamatan FROM residu r "
        "JOIN wilayah w ON w.id = r.wilayah_id "
        "ORDER BY w.nama_kecamatan, w.nama_desa")]
    kon.close()

    kec_terpilih = (qp.get("kecamatan") or "").strip()
    desa_tampil = [d for d in desa
                   if not kec_terpilih or d["nama_kecamatan"] == kec_terpilih]
    kueri = "&".join("%s=%s" % (k, quote(v, safe=""))
                     for k, v in qp.multi_items() if v)

    return templates.TemplateResponse(request, "residu_rekap.html", konteks(
        request, ringkas=ringkas, lingkup=lingkup, per_petugas=per_petugas,
        harian=harian, per_hari=per_hari, per_desa=per_desa, rincian=rincian,
        semua_tahun=semua_tahun, kecamatan=kecamatan, desa=desa,
        desa_tampil=desa_tampil, kec_terpilih=kec_terpilih,
        daftar_petugas=daftar_petugas, qp=qp, kueri=kueri,
        dari=s["dari"], sampai=s["sampai"], hasil=s["hasil"],
        batas_awal=batas["awal"] or "", batas_akhir=batas["akhir"] or "",
        teks_periode=laporan.teks_periode(s["dari"], s["sampai"])))


JUDUL_REKAP_BLANKO_CSV = ["Tanggal", "Petugas", "Kecamatan", "Desa",
                          "Blanko_Dicek", "Blanko_Ada", "Blanko_Tidak_Ada",
                          "Tempat"]


async def rekap_blanko_csv(request: Request):
    """Unduh rekap harian pengecekan blanko per petugas dan desa."""
    s = saring_blanko(request.query_params)
    kon = db.sambung()
    baris = rincian_blanko(kon, s)
    kon.close()

    keluar = [";".join(JUDUL_REKAP_BLANKO_CSV)]
    for r in baris:
        keluar.append(";".join(sel_csv(v) for v in (
            r["tanggal"], r["nama"], r["kecamatan"], r["desa"],
            r["dicek"], r["ada"] or 0, r["tidak_ada"] or 0, r["tempat"])))

    isi_csv = "﻿" + "\r\n".join(keluar) + "\r\n"
    berkas = "rekap_blanko_%s_sd_%s.csv" % (s["dari"] or "awal",
                                            s["sampai"] or hari_ini())
    return Response(isi_csv.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             'attachment; filename="%s"' % berkas})


# ------------------------------------------------- rekap tipologi residu
# Sebaran residu yang BELUM diserahkan per kelompok tipologi (T1, T2, ...) dan
# per kode (T1.1, T1.2, ...), untuk seluruh tahun sekaligus per tahun anggaran.
# Hanya residu aktif hasil Opname Fisik Residu K1: baris yang ditandai berkas
# tidak ditemukan tidak ikut, sama dengan angka bawaan halaman Daftar residu.

TANPA_TIPOLOGI = "(tanpa tipologi)"


def hitung_rekap_tipologi(kon, qp):
    """Hitung matriks tahun x kelompok dan tahun x kode tipologi.

    Satu berkas bisa membawa lebih dari satu kode (mis. "T2.2,T3.3"); berkas
    itu dihitung sekali di tiap kelompok/kode yang dibawanya, sehingga jumlah
    seluruh kolom bisa melebihi jumlah berkas. Kolom "Jumlah berkas" selalu
    menghitung satu berkas satu kali.
    """
    # sama dengan Daftar residu: hanya hasil Opname Fisik Residu K1, bukan
    # baris impor lama (yang sebagian tanpa tahun/tipologi)
    syarat = ["r.sumber = ?", "r.tidak_ditemukan = 0", "r.sudah_diserahkan = 0"]
    par = [SUMBER_OPNAME]
    for kolom, kunci in (("w.nama_kecamatan", "kecamatan"), ("r.wilayah_id", "desa")):
        nilai = (qp.get(kunci) or "").strip()
        if nilai:
            syarat.append("%s = ?" % kolom)
            par.append(nilai)
    baris = kon.execute(
        "SELECT r.tahun, r.tipologi FROM residu r "
        "LEFT JOIN wilayah w ON w.id = r.wilayah_id WHERE " + " AND ".join(syarat),
        par).fetchall()

    acuan = kon.execute(
        "SELECT kode, kelompok, nama FROM tipologi ORDER BY urut").fetchall()
    kel_dari_kode = {t["kode"]: t["kelompok"] for t in acuan}
    kelompok = list(dict.fromkeys(t["kelompok"] for t in acuan))
    kode = [t["kode"] for t in acuan]
    nama = {t["kode"]: t["nama"] for t in acuan}

    per_kel, per_kode, berkas, ganda = {}, {}, {}, 0
    for r in baris:
        th = r["tahun"] or TANPA_TAHUN
        berkas[th] = berkas.get(th, 0) + 1
        kodes = {k.strip() for k in (r["tipologi"] or "").split(",") if k.strip()}
        # kode di luar acuan tetap dihitung, kelompoknya diambil dari depan titik
        kels = {kel_dari_kode.get(k, k.split(".")[0]) for k in kodes}
        if len(kels) > 1:
            ganda += 1
        for k in kels or {TANPA_TIPOLOGI}:
            per_kel.setdefault(th, {})
            per_kel[th][k] = per_kel[th].get(k, 0) + 1
        for k in kodes or {TANPA_TIPOLOGI}:
            per_kode.setdefault(k, {})
            per_kode[k][th] = per_kode[k].get(th, 0) + 1

    for k in sorted({k for d in per_kel.values() for k in d} - set(kelompok)
                    - {TANPA_TIPOLOGI}, key=impor_residu.urut_tipologi):
        kelompok.append(k)
    for k in sorted(set(per_kode) - set(kode) - {TANPA_TIPOLOGI},
                    key=impor_residu.urut_tipologi):
        kode.append(k)
        kel_dari_kode[k] = k.split(".")[0]
    # kolom "Tanpa" hanya muncul bila memang ada berkas yang belum bertipologi
    if TANPA_TIPOLOGI in per_kode:
        kelompok.append(TANPA_TIPOLOGI)
        kode.append(TANPA_TIPOLOGI)
    kel_dari_kode[TANPA_TIPOLOGI] = TANPA_TIPOLOGI

    # tahun terurut naik, "(tanpa tahun)" paling akhir
    tahun = sorted(berkas, key=lambda t: (t == TANPA_TAHUN, t))
    total_kel = {k: sum(per_kel.get(t, {}).get(k, 0) for t in tahun) for k in kelompok}
    total_kode = {k: sum(per_kode.get(k, {}).values()) for k in kode}
    total_kel.setdefault(TANPA_TIPOLOGI, 0)
    return {
        "tahun": tahun, "kelompok": kelompok, "kode": kode, "nama": nama,
        "kel_dari_kode": kel_dari_kode, "per_kel": per_kel, "per_kode": per_kode,
        "berkas": berkas, "total_kel": total_kel, "total_kode": total_kode,
        "jumlah": sum(berkas.values()), "ganda": ganda,
        "terbanyak": max((k for k in kelompok if k != TANPA_TIPOLOGI),
                         key=lambda k: total_kel[k], default=None),
    }


def tautan_rekap_tipologi(qp, tahun=None, tipologi=None):
    """Alamat Daftar residu yang isinya sama dengan satu sel rekap."""
    p = [("serah", "belum")]
    for kunci in ("kecamatan", "desa"):
        if (qp.get(kunci) or "").strip():
            p.append((kunci, qp.get(kunci).strip()))
    if tahun:
        p.append(("tahun", tahun))
    if tipologi == TANPA_TIPOLOGI:
        p.append(("tipologi_kosong", "1"))
    elif tipologi:
        p.append(("tipologi", tipologi))
    return "/residu?" + "&".join("%s=%s" % (k, quote(v, safe="")) for k, v in p)


async def rekap_tipologi(request: Request):
    """Rekap residu belum diserahkan per kelompok/kode tipologi dan per tahun."""
    qp = request.query_params
    kon = db.sambung()
    rk = hitung_rekap_tipologi(kon, qp)
    kecamatan = kon.execute(
        "SELECT DISTINCT w.nama_kecamatan FROM residu r JOIN wilayah w "
        "ON w.id = r.wilayah_id WHERE r.sumber = ? ORDER BY w.nama_kecamatan",
        (SUMBER_OPNAME,)).fetchall()
    desa = [dict(x) for x in kon.execute(
        "SELECT DISTINCT w.id, w.nama_desa, w.nama_kecamatan FROM residu r "
        "JOIN wilayah w ON w.id = r.wilayah_id WHERE r.sumber = ? "
        "ORDER BY w.nama_kecamatan, w.nama_desa", (SUMBER_OPNAME,))]
    kon.close()

    kec_terpilih = (qp.get("kecamatan") or "").strip()
    desa_tampil = [d for d in desa
                   if not kec_terpilih or d["nama_kecamatan"] == kec_terpilih]
    kueri = "&".join("%s=%s" % (k, quote(v, safe=""))
                     for k, v in qp.multi_items() if v)
    # sel terbesar (selain total) dipakai sebagai patokan arsiran sel tabel
    puncak_kel = max([n for d in rk["per_kel"].values() for n in d.values()] or [1])
    puncak_kode = max([n for d in rk["per_kode"].values() for n in d.values()] or [1])

    return templates.TemplateResponse(request, "residu_tipologi.html", konteks(
        request, rk=rk, qp=qp, kueri=kueri, kecamatan=kecamatan,
        desa_tampil=desa_tampil, kec_terpilih=kec_terpilih,
        puncak_kel=puncak_kel, puncak_kode=puncak_kode,
        tautan=lambda tahun=None, tipologi=None: tautan_rekap_tipologi(qp, tahun, tipologi),
        TANPA_TIPOLOGI=TANPA_TIPOLOGI))


def saringan_rekap_tipologi(kon, qp):
    """Pasangan (label, nilai) saringan wilayah rekap tipologi, untuk unduhan."""
    saringan = []
    kec = (qp.get("kecamatan") or "").strip()
    if kec:
        saringan.append(("Kecamatan", kec))
    desa = (qp.get("desa") or "").strip()
    if desa.isdigit():
        w = kon.execute("SELECT nama_desa, nama_kecamatan FROM wilayah WHERE id = ?",
                        (int(desa),)).fetchone()
        saringan.append(("Desa", "%s (%s)" % (w["nama_desa"], w["nama_kecamatan"])
                         if w else desa))
    if not saringan:
        saringan.append(("Wilayah", "Seluruh kecamatan dan desa"))
    return saringan


async def rekap_tipologi_pdf(request: Request):
    """Unduh rekap tipologi sebagai PDF, sesuai saringan wilayah halaman."""
    qp = request.query_params
    kon = db.sambung()
    rk = hitung_rekap_tipologi(kon, qp)
    saringan = saringan_rekap_tipologi(kon, qp)
    kon.close()

    isi = laporan.buat_pdf_tipologi(rk, saringan, tanpa=TANPA_TIPOLOGI,
                                    dicetak_oleh=petugas_aktif(request),
                                    dicetak_pada=sekarang())
    return Response(isi, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename='
                             '"rekap_tipologi_residu_belum_diserahkan_%s.pdf"' % hari_ini()})


async def rekap_tipologi_xlsx(request: Request):
    """Unduh rekap tipologi sebagai Excel: lembar per kelompok, per kode, keterangan.

    Baris/kolom jumlah memakai rumus SUM supaya tetap benar bila petugas
    menyunting angkanya di Excel; kolom "Jumlah berkas" tetap angka mati karena
    satu berkas bisa membawa lebih dari satu kelompok.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as huruf

    qp = request.query_params
    kon = db.sambung()
    rk = hitung_rekap_tipologi(kon, qp)
    saringan = saringan_rekap_tipologi(kon, qp)
    kon.close()

    label = lambda k: "Tanpa tipologi" if k == TANPA_TIPOLOGI else k
    kepala_font, kepala_isi = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E79")
    tebal = Font(bold=True)
    abu = PatternFill("solid", fgColor="E7ECEF")
    garis_atas = Border(top=Side(style="thin", color="16343F"))
    tengah = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ribuan = "#,##0;-#,##0;-"          # nol tampil sebagai "-"

    def kepala(ls, kolom):
        ls.append(kolom)
        for sel in ls[ls.max_row]:
            sel.font, sel.fill, sel.alignment = kepala_font, kepala_isi, tengah
        ls.row_dimensions[ls.max_row].height = 30

    def tandai(ls, no, isi=abu, atas=False):
        for sel in ls[no]:
            sel.font = tebal
            sel.fill = isi
            if atas:
                sel.border = garis_atas

    buku = Workbook()

    # ---- lembar 1: tahun x kelompok
    ls = buku.active
    ls.title = "Per kelompok"
    kel, thn = rk["kelompok"], rk["tahun"]
    kepala(ls, ["Tahun"] + [label(k) for k in kel] + ["Jumlah berkas"])
    awal = ls.max_row + 1
    for th in thn:
        d = rk["per_kel"].get(th, {})
        ls.append([th] + [d.get(k, 0) for k in kel] + [rk["berkas"][th]])
    akhir = ls.max_row
    if thn:
        ls.append(["SELURUH TAHUN"] + ["=SUM(%s%d:%s%d)" % (huruf(c), awal, huruf(c), akhir)
                                       for c in range(2, len(kel) + 3)])
        no_total = ls.max_row
        tandai(ls, no_total, atas=True)
        jml = "$%s$%d" % (huruf(len(kel) + 2), no_total)
        ls.append(["% dari berkas"] + ["=IF(%s=0,0,%s%d/%s)" % (jml, huruf(c), no_total, jml)
                                       for c in range(2, len(kel) + 3)])
        for sel in ls[ls.max_row][1:]:
            sel.number_format = "0.0%"
            sel.font = Font(italic=True, color="5D6C6F")
        ls[ls.max_row][0].font = Font(italic=True, color="5D6C6F")
    for baris in ls.iter_rows(min_row=awal, max_row=akhir + (1 if thn else 0)):
        for sel in baris[1:]:
            sel.number_format = ribuan
        baris[-1].font = tebal
    ls.column_dimensions["A"].width = 16
    for c in range(2, len(kel) + 3):
        ls.column_dimensions[huruf(c)].width = 11
    ls.column_dimensions[huruf(len(kel) + 2)].width = 14
    ls.freeze_panes = "B2"

    # ---- lembar 2: kode x tahun, dengan subtotal kelompok
    ls = buku.create_sheet("Per kode")
    kepala(ls, ["Kode", "Keterangan"] + thn + ["Seluruh tahun"])
    k_akhir = len(thn) + 2                       # kolom tahun terakhir
    # tanpa kolom tahun (saringan kosong) tidak ada yang dijumlah
    rumus_baris = lambda no: ("=SUM(C%d:%s%d)" % (no, huruf(k_akhir), no)) if thn else 0
    for g in kel:
        anak = [k for k in rk["kode"] if rk["kel_dari_kode"].get(k) == g and k != g]
        ketg = ("Tipologi belum diisi" if g == TANPA_TIPOLOGI
                else rk["nama"].get(g) or ("Kelompok %s" % g if anak else None))
        d = rk["per_kel"]
        no_g = ls.max_row + 1
        ls.append([label(g), ketg] + [d.get(th, {}).get(g, 0) for th in thn]
                  + [rumus_baris(no_g)])
        if anak:
            tandai(ls, no_g)
        for k in anak:
            dk = rk["per_kode"].get(k, {})
            no = ls.max_row + 1
            ls.append([k, rk["nama"].get(k)] + [dk.get(th, 0) for th in thn]
                      + [rumus_baris(no)])
            ls.cell(no, 1).alignment = Alignment(indent=2)
    ls.append(["JUMLAH BERKAS", None] + [rk["berkas"][th] for th in thn]
              + [rumus_baris(ls.max_row + 1)])
    tandai(ls, ls.max_row, atas=True)
    for baris in ls.iter_rows(min_row=2):
        for sel in baris[2:]:
            sel.number_format = ribuan
        baris[-1].font = tebal
    ls.column_dimensions["A"].width = 16
    ls.column_dimensions["B"].width = 30
    for c in range(3, k_akhir + 2):
        ls.column_dimensions[huruf(c)].width = 11
    ls.column_dimensions[huruf(k_akhir + 1)].width = 14
    ls.freeze_panes = "C2"

    # ---- lembar 3: keterangan
    ket = buku.create_sheet("Keterangan")
    ket.append(["Rekap Tipologi Residu PTSL Belum Diserahkan"])
    ket["A1"].font = Font(bold=True, size=13)
    for baris in [("Diunduh", sekarang()), ("Oleh", petugas_aktif(request) or "-")] + \
            saringan + [
            ("Cakupan", "Residu aktif yang belum diserahkan (berkas tidak ditemukan "
                        "tidak ikut)"),
            ("Jumlah berkas", rk["jumlah"]),
            ("Berkas > 1 kelompok", rk["ganda"]),
            ("Catatan", "Berkas yang membawa kode dari lebih dari satu kelompok "
                        "(mis. T2.2 dan T3.3) terhitung di tiap kelompoknya, jadi "
                        "jumlah kolom kelompok bisa melebihi Jumlah berkas.")]:
        ket.append(list(baris))
    for sel in ket["A"][1:]:
        sel.font = tebal
        sel.alignment = Alignment(vertical="top")
    ket["B%d" % ket.max_row].alignment = Alignment(wrap_text=True, vertical="top")
    ket.column_dimensions["A"].width = 22
    ket.column_dimensions["B"].width = 80

    wadah = io.BytesIO()
    buku.save(wadah)
    return Response(
        wadah.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename='
                 '"rekap_tipologi_residu_belum_diserahkan_%s.xlsx"' % hari_ini()})


async def rekap_tipologi_csv(request: Request):
    """Unduh rekap tipologi: satu baris per tahun, kolom per kelompok dan kode."""
    qp = request.query_params
    kon = db.sambung()
    rk = hitung_rekap_tipologi(kon, qp)
    kon.close()

    kel = rk["kelompok"]
    kd = [k for k in rk["kode"] if k not in kel]   # kode anak saja, mis. T1.1
    keluar = [";".join(["Tahun", "Jumlah_Berkas"] + kel + kd)]
    for t in rk["tahun"] + ["SELURUH TAHUN"]:
        if t == "SELURUH TAHUN":
            isi = [rk["jumlah"]] + [rk["total_kel"][k] for k in kel] \
                + [rk["total_kode"][k] for k in kd]
        else:
            isi = [rk["berkas"][t]] + [rk["per_kel"].get(t, {}).get(k, 0) for k in kel] \
                + [rk["per_kode"].get(k, {}).get(t, 0) for k in kd]
        keluar.append(";".join(sel_csv(v) for v in [t] + isi))

    isi_csv = "﻿" + "\r\n".join(keluar) + "\r\n"
    return Response(isi_csv.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename='
                             '"rekap_tipologi_residu_belum_diserahkan_%s.csv"' % hari_ini()})


# ------------------------------------------------ laporan penyerahan residu
# Berapa sertipikat residu yang sudah diserahkan ke pemohon dalam satu periode.
# Patokannya kolom tanggal_serah yang diisi petugas di dialog Ubah residu.
# Baris yang ditandai sudah diserahkan tetapi tanggalnya kosong (umumnya hasil
# impor) tidak bisa masuk periode mana pun, jadi dihitung terpisah.
TGL_SERAH = "NULLIF(TRIM(COALESCE(r.tanggal_serah, '')), '')"
PETUGAS_SERAH = "COALESCE(NULLIF(TRIM(r.petugas), ''), '(tanpa petugas)')"
# kelompok waktu tabel periodik: nilai saringan -> (ekspresi SQL, label kolom)
KELOMPOK_SERAH = {
    "hari": (TGL_SERAH, "Tanggal"),
    # Senin pada minggu tanggal itu
    "minggu": ("date(" + TGL_SERAH + ", '-6 days', 'weekday 1')", "Minggu mulai"),
    "bulan": ("substr(" + TGL_SERAH + ", 1, 7)", "Bulan"),
}
BATAS_RINCIAN_SERAH = 500


def pilihan_periode(hari):
    """Tombol periode cepat: [(label, dari, sampai), ...]."""
    awal_bulan = hari.replace(day=1)
    akhir_bulan_lalu = awal_bulan - timedelta(days=1)
    senin = hari - timedelta(days=hari.weekday())
    return [
        ("Hari ini", hari, hari),
        ("Minggu ini", senin, hari),
        ("Bulan ini", awal_bulan, hari),
        ("Bulan lalu", akhir_bulan_lalu.replace(day=1), akhir_bulan_lalu),
        ("Tahun ini", hari.replace(month=1, day=1), hari),
    ]


def rentang_kelompok(kelompok, kunci):
    """Label dan rentang tanggal satu baris tabel periodik.

    Rentangnya dipakai tautan "lihat" supaya satu klik mempersempit laporan
    ke hari/minggu/bulan itu saja.
    """
    try:
        if kelompok == "bulan":
            awal = date.fromisoformat(kunci + "-01")
            akhir = (awal.replace(day=28) + timedelta(days=4))
            akhir -= timedelta(days=akhir.day)
            return {"label": "%s %d" % (laporan.BULAN[awal.month], awal.year),
                    "dari": awal.isoformat(), "sampai": akhir.isoformat()}
        awal = date.fromisoformat(kunci)
    except (TypeError, ValueError):
        return {"label": kunci or "-", "dari": "", "sampai": ""}
    if kelompok == "minggu":
        akhir = awal + timedelta(days=6)
        return {"label": "%s – %s" % (laporan.tanggal_id(awal.isoformat()),
                                      laporan.tanggal_id(akhir.isoformat())),
                "dari": awal.isoformat(), "sampai": akhir.isoformat()}
    return {"label": laporan.tanggal_id(kunci), "dari": kunci, "sampai": kunci}


def saring_serah(qp):
    """Saringan laporan penyerahan.

    ``umum`` hanya tahun/wilayah/petugas dan berlaku untuk seluruh residu aktif
    (penyebut progres); ``serah`` menambahkan syarat sudah diserahkan dan
    batas tanggal serahnya.
    """
    def tgl(kunci):
        try:
            return date.fromisoformat((qp.get(kunci) or "").strip()).isoformat()
        except ValueError:
            return None

    dari, sampai = tgl("dari"), tgl("sampai")
    if dari and sampai and dari > sampai:          # terbalik, tukar saja
        dari, sampai = sampai, dari

    # residu aktif saja, sama dengan angka bawaan halaman Daftar residu
    umum, par_umum = ["r.tidak_ditemukan = 0"], []
    for kolom, kunci in (("r.tahun", "tahun"), ("w.nama_kecamatan", "kecamatan"),
                         ("r.wilayah_id", "desa")):
        nilai = (qp.get(kunci) or "").strip()
        if nilai:
            umum.append("%s = ?" % kolom)
            par_umum.append(nilai)

    serah, par_serah = ["r.sudah_diserahkan = 1", TGL_SERAH + " IS NOT NULL"], []
    if dari:
        serah.append(TGL_SERAH + " >= ?")
        par_serah.append(dari)
    if sampai:
        serah.append(TGL_SERAH + " <= ?")
        par_serah.append(sampai)
    nama = (qp.get("petugas") or "").strip()
    if nama:
        serah.append(PETUGAS_SERAH + " = ?")
        par_serah.append(nama)

    kelompok = (qp.get("kelompok") or "").strip()
    if kelompok not in KELOMPOK_SERAH:
        kelompok = "hari"

    return {
        "dari": dari or "", "sampai": sampai or "", "petugas": nama,
        "kelompok": kelompok,
        "tahun": (qp.get("tahun") or "").strip(),
        "kecamatan": (qp.get("kecamatan") or "").strip(),
        "desa": (qp.get("desa") or "").strip(),
        "where_umum": " WHERE " + " AND ".join(umum), "par_umum": par_umum,
        "where_serah": " WHERE " + " AND ".join(umum + serah),
        "par_serah": par_umum + par_serah,
    }


def rincian_serah(kon, s, batas=None):
    """Daftar sertipikat yang diserahkan pada periode, terbaru di atas.

    Dipakai halaman laporan dan unduhan CSV supaya isinya selalu sama.
    """
    return kon.execute(
        "SELECT r.id, " + TGL_SERAH + " tanggal, r.tahun, r.nomor_berkas, "
        "r.nomor_hak, r.nama_pemegang, r.penerima, r.no_seri_blanko, r.luas, "
        + PETUGAS_SERAH + " nama, " + KEC_BLANKO + " kecamatan, "
        + DESA_BLANKO + " desa, r.wilayah_id"
        + DARI_BLANKO + s["where_serah"]
        + " ORDER BY tanggal DESC, kecamatan, desa, r.nomor_hak"
        + (" LIMIT %d" % batas if batas else ""), s["par_serah"]).fetchall()


def hitung_serah(kon, s):
    """Seluruh angka laporan penyerahan untuk saringan ``s``.

    Dipakai halaman laporan dan PDF-nya supaya angkanya selalu sama.
    """
    where, par = s["where_serah"], s["par_serah"]
    ekspresi_kel, label_kel = KELOMPOK_SERAH[s["kelompok"]]

    ringkas = kon.execute(
        "SELECT COUNT(*) diserahkan, "
        "COUNT(DISTINCT " + TGL_SERAH + ") hari, "
        "COUNT(DISTINCT " + PETUGAS_SERAH + ") petugas, "
        "COUNT(DISTINCT " + DESA_BLANKO + ") desa, "
        "MIN(" + TGL_SERAH + ") tgl_awal, MAX(" + TGL_SERAH + ") tgl_akhir"
        + DARI_BLANKO + where, par).fetchone()

    # posisi seluruh residu di tahun/wilayah terpilih, tanpa batas periode
    lingkup = kon.execute(
        "SELECT COUNT(*) jumlah, "
        "COALESCE(SUM(r.sudah_diserahkan = 1), 0) sudah, "
        "COALESCE(SUM(r.sudah_diserahkan = 1 AND " + TGL_SERAH + " IS NULL), 0) tanpa_tanggal"
        + DARI_BLANKO + s["where_umum"], s["par_umum"]).fetchone()

    periodik = kon.execute(
        "SELECT " + ekspresi_kel + " grup_periode, COUNT(*) diserahkan, "
        "COUNT(DISTINCT " + TGL_SERAH + ") hari, "
        "COUNT(DISTINCT " + DESA_BLANKO + ") desa, "
        "GROUP_CONCAT(DISTINCT " + PETUGAS_SERAH + ") daftar_petugas, "
        "GROUP_CONCAT(DISTINCT " + DESA_BLANKO + ") daftar_desa"
        + DARI_BLANKO + where + " GROUP BY grup_periode ORDER BY grup_periode DESC", par).fetchall()
    periodik = [dict(x, **rentang_kelompok(s["kelompok"], x["grup_periode"])) for x in periodik]

    per_petugas = kon.execute(
        "SELECT " + PETUGAS_SERAH + " nama, COUNT(*) diserahkan, "
        "COUNT(DISTINCT " + TGL_SERAH + ") hari, "
        "COUNT(DISTINCT " + DESA_BLANKO + ") desa, "
        "MIN(" + TGL_SERAH + ") tgl_awal, MAX(" + TGL_SERAH + ") tgl_akhir"
        + DARI_BLANKO + where + " GROUP BY nama ORDER BY diserahkan DESC, nama",
        par).fetchall()

    per_desa = [dict(x) for x in kon.execute(
        "SELECT " + KEC_BLANKO + " kecamatan, " + DESA_BLANKO + " desa, "
        "r.wilayah_id, COUNT(*) diserahkan, MAX(" + TGL_SERAH + ") tgl_akhir"
        + DARI_BLANKO + where + " GROUP BY kecamatan, desa ORDER BY kecamatan, desa",
        par)]
    # penyebut progres tidak ikut disaring tanggal/petugas: yang ditanya
    # "berapa isi desa ini dan berapa yang sudah diserahkan sampai sekarang"
    seluruh = {}
    for t in kon.execute(
            "SELECT " + KEC_BLANKO + " kecamatan, " + DESA_BLANKO + " desa, "
            "COUNT(*) jumlah, COALESCE(SUM(r.sudah_diserahkan = 1), 0) sudah"
            + DARI_BLANKO + s["where_umum"] + " GROUP BY kecamatan, desa",
            s["par_umum"]):
        seluruh[(t["kecamatan"], t["desa"])] = t
    for d in per_desa:
        t = seluruh.get((d["kecamatan"], d["desa"]))
        d["total"] = t["jumlah"] if t else d["diserahkan"]
        d["sudah"] = t["sudah"] if t else d["diserahkan"]

    return {"ringkas": ringkas, "lingkup": lingkup, "periodik": periodik,
            "label_kel": label_kel, "per_petugas": per_petugas, "per_desa": per_desa}


async def laporan_serah(request: Request):
    """Laporan jumlah residu yang diserahkan per periode."""
    qp = request.query_params
    s = saring_serah(qp)

    kon = db.sambung()
    h = hitung_serah(kon, s)
    rincian = rincian_serah(kon, s, BATAS_RINCIAN_SERAH)

    batas = kon.execute(
        "SELECT MIN(" + TGL_SERAH + ") awal, MAX(" + TGL_SERAH + ") akhir "
        "FROM residu r").fetchone()
    daftar_petugas = [x[0] for x in kon.execute(
        "SELECT DISTINCT " + PETUGAS_SERAH + " FROM residu r "
        "WHERE r.sudah_diserahkan = 1 AND " + TGL_SERAH + " IS NOT NULL ORDER BY 1")]
    semua_tahun = kon.execute(
        "SELECT DISTINCT tahun FROM residu WHERE tahun IS NOT NULL "
        "ORDER BY tahun").fetchall()
    kecamatan = kon.execute(
        "SELECT DISTINCT w.nama_kecamatan FROM residu r JOIN wilayah w "
        "ON w.id = r.wilayah_id ORDER BY w.nama_kecamatan").fetchall()
    desa = [dict(x) for x in kon.execute(
        "SELECT DISTINCT w.id, w.nama_desa, w.nama_kecamatan FROM residu r "
        "JOIN wilayah w ON w.id = r.wilayah_id "
        "ORDER BY w.nama_kecamatan, w.nama_desa")]
    kon.close()

    kec_terpilih = (qp.get("kecamatan") or "").strip()
    desa_tampil = [d for d in desa
                   if not kec_terpilih or d["nama_kecamatan"] == kec_terpilih]
    kueri = "&".join("%s=%s" % (k, quote(v, safe=""))
                     for k, v in qp.multi_items() if v)
    # tombol periode cepat tetap membawa saringan lain yang sedang aktif
    sisa = "".join("&%s=%s" % (k, quote(v, safe="")) for k, v in qp.multi_items()
                   if v and k not in ("dari", "sampai"))
    periode_cepat = [
        {"label": label, "dari": a.isoformat(), "sampai": b.isoformat(),
         "aktif": s["dari"] == a.isoformat() and s["sampai"] == b.isoformat()}
        for label, a, b in pilihan_periode(date.today())]

    return templates.TemplateResponse(request, "residu_serah.html", konteks(
        request, **h, kelompok=s["kelompok"], rincian=rincian, batas_rincian=BATAS_RINCIAN_SERAH,
        semua_tahun=semua_tahun, kecamatan=kecamatan, desa=desa,
        desa_tampil=desa_tampil, kec_terpilih=kec_terpilih,
        daftar_petugas=daftar_petugas, qp=qp, kueri=kueri, sisa=sisa,
        periode_cepat=periode_cepat, dari=s["dari"], sampai=s["sampai"],
        batas_awal=batas["awal"] or "", batas_akhir=batas["akhir"] or "",
        teks_periode=laporan.teks_periode(s["dari"], s["sampai"])))


def saringan_serah_terpasang(kon, s):
    """Pasangan (label, nilai) saringan laporan penyerahan untuk kepala PDF.

    Pasangan pertama selalu periodenya.
    """
    hasil = [("Periode tanggal serah", laporan.teks_periode(s["dari"], s["sampai"]))]
    for kunci, label in (("tahun", "Tahun anggaran"), ("kecamatan", "Kecamatan"),
                         ("desa", "Desa")):
        nilai = s[kunci]
        if not nilai:
            continue
        if kunci == "desa" and nilai.isdigit():
            w = kon.execute("SELECT nama_desa, nama_kecamatan FROM wilayah WHERE id = ?",
                            (int(nilai),)).fetchone()
            nilai = "%s (%s)" % (w["nama_desa"], w["nama_kecamatan"]) if w else nilai
        hasil.append((label, nilai))
    if s["petugas"]:
        hasil.append(("Petugas", s["petugas"]))
    return hasil


async def laporan_serah_pdf(request: Request):
    """Unduh laporan penyerahan residu sebagai PDF, sesuai saringan halaman."""
    s = saring_serah(request.query_params)
    kon = db.sambung()
    h = hitung_serah(kon, s)
    rincian = [dict(r) for r in rincian_serah(kon, s)]
    saringan = saringan_serah_terpasang(kon, s)
    kon.close()

    isi = laporan.buat_pdf_serah(h, rincian, saringan, s["kelompok"],
                                 dicetak_oleh=petugas_aktif(request),
                                 dicetak_pada=sekarang())
    berkas = "penyerahan_residu_%s_sd_%s.pdf" % (s["dari"] or "awal",
                                                 s["sampai"] or hari_ini())
    return Response(isi, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="%s"' % berkas})


JUDUL_SERAH_CSV = ["Tanggal_Serah", "Tahun", "Nomor_Berkas", "Nomor_Hak",
                   "Nama_Pemegang", "Penerima", "No_Seri_Blanko", "Luas",
                   "Kecamatan", "Desa", "Petugas"]


async def laporan_serah_csv(request: Request):
    """Unduh daftar residu yang diserahkan pada periode terpilih."""
    s = saring_serah(request.query_params)
    kon = db.sambung()
    baris = rincian_serah(kon, s)
    kon.close()

    keluar = [";".join(JUDUL_SERAH_CSV)]
    for r in baris:
        keluar.append(";".join(sel_csv(v) for v in (
            r["tanggal"], r["tahun"], r["nomor_berkas"], r["nomor_hak"],
            r["nama_pemegang"], r["penerima"], r["no_seri_blanko"], r["luas"],
            r["kecamatan"], r["desa"], r["nama"])))

    isi_csv = "﻿" + "\r\n".join(keluar) + "\r\n"
    berkas = "penyerahan_residu_%s_sd_%s.csv" % (s["dari"] or "awal",
                                                 s["sampai"] or hari_ini())
    return Response(isi_csv.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             'attachment; filename="%s"' % berkas})


JUDUL_RESIDU_CSV = ["Tahun", "Nomor_Berkas", "Nomor_Hak", "Nomor_Hak_Asli",
                    "Kecamatan", "Desa", "Nama_Pemegang", "No_Seri_Blanko",
                    "Luas", "Sudah_Diserahkan", "Tipologi", "Keterangan",
                    "Status", "Tindak_Lanjut", "Petugas", "Tanggal_Serah",
                    "Penerima", "Catatan_Baku", "Catatan", "Blanko_Ada", "Blanko_Petugas",
                    "Blanko_Tanggal", "Cocok_Dengan_Bidang", "Surat_Ukur", "NIB",
                    "Berkas_Tidak_Ditemukan", "Alasan_Tidak_Ditemukan",
                    "Ditandai_Oleh", "Ditandai_Pada"]


def data_unduh_residu(qp):
    """Baris residu untuk diunduh (CSV/Excel), mengikuti saringan halaman.

    Kembaliannya daftar tuple sejajar JUDUL_RESIDU_CSV. Catatan baku berupa
    daftar kalimat (bukan kode) supaya tiap format bisa merangkainya sendiri.
    """
    where, par = filter_residu(qp)
    kon = db.sambung()
    baris = kon.execute(
        SQL_RESIDU + where + " ORDER BY r.tahun, w.nama_kecamatan, w.nama_desa, "
        "r.nomor_hak", par).fetchall()
    peta = {c["kode"]: c["teks"] for c in daftar_catatan(kon, semua=True)}
    kon.close()
    return [(
        r["tahun"], r["nomor_berkas"], r["nomor_hak"], r["nomor_hak_asli"],
        r["nama_kecamatan"] or r["kecamatan_teks"],
        r["nama_desa"] or r["desa_teks"], r["nama_pemegang"],
        r["no_seri_blanko"], r["luas"],
        "Sudah" if r["sudah_diserahkan"] else "Belum",
        r["tipologi"], r["keterangan"], r["status"], r["tindak_lanjut"],
        r["petugas"], r["tanggal_serah"], r["penerima"],
        [peta.get(k, k) for k in (r["catatan_kode"] or "").split(",") if k],
        r["catatan"],
        r["blanko_ada"] or "Belum Dicek", r["blanko_petugas"],
        r["blanko_tanggal"],
        "Ya" if r["bidang_id"] else "Belum", r["surat_ukur"], r["nib"],
        "Ya" if r["tidak_ditemukan"] else "Tidak", r["tidak_ditemukan_alasan"],
        r["tidak_ditemukan_oleh"], r["tidak_ditemukan_pada"])
        for r in baris]


def nama_unduh_residu(qp, ekstensi):
    """Nama berkas unduhan; ikut menyebut tahun supaya unduhan tiap tahun tidak tertukar."""
    th = (qp.get("tahun") or "").strip()
    if th == TANPA_TAHUN:
        akhir = "_tanpa_tahun"
    else:
        th = re.sub(r"[^0-9]", "", th)[:4]
        akhir = ("_" + th) if th else ""
    wl = (qp.get("wilayah") or "").strip()
    if wl in auth.WILAYAH_TIM:                    # "Wilayah II" -> _wilayah_ii
        akhir = "_" + wl.lower().replace(" ", "_") + akhir
    return "residu_ptsl%s.%s" % (akhir, ekstensi)


async def residu_csv(request: Request):
    qp = request.query_params
    i_catatan = JUDUL_RESIDU_CSV.index("Catatan_Baku")
    keluar = [";".join(JUDUL_RESIDU_CSV)]
    for baris in data_unduh_residu(qp):
        baris = list(baris)
        baris[i_catatan] = " | ".join(baris[i_catatan])
        keluar.append(";".join(sel_csv(v) for v in baris))

    isi_csv = "\ufeff" + "\r\n".join(keluar) + "\r\n"
    return Response(isi_csv.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             'attachment; filename="%s"' % nama_unduh_residu(qp, "csv")})


# lebar kolom lembar Excel residu (satuan lebar huruf), sejajar JUDUL_RESIDU_CSV
LEBAR_RESIDU_XLSX = [7, 16, 22, 22, 16, 18, 28, 16, 9, 10, 14, 30, 22, 20, 16, 13,
                     20, 50, 40, 12, 16, 13, 10, 14, 16, 12, 36, 16, 18]


def saringan_terpasang(qp):
    """Daftar (nama saringan, nilai) yang sedang aktif, untuk lembar keterangan."""
    kon = db.sambung()
    # selalu disebut, karena bawaannya baris berkas tidak ditemukan tidak ikut
    hasil = [("Tampilkan", {
        "tidak_ditemukan": "Hanya berkas tidak ditemukan",
        "semua": "Semua baris (termasuk berkas tidak ditemukan)",
    }.get((qp.get("tampil") or "").strip(),
          "Residu aktif (berkas tidak ditemukan tidak ikut)"))]
    for kunci, label in (("berkas", "Nomor berkas"), ("q", "Kata kunci"), ("tahun", "Tahun"),
                         ("kecamatan", "Kecamatan"), ("desa", "Desa"),
                         ("status", "Status"), ("petugas", "Petugas"),
                         ("tipologi", "Tipologi"), ("catatan", "Catatan baku"),
                         ("serah", "Diserahkan"), ("blanko", "Blanko"),
                         ("cocok", "Cocok dengan bidang")):
        nilai = (qp.get(kunci) or "").strip()
        if not nilai:
            continue
        if kunci == "desa" and nilai.isdigit():
            w = kon.execute("SELECT nama_desa, nama_kecamatan FROM wilayah WHERE id = ?",
                            (int(nilai),)).fetchone()
            nilai = "%s (%s)" % (w["nama_desa"], w["nama_kecamatan"]) if w else nilai
        elif kunci == "catatan":
            c = kon.execute("SELECT teks FROM catatan_baku WHERE kode = ?",
                            (nilai,)).fetchone()
            nilai = "%s - %s" % (nilai, c["teks"]) if c else nilai
        hasil.append((label, nilai))
    if (qp.get("tipologi_kosong") or "") == "1" and not qp.get("tipologi"):
        hasil.append(("Tipologi", "belum diisi"))
    kon.close()
    return hasil


async def residu_xlsx(request: Request):
    """Unduh daftar residu beserta catatannya sebagai Excel, sesuai saringan."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    qp = request.query_params
    data = data_unduh_residu(qp)
    i_catatan = JUDUL_RESIDU_CSV.index("Catatan_Baku")
    i_luas = JUDUL_RESIDU_CSV.index("Luas")

    buku = Workbook()
    ls = buku.active
    ls.title = "Residu"
    ls.append([j.replace("_", " ") for j in JUDUL_RESIDU_CSV])
    tebal, isi_kepala = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E79")
    for sel in ls[1]:
        sel.font, sel.fill = tebal, isi_kepala
        sel.alignment = Alignment(vertical="center", wrap_text=True)
    for baris in data:
        baris = list(baris)
        # tiap catatan baku satu baris di dalam sel supaya mudah dibaca
        baris[i_catatan] = "\n".join(baris[i_catatan]) or None
        # catatan dari textarea membawa \r\n; Excel cukup \n untuk ganti baris
        ls.append([v.replace("\r\n", "\n") if isinstance(v, str) else v for v in baris])

    atas = Alignment(vertical="top")
    bungkus = Alignment(vertical="top", wrap_text=True)
    lebar_bungkus = {i_catatan + 1, JUDUL_RESIDU_CSV.index("Catatan") + 1,
                     JUDUL_RESIDU_CSV.index("Keterangan") + 1}
    for no, lebar in enumerate(LEBAR_RESIDU_XLSX, start=1):
        ls.column_dimensions[get_column_letter(no)].width = lebar
    for baris in ls.iter_rows(min_row=2):
        for sel in baris:
            sel.alignment = bungkus if sel.column in lebar_bungkus else atas
        baris[i_luas].number_format = "#,##0"
    ls.freeze_panes = "D2"
    if data:
        ls.auto_filter.ref = ls.dimensions

    # lembar kedua mencatat saringan yang dipakai, supaya berkasnya tetap
    # bisa dipahami sesudah dikirim ke orang lain
    ket = buku.create_sheet("Keterangan")
    ket.append(["Residu PTSL"])
    ket["A1"].font = Font(bold=True, size=13)
    ket.append(["Diunduh", sekarang()])
    ket.append(["Oleh", petugas_aktif(request) or "-"])
    ket.append(["Jumlah baris", len(data)])
    ket.append([])
    ket.append(["Saringan"])
    ket["A6"].font = Font(bold=True)
    for label, nilai in saringan_terpasang(qp) or [("(tanpa saringan)", "semua data")]:
        ket.append([label, nilai])
    ket.column_dimensions["A"].width = 22
    ket.column_dimensions["B"].width = 60

    wadah = io.BytesIO()
    buku.save(wadah)
    return Response(
        wadah.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition":
                 'attachment; filename="%s"' % nama_unduh_residu(qp, "xlsx")})


async def residu_pdf(request: Request):
    """Unduh daftar residu sebagai PDF ringkas untuk pimpinan, sesuai saringan."""
    qp = request.query_params
    j = {nama: JUDUL_RESIDU_CSV.index(nama) for nama in (
        "Tahun", "Nomor_Berkas", "Nomor_Hak", "Desa", "Kecamatan", "Nama_Pemegang",
        "Luas", "Catatan_Baku", "Catatan")}
    data = [{
        "tahun": b[j["Tahun"]], "nomor_berkas": b[j["Nomor_Berkas"]],
        "nomor_hak": b[j["Nomor_Hak"]], "desa": b[j["Desa"]],
        "kecamatan": b[j["Kecamatan"]], "pemegang": b[j["Nama_Pemegang"]],
        "luas": b[j["Luas"]], "catatan_baku": b[j["Catatan_Baku"]],
        "catatan": b[j["Catatan"]],
    } for b in data_unduh_residu(qp)]
    isi = laporan.buat_pdf_residu(data, saringan_terpasang(qp),
                                  dicetak_oleh=petugas_aktif(request),
                                  dicetak_pada=sekarang())
    return Response(isi, media_type="application/pdf",
                    headers={"Content-Disposition":
                             'inline; filename="%s"' % nama_unduh_residu(qp, "pdf")})


async def simpan_tipologi(request: Request):
    """Isi/ubah keterangan kode tipologi; keterangannya tidak ada di berkas Excel."""
    if not is_admin(request):
        return tolak(request, "Keterangan tipologi hanya bisa diubah oleh Admin.")
    form = await request.form()
    kon = db.sambung()
    for r in kon.execute("SELECT kode FROM tipologi").fetchall():
        kunci = "nama_" + r["kode"]
        if kunci in form:
            kon.execute("UPDATE tipologi SET nama = ? WHERE kode = ?",
                        (isi(form, kunci), r["kode"]))
    tulis_log(kon, petugas_aktif(request), "Ubah keterangan tipologi residu")
    kon.commit()
    kon.close()
    return RedirectResponse(form.get("kembali_ke") or "/residu", status_code=303)


# ------------------------------------------------- menu catatan baku residu
# Kalimat catatan yang berulang dipakai petugas. Isinya dikelola di halaman
# sendiri supaya borang Ubah di halaman Residu tetap ringkas: di sana catatan
# tinggal dicentang, tidak diketik ulang tiap baris.

def hitung_pakai_catatan(kon):
    """Berapa baris residu memakai tiap kode catatan baku."""
    hitung = {}
    for kode, in kon.execute("SELECT kode FROM catatan_baku"):
        hitung[kode] = kon.execute(
            "SELECT COUNT(*) FROM residu WHERE (',' || catatan_kode || ',') LIKE ?",
            ("%," + kode + ",%",)).fetchone()[0]
    return hitung


def kode_baru(kon, kelompok):
    """Kode singkat untuk catatan baru, mis. "Lengkapi Berkas" -> LB9."""
    awalan = "".join(k[0] for k in re.findall(r"[A-Za-z]+", kelompok))[:2].upper() or "C"
    dipakai = {r["kode"] for r in kon.execute("SELECT kode FROM catatan_baku")}
    n = 1
    while awalan + str(n) in dipakai:
        n += 1
    return awalan + str(n)


KELOMPOK_CATATAN = db.PILIHAN["tindak_lanjut_residu"] + ["Umum"]


async def halaman_catatan(request: Request):
    kon = db.sambung()
    baris = daftar_catatan(kon, semua=True)
    hitung = hitung_pakai_catatan(kon)
    kon.close()
    return templates.TemplateResponse(request, "catatan_baku.html", konteks(
        request, baris=baris, grup=kelompokkan_catatan(baris), hitung=hitung,
        kelompok_pilihan=KELOMPOK_CATATAN, qp=request.query_params))


async def simpan_catatan_baku(request: Request):
    """Simpan perubahan daftar catatan baku sekaligus: ubah, tambah, hapus."""
    if not is_admin(request):
        return tolak(request, "Catatan baku hanya bisa diubah oleh Admin.")
    form = await request.form()
    kon = db.sambung()

    diubah = dihapus = ditambah = 0
    for r in kon.execute("SELECT kode FROM catatan_baku").fetchall():
        kode = r["kode"]
        if form.get("hapus_" + kode) == "1":
            # catatan yang terlanjur dipakai baris residu tidak dibuang, cukup
            # dinonaktifkan, supaya kalimat lama tidak hilang dari riwayatnya
            if kon.execute(
                    "SELECT COUNT(*) FROM residu WHERE (',' || catatan_kode || ',') "
                    "LIKE ?", ("%," + kode + ",%",)).fetchone()[0]:
                kon.execute("UPDATE catatan_baku SET aktif = 0 WHERE kode = ?", (kode,))
            else:
                kon.execute("DELETE FROM catatan_baku WHERE kode = ?", (kode,))
            dihapus += 1
            continue
        teks = isi(form, "teks_" + kode)
        if teks is None:
            continue
        kelompok = isi(form, "kelompok_" + kode) or "Umum"
        urut = isi(form, "urut_" + kode)
        kon.execute(
            "UPDATE catatan_baku SET teks = ?, kelompok = ?, urut = ?, aktif = ? "
            "WHERE kode = ?",
            (teks, kelompok, int(urut) if (urut or "").isdigit() else None,
             1 if form.get("aktif_" + kode) == "1" else 0, kode))
        diubah += 1

    for teks in [t.strip() for t in form.getlist("baru_teks")]:
        if not teks:
            continue
        kelompok = isi(form, "baru_kelompok") or "Umum"
        urut = kon.execute(
            "SELECT COALESCE(MAX(urut), 0) + 1 FROM catatan_baku WHERE kelompok = ?",
            (kelompok,)).fetchone()[0]
        kon.execute(
            "INSERT INTO catatan_baku (kode, kelompok, teks, urut) VALUES (?,?,?,?)",
            (kode_baru(kon, kelompok), kelompok, teks, urut))
        ditambah += 1

    tulis_log(kon, petugas_aktif(request), "Ubah catatan baku residu", None,
              "%d diubah, %d ditambah, %d dihapus" % (diubah, ditambah, dihapus))
    kon.commit()
    kon.close()
    return RedirectResponse("/residu/catatan?tersimpan=1", status_code=303)


async def cocokkan_residu(request: Request):
    """Cocokkan ulang baris residu yang bidang_id-nya masih kosong."""
    if not is_admin(request):
        return tolak(request, "Pencocokan ulang hanya bisa dilakukan oleh Admin.")
    form = await request.form()
    kon = db.sambung()
    n = impor_residu.cocokkan_ulang(kon)
    tulis_log(kon, petugas_aktif(request), "Cocokkan ulang residu", None,
              "%d baris tercocokkan" % n)
    kon.commit()
    kon.close()
    tujuan = form.get("kembali_ke") or "/residu"
    pisah = "&" if "?" in tujuan else "?"
    return RedirectResponse("%s%stercocok=%d" % (tujuan, pisah, n), status_code=303)


def ringkas_residu():
    """Angka besar isi tabel residu untuk kepala halaman impor."""
    kon = db.sambung()
    r = kon.execute(
        "SELECT COUNT(*) baris, "
        "SUM(CASE WHEN bidang_id IS NOT NULL THEN 1 ELSE 0 END) cocok, "
        "COUNT(DISTINCT tahun) tahun FROM residu").fetchone()
    kon.close()
    return r


TERPILIH_RESIDU = {"mode": "perbarui", "arsip": True}


async def halaman_impor_residu(request: Request):
    """Borang unggah berkas RESIDU PTSL."""
    if not is_admin(request):
        return tolak(request, "Impor residu hanya bisa dilakukan oleh Admin.")
    return templates.TemplateResponse(request, "residu_impor.html", konteks(
        request, ringkas=ringkas_residu(), mode_pilihan=impor_residu.MODE,
        hasil=None, terpilih=dict(TERPILIH_RESIDU)))


async def jalankan_impor_residu(request: Request):
    if not is_admin(request):
        return tolak(request, "Impor residu hanya bisa dilakukan oleh Admin.")

    try:
        form = await request.form(max_files=MAKS_BERKAS + 10, max_fields=50)
    except MultiPartException:
        return templates.TemplateResponse(request, "residu_impor.html", konteks(
            request, ringkas=ringkas_residu(), mode_pilihan=impor_residu.MODE,
            hasil=None, galat="Unggahan tidak terbaca. Kirim paling banyak %d "
                              "berkas sekali jalan." % MAKS_BERKAS,
            terpilih=dict(TERPILIH_RESIDU)), status_code=400)

    mode = form.get("mode") if form.get("mode") in impor_residu.MODE else "perbarui"
    arsip = form.get("arsip") == "1"
    simpan = form.get("aksi") == "simpan"

    berkas, galat = [], None
    for item in form.getlist("berkas"):
        if not isinstance(item, UploadFile) or not item.filename:
            continue
        berkas.append((item.filename, await item.read()))
        await item.close()
    if len(berkas) > MAKS_BERKAS:
        galat = "Maksimal %d berkas sekali unggah, yang dipilih %d." % (
            MAKS_BERKAS, len(berkas))
    elif not berkas:
        galat = "Belum ada berkas yang dipilih."

    hasil = None
    if not galat:
        try:
            hasil = impor_residu.jalankan(berkas, mode=mode, simpan=simpan,
                                          arsip=arsip)
        except Exception as e:                                  # noqa: BLE001
            galat = "Impor dihentikan, tidak ada perubahan yang disimpan: %s" % e

    if hasil and simpan:
        t = hasil["total"]
        kon = db.sambung()
        tulis_log(kon, petugas_aktif(request), "Impor residu PTSL", None,
                  "%d berkas, %d lembar, mode %s: %d baru, %d diperbarui, "
                  "%d cocok" % (t["berkas"], t["lembar"], mode, t["baru"],
                                t["diperbarui"], t["cocok"]))
        kon.commit()
        kon.close()

    return templates.TemplateResponse(request, "residu_impor.html", konteks(
        request, ringkas=ringkas_residu(), mode_pilihan=impor_residu.MODE,
        hasil=hasil, galat=galat, terpilih={"mode": mode, "arsip": arsip}))


# ------------------------------------------------------- opname fisik residu
# Menu "Opname Fisik Residu": pendataan ulang per tahun untuk inventarisasi/
# stock opname fisik K1 PTSL 2017-2026 (Surat Sekjen ATR/BPN perihal
# Inventarisasi/Stock Opname Fisik dan Pengisian Matriks Tipologi Permasalahan
# K1 PTSL). Barisnya disimpan di tabel residu seperti baris residu lainnya
# (supaya tetap ikut tampil di Daftar Residu), ditandai lewat kolom "sumber"
# supaya "mulai opname dari 0" per tahun tidak tercampur dengan baris lama
# hasil impor/katalog.
SUMBER_OPNAME = "Opname fisik K1"
# awalan aksi log saat baris opname baru dibuat (lihat opname_rekap_petugas,
# yang membaca log ini, bukan residu.diubah_oleh, supaya rekap tidak rusak
# saat baris itu belakangan disentuh lagi dari menu lain)
AKSI_TAMBAH_OPNAME = "Tambah baris opname fisik residu"
# aksi log persetujuan manual Admin atas status tipologi (lihat
# peta_tipologi_disetujui) -- juga lewat log_aktivitas, bukan kolom baru,
# dengan pola yang sama seperti AKSI_TAMBAH_OPNAME di atas
AKSI_SETUJUI_TIPOLOGI = "Setujui tipologi opname fisik residu"
AKSI_BATAL_SETUJUI_TIPOLOGI = "Batalkan persetujuan tipologi opname fisik residu"
# saklar kualitas skor Rekap Petugas (lihat filter_kualitas_aktif) -- status
# TERKINI-nya juga ditentukan dari log_aktivitas yang paling baru, sama
# seperti pola Setujui/Batalkan Tipologi di atas
AKSI_FILTER_KUALITAS_AKTIF = "Aktifkan pengecualian status tipologi belum jelas dari skor"
AKSI_FILTER_KUALITAS_NONAKTIF = "Nonaktifkan pengecualian status tipologi belum jelas dari skor"
TAHUN_OPNAME = list(range(2017, 2027))
KANTOR_PERTANAHAN = "Kabupaten Bone Bolango"
# urutan kolom tipologi di lembar Matriks K1, mengikuti Surat Sekjen di atas
KOLOM_MATRIKS_TIPOLOGI = ["T1.1", "T1.2", "T1.3", "T1.4", "T2.1", "T2.2", "T2.3",
                          "T2.4", "T3.1", "T3.2", "T3.3", "T4", "T5", "T6", "T7",
                          "T8", "T9"]


def opname_info(kon, tahun):
    """Baris opname_tahun untuk satu tahun, atau None bila belum dibuka."""
    return kon.execute("SELECT * FROM opname_tahun WHERE tahun = ?", (tahun,)).fetchone()


def opname_baris(kon, tahun, wilayah_id=None):
    """Baris residu "bersih" (hasil opname fisik, bukan sisa impor lama) satu tahun.

    ``wilayah_id`` (filter kolom Desa/Kelurahan) disaring di SQL karena itu
    kolom langsung di residu. Filter Petugas Input dan Status Tipologi
    dilakukan belakangan di sisi Python oleh pemanggil (lihat
    opname_halaman_tahun/opname_baris_json) karena keduanya nilai turunan
    (dari log_aktivitas dan analisis_tipologi), bukan kolom.
    """
    sql = SQL_RESIDU + " WHERE r.tahun = ? AND r.sumber = ?"
    param = [tahun, SUMBER_OPNAME]
    if wilayah_id:
        sql += " AND r.wilayah_id = ?"
        param.append(wilayah_id)
    sql += " ORDER BY w.nama_kecamatan, w.nama_desa, r.nomor_hak"
    return kon.execute(sql, param).fetchall()


def status_tampil_tipologi(r, analisis, disetujui):
    """Status tipologi FINAL satu baris untuk ditampilkan/difilter: persetujuan
    manual Admin (lihat peta_tipologi_disetujui) menimpa hasil otomatis."""
    kunci = "nomor hak %s" % (r["nomor_hak"] or r["nomor_berkas"] or "-")
    if kunci in disetujui:
        return "disetujui"
    a = analisis.get(r["id"])
    return a["status"] if a else None


def kunci_opname(kon, nomor_hak):
    """Kunci baris residu baru dari borang Opname Fisik Residu.

    Nomor hak berformat baku KKP dipakai apa adanya (sama seperti impor dan
    tanda dari katalog, lihat ``kunci_residu``) supaya impor RESIDU PTSL
    berikutnya memperbarui baris ini, bukan membuat baris kembar. Nomor lain —
    termasuk kosong, karena banyak berkas K1 lama hanya punya nomor berkas —
    dipakai kunci acak tersendiri yang praktis mustahil bentrok.
    """
    nomor = (nomor_hak or "").strip()
    if re.fullmatch(r"\d{2}(\.\d{2}){3}\.\d\.\d{5}", nomor) and not kon.execute(
            "SELECT 1 FROM residu WHERE kunci = ?", (nomor,)).fetchone():
        return nomor
    return "opname|%s" % os.urandom(8).hex()


# Pola kata/frasa kunci tiap kode tipologi, disarikan dari Lampiran I Surat
# Sekretaris Jenderal ATR/BPN Nomor HR.01/2123-100/XI/2022 (Petunjuk
# Penyelesaian K1 PTSL 2017-2021). Dipakai analisis_tipologi() untuk MENILAI
# kecocokan Tipologi Permasalahan yang sudah dipilih petugas terhadap isi
# Catatan Kekurangan/Keterangan tambahan -- tidak pernah mengubah isiannya,
# hanya menyarankan. T4 dan T9 sengaja tidak diberi pola: T4 adalah gabungan
# T2+T3 tanpa ciri kata kunci sendiri, dan T9 ("lain-lain") memang tidak
# punya kriteria selain tidak cocok T1-T8.
ATURAN_TIPOLOGI = [
    ("T1.1", ["tidak diketahui keberadaan", "tidak dapat dihubungi", "tidak bisa dihubungi",
              "tidak berada di tempat", "merantau", "menunggu kedatangan", "sudah dihubungi"]),
    ("T1.2", ["bphtb"]),
    ("T1.3", ["tidak bersedia menerima sertipikat", "tidak pernah mengajukan permohonan",
              "tidak pernah mengajukan", "tidak pernah mendaftar"]),
    ("T1.4", ["bentuk bidang tidak sesuai", "bidang tertukar", "kesalahan luas",
              "luas tidak sesuai", "luas sertipikat tidak sesuai", "selisih luas",
              "beda luas", "salah nama peserta",
              "double input", "dobel input", "data ganda", "data pemegang hak ganda",
              "kesalahan jenis hak", "nama tidak sesuai ktp", "nama pemegang hak tidak sesuai ktp",
              "nik belum ada", "nik tidak sesuai", "tempat/tanggal lahir tidak sesuai",
              "tempat tanggal lahir tidak sesuai", "nomor hak/nib salah tulis",
              "nomor hak salah tulis", "nib salah tulis", "letak desa/kecamatan tidak sesuai",
              "beda nama", "nama pemegang hak kurang", "alamat pemegang hak sudah berubah"]),
    ("T2.1", ["blanko hilang", "blanko rusak", "blanko tertukar",
              "blanko buku tanah", "surat ukur tertukar"]),
    ("T2.2", ["buku tanah belum ditandatangani", "buku tanah belum tanda tangan",
              "sertipikat belum ditandatangani", "sertifikat belum ditandatangani",
              "sertipkat belum ditandatangani", "pejabat sebelumnya belum tanda tangan",
              "pejabat belum tanda tangan", "pejabat belum ttd"]),
    ("T2.3", ["pbt dan su belum ditandatangani", "pbt belum ditandatangani",
              "su belum ditandatangani", "risalah belum tanda tangan", "risalah belum ttd"]),
    ("T2.4", ["kesalahan data fisik pada pbt", "data fisik pada pbt"]),
    ("T3.1", ["ada di bank", "dijaminkan", "jaminan bank", "pihak ketiga lainnya",
              "surat tanah di bank"]),
    ("T3.2", ["bukti penguasaan ada di peserta", "ada di peserta ptsl"]),
    ("T3.3", ["berkas belum ada", "belum ada alas hak", "alas hak belum lengkap",
              "berkas belum pernah diserahkan", "belum diserahkan kembali oleh pemohon",
              "berkas permohonan tidak ada", "fotokopi ktp", "fotokopi kartu keluarga",
              "bukti lunas pbb", "surat pernyataan penguasaan fisik",
              "surat keterangan waris", "surat tanah di bank/lampiran foto kopi",
              "surat pernyataan belum diisi", "surat pernyataan beda luas",
              "surat rekom belum ada", "surat keterangan absente",
              "surat keterangan beda batas", "akta kematian ahli waris",
              "ktp/kk ahli waris", "ahli waris", "pelepasan waris", "pernyataan waris",
              "surat waris", "formulir belum diisi", "formulir tidak diisi",
              "formulir belum lengkap"]),
    ("T5", ["hilang di kantor", "tidak ditemukan di kantor", "berkas hilang",
            "sertipikat yang telah dicetak hilang", "buku tanah hilang"]),
    ("T6", ["sengketa", "perkara"]),
    ("T7", ["tumpang tindih", "kawasan hutan", "sudah terdaftar", "aset pemerintah",
            "bumn", "bumd"]),
    ("T8", ["data fisik tidak valid", "deliniasi tidak sesuai", "delineasi tidak sesuai",
            "belah tahu", "salah bidang"]),
]
POLA_SEBUTAN_TIPOLOGI = re.compile(r"\bT([1-9](?:\.[1-4])?)\b", re.IGNORECASE)

# Catatan Kekurangan itu daftar BAKU/TETAP (lihat CATATAN_BAKU di db.py), jadi
# dipetakan LANGSUNG ke tipologi di sini -- bukan dicari kata kuncinya lewat
# ATURAN_TIPOLOGI seperti teks bebas. Ini sengaja dipisah dari pencarian kata
# kunci karena beberapa teks baku (mis. LB4 "Alas hak (surat keterangan
# tanah) belum lengkap") punya sisipan kata yang membuat frasa pencarian kata
# kunci biasa gagal cocok, sehingga baris itu selalu muncul "belum cukup
# jelas" padahal catatannya sendiri sudah sangat jelas. LB6 dipetakan ke dua
# kode (T2.2 dan T2.3) karena "tanda tangan belum lengkap" saja tidak
# menyebut dokumennya yang mana. UM4/UM5 sengaja tidak dipetakan -- catatan
# proses/administratif, tidak menunjuk satu tipologi tertentu.
CATATAN_KE_TIPOLOGI = {
    "LB1": ["T3.3"], "LB2": ["T3.3"], "LB3": ["T3.3"], "LB4": ["T3.3"],
    "LB5": ["T3.3"], "LB6": ["T2.2", "T2.3"], "LB7": ["T3.3"], "LB8": ["T3.3"],
    "PD1": ["T1.4"], "PD2": ["T1.4"], "PD3": ["T1.4"], "PD4": ["T1.4"],
    "PD5": ["T1.4"], "PD6": ["T1.4"], "PD7": ["T1.4"], "PD8": ["T1.4"],
    "UM1": ["T1.1"], "UM2": ["T1.1"], "UM3": ["T1.1"],
}


def cari_bukti_tipologi(teks):
    """Kode tipologi yang didukung SATU potong teks bebas, dengan alasannya.

    Khusus teks bebas (Keterangan tambahan) -- Catatan Kekurangan yang
    dicentang dipetakan langsung lewat CATATAN_KE_TIPOLOGI, lihat
    bukti_tipologi().
    """
    t = (teks or "").lower()
    bukti = {}
    for m in POLA_SEBUTAN_TIPOLOGI.finditer(t):
        bukti.setdefault("T" + m.group(1).upper(), []).append(
            "disebut langsung di catatan/keterangan")
    for kode, pola in ATURAN_TIPOLOGI:
        for frasa in pola:
            if frasa in t:
                bukti.setdefault(kode, []).append('frasa "%s"' % frasa)
                break
    return bukti


def bukti_tipologi(catatan_kode, catatan, peta_catatan, tidak_ditemukan=False):
    """Kumpulkan semua bukti tipologi dari SELURUH isian satu baris: tiap
    Catatan Kekurangan yang dicentang, Keterangan tambahan bebas, dan tanda
    "berkas tidak ditemukan saat diperiksa" (selalu T5) -- tidak ada satu pun
    sumber yang dilewati.

    Tiap Catatan Kekurangan dinilai DUA lapis sekaligus: lewat pemetaan tetap
    CATATAN_KE_TIPOLOGI (pasti/tidak pernah meleset karena daftarnya baku),
    DAN lewat pencarian kata kunci ATURAN_TIPOLOGI yang sama seperti teks
    bebas (jaga-jaga kalau teks bakunya kebetulan juga menyebut kode lain,
    atau pemetaan tetapnya belum lengkap). Keterangan tambahan cuma lewat
    kata kunci karena memang teks bebas. Tiap sumber dinilai TERPISAH baru
    digabung, supaya satu baris yang mencentang beberapa catatan dari
    kelompok masalah berbeda tetap ketahuan semuanya (lihat analisis_tipologi).
    """
    bukti = {}

    def tambah(sumbangan):
        for kode, alasan in sumbangan.items():
            sudah = bukti.setdefault(kode, [])
            sudah.extend(a for a in alasan if a not in sudah)

    for k in (catatan_kode or "").split(","):
        k = k.strip()
        if not k:
            continue
        teks = peta_catatan.get(k, k)
        for kode in CATATAN_KE_TIPOLOGI.get(k, []):
            tambah({kode: ['tercentang "%s"' % teks]})
        tambah(cari_bukti_tipologi(teks))
    if catatan:
        tambah(cari_bukti_tipologi(catatan))
    if tidak_ditemukan:
        tambah({"T5": ['tercentang "berkas tidak ditemukan saat diperiksa"']})
    return bukti


def analisis_tipologi(tipologi_kode, catatan_kode, catatan, peta_catatan, tidak_ditemukan=False):
    """Nilai kecocokan Tipologi Permasalahan terhadap Catatan Kekurangan/Keterangan.

    Hanya menilai berdasarkan bukti_tipologi() di atas -- tidak pernah
    mengubah ``tipologi_kode``. None bila tipologinya sendiri masih kosong
    (tidak ada yang perlu dinilai). Kembalian lain berupa dict {status,
    disarankan, alasan}; status salah satu dari:
      - "sesuai"       semua bukti yang ditemukan mendukung kode yang dipilih
      - "sebagian"     kode yang dipilih didukung bukti, TAPI ada bukti lain
                       yang menunjuk kode tambahan yang belum ikut dipilih
      - "tidak_sesuai" tidak satu pun kode yang dipilih didukung bukti
      - "tanpa_info"   catatan/keterangannya belum cukup jelas untuk dinilai
    """
    dipilih = {k.strip() for k in (tipologi_kode or "").split(",") if k.strip()}
    if not dipilih:
        return None

    bukti = bukti_tipologi(catatan_kode, catatan, peta_catatan, tidak_ditemukan)

    if not bukti:
        # T1 (T1.1-T1.4/T1) berarti berkas siap diserahkan, tidak ada
        # kendala -- jadi Catatan Kekurangan/Keterangan tambahan TIDAK wajib
        # diisi supaya baris ini tetap dianggap "sesuai". Tetap boleh diisi
        # kalau petugas mau menambahkan catatan, cuma memang tidak dipaksa.
        if dipilih and all(k == "T1" or k.startswith("T1.") for k in dipilih):
            return {"status": "sesuai", "disarankan": sorted(dipilih),
                    "alasan": ["T1 siap diserahkan, tidak wajib ada Catatan Kekurangan/Keterangan"]}
        return {"status": "tanpa_info", "disarankan": [], "alasan": []}

    cocok = sorted(dipilih & set(bukti))
    lain = sorted(set(bukti) - dipilih)
    if cocok and not lain:
        return {"status": "sesuai", "disarankan": cocok,
                "alasan": ["%s: %s" % (k, bukti[k][0]) for k in cocok]}
    if cocok and lain:
        # "disarankan" cuma kode TAMBAHAN yang belum dicentang -- kode yang
        # sudah dicentang (cocok) tidak perlu disebut lagi sebagai saran
        return {"status": "sebagian", "disarankan": lain,
                "alasan": ["%s: %s" % (k, bukti[k][0]) for k in cocok + lain]}

    urutan = sorted(bukti.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:2]
    return {"status": "tidak_sesuai", "disarankan": [k for k, _ in urutan],
            "alasan": ["%s: %s" % (k, b[0]) for k, b in urutan]}


async def opname_beranda(request: Request):
    """Daftar tahun opname: dibuka atau belum, dengan angka target/realisasi."""
    kon = db.sambung()
    dibuka = {r["tahun"]: r for r in kon.execute("SELECT * FROM opname_tahun")}
    # residu.tahun berkolom TEXT (format bebas dari impor lama), jadi disamakan
    # ke int di sini supaya cocok dengan kunci TAHUN_OPNAME — tanpa ini,
    # GROUP BY mengembalikan "2019" (teks) yang tidak pernah == 2019 (int)
    masuk = {}
    for r in kon.execute(
            "SELECT tahun, COUNT(*) n FROM residu WHERE sumber = ? GROUP BY tahun",
            (SUMBER_OPNAME,)):
        try:
            masuk[int(r["tahun"])] = r["n"]
        except (TypeError, ValueError):
            pass
    kon.close()
    tahun_list = [{"tahun": t, "dibuka": dibuka.get(t), "jumlah": masuk.get(t, 0)}
                  for t in TAHUN_OPNAME]
    total = {
        "target_k1": sum((t["dibuka"]["target_k1"] or 0) for t in tahun_list if t["dibuka"]),
        "realisasi_k1": sum((t["dibuka"]["realisasi_k1"] or 0) for t in tahun_list if t["dibuka"]),
        "jumlah": sum(t["jumlah"] for t in tahun_list),
    }
    return templates.TemplateResponse(request, "opname.html", konteks(
        request, tahun_list=tahun_list, tahun_opname=TAHUN_OPNAME, total=total,
        tersimpan=request.query_params.get("tersimpan")))


async def opname_buka(request: Request):
    """Buka satu tahun untuk opname (atau langsung lanjut bila sudah dibuka)."""
    form = await request.form()
    if cakupan(request) is not None:
        try:
            tahun = int(form.get("tahun"))
        except (TypeError, ValueError):
            tahun = 0
        kon = db.sambung()
        sudah = opname_info(kon, tahun) is not None if tahun in TAHUN_OPNAME else False
        kon.close()
        if not sudah:
            return tolak(request, "Membuka tahun opname baru hanya bisa dilakukan "
                                  "Admin atau Petugas.")
    try:
        tahun = int(form.get("tahun"))
        if tahun not in TAHUN_OPNAME:
            raise ValueError
    except (TypeError, ValueError):
        return tolak(request, "Tahun opname tidak sah.")

    kon = db.sambung()
    if opname_info(kon, tahun) is None:
        def angka(nama):
            t = (form.get(nama) or "").strip().replace(".", "")
            return int(t) if t.isdigit() else None
        kon.execute(
            "INSERT INTO opname_tahun (tahun, target_k1, realisasi_k1, "
            "dibuka_oleh, dibuka_pada) VALUES (?,?,?,?,?)",
            (tahun, angka("target_k1"), angka("realisasi_k1"),
             petugas_aktif(request) or None, sekarang()))
        tulis_log(kon, petugas_aktif(request), "Buka opname fisik residu %d" % tahun,
                  None, None)
        kon.commit()
    kon.close()
    return RedirectResponse("/opname/%d?tersimpan=1" % tahun, status_code=303)


async def opname_ubah_target(request: Request):
    """Admin: koreksi target/realisasi K1 tahun yang sudah dibuka.

    Hanya menyentuh opname_tahun, tidak pernah tabel residu — aman dijalankan
    sementara petugas lain sedang aktif mengisi baris opname tahun yang sama.
    """
    if not is_admin(request):
        return tolak(request, "Mengubah target/realisasi K1 hanya bisa dilakukan oleh Admin.")
    tahun = request.path_params["tahun"]
    if tahun not in TAHUN_OPNAME:
        return tolak(request, "Tahun opname tidak sah.")
    kon = db.sambung()
    if opname_info(kon, tahun) is None:
        kon.close()
        return tolak(request, "Tahun ini belum dibuka untuk opname.")
    form = await request.form()

    def angka(nama):
        t = (form.get(nama) or "").strip().replace(".", "")
        return int(t) if t.isdigit() else None
    kon.execute("UPDATE opname_tahun SET target_k1 = ?, realisasi_k1 = ? WHERE tahun = ?",
                (angka("target_k1"), angka("realisasi_k1"), tahun))
    tulis_log(kon, petugas_aktif(request), "Ubah target/realisasi opname %d" % tahun,
              None, None)
    kon.commit()
    kon.close()
    return RedirectResponse("/opname?tersimpan=1", status_code=303)


def muat_baris_opname(kon, tahun, query):
    """Baris opname satu tahun + status turunannya, disaring sesuai query
    params Desa/Petugas/Status.

    Dipakai bersama oleh opname_halaman_tahun dan opname_baris_json supaya
    tampilan pertama dan pembaruan berkala (polling) selalu konsisten. Filter
    Desa disaring di SQL (lihat opname_baris); filter Petugas Input dan Status
    Tipologi disaring belakangan di Python karena keduanya nilai turunan.
    """
    wid = query.get("wilayah_id")
    wilayah_id = int(wid) if (wid or "").isdigit() else None
    baris = opname_baris(kon, tahun, wilayah_id)
    peta_catatan = {c["kode"]: c["teks"] for c in daftar_catatan(kon, semua=True)}
    analisis = {r["id"]: analisis_tipologi(r["tipologi"], r["catatan_kode"], r["catatan"],
                                           peta_catatan, bool(r["tidak_ditemukan"]))
                for r in baris}
    petugas_input = peta_petugas_input(kon, tahun)
    disetujui = peta_tipologi_disetujui(kon, tahun)

    petugas_f = (query.get("petugas") or "").strip()
    status_f = (query.get("status") or "").strip()
    if petugas_f:
        baris = [r for r in baris if petugas_input.get(
            "nomor hak %s" % (r["nomor_hak"] or r["nomor_berkas"] or "-")) == petugas_f]
    if status_f:
        baris = [r for r in baris
                 if (status_tampil_tipologi(r, analisis, disetujui) or "kosong") == status_f]
    return baris, peta_catatan, analisis, petugas_input, disetujui


async def opname_halaman_tahun(request: Request):
    """Borang isian + daftar bersih baris opname satu tahun."""
    tahun = request.path_params["tahun"]
    if tahun not in TAHUN_OPNAME:
        return tolak(request, "Tahun opname tidak tersedia.")
    kon = db.sambung()
    info = opname_info(kon, tahun)
    if info is None:
        kon.close()
        return RedirectResponse("/opname", status_code=303)
    baris, peta_catatan, analisis, petugas_input, disetujui = muat_baris_opname(
        kon, tahun, request.query_params)
    # total SELALU dihitung tanpa filter -- "Sudah diinput di sini" harus tetap
    # mencerminkan jumlah sungguhan, bukan ikut menyusut saat sedang difilter
    total_jumlah = kon.execute(
        "SELECT COUNT(*) AS c FROM residu WHERE tahun = ? AND sumber = ?",
        (tahun, SUMBER_OPNAME)).fetchone()["c"]
    wilayah = kon.execute(
        "SELECT id, nama_kecamatan, nama_desa FROM wilayah "
        "ORDER BY nama_kecamatan, nama_desa").fetchall()
    daftar_hak = kon.execute("SELECT kode, nama FROM jenis_hak ORDER BY kode").fetchall()
    daftar_tipologi = kon.execute(
        "SELECT kode, kelompok, nama FROM tipologi ORDER BY urut").fetchall()
    grup_catatan = kelompokkan_catatan(daftar_catatan(kon))
    daftar_petugas_input = sorted(set(peta_petugas_input(kon, tahun).values()))
    kon.close()
    return templates.TemplateResponse(request, "opname_tahun.html", konteks(
        request, tahun=tahun, info=info, baris=baris, jumlah=total_jumlah,
        jumlah_tampil=len(baris),
        wilayah=wilayah, daftar_hak=daftar_hak, daftar_tipologi=daftar_tipologi,
        grup_catatan=grup_catatan, peta_catatan=peta_catatan, analisis=analisis,
        petugas_input=petugas_input, disetujui=disetujui,
        daftar_petugas_input=daftar_petugas_input,
        status_tampil=status_tampil_tipologi,
        filter_petugas=request.query_params.get("petugas") or "",
        filter_wilayah_id=request.query_params.get("wilayah_id") or "",
        filter_status=request.query_params.get("status") or "",
        tersimpan=request.query_params.get("tersimpan"),
        galat=request.query_params.get("galat")))


async def opname_baris_json(request: Request):
    """Baris opname terkini satu tahun, untuk pembaruan tabel berkala (polling)."""
    tahun = request.path_params["tahun"]
    kon = db.sambung()
    baris, peta_catatan, analisis, petugas_input, disetujui = muat_baris_opname(
        kon, tahun, request.query_params)
    total_jumlah = kon.execute(
        "SELECT COUNT(*) AS c FROM residu WHERE tahun = ? AND sumber = ?",
        (tahun, SUMBER_OPNAME)).fetchone()["c"]
    kon.close()
    html = templates.get_template("bagian_opname_baris.html").render(
        baris=baris, tahun=tahun, peta_catatan=peta_catatan, analisis=analisis,
        petugas_input=petugas_input, disetujui=disetujui, status_tampil=status_tampil_tipologi,
        admin=is_admin(request), boleh_kec=lambda kec: boleh_kec(request, kec))
    return JSONResponse({"jumlah": len(baris), "total": total_jumlah, "html": html})


def baris_borang_opname(request, r):
    """Satu baris residu sebagai isian borang Opname (pencarian & cek ganda).

    ``opname`` = sudah tercatat di Opname, jadi harus DIUBAH, bukan ditambah
    lagi; ``boleh`` = berada di wilayah kerja akun ini."""
    kec = r["nama_kecamatan"] or r["kecamatan_teks"]
    return {
        "id": r["id"],
        "opname": r["sumber"] == SUMBER_OPNAME,
        "boleh": boleh_kec(request, kec),
        "tahun": r["tahun"],
        "nomor_berkas": r["nomor_berkas"],
        "nomor_hak": r["nomor_hak"] or r["nomor_hak_asli"],
        "wilayah_id": r["wilayah_id"],
        "nama_desa": r["nama_desa"] or r["desa_teks"],
        "nama_kecamatan": kec,
        "jenis_hak": r["jenis_hak"],
        "nama_pemegang": r["nama_pemegang"],
        "luas": r["luas"],
        "sudah_diserahkan": r["sudah_diserahkan"],
        "tipologi": r["tipologi"],
        "catatan_kode": r["catatan_kode"],
        "catatan": r["catatan"],
    }


async def opname_cari_json(request: Request):
    """Pencarian baris residu yang sudah ada (riwayat), untuk mengisi borang otomatis."""
    q = (request.query_params.get("q") or "").strip()
    if len(q) < 2:
        return JSONResponse([])
    kon = db.sambung()
    baris = kon.execute(
        SQL_RESIDU + " WHERE (r.nomor_hak LIKE ? OR r.nomor_hak_asli LIKE ? "
        "OR r.nomor_berkas LIKE ?) ORDER BY (r.sumber = ?) DESC, r.tahun DESC LIMIT 15",
        ["%" + q + "%", "%" + q + "%", "%" + q + "%", SUMBER_OPNAME]).fetchall()
    kon.close()
    return JSONResponse([baris_borang_opname(request, r) for r in baris])


async def opname_cek_tipologi(request: Request):
    """Cek kecocokan Tipologi Permasalahan vs Catatan Kekurangan/Keterangan
    langsung dari isian borang, SEBELUM baris disimpan -- dipakai tombol "Cek
    Tipologi" di sebelah Save/Bersihkan borang pada borang Tambah/Ubah baris,
    supaya petugas bisa mengecek lebih dulu tanpa harus Save dulu.
    """
    kon = db.sambung()
    form = await request.form()
    tipologi = kode_tipologi(kon, form)
    catatan_kode = kode_catatan(kon, form)
    catatan = (form.get("catatan") or "").strip()[:500] or None
    peta_catatan = {c["kode"]: c["teks"] for c in daftar_catatan(kon, semua=True)}
    kon.close()
    a = analisis_tipologi(tipologi, catatan_kode, catatan, peta_catatan)
    return JSONResponse(a or {"status": None, "disarankan": [], "alasan": []})


def cari_opname_ganda(kon, wilayah_id, tahun, nomor_berkas, nama_pemegang):
    """Baris Opname yang sudah memuat berkas yang sama (desa, tahun, nomor
    berkas, nama pemegang -- aturan yang sama dengan kunci_gabung), atau None."""
    k = kunci_gabung({"nomor_berkas": nomor_berkas, "tahun": str(tahun),
                      "nama_pemegang": nama_pemegang, "wilayah_id": wilayah_id,
                      "desa_teks": None})
    if k is None:
        return None
    for r in kon.execute(
            SQL_RESIDU + " WHERE r.sumber = ? AND r.wilayah_id = ? ORDER BY r.id",
            (SUMBER_OPNAME, wilayah_id)).fetchall():
        if kunci_gabung(r) == k:
            return r
    return None


def pesan_opname_ganda(r):
    pada = (r["diubah_pada"] or "")[:10]
    return ("Berkas %s atas nama %s sudah tercatat (terakhir diubah %s%s), jadi "
            "tidak ditambahkan lagi sebagai baris baru."
            % (r["nomor_berkas"], r["nama_pemegang"], r["diubah_oleh"] or "petugas lain",
               ", " + pada if pada else ""))


async def opname_cek_ganda(request: Request):
    """Dipanggil borang Tambah baris sebelum menyimpan: bila berkasnya sudah
    tercatat, borang beralih ke mode Ubah pada baris itu dan isian yang sudah
    diketik petugas tetap dipakai (tidak hilang, tidak jadi baris ganda)."""
    tahun = request.path_params["tahun"]
    form = await request.form()
    wid = form.get("wilayah_id") or ""
    kon = db.sambung()
    r = cari_opname_ganda(kon, int(wid), tahun, form.get("nomor_berkas"),
                          form.get("nama_pemegang")) if wid.isdigit() else None
    kon.close()
    if r is None:
        return JSONResponse({"baris": None})
    return JSONResponse({"baris": baris_borang_opname(request, r),
                         "pesan": pesan_opname_ganda(r)})


async def opname_simpan_baris(request: Request):
    """Simpan satu baris baru hasil opname fisik ke tabel residu."""
    tahun = request.path_params["tahun"]
    if tahun not in TAHUN_OPNAME:
        return tolak(request, "Tahun opname tidak sah.")
    kon = db.sambung()
    if opname_info(kon, tahun) is None:
        kon.close()
        return tolak(request, "Tahun ini belum dibuka untuk opname.")
    form = await request.form()

    wid = form.get("wilayah_id")
    w = kon.execute(
        "SELECT id, nama_desa, nama_kecamatan FROM wilayah WHERE id = ?",
        (int(wid),)).fetchone() if (wid or "").isdigit() else None
    jh = kon.execute("SELECT nama FROM jenis_hak WHERE kode = ?",
                     (form.get("jenis_hak") or "",)).fetchone()
    nomor_berkas = (form.get("nomor_berkas") or "").strip()[:100] or None
    nomor_hak = (form.get("nomor_hak") or "").strip()[:100] or None
    nama_pemegang = (form.get("nama_pemegang") or "").strip()[:200] or None
    sudah = 1 if form.get("sudah_diserahkan") == "1" else 0
    # keduanya boleh mencentang lebih dari satu kode, mis. berkas yang sama
    # bermasalah di T2.2 dan T3.3 sekaligus (lihat kode_tipologi/kode_catatan)
    tipologi = kode_tipologi(kon, form)
    catatan_kode = kode_catatan(kon, form)
    catatan = (form.get("catatan") or "").strip()[:500] or None

    galat, luas = None, None
    if w is None:
        galat = "Desa/Kelurahan belum dipilih."
    elif not boleh_kec(request, w["nama_kecamatan"]):
        galat = pesan_luar_wilayah(request).replace("Berkas ini", "Desa ini")
    elif jh is None:
        galat = "Jenis hak belum dipilih."
    elif not nomor_hak and not nomor_berkas:
        galat = "Isi Nomor Hak atau Nomor Berkas, minimal salah satu."
    else:
        try:
            luas = baca_luas(form.get("luas"))
        except ValueError as e:
            galat = str(e)
    if galat:
        kon.close()
        return RedirectResponse(
            "/opname/%d?galat=%s" % (tahun, quote(galat, safe="")), status_code=303)
    # pengaman bila cek-ganda di borang terlewat: buka baris yang sudah ada
    lama = cari_opname_ganda(kon, w["id"], tahun, nomor_berkas, nama_pemegang)
    if lama is not None:
        kon.close()
        return RedirectResponse("/opname/%d?ubah=%d&galat=%s" % (
            tahun, lama["id"], quote(pesan_opname_ganda(lama), safe="")), status_code=303)

    siapa = petugas_aktif(request)
    bidang_id = None
    if nomor_hak:
        b = kon.execute(
            "SELECT b.id FROM bidang b LEFT JOIN residu r ON r.bidang_id = b.id "
            "WHERE b.nomor_hak = ? AND r.id IS NULL", (nomor_hak,)).fetchone()
        bidang_id = b["id"] if b else None

    kon.execute(
        "INSERT INTO residu (kunci, bidang_id, wilayah_id, tahun, nomor_berkas, "
        "nomor_hak, nomor_hak_asli, jenis_hak, jenis_hak_teks, desa_teks, "
        "kecamatan_teks, nama_pemegang, luas, sudah_diserahkan, tipologi, "
        "catatan_kode, catatan, status, sumber, diimpor_pada, diubah_oleh, "
        "diubah_pada) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (kunci_opname(kon, nomor_hak), bidang_id, w["id"], tahun, nomor_berkas,
         nomor_hak, nomor_hak, form.get("jenis_hak"), jh["nama"], w["nama_desa"],
         w["nama_kecamatan"], nama_pemegang, luas, sudah, tipologi, catatan_kode,
         catatan, "Belum Ditindaklanjuti", SUMBER_OPNAME, sekarang(), siapa or None,
         sekarang()))
    tulis_log(kon, siapa, "%s %d" % (AKSI_TAMBAH_OPNAME, tahun), bidang_id,
             "nomor hak %s" % (nomor_hak or nomor_berkas or "-"))
    kon.commit()
    kon.close()
    return RedirectResponse("/opname/%d?tersimpan=1" % tahun, status_code=303)


async def opname_ubah_baris(request: Request):
    """Ubah baris opname yang sudah diinput (nomor, tipologi, catatan, dst).

    Hanya mengubah isian baris, tidak pernah mengubah siapa pencatat aslinya
    (lihat peta_petugas_input) -- dicatat lewat aksi log TERPISAH dari
    AKSI_TAMBAH_OPNAME supaya tidak ikut terhitung dua kali di skor Rekap
    Petugas.
    """
    tahun = request.path_params["tahun"]
    rid = request.path_params["residu_id"]
    if tahun not in TAHUN_OPNAME:
        return tolak(request, "Tahun opname tidak sah.")
    kon = db.sambung()
    r = kon.execute("SELECT id, sumber, bidang_id FROM residu WHERE id = ? AND tahun = ?",
                    (rid, tahun)).fetchone()
    if r is None or r["sumber"] != SUMBER_OPNAME:
        kon.close()
        return tolak(request, "Baris ini tidak bisa diubah dari sini.")
    if not boleh_kec(request, kec_residu(kon, rid)):
        kon.close()
        return tolak(request, pesan_luar_wilayah(request))
    form = await request.form()

    wid = form.get("wilayah_id")
    w = kon.execute(
        "SELECT id, nama_desa, nama_kecamatan FROM wilayah WHERE id = ?",
        (int(wid),)).fetchone() if (wid or "").isdigit() else None
    jh = kon.execute("SELECT nama FROM jenis_hak WHERE kode = ?",
                     (form.get("jenis_hak") or "",)).fetchone()
    nomor_berkas = (form.get("nomor_berkas") or "").strip()[:100] or None
    nomor_hak = (form.get("nomor_hak") or "").strip()[:100] or None
    nama_pemegang = (form.get("nama_pemegang") or "").strip()[:200] or None
    sudah = 1 if form.get("sudah_diserahkan") == "1" else 0
    tipologi = kode_tipologi(kon, form)
    catatan_kode = kode_catatan(kon, form)
    catatan = (form.get("catatan") or "").strip()[:500] or None

    galat, luas = None, None
    if w is None:
        galat = "Desa/Kelurahan belum dipilih."
    elif not boleh_kec(request, w["nama_kecamatan"]):
        galat = pesan_luar_wilayah(request).replace("Berkas ini", "Desa ini")
    elif jh is None:
        galat = "Jenis hak belum dipilih."
    elif not nomor_hak and not nomor_berkas:
        galat = "Isi Nomor Hak atau Nomor Berkas, minimal salah satu."
    else:
        try:
            luas = baca_luas(form.get("luas"))
        except ValueError as e:
            galat = str(e)
    if galat:
        kon.close()
        return RedirectResponse(
            "/opname/%d?galat=%s" % (tahun, quote(galat, safe="")), status_code=303)

    siapa = petugas_aktif(request)
    kon.execute(
        "UPDATE residu SET wilayah_id = ?, nomor_berkas = ?, nomor_hak = ?, "
        "nomor_hak_asli = ?, jenis_hak = ?, jenis_hak_teks = ?, desa_teks = ?, "
        "kecamatan_teks = ?, nama_pemegang = ?, luas = ?, sudah_diserahkan = ?, "
        "tipologi = ?, catatan_kode = ?, catatan = ?, diubah_oleh = ?, diubah_pada = ? "
        "WHERE id = ?",
        (w["id"], nomor_berkas, nomor_hak, nomor_hak, form.get("jenis_hak"), jh["nama"],
         w["nama_desa"], w["nama_kecamatan"], nama_pemegang, luas, sudah, tipologi,
         catatan_kode, catatan, siapa or None, sekarang(), rid))
    tulis_log(kon, siapa, "Ubah baris opname fisik residu %d" % tahun,
             r["bidang_id"], "nomor hak %s" % (nomor_hak or nomor_berkas or "-"))
    kon.commit()
    kon.close()
    return RedirectResponse("/opname/%d?tersimpan=1" % tahun, status_code=303)


async def opname_hapus_baris(request: Request):
    """Hapus satu baris opname; hanya baris dari menu ini yang boleh dihapus."""
    tahun = request.path_params["tahun"]
    rid = request.path_params["residu_id"]
    kon = db.sambung()
    r = kon.execute("SELECT id, sumber, nomor_hak, bidang_id FROM residu "
                    "WHERE id = ? AND tahun = ?", (rid, tahun)).fetchone()
    if r is None or r["sumber"] != SUMBER_OPNAME:
        kon.close()
        return JSONResponse({"ok": False, "pesan": "Baris ini tidak bisa dihapus dari sini."},
                            status_code=400)
    if not boleh_kec(request, kec_residu(kon, rid)):
        kon.close()
        return JSONResponse({"ok": False, "pesan": pesan_luar_wilayah(request)},
                            status_code=403)
    kon.execute("DELETE FROM residu WHERE id = ?", (rid,))
    tulis_log(kon, petugas_aktif(request), "Hapus baris opname fisik residu %d" % tahun,
             r["bidang_id"], "nomor hak %s" % (r["nomor_hak"] or "-"))
    kon.commit()
    kon.close()
    return JSONResponse({"ok": True})


def peta_petugas_input(kon, tahun):
    """Nomor hak/berkas -> petugas yang pertama kali menginput baris itu.

    Sama seperti hitung_rekap_petugas(), ini dibaca dari log_aktivitas bukan
    dari residu.diubah_oleh -- supaya kolom "Petugas Input" tetap benar walau
    baris itu belakangan diedit (lihat opname_ubah_baris) oleh orang lain.
    """
    peta = {}
    for log in kon.execute(
            "SELECT petugas, rincian FROM log_aktivitas WHERE aksi = ? ORDER BY id",
            ("%s %d" % (AKSI_TAMBAH_OPNAME, tahun),)):
        peta.setdefault(log["rincian"], log["petugas"] or "-")
    return peta


def peta_tipologi_disetujui(kon, tahun):
    """Nomor hak/berkas -> (petugas, waktu) baris yang status tipologinya
    sedang disetujui manual oleh Admin (menimpa hasil analisis_tipologi
    otomatis jadi "disetujui admin", berdasarkan keputusan manusia).

    Disimpan sebagai log_aktivitas (bukan kolom baru), sama seperti
    peta_petugas_input di atas -- status TERKINI ditentukan oleh log
    Setujui/Batalkan yang paling baru untuk kunci itu, supaya riwayat
    persetujuannya tetap lengkap dan tidak perlu migrasi skema.
    """
    peta = {}
    for log in kon.execute(
            "SELECT aksi, rincian, petugas, waktu FROM log_aktivitas "
            "WHERE aksi IN (?, ?) ORDER BY id",
            ("%s %d" % (AKSI_SETUJUI_TIPOLOGI, tahun),
             "%s %d" % (AKSI_BATAL_SETUJUI_TIPOLOGI, tahun))):
        if log["aksi"].startswith(AKSI_SETUJUI_TIPOLOGI):
            peta[log["rincian"]] = (log["petugas"] or "-", log["waktu"])
        else:
            peta.pop(log["rincian"], None)
    return peta


def peta_petugas_input_semua(kon):
    """peta_petugas_input() untuk SEMUA tahun sekaligus; kunci (tahun, rincian)
    -- bukan cuma rincian -- karena nomor hak/berkas yang sama bisa muncul di
    tahun opname yang berbeda. Dipakai opname_baris_petugas() (rincian per
    petugas, lintas tahun).
    """
    peta = {}
    for log in kon.execute(
            "SELECT aksi, petugas, rincian FROM log_aktivitas WHERE aksi LIKE ? ORDER BY id",
            (AKSI_TAMBAH_OPNAME + " %",)):
        tahun = log["aksi"][-4:]
        peta.setdefault((tahun, log["rincian"]), log["petugas"] or "-")
    return peta


def peta_tipologi_disetujui_semua(kon):
    """peta_tipologi_disetujui() untuk SEMUA tahun sekaligus; kunci
    (tahun, rincian). Dipakai opname_baris_petugas() (rincian per petugas,
    lintas tahun).
    """
    peta = {}
    for log in kon.execute(
            "SELECT aksi, rincian, petugas, waktu FROM log_aktivitas "
            "WHERE aksi LIKE ? OR aksi LIKE ? ORDER BY id",
            (AKSI_SETUJUI_TIPOLOGI + " %", AKSI_BATAL_SETUJUI_TIPOLOGI + " %")):
        tahun = log["aksi"][-4:]
        if log["aksi"].startswith(AKSI_SETUJUI_TIPOLOGI):
            peta[(tahun, log["rincian"])] = (log["petugas"] or "-", log["waktu"])
        else:
            peta.pop((tahun, log["rincian"]), None)
    return peta


def peta_residu_opname(kon):
    """(tahun TEXT, "nomor hak <kunci>") -> baris residu, untuk SEMUA baris
    Opname Fisik Residu (semua tahun) -- dipakai untuk mencocokkan baris
    log_aktivitas (yang cuma punya teks rincian) balik ke baris aslinya, oleh
    hitung_rekap_petugas (filter kualitas) dan opname_baris_petugas (rincian
    per petugas).
    """
    peta = {}
    for r in kon.execute(SQL_RESIDU + " WHERE r.sumber = ?", (SUMBER_OPNAME,)):
        kunci = r["nomor_hak"] or r["nomor_berkas"] or "-"
        peta[(r["tahun"], "nomor hak %s" % kunci)] = r
    return peta


def opname_baris_petugas(kon, petugas):
    """Semua baris opname (lintas tahun) yang PERTAMA KALI diinput oleh satu
    petugas -- dipakai halaman rincian per petugas di Rekap Petugas, supaya
    bisa diperiksa langsung baris-baris mana saja yang pernah diinput orang
    itu, selengkap tabel Opname Fisik Residu per tahun (kolom No. s.d. Aksi).
    """
    asal = peta_petugas_input_semua(kon)
    residu = peta_residu_opname(kon)
    kunci_milik = [k for k, p in asal.items() if p == petugas]
    baris = [residu[k] for k in kunci_milik if k in residu]
    baris.sort(key=lambda r: (r["tahun"], r["nama_kecamatan"] or "", r["nama_desa"] or "",
                              r["nomor_hak"] or ""), reverse=True)
    return baris


def filter_kualitas_aktif(kon):
    """True kalau Admin sedang mengaktifkan pengecualian baris berstatus
    tipologi "belum jelas" dari skor Rekap Petugas (lihat hitung_rekap_petugas)
    -- supaya peringkat tidak cuma soal kuantitas, tapi juga kualitas analisis
    tipologinya. Status TERKINI dari log aksi Aktifkan/Nonaktifkan yang
    PALING BARU, sama seperti pola Setujui/Batalkan Tipologi -- tidak perlu
    kolom/tabel baru.
    """
    log = kon.execute(
        "SELECT aksi FROM log_aktivitas WHERE aksi IN (?, ?) ORDER BY id DESC LIMIT 1",
        (AKSI_FILTER_KUALITAS_AKTIF, AKSI_FILTER_KUALITAS_NONAKTIF)).fetchone()
    return bool(log) and log["aksi"] == AKSI_FILTER_KUALITAS_AKTIF


async def opname_filter_kualitas_toggle(request: Request):
    """Admin: aktifkan/nonaktifkan pengecualian baris berstatus tipologi
    "belum jelas" dari skor Rekap Petugas."""
    if not is_admin(request):
        return tolak(request, "Mengubah filter kualitas hanya bisa dilakukan oleh Admin.")
    kon = db.sambung()
    aktif = filter_kualitas_aktif(kon)
    siapa = petugas_aktif(request)
    tulis_log(kon, siapa,
             AKSI_FILTER_KUALITAS_NONAKTIF if aktif else AKSI_FILTER_KUALITAS_AKTIF)
    kon.commit()
    kon.close()
    return RedirectResponse("/opname/rekap?tersimpan=1", status_code=303)


async def opname_setujui_tipologi(request: Request):
    """Admin: setujui/batalkan status tipologi satu baris secara manual.

    Dipakai kalau hasil analisis otomatis bilang "tidak sesuai"/"belum
    jelas" padahal menurut Admin, berdasarkan pertimbangan manusia, tipologi
    yang dipilih petugas sudah tepat. Tidak pernah mengubah isian tipologi
    itu sendiri -- cuma menimpa TAMPILAN status jadi "disetujui admin".
    """
    if not is_admin(request):
        return tolak(request, "Menyetujui tipologi hanya bisa dilakukan oleh Admin.")
    tahun = request.path_params["tahun"]
    rid = request.path_params["residu_id"]
    kon = db.sambung()
    r = kon.execute(
        "SELECT id, sumber, bidang_id, nomor_hak, nomor_berkas FROM residu "
        "WHERE id = ? AND tahun = ?", (rid, tahun)).fetchone()
    if r is None or r["sumber"] != SUMBER_OPNAME:
        kon.close()
        return JSONResponse(
            {"ok": False, "pesan": "Baris ini bukan dari Opname Fisik Residu."}, status_code=400)
    kunci = "nomor hak %s" % (r["nomor_hak"] or r["nomor_berkas"] or "-")
    sedang_disetujui = kunci in peta_tipologi_disetujui(kon, tahun)
    siapa = petugas_aktif(request)
    if sedang_disetujui:
        tulis_log(kon, siapa, "%s %d" % (AKSI_BATAL_SETUJUI_TIPOLOGI, tahun),
                 r["bidang_id"], kunci)
        disetujui = False
    else:
        tulis_log(kon, siapa, "%s %d" % (AKSI_SETUJUI_TIPOLOGI, tahun), r["bidang_id"], kunci)
        disetujui = True
    kon.commit()
    kon.close()
    return JSONResponse({"ok": True, "disetujui": disetujui})


AKSI_TIPOLOGI_MASSAL = "Tetapkan tipologi tunggal opname fisik residu"
BATAS_TIPOLOGI_MASSAL = 500


async def opname_tipologi_massal(request: Request):
    """Admin: tetapkan tipologi banyak baris opname sekaligus.

    Body JSON {"perubahan": [{"id", "lama", "baru"}, ...]}. Hanya kolom
    tipologi yang diubah, dan hanya bila tipologi baris itu SAAT INI masih
    sama persis dengan "lama" -- supaya isian petugas yang masuk sesudah
    daftar perubahan disusun tidak tertimpa. Nilai lama -> baru dicatat di
    log_aktivitas per baris, jadi tipologi asli tidak hilang.
    """
    if not is_admin(request):
        return JSONResponse({"ok": False, "pesan": "Hanya Admin."}, status_code=403)
    try:
        perubahan = (await request.json())["perubahan"]
        assert isinstance(perubahan, list) and len(perubahan) <= BATAS_TIPOLOGI_MASSAL
    except Exception:
        return JSONResponse({"ok": False, "pesan": "Format perubahan tidak sah (maks %d baris)."
                             % BATAS_TIPOLOGI_MASSAL}, status_code=400)
    kon = db.sambung()
    sah = {t["kode"] for t in kon.execute("SELECT kode FROM tipologi")}
    siapa = petugas_aktif(request)
    diubah, dilewati = 0, []
    for p in perubahan:
        rid = p.get("id")
        lama = (p.get("lama") or "").strip()
        baru = (p.get("baru") or "").strip()
        r = kon.execute("SELECT id, sumber, tahun, tipologi, bidang_id, nomor_hak, nomor_berkas "
                        "FROM residu WHERE id = ?", (rid,)).fetchone()
        if r is None or r["sumber"] != SUMBER_OPNAME:
            dilewati.append({"id": rid, "alasan": "bukan baris opname"})
        elif baru not in sah:
            dilewati.append({"id": rid, "alasan": "kode baru tidak dikenal"})
        elif (r["tipologi"] or "").strip() != lama:
            dilewati.append({"id": rid, "alasan": "tipologi sudah berubah sejak dibaca"})
        elif lama != baru:
            kon.execute("UPDATE residu SET tipologi = ?, diubah_oleh = ?, diubah_pada = ? "
                        "WHERE id = ?", (baru, siapa or None, sekarang(), rid))
            tulis_log(kon, siapa, "%s %s" % (AKSI_TIPOLOGI_MASSAL, r["tahun"]), r["bidang_id"],
                      "nomor hak %s: %s -> %s" % (r["nomor_hak"] or r["nomor_berkas"] or "-",
                                                  lama or "(kosong)", baru))
            diubah += 1
    kon.commit()
    kon.close()
    return JSONResponse({"ok": True, "diubah": diubah, "dilewati": dilewati})


def muat_kecuali(kon):
    """Aturan pengecualian skor Admin, plus baris log yang harus dilewati.

    Tiap aturan mengecualikan satu desa dan/atau satu nomor berkas pada satu
    tahun. Baris log yang harus dilewati dicari lewat baris residu opname yang
    SAAT INI cocok dengan aturan itu (bukan lewat bidang_id, yang biasanya
    kosong untuk baris opname) — kuncinya teks "rincian" log, persis seperti
    yang ditulis tulis_log() saat baris itu dibuat (lihat opname_simpan_baris).
    Baris di menu Opname Fisik Residu dan hitungan "Sudah diinput" di sana
    sama sekali tidak tersentuh; ini cuma menyaring skor Rekap Petugas.
    """
    aturan = kon.execute(
        "SELECT k.*, w.nama_desa, w.nama_kecamatan FROM opname_kecuali k "
        "LEFT JOIN wilayah w ON w.id = k.wilayah_id ORDER BY k.tahun, k.id").fetchall()
    dilewati = set()
    for a in aturan:
        syarat, par = ["sumber = ?", "tahun = ?"], [SUMBER_OPNAME, str(a["tahun"])]
        if a["wilayah_id"]:
            syarat.append("wilayah_id = ?")
            par.append(a["wilayah_id"])
        if a["nomor_berkas"]:
            syarat.append("nomor_berkas = ?")
            par.append(a["nomor_berkas"])
        for r in kon.execute(
                "SELECT nomor_hak, nomor_berkas FROM residu WHERE " + " AND ".join(syarat), par):
            kunci = r["nomor_hak"] or r["nomor_berkas"] or "-"
            dilewati.add((str(a["tahun"]), "nomor hak %s" % kunci))
    return aturan, dilewati


def peta_kategori_petugas(kon):
    """nama petugas -> "Magang" kalau akun pemilik nama itu memakai username
    yang berakhiran "_magang", selebihnya "Pegawai" (termasuk nama yang sudah
    tidak punya akun lagi, supaya tetap muncul di papan peringkat). Dipakai
    memisah papan peringkat Rekap Petugas jadi dua kelompok terpisah.
    """
    peta = {}
    for p in kon.execute("SELECT nama, username FROM petugas"):
        peta[p["nama"]] = "Magang" if (p["username"] or "").lower().endswith("_magang") else "Pegawai"
    return peta


def hitung_rekap_petugas(kon):
    """Rekap per petugas: berapa baris opname yang sudah diinput tiap orang.

    Sumbernya log_aktivitas, bukan kolom residu.diubah_oleh — diubah_oleh ikut
    tertimpa setiap kali baris itu disentuh lagi dari menu lain (mis. centang
    blanko atau Ubah di Daftar Residu), sehingga siapa yang benar-benar mengisi
    baris itu lewat Opname Fisik Residu jadi tidak ketahuan lagi. Baris log
    "Tambah baris ..." dicatat sekali saat baris itu pertama kali dibuat dan
    tidak pernah berubah lagi, jadi tetap benar siapa pengisinya walau baris
    residunya belakangan diedit orang lain — atau sudah dihapus lagi.

    Baris yang cocok dengan aturan opname_kecuali (lihat muat_kecuali) tidak
    ikut dihitung di sini -- murni koreksi skor atas permintaan Admin, tidak
    memengaruhi hitungan di menu Opname Fisik Residu sama sekali. Begitu juga
    baris berstatus tipologi "belum jelas" KALAU filter_kualitas_aktif()
    sedang dinyalakan Admin -- supaya peringkat bukan cuma soal kuantitas,
    tapi juga kualitas analisis tipologinya. Status tipologinya dinilai ULANG
    di sini (bukan dari isian yang dulu, karena baris itu bisa saja sudah
    diubah/dilengkapi belakangan lewat tombol Ubah).
    """
    aturan, dilewati = muat_kecuali(kon)
    kualitas_aktif = filter_kualitas_aktif(kon)
    kategori_petugas = peta_kategori_petugas(kon)
    residu = peta_residu_opname(kon) if kualitas_aktif else {}
    peta_catatan = ({c["kode"]: c["teks"] for c in daftar_catatan(kon, semua=True)}
                    if kualitas_aktif else {})
    per_petugas = {}
    for r in kon.execute(
            "SELECT petugas, waktu, aksi, rincian FROM log_aktivitas WHERE aksi LIKE ?",
            (AKSI_TAMBAH_OPNAME + "%",)):
        tahun = r["aksi"][-4:]
        if (tahun, r["rincian"]) in dilewati:
            continue
        if kualitas_aktif:
            asli = residu.get((tahun, r["rincian"]))
            if asli is not None:
                a = analisis_tipologi(asli["tipologi"], asli["catatan_kode"], asli["catatan"],
                                      peta_catatan, bool(asli["tidak_ditemukan"]))
                if a and a["status"] == "tanpa_info":
                    continue
        p = per_petugas.setdefault(r["petugas"] or "(tanpa nama)",
                                   {"jumlah": 0, "tahun": set(), "hari": set(),
                                    "tgl_awal": None, "tgl_akhir": None})
        p["jumlah"] += 1
        p["tahun"].add(tahun)
        hari = r["waktu"][:10]
        p["hari"].add(hari)
        if p["tgl_awal"] is None or hari < p["tgl_awal"]:
            p["tgl_awal"] = hari
        if p["tgl_akhir"] is None or hari > p["tgl_akhir"]:
            p["tgl_akhir"] = hari

    baris = sorted(
        ({"petugas": k, "kategori": kategori_petugas.get(k, "Pegawai"),
          "jumlah": v["jumlah"], "tahun": len(v["tahun"]),
          "hari": len(v["hari"]), "tgl_awal": v["tgl_awal"], "tgl_akhir": v["tgl_akhir"]}
         for k, v in per_petugas.items()),
        key=lambda b: (-b["jumlah"], b["petugas"]))
    total = sum(b["jumlah"] for b in baris)
    return baris, total, aturan, kualitas_aktif


async def opname_rekap_petugas(request: Request):
    kon = db.sambung()
    baris, total, aturan, kualitas_aktif = hitung_rekap_petugas(kon)
    wilayah = kon.execute(
        "SELECT id, nama_kecamatan, nama_desa FROM wilayah "
        "ORDER BY nama_kecamatan, nama_desa").fetchall()
    kon.close()
    return templates.TemplateResponse(request, "opname_rekap.html", konteks(
        request, baris=baris, total=total, aturan=aturan, wilayah=wilayah,
        kualitas_aktif=kualitas_aktif,
        tahun_opname=TAHUN_OPNAME, tersimpan=request.query_params.get("tersimpan")))


async def opname_rekap_petugas_detail(request: Request):
    """Semua baris opname (lintas tahun) yang pertama kali diinput satu
    petugas -- dibuka dengan mengklik nama petugas di Rekap Petugas, supaya
    bisa diperiksa langsung baris mana saja yang dimaksud, selengkap tabel
    Opname Fisik Residu per tahun (kolom No. s.d. Aksi).
    """
    petugas = request.path_params["nama"]
    kon = db.sambung()
    baris = opname_baris_petugas(kon, petugas)
    peta_catatan = {c["kode"]: c["teks"] for c in daftar_catatan(kon, semua=True)}
    analisis = {r["id"]: analisis_tipologi(r["tipologi"], r["catatan_kode"], r["catatan"],
                                           peta_catatan, bool(r["tidak_ditemukan"]))
                for r in baris}
    disetujui = peta_tipologi_disetujui_semua(kon)
    petugas_input = peta_petugas_input_semua(kon)
    kon.close()
    return templates.TemplateResponse(request, "opname_rekap_petugas_detail.html", konteks(
        request, petugas=petugas, baris=baris, jumlah=len(baris), analisis=analisis,
        peta_catatan=peta_catatan, disetujui=disetujui, petugas_input=petugas_input))


async def opname_rekap_json(request: Request):
    """Rekap per petugas dalam JSON, untuk papan peringkat yang diperbarui berkala."""
    kon = db.sambung()
    baris, total, _, _ = hitung_rekap_petugas(kon)
    kon.close()
    return JSONResponse({
        "total": total,
        "baris": [{"petugas": b["petugas"], "kategori": b["kategori"], "jumlah": b["jumlah"],
                  "tahun": b["tahun"], "hari": b["hari"], "tgl_awal": b["tgl_awal"],
                  "tgl_akhir": b["tgl_akhir"]}
                 for b in baris],
    })


async def opname_kecuali_tambah(request: Request):
    """Admin: kecualikan satu desa dan/atau satu nomor berkas (per tahun) dari skor."""
    if not is_admin(request):
        return tolak(request, "Mengecualikan dari skor hanya bisa dilakukan oleh Admin.")
    form = await request.form()
    try:
        tahun = int(form.get("tahun"))
        if tahun not in TAHUN_OPNAME:
            raise ValueError
    except (TypeError, ValueError):
        return tolak(request, "Tahun tidak sah.")
    wid = form.get("wilayah_id")
    wilayah_id = int(wid) if (wid or "").isdigit() else None
    nomor_berkas = (form.get("nomor_berkas") or "").strip()[:100] or None
    keterangan = (form.get("keterangan") or "").strip()[:300] or None
    if not wilayah_id and not nomor_berkas:
        return tolak(request, "Isi Desa/Kelurahan atau Nomor Berkas, minimal salah satu.")

    kon = db.sambung()
    if wilayah_id and not kon.execute(
            "SELECT 1 FROM wilayah WHERE id = ?", (wilayah_id,)).fetchone():
        kon.close()
        return tolak(request, "Desa/Kelurahan tidak dikenal.")
    kon.execute(
        "INSERT INTO opname_kecuali (tahun, wilayah_id, nomor_berkas, keterangan, "
        "dibuat_oleh, dibuat_pada) VALUES (?,?,?,?,?,?)",
        (tahun, wilayah_id, nomor_berkas, keterangan, petugas_aktif(request) or None, sekarang()))
    tulis_log(kon, petugas_aktif(request), "Kecualikan dari skor opname %d" % tahun,
             None, keterangan)
    kon.commit()
    kon.close()
    return RedirectResponse("/opname/rekap?tersimpan=1", status_code=303)


async def opname_kecuali_hapus(request: Request):
    """Admin: batalkan satu aturan pengecualian skor; baris terkait ikut skor lagi."""
    if not is_admin(request):
        return tolak(request, "Mengubah pengecualian hanya bisa dilakukan oleh Admin.")
    kid = request.path_params["id"]
    kon = db.sambung()
    kon.execute("DELETE FROM opname_kecuali WHERE id = ?", (kid,))
    kon.commit()
    kon.close()
    return RedirectResponse("/opname/rekap?tersimpan=1", status_code=303)


# Tata letak lembar Matriks K1, disalin dari berkas contoh
# "format-Matriks K1_Kantor Pertanahan Kabupaten Bone Bolango.xlsx": Calibri 12
# tidak tebal, semua sel rata tengah dengan garis tipis, nomor berupa teks "1.",
# tinggi baris judul 29,4 dan baris isi 15,6. Lebar A-E mengikuti contoh;
# kolom tipologi dan Jumlah memakai lebar bawaan Excel seperti contohnya.
KEPALA_MATRIKS_K1 = (["No.", "Kantor Pertanahan", "Kecamatan", "Desa/Kelurahan",
                      "Nomor Berkas", "Tahun"] + KOLOM_MATRIKS_TIPOLOGI + ["Jumlah"])
LEBAR_MATRIKS_K1 = {"A": 5.21875, "B": 18.5546875, "C": 12.0, "D": 17.44140625, "E": 18.0}


def buku_matriks_k1(lembar):
    """Susun buku Excel Matriks K1; ``lembar`` = [(nama lembar, baris residu)].

    Satu baris per berkas; tiap kolom kode tipologi diberi tanda "v" bila
    kode itu tercatat pada baris residu (kolom tipologi bisa berisi beberapa
    kode dipisah koma), dan Jumlah = banyaknya kode yang tertanda.

    Kode di luar kolom resmi (kode umum T1/T2/T3, T3.4, dst.) tidak boleh
    hilang diam-diam: kolomnya ditambahkan SESUDAH Jumlah, supaya kolom A s.d.
    Jumlah tetap persis format Kementerian.

    Lembar pertama "REKAP" menjumlahkan semua lembar: banyak berkas per kode
    tipologi per lembar (tahun), plus baris TOTAL.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side

    huruf = Font(name="Calibri", size=12)
    tebal = Font(name="Calibri", size=12, bold=True)
    tengah = Alignment(horizontal="center", vertical="center")
    tipis = Side(style="thin")
    garis = Border(left=tipis, right=tipis, top=tipis, bottom=tipis)

    def kode_baris(r):
        return {k.strip() for k in (r["tipologi"] or "").split(",") if k.strip()}

    kode_lain = sorted({k for _, baris in lembar for r in baris for k in kode_baris(r)}
                       - set(KOLOM_MATRIKS_TIPOLOGI), key=impor_residu.urut_tipologi)
    kepala = KEPALA_MATRIKS_K1 + [k + (" (tanpa sub-kode)" if "." not in k else "")
                                  for k in kode_lain]

    semua_kode = KOLOM_MATRIKS_TIPOLOGI + kode_lain
    rekap = []
    buku = Workbook()
    buku.remove(buku.active)
    for nama, baris in lembar:
        hitung = {k: 0 for k in semua_kode}
        tanpa = ganda = 0
        for r in baris:
            kode = kode_baris(r)
            for k in kode:
                hitung[k] += 1
            tanpa += not kode
            ganda += len(kode) > 1
        rekap.append((nama, len(baris), hitung, tanpa, ganda))

        ls = buku.create_sheet(nama[:31])
        ls.append(kepala)
        for no, r in enumerate(baris, start=1):
            kode = kode_baris(r)
            tanda = ["v" if k in kode else None for k in KOLOM_MATRIKS_TIPOLOGI]
            lain = ["v" if k in kode else None for k in kode_lain]
            tahun = r["tahun"]
            if isinstance(tahun, str) and tahun.strip().isdigit():
                tahun = int(tahun)
            ls.append(["%d." % no, KANTOR_PERTANAHAN,
                       r["nama_kecamatan"] or r["kecamatan_teks"],
                       r["nama_desa"] or r["desa_teks"], r["nomor_berkas"], tahun]
                      + tanda + [sum(1 for t in tanda + lain if t)] + lain)
        for deret in ls.iter_rows():
            for sel in deret:
                sel.font, sel.alignment, sel.border = huruf, tengah, garis
        ls.row_dimensions[1].height = 29.4
        for i in range(2, ls.max_row + 1):
            ls.row_dimensions[i].height = 15.6
        # lebar contoh dipakai sebagai lebar terkecil; diperlebar bila isinya
        # lebih panjang (mis. nama desa) supaya tidak terpotong garis sel
        for c, lb in LEBAR_MATRIKS_K1.items():
            terpanjang = max((len(str(s.value)) for s in ls[c][1:] if s.value), default=0)
            ls.column_dimensions[c].width = max(lb, terpanjang * 1.15 + 2)
        ls.freeze_panes = "A2"
    if not buku.sheetnames:
        buku.create_sheet("Matriks K1").append(KEPALA_MATRIKS_K1)
    else:
        ada_ganda = any(g for *_, g in rekap)
        lr = buku.create_sheet("REKAP", 0)
        lr.append(["Tahun", "Jumlah Berkas"] + kepala[6:6 + len(KOLOM_MATRIKS_TIPOLOGI)]
                  + kepala[len(KEPALA_MATRIKS_K1):] + ["Tanpa Tipologi"]
                  + (["Berkas >1 Tipologi"] if ada_ganda else []))
        for nama, n, hitung, tanpa, ganda in rekap:
            lr.append([int(nama) if nama.isdigit() else nama, n]
                      + [hitung[k] for k in semua_kode] + [tanpa] + ([ganda] if ada_ganda else []))
        lr.append(["TOTAL"] + [sum(lr.cell(row=i, column=c).value for i in range(2, lr.max_row + 1))
                               for c in range(2, lr.max_column + 1)])
        for i, deret in enumerate(lr.iter_rows(), start=1):
            for sel in deret:
                sel.font = tebal if i in (1, lr.max_row) else huruf
                sel.alignment, sel.border = tengah, garis
        lr.row_dimensions[1].height = 29.4
        lr.column_dimensions["A"].width = 12
        lr.column_dimensions["B"].width = 15
        for c in range(len(KOLOM_MATRIKS_TIPOLOGI) + 3, lr.max_column + 1):
            lr.column_dimensions[lr.cell(row=1, column=c).column_letter].width = 19
        lr.freeze_panes = "C2"
    buku.active = 0
    wadah = io.BytesIO()
    buku.save(wadah)
    return wadah.getvalue()


def jawab_xlsx(isi, nama_berkas):
    return Response(
        isi, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="%s"' % nama_berkas})


async def opname_export_xlsx(request: Request):
    """Unduh Matriks K1 hasil opname fisik, satu lembar per tahun (2017-2026).

    Hanya berkas yang BELUM diserahkan: matriks ini laporan residu K1, dan
    berkas yang sudah diserahkan bukan residu lagi. Barisnya tetap ada di
    aplikasi (bukti penyerahan), hanya tidak ikut dilaporkan.
    """
    kon = db.sambung()
    lembar = [(str(t), [r for r in opname_baris(kon, t) if not r["sudah_diserahkan"]])
              for t in TAHUN_OPNAME]
    kon.close()
    return jawab_xlsx(buku_matriks_k1(lembar),
                      "matriks_tipologi_k1_bonbol_%s.xlsx" % hari_ini())


async def residu_matriks_xlsx(request: Request):
    """Unduh data residu dalam format Matriks K1, satu lembar per tahun.

    Barisnya mengikuti saringan halaman Daftar Residu (sama seperti unduhan
    Excel/PDF/CSV residu). Lembar dibuat hanya untuk tahun yang punya baris;
    baris tanpa tahun dikumpulkan di lembar "Tanpa tahun" paling akhir.
    """
    qp = request.query_params
    where, par = filter_residu(qp)
    kon = db.sambung()
    baris = kon.execute(
        SQL_RESIDU + where + " ORDER BY w.nama_kecamatan, w.nama_desa, "
        "r.nomor_berkas, r.nomor_hak", par).fetchall()
    kon.close()

    per_tahun = {}
    for r in baris:
        th = str(r["tahun"]).strip() if r["tahun"] is not None else ""
        per_tahun.setdefault(th or "Tanpa tahun", []).append(r)
    urut = sorted(per_tahun, key=lambda t: (not t.isdigit(), t))
    lembar = [(t, per_tahun[t]) for t in urut]
    return jawab_xlsx(buku_matriks_k1(lembar),
                      nama_unduh_residu(qp, "xlsx").replace("residu_ptsl",
                                                            "matriks_k1_residu_ptsl"))


# --------------------------------------------------------------- akun & masuk
async def masuk(request: Request):
    tujuan = request.query_params.get("next") or "/"
    if request.method == "GET":
        if request.session.get("uid"):
            return RedirectResponse(tujuan, status_code=303)
        return templates.TemplateResponse(request, "masuk.html", konteks(
            request, tujuan=tujuan, galat=None))

    form = await request.form()
    nama_akun = (form.get("username") or "").strip().lower()
    sandi = form.get("sandi") or ""
    tujuan = form.get("next") or "/"

    kon = db.sambung()
    r = kon.execute(
        "SELECT id, nama, peran, aktif, sandi FROM petugas WHERE username = ?",
        (nama_akun,)).fetchone()
    sah = r is not None and r["aktif"] == 1 and auth.cek_sandi(sandi, r["sandi"])
    if sah:
        kon.execute("UPDATE petugas SET terakhir_masuk = ? WHERE id = ?",
                    (sekarang(), r["id"]))
        tulis_log(kon, r["nama"], "Masuk aplikasi")
        kon.commit()
    kon.close()

    if not sah:
        return templates.TemplateResponse(request, "masuk.html", konteks(
            request, tujuan=tujuan, galat="Nama pengguna atau sandi salah, "
                                          "atau akun sudah dinonaktifkan."),
            status_code=401)

    request.session.clear()
    request.session["uid"] = r["id"]
    if r["peran"] in auth.PERAN_RESIDU_SAJA and not tujuan.startswith(JALUR_RESIDU):
        tujuan = "/residu/dashboard"
    return RedirectResponse(tujuan, status_code=303)


async def keluar(request: Request):
    request.session.clear()
    return RedirectResponse("/masuk", status_code=303)


async def ganti_sandi(request: Request):
    p = pengguna(request)
    if request.method == "GET":
        return templates.TemplateResponse(request, "ganti_sandi.html",
                                          konteks(request, galat=None, sukses=False))
    form = await request.form()
    lama = form.get("sandi_lama") or ""
    baru = form.get("sandi_baru") or ""
    ulang = form.get("sandi_ulang") or ""

    kon = db.sambung()
    r = kon.execute("SELECT sandi FROM petugas WHERE id = ?", (p["id"],)).fetchone()
    galat = None
    if not auth.cek_sandi(lama, r["sandi"]):
        galat = "Sandi lama salah."
    elif len(baru) < 8:
        galat = "Sandi baru minimal 8 karakter."
    elif baru != ulang:
        galat = "Ulangan sandi baru tidak sama."
    if galat:
        kon.close()
        return templates.TemplateResponse(request, "ganti_sandi.html",
                                          konteks(request, galat=galat, sukses=False))
    kon.execute("UPDATE petugas SET sandi = ?, sandi_diubah_pada = ? WHERE id = ?",
                (auth.buat_sandi(baru), sekarang(), p["id"]))
    tulis_log(kon, p["nama"], "Ganti sandi")
    kon.commit()
    kon.close()
    return templates.TemplateResponse(request, "ganti_sandi.html",
                                      konteks(request, galat=None, sukses=True))


# Kolom teks di seluruh basis data yang menyimpan NAMA petugas, bukan petugas.id.
# Rekap per petugas dikelompokkan menurut nama ini, jadi mengganti nama di tabel
# petugas tanpa mengikutkan kolom-kolom berikut akan memutus riwayat kerjanya:
# hasil kerja lama terhitung sebagai orang lain yang tidak punya akun.
KOLOM_NAMA_PETUGAS = [
    ("penyimpanan", "diubah_oleh"),
    ("pemeriksaan", "petugas"),
    ("pemeriksaan", "verifikator"),
    ("peminjaman", "petugas_pinjam"),
    ("peminjaman", "petugas_kembali"),
    ("penugasan", "petugas"),
    ("rekap_kkp", "diubah_oleh"),
    ("residu", "petugas"),
    ("residu", "blanko_petugas"),
    ("residu", "diubah_oleh"),
    ("log_aktivitas", "petugas"),
]

# nama pengguna dipakai untuk masuk aplikasi; dibatasi supaya tidak ada spasi
# atau huruf besar yang membuat orang gagal masuk karena salah ketik
POLA_USERNAME = re.compile(r"[a-z0-9._-]{3,32}")


def ganti_nama_petugas(kon, lama, baru):
    """Ikutkan seluruh catatan kerja saat nama petugas diganti.

    Dikembalikan jumlah baris yang ikut berubah per kolom, untuk dicatat di
    log aktivitas dan dilaporkan ke Admin yang mengubahnya.
    """
    ikut = {}
    for tabel, kolom in KOLOM_NAMA_PETUGAS:
        cur = kon.execute("UPDATE %s SET %s = ? WHERE %s = ?" % (tabel, kolom, kolom),
                          (baru, lama))
        if cur.rowcount:
            ikut["%s.%s" % (tabel, kolom)] = cur.rowcount
    return ikut


def hitung_riwayat_petugas(kon):
    """Berapa catatan kerja yang menempel pada tiap nama petugas.

    Dipakai di halaman Pengguna untuk memberi tahu Admin berapa banyak catatan
    yang akan ikut berganti nama sebelum ia menyimpan perubahan.
    """
    bagian = " UNION ALL ".join(
        "SELECT %s AS nama, COUNT(*) AS n FROM %s WHERE %s IS NOT NULL GROUP BY 1"
        % (kolom, tabel, kolom) for tabel, kolom in KOLOM_NAMA_PETUGAS)
    return {r["nama"]: r["n"] for r in kon.execute(
        "SELECT nama, SUM(n) AS n FROM (%s) GROUP BY nama" % bagian)}


def periksa_ubah_pengguna(kon, lama, nama, akun, peran):
    """Alasan penolakan perubahan data pengguna, atau None bila boleh disimpan."""
    if not nama:
        return "Nama lengkap tidak boleh kosong."
    if not akun and lama["username"]:
        return ("Nama pengguna tidak boleh dikosongkan; akun %s memakainya untuk "
                "masuk aplikasi." % lama["username"])
    if akun and not POLA_USERNAME.fullmatch(akun):
        return ("Nama pengguna hanya boleh berisi huruf kecil, angka, titik, garis "
                "bawah, dan tanda hubung, sepanjang 3 sampai 32 huruf.")
    if kon.execute("SELECT id FROM petugas WHERE nama = ? AND id <> ?",
                   (nama, lama["id"])).fetchone():
        return "Nama \"%s\" sudah dipakai akun lain." % nama
    if akun and kon.execute("SELECT id FROM petugas WHERE username = ? AND id <> ?",
                            (akun, lama["id"])).fetchone():
        return "Nama pengguna \"%s\" sudah dipakai akun lain." % akun
    # admin aktif terakhir tidak boleh kehilangan perannya lewat borang ini
    if peran != "Admin" and lama["peran"] == "Admin" and lama["aktif"]:
        sisa = kon.execute("SELECT COUNT(*) FROM petugas WHERE peran = 'Admin' "
                           "AND aktif = 1 AND id <> ?", (lama["id"],)).fetchone()[0]
        if not sisa:
            return "Tidak bisa menurunkan peran admin aktif yang terakhir."
    return None


async def daftar_pengguna(request: Request):
    if not is_admin(request):
        return tolak(request)
    qp = request.query_params
    kon = db.sambung()
    baris = kon.execute(
        "SELECT p.id, p.nama, p.username, p.peran, p.aktif, p.terakhir_masuk, "
        "p.dibuat_pada, p.sandi_diubah_pada, (p.sandi IS NOT NULL) AS ada_sandi, "
        "p.akses_tindak_lanjut, "
        "(SELECT COUNT(*) FROM penugasan t WHERE t.petugas = p.nama) AS desa "
        "FROM petugas p ORDER BY p.peran, p.nama").fetchall()
    riwayat = hitung_riwayat_petugas(kon)
    kon.close()
    return templates.TemplateResponse(request, "pengguna.html", konteks(
        request, baris=baris, peran=auth.PERAN, riwayat=riwayat,
        sandi_baru=qp.get("sandi"), untuk=qp.get("untuk"),
        galat=qp.get("galat"), tersimpan=qp.get("tersimpan"),
        ikut_berubah=qp.get("riwayat"), buka=qp.get("ubah")))


async def simpan_pengguna(request: Request):
    if not is_admin(request):
        return tolak(request)
    form = await request.form()
    aksi = form.get("aksi")
    p = pengguna(request)
    kon = db.sambung()
    tujuan = "/pengguna"

    if aksi == "tambah":
        nama = isi(form, "nama")
        akun = (isi(form, "username") or "").lower()
        peran = form.get("peran") if form.get("peran") in auth.PERAN else "Petugas"
        if nama and akun:
            bentrok = kon.execute(
                "SELECT id FROM petugas WHERE nama = ? OR username = ?",
                (nama, akun)).fetchone()
            sandi = (form.get("sandi_awal") or "").strip()
            if len(sandi) < 8:
                sandi = auth.sandi_acak()
            if bentrok:
                kon.execute("UPDATE petugas SET username=?, sandi=?, peran=?, aktif=1, "
                            "sandi_diubah_pada=? WHERE id=?",
                            (akun, auth.buat_sandi(sandi), peran, sekarang(), bentrok["id"]))
            else:
                kon.execute("INSERT INTO petugas (nama, username, sandi, peran, aktif, "
                            "dibuat_pada, sandi_diubah_pada) VALUES (?,?,?,?,1,?,?)",
                            (nama, akun, auth.buat_sandi(sandi), peran,
                             sekarang(), sekarang()))
            tulis_log(kon, p["nama"], "Tambah/ubah akun", None, akun)
            tujuan = "/pengguna?sandi=%s&untuk=%s" % (quote(sandi, safe=""), akun)

    elif aksi == "ubah":
        try:
            pid = int(form.get("id") or 0)
        except ValueError:
            pid = 0
        lama = kon.execute("SELECT id, nama, username, peran, aktif FROM petugas "
                           "WHERE id = ?", (pid,)).fetchone()
        if lama is None:
            kon.close()
            return tolak(request, "Akun yang hendak diubah tidak ditemukan.")

        nama = isi(form, "nama")
        akun = ((isi(form, "username") or "").lower()) or None
        peran = form.get("peran") if form.get("peran") in auth.PERAN else lama["peran"]

        galat = periksa_ubah_pengguna(kon, lama, nama, akun, peran)
        if galat:
            kon.close()
            return RedirectResponse(
                "/pengguna?galat=%s&ubah=%d" % (quote(galat, safe=""), pid),
                status_code=303)

        # nama diganti lebih dulu di seluruh catatan kerja, baru di tabel
        # petugas, supaya tidak ada saat di mana namanya sudah baru di satu
        # tempat tetapi masih lama di tempat lain
        ikut = ganti_nama_petugas(kon, lama["nama"], nama) if nama != lama["nama"] else {}
        kon.execute("UPDATE petugas SET nama = ?, username = ?, peran = ? WHERE id = ?",
                    (nama, akun, peran, pid))

        rincian = "%s -> %s" % (lama["nama"], nama)
        if akun != lama["username"]:
            rincian += "; nama pengguna %s -> %s" % (lama["username"] or "-", akun or "-")
        if peran != lama["peran"]:
            rincian += "; peran %s -> %s" % (lama["peran"], peran)
        if ikut:
            rincian += "; riwayat ikut diganti: " + ", ".join(
                "%s %d" % (k, v) for k, v in sorted(ikut.items()))
        # bila Admin mengubah namanya sendiri, log ditulis atas nama barunya
        # supaya barisnya tidak berdiri sendiri di luar riwayat orang itu
        tulis_log(kon, nama if p["id"] == pid else p["nama"], "Ubah data pengguna",
                  None, rincian)
        tujuan = "/pengguna?tersimpan=" + quote(nama, safe="")
        if ikut:
            tujuan += "&riwayat=%d" % sum(ikut.values())

    elif aksi == "sandi":
        akun = isi(form, "username")
        sandi = auth.sandi_acak()
        kon.execute("UPDATE petugas SET sandi=?, sandi_diubah_pada=? WHERE username=?",
                    (auth.buat_sandi(sandi), sekarang(), akun))
        tulis_log(kon, p["nama"], "Atur ulang sandi", None, akun)
        tujuan = "/pengguna?sandi=%s&untuk=%s" % (sandi, akun)

    elif aksi in ("aktif", "nonaktif"):
        akun = isi(form, "username")
        # jangan sampai admin terakhir dimatikan atau menonaktifkan dirinya sendiri
        sisa = kon.execute(
            "SELECT COUNT(*) FROM petugas WHERE peran='Admin' AND aktif=1 AND username <> ?",
            (akun,)).fetchone()[0]
        if aksi == "nonaktif" and sisa == 0:
            kon.close()
            return tolak(request, "Tidak bisa menonaktifkan admin aktif yang terakhir.")
        kon.execute("UPDATE petugas SET aktif=? WHERE username=?",
                    (1 if aksi == "aktif" else 0, akun))
        tulis_log(kon, p["nama"], "Ubah status akun", None, "%s -> %s" % (akun, aksi))

    elif aksi == "peran":
        akun = isi(form, "username")
        peran = form.get("peran") if form.get("peran") in auth.PERAN else "Petugas"
        sisa = kon.execute(
            "SELECT COUNT(*) FROM petugas WHERE peran='Admin' AND aktif=1 AND username <> ?",
            (akun,)).fetchone()[0]
        if peran != "Admin" and sisa == 0:
            kon.close()
            return tolak(request, "Tidak bisa menurunkan peran admin aktif yang terakhir.")
        kon.execute("UPDATE petugas SET peran=? WHERE username=?", (peran, akun))
        tulis_log(kon, p["nama"], "Ubah peran akun", None, "%s -> %s" % (akun, peran))

    kon.commit()
    kon.close()
    return RedirectResponse(tujuan, status_code=303)


# ------------------------------------------- Tindak Lanjut Tipologi
# Menu khusus (Residu PTSL): daftar berkas per tipologi per desa, penyusun
# dokumen tindak lanjut sesuai Petunjuk Penyelesaian K1 PTSL (Surat Sekjen
# HR.01/2123-100/XI/2022) dalam format Kantah Bone Bolango, dan pemantauan
# progresnya (jadwal penyerahan, batas pengumuman/pemberitahuan, rekomendasi
# pembatalan). Akses diberikan per akun oleh auth.PENGATUR_TL lewat Pengguna.

def pengatur_tl(request: Request) -> bool:
    """Akun yang boleh memberi/mencabut akses menu Tindak Lanjut Tipologi."""
    p = pengguna(request)
    return bool(p and p["peran"] == "Admin"
                and (p.get("username") or "").lower() == auth.PENGATUR_TL)


def boleh_tl(request: Request) -> bool:
    p = pengguna(request)
    return bool(p and (pengatur_tl(request) or p.get("akses_tindak_lanjut")))


def tolak_tl(request: Request):
    return tolak(request, "Menu Tindak Lanjut Tipologi belum dibuka untuk akun Anda. "
                          "Hubungi Admin (Vivi) untuk meminta akses.")


def kunci_desa_tl(kec, desa) -> str:
    return kunci_kec(kec) + "|" + kunci_kec(desa)


def nama_kec_tl(kec) -> str:
    """Nama kecamatan rapi; tabel wilayah menyimpan huruf besar dan ejaan ganda
    (BONEPANTAI/BONE PANTAI), jadi dicocokkan ke daftar wilayah tim lebih dulu."""
    k = kunci_kec(kec)
    for daftar in auth.WILAYAH_TIM.values():
        for n in daftar:
            if kunci_kec(n) == k:
                return n
    return tl.judul_kata(kec) or "(tanpa kecamatan)"


def kode_tipologi_baris(teks):
    return [k.strip() for k in (teks or "").split(",") if k.strip()]


SQL_TL_DASAR = """
SELECT r.id, r.tahun, r.nomor_berkas, r.nomor_hak, r.nomor_hak_asli, r.nama_pemegang,
       r.no_seri_blanko, r.luas, r.tipologi, r.catatan_kode, r.catatan,
       r.sudah_diserahkan, r.status, r.tanggal_serah, r.penerima, r.petugas,
       COALESCE(NULLIF(TRIM(w.nama_kecamatan), ''), r.kecamatan_teks) AS kec,
       COALESCE(NULLIF(TRIM(w.nama_desa), ''), r.desa_teks) AS desa,
       b.pemilik_akhir, b.luas AS luas_bidang
FROM residu r
LEFT JOIN wilayah w ON w.id = r.wilayah_id
LEFT JOIN bidang b  ON b.id = r.bidang_id
"""
# sama dengan Daftar residu dan Rekap tipologi: hanya baris hasil Opname Fisik
# Residu K1, bukan baris impor lama (berkas yang sama bisa tercatat dua kali)
SQL_TL = SQL_TL_DASAR + """WHERE r.sumber = ? AND COALESCE(r.tidak_ditemukan, 0) = 0
  AND NULLIF(TRIM(COALESCE(r.tipologi, '')), '') IS NOT NULL
"""


def peta_catatan_tl(kon):
    """kode catatan baku -> (kelompok, teks)."""
    return {c["kode"]: (c["kelompok"], c["teks"]) for c in daftar_catatan(kon, semua=True)}


def kekurangan_berkas(r, peta):
    """(kekurangan untuk surat, catatan internal, kekurangan urusan kantor).

    Kekurangan = catatan baku selain kelompok "Umum" ditambah Keterangan
    tambahan per baris. Yang dikenali sebagai urusan kantor (risalah belum
    ditandatangani panitia, buku tanah/sertipikat belum ditandatangani atau
    dicetak, perbaikan di KKP, ... -- lihat tl.adalah_internal) dipisahkan ke
    daftar "kantor" supaya tidak tercetak di surat ke desa/peserta. Catatan
    kelompok Umum (mis. "menunggu kedatangan") juga hanya keterangan internal.
    """
    kurang, umum, kantor = [], [], []
    for k in kode_tipologi_baris(r["catatan_kode"]):
        kel, teks = peta.get(k, ("", k))
        if kel == "Umum":
            umum.append(teks)
        else:
            (kantor if tl.adalah_internal(teks) else kurang).append(teks)
    for baris in (r["catatan"] or "").splitlines():
        baris = baris.strip(" -•\t")
        if baris:
            (kantor if tl.adalah_internal(baris) else kurang).append(baris)
    unik = lambda x: list(dict.fromkeys(x))
    return unik(kurang), unik(umum + kantor), unik(kantor)


def kurang_untuk_surat(daftar):
    """Buang kekurangan urusan kantor dari daftar yang akan dicetak."""
    return [k for k in daftar if not tl.adalah_internal(k)]


def muat_residu_tl(kon, request):
    """Seluruh berkas residu bertipologi dalam cakupan akun, sudah dilengkapi
    kunci desa dan nama tampilnya."""
    c = cakupan(request)
    peta = peta_catatan_tl(kon)
    hasil = []
    for r in kon.execute(SQL_TL + " ORDER BY r.tahun, r.nomor_berkas", (SUMBER_OPNAME,)):
        if c is not None and kunci_kec(r["kec"]) not in c:
            continue
        d = dict(r)
        d["kunci_desa"] = kunci_desa_tl(r["kec"], r["desa"])
        d["kec_tampil"] = nama_kec_tl(r["kec"])
        d["desa_tampil"] = tl.judul_kata(r["desa"]) or "(tanpa desa)"
        d["kode"] = kode_tipologi_baris(r["tipologi"])
        d["kurang"], d["internal"], d["kantor"] = kekurangan_berkas(r, peta)
        hasil.append(d)
    return hasil


def muat_riwayat_tl(kon):
    """residu_id -> daftar surat tindak lanjut (yang tidak dibatalkan) yang memuatnya."""
    peta = {}
    for x in kon.execute(
            "SELECT b.residu_id, b.hasil, b.hasil_tanggal, b.hasil_catatan, s.id, s.jenis, "
            "s.tipologi, s.nomor_surat, s.tanggal_surat, s.tanggal_kirim, s.batas_hari, "
            "s.jadwal_serah, s.jadwal_tempat, s.isian FROM tl_berkas b "
            "JOIN tl_surat s ON s.id = b.surat_id WHERE s.status <> 'batal' "
            "ORDER BY s.tanggal_surat, s.id"):
        peta.setdefault(x["residu_id"], []).append(dict(x))
    return peta


def jatuh_tempo(s):
    """Tanggal batas waktu surat berwaktu (date) atau None."""
    mulai = tl.ke_tanggal(s.get("tanggal_kirim"))
    if not mulai or not s.get("batas_hari"):
        return None
    return mulai + timedelta(days=int(s["batas_hari"]))


STATUS_TL = {
    # kunci: (label, warna tanda, urutan)
    "belum": ("Belum ada surat", "abu", 1),
    "proses": ("Dokumen dibuat", "biru", 2),
    "draf": ("Surat dibuat, belum dikirim", "abu", 3),
    "tunggu": ("Menunggu", "oranye", 4),
    "lanjut": ("Lewat batas — lengkapi pengumuman", "oranye", 5),
    "siap": ("Dilengkapi — siap diserahkan", "biru", 6),
    "rekom": ("Rekomendasi pembatalan", "merah", 7),
    "batal": ("BA pembatalan dibuat", "ungu", 8),
    "kluster": ("Pindah kluster (BA dibuat)", "ungu", 9),
    "selesai": ("Sudah diserahkan", "hijau", 10),
}


def muat_jadwal_tl(kon):
    """residu_id -> daftar jadwal penyerahan (yang tidak dibatalkan) yang memuatnya."""
    peta = {}
    for x in kon.execute(
            "SELECT jb.residu_id, jb.hasil, jb.penerima, j.id, j.tanggal, j.jam, j.tempat, "
            "j.petugas, j.status FROM tl_jadwal_berkas jb JOIN tl_jadwal j ON j.id = jb.jadwal_id "
            "WHERE j.status <> 'batal' ORDER BY j.tanggal, j.id"):
        peta.setdefault(x["residu_id"], []).append(dict(x))
    return peta


def status_tl(r, kode, riwayat, hari, jadwal=None):
    """Status tindak lanjut satu berkas dalam satu tipologi."""
    semua = riwayat.get(r["id"], [])
    sur = [x for x in semua if x["tipologi"] == kode]
    jdw = (jadwal or {}).get(r["id"], [])
    out = {"kunci": "belum", "ket": "", "jatuh": None, "sisa": None, "surat": sur,
           "jadwal": jdw}
    if r["sudah_diserahkan"] or any(x["hasil"] == "diambil" for x in semua):
        out["kunci"] = "selesai"
        tgl = r.get("tanggal_serah") or next(
            (x["hasil_tanggal"] for x in semua if x["hasil"] == "diambil"), None)
        out["ket"] = tl.tgl_id(tgl, "") if tgl else ""
    elif any(x["jenis"] == "ba_pindah_kluster" for x in sur):
        out["kunci"] = "kluster"
    elif any(x["jenis"] == "ba_pembatalan" for x in sur):
        out["kunci"] = "batal"
    else:
        berhasil = [x for x in sur if x["hasil"]]
        akhir = berhasil[-1]["hasil"] if berhasil else None
        berwaktu = [x for x in sur if x["jenis"] in tl.DOKUMEN_BERWAKTU]
        terkirim = [x for x in berwaktu if x["tanggal_kirim"]]
        if akhir == "dilengkapi":
            out["kunci"] = "siap"
        elif akhir == "menolak":
            out["kunci"] = "rekom"
            out["ket"] = "peserta menolak/tidak bersedia"
        elif not sur:
            out["kunci"] = "belum"
        elif not berwaktu:
            out["kunci"] = "proses"
        elif not terkirim:
            out["kunci"] = "draf"
        else:
            jatuh = max(jatuh_tempo(x) for x in terkirim)
            out["jatuh"] = jatuh
            out["sisa"] = (jatuh - hari).days
            if hari <= jatuh:
                out["kunci"] = "tunggu"
                out["ket"] = "sisa %d hari (s.d. %s)" % (out["sisa"], tl.tgl_id(jatuh.isoformat()))
            elif kode == "T1.1" and not any(x["jenis"] == "pengumuman" for x in terkirim):
                out["kunci"] = "lanjut"
                out["ket"] = "pemberitahuan lewat batas; umumkan dulu 30 hari di kantor desa"
            else:
                out["kunci"] = "rekom"
                out["ket"] = "lewat batas %s" % tl.tgl_id(jatuh.isoformat())
    if out["kunci"] != "selesai":
        akan = [j for j in jdw if j["status"] == "rencana" and not j["hasil"]
                and j["tanggal"] >= hari.isoformat()]
        if akan:
            out["ket"] = ((out["ket"] + " · ") if out["ket"] else "") + \
                "dijadwalkan diserahkan %s" % tl.tgl_id(akan[0]["tanggal"])
    lab, warna, urut = STATUS_TL[out["kunci"]]
    out.update(label=lab, warna=warna, urut=urut)
    return out


def nilai_isian_form(form):
    """Isian dokumen dari borang (hanya nama yang dikenal)."""
    nama = ["nomor", "nomor_ba", "tanggal", "penandatangan", "sebutan", "tanggal_diterima",
            "kalimat_batas", "jadwal_serah", "jadwal_tempat", "ke", "petugas_nama",
            "petugas_hp", "tu_nama", "tu_nip", "nomor_di", "nomor_ba_batal", "kluster",
            "varian", "ba_periksa_nomor", "ba_periksa_tanggal", "pelaksana_nama",
            "pelaksana_nip"]
    isian = {k: (form.get(k) or "").strip() for k in nama}
    if isian["penandatangan"] not in tl.PEJABAT:
        isian["penandatangan"] = "kakan"
    if isian["sebutan"] not in ("Desa", "Kelurahan"):
        isian["sebutan"] = "Desa"
    for k in ("tanggal", "tanggal_diterima", "jadwal_serah", "ba_periksa_tanggal"):
        if isian[k] and not tl.ke_tanggal(isian[k]):
            isian[k] = ""
    return isian


def berkas_dokumen(r, kurang):
    return {"tahun": r["tahun"], "nomor_berkas": r["nomor_berkas"],
            "nomor_hak": r["nomor_hak"] or r["nomor_hak_asli"],
            "nama": r["nama_pemegang"] or r["pemilik_akhir"],
            "luas": r["luas"] or r["luas_bidang"], "seri": r["no_seri_blanko"],
            "kekurangan": kurang}


def baca_kurang(teks):
    return [b.strip(" -•\t") for b in (teks or "").splitlines() if b.strip(" -•\t")]


def nama_berkas_tl(jenis, kode, desa, tanggal):
    dasar = "%s_%s_%s_%s" % (jenis, (kode or "").replace(".", "-"), desa, tanggal or hari_ini())
    return re.sub(r"[^A-Za-z0-9_-]+", "-", dasar) + ".docx"


def jawab_docx(isi, nama):
    return Response(isi, media_type=("application/vnd.openxmlformats-officedocument."
                                     "wordprocessingml.document"),
                    headers={"Content-Disposition": "attachment; filename=\"%s\"" % nama})


async def tl_beranda(request: Request):
    if not boleh_tl(request):
        return tolak_tl(request)
    qp = request.query_params
    t, kec, tahun = qp.get("t") or "", qp.get("kec") or "", qp.get("tahun") or ""
    kon = db.sambung()
    semua = muat_residu_tl(kon, request)
    riwayat = muat_riwayat_tl(kon)
    jadwal = muat_jadwal_tl(kon)
    kon.close()
    hari = date.today()

    pilihan_kec = sorted({(kunci_kec(r["kec"]), r["kec_tampil"]) for r in semua},
                         key=lambda x: x[1])
    pilihan_tahun = sorted({r["tahun"] for r in semua if r["tahun"]})
    baris = [r for r in semua if (not kec or kunci_kec(r["kec"]) == kec)
             and (not tahun or r["tahun"] == tahun)]

    kosong = lambda: {k: 0 for k in STATUS_TL}
    per_tipo, per_desa = {}, {}
    total = kosong()
    sudah_dihitung = set()
    for r in baris:
        for kode in r["kode"]:
            st = status_tl(r, kode, riwayat, hari, jadwal)
            # yang sudah diserahkan hanya dihitung bila pernah ditindaklanjuti di menu ini
            if st["kunci"] == "selesai" and not st["surat"] and not st["jadwal"]:
                continue
            g = per_tipo.setdefault(kode, {"n": 0, "desa": set(), **kosong()})
            g[st["kunci"]] += 1
            if st["kunci"] != "selesai":
                g["n"] += 1
                g["desa"].add(r["kunci_desa"])
            if r["id"] not in sudah_dihitung:
                sudah_dihitung.add(r["id"])
                total[st["kunci"]] += 1
            if kode == t:
                d = per_desa.setdefault(r["kunci_desa"], {
                    "kunci": r["kunci_desa"], "kec": r["kec_tampil"], "desa": r["desa_tampil"],
                    "n": 0, "tahun": set(), "kurang": 0, "surat": {}, **kosong()})
                d[st["kunci"]] += 1
                if st["kunci"] != "selesai":
                    d["n"] += 1
                    d["tahun"].add(r["tahun"] or "?")
                    d["kurang"] += 1 if r["kurang"] else 0
                for s in st["surat"]:
                    d["surat"][s["id"]] = s
    urutan = [k for k in tl.URUT_TIPOLOGI if k in per_tipo] + sorted(
        k for k in per_tipo if k not in tl.URUT_TIPOLOGI)
    desa_list = sorted(per_desa.values(), key=lambda d: (d["kec"], d["desa"]))
    for d in desa_list:
        d["tahun"] = sorted(d["tahun"])
        d["surat_akhir"] = (sorted(d["surat"].values(), key=lambda s: (s["tanggal_surat"] or "", s["id"]))[-1]
                            if d["surat"] else None)
    aktif = sum(v for k, v in total.items() if k != "selesai")
    return templates.TemplateResponse(request, "residu_tl.html", konteks(
        request, per_tipo=per_tipo, urutan=urutan, info=tl.info_tipologi, t=t,
        kec=kec, tahun=tahun, pilihan_kec=pilihan_kec, pilihan_tahun=pilihan_tahun,
        desa_list=desa_list, total=total, aktif=aktif, dokumen=tl.DOKUMEN,
        status_tl=STATUS_TL))


def berkas_desa_tl(kon, request, kode, kunci):
    """Berkas satu tipologi di satu desa (dalam cakupan akun)."""
    return [r for r in muat_residu_tl(kon, request)
            if r["kunci_desa"] == kunci and kode in r["kode"]]


def isian_bawaan_tl(kon, kode, kunci, jenis):
    """Nilai awal borang dokumen: tanggal hari ini, penandatangan Kakan, nama
    Kasubbag TU terakhir yang pernah diisi, nomor BA pembatalan desa ini."""
    isian = {"tanggal": hari_ini(), "penandatangan": "kakan", "sebutan": "Desa",
             "kalimat_batas": "1", "ke": "1", "varian": "b",
             "kluster": tl.KLUSTER_BAWAAN.get(kode, "K3.1")}
    for x in kon.execute("SELECT isian FROM tl_surat WHERE isian LIKE '%tu_nama%' "
                         "ORDER BY id DESC LIMIT 20"):
        try:
            lama = json.loads(x["isian"] or "{}")
        except ValueError:
            continue
        if lama.get("tu_nama"):
            isian["tu_nama"], isian["tu_nip"] = lama["tu_nama"], lama.get("tu_nip", "")
            break
    ba = kon.execute("SELECT nomor_surat FROM tl_surat WHERE jenis = 'ba_pembatalan' "
                     "AND kunci_desa = ? AND tipologi = ? AND status <> 'batal' "
                     "AND nomor_surat IS NOT NULL ORDER BY id DESC LIMIT 1",
                     (kunci, kode)).fetchone()
    if ba:
        isian["nomor_ba_batal"] = ba["nomor_surat"]
    sebelum = kon.execute("SELECT COUNT(*) FROM tl_surat WHERE jenis = ? AND kunci_desa = ? "
                          "AND tipologi = ? AND status <> 'batal'",
                          (jenis, kunci, kode)).fetchone()[0]
    if jenis == "pemberitahuan_peserta" and sebelum:
        isian["ke"] = "2"
    return isian


async def tl_desa(request: Request):
    if not boleh_tl(request):
        return tolak_tl(request)
    qp = request.query_params
    kode, kunci = qp.get("t") or "", qp.get("d") or ""
    kon = db.sambung()
    baris = berkas_desa_tl(kon, request, kode, kunci)
    if not baris:
        kon.close()
        return tolak(request, "Tidak ada berkas tipologi %s di desa ini dalam wilayah kerja "
                              "akun Anda." % (kode or "-"))
    info = tl.info_tipologi(kode)
    dok = list(info["dokumen"])
    jenis = qp.get("jenis") if qp.get("jenis") in tl.DOKUMEN else dok[0]
    riwayat = muat_riwayat_tl(kon)
    jadwal = muat_jadwal_tl(kon)
    hari = date.today()
    for r in baris:
        r["st"] = status_tl(r, kode, riwayat, hari, jadwal)
        # kekurangannya hanya urusan kantor: tidak perlu surat melengkapi
        r["hanya_kantor"] = bool(r["kantor"]) and not r["kurang"]
    pilih = {int(x) for x in (qp.get("pilih") or "").split(",") if x.isdigit()}
    for r in baris:
        r["dipilih"] = (r["id"] in pilih) if pilih else (r["st"]["kunci"] not in (
            "selesai", "batal", "kluster") and not (
            jenis == "pemberitahuan_lengkapi" and r["hanya_kantor"]))
    surat = kon.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM tl_berkas b WHERE b.surat_id = s.id) AS n "
        "FROM tl_surat s WHERE s.kunci_desa = ? AND s.tipologi = ? ORDER BY s.id DESC",
        (kunci, kode)).fetchall()
    isian = isian_bawaan_tl(kon, kode, kunci, jenis)
    kon.close()
    lain = [j for j in tl.DOKUMEN if j not in dok]
    return templates.TemplateResponse(request, "residu_tl_desa.html", konteks(
        request, kode=kode, kunci=kunci, info=info, baris=baris, jenis=jenis,
        dok=dok, lain=lain, dokumen=tl.DOKUMEN, isian=isian, pejabat=tl.PEJABAT,
        desa=baris[0]["desa_tampil"], kec=baris[0]["kec_tampil"], surat=surat,
        tahun=sorted({r["tahun"] or "?" for r in baris}), status_tl=STATUS_TL,
        nomor_bawaan=tl.nomor_bawaan(isian["tanggal"]),
        nomor_ba_bawaan=tl.nomor_ba_bawaan("…", isian["tanggal"])))


async def tl_dokumen(request: Request):
    """Pratinjau / unduh / unduh-dan-catat dokumen dari borang halaman desa."""
    if not boleh_tl(request):
        return tolak_tl(request)
    form = await request.form()
    kode, kunci, jenis = form.get("t") or "", form.get("d") or "", form.get("jenis") or ""
    aksi = form.get("aksi") or "pratinjau"
    if jenis not in tl.DOKUMEN:
        return tolak(request, "Jenis dokumen tidak dikenal.")
    ids = []
    for x in form.getlist("rid"):
        if str(x).isdigit() and int(x) not in ids:
            ids.append(int(x))
    kon = db.sambung()
    peta = {r["id"]: r for r in berkas_desa_tl(kon, request, kode, kunci)}
    pilih = [peta[i] for i in ids if i in peta]
    if not pilih:
        kon.close()
        return tolak(request, "Belum ada berkas yang dipilih (atau berkasnya di luar desa/"
                              "wilayah kerja ini). Kembali dan centang berkasnya dulu.")
    isian = nilai_isian_form(form)
    kurang = {r["id"]: kurang_untuk_surat(baca_kurang(form.get("kurang_%d" % r["id"])) if
                                          ("kurang_%d" % r["id"]) in form else r["kurang"])
              for r in pilih}
    desa, kec = pilih[0]["desa_tampil"], pilih[0]["kec_tampil"]
    ctx = {"desa": desa, "kecamatan": kec, "tipologi": kode, "isian": isian,
           "berkas": [berkas_dokumen(r, kurang[r["id"]]) for r in pilih]}
    blok = tl.susun(jenis, ctx)
    judul = "%s — %s %s" % (tl.DOKUMEN[jenis]["judul"], isian["sebutan"], desa)
    if aksi == "pratinjau":
        kon.close()
        return templates.TemplateResponse(request, "residu_tl_pratinjau.html", konteks(
            request, halaman=tl.ke_html_halaman(blok, tl.pakai_moto(jenis)),
            css=tl.CSS_PRATINJAU, judul_dok=judul, kode=kode, desa=desa, kec=kec,
            jumlah=len(pilih), form_items=[(k, v) for k, v in form.multi_items()
                                            if k != "aksi"],
            kembali="/residu/tindak-lanjut/desa?t=%s&d=%s&jenis=%s" % (
                quote(kode), quote(kunci), jenis)))
    if aksi == "catat":
        nomor = isian["nomor_ba"] if jenis.startswith("ba_") else isian["nomor"]
        p = pengguna(request)
        cur = kon.execute(
            "INSERT INTO tl_surat (jenis, tipologi, kunci_desa, kecamatan, desa, nomor_surat, "
            "tanggal_surat, penandatangan, tanggal_kirim, batas_hari, jadwal_serah, "
            "jadwal_tempat, isian, dibuat_oleh, dibuat_pada) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (jenis, kode, kunci, kec, desa, nomor or None, isian["tanggal"] or hari_ini(),
             isian["penandatangan"], isian["tanggal_diterima"] or None,
             tl.DOKUMEN[jenis]["batas"] or None, isian["jadwal_serah"] or None,
             isian["jadwal_tempat"] or None, json.dumps(isian, ensure_ascii=False),
             p["nama"], sekarang()))
        sid = cur.lastrowid
        kon.executemany("INSERT INTO tl_berkas (surat_id, residu_id, kekurangan) VALUES (?,?,?)",
                        [(sid, r["id"], "\n".join(kurang[r["id"]]) or None) for r in pilih])
        tulis_log(kon, p["nama"], "Buat dokumen tindak lanjut tipologi", None,
                  "#%d %s %s %s/%s, %d berkas" % (sid, jenis, kode, kec, desa, len(pilih)))
        kon.commit()
        kon.close()
        return RedirectResponse("/residu/tindak-lanjut/surat/%d?baru=1" % sid, status_code=303)
    kon.close()
    return jawab_docx(tl.ke_docx(blok, judul, tl.pakai_moto(jenis)),
                      nama_berkas_tl(jenis, kode, desa, isian["tanggal"]))


def muat_surat_tl(kon, request, sid):
    """(surat, berkas[]) atau (None, None) bila tidak ada / di luar cakupan."""
    s = kon.execute("SELECT * FROM tl_surat WHERE id = ?", (sid,)).fetchone()
    if not s:
        return None, None
    c = cakupan(request)
    if c is not None and s["kunci_desa"].split("|")[0] not in c:
        return None, None
    peta = {r["id"]: r for r in kon.execute(
        SQL_TL_DASAR + "WHERE r.id IN (SELECT residu_id FROM tl_berkas WHERE surat_id = ?)",
        (sid,))}
    berkas = []
    for b in kon.execute("SELECT * FROM tl_berkas WHERE surat_id = ? ORDER BY rowid", (sid,)):
        r = peta.get(b["residu_id"])
        berkas.append({"b": dict(b), "r": dict(r) if r else None})
    return dict(s), berkas


def blok_surat_tersimpan(s, berkas):
    try:
        isian = json.loads(s["isian"] or "{}")
    except ValueError:
        isian = {}
    # nilai yang bisa diubah di halaman surat menimpa isian saat dibuat
    if s["jenis"].startswith("ba_"):
        isian["nomor_ba"] = s["nomor_surat"] or ""
    else:
        isian["nomor"] = s["nomor_surat"] or ""
    isian["tanggal"] = s["tanggal_surat"] or isian.get("tanggal", "")
    isian["tanggal_diterima"] = s["tanggal_kirim"] or ""
    isian["jadwal_serah"] = s["jadwal_serah"] or ""
    isian["jadwal_tempat"] = s["jadwal_tempat"] or ""
    isian["penandatangan"] = s["penandatangan"] or isian.get("penandatangan", "kakan")
    data = [berkas_dokumen(x["r"], kurang_untuk_surat(baca_kurang(x["b"]["kekurangan"])))
            for x in berkas if x["r"]]
    ctx = {"desa": s["desa"], "kecamatan": s["kecamatan"], "tipologi": s["tipologi"],
           "isian": isian, "berkas": data}
    return tl.susun(s["jenis"], ctx)


HASIL_TL = [("", "Menunggu"), ("diambil", "Sudah diambil/diserahkan"),
            ("dilengkapi", "Sudah dilengkapi — siap diserahkan"),
            ("menolak", "Menolak/tidak bersedia"), ("tidak_hadir", "Tidak datang/tidak ada kabar")]


async def tl_surat(request: Request):
    if not boleh_tl(request):
        return tolak_tl(request)
    sid = request.path_params["surat_id"]
    kon = db.sambung()
    s, berkas = muat_surat_tl(kon, request, sid)
    if s is None:
        kon.close()
        return tolak(request, "Surat tindak lanjut tidak ditemukan atau di luar wilayah kerja Anda.")
    if request.method == "POST":
        form = await request.form()
        p = pengguna(request)
        tgl = lambda k: (form.get(k) or "").strip() if tl.ke_tanggal(form.get(k)) else None
        try:
            batas = max(0, int(form.get("batas_hari") or 0)) or None
        except ValueError:
            batas = s["batas_hari"]
        status = form.get("status") if form.get("status") in ("aktif", "selesai", "batal") else s["status"]
        kon.execute(
            "UPDATE tl_surat SET nomor_surat=?, tanggal_surat=?, penandatangan=?, "
            "tanggal_kirim=?, batas_hari=?, jadwal_serah=?, jadwal_tempat=?, status=?, "
            "catatan=?, diubah_oleh=?, diubah_pada=? WHERE id=?",
            (isi(form, "nomor_surat"), tgl("tanggal_surat") or s["tanggal_surat"],
             form.get("penandatangan") if form.get("penandatangan") in tl.PEJABAT else s["penandatangan"],
             tgl("tanggal_kirim"), batas, tgl("jadwal_serah"), isi(form, "jadwal_tempat"),
             status, isi(form, "catatan"), p["nama"], sekarang(), sid))
        sah = {h for h, _ in HASIL_TL}
        for x in berkas:
            rid = x["b"]["residu_id"]
            hasil = form.get("hasil_%d" % rid)
            if hasil is None:
                continue
            hasil = hasil if hasil in sah else ""
            ht = (form.get("htgl_%d" % rid) or "").strip()
            ht = ht if tl.ke_tanggal(ht) else (hari_ini() if hasil else None)
            if hasil != (x["b"]["hasil"] or "") or (ht or None) != x["b"]["hasil_tanggal"] \
                    or isi(form, "hcat_%d" % rid) != x["b"]["hasil_catatan"]:
                kon.execute("UPDATE tl_berkas SET hasil=?, hasil_tanggal=?, hasil_oleh=?, "
                            "hasil_catatan=? WHERE surat_id=? AND residu_id=?",
                            (hasil or None, ht if hasil else None, p["nama"],
                             isi(form, "hcat_%d" % rid), sid, rid))
        tulis_log(kon, p["nama"], "Ubah progres tindak lanjut tipologi", None,
                  "#%d %s %s %s" % (sid, s["jenis"], s["tipologi"], s["desa"]))
        kon.commit()
        kon.close()
        return RedirectResponse("/residu/tindak-lanjut/surat/%d?tersimpan=1" % sid,
                                status_code=303)
    riwayat = muat_riwayat_tl(kon)
    jadwal = muat_jadwal_tl(kon)
    unggahan = kon.execute("SELECT id, nama, ukuran FROM tl_unggahan WHERE id = ?",
                           (s["unggah_id"],)).fetchone() if s.get("unggah_id") else None
    kon.close()
    hari = date.today()
    for x in berkas:
        if x["r"]:
            x["st"] = status_tl(x["r"], s["tipologi"], riwayat, hari, jadwal)
    jatuh = jatuh_tempo(s)
    mulai = tl.ke_tanggal(s["tanggal_kirim"])
    persen_waktu = None
    if jatuh and mulai:
        lama = max(1, (jatuh - mulai).days)
        persen_waktu = max(0, min(100, round((hari - mulai).days / lama * 100)))
    hitung = {h: sum(1 for x in berkas if (x["b"]["hasil"] or "") == h) for h, _ in HASIL_TL}
    return templates.TemplateResponse(request, "residu_tl_surat.html", konteks(
        request, s=s, berkas=berkas, dok=tl.DOKUMEN[s["jenis"]], info=tl.info_tipologi(s["tipologi"]),
        jatuh=jatuh, sisa=(jatuh - hari).days if jatuh else None, persen_waktu=persen_waktu,
        hasil_tl=HASIL_TL, hitung=hitung, pejabat=tl.PEJABAT, baru=request.query_params.get("baru"),
        unggahan=unggahan,
        tersimpan=request.query_params.get("tersimpan"),
        kunci_url=quote(s["kunci_desa"])))


async def tl_surat_docx(request: Request):
    if not boleh_tl(request):
        return tolak_tl(request)
    kon = db.sambung()
    s, berkas = muat_surat_tl(kon, request, request.path_params["surat_id"])
    kon.close()
    if s is None:
        return tolak(request, "Surat tindak lanjut tidak ditemukan atau di luar wilayah kerja Anda.")
    if s.get("unggah_id"):
        return RedirectResponse("/residu/tindak-lanjut/unggahan/%d" % s["unggah_id"], status_code=303)
    blok = blok_surat_tersimpan(s, berkas)
    judul = "%s — %s" % (tl.DOKUMEN[s["jenis"]]["judul"], s["desa"])
    return jawab_docx(tl.ke_docx(blok, judul, tl.pakai_moto(s["jenis"])),
                      nama_berkas_tl(s["jenis"], s["tipologi"], s["desa"], s["tanggal_surat"]))


async def tl_surat_pratinjau(request: Request):
    if not boleh_tl(request):
        return tolak_tl(request)
    kon = db.sambung()
    s, berkas = muat_surat_tl(kon, request, request.path_params["surat_id"])
    kon.close()
    if s is None:
        return tolak(request, "Surat tindak lanjut tidak ditemukan atau di luar wilayah kerja Anda.")
    if s.get("unggah_id"):
        return RedirectResponse("/residu/tindak-lanjut/unggahan/%d" % s["unggah_id"], status_code=303)
    blok = blok_surat_tersimpan(s, berkas)
    return templates.TemplateResponse(request, "residu_tl_pratinjau.html", konteks(
        request, halaman=tl.ke_html_halaman(blok, tl.pakai_moto(s["jenis"])),
        css=tl.CSS_PRATINJAU, judul_dok=tl.DOKUMEN[s["jenis"]]["judul"], kode=s["tipologi"],
        desa=s["desa"], kec=s["kecamatan"], jumlah=len(berkas), form_items=None,
        unduh="/residu/tindak-lanjut/surat/%d.docx" % s["id"],
        kembali="/residu/tindak-lanjut/surat/%d" % s["id"]))


async def tl_progres(request: Request):
    if not boleh_tl(request):
        return tolak_tl(request)
    kec = request.query_params.get("kec") or ""
    kon = db.sambung()
    semua = muat_residu_tl(kon, request)
    riwayat = muat_riwayat_tl(kon)
    jadwal_berkas = muat_jadwal_tl(kon)
    c = cakupan(request)
    jadwal_tl = [dict(j) for j in kon.execute(
        "SELECT j.*, (SELECT COUNT(*) FROM tl_jadwal_berkas b WHERE b.jadwal_id = j.id) AS n, "
        "(SELECT COUNT(*) FROM tl_jadwal_berkas b WHERE b.jadwal_id = j.id "
        " AND b.hasil = 'diserahkan') AS n_serah FROM tl_jadwal j WHERE j.status <> 'batal' "
        "ORDER BY j.tanggal, j.jam")]
    surat = [dict(s) for s in kon.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM tl_berkas b WHERE b.surat_id = s.id) AS n, "
        "(SELECT COUNT(*) FROM tl_berkas b WHERE b.surat_id = s.id AND b.hasil = 'diambil') AS n_ambil, "
        "(SELECT COUNT(*) FROM tl_berkas b WHERE b.surat_id = s.id AND b.hasil = 'dilengkapi') AS n_lengkap, "
        "(SELECT COUNT(*) FROM tl_berkas b WHERE b.surat_id = s.id AND b.hasil = 'menolak') AS n_tolak "
        "FROM tl_surat s WHERE s.status <> 'batal' ORDER BY s.id DESC")]
    kon.close()
    hari = date.today()
    pilihan_kec = sorted({(kunci_kec(r["kec"]), r["kec_tampil"]) for r in semua},
                         key=lambda x: x[1])
    surat = [s for s in surat if (c is None or s["kunci_desa"].split("|")[0] in c)
             and (not kec or s["kunci_desa"].split("|")[0] == kec)]
    for s in surat:
        s["jatuh"] = jatuh_tempo(s)
        s["sisa"] = (s["jatuh"] - hari).days if s["jatuh"] else None
        mulai = tl.ke_tanggal(s["tanggal_kirim"])
        s["persen"] = (max(0, min(100, round((hari - mulai).days / max(1, (s["jatuh"] - mulai).days) * 100)))
                       if s["jatuh"] and mulai else None)
        s["judul"] = tl.DOKUMEN.get(s["jenis"], {}).get("judul", s["jenis"])
        s["berwaktu"] = s["jenis"] in tl.DOKUMEN_BERWAKTU
    berwaktu = [s for s in surat if s["berwaktu"] and s["status"] == "aktif"]
    draf = [s for s in berwaktu if not s["tanggal_kirim"]]
    berjalan = sorted([s for s in berwaktu if s["jatuh"]], key=lambda s: s["jatuh"])
    jadwal = sorted([s for s in surat if s["jadwal_serah"]], key=lambda s: s["jadwal_serah"])
    jadwal_datang = [s for s in jadwal if s["jadwal_serah"] >= hari.isoformat()]
    jadwal_lewat = [s for s in jadwal if s["jadwal_serah"] < hari.isoformat()][-10:]
    jadwal_tl = [j for j in jadwal_tl if (c is None or j["kunci_desa"].split("|")[0] in c)
                 and (not kec or j["kunci_desa"].split("|")[0] == kec)]
    jadwal_rencana = [j for j in jadwal_tl if j["status"] == "rencana"]
    jadwal_selesai = sorted([j for j in jadwal_tl if j["status"] == "selesai"],
                            key=lambda j: (j["tanggal"], j["jam"] or ""), reverse=True)[:15]

    rekom, siap = {}, {}
    hitung = {k: 0 for k in STATUS_TL}
    for r in semua:
        if kec and kunci_kec(r["kec"]) != kec:
            continue
        for kode in r["kode"]:
            st = status_tl(r, kode, riwayat, hari, jadwal_berkas)
            if not st["surat"] and not st["jadwal"]:
                continue
            hitung[st["kunci"]] += 1
            if st["kunci"] in ("rekom", "siap"):
                tujuan = rekom if st["kunci"] == "rekom" else siap
                g = tujuan.setdefault((r["kunci_desa"], kode), {
                    "kunci": r["kunci_desa"], "kode": kode, "kec": r["kec_tampil"],
                    "desa": r["desa_tampil"], "berkas": []})
                g["berkas"].append({"r": r, "st": st})
    urut = lambda d: sorted(d.values(), key=lambda g: (g["kec"], g["desa"], g["kode"]))
    return templates.TemplateResponse(request, "residu_tl_progres.html", konteks(
        request, surat=surat, draf=draf, berjalan=berjalan, jadwal_datang=jadwal_datang,
        jadwal_lewat=jadwal_lewat, rekom=urut(rekom), siap=urut(siap), hitung=hitung,
        jadwal_rencana=jadwal_rencana, jadwal_selesai=jadwal_selesai,
        desa_pilihan=desa_pilihan_tl(semua, kec), pesan=request.query_params.get("pesan"),
        pilihan_kec=pilihan_kec, kec=kec, hari=hari, status_tl=STATUS_TL,
        tgl=tl.tgl_id, hari_tgl=tl.hari_tgl_id))



# ---- jadwal & realisasi penyerahan sertipikat (tidak harus lewat surat)
HASIL_SERAH = [("", "Belum"), ("diserahkan", "Sudah diserahkan"),
               ("tidak_hadir", "Tidak hadir/tidak ada kabar")]
STATUS_JADWAL = [("rencana", "Rencana"), ("selesai", "Selesai"), ("batal", "Batal")]


def desa_pilihan_tl(semua, kec=""):
    """[(kunci_desa, "Desa (Kecamatan)")] dari berkas bertipologi dalam cakupan."""
    peta = {}
    for r in semua:
        if kec and kunci_kec(r["kec"]) != kec:
            continue
        peta.setdefault(r["kunci_desa"], "%s (%s)" % (r["desa_tampil"], r["kec_tampil"]))
    return sorted(peta.items(), key=lambda x: x[1])


def daftar_petugas_tl(kon):
    return [r["nama"] for r in kon.execute(
        "SELECT nama FROM petugas WHERE aktif = 1 ORDER BY nama")]


def isian_jadwal(form, request, lama=None):
    """Nilai borang jadwal yang sudah diperiksa; ValueError bila tidak sah.

    Tanggal yang sudah lewat (mencatat penyerahan yang sudah terjadi) dan
    petugas selain diri sendiri hanya boleh dipilih Admin."""
    tgl = (form.get("tanggal") or "").strip()
    if not tl.ke_tanggal(tgl):
        raise ValueError("Tanggal penyerahan wajib diisi.")
    admin = is_admin(request)
    if not admin and tgl < hari_ini() and not (lama and tgl == lama["tanggal"]):
        raise ValueError("Tanggal yang sudah lewat hanya bisa dipilih Admin.")
    jam = (form.get("jam") or "").strip()
    if jam and not re.fullmatch(r"\d{1,2}:\d{2}", jam):
        raise ValueError("Jam tidak valid (contoh 09:00).")
    if admin:
        petugas = isi(form, "petugas")
    else:
        petugas = (lama["petugas"] if lama and lama["petugas"] else petugas_aktif(request)) or None
    status = form.get("status") if form.get("status") in dict(STATUS_JADWAL) else (
        lama["status"] if lama else "rencana")
    return {"tanggal": tgl, "jam": jam or None, "tempat": isi(form, "tempat"),
            "petugas": petugas, "pendamping": isi(form, "pendamping"),
            "catatan": isi(form, "catatan"), "status": status}


def serahkan_residu(kon, j, rid, penerima, siapa):
    """Tandai satu residu sudah diserahkan menurut jadwal j; residu yang sudah
    tercatat diserahkan tidak ditimpa. True bila berubah."""
    r = kon.execute("SELECT sudah_diserahkan, nomor_hak FROM residu WHERE id = ?",
                    (rid,)).fetchone()
    if not r or r["sudah_diserahkan"]:
        return False
    kon.execute(
        "UPDATE residu SET sudah_diserahkan = 1, status = 'Sudah Diserahkan', tanggal_serah = ?, "
        "petugas = COALESCE(?, petugas), penerima = COALESCE(?, penerima), "
        "diubah_oleh = ?, diubah_pada = ? WHERE id = ?",
        (j["tanggal"], j["petugas"], penerima or None, siapa or None, sekarang(), rid))
    tulis_log(kon, siapa, "Serahkan sertipikat (tindak lanjut tipologi)", None,
              "%s: jadwal #%d, %s" % (r["nomor_hak"] or "-", j["id"], j["tanggal"]))
    return True


def kunci_berkas_tl(r):
    """Satu sertipikat bisa tercatat di beberapa baris residu (mis. satu baris per
    tipologi); kunci ini menyatukannya: desa + nomor berkas + tahun."""
    nb, th = (r["nomor_berkas"] or "").strip(), (r["tahun"] or "").strip()
    if "/" in nb:
        nb, _, th2 = nb.partition("/")
        th = th2.strip() or th
    nb = nb.strip().lstrip("0")
    return (r["kunci_desa"], nb, th) if nb else ("#", r["id"])


def satukan_berkas_tl(baris, riwayat, hari, jadwal=None):
    """Baris residu -> satu entri per berkas: data baris wakil (yang belum
    diserahkan bila ada), semua id barisnya, gabungan tipologi, dan progres
    per tipologi."""
    grup = {}
    for r in baris:
        grup.setdefault(kunci_berkas_tl(r), []).append(r)
    out = []
    for rs in grup.values():
        wakil = next((r for r in rs if not r["sudah_diserahkan"]), rs[0])
        rs = [wakil] + [r for r in rs if r is not wakil]
        kode, progres = [], []
        for r in rs:
            for k in r["kode"]:
                if k not in kode:
                    kode.append(k)
                    progres.append((k, status_tl(r, k, riwayat, hari, jadwal)))
        x = dict(wakil)
        x.update(ids=[r["id"] for r in rs], ids_teks=",".join(str(r["id"]) for r in rs),
                 kode=kode, progres=progres, ganda=len(rs),
                 semua_diserahkan=all(r["sudah_diserahkan"] for r in rs),
                 st=progres[0][1] if progres else None)
        out.append(x)
    return out


def id_dari_form(form, sah):
    """Kelompok id residu dari kotak centang (nilai satu kotak: "12,13,14")."""
    hasil, sudah = [], set()
    for v in form.getlist("rid"):
        ids = []
        for p in str(v).split(","):
            p = p.strip()
            if p.isdigit() and int(p) in sah and int(p) not in sudah:
                ids.append(int(p))
                sudah.add(int(p))
        if ids:
            hasil.append(ids)
    return hasil


def berkas_jadwal_tl(semua, kunci, anggota, riwayat, jadwal, hari):
    """Berkas bertipologi satu desa (satu baris per berkas) untuk halaman jadwal;
    anggota: residu_id -> baris tl_jadwal_berkas."""
    out = satukan_berkas_tl([r for r in semua if r["kunci_desa"] == kunci], riwayat, hari, jadwal)
    for x in out:
        x["anggota"] = next((anggota[i] for i in x["ids"] if i in anggota), None)
    out.sort(key=lambda x: (not x["anggota"], x["semua_diserahkan"], x["tahun"] or "",
                            x["nomor_berkas"] or ""))
    return out


async def tl_jadwal_baru(request: Request):
    if not boleh_tl(request):
        return tolak_tl(request)
    kon = db.sambung()
    semua = muat_residu_tl(kon, request)
    if request.method == "POST":
        form = await request.form(max_fields=5000)
        kunci = form.get("d") or ""
        baris = [r for r in semua if r["kunci_desa"] == kunci]
        if not baris:
            kon.close()
            return tolak(request, "Desa tidak ditemukan atau di luar wilayah kerja akun Anda.")
        try:
            v = isian_jadwal(form, request)
        except ValueError as galat:
            kon.close()
            return tolak(request, str(galat))
        p = pengguna(request)
        cur = kon.execute(
            "INSERT INTO tl_jadwal (kunci_desa, kecamatan, desa, tanggal, jam, tempat, petugas, "
            "pendamping, status, catatan, dibuat_oleh, dibuat_pada) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (kunci, baris[0]["kec_tampil"], baris[0]["desa_tampil"], v["tanggal"], v["jam"],
             v["tempat"], v["petugas"], v["pendamping"], v["status"], v["catatan"], p["nama"],
             sekarang()))
        jid = cur.lastrowid
        ids = {r["id"] for r in baris}
        grup = id_dari_form(form, ids)
        pilih = [i for g in grup for i in g]
        kon.executemany("INSERT INTO tl_jadwal_berkas (jadwal_id, residu_id) VALUES (?,?)",
                        [(jid, rid) for rid in pilih])
        tulis_log(kon, p["nama"], "Buat jadwal penyerahan (tindak lanjut tipologi)", None,
                  "#%d %s/%s %s, %d berkas" % (jid, baris[0]["kec_tampil"],
                                               baris[0]["desa_tampil"], v["tanggal"], len(grup)))
        kon.commit()
        kon.close()
        return RedirectResponse("/residu/tindak-lanjut/jadwal/%d?baru=1" % jid, status_code=303)
    qp = request.query_params
    kunci = qp.get("d") or ""
    pilih = {int(x) for x in (qp.get("pilih") or "").split(",") if x.isdigit()}
    riwayat, jadwal = muat_riwayat_tl(kon), muat_jadwal_tl(kon)
    petugas = daftar_petugas_tl(kon)
    kon.close()
    hari = date.today()
    berkas = berkas_jadwal_tl(semua, kunci, {}, riwayat, jadwal, hari) if kunci else []
    for x in berkas:
        x["dipilih"] = any(i in pilih for i in x["ids"]) if pilih else (
            not x["semua_diserahkan"] and any(s["kunci"] == "siap" for _, s in x["progres"]))
    return templates.TemplateResponse(request, "residu_tl_jadwal.html", konteks(
        request, j=None, kunci=kunci, berkas=berkas, desa_pilihan=desa_pilihan_tl(semua),
        petugas=petugas, admin=is_admin(request), hasil_serah=HASIL_SERAH,
        status_jadwal=STATUS_JADWAL, unggahan=None, baru=None, tersimpan=None,
        desa=berkas[0]["desa_tampil"] if berkas else "", kec=berkas[0]["kec_tampil"] if berkas else ""))


def muat_jadwal_satu(kon, request, jid):
    j = kon.execute("SELECT * FROM tl_jadwal WHERE id = ?", (jid,)).fetchone()
    if not j:
        return None
    c = cakupan(request)
    if c is not None and j["kunci_desa"].split("|")[0] not in c:
        return None
    return dict(j)


async def tl_jadwal(request: Request):
    if not boleh_tl(request):
        return tolak_tl(request)
    jid = request.path_params["jadwal_id"]
    kon = db.sambung()
    j = muat_jadwal_satu(kon, request, jid)
    if j is None:
        kon.close()
        return tolak(request, "Jadwal penyerahan tidak ditemukan atau di luar wilayah kerja Anda.")
    semua = muat_residu_tl(kon, request)
    if request.method == "POST":
        form = await request.form(max_fields=5000)
        try:
            v = isian_jadwal(form, request, j)
        except ValueError as galat:
            kon.close()
            return tolak(request, str(galat))
        p = pengguna(request)
        kon.execute(
            "UPDATE tl_jadwal SET tanggal=?, jam=?, tempat=?, petugas=?, pendamping=?, status=?, "
            "catatan=?, diubah_oleh=?, diubah_pada=? WHERE id=?",
            (v["tanggal"], v["jam"], v["tempat"], v["petugas"], v["pendamping"], v["status"],
             v["catatan"], p["nama"], sekarang(), jid))
        j.update(v)
        ids = {r["id"] for r in semua if r["kunci_desa"] == j["kunci_desa"]}
        grup = id_dari_form(form, ids)
        pilih = {i for g in grup for i in g}
        lama = {x["residu_id"] for x in kon.execute(
            "SELECT residu_id FROM tl_jadwal_berkas WHERE jadwal_id = ?", (jid,))}
        for rid in lama - pilih:
            kon.execute("DELETE FROM tl_jadwal_berkas WHERE jadwal_id = ? AND residu_id = ?",
                        (jid, rid))
        sah = dict(HASIL_SERAH)
        serah = 0
        for g in grup:
            # satu berkas = satu sertipikat: semua baris residunya ikut hasil yang sama
            hasil = form.get("hasil_%d" % g[0]) if form.get("hasil_%d" % g[0]) in sah else ""
            penerima = isi(form, "penerima_%d" % g[0])
            berubah = False
            for rid in g:
                kon.execute("INSERT INTO tl_jadwal_berkas (jadwal_id, residu_id, hasil, penerima) "
                            "VALUES (?,?,?,?) ON CONFLICT (jadwal_id, residu_id) DO UPDATE SET "
                            "hasil = excluded.hasil, penerima = excluded.penerima",
                            (jid, rid, hasil or None, penerima))
                if hasil == "diserahkan" and serahkan_residu(kon, j, rid, penerima, p["nama"]):
                    berubah = True
            serah += berubah
        tulis_log(kon, p["nama"], "Ubah jadwal penyerahan (tindak lanjut tipologi)", None,
                  "#%d %s %s, %d berkas, %d baru diserahkan" % (
                      jid, j["desa"], v["tanggal"], len(grup), serah))
        kon.commit()
        kon.close()
        return RedirectResponse("/residu/tindak-lanjut/jadwal/%d?tersimpan=%d" % (jid, serah),
                                status_code=303)
    anggota = {x["residu_id"]: dict(x) for x in kon.execute(
        "SELECT * FROM tl_jadwal_berkas WHERE jadwal_id = ?", (jid,))}
    riwayat, jadwal = muat_riwayat_tl(kon), muat_jadwal_tl(kon)
    petugas = daftar_petugas_tl(kon)
    unggahan = kon.execute("SELECT id, nama, ukuran FROM tl_unggahan WHERE id = ?",
                           (j["unggah_id"],)).fetchone() if j["unggah_id"] else None
    kon.close()
    berkas = berkas_jadwal_tl(semua, j["kunci_desa"], anggota, riwayat, jadwal, date.today())
    for x in berkas:
        x["dipilih"] = bool(x["anggota"])
    if j["petugas"] and j["petugas"] not in petugas:
        petugas.append(j["petugas"])
    qp = request.query_params
    return templates.TemplateResponse(request, "residu_tl_jadwal.html", konteks(
        request, j=j, kunci=j["kunci_desa"], berkas=berkas, desa_pilihan=[],
        petugas=petugas, admin=is_admin(request), hasil_serah=HASIL_SERAH,
        status_jadwal=STATUS_JADWAL, unggahan=unggahan, baru=qp.get("baru"),
        tersimpan=qp.get("tersimpan"), desa=j["desa"], kec=j["kecamatan"]))


# ---- unggah surat yang dibuat di luar menu persuratan
BATAS_UNGGAH = 15 * 1024 * 1024
EKSTENSI_UNGGAH = (".pdf", ".docx", ".xlsx", ".xlsm", ".txt", ".csv", ".jpg", ".jpeg", ".png")


def jenis_unggah_pilihan():
    return [(k, v["judul"]) for k, v in tl.DOKUMEN.items()] + list(tl.JENIS_UNGGAH.items())


def cocokkan_unggahan(semua, info):
    """Berkas (dalam cakupan) yang nomor hak atau nomor berkas/tahunnya tertulis di surat."""
    hasil = []
    for r in semua:
        alasan = []
        h = tl.norm_hak(r["nomor_hak"] or r["nomor_hak_asli"] or "")
        hd = re.sub(r"\D", "", r["nomor_hak"] or r["nomor_hak_asli"] or "")
        if (h.count(".") >= 3 and h in info["hak"]) or (
                len(hd) >= 10 and hd in info.get("hak_digit", ())):
            alasan.append("nomor hak")
        nb, th = (r["nomor_berkas"] or "").strip(), (r["tahun"] or "").strip()
        if "/" in nb:
            nb, _, th2 = nb.partition("/")
            th = th2.strip() or th
        nb = nb.strip().lstrip("0")
        if nb and th and (nb, th) in info["berkas"]:
            alasan.append("nomor berkas")
        if alasan:
            hasil.append({"r": r, "alasan": alasan})
    return hasil


def tipologi_untuk_jenis(r, jenis):
    """Kode tipologi berkas yang rekomendasinya memuat jenis dokumen ini (atau kode pertamanya)."""
    for k in r["kode"]:
        if jenis in tl.info_tipologi(k).get("dokumen", []):
            return k
    return r["kode"][0] if r["kode"] else ""


def boleh_lihat_unggahan(kon, request, uid):
    if is_admin(request):
        return True
    u = kon.execute("SELECT dibuat_oleh FROM tl_unggahan WHERE id = ?", (uid,)).fetchone()
    if not u:
        return False
    if u["dibuat_oleh"] == petugas_aktif(request):
        return True
    c = cakupan(request)
    kunci = [x["kunci_desa"] for x in kon.execute(
        "SELECT kunci_desa FROM tl_surat WHERE unggah_id = ? UNION "
        "SELECT kunci_desa FROM tl_jadwal WHERE unggah_id = ?", (uid, uid))]
    return any(c is None or k.split("|")[0] in c for k in kunci)


async def tl_unggah(request: Request):
    """Unggah surat/BA/daftar penyerahan, baca isinya, lalu tampilkan berkas yang cocok."""
    if not boleh_tl(request):
        return tolak_tl(request)
    kon = db.sambung()
    semua = muat_residu_tl(kon, request)
    petugas = daftar_petugas_tl(kon)
    dasar = dict(desa_pilihan=desa_pilihan_tl(semua), petugas=petugas, admin=is_admin(request),
                 jenis_pilihan=jenis_unggah_pilihan(), galat=None)
    if request.method == "GET":
        kon.close()
        return templates.TemplateResponse(request, "residu_tl_unggah.html", konteks(
            request, u=None, **dasar))
    try:
        form = await request.form(max_files=2, max_fields=200)
    except MultiPartException:
        kon.close()
        return templates.TemplateResponse(request, "residu_tl_unggah.html", konteks(
            request, u=None, **{**dasar, "galat": "Unggahan tidak terbaca."}), status_code=400)
    p = pengguna(request)
    item = form.get("berkas")
    uid = int(form.get("unggah_id")) if str(form.get("unggah_id") or "").isdigit() else None
    if isinstance(item, UploadFile) and item.filename:
        data = await item.read()
        await item.close()
        nama = os.path.basename(item.filename)
        galat = None
        if not data:
            galat = "Berkasnya kosong."
        elif len(data) > BATAS_UNGGAH:
            galat = "Berkas terlalu besar (maks. %d MB)." % (BATAS_UNGGAH // 1024 // 1024)
        elif os.path.splitext(nama)[1].lower() not in EKSTENSI_UNGGAH:
            galat = "Jenis berkas belum didukung. Gunakan PDF, Word (.docx), Excel, atau foto."
        if galat:
            kon.close()
            return templates.TemplateResponse(request, "residu_tl_unggah.html", konteks(
                request, u=None, **{**dasar, "galat": galat}), status_code=400)
        teks = tl.teks_berkas(nama, data)
        uid = kon.execute(
            "INSERT INTO tl_unggahan (nama, tipe, ukuran, isi, teks, dibuat_oleh, dibuat_pada) "
            "VALUES (?,?,?,?,?,?,?)", (nama, item.content_type, len(data), data, teks,
                                       p["nama"], sekarang())).lastrowid
        kon.commit()
    if uid is None:
        kon.close()
        return templates.TemplateResponse(request, "residu_tl_unggah.html", konteks(
            request, u=None, **{**dasar, "galat": "Pilih berkas surat yang akan diunggah."}),
            status_code=400)
    u = kon.execute("SELECT id, nama, ukuran, teks, dibuat_oleh FROM tl_unggahan WHERE id = ?",
                    (uid,)).fetchone()
    if not u or not boleh_lihat_unggahan(kon, request, uid):
        kon.close()
        return tolak(request, "Berkas unggahan tidak ditemukan.")
    tambahan = (form.get("tambahan") or "").strip()
    info = tl.baca_surat((u["teks"] or "") + "\n" + tambahan)
    cocok = cocokkan_unggahan(semua, info)
    kunci_manual = form.get("d") or ""
    alasan = {x["r"]["id"]: x["alasan"] for x in cocok}
    kunci_cocok = {kunci_berkas_tl(x["r"]) for x in cocok}
    baris = [r for r in semua if kunci_berkas_tl(r) in kunci_cocok or r["kunci_desa"] == kunci_manual]
    riwayat, jadwal = muat_riwayat_tl(kon), muat_jadwal_tl(kon)
    kon.close()
    jenis = form.get("jenis") if form.get("jenis") in dict(jenis_unggah_pilihan()) else info["jenis"]
    grup, jumlah_cocok = {}, 0
    for x in satukan_berkas_tl(baris, riwayat, date.today(), jadwal):
        x["alasan"] = sorted({a for i in x["ids"] for a in alasan.get(i, [])})
        jumlah_cocok += bool(x["alasan"])
        # surat yang diunggah adalah fakta: semua berkas yang tertulis ikut dicentang;
        # hanya untuk bukti penyerahan, berkas yang sudah tercatat diserahkan dilewati
        x["dipilih"] = bool(x["alasan"]) and not (jenis == "penyerahan" and x["semua_diserahkan"])
        grup.setdefault(x["kunci_desa"], {"desa": x["desa_tampil"], "kec": x["kec_tampil"],
                                          "berkas": []})["berkas"].append(x)
    for g in grup.values():
        g["berkas"].sort(key=lambda x: (not x["alasan"], x["tahun"] or "", x["nomor_berkas"] or ""))
    return templates.TemplateResponse(request, "residu_tl_unggah.html", konteks(
        request, u=dict(u), info=info, grup=sorted(grup.values(), key=lambda g: (g["kec"], g["desa"])),
        jumlah_cocok=jumlah_cocok, jenis=jenis, tambahan=tambahan, kunci_manual=kunci_manual,
        terbaca=bool((u["teks"] or "").strip()), **dasar))


async def tl_unggah_simpan(request: Request):
    """Catat surat unggahan ke progres: surat/BA per desa & tipologi, atau
    realisasi penyerahan (berkas ditandai sudah diserahkan)."""
    if not boleh_tl(request):
        return tolak_tl(request)
    form = await request.form(max_fields=5000)
    uid = int(form.get("unggah_id")) if str(form.get("unggah_id") or "").isdigit() else 0
    jenis = form.get("jenis") or ""
    if jenis not in dict(jenis_unggah_pilihan()):
        return tolak(request, "Pilih jenis surat yang diunggah dahulu.")
    kon = db.sambung()
    u = kon.execute("SELECT id, nama FROM tl_unggahan WHERE id = ?", (uid,)).fetchone()
    if not u or not boleh_lihat_unggahan(kon, request, uid):
        kon.close()
        return tolak(request, "Berkas unggahan tidak ditemukan.")
    semua = {r["id"]: r for r in muat_residu_tl(kon, request)}
    pilih = [[semua[i] for i in g] for g in id_dari_form(form, set(semua))]  # per berkas
    if not pilih:
        kon.close()
        return tolak(request, "Belum ada berkas yang dicentang. Kembali dan pilih berkasnya.")
    p = pengguna(request)
    tgl = (form.get("tanggal") or "").strip()
    tgl = tgl if tl.ke_tanggal(tgl) else hari_ini()
    per_desa = {}
    for g in pilih:
        per_desa.setdefault(g[0]["kunci_desa"], []).append(g)
    tujuan = []
    if jenis == "penyerahan":
        # mencatat penyerahan yang sudah terjadi: tanggal mundur dibolehkan
        petugas = isi(form, "petugas") if is_admin(request) else (petugas_aktif(request) or None)
        jam = (form.get("jam") or "").strip()
        jam = jam if re.fullmatch(r"\d{1,2}:\d{2}", jam) else None
        for kunci, grup in per_desa.items():
            baris = [r for g in grup for r in g]
            j = {"tanggal": tgl, "petugas": petugas}
            j["id"] = kon.execute(
                "INSERT INTO tl_jadwal (kunci_desa, kecamatan, desa, tanggal, jam, tempat, petugas, "
                "status, catatan, unggah_id, dibuat_oleh, dibuat_pada) "
                "VALUES (?,?,?,?,?,?,?,'selesai',?,?,?,?)",
                (kunci, baris[0]["kec_tampil"], baris[0]["desa_tampil"], tgl, jam,
                 isi(form, "tempat"), petugas, "Dari unggahan: %s" % u["nama"], uid, p["nama"],
                 sekarang())).lastrowid
            for r in baris:
                kon.execute("INSERT INTO tl_jadwal_berkas (jadwal_id, residu_id, hasil) "
                            "VALUES (?,?,'diserahkan')", (j["id"], r["id"]))
                serahkan_residu(kon, j, r["id"], None, p["nama"])
            tujuan.append("/residu/tindak-lanjut/jadwal/%d" % j["id"])
    else:
        dok = tl.DOKUMEN[jenis]
        terima = (form.get("tanggal_diterima") or "").strip()
        terima = terima if tl.ke_tanggal(terima) else None
        nomor = isi(form, "nomor")
        for kunci, grup in per_desa.items():
            per_kode = {}
            for g in grup:
                kode = []
                for r in g:
                    kode += [k for k in r["kode"] if k not in kode]
                per_kode.setdefault(tipologi_untuk_jenis({"kode": kode}, jenis), []).extend(g)
            for kode, rs in per_kode.items():
                isian = {"sumber": "unggah", "tanggal": tgl, "nomor": nomor or ""}
                sid = kon.execute(
                    "INSERT INTO tl_surat (jenis, tipologi, kunci_desa, kecamatan, desa, nomor_surat, "
                    "tanggal_surat, tanggal_kirim, batas_hari, isian, catatan, unggah_id, "
                    "dibuat_oleh, dibuat_pada) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (jenis, kode, kunci, rs[0]["kec_tampil"], rs[0]["desa_tampil"], nomor, tgl,
                     terima, dok["batas"] or None, json.dumps(isian, ensure_ascii=False),
                     "Dari unggahan: %s" % u["nama"], uid, p["nama"], sekarang())).lastrowid
                kon.executemany(
                    "INSERT INTO tl_berkas (surat_id, residu_id, kekurangan) VALUES (?,?,?)",
                    [(sid, r["id"], "\n".join(r["kurang"]) or None) for r in rs])
                tujuan.append("/residu/tindak-lanjut/surat/%d" % sid)
    tulis_log(kon, p["nama"], "Catat surat unggahan (tindak lanjut tipologi)", None,
              "%s: %s, %d berkas, %d desa" % (u["nama"], jenis, len(pilih), len(per_desa)))
    kon.commit()
    kon.close()
    if len(tujuan) == 1:
        return RedirectResponse(tujuan[0] + "?tersimpan=1", status_code=303)
    return RedirectResponse("/residu/tindak-lanjut/progres?pesan=%s" % quote(
        "Surat unggahan tercatat: %d berkas di %d desa." % (len(pilih), len(per_desa))),
        status_code=303)


async def tl_unggahan_berkas(request: Request):
    if not boleh_tl(request):
        return tolak_tl(request)
    uid = request.path_params["unggah_id"]
    kon = db.sambung()
    ok = boleh_lihat_unggahan(kon, request, uid)
    u = kon.execute("SELECT nama, tipe, isi FROM tl_unggahan WHERE id = ?", (uid,)).fetchone() \
        if ok else None
    kon.close()
    if not u:
        return tolak(request, "Berkas unggahan tidak ditemukan.")
    import mimetypes
    tipe = mimetypes.guess_type(u["nama"])[0] or u["tipe"] or "application/octet-stream"
    aman = re.sub(r'[^A-Za-z0-9._ -]+', "-", u["nama"])
    return Response(u["isi"], media_type=tipe,
                    headers={"Content-Disposition": 'inline; filename="%s"' % aman})


async def simpan_akses_tl(request: Request):
    """Beri/cabut akses menu Tindak Lanjut Tipologi; hanya auth.PENGATUR_TL."""
    if not pengatur_tl(request):
        return tolak(request, "Akses menu Tindak Lanjut Tipologi hanya bisa diatur oleh akun %s."
                     % auth.PENGATUR_TL)
    form = await request.form()
    try:
        pid = int(form.get("id") or 0)
    except ValueError:
        pid = 0
    nilai = 1 if form.get("nilai") == "1" else 0
    kon = db.sambung()
    r = kon.execute("SELECT nama, username FROM petugas WHERE id = ?", (pid,)).fetchone()
    if r:
        kon.execute("UPDATE petugas SET akses_tindak_lanjut = ? WHERE id = ?", (nilai, pid))
        tulis_log(kon, petugas_aktif(request), "Ubah akses Tindak Lanjut Tipologi", None,
                  "%s -> %s" % (r["username"] or r["nama"], "dibuka" if nilai else "ditutup"))
        kon.commit()
    kon.close()
    return RedirectResponse("/pengguna#akses-tl", status_code=303)


class WajibMasuk(BaseHTTPMiddleware):
    """Semua halaman butuh sesi yang sah, kecuali daftar BEBAS."""

    async def dispatch(self, request, call_next):
        jalur = request.url.path
        if jalur.startswith(BEBAS):
            return await call_next(request)

        uid = request.session.get("uid")
        if uid:
            kon = db.sambung()
            r = kon.execute(
                "SELECT id, nama, username, peran, aktif, akses_tindak_lanjut "
                "FROM petugas WHERE id = ?",
                (uid,)).fetchone()
            kon.close()
            if r and r["aktif"] == 1:
                request.state.pengguna = dict(r)
                # akun Tim Residu hanya boleh membuka menu Residu PTSL
                if (r["peran"] in auth.PERAN_RESIDU_SAJA
                        and not jalur.startswith(JALUR_RESIDU)):
                    return tolak(request, PESAN_TANPA_AKSES)
                return await call_next(request)
            request.session.clear()

        tujuan = jalur + (("?" + request.url.query) if request.url.query else "")
        return RedirectResponse("/masuk?next=" + quote(tujuan, safe=""), status_code=303)


rute = [
    Route("/", beranda),
    Route("/katalog", katalog),
    Route("/katalog/centang", simpan_centang, methods=["POST"]),
    Route("/bidang/tambah", tambah_bidang, methods=["GET", "POST"]),
    Route("/bidang/cari.json", cari_bidang),
    Route("/bidang/{bidang_id:int}", detail),
    Route("/bidang/{bidang_id:int}/tambahan", simpan_tambahan, methods=["POST"]),
    Route("/bidang/{bidang_id:int}/hapus", hapus_bidang, methods=["POST"]),
    Route("/bidang/{bidang_id:int}/simpan", simpan_bidang, methods=["POST"]),
    Route("/bidang/{bidang_id:int}/pinjam", pinjam, methods=["POST"]),
    Route("/pinjam/{pinjam_id:int}/kembali", kembalikan, methods=["POST"]),
    Route("/sirkulasi", sirkulasi),
    Route("/monitoring", monitoring),
    Route("/monitoring/laporan.pdf", laporan_pdf),
    Route("/monitoring/desa", monitoring_desa),
    Route("/penugasan/{wilayah_id:int}", simpan_penugasan, methods=["POST"]),
    Route("/masuk", masuk, methods=["GET", "POST"]),
    Route("/keluar", keluar),
    Route("/ganti-sandi", ganti_sandi, methods=["GET", "POST"]),
    Route("/pengguna", daftar_pengguna),
    Route("/pengguna/simpan", simpan_pengguna, methods=["POST"]),
    Route("/pengguna/akses-tl", simpan_akses_tl, methods=["POST"]),
    Route("/rekap", rekap),
    Route("/rekap.csv", rekap_csv),
    Route("/rekap/kkp", simpan_kkp, methods=["POST"]),
    Route("/impor", halaman_impor),
    Route("/impor/jalankan", jalankan_impor, methods=["POST"]),
    Route("/residu", residu),
    Route("/residu.csv", residu_csv),
    Route("/residu.xlsx", residu_xlsx),
    Route("/residu.pdf", residu_pdf),
    Route("/residu/matriks.xlsx", residu_matriks_xlsx),
    Route("/residu/dashboard", residu_dasbor),
    Route("/residu/rekap", rekap_blanko),
    Route("/residu/rekap.csv", rekap_blanko_csv),
    Route("/residu/penyerahan", laporan_serah),
    Route("/residu/penyerahan.csv", laporan_serah_csv),
    Route("/residu/penyerahan.pdf", laporan_serah_pdf),
    Route("/residu/centang", centang_blanko, methods=["POST"]),
    Route("/residu/ganda", residu_ganda),
    Route("/residu/ganda/hapus", hapus_residu_ganda, methods=["POST"]),
    Route("/residu/ganda/gabung", gabung_residu_ganda, methods=["GET", "POST"]),
    Route("/residu/{residu_id:int}/simpan", simpan_residu, methods=["POST"]),
    Route("/residu/tipologi", simpan_tipologi, methods=["POST"]),
    Route("/residu/tipologi/rekap", rekap_tipologi),
    Route("/residu/tipologi/rekap.csv", rekap_tipologi_csv),
    Route("/residu/tipologi/rekap.pdf", rekap_tipologi_pdf),
    Route("/residu/tipologi/rekap.xlsx", rekap_tipologi_xlsx),
    Route("/residu/tindak-lanjut", tl_beranda),
    Route("/residu/tindak-lanjut/desa", tl_desa),
    Route("/residu/tindak-lanjut/dokumen", tl_dokumen, methods=["POST"]),
    Route("/residu/tindak-lanjut/progres", tl_progres),
    Route("/residu/tindak-lanjut/surat/{surat_id:int}.docx", tl_surat_docx),
    Route("/residu/tindak-lanjut/surat/{surat_id:int}/pratinjau", tl_surat_pratinjau),
    Route("/residu/tindak-lanjut/surat/{surat_id:int}", tl_surat, methods=["GET", "POST"]),
    Route("/residu/tindak-lanjut/jadwal/baru", tl_jadwal_baru, methods=["GET", "POST"]),
    Route("/residu/tindak-lanjut/jadwal/{jadwal_id:int}", tl_jadwal, methods=["GET", "POST"]),
    Route("/residu/tindak-lanjut/unggah", tl_unggah, methods=["GET", "POST"]),
    Route("/residu/tindak-lanjut/unggah/simpan", tl_unggah_simpan, methods=["POST"]),
    Route("/residu/tindak-lanjut/unggahan/{unggah_id:int}", tl_unggahan_berkas),
    Route("/residu/catatan", halaman_catatan),
    Route("/residu/catatan/simpan", simpan_catatan_baku, methods=["POST"]),
    Route("/residu/cocokkan", cocokkan_residu, methods=["POST"]),
    Route("/residu/impor", halaman_impor_residu),
    Route("/residu/impor/jalankan", jalankan_impor_residu, methods=["POST"]),
    Route("/opname", opname_beranda),
    Route("/opname/buka", opname_buka, methods=["POST"]),
    Route("/opname/{tahun:int}/ubah-target", opname_ubah_target, methods=["POST"]),
    Route("/opname/export.xlsx", opname_export_xlsx),
    Route("/opname/cari.json", opname_cari_json),
    Route("/opname/cek-tipologi", opname_cek_tipologi, methods=["POST"]),
    Route("/opname/tipologi-massal", opname_tipologi_massal, methods=["POST"]),
    Route("/opname/rekap", opname_rekap_petugas),
    Route("/opname/rekap.json", opname_rekap_json),
    Route("/opname/rekap/filter-kualitas", opname_filter_kualitas_toggle, methods=["POST"]),
    Route("/opname/rekap/kecuali", opname_kecuali_tambah, methods=["POST"]),
    Route("/opname/rekap/kecuali/{id:int}/hapus", opname_kecuali_hapus, methods=["POST"]),
    Route("/opname/rekap/petugas/{nama:str}", opname_rekap_petugas_detail),
    Route("/opname/{tahun:int}", opname_halaman_tahun),
    Route("/opname/{tahun:int}/baris.json", opname_baris_json),
    Route("/opname/{tahun:int}/baris", opname_simpan_baris, methods=["POST"]),
    Route("/opname/{tahun:int}/cek-ganda", opname_cek_ganda, methods=["POST"]),
    Route("/opname/{tahun:int}/{residu_id:int}/ubah", opname_ubah_baris, methods=["POST"]),
    Route("/opname/{tahun:int}/{residu_id:int}/setujui-tipologi", opname_setujui_tipologi,
          methods=["POST"]),
    Route("/opname/{tahun:int}/{residu_id:int}/hapus", opname_hapus_baris, methods=["POST"]),
    Mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static"),
]

lapisan = [
    Middleware(SessionMiddleware,
               secret_key=auth.kunci_rahasia(os.path.join(BASE_DIR, "rahasia.txt")),
               session_cookie="warkah_sesi", max_age=60 * 60 * 12, same_site="lax"),
    Middleware(WajibMasuk),
]

app = Starlette(routes=rute, middleware=lapisan)


def format_angka(n):
    try:
        return "{:,}".format(int(n)).replace(",", ".")
    except (TypeError, ValueError):
        return "0"


def persen(a, b):
    try:
        return (float(a) / float(b) * 100) if b else 0.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def versi_gaya():
    """Penanda versi berkas gaya, dipakai agar peramban tidak memakai
    tampilan lama dari cache setelah style.css diperbarui."""
    try:
        return str(int(os.path.getmtime(os.path.join(BASE_DIR, "static", "style.css"))))
    except OSError:
        return "1"


templates.env.filters["angka"] = format_angka
templates.env.filters["tanggal"] = laporan.tanggal_id
templates.env.globals["persen"] = persen
templates.env.globals["hari_ini"] = hari_ini
templates.env.globals["SUMBER_OPNAME"] = SUMBER_OPNAME
templates.env.globals["versi_gaya"] = versi_gaya


if __name__ == "__main__":
    db.siapkan().close()
    print("Aplikasi Warkah berjalan.")
    print("  Di komputer ini      : http://localhost:8000")
    print("  Dari komputer lain   : http://<alamat-ip-server>:8000")
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")
