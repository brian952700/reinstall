#!/bin/sh
# debian ubuntu redhat 安装模式共用此脚本
# alpine 未用到此脚本

get_all_disks() {
    # shellcheck disable=SC2010
    ls /sys/block/ | grep -Ev '^(loop|sr|nbd)'
}

get_xda() {
    # 如果没找到 main_disk 或 xda
    # 返回假的值，防止意外地格式化全部盘
    main_disk=$(tr ' ' '\n' </proc/cmdline | sed -n 's/^extra_main_disk=//p' | tr -d "'\"")

    if [ -z "$main_disk" ]; then
        echo 'MAIN_DISK_NOT_FOUND'
        return 1
    fi

    if ! printf '%s\n' "$main_disk" | grep -Eiq '^([0-9a-f]{8}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$'; then
        echo 'INVALID_MAIN_DISK'
        return 1
    fi

    matches=0
    for disk in $(get_all_disks); do
        disk_id=$(fdisk -l "/dev/$disk" 2>/dev/null |
            sed -n 's/^Disk identifier[^:]*: *//p' | tr -d '{}')
        if printf '%s\n' "${disk_id#0x}" | grep -Fixq -- "$main_disk"; then
            candidate=$disk
            matches=$((matches + 1))
        fi
    done

    if [ "$matches" -eq 1 ]; then
        echo "$candidate"
        return 0
    elif [ "$matches" -gt 1 ]; then
        echo 'Multiple disks have the same partition-table ID. Installation stopped.' >&2
        echo 'XDA_NOT_UNIQUE'
        return 1
    fi

    echo 'XDA_NOT_FOUND'
    return 1
}

get_xda
