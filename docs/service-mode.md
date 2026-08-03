# cameraQ Service Mode

Service mode is the recommended way to run cameraQ on a Raspberry Pi. systemd starts
cameraQ during boot, keeps it independent of login and SSH sessions, restarts it after
an unexpected exit, and sends it `SIGTERM` for a clean shutdown.

## Install

Install the Raspberry Pi OS dependencies and clone the repository as a normal,
non-root user. From the repository root, stop any interactively launched cameraQ
process and run:

```bash
./scripts/install-service.sh
```

The installer requests `sudo` only for the systemd installation commands. It renders
`deploy/cameraq.service` with the absolute path of the current checkout and the invoking
Linux user, installs it as `/etc/systemd/system/cameraq.service`, reloads systemd,
enables the unit for future boots, and starts it immediately.

Keep the checkout in a conventional path containing letters, numbers, underscores,
dashes, dots, and slashes. The installer rejects unusual path characters rather than
creating an ambiguous systemd command line.

When the installer itself is invoked through `sudo`, it uses `SUDO_USER`. To select an
account explicitly, or to defer the initial start:

```bash
sudo ./scripts/install-service.sh --user pi
./scripts/install-service.sh --no-start
```

cameraQ must not run as root. The selected account needs its normal Raspberry Pi camera
permissions and write access to `config/`, `data/`, and `logs/` in the checkout.

## Operate the Service

Routine appliance operation uses the cameraQ CLI:

```bash
cameraq status
cameraq restart
cameraq logs
cameraq logs -f
```

The lower-level systemd commands remain available for recovery and service installation:

```bash
sudo systemctl enable --now cameraq.service
sudo systemctl start cameraq.service
sudo systemctl stop cameraq.service
sudo systemctl restart cameraq.service
sudo systemctl status cameraq.service
```

`systemctl stop` and normal operating-system shutdown send `SIGTERM`. cameraQ catches
that signal, stops its capture worker, restores the camera state, flushes its persistent
log, and exits. An unexpected exit is restarted after five seconds. Repeated immediate
failures are rate-limited to five attempts per minute so a broken installation cannot
create an uncontrolled restart loop.

Do not also launch `./run-cameraq.sh` interactively while the service is active. Both
processes would compete for the same camera and TCP port.

## View Logs

Service stdout and stderr, including cameraQ INFO events, are sent to the journal:

```bash
sudo journalctl -u cameraq.service
sudo journalctl -u cameraq.service -b
sudo journalctl -u cameraq.service -f
```

The journal integration does not replace existing logging. The rotating persistent log
continues at `logs/cameraq.log`, and the browser log view continues to use the same
in-process event stream.

## Update or Disable

After updating the checkout, restart the unit so the running process loads the new code:

```bash
cameraq git update
cameraq restart
```

To prevent automatic startup and stop the current process:

```bash
sudo systemctl disable --now cameraq.service
```

To remove the installed unit completely:

```bash
sudo systemctl disable --now cameraq.service
sudo rm /etc/systemd/system/cameraq.service
sudo systemctl daemon-reload
```

Captured missions, configuration, and project logs remain in the checkout when the
service is disabled or removed.
