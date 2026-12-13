import re

from django.db import migrations


SPT_TYPES = (
    ("1721", "1721"),
    ("1721 VI", "1721_VI"),
    ("1721 VII", "1721_VII"),
    ("1721 VIII", "1721_VIII"),
    ("1721 A1", "1721_A1"),
    ("1721 A2", "1721_A2"),
)

SPT_CATEGORIES = (
    ("1721", "Total Penghasilan Bruto"),
    ("1721", "Total PPh21 Dipotong"),
    ("1721", "Total PPh21 Disetor"),
    ("1721", "Kurang / Lebih Bayar"),
    ("1721_VI", "Penghasilan Tidak Final"),
    ("1721_VI", "Honorarium / Imbalan"),
    ("1721_VI", "Dasar Pengenaan Pajak"),
    ("1721_VI", "PPh21 Tidak Final Dipotong"),
    ("1721_VII", "Penghasilan Final"),
    ("1721_VII", "Pesangon / UPMK"),
    ("1721_VII", "Manfaat Pensiun / THT / JHT"),
    ("1721_VII", "PPh21 Final Dipotong"),
    ("1721_VIII", "Gaji Pokok"),
    ("1721_VIII", "Tunjangan"),
    ("1721_VIII", "THR / Bonus"),
    ("1721_VIII", "Iuran"),
    ("1721_VIII", "Zakat"),
    ("1721_VIII", "PPh21 Dipotong"),
    ("1721_A1", "GAJI/PENSIUN ATAU THT/JHT"),
    ("1721_A1", "TUNJANGAN PPh"),
    ("1721_A1", "TUNJANGAN LAINNYA, UANG LEMBUR DAN SEBAGAINYA"),
    ("1721_A1", "HONORARIUM DAN IMBALAN LAIN SEJENISNYA"),
    ("1721_A1", "PREMI ASURANSI YANG DIBAYAR PEMBERI KERJA"),
    (
        "1721_A1",
        "PENERIMAAN DALAM BENTUK NATURA DAN KENIKMATAN LAINNYA YANG DIKENAKAN PEMOTONGAN PPh PASAL 21",
    ),
    ("1721_A1", "TANTIEM, BONUS, GRATIFIKASI, JASA PRODUKSI DAN THR"),
    ("1721_A1", "IURAN PENSIUN ATAU IURAN THT/JHT"),
    ("1721_A1", "Zakat"),
    ("1721_A1", "Biaya Jabatan"),
    ("1721_A1", "PTKP"),
    ("1721_A1", "PKP"),
    ("1721_A1", "PPh21 Dipotong"),
    ("1721_A2", "Gaji Pokok"),
    ("1721_A2", "Tunjangan"),
    ("1721_A2", "Iuran"),
    ("1721_A2", "Zakat"),
    ("1721_A2", "PTKP"),
    ("1721_A2", "PKP"),
    ("1721_A2", "PPh21 Dipotong"),
)

NATURA_CATEGORIES = (
    (
        "NATURA_MEAL",
        "Kupon Makanan/Minuman",
        "partially_taxable",
        "monthly",
        "2000000",
    ),
    (
        "NATURA_GIFT",
        "Bingkisan dari Pemberi Kerja selain Hari Raya Keagamaan",
        "partially_taxable",
        "yearly",
        "3000000",
    ),
    (
        "NATURA_SPORT",
        "Fasilitas Olahraga selain Pacuan Kuda, Golf, Balap Perahu Bermotor, Terbang Layang, dan Olahraga Otomotif",
        "partially_taxable",
        "yearly",
        "1500000",
    ),
    (
        "NATURA_HOUSING",
        "Fasilitas Tempat Tinggal Non-Komunal (Individu)",
        "partially_taxable",
        "monthly",
        "2000000",
    ),
)


def _category_code(name):
    value = name.upper().replace(" ", "_")
    value = re.sub(r"[^A-Z0-9_]", "", value)
    return re.sub(r"_+", "_", value).strip("_")


def seed_spt_and_natura(apps, _schema_editor):
    spt_type_model = apps.get_model("gs_hr_id", "TaxSPTType")
    spt_category_model = apps.get_model("gs_hr_id", "TaxSPTCategory")
    natura_model = apps.get_model("gs_hr_id", "TaxNaturaCategory")

    spt_types = {}
    for name, code in SPT_TYPES:
        record, _created = spt_type_model.objects.get_or_create(
            code=code,
            defaults={"name": name, "active": True},
        )
        spt_types[code] = record
    for spt_type_code, name in SPT_CATEGORIES:
        spt_category_model.objects.get_or_create(
            spt_type=spt_types[spt_type_code],
            name=name,
            defaults={"code": _category_code(name), "active": True},
        )
    for code, name, tax_treatment, limit_period, limit in NATURA_CATEGORIES:
        natura_model.objects.get_or_create(
            company_id=None,
            code=code,
            defaults={
                "name": name,
                "tax_treatment": tax_treatment,
                "limit_period": limit_period,
                "maximum_non_taxable_amount": limit,
                "regulation_reference": "PRD_HRM_00185",
                "active": True,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ("gs_hr_id", "0002_taxsptcategory_taxspttype_taxnaturacategory_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_spt_and_natura, reverse_code=migrations.RunPython.noop),
    ]
