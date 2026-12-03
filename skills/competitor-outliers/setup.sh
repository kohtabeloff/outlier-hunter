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

# --- 5. Проверка -----------------------------------------------------------
echo ""
cd "$ENGINE"
python3 охотник.py --проверить || true

echo ""
echo "=== Готово ==="
echo "Движок: $ENGINE"
echo "Первый прогон без настройки: cd \"$ENGINE\" && python3 охотник.py пример"
