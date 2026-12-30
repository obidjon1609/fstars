# FStars Flow · WebApp yangilanishi

2026-yil 30-dekabr · Boshlang‘ich GitHub versiyasi [`6ed3908`](https://github.com/obidjon1609/fstars/commit/6ed3908c13331a80b2f2ec0c54f4e77a1685dd19) · Delete webhook before polling

## Holat

Yangilanish alohida branchda tayyorlandi. Jonli servisga chiqarilmadi. Asosiy SQLite bazasi, uning sxemasi, botning ishga tushish tartibi va Railway sozlamalari ushbu o‘zgarishlarga kirmaydi.

## Versiyani tekshirish

Bu branch to‘g‘ridan to‘g‘ri `6ed3908` commitidan boshlandi. Undagi 68 ta faylning barchasi `aed16f93` versiyasida ham bir xil edi. Faqat keyingi versiyada bo‘lgan `api/index.py`, `runtime.py` va `vercel.json` ushbu branchga kiritilmadi. Botning webhook va polling kodi `6ed3908` dagi holicha qoldi.

## Rejani qayta tekshirish

`FStars_Flow_10_10_Design_UX_Plan(2).md` faylining barcha 355 qatori ko‘rib chiqildi. Dastlabki o‘zgarishlar `6ed3908` dan bevosita yaratilgan `f53bbc2` commitida. Shu branchdagi keyingi tekshiruvda quyidagi holatlar ham tuzatildi.

- **P0.** Ma’lumot yetishmasa qiymat o‘rnida chiziq ko‘rinadi. Haqiqiy nol balans saqlanadi. Yangilash xatosida oldingi narx bilan buyurtma berib bo‘lmaydi. Ijara ma’lumotlari noto‘g‘ri kelsa qayta yuklash mumkin. Ilova ochilayotganda pastki menyu joyidan siljimasligi uchun tashqi konteynerdagi siljish animatsiyasi olib tashlandi.
- **P1.** Premium uchun joriy narx provayderdan qayta olinadi. Taqdim etilgan summa o‘zgargan bo‘lsa, xarid yuborilmaydi. Ikki marta bosish ijara tasdiqlashini o‘tkazib yubormaydi. Faqat buyurtma raqami kelganda foydalanuvchi Kabinetdan holatni tekshirishi mumkin. Fragment oynasi bunday vaziyatda faqat shu manzil va buyurtma raqamiga mos faol ijara topilsa ochiladi. Saqlangan NFT uchun mavjud yangi ma’lumot eski ma’lumotdan ustun turadi.
- **P2.** Bekor qilingan, qaytarilgan va kutilayotgan ijaralarda uzaytirish yoki ko‘rsatish tugmalari chiqmaydi. Sotuv katalogi yangi sahifani avvalgi kartalarni qayta yaratmasdan qo‘shadi. Takroriy manzil va kursorlar tekshiriladi. Kolleksiyalar soni to‘g‘risidagi qat’iy yozuvlar olib tashlandi.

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
- `webapp/server.py` mavjud aiohttp marshrutlarini va Telegram autentifikatsiyasini saqlaydi. Yangi WebApp ijara, uzaytirish, NFT, Stars, Premium va Gift uchun `expected_cost_uzs` yuboradi. Server qayta hisoblagan narx farq qilsa provayderga xarid so‘rovi yuborilmasdan HTTP 409 qaytariladi. Maydon eski mijozlar uchun ixtiyoriy. Premium uchun provayderning joriy tarifi va amaldagi ustama tekshiriladi. `premium_price_verified` tasdiqlanmagan tarif bilan xaridni bloklaydi. Faqat to‘lov, navbat yoki raqam qaytgan so‘rovlar uchun bot yetkazilganlik haqida xabar yubormaydi. Buyurtmalar javobidagi qo‘shimcha `source_status` maydoni manba ishlamaganini ko‘rsatadi.
- `tests/test_webapp_api.py`, `tests/flow.test.cjs`, `tests/flow.browser.cjs`, `tests/flow_layout.html` sinovlarni saqlaydi. Sinov ma’lumotlari foydalanuvchi ilovasiga kiritilmagan.

## Tekshiruv natijalari

| Tekshiruv | Natija |
| --- | --- |
| Boshlang‘ich Python testlari | 41/41 |
| Yakuniy Python testlari, alohida vaqtinchalik SQLite bazalari | 47/47 |
| JavaScript hisoblash, filtr, tarix va saqlash testlari | 11/11 |
| jsdom orqali WebApp ssenariylari | 21/21 |
| Brauzerda maket tekshiruvi | 8/8 |
| Sintaksis va HTML | 56 ta Python fayli AST orqali, 2 ta JS fayli node --check orqali tekshirildi. 212 ta takrorlanmagan ID va 27 ta SVG havolasi tekshirildi. |

Yangi tekshiruvda P0 bosqichida 44 ta Python va 24 ta JavaScript testi, P1 da 47 ta Python va 28 ta JavaScript testi o‘tdi. Yakuniy P2 natijalari jadvalda ko‘rsatilgan. Sinovlar `6ed3908` asosida ajratilgan ishchi nusxada bajarildi.

Brauzerda 320×568, 360×740, 375×812, 390×844, 430×932, 768×1024, 1024×768 va 1280×800 o‘lchamlari ishlatildi. Uzun nom va summa, balans, tugmalar, yuqori va pastki xavfsiz joy, oxirgi karta, modal balandligi va unga sig‘ish tekshirildi. Dastlab aniqlangan menyu bilan ustma-ust tushish va oyna chegarasidan chiqish holatlari tuzatilib, testlar qayta o‘tkazildi.

Yakuniy brauzer sinovida 390 px kenglikdagi oynada scroll vaqtida 32 kadr kuzatildi. O‘rtacha tezlik 58 FPS, kadrlar orasidagi eng uzun vaqt 33 ms bo‘ldi. Bu qisqa mahalliy o‘lchovda sinov ma’lumotlari ishlatildi. Jismoniy telefonlarda ishlash alohida tekshiruvni talab qiladi.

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
