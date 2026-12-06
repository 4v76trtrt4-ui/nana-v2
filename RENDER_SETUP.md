# Render Configuration for NANA V2

## Environment Variables to Add/Update in Render Dashboard

### 1. WEBHOOK_SECRET (НОВЫЙ - СЛУЧАЙНЫЙ КЛЮЧ)
Измени в Render Settings → Environment:
```
WEBHOOK_SECRET=khf7jk2m9dx_p4qw8rn5tl6b_z3v2x9c (пример)
```
⚠️ **ВАЖНО:** После изменения, обнови параметр `key` в Anveo Call Flow HTTP:
```
key=khf7jk2m9dx_p4qw8rn5tl6b_z3v2x9c
```

### 2. TELEGRAM_CHAT_ID (НОВЫЙ - для default группы)
Если load_number не зарегистрирован, сообщение придет в эту группу:
```
TELEGRAM_CHAT_ID=-1001234567890
```
Узнать ID: https://t.me/userinfobot

### 3. START_BOT (оставить как есть)
```
START_BOT=1
```

### 4. TELEGRAM_BOT_TOKEN (оставить как есть)
```
TELEGRAM_BOT_TOKEN=<твой токен>
```

## Шаги после деплоя:

1. ✅ Коммит и пуш в GitHub (Render автодеплоит)
2. ✅ Дождись деплоя (~2 минуты)
3. ✅ Проверь логи: https://dashboard.render.com/services/nana-v2
4. ✅ Тестовый звонок:
   ```
   curl "https://nana-v2-pypr.onrender.com/anveo/call?key=<WEBHOOK_SECRET>&load_number=123&mc_number=4567"
   ```
5. ✅ В логах должна быть строка: `ANVEO CALL load=123 mc=4567 caller= raw_mc=4567`
6. ✅ Сообщение должно прийти в Telegram
