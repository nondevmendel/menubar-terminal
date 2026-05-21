# Chain to the user's real zshrc first so their normal setup applies.
[ -f "$HOME/.zshrc" ] && source "$HOME/.zshrc"
# Now (after path_helper, after user's PATH prepends) put the osascript
# shim at position #1 so `which osascript` resolves to our no-op wrapper.
# This is the only durable way to keep TCC from prompting per session,
# since ad-hoc-signed bundles can't persist the user Allow click.
export PATH="/Applications/Claude Applications/menubar-terminal/bin:$PATH"
