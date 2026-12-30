# Entrega automática Pack Figurinhas — Mercado Pago Checkout Pro
# Variáveis de ambiente necessárias no servidor:
#   MP_ACCESS_TOKEN   token de produção do Mercado Pago (nunca no código)
#   BASE_URL          https://seu-dominio.com.br
#   CANAL_400 / CANAL_1000 / CANAL_5000  links dos canais do WhatsApp
import json, os, secrets, sqlite3, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs, urlencode

PLANOS = {
    "400":  {"titulo": "Pack 1.500+ figurinhas com áudio", "preco": 9.90,  "canal": os.environ.get("CANAL_400","")},
    "15000": {"titulo": "Pack 15.000 figurinhas com áudio", "preco": 17.90, "canal": os.environ.get("CANAL_15000",""), "canal2": os.environ.get("CANAL_400","")},
    "15000promo": {"titulo": "Pack 15.000 figurinhas com áudio", "preco": 14.90, "canal": os.environ.get("CANAL_15000",""), "canal2": os.environ.get("CANAL_400","")},
}
TOKEN = os.environ["MP_ACCESS_TOKEN"]
PUBLIC_KEY = os.environ.get("MP_PUBLIC_KEY","")
BASE = os.environ.get("BASE_URL","http://localhost:8000").rstrip("/")
DB = sqlite3.connect("pedidos.db", check_same_thread=False)
DB.execute("CREATE TABLE IF NOT EXISTS pedidos (token TEXT PRIMARY KEY, plano TEXT, payment_id TEXT, pago INTEGER DEFAULT 0)")
try: DB.execute("ALTER TABLE pedidos ADD COLUMN email TEXT")
except Exception: pass
try: DB.execute("ALTER TABLE pedidos ADD COLUMN email_enviado INTEGER DEFAULT 0")
except Exception: pass
DB.commit()
DB.commit()

def mp(method, path, body=None):
    req = urllib.request.Request("https://api.mercadopago.com"+path, method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json", "X-Idempotency-Key": secrets.token_hex(16)})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{e.code} {e.read().decode()[:600]}")

def novo_token(plano):
    return f"{plano}_{secrets.token_urlsafe(18)}"

def plano_do_token(token):
    plano = token.split("_",1)[0] if token else ""
    return plano if plano in PLANOS else None

def _estado_pagamento(token):
    """Confirma no Mercado Pago, sem depender do banco local.

    No plano gratuito do Render o disco é temporário: quando o serviço
    dorme ou reinicia, pedidos.db some. O token carrega o plano e é a
    external_reference do pagamento, então dá para recuperar a entrega
    consultando o Mercado Pago mesmo depois de um restart.
    """
    row = DB.execute("SELECT pago FROM pedidos WHERE token=?",(token,)).fetchone()
    if row and row[0]:
        p = plano_do_token(token)
        if p: enviar_email_acesso(token, p)
        return True, False
    plano = plano_do_token(token)
    if not plano:
        return False, False
    params = urlencode({
        "sort":"date_created", "criteria":"desc",
        "external_reference": token,
        "range":"date_created", "begin_date":"NOW-30DAYS", "end_date":"NOW",
    })
    try:
        busca = mp("GET", f"/v1/payments/search?{params}")
    except Exception as e:
        print("ERRO BUSCA MP:", e, flush=True)
        return False, False
    recusado = False
    for pay in busca.get("results", []):
        if abs(float(pay.get("transaction_amount") or 0) - PLANOS[plano]["preco"]) >= 0.01:
            continue
        if pay.get("status") == "approved":
            DB.execute("INSERT INTO pedidos (token,plano,payment_id,pago) VALUES (?,?,?,1) ON CONFLICT(token) DO UPDATE SET payment_id=excluded.payment_id, pago=1",(token,plano,str(pay.get("id"))))
            DB.commit()
            enviar_email_acesso(token, plano)
            return True, False
        if pay.get("status") in ("rejected", "cancelled"):
            recusado = True
    return False, recusado


def pagamento_aprovado(token):
    return _estado_pagamento(token)[0]


def status_pagamento(token):
    """Estado pro checkout: pago, recusado ou aguardando.

    Antes o /status só dizia pago ou não pago, então quem tinha o Pix
    recusado pelo antifraude do Mercado Pago ficava olhando o QR Code
    para sempre, sem saber que não foi cobrado nem que podia pagar no
    cartão. Agora a página recebe o recusado e mostra esse caminho.
    """
    pago, recusado = _estado_pagamento(token)
    return {"pago": pago, "recusado": recusado}




def enviar_email_acesso(token, plano):
    chave = os.environ.get("RESEND_API_KEY","")
    if not chave: return
    row = DB.execute("SELECT email, email_enviado FROM pedidos WHERE token=?", (token,)).fetchone()
    if not row or not row[0] or row[1]: return
    canal = PLANOS[plano]["canal"]; canal2 = PLANOS[plano].get("canal2","")
    rotulo1 = "ACESSAR PACK 15.000" if canal2 else "ACESSAR PACK 1.500+"
    botoes = f'<p><a href="{canal}" style="display:inline-block;background:#25d366;color:#06281a;font-weight:bold;padding:14px 28px;border-radius:12px;text-decoration:none">{rotulo1}</a></p>'
    if canal2: botoes += f'<p><a href="{canal2}" style="display:inline-block;background:#25d366;color:#06281a;font-weight:bold;padding:14px 28px;border-radius:12px;text-decoration:none">ACESSAR PACK 1.500+</a></p>'
    html = f"""<div style="font-family:Arial,sans-serif;background:#0b141a;color:#e9edef;padding:32px;text-align:center"><p style="color:#25d366;font-weight:bold;letter-spacing:2px">FIGURINHAS COM ÁUDIO</p><p style="color:#aebac1">PAGAMENTO CONFIRMADO</p><h1>Seu acesso está pronto!</h1><p>Olá! Seu pagamento foi confirmado.</p><p>Você comprou <b>{PLANOS[plano]['titulo']}</b>. Toque no botão abaixo para acessar sua coleção no WhatsApp e começar a usar.</p>{botoes}<p style="color:#8696a0;font-size:13px">Guarde este e-mail: ele libera seus acessos.</p></div>"""
    req = urllib.request.Request("https://api.resend.com/emails", method="POST",
        data=json.dumps({"from":"Figurinhas com Áudio <acesso@figscomsom.com.br>","to":[row[0]],"subject":"Pagamento confirmado: seu acesso às figurinhas","html":html}).encode(),
        headers={"Authorization": f"Bearer {chave}", "Content-Type":"application/json", "User-Agent":"figscomsom/1.0"})
    try:
        urllib.request.urlopen(req, timeout=20)
        DB.execute("UPDATE pedidos SET email_enviado=1 WHERE token=?", (token,)); DB.commit()
        print("EMAIL ENVIADO", token, flush=True)
    except Exception as e:
        print("ERRO EMAIL:", e, flush=True)

class H(BaseHTTPRequestHandler):
    def cors(self):
        self.send_header("Access-Control-Allow-Origin","*")
        self.send_header("Access-Control-Allow-Methods","GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers","Content-Type")
    def do_OPTIONS(self):
        self.send_response(204); self.cors(); self.end_headers()
    def send_html(self, html, code=200):
        b = html.encode(); self.send_response(code); self.cors()
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/comprar":
            plano = q.get("plano",[""])[0]
            if plano not in PLANOS: return self.send_html("Plano inválido",400)
            token = novo_token(plano)
            DB.execute("INSERT OR REPLACE INTO pedidos (token,plano) VALUES (?,?)",(token,plano)); DB.commit()
            pref = mp("POST","/checkout/preferences",{
                "items":[{"title":PLANOS[plano]["titulo"],"quantity":1,"unit_price":PLANOS[plano]["preco"],"currency_id":"BRL"}],
                "external_reference": token,
                "notification_url": f"{BASE}/webhook",
                "back_urls":{"success":f"{BASE}/entrega?t={token}","pending":f"{BASE}/entrega?t={token}","failure":f"{BASE}/"},
                "auto_return":"approved",
                "payment_methods":{"excluded_payment_types":[{"id":"ticket"}]},
            })
            self.send_response(302); self.send_header("Location",pref["init_point"]); self.end_headers()
        elif u.path == "/config":
            self.send_response(200); self.cors(); self.send_header("Content-Type","application/json"); self.end_headers()
            self.wfile.write(json.dumps({"public_key": PUBLIC_KEY}).encode())
        elif u.path == "/status":
            token = q.get("t",[""])[0]
            self.send_response(200); self.cors(); self.send_header("Content-Type","application/json"); self.end_headers()
            self.wfile.write(json.dumps(status_pagamento(token)).encode())
        elif u.path == "/entrega":
            token = q.get("t",[""])[0]
            plano = plano_do_token(token)
            if not plano: return self.send_html("Pedido não encontrado.",404)
            pago = pagamento_aprovado(token)
            if pago:
                canal = PLANOS[plano]["canal"]
                canal2 = PLANOS[plano].get("canal2","")
                rotulo1 = "ACESSAR PACK 15.000" if canal2 else "ACESSAR PACK 1.500+"
                botoes = f'<a class="btn" href="{canal}">{rotulo1}</a>' + (f'<a class="btn" href="{canal2}">ACESSAR PACK 1.500+</a>' if canal2 else '')
                titulo = PLANOS[plano]["titulo"]; preco = f"R$ {PLANOS[plano]['preco']:.2f}".replace(".",",")
                self.send_html(f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"><title>Acesso liberado</title><style>*{{margin:0;padding:0;box-sizing:border-box}}body{{font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;background:#0b141a;color:#e9edef;text-align:center}}.wrap{{max-width:520px;margin:0 auto;padding:36px 18px 44px}}h1{{font-size:32px}}.sub{{color:#aebac1;margin:8px 0}}.preco{{font-size:48px;font-weight:800;color:#ffd60a;margin:18px 0}}.card{{background:#12241b;border:1px solid #25d366;border-radius:18px;padding:26px 20px;margin:22px 0}}.card p{{color:#aebac1;margin:10px 0 18px}}.btn{{display:block;background:#25d366;color:#06281a;font-weight:800;font-size:17px;text-decoration:none;padding:16px;border-radius:14px;margin-top:14px;border:0;width:100%;cursor:pointer}}.mini{{color:#8696a0;font-size:13px;margin-top:16px}}</style></head><body><div class="wrap"><h1>Pagamento confirmado!</h1><p class="sub">{titulo} para WhatsApp</p><div class="preco">{preco}</div><p class="sub">Seu acesso ao pack exclusivo está liberado.</p><div class="card"><h2>Salve seu link de acesso</h2><p>Copie e guarde este link para consultar sua compra novamente.</p><button class="btn" onclick="navigator.clipboard.writeText(location.href);this.textContent='LINK COPIADO'">COPIAR LINK DE ACESSO</button><p class="mini">Não compartilhe este link: ele libera seus acessos.</p></div>{botoes}<p class="mini">Guarde o endereço desta página para consultar seu acesso novamente.</p></div></body></html>""")
            else:
                self.send_html("<h1>Aguardando confirmação do pagamento...</h1><p>Se você já pagou no Pix, atualize esta página em alguns segundos.</p><script>setTimeout(()=>location.reload(),5000)</script>")
        elif u.path == "/prova-canal.mp4":
            b = open(os.path.join(os.path.dirname(__file__),"prova-canal.mp4"),"rb").read()
            self.send_response(200); self.send_header("Content-Type","video/mp4"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
        elif u.path == "/prova-animada.gif":
            b = open(os.path.join(os.path.dirname(__file__),"prova-animada.gif"),"rb").read()
            self.send_response(200); self.cors(); self.send_header("Content-Type","image/gif"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
        else:
            self.send_html(open(os.path.join(os.path.dirname(__file__),"site-figurinhas.html"),encoding="utf-8").read())
    def do_POST(self):
        if urlparse(self.path).path == "/pagar-pix":
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
            plano = data.get("plano",""); email = data.get("email","")
            if plano not in PLANOS or "@" not in email:
                return self.send_html(json.dumps({"erro":"dados inválidos"}),400)
            token = novo_token(plano)
            DB.execute("INSERT OR REPLACE INTO pedidos (token,plano,email) VALUES (?,?,?)",(token,plano,email)); DB.commit()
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
            self.send_response(200); self.cors(); self.send_header("Content-Type","application/json"); self.end_headers()
            self.wfile.write(json.dumps({"token":token,"qr_code":tx.get("qr_code"),"qr_base64":tx.get("qr_code_base64")}).encode())
            return
        if urlparse(self.path).path == "/pagar-cartao":
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
            plano = data.get("plano",""); email = (data.get("email") or "").strip().lower()
            card_token = data.get("token",""); metodo = data.get("payment_method_id","")
            if plano not in PLANOS or "@" not in email or not card_token or not metodo:
                return self.send_html(json.dumps({"erro":"dados inválidos"}),400)
            token = novo_token(plano)
            DB.execute("INSERT OR REPLACE INTO pedidos (token,plano,email) VALUES (?,?,?)",(token,plano,email)); DB.commit()
            corpo = {
                "transaction_amount": PLANOS[plano]["preco"],
                "token": card_token,
                "description": PLANOS[plano]["titulo"],
                "installments": 2 if str(data.get("installments"))=="2" else 1,
                "payment_method_id": metodo,
                "payer": {"email": email},
                "external_reference": token,
                "notification_url": f"{BASE}/webhook",
                "statement_descriptor": "FIGSCOMSOM",
            }
            if data.get("issuer_id"): corpo["issuer_id"] = data["issuer_id"]
            if data.get("identification_number"):
                corpo["payer"]["identification"] = {"type": data.get("identification_type") or "CPF", "number": str(data["identification_number"])}
            try:
                pay = mp("POST","/v1/payments",corpo)
            except Exception as e:
                print("ERRO MP CARTAO:", e, flush=True)
                return self.send_html(json.dumps({"erro":"Não foi possível processar o cartão agora. Confira os dados ou pague no Pix."}),502)
            status = pay.get("status"); detalhe = pay.get("status_detail","")
            print("CARTAO", token, status, detalhe, flush=True)
            if status == "approved":
                DB.execute("UPDATE pedidos SET pago=1, payment_id=? WHERE token=?",(str(pay.get("id")),token)); DB.commit()
                enviar_email_acesso(token, plano)
            self.send_response(200); self.cors(); self.send_header("Content-Type","application/json"); self.end_headers()
            self.wfile.write(json.dumps({"token":token,"status":status,"status_detail":detalhe}).encode())
            return
        if urlparse(self.path).path != "/webhook": return self.send_html("ok",404)
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
        pid = (data.get("data") or {}).get("id")
        if pid and data.get("type") == "payment":
            pay = mp("GET", f"/v1/payments/{pid}")
            if pay.get("status") == "approved":
                ref = pay.get("external_reference") or ""
                DB.execute("UPDATE pedidos SET pago=1, payment_id=? WHERE token=?",(str(pid),ref)); DB.commit()
                plano_ref = plano_do_token(ref)
                if plano_ref: enviar_email_acesso(ref, plano_ref)
        self.send_html("ok")
    def log_message(self,*a): pass

if __name__ == "__main__":
    HTTPServer(("0.0.0.0", int(os.environ.get("PORT",8000))), H).serve_forever()
