import os, uuid

PAY_BASE = os.getenv("PAYMENT_BASE_URL", "https://pay.example.com/i/")

def create_payment_intent(amount: float, currency: str, memo: str):
    token = str(uuid.uuid4())[:12]
    return {
        "amount": amount,
        "currency": currency,
        "pay_url": f"{PAY_BASE}{token}",
        "memo": memo
    }
