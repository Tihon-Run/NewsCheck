
import os
import re
import asyncio
import logging
from urllib.parse import quote, urlparse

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

# ---------------- НАСТРОЙКИ ----------------

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; NewsCheck/2.0)"
}

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

# Домены известных информационных и официальных источников.
# Это ориентир для предварительной оценки, а не гарантия достоверности.
TRUSTED_DOMAINS = {
    "reuters.com",
    "apnews.com",
    "bbc.com",
    "bbc.co.uk",
    "dw.com",
    "france24.com",
    "theguardian.com",
    "nasa.gov",
    "esa.int",
    "who.int",
    "un.org",
    "gov.uk",
    "interfax.ru",
    "tass.ru",
    "rbc.ru",
    "kommersant.ru",
    "vedomosti.ru",
    "fontanka.ru",
    "ria.ru",
}

STOP_WORDS = {
    "это", "как", "что", "для", "при", "или", "его", "её",
    "они", "она", "оно", "они", "так", "уже", "ещё", "нет",
    "да", "был", "была", "были", "будет", "будут", "стал",
    "стала", "стали", "который", "которая", "которые",
    "этот", "эта", "эти", "того", "также", "после",
    "перед", "между", "через", "всего", "может", "могут",
    "сообщает", "сообщили", "заявил", "заявила",
    "рассказал", "рассказала", "стало", "стало известно",
    "сегодня", "вчера", "завтра", "год", "года", "году",
    "лет", "тысяч", "миллионов", "человек",
    "по", "на", "в", "во", "из", "от", "до", "за",
    "с", "со", "к", "ко", "о", "об", "и", "а", "но",
    "не", "ни", "же", "ли", "бы", "то", "мы", "вы",
    "я", "он", "их", "им", "мне", "нас", "вас",
}

SUSPICIOUS_WORDS = {
    "сенсация", "сенсационный", "шок", "шокирующий",
    "срочно", "невероятно", "шокирующая", "скандал",
    "тайно", "скрывают", "шокирующие", "сенсационно",
}

# ---------------- ПОДГОТОВКА ТЕКСТА ----------------

def normalize_word(word):
    word = word.lower()

    # Простая нормализация окончаний русских слов.
    # Это не полноценный морфологический анализ.
    suffixes = (
        "иями", "ями", "ами", "ого", "ему", "ому",
        "ыми", "ими", "ая", "яя", "ое", "ее",
        "ые", "ие", "ый", "ий", "ой", "ей",
        "ов", "ев", "ам", "ям", "ах", "ях",
        "ом", "ем", "ую", "юю", "а", "я",
        "ы", "и", "у", "ю", "е", "о",
    )

    for suffix in suffixes:
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[:-len(suffix)]

    return word


def get_words(text):
    words = re.findall(r"[а-яёa-z0-9]+", text.lower())

    result = set()

    for word in words:
        if word in STOP_WORDS:
            continue

        if len(word) < 2:
            continue

        result.add(normalize_word(word))

    return result


def make_search_queries(text):
    words = get_words(text)

    if not words:
        return []

    # Первый запрос — исходное сообщение.
    exact_query = '"' + text[:160].replace('"', "") + '"'

    # Второй запрос — содержательные слова.
    important_words = list(words)[:8]
    main_query = " ".join(important_words)

    queries = [exact_query]

    if main_query:
        queries.append(main_query)

    return queries


# ---------------- ПОЛУЧЕНИЕ ТЕКСТА ПО ССЫЛКЕ ----------------

def extract_url(text):
    match = re.search(r"https?://\S+", text)

    if not match:
        return None

    return match.group(0).rstrip(".,!?)\"]}")


def get_page_text(url):
    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=12,
        )

        response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")

        for element in soup([
            "script", "style", "nav", "footer",
            "header", "aside", "noscript"
        ]):
            element.decompose()

        title = soup.title.get_text(" ", strip=True) if soup.title else ""

        paragraphs = [
            p.get_text(" ", strip=True)
            for p in soup.find_all("p")
        ]

        content = " ".join(paragraphs)

        return (title + " " + content)[:7000]

    except Exception as error:
        logging.warning("Не удалось открыть ссылку: %s", error)
        return None


# ---------------- ПОИСК ПУБЛИКАЦИЙ ----------------

def get_domain(url):
    try:
        return urlparse(url).netloc.lower().replace("www.", "")
    except Exception:
        return ""


def is_trusted_domain(domain):
    return any(
        domain == trusted or domain.endswith("." + trusted)
        for trusted in TRUSTED_DOMAINS
    )


def search_google_news(query):
    url = (
        "https://news.google.com/rss/search?q="
        + quote(query)
        + "&hl=ru&gl=RU&ceid=RU:ru"
    )

    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=15,
        )

        response.raise_for_status()

        feed = feedparser.parse(response.content)

        return feed.entries

    except Exception as error:
        logging.warning("Ошибка поиска: %s", error)
        return []


def find_relevant_news(text):
    queries = make_search_queries(text)

    if not queries:
        return []

    original_words = get_words(text)

    results = {}

    for query in queries:
        entries = search_google_news(query)

        for entry in entries:
            title = entry.get("title", "")
            link = entry.get("link", "")

            if not title or not link:
                continue

            title_words = get_words(title)

            matched = original_words.intersection(title_words)

            if len(matched) < 2:
                continue

            relevance = len(matched) / max(len(original_words), 1)

            # Не показываем слабые совпадения.
            if relevance < 0.30:
                continue

            source = entry.get("source", {})
            publisher = source.get("title", "Источник не указан")
            source_url = source.get("href", "")
            domain = get_domain(source_url or link)

            results[link] = {
                "title": title,
                "link": link,
                "publisher": publisher,
                "domain": domain,
                "trusted": is_trusted_domain(domain),
                "relevance": relevance,
                "published": entry.get("published", ""),
            }

    sorted_results = sorted(
        results.values(),
        key=lambda item: (
            item["trusted"],
            item["relevance"],
        ),
        reverse=True,
    )

    return sorted_results[:5]


# ---------------- АНАЛИЗ ----------------

def analyze_text(text, results):
    words = get_words(text)

    warnings = []

    suspicious = [
        word for word in SUSPICIOUS_WORDS
        if word in text.lower()
    ]

    if suspicious:
        warnings.append(
            "Обнаружены эмоциональные или сенсационные формулировки."
        )

    if len(words) < 4:
        warnings.append(
            "Сообщение короткое: для полноценной проверки "
            "может не хватать контекста."
        )

    trusted_sources = {
        item["domain"]
        for item in results
        if item["trusted"] and item["domain"]
    }

    all_sources = {
        item["domain"]
        for item in results
        if item["domain"]
    }

    if len(trusted_sources) >= 2:
        status = "Скорее всего, достоверно"
        explanation = (
            "Найдены релевантные публикации как минимум "
            "из двух разных известных источников. "
            "Это предварительное подтверждение, а не гарантия истины."
        )

    elif len(trusted_sources) == 1:
        status = "Найдены заслуживающие внимания источники"
        explanation = (
            "Обнаружена релевантная публикация на известном ресурсе. "
            "Для более уверенного вывода нужны дополнительные подтверждения."
        )

    elif len(all_sources) >= 2:
        status = "Есть похожие публикации, но подтверждений недостаточно"
        explanation = (
            "Найдены публикации, однако их надёжность "
            "не удалось уверенно установить."
        )

    else:
        status = "Недостаточно данных"
        explanation = (
            "Подходящих публикаций для предварительного подтверждения "
            "не найдено."
        )

    return status, explanation, warnings


# ---------------- ФОРМИРОВАНИЕ ОТВЕТА ----------------

def build_answer(text, results):
    status, explanation, warnings = analyze_text(text, results)

    answer = (
        "🔎 <b>NewsCheck — результат проверки</b>\n\n"
        f"📊 <b>Предварительная оценка:</b>\n"
        f"<b>{status}</b>\n\n"
        f"{explanation}\n"
    )

    if warnings:
        answer += "\n⚠️ <b>Замечания:</b>\n"

        for warning in warnings:
            answer += f"• {warning}\n"

    if results:
        answer += "\n📰 <b>Найденные публикации:</b>\n"

        for index, item in enumerate(results, start=1):
            publisher = item["publisher"]
            title = item["title"]
            link = item["link"]

            answer += (
                f"\n{index}. <b>{publisher}</b>\n"
                f"{title}\n"
                f'<a href="{link}">Открыть публикацию</a>\n'
            )

    else:
        answer += (
            "\n📰 Подходящих публикаций не найдено. "
            "Это не означает, что сообщение ложное."
        )

    answer += (
        "\n\n<i>Важно: NewsCheck выполняет автоматический "
        "предварительный анализ. Он не гарантирует достоверность "
        "и не заменяет проверку первоисточников.</i>"
    )

    return answer


# ---------------- TELEGRAM ----------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🔎 <b>NewsCheck</b>\n\n"
        "Отправь мне новость или ссылку на публикацию.\n\n"
        "Я выполню предварительный анализ, поищу "
        "похожие материалы и покажу найденные источники.\n\n"
        "Важно: бот не выносит окончательный вердикт "
        "о правдивости информации.",
        parse_mode="HTML",
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Как пользоваться NewsCheck:\n\n"
        "1. Отправь текст новости.\n"
        "2. Или отправь ссылку на публикацию.\n"
        "3. Дождись результатов поиска.\n\n"
        "Бот покажет предварительную оценку и найденные материалы.",
    )


async def handle_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip()

    if len(text) < 10:
        await update.message.reply_text(
            "Сообщение слишком короткое. Отправь более полный текст новости."
        )
        return

    if len(text) > 5000:
        await update.message.reply_text(
            "Сообщение слишком длинное. Максимум — 5000 символов."
        )
        return

    status_message = await update.message.reply_text(
        "🔎 Анализирую сообщение и ищу публикации..."
    )

    url = extract_url(text)

    if url:
        page_text = await asyncio.to_thread(get_page_text, url)

        if page_text and len(page_text.strip()) > 50:
            text_for_search = page_text
        else:
            text_for_search = text
    else:
        text_for_search = text

    results = await asyncio.to_thread(
        find_relevant_news,
        text_for_search,
    )

    answer = build_answer(text_for_search, results)

    await status_message.edit_text(
        answer,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


def main():
    if not TOKEN:
        raise RuntimeError(
            "Не найден TELEGRAM_BOT_TOKEN. "
            "Добавь токен в GitHub Secrets."
        )

    application = (
        Application.builder()
        .token(TOKEN)
        .concurrent_updates(4)
        .build()
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
    )

    logging.info("NewsCheck запущен")

    application.run_polling()


if __name__ == "__main__":
    main()
