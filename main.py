import os, time, random, string, threading, requests, telebot
from urllib.parse import urlparse

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID  = os.getenv("ADMIN_ID")
CAP_KEY   = os.getenv("CAPGURU_KEY")
PROXY_RAW = os.getenv("PROXY")  # http://user:pass@host:port

ROBLOX_PUBLIC_KEY = "A2A14B1D-1AF3-C791-9BBC-EE33CC7A0A6F"
ROBLOX_SITE = "https://www.roblox.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")

def parse_proxy():
    if not PROXY_RAW:
        return None
    p = urlparse(PROXY_RAW)
    return {
        "type": p.scheme or "http",
        "addr": p.hostname,
        "port": p.port,
        "login": p.username or "",
        "pass": p.password or "",
    }

def solve_captcha():
    p = parse_proxy()
    task = {
        "type": "FunCaptchaTask" if p else "FunCaptchaTaskProxyless",
        "websiteURL": ROBLOX_SITE,
        "websitePublicKey": ROBLOX_PUBLIC_KEY,
    }
    if p:
        task.update({
            "proxyType": p["type"],
            "proxyAddress": p["addr"],
            "proxyPort": p["port"],
            "proxyLogin": p["login"],
            "proxyPassword": p["pass"],
        })
    r = requests.post("https://api.cap.guru/createTask",
                      json={"clientKey": CAP_KEY, "task": task}, timeout=60).json()
    if r.get("errorId"):
        raise Exception(f"cap.guru createTask: {r.get('errorDescription')}")
    task_id = r["taskId"]
    for _ in range(60):
        time.sleep(3)
        res = requests.post("https://api.cap.guru/getTaskResult",
                            json={"clientKey": CAP_KEY, "taskId": task_id},
                            timeout=60).json()
        if res.get("errorId"):
            raise Exception(f"cap.guru result: {res.get('errorDescription')}")
        if res.get("status") == "ready":
            return res["solution"]["token"]
    raise Exception("cap.guru таймаут")

def new_credentials():
    username = "User" + "".join(random.choices(string.digits, k=7))
    password = "".join(random.choices(string.ascii_letters + string.digits, k=14)) + "!A1"
    return username, password

def register_roblox(username, password):
    s = requests.Session()
    s.headers.update({"User-Agent": UA})
    if PROXY_RAW:
        s.proxies = {"http": PROXY_RAW, "https": PROXY_RAW}

    r = s.get("https://auth.roblox.com/v2/signup", timeout=30)
    csrf = r.headers.get("x-csrf-token") or s.cookies.get("XSRF-TOKEN")
    if not csrf:
        raise Exception("не удалось получить CSRF")

    token = solve_captcha()

    payload = {
        "username": username,
        "password": password,
        "birthMonth": 1,
        "birthDay": 1,
        "birthYear": 2000,
        "gender": 1,
        "captchaToken": token,
    }
    r = s.post("https://auth.roblox.com/v2/signup", json=payload,
               headers={"x-csrf-token": csrf, "Content-Type": "application/json"},
               timeout=30)
    if r.status_code == 200:
        return True, "ok"
    try:
        err = r.json()
    except Exception:
        err = r.text[:300]
    return False, f"{r.status_code}: {err}"

bot = telebot.TeleBot(BOT_TOKEN)

def worker(chat_id, count):
    for i in range(count):
        username, password = new_credentials()
        try:
            ok, info = register_roblox(username, password)
            if ok:
                bot.send_message(chat_id,
                    f"✅ Аккаунт {i+1}/{count}\nЛогин: {username}\nПароль: {password}")
            else:
                bot.send_message(chat_id, f"❌ {username} — {info}")
        except Exception as e:
            bot.send_message(chat_id, f"❌ {username} — {e}")

@bot.message_handler(commands=["start"])
def start(m):
    bot.reply_to(m, "Привет! /new — создать аккаунт, /new 3 — сразу 3 шт.")

@bot.message_handler(commands=["new"])
def cmd_new(m):
    if str(m.from_user.id) != str(ADMIN_ID):
        return
    parts = m.text.split()
    count = 1
    if len(parts) > 1 and parts[1].isdigit():
        count = min(int(parts[1]), 10)
    bot.reply_to(m, f"⏳ Создаю {count} аккаунт(ов)...")
    threading.Thread(target=worker, args=(m.chat.id, count), daemon=True).start()

bot.infinity_polling()