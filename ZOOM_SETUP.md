# Настройка автоответчика в Zoom (Contact Center)

Нужен именно **Zoom Contact Center**: в обычном автоответчике Zoom Phone нельзя
принять многозначные номера. Названия кнопок в Zoom могут немного отличаться
от описанных ниже, так как интерфейс обновляется.

## Фразы автоответчика (читает синтезатор речи, язык English)

| Шаг | Что говорит автоответчик |
|---|---|
| 1 | Thank you for calling. Please enter the load number from the posting, followed by the pound key. |
| 2 | Now please enter your MC number, followed by the pound key. |
| 3 | Thank you. We have received your information and will contact you shortly. Goodbye. |
| Ошибка | Sorry, we did not get that. Please try again. |

## Сборка flow

Contact Center Management → Flows → Create flow (Voice).

1. **Start**: привяжите к нашему номеру телефона.
2. **Send Media** (Text to speech): фраза 1.
3. **Collect Input**: тип **digits** (цифры), завершающая цифра `#`,
   результат сохранить в переменную `load_number`. Повторов: 2, фраза ошибки.
4. **Send Media**: фраза 2.
5. **Collect Input**: те же настройки, переменная `mc_number`.
6. **HTTP Call**:
   - метод **POST**
   - адрес: `https://ВАШ-СЕРВИС.onrender.com/zoom/call?key=ВАШ_СЕКРЕТ`
   - тело (JSON, Content-Type `application/json`):
     ```
     {"load_number": "<переменная load_number>", "mc_number": "<переменная mc_number>"}
     ```
     Переменные вставляйте через выбор переменных в редакторе, а не вручную.
   - номер звонящего (`caller_number`) можно добавить, но у некоторых
     пользователей Zoom эта переменная приходит пустой. Это не помешает работе.
7. **Send Media**: фраза 3.
8. **End**.

## Как проверить

Позвоните на номер, введите тестовый load number (например `12345#`), затем MC number.
Сообщение должно появиться в Telegram-группе, где был выполнен `/load 12345 ...`.
Если такой load нигде не зарегистрирован, сообщение придёт в группу по умолчанию
(`TELEGRAM_CHAT_ID`) с пометкой, что load не зарегистрирован.
