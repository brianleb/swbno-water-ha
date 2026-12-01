# NOTICE

**Full Disclosure**: This was written entirely by Opus 5.5. It works, and Opus swears it's secure to reasonable standards. I don't know enough about modern software security standards to confirm or deny - use at your own risk (and have fun!).

I'm a github noob, but if you have a feature request or bugfix, I can certainly tell Opus to implement and publish. What could go wrong?

This project is not affiliated with or supported by SWBNO.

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
The tests cover Home Assistant 2025.4.4. It has been developed for HA 2026.11.3.

## SWBNO meter type and compatibility

SWBNO's [smart-meter contract announcement](https://www.swbno.org/PressReleases/Details/4724)
identifies Sensus meters made by Xylem. SWBNO's
[metering information](https://www.swbno.org/CustomerService/SmartMetering)
describes a transponder mounted in the meter lid and wired to the meter and
warns customers not to lift the lid because tamper fees may apply. SWBNO's public pages do not name the meter model but a [2026 industry report](https://kurrant.com/kurrantly-news/new-orleans-sewerage-and-water-board-installs-smart-meters-for-all-residential-customers/)
identifies the network as Sensus FlexNet.

### Other solutions (that probably won't work)

- **RTL-SDR with [`rtlamr`](https://github.com/bemasher/rtlamr):** the project
  describes itself as a receiver for Itron ERT-compatible meters. SWBNO's
  Sensus AMI system is a different meter network. An RTL-SDR receiver alone does not make different radio protocols compatible.
- **Flume:** Its [compatibility list](https://help.flumewater.com/en/articles/1618594-is-the-flume-device-compatible-with-all-water-meters)
  includes some Sensus models and excludes others. SWBNO has not identified the specific  model, so Flume compatibility is **unknown**.
- **Pulse counters (including DIY/ESPHome):** SWBNO's public documentation
  does not document a customer-accessible  pulse output.

## Installation

### HACS custom repository

1. In HACS, open **Integrations** and choose **Custom repositories** from the
   three-dot menu.
2. Enter this repository's GitHub URL and select **Integration**.
3. Install **SWBNO Water**, then restart Home Assistant.
4. Open **Settings → Devices & services → Add integration** and select
   **SWBNO Water (New Orleans)**.
5. Enter the SWBNO portal username, password, and account number (including hyphen).

## Energy dashboard

Go to **Settings → Dashboards → Energy → Water consumption → Add water source**
and select **SWBNO water consumption**. This is an imported long-term statistic,
not an entity.

The integration creates two sensors:

- **Latest day usage**: gallons for the latest complete local day, with a `date`
  attribute.
- **Data through**: end time of the latest published usage hour.

## Data behavior and assumptions

- The first refresh requests the portal's default range (observed to be about
  two years). Leading zero hours are omitted.
- Hourly updates re-import the seven days before the newest statistic so late or
  corrected portal readings can replace earlier data (not currently known if this occurs or how frequently).
- The portal appears to publish in roughly daily batches.
- Gallons are calculated as **Normal Use + Possible Leak**. **Data Unavailable**
  is excluded.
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

## Privacy

The integration sends sign-in and usage requests to the SWBNO portal. SWBNO can
observe the Home Assistant host's IP address, request timing, username/account
used for sign-in, and queried usage ranges.

## Acknowledgments

The [SJ Water Hub integration by gdi0110](https://github.com/gdi0110/sjwater)
was used as a reference for this integration's Home Assistant water-usage and
Energy dashboard workflow. It targets San Jose Water; this project targets
SWBNO. The SJ Water Hub repository describes its software as for personal use and
provides no open-source license.

And again, finally, Opus 5.5 literally wrote every line of code. A human intervened to tidy up this readme.
