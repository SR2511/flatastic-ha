# Security policy

Please do not report security problems in public issues.

Use GitHub's **Report a vulnerability** button on the repository's **Security** tab. That sends the
report privately to the maintainer. Include the integration version, what an attacker could do,
and how to reproduce it.

Only the latest release receives fixes.

The integration stores your Flatastic API key in Home Assistant's config entry and never logs it.
Diagnostics downloads contain only feed health and field types, not the key, names or amounts.
