
import os
import re
import logging
from urllib.parse import urlparse

import requests
import feedparser
from bs4 import BeautifulSoup
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; NewsCheckBot/2.0)"
}

STOPWORDS = set("""
это этот эта эти его её они оно для при или что как так уже еще ещё
также который которая которые были было будет будут может могут
своей свой свои после перед между через над под без есть нет всего
очень более менее срочно сенсация сенсационное сенсационный шок
шокирующий невероятный скандал эксперт эксперты подробности сообщает
сообщили заявил заявили утверждают якобы ученые учёные люди человек
новый новая новое российских российский российская
""".split())


def extract_url(text):
    match = re.search(r"https?://\S+", text)
    if match:
        return match.group(0).rstrip(".,!?)\"]'")
    return None


def get_page_text(url):
    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=15
        )
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")

        for tag in soup([
            "script", "style", "noscript",
            "header", "footer", "nav"
        ]):
            tag.decompose()

        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        body = " ".join(soup.stripped_strings)

        return (title + "\n" + body)[:12000]

    except Exception as error:
        logging.warning("Ошибка открытия страницы: %s", error)
        return None


def tokenize(text):
    words = re.findall(
        r"[А-Яа-яЁёA-Za-z0-9]{4,}",
        text.lower()
    )

    return [
        word for word in words
        if word not in STOPWORDS and not word.isdigit()
    ]


def analyze_text(text, url=None):
    findings = []
    lower = text.lower()

    sensational = [
        "шок",
        "срочно",
        "сенсация",
        "сенсационн",
        "шокирующ",
        "это скрывают",
        "немедленно распространяйте"
    ]

    categorical = [
        "100%",
        "точно известно",
        "все знают",
        "без сомнения",
        "доказано"
    ]

    if any(word in lower for word in sensational):
        findings.append(
            "Обнаружены эмоциональные или сенсационные формулировки."
        )

    if any(word in lower for word in categorical):
        findings.append(
            "Обнаружены категоричные утверждения."
        )

    if not re.search(
        r"\b(20\d{2}|вчера|сегодня|январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)\b",
        lower
    ):
        findings.append(
            "Не обнаружена явная дата или временная привязка."
        )

    source_words = [
        "сообщает", "заявил", "по данным",
        "источник", "пресс-служб", "опубликовал"
    ]

    if not any(word in lower for word in source_words):
        findings.append(
            "Не найдено явное указание на источник информации."
        )

    if len(text.split()) < 35:
        findings.append(
            "Текст короткий: контекста может быть недостаточно."
        )

    if url:
        host = urlparse(url).netloc.lower().replace("www.", "")
        if host in ["t.me", "bit.ly", "tinyurl.com"]:
            findings.append(
                "Ссылка ведёт на платформу или сокращатель."
            )

    return findings


def build_search_query(text):
    words = tokenize(text[:5000])

    if not words:
        return ""

    frequencies = {}

    for word in words:
        frequencies[word] = frequencies.get(word, 0) + 1

    ranked = sorted(
        frequencies,
        key=lambda word: (-frequencies[word], -len(word), word)
    )

    return " ".join(ranked[:5])


def search_similar(text):
    query = build_search_query(text)

    if not query:
        return []

    rss_url = (
        "https://news.google.com/rss/search?q="
        + requests.utils.quote(query)
        + "&hl=ru&gl=RU&ceid=RU:ru"
    )

    try:
        feed = feedparser.parse(rss_url)

        query_words = set(tokenize(query))
        results = []
        seen = set()

        for entry in feed.entries[:25]:
            title = entry.get("title", "Без заголовка")
            link = entry.get("link", "")

            title_words = set(tokenize(title))

            if not title_words or not query_words:
                continue

            overlap = len(query_words & title_words)
            relevance = overlap / len(query_words)

            # Отбрасываем слабые совпадения.
            if relevance < 0.4:
                continue

            if title.lower() in seen:
                continue

            seen.add(title.lower())

            results.append({
                "title": title,
                "link": link,
                "relevance": relevance
            })

        results.sort(
            key=lambda item: item["relevance"],
            reverse=True
        )

        return results[:5]

    except Exception as error:
        logging.warning("Ошибка поиска: %s", error)
        return []


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Привет! Я NewsCheck.\n\n"
        "Отправь мне текст новости или ссылку на публикацию.\n\n"
        "Я проверю некоторые признаки текста и попробую "
        "найти похожие публикации в интернете.\n\n"
        "Важно: я не определяю окончательно, правдива новость или нет."
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Отправь текст новости или ссылку на неё.\n"
        "Команда /start — инструкция."
    )


async def handle_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    raw = (update.message.text or "").strip()

    if not raw:
        return

    url = extract_url(raw)

    if url:
        page_text = get_page_text(url)
        text = page_text if page_text else raw
    else:
        text = raw

    findings = analyze_text(text, url)
    results = search_similar(text)

    if len(findings) >= 4:
        risk = "Много признаков, требующих проверки"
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
        for finding in findings:
            lines.append("• " + finding)
    else:
        lines.append(
            "• Явных предупреждающих признаков не обнаружено."
        )

    lines.extend(["", "Похожие публикации:"])

    if results:
        for item in results:
            lines.append(
                f"• {item['title']}\n{item['link']}"
            )
    else:
        lines.append(
            "• Подходящих публикаций не найдено."
        )

    lines.extend([
        "",
        "Важно: похожие публикации не доказывают "
        "достоверность новости. Проверяй первоисточники "
        "и независимые подтверждения."
    ])

    await update.message.reply_text(
        "\n".join(lines),
        disable_web_page_preview=True
    )


def main():
    if not TOKEN:
        raise RuntimeError(
            "Не задан TELEGRAM_BOT_TOKEN"
        )

    app = (
        Application.builder()
        .token(TOKEN)
        .concurrent_updates(8)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_message
        )
    )

    logging.info("NewsCheck bot started")

    app.run_polling()


if __name__ == "__main__":
    main()
