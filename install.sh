#!/usr/bin/env bash
# Установщик «Охотника»: зависимости, движок, watch и скилл для Claude Code / Codex.
#
# Использование:
#   ./install.sh            — автоопределение (ставит туда, где найден Claude/Codex)
#   ./install.sh claude     — только Claude Code (~/.claude/skills)
#   ./install.sh codex      — только Codex (~/.codex/skills)
#   ./install.sh both       — в оба
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ -f "$HERE/охотник.py" ]] || { echo "ОШИБКА: рядом нет охотник.py — запускай install.sh из папки репозитория"; exit 1; }

echo "=== Установка «Охотника» ==="
echo "Папка: $HERE"

# --- 1. Зависимости --------------------------------------------------------
command -v python3 >/dev/null 2>&1 || { echo "!! Нет python3. Поставь Python 3.8+ и запусти снова."; exit 1; }
echo ">> python3: $(python3 --version)"

if ! command -v yt-dlp >/dev/null 2>&1; then
  echo ">> yt-dlp не найден — ставлю."
  if [[ "$(uname -s)" == "Darwin" ]] && command -v brew >/dev/null 2>&1; then
    brew install yt-dlp
  elif command -v pip3 >/dev/null 2>&1; then
    pip3 install -U yt-dlp
  else
    echo "!! Поставь yt-dlp сам: brew install yt-dlp  /  pip3 install -U yt-dlp"
  fi
else
  echo ">> yt-dlp: $(yt-dlp --version)"
fi

# --- 2. .env ---------------------------------------------------------------
if [[ ! -f "$HERE/.env" ]]; then
  cp "$HERE/.env.example" "$HERE/.env"
  echo ">> Создан .env из образца. Токен Instagram нужен только для Instagram-источников."
fi

# --- 3. Куда ставить скиллы ------------------------------------------------
TARGET="${1:-auto}"
do_claude=false; do_codex=false
case "$TARGET" in
  claude) do_claude=true ;;
  codex)  do_codex=true ;;
  both)   do_claude=true; do_codex=true ;;
  auto)
    { [[ -d "$HOME/.claude" ]] || command -v claude >/dev/null 2>&1; } && do_claude=true
    { [[ -d "$HOME/.codex"  ]] || command -v codex  >/dev/null 2>&1; } && do_codex=true
    if ! $do_claude && ! $do_codex; then
      echo "!! Не нашёл ни Claude Code, ни Codex. Ставлю скилл в оба на всякий случай."
      do_claude=true; do_codex=true
    fi
    ;;
  *) echo "ОШИБКА: неизвестный аргумент '$TARGET' (claude|codex|both)"; exit 1 ;;
esac

# --- 4. watch (разбор видео: субтитры, кадры, транскрипт) -------------------
WATCH_DIR="${WATCH_DIR:-$HOME/claude-watch}"
if [[ -f "$WATCH_DIR/watch/process.sh" ]]; then
  echo ">> watch уже на месте: $WATCH_DIR"
elif command -v git >/dev/null 2>&1; then
  echo ">> Скачиваю watch в $WATCH_DIR"
  git clone --depth 1 https://github.com/kohtabeloff/claude-watch.git "$WATCH_DIR" || true
fi

if [[ -f "$WATCH_DIR/install.sh" ]]; then
  echo ">> Ставлю watch: ffmpeg, скилл (может занять пару минут)"
  WATCH_TARGET=""
  [[ "$TARGET" != "auto" ]] && WATCH_TARGET="$TARGET"
  bash "$WATCH_DIR/install.sh" ${WATCH_TARGET:+"$WATCH_TARGET"} \
    || echo "!! watch поставлен не полностью — смотри вывод выше"
fi
command -v ffmpeg >/dev/null 2>&1 || echo "!! Нет ffmpeg — кадры из видео не нарежутся. Поставь: brew install ffmpeg"

# --- 5. Скилл «Охотника» ---------------------------------------------------
install_skill() {
  local dir="$1" name="$2"
  mkdir -p "$dir"
  if [[ -d "$dir/competitor-outliers" ]]; then
    local bak="$dir/competitor-outliers.bak-$(date +%Y%m%d-%H%M%S)"
    cp -R "$dir/competitor-outliers" "$bak"
    echo ">> $name: прежняя версия скилла сохранена в $(basename "$bak")"
  fi
  rm -rf "$dir/competitor-outliers"
  cp -R "$HERE/skills/competitor-outliers" "$dir/competitor-outliers"
  # подставляем настоящий путь к репозиторию, чтобы агенту не пришлось его искать
  python3 - "$dir/competitor-outliers/SKILL.md" "$HERE" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
p.write_text(p.read_text(encoding="utf-8").replace("{{ПУТЬ}}", sys.argv[2]), encoding="utf-8")
PY
  echo ">> $name: скилл установлен в $dir/competitor-outliers"
}

$do_claude && install_skill "$HOME/.claude/skills" "Claude Code"
$do_codex  && install_skill "$HOME/.codex/skills"  "Codex"

echo ""
echo "=== Готово ==="
echo "Первая проверка (ничего не настраивая):"
echo "   cd \"$HERE\" && python3 охотник.py пример"
echo ""
echo "Перезапусти агента и напиши ему:"
echo "   прогони охотника по нише «пример» и покажи, что залетает"
echo ""
echo "Своя ниша: создай ниши/<имя>.json по образцу ниши/пример.json."
echo "Instagram: токен в .env, подробности — в README."
