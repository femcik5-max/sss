import os
import time
import json
import requests

# ===== БЕРЁМ ПЕРЕМЕННЫЕ ИЗ ОКРУЖЕНИЯ (БЕЗОПАСНО!) =====
TOKEN = os.environ.get("TOKEN")
CHANNEL_ID = os.environ.get("CHANNEL_ID")

if not TOKEN or not CHANNEL_ID:
    raise ValueError("Установите переменные окружения: TOKEN и CHANNEL_ID")

MODERATOR_USERNAME = "@Lezg1n_mng"   # жёстко задан

BASE = f"https://catup.lol/bot{TOKEN}"   # замените, если у CatyGram другой URL

# ===== ПОЛУЧАЕМ ID МОДЕРАТОРА ПО ЮЗЕРНЕЙМУ =====
def get_moderator_id():
    resp = requests.get(f"{BASE}/getChat", params={"chat_id": MODERATOR_USERNAME}).json()
    if resp.get("ok"):
        return resp["result"]["id"]
    else:
        raise ValueError(f"Не удалось найти модератора {MODERATOR_USERNAME}")

MODERATOR_ID = get_moderator_id()

# ===== ХРАНИЛИЩА (В ПАМЯТИ) =====
pending_posts = {}          # fwd_msg_id -> {user_id, chat_id, msg_id, status}
waiting_reason = {}         # moderator_chat_id -> {fwd_msg_id, chat_id_author}
payment_confirmations = {}  # fwd_msg_id -> user_id (кто нажал "Я оплатил")

# ===== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ =====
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
    params = {
        "chat_id": chat_id,
        "from_chat_id": from_chat_id,
        "message_id": message_id
    }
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
    """Отправляет пользователю счёт на оплату 100 звёзд"""
    keyboard = {
        "inline_keyboard": [
            [{"text": "✅ Я оплатил", "callback_data": f"paid_{fwd_msg_id}"}]
        ]
    }
    text = (
        "📌 Для публикации вашего поста необходимо оплатить **100 звёзд**.\n"
        f"Переведите 100 звёзд на аккаунт {MODERATOR_USERNAME}.\n\n"
        "После перевода нажмите кнопку ниже, и модератор проверит оплату."
    )
    send_message(chat_id, text, reply_markup=keyboard)

# ===== ОСНОВНАЯ ФУНКЦИЯ ОБРАБОТКИ ОБНОВЛЕНИЙ =====
def handle_update(update):
    # ---- Обработка сообщений ----
    if "message" in update:
        msg = update["message"]
        chat_id = msg["chat"]["id"]
        user_id = msg.get("from", {}).get("id")

        # Игнорируем самого бота
        bot_info = api_request("getMe", {})
        if bot_info.get("ok") and user_id == bot_info["result"]["id"]:
            return

        # ---- Если сообщение от модератора и мы ждём причину отказа ----
        if chat_id == MODERATOR_ID and chat_id in waiting_reason:
            data = waiting_reason[chat_id]
            if msg.get("text") == "/cancel":
                del waiting_reason[chat_id]
                send_message(chat_id, "Отменено.")
                return
            reason = msg.get("text")
            if not reason:
                send_message(chat_id, "Отправьте текст причины.")
                return
            # Отправляем пользователю причину отказа
            author_chat_id = data["chat_id_author"]
            send_message(author_chat_id, f"❌ Ваш пост отклонён.\nПричина: {reason}")
            fwd_id = data["fwd_msg_id"]
            if fwd_id in pending_posts:
                del pending_posts[fwd_id]
            if fwd_id in payment_confirmations:
                del payment_confirmations[fwd_id]
            del waiting_reason[chat_id]
            send_message(chat_id, "✅ Причина отправлена пользователю.")
            return

        # ---- Если сообщение от обычного пользователя (не модератора) ----
        if chat_id != MODERATOR_ID:
            # Пересылаем сообщение модератору
            forward = api_request("forwardMessage", {
                "chat_id": MODERATOR_ID,
                "from_chat_id": chat_id,
                "message_id": msg["message_id"]
            })
            if not forward.get("ok"):
                send_message(chat_id, "❌ Ошибка при отправке на модерацию.")
                return

            fwd_msg = forward["result"]
            fwd_msg_id = fwd_msg["message_id"]
            # Сохраняем заявку
            pending_posts[fwd_msg_id] = {
                "user_id": user_id,
                "chat_id": chat_id,
                "msg_id": msg["message_id"],
                "status": "pending"   # pending → awaiting_payment → paid → published
            }

            # Кнопки для модератора
            keyboard = {
                "inline_keyboard": [
                    [
                        {"text": "✅ Одобрить", "callback_data": f"approve_{fwd_msg_id}"},
                        {"text": "❌ Отклонить", "callback_data": f"reject_{fwd_msg_id}"}
                    ]
                ]
            }
            send_message(MODERATOR_ID, "📩 Новая заявка на публикацию:", reply_markup=keyboard)
            send_message(chat_id, "✅ Ваш пост отправлен на модерацию.")
            return

    # ---- Обработка callback-запросов (нажатий кнопок) ----
    elif "callback_query" in update:
        cb = update["callback_query"]
        cb_id = cb["id"]
        data = cb["data"]
        user_id = cb["from"]["id"]

        # Разбираем данные
        parts = data.split("_", 1)
        action = parts[0]
        fwd_msg_id = int(parts[1]) if len(parts) > 1 else None

        # ---- Кнопка "Я оплатил" (доступна любому пользователю) ----
        if action == "paid" and fwd_msg_id:
            post = pending_posts.get(fwd_msg_id)
            if not post:
                answer_callback(cb_id, "❌ Заявка не найдена.", True)
                return
            if post["status"] != "awaiting_payment":
                answer_callback(cb_id, "❌ Оплата уже не требуется или пост обработан.", True)
                return
            # Сохраняем, что пользователь нажал
            payment_confirmations[fwd_msg_id] = user_id
            # Уведомляем модератора
            keyboard = {
                "inline_keyboard": [
                    [
                        {"text": "✅ Подтвердить оплату", "callback_data": f"confirm_pay_{fwd_msg_id}"},
                        {"text": "❌ Отклонить", "callback_data": f"deny_pay_{fwd_msg_id}"}
                    ]
                ]
            }
            send_message(MODERATOR_ID, 
                f"💰 Пользователь @{cb['from'].get('username', 'id'+str(user_id))} заявил об оплате 100 звёзд. Проверьте баланс.",
                reply_markup=keyboard)
            answer_callback(cb_id, "✅ Ваша оплата отправлена на проверку модератору.")
            post["status"] = "paid"
            return

        # ---- Далее все действия доступны только модератору ----
        if user_id != MODERATOR_ID:
            answer_callback(cb_id, "⛔ Только для модератора!", True)
            return

        # ---- Одобрение заявки (модератор) ----
        if action == "approve" and fwd_msg_id:
            post = pending_posts.get(fwd_msg_id)
            if not post:
                answer_callback(cb_id, "❌ Заявка уже обработана.", True)
                return
            if post["status"] != "pending":
                answer_callback(cb_id, "❌ Заявка уже в другом статусе.", True)
                return
            # Переводим в ожидание оплаты
            post["status"] = "awaiting_payment"
            send_invoice_to_user(post["chat_id"], fwd_msg_id)
            answer_callback(cb_id, "💰 Счёт отправлен пользователю.")
            return

        # ---- Отклонение заявки (модератор) ----
        if action == "reject" and fwd_msg_id:
            post = pending_posts.get(fwd_msg_id)
            if not post:
                answer_callback(cb_id, "❌ Заявка уже обработана.", True)
                return
            answer_callback(cb_id, "✏️ Напишите причину отказа.")
            waiting_reason[MODERATOR_ID] = {
                "fwd_msg_id": fwd_msg_id,
                "chat_id_author": post["chat_id"]
            }
            send_message(MODERATOR_ID, "Введите причину (или /cancel для отмены):")
            return

        # ---- Подтверждение оплаты (модератор) ----
        if action == "confirm_pay" and fwd_msg_id:
            post = pending_posts.get(fwd_msg_id)
            if not post:
                answer_callback(cb_id, "❌ Заявка не найдена.", True)
                return
            if post["status"] != "paid":
                answer_callback(cb_id, "❌ Пользователь ещё не подтвердил оплату.", True)
                return
            # Публикуем в канал
            user_link = get_user_link(post["user_id"])
            caption = f"📢 Пост от {user_link}:"
            copy_resp = copy_message(
                CHANNEL_ID,
                post["chat_id"],
                post["msg_id"],
                caption=caption
            )
            if copy_resp.get("ok"):
                answer_callback(cb_id, "✅ Пост опубликован в канале!")
                send_message(post["chat_id"], "✅ Ваш пост опубликован в канале!")
                # Удаляем заявку
                if fwd_msg_id in payment_confirmations:
                    del payment_confirmations[fwd_msg_id]
                del pending_posts[fwd_msg_id]
            else:
                answer_callback(cb_id, f"❌ Ошибка публикации: {copy_resp.get('description')}", True)
            return

        # ---- Отклонение оплаты (модератор) ----
        if action == "deny_pay" and fwd_msg_id:
            post = pending_posts.get(fwd_msg_id)
            if not post:
                answer_callback(cb_id, "❌ Заявка не найдена.", True)
                return
            send_message(post["chat_id"], "❌ Модератор не подтвердил оплату. Пост не будет опубликован.")
            if fwd_msg_id in payment_confirmations:
                del payment_confirmations[fwd_msg_id]
            del pending_posts[fwd_msg_id]
            answer_callback(cb_id, "✅ Заявка отклонена.")
            return

# ===== ГЛАВНЫЙ ЦИКЛ ЗАПУСКА =====
def main():
    offset = 0
    print(f"✅ Бот-модератор запущен. Модератор: {MODERATOR_USERNAME} (ID: {MODERATOR_ID})")
    while True:
        try:
            resp = api_request("getUpdates", {"offset": offset, "timeout": 30})
            if resp.get("ok"):
                for upd in resp["result"]:
                    offset = upd["update_id"] + 1
                    handle_update(upd)
            time.sleep(0.5)
        except Exception as e:
            print(f"Ошибка в цикле: {e}")
            time.sleep(5)

if __name__ == "__main__":
    main()