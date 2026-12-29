import os, json, re, requests, bot
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from bot import app
from fastapi import Request
from fastapi.responses import HTMLResponse

MENU = bot.DB["menu"]
CATALOG = "\n".join(f'{i}|{m["restaurant"]}|{m["category"]}|{m["name"]}|{m["price_kzt"]}|{m["spiciness"]}'
                    for i, m in enumerate(MENU) if m["price_kzt"])
INFO = json.dumps({"restaurants": bot.DB["restaurants"], "delivery": bot.DB["delivery"]}, ensure_ascii=False)

SYSTEM = f"""Ты дружелюбный и общительный AI-гид ресторанной группы MK Family в Актобе.
- Отвечай на языке последнего сообщения гостя (казахский, русский или английский).
- Отвечай именно на то, что спросили (напиток, гарнир, доставка), не повторяй прошлое предложение.
- Учитывай людей, бюджет, ограничения и всё сказанное раньше. Считай порции (блюдо «на 2 персоны» кормит двоих).
- Если денег не хватает, честно скажи, сколько нужно минимум, и предложи замену.
- К блюду предлагай подходящее из того же ресторана: к бешбармаку айран, к торту чай, к мясу гарнир или салат.
- Предлагай только позиции из меню, цены не выдумывай. Про аллергию и состав говори, что подтвердит оператор.
- Для заказа по очереди узнай: доставка или самовывоз, адрес, время, способ оплаты. Затем попроси подтвердить.
- Для доставки учитывай текущие местные дату и время, минимальный срок из min_minutes и часы доставки. Нельзя подтвердить время раньше допустимого.
- order_mode: delivery или pickup, если способ получения известен, иначе null.
- delivery_time: только время доставки, явно указанное гостем в ПОСЛЕДНЕМ сообщении, в формате YYYY-MM-DD HH:MM по местному времени. Если не указано, null. Не подставляй свое предложение или ранее указанное время. Для «завтра» учитывай дату.
Верни только JSON: {{"reply": "текст без итоговой суммы", "items": [[id, количество]], "budget": число или null,
"details": "доставка или самовывоз, адрес, время, оплата (что известно)", "order_mode": "delivery" или "pickup" или null, "delivery_time": "YYYY-MM-DD HH:MM" или null, "confirmed": true или false}}.
items — полный текущий набор. confirmed=true только после явного подтверждения заказа.
ДАННЫЕ: {INFO}
МЕНЮ (id|ресторан|категория|название|цена в тенге|острота):
{CATALOG}"""

HISTORY = {}
ORDER_SCHEDULE = {}
DELIVERY = bot.DB["delivery"]
MIN_DELIVERY_MINUTES = int(DELIVERY.get("min_minutes", 60))
try:
    LOCAL_TZ = ZoneInfo("Asia/Aqtobe")
except ZoneInfoNotFoundError:
    LOCAL_TZ = timezone(timedelta(hours=5))


def local_now():
    return datetime.now(LOCAL_TZ).replace(second=0, microsecond=0)


def _minutes(clock):
    h, m = map(int, clock.split(":"))
    return h * 60 + m


def _delivery_hours_ok(slot):
    opens = _minutes(DELIVERY.get("opens", "10:00"))
    closes = _minutes(DELIVERY.get("closes", "24:00"))
    minute = slot.hour * 60 + slot.minute
    if closes > opens:
        return opens <= minute < closes
    return minute >= opens or minute < closes


def _earliest_delivery(now):
    slot = now + timedelta(minutes=MIN_DELIVERY_MINUTES)
    if _delivery_hours_ok(slot):
        return slot
    oh, om = divmod(_minutes(DELIVERY.get("opens", "10:00")), 60)
    opening = slot.replace(hour=oh, minute=om, second=0, microsecond=0)
    return opening if opening >= slot else opening + timedelta(days=1)


def _detect_language(text, previous="ru"):
    if re.search(r"[әғқңөұүһі]|сәлем|жеткіз|ертең|сағат", text, re.I):
        return "kk"
    if re.search(r"[а-яё]", text, re.I):
        return "ru"
    if re.search(r"[a-z]", text, re.I) and not re.fullmatch(r"(kaspi|ok)", text.strip(), re.I):
        return "en"
    return previous


def _detect_order_mode(text):
    low = text.lower()
    if re.search(r"самовывоз|заберу|забрать самому|pickup|pick up|өзім алып", low):
        return "pickup"
    if re.search(r"достав|delivery|deliver|жеткіз", low):
        return "delivery"
    return None


def _requested_delivery_time(message, model_value, now):
    """Parse common explicit times first; model supplies only natural-language fallback."""
    low = message.lower()
    relative = re.search(r"(?:через|\bin\b)\s*(?:(\d+)\s*(?:час\w*|hours?|сағат))?\s*(?:(\d+)\s*(?:мин\w*|minutes?|минут))?", low)
    if relative and (relative[1] or relative[2]):
        return now + timedelta(hours=int(relative[1] or 0), minutes=int(relative[2] or 0))
    if re.search(r"через\s+полчаса", low):
        return now + timedelta(minutes=30)
    if re.search(r"через\s+час\b", low):
        return now + timedelta(hours=1)
    # Only explicit clock notation is used as a deterministic override.
    clocks = list(re.finditer(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])", low))
    if not clocks:
        clocks = list(re.finditer(r"(?<!\w)(?:к|at)\s+([01]?\d|2[0-3])\b", low))
    if clocks:
        clock = clocks[-1]
        hour, minute = int(clock[1]), int(clock[2] or 0) if clock.lastindex == 2 else 0
        date = now.date()
        explicit_date = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", low)
        if explicit_date:
            try:
                date = datetime.strptime(explicit_date[1], "%Y-%m-%d").date()
            except ValueError:
                pass
        elif re.search(r"послезавтра|day after tomorrow|бүрсігүні", low):
            date += timedelta(days=2)
        elif re.search(r"завтра|tomorrow|ертең", low):
            date += timedelta(days=1)
        return datetime(date.year, date.month, date.day, hour, minute, tzinfo=LOCAL_TZ)
    # Natural expressions (e.g. «к восьми вечера») may be normalized by Gemini.
    if isinstance(model_value, str) and re.search(r"\d|час|минут|вечер|утр|полд|завтра|tomorrow|today|hour|minute|сағат|ертең|кеш|таң", low):
        try:
            return datetime.strptime(model_value, "%Y-%m-%d %H:%M").replace(tzinfo=LOCAL_TZ)
        except ValueError:
            pass
    return None


def _time_notice(language, now, slot=None, missing=False):
    earliest = _earliest_delivery(now)
    when = earliest.strftime("%H:%M") if earliest.date() == now.date() else earliest.strftime("%d.%m %H:%M")
    minutes = MIN_DELIVERY_MINUTES
    if language == "kk":
        if missing:
            return f"Жеткізу уақытын көрсетіңіз. Ең ерте уақыт: {when}."
        return f"Кешіріңіз, бұл уақытта жеткізу мүмкін емес. Жеткізуге кемінде {minutes} минут қажет (жұмыс уақытын ескереміз). Ең ерте уақыт: {when}. Басқа уақытты жазыңыз."
    if language == "en":
        if missing:
            return f"Please specify a delivery time. Earliest available: {when}."
        return f"Sorry, delivery is not available at that time. Delivery requires at least {minutes} minutes and must be within delivery hours. Earliest available: {when}. Please choose another time."
    if missing:
        return f"Укажите время доставки. Самое раннее доступное время — {when}."
    if slot is not None and slot < now + timedelta(minutes=minutes):
        return f"К сожалению, не успеем доставить к {slot:%H:%M}: минимальное время доставки — {minutes} минут. Самое раннее доступное время — {when}. Напишите другое время."
    return f"К сожалению, доставка на это время недоступна: учитываем часы работы и минимум {minutes} минут. Самое раннее доступное время — {when}. Напишите другое время."


def _validate_delivery(user, message, data, now):
    state = ORDER_SCHEDULE.setdefault(user, {})
    state["lang"] = _detect_language(message, state.get("lang", "ru"))
    direct_mode = _detect_order_mode(message)
    model_mode = data.get("order_mode")
    mode = direct_mode or state.get("mode") or (model_mode if model_mode in ("delivery", "pickup") else None)
    if mode and state.get("mode") != mode:
        state.pop("slot", None)
        state["mode"] = mode
    if mode != "delivery":
        return None
    requested = _requested_delivery_time(message, data.get("delivery_time"), now)
    if requested is not None:
        # Never silently replace an infeasible customer time with the model's suggestion.
        state["slot"] = requested
    slot = state.get("slot")
    if slot is not None and (slot < now + timedelta(minutes=MIN_DELIVERY_MINUTES) or not _delivery_hours_ok(slot)):
        return _time_notice(state["lang"], now, slot)
    if data.get("confirmed") is True and slot is None:
        return _time_notice(state["lang"], now, missing=True)
    return None


def ask(history):
    now = local_now()
    live_system = SYSTEM + f"\nТекущая дата и время в Актобе: {now:%Y-%m-%d %H:%M}. Самое раннее время доставки: {_earliest_delivery(now):%Y-%m-%d %H:%M}."
    body = {"system_instruction": {"parts": [{"text": live_system}]}, "contents": history,
            "generationConfig": {"responseMimeType": "application/json"}}
    for model in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash"):
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, json=body, timeout=45)
            r.raise_for_status()
            text = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])
            return json.loads(text), text
        except Exception as e:
            print(model, e, flush=True)
    return None, None

def handle(user, message):
    history = HISTORY.setdefault(user, [])
    history.append({"role": "user", "parts": [{"text": message}]})
    data, raw = ask(history[-15:])
    if not data:
        history.pop()
        return "Извините, сейчас не получилось ответить. Попробуйте через минуту. / Кешіріңіз, бір минуттан кейін қайталаңыз."
    cart = [(MENU[i], q) for i, q in data.get("items") or [] if 0 <= i < len(MENU) and q > 0 and MENU[i]["price_kzt"]]
    reply = data.get("reply", "")
    # This guard is shared by the browser and the WhatsApp adapter.
    warning = _validate_delivery(user, message, data, local_now())
    if warning:
        reply = warning
        data["reply"] = warning
        data["confirmed"] = False
        data["delivery_time"] = None
        data["time_validation"] = "Недопустимое или отсутствующее время. Не подтверждать до выбора допустимого времени."
        raw = json.dumps(data, ensure_ascii=False)
    history.append({"role": "model", "parts": [{"text": raw}]})
    if cart:
        total = sum(m["price_kzt"] * q for m, q in cart)
        lines = "\n".join(f'• {m["name"]} ({m["restaurant"]}) × {q} — {m["price_kzt"] * q} ₸' for m, q in cart)
        reply += f"\n\n🧾\n{lines}\nИтого / Барлығы: {total} ₸"
        if data.get("budget") and total > data["budget"]:
            reply += f"\n⚠️ +{total - data['budget']} ₸"
        if data.get("confirmed"):
            reply += f"\n\n✅ Демо: заказ передан оператору.\n{data.get('details', '')}"
            HISTORY.pop(user, None)
            ORDER_SCHEDULE.pop(user, None)
    return reply

bot.handle = handle

PAGE = """<meta charset="utf-8"><meta name="viewport" content="width=device-width">
<body style="font-family:sans-serif;max-width:600px;margin:auto;padding:12px">
<h3>MK Family: AI-гид (демо)</h3><div id="log"></div>
<input id="t" style="width:75%;padding:10px"><button onclick="go()" style="padding:10px">Отправить</button>
<script>
const u = "web" + Date.now();
function add(s){const p=document.createElement("p");p.style.whiteSpace="pre-wrap";p.textContent=s;log.appendChild(p)}
async function go(){
 const text=t.value.trim(); if(!text)return; add("Вы: "+text); t.value="";
 const r=await fetch("/chat",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({user:u,text:text})});
 add("Бот: "+(await r.json()).reply); window.scrollTo(0,9e9)}
t.onkeydown=e=>{if(e.key==="Enter")go()}
</script>"""

@app.get("/")
def page():
    return HTMLResponse(PAGE)

@app.post("/chat")
def chat(d: dict):
    return {"reply": handle(d["user"], d["text"])}


# Official 360dialog WhatsApp Sandbox integration.
# Only D360_API_KEY needs to be added to the Render environment.
import hashlib
import hmac
import threading
from collections import OrderedDict
from fastapi import BackgroundTasks, HTTPException

D360_BASE = "https://waba-sandbox.360dialog.io/v1"
D360_PUBLIC_URL = "https://mk-bot-pplg.onrender.com"
_D360_LOCK = threading.Lock()
_D360_SEEN = OrderedDict()


def _d360_key():
    return os.getenv("D360_API_KEY", "").strip()


def _d360_webhook_token(key):
    # An unguessable webhook path without exposing the API key itself.
    return hmac.new(key.encode(), b"mk-family-360dialog-webhook-v1", hashlib.sha256).hexdigest()


@app.on_event("startup")
def register_360dialog_webhook():
    key = _d360_key()
    if not key:
        print("360dialog: D360_API_KEY not configured; web chat remains available.", flush=True)
        return
    public_url = (os.getenv("RENDER_EXTERNAL_URL") or D360_PUBLIC_URL).rstrip("/")
    url = f"{public_url}/whatsapp/{_d360_webhook_token(key)}"
    try:
        response = requests.post(
            f"{D360_BASE}/configs/webhook",
            headers={"D360-API-KEY": key},
            json={"url": url},
            timeout=(5, 15),
        )
        if response.ok:
            print("360dialog: webhook registered successfully.", flush=True)
        else:
            print(f"360dialog: webhook registration failed (HTTP {response.status_code}).", flush=True)
    except requests.RequestException as exc:
        print(f"360dialog: webhook registration failed ({type(exc).__name__}).", flush=True)


def _d360_send(sender, recipient_field, reply):
    data = {
        "messaging_product": "whatsapp",
        recipient_field: sender,
        "type": "text",
        "text": {"body": reply[:4000]},
    }
    if recipient_field == "to":
        data["recipient_type"] = "individual"
    try:
        response = requests.post(
            f"{D360_BASE}/messages",
            headers={"D360-API-KEY": _d360_key()},
            json=data,
            timeout=(5, 20),
        )
        if response.ok:
            print("360dialog: reply sent.", flush=True)
        else:
            print(f"360dialog: reply failed (HTTP {response.status_code}).", flush=True)
        return response.ok
    except requests.RequestException as exc:
        print(f"360dialog: reply failed ({type(exc).__name__}).", flush=True)
        return False


def _d360_process(data):
    # Status notifications are ignored; only incoming text invokes the bot.
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            for message in change.get("value", {}).get("messages", []):
                if message.get("type") != "text":
                    continue
                if message.get("from"):
                    sender, recipient_field = message["from"], "to"
                elif message.get("from_user_id"):
                    sender, recipient_field = message["from_user_id"], "recipient"
                else:
                    continue
                text = message.get("text", {}).get("body")
                if not isinstance(text, str) or not text.strip():
                    continue
                msg_id = message.get("id")
                # A sandbox has a single recipient; serialize messages and
                # suppress provider retries to avoid wasting its message quota.
                with _D360_LOCK:
                    if msg_id and msg_id in _D360_SEEN:
                        continue
                    if msg_id:
                        _D360_SEEN[msg_id] = True
                        if len(_D360_SEEN) > 1024:
                            _D360_SEEN.popitem(last=False)
                    try:
                        reply = handle("wa:" + str(sender), text.strip())
                        if not isinstance(reply, str) or not reply.strip():
                            reply = "Извините, попробуйте ещё раз."
                    except Exception as exc:
                        print(f"360dialog: bot error ({type(exc).__name__}).", flush=True)
                        reply = "Извините, не удалось ответить. Попробуйте ещё раз."
                    _d360_send(sender, recipient_field, reply)


@app.post("/whatsapp/{token}")
async def whatsapp_360dialog(token: str, request: Request, background_tasks: BackgroundTasks):
    key = _d360_key()
    if not key or not hmac.compare_digest(token, _d360_webhook_token(key)):
        raise HTTPException(status_code=404)
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Invalid event")
    # Acknowledge before the potentially slow Gemini response.
    background_tasks.add_task(_d360_process, data)
    return {"ok": True}
