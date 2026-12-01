# SWBNO Water for Home Assistant

Unofficial custom integration that imports hourly water-meter readings from the
Sewerage & Water Board of New Orleans (SWBNO) customer portal into Home
Assistant's Energy dashboard.

> **Beta:** SWBNO does not publish a supported API. This integration relies on
> the same private portal requests as its Hourly Usage page. Portal changes may
> stop sign-in or data imports without notice. Do not rely on it for leak,
> emergency, or billing decisions.

## Status

Version 0.1.1 has 28 parser/client tests and 6 mocked Home Assistant tests passing.
The tests cover Home Assistant 2025.4.4; compatibility with other releases has
not yet been verified across a version matrix. A user reported that initial
sign-in succeeded with version 0.1.0. Version 0.1.1 adds redirect and lockout
handling; live operation after that update has not yet been confirmed.

## Installation

### HACS custom repository

After the source has been pushed to [the GitHub repository](https://github.com/brianleb/swbno-water-ha):

1. In HACS, open **Integrations** and choose **Custom repositories** from the
   three-dot menu.
2. Enter this repository's GitHub URL and select **Integration**.
3. Install **SWBNO Water**, then restart Home Assistant.
4. Open **Settings → Devices & services → Add integration** and select
   **SWBNO Water (New Orleans)**.

### Manual installation

Copy `custom_components/swbno` into `<config>/custom_components/swbno`, then
restart Home Assistant and add the integration.

Enter the SWBNO portal username, password, and account number as shown in the
portal, including its hyphen.

## Energy dashboard

Go to **Settings → Dashboards → Energy → Water consumption → Add water source**
and select **SWBNO water consumption**. This is an imported long-term statistic,
not an entity.

The integration also creates two sensors:

- **Latest day usage**: gallons for the latest complete local day, with a `date`
  attribute.
- **Data through**: end time of the latest published usage hour.

## Data behavior and assumptions

- The first refresh requests the portal's default range (observed to be about
  two years). Leading zero hours are omitted.
- Hourly updates re-import the seven days before the newest statistic so late or
  corrected portal readings can replace earlier data.
- The portal appears to publish in batches, roughly daily; Energy history may
  therefore lag by up to a day.
- Gallons are calculated as **Normal Use + Possible Leak**. **Data Unavailable**
  is excluded; that interpretation is an assumption.
- Portal labels are treated as America/Chicago local interval-start times.
- Only username/password sign-in is supported. Multi-factor authentication is
  not supported.
- Home Assistant stores the portal password in its config-entry storage. Use a
  unique password and protect Home Assistant backups.
- Requests are restricted to `https://myaccount.swbno.org`; redirects to other
  hosts or plain HTTP are refused.
- On a portal lockout/IP block, retries pause for 20 minutes. Restarting Home
  Assistant clears this in-memory pause.
- Removing the integration does not delete already imported statistics.

## Privacy and support

The integration sends sign-in and usage requests to the SWBNO portal. SWBNO can
observe the Home Assistant host's IP address, request timing, username/account
used for sign-in, and queried usage ranges. The integration does not include
telemetry or write the session token to disk; it is held in memory while the
integration is running.

This project is independent and is not affiliated with or supported by SWBNO.
Please open a [GitHub issue](https://github.com/brianleb/swbno-water-ha/issues) with
Home Assistant version, integration version, and sanitized error details. Never
include your password, account number, session token, cookies, or an unredacted
debug log.

## Development and tests

The parser/client suite can be run with:

```shell
python -m pip install -r requirements_test.txt
python -m pytest tests -q -p no:cacheprovider
```

The Home Assistant tests use the pinned Home Assistant 2025.4.4 test harness
and Python 3.13:

```shell
python -m pip install -r requirements_test_ha.txt
python -m pytest tests_ha -q -p no:cacheprovider -p no:logging
```

GitHub Actions also runs HACS validation and Hassfest. Their results should be
green before publishing a release.
