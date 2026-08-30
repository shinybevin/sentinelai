from flask import Flask, jsonify, request

app = Flask(__name__)


def calculate_total(payload):
    amount = float(payload.get("amount", 100))
    discount = payload.get("discount")
    if discount is None:
        discount = 0.0
    else:
        try:
            discount = float(discount)
        except (ValueError, TypeError):
            discount = 0.0

    return amount - discount


@app.get("/health")
def health():
    return jsonify({"status": "healthy"})


@app.get("/api/payment")
def payment():
    payload = {
        "amount": 100
    }

    total = calculate_total(payload)

    return jsonify({
        "status": "success",
        "total": total
    })


@app.post("/api/payment")
def payment_post():
    payload = request.get_json(silent=True) or {}

    total = calculate_total(payload)

    return jsonify({
        "status": "success",
        "total": total
    })


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
