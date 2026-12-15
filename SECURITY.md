# Security policy

## Supported versions

Security fixes are made against the latest release and the `main` branch. Older releases may not receive fixes. The flasher can write modem partitions, so verify backups and follow the [usage and recovery guide](docs/USAGE.md) before performing device operations.

## Reporting a vulnerability

Please use [GitHub's private vulnerability reporting](https://github.com/mralinp/x28-flasher/security/advisories/new) to report a security issue. Do not open a public issue for an unpatched vulnerability. If private reporting is unavailable, contact the maintainer through the email address listed on the GitHub profile.

Include the affected version or commit, operating system, relevant device model and configuration, steps to reproduce, and the impact. Remove passwords, API keys, IMEI/serial numbers, modem identifiers, private firmware, and other personal or device-specific data from reports and logs.

The maintainer will acknowledge reports as soon as practical, investigate privately, and coordinate a fix and public disclosure with the reporter. This project is maintained by volunteers, so response time is not guaranteed.

## Firmware and device safety

Signed images and packages help verify integrity and origin, but do not establish that the firmware or flasher is free of vulnerabilities. Do not include stock firmware, private keys, backups, or credentials in public reports or pull requests.
