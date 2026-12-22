# Entrega automática Pack Figurinhas — Mercado Pago Checkout Pro
# Variáveis de ambiente necessárias no servidor:
#   MP_ACCESS_TOKEN   token de produção do Mercado Pago (nunca no código)
#   BASE_URL          https://seu-dominio.com.br
#   CANAL_400 / CANAL_1000 / CANAL_5000  links dos canais do WhatsApp
import json, os, secrets, sqlite3, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs, urlencode

PLANOS = {
    "400":  {"titulo": "Pack 400+ figurinhas com áudio", "preco": 9.90,  "canal": os.environ.get("CANAL_400","")},
    "1000": {"titulo": "Pack 1.000+ figurinhas com áudio", "preco": 14.90, "canal": os.environ.get("CANAL_1000","")},
    "5000": {"titulo": "Pack 5.000 figurinhas com áudio", "preco": 24.90, "canal": os.environ.get("CANAL_5000","")},
}
TOKEN = os.environ["MP_ACCESS_TOKEN"]
BASE = os.environ.get("BASE_URL","http://localhost:8000").rstrip("/")
DB = sqlite3.connect("pedidos.db", check_same_thread=False)
DB.execute("CREATE TABLE IF NOT EXISTS pedidos (token TEXT PRIMARY KEY, plano TEXT, payment_id TEXT, pago INTEGER DEFAULT 0)")
DB.commit()

def mp(method, path, body=None):
    req = urllib.request.Request("https://api.mercadopago.com"+path, method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json", "X-Idempotency-Key": secrets.token_hex(16)})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{e.code} {e.read().decode()[:600]}")

def novo_token(plano):
    return f"{plano}_{secrets.token_urlsafe(18)}"

def plano_do_token(token):
    plano = token.split("_",1)[0] if token else ""
    return plano if plano in PLANOS else None

def pagamento_aprovado(token):
    """Confirma no Mercado Pago, sem depender do banco local.

    No plano gratuito do Render o disco é temporário: quando o serviço
    dorme ou reinicia, pedidos.db some. O token carrega o plano e é a
    external_reference do pagamento, então dá para recuperar a entrega
    consultando o Mercado Pago mesmo depois de um restart.
    """
    row = DB.execute("SELECT pago FROM pedidos WHERE token=?",(token,)).fetchone()
    if row and row[0]:
        return True
    plano = plano_do_token(token)
    if not plano:
        return False
    params = urlencode({
        "sort":"date_created", "criteria":"desc",
        "external_reference": token,
        "range":"date_created", "begin_date":"NOW-30DAYS", "end_date":"NOW",
    })
    try:
        busca = mp("GET", f"/v1/payments/search?{params}")
    except Exception as e:
        print("ERRO BUSCA MP:", e, flush=True)
        return False
    for pay in busca.get("results", []):
        if pay.get("status") == "approved" and abs(float(pay.get("transaction_amount") or 0) - PLANOS[plano]["preco"]) < 0.01:
            DB.execute("INSERT OR REPLACE INTO pedidos VALUES (?,?,?,1)",(token,plano,str(pay.get("id"))))
            DB.commit()
            return True
    return False


class H(BaseHTTPRequestHandler):
    def send_html(self, html, code=200):
        b = html.encode(); self.send_response(code)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/comprar":
            plano = q.get("plano",[""])[0]
            if plano not in PLANOS: return self.send_html("Plano inválido",400)
            token = novo_token(plano)
            DB.execute("INSERT INTO pedidos VALUES (?,?,NULL,0)",(token,plano)); DB.commit()
            pref = mp("POST","/checkout/preferences",{
                "items":[{"title":PLANOS[plano]["titulo"],"quantity":1,"unit_price":PLANOS[plano]["preco"],"currency_id":"BRL"}],
                "external_reference": token,
                "notification_url": f"{BASE}/webhook",
                "back_urls":{"success":f"{BASE}/entrega?t={token}","pending":f"{BASE}/entrega?t={token}","failure":f"{BASE}/"},
                "auto_return":"approved",
                "payment_methods":{"excluded_payment_types":[{"id":"ticket"}]},
            })
            self.send_response(302); self.send_header("Location",pref["init_point"]); self.end_headers()
        elif u.path == "/status":
            token = q.get("t",[""])[0]
            self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers()
            self.wfile.write(json.dumps({"pago": pagamento_aprovado(token)}).encode())
        elif u.path == "/entrega":
            token = q.get("t",[""])[0]
            plano = plano_do_token(token)
            if not plano: return self.send_html("Pedido não encontrado.",404)
            pago = pagamento_aprovado(token)
            if pago:
                canal = PLANOS[plano]["canal"]
                self.send_html(f"<h1>Pagamento confirmado!</h1><p>Toque para entrar no seu canal:</p><a href='{canal}'>Entrar no canal do WhatsApp</a><p>Guarde este link de entrega.</p>")
            else:
                self.send_html("<h1>Aguardando confirmação do pagamento...</h1><p>Se você já pagou no Pix, atualize esta página em alguns segundos.</p><script>setTimeout(()=>location.reload(),5000)</script>")
        else:
            self.send_html(open(os.path.join(os.path.dirname(__file__),"site-figurinhas.html"),encoding="utf-8").read())
    def do_POST(self):
        if urlparse(self.path).path == "/pagar-pix":
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
            plano = data.get("plano",""); email = data.get("email","")
            if plano not in PLANOS or "@" not in email:
                return self.send_html(json.dumps({"erro":"dados inválidos"}),400)
            token = novo_token(plano)
            DB.execute("INSERT INTO pedidos VALUES (?,?,NULL,0)",(token,plano)); DB.commit()
            try:
                pay = mp("POST","/v1/payments",{
                "transaction_amount": PLANOS[plano]["preco"],
                "description": PLANOS[plano]["titulo"],
                "payment_method_id": "pix",
                "payer": {"email": email},
                "external_reference": token,
                "notification_url": f"{BASE}/webhook",
                })
            except Exception as e:
                print("ERRO MP:", e, flush=True)
                return self.send_html(json.dumps({"erro":str(e)[:300]}),502)
            tx = pay.get("point_of_interaction",{}).get("transaction_data",{})
            if not tx.get("qr_code"):
                print("ERRO MP:", json.dumps(pay)[:800], flush=True)
            self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers()
            self.wfile.write(json.dumps({"token":token,"qr_code":tx.get("qr_code"),"qr_base64":tx.get("qr_code_base64")}).encode())
            return
        if urlparse(self.path).path != "/webhook": return self.send_html("ok",404)
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
        pid = (data.get("data") or {}).get("id")
        if pid and data.get("type") == "payment":
            pay = mp("GET", f"/v1/payments/{pid}")
            if pay.get("status") == "approved":
                DB.execute("UPDATE pedidos SET pago=1, payment_id=? WHERE token=?",(str(pid),pay.get("external_reference"))); DB.commit()
        self.send_html("ok")
    def log_message(self,*a): pass

if __name__ == "__main__":
    HTTPServer(("0.0.0.0", int(os.environ.get("PORT",8000))), H).serve_forever()
