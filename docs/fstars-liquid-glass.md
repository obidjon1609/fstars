# FStars Flow · Liquid Glass

2026-yil 31-dekabr. WebApp uchun asos qilib `6ed3908` va shu commit ustida bajarilgan Flow o‘zgarishlari olindi.

## Natija

Figma’da 17 ta freymga `Effects → Glass` qo‘llandi. Shundan 8 tasi asosiy panel va tugmalar, 3 tasi yuqori panel boshqaruvlari, 6 tasi tanlangan bo‘limning ichki kapsulasidir. Linza kuchi 72%. Xiralik, yaltirash, rang ajralishi va kontur o‘chirilgan. WebApp o‘zining Onest shrifti va SVG ikonkalari bilan ishlaydi. Figma faylidan rasm yuklash talab qilinmaydi.

| Element | 390 px ekrandagi balandlik | Linza chuqurligi |
| --- | ---: | ---: |
| Yuqori panel | 56 px | 18 px |
| Suzuvchi pastki navigatsiya | 58 px | 18 px |
| Stars va Premium, NFT ijara va sotuv, uchta katalog filtri | 52 px | 14 px |
| Yuqoriga qaytish tugmasi | 44 px | 12 px |
| Kun va tun, dizayn hamda balans tugmalari | 44 px | 10 px |
| Tanlangan bo‘lim kapsulasi | 44 px, navbarda 48 px | 10 px |

Sozlama **Dizayn → Navigatsiya panellari** bo‘limida. Liquid Glass rejimida **Linza kuchi** 10% dan 100% gacha sozlanadi. **Yaxlit** rejimida fon shaffofligi va sinishi o‘chadi. Oldin saqlangan mavzu, balans ko‘rinishi, modullar va navbar uslubi saqlanadi. Eski xiralik parametri qayta saqlanganda olib tashlanadi.

## Ishlash tartibi

- Chromium har bir panelning orqasidagi sahifaga o‘sha panel o‘lchami va burchaklariga mos SVG siljitish xaritasini qo‘llaydi. Markazdagi piksellar manbadan o‘zgarishsiz olinadi.
- WebKit’da linza fon vektorlarini va ko‘rinib turgan yuklangan katalog rasmlarini sindiradi. Sahifa matnlari va kiritilgan qiymatlar bu qatlamga ko‘chirilmaydi. Bu usul qo‘shimcha tarmoq so‘rovi yubormaydi.
- SVG filtri yoki canvas ishlamasa, oddiy shaffof panel ko‘rsatiladi. Qurilmada shaffoflik cheklanganida yaxlit panel ko‘rsatiladi.
- Yuqori paneldagi tugmalarning linzalari asosiy xaritaga qo‘shiladi. Tanlov o‘zgarganda alohida linza kapsula bilan birga siljiydi. Uning joylashuvi o‘zgarganda butun panel qaytadan chizilmaydi.
- Linza kuchi o‘zgarsa, mavjud xarita qayta ishlatiladi. Geometriya o‘zgarsa, xarita yangilanadi. Navbar matni, ikonkalar va tugmalar filtrdan tashqarida qoladi.

## Tekshiruv

[Sinovdan o‘tgan kod](https://github.com/obidjon1609/fstars/commit/1bb794ca6945ce40d6b94cf80cb5b23dfc40d969) va [GitHub Actions natijalari](https://github.com/obidjon1609/fstars/actions/runs/52979191874).

| Tekshiruv | Natija |
| --- | --- |
| Bot va WebApp API | 47 ta Python testi o‘tdi |
| WebApp boshqaruvi, saqlangan sozlamalar va linza matematikasi | 39 ta JavaScript testi o‘tdi |
| Chromium ekran kengliklari | 320, 360, 375, 390, 430, 768, 1024 va 1280 px o‘tdi |
| 390 px ekrandagi o‘lchamlar | Yuqori panel 366 × 56, navbar 366 × 58, NFT tanlagichi 366 × 52, yuqoriga tugmasi 44 × 44 px |
| Dizayn sozlamalari | 85% saqlandi. Yaxlit rejim filtrlarni o‘chirdi. Uchala navbar uslubida xarita panel o‘lchamiga mos keldi. |

### Optik sinov

Chiziqli fon ustida har bir panel filtr bilan va filtrsiz suratga olindi. RGB kanallari bo‘yicha mutlaq farqlar yig‘indisi kamida 30 ga yetgan piksellar sanaldi. Ichki linzalar panel markazining nazorat hududida alohida sanaldi. Tekis markazda farq chegarasiga yetgan piksel topilmadi.

| Brauzer va usul | Header cheti | Navbar cheti | Header tugmalari | Tanlangan kapsula | Tekis markaz |
| --- | ---: | ---: | ---: | ---: | ---: |
| Chromium, sahifa foni | 3 019 | 2 959 | 55, 50, 32 | 62 | 0 |
| Chromium, rasm qatlami | 3 016 | 2 949 | 50, 57, 26 | 64 | 0 |
| WebKit, rasm qatlami | 2 570 | 2 511 | 33, 42, 26 | 40 | 0 |

Kapsula uchta joyga ko‘chirilganda linza bilan tugma orasidagi siljish 0,5 pikseldan kam bo‘ldi. Suzuvchi, to‘liq va ikonkali navbar rejimlarida tanlov linzasi panelga moslashdi.

390 px ekranda Chromium sinovining 32 kadrli aylantirish namunasi 50 FPS ko‘rsatdi. Eng uzun oraliq 67 ms bo‘ldi. Bu GitHub Actions virtual mashinasidagi qisqa o‘lchov. Telefon unumdorligi va Telegram ichidagi haqiqiy WebView alohida tekshirilmagan.

### Chegaralar

O‘zgarishlar `feature/fstars-flow-ux-6ed3908` branchida. Backend, API, buyurtma, to‘lov va bot kodi o‘zgarmadi. Sinovlar vaqtinchalik bazalar va mahalliy sinov javoblarida bajarildi. Haqiqiy to‘lov yoki buyurtma yuborilmadi.

`main` va Railway servisiga o‘zgarish kiritilmadi. Asosiy SQLite bazasini doimiy diskda saqlash va nusxadan tiklash imkonini tekshirmasdan servisni qayta yaratish ma’lumotlarni yo‘qotish xavfini tug‘diradi.
