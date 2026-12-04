# Match runtime Mach-O bytes AND header filetype, including universal binaries.
# Do not inspect `file` descriptions: their filename text can misclassify code.
is_macho_runtime() {
  local item="${1-}" magic
  [ -n "$item" ] && [ -f "$item" ] || return 1
  magic=$(/usr/bin/od -An -tx1 -N4 -v "$item" 2>/dev/null | /usr/bin/tr -d '[:space:]')
  case "$magic" in
    feedface|cefaedfe|feedfacf|cffaedfe|cafebabe|bebafeca|cafebabf|bfbafeca) ;;
    *) return 1 ;;
  esac
  /usr/bin/otool -hv "$item" 2>/dev/null | /usr/bin/awk '$5 ~ /^(EXECUTE|DYLIB|BUNDLE)$/ { f=1 } END { exit f ? 0 : 1 }'
}
