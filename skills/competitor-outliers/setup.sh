#!/usr/bin/env bash
# Подготовка «Охотника»: движок + yt-dlp + .env. Запускается из папки скилла.
# Можно запускать повторно — уже установленное не трогает.
#
#   bash setup.sh
#
# Куда ставить движок: $OUTLIER_HUNTER_DIR или ~/outlier-hunter
set -euo pipefail

REPO="https://github.com/kohtabeloff/outlier-hunter.git"
ARCHIVE="https://github.com/kohtabeloff/outlier-hunter/archive/refs/heads/main.zip"
ENGINE="${OUTLIER_HUNTER_DIR:-$HOME/outlier-hunter}"

WATCH_REPO="https://github.com/kohtabeloff/claude-watch.git"
WATCH_ARCHIVE="https://github.com/kohtabeloff/claude-watch/archive/refs/heads/main.zip"
WATCH_DIR="${WATCH_DIR:-$HOME/claude-watch}"
WITH_WATCH=1

for arg in "$@"; do
  case "$arg" in
    --no-watch) WITH_WATCH=0 ;;
    --watch)    WITH_WATCH=1 ;;
    -h|--help)
      echo "bash setup.sh [--no-watch]"
      echo "  --no-watch  не ставить watch (разбор видео)"
      exit 0 ;;
    *) echo "Неизвестный аргумент: $arg (есть --no-watch, --help)"; exit 1 ;;
  esac
done

echo "=== Подготовка «Охотника» ==="

# --- 1. Python -------------------------------------------------------------
if ! command -v python3 >/dev/null 2>&1; then
  echo "!! Нет python3 — без него движок не запустится."
  if [[ "$(uname -s)" == "Darwin" ]] && command -v brew >/dev/null 2>&1; then
    echo ">> Ставлю Python через brew..."
    brew install python
  else
    echo "   Поставь Python 3.8+ с https://www.python.org/downloads/ и запусти снова."
    exit 1
  fi
fi
echo ">> python3: $(python3 --version)"

# --- 2. yt-dlp -------------------------------------------------------------
if command -v yt-dlp >/dev/null 2>&1; then
  echo ">> yt-dlp уже есть: $(command -v yt-dlp)"
elif [[ "$(uname -s)" == "Darwin" ]] && command -v brew >/dev/null 2>&1; then
  echo ">> Ставлю yt-dlp через brew..."
  brew install yt-dlp
else
  echo ">> Ставлю yt-dlp через pip..."
  python3 -m pip install -U --user yt-dlp
fi

# --- 3. Движок -------------------------------------------------------------
# если движок уже есть где-то рядом с домашней папкой — используем его, а не качаем второй
if [[ -z "${OUTLIER_HUNTER_DIR:-}" && ! -f "$ENGINE/охотник.py" ]]; then
  FOUND="$(find "$HOME" -maxdepth 4 -name "охотник.py" \
    -not -path "*/.claude/*" -not -path "*/.codex/*" 2>/dev/null | head -1)"
  if [[ -n "$FOUND" ]]; then
    ENGINE="$(dirname "$FOUND")"
  fi
fi

if [[ -f "$ENGINE/охотник.py" ]]; then
  echo ">> Движок уже на месте: $ENGINE"
else
  echo ">> Скачиваю движок в $ENGINE"
  mkdir -p "$(dirname "$ENGINE")"
  if command -v git >/dev/null 2>&1; then
    git clone --depth 1 "$REPO" "$ENGINE"
  else
    TMPDIR_OH="$(mktemp -d)"
    curl -fsSL "$ARCHIVE" -o "$TMPDIR_OH/oh.zip"
    unzip -q "$TMPDIR_OH/oh.zip" -d "$TMPDIR_OH"
    mv "$TMPDIR_OH/outlier-hunter-main" "$ENGINE"
    rm -rf "$TMPDIR_OH"
  fi
fi

# --- 4. .env ---------------------------------------------------------------
if [[ ! -f "$ENGINE/.env" && -f "$ENGINE/.env.example" ]]; then
  cp "$ENGINE/.env.example" "$ENGINE/.env"
  echo ">> Создан $ENGINE/.env (токен Instagram — по желанию)"
fi

# --- 5. watch (разбор видео: субтитры, кадры, транскрипт) -------------------
if [[ $WITH_WATCH -eq 1 ]]; then
  if [[ -f "$WATCH_DIR/watch/process.sh" ]]; then
    echo ">> watch уже на месте: $WATCH_DIR"
  elif command -v git >/dev/null 2>&1; then
    echo ">> Скачиваю watch в $WATCH_DIR"
    mkdir -p "$(dirname "$WATCH_DIR")"
    git clone --depth 1 "$WATCH_REPO" "$WATCH_DIR"
  elif command -v curl >/dev/null 2>&1; then
    echo ">> Скачиваю watch архивом в $WATCH_DIR"
    TMP_WATCH="$(mktemp -d)"
    curl -fsSL "$WATCH_ARCHIVE" -o "$TMP_WATCH/watch.zip"
    unzip -q "$TMP_WATCH/watch.zip" -d "$TMP_WATCH"
    mv "$TMP_WATCH/claude-watch-main" "$WATCH_DIR"
    rm -rf "$TMP_WATCH"
  else
    echo "!! Нет ни git, ни curl — watch не поставить. Скачай вручную: $WATCH_REPO"
  fi

  if [[ -f "$WATCH_DIR/install.sh" ]]; then
    echo ">> Ставлю watch: ffmpeg, скилл (может занять пару минут)"
    bash "$WATCH_DIR/install.sh" || echo "!! watch поставлен не полностью — смотри вывод выше"
  fi
else
  echo ">> watch пропущен (--no-watch)"
fi

# --- 6. Проверка -----------------------------------------------------------
echo ""
cd "$ENGINE"
python3 охотник.py --проверить || true

echo ""
echo "=== Готово ==="
echo "Движок: $ENGINE"
echo "Первый прогон без настройки: cd \"$ENGINE\" && python3 охотник.py пример"
