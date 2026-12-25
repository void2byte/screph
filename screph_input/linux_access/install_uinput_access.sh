#!/bin/sh
# One-time setup of /dev/uinput for screph_input; run as root, the programs themselves never are.
#   sudo sh install_uinput_access.sh [user]      install for the user (default: who called sudo)
#   sudo sh install_uinput_access.sh --remove    undo
#   sh install_uinput_access.sh --check          can the current user open the device?
# Access covers every program of that user: it may type and click in the user's own session.
set -eu

rule=/etc/udev/rules.d/60-screph-uinput.rules
module=/etc/modules-load.d/screph-uinput.conf
device=/dev/uinput

fail() { echo "$1" >&2; exit 1; }

if [ "${1:-}" = --check ]; then
    [ -e "$device" ] || fail "$device does not exist: the uinput kernel module is not loaded"
    [ -w "$device" ] || fail "$device is not writable for $(id -un)"
    echo "$(id -un) can use $device"
    exit 0
fi

[ "$(id -u)" = 0 ] || fail "Run this once with sudo"

if [ "${1:-}" = --remove ]; then
    rm -f "$rule" "$module"
    udevadm control --reload
    udevadm trigger --action=change "$device" || true
    echo "Removed. The uinput group and its members are kept; delete the group with: groupdel uinput"
    exit 0
fi

user=${1:-${SUDO_USER:-}}
[ -n "$user" ] && [ "$user" != root ] || fail "Name the user: sudo sh $0 <user>"
id "$user" >/dev/null 2>&1 || fail "There is no user $user"

getent group uinput >/dev/null || groupadd --system uinput
usermod -a -G uinput "$user"
install -m 0644 "$(dirname "$0")/60-screph-uinput.rules" "$rule"
echo uinput > "$module"
modprobe uinput
udevadm control --reload
udevadm trigger --action=change "$device"
udevadm settle

[ "$(stat -c %G "$device")" = uinput ] || fail "udev did not apply $rule to $device"
if su "$user" -s /bin/sh -c "test -w $device"; then
    echo "$user can use $device now. Sessions opened earlier get the group after the next login."
else
    fail "$user still cannot write $device"
fi
