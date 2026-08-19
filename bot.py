import os
import time
import json
import requests

# ===== ЖЁСТКО ПРОПИСЫВАЕМ ВСЁ ЗДЕСЬ =====
TOKEN = "1780308850:7iFSHaVesu0eKMA0-X3458PQ-yZbEp7Rzhm"   # СВОЙ ТОКЕН
CHANNEL_ID = "@getgems"   # СВОЙ КАНАЛ (можно @username или числовой ID)
MODERATOR_USERNAME = "@Lezg1n_mng"  # Модератор

BASE = f"https://catup.lol/bot{TOKEN}"  # Если CatyGram использует другой URL - поменяй

# ===== ДАЛЬШЕ ВЕСЬ КОД БЕЗ ИЗМЕНЕНИЙ =====
def get_moderator_id():
    resp = requests.get(f"{BASE}/getChat", params={"chat_id": MODERATOR_USERNAME}).json()
    if resp.get("ok"):
        return resp["result"]["id"]
    else:
        raise ValueError(f"Не найден {MODERATOR_USERNAME}")

MODERATOR_ID = get_moderator_id()
pending_posts = {}
waiting_reason = {}
payment_confirmations = {}

def api_request(method, params):
    try:
        r = requests.get(f"{BASE}/{method}", params=params, timeout=10)
        return r.json()
    except Exception as e:
        print(f"API error: {e}")
        return {"ok": False, "description": str(e)}

def send_message(chat_id, text, reply_markup=None):
    params = {"chat_id": chat_id, "text": text}
    if reply_markup:
        params["reply_markup"] = json.dumps(reply_markup)
    return api_request("sendMessage", params)

def answer_callback(callback_id, text=None, show_alert=False):
    params = {"callback_query_id": callback_id}
    if text:
        params["text"] = text
        params["show_alert"] = show_alert
    return api_request("answerCallbackQuery", params)

def copy_message(chat_id, from_chat_id, message_id, caption=None):
    params = {"chat_id": chat_id, "from_chat_id": from_chat_id, "message_id": message_id}
    if caption:
        params["caption"] = caption
    return api_request("copyMessage", params)

def get_user_link(user_id):
    resp = api_request("getChat", {"chat_id": user_id})
    if resp.get("ok"):
        user = resp["result"]
        if user.get("username"):
            return f"@{user['username']}"
        else:
            return f"[пользователь](tg://user?id={user_id})"
    return f"пользователь {user_id}"

def send_invoice_to_user(chat_id, fwd_msg_id):
    keyboard = {"inline_keyboard": [[{"text": "✅ Я оплатил", "callback_data": f"paid_{fwd_msg_id}"}]]}
    text = (f"📌 Для публикации оплатите 100 звёзд на {MODERATOR_USERNAME}.\n"
            "После перевода нажмите кнопку ниже.")
    send_message(chat_id, text, reply_markup=keyboard)

def handle_update(update):
    if "message" in update:
        msg = update["message"]
        chat_id = msg["chat"]["id"]
        user_id = msg.get("from", {}).get("id")
        bot_info = api_request("getMe", {})
        if bot_info.get("ok") and user_id == bot_info["result"]["id"]:
            return
        if chat_id == MODERATOR_ID and chat_id in waiting_reason:
            data = waiting_reason[chat_id]
            if msg.get("text") == "/cancel":
                del waiting_reason[chat_id]
                send_message(chat_id, "Отменено.")
                return
            reason = msg.get("text")
            if not reason:
                send_message(chat_id, "Напишите причину.")
                return
            send_message(data["chat_id_author"], f"❌ Отклонено.\nПричина: {reason}")
            fwd_id = data["fwd_msg_id"]
            pending_posts.pop(fwd_id, None)
            payment_confirmations.pop(fwd_id, None)
            del waiting_reason[chat_id]
            send_message(chat_id, "✅ Готово.")
            return
        if chat_id != MODERATOR_ID:
            forward = api_request("forwardMessage", {
                "chat_id": MODERATOR_ID,
                "from_chat_id": chat_id,
                "message_id": msg["message_id"]
            })
            if not forward.get("ok"):
                send_message(chat_id, "Ошибка отправки.")
                return
            fwd_msg_id = forward["result"]["message_id"]
            pending_posts[fwd_msg_id] = {
                "user_id": user_id,
                "chat_id": chat_id,
                "msg_id": msg["message_id"],
                "status": "pending"
            }
            keyboard = {
                "inline_keyboard": [
                    [{"text": "✅ Одобрить", "callback_data": f"approve_{fwd_msg_id}"},
                     {"text": "❌ Отклонить", "callback_data": f"reject_{fwd_msg_id}"}]
                ]
            }
            send_message(MODERATOR_ID, "📩 Новая заявка:", reply_markup=keyboard)
            send_message(chat_id, "✅ Пост ушёл на модерацию.")
            return
    elif "callback_query" in update:
        cb = update["callback_query"]
        cb_id = cb["id"]
        data = cb["data"]
        user_id = cb["from"]["id"]
        parts = data.split("_", 1)
        action = parts[0]
        fwd_msg_id = int(parts[1]) if len(parts) > 1 else None
        if action == "paid" and fwd_msg_id:
            post = pending_posts.get(fwd_msg_id)
            if not post or post["status"] != "awaiting_payment":
                answer_callback(cb_id, "❌ Нельзя оплатить.", True)
                return
            payment_confirmations[fwd_msg_id] = user_id
            keyboard = {
                "inline_keyboard": [
                    [{"text": "✅ Подтвердить оплату", "callback_data": f"confirm_pay_{fwd_msg_id}"},
                     {"text": "❌ Отклонить", "callback_data": f"deny_pay_{fwd_msg_id}"}]
                ]
            }
            send_message(MODERATOR_ID, f"💰 Пользователь заявил об оплате.", reply_markup=keyboard)
            answer_callback(cb_id, "✅ Отправлено на проверку.")
            post["status"] = "paid"
            return
        if user_id != MODERATOR_ID:
            answer_callback(cb_id, "⛔ Не модератор.", True)
            return
        if action == "approve" and fwd_msg_id:
            post = pending_posts.get(fwd_msg_id)
            if not post or post["status"] != "pending":
                answer_callback(cb_id, "❌ Ошибка.", True)
                return
            post["status"] = "awaiting_payment"
            send_invoice_to_user(post["chat_id"], fwd_msg_id)
            answer_callback(cb_id, "💰 Счёт отправлен.")
            return
        if action == "reject" and fwd_msg_id:
            post = pending_posts.get(fwd_msg_id)
            if not post:
                answer_callback(cb_id, "❌ Нет заявки.", True)
                return
            answer_callback(cb_id, "✏️ Причина:")
            waiting_reason[MODERATOR_ID] = {"fwd_msg_id": fwd_msg_id, "chat_id_author": post["chat_id"]}
            send_message(MODERATOR_ID, "Введите причину (или /cancel):")
            return
        if action == "confirm_pay" and fwd_msg_id:
            post = pending_posts.get(fwd_msg_id)
            if not post or post["status"] != "paid":
                answer_callback(cb_id, "❌ Нет оплаты.", True)
                return
            user_link = get_user_link(post["user_id"])
            copy_resp = copy_message(CHANNEL_ID, post["chat_id"], post["msg_id"],
                                     caption=f"📢 Пост от {user_link}:")
            if copy_resp.get("ok"):
                answer_callback(cb_id, "✅ Опубликовано!")
                send_message(post["chat_id"], "✅ Пост в канале!")
                pending_posts.pop(fwd_msg_id, None)
                payment_confirmations.pop(fwd_msg_id, None)
            else:
                answer_callback(cb_id, f"❌ Ошибка: {copy_resp.get('description')}", True)
            return
        if action == "deny_pay" and fwd_msg_id:
            post = pending_posts.get(fwd_msg_id)
            if not post:
                answer_callback(cb_id, "❌ Нет заявки.", True)
                return
            send_message(post["chat_id"], "❌ Оплата не подтверждена.")
            pending_posts.pop(fwd_msg_id, None)
            payment_confirmations.pop(fwd_msg_id, None)
            answer_callback(cb_id, "✅ Отклонено.")
            return

def main():
    offset = 0
    print(f"✅ Бот запущен. Модератор: {MODERATOR_USERNAME} (ID: {MODERATOR_ID})")
    while True:
        try:
            resp = api_request("getUpdates", {"offset": offset, "timeout": 30})
            if resp.get("ok"):
                for upd in resp["result"]:
                    offset = upd["update_id"] + 1
                    handle_update(upd)
            time.sleep(0.5)
        except Exception as e:
            print(f"Ошибка: {e}")
            time.sleep(5)

if __name__ == "__main__":
    main()