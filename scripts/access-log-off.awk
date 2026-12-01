# "access_log off;" in each server block of an nginx site that lacks it (Documentation/adr/0043-access-logs.md): the
# server Certbot adds for the redirect to HTTPS, and sites written before ADR 0043, keep nginx's access log with each
# client's address and query string. Used by scripts/install.sh and scripts/custom-domains.sh:
#
#   awk -f scripts/access-log-off.awk site > new-site
#
# The line goes right after the server's first server_name line (one line ending in ";"), with that line's
# indentation, else right after the "server {" line. A server that already has "access_log off;" at its own level is
# left as it is (one in a location only turns the log off there), and so is everything outside server blocks. Braces
# are counted outside comments; a site whose braces do not balance is printed unchanged from its unclosed server on.
# A server written on one line gets the directive before its closing brace.
function indent_of(text) { match(text, /^[[:space:]]*/); return substr(text, 1, RLENGTH) }
function rest_after_last_brace(text) { match(text, /\}[^}]*$/); return substr(text, RSTART) }
function flush(add,    i, last) {
  if (add && n == 1) {
    # a server on one line: the directive before its closing brace
    last = length(code1) - length(rest_after_last_brace(code1)) + 1
    print substr(buf[1], 1, last - 1) "access_log off; " substr(buf[1], last)
    n = 0
    return
  }
  for (i = 1; i <= n; i++) {
    print buf[i]
    if (add && i == at) print pad "access_log off;"
  }
  n = 0
}
{
  code = $0
  sub(/#.*/, "", code)
  if (!inserver && depth == 0 && code ~ /^[[:space:]]*server[[:space:]]*\{/) {
    inserver = 1; n = 0; has = 0; named = 0; at = 1; pad = indent_of($0) "    "; code1 = code
    if (code ~ /[{;][[:space:]]*access_log[[:space:]]+off[[:space:]]*;/) has = 1
  }
  if (inserver) {
    buf[++n] = $0
    if (depth == 1 && code ~ /^[[:space:]]*access_log[[:space:]]+off[[:space:]]*;/) has = 1
    if (depth == 1 && !named && code ~ /^[[:space:]]*server_name[[:space:]][^;]*;/) { named = 1; at = n; pad = indent_of($0) }
  } else {
    print
  }
  depth += gsub(/\{/, "{", code) - gsub(/\}/, "}", code)
  if (inserver && depth <= 0) { flush(!has); inserver = 0; depth = 0 }
}
END { if (inserver) flush(0) }
