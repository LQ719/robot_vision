# Keep the same SONAME and dynamic dependencies as the local Humble library.
mapfile -t needed < <(LC_ALL=C readelf -d "$lib" | awk -F'[][]' '/NEEDED/{print $2}')
paths=()
IFS=: read -ra dirs <<<"$LD_LIBRARY_PATH"
for dir in "${dirs[@]}"; do if [[ -n "$dir" ]]; then paths+=("-L$dir"); fi; done
g++ -shared -pthread -Wl,-z,defs,-soname,libtoolbox_common.so -o lib/libtoolbox_common.so \
  "${objects[@]}" "${paths[@]}" "${needed[@]/#/-l:}"
ldd -r lib/libtoolbox_common.so >linked.txt 2>&1
if grep -E 'not found|undefined symbol' linked.txt; then exit 1; fi
sha256sum "$lib" "$out/lib/libtoolbox_common.so" >library.sha256
# Only enable an overlay which still matches the installed Humble binaries.
printf 'if sha256sum --check --status %q; then\n  export LD_LIBRARY_PATH=%q:"$LD_LIBRARY_PATH"\nelse\n  echo "SLAM overlay verification failed" >&2\n  return 1\nfi\n' \
    "$out/library.sha256" "$out/lib" >setup.bash
echo "Built $out/lib/libtoolbox_common.so"
