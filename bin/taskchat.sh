#!/bin/zsh
# Runs the pinned Tasks chat: resume the one conversation, or start it the first time.
# Args: <session-id> <system-prompt-file> <allowed tools...>
sid="$1"; prompt_file="$2"; shift 2
while true; do
  if ls ~/.claude/projects/*/"$sid".jsonl >/dev/null 2>&1; then
    claude --resume "$sid" --permission-mode acceptEdits --allowedTools "$@" \
      --append-system-prompt "$(cat "$prompt_file")"
  else
    claude --session-id "$sid" --permission-mode acceptEdits --allowedTools "$@" \
      --append-system-prompt "$(cat "$prompt_file")"
  fi
  print -P "\n%F{8}Tasks chat closed. Press Enter to reopen it.%f"
  read -r _
done
