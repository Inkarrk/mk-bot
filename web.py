import os, bot
from bot import app
from fastapi import Request
from fastapi.responses import HTMLResponse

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
