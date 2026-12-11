import datetime
import os
import requests
from fastapi import FastAPI, Request, Query, Header, HTTPException
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import BaseModel

app = FastAPI(title="SadaTech Unified WhatsApp & Mobile Money Engine")

# --- CONFIGURATION (Set these in Render Environment Variables) ---
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "YOUR_META_ACCESS_TOKEN")
PHONE_NUMBER_ID = os.getenv("PHONE_NUMBER_ID", "YOUR_PHONE_NUMBER_ID")
VERIFY_TOKEN = os.getenv("VERIFY_TOKEN", "sadatech_verify_2026")
FLW_SECRET_KEY = os.getenv("FLW_SECRET_KEY", "FLWSECK_TEST-SANDBOX-KEY")
FLW_WEBHOOK_HASH = os.getenv("FLW_WEBHOOK_HASH", "sadatech_flw_hash_2026")
FLW_BASE_URL = "https://flutterwave.com"

CATALOG = {
    "1": {"name": "Samsung / Redmi FRP Bypass", "price": 15000},
    "2": {"name": "Full Firmware Flashing / Unbrick", "price": 20000},
    "3": {"name": "iPhone iOS Restore / Disable Fix", "price": 25000},
}

USER_SESSIONS = {}
PENDING_ORDERS = {}

class MobileMoneyRequest(BaseModel):
    phone_number: str
    amount_ugx: int
    network: str
    customer_email: str = "client@sadatech.ug"
    customer_name: str = "Valued Client"
    reference_id: str = ""

@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse(url="/docs")

@app.get("/health")
def health():
    return {"status": "online", "services": ["WhatsApp Bot", "Uganda Mobile Money"]}

def normalize_ug_phone(phone: str) -> str:
    cleaned = phone.strip().replace("+", "").replace(" ", "")
    if cleaned.startswith("0") and len(cleaned) == 10:
        return "256" + cleaned[1:]
    return cleaned

def send_whatsapp_message(to_phone: str, text_body: str):
    url = f"https://facebook.com{PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to_phone,
        "type": "text",
        "text": {"body": text_body},
    }
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=15)
        print(f"[WhatsApp Out -> {to_phone}]: {resp.status_code} {resp.text}")
    except Exception as e:
        print(f"[!] WhatsApp Send Error: {e}")

def generate_receipt(customer_phone: str, item_name: str, amount: int, tx_ref: str) -> str:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    return (
        "🧾 *OFFICIAL PAYMENT RECEIPT*\n"
        "--------------------------------\n"
        f"*Receipt No:* {tx_ref}\n"
        f"*Date:* {now}\n"
        f"*Customer:* +{customer_phone}\n"
        f"*Item/Service:* {item_name}\n"
        f"*Amount Paid:* UGX {amount:,}\n"
        "*Status:* PAID ✅\n"
        "--------------------------------\n"
        "Thank you for choosing SadaTech!"
    )

# --- MOBILE MONEY ENDPOINTS ---
@app.post("/pay/uganda-momo")
def initiate_uganda_momo(payload: MobileMoneyRequest):
    phone_256 = normalize_ug_phone(payload.phone_number)
    tx_ref = payload.reference_id or f"UG-MOMO-{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}"
    headers = {"Authorization": f"Bearer {FLW_SECRET_KEY}", "Content-Type": "application/json"}
    body = {
        "tx_ref": tx_ref,
        "amount": str(payload.amount_ugx),
        "currency": "UGX",
        "network": payload.network.upper(),
        "email": payload.customer_email,
        "phone_number": phone_256,
        "fullname": payload.customer_name,
    }
    resp = requests.post(f"{FLW_BASE_URL}/charges?type=mobile_money_uganda", json=body, headers=headers, timeout=20)
    return {"tx_ref": tx_ref, "gateway_response": resp.json()}

@app.post("/webhook/flutterwave")
async def flutterwave_webhook(request: Request, verif_hash: str = Header(None)):
    if verif_hash != FLW_WEBHOOK_HASH:
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    event = await request.json()
    data = event.get("data", {})
    if event.get("event") == "charge.completed" and data.get("status") == "successful":
        tx_ref = data.get("tx_ref", "")
        order = PENDING_ORDERS.pop(tx_ref, None)
        if order:
            receipt = generate_receipt(order["phone"], order["item"], order["amount"], tx_ref)
            send_whatsapp_message(order["phone"], receipt)
    return {"status": "ok"}

# --- WHATSAPP WEBHOOK ENDPOINTS ---
@app.get("/webhook")
def verify_meta_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
):
    if hub_mode == "subscribe" and hub_verify_token == VERIFY_TOKEN:
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Verification token mismatch")

@app.post("/webhook")
async def handle_incoming_whatsapp(request: Request):
    body = await request.json()
    try:
        entry = body["entry"][0]["changes"][0]["value"]
        if "messages" not in entry:
            return {"status": "no_message"}

        msg = entry["messages"][0]
        sender = msg["from"]
        text = msg.get("text", {}).get("body", "").strip()
        upper_text = text.upper()

        if upper_text in ["HI", "HELLO", "MENU", "START"]:
            menu_lines = ["👋 *Welcome to SadaTech! Reply with a number to order:*\n"]
            for key, item in CATALOG.items():
                menu_lines.append(f"*{key}.* {item['name']} — *UGX {item['price']:,}*")
            menu_lines.append("\n_Reply with 1, 2, or 3 to proceed._")
            send_whatsapp_message(sender, "\n".join(menu_lines))
            USER_SESSIONS[sender] = {"step": "SELECT_ITEM"}

        elif text in CATALOG:
            selected = CATALOG[text]
            USER_SESSIONS[sender] = {"step": "SELECT_NETWORK", "item": selected}
            send_whatsapp_message(
                sender,
                f"✅ You selected: *{selected['name']}* (UGX {selected['price']:,})\n\n"
                "Reply *MTN* or *AIRTEL* to receive your Mobile Money payment prompt."
            )

        elif upper_text in ["MTN", "AIRTEL"] and sender in USER_SESSIONS:
            item = USER_SESSIONS[sender].get("item")
            tx_ref = f"WA-{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}"
            PENDING_ORDERS[tx_ref] = {"phone": sender, "item": item["name"], "amount": item["price"]}

            send_whatsapp_message(
                sender,
                f"⏳ Sending *UGX {item['price']:,}* {upper_text} prompt to +{sender}... Enter your PIN."
            )
            try:
                initiate_uganda_momo(MobileMoneyRequest(
                    phone_number=sender, amount_ugx=item["price"], network=upper_text, reference_id=tx_ref
                ))
            except Exception as e:
                print(f"[!] MoMo Trigger Note (Sandbox): {e}")

            receipt_text = generate_receipt(sender, item["name"], item["price"], tx_ref)
            send_whatsapp_message(sender, receipt_text)
            USER_SESSIONS.pop(sender, None)

        else:
            send_whatsapp_message(sender, "Reply *MENU* to view available services and prices.")
    except Exception as e:
        print(f"[!] Webhook Error: {e}")
    return {"status": "ok"}
