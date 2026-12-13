# Panduan Employee sampai Slip Gaji

Panduan ini menjelaskan alur operasional ERP GSSHOP dari pembuatan employee sampai slip gaji final. Gunakan akun yang memiliki akses company dan peran HR/payroll yang sesuai.

## Akses

- Login lokal: `http://127.0.0.1:8010/login/`
- Workspace Human Resources: `http://127.0.0.1:8010/apps/hr/`
- Menu payroll berada di **Human Resources > Payroll**.

Alur ringkas:

`Master data → Employee → Tax profile → Kontrak aktif → Compensation approved → Periode open → Payroll Run → Preview → Generate → Approve → Finalize → Print/Send Payslip`

## 1. Setup awal perusahaan

Tahap ini cukup dilakukan saat implementasi awal atau ketika ada perubahan struktur perusahaan.

1. Pastikan **Company** dan **Branch** sudah benar.
2. Di workspace Human Resources, siapkan:
   - **Departments**
   - **Job Positions**
   - **Work Locations**
   - **Employee Grades**, bila dipakai
   - **Contract Types**
3. Pastikan user operator mendapat akses ke company/branch yang akan dikelola.

Jangan memakai angka pajak, BPJS, atau rekening contoh untuk data produksi. Isikan nilai yang telah disetujui perusahaan.

## 2. Setup payroll satu kali

### 2.1 Payslip Type

Buka **Payroll > Configuration > Payslip Type**.

1. Pastikan ada tipe slip aktif untuk payroll reguler.
2. Gunakan tipe **Flexible** hanya jika payroll memilih komponen secara khusus pada setiap Payroll Run.
3. Untuk payroll reguler, gunakan tipe non-flexible dan tandai **Final Run** pada run yang menjadi penutupan payroll bulan tersebut.

### 2.2 Salary Component

Buka **Payroll > Configuration > Salary Component**.

Buat komponen yang digunakan perusahaan, misalnya gaji pokok, tunjangan, potongan, kontribusi pemberi kerja, dan take-home pay. Untuk setiap komponen, periksa:

- company dan kode komponen;
- category serta payslip category;
- computation mode dan sumber nilai;
- urutan tampil;
- apakah komponen masuk basis kontribusi/pajak;
- apakah komponen tampil pada cetakan slip gaji.

Untuk perhitungan PPh 21 Indonesia, komponen aktif `PPH21_TER` diperlukan. Komponen `PPH21_TER_ALW` juga diperlukan bila ada employee dengan metode Gross-Up, Nett, atau Mix.

### 2.3 Salary Package

Buka **Payroll > Configuration > Salary Package**.

1. Buat package untuk company/grade yang sesuai.
2. Simpan package.
3. Tambahkan komponen melalui **Salary Package Lines** (`/app/salary-package-lines/`).
4. Susun sequence komponen agar hasil perhitungan dan tampilan slip mudah dibaca.

Salary package dapat dipasang pada kontrak. Jika perusahaan masih memakai ringkasan legacy, payroll tetap dapat memakai basic salary, allowance, dan deduction dari Compensation & Benefits.

### 2.4 Konfigurasi pajak Indonesia

Buka **Payroll > Tax Configuration**.

1. Buat **Indonesia Payroll Tax Settings** untuk company dan aktifkan.
2. Isi limit BPJS, biaya jabatan, tarif PPh 26, dan nilai lain sesuai kebijakan/peraturan yang dipakai perusahaan.
3. Periksa master **PTKP**, **PPH21 TER Category**, dan **Tax Bracket**.
4. Bila diperlukan untuk pelaporan, lengkapi:
   - Salary Component Tax Mapping;
   - SPT Type dan SPT Category;
   - Tax Object Code;
   - KPP;
   - Coretax Identities;
   - Tax Facility/Document dan Natura Tax Category.

Master PTKP/TER bawaan harus tetap diperiksa sebelum dipakai pada payroll nyata.

## 3. Membuat employee

Buka **Employees** (`/app/employees/`) lalu pilih **New**.

Isi sekurangnya:

- Company dan Branch;
- Employee ID dan nama;
- email, terutama jika slip akan dikirim melalui sistem;
- Department dan Job Position;
- Work Location dan Grade bila dipakai;
- Join Date;
- data identitas lain yang diperlukan perusahaan.

Simpan dan pastikan employee berada pada company/branch yang benar.

## 4. Melengkapi profil pajak dan BPJS employee

Buka **Payroll > Tax Configuration > Employee Tax Information**, lalu buat satu profil untuk employee tersebut.

Lengkapi:

- status ekspatriat dan kepemilikan NPWP;
- NPWP 15/16 digit bila **Has NPWP** aktif;
- kategori/status pegawai;
- metode pajak: Gross, Gross-Up, Nett, atau Mix;
- PTKP aktif;
- Tax Object Code serta fasilitas/dokumen/KPP bila digunakan;
- nomor dan tanggal BPJS Ketenagakerjaan;
- nomor dan tanggal BPJS Kesehatan;
- NIP/rank untuk PNS bila relevan.

Profil pajak wajib lengkap untuk employee yang masuk **Final Run** Indonesia ketika Indonesia Payroll Tax Settings aktif.

## 5. Membuat dan mengaktifkan kontrak

Buka **Employment Contracts** (`/app/contracts/`) lalu pilih **New**.

1. Pilih company dan employee.
2. Isi contract type, tanggal mulai/selesai, branch, department, job position, manager, dan work location.
3. Isi struktur upah yang digunakan kontrak.
4. Pilih Salary Package bila perusahaan menggunakan komponen terperinci.
5. Simpan kontrak.
6. Pilih **Submit for Approval**.
7. Setelah diverifikasi, pilih **Approve & Set Running**.

Status kontrak harus **Active** dan tanggal kontrak harus mencakup periode payroll.

## 6. Membuat Compensation & Benefits

Buka **Payroll > Compensation & Benefits** lalu pilih **New**.

1. Pilih employee.
2. Isi **Effective Date**.
3. Isi basic salary, allowance, dan deduction sesuai keputusan perusahaan.
4. Pilih approver dan tambahkan catatan bila diperlukan.
5. Simpan, pilih **Submit**, lalu **Approve**.

Payroll hanya mengambil compensation berstatus **Approved**, efektif pada periode payroll, dan terhubung ke kontrak aktif. Jika ada perubahan compensation di tengah periode, selesaikan kebijakan prorata sebelum melanjutkan.

## 7. Membuat periode payroll

Buka **Payroll > Configuration > Payslip Period** lalu pilih **New**.

1. Pilih company.
2. Isi nama, kode, date start, date end, dan cutoff date. Cutoff harus berada di dalam rentang periode.
3. Simpan dalam status Draft.
4. Pilih **Create Monthly Periods**.
5. Periksa tab **Monthly Periods**.
6. Pilih **Confirm** agar parent period berstatus Open.
7. Buka **Payslip Period Lines** (`/app/payroll-period-lines/`) dan pilih **Open** pada bulan yang akan diproses.

Parent period dan monthly period yang dipilih harus sama-sama **Open**.

## 8. Membuat Payroll Run

Buka **Payroll > Payroll Run** lalu pilih **New**.

Isi:

- Company;
- Payslip Period dan monthly Period Line;
- Payslip Type;
- Salary Package bila run memakai package tertentu;
- nama/nomor payroll;
- currency dan payment date;
- Selection Mode: semua employee atau target employee/department/job/category;
- target selection sesuai mode;
- **Final Run** untuk penutupan payroll reguler bulanan, atau **Final Computation** untuk flexible payroll;
- catatan bila diperlukan.

Simpan Payroll Run.

## 9. Menjalankan payroll sampai slip gaji

Pada detail Payroll Run, jalankan urutan berikut.

1. **Check Payroll**
   - Buka tab **Checklist**.
   - Selesaikan seluruh blocker sebelum lanjut.
2. **Preview Payroll**
   - Tunggu pemrosesan worker selesai.
   - Buka tab **Payroll Preview** dan periksa basic, allowance, overtime, deduction, gross, serta net setiap employee.
3. **Generate Payslips**
   - Sistem membuat snapshot slip dan komponen untuk seluruh employee yang lolos preview.
4. **Submit for Approval**
5. **Approve** oleh pejabat berwenang.
6. **Finalize**
   - Slip dikunci sebagai snapshot final.

Jangan lanjut ke approval bila preview belum sesuai. Perbaiki master/transaksi sumber, kemudian ulangi proses dari tahapan yang tersedia.

## 10. Membuka, mencetak, dan mengirim slip gaji

Pada Payroll Run, buka tab **Payslips**, lalu pilih **Open Employee Payslips**. Alternatifnya buka **Payroll > Employee Payslip**.

Di detail slip gaji tersedia:

- ringkasan Gross Pay, Deductions, Employer Contribution, dan Net Pay;
- tab Salary Components;
- tab Payroll Variables;
- tab Work Locations;
- tab Tax Information/Annual Tax Summary untuk lokalisasi Indonesia;
- Calculation Trace;
- tombol **Print Payslip** untuk PDF;
- tombol **Send Payslip** setelah slip approved/finalized/disbursed dan email employee tersedia.

Slip gaji inti sudah didapat setelah Payroll Run **Finalize**. Disbursement adalah tahap pembayaran setelah slip selesai.

## 11. Pembayaran dan bank transfer (opsional)

1. Dari Payroll Run finalized, pilih **Prepare Disbursement** bila GS HR Accounting sudah dikonfigurasi.
2. Buka **Payroll Disbursement**, lengkapi bukti/referensi pembayaran, lalu **Confirm Payment**.
3. Untuk file bank, buka **Payroll > Payroll Bank Transfer**.
4. Siapkan dahulu **Payroll Source Bank Accounts**, pilih company/bank/periode, lalu generate file transfer.
5. Gunakan **Bank Transfer History** untuk audit export.

## 12. Checklist blocker yang paling sering muncul

**Employees in Scope**
Pastikan selection mode memiliki employee aktif yang join date-nya masuk periode.

**Open Payroll Period**
Parent period dan monthly period line harus Open.

**Active Contract**
Employee harus memiliki kontrak Active yang overlap dengan periode.

**Approved Compensation Snapshot**
Employee harus memiliki Compensation & Benefits Approved yang efektif.

**Mid-Period Compensation Changes**
Selesaikan/proratakan perubahan compensation yang efektif di tengah periode.

**Pending Attendance/Overtime/Leave**
Selesaikan approval transaksi sebelum payroll. Fitur bypass hanya untuk kasus terkontrol, meminta alasan spesifik, dan tetap mencatat ID transaksi yang dilewati.

**Unpaid or Unclassified Leave / Attendance Exceptions**
Pastikan cuti dan absensi sudah memiliki klasifikasi serta nilai payroll yang benar.

**Overtime Ready to Recompute/Close**
Recompute/close overtime yang masih menggantung.

**Unassigned Encashments**
Assign leave encashment approved ke payroll.

**Closed Payroll Period / duplicate final payslip**
Jangan membuat final computation kedua untuk employee dan periode yang sama.

**Indonesia tax preflight**
Pastikan setting pajak company aktif, profil employee lengkap, PTKP memiliki TER aktif, dan komponen `PPH21_TER`/`PPH21_TER_ALW` tersedia sesuai metode pajak.

## 13. Urutan uji satu employee

Untuk validasi awal UI, gunakan satu employee dan selection mode **Employee**:

1. Employee lengkap.
2. Profil pajak/BPJS lengkap.
3. Kontrak Active.
4. Compensation Approved.
5. Parent period dan monthly period Open.
6. Payroll Run untuk satu employee.
7. Check Payroll sampai tidak ada blocker.
8. Preview dan cocokkan nominal.
9. Generate, Submit, Approve, Finalize.
10. Buka Employee Payslip dan pilih Print Payslip.

Setelah hasil satu employee benar, ulangi dengan scope department atau seluruh company.
