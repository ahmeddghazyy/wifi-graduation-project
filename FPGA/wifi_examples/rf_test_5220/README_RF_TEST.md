# اختبار الـ RF على 5220 MHz باللابات (من غير WiFi blocks)

> **تحديث 21-12-2026 (الإعدادات المعتمدة):** التردد **2400 MHz**، والـ RX gain **0.7** (لابي، USRP 32148CF / .100)،
> والـ TX: gain 0.9 وscale 0.7 (لاب [teammate]، USRP 32148DC / .101، `rf_tx_gui_2400.grc`). المسافة حوالي 30 سم.
> النتيجة: SNR حوالي 34.5 dB، وEVM حوالي −30 dB، وFCS بين 94 و98%. والـ 2–6% اللي بتضيع سببها AP الجامعة على القناة 1.
> USRP 32148DC **بايظ على 5 GHz**، والتفاصيل في `results/usrp_32148DC_5GHz_fault_20261221.txt`.
> العرض اللايف: `rx_live_view.grc` (‏2400 / 0.7). والقياس السريع: `./rx_test.sh` (الـ default بقى 2400 / 0.7).


الهدف: نختبر الـ USRP والهوائي والهوا لوحدهم بنفس الإشارة اللي طلعت من الـ FPGA (`tx_iq.bin`)، ونعرف هل الهوائي فعلاً مش شغال على 5220 MHz.

## اللي في الفولدر
| الملف | بيعمل إيه |
|---|---|
| `tx_iq.bin` + `packets.csv` | الإشارة اللي طلعت من الـ FPGA: 49 باكت 802.11n، 20 MHz، MCS7، short GI |
| `ow_tx_headless.py` | سكريبت الـ TX بتاع البورد. التعديل الوحيد فيه: لو `pynq_tx.py` مش موجود بيستخدم GAP = 400، فبقى يشتغل على اللاب |
| `ow_rx_headless.py` | سكريبت الـ RX بتاع البورد زي ما هو، وبنستخدم منه `record` بس |
| `rf_check.py` | **جديد:** receiver صغير بـ numpy بيفك باكتات الـ 802.11n دي على اللاب. بيطلّع لكل باكت: SNR وCFO وMCS وEVM، وهل الـ FCS صح ولا لأ. ده بديل `pynq_rx.py` على اللاب |
| `rx_test.sh` | بيسجّل من الـ USRP وبعدين يفك. التقرير بيتحفظ في `results/` |
| `from_board/` | النسخ الأصلية زي ما وصلت |

## اللي اتأكدنا منه من غير USRP
- `python3 rf_check.py decode tx_iq.bin` طلّع **49/49 FCS OK**. الملف سليم، والـ MAC بتاعه `00:11:22:33:44:55`.
- الباكتات **802.11n MCS7 (64-QAM 5/6)**. في قناة وهمية (`rf_check.py simulate`):

| SNR | الباكتات اللي وصلت سليمة |
|---|---|
| 23 dB وأكتر | 49/49 |
| 20 dB | 10/49 |
| 17 dB | 0/49 |

- **ليه ده مهم:** على 1 متر وصلنا قبل كده لـ SNR median حوالي 17–20 dB عند 5.89 GHz بعرض 10 MHz. الـ 20 MHz بتضاعف الـ noise (−3 dB). يعني MCS7 ممكن يفشل حتى لو الهوائي سليم.
- **عن الهوائي نفسه:** في 2 نوفمبر الهوائي اللي على TX/RX فك فريمات WiFi من access point الجامعة على **5.26 GHz بـ SNR حوالي 30 dB**. فالهوائيات دي بتستقبل حوالين 5.2 GHz. الأفضل برده نأكد ده بالاختبار 1 تحت.

## التجهيز
- **لاب RX (أحمد):** USRP على 192.168.10.100، ومتوصل بـ `eno1`.
- **لاب TX ([teammate]):** USRP على 192.168.10.101.
- الهوائيات على **TX/RX** في الجهازين، والمسافة حوالي 1 م.
- **على لاب [teammate]:** انسخوا الفولدر `rf_test_5220` (أو `rf_test_5220.zip` بعد ما تفكوه) جوه `~/Downloads`.
- **على الجهازين:**
```bash
uhd_find_devices
```

## الاختبارات بالترتيب
في كل اختبار: **RX الأول** (بيسجّل 6 ثواني)، وبعدين TX على طول.

### 1) الهوائي لوحده: استقبال WiFi الموجود في المكان على 5220 (من غير TX)
على لاب RX:
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/rf_test_5220" && ./rx_test.sh 5220
```
لو ظهرت bursts بـ SNR عالي (فريمات WiFi من access points)، يبقى الهوائي والـ USRP بيستقبلوا على 5220.

### 2) نفس الإشارة على 5890 (التردد اللي اشتغل قبل كده)
على لاب RX:
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/rf_test_5220" && ./rx_test.sh 5890
```
على لاب TX:
```bash
cd ~/Downloads/rf_test_5220 && python3 ow_tx_headless.py tx_iq.bin --addr 192.168.10.101 --freq 5890e6 --gain 0.9 --repeat 40
```

### 3) نفس الإشارة على 5220
على لاب RX:
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/rf_test_5220" && ./rx_test.sh 5220
```
على لاب TX:
```bash
cd ~/Downloads/rf_test_5220 && python3 ow_tx_headless.py tx_iq.bin --addr 192.168.10.101 --freq 5220e6 --gain 0.9 --repeat 40
```

### 4) لو الـ SNR أقل من 23 dB: قرّبوا الهوائيات وغيّروا الـ gain
- قرّبوا الهوائيات لـ 30 سم، وكرروا اختبار 3.
- جرّبوا كمان RX gain أعلى:
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/rf_test_5220" && GAIN=0.95 ./rx_test.sh 5220
```

## إزاي نقرا النتيجة
آخر سطور التقرير بتقول: كام burst، وكام فيهم HT-SIG بتاعه سليم، وكام **passed FCS**، والـ median SNR والـ EVM.

- **SNR عند 5220 قريب من 5890 (الفرق أقل من حوالي 3 dB):** الهوائي شغال على 5220. الـ path loss عند 5220 أقل بحوالي 1 dB كمان.
- **SNR عند 5220 أقل بكتير من 5890 (أكتر من 10 dB):** ساعتها الهوائي (أو الكابل أو المنفذ) هو المشكلة.
- **SNR أقل من حوالي 23 dB والـ FCS فاشل:** المشكلة إن الـ SNR مش كفاية لـ MCS7، مش الهوائي. الحلول:
  - الـ FPGA يبعت بـ MCS أقل. MCS0–3 بيكفيهم حوالي 5–15 dB، وده تقدير.
  - أو نقرّب الهوائيات أكتر.
  - أو نوصّل TX بـ RX بكابل SMA وattenuator 30 dB على الأقل، علشان نختبر من غير الهوا. **لازم attenuator، علشان ما يتحرقش الـ RX.**
- **الـ HT-SIG سليم بس الـ FCS فاشل:** الباكت وصل واتعرف، بس الـ SNR أو الـ EVM مش كفاية للـ 64-QAM.
- **رسايل `O` على الـ RX أو `U` / `L` على الـ TX:** فيه عينات ضاعت، ومالهاش علاقة بالهوائي.

## أوامر مفيدة
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/rf_test_5220" && python3 rf_check.py decode tx_iq.bin
```
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/rf_test_5220" && python3 rf_check.py simulate tx_iq.bin /dev/shm/sim.bin --snr 20 && python3 rf_check.py decode /dev/shm/sim.bin
```
