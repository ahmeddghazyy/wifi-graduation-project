# wifi_aes_combined — الـ WiFi والتشفير في bitstream واحد (ZC702، Vivado 2022.2)

المشروعين الأصليين (`fpga_link` و`AES_Military_Demo_New`) ما اتعدّلوش: الفولدر ده بيقرا منهم بس.

## النتايج (26-12-2026)
| | WiFi لوحده (`sys_stage5`) | WiFi + AES كبير (`wifi_aes`) | WiFi + AES صغير (`wifi_aes_small`) |
|---|---|---|---|
| LUT (من 53,200) | 36,978 (69.5%) | 47,700 (89.7%) | **40,855 (76.8%)** |
| Slices | — | 13,299 من 13,300 | 13,048 (98%) |
| BRAM (من 140) | 112.5 | 116 | 120.5 |
| DSP (من 220) | 134 | 138 | 138 |
| WNS | +0.065 ns (رقم مدحت للـ wifi_block) | +0.007 ns | **+0.085 ns** |
| سرعة الـ AES core | — | 1600 MB/s | 145 MB/s |

**27-12-2026: ‏`wifi_aes_small` اتجرب على ZC702 حقيقية (`board/run_test.py`: ‏PASS) وشغال على الهوا بين البوردين.**

## اللي جوه
- الـ WiFi: ‏`wifi_block` بتاع مدحت (`medhat_src/`، branch ‏medhat-work، ‏25-12-2026). هو معمول لـ Vivado 2025.1، فالـ IPs هنا هي نفس الـ IPs متعبية بـ 2022.2 من `~/openwifi-hw`، ومعاها تعديلات مدحت في `side_ch_control.v` و`tx_intf.v` (التفاصيل في `prepare.sh`).
- الـ AES: ‏Phase 1 بس (AES-128-CTR: بيخفي الصورة ومابيكشفش التعديل فيها)، ومعاه DMA خاص بيه على HP1. من غير SmartConnect (كان لوحده 9,400 LUT).
- العناوين هي نفس عناوين التصميمين الأصليين، فسكربتات البورد بتشتغل من غير تعديل.
- `rtl/aes_iter.v` + `rtl/aes_axi_stream.v`: ‏AES صغير، round واحدة في الـ clock، ‏1,597 LUT بدل 8,709. نفس الـ registers ونفس النتيجة (الـ testbench الأصلي: ‏`checks/aes_small/run.sh`، ‏TOTAL ERRORS = 0).

## الأوامر
| الأمر | بيعمل إيه |
|---|---|
| `./build.sh wifi_aes_small aes=small` | بناء النسخة الصغيرة (حوالي 35 دقيقة) |
| `./build.sh wifi_aes` | بناء النسخة الكبيرة |
| `checks/aes_small/run.sh` | اختبار الـ AES الصغير بالـ simulation |
| `python3 board/run_test.py wifi_aes_small` | ينسخ التصميم على بورد واحدة ويختبره (من غير USRP ومن غير إرسال) |

⚠️ ماتشغلش بناءين مع بعض، ولا بناء مع simulation كبيرة: يوم 26-12 الرامات خلصت واللاب عمل restart. `build.sh` بقى محدود بـ 8 GB.

اتفحص كمان: الـ register الزيادة على `rot_lut` port B في نسخة مدحت مالهاش أي تأثير على الاستقبال (`checks/rot_lut/`).
