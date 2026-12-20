---
name: unraid-container
description: Use when packaging a Docker application for Unraid or iterating on a container deployment on an Unraid server. Covers image builds, registry publication, restricted host access, deployment checks, and rollback.
---

# Build and deploy an Unraid container

## Establish the deployment target

- Identify the Unraid host and version, container name, CPU architecture, image repository, persistent application data, and the intended entry point in the Unraid GUI or CLI. Confirm which existing services the task may touch.
- Confirm registry ownership, write permission, and visibility before publishing. The Git repository owner can differ from the authenticated account. Confirm package visibility separately. For GHCR, let GitHub Actions publish with its repository token. A host that needs private images receives pull-only credentials.
- Keep server addresses, keys, flash configuration, disk serials, SMART reports, and persistent application data out of image build context and Git history.

## Choose the installation mechanism

- Package with a Dockerfile, explicit image version, health check, and documented persistent data mount. Use an Unraid XML template when installation and updates will be managed through the Unraid Docker GUI. Use a scoped deployment command for an automated test loop.
- On a production Unraid host, prefer a dedicated SSH key with an owner-controlled forced command. Verify the host fingerprint from the local console before using the key. Test one permitted operation and an innocuous forbidden command before any mutation.
- Keep the authorized command, container ownership labels, image repository, runtime parameters, and privileged capabilities under the host administrator's control. Limit a deployment identity to a single application. Keep arbitrary Docker commands and the Docker socket outside the app.
- If an app needs disk management, expose the required operations through a small, separately reviewed host service. For SMART, identify allowlisted physical devices, constrain the accepted operations, and defer writes to test state when the array or device is already busy. Use fixtures to exercise the loop without starting a physical test at every deployment.

## Iterate until verified

1. Reproduce the issue or feature locally. Test with representative fixtures, persistence across restart, and relevant failure paths.
2. Build for the host architecture. Smoke-test the image with the same user, mount, capability, and network restrictions as the target environment.
3. Publish and record the immutable image digest. Deploy that digest using the configured installation mechanism. Serialize deployments that share a container or persistent state.
4. Read the actual container state, logs, health check, and one user-visible outcome relevant to the change. Verify persistence after a deliberate restart when the feature depends on it.
5. On failure, preserve diagnostics and return to the last known working image or stop the candidate. Keep a database backup or use compatible migrations when rollback shares persistent data. Adjust one cause, rebuild, and repeat within the authorized target.

Separate unit-test, image-build, live-deployment, and hardware-test evidence when reporting the result. Name external blockers such as missing registry permissions, unavailable host access, or a required physical test window.
