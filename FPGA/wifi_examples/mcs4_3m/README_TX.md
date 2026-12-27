# لاب الـ TX ([teammate]): الخطوات

فك الضغط في الـ home (مرة واحدة، والملف في Downloads):
```bash
python3 -m zipfile -e ~/Downloads/mcs4_tx.zip ~
```

قبل البداية:
- الهوائي متركب على **RF1 (TX/RX)** ومشدود كويس. الـ UBX بيبعت من TX/RX بس.
- مفيش GNU Radio flowgraph شغال على الـ USRP.
- الشاحن موصّل.

## 1) فحص الهوائي (استقبال بس، مفيش إرسال)
```bash
cd ~/mcs4_tx && python3 antenna_check.py
```
المطلوب: `OK: the antenna is on TX/RX (RF1).`

## 2) ضبط الـ gain
```bash
cd ~/mcs4_tx && python3 tx_mcs4.py --sweep
```
يفضل شغال لحد ما الـ sweep على لاب الـ RX يخلص، وبعدها Ctrl+C.

## 3) إرسال الصورة
الأمر الكامل (بالـ gain الصح) بيتطبع في آخر الـ sweep على لاب الـ RX. يتنسخ من هناك زي ما هو.
لاب الـ RX لازم يبدأ الاستقبال الأول.

لو ظهرت حروف `U` أو `L` كتير: الشاحن وPower mode = Performance.

`grc/` فيه نسخة GRC (wifi_tx_mcs4.grc) لعرض الـ flowgraph.
