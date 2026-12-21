# Enable direct SMART reading on Tower

The direct reader supports one whole SATA drive and a fixed SMART identity and report command. It accepts no test requests. The dashboard keeps running as UID 10001, while a separate process inside the container obtains the report and sends it through a one-way pipe.

1. In **Main**, confirm the model and serial for **Disk 1**. Find its whole-device path with:

   ```bash
   ls -1 /dev/disk/by-id/ata-*WD20EFPX* 2>/dev/null | grep -vE -- '-part[0-9]+$'
   ```

2. Update the protected `/boot/config/codex-unraid-smart/access.sh` from the exact published commit. Verify the supplied SHA-256 first. Keep SMB export of the boot device disabled.

3. Write exactly two lines to `/boot/config/codex-unraid-smart/direct-read-disk`: the stable whole-disk path and the exact serial from **Main**. The first line must use `/dev/disk/by-id/ata-…`. The updated deployment command verifies both values locally before stopping the current container.

The next deployment attaches only that disk at `/dev/smart-disk:r`. The image must declare the direct reader label before it is granted the mapping. The first Docker health check can succeed only after the dashboard receives and stores the first report. The temporary per-container assignment cannot be changed through the deployment key. To revoke the assignment, remove the host policy and replace or stop the running container so that the active device mapping is released.
