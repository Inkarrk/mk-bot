import os, re, bot
from collections import Counter
from bot import app
from fastapi import Request
from fastapi.responses import HTMLResponse

DISHES = ["бешбармак", "плов", "донер", "дурум", "пицц", "пиде", "бургер", "ролл", "лагман", "шашлык", "мант", "рамен"]
bot.CUISINE["all"] = list(bot.REST)
old_parse, old_recommend = bot.parse, bot.recommend

def parse(text):
    p = old_parse(text)
    dish = next((d for d in DISHES if d in text.lower()), None)
    if dish: p["dish"], p["cuisine"] = dish, "all"
    elif p.get("cuisine") not in (None, "any"): p["dish"] = ""
    return p

def portions(name):
    low = name.lower()
    m = re.search(r"на (\d+)(?:\s*[-–]\s*(\d+))?", low)
    if m: return int(m[2] or m[1])
    return 2 if "на двоих" in low else 3 if "на троих" in low else 1

def make_set(rest, p):
    items = [m for m in bot.DB["menu"] if m["restaurant"] == rest and m["price_kzt"]]
    if p["no_spicy"]: items = [m for m in items if m["spiciness"] == "неострое"]
    if p["no_dairy"]:
        items = [m for m in items if not bot.DAIRY.search(m["name"] + m["description"] + m["composition"])]
    items = [m for m in items if ("Детское" in m["category"]) == p["kids"]]
    n = max(1, min(int(p["people"] or 1), 30))
    budget = p["budget"] or 5000 * n
    if p.get("dish"):
        found = [m for m in items if p["dish"] in m["name"].lower() and m["price_kzt"] >= 1000]
        if not found: return None
        best = min(found, key=lambda m: m["price_kzt"] / portions(m["name"]))
        cart = [best] * -(-n // portions(best["name"]))
        return cart if sum(m["price_kzt"] for m in cart) <= budget else None
    mains = [m for m in items if not bot.NOT_MAIN.search(m["category"]) and portions(m["name"]) == 1
             and 1200 <= m["price_kzt"] <= budget / n]
    mains.sort(key=lambda m: -m["price_kzt"])
    if not mains: return None
    return [mains[i % min(len(mains), n)] for i in range(n)]

def recommend(st, text):
    reply = old_recommend(st, text)
    if not reply.startswith("Не нашёл"): return reply
    p = {"cuisine": "any", "budget": None, "people": None, "no_spicy": False, "no_dairy": False, "kids": False}
    p.update(st.get("p", {})); p.update(bot.mentioned(bot.parse(text)))
    st["p"], st["step"] = p, "start"
    free = {**p, "budget": 10**9}
    sets = [s for r in bot.CUISINE.get(p["cuisine"], list(bot.REST)) if (s := make_set(r, free))]
    if p.get("dish") and sets:
        cost = min(sum(m["price_kzt"] for m in s) for s in sets)
        return f"В этот бюджет не укладываемся: на {p['people'] or 1} чел. это от {cost} ₸. Напишите новый бюджет или другое блюдо."
    return reply

def lines(items):
    c = Counter((m["name"], m["price_kzt"]) for m in items)
    return "\n".join(f"• {n} × {q} — {pr * q} ₸" if q > 1 else f"• {n} — {pr} ₸" for (n, pr), q in c.items())

bot.parse, bot.make_set, bot.recommend, bot.lines = parse, make_set, recommend, lines

orders = {}
def fake_send(to, body):
    orders["last"] = body
    return True
bot.send = fake_send
os.environ["OPERATOR_PHONE"] = "demo"

PAGE = """<meta charset="utf-8"><meta name="viewport" content="width=device-width">
<body style="font-family:sans-serif;max-width:600px;margin:auto;padding:12px">
<h3>MK Family: AI-гид (демо)</h3><div id="log"></div>
<input id="t" style="width:75%;padding:10px"><button onclick="go()" style="padding:10px">Отправить</button>
<script>
const u = "web" + Date.now();
function add(s){const p=document.createElement("p");p.style.whiteSpace="pre-wrap";p.textContent=s;log.appendChild(p)}
async function go(){
 const text=t.value.trim(); if(!text)return; add("Вы: "+text); t.value="";
 const r=await fetch("/chat",{method:"POST",body:JSON.stringify({user:u,text:text})});
 add("Бот: "+(await r.json()).reply); window.scrollTo(0,9e9)}
t.onkeydown=e=>{if(e.key==="Enter")go()}
</script>"""

@app.get("/")
def page():
    return HTMLResponse(PAGE)

@app.post("/chat")
async def chat(request: Request):
    d = await request.json()
    orders.clear()
    reply = bot.handle(d["user"], d["text"])
    if "last" in orders:
        reply = "Демо: вот заказ для оператора.\n\n" + orders["last"]
    return {"reply": reply}
