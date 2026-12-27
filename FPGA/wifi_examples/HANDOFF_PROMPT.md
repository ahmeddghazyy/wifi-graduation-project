أنا بشتغل على مشروع Wi-Fi (802.11n) على مرحلتين، وعايزك تكمل معايا من النقطة اللي وقفنا عندها في شات سابق. اتكلم معايا بالعامية المصرية بأسلوب صاحبي، والمصطلحات التقنية بالإنجليزي.

==================== 1) سياق المشروع ====================
- Phase 1 (خلصت): تنفيذ على Simulink بناءً على مثال MathWorks "802.11n Link in Simulink".
  الداتا المرسلة = bitstream صورة مشفرة (PSDU = 8192 bit) بدل Bernoulli.
  السلسلة: TX -> قناة TGn 2x2 + AWGN -> RX -> Analysis. النتايج: 200 packet، PER = 2%، constellation 16-QAM نظيفة.
  استنتاج (مش متأكد منه): eqSym حجمه 52x27x2، وده يطابق MCS 12 (16-QAM، rate 3/4، 2 streams) لأن (16+8192+6)/312 = 26.3، يعني 27 symbol. لسه لازم أتأكد منه في بلوك Model Parameters.
  الريبورت: /home/ahmed/Documents/Project_Report_Part2_Communication_System.docx
- Phase 2 (الحالية): Implementation بـ Verilog على FPGA باستخدام https://github.com/open-sdr/openwifi-hw
- الدكتور هيناقشنا في كل بلوك وكل سطر في الكود، فلازم أفهم كل سطر بالتفصيل.
- البورد: **ZC702 + FMCOMMS2/3/4** (BOARD_NAME = zc702_fmcs2، part xc7z020clg484-1).
- اللاب: Ubuntu 24.04، 16 core، 15 GB RAM، Vivado 2022.2.

==================== 2) البريزنتيشن (خلص) ====================
Deck من 14 سلايد بالإنجليزي، فيه speaker notes، ومنشور هنا: https://claude.ai/artifact/SpwNscQXdCHC6C37KfHDyR
(private، ولازم أعمله Share قبل ما الدكتور يفتحه)
السلايدات: cover، recap، goal، changes (Phase1 vs Phase2)، arch (Linux/PL/AD9361)، ipcores (6 IPs)، maptx وmaprx (كل بلوك في Simulink قصاده الـ module في Verilog)، txchain (9 خطوات في openofdm_tx)، txfiles (الـ 29 ملف)، timeline (FSM3 + nof_iq2send)، verify (4 rungs)، roadmap، questions.
التصحيحات القديمة اتعملت جوه الـ deck:
- الـ CRC بقى أول خطوة في الـ TX.
- الـ puncturing والـ interleaver بقوا بلوك واحد.
- الـ CP معمول بالـ FIFOs.
- dpram.v اتضاف، والـ 29 ملف ظاهرين كلهم.
- result_iq_ready.
- tx_intf.mem طلع HT MCS0 (مش legacy).
حاجات لسه placeholder في الـ deck: اسم البورد (دلوقتي عرفناه: ZC702)، وتأكيد MCS 12.

حقايق اتأكدت منها من الـ repo/docs:
- openwifi مش بيدعم MIMO، يعني SISO 1x1، و20 MHz، وبيدعم short GI.
- 16-QAM في SISO = MCS 3 (1/2) أو MCS 4 (3/4).
- الـ fine CFO متشال من sync_long.v، والـ residual بيتشال بالـ pilots في equalizer.v.
- الـ RX بيستخدم Xilinx xfft_v9 و viterbi_v7_0.
- الـ baseband clock 100 MHz، والـ IQ 16-bit.
- الـ scrambler seed الافتراضي في openwifi = 0x7F = 127. في MATLAB الافتراضي على حد علمي 93، فلازم يتظبطوا على نفس القيمة وقت المقارنة.
- ملفات الـ RX (openofdm_rx/verilog): dot11.v، power_trigger.v، sync_short.v، sync_long.v، equalizer.v، ofdm_decoder.v (demodulate، deinterleave، viterbi، descramble، bits_to_bytes)، crc32.v، dot11_tb.v.
- مالقيتش noise estimator مخصوص في openofdm (لسه هتأكد من الكود).

==================== 3) Simulation للـ TX (عدّت) ====================
dot11_tx_tb اشتغل في xsim على التلات test vectors، وعدد العينات طابق الحسبة بالظبط، والـ L-STF بيتكرر كل 16 sample:
- ht_tx_intf_mem_mcs7_gi1_aggr0_byte100.mem: 1008 sample
- tx_intf.mem (HT MCS0، SGI، 100 B): 3024 sample
- ht_tx_intf_mem_mcs7_gi1_aggr0_byte8176.mem: 18864 sample
ملاحظات مهمة:
- لازم xvlog --relax و xelab --relax، لأن dot11_tx.v:124 بيستخدم bits_enc_fifo_iready قبل ما يتعرّف. ده نفس الـ option اللي الـ project tcl بيفعّله.
- الـ tb فيه $dumpfile/$dumpvars. لازم يتشالوا في نسخة منفصلة، وإلا الـ VCD بيوصل > 20 GB.
- الـ tb بيقرا "../../../../../unit_test/test_vec/X.mem"، فلازم الـ run dir يكون على عمق 5 فولدرات تحت مكان unit_test.
طريقة التشغيل (من run dir، بعد source /tools/Xilinx/Vitis_2022_2/Vivado/2022.2/settings64.sh):
  SRC=~/openwifi-hw/ip/openofdm_tx/src
  cp $SRC/*.mem .
  # نسخة tb_novcd.v من غير dump، و $readmemh(`TV, Memory)
  xvlog --relax -d TV=\"../../../../../unit_test/test_vec/<vector>.mem\" -i $SRC $(ls $SRC/*.v | grep -v _tb.v) tb_novcd.v
  xelab --relax -debug off dot11_tx_tb -s tb && xsim tb -R    # النتيجة في dot11_tx.txt
كل vector بياخد ثواني.

==================== 4) الـ build الكامل (طلع bitstream) ====================
المشاكل اللي كانت مبوّظة الـ build القديم، واتحلت:
1. XILINX_DIR غلط: الصح /tools/Xilinx/Vitis_2022_2، لأن فيه Vitis/2022.2/settings64.sh و Vivado/2022.2. أما /tools/Xilinx/Vivado فده install تاني منفصل.
2. adi-hdl كان على main (محتاج Vivado 2025.1). اتعمل prepare_adi_lib.sh من جديد على 2022_R2 (commit 7ea497b6c): 102 library كلهم OK في 49 دقيقة.
3. اتعمل packaging يدوي غلط (ip/fix_all_ips.tcl، ip/repack_all.tcl)، واتعدّل system.bd، واتمسح system_wrapper.v. كل ده رجع لأصله.
4. openofdm_rx رجع للـ commit المثبّت 2bb3ad1.
5. Viterbi license: اتعملت Hardware Evaluation لمدة 120 يوم (لحد 17-mar-2027)، Host ID = Ethernet MAC eno1 [MAC removed]. متثبتة في ~/.Xilinx/Xilinx.lic واتأكدنا إنها شغالة ("IP is not locked"). تنبيه: الـ evaluation core بيقف بعد فترة تشغيل على البورد، والحل restart أو إعادة تحميل الـ bitstream.

الخطوات اللي اتعملت:
- git branch: build/vivado-2022-fix (الـ master زي ما هو، ومفيش أي commit).
- prepare_adi_board_ip.sh /tools/Xilinx/Vitis_2022_2 zc702_fmcs2، واتوقف عند "Building fmcomms2_zc702 project" زي ما الـ README بيقول.
- create_ip_repo.sh اتشغل batch mode من boards/zc702_fmcs2:
  bash <(sed 's/^vivado -source/vivado -mode batch -source/' ../create_ip_repo.sh) /tools/Xilinx/Vitis_2022_2
  أخد 35 دقيقة، وطلع:
  - boards/zc702_fmcs2/openwifi_zc702_fmcs2/system_top.xsa
  - boards/zc702_fmcs2/openwifi_zc702_fmcs2/openwifi_zc702_fmcs2.runs/impl_1/system_top.bit
- Utilization: LUT 85%، BRAM 78%، DSP 75%، FF 56%.
- Timing: WNS = -0.071 ns على 2 endpoints في clk_out1 (100 MHz). الـ path من openofdm_rx/dot11_i/pkt_len_reg لـ side_ch_control xpm_fifo CE (جزء الـ debug)، 10 logic levels، و78% منه route. ده لسه مقفلش. اقترحت إعادة implementation بـ strategy أقوى (Performance_Explore)، ولسه مارديتش.
- الـ critical warnings: 19 منهم HDMI IOB لـ pins مش مستخدمة، و2 من ADI XDC (util_wfifo / util_tdd_sync)، و1 بتاع الـ evaluation license. كلهم ملهمش تأثير.

الـ backup واللوجز في ~/openwifi-hw_backup_2026-11-17/:
- tracked_changes.patch، system.bd.modified، fix_all_ips.tcl، repack_all.tcl
- manual_pack/ (component.xml و xgui القديمة)
- zc702_generated/ (الـ project القديم والمحاولة الفاشلة من غير license)
- prepare_adi_lib.log، prepare_adi_board_ip.log، create_ip_repo.log (فشلت عند الـ license)، create_ip_repo_run2.log (نجحت)

==================== 5) اللي لسه ماتعملش ====================
1. قرار: نقفل الـ timing (إعادة impl_1 بـ strategy أقوى) ولا نجرب الـ bitstream زي ما هو.
2. البورد:
   - الأول نجرب ZC702 + FMCOMMS بالـ SD image الجاهزة بتاعة openwifi، علشان نتأكد إن الـ hardware سليم.
   - بعدين نعمل SD image بالـ system_top.xsa بتاعنا (من repo open-sdr/openwifi: sdk_update.sh، وبعدها الـ boot files).
3. شرح سطر سطر للـ TX: punc_interlv_lut.v، modulation.v، pilots/IFFT (ifftmain وملحقاته)، الـ FIFOs (axi_fifo_bram/dpram/ram_simo)، الـ ROMs، وFSM2/FSM3.
4. مقارنة خرج dot11_tx.txt بـ MATLAB wlanWaveformGenerator (SISO، نفس الـ MCS والـ GI والـ length، ScramblerInitialization=127، والمقارنة بعد normalization). وكمان نعمل test vector بتاعنا: image chunk على MCS 4.
5. الـ RX: نقرا openofdm_rx سطر سطر، ونشغل dot11_tb، ونعمل loopback بخرج الـ TX.
6. بعدها tx_intf/rx_intf/xpu/side_ch، ونقل الصورة المشفرة على البورد، وقياس الـ PER (من الـ FCS/driver stats) والـ constellation (من side_ch).
7. أسئلة للدكتور: نكتب Verilog بنفسنا ولا نفهم ونشغّل الـ repo (الخطة الحالية: نفهم ونشغّل)؟ مقبول SISO بدل 2x2؟ نقيس بـ cable ولا over the air؟

==================== 6) تعليمات ليك ====================
- الـ repo عندي في /home/ahmed/openwifi-hw على branch build/vivado-2022-fix. اقرأ الملفات الحقيقية منه ومتخمنش.
- اشرح كل سطر بالتفصيل بالعامية المصرية مع أرقام الأسطر.
- وضّح أي حاجة استنتجتها وماقراتهاش صريحة في الكود.
- السلايدات بالإنجليزي، وكومنتس الكود بالإنجليزي.
- ماتعملش commit ولا push غير لما أقولك.
- أي build طويل شغّله في الخلفية، والـ log يتكتب في ~/openwifi-hw_backup_2026-11-17.
- ابدأ بسؤالي: نقفل الـ timing الأول، ولا نروح للبورد بالـ SD image، ولا نكمل شرح punc_interlv_lut.v؟
