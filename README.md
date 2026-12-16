# Terraria Pocket Mod

บิลด์ Terraria Android (505 Games, รุ่น 1.4.6.2.1) แบบ bundle ที่แก้ให้
**ไม่บังคับโหลดจาก Google Play Store** และเตรียมทางไปสู่มอดฝังตัว
Ore Excavation (veinminer) ภาษาไทย

## สิ่งที่ทำแล้วในบิลด์นี้

- ปิด PairIP (ตัวการบล็อกเมื่อติดตั้งนอก Play — โชว์หน้าจอ Play Store
  แล้วเด้งออก) ด้วยการแทนที่เมธอดใน dex:
  `LicenseClient.checkLicense` → `return-void`,
  `SignatureCheck.verifyIntegrity` → `return-void`,
  `SignatureCheck.verifySignatureMatches` → `true`
- ถอด Play-delivery meta-data ออกจาก `AndroidManifest.xml`
  (`com.android.vending.splits.required` และเครือญาติ)
- เปลี่ยนเฉพาะ `classes.dex` + manifest ใน base.apk ไฟล์อื่นทั้งหมด
  (Unity assets, IL2CPP metadata, resources) เหมือนต้นฉบับทุกไบต์
- ลงลายเซ็นใหม่ทุกไฟล์ใน bundle ด้วยกุญแจเดียวกัน (base + split arm64/armv7)

เกมเป็น Unity/IL2CPP ดังนั้นมอดรุ่น tModLoader ของ PC ใส่ตรงๆ ไม่ได้
แพ็กเกจนี้จึงเป็นชั้น "เปิดเกมได้โดยไม่พึ่ง Play" ส่วนมอด Ore Excavation
แบบฝังกำลังพัฒนาใน `veinminer-mod/` (ดู `docs/story-th.md` สำหรับ
เนื้อเรื่องและวิธีใช้ฉบับภาษาไทยของมอดต้นแบบ)

## บิ้วด้วย GitHub Actions

Workflow `.github/workflows/build.yml` ทำงานบน ubuntu-latest (x86_64 —
จำเป็น เพราะ aapt2 ใน apktool เป็นไบนารี x86_64):

1. รัน unit tests ของตัว patch (`tests/`)
2. โหลดไฟล์ต้นฉบับ `base.apk`, `split_config.arm64_v8a.apk`,
   `split_config.armeabi_v7a.apk`, `info.json` จาก Release `input-v1`
   ของ repo นี้
3. Patch base.apk ด้วย `mod/scripts/patch_terraria_base.py`
4. ตรวจซ้ำ: ถอดรหัส dex ที่ patch แล้วเช็ค 3 เมธอด + เช็ค manifest
   ไม่มี Play meta-data เหลือ
5. รวม bundle เป็น `.apkm` ลงลายเซ็นทุกไฟล์ แล้วอัปโหลดเป็น artifact
   ชื่อ `Terraria-PocketMod`

## ติดตั้ง

โหลดไฟล์ `.apkm` จาก artifact ของ Actions (หรือไฟล์ที่ได้รับ) แล้วติดตั้ง
ด้วยตัวติดตั้งไฟล์แยกที่รองรับ APKM เช่น APKMirror Installer หรือ SAI
โดยไม่ต้องผ่าน Google Play Store
