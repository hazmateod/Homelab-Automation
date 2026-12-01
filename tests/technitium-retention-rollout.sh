#!/bin/bash
# Run only inside an isolated user/mount namespace with an empty fixture root.
set -euo pipefail
test "$(id -u)" = 0
test "$(readlink /proc/self/ns/mnt)" != "$(readlink /proc/1/ns/mnt)"
test -z "$(ls -A "$1")"
root=$1
tool=$2
mount --make-rprivate /
mkdir -p "$root"/{usr,etc/cron.daily,var/lib/himp-retention,var/log/technitium/dns,fixture}
mount --bind /usr "$root/usr"
mount -o remount,bind,ro "$root/usr"
for dir in bin lib lib64; do ln -s "usr/$dir" "$root/$dir"; done
mkdir "$root/dev"
touch "$root/dev/null"
mount --bind /dev/null "$root/dev/null"
chmod 0700 "$root/var/lib/himp-retention"
cp "$tool" "$root/fixture/evidence.py"
cron="$root/etc/cron.daily/technitium-log-retention"
cat > "$cron" <<'SCRIPT'
#!/bin/sh
find /var/log/technitium/dns -maxdepth 1 -type f -name '????-??-??.log' -mtime +89 -delete
SCRIPT
chmod 0755 "$cron"
cp -p "$cron" "$root/fixture/original"
cp -p "$cron" "$root/fixture/program"
write_wrapper() {
  local digest
  digest=$(sha256sum "$root/fixture/program")
  printf '#!/bin/sh\nexec /usr/bin/python3 /fixture/evidence.py run --program /fixture/program --sha256 %s\n' "${digest%% *}" > "$cron"
}
invoke() { chroot "$root" /bin/sh /etc/cron.daily/technitium-log-retention; }
logs="$root/var/log/technitium/dns"
state="$root/var/lib/himp-retention/status.json"
touch -d '95 days ago' "$logs/2020-01-01.log"
touch "$logs/2020-01-02.log"
write_wrapper
invoke
test ! -e "$logs/2020-01-01.log"
test -e "$logs/2020-01-02.log"
test "$(stat -c %a "$state")" = 600
chroot "$root" /usr/bin/python3 /fixture/evidence.py read --program /fixture/program >/dev/null

printf 'exit 17\n' > "$root/fixture/program"
write_wrapper
rc=0
invoke || rc=$?
test "$rc" = 17
python3 - "$state" <<'PY'
import json
import sys
with open(sys.argv[1]) as stream:
    record = json.load(stream)
assert record["last_success"]["exit_code"] == 0
assert record["attempts"][-1]["exit_code"] == 17
PY

cp "$state" "$root/fixture/prior"
printf '{"version":1,"attempts":"invalid","last_success":null}\n' > "$state"
cp "$state" "$root/fixture/corrupt"
printf 'touch /fixture/unexpected\n' > "$root/fixture/program"
write_wrapper
rc=0
invoke || rc=$?
test "$rc" = 2
test ! -e "$root/fixture/unexpected"
cmp "$state" "$root/fixture/corrupt"

mv "$state" "$root/fixture/status-saved"
ln -s /fixture/prior "$state"
rc=0
invoke || rc=$?
test "$rc" = 2
test ! -e "$root/fixture/unexpected"
rm "$state"
cp "$root/fixture/prior" "$state"
chmod 0666 "$state"
rc=0
invoke || rc=$?
test "$rc" = 2
test ! -e "$root/fixture/unexpected"
chmod 0600 "$state"

cp -p "$root/fixture/original" "$cron"
cmp "$root/fixture/original" "$cron"
touch -d '95 days ago' "$logs/2020-01-01.log"
invoke
test ! -e "$logs/2020-01-01.log"
test -e "$logs/2020-01-02.log"
cmp "$state" "$root/fixture/prior"
printf '%s\n' 'PASS: isolated install, success, exit 17, corrupt record, symlink, unsafe mode, and rollback'
