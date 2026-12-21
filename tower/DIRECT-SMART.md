# Enable direct SMART reading on Tower

The direct reader supports one whole SATA drive and fixed SMART identity and report commands. The dashboard runs as UID 10001. A separate collector sends reports to the dashboard and receives only a validated collection interval.

1. In **Main**, confirm the model and serial for **Disk 1**. Find its whole-device path with:

   ```bash
   ls -1 /dev/disk/by-id/ata-*WD20EFPX* 2>/dev/null | grep -vE -- '-part[0-9]+$'
   ```

2. Update the protected `/boot/config/codex-unraid-smart/access.sh` from the exact published commit. Verify the supplied SHA-256 first. Keep SMB export of the boot device disabled.

3. Write exactly two lines to `/boot/config/codex-unraid-smart/direct-read-disk`: the stable whole-disk path and the exact serial from **Main**. The first line must use `/dev/disk/by-id/ata-…`. The updated deployment command verifies both values locally before stopping the current container.

The next deployment attaches only that disk at `/dev/smart-disk:r`. The image must declare the direct reader label before it is granted the mapping. The first Docker health check can succeed only after the dashboard receives and stores the first report. The temporary per-container assignment cannot be changed through the deployment key. To revoke the assignment, remove the host policy and replace or stop the running container so that the active device mapping is released.

## Enable the WebUI

Install the matching `access.sh` as described above. Put Tower's private IPv4 address on one line in `/boot/config/codex-unraid-smart/dashboard-listen`. The next deployment publishes TCP port 8780 on that address. Open the published address and port in a browser. Use this on a trusted LAN because clients with access can view disk history and change the collection interval.

The default interval is 60 minutes. **Read every** accepts whole minutes from 5 to 1440 and saves the value in the existing application volume. The collector reads at startup and times subsequent reads from the latest attempt. It reads SMART reports without starting SMART self-tests. **Temperature** and **Reallocated sectors** display existing samples as soon as the dashboard loads.

**Activity** shows the last 250 dashboard starts, SMART reads, read failures, and interval changes, with the newest event first. The log starts with the image that introduces the feature and persists in the application volume. Docker engine and container logs are available through the existing deployment diagnostics.
