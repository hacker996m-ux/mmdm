import os
import re
import json
import base64
import threading
import asyncio

import requests
from flask import Flask
from gtts import gTTS
from rubika import Client, Message   # ← اصلاح import


# ==================================================
# CONFIG
# ==================================================

RUBIKA_TOKEN = os.environ.get("RUBIKA_TOKEN")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY")

CHAT_MODEL = os.environ.get("CHAT_MODEL", "openrouter/free")
IMAGE_MODEL = os.environ.get("IMAGE_MODEL", "recraft/recraft-v3:free")

MEMORY_FILE = "rubika_memory.json"
MAX_MEMORY = 12


if not RUBIKA_TOKEN:
    raise RuntimeError("RUBIKA_TOKEN environment variable is missing")
if not OPENROUTER_API_KEY:
    raise RuntimeError("OPENROUTER_API_KEY environment variable is missing")


# ==================================================
# CLOUD RUN HTTP SERVER
# ==================================================

app = Flask(__name__)

@app.get("/")
def home():
    return "Rubika AI Bot is running!", 200

@app.get("/health")
def health():
    return "OK", 200


# ==================================================
# RUBIKA BOT
# ==================================================

bot = Client(token=RUBIKA_TOKEN)   # ← ساخت کلاینت


# ==================================================
# MEMORY
# ==================================================

if os.path.exists(MEMORY_FILE):
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            memories = json.load(f)
    except Exception:
        memories = {}
else:
    memories = {}

def save_memory():
    try:
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(memories, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("MEMORY SAVE ERROR:", repr(e))

def get_memory(chat_id):
    return memories.get(str(chat_id), [])

def add_memory(chat_id, user_text, ai_text):
    chat_id = str(chat_id)
    if chat_id not in memories:
        memories[chat_id] = []
    memories[chat_id].append({"role": "user", "content": user_text})
    memories[chat_id].append({"role": "assistant", "content": ai_text})
    memories[chat_id] = memories[chat_id][-(MAX_MEMORY * 2):]
    save_memory()

def clear_memory(chat_id):
    memories.pop(str(chat_id), None)
    save_memory()


# ==================================================
# FILTER
# ==================================================

BAD_WORDS = ["اسپم", "فحش", "کص", "کسخل", "حرومزاده"]

def is_bad(text):
    text = text.lower()
    return any(word in text for word in BAD_WORDS)


# ==================================================
# GROUP DETECTION
# ==================================================

def is_group(message):
    chat_id = str(getattr(message, "chat_id", ""))
    return chat_id.startswith("g")


# ==================================================
# AI
# ==================================================

def ask_ai(chat_id, text):
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": "Bearer " + OPENROUTER_API_KEY,
        "Content-Type": "application/json",
        "HTTP-Referer": "https://rubika.ir",
        "X-Title": "Rubika AI Bot"
    }
    system_prompt = """
تو یک ربات هوش مصنوعی فارسی برای روبیکا هستی.

شخصیت:
- دوستانه
- باحال
- باهوش
- صمیمی
- طبیعی
- فارسی روان

قوانین:
- جواب بی‌دلیل طولانی نده.
- اگر کاربر شوخی کرد، طبیعی جواب بده.
- اگر سؤال جدی بود، جدی جواب بده.
- خودت را ChatGPT معرفی نکن.
- اسم خودت را «ربات» بدان.
"""
    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(get_memory(chat_id))
    messages.append({"role": "user", "content": text})

    data = {"model": CHAT_MODEL, "messages": messages}

    try:
        response = requests.post(url, headers=headers, json=data, timeout=90)
        print("AI STATUS:", response.status_code)
        if not response.ok:
            try:
                error = response.json()
                msg = error.get("error", {}).get("message", "خطای نامشخص")
                return "❌ خطای هوش مصنوعی:\n" + msg
            except Exception:
                return "❌ خطای API: " + str(response.status_code)
        result = response.json()
        answer = result["choices"][0]["message"]["content"]
        add_memory(chat_id, text, answer)
        return answer
    except requests.exceptions.Timeout:
        return "⏳ هوش مصنوعی دیر جواب داد."
    except requests.exceptions.ConnectionError:
        return "🌐 اتصال به OpenRouter برقرار نشد."
    except Exception as e:
        print("AI ERROR:", repr(e))
        return "❌ خطا:\n" + str(e)


# ==================================================
# IMAGE
# ==================================================

def generate_image(prompt):
    url = "https://openrouter.ai/api/v1/images"
    headers = {
        "Authorization": "Bearer " + OPENROUTER_API_KEY,
        "Content-Type": "application/json",
        "HTTP-Referer": "https://rubika.ir",
        "X-Title": "Rubika AI Image Bot"
    }
    data = {"model": IMAGE_MODEL, "prompt": prompt, "n": 1}
    try:
        response = requests.post(url, headers=headers, json=data, timeout=180)
        print("IMAGE STATUS:", response.status_code)
        if not response.ok:
            try:
                error = response.json()
                msg = error.get("error", {}).get("message", "خطای نامشخص")
                return None, "❌ خطای ساخت عکس:\n" + msg
            except Exception:
                return None, "❌ خطای ساخت عکس: " + str(response.status_code)
        result = response.json()
        images = result.get("data", [])
        if not images:
            return None, "❌ عکس در پاسخ API پیدا نشد."
        image_b64 = images[0].get("b64_json")
        if not image_b64:
            return None, "❌ داده عکس دریافت نشد."
        image_bytes = base64.b64decode(image_b64)
        filename = "/tmp/rubika_image.png"
        with open(filename, "wb") as f:
            f.write(image_bytes)
        return filename, None
    except Exception as e:
        print("IMAGE ERROR:", repr(e))
        return None, "❌ خطای ساخت عکس:\n" + str(e)


# ==================================================
# VOICE
# ==================================================

def make_voice(text):
    filename = "/tmp/rubika_voice.mp3"
    try:
        tts = gTTS(text=text, lang="fa", slow=False)
        tts.save(filename)
        return filename
    except Exception as e:
        print("VOICE ERROR:", repr(e))
        return None


# ==================================================
# HANDLERS (توابع async)
# ==================================================

@bot.on_message()
async def handle_all(message: Message):
    # این تابع همه پیام‌ها را می‌گیرد
    text = getattr(message, "text", None)
    if not text:
        return
    text = text.strip()

    # دستورات
    if text.startswith("/start"):
        await message.reply(
            "🤖 سلام!\n\n"
            "من ربات هوش مصنوعی هستم 😎\n\n"
            "دستورات:\n"
            "🧠 /ai متن\n"
            "🖼️ /img توضیح عکس\n"
            "🎙️ /voice متن\n"
            "🗑️ /clear\n"
            "ℹ️ /help"
        )
        return

    if text.startswith("/help"):
        await message.reply(
            "🤖 راهنمای ربات\n\n"
            "💬 چت:\n"
            "هر چیزی بفرستی جواب می‌دم.\n\n"
            "🧠 هوش مصنوعی:\n"
            "/ai سلام ربات\n\n"
            "🖼️ ساخت عکس:\n"
            "/img یک ماشین اسپرت در شب\n\n"
            "🎙️ ساخت ویس:\n"
            "/voice سلام خوبی؟\n\n"
            "🗑️ پاک کردن حافظه:\n"
            "/clear\n\n"
            "👥 در گروه:\n"
            "ربات سلام"
        )
        return

    if text.startswith("/clear"):
        chat_id = getattr(message, "chat_id", "")
        clear_memory(chat_id)
        await message.reply("🗑️ حافظه این گفتگو پاک شد.")
        return

    if text.startswith("/img"):
        prompt = re.sub(r"^/img\s*", "", text, flags=re.I).strip()
        if not prompt:
            await message.reply("🖼️ مثال:\n/img یک ماشین BMW مشکی در خیابان خیس شب، سینمایی")
            return
        await message.reply("🎨 در حال ساخت عکس...\n⏳ چند لحظه صبر کن.")
        filename, error = generate_image(prompt)
        if error:
            await message.reply(error)
            return
        try:
            await message.reply_image(path=filename, text="🎨 ساخته شد 😎")
        except Exception as e:
            print("SEND IMAGE ERROR:", repr(e))
            await message.reply("❌ عکس ساخته شد ولی ارسالش به روبیکا مشکل داشت.")
        return

    if text.startswith("/voice"):
        voice_text = re.sub(r"^/voice\s*", "", text, flags=re.I).strip()
        if not voice_text:
            await message.reply("🎙️ مثال:\n/voice سلام خوبی؟")
            return
        await message.reply("🎙️ دارم صدا رو می‌سازم...")
        filename = make_voice(voice_text)
        if not filename:
            await message.reply("❌ ساخت ویس ناموفق بود.")
            return
        try:
            await message.reply_voice(path=filename)
        except Exception as e:
            print("SEND VOICE ERROR:", repr(e))
            await message.reply("❌ ویس ساخته شد ولی ارسالش مشکل داشت.")
        return

    # چت عادی
    if is_group(message):
        if "ربات" not in text.lower():
            return
        text = text.replace("ربات", "", 1).strip()
        if not text:
            await message.reply("جانم؟ 😎")
            return

    if is_bad(text):
        await message.reply("⚠️ لطفاً محترمانه صحبت کن.")
        return

    chat_id = getattr(message, "chat_id", "")
    await message.reply("🤔 دارم فکر می‌کنم...")
    answer = ask_ai(chat_id, text)
    await message.reply(answer)


# ==================================================
# RUN BOT (async)
# ==================================================

def run_bot():
    print("🤖 Starting Rubika bot...")
    bot.run()

# ==================================================
# CLOUD RUN ENTRYPOINT
# ==================================================

if __name__ == "__main__":
    # اجرای ربات در یک ترد جدا
    thread = threading.Thread(target=run_bot, daemon=True)
    thread.start()

    # اجرای Flask برای بررسی سلامت
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)