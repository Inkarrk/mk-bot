# Бот MK Family
Тест без WhatsApp: `pip install -r requirements.txt`, затем `python bot.py`
Сервер (Render): `uvicorn bot:app --host 0.0.0.0 --port $PORT`
Переменные: WA_TOKEN, PHONE_ID, VERIFY_TOKEN, OPERATOR_PHONE (цифры без +), ANTHROPIC_API_KEY (необязательно).
В Meta укажите webhook https://ВАШ-АДРЕС/webhook и подпишитесь на поле messages.
