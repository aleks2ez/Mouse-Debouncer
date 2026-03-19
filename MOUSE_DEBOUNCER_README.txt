MOUSE SAĞ TIK DEBOUNCER
=======================

Sorun: Farenin sağ tuşu bazen tek basışta iki kere tıklanıyormuş gibi davranıyor.

Çözüm: Bu program, sağ tıklamaları belirli bir süre (varsayılan 180 ms) içinde 
"çift" gelen ikinci tıklamayı engelleyerek tek tıklama hissi verir.


KULLANIM
--------
1. Python 3 gerekir.

2. Calistirma: mouse_debouncer_baslat.bat veya python mouse_debouncer.py

3. Pencere acilir: Debouncer > Baslat ile filtreyi acin.
   Ayarlar (ms)... ile gecikmeleri degistirin (0 = o secenek kapali).

4. Pencereyi kapatinca debouncer durur.

4. "Kanca kurulamadı" hatası alırsanız:
   - mouse_debouncer_baslat.bat dosyasına SAĞ tıklayıp
     "Yönetici olarak çalıştır" seçin.


AYAR
----
Debounce süresini değiştirmek için mouse_debouncer.py dosyasını açın,
DEBOUNCE_MS = 180 satırındaki 180 değerini değiştirin (milisaniye).
Örneğin 250 = daha agresif filtre, 120 = daha hafif filtre.
