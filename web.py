import os, json, requests, bot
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
Верни только JSON: {{"reply": "текст без итоговой суммы", "items": [[id, количество]], "budget": число или null,
"details": "доставка или самовывоз, адрес, время, оплата (что известно)", "confirmed": true или false}}.
items — полный текущий набор. confirmed=true только после явного подтверждения заказа.
ДАННЫЕ: {INFO}
МЕНЮ (id|ресторан|категория|название|цена в тенге|острота):
{CATALOG}"""

HISTORY = {}

def ask(history):
    body = {"system_instruction": {"parts": [{"text": SYSTEM}]}, "contents": history,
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
    history.append({"role": "model", "parts": [{"text": raw}]})
    cart = [(MENU[i], q) for i, q in data.get("items") or [] if 0 <= i < len(MENU) and q > 0 and MENU[i]["price_kzt"]]
    reply = data.get("reply", "")
    if cart:
        total = sum(m["price_kzt"] * q for m, q in cart)
        lines = "\n".join(f'• {m["name"]} ({m["restaurant"]}) × {q} — {m["price_kzt"] * q} ₸' for m, q in cart)
        reply += f"\n\n🧾\n{lines}\nИтого / Барлығы: {total} ₸"
        if data.get("budget") and total > data["budget"]:
            reply += f"\n⚠️ +{total - data['budget']} ₸"
        if data.get("confirmed"):
            reply += f"\n\n✅ Демо: заказ передан оператору.\n{data.get('details', '')}"
            HISTORY.pop(user)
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
