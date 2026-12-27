# grc_coding_demo — نفس لينك grc_arq بس الـ channel coding باين كبلوكات

`grc_arq` ما اتغيّرش. كل حاجة هنا نسخة جديدة.

## الـ channel coding اللي شغالين بيه
| | |
|---|---|
| النوع | Convolutional code (الـ 802.11a/g/p) + block interleaver |
| K | 7 (64 state) |
| Generators | 133 و171 (octal) |
| Mother rate | 1/2، وبالـ puncturing تبقى 2/3 أو 3/4 |
| Decoder | Viterbi، hard decision |
| الإعداد الحالي | QPSK 1/2 على 10 MS/s، يعني 6 Mbit/s، و96 coded bit في كل OFDM symbol |

## فين تشوفه في GRC: `wifi_phy_coded.grc`
**TX (الصف اللي فوق):** `WiFi Mapper` اتقسم 5 خطوات:
1. **802.11 Scrambler**: بيبني الـ DATA field (16 service + PSDU + 6 tail + pad) ويعمل scrambling.
2. **FEC Async Encoder** + **CC Encoder Definition** (`cc_enc`): الـ convolutional encoder، rate 1/2.
3. **Puncturer**: بيحوّل الـ rate لـ 2/3 أو 3/4.
4. **Interleaver**.
5. **Bits to Subcarriers** ثم **PDU to Tagged Stream**: بيرجّعوا نفس الخرج بتاع الـ Mapper بالظبط.

**RX (الصف اللي تحت):** `WiFi Decode MAC` اتقسم 5 خطوات:
1. **Collect Frame Symbols**.
2. **Deinterleaver**.
3. **Depuncturer**: بيحط erasures مكان الـ bits اللي اتشالت.
4. **FEC Async Decoder** + **CC Decoder Definition** (`cc_dec`): ده الـ **Viterbi decoder**.
5. **Descrambler + FCS check**.

كود كل بلوك Python موجود لوحده في `blocks/`، وفيه شرح الخطوة ورقم الجزء في الستاندرد.

## التشغيل
- **أول مرة:** في GRC افتح `wifi_phy_coded.grc` ودوس **Generate (F5)**، وبعدها **View → Reload Blocks**. اتعمل الأمر ده مرة يوم 9 ديسمبر، فلازم تعيده بس لو غيّرت الملف.
- **لاب الـ RX:** افتح `arq_rx_coded.grc` بدل `grc_arq/arq_rx.grc`. الـ report بعد كل صورة فيه قسم **CHANNEL CODING** بالأرقام الحقيقية للـ transfer ده. النتايج بتتحفظ في `received/` هنا.
- **لاب الـ TX:** ممكن يفضل على `grc_arq/arq_tx.grc` الأصلي، لأن الـ samples متطابقة بالظبط (شوف الاختبار تحت). ولو عايز الـ TX كمان يبان: `arq_tx_coded.grc`، بس لازم الـ hier block يتعمله Generate على اللاب ده الأول.

## الاختبار (9 ديسمبر 2026)
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/grc_coding_demo" && python3 test_coding.py
```
- **الـ TX:** الأصلي والجديد طلّعوا نفس الـ samples بالظبط في الـ 8 encodings.
- **الـ RX:** الجديد فك كل الـ frames اللي الأصلي فكها، على 4 encodings ومع noise وCFO.
- الـ CC encoder بتاع GNU Radio (polys `[109,79]`، `TRUNCATED`) متطابق بالـ bit مع encoder 802.11 (`0155`/`0117` في `utils.cc`).

لإعادة بناء الملفات من `grc_arq`:
```bash
cd "/home/ahmed/Graduation Project 2/wifi_examples/grc_coding_demo" && python3 build_coding_demo.py
```

ملاحظة: الـ "channel BER" في الـ report **محسوب من الـ SNR، مش متقاس**.
