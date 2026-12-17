import os
import re
import logging
from urllib.parse import urlparse

import requests
import feedparser
from bs4 import BeautifulSoup
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; NewsCheckBot/1.0)"}

def extract_url(text):
    match = re.search(r"https?://\S+", text)
    return match.group(0).rstrip(".,!?)\"]'") if match else None

def get_page_text(url):
    try:
        response = requests.get(url, headers=HEADERS, timeout=12)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
            tag.decompose()
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        body = " ".join(soup.stripped_strings)
        return (title + "\n" + body)[:12000]
    except Exception:
        return None

def analyze_text(text, url=None):
    findings = []
    lower = text.lower()

    sensational = ["шок", "срочно", "сенсация", "шокирующ", "это скрывают", "немедленно распространяйте"]
    categorical = ["100%", "точно известно", "все знают", "без сомнения", "доказано"]
    if any(word in lower for word in sensational):
        findings.append("Есть эмоциональные или сенсационные формулировки.")
    if any(word in lower for word in categorical):
        findings.append("Есть категоричные утверждения без оговорок.")
    if not re.search(r"\b(20\d{2}|вчера|сегодня|январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)\b", lower):
        findings.append("Не обнаружена явная дата или временная привязка.")
    source_words = ["сообщает", "заявил", "по данным", "источник", "пресс-служб", "опубликовал"]
    if not any(word in lower for word in source_words):
        findings.append("Не найдено явное указание на источник информации.")
    if len(text.split()) < 35:
        findings.append("Текст короткий: контекста может быть недостаточно.")
    if url:
        host = urlparse(url).netloc.lower().replace("www.", "")
        if host in {"t.me", "tinyurl.com", "bit.ly"}:
            findings.append("Ссылка ведёт на платформу или сокращатель, а не обязательно на первоисточник.")
    return findings

def search_similar(text):
    words = re.findall(r"[А-Яа-яЁёA-Za-z0-9]{4,}", text)
    stop = {"который", "которая", "которые", "этого", "также", "после", "перед", "сообщает", "заявил"}
    terms = []
    for word in words:
        w = word.lower()
        if w not in stop and w not in terms:
            terms.append(w)
        if len(terms) >= 7:
            break
    if not terms:
        return []
    query = " ".join(terms)
    rss_url = "https://news.google.com/rss/search?q=" + requests.utils.quote(query) + "&hl=ru&gl=RU&ceid=RU:ru"
    try:
        feed = feedparser.parse(rss_url)
        return [(entry.get("title", "Без заголовка"), entry.get("link", "")) for entry in feed.entries[:5]]
    except Exception:
        return []

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Привет! Я NewsCheck — инструмент предварительной проверки новостей.\n\n"
        "Отправь текст новости или ссылку на публикацию. Я отмечу некоторые признаки, "
        "которые стоит проверить, и попробую найти похожие публикации.\n\n"
        "Важно: бот не определяет достоверность новости и не заменяет проверку первоисточников."
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Отправь текст новости или URL. Команда /start — краткая инструкция.")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = (update.message.text or "").strip()
    if not raw:
        return
    url = extract_url(raw)
    if url:
        page_text = get_page_text(url)
        text = page_text or raw
    else:
        text = raw

    findings = analyze_text(text, url)
    results = search_similar(text[:3000])

    if len(findings) >= 4:
        risk = "Повышенное количество признаков для дополнительной проверки"
    elif len(findings) >= 2:
        risk = "Есть признаки, требующие внимания"
    else:
        risk = "Мало обнаруженных предупреждающих признаков"

    lines = [
        "🔎 NewsCheck — предварительный анализ",
        "",
        f"Оценка: {risk}",
        "",
        "Замечания:"
    ]
    if findings:
        lines.extend("• " + item for item in findings)
    else:
        lines.append("• По выбранным правилам явных предупреждающих признаков не найдено.")
    lines += ["", "Похожие публикации:"]
    if results:
        lines.extend(f"• {title}\n{link}" for title, link in results)
    else:
        lines.append("• Не удалось получить результаты поиска.")

    lines += [
        "",
        "Важно: наличие похожих публикаций не доказывает правдивость сообщения. "
        "Проверяй дату, автора, первоисточник и независимые подтверждения."
    ]
    await update.message.reply_text("\n".join(lines), disable_web_page_preview=True)

def main():
    if not TOKEN:
        raise RuntimeError("Не задана переменная окружения TELEGRAM_BOT_TOKEN")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    logging.info("NewsCheck bot started")
    app.run_polling()

if __name__ == "__main__":
    main()
