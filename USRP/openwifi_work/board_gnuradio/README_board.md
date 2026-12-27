# GNU Radio على بورد الـ ZC702 (من غير لاب)

الملفات دي بتشغّل الجزء بتاع GNU Radio اللي بيقوم مقام كارت الـ RF، على الـ ARM بتاع البورد نفسها. شغالة مع سكريبتات stage 5 بتاعتك:
- **بورد الـ TX:** ‏`pynq_tx_image.py` بيطلّع `tx_iq.bin`، وبعده `ow_tx_board.py` يبعته على الـ USRP.
- **بورد الـ RX:** ‏`ow_rx_board.py` يستقبل من الـ USRP ويكتب `rx_iq.bin`، وبعده `pynq_rx_iq.py` يدّيه للـ FPGA.

الملفات بتشتغل على GNU Radio من 3.7 لحد 3.10، وعلى Python 2.7 أو 3. مفيهاش GRC ولا شاشة، وكل الإعدادات بتتكتب في الأمر نفسه، فمش محتاج تعدّل فيها حاجة.

| الملف | بيعمل إيه |
|---|---|
| `ow_check.py` | يفحص البورد: النسخ، والمعالج، والذاكرة، والشبكة، والـ USRP. وبـ `--rate-test` بيجرب هل البورد بيستحمل 20 Msps |
| `ow_selftest.py` | اختبار من غير USRP: ‏`tx_iq.bin` ← نفس بلوكات الإرسال ← قناة simulation ← نفس بلوكات الاستقبال ← بيقارن |
| `ow_tx_board.py` | ‏`tx_iq.bin` ← USRP: كل packet في burst لوحدها، بـ `tx_time` |
| `ow_rx_board.py` | USRP ← `rx_iq.bin` (int16 I,Q، والـ RMS ‏7500، وبين كل packet والتانية 400 صفر) |
| `ow_common.py`، `ow_radio.py` | الكود المشترك (لازم يفضلوا في نفس الفولدر) |
| `test_tx_iq.bin` | 3 packets من `ref_txintf_1052.txt` بتاعك (stage 5 sim)، للاختبار |

## الإعدادات الأساسية (زي stage 5)
- **التردد:** 2412 MHz = ‏`Fc_in_MHz` = xpu ‏`slv_reg4[15:0]` في `init_hw`. لو غيّرت واحد غيّر التاني، وده بـ `--freq-mhz`.
- **المستوى:** ‏`tx_iq.bin` بمستوى خرج `tx_intf` (peak حوالي 18700). الـ TX بيقسم على 32768، فالـ peak بيبقى حوالي 0.57. وفي الـ RX، كل packet بيتظبط مستواها لحد RMS ‏7500، وده نفس المستوى اللي `pynq_rx_iq.py` بيدّيه لـ `rx_intf` وهو `bb_gain` = 0.
- **الـ USRP:** الـ TX على ‏`192.168.10.101`، والـ RX على `192.168.10.100`، ‏20 Msps، والهوائي على TX/RX.

## قبل التشغيل (مرة واحدة على كل بورد)
1. **الـ Ethernet:** الـ USRP لازم يتوصل بفتحة الـ Ethernet بتاعة البورد، وتديها IP في نفس الشبكة. البورد ليها فتحة واحدة بس، فلو بتستخدمها للاب استخدم switch. التعليمات دي محتاجة root:
   ```
   sudo ip addr add 192.168.10.1/24 dev eth0
   ```
   ‏(على بورد الـ TX ممكن تستخدم `192.168.10.2/24` لو الاتنين على نفس الـ switch.)
2. **الـ buffers بتاعة الشبكة** (root، ولازم تتعاد بعد كل restart):
   ```
   sudo sysctl -w net.core.rmem_max=50000000 net.core.wmem_max=2500000
   ```
3. **شغّل الملفات بالـ python اللي فيه GNU Radio.** لو `python3 ow_check.py` قال "cannot be imported"، جرّب `python2 ow_check.py`.

## التشغيل
**على البوردتين، الأول:**
```
python3 ow_check.py --addr 192.168.10.100 --rate-test 3      (على بورد الـ RX)
python3 ow_check.py --addr 192.168.10.101                    (على بورد الـ TX)
python3 ow_selftest.py
```
لازم تشوف `== result: ALL OK` و`SELFTEST: PASS`. لو `--rate-test` قال استخدم `--otw sc8`، ضيفه على أمر الـ RX.

**بعد كده:**
1. **بورد الـ RX** (ابدأ بيها). الأمر ده بيسجّل 3 ثواني:
   ```
   python3 ow_rx_board.py --seconds 3
   ```
2. **بورد الـ TX** (خلال الـ 3 ثواني). ‏`--repeat 20` بيبعت الصورة 20 مرة، يعني حوالي 3 ثواني:
   ```
   sudo python3 pynq_tx_image.py photo.jpg tx_out
   python3 ow_tx_board.py --file tx_out/tx_iq.bin --repeat 20
   ```
   ‏(الأسهل: شغّل `pynq_tx_image.py` الأول، وبعدين ابدأ الـ RX، وبعدين `ow_tx_board.py` على طول.)
3. **بورد الـ RX** بعد ما التسجيل يخلص:
   ```
   sudo python3 pynq_rx_iq.py rx_out/rx_iq.bin rx_result
   ```
   ‏`rx_result/rx_file.bin` هي الصورة. والـ packets بتتكرر، و`pynq_rx_iq.py` بياخد أي نسخة سليمة من كل chunk.

## لو فيه مشكلة
ابعت الناتج كله بتاع `ow_check.py`، وبتاع الأمر اللي فشل.
- ‏`O` في الـ RX: البورد فوّت samples. جرّب `--otw sc8`، أو `--seconds` أقل، والتكرار في الـ TX بيعوّض.
- ‏`U` أو `L` في الـ TX: الـ packets اتأخرت. زوّد `--interval-ms`، مثلاً 5.
- "no packet found": اتأكد من التردد والهوائي، أو جرّب `--thresh-db 6`، أو زوّد `--gain`.
