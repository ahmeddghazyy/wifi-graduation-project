# برومبت: مشروع WiFi على USRP N210 (من أول الشات لحد نقل صورة بنجاح)

> انسخ كل اللي تحت ده والصقه في أول شات جديد.

---

أنا أحمد، طالب مصري، ولسه مبتدئ في GNU Radio. مشروع التخرج بتاعي WiFi TX/RX link على GNU Radio بـ **2 USRP N210**، وعلى لابتوبين. الهدف النهائي **IEEE 802.11ah (HaLow)**. عايزك تكمل معايا من النقطة اللي وقفنا عندها في شات قبل كده.

## طريقة الشغل معايا
- كلمني **بالعامية المصرية**، خطوة بخطوة ومع الشرح، والمصطلحات التقنية تفضل بالإنجليزي.
- لو مش متأكد من حاجة قول "مش متأكد"، وما تفترضش.
- الأوامر لازم تكون **جاهزة للنسخ وبالمسارات الحقيقية**. ما تحطش أي placeholder زي `<path>` أو `BOARD_IP`، لأني نسخت placeholder بالحرف قبل كده واتنفّذ غلط.
- الأوامر اللي بتعتمد على بعض اربطها بـ `&&`.
- الأوامر الجديدة بفتحلها terminal جديد (Ctrl+Alt+T)، لأن terminal الـ GRC بيبقى مشغول.
- بفتح GRC بالأمر `cd ~ && gnuradio-companion`.
- **اسألني قبل** أي `sudo` أو مسح ملفات أو تغيير في النظام. وما تطلبش مني أمسح حاجة قبل ما الـ diagnostic يأكد إن ده لازم.

---

## 1) تفاصيل الـ USRP (كلها متأكد منها بـ uhd_find_devices وuhd_usrp_probe والقياس)

### الجهازين
| | USRP بتاع الـ RX | USRP بتاع الـ TX |
|---|---|---|
| الموديل | Ettus **USRP N210 rev 4** (`mboard: N210r4`) | Ettus **USRP N210 rev 4** |
| Serial | **32148CF** | **32148DC** |
| IP | **192.168.10.100** | **192.168.10.101** |
| UHD type | `usrp2` | `usrp2` |
| Firmware / FPGA | FW **12.4** / FPGA **11.1** | FW **12.4** / FPGA **11.1** |
| Daughterboard | **UBX-40 v2** | **UBX-40 v2** |
| متوصل بلاب | لاب أحمد (ROG) | لاب [teammate] (Latitude 7400) |

### مواصفات الـ UBX-40 v2 (على N210)
- **مدى التردد:** من 10 MHz لـ 6000 MHz، يعني بيغطي 5.89 GHz، وكمان نطاق 802.11ah اللي تحت 1 GHz.
- **عرض النطاق التناظري:** 40 MHz. بس الـ N210 نفسه أقصاه حوالي 25 MS/s على Gigabit Ethernet. إحنا شغالين بـ 10 MS/s.
- **RX gain range:** من 0 لـ **38 dB**، بخطوة 0.05. ده اللي UHD رجّعه فعلاً، ومثال عليه إن normalized 0.8 = 30.4 dB.
- **TX gain range:** من 0 لـ **31.5 dB**. مثال: `tx_gain` 0.9 تقريباً 28 dB.
- **منافذ الهوائي:**
  - RX: `TX/RX` و`RX2` و`CAL`
  - TX: `TX/RX` و`CAL`
- **Clock source:** internal. مفيش GPSDO ومفيش PPS.

### الهوائيات
- الهوائي متركب على **TX/RX (RF1)** في الجهازين، و**RX2 فاضي**. اتأكدت من ده بالقياس عند 2.437 GHz: على TX/RX ظهرت إشارات WiFi لحد −25 dBFS، وعلى RX2 مفيش غير noise.
- لازم **Antenna = TX/RX** في الـ Source وفي الـ Sink. لو اخترت RX2 مفيش استقبال.
- المسافة بين الهوائيين حالياً حوالي **1 متر**.

### التوصيل بالشبكة
| | لاب الـ RX (أحمد) | لاب الـ TX ([teammate]) |
|---|---|---|
| الجهاز | ASUS ROG Zephyrus G15 GA503RM | Dell Latitude 7400 (user `[teammate]-hussien`) |
| كارت الشبكة | منفذ Ethernet داخلي **`eno1`** | **USB3 → Gigabit adapter** اسمه `enx6c1ff759e281`، بيشتغل 1000 Mb/s |
| IP اللاب | **192.168.10.1/24**، Static (IPv4 Manual) | **192.168.10.1/24**، Static |
| الـ USRP | 192.168.10.100 | 192.168.10.101 |

- ما استخدمناش 192.168.10.2، لأنه الـ IP الافتراضي بتاع أجهزة USRP.
- قبل كده كان الجهازين متوصلين ببعض بـ **MIMO cable** وعلى لاب واحد. **شيلنا الكابل**، ودلوقتي كل USRP على لاب لوحده.
- **الـ Buffers:** `net.core.rmem_max=50000000` و`net.core.wmem_max=2500000`. متحطوطين بشكل دايم في `/etc/sysctl.d/99-usrp.conf`.

### أوامر الفحص السريع (على لاب الـ RX)
```bash
ip addr show eno1 | grep "inet "
```
```bash
sysctl net.core.rmem_max net.core.wmem_max
```
```bash
uhd_find_devices --args "addr=192.168.10.100"
```
```bash
uhd_usrp_probe --args "addr=192.168.10.100"
```
أول أمر لازم يطلّع `192.168.10.1/24`. وعلى لاب الـ TX نفس الأوامر، بس بـ `addr=192.168.10.101`.

### دروس اتعلمناها على الـ USRP
- **Sync = PC Clock** (أو No Sync) في كل بلوكات UHD. لو اخترت أي حاجة فيها PPS بيطلع `RuntimeError: Board 0 may not be getting a PPS signal`.
- **Device Address لازم يتكتب صريح**، زي `addr=192.168.10.100`. لو سبته فاضي ممكن يمسك الجهاز الغلط.
- **RX gain ولازم يبقى حوالي 0.8 على 1 م.** عند 5.89 GHz الـ noise floor ثابت حوالي −75 dBFS من normalized gain 0 لحد 0.6، يعني الـ ADC noise هو اللي متحكم. فالانتقال من 0.3 لـ 0.8 بيزوّد الـ SNR حوالي **16 dB**. قيمة 0.3 كانت مناسبة بس لما كانوا على بعد 10 سم.
- **على 10 سم** الـ gain العالي كان بيعمل **saturation**. أحسن قيم ساعتها كانت `tx_gain` 0.1–0.2 وRX 0.3.
- **رسايل `U` (underflow) على الـ TX** وقفت لما شغّلنا Power profile = Performance وركّبنا الشاحن. السبب مش متأكد منه 100%.
- **CFO** بين الجهازين حوالي +3 kHz، والـ receiver بيصلحه لوحده من الـ preamble.
- **Free-space loss** عند 5.89 GHz: 27.8 dB على 10 سم، و47.8 dB على 1 م.

---

## 2) السوفتوير
- **على لاب الـ RX:** Ubuntu 24.04.5، وPython 3.12.3، و**GNU Radio 3.10.9.2**، و**UHD 4.6.0** (`UHD_4.6.0.0+ds1-5.1ubuntu0.24.04.1`). الجهاز غالباً اتعمله ترقية من 22.04، فيه بواقي 3.10.1.
- **gr-ieee802-11** فرع **maint-3.10** (bastibl) في `~/Downloads/Downloads/Graduation Project/gr-ieee802-11-maint-3.10`.
- **gr-foo** فرع maint-3.10 في `~/gr-foo`.
  - اتعادت بنايتها لأن ملف قديم `libgnuradio-foo.so.4c2a471b` (مبني على 3.10.1) كان بيطلّع `ImportError: libgnuradio-analog.so.3.10.1`. اتمسح.
  - الملفات في `/usr/local/lib/x86_64-linux-gnu/`.
- **تحقق سريع:** `python3 -c "import foo, ieee802_11; print('OK')"`
- **wifi_phy_hier:** بيتولّد بـ F5 على `wifi_phy_hier.grc`، وبعدها Reload Blocks. الملفات بتتكتب في `~/.grc_gnuradio/`.
- **مشاريع 802.11ah اللي لقيناها (لسه ما اشتغلناش عليها):**
  - `gr-halow-main`: فيه RX/scan بس، ومحتاج نسخة معدّلة من gr-ieee802-11.
  - `~/GNUradio-802.11ah` (dverhaert): فيه PHY بس، ومكتوب على GR 3.7 / Python 2، ومحتاج يتحوّل لـ 3.10.
- **الخطة:** نتعلم على 802.11a/g/p، وبعدين نحوّل dverhaert لـ 3.10، وبعدين 802.11ah.

## 3) المسار وملفات المشروع
كل حاجة في **`/home/ahmed/Graduation Project 2/wifi_examples/`** (اتنقلت من `~/wifi_examples`):
- فلوجرافات GRC:
  - `wifi_rx.grc` و`wifi_tx.grc` و`wifi_loopback.grc` و`wifi_transceiver.grc` و`wifi_phy_hier.grc`، ومعاهم ملفات الـ `.py`.
  - `wifi_transceiver` من غير address، وما شغلتهوش.
- **`image_rx/image_rx.py`:** receiver headless بالـ Python، بيستقبل الصورة ويبنيها من جديد ويقيس دقتها.
  - النسخة الاحتياطية: `image_rx.py.bak-20261117`.
  - النتايج بتتحفظ في `image_rx/run_<تاريخ>_<وقت>/`، والجري الناجح الأصلي هو `run_20261103_120452`.
- **`diag/rf_probe.py`:** raw capture بيطلّع الـ noise floor وطول الـ bursts والـ SNR والـ CFO.
- **`diag/wifi_rx_monitor.py`:** receiver headless بيعدّ الفريمات في كل مرحلة (detected → long sync → SIGNAL ok → CRC ok).
- **`tx_laptop/`:** نسخة `wifi_tx.grc` و`wifi_phy_hier.grc` بتاعة لاب الـ TX.
- **التقارير:**
  - `WiFi_Link_Detailed_Report_2026-11-02.docx/.pdf`
  - `WiFi_Link_Troubleshooting_2026-11-02.docx/.pdf`
  - `errors_report_2026-11-02.docx`
  - `WiFi_Image_Transfer_Presentation_Guide.docx/.pdf`: دليل العرض للدكاترة، 9 صفحات، متقسم على جزئين: TX لصاحبي وRX ليا، وفيه أسئلة متوقعة.

## 4) إعدادات اللينك الحالية
- **802.11p:** **5.89 GHz** (channel 178)، وعرض القناة 10 MHz، و`samp_rate` = **10 MS/s**، والـ encoding **BPSK 1/2**.
- **OFDM:** FFT بـ 64 نقطة، 48 data و4 pilots، و16-sample CP، والـ OFDM symbol مدته 8 µs.
- **سلسلة الـ TX:**
  - مصدر payload → `WiFi MAC` (src 23:23:23:23:23:23، dst 42:42:42:42:42:42، bssid ff:ff:ff:ff:ff:ff)
  - → `wifi_phy_hier` → `Multiply Const 0.6` → `Packet Pad2` (100 قبل و1000 بعد)
  - → `USRP Sink` (tag `packet_len`، Antenna TX/RX، `tx_gain` **0.9**)
  - ملحوظة: 3.45% من العينات بتتعدى 1.0 لما الـ scale = 0.6، فممكن نجرب 0.3–0.4.
- **سلسلة الـ RX:**
  - `USRP Source` (addr .100، Antenna TX/RX، gain **0.8**) → frame detector
  - → `Sync Short` (threshold 0.56) → `Sync Long` → `Stream to Vector 64` → `FFT 64`
  - → `Frame Equalizer` (LS/LMS/Comb/STA) → `Decode MAC` (CRC-32)
- **طريقة التشغيل:** RX الأول، وبعدين TX.
  - المؤشر الحقيقي للنجاح هو الـ Console (`new mac frame` و`fer`) والـ Constellation.
  - الـ Time Sink مش مؤشر كويس.
  - عشان تشوف الـ SNR: حط Message Debug على `out` بتاع Decode MAC.

## 5) النتايج اللي وصلنالها
1. **Loopback:** شغال، SNR حوالي 15 dB، و`fer: 0`.
2. **على الهوا، 10 سم، والجهازين على لاب واحد:** `pdu_length` 50، وRX gain 0.3، و`tx_gain` منخفض. وصل 185 باكت، ولما رفعنا الـ gain حصل saturation.
3. **على الهوا، 1 م، كل جهاز على لاب (2 نوفمبر):**
   - في الأول الاستقبال كان 0–15% بس، بسبب RX gain 0.3 والهوائي على RX2.
   - بعد الإصلاح وصل **145/152 فريم (95%)**، والـ SNR median **17.2 dB**.
   - الـ 7 فريمات اللي ضاعت عدّت الـ SIGNAL بس فشلت في الـ CRC. سببها لسه ما اتعرفش.
4. **نقل صورة (3 نوفمبر):**
   - الصورة `~/Downloads/input.png`: صورة retina بحجم 224×224، PNG، **67,476 بايت**، والـ MD5 بتاعها `56c46dbae27c8f040a9cbebb2abe1787`.
   - الـ TX بيقسمها **132 chunk**: 131 × 512 + 404. وكل chunk قبله **header من 4 بايت**: `[chunk idx u16 BE][total u16 BE = 132]`.
   - بيبعت حوالي 20 فريم في الثانية، والصورة بتتكرر 5 مرات (660 فريم).
   - **النتيجة: 660/660**، والملف **متطابق 100%** (نفس الـ MD5)، و100% من الـ pixels صح، والـ SNR median **20.1 dB** وأقل قيمة 14.6 dB.
   - الملف اتحفظ في `image_rx/run_20261103_120452/received.png`.
   - في الأول الصورة كانت متطابقة بنسبة 1% بس، لأن السكريبت ما كانش عامل حساب الـ header. اتصلح بـ `rebuild_indexed`.

### تشغيل receiver الصورة
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/image_rx" && python3 image_rx.py --addr 192.168.10.100 --freq 5.89e9 --rate 10e6 --gain 0.8 --ant TX/RX --stop-when-complete
```
- اختيارات تانية:
  - `--secs`
  - `--ref ~/Downloads/input.png`
  - `--rebuild <run folder>`: يبني الصورة تاني offline من `frames.npz`.
  - `--input-file`
  - `--equalizers LS,LMS,COMB,STA`
- الافتراضي: Equalizer **LS** والـ RX gain 0.8.
- النتايج بتتحفظ جنب السكريبت في `run_*`: `received.png` و`report.txt` و`frames.npz`.

## 6) تحذيرات عادية (تجاهلها)
- `QSocketNotifier`
- `print_pdu port is deprecated` (استخدم `print` بدلها)
- `fft::import_wisdom`
- تحذيرات CMake (`CMP0148`، Doxygen)
- `vocoder_codec2`
- `asynchronous message buffer overflowing` (طلعت مرة واحدة)
- في `wifi_tx` فيه بلوك `Missing Block (osmosdr_sink)`. اعمله Disable لو عمل مشكلة.

## 7) الحاجات اللي لسه مفتوحة
- سبب الـ ~5% CRC failures على 1 م.
- تجربة `lo_offset` (مثلاً 6M) عشان نبعد الـ DC leakage.
- تجربة scale أقل من 0.6 على الـ TX عشان الـ clipping.
- الاتصال في الاتجاهين بـ `wifi_transceiver` (محتاج addresses صريحة).
- بعد كده نتحوّل لـ 802.11ah: نحوّل مشروع dverhaert لـ GR 3.10، والـ UBX بيغطي نطاق 900 MHz.
