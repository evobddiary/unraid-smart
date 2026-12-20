# Install the SMART bridge on Tower

The bridge exposes SMART reports and can start short or extended ATA self-tests when the host policy explicitly enables them. It listens only on a Unix socket. The first deployment should keep `allow_tests` set to `false`.

## Prepare one disk

In the Tower WebGUI terminal, list stable disk paths:

```bash
ls -1 /dev/disk/by-id/ata-* /dev/disk/by-id/nvme-* 2>/dev/null | grep -vE -- '-part[0-9]+$'
```

Select the whole-device path for Disk 1 from the list. Read its serial using `/usr/sbin/smartctl -i <selected-path>` and compare it with the Disk 1 serial in **Main**. Use the exact path and serial in the next step.

## Install from a verified bundle

Upload `tower-smart-bridge.zip` to the `Backup` share. Compare `sha256sum /mnt/user/Backup/tower-smart-bridge.zip` with the checksum supplied separately. In the Tower terminal:

```bash
stage=$(mktemp -d)
unzip -q /mnt/user/Backup/tower-smart-bridge.zip -d "$stage"
(cd "$stage" && sha256sum -c SHA256SUMS)
```

After all checksums pass, copy the files to the existing protected configuration directory:

```bash
target=/boot/config/codex-unraid-smart
cp "$stage/smart-bridge-linux-amd64" "$stage/start-smart-bridge.sh" "$stage/access.sh" "$target/"
```

Use the following template to create the policy. Replace the two placeholder values with the selected serial and path. Keep the existing deployment key and repository settings.

```bash
cat > /boot/config/codex-unraid-smart/smart-policy.json <<'EOF'
{
  "allow_tests": false,
  "drives": [
    {"serial": "REPLACE_WITH_EXACT_SERIAL", "path": "/dev/disk/by-id/ata-REPLACE_WITH_EXACT_ID"}
  ]
}
EOF
```

Start the bridge and verify the host reports read-only mode. These commands do not start a self-test.

```bash
nohup /bin/bash /boot/config/codex-unraid-smart/start-smart-bridge.sh </dev/null >/dev/null 2>&1 &
curl --unix-socket /run/codex-unraid-smart/smart.sock http://localhost/v1/health
```

Expected response: `{"allow_tests":false,"drives":1}`. If the service fails, check `/var/log/codex-smart-bridge.log`. After the first successful read-only check, the service can be enabled at boot by adding this line once to `/boot/config/go`:

```bash
nohup /bin/bash /boot/config/codex-unraid-smart/start-smart-bridge.sh </dev/null >/dev/null 2>&1 &
```

The next dashboard image must be deployed after the socket is available. The forced command supports `bridge-check` for the host service and `sample-status` for confirmation that the dashboard collected data. The dashboard collector stores one sample per hour. History and self-test scheduling are separate from host permission to start a self-test.
