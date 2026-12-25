import asyncio, html, logging, os, sqlite3, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

BASE = Path(__file__).parent
IST = timezone(timedelta(hours=5, minutes=30))

QUERIES = {
    "vibhag": ["दिव्यांगजन सशक्तिकरण विभाग", "DEPwD OR \"National Trust\" OR NDFDC OR \"Rehabilitation Council of India\" disability"],
    "yojana": ["दिव्यांग योजना OR पेंशन OR छात्रवृत्ति", "UDID OR ADIP OR \"disability scheme\" OR \"disability pension\" India"],
    "khel": ["पैरालंपिक OR पैरा खेल", "Paralympics OR Deaflympics OR \"Special Olympics\" OR \"blind cricket\" India"],
}
NAMES = {"vibhag": "विभाग", "yojana": "योजना", "khel": "खेल"}

def load_env():
    f = BASE / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())

db = sqlite3.connect(BASE / "news.db")
db.execute("""CREATE TABLE IF NOT EXISTS news(link TEXT PRIMARY KEY, title TEXT UNIQUE,
  source TEXT, category TEXT, published TEXT, posted INTEGER DEFAULT 0)""")

def parse_feed(data, category):
    items = []
    for i in ET.fromstring(data).iter("item"):
        title, link, date = i.findtext("title"), i.findtext("link"), i.findtext("pubDate")
        if not (title and link and date):
            continue
        published = parsedate_to_datetime(date).astimezone(IST)
        if datetime.now(IST) - published > timedelta(days=2):
            continue
        source = i.findtext("source") or "Google News"
        title = title.removesuffix(" - " + source).strip()
        items.append((link, title, source, category, published.isoformat()))
    return items

UA = {"User-Agent": "Mozilla/5.0"}
WORDS = ("disab", "divyang", "दिव्यांग", "विकलांग", "paralymp", "para ", "पैरा", "deaf", "blind", "udid", "special olympic")
DESC = {}

def parse_bing(data, category):
    items = []
    for i in ET.fromstring(data).iter("item"):
        title, link, date = i.findtext("title"), i.findtext("link"), i.findtext("pubDate")
        if not (title and link and date):
            continue
        link = urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("url", [link])[0]
        desc = i.findtext("description") or ""
        published = parsedate_to_datetime(date).astimezone(IST)
        if datetime.now(IST) - published > timedelta(days=2):
            continue
        if not any(w in (title + " " + desc).lower() for w in WORDS):
            continue
        source = next((c.text for c in i if c.tag.endswith("Source") and c.text), urllib.parse.urlparse(link).netloc)
        DESC[link] = desc
        items.append((link, title.strip(), source, category, published.isoformat()))
    return items

class Meta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.data = {}
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        key = a.get("property") or a.get("name")
        if tag == "meta" and key and a.get("content"):
            self.data.setdefault(key.lower(), a["content"])

def page_info(link):
    """Lekh ke preview tags se image aur chhota saar."""
    image, desc = "", DESC.get(link, "")
    if "news.google.com" not in link:
        try:
            with urllib.request.urlopen(urllib.request.Request(link, headers=UA), timeout=15) as r:
                p = Meta()
                p.feed(r.read(500_000).decode(r.headers.get_content_charset() or "utf-8", "replace"))
            image = p.data.get("og:image", "")
            desc = p.data.get("og:description") or p.data.get("description") or desc
        except Exception as e:
            logging.warning("Page nahi khula: %s", e)
    if image:
        image = urllib.parse.urljoin(link, image)
    desc = " ".join(desc.split())
    if len(desc) > 450:
        desc = desc[:450].rsplit(" ", 1)[0] + "..."
    return image, desc

def fetch():
    items, errors = [], []
    for category, queries in QUERIES.items():
        for q in queries:
            url = "https://www.bing.com/news/search?" + urllib.parse.urlencode(
                {"q": q.replace('"', "").split(" OR ")[0] + ("" if not q.isascii() else " India disability"), "format": "rss"})
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                    items += parse_bing(r.read(), category)
            except Exception as e:
                errors.append(f"Bing {category}: {e}")
    for category, queries in QUERIES.items():
        for q in queries:
            lang = "en" if q.isascii() else "hi"
            url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
                {"q": q + " when:2d", "hl": lang + "-IN", "gl": "IN", "ceid": "IN:" + lang})
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    items += parse_feed(r.read(), category)
            except Exception as e:
                errors.append(f"{category}: {e}")
    return items, errors

def save(items):
    with db:
        db.executemany("INSERT OR IGNORE INTO news(link,title,source,category,published) VALUES(?,?,?,?,?)", items)

def format_item(row, desc=""):
    link, title, source, category, published = row
    date = datetime.fromisoformat(published).strftime("%d-%m-%Y")
    summary = f"{html.escape(desc)}\n\n" if desc else ""
    return (f"<b>{html.escape(title[:200])}</b>\n\n{summary}श्रेणी: {NAMES[category]}\nतारीख: {date}\n"
            f"स्रोत: {html.escape(source)}\n<a href=\"{html.escape(link)}\">पूरी खबर पढ़ें</a>")

def select(where="1", args=(), limit=5):
    return db.execute(f"SELECT link,title,source,category,published FROM news WHERE {where} "
                      "ORDER BY link LIKE '%news.google.com%', published DESC LIMIT ?", (*args, limit)).fetchall()

async def report(context, text):
    logging.error(text)
    admin = os.getenv("ADMIN_ID")
    if admin:
        try:
            await context.bot.send_message(admin, "Bot error: " + text[:1000])
        except Exception:
            logging.exception("Admin ko message nahi gaya")

async def check_news(context):
    items, errors = await asyncio.to_thread(fetch)
    save(items)
    cutoff = (datetime.now(IST) - timedelta(days=2)).isoformat()
    for row in select("posted=0 AND published>?", (cutoff,)):
        chat = os.environ["CHANNEL_ID"]
        image, desc = await asyncio.to_thread(page_info, row[0])
        text = format_item(row, desc)
        sent = False
        if image:
            try:
                await context.bot.send_photo(chat, image, caption=text, parse_mode="HTML")
                sent = True
            except Exception as e:
                logging.warning("Image nahi gayi: %s", e)
        if not sent:
            await context.bot.send_message(chat, text, parse_mode="HTML")
        with db:
            db.execute("UPDATE news SET posted=1 WHERE link=?", (row[0],))
        await asyncio.sleep(3)
    if errors:
        await report(context, "\n".join(errors))

async def digest(context):
    cutoff = (datetime.now(IST) - timedelta(days=1)).isoformat()
    rows = select("published>?", (cutoff,))
    if rows:
        text = "<b>आज का सार (पिछले 24 घंटे)</b>\n\n" + "\n\n".join(map(format_item, rows))
        await context.bot.send_message(os.environ["CHANNEL_ID"], text[:4096], parse_mode="HTML")

async def reply(update, rows):
    text = "\n\n".join(map(format_item, rows)) or "अभी कोई खबर नहीं मिली।"
    await update.effective_message.reply_text(text[:4096], parse_mode="HTML")

async def start(update, context):
    await update.effective_message.reply_text(
        "नमस्ते! कमांड:\n/yojana - योजनाएँ\n/khel - खेल\n/vibhag - विभाग\n/search शब्द - खोजें")

async def category(update, context):
    name = update.effective_message.text.split()[0][1:].split("@")[0].lower()
    await reply(update, select("category=?", (name,)))

async def search(update, context):
    word = " ".join(context.args)
    if not word:
        await update.effective_message.reply_text("ऐसे लिखें: /search पेंशन")
        return
    await reply(update, select("title LIKE ?", (f"%{word}%",)))

async def on_error(update, context):
    await report(context, str(context.error))

def main():
    from telegram.ext import Application, CommandHandler
    load_env()
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # token log mein na aaye
    os.environ["CHANNEL_ID"]  # na ho to turant ruk jaye
    app = Application.builder().token(os.environ["BOT_TOKEN"]).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler(list(QUERIES), category))
    app.add_handler(CommandHandler("search", search))
    app.add_error_handler(on_error)
    app.job_queue.run_repeating(check_news, interval=1800, first=10)
    app.job_queue.run_daily(digest, time(9, 0, tzinfo=IST))
    app.run_polling()

if __name__ == "__main__":
    main()
