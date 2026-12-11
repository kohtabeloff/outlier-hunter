#!/usr/bin/env python3
"""
Охотник — поиск залетевших роликов в нише.

Собирает свежие ролики с Instagram (официальный API), YouTube и TikTok (yt-dlp),
посты из Telegram-каналов (публичная веб-версия), считает медиану автора и lift,
пишет отчёт в markdown.

Запуск:
    python3 охотник.py пример            # собрать + отчёт
    python3 охотник.py пример --только-отчёт
    python3 охотник.py ai --источники=telegram,instagram   # только эти платформы
    python3 охотник.py --проверить       # проверить доступы (Instagram)

Зависимости: python3 (стандартная библиотека) + yt-dlp для YouTube/TikTok.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html import unescape
from datetime import date, datetime, timedelta
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parent
ДАННЫЕ = КОРЕНЬ / "данные"
ОТЧЁТЫ = КОРЕНЬ / "отчёты"
НИШИ = КОРЕНЬ / "ниши"

ВЕРСИЯ_GRAPH = "v23.0"
GRAPH = f"https://graph.facebook.com/{ВЕРСИЯ_GRAPH}"


# ---------------------------------------------------------------- окружение

def загрузить_env():
    """Читает .env рядом со скриптом. Переменные не перезаписывают уже заданные."""
    файл = КОРЕНЬ / ".env"
    if not файл.exists():
        return
    for строка in файл.read_text(encoding="utf-8").splitlines():
        строка = строка.strip()
        if not строка or строка.startswith("#") or "=" not in строка:
            continue
        ключ, значение = строка.split("=", 1)
        os.environ.setdefault(ключ.strip(), значение.strip().strip('"').strip("'"))


# ---------------------------------------------------------------- утилиты

def запрос_json(url, таймаут=60):
    try:
        with urllib.request.urlopen(url, timeout=таймаут) as ответ:
            return json.loads(ответ.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        тело = e.read().decode("utf-8", errors="replace")
        try:
            ошибка = json.loads(тело)["error"]
            raise RuntimeError(f"API {e.code}: {ошибка.get('message')} "
                               f"(код {ошибка.get('code')})") from None
        except (ValueError, KeyError):
            raise RuntimeError(f"HTTP {e.code}: {тело[:300]}") from None


def медиана(значения):
    значения = sorted(з for з in значения if з is not None)
    if not значения:
        return None
    с = len(значения)
    середина = с // 2
    if с % 2:
        return float(значения[середина])
    return (значения[середина - 1] + значения[середина]) / 2


def дата_из_iso(значение):
    if not значение:
        return None
    try:
        return datetime.fromisoformat(значение.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def дата_из_yt(значение):
    if not значение or значение == "NA":
        return None
    try:
        return datetime.strptime(значение, "%Y%m%d").date()
    except ValueError:
        return None


# ---------------------------------------------------------------- Instagram

def ig_пользователь_аккаунта(токен):
    """Возвращает IG user id бизнес-аккаунта, привязанного к твоей странице Facebook."""
    кэш = ДАННЫЕ / "_instagram_user.json"
    if кэш.exists():
        return json.loads(кэш.read_text(encoding="utf-8"))["ig_user_id"]

    данные = запрос_json(f"{GRAPH}/me/accounts?fields=id,name,instagram_business_account"
                          f"&access_token={urllib.parse.quote(токен)}")
    for страница in данные.get("data", []):
        бизнес = страница.get("instagram_business_account")
        if бизнес:
            ДАННЫЕ.mkdir(parents=True, exist_ok=True)
            кэш.write_text(json.dumps({
                "ig_user_id": бизнес["id"],
                "страница": страница.get("name"),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            return бизнес["id"]
    raise RuntimeError(
        "У токена нет страницы с привязанным Instagram бизнес/creator аккаунтом. "
        "Привяжи IG-аккаунт к странице Facebook и выдай права instagram_basic, "
        "instagram_manage_insights, pages_read_engagement."
    )


def ig_собрать(логин, токен, ig_user_id, лимит=50):
    """Чужие посты через business_discovery. Возвращает список постов."""
    поля = ("business_discovery.username(%s){followers_count,media_count,"
            "media.limit(%d){id,caption,media_type,media_product_type,permalink,"
            "timestamp,like_count,comments_count,view_count}}" % (логин, лимит))
    url = (f"{GRAPH}/{ig_user_id}?fields={urllib.parse.quote(поля)}"
           f"&access_token={urllib.parse.quote(токен)}")
    ответ = запрос_json(url)
    бизнес = ответ.get("business_discovery")
    if not бизнес:
        raise RuntimeError("аккаунт не найден или он личный (нужен бизнес/creator)")

    подписчики = бизнес.get("followers_count")
    посты = []
    for м in бизнес.get("media", {}).get("data", []):
        посты.append({
            "платформа": "instagram",
            "автор": логин,
            "id": м.get("id"),
            "ссылка": м.get("permalink"),
            "подпись": (м.get("caption") or "").strip(),
            "дата": (м.get("timestamp") or "")[:10] or None,
            "тип": м.get("media_product_type") or м.get("media_type"),
            "просмотры": м.get("view_count"),
            "лайки": м.get("like_count"),
            "комментарии": м.get("comments_count"),
            "подписчиков": подписчики,
        })
    return посты


# ---------------------------------------------------------------- yt-dlp

def _yt(args, таймаут=180):
    # lang=ru обязателен: иначе yt-dlp отдаёт названия роликов на английском
    # skip=authcheck: с куками yt-dlp требует успешную загрузку страницы перед
    # плейлистом и падает на публичных каналах при интернет-плохоскости —
    # чтение у нас публичное, проверку пропускаем (совет самого yt-dlp)
    команда = ["yt-dlp", "--extractor-args", "youtube:lang=ru",
               "--extractor-args", "youtubetab:skip=authcheck"]
    # бот-проверка «Войдите в аккаунт, чтобы подтвердить, что вы не бот» лечится
    # куками залогиненного браузера: YT_COOKIES_FROM_BROWSER=chrome в .env
    браузер = os.environ.get("YT_COOKIES_FROM_BROWSER", "").strip()
    if браузер:
        команда += ["--cookies-from-browser", браузер]
    результат = subprocess.run(
        [*команда, *args],
        capture_output=True, text=True, timeout=таймаут,
    )
    if результат.returncode != 0:
        raise RuntimeError((результат.stderr or "").strip().splitlines()[-1:] or ["yt-dlp упал"])
    return результат.stdout


def yt_собрать(ссылка, платформа, тип="shorts", сколько=20):
    """
    YouTube: только полное чтение. Быстрый список (--flat-playlist) для шортсов отдаёт
    ФАЛЬШИВЫЕ просмотры (1 вместо реального миллиона) и не отдаёт дату — проверено 05.11.2026.
    Цена — примерно секунда на ролик.

    TikTok: быстрый список отдаёт настоящие просмотры, лайки и дату, поэтому сначала он,
    а подробно разбирается только верхушка.
    """
    адрес = ссылка.rstrip("/")
    if платформа == "youtube" and тип == "shorts" and not адрес.endswith("/shorts"):
        адрес += "/shorts"

    if платформа == "youtube":
        сырое = _yt(["-J", "--playlist-end", str(сколько), "--no-warnings", адрес],
                    таймаут=60 + 5 * сколько)
        список = json.loads(сырое)
        записи = список.get("entries") or []
        подробно = {з.get("id"): з for з in записи if з.get("id")}
    else:
        сырое = _yt(["--flat-playlist", "-J", "--playlist-end", "40", адрес])
        список = json.loads(сырое)
        записи = список.get("entries") or []
        верхушка = sorted(записи, key=lambda з: з.get("view_count") or 0, reverse=True)
        подробно = {}
        for запись in верхушка[:сколько]:
            vid = запись.get("id")
            if not vid:
                continue
            цель = запись.get("url") or f"https://www.tiktok.com/@x/video/{vid}"
            try:
                подробно[vid] = json.loads(
                    _yt(["--skip-download", "-J", "--no-warnings", цель], таймаут=90))
            except Exception:
                continue
            time.sleep(0.3)

    автор = (список.get("channel") or список.get("uploader") or
             список.get("title") or адрес.rstrip("/").split("/")[-1])
    if not автор or str(автор).lower().endswith("shorts"):
        for запись in записи:
            имя = запись.get("channel") or запись.get("uploader")
            if имя:
                автор = имя
                break
    автор = str(автор).lstrip("@")

    посты = []
    for запись in записи:
        vid = запись.get("id")
        деталь = подробно.get(vid, {})
        дата = дата_из_yt(деталь.get("upload_date")) or дата_из_yt(запись.get("upload_date"))
        if not дата and запись.get("timestamp"):
            try:
                дата = datetime.fromtimestamp(запись["timestamp"]).date()
            except (ValueError, OSError):
                дата = None
        просмотры = деталь.get("view_count") or запись.get("view_count")
        посты.append({
            "платформа": платформа,
            "автор": автор,
            "id": vid,
            "ссылка": деталь.get("webpage_url") or запись.get("url") or
                      (f"https://www.youtube.com/shorts/{vid}" if платформа == "youtube" else None),
            "подпись": (деталь.get("title") or запись.get("title") or "").strip(),
            "дата": дата.isoformat() if дата else None,
            "тип": тип if платформа == "youtube" else "видео",
            "просмотры": просмотры,
            "лайки": деталь.get("like_count") or запись.get("like_count"),
            "комментарии": деталь.get("comment_count") or запись.get("comment_count"),
            "подписчиков": запись.get("channel_follower_count"),
        })
    return посты


# ---------------------------------------------------------------- Telegram

def _tg_число(строка):
    """«5.64K» → 5640, «1.2M» → 1200000, «983» → 983."""
    if not строка:
        return None
    значение = строка.strip().replace(",", ".").replace("\xa0", " ")
    м = re.match(r"^([\d.]+)\s*(тыс\.?|млн\.?|[KkКкMм])?$", значение)
    if not м:
        return None
    число = float(м.group(1))
    суффикс = (м.group(2) or "").lower()
    if суффикс in ("k", "к", "тыс", "тыс."):
        число *= 1_000
    elif суффикс in ("m", "м", "млн", "млн."):
        число *= 1_000_000
    return int(число)


def _html_страница(адрес, таймаут=40):
    запрос = urllib.request.Request(
        адрес, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"})
    последняя = None
    for попытка in range(3):
        try:
            with urllib.request.urlopen(запрос, timeout=таймаут) as ответ:
                return ответ.read().decode("utf-8", errors="replace")
        except Exception as e:
            последняя = e
            time.sleep(2 + попытка * 3)
    raise RuntimeError(f"страница не открылась: {последняя}") from None


def _tg_текст(кусок):
    """HTML поста → текст: переводы строк сохраняем, теги и сущности убираем."""
    начало = кусок.find('class="tgme_widget_message_text')
    if начало < 0:
        return ""
    начало = кусок.find(">", начало) + 1
    # Длинный пост веб-версия обрезает и внутрь текста подставляет «Please open Telegram»,
    # реакции и подвал — режем по первому такому маркеру, а не по концу куска.
    конец = len(кусок)
    for маркер in ("Please open Telegram", "tgme_widget_message_reactions",
                   "tgme_widget_message_footer", "</div>"):
        найдено = кусок.find(маркер, начало)
        if 0 <= найдено < конец:
            конец = найдено
    сырое = кусок[начало:конец]
    сырое = re.sub(r"<br\s*/?>", "\n", сырое)
    сырое = re.sub(r"</?(div|p|blockquote|figure)[^>]*>", "\n", сырое)
    сырое = re.sub(r"<[^>]+>", "", сырое)
    return unescape(сырое).strip()


def tg_собрать(канал, сколько=50):
    """
    Telegram: публичная веб-версия канала (t.me/s/<канал>) — без токена и без своего API.
    В одной выдаче около девяти постов, поэтому листаем назад по ?before=<номер поста>.
    Просмотры веб-версия отдаёт (5.64K, 1.2M), их и берём. Тип — «видео» или «пост»:
    у видео и текста разный масштаб просмотров, медиана по типу это учитывает.
    """
    имя = канал.lstrip("@").rstrip("/").split("/")[-1]
    посты, видели, before, автор = [], set(), None, имя

    for _ in range(сколько):
        адрес = f"https://t.me/s/{имя}" + (f"?before={before}" if before else "")
        страница = _html_страница(адрес)
        # Берём пост вместе с открывающим div: в его классе стоит service_message,
        # по нему и отсеиваются служебные «photo updated».
        метки = list(re.finditer(
            r'<div class="tgme_widget_message[^"]*"[^>]*data-post="([^"]+)"', страница))
        if not метки:
            break
        if not посты:
            заголовок = re.search(
                r'tgme_channel_info_header_title[^>]*>\s*<span[^>]*>([^<]+)</span>', страница)
            if заголовок:
                автор = unescape(заголовок.group(1)).strip()

        новых = 0
        for номер, метка in enumerate(метки):
            начало = метка.start()
            конец = метки[номер + 1].start() if номер + 1 < len(метки) else len(страница)
            кусок = страница[начало:конец]
            пост_id = метка.group(1)
            if пост_id in видели:
                continue
            видели.add(пост_id)
            новых += 1
            текст = _tg_текст(кусок)
            # «Channel photo updated», «pinned a photo» — служебные сообщения, у них нет ни текста,
            # ни просмотров; в базе от них только мусор в медиане.
            if re.search(r'class="tgme_widget_message[^"]*service_message', кусок) or not текст:
                continue
            дата = re.search(r'<time datetime="([^"]+)"', кусок)
            просмотры = re.search(r'tgme_widget_message_views">([^<]+)<', кусок)
            посты.append({
                "платформа": "telegram",
                "автор": автор,
                "id": пост_id,
                "ссылка": f"https://t.me/{пост_id}",
                "подпись": текст,
                "дата": (дата.group(1)[:10] if дата else None),
                "тип": "видео" if ("tgme_widget_message_video_player" in кусок
                                   or "<video" in кусок) else "пост",
                "просмотры": _tg_число(просмотры.group(1)) if просмотры else None,
                "лайки": None,
                "комментарии": None,
                "подписчиков": None,
            })
            if len(посты) >= сколько:
                break

        номера = [int(п["id"].split("/")[-1]) for п in посты if п["id"].split("/")[-1].isdigit()]
        if len(посты) >= сколько or not номера or not новых:
            break
        before = min(номера)
        time.sleep(0.5)

    return посты


# ---------------------------------------------------------------- хранилище

def файл_данных(ниша):
    ДАННЫЕ.mkdir(parents=True, exist_ok=True)
    return ДАННЫЕ / f"{ниша}.json"


def загрузить_базу(ниша):
    файл = файл_данных(ниша)
    if not файл.exists():
        return {}
    return json.loads(файл.read_text(encoding="utf-8"))


def сохранить_базу(ниша, база):
    файл = файл_данных(ниша)
    файл.write_text(json.dumps(база, ensure_ascii=False, indent=2), encoding="utf-8")


def влить(база, посты):
    """Добавляет новые, обновляет цифры у существующих (не теряет историю)."""
    новых = 0
    for пост in посты:
        ключ = f"{пост['платформа']}:{пост['id']}"
        if not пост.get("id"):
            continue
        было = база.get(ключ)
        пост["собрано"] = date.today().isoformat()
        if было is None:
            новых += 1
        else:
            # дата и ссылка не должны теряться при пересборе
            for поле in ("дата", "ссылка", "подпись", "подписчиков"):
                if not пост.get(поле) and было.get(поле):
                    пост[поле] = было[поле]
        база[ключ] = пост
    return новых


# ---------------------------------------------------------------- подсчёт

def оценить(база, порог_lift, порог_дней, сегодня=None):
    """
    Медиана считается по группе (платформа, автор, тип контента). Тип важен:
    рилсы и карусели у одного автора живут в разных масштабах, общая медиана врёт.
    Если у типа меньше 10 постов — падаем на медиану всего автора.
    """
    сегодня = сегодня or date.today()

    # Telegram — лента новостей, а не конкуренты: ни медианы, ни залётов у него не считаем.
    # Его посты идут отдельным блоком в отчёте («о чём писали»).
    посты_ниши = [п for п in база.values() if п.get("платформа") != "telegram"]

    по_группам = {}
    for пост in посты_ниши:
        по_группам.setdefault((пост["платформа"], пост["автор"], пост.get("тип")), []).append(пост)
    по_автору = {}
    for пост in посты_ниши:
        по_автору.setdefault((пост["платформа"], пост["автор"]), []).append(пост)

    def медианы(посты):
        """Возвращает (медиана, метрика, размер выборки) для набора постов."""
        по_просмотрам = [п["просмотры"] for п in посты if п.get("просмотры")]
        метрика = "просмотры"
        if len(по_просмотрам) < 3:
            по_просмотрам = [п["лайки"] for п in посты if п.get("лайки")]
            метрика = "лайки"
        return медиана(по_просмотрам), метрика, len(по_просмотрам)

    результаты = []
    for (платформа, автор), посты in по_автору.items():
        мед_автора, метрика_автора, объём_автора = медианы(посты)
        if not мед_автора:
            continue

        for пост in посты:
            ключ_типа = (пост["платформа"], пост["автор"], пост.get("тип"))
            посты_типа = по_группам.get(ключ_типа, [])
            мед_типа, метрика_типа, объём_типа = медианы(посты_типа)

            if объём_типа >= 10 and мед_типа:
                med, метрика, объём = мед_типа, метрика_типа, объём_типа
            else:
                med, метрика, объём = мед_автора, метрика_автора, объём_автора

            значение = пост.get("просмотры") if метрика == "просмотры" else пост.get("лайки")
            if not значение:
                continue
            lift = значение / med
            if lift < порог_lift:
                continue
            дата = date.fromisoformat(пост["дата"]) if пост.get("дата") else None
            возраст = (сегодня - дата).days if дата else None
            результаты.append({
                **пост,
                "медиана": med,
                "база_метрика": метрика,
                "lift": round(lift, 1),
                "возраст": возраст,
                "уверенность": "высокая" if объём >= 20 else ("средняя" if объём >= 10 else "низкая"),
                "выборка": объём,
                "свежий": возраст is not None and возраст <= 7,
                "в_пороге": возраст is not None and возраст <= порог_дней,
            })
    результаты.sort(key=lambda п: п["lift"], reverse=True)
    return результаты


def уровень(lift):
    if lift >= 5:
        return "🔥 залёт"
    if lift >= 2:
        return "⬆ сильно"
    return "• выше нормы"


def короткий_хук(текст, длина=70):
    текст = очистить_подпись(текст)
    if not текст:
        return "—"
    return текст[:длина] + ("…" if len(текст) > длина else "")


def очистить_подпись(текст):
    """
    Убирает из начала подписи служебный мусор: ссылки, «тгк:», теги, хэштеги.
    Без этого в колонке «хук» стоит одно и то же у всех роликов автора.
    """
    т = re.sub(r"https?://\S+", " ", (текст or ""))
    т = re.sub(r"\s+", " ", т).strip()
    # «тгк: ник — ...», «тг: ...», «телеграм: ...» в начале
    т = re.sub(r"^(тгк|тг|telegram|телеграм)\s*:\s*\S+\s*[—–-]?\s*", "", т, flags=re.I)
    # начало из @упоминаний и хэштегов
    т = re.sub(r"^(@\S+\s*|#\S+\s*)+", "", т)
    return т.strip()


def первая_фраза(текст, слов=12):
    """Хук — первая фраза подписи: то, что зритель читает первым."""
    т = очистить_подпись(текст)
    if not т:
        return "—"
    кусок = re.split(r"(?<=[.!?])\s", т)[0]
    слова = кусок.split()
    if len(слова) > слов:
        кусок = " ".join(слова[:слов]) + "…"
    return кусок


def число(значение):
    if значение is None:
        return "—"
    if значение >= 1_000_000:
        return f"{значение / 1_000_000:.1f} млн"
    if значение >= 1_000:
        return f"{значение / 1_000:.0f} тыс"
    return str(значение)


def дней_словом(н):
    if н % 10 == 1 and н % 100 != 11:
        return "день"
    if н % 10 in (2, 3, 4) and н % 100 not in (12, 13, 14):
        return "дня"
    return "дней"


def ячейка(текст):
    """Вертикальная черта внутри ячейки ломает markdown-таблицу."""
    return re.sub(r"\s+", " ", str(текст or "")).replace("|", "/").strip()


# ---------------------------------------------------------------- отчёт

def телеграм_хвост(база):
    """« (из них Telegram — 90)»: видно, что часть базы в залётах не участвует."""
    сколько = sum(1 for п in база.values() if п["платформа"] == "telegram")
    return f" (из них Telegram — {сколько})" if сколько else ""


def собрать_отчёт(ниша, конфиг, результаты, база, ошибки):
    сегодня = date.today()
    ОТЧЁТЫ.mkdir(parents=True, exist_ok=True)
    путь = ОТЧЁТЫ / ниша / f"{сегодня.isoformat()}.md"
    путь.parent.mkdir(parents=True, exist_ok=True)

    свежие = [р for р in результаты if р["свежий"]]
    в_пороге = [р for р in результаты if р["в_пороге"] and not р["свежий"]]
    окно = конфиг["порог_дней"]

    строки = [
        f"# Охота: {конфиг.get('название', ниша)} — {сегодня.isoformat()}",
        "",
        f"Источников в нише: {len(конфиг['источники'])}, постов в базе: {len(база)}"
        f"{телеграм_хвост(база)}, "
        f"за {окно} {дней_словом(окно)} выше порога ×{конфиг['порог_lift']}: "
        f"{len(свежие) + len(в_пороге)} (из них за последнюю неделю: {len(свежие)}).",
        "",
    ]

    def таблица(заголовок, список, пояснение="", предел=15):
        if not список:
            return [f"## {заголовок}", "", "Пусто.", ""]
        out = [f"## {заголовок}", ""]
        if пояснение:
            out += [пояснение, ""]
        out += ["| # | Автор | Ролик | Дней | Просм. | Медиана | Lift | Хук |",
                "|---:|---|---|---:|---:|---:|---:|---|"]
        for i, р in enumerate(список[:предел], 1):
            ссылка = р.get("ссылка") or ""
            подпись = короткий_хук(р.get("подпись"), 60)
            имя = f"[{подпись}]({ссылка})" if ссылка else подпись
            out.append(
                f"| {i} | {ячейка(р['автор'])} | {имя} | {р.get('возраст', '—')} "
                f"| {число(р.get('просмотры'))} | {число(round(р['медиана']))} "
                f"| {уровень(р['lift'])} ×{р['lift']} | {первая_фраза(р.get('подпись'))} |"
            )
        out.append("")
        return out

    # сводка по авторам — чтобы видеть, на чём вообще построены медианы
    по_авторам = {}
    for пост in база.values():
        if пост["платформа"] == "telegram":
            continue
        по_авторам.setdefault((пост["платформа"], пост["автор"]), []).append(пост)
    строки += ["## Авторы в базе", "",
               "| Автор | Постов | Медиана просмотров | Лучший ролик | Последний |",
               "|---|---:|---:|---:|---|"]
    for (платформа, автор), посты in sorted(по_авторам.items()):
        просмотры = [п["просмотры"] for п in посты if п.get("просмотры")]
        med = медиана(просмотры)
        даты = sorted(п["дата"] for п in посты if п.get("дата"))
        строки.append(
            f"| {ячейка(автор)} | {len(посты)} | {число(round(med)) if med else '—'} "
            f"| {число(max(просмотры)) if просмотры else '—'} | {даты[-1] if даты else '—'} |"
        )
    строки.append("")

    строки += таблица("Залёты за последние 7 дней", свежие,
                       "Самое ценное: идея ещё живая, формат не затёрт.")
    строки += таблица(f"Залёты за {окно} {дней_словом(окно)} (кроме недели)", в_пороге,
                       "Живые, но уже не первой свежести — смотреть на формат, а не на тему.",
                       предел=15)

    # Telegram — не конкуренты, а лента новостей: здесь ищется «вышла бесплатная штука»,
    # акция или промо. Lift к ним не применяется (у канала ровные просмотры), сортировка
    # по просмотрам показывает, что зашло у его читателей.
    новости = [п for п in база.values() if п["платформа"] == "telegram" and п.get("дата")]
    новости = [п for п in новости
               if (сегодня - date.fromisoformat(п["дата"])).days <= 7]
    if новости:
        # по пять свежих постов от каждого канала: сортировка по дате, просмотры рядом —
        # иначе один активный канал вытесняет остальные
        по_каналам = {}
        for п in новости:
            по_каналам.setdefault(п["автор"], []).append(п)
        строки += ["## Telegram-каналы: что писали за неделю", "",
                   "Лента новостей, а не конкуренты: здесь смотрим, о чём вообще писали и было ли "
                   "что-то интересное (бесплатные модели, акции, промо). Залётов и медиан тут нет.", "",
                   "| Автор | Дата | Просм. | Пост |", "|---|---|---:|---|"]
        for автор, посты in sorted(по_каналам.items(),
                                   key=lambda п: -sum(x.get("просмотры") or 0 for x in п[1])):
            for п in sorted(посты, key=lambda x: x["дата"], reverse=True)[:7]:
                текст = короткий_хук(п.get("подпись"), 70)
                имя = f"[{текст}]({п['ссылка']})" if п.get("ссылка") else текст
                строки.append(f"| {ячейка(автор)} | {п['дата'][5:]} "
                              f"| {число(п.get('просмотры'))} | {имя} |")
        строки.append("")

    if ошибки:
        строки += ["## Ошибки сбора", ""]
        строки += [f"- {о}" for о in ошибки]
        строки.append("")

    строки += [
        "## Что дальше",
        "",
        "Выбери 1–3 ролика и попроси разобрать: транскрипт, первые 3 секунды, "
        "структура, почему зашло, и как это переложить на нашу нишу.",
        "",
        "> Lift — во сколько раз ролик обогнал обычный уровень своего автора "
        "(медиана по тому же типу контента). ×2 — заметно, ×5 и выше — настоящий залёт.",
        "",
    ]

    путь.write_text("\n".join(строки), encoding="utf-8")
    return путь


# ---------------------------------------------------------------- проверка

def проверить():
    код = 0
    токен = os.environ.get("IG_ACCESS_TOKEN")
    if not токен:
        print("• Instagram: токен не задан — пропускаю (он нужен только для Instagram-источников)")
    else:
        try:
            ig_id = ig_пользователь_аккаунта(токен)
            print(f"✓ Instagram: бизнес-аккаунт найден (IG user id {ig_id})")
            данные = запрос_json(f"{GRAPH}/{ig_id}?fields=username,followers_count"
                                  f"&access_token={urllib.parse.quote(токен)}")
            print(f"  Аккаунт для запросов: @{данные.get('username')} "
                  f"({число(данные.get('followers_count'))} подписчиков)")
        except Exception as e:
            print(f"✗ Instagram: {e}")
            код = 1

    путь = shutil.which("yt-dlp")
    if путь:
        print(f"✓ yt-dlp найден: {путь}")
    else:
        print("✗ yt-dlp не найден")
        print("  Поставь: brew install yt-dlp  или  pip3 install -U yt-dlp")
        код = 1
    return код


# ---------------------------------------------------------------- главное

def main(аргументы):
    загрузить_env()

    if "--проверить" in аргументы:
        return проверить()

    позиционные = [a for a in аргументы if not a.startswith("--")]
    if not позиционные:
        print("Укажи нишу: python3 охотник.py пример")
        print("Доступные:", ", ".join(p.stem for p in НИШИ.glob("*.json")) or "нет")
        return 1

    ниша = позиционные[0]
    файл_конфига = НИШИ / f"{ниша}.json"
    if not файл_конфига.exists():
        print(f"Нет файла ниши: {файл_конфига}")
        return 1
    конфиг = json.loads(файл_конфига.read_text(encoding="utf-8"))

    база = загрузить_базу(ниша)
    ошибки = []
    собрано = 0

    # --источники=telegram — собрать только эти платформы (YouTube идёт часами, а Telegram
    # и Instagram нужны быстро). По умолчанию собираются все источники ниши.
    только = None
    for аргумент in аргументы:
        if аргумент.startswith("--источники="):
            только = {ч.strip() for ч in аргумент.split("=", 1)[1].split(",") if ч.strip()}

    if "--только-отчёт" not in аргументы:
        токен = os.environ.get("IG_ACCESS_TOKEN")
        ig_id = None
        if (any(и["платформа"] == "instagram" for и in конфиг["источники"])
                and (not только or "instagram" in только) and токен):
            try:
                ig_id = ig_пользователь_аккаунта(токен)
            except Exception as e:
                ошибки.append(f"Instagram: {e}")

        for источник in конфиг["источники"]:
            платформа = источник["платформа"]
            аккаунт = источник["аккаунт"]
            if только and платформа not in только:
                continue
            print(f"→ {платформа} {аккаунт}")
            try:
                if платформа == "instagram":
                    if not ig_id:
                        raise RuntimeError("нет доступа (токен не задан или не проверен)")
                    посты = ig_собрать(аккаунт, токен, ig_id,
                                       лимит=источник.get("лимит", 50))
                    time.sleep(1)
                elif платформа == "youtube":
                    ссылка = аккаунт if аккаунт.startswith("http") else f"https://www.youtube.com/{аккаунт}"
                    посты = yt_собрать(ссылка, "youtube", источник.get("тип", "shorts"))
                elif платформа == "tiktok":
                    ссылка = аккаунт if аккаунт.startswith("http") else f"https://www.tiktok.com/{аккаунт}"
                    посты = yt_собрать(ссылка, "tiktok", "видео")
                elif платформа == "telegram":
                    посты = tg_собрать(аккаунт, сколько=источник.get("лимит", 50))
                    time.sleep(1)
                else:
                    raise RuntimeError(f"неизвестная платформа {платформа}")
                собрано += влить(база, посты)
                print(f"  {len(посты)} постов")
                # Сохраняем после каждого источника: прогон по YouTube идёт часами, и если
                # он умрёт на середине, собранное не должно пропасть (11.12 потеряли два прогона).
                сохранить_базу(ниша, база)
            except Exception as e:
                сообщение = f"{платформа} {аккаунт}: {e}"
                ошибки.append(сообщение)
                print(f"  ✗ {e}")

        сохранить_базу(ниша, база)

    результаты = оценить(база, конфиг.get("порог_lift", 1.8), конфиг.get("порог_дней", 21))
    пути = собрать_отчёт(ниша, конфиг, результаты, база, ошибки)
    print(f"\nНовых постов: {собрано}. Всего в базе: {len(база)}. "
          f"Выше порога: {len(результаты)}.")
    print(f"Отчёт: {пути}")
    if ошибки:
        print(f"Ошибок: {len(ошибки)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
