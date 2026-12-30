# FStars Flow · WebApp yangilanishi

2026-yil 30-dekabr · Boshlang‘ich GitHub versiyasi [`6ed3908`](https://github.com/obidjon1609/fstars/commit/6ed3908c13331a80b2f2ec0c54f4e77a1685dd19) · Delete webhook before polling

## Holat

Yangilanish alohida branchda tayyorlandi. Jonli servisga chiqarilmadi. Asosiy SQLite bazasi, uning sxemasi, botning ishga tushish tartibi va Railway sozlamalari ushbu o‘zgarishlarga kirmaydi.

## Versiyani tekshirish

Bu branch to‘g‘ridan to‘g‘ri `6ed3908` commitidan boshlandi. Undagi 68 ta faylning barchasi `aed16f93` versiyasida ham bir xil edi. Faqat keyingi versiyada bo‘lgan `api/index.py`, `runtime.py` va `vercel.json` ushbu branchga kiritilmadi. Botning webhook va polling kodi `6ed3908` dagi holicha qoldi.

## Audit va amalga oshirilgan ishlar

| Bosqich | Auditda aniqlangan holat | Kiritilgan o‘zgarish |
| --- | --- | --- |
| P0 | Tor ekranda uch ustun, kesilgan nom va kichik tugmalar | Moslashuvchan ustunlar, ko‘p qatorli matn, o‘qiladigan narxlar, kamida 44 px asosiy boshqaruvlar. Dark Liquid Glass va Studio sozlamalari saqlandi. |
| P0 | Pastki menyu va yuqori panel uchun joy yetishmasligi | Telegram va qurilma chegaralari, klaviatura balandligi, bo‘limga qaytganda scroll holati. Mobil menyuda Stars, Giftlar, NFT va Kabinet. Premium Stars ichida ham ochiladi. |
| P0 | Ma’lumot kelmaganida namunaviy narx, noaniq xato | Server narxi kelguncha xarid bloklanadi. Yuklanish, bo‘sh ro‘yxat, aloqa xatosi, qayta urinish va qisman yuklangan tarix holatlari qo‘shildi. |
| P1 | Ijara e’lonlarini topish va saqlash qiyin | Nom, kolleksiya va raqam bo‘yicha qidiruv. Narx, kun, kolleksiya, mavjudlik, model va fon bo‘yicha filtrlar. Saralash, tozalash, kartadan va tafsilotlardan saqlash. |
| P1 | Eskirgan yoki taxminiy hisob bilan davom etish mumkin edi | Katta preview, to‘liq nom va raqam, ma’lum atributlar, tasdiqlangan bo‘lsa egasi. Kun o‘zgarsa avvalgi hisob bekor bo‘ladi. Ijara va uzaytirishda yangi narx, muddat, shart va jami alohida tasdiqlanadi. |
| P1 | Takroriy bosish va qayta buyurtma xavfi | Yuborish vaqtida bloklash, ijara so‘rovining javobi noaniq bo‘lsa shu sessiyada avvalgi idempotency kalitini saqlash. “Yana” joriy xarid shaklini to‘ldiradi. Stars va Premium uchun alohida tasdiqlash. |
| P1 | NFT sotib olishda mavjud bo‘lmagan narx funksiyasi va Gift katalogining turli javob shakllari | NFT uchun provayder narxini o‘qish tuzatildi. Manzil o‘zgarsa avvalgi summa bekor qilinadi. Gift katalogining ro‘yxat va ichki ro‘yxat shakllari qo‘llanadi. |
| P2 | To‘lov holati bilan ijara tugashini adashtirish mumkin edi | Kabinetda faol ijaralar, tugagani tasdiqlangan ijaralar va boshqa ijara buyurtmalari ajratildi. Manba bergan muddat, sana, holat va summa ko‘rsatiladi. |
| P2 | Holat o‘zgarishlarini kuzatish va qurilma yuklamasi | Kabinet yangilanganda buyurtma va ijara holati o‘zgarishlari, tizim xabarlari, ixtiyoriy yangi e’lonlar. Sahifalab yuklash, takroriy element va kursorlarni tekshirish, rasmlarni kech yuklash, yengil grafik rejim, haptika va kamaytirilgan animatsiyalar. |

## Fayllar va moslik

- `webapp/static/index.html`, `styles.css`, `flow.css` interfeys, moslashuvchan maket va harakatlarni boshqaradi.
- `webapp/static/app.js`, `flow.js` mavjud JavaScript ilovasi ichidagi API, ekrandagi holatlar va tekshiriladigan hisoblash funksiyalarini o‘z ichiga oladi.
- `webapp/server.py` mavjud aiohttp marshrutlarini va Telegram autentifikatsiyasini saqlaydi. Yangi WebApp ijara, uzaytirish, NFT, Stars va Gift uchun `expected_cost_uzs` yuboradi. Server qayta hisoblagan narx farq qilsa provayderga xarid so‘rovi yuborilmasdan HTTP 409 qaytariladi. Maydon eski mijozlar uchun ixtiyoriy. Premium mavjud tarif mexanizmidan foydalanadi. Buyurtmalar javobidagi qo‘shimcha `source_status` maydoni manba ishlamaganini ko‘rsatadi.
- `tests/test_webapp_api.py`, `tests/flow.test.cjs`, `tests/flow.browser.cjs`, `tests/flow_layout.html` sinovlarni saqlaydi. Sinov ma’lumotlari foydalanuvchi ilovasiga kiritilmagan.

## Tekshiruv natijalari

| Tekshiruv | Natija |
| --- | --- |
| Boshlang‘ich Python testlari | 41/41 |
| Yakuniy Python testlari, alohida vaqtinchalik SQLite bazalari | 44/44 |
| JavaScript hisoblash, filtr, tarix va saqlash testlari | 9/9 |
| jsdom orqali WebApp ssenariylari | 12/12 |
| Brauzerda maket tekshiruvi | 8/8 |
| Sintaksis va HTML | 56 ta Python fayli AST orqali, 2 ta JS fayli node --check orqali tekshirildi. 212 ta takrorlanmagan ID va 27 ta SVG havolasi tekshirildi. |

Brauzer sinovlari aynan shu WebApp fayllari bilan dastlabki ishchi nusxada o‘tkazildi. `6ed3908` asosidagi nusxada loyiha fayllari tekshirildi va Python hamda JavaScript testlari qayta bajarildi.

Brauzerda 320×568, 360×740, 375×812, 390×844, 430×932, 768×1024, 1024×768 va 1280×800 o‘lchamlari ishlatildi. Uzun nom va summa, balans, tugmalar, yuqori va pastki xavfsiz joy, oxirgi karta, modal balandligi va unga sig‘ish tekshirildi. Dastlab aniqlangan menyu bilan ustma-ust tushish va oyna chegarasidan chiqish holatlari tuzatilib, testlar qayta o‘tkazildi.

Loyihada alohida frontend build yoki lint buyrug‘i yo‘q. Test muhitida Python 3.14, Node 24 va faqat sinov uchun jsdom 29 ishlatildi. Windows muhiti sababli vaqtinchalik kataloglar test jarayoni ichida alohida ish papkasida yaratildi. Ilova uchun yangi runtime paketi kerak emas.

```sh
python -m unittest discover -s tests
node --check webapp/static/flow.js
node --check webapp/static/app.js
node --test --test-isolation=none tests/flow.test.cjs tests/flow.browser.cjs
```

Brauzer sinovi uchun faqat mahalliy muhitda `tests/flow_layout.html` va `webapp/static/` fayllarini bir xil manbadan oching. Test sahifasi Telegram va API javoblarini izolyatsiya qiladi.

## Chegaralar va chiqarish shartlari

- Qidiruv va saralash mavjud API imkoniyatlariga tayanadi. Kunlik narx, muddat va mavjudlik filtrlari yuklangan sahifalarga qo‘llanadi. Butun katalog uchun bu filtrlarni serverda bajarish provayder ko‘magini talab qiladi.
- Saqlanganlar va oxirgi 30 xabar qurilmada hisob bo‘yicha ajratiladi. Boshqa qurilmaga sinxronlanmaydi. Xabarlar ilova ichida ko‘rinadi. Yangi e’lonlar tekshiruvi faqat yoqilganda oxirgi ro‘yxat bilan solishtiradi. Fon push xabarlari yuborilmaydi.
- Ijara tarixi mavjud buyurtmalar va ijara javoblari doirasida. To‘liq arxiv uchun alohida tarix manbasi kerak. Yo‘qolgan yozuv tugagan ijara deb qabul qilinmaydi.
- Haqiqiy Telegram iOS va Android WebView, kuchsiz telefondagi FPS, real to‘lov, NFT topshirish va tashqi provayderning jonli tasdig‘i sinovdan o‘tkazilmadi.
- Railway servisi `main` branchiga bog‘langan. Tekshiruvda doimiy disk ulanmagan. 30-dekabr kuni Toshkent vaqti bilan 16:04 va 16:08 da `aed16f93` bilan ikkita alohida deploy qayd etilgan. Ular ushbu branchni o‘z ichiga olmaydi. SQLite yozuvlarining saqlanganligi tasdiqlanmadi.
- Keyingi jonli deploydan oldin amaldagi va avvalgi nusxalarni solishtirish, mavjud admin zaxiralash funksiyasi orqali izchil SQLite nusxasini olish va uni alohida muhitda tiklab tekshirish kerak. Foydalanuvchilar, buyurtmalar, balanslar va sozlamalarni solishtirib, yozuvlar yo‘qolmasligi uchun oxirgi o‘zgarishlar ham qamrab olinganini tasdiqlash zarur. Doimiy disk va `DB_PATH` tekshirilmaguncha jonli servisni qayta joylashtirmang.
