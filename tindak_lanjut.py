"""Tindak Lanjut Tipologi residu K1 PTSL: katalog tindak lanjut dan penyusun surat.

Dasar: Surat Sekretaris Jenderal Kementerian ATR/BPN Nomor HR.01/2123-100/XI/2022
tanggal 23 November 2022 (Petunjuk Penyelesaian K1 PTSL Tahun 2017-2021):
Lampiran I (tipologi & rekomendasi) dan Lampiran II-XI (format surat/berita acara),
dengan kop dan susunan surat yang sudah dipakai Kantah Kab. Bone Bolango.

Satu dokumen disusun sebagai daftar "blok" (kop, paragraf, tabel, tanda tangan,
...). Blok yang sama dipakai untuk dua keluaran: berkas Word (.docx, ditulis
langsung sebagai OOXML tanpa pustaka tambahan) dan pratinjau HTML, sehingga
yang dilihat di pratinjau sama dengan isi berkas Word yang diunduh.
"""
import io
import os
import re
import zipfile
from datetime import date
from html import escape as esc_html
from xml.sax.saxutils import escape as _esc

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO = os.path.join(BASE_DIR, "static", "logo_atrbpn.png")

SURAT_SEKJEN = ("Surat Sekretaris Jenderal Kementerian Agraria dan Tata Ruang/Badan "
                "Pertanahan Nasional Nomor HR.01/2123-100/XI/2022 tanggal 23 November 2022")

KOP_TEKS = {
    "baris": ["KEMENTERIAN AGRARIA DAN TATA RUANG/", "BADAN PERTANAHAN NASIONAL",
              "KANTOR PERTANAHAN KABUPATEN BONE BOLANGO", "PROVINSI GORONTALO"],
    "alamat": ("Jalan Prof. DR. Ing. B. J Habibie Desa Moutong Kec. Tilongkabila "
               "Telepon: (0435) 824582 email: kab-bonebolango@atrbpn.go.id"),
}
TEMPAT = "Bone Bolango"
KABUPATEN = "Kabupaten Bone Bolango"
MOTO = "Melayani, Profesional, Terpercaya"

# Penandatangan surat: hanya dua pilihan ini.
PEJABAT = {
    "kakan": {
        "label": "Kepala Kantor — Ilkham Mooduto, S.H.",
        "nama": "Ilkham Mooduto, S.H.",
        "nip": "19821006 200604 1 002",
        "jabatan": "Kepala Kantor Pertanahan",
        "baris": ["Kepala Kantor Pertanahan", "Kabupaten Bone Bolango,"],
    },
    "kasi": {
        "label": "Kepala Seksi Penetapan Hak dan Pendaftaran — Bahmid Kasim M. Hulopi, S.E.",
        "nama": "Bahmid Kasim M. Hulopi, S.E.",
        "nip": "19871005 200912 1 002",
        "jabatan": "Kepala Seksi Penetapan Hak dan Pendaftaran",
        "baris": ["a.n. Kepala Kantor Pertanahan", "Kabupaten Bone Bolango",
                  "Kepala Seksi Penetapan Hak dan Pendaftaran,"],
    },
}
TITIK = "……………………………"
TITIK_PENDEK = "…………"

BULAN = ["", "Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus",
         "September", "Oktober", "November", "Desember"]
HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
ROMAWI = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]


# ------------------------------------------------------------------ katalog
# Tipologi Permasalahan dan Rekomendasi Penyelesaian (Lampiran I). "dokumen"
# berurutan sesuai langkah rekomendasinya.
TIPOLOGI_TL = {
    "T1.1": {
        "kelompok": "Berkas lengkap, sertipikat sudah dicetak",
        "nama": "Peserta PTSL tidak diketahui keberadaannya/tidak dapat dihubungi pada saat akan diserahkan",
        "rekomendasi": [
            "Umumkan daftar nama Peserta PTSL yang belum mengambil sertipikat di Kantor Desa/Kelurahan selama 30 (tiga puluh) hari kalender (Lampiran II).",
            "Buat surat pemberitahuan kepada Peserta PTSL sesuai alamat KTP, paling banyak 2 (dua) kali, masing-masing selama 14 (empat belas) hari kalender (Lampiran III).",
            "Bila setelah 30 (tiga puluh) hari sejak diumumkan dan diberitahukan sertipikat belum/tidak diambil: batalkan nomor hak dengan Berita Acara Pembatalan Nomor Hak (Lampiran IV), pindahkan output ke kluster K3.1 dengan Berita Acara Pindah Kluster (Lampiran V), dan beri cap \"Sertipikat ini dinyatakan tidak berlaku\" lalu masukkan ke kategori blanko rusak dengan berita acara (Lampiran VI).",
        ],
        "dokumen": ["pengumuman", "pemberitahuan_peserta", "ba_pembatalan",
                    "ba_pindah_kluster", "ba_penelitian"],
        "kluster": "K3.1",
    },
    "T1.2": {
        "kelompok": "Berkas lengkap, sertipikat sudah dicetak",
        "nama": "Peserta PTSL tidak bersedia dikenakan BPHTB dan dicatatkan BPHTB Terutang pada sertipikat/buku tanah",
        "rekomendasi": [
            "Beritahukan kepada Peserta PTSL bahwa sertipikatnya tercatat BPHTB terutang dan harus melengkapi surat pernyataan BPHTB terutang (Lampiran VII).",
            "Bila Peserta PTSL tidak bersedia membuat surat pernyataan BPHTB terutang: Peserta membuat surat pernyataan tidak bersedia dikenakan BPHTB terutang (Lampiran VIII), lalu batalkan nomor hak (Lampiran IV) dan pindahkan output ke kluster K3.1 (Lampiran V).",
        ],
        "dokumen": ["bphtb_peserta", "pernyataan_bphtb", "ba_pembatalan", "ba_pindah_kluster"],
        "kluster": "K3.1",
    },
    "T1.3": {
        "kelompok": "Berkas lengkap, sertipikat sudah dicetak",
        "nama": "Peserta PTSL tidak bersedia menerima sertipikat karena tidak pernah mengajukan permohonan",
        "rekomendasi": [
            "Peserta PTSL membuat Surat Pernyataan tidak bersedia menerima sertipikat (Lampiran IX).",
            "Batalkan nomor hak dengan Berita Acara Pembatalan Nomor Hak (Lampiran IV).",
            "Pindahkan output ke kluster K3.1 dengan Berita Acara Pindah Kluster (Lampiran V).",
        ],
        "dokumen": ["pernyataan_tolak", "ba_pembatalan", "ba_pindah_kluster"],
        "kluster": "K3.1",
    },
    "T1.4": {
        "kelompok": "Berkas lengkap, sertipikat sudah dicetak",
        "nama": "Kesalahan data fisik (bentuk bidang, bidang tertukar, luas) atau data yuridis (nama peserta, double input, jenis hak)",
        "rekomendasi": [
            "Kepala Kantor memerintahkan penanggung jawab/petugas PTSL segera memperbaiki sertipikat produk PTSL tersebut dan menjadwalkan penyerahannya kepada penerima hak.",
            "Untuk kesalahan data fisik (bentuk bidang, bidang tertukar, kesalahan luas) dibuatkan review atau laporan sebagai eviden perbaikan.",
            "Dibuatkan Berita Acara Perbaikan Kesalahan Administrasi sesuai Permen ATR/Kepala BPN Nomor 6 Tahun 2018.",
        ],
        "dokumen": ["daftar_tindak_lanjut"],
    },
    "T2.1": {
        "kelompok": "Berkas lengkap, sertipikat belum dicetak",
        "nama": "Blanko buku tanah/sertipikat hilang, rusak, atau tertukar dengan surat ukur",
        "rekomendasi": [
            "Blanko hilang: periksa petugas terkait lebih dahulu, tuangkan dalam Berita Acara Pemeriksaan (Lampiran X) dan Berita Acara Penelitian (Lampiran VI).",
            "Blanko rusak atau tertukar: ganti blanko dengan Berita Acara Penelitian (Lampiran VI).",
            "Penanggung jawab/petugas PTSL segera mencetak sertipikat dengan blanko baru dan menjadwalkan penyerahannya; nomor seri blanko yang dilaporkan rusak/tertukar/hilang diblokir di aplikasi blanko/KKP.",
        ],
        "dokumen": ["ba_pemeriksaan", "ba_penelitian", "daftar_tindak_lanjut"],
    },
    "T2.2": {
        "kelompok": "Berkas lengkap, sertipikat belum dicetak",
        "nama": "Pejabat sebelumnya belum tanda tangan",
        "rekomendasi": [
            "Kepala Kantor memerintahkan penanggung jawab/petugas PTSL (tahun bersangkutan atau sekarang) segera menandatangani buku tanah dan sertipikat dengan memedomani SE Nomor 3/SE/X/2018 tentang Penandatanganan Buku Tanah dan Sertipikat dalam Keadaan Tertentu.",
            "Sesudah ditandatangani, sertipikat dijadwalkan penyerahannya (lanjut seperti T1.1 bila pemegang hak tidak datang).",
        ],
        "dokumen": ["daftar_tindak_lanjut"],
    },
    "T2.3": {
        "kelompok": "Berkas lengkap, sertipikat belum dicetak",
        "nama": "PBT dan SU belum ditandatangani",
        "rekomendasi": [
            "Swakelola: ditandatangani petugas tahun bersangkutan; bila sudah tidak ada (meninggal/tidak diketahui keberadaannya), ditandatangani petugas tahun berjalan dengan melampirkan berita acara.",
            "Pihak ketiga: ditandatangani Surveyor Berlisensi/KJSB; bila tidak diketahui keberadaannya, ditandatangani petugas yang ditugaskan Kepala Kantor dengan melampirkan Berita Acara dan Surat Tugas.",
            "Bila data fisiknya salah berdasarkan hasil pemeriksaan, PBT diperbaiki sesuai rekomendasi T1.4.",
        ],
        "dokumen": ["daftar_tindak_lanjut"],
    },
    "T2.4": {
        "kelompok": "Berkas lengkap, sertipikat belum dicetak",
        "nama": "Terdapat kesalahan data fisik pada PBT",
        "rekomendasi": [
            "PBT yang dapat diperbaiki: penanggung jawab/petugas PTSL memperbaiki data fisik dan PBT-nya (lewat penlok PTSL kembali, mekanisme PNBP, atau review tim Kajian Teknis), lalu dibuatkan Berita Acara Perbaikan Kesalahan Administrasi.",
            "PBT yang tidak dapat diperbaiki: dilakukan pembatalan PBT (Lampiran IV).",
            "Berita Acara dan Surat Tugas di-scan dan di-upload ke KKP sebagai eviden.",
        ],
        "dokumen": ["daftar_tindak_lanjut", "ba_pembatalan"],
    },
    "T3.1": {
        "kelompok": "Berkas belum lengkap/belum ada, sertipikat sudah dicetak",
        "nama": "Asli bukti penguasaan ada di bank/dijaminkan atau pada pihak ketiga lainnya",
        "rekomendasi": [
            "Kepala Kantor segera berkoordinasi dengan bank, pihak ketiga, dan Peserta PTSL untuk menyerahkan asli bukti penguasaan yang dijaminkan, ditukar dengan sertipikat, disaksikan dan diketahui Peserta PTSL sesuai mekanisme bank bersangkutan.",
        ],
        "dokumen": ["daftar_tindak_lanjut"],
    },
    "T3.2": {
        "kelompok": "Berkas belum lengkap/belum ada, sertipikat sudah dicetak",
        "nama": "Asli bukti penguasaan ada di Peserta PTSL",
        "rekomendasi": [
            "Kepala Kantor segera memberitahukan kepada Peserta PTSL untuk menyerahkan asli bukti penguasaan, selanjutnya sertipikat diserahkan kepada yang bersangkutan.",
            "Bila yang bersangkutan menolak: batalkan nomor hak (Lampiran IV) dan pindahkan output ke kluster K3.1 (Lampiran V).",
        ],
        "dokumen": ["pemberitahuan_lengkapi", "ba_pembatalan", "ba_pindah_kluster"],
        "kluster": "K3.1",
        "kurang_bawaan": "Asli bukti penguasaan/alas hak",
    },
    "T3.3": {
        "kelompok": "Berkas belum lengkap/belum ada, sertipikat sudah dicetak",
        "nama": "Berkas belum ada/belum ada alas hak/berkas belum pernah diserahkan",
        "rekomendasi": [
            "Kepala Kantor segera memberitahukan kepada Peserta PTSL untuk menyerahkan dan/atau melengkapi berkas/dokumen alas hak.",
            "Bila yang bersangkutan menolak: batalkan nomor hak (Lampiran IV), pindahkan output ke kluster K3.3 (Lampiran V); terdapat potensi pengembalian ke kas negara (biaya Puldadis dan pemeriksaan tanah dihitung Kepala Kantor lalu disetorkan).",
        ],
        "dokumen": ["pemberitahuan_lengkapi", "ba_pembatalan", "ba_pindah_kluster"],
        "kluster": "K3.3",
        "kurang_bawaan": "Berkas/dokumen alas hak",
    },
    "T4": {
        "kelompok": "Berkas belum lengkap atau belum ada, sertipikat belum dicetak",
        "nama": "Berkas belum lengkap atau berkas belum ada, sertipikat belum dicetak",
        "rekomendasi": [
            "Batalkan nomor hak bidang tanah tersebut dengan Berita Acara Pembatalan (Lampiran IV), termasuk pembatalan berkas fisik dan yuridis (BA Pembatalan berkas permohonan).",
            "Kembalikan blanko sertipikat terkait menjadi barang persediaan dengan Berita Acara Pengembalian Blanko (Lampiran XI) dan catat di Aplikasi Persediaan.",
            "Bila objeknya jelas, pindahkan output ke kluster K3.3 (Lampiran V); terdapat potensi pengembalian ke kas negara.",
        ],
        "dokumen": ["ba_pembatalan", "ba_pengembalian_blanko", "ba_pindah_kluster"],
        "kluster": "K3.3",
    },
    "T5": {
        "kelompok": "Berkas/sertipikat/buku tanah hilang di kantor",
        "nama": "Berkas permohonan Peserta PTSL dan/atau sertipikat dan buku tanah yang telah dicetak tidak ditemukan atau hilang di kantor",
        "rekomendasi": [
            "Berkas hilang tetapi buku tanah dan sertipikat ada: Berita Acara Pemeriksaan dan penggantian blanko (Lampiran X); cetak ulang berkas yang sudah di-scan, atau minta salinan kepada Peserta PTSL, atau buat warkah pengganti.",
            "Buku tanah dan sertipikat hilang tetapi berkas ada: Berita Acara Pemeriksaan dan penggantian blanko (Lampiran X), lalu buat buku tanah dan sertipikat pengganti dengan blanko baru.",
        ],
        "dokumen": ["ba_pemeriksaan", "daftar_tindak_lanjut"],
    },
    "T6": {
        "kelompok": "Sengketa/perkara",
        "nama": "Ada sengketa/perkara setelah tanggal pembukuan hak dan penerbitan sertipikat",
        "rekomendasi": [
            "Output dipindahkan ke kluster K2 dan dibuatkan Berita Acara Pindah Kluster (Lampiran V).",
        ],
        "dokumen": ["ba_pindah_kluster", "ba_pembatalan"],
        "kluster": "K2",
    },
    "T7": {
        "kelompok": "Tumpang tindih",
        "nama": "Tumpang tindih dengan kawasan hutan, bidang tanah sudah terdaftar, aset pemerintah/BUMN/BUMD yang belum terdaftar",
        "rekomendasi": [
            "Pindah kluster K2 (Lampiran V).",
            "Kepala Kantor memerintahkan penelitian untuk memastikan bidang tanah tumpang tindih.",
            "Bila tumpang tindih, berkas fisik dan yuridis dibatalkan dengan Berita Acara Pembatalan berkas permohonan (Lampiran IV); bila ada unsur kelalaian berpotensi pengembalian ke kas negara.",
        ],
        "dokumen": ["ba_pindah_kluster", "ba_pembatalan"],
        "kluster": "K2",
    },
    "T8": {
        "kelompok": "Data fisik tidak valid",
        "nama": "Data fisik tidak valid (belah tahu/deliniasi tidak sesuai fakta lapangan/salah bidang), sehingga sertipikat tidak dicetak",
        "rekomendasi": [
            "Kepala Kantor segera melaksanakan penelitian di lapangan.",
            "Bila terdapat kesalahan data fisik, perbaiki PBT (lihat rekomendasi T2.4).",
            "Bila PBT tidak valid dan tidak dapat diperbaiki, batalkan PBT (Lampiran IV) dan nomor daftar isian di KKP; terdapat potensi pengembalian biaya pengukuran, puldadis, dan pemeriksaan tanah ke kas negara.",
        ],
        "dokumen": ["daftar_tindak_lanjut", "ba_pembatalan"],
    },
    "T9": {
        "kelompok": "Lain-lain",
        "nama": "Permasalahan lain di luar T1-T8",
        "rekomendasi": ["Tindak lanjut ditentukan sesuai hasil penelitian; catat permasalahannya di Keterangan tambahan."],
        "dokumen": ["daftar_tindak_lanjut"],
    },
}
for _kel in ("T1", "T2", "T3"):
    TIPOLOGI_TL[_kel] = {
        "kelompok": "Kelompok %s (sub-kode belum dipastikan)" % _kel,
        "nama": "Kelompok %s — tentukan sub-kode tipologinya dahulu di Opname Fisik Residu" % _kel,
        "rekomendasi": ["Pastikan sub-kode tipologinya (mis. %s.1, %s.2, ...) supaya surat tindak lanjut yang tepat bisa disusun." % (_kel, _kel)],
        "dokumen": ["daftar_tindak_lanjut"] + (["pemberitahuan_lengkapi"] if _kel == "T3" else []),
    }
TIPOLOGI_TL["T3.4"] = {
    "kelompok": "Berkas belum lengkap/belum ada, sertipikat sudah dicetak",
    "nama": "Kode tambahan kantor (di luar pedoman resmi)",
    "rekomendasi": ["Kode ini tidak ada di Lampiran I; pastikan kode resminya (T3.1-T3.3) bila memungkinkan."],
    "dokumen": ["pemberitahuan_lengkapi", "daftar_tindak_lanjut"],
}

URUT_TIPOLOGI = ["T1.1", "T1.2", "T1.3", "T1.4", "T1", "T2.1", "T2.2", "T2.3", "T2.4", "T2",
                 "T3.1", "T3.2", "T3.3", "T3.4", "T3", "T4", "T5", "T6", "T7", "T8", "T9"]

# Jenis dokumen. "per": "desa" = satu surat untuk seluruh berkas yang dipilih,
# "peserta" = satu halaman/surat per berkas. "batas": jumlah hari kalender sejak
# surat diterima desa/peserta sampai tindak lanjut berikutnya (pembatalan).
DOKUMEN = {
    "pengumuman": {
        "judul": "Surat Pengantar & Pengumuman Pengambilan Sertipikat",
        "lampiran": "Lampiran II", "per": "desa", "batas": 30,
        "ket": "Ke Kepala Desa, ditempel di kantor desa selama 30 hari kalender. Berisi daftar sertipikat yang belum diambil.",
        "isian": ["nomor", "tanggal", "penandatangan", "sebutan", "tanggal_diterima",
                  "kalimat_batas", "jadwal_serah", "jadwal_tempat"],
    },
    "pemberitahuan_peserta": {
        "judul": "Surat Pemberitahuan Pengambilan Sertipikat ke Peserta",
        "lampiran": "Lampiran III", "per": "peserta", "batas": 14,
        "ket": "Satu surat per peserta, paling banyak 2 kali, masing-masing 14 hari kalender.",
        "isian": ["nomor", "tanggal", "penandatangan", "sebutan", "ke", "petugas_nama",
                  "petugas_hp", "tanggal_diterima"],
    },
    "pemberitahuan_lengkapi": {
        "judul": "Surat Pemberitahuan Penyelesaian Berkas PTSL (melengkapi berkas)",
        "lampiran": "format Kantah Bone Bolango, di luar SE", "per": "desa", "batas": 30,
        "ket": "Ke Kepala Desa, untuk tipologi yang peserta PTSL-nya diminta melengkapi berkas. Berisi daftar berkas dan hal yang perlu dilengkapi (diambil otomatis dari Catatan Kekurangan & Keterangan tambahan).",
        "isian": ["nomor", "tanggal", "penandatangan", "sebutan", "tanggal_diterima",
                  "jadwal_serah", "jadwal_tempat"],
    },
    "bphtb_peserta": {
        "judul": "Surat Pemberitahuan Melengkapi BPHTB",
        "lampiran": "Lampiran VII", "per": "peserta", "batas": 30,
        "ket": "Satu surat per peserta: diminta melengkapi bukti bayar BPHTB/pernyataan BPHTB terutang.",
        "isian": ["nomor", "tanggal", "penandatangan", "sebutan", "petugas_nama",
                  "petugas_hp", "tanggal_diterima"],
    },
    "pernyataan_bphtb": {
        "judul": "Surat Pernyataan Tidak Bersedia Bayar BPHTB/BPHTB Terutang",
        "lampiran": "Lampiran VIII", "per": "peserta", "batas": 0,
        "ket": "Formulir untuk ditandatangani peserta; nama, letak, dan luas sudah terisi.",
        "isian": ["sebutan"],
    },
    "pernyataan_tolak": {
        "judul": "Surat Pernyataan Tidak Bersedia Menerima Sertipikat",
        "lampiran": "Lampiran IX", "per": "peserta", "batas": 0,
        "ket": "Formulir untuk ditandatangani peserta; nama, letak, dan luas sudah terisi.",
        "isian": ["sebutan"],
    },
    "ba_pembatalan": {
        "judul": "Berita Acara Pembatalan",
        "lampiran": "Lampiran IV", "per": "desa", "batas": 0,
        "ket": "Pembatalan nomor hak / PBT / berkas permohonan, kalimatnya menyesuaikan tipologi.",
        "isian": ["nomor_ba", "tanggal", "sebutan", "tu_nama", "tu_nip", "nomor_di"],
    },
    "ba_pindah_kluster": {
        "judul": "Berita Acara Pindah Kluster",
        "lampiran": "Lampiran V", "per": "desa", "batas": 0,
        "ket": "Pindah kluster sesuai tipologi (K3.1 / K3.3 / K2).",
        "isian": ["nomor_ba", "tanggal", "sebutan", "tu_nama", "tu_nip", "nomor_ba_batal",
                  "kluster"],
    },
    "ba_penelitian": {
        "judul": "Berita Acara Penelitian (blanko hilang/rusak/tertukar)",
        "lampiran": "Lampiran VI", "per": "desa", "batas": 0,
        "ket": "Pernyataan buku tanah/sertipikat/surat ukur tidak berlaku dan harus diganti; memuat daftar nomor seri blanko.",
        "isian": ["nomor_ba", "tanggal", "sebutan", "tu_nama", "tu_nip", "varian",
                  "ba_periksa_nomor", "ba_periksa_tanggal"],
    },
    "ba_pemeriksaan": {
        "judul": "Berita Acara Pemeriksaan (berkas/sertipikat/buku tanah hilang)",
        "lampiran": "Lampiran X", "per": "desa", "batas": 0,
        "ket": "Pemeriksaan atas hilangnya berkas/sertipikat/buku tanah; memuat daftar nomor seri blanko.",
        "isian": ["nomor_ba", "tanggal", "sebutan", "tu_nama", "tu_nip", "pelaksana_nama",
                  "pelaksana_nip"],
    },
    "ba_pengembalian_blanko": {
        "judul": "Berita Acara Pengembalian Blanko",
        "lampiran": "Lampiran XI", "per": "desa", "batas": 0,
        "ket": "Blanko yang tidak dipakai dikembalikan menjadi barang persediaan.",
        "isian": ["nomor_ba", "tanggal", "sebutan", "tu_nama", "tu_nip", "nomor_ba_batal"],
    },
    "daftar_tindak_lanjut": {
        "judul": "Daftar Berkas Tindak Lanjut (nota kerja internal)",
        "lampiran": "rekap Lampiran I", "per": "desa", "batas": 0,
        "ket": "Daftar berkas beserta rekomendasi penyelesaian dan catatan kekurangannya, untuk penugasan/penandatanganan internal.",
        "isian": ["tanggal", "penandatangan", "sebutan"],
    },
}

# dokumen yang memulai hitungan batas waktu (ditampilkan di Progres)
DOKUMEN_BERWAKTU = [k for k, v in DOKUMEN.items() if v["batas"]]
DOKUMEN_PEMBATALAN = ("ba_pembatalan",)

KLUSTER_BAWAAN = {"T1.1": "K3.1", "T1.2": "K3.1", "T1.3": "K3.1", "T3.2": "K3.1",
                  "T3.3": "K3.3", "T4": "K3.3", "T6": "K2", "T7": "K2"}


def info_tipologi(kode):
    return TIPOLOGI_TL.get(kode) or {"kelompok": "", "nama": kode, "rekomendasi": [],
                                     "dokumen": ["daftar_tindak_lanjut"]}


# ------------------------------------------------------------------ bantuan teks
def terbilang(n):
    n = int(n)
    satuan = ["", "satu", "dua", "tiga", "empat", "lima", "enam", "tujuh", "delapan",
              "sembilan", "sepuluh", "sebelas"]
    if n < 12:
        return satuan[n] if n else "nol"
    if n < 20:
        return terbilang(n - 10) + " belas"
    if n < 100:
        return (terbilang(n // 10) + " puluh " + (terbilang(n % 10) if n % 10 else "")).strip()
    if n < 200:
        return ("seratus " + (terbilang(n - 100) if n - 100 else "")).strip()
    if n < 1000:
        return (terbilang(n // 100) + " ratus " + (terbilang(n % 100) if n % 100 else "")).strip()
    if n < 2000:
        return ("seribu " + (terbilang(n - 1000) if n - 1000 else "")).strip()
    if n < 1000000:
        return (terbilang(n // 1000) + " ribu " + (terbilang(n % 1000) if n % 1000 else "")).strip()
    return str(n)


def ke_tanggal(iso):
    try:
        return date.fromisoformat(str(iso)[:10])
    except (TypeError, ValueError):
        return None


def tgl_id(iso, kosong=TITIK_PENDEK):
    d = ke_tanggal(iso)
    return "%d %s %d" % (d.day, BULAN[d.month], d.year) if d else kosong


def hari_tgl_id(iso, kosong=TITIK):
    d = ke_tanggal(iso)
    return "%s, %s" % (HARI[d.weekday()], tgl_id(iso)) if d else kosong


def kalimat_hari_ba(iso):
    """'Pada hari ini, Senin, tanggal empat belas, bulan Desember, tahun dua ribu dua puluh enam'."""
    d = ke_tanggal(iso)
    if not d:
        return "Pada hari ini, …, tanggal …, bulan …, tahun …"
    return "Pada hari ini, %s, tanggal %s, bulan %s, tahun %s" % (
        HARI[d.weekday()], terbilang(d.day), BULAN[d.month], terbilang(d.year))


def nomor_bawaan(iso):
    d = ke_tanggal(iso) or date.today()
    return "HP.02/          /75.03/%s/%d" % (ROMAWI[d.month], d.year)


def nomor_ba_bawaan(kode, iso):
    d = ke_tanggal(iso) or date.today()
    return "      /BA-%s/%s/%d" % (kode, ROMAWI[d.month], d.year)


def judul_kata(teks):
    """'SUKA DAMAI' -> 'Suka Damai' (nama desa/kecamatan di wilayah tersimpan huruf besar)."""
    return " ".join(k[:1].upper() + k[1:].lower() for k in (teks or "").split())


def daftar_kalimat(items):
    items = [str(i) for i in items if str(i).strip()]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " dan " + items[-1]


POLA_HAK = re.compile(r"\d{2}(\.\d{2}){3}\.\d\.(\d{5})")


def hak_pendek(nomor):
    """'30.05.16.02.1.00308' -> '308'; nomor lain apa adanya."""
    nomor = (nomor or "").strip()
    m = POLA_HAK.fullmatch(nomor)
    if m:
        return str(int(m.group(2)))
    return nomor


def berkas_tahun(b):
    nb = (b.get("nomor_berkas") or "").strip() or "-"
    th = (b.get("tahun") or "").strip()
    if not th or "/" in nb:
        return nb
    return "%s/%s" % (nb, th)


def hak_desa(b, desa):
    hak = hak_pendek(b.get("nomor_hak")) or "-"
    return "%s/%s" % (hak, desa)


def luas_teks(luas):
    try:
        return "{:,}".format(int(luas)).replace(",", ".") + " m²"
    except (TypeError, ValueError):
        return TITIK


# ------------------------------------------------------------------ blok dokumen
def P(*runs, **opsi):
    """Paragraf. runs: str atau (str, gaya); gaya = dict b/i/u/size/font/color."""
    return {"t": "p", "runs": [r if isinstance(r, tuple) else (r, {}) for r in runs], **opsi}


def B(teks):
    return (teks, {"b": True})


def KOP(versi=None):
    """versi "times": kop Times New Roman dan isi Bookman Old Style (format surat
    pemberitahuan melengkapi berkas Kantah Bone Bolango)."""
    return {"t": "kop", "versi": versi}


def PUTUS():
    return {"t": "putus"}


def SPASI(pt=12):
    return {"t": "spasi", "pt": pt}


def META(baris, kanan="", lebar_nilai=7.0, lebar_label=2.4):
    """Nomor/Sifat/Lampiran/Hal; kanan = tempat & tanggal di baris pertama.
    lebar_nilai: lebar kolom nilai Nomor (cm); sisanya untuk tanggal."""
    return {"t": "meta", "baris": baris, "kanan": kanan, "lebar_nilai": lebar_nilai,
            "lebar_label": lebar_label}


def ISIAN(baris, kiri_cm=4.2):
    """Daftar 'Label : nilai' (mis. Nama/NIK/Alamat)."""
    return {"t": "isian", "baris": baris, "kiri": kiri_cm}


def DAFTAR(items, gaya="angka", indent=0.0):
    return {"t": "daftar", "items": items, "gaya": gaya, "indent": indent}


def TABEL(kepala, baris, lebar, rata=None, font=10, kepala_abu=True):
    return {"t": "tabel", "kepala": kepala, "baris": baris, "lebar": lebar,
            "rata": rata or ["center"] * len(kepala), "font": font, "abu": kepala_abu}


def TTD(kiri=None, kanan=None, tengah=None, rata_kanan="left"):
    """Blok tanda tangan; tiap sisi daftar baris (str atau (str, gaya))."""
    return {"t": "ttd", "kiri": kiri, "kanan": kanan, "tengah": tengah, "rata_kanan": rata_kanan}


def baris_pejabat(kode, nama_garis=True, awal=None):
    pj = PEJABAT.get(kode) or PEJABAT["kakan"]
    baris = list(awal or []) + list(pj["baris"]) + ["", "", ""]
    baris.append((pj["nama"], {"u": nama_garis}))
    baris.append("NIP %s" % pj["nip"])
    return baris


def blok_pihak(jabatan, nama, nip):
    """Baris tanda tangan pihak di berita acara; nama kosong jadi titik-titik."""
    return [jabatan, "", "", (nama or TITIK, {"u": bool(nama)}), "NIP %s" % (nip or TITIK_PENDEK)]


def mengetahui_kakan():
    pj = PEJABAT["kakan"]
    return ["Mengetahui/Mengesahkan", "Kepala Kantor Pertanahan", "Kabupaten Bone Bolango,",
            "", "", (pj["nama"], {"u": True}), "NIP %s" % pj["nip"]]


# ------------------------------------------------------------------ penyusun surat
def _ctx(ctx):
    isian = ctx.get("isian") or {}
    sebutan = isian.get("sebutan") or "Desa"
    return isian, sebutan, ctx["desa"], ctx["kecamatan"]


def _tahun_teks(berkas):
    th = sorted({(b.get("tahun") or "").strip() for b in berkas if (b.get("tahun") or "").strip()})
    return daftar_kalimat(th) or TITIK_PENDEK


def _tabel_berkas(berkas, desa, kolom_tambah=None):
    kepala = ["No", "Nomor Berkas/Tahun", "No Hak/\nDesa/Kelurahan", "Nama Pemegang Hak"]
    lebar = [1.2, 4.0, 4.6, 6.2]
    if kolom_tambah:
        kepala.append(kolom_tambah[0])
        lebar = [1.1, 3.3, 3.6, 4.4, 3.6]
    baris = []
    for i, b in enumerate(berkas, 1):
        r = ["%d." % i, berkas_tahun(b), hak_desa(b, desa), b.get("nama") or "-"]
        if kolom_tambah:
            r.append(kolom_tambah[1](b))
        baris.append(r)
    rata = ["center", "center", "center", "left"] + (["center"] if kolom_tambah else [])
    return TABEL(kepala, baris, lebar, rata)


def _kalimat_jadwal(isian):
    if not isian.get("jadwal_serah"):
        return None
    tempat = (isian.get("jadwal_tempat") or "").strip()
    return P("Penyerahan sertipikat direncanakan pada hari %s%s." % (
        hari_tgl_id(isian["jadwal_serah"]), (" bertempat di " + tempat) if tempat else ""),
        align="both", first=1.25, after=6)


def _ttd_penerima(sebutan, desa, kanan):
    """Kolom Penerima (kiri) dengan garis titik sejajar nama pejabat di kanan."""
    kiri = ["Penerima", "Kepala %s %s," % (sebutan, desa)]
    kiri += [""] * (len(kanan) - 2 - len(kiri)) + [TITIK]
    return TTD(kiri=kiri, kanan=kanan)


def surat_pengumuman(ctx):
    isian, sebutan, desa, kec = _ctx(ctx)
    berkas = ctx["berkas"]
    th = _tahun_teks(berkas)
    tgl = tgl_id(isian.get("tanggal"))
    blok = [KOP(), META([
        ("Nomor", isian.get("nomor") or nomor_bawaan(isian.get("tanggal"))),
        ("Sifat", "Penting"),
        ("Lampiran", "Pengumuman Daftar Sertipikat Yang Belum Diambil"),
        ("Hal", "Pengumuman Pengambilan Sertipikat Kegiatan Pendaftaran Tanah "
                "Sistematis Lengkap (PTSL) Tahun %s" % th),
    ], kanan="%s, %s" % (TEMPAT, tgl)), SPASI(10),
        P("Yth. Kepala %s %s" % (sebutan, desa)), P("di Tempat", after=10),
        P("Sehubungan dengan kegiatan Pendaftaran Tanah Sistematis Lengkap tahun %s di %s %s "
          "Kecamatan %s, kami sampaikan daftar Sertipikat Hak Atas Tanah masyarakat di %s "
          "Saudara/i yang telah selesai sebagaimana dalam lampiran surat ini untuk diumumkan "
          "di Kantor Saudara/i." % (th, sebutan, desa, kec, sebutan),
          align="both", first=1.25, after=6)]
    if isian.get("kalimat_batas"):
        blok.append(P("Pengumuman ini mohon ditempelkan di Kantor %s selama 30 (tiga puluh) "
                      "hari kalender terhitung sejak surat ini diterima." % sebutan,
                      align="both", first=1.25, after=6))
    j = _kalimat_jadwal(isian)
    if j:
        blok.append(j)
    blok += [
        SPASI(4),
        P("Diterima tanggal %s" % (tgl_id(isian.get("tanggal_diterima"), TITIK)), after=10),
        _ttd_penerima(sebutan, desa, baris_pejabat(isian.get("penandatangan"), awal=["Pengirim"])),
        SPASI(10),
        P("No. Telepon ……………… (penerima)"),
        PUTUS(),
        P(B("KANTOR PERTANAHAN"), align="center"),
        P(B("KABUPATEN BONE BOLANGO"), align="center", after=12),
        P(B("PENGUMUMAN"), align="center"),
        P(B("DAFTAR SERTIPIKAT YANG BELUM DIAMBIL"), align="center"),
        P("%s %s Kecamatan %s" % (sebutan, desa, kec), align="center", after=10),
        _tabel_berkas(berkas, desa),
        SPASI(14),
        TTD(kanan=["Dikeluarkan di %s" % TEMPAT, "Pada tanggal %s" % tgl, ""]
            + baris_pejabat(isian.get("penandatangan"))),
    ]
    return blok


def _surat_peserta(ctx, hal_fn, isi_fn, tembusan=True):
    isian, sebutan, desa, kec = _ctx(ctx)
    tgl = tgl_id(isian.get("tanggal"))
    blok = []
    for i, b in enumerate(ctx["berkas"]):
        if i:
            blok.append(PUTUS())
        th = (b.get("tahun") or "").strip() or TITIK_PENDEK
        blok += [KOP(), META([
            ("Nomor", isian.get("nomor") or nomor_bawaan(isian.get("tanggal"))),
            ("Sifat", "Penting"),
            ("Lampiran", "-"),
            ("Hal", hal_fn(th)),
        ], kanan="%s, %s" % (TEMPAT, tgl)), SPASI(10),
            P("Yth. %s" % (b.get("nama") or "(Nama Peserta PTSL)")),
            P("di %s %s, Kecamatan %s" % (sebutan, desa, kec), after=10)]
        blok += isi_fn(b, th)
        blok += [SPASI(8), TTD(kanan=baris_pejabat(isian.get("penandatangan")))]
        if tembusan:
            blok += [SPASI(8), P("Tembusan:", size=10),
                     P("Direktur Jenderal Penetapan Hak dan Pendaftaran Tanah (melalui e-office)",
                       size=10)]
    return blok


def _petugas(isian):
    return [ISIAN([("Nama Petugas", isian.get("petugas_nama") or ""),
                   ("Nomor HP", isian.get("petugas_hp") or "")], kiri_cm=3.6)]


def surat_pemberitahuan_peserta(ctx):
    isian, sebutan, desa, kec = _ctx(ctx)
    ke = str(isian.get("ke") or "1")

    def hal(th):
        h = ("Pemberitahuan Pengambilan Sertipikat Kegiatan Pendaftaran Tanah Sistematis "
             "Lengkap (PTSL) Tahun %s" % th)
        return h + (" (Pemberitahuan Kedua)" if ke == "2" else "")

    def isi(b, th):
        out = [P("Sehubungan dengan kegiatan Pendaftaran Tanah Sistematis Lengkap tahun %s di "
                 "%s %s Kecamatan %s, kami sampaikan bahwa Sertipikat Hak Atas Tanah Saudara/i "
                 "(Nomor Berkas %s, Nomor Hak %s) telah selesai. Untuk itu agar Saudara/i dapat "
                 "mengambil pada Kantor Pertanahan Kabupaten Bone Bolango dengan membawa:"
                 % (th, sebutan, desa, kec, berkas_tahun(b), hak_desa(b, desa)),
                 align="both", first=1.25, after=4),
               DAFTAR(["Tanda terima berkas asli", "Identitas Pemegang Hak atau Kuasa apabila "
                       "dikuasakan (asli)", "Surat Kuasa pengambilan apabila dikuasakan"],
                      indent=0.6)]
        kurang = b.get("kekurangan") or []
        if kurang:
            out += [P("Selain itu, mohon Saudara/i melengkapi:", align="both", before=4),
                    DAFTAR(kurang, gaya="titik", indent=0.6)]
        out += [P("Dipersilahkan Saudara/i untuk menghubungi petugas Kantor Pertanahan:",
                  align="both", before=4, after=2)] + _petugas(isian)
        out.append(P("Demikian pemberitahuan ini untuk menjadi maklum.", before=8))
        return out

    return _surat_peserta(ctx, hal, isi)


def surat_bphtb_peserta(ctx):
    isian, sebutan, desa, kec = _ctx(ctx)

    def isi(b, th):
        return [P("Sehubungan dengan kegiatan Pendaftaran Tanah Sistematis Lengkap tahun %s di "
                  "%s %s Kecamatan %s, kami sampaikan bahwa berkas BPHTB Saudara/i (Nomor Berkas "
                  "%s, Nomor Hak %s) belum lengkap. Untuk itu agar Saudara/i melengkapi berkas "
                  "tersebut pada Kantor Pertanahan Kabupaten Bone Bolango dengan membawa bukti "
                  "pembayaran BPHTB/surat pernyataan BPHTB terutang/surat tidak bersedia dikenakan "
                  "BPHTB terutang.*" % (th, sebutan, desa, kec, berkas_tahun(b), hak_desa(b, desa)),
                  align="both", first=1.25, after=6),
                P("Dipersilahkan Saudara/i untuk menghubungi petugas Kantor Pertanahan:",
                  align="both", after=2)] + _petugas(isian) + [
                P("Demikian pemberitahuan ini untuk menjadi maklum.", before=8),
                P("*coret yang tidak perlu", size=9, i=True, before=2)]

    return _surat_peserta(ctx, lambda th: "Pemberitahuan Melengkapi Berkas BPHTB", isi)


def _pernyataan(ctx, judul, isi_fn):
    isian, sebutan, desa, kec = _ctx(ctx)
    blok = []
    for i, b in enumerate(ctx["berkas"]):
        if i:
            blok.append(PUTUS())
        blok += [P(B(judul[0]), align="center"), P(B(judul[1]), align="center", after=14),
                 P("Saya yang bertanda tangan di bawah ini:", after=4),
                 ISIAN([("Nama", b.get("nama") or ""), ("NIK", ""), ("Alamat", "")]),
                 SPASI(6)]
        blok += isi_fn(b)
        blok += [ISIAN([("Jalan/RT/RW", ""), ("%s/Kelurahan" % "Desa", "%s %s" % (sebutan, desa)),
                        ("Kecamatan", kec), ("Kabupaten/Kota", KABUPATEN),
                        ("Penggunaan Tanah", ""), ("Luas", luas_teks(b.get("luas"))),
                        ("Nomor Berkas/Hak", "%s — %s" % (berkas_tahun(b), hak_desa(b, desa)))])]
        blok += ctx["_penutup"](b)
        blok += [SPASI(16), TTD(kanan=["%s, %s" % (TEMPAT, TITIK), "", "", "", "",
                                       (b.get("nama") or TITIK, {"u": True})])]
    return blok


def surat_pernyataan_bphtb(ctx):
    ctx = dict(ctx)
    ctx["_penutup"] = lambda b: [P(
        "Demikian surat pernyataan ini dibuat dengan penuh tanggung jawab dan saya bersedia "
        "menerima tindakan lebih lanjut dari Kantor Pertanahan untuk sertipikat hak atas tanah ini.",
        align="both", before=6)]
    return _pernyataan(ctx, ("SURAT PERNYATAAN TIDAK BERSEDIA", "BAYAR BPHTB/BPHTB TERUTANG"),
                       lambda b: [P("Dengan ini menyatakan dengan sesungguhnya bahwa saya tidak "
                                    "bersedia membayar BPHTB dan dikenakan BPHTB terutang terhadap "
                                    "sertipikat hak atas tanah yang saya kuasai/miliki yang terletak di",
                                    align="both", after=4)])


def surat_pernyataan_tolak(ctx):
    ctx = dict(ctx)
    ctx["_penutup"] = lambda b: [
        P("Bahwa atas sebidang tanah tersebut, saya tidak pernah mengajukan permohonan sertipikat "
          "hak atas tanah maka dari itu saya tidak bersedia menerima sertipikat hak atas tanah yang "
          "terbit di atas tanah saya.", align="both", before=6, after=4),
        P("Saya menyatakan akan bertanggung jawab penuh terhadap ketidaksediaan saya menerima "
          "sertipikat hak atas tanah tersebut.", align="both", after=4),
        P("Demikian surat pernyataan ini dibuat dengan sebenarnya dalam keadaan sehat dan tanpa "
          "ada paksaan dari pihak manapun.", align="both")]
    return _pernyataan(ctx, ("SURAT PERNYATAAN", "TIDAK BERSEDIA MENERIMA SERTIPIKAT"),
                       lambda b: [P("Dengan ini menyatakan dengan sesungguhnya bahwa saya "
                                    "menguasai/memiliki sebidang tanah yang terletak di:",
                                    align="both", after=4)])


def surat_pemberitahuan_lengkapi(ctx):
    """Format surat Kantah Bone Bolango (tidak diatur dalam SE): kop Times New
    Roman, isi Bookman Old Style 12, tabel Bookman 10 dengan kolom "Hal yang
    Perlu Dilengkapi" berpoin, tanda tangan di kanan rata tengah."""
    isian, sebutan, desa, kec = _ctx(ctx)
    berkas = ctx["berkas"]
    th = _tahun_teks(berkas)
    n = len(berkas)
    tgl = tgl_id(isian.get("tanggal"))
    bawaan = info_tipologi(ctx.get("tipologi")).get("kurang_bawaan")
    baris = []
    for i, b in enumerate(berkas, 1):
        kurang = b.get("kekurangan") or ([bawaan] if bawaan else ["-"])
        hak = (b.get("nomor_hak") or "").strip() or "-"
        baris.append(["%d." % i, berkas_tahun(b), "%s\n%s %s" % (hak, sebutan, desa),
                      b.get("nama") or "-", kurang])
    nomor = isian.get("nomor") or nomor_bawaan(isian.get("tanggal")).replace(" " * 10, "." * 8)
    blok = [KOP("times"), META([
        ("Nomor", nomor),
        ("Lampiran", "-"),
        ("Hal", "Pemberitahuan Penyelesaian Berkas PTSL Tahun %s" % th),
    ], kanan="%s, %s" % (TEMPAT, tgl), lebar_nilai=6.55, lebar_label=2.1), SPASI(12),
        P("Yth. Kepala %s %s" % (sebutan, desa)), P("Kecamatan %s" % kec), P("di Tempat", after=12),
        P("Sehubungan dengan pelaksanaan Program Pendaftaran Tanah Sistematis Lengkap (PTSL) Tahun "
          "Anggaran %s di Kabupaten Bone Bolango, masih terdapat %d sertipikat di %s %s yang "
          "belum diambil oleh pemegang hak. Adapun rinciannya sebagai berikut:"
          % (th, n, sebutan, desa), align="both", first=1.25, after=6),
        TABEL(["No.", "Nomor Berkas", "Nomor Hak/\nDesa", "Nama Pemegang Hak", "Hal yang Perlu Dilengkapi"],
              baris, [1.0, 2.3, 4.0, 3.0, 5.7], ["center", "center", "center", "center", "left"]),
        SPASI(6),
        P("Untuk itu, kami mohon bantuan Bapak/Ibu Kepala %s untuk mengumumkan daftar tersebut di "
          "kantor %s dan menyampaikan kepada pemegang hak agar segera melengkapi persyaratan yang "
          "masih kurang serta menghubungi Kantor Pertanahan Kabupaten Bone Bolango untuk proses "
          "penyerahan sertipikat." % (sebutan, sebutan.lower()), align="both", first=1.25, after=6)]
    j = _kalimat_jadwal(isian)
    if j:
        blok.append(j)
    blok += [P("Demikian disampaikan. Atas perhatian dan kerja sama Bapak/Ibu, kami ucapkan "
               "terima kasih.", align="both", first=1.25, after=12),
             TTD(kanan=baris_pejabat(isian.get("penandatangan"), nama_garis=False),
                 rata_kanan="center")]
    return blok


# ---- berita acara
def _pihak_tu(isian, sebutan_pihak="Pihak Pertama", akhir=";"):
    return ("%s, NIP %s, Kepala Subbagian Tata Usaha, selanjutnya disebut %s%s"
            % (isian.get("tu_nama") or TITIK, isian.get("tu_nip") or TITIK_PENDEK, sebutan_pihak, akhir))


def _pihak_kasi(sebutan_pihak="Pihak Kedua", akhir="."):
    pj = PEJABAT["kasi"]
    return ("%s, NIP %s, Kepala Seksi Penetapan Hak dan Pendaftaran, selanjutnya disebut %s%s"
            % (pj["nama"], pj["nip"], sebutan_pihak, akhir))


def _judul_ba(judul, nomor):
    return [P(B(judul), align="center", before=6), P("NOMOR %s" % nomor, align="center", after=10)]


def _ttd_ba(isian, kiri_jabatan, kiri_nama, kiri_nip, kanan_jabatan="Kepala Subbagian Tata Usaha,",
            label=True):
    kiri = (["Pihak Kedua"] if label else []) + blok_pihak(kiri_jabatan, kiri_nama, kiri_nip)
    kanan = (["Pihak Pertama"] if label else []) + blok_pihak(
        kanan_jabatan, isian.get("tu_nama"), isian.get("tu_nip"))
    return [P("Dibuat di %s" % TEMPAT, align="right", before=8, after=8),
            TTD(kiri=kiri, kanan=kanan), SPASI(10), TTD(tengah=mengetahui_kakan())]


# Kalimat Berita Acara Pembatalan per tipologi (Lampiran IV, rincian butir 1-3).
# Catatan: pada lampiran resmi, kalimat "tumpang tindih" tertulis di bawah judul
# T8; menurut Lampiran I, tumpang tindih adalah T7 dan T8 adalah data fisik tidak
# valid (pembatalan PBT) -- jadi di sini dipetakan sesuai Lampiran I.
def kalimat_pembatalan(kode, desa_lengkap, nomor_di):
    k = kode or ""
    if k == "T1.1":
        return "nomor hak", [
            P("Bahwa terhadap nomor berkas tersebut telah dilakukan", before=6),
            DAFTAR(["pengumuman pengambilan sertipikat selama 30 (tiga puluh) hari kalender di "
                    "Kantor %s;" % desa_lengkap,
                    "pemberitahuan kepada peserta PTSL sebanyak 2 (dua) kali selama 14 (empat "
                    "belas) hari kalender;"], indent=0.0),
            P("Setelah dilakukan pengumuman dan pemberitahuan, peserta PTSL belum/tidak melakukan "
              "pengambilan sertipikat pada kantor pertanahan.", align="both", before=4),
            P("Oleh karena itu dilakukan pembatalan terhadap nomor hak pada berkas sebagaimana "
              "tersebut di atas.", align="both")]
    if k == "T1.2":
        return "nomor hak", [P(
            "Bahwa terhadap nomor berkas tersebut telah dilakukan pemberitahuan kepada Peserta PTSL "
            "untuk melengkapi surat pernyataan BPHTB Terutang. Namun Peserta PTSL tidak bersedia "
            "membuat surat pernyataan BPHTB Terutang yang dinyatakan dalam surat pernyataan tidak "
            "bersedia dikenakan BPHTB Terutang.", align="both", before=6),
            P("Oleh karena itu dilakukan pembatalan terhadap nomor hak pada berkas sebagaimana "
              "tersebut di atas.", align="both")]
    if k == "T1.3":
        return "nomor hak", [P(
            "Bahwa terhadap nomor berkas tersebut terdapat Surat Pernyataan tidak mau menerima "
            "sertipikat yang telah disampaikan oleh Peserta PTSL.", align="both", before=6),
            P("Oleh karena itu, dilakukan pembatalan terhadap nomor hak pada berkas sebagaimana "
              "tersebut di atas.", align="both")]
    if k in ("T3.2", "T3.3"):
        apa = ("menyerahkan asli bukti penguasaan" if k == "T3.2"
               else "menyerahkan/melengkapi berkas/dokumen alas hak")
        return "nomor hak", [P(
            "Bahwa terhadap nomor berkas tersebut telah dilakukan pemberitahuan namun Peserta PTSL "
            "menolak untuk %s." % apa, align="both", before=6),
            P("Oleh karena itu, dilakukan pembatalan terhadap nomor hak pada berkas sebagaimana "
              "tersebut di atas.", align="both")]
    if k in ("T2.4", "T6", "T8"):
        return "PBT/Daftar Isian", [P(
            "Bahwa terhadap nomor berkas tersebut ditemukan kesalahan data fisik pada PBT dan tidak "
            "dapat diperbaiki.", align="both", before=6),
            P("Oleh karena itu, dilakukan pembatalan terhadap PBT dan Daftar Isian %s pada berkas "
              "sebagaimana tersebut di atas." % (nomor_di or "……. (nomor DI)"), align="both")]
    if k == "T7":
        return "berkas permohonan", [P(
            "Bahwa terhadap berkas tersebut ditemukan bidang yang tumpang tindih dengan tanah sudah "
            "terdaftar/kawasan hutan/aset pemerintah/BUMN/BUMD yang belum terdaftar*.",
            align="both", before=6),
            P("Oleh karena itu, dilakukan pembatalan terhadap berkas permohonan sebagaimana "
              "tersebut di atas.", align="both"),
            P("*coret yang tidak perlu", size=9, i=True)]
    # T4 dan lainnya: pembatalan berkas permohonan (fisik dan yuridis)
    return "berkas permohonan", [P(
        "Bahwa terhadap nomor berkas tersebut ditemukan berkas belum lengkap/berkas tidak ada* dan "
        "sertipikat belum dicetak.", align="both", before=6),
        P("Oleh karena itu, dilakukan pembatalan terhadap berkas permohonan sebagaimana tersebut "
          "di atas.", align="both"),
        P("*coret yang tidak perlu", size=9, i=True)]


def surat_ba_pembatalan(ctx):
    isian, sebutan, desa, kec = _ctx(ctx)
    _, rincian = kalimat_pembatalan(ctx.get("tipologi"), "%s %s" % (sebutan, desa),
                                    isian.get("nomor_di"))
    blok = [KOP()] + _judul_ba("BERITA ACARA PEMBATALAN",
                               isian.get("nomor_ba") or nomor_ba_bawaan("PB", isian.get("tanggal")))
    blok += [P(kalimat_hari_ba(isian.get("tanggal")) + ", kami masing-masing:", align="both"),
             DAFTAR([_pihak_tu(isian), _pihak_kasi(akhir=",")], indent=0.0),
             P("telah melaksanakan penelitian terhadap", before=6, after=2),
             _tabel_berkas(ctx["berkas"], desa)]
    blok += rincian
    blok += [P("Berita acara ini dibuat dengan sesungguhnya dan dapat dipertanggungjawabkan.",
               align="both", before=8)]
    blok += _ttd_ba(isian, "Kepala Seksi Penetapan Hak dan Pendaftaran,",
                    PEJABAT["kasi"]["nama"], PEJABAT["kasi"]["nip"])
    return blok


def surat_ba_pindah_kluster(ctx):
    isian, sebutan, desa, kec = _ctx(ctx)
    kluster = isian.get("kluster") or KLUSTER_BAWAAN.get(ctx.get("tipologi")) or "K3.1"
    nomor_batal = isian.get("nomor_ba_batal") or ""
    k2 = kluster == "K2"
    blok = [KOP()] + _judul_ba("BERITA ACARA PINDAH KLUSTER",
                               isian.get("nomor_ba") or nomor_ba_bawaan("PK", isian.get("tanggal")))
    blok += [P(kalimat_hari_ba(isian.get("tanggal")) + ", kami masing-masing:", align="both"),
             DAFTAR([_pihak_tu(isian, "Pihak Pertama"), _pihak_kasi(akhir=",")], indent=0.0),
             P("telah melakukan %s terhadap" % ("penelitian" if k2 else "pembatalan nomor hak"),
               before=6, after=2),
             _tabel_berkas(ctx["berkas"], desa,
                           ("Nomor Berita Acara\nPembatalan Hak", lambda b: nomor_batal or "-")),
             P("sehingga sertipikat dalam daftar tersebut di atas pindah kluster menjadi %s." % kluster,
               align="both", before=6),
             P("Berita acara ini dibuat dengan sesungguhnya berdasarkan %s." % SURAT_SEKJEN,
               align="both"),
             P("Dibuat di %s" % TEMPAT, align="right", before=8, after=8),
             TTD(kiri=blok_pihak("Kepala Seksi\nPenetapan Hak dan Pendaftaran,",
                                 PEJABAT["kasi"]["nama"], PEJABAT["kasi"]["nip"]),
                 kanan=blok_pihak("Kepala Subbagian Tata Usaha,", isian.get("tu_nama"),
                                  isian.get("tu_nip"))),
             SPASI(10), TTD(tengah=mengetahui_kakan())]
    return blok


def _tabel_blanko(berkas, desa, judul="Daftar Blanko"):
    baris = [["%d." % i, berkas_tahun(b), hak_desa(b, desa), b.get("nama") or "-",
              b.get("seri") or "-"] for i, b in enumerate(berkas, 1)]
    return [P(judul, align="center", size=10, before=6, after=2),
            TABEL(["No", "Nomor Berkas/Tahun", "No Hak/\nDesa/Kelurahan", "Nama Pemegang Hak",
                   "Nomor Seri Blanko"], baris, [1.1, 3.4, 3.6, 4.6, 3.3],
                  ["center", "center", "center", "left", "center"])]


def surat_ba_penelitian(ctx):
    isian, sebutan, desa, kec = _ctx(ctx)
    varian = isian.get("varian") or "b"
    blok = [KOP()] + _judul_ba("BERITA ACARA PENELITIAN",
                               isian.get("nomor_ba") or nomor_ba_bawaan("PL", isian.get("tanggal")))
    blok += [P(kalimat_hari_ba(isian.get("tanggal")) + ", kami masing-masing:", align="both"),
             DAFTAR([_pihak_tu(isian), _pihak_kasi()], indent=0.0),
             P("Pihak Pertama dan Pihak Kedua dengan ini menyatakan bahwa telah melakukan "
               "penelitian dengan keterangan:", align="both", before=6, after=4)]
    if varian == "a":
        blok += [P("Pihak Pertama telah melakukan pemeriksaan terhadap Pihak Kedua berdasarkan Berita "
                   "Acara Pemeriksaan Nomor %s Tanggal %s terkait hilangnya blanko buku "
                   "tanah/sertipikat sebagaimana diuraikan dalam daftar di bawah ini."
                   % (isian.get("ba_periksa_nomor") or TITIK_PENDEK,
                      tgl_id(isian.get("ba_periksa_tanggal"))), align="both", left=0.6, after=4),
                 P("Para Pihak menerangkan bahwa berdasarkan pemeriksaaan tersebut (berkas/"
                   "sertipikat/buku tanah*) yang diuraikan dalam daftar di bawah hilang atau tidak "
                   "dapat ditemukan di Kantor Pertanahan.", align="both", left=0.6, after=4),
                 P("Para Pihak dengan ini menyatakan buku tanah dan sertipikat dalam daftar di bawah "
                   "ini tidak berlaku dan harus digantikan dengan yang baru.", align="both", left=0.6)]
    else:
        blok += [P("Para Pihak telah melakukan pemeriksaan terkait blanko buku tanah/sertipikat/surat "
                   "ukur* yang rusak dan/atau tertukar dalam proses penyelesaian sebagaimana "
                   "disebutkan dalam daftar di bawah ini.", align="both", left=0.6, after=4),
                 P("Para Pihak dengan ini menyatakan buku tanah/sertipikat/surat ukur* dalam daftar "
                   "di bawah ini tidak berlaku dan harus digantikan dengan yang baru.",
                   align="both", left=0.6)]
    blok += _tabel_blanko(ctx["berkas"], desa)
    blok += [P("Berita acara ini digunakan sebagai dasar pemutakhiran data pada KKP.",
               align="both", before=6), P("*coret yang tidak perlu", size=9, i=True)]
    blok += _ttd_ba(isian, "Kepala Seksi Penetapan Hak dan Pendaftaran,",
                    PEJABAT["kasi"]["nama"], PEJABAT["kasi"]["nip"])
    return blok


def surat_ba_pemeriksaan(ctx):
    isian, sebutan, desa, kec = _ctx(ctx)
    pelaksana = ("%s, NIP %s, Petugas Pelaksana, selanjutnya disebut Pihak Kedua."
                 % (isian.get("pelaksana_nama") or TITIK, isian.get("pelaksana_nip") or TITIK_PENDEK))
    blok = [KOP()] + _judul_ba("BERITA ACARA PEMERIKSAAN",
                               isian.get("nomor_ba") or nomor_ba_bawaan("PS", isian.get("tanggal")))
    blok += [P(kalimat_hari_ba(isian.get("tanggal")) + ", kami masing-masing:", align="both"),
             DAFTAR([_pihak_tu(isian), pelaksana], indent=0.0),
             P("Pihak Pertama dan Pihak Kedua dengan ini menyatakan bahwa:", before=6, after=2),
             DAFTAR(["Pihak Pertama telah melakukan pemeriksaan terhadap Pihak Kedua terkait "
                     "hilangnya berkas/sertipikat/buku* tanah sebagaimana diuraikan dalam daftar di "
                     "bawah ini.",
                     "Para Pihak menerangkan bahwa berdasarkan pemeriksaaan tersebut di atas "
                     "berkas/sertipikat/buku tanah* yang diuraikan dalam daftar di bawah hilang atau "
                     "tidak dapat ditemukan di Kantor Pertanahan."], gaya="huruf", indent=0.0)]
    blok += _tabel_blanko(ctx["berkas"], desa, "Daftar Berkas/Buku Tanah/Sertipikat Hilang")
    blok += [P("Berita acara ini dibuat sebagai tindak lanjut dari %s." % SURAT_SEKJEN,
               align="both", before=6), P("*) coret yang tidak perlu", size=9, i=True)]
    blok += _ttd_ba(isian, "Petugas Pelaksana,", isian.get("pelaksana_nama"),
                    isian.get("pelaksana_nip"))
    return blok


def surat_ba_pengembalian_blanko(ctx):
    isian, sebutan, desa, kec = _ctx(ctx)
    nomor_batal = isian.get("nomor_ba_batal") or "-"
    baris = [["%d." % i, berkas_tahun(b), b.get("seri") or "-", hak_desa(b, desa),
              b.get("nama") or "-", nomor_batal] for i, b in enumerate(ctx["berkas"], 1)]
    blok = [KOP()] + _judul_ba("BERITA ACARA PENGEMBALIAN BLANKO",
                               isian.get("nomor_ba") or nomor_ba_bawaan("PB", isian.get("tanggal")))
    blok += [P(kalimat_hari_ba(isian.get("tanggal")) + ", kami masing-masing:", align="both"),
             DAFTAR([_pihak_tu(isian), _pihak_kasi()], indent=0.0),
             P("telah melakukan pembatalan nomor hak terhadap", before=6, after=2),
             TABEL(["No", "Nomor Berkas/Tahun", "Nomor Seri Blanko", "No Hak/\nDesa/Kelurahan",
                    "Nama Pemegang Hak", "Nomor Berita Acara Pembatalan Hak"], baris,
                   [1.0, 2.8, 2.7, 3.0, 3.4, 3.1],
                   ["center", "center", "center", "center", "left", "center"]),
             P("sehingga blanko sertipikat yang tidak digunakan dikembalikan menjadi barang "
               "persediaan dan dicatat pada aplikasi persediaan.", align="both", before=6, after=6),
             P("Berita acara ini digunakan sebagai dasar pemutakhiran data pada KKP.", align="both")]
    blok += _ttd_ba(isian, "Kepala Seksi Penetapan Hak dan Pendaftaran,",
                    PEJABAT["kasi"]["nama"], PEJABAT["kasi"]["nip"])
    return blok


def surat_daftar_tindak_lanjut(ctx):
    isian, sebutan, desa, kec = _ctx(ctx)
    kode = ctx.get("tipologi") or ""
    t = info_tipologi(kode)
    baris = [["%d." % i, berkas_tahun(b), hak_desa(b, desa), b.get("nama") or "-",
              b.get("seri") or "-", b.get("kekurangan") or ["-"]]
             for i, b in enumerate(ctx["berkas"], 1)]
    return [KOP(),
            P(B("DAFTAR BERKAS TINDAK LANJUT RESIDU K1 PTSL"), align="center", before=4),
            P(B("TIPOLOGI %s" % kode), align="center"),
            P(t["nama"], align="center", size=11),
            P("%s %s Kecamatan %s — Tahun %s" % (sebutan, desa, kec, _tahun_teks(ctx["berkas"])),
              align="center", after=10),
            P(B("Rekomendasi penyelesaian"), (" (Lampiran I %s):" % SURAT_SEKJEN, {}),
              align="both", size=11, after=2),
            DAFTAR(t["rekomendasi"], indent=0.0, ),
            SPASI(6),
            TABEL(["No", "Nomor Berkas/Tahun", "No Hak/\nDesa", "Nama Pemegang Hak",
                   "Nomor Seri Blanko", "Catatan Kekurangan/Keterangan"], baris,
                  [0.9, 2.6, 2.6, 3.4, 2.4, 4.1],
                  ["center", "center", "center", "left", "center", "left"], font=9),
            SPASI(12),
            TTD(kanan=["%s, %s" % (TEMPAT, tgl_id(isian.get("tanggal"))), ""]
                + baris_pejabat(isian.get("penandatangan")))]


PENYUSUN = {
    "pengumuman": surat_pengumuman,
    "pemberitahuan_peserta": surat_pemberitahuan_peserta,
    "pemberitahuan_lengkapi": surat_pemberitahuan_lengkapi,
    "bphtb_peserta": surat_bphtb_peserta,
    "pernyataan_bphtb": surat_pernyataan_bphtb,
    "pernyataan_tolak": surat_pernyataan_tolak,
    "ba_pembatalan": surat_ba_pembatalan,
    "ba_pindah_kluster": surat_ba_pindah_kluster,
    "ba_penelitian": surat_ba_penelitian,
    "ba_pemeriksaan": surat_ba_pemeriksaan,
    "ba_pengembalian_blanko": surat_ba_pengembalian_blanko,
    "daftar_tindak_lanjut": surat_daftar_tindak_lanjut,
}


def susun(jenis, ctx):
    """Daftar blok dokumen. ctx: desa, kecamatan, tipologi, berkas[], isian{}."""
    return PENYUSUN[jenis](ctx)


def pakai_moto(jenis):
    """Semua surat/berita acara memakai moto di kaki halaman."""
    return True


# ================================================================== keluaran Word
CM = 567          # twip per cm
EMU_CM = 360000   # EMU per cm
LEBAR_A4, TINGGI_A4 = 11906, 16838
MARGIN = {"atas": 1134, "kanan": 1134, "bawah": 1134, "kiri": 1701}
LEBAR_TEKS = LEBAR_A4 - MARGIN["kiri"] - MARGIN["kanan"]
FONT = "Arial"
FONT_KOP = "Bookman Old Style"


def _x(teks):
    return _esc(str(teks), {'"': "&quot;"})


def _rpr(g, ukuran):
    font = g.get("font", FONT)
    s = '<w:rPr><w:rFonts w:ascii="%s" w:hAnsi="%s" w:cs="%s" w:eastAsia="%s"/>' % (font, font, font, font)
    if g.get("b"):
        s += "<w:b/><w:bCs/>"
    if g.get("i"):
        s += "<w:i/><w:iCs/>"
    if g.get("color"):
        s += '<w:color w:val="%s"/>' % g["color"]
    sz = int(round(float(g.get("size", ukuran)) * 2))
    s += '<w:sz w:val="%d"/><w:szCs w:val="%d"/>' % (sz, sz)
    if g.get("u"):
        s += '<w:u w:val="single"/>'
    return s + "</w:rPr>"


def _runs(runs, ukuran, gaya_dasar=None):
    out = []
    for teks, g in runs:
        g = {**(gaya_dasar or {}), **g}
        rpr = _rpr(g, ukuran)
        bagian = str(teks).split("\n")
        isi = []
        for j, baris in enumerate(bagian):
            if j:
                isi.append("<w:br/>")
            potong = baris.split("\t")
            for k, p in enumerate(potong):
                if k:
                    isi.append("<w:tab/>")
                if p:
                    isi.append('<w:t xml:space="preserve">%s</w:t>' % _x(p))
        out.append("<w:r>%s%s</w:r>" % (rpr, "".join(isi)))
    return "".join(out)


def _ppr(align="left", first=0.0, left=0.0, hanging=0.0, before=0, after=0, keep=False,
         putus=False, tabs=None, garis_bawah=False, line=240):
    s = "<w:pPr>"
    if keep:
        s += "<w:keepNext/>"
    if putus:
        s += "<w:pageBreakBefore/>"
    if garis_bawah:
        s += ('<w:pBdr><w:bottom w:val="thickThinSmallGap" w:sz="18" w:space="1" '
              'w:color="000000"/></w:pBdr>')
    if tabs:
        s += "<w:tabs>%s</w:tabs>" % "".join(
            '<w:tab w:val="%s" w:pos="%d"/>' % (v, pos) for v, pos in tabs)
    s += '<w:spacing w:before="%d" w:after="%d" w:line="%d" w:lineRule="auto"/>' % (
        int(before * 20), int(after * 20), line)
    ind = ' w:left="%d"' % int(left * CM)
    if hanging:
        ind += ' w:hanging="%d"' % int(hanging * CM)
    elif first:
        ind += ' w:firstLine="%d"' % int(first * CM)
    s += "<w:ind%s/>" % ind
    s += '<w:jc w:val="%s"/>' % {"left": "left", "center": "center", "right": "right",
                                  "both": "both"}[align]
    return s + "</w:pPr>"


def _p(runs, ukuran=12, gaya=None, **kw):
    return "<w:p>%s%s</w:p>" % (_ppr(**kw), _runs(runs, ukuran, gaya))


def _tc(lebar, isi_xml, abu=False, valign="center", tanpa_garis=False):
    s = '<w:tc><w:tcPr><w:tcW w:w="%d" w:type="dxa"/>' % lebar
    if tanpa_garis:
        s += ('<w:tcBorders><w:top w:val="nil"/><w:left w:val="nil"/><w:bottom w:val="nil"/>'
              '<w:right w:val="nil"/></w:tcBorders>')
    if abu:
        s += '<w:shd w:val="clear" w:color="auto" w:fill="D9D9D9"/>'
    s += '<w:vAlign w:val="%s"/></w:tcPr>%s</w:tc>' % (valign, isi_xml or "<w:p/>")
    return s


def _tbl(lebar_kolom, baris_xml, garis=True, jc="center"):
    total = sum(lebar_kolom)
    nilai = "single" if garis else "nil"
    batas = "".join('<w:%s w:val="%s" w:sz="4" w:space="0" w:color="000000"/>' % (s, nilai)
                    for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    return ('<w:tbl><w:tblPr><w:tblW w:w="%d" w:type="dxa"/><w:jc w:val="%s"/>'
            '<w:tblBorders>%s</w:tblBorders><w:tblLayout w:type="fixed"/>'
            '<w:tblCellMar><w:top w:w="%d" w:type="dxa"/><w:left w:w="%d" w:type="dxa"/>'
            '<w:bottom w:w="%d" w:type="dxa"/><w:right w:w="%d" w:type="dxa"/></w:tblCellMar>'
            '<w:tblLook w:val="0000"/></w:tblPr><w:tblGrid>%s</w:tblGrid>%s</w:tbl>'
            % (total, jc, batas, 20 if garis else 0, 70 if garis else 0, 20 if garis else 0,
               70 if garis else 0,
               "".join('<w:gridCol w:w="%d"/>' % w for w in lebar_kolom), "".join(baris_xml)))


def _tr(sel, kepala=False):
    tr = "<w:trPr><w:cantSplit/>%s</w:trPr>" % ("<w:tblHeader/>" if kepala else "")
    return "<w:tr>%s%s</w:tr>" % (tr, "".join(sel))


class _Docx:
    def __init__(self):
        self.gambar_id = 0

    def logo(self, lebar_cm=2.3):
        self.gambar_id += 1
        cx = int(lebar_cm * EMU_CM)
        cy = int(lebar_cm * 240 / 244 * EMU_CM)
        return ('<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
                '<wp:extent cx="%d" cy="%d"/><wp:docPr id="%d" name="Logo %d"/>'
                '<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
                '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                '<pic:pic><pic:nvPicPr><pic:cNvPr id="%d" name="logo_atrbpn.png"/><pic:cNvPicPr/></pic:nvPicPr>'
                '<pic:blipFill><a:blip r:embed="rIdLogo"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
                '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
                '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>'
                % (cx, cy, self.gambar_id, self.gambar_id, self.gambar_id, cx, cy))

    def kop(self, putus=False, versi=None):
        teks = []
        if versi == "times":
            ukuran, font_kop, alamat = [17, 17, 15, 15], "Times New Roman", 11
        else:
            ukuran, font_kop, alamat = [14, 14, 13, 13], FONT_KOP, 8
        for i, baris in enumerate(KOP_TEKS["baris"]):
            teks.append(_p([(baris, {"b": True, "font": font_kop, "size": ukuran[i]})],
                           align="center", putus=False))
        sel_logo = _tc(1650, "<w:p>%s%s</w:p>" % (_ppr(align="center"), self.logo()),
                       tanpa_garis=True)
        sel_teks = _tc(LEBAR_TEKS + 600 - 1650, "".join(teks), tanpa_garis=True)
        awal = "<w:p>%s</w:p>" % _ppr(putus=True, line=240) if putus else ""
        return (awal + _tbl([1650, LEBAR_TEKS + 600 - 1650], [_tr([sel_logo, sel_teks])],
                            garis=False)
                + _p([(KOP_TEKS["alamat"], {"font": "Arial Narrow", "size": alamat})], align="center",
                     garis_bawah=True, after=8))

    def blok(self, b, putus):
        t = b["t"]
        if t == "kop":
            return self.kop(putus, b.get("versi"))
        if t == "p":
            return _p(b["runs"], ukuran=b.get("size", 12),
                      gaya={"i": True} if b.get("i") else None,
                      align=b.get("align", "left"), first=b.get("first", 0),
                      left=b.get("left", 0), before=b.get("before", 0), after=b.get("after", 0),
                      putus=putus, keep=b.get("keep", False))
        if t == "spasi":
            return _p([], before=0, after=0, line=int(b["pt"] * 20), putus=putus) \
                .replace('w:lineRule="auto"', 'w:lineRule="exact"')
        if t == "meta":
            return self.meta(b, putus)
        if t == "isian":
            return self.isian(b, putus)
        if t == "daftar":
            return self.daftar(b, putus)
        if t == "tabel":
            return self.tabel(b, putus)
        if t == "ttd":
            return self.ttd(b, putus)
        return ""

    def meta(self, b, putus):
        k1, k2 = int(b.get("lebar_label", 2.4) * CM), int(b.get("lebar_nilai", 7.0) * CM)
        k3 = LEBAR_TEKS - k1 - k2
        baris = []
        for i, (lab, nilai) in enumerate(b["baris"]):
            isi = _p([(": ", {}), (nilai, {})], left=0.3, hanging=0.3)
            sel = [_tc(k1, _p([(lab, {})]), valign="top", tanpa_garis=True)]
            if i == 0:
                sel += [_tc(k2, isi, valign="top", tanpa_garis=True),
                        _tc(k3, _p([(b["kanan"], {})], align="right"), valign="top",
                            tanpa_garis=True)]
            else:
                # baris selain Nomor memakai lebar kolom tanggal juga (gridSpan)
                sel.append(_tc(k2 + k3, isi, valign="top", tanpa_garis=True)
                           .replace("<w:tcPr>", '<w:tcPr><w:gridSpan w:val="2"/>', 1))
            baris.append(_tr(sel))
        awal = "<w:p>%s</w:p>" % _ppr(putus=True) if putus else ""
        return awal + _tbl([k1, k2, k3], baris, garis=False, jc="left")

    def isian(self, b, putus):
        k1 = int(b["kiri"] * CM)
        k2 = LEBAR_TEKS - k1
        baris = [_tr([_tc(k1, _p([(lab, {})]), valign="top", tanpa_garis=True),
                      _tc(k2, _p([(": ", {}), (nilai or "……………………………………………", {})],
                                 left=0.3, hanging=0.3), valign="top", tanpa_garis=True)])
                 for lab, nilai in b["baris"]]
        awal = "<w:p>%s</w:p>" % _ppr(putus=True) if putus else ""
        return awal + _tbl([k1, k2], baris, garis=False, jc="left")

    def daftar(self, b, putus):
        out = []
        for i, item in enumerate(b["items"], 1):
            tanda = {"angka": "%d." % i, "huruf": "%s." % "abcdefghijklmnopqrstuvwxyz"[i - 1],
                     "titik": "•"}[b["gaya"]]
            kiri = b.get("indent", 0) + 0.7
            out.append(_p([(tanda + "\t" + str(item), {})], align="both", left=kiri,
                          hanging=0.7, tabs=[("left", int(kiri * CM))], putus=putus and i == 1))
        return "".join(out)

    def tabel(self, b, putus):
        lebar = [int(c * CM) for c in b["lebar"]]
        f = b.get("font", 10)
        baris = [_tr([_tc(lebar[j], _p([(h, {"b": True})], ukuran=f, align="center"),
                          abu=b.get("abu", True)) for j, h in enumerate(b["kepala"])], kepala=True)]
        for r in b["baris"]:
            sel = []
            for j, isi in enumerate(r):
                rata = b["rata"][j] if j < len(b["rata"]) else "left"
                if isinstance(isi, list):
                    px = "".join(_p([("•\t" + str(x), {})], ukuran=f, align="left", left=0.35,
                                    hanging=0.35, tabs=[("left", int(0.35 * CM))]) for x in isi)
                else:
                    px = _p([(isi, {})], ukuran=f, align=rata)
                sel.append(_tc(lebar[j], px))
            baris.append(_tr(sel))
        awal = "<w:p>%s</w:p>" % _ppr(putus=True) if putus else ""
        return awal + _tbl(lebar, baris)

    def ttd(self, b, putus):
        def kolom(baris, rata="left"):
            if not baris:
                return "<w:p/>"
            return "".join(_p([x if isinstance(x, tuple) else (x, {})], align=rata) for x in baris)
        awal = "<w:p>%s</w:p>" % _ppr(putus=True) if putus else ""
        if b.get("tengah"):
            lebar = [LEBAR_TEKS]
            return awal + _tbl(lebar, [_tr([_tc(lebar[0], kolom(b["tengah"], "center"),
                                                tanpa_garis=True)])], garis=False)
        kiri = int(LEBAR_TEKS * 0.5)
        lebar = [kiri, LEBAR_TEKS - kiri]
        return awal + _tbl(lebar, [_tr([_tc(lebar[0], kolom(b.get("kiri")), valign="top",
                                            tanpa_garis=True),
                                        _tc(lebar[1], kolom(b.get("kanan"), b.get("rata_kanan", "left")),
                                            valign="top",
                                            tanpa_garis=True)])], garis=False)


NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')


def ke_docx(blok, judul="Surat", moto=False):
    d = _Docx()
    isi = []
    putus = False
    for b in blok:
        if b["t"] == "putus":
            isi.append('<w:p><w:pPr><w:spacing w:before="0" w:after="0"/></w:pPr>'
                       '<w:r><w:br w:type="page"/></w:r></w:p>')
            continue
        isi.append(d.blok(b, putus))
    # paragraf penutup wajib ada sesudah tabel; dibuat setinggi 1 pt supaya
    # tidak tumpah menjadi halaman kosong
    isi.append('<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/>'
               '<w:rPr><w:sz w:val="2"/></w:rPr></w:pPr></w:p>')
    kaki = '<w:footerReference w:type="default" r:id="rIdKaki"/>' if moto else ""
    sect = ('<w:sectPr>%s<w:pgSz w:w="%d" w:h="%d"/><w:pgMar w:top="%d" w:right="%d" '
            'w:bottom="%d" w:left="%d" w:header="567" w:footer="454" w:gutter="0"/></w:sectPr>'
            % (kaki, LEBAR_A4, TINGGI_A4, MARGIN["atas"], MARGIN["kanan"], MARGIN["bawah"],
               MARGIN["kiri"]))
    dokumen = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<w:document %s><w:body>%s%s</w:body></w:document>' % (NS, "".join(isi), sect))
    font_isi = "Bookman Old Style" if _versi_kop(blok) == "times" else None
    gaya = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="%s" w:hAnsi="%s" w:cs="%s" '
            'w:eastAsia="%s"/><w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="id-ID"/>'
            '</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="0" w:line="240" '
            'w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
            '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
            '<w:qFormat/></w:style>'
            '<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/>'
            '<w:tblPr><w:tblInd w:w="0" w:type="dxa"/><w:tblCellMar><w:top w:w="0" w:type="dxa"/>'
            '<w:left w:w="108" w:type="dxa"/><w:bottom w:w="0" w:type="dxa"/>'
            '<w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style></w:styles>'
            % (FONT, FONT, FONT, FONT))
    if font_isi:
        # isi surat format Kantah memakai Bookman Old Style ("Arial Narrow" tidak kena)
        dokumen = dokumen.replace('="%s"' % FONT, '="%s"' % font_isi)
        gaya = gaya.replace('="%s"' % FONT, '="%s"' % font_isi)
    pengaturan = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                  '<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                  '<w:defaultTabStop w:val="720"/><w:characterSpacingControl w:val="doNotCompress"/>'
                  '<w:compat><w:compatSetting w:name="compatibilityMode" '
                  'w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat>'
                  '</w:settings>')
    kaki_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:ftr %s>%s</w:ftr>'
                % (NS, _p([(MOTO, {"color": "00A6D6", "size": 12, "font": "Freestyle Script"})], align="center")))
    rel_dok = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               '<Relationship Id="rIdGaya" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
               '<Relationship Id="rIdAtur" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>'
               '<Relationship Id="rIdLogo" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/logo_atrbpn.png"/>'
               + ('<Relationship Id="rIdKaki" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>' if moto else "")
               + '</Relationships>')
    tipe = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="png" ContentType="image/png"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
            '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
            + ('<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>' if moto else "")
            + '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
            '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
            '</Types>')
    rel_akar = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
                '</Relationships>')
    inti = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            '<dc:title>%s</dc:title><dc:creator>Aplikasi Warkah — Kantah Kab. Bone Bolango</dc:creator>'
            '</cp:coreProperties>' % _x(judul))
    app_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
               '<Application>Aplikasi Warkah</Application></Properties>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", tipe)
        z.writestr("_rels/.rels", rel_akar)
        z.writestr("docProps/core.xml", inti)
        z.writestr("docProps/app.xml", app_xml)
        z.writestr("word/document.xml", dokumen)
        z.writestr("word/styles.xml", gaya)
        z.writestr("word/settings.xml", pengaturan)
        z.writestr("word/_rels/document.xml.rels", rel_dok)
        if moto:
            z.writestr("word/footer1.xml", kaki_xml)
        with open(LOGO, "rb") as f:
            z.writestr("word/media/logo_atrbpn.png", f.read())
    return buf.getvalue()


def _versi_kop(blok):
    return next((b.get("versi") for b in blok if b["t"] == "kop"), None)


# ================================================================== pratinjau HTML
def _html_runs(runs):
    out = []
    for teks, g in runs:
        s = esc_html(str(teks)).replace("\n", "<br>").replace("\t", " ")
        gaya = []
        if g.get("size"):
            gaya.append("font-size:%spt" % g["size"])
        if g.get("font"):
            gaya.append("font-family:'%s',serif" % g["font"])
        if g.get("color"):
            gaya.append("color:#%s" % g["color"])
        if g.get("b"):
            s = "<b>%s</b>" % s
        if g.get("i"):
            s = "<i>%s</i>" % s
        if g.get("u"):
            s = "<u>%s</u>" % s
        out.append('<span style="%s">%s</span>' % (";".join(gaya), s) if gaya else s)
    return "".join(out)


def _html_p(b):
    gaya = ["text-align:%s" % {"both": "justify"}.get(b.get("align", "left"), b.get("align", "left"))]
    if b.get("first"):
        gaya.append("text-indent:%scm" % b["first"])
    if b.get("left"):
        gaya.append("margin-left:%scm" % b["left"])
    gaya.append("margin-top:%spt" % b.get("before", 0))
    gaya.append("margin-bottom:%spt" % b.get("after", 0))
    if b.get("size"):
        gaya.append("font-size:%spt" % b["size"])
    if b.get("i"):
        gaya.append("font-style:italic")
    return '<p style="%s">%s</p>' % (";".join(gaya), _html_runs(b["runs"]) or "&nbsp;")


def _html_baris(baris, rata="left"):
    out = []
    for x in baris or []:
        teks, g = x if isinstance(x, tuple) else (x, {})
        out.append('<div style="text-align:%s">%s</div>' % (rata, _html_runs([(teks, g)]) or "&nbsp;"))
    return "".join(out)


def ke_html_halaman(blok, moto=False):
    """Daftar halaman HTML (satu <section> per halaman yang dipisah PUTUS)."""
    halaman, kini = [], []
    for b in blok:
        t = b["t"]
        if t == "putus":
            halaman.append(kini)
            kini = []
            continue
        if t == "kop":
            kini.append('<div class="sr-kop"><img src="/static/logo_atrbpn.png" alt="">'
                        '<div>%s</div></div><div class="sr-alamat">%s</div>'
                        % ("".join("<b>%s</b>" % esc_html(x) for x in KOP_TEKS["baris"]),
                           esc_html(KOP_TEKS["alamat"])))
        elif t == "p":
            kini.append(_html_p(b))
        elif t == "spasi":
            kini.append('<div style="height:%spt"></div>' % b["pt"])
        elif t == "meta":
            rows = "".join(
                ('<tr><td class="sr-lab">%s</td><td class="sr-nilai">: %s</td>'
                 '<td class="sr-kanan">%s</td></tr>' % (esc_html(l), esc_html(v), esc_html(b["kanan"])))
                if i == 0 else
                ('<tr><td class="sr-lab">%s</td><td class="sr-nilai" colspan="2">: %s</td></tr>'
                 % (esc_html(l), esc_html(v)))
                for i, (l, v) in enumerate(b["baris"]))
            kini.append('<table class="sr-meta">%s</table>' % rows)
        elif t == "isian":
            rows = "".join('<tr><td style="width:%scm">%s</td><td>: %s</td></tr>'
                           % (b["kiri"], esc_html(l), esc_html(v) or "……………………………………………")
                           for l, v in b["baris"])
            kini.append('<table class="sr-isian">%s</table>' % rows)
        elif t == "daftar":
            tag = {"angka": "ol", "huruf": 'ol type="a"', "titik": "ul"}[b["gaya"]]
            kini.append('<%s class="sr-daftar" style="margin-left:%scm">%s</%s>'
                        % (tag, b.get("indent", 0), "".join("<li>%s</li>" % esc_html(str(i))
                                                            for i in b["items"]), tag.split()[0]))
        elif t == "tabel":
            kepala = "".join('<th style="width:%scm">%s</th>' % (w, esc_html(h).replace("\n", "<br>"))
                             for h, w in zip(b["kepala"], b["lebar"]))
            isi = ""
            for r in b["baris"]:
                sel = ""
                for j, x in enumerate(r):
                    rata = b["rata"][j] if j < len(b["rata"]) else "left"
                    if isinstance(x, list):
                        sel += '<td style="text-align:left"><ul>%s</ul></td>' % "".join(
                            "<li>%s</li>" % esc_html(str(i)) for i in x)
                    else:
                        sel += '<td style="text-align:%s">%s</td>' % (rata, esc_html(str(x)))
                isi += "<tr>%s</tr>" % sel
            kini.append('<table class="sr-tabel" style="font-size:%spt"><thead><tr>%s</tr></thead>'
                        '<tbody>%s</tbody></table>' % (b.get("font", 10), kepala, isi))
        elif t == "ttd":
            if b.get("tengah"):
                kini.append('<div class="sr-ttd-tengah">%s</div>' % _html_baris(b["tengah"], "center"))
            else:
                kini.append('<div class="sr-ttd"><div>%s</div><div>%s</div></div>'
                            % (_html_baris(b.get("kiri")),
                               _html_baris(b.get("kanan"), b.get("rata_kanan", "left"))))
    halaman.append(kini)
    kaki = '<div class="sr-moto">%s</div>' % MOTO if moto else ""
    kelas = "sr-hal sr-times" if _versi_kop(blok) == "times" else "sr-hal"
    return ['<section class="%s">%s%s</section>' % (kelas, "".join(h), kaki) for h in halaman if h]


CSS_PRATINJAU = """
.sr-wadah{background:#e8ebe8;padding:24px 0;display:flex;flex-direction:column;align-items:center;gap:22px}
.sr-hal{width:21cm;min-height:29.7cm;box-sizing:border-box;padding:2cm 2cm 2cm 3cm;background:#fff;
 box-shadow:0 2px 10px rgba(0,0,0,.15);font-family:Arial,Helvetica,sans-serif;font-size:12pt;color:#000;
 line-height:1.15;position:relative}
.sr-hal p{margin:0}
.sr-kop{display:flex;align-items:center;gap:10px;margin:0 -0.6cm 0 -0.3cm}
.sr-kop img{width:2.3cm;height:auto}
.sr-kop div{flex:1;text-align:center;font-family:'Bookman Old Style',Georgia,serif;line-height:1.2}
.sr-kop b{display:block;font-size:14pt}.sr-kop b:nth-child(n+3){font-size:13pt}
.sr-alamat{font-family:'Arial Narrow',Arial,sans-serif;font-size:8pt;text-align:center;
 border-bottom:3px double #000;padding-bottom:3px;margin:2px -0.6cm 8pt -0.3cm}
.sr-meta,.sr-isian{border-collapse:collapse;width:100%}
.sr-meta td,.sr-isian td{vertical-align:top;padding:0}
.sr-meta .sr-lab{width:2.4cm}.sr-meta .sr-kanan{text-align:right;white-space:nowrap;width:5.2cm}
.sr-meta .sr-nilai{white-space:pre-wrap;padding-left:.3cm;text-indent:-.3cm}
.sr-daftar{margin:0;padding-left:.7cm;text-align:justify}
.sr-tabel{border-collapse:collapse;margin:0 auto;table-layout:fixed}
.sr-tabel th,.sr-tabel td{border:1px solid #000;padding:2px 4px;vertical-align:middle}
.sr-tabel th{background:#d9d9d9;text-align:center}
.sr-tabel ul{margin:0;padding-left:14px}
.sr-ttd{display:grid;grid-template-columns:1fr 1fr;break-inside:avoid}
.sr-ttd-tengah{text-align:center;break-inside:avoid}
.sr-times{font-family:'Bookman Old Style',Georgia,serif}
.sr-times .sr-kop div{font-family:'Times New Roman',Times,serif}
.sr-times .sr-kop b{font-size:17pt}.sr-times .sr-kop b:nth-child(n+3){font-size:15pt}
.sr-times .sr-alamat{font-size:11pt}
.sr-moto{position:absolute;left:0;right:0;bottom:1cm;text-align:center;color:#00a6d6;
 font-family:'Freestyle Script',cursive;font-size:12pt}
@media print{.sr-wadah{background:none;padding:0;gap:0}.sr-hal{box-shadow:none;page-break-after:always;
 min-height:auto}.sr-alat{display:none}@page{size:A4;margin:0}}
"""


# ================================================================== kekurangan internal
# Kekurangan yang diselesaikan di kantor sendiri (penandatanganan risalah oleh
# panitia, buku tanah/sertipikat belum ditandatangani/dicetak, perbaikan data
# di KKP, ...) tidak boleh ikut tercetak sebagai "hal yang perlu dilengkapi"
# peserta. Dikenali dari kata kuncinya supaya catatan ketikan bebas juga
# tertangkap.
POLA_INTERNAL = re.compile(
    r"risalah|ajudikasi|panitia|\bwaka\b|sekretaris|pengumpul data|puldadis|"
    r"buku\s*tanah|\bbt\b|sertip?i?kat\b[^.;]*\bbelum\s+(di)?(ttd|tanda\s*tangan|tandatangan|cetak)|"
    r"belum\s+(di)?cetak|cetak\s+ulang|\bkkp\b|validasi|\bentri\b|\bscan\b|"
    r"\bpbt\b|peta\s+bidang|surat\s+ukur|\btte\b|\bparaf\b|seksi\s+lain|"
    r"salah\s+tulis|data\s+pemegang\s+hak\s+ganda|kepala\s+kantor|\bkakan\b|\bkasi\b|"
    r"\bkasubsi\b|\bkorsub\b|\bpejabat\b|blanko",
    re.I)


def adalah_internal(teks):
    """True bila kekurangan ini urusan kantor, bukan untuk dilengkapi peserta."""
    return bool(POLA_INTERNAL.search(teks or ""))


# ================================================================== surat unggahan
# Surat/berita acara/daftar penyerahan yang dibuat di luar menu persuratan bisa
# diunggah; teksnya dibaca untuk mengenali jenis dokumen, nomor, tanggal, dan
# berkas (nomor berkas/tahun atau nomor hak) yang dimuatnya.
JENIS_UNGGAH = {
    "penyerahan": "Bukti penyerahan sertipikat (berita acara/daftar tanda terima)",
}


def _teks_docx(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>|<w:br[^>]*/>|<w:tab/>|</w:tc>", "\n", xml)
    teks = re.sub(r"<[^>]+>", "", xml)
    return (teks.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            .replace("&quot;", '"').replace("&apos;", "'"))


def _teks_pdf(data):
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        return "\n".join((h.extract_text() or "") for h in PdfReader(io.BytesIO(data)).pages)
    except Exception:  # berkas rusak/terkunci: anggap tanpa teks
        return ""


def _teks_xlsx(data):
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    baris = []
    for ws in wb.worksheets:
        for r in ws.iter_rows(values_only=True):
            sel = [str(x) for x in r if x not in (None, "")]
            if sel:
                baris.append("\t".join(sel))
    return "\n".join(baris)


def teks_berkas(nama, data):
    """Teks dari berkas unggahan (.docx/.pdf/.xlsx/.txt/.csv); "" bila tidak terbaca
    (mis. PDF hasil pindai tanpa lapisan teks)."""
    ext = os.path.splitext(nama or "")[1].lower()
    try:
        if ext == ".docx":
            return _teks_docx(data)
        if ext == ".pdf":
            return _teks_pdf(data)
        if ext in (".xlsx", ".xlsm"):
            return _teks_xlsx(data)
        if ext in (".txt", ".csv"):
            return data.decode("utf-8", "ignore")
    except Exception:
        return ""
    return ""


_BULAN_RE = "|".join(BULAN[1:])


def tebak_jenis(teks):
    t = re.sub(r"\s+", " ", teks or "").lower()
    if "pindah kluster" in t:
        return "ba_pindah_kluster"
    if "berita acara pembatalan" in t or "pembatalan nomor hak" in t:
        return "ba_pembatalan"
    if "pengembalian blanko" in t:
        return "ba_pengembalian_blanko"
    if re.search(r"serah terima|tanda terima|telah (di)?terima|daftar penyerahan|"
                 r"berita acara penyerahan|telah diserahkan", t):
        return "penyerahan"
    if "perlu dilengkapi" in t or "penyelesaian berkas" in t or "melengkapi" in t:
        return "pemberitahuan_lengkapi"
    if "bphtb" in t:
        return "bphtb_peserta"
    if "pengumuman" in t:
        return "pengumuman"
    if "pemberitahuan" in t:
        return "pemberitahuan_peserta"
    return ""


def norm_hak(teks):
    """Nomor hak tanpa spasi, tanpa titik di ujung, dan tanpa nol di depan tiap bagian."""
    bagian = [b for b in re.sub(r"\s", "", teks or "").strip(".").split(".") if b]
    return ".".join(b.lstrip("0") or "0" for b in bagian)


def baca_surat(teks):
    """Jenis tebakan, nomor, tanggal (ISO), nomor hak, dan (nomor berkas, tahun)."""
    teks = teks or ""
    hasil = {"jenis": tebak_jenis(teks), "nomor": "", "tanggal": "", "hak": set(),
             "hak_digit": set(), "berkas": set()}
    m = re.search(r"Nomor\s*:\s*([^\n]+)", teks, re.I)
    if m:
        nomor = re.split(r"%s|\t" % re.escape(TEMPAT), m.group(1))[0]
        hasil["nomor"] = nomor.strip(" .:")[:80]
    m = re.search(r"\b(\d{1,2})\s+(%s)\s+(\d{4})\b" % _BULAN_RE, teks, re.I)
    if m:
        bln = [b.lower() for b in BULAN].index(m.group(2).lower())
        try:
            hasil["tanggal"] = date(int(m.group(3)), bln, int(m.group(1))).isoformat()
        except ValueError:
            pass
    for m in re.finditer(r"\b\d{2}\s?\.\s?\d{2}(?:\s?\.\s?\d+)+", teks):
        hasil["hak"].add(norm_hak(m.group(0)))
        hasil["hak_digit"].add(re.sub(r"\D", "", m.group(0)))
    for m in re.finditer(r"\b(\d{1,6})\s*/\s*(20[0-4]\d)\b", teks):
        hasil["berkas"].add((m.group(1).lstrip("0") or "0", m.group(2)))
    return hasil
