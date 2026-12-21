# Release, install and troubleshoot on Unraid

## Choose the installation owner

| Installation | Configuration and verification |
| --- | --- |
| Unraid Docker GUI | Ship an Unraid XML template when recipients will install or update through Docker. Include the repository, network mode, required port and path mappings, runtime variables, and a WebUI entry when present. Provide an install route the recipient can use without any developer SSH key. Validate the template on the target Unraid version, including a nondefault host port. |
| Existing automation, Compose, or a scoped host command | Keep the launch settings under one owner and source of truth. Give the app an explicit name, version and persistent mount. Verify the actual URL and inventory entry produced by that method. Avoid managing the same instance independently through both a template and automation. |

For a bridge template, a WebUI URL such as `http://[IP]:[PORT:8080]/` references the **container** port 8080. Docker maps that to the chosen host port. For a CLI-managed deployment, use the Unraid WebUI label only when supported by that WebGUI and launch method. Test the menu action as well as the direct browser URL. A typical mapping is `--publish LAN_IP:8780:8080`. Use a free host port and the approved bind address. Use a loopback bind for a suitable same-host proxy and no published port for a headless app. Inspect routes and port exposure from the intended client.

An app config mount and a user data mount serve different purposes. For example, map `/mnt/user/appdata/<app>` into the app's documented config directory and make a media input read-only when the app only reads it. Avoid broad host mounts. Include the exact path or volume and its backup procedure in the install instructions. Check the actual mount owner and writable paths using the container identity. State stored only in the container layer disappears on replacement.

## Git, CI and registry

- Keep application code, image packaging, tests, and the chosen installation files in the repository. Keep NAS addresses, personal disk IDs, credentials, real runtime datasets and local deployment policy out of a public source tree. Scope write credentials to the project. Separate Git push credentials, the CI publisher, registry pull credentials, and host deployment credentials.
- Configure CI to test, build and smoke-test the target image before publishing it. Use a traceable commit tag or release tag and record the produced digest. With GHCR, the workflow may publish using `GITHUB_TOKEN` and `packages: write` on the intended job. Link the package to the right source repository. Check repository and package visibility independently. For a private package validate a pull with a scoped read credential in the same Docker client context used for NAS updates. A client on another user account or a GUI updater may use a different credential store. Keep private credentials outside templates and command output.
- Match the CI run to the pushed commit and inspect failed job or publication logs. Once it succeeds, verify the registry digest and target architecture. Run the verified digest rather than a floating tag during production troubleshooting. If GUI image references do not accept digests in the target release, use a unique release tag and confirm the digest it resolves to and the running image.

## Single-NAS authorization and updates

Use the host access the administrator has approved. For a repeatable production loop without broad administrator access, an option is a dedicated SSH key with an owner-controlled forced command. Verify the host fingerprint independently before trusting it. Verify an allowed read-only command and an innocuous denied command during setup. Keep access to the authorized app, diagnostics, deployment, and rollback. Validate image namespace and digest, container ownership, storage, and permitted runtime options on the host. Keep unrestricted Docker commands, arbitrary shell, forwarding, and the Docker socket outside the app and the deployment identity.

For owner-installed host files, use a trusted revision and verify the supplied checksum and syntax before replacing a live file. Keep device, path and network policy under administrator control. Reuse an existing authorized setup for routine image updates. If new permissions are essential, specify the exact one-time host change, its effect and a success signal. The assistant can then continue the already-authorized image workflow.

Before switching containers, pull and verify the candidate and record the previous digest, settings, and compatible app state or backup. Use one writer per data directory. With a GUI-managed app, preserve the current template and mappings, change only its image reference for the update, and know how to select the previous reference in the same template. For an automated owner, use its normal rollback command. Confirm the restored app serves again after any rollback. If the new image wrote an incompatible schema, restore the planned data backup or use a compatible recovery instead of blindly starting the previous image on it.

## Read the evidence from the failing layer

| Symptom | Check first |
| --- | --- |
| Push or pull denied | Separate the Git remote identity, CI package permissions and NAS Docker registry credentials. Verify the expected namespace and package visibility. |
| CI green but container unhealthy | Confirm the running image and architecture. Inspect startup logs, mount permissions, migrations, hardware availability if relevant, and the readiness command. |
| Healthy but page unreachable | Check internal listener and port, bridge publishing and bind address, host port conflicts, reverse proxy and firewall scope. Make a request from the intended client. |
| Direct URL works but Unraid menu fails | Check the WebUI entry, container-port token, protocol and any base path. Use the actual browser route. |
| Page opens but state or job is wrong | Verify a normal save and reload, persistence across replacement, and a safe task outcome with expected time and status. Inspect the application data directory and scheduler diagnostics. |

See [Unraid Docker container management](https://docs.unraid.net/unraid-os/using-unraid-to/run-docker-containers/managing-and-customizing-containers/), the [Unraid WebUI field help](https://github.com/unraid/lang-en_US/blob/master/helptext.txt), [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/), [publishing Docker images with GitHub Actions](https://docs.github.com/en/actions/tutorials/publish-packages/publish-docker-images), and [GHCR visibility and access](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry).
