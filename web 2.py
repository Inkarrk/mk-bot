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
