import asyncio, html, logging, os, sqlite3, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

BASE = Path(__file__).parent
IST = timezone(timedelta(hours=5, minutes=30))

QUERIES = {
    "naukri": ["विशेष शिक्षक सरकारी भर्ती", "\"special educator\" OR \"special teacher\" government recruitment vacancy"],
    "vibhag": ["दिव्यांगजन सशक्तिकरण विभाग", "DEPwD OR \"National Trust\" OR NDFDC OR \"Rehabilitation Council of India\" disability"],
    "yojana": ["दिव्यांग योजना OR पेंशन OR छात्रवृत्ति", "UDID OR ADIP OR \"disability scheme\" OR \"disability pension\" India"],
    "khel": ["पैरालंपिक OR पैरा खेल", "Paralympics OR Deaflympics OR \"Special Olympics\" OR \"blind cricket\" India"],
}
NAMES = {"naukri": "नौकरी", "vibhag": "विभाग", "yojana": "योजना", "khel": "खेल"}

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
WORDS = ("special educat", "special teacher", "विशेष शिक्ष", "disab", "divyang", "दिव्यांग", "विकलांग", "paralymp", "para ", "पैरा", "deaf", "blind", "udid", "special olympic")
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
    if len(desc) > 650:
        desc = desc[:650].rsplit(" ", 1)[0] + "..."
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

LAST = {}

def due(name):
    now = datetime.now(IST)
    if name in LAST and now - LAST[name] < timedelta(minutes=30):
        return False
    LAST[name] = now
    return True

async def check_news(context):
    errors = []
    if due("news"):
        items, errors = await asyncio.to_thread(fetch)
        save(items)
    cutoff = (datetime.now(IST) - timedelta(days=2)).isoformat()
    for row in select("posted=0 AND published>?", (cutoff,), 1):
        chat = os.environ["CHANNEL_ID"]
        image, desc = await asyncio.to_thread(page_info, row[0])
        if len(desc) < 80:  # SHORT-SKIP
            with db:
                db.execute("UPDATE news SET posted=1 WHERE link=?", (row[0],))
            continue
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
        "नमस्ते! कमांड:\n/yojana - योजनाएँ\n/khel - खेल\n/vibhag - विभाग\n/naukri - विशेष शिक्षा नौकरी\n/search शब्द - खोजें")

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

# --- sarkariresult.com.cm ke update ---
SITE = "https://sarkariresult.com.cm/"
db.execute("CREATE TABLE IF NOT EXISTS sarkari(link TEXT, title TEXT, posted INTEGER, PRIMARY KEY(link,title))")

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items, self.link, self.text = [], None, ""
    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.link, self.text = dict(attrs).get("href"), ""
    def handle_data(self, data):
        self.text += data
    def handle_endtag(self, tag):
        if tag == "a" and self.link:
            link = urllib.parse.urljoin(SITE, self.link).replace("http://", "https://")
            title = " ".join(self.text.split())
            year = any(str(y) in title for y in range(2025, 2036))
            if link.startswith(SITE) and link != SITE and year:
                self.items.append((link, title))
            self.link = None

def fetch_sarkari():
    with urllib.request.urlopen(urllib.request.Request(SITE, headers=UA), timeout=30) as r:
        p = Links()
        p.feed(r.read().decode("utf-8", "replace"))
    return p.items

async def check_sarkari(context):
    if due("sarkari"):
        try:
            items = await asyncio.to_thread(fetch_sarkari)
        except Exception as e:
            return await report(context, f"Sarkari site: {e}")
        if not items:
            return await report(context, "Sarkari site se koi update nahi padha gaya")
        first = not db.execute("SELECT 1 FROM sarkari LIMIT 1").fetchone()
        with db:
            db.executemany("INSERT OR IGNORE INTO sarkari VALUES(?,?,?)", [(l, t, int(first)) for l, t in items])
    chat = os.getenv("SARKARI_CHANNEL_ID") or os.environ["CHANNEL_ID"]
    for link, title in db.execute("SELECT link,title FROM sarkari WHERE posted=0 LIMIT 1").fetchall():
        await context.bot.send_message(chat, f"<b>{html.escape(title)}</b>\n\nस्रोत: sarkariresult.com.cm (निजी वेबसाइट)\nआवेदन से पहले विभाग की आधिकारिक सूचना जाँचें।\n<a href=\"{html.escape(link)}\">विवरण देखें</a>", parse_mode="HTML")
        with db:
            db.execute("UPDATE sarkari SET posted=1 WHERE link=? AND title=?", (link, title))
        await asyncio.sleep(3)

# --- Telegram par database ka backup ---
BACKUP = "news_backup.db"
saved = {"id": None, "changes": 0}

async def restore(app):
    pin = (await app.bot.get_chat(os.environ["ADMIN_ID"])).pinned_message
    doc = getattr(pin, "document", None)
    if doc and doc.file_name == BACKUP:
        path = BASE / "restore.db"
        await (await app.bot.get_file(doc.file_id)).download_to_drive(path)
        src = sqlite3.connect(path)
        with src:
            tables = src.execute("SELECT sql FROM sqlite_master WHERE type='table'").fetchall()
        for (sql,) in db.execute("SELECT sql FROM sqlite_master WHERE type='table'").fetchall():
            if (sql,) not in tables:
                with src:
                    src.execute(sql)
        src.backup(db)
        src.close()
        path.unlink()
        saved["id"] = pin.message_id
        logging.info("Backup wapas aa gaya")
    saved["changes"] = db.total_changes

async def backup_db(context):
    changes = db.total_changes
    if changes == saved["changes"]:
        return
    from telegram import InputMediaDocument
    chat = os.environ["ADMIN_ID"]
    path = BASE / BACKUP
    copy = sqlite3.connect(path)
    db.backup(copy)
    copy.close()
    data = path.read_bytes()
    path.unlink()
    try:
        if saved["id"]:
            try:
                await context.bot.edit_message_media(chat_id=chat, message_id=saved["id"], media=InputMediaDocument(data, filename=BACKUP))
            except Exception as e:
                logging.warning("Purana backup nahi badla: %s", e)
                saved["id"] = None
        if not saved["id"]:
            msg = await context.bot.send_document(chat, data, filename=BACKUP, disable_notification=True)
            await context.bot.pin_chat_message(chat, msg.message_id, disable_notification=True)
            saved["id"] = msg.message_id
        saved["changes"] = changes
    except Exception:
        logging.exception("Backup nahi hua")

# --- sirf disability / special education + study notes ---
QUERIES.update({
    "naukri": ["विशेष शिक्षक भर्ती", "special educator recruitment India"],
    "yojana": ["दिव्यांग योजना छात्रवृत्ति", "disability scholarship scheme India"],
    "vibhag": ["site:pib.gov.in दिव्यांगजन", "site:depwd.gov.in OR site:rehabcouncil.nic.in OR site:thenationaltrust.gov.in", "site:who.int OR site:un.org disability"],
    "khel": ["पैरालंपिक OR Deaflympics OR Special Olympics India"],
})
NAMES.setdefault("naukri", "नौकरी")
KEYS = ("disab", "divyang", "दिव्यांग", "विकलांग", "special educat", "special teacher", "special school", "विशेष शिक्ष", "paralymp", "पैरालंपिक", "deaflympic", "special olympic", "udid", "autism", "inclusive education")
WORDS = KEYS

def ok(text):
    return any(k in text.lower() for k in KEYS)

fetch_all = fetch
def fetch():
    items, errors = fetch_all()
    return [i for i in items if ok(i[1] + " " + DESC.get(i[0], "") + " " + i[2])], errors

with db:
    for link, title in db.execute("SELECT link,title FROM news WHERE posted=0").fetchall():
        if not ok(title):
            db.execute("UPDATE news SET posted=1 WHERE link=?", (link,))
db.execute("CREATE TABLE IF NOT EXISTS notes(n INTEGER)")

async def check_sarkari(context):
    if not due("sarkari2"):
        return
    try:
        items = await asyncio.to_thread(fetch_sarkari)
    except Exception as e:
        return await report(context, f"Sarkari site: {e}")
    for link, title in items:
        if ok(title) and not db.execute("SELECT 1 FROM sarkari WHERE link=? AND title=? AND posted=2", (link, title)).fetchone():
            await context.bot.send_message(os.environ["CHANNEL_ID"], f"<b>{html.escape(title)}</b>\n\nस्रोत: sarkariresult.com.cm (निजी वेबसाइट), आधिकारिक सूचना जाँचें\n<a href=\"{html.escape(link)}\">विवरण देखें</a>", parse_mode="HTML")
            with db:
                db.execute("INSERT OR REPLACE INTO sarkari VALUES(?,?,2)", (link, title))
            return

R = "RPwD Act 2016 की अनुसूची"
NOTES = [(t, b, R) for t, b in [
 ("दृष्टिहीनता (Blindness)", "दृष्टि का पूर्ण अभाव, या चश्मे आदि के बाद बेहतर आँख में 3/60 से कम तीक्ष्णता, या दृष्टि क्षेत्र 10 डिग्री से कम। सहायता: ब्रेल, सफेद छड़ी, स्क्रीन रीडर।"),
 ("अल्प दृष्टि (Low Vision)", "सुधार के बाद भी दृष्टि 6/18 से 3/60 के बीच, या दृष्टि क्षेत्र 40 से 10 डिग्री तक। सहायता: बड़े अक्षर, मैग्नीफायर।"),
 ("कुष्ठ मुक्त व्यक्ति (Leprosy Cured)", "कुष्ठ ठीक हो चुका हो, पर हाथ-पैर या आँख में संवेदना की कमी या विकृति रह गई हो।"),
 ("श्रवण बाधिता (Hearing Impairment)", "बधिर: दोनों कानों में 70 dB या अधिक हानि। ऊँचा सुनना: 60 से 70 dB। सहायता: श्रवण यंत्र, सांकेतिक भाषा।"),
 ("चलन दिव्यांगता (Locomotor)", "हड्डी, मांसपेशी या तंत्रिका के कारण स्वयं या वस्तुओं को चलाने में कठिनाई। सहायता: व्हीलचेयर, रैंप।"),
 ("बौनापन (Dwarfism)", "चिकित्सीय या आनुवंशिक कारण से वयस्क की लंबाई 147 सेमी या कम।"),
 ("बौद्धिक दिव्यांगता (Intellectual)", "बौद्धिक कार्य (तर्क, सीखना) और अनुकूल व्यवहार, दोनों में महत्वपूर्ण सीमाएँ। सहायता: IEP, जीवन कौशल प्रशिक्षण।"),
 ("मानसिक रोग (Mental Illness)", "सोच, मनोदशा, बोध या स्मृति का गंभीर विकार जो निर्णय और दैनिक जीवन को प्रभावित करे। बौद्धिक दिव्यांगता इसमें शामिल नहीं।"),
 ("ऑटिज़्म (ASD)", "तंत्रिका विकास की स्थिति: सामाजिक संवाद में कठिनाई और दोहराव वाला व्यवहार। सहायता: दृश्य संकेत, तय दिनचर्या।"),
 ("सेरेब्रल पाल्सी", "जन्म से पहले, दौरान या तुरंत बाद मस्तिष्क की क्षति से गति और मांसपेशी तालमेल प्रभावित। सहायता: फिजियोथेरेपी।"),
 ("मस्कुलर डिस्ट्रॉफी", "आनुवंशिक रोगों का समूह जिसमें मांसपेशियाँ धीरे-धीरे कमज़ोर होती हैं।"),
 ("दीर्घकालिक तंत्रिका रोग", "Chronic neurological conditions: अनुसूची में इसके अंतर्गत मल्टीपल स्क्लेरोसिस और पार्किंसन रोग रखे गए हैं।"),
 ("विशिष्ट अधिगम अक्षमता (SLD)", "भाषा पढ़ने, लिखने, बोलने या गणित में कठिनाई, जैसे डिस्लेक्सिया, डिस्ग्राफिया, डिस्कैल्कुलिया।"),
 ("मल्टीपल स्क्लेरोसिस", "तंत्रिकाओं की माइलिन परत को क्षति पहुँचाने वाला रोग, जिससे मस्तिष्क और रीढ़ का संदेश बाधित होता है।"),
 ("वाक् एवं भाषा दिव्यांगता", "लेरिंजेक्टोमी या अफेज़िया जैसी स्थिति से बोलने या भाषा में स्थायी कठिनाई। सहायता: स्पीच थेरेपी।"),
 ("थैलेसीमिया", "आनुवंशिक रक्त विकार जिसमें हीमोग्लोबिन कम बनता है।"),
 ("हीमोफीलिया", "आनुवंशिक रोग, ज़्यादातर पुरुषों में, जिसमें खून देर से जमता है।"),
 ("सिकल सेल रोग", "आनुवंशिक रक्त विकार: लाल कोशिकाएँ हँसिया आकार की, खून की कमी और दर्द के दौरे।"),
 ("बहु दिव्यांगता (Multiple)", "निर्दिष्ट दिव्यांगताओं में से एक से अधिक, बधिर-अंधता सहित।"),
 ("एसिड अटैक पीड़ित", "तेज़ाब या संक्षारक पदार्थ से विकृति वाला व्यक्ति।"),
 ("पार्किंसन रोग", "बढ़ने वाला तंत्रिका रोग: कंपन, अकड़न और धीमी गति।"),
]] + [
 ("RPwD Act 2016", "19 अप्रैल 2017 से लागू, 21 दिव्यांगताएँ। बेंचमार्क: कम से कम 40%। धारा 31: 6 से 18 वर्ष तक मुफ्त शिक्षा। धारा 32: उच्च शिक्षा में कम से कम 5% आरक्षण। धारा 34: सरकारी नौकरी में कम से कम 4%।", "India Code, DEPwD"),
 ("राष्ट्रीय न्यास अधिनियम 1999", "ऑटिज़्म, सेरेब्रल पाल्सी, बौद्धिक और बहु दिव्यांगता वाले व्यक्तियों के कल्याण व कानूनी संरक्षकता के लिए।", "National Trust Act 1999"),
 ("RCI अधिनियम 1992", "भारतीय पुनर्वास परिषद पुनर्वास और विशेष शिक्षा के पाठ्यक्रम व पेशेवरों के पंजीकरण को विनियमित करती है।", "RCI Act 1992"),
 ("मानसिक स्वास्थ्य देखभाल अधिनियम 2017", "मानसिक रोग वाले व्यक्तियों को देखभाल का अधिकार और अग्रिम निर्देश (advance directive) की व्यवस्था।", "Mental Healthcare Act 2017"),
]

def note_text(i):
    t, b, src = NOTES[i]
    return f"<b>अध्ययन नोट {i + 1}: {t}</b>\n\n{b}\n\nआधार: {src}"

async def post_note(context):
    cutoff = (datetime.now(IST) - timedelta(days=2)).isoformat()
    if select("posted=0 AND published>?", (cutoff,), 1):
        return
    n = db.execute("SELECT count(*) FROM notes").fetchone()[0]
    await context.bot.send_message(os.environ["CHANNEL_ID"], note_text(n % len(NOTES)), parse_mode="HTML")
    with db:
        db.execute("INSERT INTO notes VALUES(?)", (n,))

async def notes_cmd(update, context):
    a = context.args[0] if context.args else ""
    if a.isdecimal() and 0 < int(a) <= len(NOTES):
        text = note_text(int(a) - 1)
    else:
        text = "ऐसे लिखें: /notes 1\n\n" + "\n".join(f"{i}. {x[0]}" for i, x in enumerate(NOTES, 1))
    await update.effective_message.reply_text(text, parse_mode="HTML")

select_all = select
def select(where="1", args=(), limit=5):
    rows = select_all(where, args, 5000)
    return [r for r in rows if ok(r[1]) and "news.google.com" not in r[0]][:limit]

TRUSTED = ("gov.in", "nic.in", "who.int", "un.org", "thehindu.com", "indianexpress.com", "hindustantimes.com", "livehindustan.com", "timesofindia.indiatimes.com", "navbharattimes.indiatimes.com", "jagran.com", "amarujala.com", "bhaskar.com", "ndtv.com", "aajtak.in")
NAMES_OK = ("pib", "gov.in", "अमर उजाला", "जागरण", "भास्कर", "हिन्दुस्तान", "नवभारत", "आज तक", "the hindu", "indian express", "hindustan", "times of india", "navbharat", "jagran", "amar ujala", "bhaskar", "ndtv", "dd news", "aaj tak")
select_any = select
def trusted(row):
    host = urllib.parse.urlparse(row[0]).hostname or ""
    if any(host == d or host.endswith("." + d) for d in TRUSTED):
        return True
    return (host == "news.google.com" or host == "msn.com" or host.endswith(".msn.com")) and any(n in row[2].lower() for n in NAMES_OK)

def select(where="1", args=(), limit=5):
    return [r for r in select_any(where, args, 5000) if trusted(r)][:limit]

# --- vistrit notes ---
DETAIL = """किताब या वस्तु छूकर पहचानना, चलने में सहारा लेना|ब्रेल, स्पर्श सामग्री, ऑडियो पुस्तक, चलन-अभ्यास (O&M)
किताब बहुत पास लाना, बोर्ड पढ़ने में कठिनाई|बड़े अक्षर, अच्छा प्रकाश, गहरा कंट्रास्ट, आगे बैठाना
सुन्न त्वचा, हाथ-पैर में विकृति|सुरक्षित उपकरण, लिखने के लिए पकड़ सहायक, भेदभाव रहित माहौल
नाम पुकारने पर प्रतिक्रिया न देना, देर से बोलना|सांकेतिक भाषा, दृश्य सामग्री, बच्चे की ओर मुँह करके बोलना
चलने, पकड़ने या बैठने में कठिनाई|रैंप, अनुकूल फर्नीचर, लिखने के लिए अतिरिक्त समय
उम्र के हिसाब से बहुत कम लंबाई|सही ऊँचाई की मेज-कुर्सी, पहुँच में सामान
देर से सीखना, रोज़मर्रा के कामों में मदद की ज़रूरत|IEP, काम को छोटे चरणों में बाँटना, बार-बार अभ्यास
मनोदशा या व्यवहार में लंबा और गंभीर बदलाव|शांत माहौल, लचीली समय-सीमा, परामर्शदाता से सहयोग
आँख न मिलाना, दोहराव, बदलाव से परेशानी|चित्र-कार्ड, तय दिनचर्या, छोटे स्पष्ट निर्देश, संवेदी विराम
अकड़ी या ढीली मांसपेशियाँ, असंतुलन|सही बैठक, फिजियो व ऑक्यूपेशनल थेरेपी, AAC साधन
बार-बार गिरना, सीढ़ी चढ़ने में कठिनाई|थकान से बचाव, विश्राम, सुलभ कक्षा
लंबे समय तक कमज़ोरी, संतुलन या तालमेल की दिक्कत|लचीली उपस्थिति, विश्राम, नोट्स उपलब्ध कराना
अक्षर उलटना, धीरे पढ़ना, वर्तनी या गणना में गलती|बहु-संवेदी शिक्षण, अतिरिक्त समय, मौखिक परीक्षा
थकान, धुंधला दिखना, संतुलन बिगड़ना|छोटे सत्र, विश्राम, डिजिटल नोट्स
अस्पष्ट उच्चारण, शब्द ढूँढने में कठिनाई|स्पीच थेरेपी, बोलने का समय देना, चित्र या AAC
खून की कमी, थकान, बार-बार इलाज|अनुपस्थिति पर अतिरिक्त कक्षा, थकाने वाले काम से राहत
आसानी से नील पड़ना, देर तक खून बहना|चोट से बचाव, आपातकालीन योजना
दर्द के दौरे, थकान, पीलापन|पानी पीने और विश्राम की छूट, पढ़ाई की भरपाई
एक साथ कई क्षेत्रों में सहायता की ज़रूरत|टीम आधारित IEP, स्पर्श संकेत, व्यक्तिगत सहायता
त्वचा या अंगों की विकृति, कभी दृष्टि हानि|सम्मानजनक व्यवहार, परामर्श, ज़रूरत के अनुसार साधन
हाथ कांपना, धीमी चाल, धीमी आवाज़|अतिरिक्त समय, टाइपिंग या आवाज़ से लिखने के साधन""".splitlines()

for i, line in enumerate(DETAIL):
    t, b, src = NOTES[i]
    signs, teach = line.split("|")
    NOTES[i] = (t, f"परिभाषा: {b}\n\nसंभावित लक्षण: {signs}\n\nशिक्षण और सहयोग: {teach}\n\nध्यान दें: पहचान और प्रमाणपत्र केवल अधिकृत विशेषज्ञ देते हैं। लक्षण और शिक्षण सामान्य शैक्षिक जानकारी है।", "परिभाषा: " + src)

ACTS = [
 "\n\nमुख्य बातें: धारा 3 समानता और गैर-भेदभाव, धारा 16 समावेशी शिक्षा। अधिनियम में 17 अध्याय और 102 धाराएँ हैं। केंद्र में मुख्य आयुक्त और राज्यों में राज्य आयुक्त शिकायतें देखते हैं।",
 "\n\nमुख्य बातें: राष्ट्रीय न्यास एक वैधानिक निकाय है। स्थानीय स्तर की समिति कानूनी संरक्षक नियुक्त करती है। निरामया स्वास्थ्य बीमा इसकी योजनाओं में से एक है।",
 "\n\nमुख्य बातें: विशेष शिक्षक के रूप में काम करने के लिए RCI में पंजीकरण (CRR नंबर) ज़रूरी है। पंजीकरण का समय पर नवीनीकरण कराएँ।",
 "\n\nमुख्य बातें: नामित प्रतिनिधि चुनने का अधिकार, मानसिक स्वास्थ्य पुनरीक्षण बोर्ड, और भेदभाव से सुरक्षा।",
]
for i, extra in enumerate(ACTS, 21):
    t, b, src = NOTES[i]
    NOTES[i] = (t, b + extra, src)

def main():
    from telegram.ext import Application, CommandHandler
    load_env()
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # token log mein na aaye
    os.environ["CHANNEL_ID"]  # na ho to turant ruk jaye
    app = Application.builder().token(os.environ["BOT_TOKEN"]).post_init(restore).post_stop(backup_db).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler(list(QUERIES), category))
    app.add_handler(CommandHandler("search", search))
    app.add_error_handler(on_error)
    app.job_queue.run_repeating(check_news, interval=120, first=10)
    app.job_queue.run_daily(digest, time(9, 0, tzinfo=IST))
    app.job_queue.run_repeating(check_sarkari, interval=120, first=60)
    if os.getenv("PORT"):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        class Ping(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(b"OK")
            do_HEAD = do_GET
        server = HTTPServer(("0.0.0.0", int(os.environ["PORT"])), Ping)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    app.job_queue.run_repeating(backup_db, interval=60, first=30)
    app.add_handler(CommandHandler("notes", notes_cmd))
    app.job_queue.run_repeating(post_note, interval=1800, first=300)
    app.run_polling()

if __name__ == "__main__":
    main()
