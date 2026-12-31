# FStars Flow · Liquid Glass

2026-yil 31-dekabr. WebApp uchun asos qilib `6ed3908` va shu commit ustida bajarilgan Flow o‘zgarishlari olindi.

## Natija

Figma’dagi sakkizta freymga `Effects → Glass` qo‘llandi. Linza kuchi 72%. Xiralik, yaltirash, rang ajralishi va kontur o‘chirilgan. WebApp o‘zining Onest shrifti va SVG ikonkalari bilan ishlaydi. Figma faylidan rasm yuklash talab qilinmaydi.

| Element | 390 px ekrandagi balandlik | Linza chuqurligi |
| --- | ---: | ---: |
| Yuqori panel | 56 px | 18 px |
| Suzuvchi pastki navigatsiya | 58 px | 18 px |
| Stars va Premium, NFT ijara va sotuv, uchta katalog filtri | 52 px | 14 px |
| Yuqoriga qaytish tugmasi | 44 px | 12 px |

Sozlama **Dizayn → Navigatsiya panellari** bo‘limida. Liquid Glass rejimida **Linza kuchi** 10% dan 100% gacha sozlanadi. **Yaxlit** rejimida fon shaffofligi va sinishi o‘chadi. Oldin saqlangan mavzu, balans ko‘rinishi, modullar va navbar uslubi saqlanadi. Eski xiralik parametri qayta saqlanganda olib tashlanadi.

## Ishlash tartibi

- Chromium har bir panelning orqasidagi sahifaga o‘sha panel o‘lchami va burchaklariga mos SVG siljitish xaritasini qo‘llaydi. Markazdagi piksellar manbadan o‘zgarishsiz olinadi.
- WebKit’da linza fon vektorlarini va ko‘rinib turgan yuklangan katalog rasmlarini sindiradi. Sahifa matnlari va kiritilgan qiymatlar bu qatlamga ko‘chirilmaydi. Bu usul qo‘shimcha tarmoq so‘rovi yubormaydi.
- SVG filtri yoki canvas ishlamasa, oddiy shaffof panel ko‘rsatiladi. Qurilmada shaffoflik cheklanganida yaxlit panel ko‘rsatiladi.
- Linza kuchi o‘zgarsa, mavjud xarita qayta ishlatiladi. Geometriya o‘zgarsa, xarita yangilanadi. Navbar matni, ikonkalar va tugmalar filtrdan tashqarida qoladi.

## Tekshiruv

[Sinovdan o‘tgan kod](https://github.com/obidjon1609/fstars/commit/87195673a5bdcbc4e3a236e625002846ff01b33e) va [GitHub Actions natijalari](https://github.com/obidjon1609/fstars/actions/runs/52915730917).

| Tekshiruv | Natija |
| --- | --- |
| Bot va WebApp API | 47 ta Python testi o‘tdi |
| WebApp boshqaruvi, saqlangan sozlamalar va linza matematikasi | 38 ta JavaScript testi o‘tdi |
| Chromium ekran kengliklari | 320, 360, 375, 390, 430, 768, 1024 va 1280 px o‘tdi |
| 390 px ekrandagi o‘lchamlar | Yuqori panel 366 × 56, navbar 366 × 58, NFT tanlagichi 366 × 52, yuqoriga tugmasi 44 × 44 px |
| Dizayn sozlamalari | 85% saqlandi. Yaxlit rejim filtrlarni o‘chirdi. Uchala navbar uslubida xarita panel o‘lchamiga mos keldi. |

### Optik sinov

Chiziqli sinov foni ustida ayni panel filtr bilan va filtrsiz suratga olindi. RGB kanallari bo‘yicha mutlaq farqlar yig‘indisi kamida 30 ga teng piksellar sanaldi. Quyidagi raqamlar markazdagi tafsilotlar saqlanganini va panel chetida tasvir o‘zgarganini ko‘rsatadi.

| Brauzer va usul | Header cheti | Navbar cheti | Ikkala markaz |
| --- | ---: | ---: | ---: |
| Chromium, sahifa foni | 2 978 | 2 965 | 0 |
| Chromium, rasm qatlami | 2 970 | 2 953 | 0 |
| WebKit, rasm qatlami | 2 526 | 2 514 | 0 |

390 px ekranda yakuniy Chromium sinovining 32 kadrli aylantirish namunasi 49 FPS ko‘rsatdi. Eng uzun oraliq 50 ms bo‘ldi. Bu GitHub Actions virtual mashinasidagi qisqa o‘lchov. Telefon unumdorligi va Telegram ichidagi haqiqiy WebView alohida tekshirilmagan.

### Chegaralar

O‘zgarishlar `feature/fstars-flow-ux-6ed3908` branchida. Backend, API, buyurtma, to‘lov va bot kodi o‘zgarmadi. Sinovlar vaqtinchalik bazalar va mahalliy sinov javoblarida bajarildi. Haqiqiy to‘lov yoki buyurtma yuborilmadi.

`main` va Railway servisiga o‘zgarish kiritilmadi. Asosiy SQLite bazasini doimiy diskda saqlash va nusxadan tiklash imkonini tekshirmasdan servisni qayta yaratish ma’lumotlarni yo‘qotish xavfini tug‘diradi.
