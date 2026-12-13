#!/bin/sh
# websocketd 的逐行协议。游标按原始日志行计数，过滤行也推进游标。
set -e

[ "${PATH_INFO:-}" = "$1" ] || exit 1
log_file=/reinstall.log
session=$(cat /tmp/reinstall-log-session)
cursor=0
requested_session=
download=0
for pair in $(printf '%s' "${QUERY_STRING:-}" | tr '&' ' '); do
    case "$pair" in
        cursor=*) cursor=${pair#cursor=} ;;
        session=*) requested_session=${pair#session=} ;;
        download=1) download=1 ;;
    esac
done
case "$cursor" in '' | *[!0-9]*) cursor=0 ;; esac
[ "${#cursor}" -le 9 ] || cursor=0
[ "$requested_session" = "$session" ] || cursor=0
printf 'session\t%s\n' "$session"

count_file=$(mktemp)
trap 'rm -f "$count_file"' EXIT
awk -v after="$cursor" -v count_file="$count_file" -v download="$download" '
    NR > after {
        if (tolower($0) ~ /password|token/)
            print "cursor\t" NR
        else
            print "line\t" NR "\t" (download ? $0 : substr($0, 1, 16384))
        fflush()
    }
    END { print NR > count_file }
' "$log_file"
last=$(cat "$count_file")
printf 'history\t%s\n' "$last"
if [ "$download" = 1 ]; then
    printf 'end\n'
    exit 0
fi

tail -n "+$((last + 1))" -f "$log_file" | awk -v cursor="$last" '
    {
        cursor++
        if (tolower($0) ~ /password|token/)
            print "cursor\t" cursor
        else
            print "line\t" cursor "\t" substr($0, 1, 16384)
        fflush()
    }
'
