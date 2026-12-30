# fpga_link — لينك الصورة على 2 ZC702 + 2 USRP (نسخة مرتبة على اللاب)

اتعمل يوم 24-12-2026 من 3 مصادر: `~/Downloads/Downloads/+++++`، وبورد الـ TX، وبورد الـ RX.
الأصول ما اتغيّرتش: ده فولدر نسخ بس، ومفيش حاجة اتكتبت على البوردين.

## الفولدرات
| الفولدر | فيه إيه |
|---|---|
| `board/tests/` | اللي بيتحط على البورد في `/opt/jammy/root/tests`: `arq_fast.py` (البرنامج الرئيسي)، `radio.py`، `arq.py`، `rx_trigger.py`، `ow_tx_headless.py`، `ow_rx_headless.py` |
| `board/fpga/` | اللي بيتحط في `/home/xilinx/jupyter_notebooks`: `pynq_common.py`، `pynq_tx.py`، `pynq_rx.py`، `decode_rx_dma.py`، `sys_stage5.bit`، `sys_stage5.hwh` |
| `snapshots/2026-12-24/` | النسخ زي ما كانت في كل مكان (اللاب، بورد الـ TX، بورد الـ RX) + `survey.txt` + آخر logs |
| `tools/board_survey.py` | فحص قراءة بس لبورد على الـ UART |
| `checks/test_offline.py` | اختبار منطق الكود على اللاب من غير FPGA ولا USRP |

`board/` فيه **أحدث نسخة** من كل ملف:
- `arq.py` و`rx_trigger.py` ماكانوش على اللاب، واتجابوا من البورد.
- `pynq_common.py` و`pynq_rx.py` من بورد الـ RX (فيهم `reset_dma`). نسخة اللاب أقدم.

## البوردين (24-12-2026)
| | بورد الـ TX | بورد الـ RX |
|---|---|---|
| UART وقت الفحص | `/dev/ttyUSB0` | `/dev/ttyUSB1` |
| الـ USRP اللي شايفاه | 192.168.10.101 | 192.168.10.100 |
| PYNQ | Python 3.6.5، numpy 1.16 | زيها |
| jammy (chroot) | Python 3.10، GNU Radio 3.10.1.1، UHD 4.1.0.5 | زيها |

رقم الـ ttyUSB ممكن يتبدل لو الكابلات اتشالت واترجعت. اللي بيميّز البورد هو الـ USRP اللي بيرد عليها.

## الفحص
```bash
cd "/home/ahmed/Graduation Project 2/fpga_link" && python3 checks/test_offline.py
```
```bash
python3 "/home/ahmed/Graduation Project 2/fpga_link/tools/board_survey.py" /dev/ttyUSB0
```

## التشغيل: أمر واحد من اللاب
```bash
"/home/ahmed/Graduation Project 2/fpga_link/run_link.sh"
```
صورة تانية أو إعدادات تانية:
```bash
"/home/ahmed/Graduation Project 2/fpga_link/run_link.sh" "/home/ahmed/Graduation Project 2/input.png" --mcs 4
```
الأمر بيلاقي البوردين على `/dev/ttyUSB*` (بيعرف كل واحدة من الـ USRP اللي بترد عليها)، ويحدّث الملفات عليهم، ويشغّل `link.py rx` وبعده `link.py tx`، ويعرض الـ log بتاع الاتنين، ويجيب الصورة في `received/`، ويقارن الـ MD5 ويفتحها. الـ logs في `received/logs_<وقت>/`.

على البورد نفسها (PYNQ، root، من غير لاب):
```bash
cd /opt/jammy/root/tests && python3 link.py rx
```
```bash
cd /opt/jammy/root/tests && python3 link.py tx /home/xilinx/jupyter_notebooks/input.png
```

## النسخة الجديدة: `link.py` + `link_radio.py` (24-12-2026)
- **البروتوكول = `grc_arq`:** نفس الـ packets (`AD` data، `AF` feedback بالـ bitmap، transfer id، وheader `AQF1` فيه الحجم والـ MD5). الـ TX يبعت كل الـ packets مرة، الـ RX يرد بالـ bitmap، والـ TX يعيد الناقص بس. الرد بيتبعت 4 مرات (في `grc_arq` مرتين).
- **5 Msps، وsc8 على السلك:** البورد بتستقبل 65% بس على 10 Msps، و99% على 5 (قياس `bench/bench_rate.py`).
- **الاستقبال C++ بس** (USRP ← ملف في الـ RAM)، وPython بيبص على 1 من كل 8 samples علشان يلاقي بداية ونهاية الـ train.
- **فلتر الإيقاع:** بيقبل بس الـ bursts اللي بينها `--interval` بالظبط، فبيتجاهل Bluetooth والـ WiFi التاني.
- **الـ FPGA بيفك التسجيل الخام** من غير تقطيع في السوفتوير (`bench/bench_fpga.py`: ‏82/82).
- **تجهيز البورد بعد الـ boot** (IP ‏192.168.10.1، الـ chroot mounts) جوه `link.py`.

### النتايج على الهوا (2400 MHz، `input.png` ‏67,476 byte، MCS4، ‏84 packet)
| التجربة | وقت التسليم عند الـ TX (أول packet لحد آخر ACK) | Rounds | النتيجة |
|---|---|---|---|
| 10 | 1.77 s | 2 | MD5 مطابق |
| 11 | 1.68 s | 2 | MD5 مطابق |
| 12 | 1.75 s | 2 | MD5 مطابق |

### أخطاء اتصلحت في الطريق (مهمة لو حد عدّل الكود)
| المشكلة | السبب | الحل |
|---|---|---|
| آخر 19 packet في أول round بتضيع دايمًا | `send_buff_size` في عنوان الـ USRP: على N210 معناه حجم الـ buffer اللي جوه الـ USRP، فالـ flow control بيبوظ بعد 262144 sample | اتشال |
| كل الـ bursts بتطلع late (`L`) بعد round أو اتنين | `set_time_now` كان بيضيع والبورد مشغولة | الجدولة على وقت الـ USRP الحالي، وبيتقرا من جوه الـ flowgraph |
| الـ RX متأخر عن الواقع ومابيسمعش | كان بيحاول يفك كل burst في الجو | فلتر الإيقاع + حد أدنى 3 ms |
| packet واحدة متعادة ماكانتش بتتسمع | أقصر من الحد الأدنى | أي round على الأقل 6 bursts |
| clipping | RX gain 1.0 مع sc8 | RX gain 0.85 |

## النسخة الحالية: التجهيز لوحده والإرسال لوحده (`link_turbo.py`، 27-12-2026) — ✅ اتجربت على الهوا بالتشفير
```bash
cd "/home/ahmed/Graduation Project 2/fpga_link"
```
```bash
./prepare.sh ../input.png test_images/*.png test_video/clip_10s.mp4
```
```bash
./send.sh ../input.png
```
```bash
./send.sh test_images/*.png
```
```bash
./send.sh test_video/clip_10s.mp4
```
```bash
./stop.sh
```
`prepare.sh` بيعمل كل اللي ينفع يتعمل قبل الإرسال (تشفير، parity، WiFi packets، IQ). `send.sh` = الراديو بس، وينفع يتكرر على نفس التجهيز. `send.sh` من غير اسم = كل الملفات المتجهزة مرة واحدة.

| الإرسال (MCS7 + AES) | متطابق | الوقت من الأمر لحد الـ ACK (median) | أحسن / أسوأ |
|---|---|---|---|
| صورة واحدة (67,476 byte) | 20/20 | **0.181 s** | 0.169 / 0.279 |
| 8 صور في إرسال واحد (539,808 byte) | 10/10 | **1.012 s** (0.127 s للصورة، 4.27 Mbit/s) | 0.979 / 1.260 |
| فيديو 10 ثواني 640×360 (861,357 byte) | 6/6 | **1.601 s** (4.30 Mbit/s) | 1.594 / 1.871 |

**مش داخل في الوقت ده:** التجهيز (حوالي 0.8 s للصورة و12.4 s للفيديو، على البورد)، ونقل الملفات بين اللاب والبورد على الـ USB (حوالي 70 kB/s: ‏1 s للصورة و12 s للفيديو).
**الحدود:** ‏2,000,000 byte للملف الواحد (buffer الـ AES على البورد). الفيديو بيتبعت كملف وبعدين يتشغل، مش بث live.

- **رقم لكل إرسال:** بيتبعت بـ MCS0 في أول الـ train وآخره، والـ ACK بيشيل نفس الرقم. من غيره، لو نفس الصورة اتبعتت تاني والـ train كله ضاع، كان الـ RX بيرد "complete" بتاعة الإرسال اللي قبله.
- **train وصل كله تالف:** الـ RX بيقول "ابعت تاني" على طول بدل ما الـ TX يستنى نص ثانية.
- **الـ cores على الـ RX:** الراديو على core 0 والفك على core 1 (`--pin 2`). ده نزّل الـ 8 صور من 1.69 لـ 1.01 s.
- **التداخل:** 2400 MHz فيها إشارات تانية. حوالي 10% من الـ packets بتضيع في العادي والـ parity بيرجعها. لو التداخل غطى الـ train كله بيتعاد، والوقت بيوصل لحوالي 0.6–1.1 s.

الملفات: على البورد `link_turbo.py`، `turbo_radio.c` (الراديو بالـ C على UHD)، `fastops.c/.py`. على اللاب `tools/run_turbo.py`، `tools/demo.py`، `tools/make_video.py` (فيديو تجريبي)، والقياس `tools/bench_turbo.py --n 20` و`--n 10 --images 8` و`--n 6 --file test_video/clip_10s.mp4`. الفحص من غير بورد: `checks/test_turbo_offline.py`، `checks/test_demo_offline.py`.

فين بيروح الوقت: `python3 tools/time_report.py` (لازم `./stop.sh` الأول) بيشغّل التجهيز والإرسال والإيقاف الحقيقيين مع قياس كل خطوة على اللاب والبوردين، والنتيجة في `time_reports/<الوقت>/timings.txt`. السيستم نفسه ما بيتغيرش: `board/tests/link_turbo_timed.py` بيلف حوالين `link_turbo.py`. الفحص من غير بورد: `checks/test_timed_offline.py`.

### التجهيز السريع: `prepare_fast.sh`

نفس `prepare.sh` ونفس النتيجة، والإرسال والإيقاف بنفس الأوامر (`./send.sh` و`./stop.sh`). النسخة الأصلية `prepare.sh` زي ما هي وشغالة.

```bash
./prepare_fast.sh retina_images/*.png
```

مقاس على البوردين يوم 27-12: ‏10 صور جديدة 19.3 ثانية، نفس الصور بعد `stop.sh` من 10.3 لـ 11.5 ثانية، صورة واحدة جديدة 9.1، فيديو 861 kB ‏21.5. الأصلية: 73.8 ثانية لـ 10 صور.

- البوردين بيتفتحوا مع بعض من غير انتظارات ثابتة (`tools/quick_console.py`)، ولو حاجة غير متوقعة ظهرت بيرجع للطريقة القديمة لوحده.
- الصور بتتنسخ والبرنامج لسه بيفتح، والـ USRP بيتفتح أثناء تحميل الـ FPGA (`tools/run_quick.py`، `board/tests/link_turbo_quick.py`).
- الصور الجاهزة بتفضل في رامات البورد (`/dev/shm/link_cache`، بحد أقصى 150 MB) وبتتمسح لو البورد اتقفلت. لو أي ملف من السيستم أو الإعدادات اتغير بتتجهز من جديد لوحدها.
- الفحوصات: `checks/test_quick_offline.py` من غير بورد، و`checks/board_make_same.py` على البورد (الـ IQ مطابق للأصلي byte بـ byte).

### الفولدر كله مرة واحدة: `prepare_all.sh` و`send_all.sh`

```bash
./prepare_all.sh     # يجهز كل اللي في retina_images
./send_all.sh        # يبعت كل اللي في retina_images
./stop.sh            # يقفل
```

أي نوع ملف (صور، فيديو، zip، نص...). لفولدر تاني: `./prepare_all.sh /مسار/الفولدر` و`./send_all.sh /مسار/الفولدر`. ملف اتضاف أو اتغير بعد التجهيز بيتجهز لوحده وقت الإرسال، ووقته مش محسوب في وقت الإرسال.

- مابيتبعتش (وبيتكتب `NOT SENT`): ملف أكبر من 2 MB، ملف فاضي، فولدر جوه الفولدر. `SOURCES.md` والملفات المخفية بيتسابوا من غير رسالة.
- مقاس 27-12: ‏10 صور + فيديو 10 ثواني (1.51 MB) ‏2.6–3.0 ثانية في إرسال واحد؛ فولدر 2.05 MB ‏4.1–4.6 ثانية في إرسالين ورا بعض. النسخ للاب على الـ USB بعدها 20–25 ثانية، والتقرير بيظهر بعده.
- القياس للتقرير بيتوقف بعد 28 ثانية؛ الفولدر الحالي (1.68 MB) بياخد حوالي 15.
- اتصلح في نسخة الـ quick: حفظ العينات للتقرير كان بيوقف الاستقبال لحد 4.5 ثانية (دلوقتي 14–358 ms)، وconsole البورد كان بيقفل بعد 60 ثانية سكوت أثناء نسخ ملف كبير.

- إشارة ضعيفة أو بتتغير (حد بيتحرك جنب الـ antennas): `./prepare_all.sh --mcs 5`، والإرسال والإيقاف زي ما هم. للرجوع لـ MCS7: `./stop.sh` وبعدها `./prepare_all.sh`.
- `video_10s.mp4` بقى فيه صوت (MP3 ‏128 kbit/s، معمول بالكود في `tools/add_sound.py`) من غير ما الصورة تتغير: 861,357 بقى 1,025,087 byte (‏+19%). النسخة من غير صوت: `test_video/clip_10s.mp4`.

- الـ round التانية بقت تبعت الناقص بس: مجموعات من 128 packet بدل 200 و`--reserve 0.4` (parity احتياطي بيتجهز مع الباقي)، و`--fb-timeout 1.3` عشان تصليح الفيديو بياخد لحد ثانية. قبلها round تانية أعادت 1507 packet؛ في اختبار بـ parity قليل عن قصد أعادت 35.
- التقرير كامل حتى مع round تانية: العينات بتتحفظ أثناء الاستقبال (`Early` في `link_turbo_quick.py`، حوالي +0.2 ثانية على الإرسال)، والقياس `board/tests/measure_quick.py` بيطلع نفس أرقام `measure.py` بالظبط في وقت أقل.
- `no board reaches the rx USRP`: كابل الـ Ethernet أو باور الـ USRP، مش الكود.

الملفات: `tools/folder.py` فوق `tools/quick.py`.

### الـ gain لوحده: `prepare_auto.sh` (30-12-2026) — ده الأمر المفضل للعرض
```bash
./prepare_auto.sh    # يقيس الإشارة، يختار الـ RX gain، ويجهز كل اللي في retina_images بـ MCS5 (حوالي 50 ثانية)
./send_all.sh
./stop.sh
```
- السبب: يوم 30-12 الإشارة كانت أقوى بحوالي 8 dB من يوم 27 (‎-3.6 بدل ‎-11.8 dBFS)، فالـ gain الثابت القديم 0.85 عمل clipping وMCS5 فشل بعد 20 round. بـ 0.60 نفس الإرسال نجح 11/11 من أول round.
- لو الـ antennas اتحركت بعد التجهيز: `./stop.sh` وبعدها `./prepare_auto.sh`.
- قياس الإشارة لوحدها: `python3 tools/check_signal.py --mcs 1 --rx-gain 0.6` (البوردين لازم يكونوا فاضيين).
- `prepare_all.sh` زي ما هو (الـ gain فيه 0.85). الملفات: `tools/auto_gain.py`، `tools/check_signal.py`.

## 10 صور شبكية + صور قبل/أثناء/بعد + تقرير القياسات (27-12-2026)
```bash
cd "/home/ahmed/Graduation Project 2/fpga_link"
```
```bash
./prepare.sh retina_images/*.png
```
```bash
./send.sh
```
```bash
./stop.sh
```
كل `send.sh` بيعمل فولدر `results/<الوقت>/`:
| الملف | فيه إيه |
|---|---|
| `comparison.png` | كل صورة: قبل، مشفرة، بعد |
| `report.png` و`report.txt` | SNR لكل packet، والـ packets لكل صورة، والسرعات، وBER، وPER، والتشفير |
| `measured.json` | القياسات الخام |
| `before/` `encrypted/` `after/` | كل صورة لوحدها |

- الصور: `retina_images/` (صورتنا + 9 من Wikimedia Commons). المصادر والرخص في `retina_images/SOURCES.md`.
- القياس: `board/tests/measure.py` على بورد الـ RX **بعد** آخر ACK (مش داخل في وقت الإرسال)، وعلى core 1 بس. أول نسخة كانت على الـ 2 cores، وبعدها الـ USRP فقد الاتصال مرة (`link dead`).
- الـ SNR من الـ training symbols في أول كل packet. الـ BER من مقارنة الـ packets التالفة bit بـ bit بالصح. فحص القياس نفسه بإشارة معروفة: `checks/test_measure_offline.py`. اختبار تكرار على البوردين: `tools/stress.py 8 retina_images/*.png`.
- `channel BER` تقدير من الـ SNR مش قياس. أغلب الـ packets الضايعة سببها تداخل لحظي، مش ضعف الإشارة.

## العرض قدام الدكاترة: خطوتين (26-12-2026) — اتجربت على البوردين 27-12-2026
**1) قبل العرض، مرة واحدة:**
```bash
"/home/ahmed/Graduation Project 2/fpga_link/prepare.sh"
```
بيلاقي البوردين، ويفحص الـ USRP والكابل، ويحمّل التصميم (WiFi + AES)، ويختبر الـ AES، ويجهّز الملفات ويبعتها مرتين تجربة على الهوا، ويقول READY. بعدها كل حاجة بتفضل شغالة في الخلفية. `--no-aes` = من غير تشفير، بالـ bitstream القديم.

**2) قدام الدكاترة، أي عدد مرات:**
```bash
"/home/ahmed/Graduation Project 2/fpga_link/send.sh"
```
إرسال ← استقبال ← فك تشفير ← عرض (الأصل، والمشفر اللي على الهوا، والمستلم) ووقت كل خطوة. ملف تاني: حط مساره بعد الأمر.

**3) في الآخر:** `stop.sh`. الـ log في `received/demo_service.log`.

## عرض مرئي كامل: `show.sh` (الماوس والكيبورد بيتحركوا لوحدهم)
```bash
"/home/ahmed/Graduation Project 2/fpga_link/show.sh"
```
بيفتح شباك أوامر و live log، ويكتب prepare مرة و send 3 مرات و stop، ويعرض الصور. من غير options = **محاكاة** على اللاب (`checks/sim.py`: كود الإرسال الحقيقي، راديو وهمي بيضيّع 5%، أبطأ 30 مرة، والأوقات مش حقيقية). `--real` = البوردين والـ USRP (نجح 27-12-2026). ما تلمسش الماوس والكيبورد وهو شغال. التحكم نفسه في `tools/screen.py` (من غير تسطيب حاجة).

## نتايج `link_fast.py` (قبل `link_turbo.py`، الوقت شامل التجهيز) 27-12-2026
| التجربة | مطابق | من بورد لبورد (median) |
|---|---|---|
| `run_link.sh` القديم من غير تشفير (MCS4) | 1/1 | 1.79 s (من غير تجهيز الـ packets، حوالي 0.55 s) |
| الجديد + AES، ‏MCS4 | 10/10 | 2.06 s (‏1.66–2.79) |
| الجديد + AES، ‏MCS5 | 6/6 | 1.70 s (‏1.52–2.00) |
| الجديد + AES، ‏MCS7 (`prepare.sh --mcs 7`) | 6/6 | 1.57 s (‏1.38–2.16) |

AES نفسه 1.8 ms. القياس: `python3 tools/repeat_send.py 10` بعد `prepare.sh`. فحص إن ملفات الـ WiFi على البوردين زي المجرّبة: `python3 tools/check_wifi.py`.

## النسخة السريعة: `run_fast.sh` (26-12-2026) — ✅ اتجربت على البوردين على الهوا 27-12-2026
```bash
"/home/ahmed/Graduation Project 2/fpga_link/run_fast.sh"
```
أول مرة بتجهّز البوردين، وبعدها Enter = ابعت تاني، أو مسار صورة = ابعتها، أو q = خروج. `run_link.sh` القديم زي ما هو.

| كان بيضيّع الوقت | الحل | الملف |
|---|---|---|
| round تاني علشان packet أو اتنين (0.75 s) | 12% packets زيادة (erasure code): أي packets تضيع بترجع بالحساب | `fec.py` |
| الفك بيبدأ بعد ما الإرسال يخلص (0.4 s) | الفك شغال أثناء الاستقبال، كل 30 ms | `link_fast_radio.py` |
| ضرب كل sample في الـ gain على الـ ARM | نسخ مباشر + الـ shift اللي جوه الـ FPGA (`rx_intf` reg11) | `link_fast.py` |
| تحميل الـ FPGA وفتح الـ USRP كل مرة (10 s) | البرامج بتفضل شغالة على البوردين | `link_fast.py` |
| نقل الصورة على الـ UART (حوالي 8 s) | ‏921600 baud بدل 115200 | `link_console.py` |

الاختبارات (من غير بورد): `checks/test_fast_offline.py` (ضياع لحد 60%)، `checks/test_pieces_offline.py`، `checks/test_console_offline.py`، `checks/test_demo_offline.py`، `checks/test_repeat_offline.py` (prepare واحد وإرسال كذا مرة).

## التشغيل القديم (يدوي، `arq_fast.py`، لسه موجود على البوردين)
بورد الـ RX الأول:
```bash
cd /opt/jammy/root/tests && sudo python3 arq_fast.py rx --addr 192.168.10.100
```
وبعدها بورد الـ TX:
```bash
cd /opt/jammy/root/tests && sudo python3 arq_fast.py tx /home/xilinx/jupyter_notebooks/input.png --addr 192.168.10.101
```
الصورة بتتحفظ على بورد الـ RX في `/home/xilinx/jupyter_notebooks/received.png`.
