---
name: unraid-container
description: Use when someone wants a new Unraid Docker app, a WebUI or Docker template for an existing app, a Git-to-registry-to-Unraid development loop, or help with an Unraid container that fails after update.
---

# Develop and ship an Unraid Docker app

Carry the app through its normal user entry point. A green build establishes that an image passed CI. A live check establishes that the deployed version delivers the requested behavior on Unraid.

## 1. Establish the target and acceptance check

- Identify the app, UI language, Unraid version and CPU architecture, container name, desired URL and network audience, and the paths that must survive replacement. Derive a concrete acceptance check from the request, such as saving a setting, refreshing the page, and observing the scheduled job use it.
- Reuse the repository, workflow and installation method already in use. For a new app, initialize Git with a Dockerfile, focused exclude rules for Git and Docker, runnable tests, and setup and recovery instructions. Create or connect the requested remote through the Git provider or its CLI when authorized. Preserve the chosen visibility and target branch. A public remote permits anonymous reads and still requires authorized writes.
- Choose one installation owner. Use an Unraid Docker XML template for GUI-managed installation and updates. Use the existing scoped deployment mechanism for automatic iteration on a particular NAS. Read [deployment and release details](references/deployment.md) for either route, private images, or troubleshooting.
- Ordinary apps use container networking and explicit application storage. If the feature actually needs a physical device or host-only operation, read [hardware and host access](references/hardware.md) before selecting permissions.

## 2. Implement the app and WebUI

- Implement the principal action through the app and UI. A usable first version typically needs the current state, the controls the user requested, and feedback after a save or failure. For background jobs, show useful times or recent outcomes when they help explain what the service did. Keep activity bounded and prevent credentials, raw command output, and sensitive inputs from appearing in the browser or logs.
- Keep the image replaceable. Run the app as a non-root identity where feasible. Give it a dedicated persistent directory for settings and records, with ownership compatible with that identity. For Unraid, an app-specific path under the `appdata` share makes it easy to include in the user's backup policy. If using a Docker named volume, document how it is backed up and restored. Keep secrets in the runtime and out of Git and the build context.
- Validate mutable settings on the server. Use a transaction or an atomic same-directory file replacement and preserve compatibility with existing state. For scheduled work, choose elapsed or calendar time intentionally, document timezone, overlap and restart behavior, and test with a controllable clock or fixture. Use a safe fixture or dry run when the real operation has side effects.
- Serve a WebUI on the configured container port and publish it only on the approved host interface and port. For bridge networking the app generally listens on all container interfaces, while the host-side bind controls exposure. Treat the browser-facing URL, internal readiness, and real job readiness as distinct checks. For write controls use appropriate authentication and request protections for the intended audience. LAN binding alone does not authenticate users.

## 3. Build, publish and deploy

1. **Verify locally.** Run targeted tests and smoke-test the built image with the production UID, mount permissions and network shape. Check that the normal UI flow works and settings survive process or container replacement where relevant. On an ARM development machine, explicitly build or select the target NAS platform and exercise it in CI if local Docker cannot run it.
2. **Publish the tested commit.** Use the authorized Git credentials and workflow. Verify the commit on the remote, then follow that commit's CI run to completion. Confirm the registry entry, platform and immutable digest. Verify a pull using the same access mode the NAS will use.
3. **Deploy the tested digest.** Use the selected owner and existing authorization. Retain the last working image and runtime settings. Preserve a data backup when a migration prevents rollback to the previous image. Keep the existing app volume and serialize deployments that use it.
4. **Verify live.** Confirm the running image and health, read the relevant diagnostics, and check the published endpoint from the intended client. Exercise a user-visible action and verify the outcome or persisted state. Verify scheduled work with a safe job, fixture, or real run at an authorized time. Restrict production tests to the scope the user authorized.
5. **Recover and iterate.** Diagnose the failing layer from evidence. For an unhealthy candidate, restore the previous healthy version when rollback is safe, or use the planned recovery route. Correct the cause, retest, and repeat within the authorized scope. Report concrete blockers and checks that remain unverified.

## 4. Hand off a usable installation

Give the user the WebUI URL or Docker menu entry, where persistent data lives and how it is backed up, and the release or digest that was verified. Distinguish local tests, CI publication, NAS deployment, and live feature checks. For a reusable delivery include the install or template source and the steps for updating or reverting. Keep any administrative one-time setup specific to that server and application.
