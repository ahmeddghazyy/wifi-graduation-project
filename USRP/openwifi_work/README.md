# openwifi_work — نسخة الشغل (مش الأصل)

- **الأصل السليم:** `~/openwifi-hw`، وده symlink لـ `/home/ahmed/Graduation Project 2/openwifi-hw`.
  - فيه الـ build الكامل للبورد: `system_top.bit` و`system_top.xsa`، والـ timing فيه مقفول (WNS = +0.034 ns).
  - **مش بنعدّل فيه أي حاجة.** بنقرا منه بس.
- **نسخة الشغل:** `~/openwifi_work`، وده symlink لـ `/home/ahmed/Graduation Project 2/openwifi_work`.
  - أي تعديل، حتى لو بسيط، بيتعمل هنا وبيتحفظ في script.
  - بنستخدم دايماً `~/openwifi_work`، لأن Vivado وxsim بيبوظوا لو المسار فيه مسافات.
- `ip/COPIED_FROM.txt` مكتوب فيه الـ commit اللي النسخة اتاخدت منه.

## الفولدرات
| الفولدر | فيه إيه |
|---|---|
| `ip/openofdm_tx/` | نسخة من الـ TX IP (المصدر + test vectors) |
| `ip/openofdm_rx/` | نسخة من الـ RX IP. الـ Vivado project بيتعمل جوه `ip/openofdm_rx/openofdm_rx/` |
| `scripts/` | كل خطوة ليها script بتشتغل لوحدها |
| `results/` | النتايج: `tx/` و`rx/` و`loopback/` و`run_all.log` |

## التشغيل (افتح terminal جديد بـ Ctrl+Alt+T)
كل الأوامر دي جاهزة للنسخ زي ما هي.

اعمل كل حاجة من الأول، وبتاخد حوالي 10 دقايق أول مرة:
```bash
cd ~/openwifi_work/scripts && ./run_all.sh
```

أو اعمل كل خطوة لوحدها:
```bash
cd ~/openwifi_work/scripts && ./02_rx_project.sh
```
```bash
cd ~/openwifi_work/scripts && ./01_tx_sim.sh
```
```bash
cd ~/openwifi_work/scripts && ./03_rx_sim.sh ~/openwifi_work/ip/openofdm_rx/testing_inputs/simulated/ht_mcs7_gi1_aggr0_len14_pre100_post200_openwifi.txt repo_ht_mcs7_len14
```
```bash
cd ~/openwifi_work/scripts && ./04_loopback.sh
```
```bash
cd ~/openwifi_work/scripts && ./05_show_waves.sh loopback_tx_intf
```
```bash
cd ~/openwifi_work/scripts && ./02_rx_project.sh gui
```
- `02_rx_project.sh`: بيعمل الـ RX Vivado project ويعمل compile للـ simulation مرة واحدة. لازم يتعمل الأول.
- `01_tx_sim.sh`: بيشغّل الـ TX simulation على التلات vectors.
- `03_rx_sim.sh`: بيشغّل الـ RX على أي ملف IQ.
- `04_loopback.sh`: بيدّي خرج الـ TX للـ RX ويتأكد من الـ FCS.
- `05_show_waves.sh`: بيفتح waveform أي نتيجة من `results/rx/`.
- `02_rx_project.sh gui`: بيفتح الـ RX project في Vivado GUI، ويشغّل الـ simulation ومعاها الـ waveform.

## كل الإصلاحات اللي اتعملت (وموجودة جوه الـ scripts)
| المشكلة | الحل | مكانه |
|---|---|---|
| `dot11_tx.v:124` بيستخدم `bits_enc_fifo_iready` قبل ما يتعرّف | `xvlog --relax` و`xelab --relax` | `01_tx_sim.sh` |
| الـ TX testbench بيعمل dump لـ VCD حجمه أكتر من 20 GB | نسخة `tb_novcd.v` من غير `$dumpfile`/`$dumpvars` | `01_tx_sim.sh` |
| الـ TX testbench فيه مسار نسبي للـ vector، ومكتوب جوه الكود | macro اسمه `TV` بيتحدد بـ `-d` | `01_tx_sim.sh` |
| ملف IQ بتاعنا من غير header، فبيطلع `Fc_in_MHz = X` والـ decoding بيبوظ | أول سطر في الملف: `0 0 0 0 0 0 0 5220 1` | `env.sh` و`tx_to_rx_iq.sh` |
| فيه vectors في الـ repo نفسه من غير header (زي `ht_mcs0_gi1_...`)، فبتفشل | `03_rx_sim.sh` بيعمل نسخة من الملف ويحط فيها الـ header لوحده. الملف الأصلي ما بيتغيّرش | `03_rx_sim.sh` |
| المسار الحقيقي فيه مسافات، و`readlink -f` كان بيحوّل الـ symlink ليه فالـ scripts بتقف | كل الـ scripts بتستخدم `/home/ahmed/openwifi_work/scripts/env.sh` صريح | كل الـ scripts |
| تغيير الـ `SAMPLE_FILE` كان بيعدّل `openofdm_rx_pre_def.v` | بيرجع لأصله تلقائي (trap) | `03_rx_sim.sh` |
| المسار فيه مسافات | symlinks اسمهم `~/openwifi-hw` و`~/openwifi_work` | `env.sh` |
| Viterbi IP محتاج license | Hardware Evaluation license في `~/.Xilinx/Xilinx.lic`، صالحة لحد 17-03-2027 | — |

## النتايج اللي اتأكدنا منها (22-11-2026)
`run_all.sh` عدّى كله من الأول (ALL PASS) في حوالي 5 دقايق، والـ RX project كان معمول قبلها. الـ log في `results/run_all.log`.
- **الـ RX على vector الـ repo** (HT MCS7، ‏14 byte): الـ FCS سليم.
- **الـ RX على vector الـ repo** (HT MCS0 SGI، ‏14 byte): الـ FCS سليم.
- **الـ TX:** 3024 و1008 و18864 sample، ومطابقين للحسبة.
- **loopback TX→RX، HT MCS0 SGI ‏100 B:** الـ FCS سليم، و109 byte (3 L-SIG + 6 HT-SIG + 100 data).
- **loopback TX→RX، HT MCS7 SGI ‏100 B:** الـ FCS سليم.

## GNU Radio + USRP (فولدر `gnuradio/`)
| الملف | بيعمل إيه |
|---|---|
| `iq_txt_to_cfile.py` | بيحوّل خرج الـ TX (`dot11_tx.txt`) لملف `.cfile` بيتبعت بـ GNU Radio |
| `cfile_to_rx_iq.py` | بيقطّع الـ packets من الـ capture، وكل packet بتطلع في ملف جاهز لـ `03_rx_sim.sh` |
| `fake_air.py` | بيعمل simulation للهوا: CFO وnoise، من غير USRP |
| `usrp_rx_to_file.grc` | لاب أحمد، USRP ‏192.168.10.100: بيسجّل في `results/air/capture.cfile` |
| `verilog_tx_to_usrp.grc` | لاب ملك، USRP ‏192.168.10.101: بيبعت `tx.cfile` على طول (repeat) |
| `channel_scan.sh` | scan للـ channels بـ `rf_probe.py` القديم، علشان نختار أهدى channel |

جرّب السلسلة كلها من غير USRP، بـ SNR قيمته 25 dB:
```bash
cd ~/openwifi_work/scripts && ./06_offline_chain.sh 25
```
النتيجة (22-11-2026): الـ packetين عدّوا (MCS0 SGI وMCS7) والـ FCS سليم، والـ CFO كان 3 kHz.

## نقل الصورة (Verilog TX ← قناة ← Verilog RX)

الصورة: `/home/ahmed/Graduation Project 2/input.png` (67,476 byte، ‏132 packet، ‏512 byte في كل packet).

| الملف | بيعمل إيه |
|---|---|
| `image/image_to_mem.py` | بيقسّم الصورة، وكل جزء بيبقى ملف `.mem` للـ TX (L-SIG + HT-SIG + MAC header + رقم الجزء + data). فيه `--selftest` بيقارن بـ vectors الـ repo |
| `tb/dot11_tx_multi_tb.sv` | testbench بيبعت كل الـ packets في simulation واحدة. بيتقارن كل مرة بالـ testbench الأصلي |
| `image/rx_to_image.py` | بيجمّع الـ bytes من الـ RX، ويراجع الـ CRC مرة تانية بـ Python، ويرجّع الصورة ويقارن الـ MD5 |
| `scripts/08_image_tx.sh` | الصورة ← `.mem` ← الـ TX simulation ← `tx.cfile` |
| `scripts/09_rx_batch.sh` | بيشغّل الـ RX على فولدر packets، ‏8 simulations مع بعض ومن غير waveforms |
| `scripts/10_image_offline.sh` | كل اللي فوق مع قناة simulation، وفي الآخر MD5 |

اختبار سريع بأول 6 packets (حوالي 3 دقايق أول مرة):
```bash
cd ~/openwifi_work/scripts && ./10_image_offline.sh 4 25 6
```
الصورة كاملة، MCS 4 وSNR ‏25 dB:
```bash
cd ~/openwifi_work/scripts && ./10_image_offline.sh 4 25
```

### ملاحظات مهمة
- الـ TX هو اللي بيحسب الـ FCS (`dot11_tx.v:326`)، فملف الـ `.mem` مفيهوش آخر 4 bytes.
- `rot_after_fft.v:39` فيه `Fs = 20000000` ثابتة، فالشغل لازم 20 MS/s. ‏10 MS/s لسه مااتجربش.
- `Fc_in_MHz` input في `openofdm_rx.v:33`. الرقم 5220 في الـ header بتاع ملفات الـ IQ، ولو غيّرنا التردد نغيّره في `scripts/env.sh` و`gnuradio/cfile_to_rx_iq.py`.
- القناة في `fake_air.py` هي attenuation وCFO وAWGN بس: مفيهاش multipath ولا sampling clock offset.

### SD image بتاعة openwifi
نزلت كاملة واتفحصت بـ `xz -t`. ‏(بعد فك الضغط 14.8 GiB، فمحتاجة كارت 16 GB أو أكتر).
```bash
cd ~/openwifi_work/scripts && ./07_download_sd_image.sh
```

### نتيجة الصورة الكاملة (23-11-2026)
MCS 4 (16-QAM 3/4، long GI)، ‏SNR 25 dB، ‏CFO 3 kHz، قناة simulation: ‏132/132 packet، ‏PER = 0%، ‏67476/67476 byte.
الـ MD5 متطابق: `56c46dbae27c8f040a9cbebb2abe1787`. الوقت 32 دقيقة. النتيجة في `results/image_mcs4_snr25/`.

## الجزء بتاع GNU Radio اللي بيقوم مقام كارت الـ RF (8-12-2026)
كارت الـ AD9361 (FMCOMMS2) مش موجود، فالـ USRP هيعمل شغله. الكود في `gnuradio/build_ow_grc.py`، وبيعمل التلات flowgraphs دول من نفس الكود:
| الملف | بيعمل إيه |
|---|---|
| `ow_tx.grc` | لاب الـ TX، USRP ‏`192.168.10.101`: خرج الـ openofdm_tx ← USRP. كل packet بتطلع burst لوحدها |
| `ow_rx.grc` | لاب الـ RX، USRP ‏`192.168.10.100`: USRP ← ملف لكل packet بفورمات دخل الـ openofdm_rx في `results/air/<التاريخ_الوقت>/` |
| `ow_loop_sim.grc` | نفس البلوكين بالظبط، وبينهم قناة simulation بدل الـ USRP (للاختبار) |

المواصفات بتاعة openwifi نفسها (متأكد منها من الـ Verilog):
- 20 MS/s، وI وQ أرقام signed int16 (`openofdm_tx` ‏`result_i/q`، و`openofdm_rx` ‏`sample_in`).
- `Fc_in_MHz` لازم يساوي التردد الحقيقي، وبيتكتب في أول سطر من كل ملف. لو غيّرت `fc_mhz` في GRC، غيّر كمان `RX_IQ_HEADER` في `env.sh`.
- الـ TX: الرقم العشري = int16 / 32768 × `tx_scale` (القيمة الأساسية 2.0، فأعلى قيمة بتبقى حوالي 0.76).
- الـ RX: كل packet بيتظبط مستواها لحد RMS = 3500، زي vectors بتاعة openwifi.
- الـ TX بيطفي بين الـ packets (burst لكل packet)، زي ما الـ `spi_module` في الـ xpu بيطفي الـ TX LO بتاع الـ AD9361.
- القناة في الـ simulation فيها CFO وSFO مربوطين ببعض (SFO = CFO / التردد، لأن كل USRP ليه clock واحد)، وفيها AWGN.

الاختبار من غير USRP: Verilog TX ← GNU Radio ← Verilog RX ← FCS والـ MD5:
```bash
cd ~/openwifi_work/scripts && ./11_gnuradio_sim.sh 25 3000 6
```
الصورة كاملة:
```bash
cd ~/openwifi_work/scripts && ./11_gnuradio_sim.sh 25 20000
```
النتيجة (8-12-2026): 6 من 6 packets عدّوا والـ FCS سليم (SNR ‏25، ‏CFO ‏3 kHz). وبعد ما شيلت الـ CFO، الخرج طابق الأصل وطلع SNR ‏25.0 dB بالظبط.
- الصورة كاملة عن طريق GNU Radio (8-12-2026)، ‏SNR ‏25 dB و**CFO ‏20 kHz** (قريب من أسوأ فرق بين جهازين N210): وصل 132 من 132 packet، والـ FCS سليم، و**الـ MD5 متطابق** (`56c46dba…`). الـ simulation خدت 28 دقيقة، والنتيجة في `results/gnuradio_sim_snr25_cfo20000/`.
- لسه ما اتجربش: الـ USRP على 20 MS/s، وعلى الهوا.

## الترانسميتر على الـ FPGA من غير كارت الـ RF (overlay لـ PYNQ) — 8-12-2026
تصميم openwifi الكامل محتاج كارت الـ AD9361 علشان الـ clock: الـ `clk_wiz_0` (‏100 MHz لكل الـ IPs) والـ `adc_clk` جايين من `axi_ad9361/l_clk`. فبدل ما نعدّل openwifi كله، حطينا **`openofdm_tx` نفسه من غير أي تعديل** في تصميم صغير بيتحمّل كـ overlay على PYNQ، اللي شغال أصلاً على البورد:
- الـ clock ‏100 MHz من الـ ARM (FCLK0)، وده نفس الـ clock اللي `openofdm_tx` شغال بيه في openwifi.
- Python على البورد بيكتب الـ packet في الذاكرة (نفس فورمات `.mem`)، ويدّي start، ويقرا الـ IQ من ذاكرة تانية. مفيش DMA ولا driver.
- الـ scrambler بيبدأ بـ `0x7F`، وفيه reset قصير قبل كل packet زي الـ testbench. السبب إن `dot11_tx.v:501` بياخد الـ seed بتاع الـ pilots وقت الـ reset بس.

| الملف | بيعمل إيه |
|---|---|
| `fpga_tx/ow_tx_core.v` | ‏`openofdm_tx` + ذاكرة الـ packet (‏1024×64) + ذاكرة الـ IQ (‏32768 sample) + start/status |
| `fpga_tx/tb_ow_tx_core.sv` | بيشغّل الـ core بنفس طريقة برنامج البورد |
| `fpga_tx/build.tcl` | الـ block design والـ bitstream: `results/fpga_tx_build/ow_tx.bit` + `.hwh` |
| `fpga_tx/board/ow_tx_fpga.py` | على البورد (PYNQ، Python 3.6): ملف ← packets ← FPGA ← `iq.bin` |
| `fpga_tx/board_run.py` | على اللاب: يبعت ويشغّل ويسحب على الـ UART بـ `uart_link.py` (من غير تعديل عليه) |
| `fpga_tx/fpga_iq_to_txt.py` | ‏`iq.bin` ← ملفات `tx_NNNN.txt` ويقارنها بالـ simulation |

العناوين: `pkt_bram` ‏0x40000000 (‏8K)، و`core` (registers الـ openofdm_tx) ‏0x40002000، و`ctrl_gpio` ‏0x41200000 (القناة 1 للتحكم، و2 للـ status)، و`iq_bram` ‏0x42000000 (‏128K).

```bash
cd ~/openwifi_work/scripts && ./12_fpga_tx_sim.sh
```
```bash
cd ~/openwifi_work/scripts && ./13_fpga_tx_build.sh
```
```bash
cd ~/openwifi_work/scripts && ./14_fpga_tx_board.sh
```
- `12`: الـ simulation. النتيجة (8-12): الـ 6 packets كلهم (vectors الـ repo، والـ legacy، و4 packets من الصورة) **متطابقين** sample بـ sample مع الـ simulation المرجعية.
- `13`: الـ bitstream، وبياخد حوالي 15 دقيقة.
- `14`: على البورد. لازم تكون متوصلة بالـ UART على `/dev/ttyUSB0`. لازم الـ SHA-256 بتاع البورد يطلع `cc458cd9…`، وبعدها الصورة بتعدي على GNU Radio والـ Verilog RX لحد ما يتأكد الـ MD5.
