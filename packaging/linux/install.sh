#!/bin/sh
# Install Photo Sorter for the current user: ~/.local/opt, a launcher and a menu entry.
# Remove with: rm -rf ~/.local/opt/PhotoSorter ~/.local/bin/photo-sorter \
#   ~/.local/share/applications/photo-sorter.desktop ~/.local/share/icons/photo-sorter.png
set -eu
here=$(cd "$(dirname "$0")" && pwd)
dest="$HOME/.local/opt/PhotoSorter"
mkdir -p "$HOME/.local/opt" "$HOME/.local/bin" "$HOME/.local/share/applications" \
  "$HOME/.local/share/icons"
rm -rf "$dest"
cp -R "$here" "$dest"
ln -sf "$dest/PhotoSorter" "$HOME/.local/bin/photo-sorter"
cp "$here/photo-sorter.png" "$HOME/.local/share/icons/photo-sorter.png"
sed "s|^Exec=.*|Exec=$dest/PhotoSorter|" "$here/photo-sorter.desktop" \
  > "$HOME/.local/share/applications/photo-sorter.desktop"
echo "Installed. Start it from your applications menu or run: photo-sorter"
