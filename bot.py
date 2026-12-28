import os, re, json, requests
from fastapi import FastAPI, Request, Response

DB = json.load(open("menu.json", encoding="utf-8"))
REST = {r["name"]: r for r in DB["restaurants"]}
S = {}  # состояние диалогов (для прототипа в памяти)

CUISINE = {
 "asian": ["Wok Point", "Afsona Family"], "turkish": ["Taksim Fast Food", "NAN Cakes&Bakes"],
 "kazakh": ["Sarqyt"], "eastern": ["AFSONA", "Afsona Family"], "fastfood": ["Friday", "Taksim Fast Food"],
 "european": ["Traveler's Coffee", "NAN Cakes&Bakes"], "any": list(REST)}
WORDS = {"asian": "азиат|вок|ролл|суши|рамен", "turkish": "турец|донер|дурум|пиде", "kazakh": "казах|бешбармак|қазақ|ұлттық",
 "eastern": "восточ|плов|лагман|шашлык", "fastfood": "фастфуд|бургер|крылышк", "european": "европ|паст|кофе|завтрак"}
NOT_MAIN = re.compile("напит|десерт|пахлава|соус|хлеб|гарнир|снеки|выпечка|закуск|салат|тесто|сладк|сладост|чай|компани|завтрак", re.I)
DAIRY = re.compile("сыр|сливк|сливоч|молок|молоч|сметан|йогурт|айран|моцарел|пармезан|чеддер|крем|латте|капучино|творо|курт", re.I)

def parse_rules(t):
    t = t.lower()
    p = {"cuisine": next((k for k, v in WORDS.items() if re.search(v, t)), "any")}
    b = re.search(r"(\d[\d ]{2,})\s*(?:₸|тг|тенге)?", t)
    p["budget"] = int(b[1].replace(" ", "")) if b else None
    n = re.search(r"(?:нас|на)\s+(\d{1,2})\b", t)
    words = {"двое": 2, "двоих": 2, "трое": 3, "троих": 3, "четверо": 4, "четверых": 4}
    p["people"] = int(n[1]) if n else next((v for k, v in words.items() if k in t), None)
    p["no_spicy"] = bool(re.search("без остр|не остр|неостр", t))
    p["no_dairy"] = bool(re.search("без молоч|без молок|лактоз", t))
    p["kids"] = bool(re.search("детск|ребен|ребён", t))
    return p

def mentioned(p):
    return {k: v for k, v in p.items() if v not in (None, False, "any")}

def parse(t):
    key = os.getenv("ANTHROPIC_API_KEY")
    base = parse_rules(t)
    if not key: return base
    prompt = ('Верни только JSON: {"cuisine": "asian|turkish|kazakh|eastern|fastfood|european|any", '
              '"budget": число|null, "people": число|null, "no_spicy": bool, "no_dairy": bool, "kids": bool}. '
              'Учитывай настроение и казахский язык. Что гость не называл, ставь null. Сообщение гостя: ' + t)
    try:
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=20,
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
            json={"model": os.getenv("MODEL", "claude-haiku-5-5"), "max_tokens": 300,
                  "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        txt = "".join(c.get("text", "") for c in r.json()["content"])
        ai = json.loads(re.search(r"\{.*\}", txt, re.S)[0])
        base.update(mentioned({k: v for k, v in ai.items() if k in base}))
    except Exception as e:
        print("LLM:", e)
    return base

def make_set(name, p):
    items = [m for m in DB["menu"] if m["restaurant"] == name and m["price_kzt"]]
    if p["no_spicy"]: items = [m for m in items if m["spiciness"] == "неострое"]
    if p["no_dairy"]:
        items = [m for m in items if not DAIRY.search(" ".join([m["name"], m["description"], m["composition"]]))]
    mains = [m for m in items if not NOT_MAIN.search(m["category"]) and m["price_kzt"] >= 1200
             and ("Детское" in m["category"]) == p["kids"]]
    n = max(1, min(int(p["people"] or 1), 20))
    share = (p["budget"] or 5000 * n) / n
    mains = sorted([m for m in mains if m["price_kzt"] <= share], key=lambda m: -m["price_kzt"])
    if not mains: return None
    return [mains[i % min(len(mains), n)] for i in range(n)]

def total(st): return sum(m["price_kzt"] for m in st["cart"])

def lines(items):
    return "\n".join(f"• {m['name']} — {m['price_kzt']} ₸" for m in items)

def recommend(st, text):
    new = mentioned(parse(text))
    p = {"cuisine": "any", "budget": None, "people": None, "no_spicy": False, "no_dairy": False, "kids": False}
    p.update(st.get("p", {})); p.update(new)
    opts = [(n, s) for n in CUISINE.get(p["cuisine"], list(REST)) if (s := make_set(n, p))][:2]
    if not opts: return "Не нашёл вариант под эти условия. Напишите другой бюджет или кухню."
    st.update(step="choose", opts=opts, p=p)
    out = []
    for i, (n, s) in enumerate(opts, 1):
        br = REST[n]["branches"][0]["address"].split(",")[0]
        why = f"{REST[n]['cuisine']}, {br}" + (", укладывается в бюджет" if p["budget"] else "")
        out.append(f"{i}) {n} ({why})\n{lines(s)}\nИтого: {sum(m['price_kzt'] for m in s)} ₸")
    head = "Здравствуйте! " if re.search("сәлем|салем|привет|здравств", text.lower()) else ""
    if new.get("no_spicy"):
        hot = [m["name"] for m in DB["menu"] if m["restaurant"] == opts[0][0] and m["spiciness"] == "острое"][:2]
        head += "Подобрал только неострые по меню, оператор подтвердит." + (f" Не советую: {', '.join(hot)}, они острые." if hot else "") + "\n\n"
    warn = "\n\n⚠️ Состав на сайте неполный. Про аллергию и молочное уточнит оператор." if p["no_dairy"] else ""
    return head + "\n\n".join(out) + warn + "\n\nОформляем? Напишите номер варианта или пожелания."

def threshold(st):
    suburb = any(x.lower() in st.get("address", "").lower() for x in DB["delivery"]["suburb"])
    return DB["delivery"]["free_from_suburb_kzt" if suburb else "free_from_city_kzt"]

def upsell(st):
    gap = threshold(st) - total(st)
    if gap <= 0 or gap > 2500 or "offer" in st: return ""
    items = [m for m in DB["menu"] if m["restaurant"] == st["rest"] and m["price_kzt"] >= gap
             and (not st["p"]["no_spicy"] or m["spiciness"] == "неострое")
             and (not st["p"]["no_dairy"] or not DAIRY.search(m["name"] + m["description"] + m["composition"]))]
    if not items: return ""
    st["offer"] = min(items, key=lambda m: ("фри" not in m["name"].lower(), m["price_kzt"]))
    return (f"\nДо бесплатной доставки не хватает {gap} ₸. Добавить «{st['offer']['name']}» "
            f"за {st['offer']['price_kzt']} ₸? Напишите «добавь».")

def details(st, t):
    low = t.lower()
    if "достав" in low: st["delivery"] = True
    elif "самовывоз" in low or "заберу" in low: st["delivery"] = False
    tm = re.search(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b", t)
    if tm: st["time"] = tm[0]
    pay = re.search(r"налич\w*|карт(?:а|ой)\b|kaspi|каспи", low)
    if pay: st["pay"] = pay[0]

def ask_next(st):
    if "delivery" not in st: return "Доставка или самовывоз?"
    need = []
    if st["delivery"] and "address" not in st: need.append("адрес")
    if "time" not in st: need.append("время (например, 19:00)")
    if "pay" not in st: need.append("способ оплаты (наличные, карта, Kaspi)")
    if need:
        return "Напишите " + ", ".join(need) + "." + (upsell(st) if st["delivery"] else "")
    st["step"] = "confirm"
    br = REST[st["rest"]]["branches"][0]
    fee = ""
    if st["delivery"]:
        fee = "\nДоставка: бесплатно" if total(st) >= threshold(st) else f"\nДоставка: от {DB['delivery']['courier_from_kzt']} ₸"
    where = st["address"] if st["delivery"] else "самовывоз, " + br["address"]
    st["summary"] = (f"{st['rest']} ({br['opens']}–{br['closes']})\n{lines(st['cart'])}\nБлюда: {total(st)} ₸{fee}\n"
                     f"Куда: {where}\nВремя: {st['time']}\nОплата: {st['pay']}")
    return st["summary"] + (upsell(st) if st["delivery"] else "") + "\n\nИтог подтвердит оператор. Напишите «да» для отправки."

def handle(user, text):
    st = S.setdefault(user, {"step": "start"})
    t = text.strip(); low = t.lower(); step = st["step"]
    if low in ("отмена", "заново"):
        S.pop(user); return "Начнём заново. Что хотите заказать?"
    if step == "choose":
        yes = re.match(r"(\d+$|да\b|ок\b|иә|оформ|доставк|самовывоз)", low)
        if yes:
            i = int(t) - 1 if t.isdigit() else 0
            if not 0 <= i < len(st["opts"]): return "Нет такого варианта."
            st["rest"], cart = st["opts"][i]; st["cart"] = list(cart); st["step"] = "details"
            details(st, t); return ask_next(st)
    if step in ("details", "confirm"):
        if low.startswith("добав") and st.get("offer"):
            st["cart"].append(st["offer"]); st["offer"] = None; return ask_next(st)
        if step == "confirm" and low in ("да", "иә"):
            p = st["p"]
            order = f"Новый заказ от +{user}\n{st['summary']}\nБез острого: {p['no_spicy']}, без молочного: {p['no_dairy']}"
            op = os.getenv("OPERATOR_PHONE")
            if op:
                if not send(op, order): return "Не удалось передать заказ. Напишите «да» ещё раз."
            else: print(order)
            S.pop(user); return "Заказ передан оператору. Рахмет!"
        before = (st.get("delivery"), st.get("time"), st.get("pay"))
        details(st, t)
        if st.get("delivery") and "address" not in st:
            rest = re.sub(r"(?i)доставк\w*|\bк?\s*\d{1,2}[:.]\d\d|налич\w*|карт(?:а|ой)\b|kaspi|каспи|оплата|\bок\b", "", t).strip(" ,.")
            if re.search(r"\d|ул|мкр|проспект|пр\.", rest.lower()): st["address"] = rest
        return ask_next(st)
    return recommend(st, t)

def send(to, body):
    if to.startswith("77"): to = "78" + to[1:]
    r = requests.post(f"https://graph.facebook.com/{os.getenv('GRAPH_VERSION','v23.0')}/{os.environ['PHONE_ID']}/messages",
        headers={"Authorization": "Bearer " + os.environ["WA_TOKEN"]}, timeout=20,
        json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": body[:4000]}})
    if not r.ok: print(r.text)
    return r.ok

app = FastAPI()

@app.get("/webhook")
def verify(request: Request):
    q = request.query_params
    if q.get("hub.verify_token") == os.getenv("VERIFY_TOKEN"):
        return Response(q.get("hub.challenge"))
    return Response(status_code=403)

@app.post("/webhook")
async def incoming(request: Request):
    data = await request.json()
    print(data, flush=True)
    for e in data.get("entry", []):
        for c in e.get("changes", []):
            for m in c["value"].get("messages", []):
                if m["type"] == "text":
                    send(m["from"], handle(m["from"], m["text"]["body"]))
    return {"ok": True}

if __name__ == "__main__":
    while True: print(handle("test", input("> ")))
