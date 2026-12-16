import os, time, json, random, string, threading, requests, telebot
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = os.getenv("ADMIN_ID")
CAP_KEY = os.getenv("CAPGURU_KEY")
PROXY_RAW = os.getenv("PROXY")             # http://user:pass@host:port
ACCOUNTS_FILE = os.getenv("ACCOUNTS_FILE", "accounts.txt")
HEADLESS = os.getenv("HEADLESS", "1") == "1"
MANUAL_CAPTCHA = os.getenv("MANUAL_CAPTCHA", "0") == "1"

SIGNUP_URL = "https://www.roblox.com/CreateAccount"
ROBLOX_PUBLIC_KEY = "A2A14B1D-1AF3-C791-9BBC-EE33CC7A0A6F"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

file_lock = threading.Lock()


# ---------------- креды ----------------
def new_credentials():
    username = "User" + "".join(random.choices(string.digits, k=7))
    password = "".join(
        random.choices(string.ascii_letters + string.digits, k=14)
    ) + "!A1"
    return username, password


# ---------------- прокси для Playwright ----------------
def playwright_proxy():
    if not PROXY_RAW:
        return None
    from urllib.parse import urlparse
    p = urlparse(PROXY_RAW)
    cfg = {"server": f"{p.scheme}://{p.hostname}:{p.port}"}
    if p.username:
        cfg["username"] = p.username
    if p.password:
        cfg["password"] = p.password
    return cfg


# ---------------- капча через Cap.guru ----------------
def solve_captcha_capguru(page_url=SIGNUP_URL):
    if not CAP_KEY:
        raise Exception("CAPGURU_KEY не задан")

    task = {
        "type": "FunCaptchaTask",
        "websiteURL": page_url,
        "websitePublicKey": ROBLOX_PUBLIC_KEY,
    }
    if PROXY_RAW:
        from urllib.parse import urlparse
        p = urlparse(PROXY_RAW)
        t = (p.scheme or "http").lower()
        api_type = {"http": "HTTP", "https": "HTTP",
                    "socks4": "SOCKS4", "socks5": "SOCKS5"}.get(t, "HTTP")
        task.update({
            "proxyType": api_type,
            "proxyAddress": p.hostname,
            "proxyPort": p.port,
            "proxyLogin": p.username or "",
            "proxyPassword": p.password or "",
        })
    else:
        task["type"] = "FunCaptchaTaskProxyless"

    r = requests.post(
        "https://api.cap.guru/createTask",
        json={"clientKey": CAP_KEY, "task": task}, timeout=60
    ).json()
    if r.get("errorId"):
        raise Exception(f"cap.guru: {r.get('errorDescription')}")
    task_id = r["taskId"]

    for _ in range(80):
        time.sleep(3)
        res = requests.post(
            "https://api.cap.guru/getTaskResult",
            json={"clientKey": CAP_KEY, "taskId": task_id}, timeout=60
        ).json()
        if res.get("errorId"):
            raise Exception(f"cap.guru: {res.get('errorDescription')}")
        if res.get("status") == "ready":
            return res["solution"]["token"]
    raise Exception("cap.guru: таймаут решения")


# ---------------- инъекция токена в страницу ----------------
INJECT_TOKEN_JS = """
(token) => {
  // 1) скрытые поля формы Roblox
  document.querySelectorAll(
    'input[name="captchaToken"], input[id*="captcha" i], input[name*="captcha" i]'
  ).forEach(el => {
    el.value = token;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
  });

  // 2) глобальный хук Arkose (если приложение его использует)
  try {
    if (window.AK && window.AK.setToken) window.AK.setToken(token);
  } catch (e) {}

  // 3) убираем оверлей капчи, чтобы он не блокировал клик
  document.querySelectorAll(
    'iframe[src*="arkoselabs"], iframe[id*="arkose" i], .arkose-iframe'
  ).forEach(el => el.style.display = 'none');
  return true;
}
"""


# ---------------- регистрация ----------------
def register_roblox(username, password):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=HEADLESS,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
            proxy=playwright_proxy(),
        )
        ctx = browser.new_context(
            user_agent=UA,
            viewport={"width": 1366, "height": 860},
            locale="en-US",
        )
        # маскируем webdriver
        ctx.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
        )
        page = ctx.new_page()
        try:
            page.goto(SIGNUP_URL, timeout=60000, wait_until="domcontentloaded")
            page.wait_for_timeout(1500)

            # --- поля ---
            page.fill("#signup-username", username)
            page.fill("#signup-password", password)

            page.select_option("#signup-birthday-month", "1")
            page.select_option("#signup-birthday-day", "1")
            page.select_option("#signup-birthday-year", "2000")

            # --- капча ---
            if MANUAL_CAPTCHA:
                print("👉 Реши капчу вручную в окне браузера, затем нажми Enter...")
                input()
            else:
                token = solve_captcha_capguru()
                page.evaluate(INJECT_TOKEN_JS, token)

            # --- отправка ---
            page.wait_for_timeout(500)
            page.click("#signup-button")
            page.wait_for_timeout(4000)

            # --- проверка результата ---
            url = page.url.lower()
            if "createaccount" in url:
                # форма осталась — значит ошибка/капча не прошла
                err = ""
                try:
                    err = page.inner_text("#signup-error, .error-message")
                except Exception:
                    pass
                return False, f"остался на форме: {err or 'капча/валидация'}"
            return True, "ok"
        except Exception as e:
            return False, str(e)
        finally:
            ctx.close()
            browser.close()


# ---------------- сохранение ----------------
def save_account(username, password):
    with file_lock:
        with open(ACCOUNTS_FILE, "a", encoding="utf-8") as f:
            f.write(f"{username}:{password}\n")


# ---------------- телеграм ----------------
bot = telebot.TeleBot(BOT_TOKEN)


def worker(chat_id, count):
    for i in range(count):
        username, password = new_credentials()
        bot.send_message(chat_id, f"⏳ {i+1}/{count}: {username} ...")
        try:
            ok, info = register_roblox(username, password)
            if ok:
                save_account(username, password)
                bot.send_message(
                    chat_id,
                    f"✅ Аккаунт {i+1}/{count}\n"
                    f"Логин: {username}\nПароль: {password}"
                )
            else:
                bot.send_message(chat_id, f"❌ {username} — {info}")
        except Exception as e:
            bot.send_message(chat_id, f"❌ {username} — {e}")
export BOT_TOKEN="..."
export ADMIN_ID="8934512194"
export CAPGURU_KEY="..."          # если капча через сервис
export PROXY="http://user:pass@host:port"   # опционально
export HEADLESS=0                 # 0 — если хочешь видеть браузер
export MANUAL_CAPTCHA=0           # 1 — ручное решение капчи
python bot.py