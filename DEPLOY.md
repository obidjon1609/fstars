# FStars — Docker DevOps Qo'llanma

## 1. Muhit o'zgaruvchilarini sozlash

```bash
cp .env.example .env
```

`.env` faylida kamida `BOT_TOKEN`, `ADMIN_IDS`, `APILARIM_API_KEY` va `WEBAPP_URL` (`https://...`) qiymatlarini kiriting.
Docker konteynerida `DB_PATH=/app/data/bot.db` avtomatik o'rnatiladi va `fstars_data` volume ichida saqlanadi.

## 2. Ishga tushirish (Build & Run)

```bash
docker compose up -d --build
```

## 3. Holat va loglarni tekshirish

```bash
docker compose ps
docker compose logs -f fstars
curl http://localhost:8080/health
```

## 4. Konteyner ichida testlarni ishga tushirish

```bash
docker compose run --rm --no-deps fstars python -m unittest discover -s tests -v
```

## 5. Yangilash va to'xtatish

```bash
docker compose up -d --build
docker compose down
```
