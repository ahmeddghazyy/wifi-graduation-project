# لينك 16-QAM 3/4 (MCS 4) على 5180 MHz — لاب الـ RX (أحمد)

## الإعدادات (كلها في `wifi_common.py`)
| | القيمة | السبب |
|---|---|---|
| التردد | 5180 MHz (channel 36) | أنضف قناة في الـ scan. الـ 2.4 GHz مليان تداخل |
| عرض القناة | 10 MHz (10 MS/s) | زي الأول، ونفس اللي الـ N210 بيستحمله |
| الـ modulation | 16-QAM rate 3/4 (encoding رقم 5 في gr-ieee802-11) | MCS 4 زي Phase 1 |
| PSDU | 1024 بايت = 8192 بت | نفس الـ PSDU بتاع Phase 1 |
| scale | 0.25 | 0.6 القديمة بتعمل clipping وبتضيّع فريمات 16-QAM |
| TX LO offset | 10 MHz | بيشيل carrier leakage كان بيبوّظ اكتشاف الفريم |
| RX LO offset | 10 MHz | بيشيل DC وIQ image (EVM أحسن بحوالي 2.5 dB) |
| burst delay | 50 ms | بيمنع الـ underflow (حرف U) |
| RX gain / TX gain | بيطلعوا من الـ sweep | المسافة والهوائي بيغيّروهم |

## الخطوات
قبل ما تبدأ: هوائي على **RF1 (TX/RX)** في الجهازين، المسافة 3 م، مفيش GRC شغال.

### 1) قياس الـ gain (الـ TX يبدأ الأول)
لاب [teammate]:
```bash
cd ~/mcs4_tx && python3 antenna_check.py
```
لازم يقول `OK`. بعدها:
```bash
cd ~/mcs4_tx && python3 tx_mcs4.py --sweep
```
لاب أحمد (بعد ما الـ TX يبدأ، بياخد حوالي 1.5 دقيقة):
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/mcs4_3m" && python3 rx_gain_sweep.py
```
في الآخر بيطبع أحسن TX gain وRX gain وبيحفظهم في `best_gains.json`.

### 2) نقل الصورة (الـ RX يبدأ الأول)
لاب أحمد:
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/mcs4_3m" && python3 image_rx_mcs4.py
```
لاب [teammate]: الأمر الكامل اللي الـ sweep بيطبعه في الآخر (يتنسخ زي ما هو).
النتيجة في `run_<تاريخ>_<وقت>/`: الصورة، وreport.txt، وconstellation.png.

## لو مفيش فريمات خالص
1. لاب [teammate]: `antenna_check.py` لازم يقول OK (أهم خطوة).
2. الجهازين بيطبعوا 5180 MHz و10 MS/s.
3. جرّب على 1 م الأول.

## سكريبتات تانية
- `channel_scan.py`: بيقيس القنوات كلها (استقبال بس).
- `python3 antenna_check.py --addr 192.168.10.100`: فحص هوائي لاب الـ RX.
- `grc/wifi_rx_mcs4.grc` و`grc/wifi_tx_mcs4.grc`: نفس الإعدادات في GRC لو عايز تشوف الـ constellation live.
