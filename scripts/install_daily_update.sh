#!/bin/zsh
# 安装 macOS LaunchAgent：工作日 16:45 自动补数（股票池/日线/龙虎榜/估值/成分股）。
# 用法：
#   bash scripts/install_daily_update.sh            # 安装并加载
#   bash scripts/install_daily_update.sh uninstall  # 卸载
set -euo pipefail

LABEL="com.mqt.daily-update"
LABEL_RESEARCH="com.mqt.research-refresh"
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
UV_BIN="$(command -v uv || true)"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PLIST_RESEARCH="$HOME/Library/LaunchAgents/$LABEL_RESEARCH.plist"
UID_NUM="$(id -u)"

if [[ "${1:-}" == "uninstall" ]]; then
  launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
  launchctl bootout "gui/$UID_NUM/$LABEL_RESEARCH" 2>/dev/null || true
  rm -f "$PLIST" "$PLIST_RESEARCH"
  echo "已卸载 $LABEL / $LABEL_RESEARCH"
  exit 0
fi

if [[ -z "$UV_BIN" ]]; then
  echo "找不到 uv，请先安装 uv 或把 uv 加入 PATH" >&2
  exit 1
fi

mkdir -p "$HOME/Library/LaunchAgents" "$PROJECT_DIR/logs"

cat > "$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/zsh</string>
    <string>-lc</string>
    <string>cd '$PROJECT_DIR' &amp;&amp; '$UV_BIN' run mqt daily-update &gt;&gt; 'logs/daily-update.log' 2&gt;&amp;1</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$PROJECT_DIR</string>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Weekday</key><integer>1</integer><key>Hour</key><integer>16</integer><key>Minute</key><integer>45</integer></dict>
    <dict><key>Weekday</key><integer>2</integer><key>Hour</key><integer>16</integer><key>Minute</key><integer>45</integer></dict>
    <dict><key>Weekday</key><integer>3</integer><key>Hour</key><integer>16</integer><key>Minute</key><integer>45</integer></dict>
    <dict><key>Weekday</key><integer>4</integer><key>Hour</key><integer>16</integer><key>Minute</key><integer>45</integer></dict>
    <dict><key>Weekday</key><integer>5</integer><key>Hour</key><integer>16</integer><key>Minute</key><integer>45</integer></dict>
  </array>
  <key>RunAtLoad</key>
  <false/>
  <key>ProcessType</key>
  <string>Background</string>
  <key>LowPriorityIO</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$PROJECT_DIR/logs/daily-update.out</string>
  <key>StandardErrorPath</key>
  <string>$PROJECT_DIR/logs/daily-update.err</string>
</dict>
</plist>
PLIST_EOF

cat > "$PLIST_RESEARCH" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL_RESEARCH</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/zsh</string>
    <string>-lc</string>
    <string>cd '$PROJECT_DIR' &amp;&amp; '$UV_BIN' run mqt research-refresh &gt;&gt; 'logs/research-refresh.log' 2&gt;&amp;1</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$PROJECT_DIR</string>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Weekday</key><integer>1</integer><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>2</integer><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>3</integer><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>4</integer><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>5</integer><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
  </array>
  <key>RunAtLoad</key>
  <false/>
  <key>ProcessType</key>
  <string>Background</string>
  <key>LowPriorityIO</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$PROJECT_DIR/logs/research-refresh.out</string>
  <key>StandardErrorPath</key>
  <string>$PROJECT_DIR/logs/research-refresh.err</string>
</dict>
</plist>
PLIST_EOF

plutil -lint "$PLIST" >/dev/null
plutil -lint "$PLIST_RESEARCH" >/dev/null
launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
launchctl bootout "gui/$UID_NUM/$LABEL_RESEARCH" 2>/dev/null || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST"
launchctl bootstrap "gui/$UID_NUM" "$PLIST_RESEARCH"
echo "已安装 $LABEL / $LABEL_RESEARCH"
echo "  补数：工作日 16:45；研究：工作日 18:30（只在出现新的月末截面时执行）"
echo "  日志：$PROJECT_DIR/logs/daily-update.log · logs/research-refresh.log"
echo "  立即试跑：launchctl kickstart -k gui/$UID_NUM/$LABEL"
echo "  立即研究：launchctl kickstart -k gui/$UID_NUM/$LABEL_RESEARCH"
echo "  卸载：bash scripts/install_daily_update.sh uninstall"
