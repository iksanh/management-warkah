"""Koneksi dan skema basis data Aplikasi Warkah."""
import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Letak berkas basis data. Di server diarahkan ke volume data lewat peubah
# lingkungan WARKAH_DB (mis. /var/lib/warkah/warkah.db) supaya tidak perlu
# mengubah isi berkas ini dan tidak bergantung pada symlink di folder rilis.
# Bila peubahnya tidak diisi, dipakai warkah.db di samping app.py seperti
# sebelumnya, sehingga jalannya di komputer sendiri tidak berubah.
DB_PATH = os.path.abspath(os.path.expanduser(
    os.environ.get("WARKAH_DB") or os.path.join(BASE_DIR, "warkah.db")))

JENIS_HAK = [
    ("BT1", "Hak Milik"),
    ("BT2", "Hak Guna Usaha"),
    ("BT3", "Hak Guna Bangunan"),
    ("BT4", "Hak Pakai"),
    ("BT5", "Hak Pengelolaan"),
    ("BT8", "Hak Wakaf"),
]

PETUGAS_AWAL = ["Iman", "Rian", "Mimin", "Bento"]

# tipologi permasalahan residu PTSL; kolom "nama" diisi/diubah lewat halaman
# Residu karena keterangan resminya tidak ikut tertulis di berkas Excel
# Kode bare "T1"/"T2"/"T3" bukan dari pedoman resmi (Lampiran I Surat Sekjen
# ATR/BPN No. HR.01/2123-100/XI/2022 hanya mengenal T1.1-T1.4 dst sebagai kode
# yang sah), tapi ditambahkan sebagai pilihan umum setingkat T4-T9 supaya
# petugas tetap bisa mencatat "ini masalah kelompok T1" sebelum sempat
# memastikan sub-kode yang tepat -- sama seperti kode tambahan T3.4 di bawah
# yang juga sudah lebih dulu dipakai kantor di luar pedoman resmi.
TIPOLOGI = [
    ("T1.1", "T1", 1), ("T1.2", "T1", 2), ("T1.3", "T1", 3), ("T1.4", "T1", 4),
    ("T1", "T1", 5),
    ("T2.1", "T2", 6), ("T2.2", "T2", 7), ("T2.3", "T2", 8), ("T2.4", "T2", 9),
    ("T2", "T2", 10),
    ("T3.1", "T3", 11), ("T3.2", "T3", 12), ("T3.3", "T3", 13), ("T3.4", "T3", 14),
    ("T3", "T3", 15),
    ("T4", "T4", 16), ("T5", "T5", 17), ("T6", "T6", 18), ("T7", "T7", 19),
    ("T8", "T8", 20), ("T9", "T9", 21),
]

# Catatan baku residu: kalimat yang berulang-ulang ditulis petugas saat mengisi
# catatan di halaman Residu, jadi tinggal dicentang. "kelompok" sengaja memakai
# nama tindak lanjut yang sama persis dengan tindak_lanjut_residu di bawah,
# supaya borang Ubah bisa langsung menampilkan kelompok yang sesuai dengan
# tindak lanjut yang sedang dipilih. Kelompok "Umum" selalu ikut tampil.
# Daftar ini hanya bibit awal; isinya ditambah/diubah lewat menu Catatan Residu.
CATATAN_BAKU = [
    ("LB1", "Lengkapi Berkas", "Fotokopi KTP pemohon belum ada", 1),
    ("LB2", "Lengkapi Berkas", "Fotokopi kartu keluarga belum ada", 2),
    ("LB3", "Lengkapi Berkas", "SPPT/bukti lunas PBB belum ada", 3),
    ("LB4", "Lengkapi Berkas", "Alas hak (surat keterangan tanah) belum lengkap", 4),
    ("LB5", "Lengkapi Berkas", "Surat pernyataan penguasaan fisik belum ditandatangani", 5),
    ("LB6", "Lengkapi Berkas", "Materai/tanda tangan belum lengkap", 6),
    ("LB7", "Lengkapi Berkas", "Surat keterangan waris belum ada", 7),
    ("LB8", "Lengkapi Berkas", "Berkas belum diserahkan kembali oleh pemohon", 8),
    ("PD1", "Perbaikan Data", "Nama pemegang hak tidak sesuai KTP", 20),
    ("PD2", "Perbaikan Data", "NIK belum ada / tidak sesuai", 21),
    ("PD3", "Perbaikan Data", "Tempat/tanggal lahir tidak sesuai", 22),
    ("PD4", "Perbaikan Data", "Alamat pemegang hak sudah berubah", 23),
    ("PD5", "Perbaikan Data", "Luas sertipikat tidak sesuai surat ukur", 24),
    ("PD6", "Perbaikan Data", "Nomor hak/NIB salah tulis", 25),
    ("PD7", "Perbaikan Data", "Letak desa/kecamatan tidak sesuai", 26),
    ("PD8", "Perbaikan Data", "Data pemegang hak ganda di KKP", 27),
    ("UM1", "Umum", "Pemohon sudah dihubungi, menunggu kedatangan", 40),
    ("UM2", "Umum", "Pemohon tidak berada di tempat/merantau", 41),
    ("UM3", "Umum", "Pemohon meninggal dunia, menunggu ahli waris", 42),
    ("UM4", "Umum", "Menunggu koordinasi dengan perangkat desa", 43),
    ("UM5", "Umum", "Berkas masih diproses di seksi lain", 44),
]

SKEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS wilayah (
    id              INTEGER PRIMARY KEY,
    kelompok        TEXT NOT NULL,
    kode_kec        TEXT NOT NULL,
    nama_kecamatan  TEXT NOT NULL,
    kode_desa       TEXT NOT NULL,
    nama_desa       TEXT NOT NULL,
    UNIQUE (kode_desa, nama_desa)
);
CREATE INDEX IF NOT EXISTS ix_wilayah_kec ON wilayah (nama_kecamatan);

CREATE TABLE IF NOT EXISTS jenis_hak (
    kode  TEXT PRIMARY KEY,
    nama  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS petugas (
    id                INTEGER PRIMARY KEY,
    nama              TEXT NOT NULL UNIQUE,
    username          TEXT UNIQUE,
    sandi             TEXT,
    peran             TEXT NOT NULL DEFAULT 'Petugas',
    aktif             INTEGER NOT NULL DEFAULT 1,
    dibuat_pada       TEXT,
    sandi_diubah_pada TEXT,
    terakhir_masuk    TEXT
);

-- satu baris = satu bidang / satu buku tanah (koleksi perpustakaan)
CREATE TABLE IF NOT EXISTS bidang (
    id                  INTEGER PRIMARY KEY,
    wilayah_id          INTEGER NOT NULL REFERENCES wilayah (id),
    jenis_hak           TEXT NOT NULL REFERENCES jenis_hak (kode),
    nomor_hak           TEXT NOT NULL,
    surat_ukur          TEXT,
    nib                 TEXT,
    luas                INTEGER,
    produk              TEXT,
    luas_peta           TEXT,
    validator_tekstual  TEXT,
    validator_peta      TEXT,
    blokir_internal     TEXT,
    kw                  TEXT,
    pemilik_pertama     TEXT,
    pemilik_akhir       TEXT
);
CREATE INDEX IF NOT EXISTS ix_bidang_nomor   ON bidang (nomor_hak);
CREATE INDEX IF NOT EXISTS ix_bidang_wilayah ON bidang (wilayah_id);
CREATE INDEX IF NOT EXISTS ix_bidang_jenis   ON bidang (jenis_hak);
CREATE INDEX IF NOT EXISTS ix_bidang_kw      ON bidang (kw);
CREATE INDEX IF NOT EXISTS ix_bidang_nib     ON bidang (nib);
CREATE INDEX IF NOT EXISTS ix_bidang_pemilik ON bidang (pemilik_akhir);
CREATE INDEX IF NOT EXISTS ix_bidang_su      ON bidang (surat_ukur);

-- "nomor panggil" perpustakaan: di mana warkah disimpan
CREATE TABLE IF NOT EXISTS penyimpanan (
    bidang_id   INTEGER PRIMARY KEY REFERENCES bidang (id),
    ruang       TEXT,
    lemari      TEXT,
    rak         TEXT,
    box         TEXT,
    no_urut     TEXT,
    catatan     TEXT,
    diubah_oleh TEXT,
    diubah_pada TEXT
);
CREATE INDEX IF NOT EXISTS ix_simpan_box ON penyimpanan (ruang, lemari, rak, box);

-- hasil inventarisasi / identifikasi per bidang
CREATE TABLE IF NOT EXISTS pemeriksaan (
    bidang_id           INTEGER PRIMARY KEY REFERENCES bidang (id),
    bt_ada              TEXT,
    bt_kondisi          TEXT,
    bt_sesuai           TEXT,
    su_ada              TEXT,
    su_kondisi          TEXT,
    su_sesuai           TEXT,
    warkah_ada          TEXT,
    warkah_no_berkas    TEXT,
    status_identifikasi TEXT,
    tindak_lanjut       TEXT,
    tempat              TEXT,
    tanggal             TEXT,
    petugas             TEXT,
    verifikator         TEXT,
    tanggal_verifikasi  TEXT,
    catatan             TEXT,
    diubah_pada         TEXT
);
CREATE INDEX IF NOT EXISTS ix_periksa_status  ON pemeriksaan (status_identifikasi);
CREATE INDEX IF NOT EXISTS ix_periksa_petugas ON pemeriksaan (petugas);

-- sirkulasi: peminjaman & pengembalian warkah
CREATE TABLE IF NOT EXISTS peminjaman (
    id               INTEGER PRIMARY KEY,
    bidang_id        INTEGER NOT NULL REFERENCES bidang (id),
    peminjam         TEXT NOT NULL,
    unit             TEXT,
    keperluan        TEXT,
    petugas_pinjam   TEXT,
    tanggal_pinjam   TEXT NOT NULL,
    jatuh_tempo      TEXT,
    tanggal_kembali  TEXT,
    petugas_kembali  TEXT,
    catatan          TEXT
);
CREATE INDEX IF NOT EXISTS ix_pinjam_bidang ON peminjaman (bidang_id);
CREATE INDEX IF NOT EXISTS ix_pinjam_aktif  ON peminjaman (tanggal_kembali);

-- penugasan inventarisasi per desa (dari file monitoring)
CREATE TABLE IF NOT EXISTS penugasan (
    wilayah_id     INTEGER PRIMARY KEY REFERENCES wilayah (id),
    petugas        TEXT,
    tanggal_mulai  TEXT,
    target_selesai TEXT,
    tanggal_selesai TEXT,
    status         TEXT,
    kendala        TEXT,
    catatan        TEXT
);

-- angka pembanding dari aplikasi KKP, diisi manual per desa pada halaman Rekap
CREATE TABLE IF NOT EXISTS rekap_kkp (
    wilayah_id  INTEGER PRIMARY KEY REFERENCES wilayah (id),
    jumlah      INTEGER,
    catatan     TEXT,
    diubah_oleh TEXT,
    diubah_pada TEXT
);

-- acuan kode tipologi permasalahan residu PTSL
CREATE TABLE IF NOT EXISTS tipologi (
    kode      TEXT PRIMARY KEY,
    kelompok  TEXT NOT NULL,
    nama      TEXT,
    urut      INTEGER
);

-- kalimat catatan yang tinggal dicentang di borang Ubah residu; kodenya yang
-- disimpan di residu.catatan_kode, jadi teksnya boleh diperbaiki kapan saja
-- tanpa mengubah data residu yang sudah tercatat
CREATE TABLE IF NOT EXISTS catatan_baku (
    kode      TEXT PRIMARY KEY,
    kelompok  TEXT NOT NULL,
    teks      TEXT NOT NULL,
    urut      INTEGER,
    aktif     INTEGER NOT NULL DEFAULT 1
);

-- satu baris = satu sertipikat PTSL yang belum diserahkan ke pemohon.
-- Bila nomor haknya ada di tabel bidang, baris ini menempel satu-lawan-satu
-- lewat bidang_id; bila belum ketemu, bidang_id dibiarkan kosong dan barisnya
-- tetap tersimpan supaya bisa dicocokkan lagi kemudian.
CREATE TABLE IF NOT EXISTS residu (
    id               INTEGER PRIMARY KEY,
    kunci            TEXT NOT NULL UNIQUE,
    bidang_id        INTEGER UNIQUE REFERENCES bidang (id),
    wilayah_id       INTEGER REFERENCES wilayah (id),
    tahun            TEXT,
    nomor_berkas     TEXT,
    nomor_hak        TEXT,
    nomor_hak_asli   TEXT,
    jenis_hak        TEXT,
    jenis_hak_teks   TEXT,
    desa_teks        TEXT,
    kecamatan_teks   TEXT,
    nama_pemegang    TEXT,
    no_seri_blanko   TEXT,
    luas             INTEGER,
    sudah_diserahkan INTEGER NOT NULL DEFAULT 0,
    tipologi         TEXT,
    keterangan       TEXT,
    blanko_ada       TEXT,
    blanko_petugas   TEXT,
    blanko_tanggal   TEXT,
    blanko_tempat    TEXT,
    blanko_diubah    TEXT,
    status           TEXT,
    tindak_lanjut    TEXT,
    petugas          TEXT,
    tanggal_serah    TEXT,
    penerima         TEXT,
    catatan          TEXT,
    catatan_kode     TEXT,
    sumber           TEXT,
    diimpor_pada     TEXT,
    diubah_oleh      TEXT,
    diubah_pada      TEXT
);
CREATE INDEX IF NOT EXISTS ix_residu_nomor   ON residu (nomor_hak);
CREATE INDEX IF NOT EXISTS ix_residu_tahun   ON residu (tahun);
CREATE INDEX IF NOT EXISTS ix_residu_wilayah ON residu (wilayah_id);
CREATE INDEX IF NOT EXISTS ix_residu_status  ON residu (status);
CREATE INDEX IF NOT EXISTS ix_residu_serah   ON residu (sudah_diserahkan);
-- ix_residu_blanko dibuat di migrasi(), sesudah kolomnya dipastikan ada

-- bidang yang dimasukkan sendiri lewat aplikasi, bukan dari tarikan KKP.
-- Buku tanah dan surat ukurnya ada secara fisik, tetapi nomor haknya sudah
-- tidak aktif di KKP -- umumnya karena penggantian/pemekaran desa, sehingga di
-- KKP terbit nomor hak baru yang tercatat di desa lain. Barisnya tetap memakai
-- tabel bidang supaya bisa diperiksa, disimpan lokasinya, dan dipinjam seperti
-- biasa; tabel ini yang menyimpan penanda, catatan, dan tautan ke bidang
-- pengganti yang kode haknya masih aktif.
CREATE TABLE IF NOT EXISTS bidang_tambahan (
    bidang_id       INTEGER PRIMARY KEY REFERENCES bidang (id),
    alasan          TEXT,
    catatan         TEXT,
    tautan_id       INTEGER REFERENCES bidang (id),
    tautan_catatan  TEXT,
    dibuat_oleh     TEXT,
    dibuat_pada     TEXT,
    diubah_oleh     TEXT,
    diubah_pada     TEXT
);
CREATE INDEX IF NOT EXISTS ix_tambahan_tautan ON bidang_tambahan (tautan_id);

-- catatan aktivitas ringkas
CREATE TABLE IF NOT EXISTS log_aktivitas (
    id        INTEGER PRIMARY KEY,
    waktu     TEXT NOT NULL,
    petugas   TEXT,
    aksi      TEXT NOT NULL,
    bidang_id INTEGER,
    rincian   TEXT
);
CREATE INDEX IF NOT EXISTS ix_log_waktu ON log_aktivitas (waktu DESC);

-- baris residu yang dihapus Admin dari halaman Residu ganda. Isi barisnya
-- disimpan utuh (JSON) sebagai cadangan, dan kuncinya dipakai impor RESIDU
-- PTSL supaya baris kembar yang sudah dibuang tidak muncul lagi saat impor ulang.
CREATE TABLE IF NOT EXISTS residu_dihapus (
    id            INTEGER PRIMARY KEY,
    residu_id     INTEGER,
    kunci         TEXT NOT NULL,
    nomor_hak     TEXT,
    data          TEXT NOT NULL,
    alasan        TEXT,
    dihapus_oleh  TEXT,
    dihapus_pada  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_residu_dihapus_kunci ON residu_dihapus (kunci);

-- tahun opname fisik residu K1 PTSL yang sudah dibuka (menu Opname Fisik
-- Residu); target/realisasi hanya angka laporan, dicatat sekali saat tahunnya
-- dibuka. Baris datanya sendiri disimpan di tabel residu (kolom sumber =
-- SUMBER_OPNAME di app.py), bukan di sini, supaya tetap ikut tampil di
-- Daftar Residu seperti baris residu lainnya.
CREATE TABLE IF NOT EXISTS opname_tahun (
    tahun         INTEGER PRIMARY KEY,
    target_k1     INTEGER,
    realisasi_k1  INTEGER,
    dibuka_oleh   TEXT,
    dibuka_pada   TEXT
);

-- baris opname (per desa dan/atau per nomor berkas, per tahun) yang
-- dikecualikan Admin dari skor Rekap Petugas -- cuma koreksi skor, baris
-- residu dan hitungan "Sudah diinput" di menu Opname Fisik Residu tidak
-- disentuh sama sekali (lihat opname_kecuali_tambah/hitung_rekap_petugas di
-- app.py)
CREATE TABLE IF NOT EXISTS opname_kecuali (
    id            INTEGER PRIMARY KEY,
    tahun         INTEGER NOT NULL,
    wilayah_id    INTEGER REFERENCES wilayah (id),
    nomor_berkas  TEXT,
    keterangan    TEXT,
    dibuat_oleh   TEXT,
    dibuat_pada   TEXT
);

-- Tindak Lanjut Tipologi residu K1 PTSL (menu Tindak Lanjut Tipologi): satu
-- baris tl_surat = satu dokumen tindak lanjut (pengumuman, pemberitahuan,
-- berita acara, ...) untuk berkas satu desa dalam satu tipologi. Baris
-- residu-nya dicatat di tl_berkas beserta salinan kekurangan saat surat
-- dibuat dan hasil tindak lanjut per berkas. residu_id sengaja tanpa
-- REFERENCES supaya penghapusan residu ganda tetap jalan seperti biasa.
CREATE TABLE IF NOT EXISTS tl_surat (
    id             INTEGER PRIMARY KEY,
    jenis          TEXT NOT NULL,
    tipologi       TEXT,
    kunci_desa     TEXT NOT NULL,
    kecamatan      TEXT,
    desa           TEXT,
    nomor_surat    TEXT,
    tanggal_surat  TEXT,
    penandatangan  TEXT,
    tanggal_kirim  TEXT,
    batas_hari     INTEGER,
    jadwal_serah   TEXT,
    jadwal_tempat  TEXT,
    isian          TEXT,
    status         TEXT NOT NULL DEFAULT 'aktif',
    catatan        TEXT,
    dibuat_oleh    TEXT,
    dibuat_pada    TEXT,
    diubah_oleh    TEXT,
    diubah_pada    TEXT
);
CREATE INDEX IF NOT EXISTS ix_tl_surat_desa ON tl_surat (kunci_desa, tipologi);

CREATE TABLE IF NOT EXISTS tl_berkas (
    surat_id       INTEGER NOT NULL REFERENCES tl_surat (id) ON DELETE CASCADE,
    residu_id      INTEGER NOT NULL,
    kekurangan     TEXT,
    hasil          TEXT,
    hasil_tanggal  TEXT,
    hasil_oleh     TEXT,
    hasil_catatan  TEXT,
    PRIMARY KEY (surat_id, residu_id)
);
CREATE INDEX IF NOT EXISTS ix_tl_berkas_residu ON tl_berkas (residu_id);

-- jadwal (dan realisasi) penyerahan sertipikat per desa, tidak harus berasal
-- dari surat yang disusun di aplikasi. Berkas yang ditandai "diserahkan" juga
-- dicatat sebagai sudah diserahkan di tabel residu (tanggal & petugasnya).
CREATE TABLE IF NOT EXISTS tl_jadwal (
    id             INTEGER PRIMARY KEY,
    kunci_desa     TEXT NOT NULL,
    kecamatan      TEXT,
    desa           TEXT,
    tanggal        TEXT NOT NULL,
    jam            TEXT,
    tempat         TEXT,
    petugas        TEXT,
    pendamping     TEXT,
    status         TEXT NOT NULL DEFAULT 'rencana',
    catatan        TEXT,
    unggah_id      INTEGER,
    dibuat_oleh    TEXT,
    dibuat_pada    TEXT,
    diubah_oleh    TEXT,
    diubah_pada    TEXT
);
CREATE INDEX IF NOT EXISTS ix_tl_jadwal_desa ON tl_jadwal (kunci_desa, tanggal);

CREATE TABLE IF NOT EXISTS tl_jadwal_berkas (
    jadwal_id      INTEGER NOT NULL REFERENCES tl_jadwal (id) ON DELETE CASCADE,
    residu_id      INTEGER NOT NULL,
    hasil          TEXT,
    penerima       TEXT,
    PRIMARY KEY (jadwal_id, residu_id)
);
CREATE INDEX IF NOT EXISTS ix_tl_jadwal_berkas_residu ON tl_jadwal_berkas (residu_id);

-- salinan surat/berita acara/daftar penyerahan yang diunggah (dibuat di luar
-- menu persuratan). Isinya disimpan di basis data supaya tidak hilang saat
-- folder rilis diganti.
CREATE TABLE IF NOT EXISTS tl_unggahan (
    id             INTEGER PRIMARY KEY,
    nama           TEXT NOT NULL,
    tipe           TEXT,
    ukuran         INTEGER,
    isi            BLOB,
    teks           TEXT,
    dibuat_oleh    TEXT,
    dibuat_pada    TEXT
);
"""

# daftar nilai baku untuk dropdown di aplikasi
PILIHAN = {
    "ada": ["Ada", "Tidak Ada", "Tidak Ditemukan", "Dipinjam", "Rusak/Hilang"],
    "kondisi": ["Baik", "Rusak Ringan", "Rusak Berat", "Lapuk/Sobek", "Tulisan Pudar"],
    "sesuai": ["Sesuai", "Tidak Sesuai", "Sebagian Sesuai", "Belum Dicek"],
    "status_identifikasi": ["Lengkap", "Tidak Lengkap", "Perlu Perbaikan Data",
                            "Perlu Scan Ulang", "Data Ganda", "Sudah Mati/Hapus",
                            "Belum Diperiksa"],
    "tindak_lanjut": ["Tidak Perlu", "Perbaikan Tekstual", "Perbaikan Spasial",
                      "Scan/Upload Dokumen", "Pengukuran Ulang", "Telusur Warkah",
                      "Lapor Koordinator"],
    "status_penugasan": ["Belum Mulai", "Proses", "Selesai Periksa", "Verifikasi",
                         "Revisi", "Tertunda"],
    "blanko": ["Ada", "Tidak Ada"],
    "status_residu": ["Belum Ditindaklanjuti", "Dalam Proses", "Siap Diserahkan",
                      "Sudah Diserahkan", "Batal/Dibatalkan", "Tidak Dapat Diselesaikan"],
    "tindak_lanjut_residu": ["Belum Ditentukan", "Panggil Pemohon", "Lengkapi Berkas",
                             "Perbaikan Data", "Ukur/Peta Ulang", "Koordinasi Desa",
                             "Serahkan Lewat Desa", "Ke Seksi Sengketa"],
    # sebab satu bidang harus dimasukkan sendiri karena tidak ikut terbawa
    # berkas tarikan KKP; dipakai sebagai penanda di katalog
    "alasan_tambahan": ["Penggantian/Pemekaran Desa", "Nomor Hak Tidak Aktif Lagi",
                        "Tidak Terbawa Tarikan KKP", "Hak Mati/Dihapus",
                        "Data KKP Belum Diperbaiki", "Lainnya"],
}


def sambung():
    """Koneksi SQLite siap pakai."""
    kon = sqlite3.connect(DB_PATH, timeout=30)
    kon.row_factory = sqlite3.Row
    kon.execute("PRAGMA foreign_keys = ON")
    return kon


# kolom yang ditambahkan setelah basis data pertama kali dibuat
TAMBAHAN_KOLOM = {
    "residu": [
        ("blanko_ada", "TEXT"),
        ("blanko_petugas", "TEXT"),
        ("blanko_tanggal", "TEXT"),
        ("blanko_tempat", "TEXT"),
        ("blanko_diubah", "TEXT"),
        ("catatan_kode", "TEXT"),
        # berkas residu yang dicari tetapi tidak ditemukan: barisnya tidak
        # dihapus, hanya dikeluarkan dari daftar residu aktif
        ("tidak_ditemukan", "INTEGER NOT NULL DEFAULT 0"),
        ("tidak_ditemukan_alasan", "TEXT"),
        ("tidak_ditemukan_oleh", "TEXT"),
        ("tidak_ditemukan_pada", "TEXT"),
    ],
    "petugas": [
        ("username", "TEXT"),
        ("sandi", "TEXT"),
        ("dibuat_pada", "TEXT"),
        ("sandi_diubah_pada", "TEXT"),
        ("terakhir_masuk", "TEXT"),
        # menu Tindak Lanjut Tipologi; hanya bisa diatur akun auth.PENGATUR_TL
        ("akses_tindak_lanjut", "INTEGER NOT NULL DEFAULT 0"),
    ],
    # surat yang tidak disusun di aplikasi tetapi diunggah
    "tl_surat": [
        ("unggah_id", "INTEGER"),
    ],
}


# Kecamatan Pinogu (dibentuk dari sebagian Suwawa Timur lewat Perda Bone
# Bolango No. 5/2012) belum pernah masuk tabel wilayah -- jadi 5 desa di
# bawahnya tidak bisa dipilih di mana pun di aplikasi, termasuk di menu
# Opname Fisik Residu dan Kecualikan Rekap Petugas. kode_kec/kode_desa
# persis dari Kemendagri; "kelompok" sementara dibuat tersendiri
# ("Kelompok Pinogu") karena kecamatan ini tidak pernah ikut pembagian
# kelompok yang sudah ada -- tinggal diubah lewat basis data bila kantor
# punya pembagian yang lebih sesuai.
WILAYAH_PINOGU = [
    ("Kelompok Pinogu", "75.03.18", "Pinogu", "75.03.18.2001", "Pinogu"),
    ("Kelompok Pinogu", "75.03.18", "Pinogu", "75.03.18.2002", "Bangio"),
    ("Kelompok Pinogu", "75.03.18", "Pinogu", "75.03.18.2003", "Dataran Hijau"),
    ("Kelompok Pinogu", "75.03.18", "Pinogu", "75.03.18.2004", "Pinogu Permai"),
    ("Kelompok Pinogu", "75.03.18", "Pinogu", "75.03.18.2005", "Tilonggibila"),
]


def migrasi(kon):
    """Tambahkan kolom baru pada basis data yang sudah terlanjur dibuat."""
    for tabel, kolom in TAMBAHAN_KOLOM.items():
        ada = {r["name"] for r in kon.execute("PRAGMA table_info(%s)" % tabel)}
        for nama, tipe in kolom:
            if nama not in ada:
                kon.execute("ALTER TABLE %s ADD COLUMN %s %s" % (tabel, nama, tipe))
    kon.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_petugas_username "
                "ON petugas (username) WHERE username IS NOT NULL")
    kon.execute("CREATE INDEX IF NOT EXISTS ix_residu_blanko ON residu (blanko_ada)")
    kon.execute("CREATE INDEX IF NOT EXISTS ix_residu_tidak_ditemukan "
                "ON residu (tidak_ditemukan)")
    # urutan tipologi ditata ulang di sini (bukan cuma lewat INSERT OR IGNORE
    # di siapkan()) supaya basis data lama yang kodenya sudah ada ikut urutan
    # terbaru juga -- termasuk kode umum T1/T2/T3 yang baru ditambahkan
    kon.executemany("UPDATE tipologi SET urut = ? WHERE kode = ?",
                    [(urut, kode) for kode, _, urut in TIPOLOGI])
    kon.executemany(
        "INSERT OR IGNORE INTO wilayah (kelompok, kode_kec, nama_kecamatan, kode_desa, "
        "nama_desa) VALUES (?,?,?,?,?)", WILAYAH_PINOGU)
    kon.commit()


def siapkan():
    """Buat tabel bila belum ada, lalu isi tabel acuan."""
    # SQLite hanya berkata "unable to open database file" bila foldernya tidak
    # ada, yang menyesatkan saat WARKAH_DB salah tulis; jadi diperiksa di sini
    # karena siapkan() memang dijalankan sekali sebelum aplikasi naik
    folder = os.path.dirname(DB_PATH)
    if folder and not os.path.isdir(folder):
        raise SystemExit(
            "folder basis data tidak ada: %s\n"
            "periksa peubah lingkungan WARKAH_DB (sekarang: %s)"
            % (folder, os.environ.get("WARKAH_DB") or "(tidak diisi)"))
    kon = sambung()
    kon.executescript(SKEMA)
    migrasi(kon)
    kon.executemany("INSERT OR IGNORE INTO jenis_hak (kode, nama) VALUES (?, ?)", JENIS_HAK)
    # Nama petugas awal hanya untuk basis data yang benar-benar masih kosong.
    # Kalau tetap dimasukkan setiap kali siapkan() jalan -- dan siapkan() jalan
    # di tiap deploy -- nama yang sudah diperbaiki lewat menu Pengguna akan
    # muncul lagi sebagai akun tanpa sandi sesudah rilis berikutnya.
    if kon.execute("SELECT COUNT(*) FROM petugas").fetchone()[0] == 0:
        kon.executemany("INSERT OR IGNORE INTO petugas (nama) VALUES (?)",
                        [(n,) for n in PETUGAS_AWAL])
    kon.executemany("INSERT OR IGNORE INTO tipologi (kode, kelompok, urut) "
                    "VALUES (?,?,?)", TIPOLOGI)
    # INSERT OR IGNORE: kalimat yang sudah diperbaiki lewat menu Catatan Residu
    # tidak ditimpa lagi setiap deploy, sama seperti keterangan tipologi
    kon.executemany("INSERT OR IGNORE INTO catatan_baku (kode, kelompok, teks, urut) "
                    "VALUES (?,?,?,?)", CATATAN_BAKU)
    kon.commit()
    return kon


if __name__ == "__main__":
    kon = siapkan()
    print("basis data siap:", DB_PATH,
          "(dari WARKAH_DB)" if os.environ.get("WARKAH_DB") else "(bawaan)")
    for t in ("wilayah", "bidang", "penyimpanan", "pemeriksaan", "peminjaman",
              "penugasan", "petugas", "jenis_hak", "rekap_kkp", "residu",
              "tipologi", "catatan_baku", "bidang_tambahan"):
        n = kon.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
        print("  %-14s %8d baris" % (t, n))
    kon.close()
